"""Compile transports: configurable native command and Studio HTTP bridge.

This module never compiles or lowers a model itself. It only invokes a
configured ``qwan-compile`` executable or the Studio compiler bridge HTTP
endpoint and normalizes their streaming progress, diagnostics, logs, and final
result into :class:`~.models.TransportOutcome`.
"""

from __future__ import annotations

import json
import os
import queue
import re
import shlex
import shutil
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

from .diagnostics import (
    diagnostic_from_error_payload,
    parse_diagnostic_line,
    parse_diagnostics_text,
    parse_json_diagnostics,
)
from .models import (
    CancelToken,
    CompileOptions,
    Diagnostic,
    LogEntry,
    TransportCallbacks,
    TransportOutcome,
    normalize_stage,
    normalize_severity,
)


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class TransportError(Exception):
    """Base error for transport failures that are not compiler diagnostics."""

    code = "TRANSPORT_ERROR"
    exit_code = 3

    def __init__(self, message: str, code: Optional[str] = None, exit_code: Optional[int] = None) -> None:
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code
        if exit_code is not None:
            self.exit_code = exit_code


class TransportUnavailableError(TransportError):
    code = "TRANSPORT_UNAVAILABLE"
    exit_code = 3


class TransportTimeoutError(TransportError):
    code = "TRANSPORT_TIMEOUT"
    exit_code = 3


class TransportCancelled(TransportError):
    code = "COMPILE_CANCELLED"
    exit_code = 4


_PROGRESS_LINE_RE = re.compile(
    r"^\s*\[?(?P<stage>[A-Za-z][A-Za-z0-9_-]*)\]?\s*[:\s]\s*(?P<pct>\d{1,3}(?:\.\d+)?)\s*%"
)


def _clamp_fraction(value: Any) -> float:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return 0.0
    if num > 1.0 and num <= 100.0:
        num /= 100.0
    return max(0.0, min(1.0, num))


def _stage_from_frame(raw: str, fraction: float) -> str:
    canonical = normalize_stage(raw)
    if canonical is not None:
        return canonical.value
    return raw or ("emit" if fraction >= 1.0 else "parse")


class _FrameState:
    def __init__(self) -> None:
        self.result: Optional[dict[str, Any]] = None
        self.diagnostics: list[Diagnostic] = []
        self.logs: list[LogEntry] = []
        self.error_code = ""
        self.error_message = ""
        self.canceled = False
        self._seen: set[tuple[Any, ...]] = set()

    def add_diagnostic(self, diag: Diagnostic) -> None:
        key = diag.key()
        if key in self._seen:
            return
        self._seen.add(key)
        self.diagnostics.append(diag)

    def add_log(self, entry: LogEntry) -> None:
        self.logs.append(entry)


def _record_diagnostic(state: _FrameState, callbacks: TransportCallbacks, diag: Diagnostic) -> None:
    state.add_diagnostic(diag)
    try:
        callbacks.on_diagnostic(diag)
    except Exception:
        pass


def _record_log(state: _FrameState, callbacks: TransportCallbacks, level: str, message: str) -> None:
    entry = LogEntry(level=level, message=message)
    state.add_log(entry)
    try:
        callbacks.on_log(entry)
    except Exception:
        pass


def _handle_frame(obj: dict[str, Any], state: _FrameState, callbacks: TransportCallbacks) -> None:
    """Apply one decoded bridge/native JSON frame."""

    frame_type = str(obj.get("type", "")).lower()

    if frame_type == "progress":
        raw_stage = str(obj.get("stage", obj.get("phase", "")))
        fraction = _clamp_fraction(obj.get("progress", obj.get("fraction", 0.0)))
        message = str(obj.get("message", "") or "")
        try:
            callbacks.on_progress(raw_stage, fraction, message)
        except Exception:
            pass
        return

    if frame_type == "diagnostic":
        payload = obj.get("diagnostic", obj)
        if isinstance(payload, dict):
            _record_diagnostic(state, callbacks, _diag_from_obj(payload))
        return

    if frame_type == "log":
        level = normalize_severity(obj.get("level"), default="info")
        if level == "warning":
            level = "warning"
        message = str(obj.get("message", "") or "")
        if message:
            _record_log(state, callbacks, level, message)
        return

    if frame_type == "result":
        state.result = obj
        for diag in parse_json_diagnostics(obj.get("diagnostics", [])):
            _record_diagnostic(state, callbacks, diag)
        raw_logs = obj.get("logs")
        if isinstance(raw_logs, list):
            for line in raw_logs:
                if isinstance(line, str) and line:
                    _record_log(state, callbacks, "info", line)
        if obj.get("size") is not None:
            pass
        try:
            callbacks.on_progress("done", 1.0, "compile complete")
        except Exception:
            pass
        return

    if frame_type == "error":
        payload = obj.get("error")
        if not isinstance(payload, dict):
            payload = obj
        state.error_code = str(payload.get("code", "COMPILE_ERROR") or "COMPILE_ERROR")
        state.error_message = str(payload.get("message", "compilation failed") or "compilation failed")
        for diag in diagnostic_from_error_payload(payload):
            _record_diagnostic(state, callbacks, diag)
        return

    if frame_type in ("canceled", "cancelled", "cancel"):
        state.canceled = True
        return

    # Tolerate frames without a type that still carry progress/diagnostic data.
    if "stage" in obj and ("progress" in obj or "fraction" in obj):
        _handle_frame({**obj, "type": "progress"}, state, callbacks)
        return
    if "severity" in obj and ("message" in obj or "msg" in obj):
        _record_diagnostic(state, callbacks, _diag_from_obj(obj))
        return
    if "message" in obj:
        _record_log(state, callbacks, "info", str(obj.get("message", "")))


def _diag_from_obj(obj: dict[str, Any]) -> Diagnostic:
    from .diagnostics import parse_diagnostic_object

    return parse_diagnostic_object(obj)


def _handle_plain_line(
    line: str,
    state: _FrameState,
    callbacks: TransportCallbacks,
    raw_lines: list[str],
    *,
    stream: str = "stdout",
) -> None:
    text = line.rstrip("\r\n")
    if not text.strip():
        return
    raw_lines.append(text)
    diag = parse_diagnostic_line(text)
    if diag is not None:
        _record_diagnostic(state, callbacks, diag)
        return
    match = _PROGRESS_LINE_RE.match(text.strip())
    if match and normalize_stage(match.group("stage")) is not None:
        pct = _clamp_fraction(float(match.group("pct")) / 100.0)
        try:
            callbacks.on_progress(match.group("stage"), pct, "")
        except Exception:
            pass
        return
    _record_log(state, callbacks, "debug", f"[{stream}] {text}")


def _outcome_from_state(
    state: _FrameState,
    *,
    success: bool,
    exit_code: int,
    backend: str,
    stdout_lines: list[str],
    stderr_lines: list[str],
) -> TransportOutcome:
    return TransportOutcome(
        success=success,
        result=state.result,
        diagnostics=list(state.diagnostics),
        logs=list(state.logs),
        error_code=state.error_code,
        error_message=state.error_message,
        canceled=state.canceled,
        exit_code=exit_code,
        backend=backend,
        stdout_lines=stdout_lines,
        stderr_lines=stderr_lines,
    )


# ---------------------------------------------------------------------------
# Command transport
# ---------------------------------------------------------------------------


_PLACEHOLDER_RE = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}")


class CommandTransport:
    """Invoke a native ``qwan-compile`` executable over pipes."""

    id = "command"
    label = "native command"
    preview = False

    def __init__(self, executable: Optional[list[str]] = None, display: Optional[str] = None) -> None:
        self._resolved = executable
        self._display = display

    def describe(self) -> str:
        return self._display or " ".join(self._resolved or []) or "qwan-compile"

    # -- resolution ---------------------------------------------------------

    def _resolve(self, options: CompileOptions) -> list[str]:
        if self._resolved:
            return list(self._resolved)
        if options.command:
            tokens = shlex.split(options.command)
            if not tokens:
                raise TransportUnavailableError("compile command is empty")
            program = _resolve_program(tokens[0])
            if program is None:
                raise TransportUnavailableError(
                    f"compile command not found: {tokens[0]!r} (set --compile-cmd or QWAN_COMPILE_CMD)"
                )
            return [program, *tokens[1:]]
        env_bin = os.environ.get("QWAN_COMPILE_BIN") or os.environ.get("QWAN_COMPILE_CMD")
        if env_bin:
            tokens = shlex.split(env_bin)
            program = _resolve_program(tokens[0])
            if program is None:
                raise TransportUnavailableError(
                    f"configured compiler not found: {tokens[0]!r} (from QWAN_COMPILE_BIN/QWAN_COMPILE_CMD)"
                )
            return [program, *tokens[1:]]
        found = discover_native_compiler()
        if found is None:
            raise TransportUnavailableError(
                "qwan-compile not found; build the native compiler, pass --compile-cmd, "
                "or use --transport http --endpoint <url>"
            )
        return [str(found)]

    def _build_argv(self, options: CompileOptions, source_path: Optional[Path]) -> list[str]:
        base = self._resolve(options)
        input_arg = str(source_path) if source_path is not None else options.input_spec
        values: dict[str, str] = {
            "input": input_arg,
            "spec": input_arg,
            "out": str(options.output_path),
            "quant": options.quantization,
            "align": str(options.alignment),
            "jobs": str(options.threads),
            "threads": str(options.threads),
            "model": options.model_name,
            "dataset": str(options.dataset_path) if options.dataset_path else "",
            "tokenizer": str(options.tokenizer_path) if options.tokenizer_path else "",
            "verbose": "--verbose" if options.verbose else "",
        }
        template_text = " ".join(base)
        has_placeholders = bool(_PLACEHOLDER_RE.search(template_text))
        if has_placeholders:
            argv: list[str] = []
            for token in base:
                def repl(match: re.Match[str]) -> str:
                    key = match.group(1)
                    if key not in values:
                        raise TransportUnavailableError(
                            f"unknown placeholder {{{key}}} in compile command "
                            f"(known: {', '.join(sorted(values))})"
                        )
                    return values[key]

                expanded = _PLACEHOLDER_RE.sub(repl, token)
                if expanded:
                    argv.append(expanded)
            return argv

        argv = [
            *base,
            "--spec",
            input_arg,
            "--out",
            str(options.output_path),
            "--quant",
            options.quantization,
            "--align",
            str(options.alignment),
            "--jobs",
            str(options.threads),
        ]
        if options.dataset_path:
            argv.extend(["--dataset", str(options.dataset_path)])
        if options.tokenizer_path:
            argv.extend(["--tokenizer", str(options.tokenizer_path)])
        if not options.include_tokenizer:
            argv.append("--no-tokenizer")
        if not options.include_index:
            argv.append("--no-index")
        if not options.include_patterns:
            argv.append("--no-patterns")
        if options.verbose:
            argv.append("--verbose")
        if options.transport_args:
            argv.extend(options.transport_args)
        return argv

    # -- execution ----------------------------------------------------------

    def run(
        self,
        options: CompileOptions,
        source_text: str,
        callbacks: TransportCallbacks,
        cancel_token: Optional[CancelToken] = None,
    ) -> TransportOutcome:
        argv = self._build_argv(options, options.source_path)
        backend = Path(argv[0]).name if argv else "qwan-compile"
        state = _FrameState()
        stdout_lines: list[str] = []
        stderr_lines: list[str] = []

        try:
            proc = subprocess.Popen(
                argv,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                stdin=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
            )
        except FileNotFoundError as exc:
            raise TransportUnavailableError(f"compile command executable not found: {argv[0]}") from exc
        except PermissionError as exc:
            raise TransportUnavailableError(f"compile command is not executable: {argv[0]}") from exc
        except OSError as exc:
            raise TransportUnavailableError(f"cannot start compile command {argv[0]}: {exc}") from exc

        if cancel_token is not None:
            cancel_token.add_callback(lambda: _terminate_process(proc))
            if cancel_token.is_cancelled():
                _terminate_process(proc)

        events: "queue.Queue[tuple[str, Optional[str]]]" = queue.Queue()

        def reader(stream: Any, tag: str) -> None:
            try:
                for line in iter(stream.readline, ""):
                    events.put((tag, line))
            except Exception:
                pass
            finally:
                try:
                    stream.close()
                except Exception:
                    pass
                events.put((tag, None))

        out_thread = threading.Thread(target=reader, args=(proc.stdout, "out"), daemon=True)
        err_thread = threading.Thread(target=reader, args=(proc.stderr, "err"), daemon=True)
        out_thread.start()
        err_thread.start()

        deadline = time.monotonic() + options.timeout if options.timeout and options.timeout > 0 else None
        requested_cancel = False
        timed_out = False
        open_streams = 2

        try:
            while open_streams > 0:
                if cancel_token is not None and cancel_token.is_cancelled():
                    requested_cancel = True
                    _terminate_process(proc)
                if deadline is not None and time.monotonic() > deadline:
                    timed_out = True
                    _kill_process(proc)
                    break
                try:
                    tag, line = events.get(timeout=0.05)
                except queue.Empty:
                    continue
                if line is None:
                    open_streams -= 1
                    continue
                if tag == "out":
                    _consume_line(line, state, callbacks, stdout_lines, stream="stdout")
                else:
                    _consume_line(line, state, callbacks, stderr_lines, stream="stderr")
        except KeyboardInterrupt:
            requested_cancel = True
            _kill_process(proc)
            raise
        finally:
            if timed_out or requested_cancel:
                _kill_process(proc)
            try:
                returncode = proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                _kill_process(proc)
                returncode = proc.poll() if proc.poll() is not None else -9
            out_thread.join(timeout=0.2)
            err_thread.join(timeout=0.2)

        if timed_out:
            raise TransportTimeoutError(f"compile command timed out after {options.timeout:g}s")
        if requested_cancel or state.canceled or (cancel_token is not None and cancel_token.is_cancelled()):
            state.canceled = True
            state.add_diagnostic(Diagnostic(severity="info", code="COMPILE_CANCELLED", message="compilation cancelled"))
            return _outcome_from_state(
                state,
                success=False,
                exit_code=4,
                backend=backend,
                stdout_lines=stdout_lines,
                stderr_lines=stderr_lines,
            )

        if state.error_code and not state.error_message:
            state.error_message = "compilation failed"

        if returncode != 0 or state.error_code:
            if not state.diagnostics:
                detail = _tail_text(stderr_lines, stdout_lines)
                msg = detail or f"qwan-compile exited with status {returncode}"
                diag = Diagnostic(
                    severity="error",
                    code=state.error_code or "COMPILE_FAILED",
                    message=msg,
                )
                _record_diagnostic(state, callbacks, diag)
            return _outcome_from_state(
                state,
                success=False,
                exit_code=1,
                backend=backend,
                stdout_lines=stdout_lines,
                stderr_lines=stderr_lines,
            )

        if state.result is None:
            out_path = options.output_path
            if not out_path.is_file():
                diag = Diagnostic(
                    severity="error",
                    code="OUTPUT_MISSING",
                    message=f"compiler reported success but did not produce {out_path}",
                )
                _record_diagnostic(state, callbacks, diag)
                return _outcome_from_state(
                    state,
                    success=False,
                    exit_code=1,
                    backend=backend,
                    stdout_lines=stdout_lines,
                    stderr_lines=stderr_lines,
                )
            state.result = {
                "type": "result",
                "status": "ok",
                "backend": backend,
                "outputPath": str(out_path),
                "size": out_path.stat().st_size,
                "sections": [],
                "checksums": {},
                "manifest": {},
                "diagnostics": [d.to_dict() for d in state.diagnostics],
            }
        return _outcome_from_state(
            state,
            success=True,
            exit_code=0,
            backend=backend,
            stdout_lines=stdout_lines,
            stderr_lines=stderr_lines,
        )


def _consume_line(
    line: str,
    state: _FrameState,
    callbacks: TransportCallbacks,
    raw_lines: list[str],
    *,
    stream: str,
) -> None:
    text = line.strip()
    if not text:
        return
    if text.startswith("data:"):
        text = text[5:].strip()
    if text.startswith("{"):
        try:
            obj = json.loads(text)
        except ValueError:
            obj = None
        if isinstance(obj, dict):
            _handle_frame(obj, state, callbacks)
            return
    _handle_plain_line(line, state, callbacks, raw_lines, stream=stream)


def _tail_text(stderr_lines: list[str], stdout_lines: list[str]) -> str:
    for lines in (stderr_lines, stdout_lines):
        useful = [line.strip() for line in lines if line.strip()]
        if useful:
            return " | ".join(useful[-4:])[:1000]
    return ""


def _resolve_program(program: str) -> Optional[str]:
    if not program:
        return None
    if os.sep in program or (os.altsep and os.altsep in program):
        path = Path(program).expanduser()
        if path.is_file() and os.access(path, os.X_OK):
            return str(path)
        return None
    return shutil.which(program)


def discover_native_compiler() -> Optional[Path]:
    """Locate a native compiler in PATH or next to a repository checkout."""

    found = shutil.which("qwan-compile")
    if found:
        return Path(found)
    here = Path(__file__).resolve()
    candidates: list[Path] = [
        Path.cwd() / "build" / "qwan-compile",
        Path.cwd() / "qwan-compile",
    ]
    # cli/src/commands/compile/transport.py -> repository root is parents[4].
    for parent in here.parents[:6]:
        candidates.append(parent / "build" / "qwan-compile")
        candidates.append(parent / "qwan-compile")
    seen: set[Path] = set()
    for candidate in candidates:
        resolved = candidate.resolve()
        if resolved in seen:
            continue
        seen.add(resolved)
        if resolved.is_file() and os.access(resolved, os.X_OK):
            return resolved
    return None


def _terminate_process(proc: subprocess.Popen[Any]) -> None:
    if proc.poll() is not None:
        return
    try:
        proc.terminate()
    except OSError:
        pass


def _kill_process(proc: subprocess.Popen[Any]) -> None:
    if proc.poll() is not None:
        return
    try:
        proc.kill()
    except OSError:
        pass


# ---------------------------------------------------------------------------
# HTTP bridge transport
# ---------------------------------------------------------------------------


def resolve_bridge_endpoint(endpoint: Optional[str]) -> str:
    raw = (endpoint or os.environ.get("QWAN_COMPILE_ENDPOINT") or "http://127.0.0.1:8000/api/compile").strip()
    if not raw:
        raw = "http://127.0.0.1:8000/api/compile"
    if "://" not in raw:
        raw = "http://" + raw
    parsed = urllib.parse.urlsplit(raw)
    path = parsed.path
    if path in ("", "/"):
        path = "/api/compile"
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, path, parsed.query, parsed.fragment))


def _cancel_endpoint(endpoint: str) -> str:
    parsed = urllib.parse.urlsplit(endpoint)
    path = parsed.path.rstrip("/")
    if path.endswith("/api/compile"):
        cancel_path = path[: -len("/compile")] + "/cancel"
    elif path.endswith("/compile"):
        cancel_path = path[: -len("/compile")] + "/cancel"
    else:
        cancel_path = path + "/cancel"
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, cancel_path, "", ""))


class HttpTransport:
    """POST a ``compile-request`` to the Studio compiler bridge.

    Streams NDJSON (``application/x-ndjson``) or SSE (``text/event-stream``)
    response frames, mirroring ``studio/src/compiler-bridge/protocol.ts``.
    """

    id = "http"
    label = "studio HTTP bridge"
    preview = False

    def __init__(self, endpoint: Optional[str] = None) -> None:
        self._explicit_endpoint = endpoint

    def describe(self) -> str:
        return self._explicit_endpoint or os.environ.get("QWAN_COMPILE_ENDPOINT") or "http://127.0.0.1:8000/api/compile"

    def run(
        self,
        options: CompileOptions,
        source_text: str,
        callbacks: TransportCallbacks,
        cancel_token: Optional[CancelToken] = None,
    ) -> TransportOutcome:
        endpoint = resolve_bridge_endpoint(self._explicit_endpoint or options.endpoint)
        job_id = f"cli-{uuid.uuid4().hex[:16]}"
        request_payload = {
            "type": "compile-request",
            "protocolVersion": 1,
            "jobId": job_id,
            "specSource": source_text,
            "options": options.bridge_options(options.source_path),
            "submittedUnix": int(time.time()),
        }
        body = json.dumps(request_payload).encode("utf-8")
        request = urllib.request.Request(
            endpoint,
            data=body,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Accept": "application/x-ndjson, text/event-stream, application/json",
                "User-Agent": "qwan-cli-compile/1",
            },
        )

        state = _FrameState()
        stdout_lines: list[str] = []
        stderr_lines: list[str] = []
        backend = "studio-http-bridge"
        response: Any = None
        timeout = options.timeout if options.timeout and options.timeout > 0 else None

        def send_cancel() -> None:
            if response is not None:
                try:
                    response.close()
                except Exception:
                    pass
            _post_cancel(_cancel_endpoint(endpoint), job_id, "cancelled by user")

        if cancel_token is not None:
            cancel_token.add_callback(send_cancel)
            if cancel_token.is_cancelled():
                state.canceled = True
                state.add_diagnostic(Diagnostic(severity="info", code="COMPILE_CANCELLED", message="compilation cancelled"))
                return _outcome_from_state(
                    state,
                    success=False,
                    exit_code=4,
                    backend=backend,
                    stdout_lines=stdout_lines,
                    stderr_lines=stderr_lines,
                )

        try:
            response = urllib.request.urlopen(request, timeout=timeout)
        except urllib.error.HTTPError as exc:
            err_body = b""
            try:
                err_body = exc.read()
            except Exception:
                pass
            text = err_body.decode("utf-8", errors="replace") if err_body else str(exc)
            diags = _diagnostics_from_error_body(text, exc.code)
            for diag in diags:
                _record_diagnostic(state, callbacks, diag)
            state.error_code = "HTTP_ERROR"
            state.error_message = f"bridge returned HTTP {exc.code}"
            return _outcome_from_state(
                state,
                success=False,
                exit_code=1,
                backend=backend,
                stdout_lines=stdout_lines,
                stderr_lines=stderr_lines,
            )
        except (socket.timeout, TimeoutError) as exc:
            raise TransportTimeoutError(f"bridge request timed out after {timeout}s") from exc
        except urllib.error.URLError as exc:
            reason = getattr(exc, "reason", exc)
            if isinstance(reason, (socket.timeout, TimeoutError)):
                raise TransportTimeoutError(f"bridge request timed out after {timeout}s") from exc
            raise TransportUnavailableError(f"cannot reach Studio compile bridge at {endpoint}: {reason}") from exc
        except OSError as exc:
            raise TransportUnavailableError(f"cannot reach Studio compile bridge at {endpoint}: {exc}") from exc

        try:
            content_type = ""
            try:
                content_type = (response.headers.get("Content-Type", "") or "").lower()
            except Exception:
                content_type = ""
            try:
                for kind, payload in _iter_http_frames(response, content_type, cancel_token):
                    if cancel_token is not None and cancel_token.is_cancelled():
                        state.canceled = True
                        break
                    if kind == "json":
                        _handle_frame(payload, state, callbacks)
                    else:
                        _handle_plain_line(payload, state, callbacks, stdout_lines, stream="http")
            except KeyboardInterrupt:
                state.canceled = True
                raise
            except (socket.timeout, TimeoutError) as exc:
                if cancel_token is not None and cancel_token.is_cancelled():
                    state.canceled = True
                else:
                    raise TransportTimeoutError(f"bridge stream timed out after {timeout}s") from exc
            except (ValueError, OSError):
                if cancel_token is not None and cancel_token.is_cancelled():
                    state.canceled = True
                else:
                    raise
        finally:
            try:
                response.close()
            except Exception:
                pass

        if cancel_token is not None and cancel_token.is_cancelled():
            state.canceled = True
        if state.canceled:
            state.add_diagnostic(Diagnostic(severity="info", code="COMPILE_CANCELLED", message="compilation cancelled"))
            return _outcome_from_state(
                state,
                success=False,
                exit_code=4,
                backend=backend,
                stdout_lines=stdout_lines,
                stderr_lines=stderr_lines,
            )

        if state.error_code:
            return _outcome_from_state(
                state,
                success=False,
                exit_code=1,
                backend=backend,
                stdout_lines=stdout_lines,
                stderr_lines=stderr_lines,
            )

        if state.result is None:
            diag = Diagnostic(
                severity="error",
                code="PROTOCOL_ERROR",
                message="bridge stream ended without a result frame",
            )
            _record_diagnostic(state, callbacks, diag)
            return _outcome_from_state(
                state,
                success=False,
                exit_code=1,
                backend=backend,
                stdout_lines=stdout_lines,
                stderr_lines=stderr_lines,
            )

        if state.result.get("status") not in (None, "ok"):
            payload = {"code": state.result.get("code", "COMPILE_ERROR"), "message": state.result.get("message", "compilation failed")}
            for diag in diagnostic_from_error_payload(payload):
                _record_diagnostic(state, callbacks, diag)
            return _outcome_from_state(
                state,
                success=False,
                exit_code=1,
                backend=backend,
                stdout_lines=stdout_lines,
                stderr_lines=stderr_lines,
            )

        result_backend = state.result.get("backend")
        if isinstance(result_backend, str) and result_backend:
            backend = result_backend
        return _outcome_from_state(
            state,
            success=True,
            exit_code=0,
            backend=backend,
            stdout_lines=stdout_lines,
            stderr_lines=stderr_lines,
        )


def _iter_http_frames(
    response: Any,
    content_type: str,
    cancel_token: Optional[CancelToken],
) -> Iterable[tuple[str, Any]]:
    """Yield ``("json", obj)`` or ``("line", text)`` from an HTTP response."""

    is_sse = "text/event-stream" in content_type
    is_ndjson = "ndjson" in content_type or "jsonlines" in content_type or "x-json" in content_type
    is_plain_json = "json" in content_type and not is_ndjson and not is_sse

    if is_sse:
        data_lines: list[str] = []

        def flush_sse() -> Iterable[tuple[str, Any]]:
            if not data_lines:
                return []
            raw = "\n".join(data_lines)
            data_lines.clear()
            try:
                obj = json.loads(raw)
            except ValueError:
                return [("line", raw)]
            if isinstance(obj, dict):
                return [("json", obj)]
            return [("line", raw)]

        for raw_line in response:
            if cancel_token is not None and cancel_token.is_cancelled():
                break
            line = raw_line.decode("utf-8", errors="replace") if isinstance(raw_line, bytes) else str(raw_line)
            line = line.rstrip("\r\n")
            if line == "":
                for item in flush_sse():
                    yield item
                continue
            if line.startswith(":"):
                continue
            if line.startswith("event:") or line.startswith("id:") or line.startswith("retry:"):
                continue
            if line.startswith("data:"):
                data_lines.append(line[5:].lstrip())
            else:
                data_lines.append(line)
        for item in flush_sse():
            yield item
        return

    if is_plain_json:
        chunks: list[str] = []
        for raw_line in response:
            if cancel_token is not None and cancel_token.is_cancelled():
                break
            chunks.append(raw_line.decode("utf-8", errors="replace") if isinstance(raw_line, bytes) else str(raw_line))
        if not chunks:
            return
        text = "".join(chunks)
        try:
            obj = json.loads(text)
        except ValueError:
            for line in text.splitlines():
                yield ("line", line)
            return
        if isinstance(obj, list):
            for item in obj:
                if isinstance(item, dict):
                    yield ("json", item)
        elif isinstance(obj, dict):
            yield ("json", obj)
        return

    # NDJSON / unknown content type: one JSON object per line, tolerant of
    # pretty-printed or plain-text fallbacks.
    buffered: list[str] = []
    for raw_line in response:
        if cancel_token is not None and cancel_token.is_cancelled():
            break
        line = raw_line.decode("utf-8", errors="replace") if isinstance(raw_line, bytes) else str(raw_line)
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("data:"):
            stripped = stripped[5:].strip()
        if stripped.startswith("event:") or stripped.startswith(":"):
            continue
        try:
            obj = json.loads(stripped)
        except ValueError:
            if stripped.startswith("{"):
                buffered.append(stripped)
            else:
                yield ("line", line)
            continue
        if buffered:
            for pending in buffered:
                yield ("line", pending)
            buffered.clear()
        if isinstance(obj, dict):
            yield ("json", obj)
    if buffered:
        try:
            obj = json.loads("\n".join(buffered))
        except ValueError:
            for pending in buffered:
                yield ("line", pending)
        else:
            if isinstance(obj, dict):
                yield ("json", obj)


def _diagnostics_from_error_body(text: str, status: int) -> list[Diagnostic]:
    diags: list[Diagnostic] = []
    if text:
        try:
            parsed = json.loads(text)
        except ValueError:
            parsed = None
        if isinstance(parsed, dict):
            payload = parsed.get("error") if isinstance(parsed.get("error"), dict) else parsed
            diags.extend(diagnostic_from_error_payload(payload, default_code=f"HTTP_{status}"))
        else:
            diags.extend(parse_diagnostics_text(text))
    if not diags:
        snippet = text.strip().splitlines()[-1][:300] if text.strip() else ""
        diags.append(
            Diagnostic(
                severity="error",
                code=f"HTTP_{status}",
                message=f"bridge returned HTTP {status}" + (f": {snippet}" if snippet else ""),
            )
        )
    return diags


def _post_cancel(url: str, job_id: str, reason: str) -> None:
    payload = json.dumps({"type": "cancel", "jobId": job_id, "reason": reason}).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=payload,
        method="POST",
        headers={"Content-Type": "application/json", "User-Agent": "qwan-cli-compile/1"},
    )
    try:
        with urllib.request.urlopen(request, timeout=1.0) as resp:
            try:
                resp.read(256)
            except Exception:
                pass
    except Exception:
        # Best-effort only: the transport already closed the response stream.
        pass


# ---------------------------------------------------------------------------
# Selection
# ---------------------------------------------------------------------------


def select_transport(options: CompileOptions) -> CommandTransport | HttpTransport:
    requested = (options.transport or "auto").strip().lower()
    if requested == "command":
        return CommandTransport(display=options.command)
    if requested == "http":
        return HttpTransport(options.endpoint)
    if requested == "auto":
        if options.command:
            return CommandTransport(display=options.command)
        endpoint_env = os.environ.get("QWAN_COMPILE_ENDPOINT")
        if options.endpoint or endpoint_env:
            return HttpTransport(options.endpoint or endpoint_env)
        if os.environ.get("QWAN_COMPILE_BIN") or os.environ.get("QWAN_COMPILE_CMD"):
            return CommandTransport()
        if discover_native_compiler() is not None:
            return CommandTransport()
        raise TransportUnavailableError(
            "no compile transport available: qwan-compile was not found and no bridge endpoint is configured; "
            "use --compile-cmd <cmd> or --transport http --endpoint <url>"
        )
    raise TransportUnavailableError(
        f"unknown transport {options.transport!r}; expected auto, command, or http"
    )
