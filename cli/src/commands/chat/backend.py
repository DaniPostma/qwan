"""Backend adapter interface for the QWAN chat REPL.

Two adapters ship here:

* :class:`StdioJsonlBackend` drives a local native runtime over stdin/stdout
  using newline-delimited JSON (JSONL).  It never uses a shell and never talks
  to a network or hosted service.
* :class:`LocalEchoBackend` is a deterministic, self-contained fallback used
  when no native runtime is configured or available.  Every surface (toolbar,
  banner and response body) labels it clearly as a demo backend.

Any other local runtime can implement :class:`BackendAdapter` and be passed to
:class:`~commands.chat.engine.ChatEngine`.
"""

from __future__ import annotations

import hashlib
import json
import os
import queue
import shlex
import shutil
import subprocess
import threading
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Optional, Sequence

from .types import (
    ChatConfig,
    DEFAULT_MODEL,
    GenerationStats,
    Message,
    estimate_tokens,
)

try:  # pragma: no cover - import guard is trivial
    from typing import Protocol
except ImportError:  # pragma: no cover
    Protocol = object  # type: ignore[assignment]


MODEL_SUGGESTIONS = ("qwan-local", "qwan-tiny", "qwan-small", "qwan-base")
DEMO_BANNER = "DEMO BACKEND — deterministic local echo (no native QWAN runtime in use)"
STDIO_PROTOCOL = "qwan-chat-jsonl/1"


@dataclass
class BackendChunk:
    """One event produced by a streaming backend."""

    text: str = ""
    done: bool = False
    error: Optional[str] = None
    stats: Optional[GenerationStats] = None

    @classmethod
    def delta(cls, text: str) -> "BackendChunk":
        return cls(text=text)

    @classmethod
    def finish(cls, stats: Optional[GenerationStats] = None) -> "BackendChunk":
        return cls(done=True, stats=stats)

    @classmethod
    def fail(cls, message: str) -> "BackendChunk":
        return cls(done=True, error=message)


class BackendUnavailable(RuntimeError):
    """Raised when a configured native backend cannot be started."""


class BackendAdapter(ABC):
    """Interface implemented by every chat backend."""

    name: str = "backend"
    label: str = "backend"
    is_demo: bool = False
    model: str = DEFAULT_MODEL

    @abstractmethod
    def stream(
        self,
        messages: Sequence[Message],
        *,
        system: str = "",
        model: Optional[str] = None,
        mode: str = "chat",
        temperature: float = 0.7,
        max_tokens: int = 1024,
    ) -> Iterator[BackendChunk]:
        """Yield streaming chunks for one assistant turn."""

    def cancel(self) -> None:
        """Best-effort cancellation of an in-flight request."""

    def close(self) -> None:
        """Release resources.  Safe to call multiple times."""

    def describe(self) -> str:
        return self.label


class LocalEchoBackend(BackendAdapter):
    """Deterministic local demo backend.

    This is intentionally not a language model.  It exists so the REPL,
    streaming renderer, sessions and slash commands work end-to-end without a
    native runtime, and it is always clearly labelled as a demo.
    """

    name = "echo"
    label = "echo-demo"

    def __init__(
        self,
        model: str = DEFAULT_MODEL,
        *,
        delay_s: float = 0.0,
        token_stream: bool = True,
    ) -> None:
        self.model = model or DEFAULT_MODEL
        self.is_demo = True
        self.delay_s = max(0.0, float(delay_s or 0.0))
        self.token_stream = bool(token_stream)
        self._cancelled = False

    def describe(self) -> str:
        return f"{self.label} (demo)"

    def cancel(self) -> None:
        self._cancelled = True

    def _prompt_text(self, messages: Sequence[Message]) -> str:
        for message in reversed(messages):
            if message.role == "user":
                return message.content.strip()
        return ""

    def _compose(self, prompt: str, mode: str, system: str) -> str:
        digest = hashlib.sha256(prompt.encode("utf-8")).hexdigest()
        pick = int(digest[:8], 16)
        snippet = " ".join(prompt.split())
        if len(snippet) > 160:
            snippet = snippet[:157].rstrip() + "..."
        if not snippet:
            snippet = "(empty prompt)"
        first_line = f"> **{DEMO_BANNER}**"
        lowered = prompt.lower()
        wants_code = (
            mode == "code"
            or "```" in prompt
            or any(k in lowered for k in ("code", "python", "function", "script", "example"))
        )
        if mode == "concise":
            return (
                f"{first_line}\n\n"
                f"Demo reply ({pick % 1000:03d}): received \"{snippet}\". "
                "No native model was invoked; configure a local runtime to get real output."
            )
        if wants_code:
            lines = [
                first_line,
                "",
                f"Demo reply ({pick % 1000:03d}) for `{snippet}` — a deterministic local sample:",
                "",
                "```python",
                "def qwan_demo(prompt: str) -> str:",
                "    \"\"\"Return a deterministic local echo (DEMO ONLY).\"\"\"",
                "    tokens = prompt.split()",
                "    return \" \".join(reversed(tokens))",
                "",
                "if __name__ == \"__main__\":",
                "    print(qwan_demo(\"hello qwan\"))",
                "```",
                "",
                "This is sample code from the demo backend; no real inference ran.",
            ]
            return "\n".join(lines)
        if mode == "explain" or lowered.startswith(("explain", "what is", "how does", "why ")):
            lines = [
                first_line,
                "",
                f"**Demo explanation** for \"{snippet}\" (seed {pick % 1000:03d}):",
                "",
                "1. The QWAN CLI accepted your prompt locally.",
                "2. No native runtime was attached, so the deterministic echo backend replied.",
                "3. Attach a local runtime with `--backend stdio --runtime <command>` for real model output.",
                "",
                "Nothing left the machine and no model weights were loaded.",
            ]
            return "\n".join(lines)
        if pick % 3 == 0:
            body = (
                f"Demo reply ({pick % 1000:03d}) — I received: \"{snippet}\"\n\n"
                "- This response comes from the built-in **local echo/demo backend**.\n"
                "- It is deterministic and does not run a neural model.\n"
                "- Start a native local runtime to replace it; the REPL, sessions and slash commands are otherwise fully functional."
            )
        elif pick % 3 == 1:
            body = (
                f"Demo reply ({pick % 1000:03d}) for \"{snippet}\":\n\n"
                "```text\n"
                f"{snippet}\n"
                "```\n\n"
                "No native runtime is attached, so this is a labelled local demo response."
            )
        else:
            body = (
                f"**Demo reply** ({pick % 1000:03d})\n\n"
                f"Echoing your prompt locally: `{snippet}`.\n\n"
                "> This is the deterministic demo backend. Configure a local QWAN runtime for real generation."
            )
        return f"{first_line}\n\n{body}"

    def _chunks(self, text: str) -> Iterable[str]:
        if not self.token_stream:
            yield text
            return
        # Split into word-sized deltas while preserving whitespace/newlines.
        buffer = ""
        for ch in text:
            buffer += ch
            if ch.isspace():
                yield buffer
                buffer = ""
            elif len(buffer) >= 12:
                yield buffer
                buffer = ""
        if buffer:
            yield buffer

    def stream(
        self,
        messages: Sequence[Message],
        *,
        system: str = "",
        model: Optional[str] = None,
        mode: str = "chat",
        temperature: float = 0.7,
        max_tokens: int = 1024,
    ) -> Iterator[BackendChunk]:
        self._cancelled = False
        prompt = self._prompt_text(messages)
        started = time.perf_counter()
        prompt_tokens = estimate_tokens(system) + sum(
            estimate_tokens(m.content) for m in messages
        )
        text = self._compose(prompt, mode, system)
        emitted: List[str] = []
        try:
            for piece in self._chunks(text):
                if self._cancelled:
                    break
                emitted.append(piece)
                if self.delay_s:
                    time.sleep(self.delay_s)
                yield BackendChunk.delta(piece)
        finally:
            pass
        produced = "".join(emitted)
        # Derive an honest estimate/count for telemetry.
        completion_tokens = estimate_tokens(produced) if produced else 0
        stats = GenerationStats(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            duration_s=max(0.0, time.perf_counter() - started),
            backend=self.name,
            model=model or self.model,
            demo=True,
            cancelled=self._cancelled,
        )
        yield BackendChunk.finish(stats)


class StdioJsonlBackend(BackendAdapter):
    """Spawn a local runtime command and exchange JSONL over stdio.

    Request written to the child's stdin (single line JSON)::

        {"protocol": "qwan-chat-jsonl/1", "type": "chat", "model": "...",
         "system": "...", "mode": "chat", "temperature": 0.7,
         "max_tokens": 1024,
         "messages": [{"role": "user", "content": "..."}]}

    The child replies with one JSON object per line.  Recognised frames::

        {"type": "delta", "text": "..."}          # or "token"/"content"
        {"type": "stats", "prompt_tokens": 12, "completion_tokens": 34,
         "tokens_per_second": 56.7, "duration_s": 0.6}
        {"type": "done"}                          # optional
        {"type": "error", "message": "..."}

    Plain non-JSON lines are tolerated and treated as text deltas.  A child
    that exits cleanly after emitting text is treated as a completed turn.
    """

    name = "stdio"
    protocol = STDIO_PROTOCOL

    def __init__(
        self,
        command: Sequence[str],
        *,
        model: str = DEFAULT_MODEL,
        timeout_s: float = 120.0,
        env: Optional[Dict[str, str]] = None,
        cwd: Optional[str] = None,
    ) -> None:
        if not command:
            raise BackendUnavailable("empty runtime command")
        self.command = [str(part) for part in command]
        self.model = model or DEFAULT_MODEL
        self.is_demo = False
        self.timeout_s = max(1.0, float(timeout_s or 120.0))
        self.env = env
        self.cwd = cwd
        self._lock = threading.Lock()
        self._process: Optional[subprocess.Popen[str]] = None
        self._cancelled = False

    @property
    def label(self) -> str:  # type: ignore[override]
        return f"stdio:{Path(self.command[0]).name}"

    def describe(self) -> str:
        return f"stdio ({' '.join(self.command)})"

    def close(self) -> None:
        self.cancel()

    def cancel(self) -> None:
        self._cancelled = True
        with self._lock:
            proc = self._process
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass

    @staticmethod
    def command_available(command: Sequence[str]) -> bool:
        if not command:
            return False
        exe = command[0]
        if os.path.sep in exe or (os.path.altsep and os.path.altsep in exe):
            return Path(exe).is_file() and os.access(exe, os.X_OK)
        return shutil.which(exe) is not None

    def _reader(
        self, stream: Any, out: "queue.Queue[Optional[str]]"
    ) -> None:
        try:
            for line in iter(stream.readline, ""):
                out.put(line)
        except (OSError, ValueError):
            pass
        finally:
            try:
                stream.close()
            except (OSError, ValueError):
                pass
            out.put(None)

    def stream(
        self,
        messages: Sequence[Message],
        *,
        system: str = "",
        model: Optional[str] = None,
        mode: str = "chat",
        temperature: float = 0.7,
        max_tokens: int = 1024,
    ) -> Iterator[BackendChunk]:
        self._cancelled = False
        started = time.perf_counter()
        request = {
            "protocol": self.protocol,
            "type": "chat",
            "model": model or self.model,
            "system": system,
            "mode": mode,
            "temperature": float(temperature),
            "max_tokens": int(max_tokens),
            "messages": [
                {"role": m.role, "content": m.content} for m in messages
            ],
        }
        env = dict(os.environ)
        env.setdefault("QWAN_CHAT_PROTOCOL", self.protocol)
        if self.env:
            env.update(self.env)
        try:
            proc = subprocess.Popen(
                self.command,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                shell=False,
                env=env,
                cwd=self.cwd,
            )
        except OSError as exc:
            yield BackendChunk.fail(f"failed to start local runtime: {exc}")
            return
        with self._lock:
            self._process = proc
        if self._cancelled:
            self.cancel()

        lines: "queue.Queue[Optional[str]]" = queue.Queue()
        err_chunks: List[str] = []

        def drain_stderr() -> None:
            try:
                assert proc.stderr is not None
                data = proc.stderr.read()
                if data:
                    err_chunks.append(data.strip())
            except (OSError, ValueError):
                pass

        t_out = threading.Thread(target=self._reader, args=(proc.stdout, lines), daemon=True)
        t_err = threading.Thread(target=drain_stderr, daemon=True)
        t_out.start()
        t_err.start()

        try:
            assert proc.stdin is not None
            proc.stdin.write(json.dumps(request, ensure_ascii=False) + "\n")
            proc.stdin.flush()
            proc.stdin.close()
        except (OSError, ValueError) as exc:
            self.cancel()
            yield BackendChunk.fail(f"failed to send request to runtime: {exc}")
            self._reap(proc)
            return

        prompt_tokens = estimate_tokens(system) + sum(
            estimate_tokens(m.content) for m in messages
        )
        collected: List[str] = []
        stats: Optional[GenerationStats] = None
        saw_done = False
        deadline = started + self.timeout_s
        error: Optional[str] = None
        try:
            while True:
                if self._cancelled:
                    break
                remaining = deadline - time.perf_counter()
                if remaining <= 0:
                    error = f"runtime timed out after {self.timeout_s:.1f}s"
                    self.cancel()
                    break
                try:
                    line = lines.get(timeout=min(0.2, remaining))
                except queue.Empty:
                    continue
                if line is None:
                    break
                raw = line.strip()
                if not raw:
                    continue
                if not raw.startswith("{"):
                    collected.append(line)
                    yield BackendChunk.delta(line)
                    continue
                try:
                    frame = json.loads(raw)
                except json.JSONDecodeError:
                    collected.append(line)
                    yield BackendChunk.delta(line)
                    continue
                if not isinstance(frame, dict):
                    continue
                kind = str(frame.get("type") or frame.get("event") or "delta")
                if kind in ("delta", "token", "content", "text", "chunk"):
                    text = frame.get("text", frame.get("content", frame.get("delta", "")))
                    if text:
                        text = str(text)
                        collected.append(text)
                        yield BackendChunk.delta(text)
                elif kind in ("stats", "usage", "metrics"):
                    stats = GenerationStats(
                        prompt_tokens=int(frame.get("prompt_tokens") or prompt_tokens),
                        completion_tokens=int(frame.get("completion_tokens") or 0),
                        duration_s=float(
                            frame.get("duration_s")
                            or frame.get("elapsed_s")
                            or (time.perf_counter() - started)
                        ),
                        backend=self.name,
                        model=str(frame.get("model") or model or self.model),
                        demo=False,
                    )
                elif kind == "error":
                    err_value = frame.get("error")
                    if isinstance(err_value, dict):
                        err_text = err_value.get("message")
                    elif err_value:
                        err_text = err_value
                    else:
                        err_text = None
                    error = str(frame.get("message") or err_text or "runtime error")
                    break
                elif kind in ("done", "end", "finish", "completed"):
                    saw_done = True
                    if isinstance(frame.get("stats"), dict):
                        st = frame["stats"]
                        stats = GenerationStats(
                            prompt_tokens=int(st.get("prompt_tokens") or prompt_tokens),
                            completion_tokens=int(st.get("completion_tokens") or 0),
                            duration_s=float(st.get("duration_s") or (time.perf_counter() - started)),
                            backend=self.name,
                            model=str(st.get("model") or model or self.model),
                            demo=False,
                        )
                    break
                # Unknown frame types are ignored for forward compatibility.
        finally:
            if self._cancelled or proc.poll() is None:
                self._terminate(proc)
            self._reap(proc)
            t_err.join(timeout=0.3)
            with self._lock:
                self._process = None

        duration = max(0.0, time.perf_counter() - started)
        if error is None and not collected and err_chunks:
            error = "runtime exited without output: " + err_chunks[0][:400]
        if stats is None:
            produced = "".join(collected)
            stats = GenerationStats(
                prompt_tokens=prompt_tokens,
                completion_tokens=estimate_tokens(produced) if produced else 0,
                duration_s=duration,
                backend=self.name,
                model=model or self.model,
                demo=False,
                cancelled=self._cancelled,
            )
        stats.cancelled = self._cancelled
        if error and not error.startswith("runtime timed out"):
            yield BackendChunk.fail(error)
            return
        if error:
            yield BackendChunk.fail(error)
            return
        if not saw_done and not collected and err_chunks:
            yield BackendChunk.fail(err_chunks[0][:400])
            return
        yield BackendChunk.finish(stats)

    @staticmethod
    def _terminate(proc: subprocess.Popen[str]) -> None:
        if proc.poll() is not None:
            return
        try:
            proc.terminate()
            proc.wait(timeout=1.5)
        except (OSError, subprocess.TimeoutExpired):
            try:
                proc.kill()
            except OSError:
                pass

    @staticmethod
    def _reap(proc: subprocess.Popen[str]) -> None:
        try:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=1.0)
        except (OSError, subprocess.TimeoutExpired):
            try:
                proc.kill()
            except OSError:
                pass
        for stream in (proc.stdout, proc.stderr, proc.stdin):
            try:
                if stream is not None and not stream.closed:
                    stream.close()
            except (OSError, ValueError):
                pass


@dataclass
class ResolvedBackend:
    backend: BackendAdapter
    kind: str
    notice: Optional[str] = None

    @property
    def is_demo(self) -> bool:
        return bool(self.backend.is_demo)


def parse_runtime_command(value: Optional[str]) -> Optional[List[str]]:
    """Parse a runtime command string or JSON argv list."""
    if not value:
        return None
    value = value.strip()
    if not value:
        return None
    if value.startswith("["):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            parsed = None
        if isinstance(parsed, list) and all(isinstance(x, str) for x in parsed) and parsed:
            return parsed
    try:
        parts = shlex.split(value)
    except ValueError:
        parts = value.split()
    return parts or None


def configured_runtime(config: ChatConfig) -> Optional[List[str]]:
    if config.runtime_command:
        return list(config.runtime_command)
    env_cmd = os.environ.get("QWAN_CHAT_RUNTIME") or os.environ.get("QWAN_CHAT_BACKEND_CMD")
    parsed = parse_runtime_command(env_cmd)
    return parsed


def detect_runtime() -> Optional[List[str]]:
    """Look for a native local QWAN chat runtime on PATH."""
    for candidate in ("qwan-runtime-chat", "qwan-runtime", "qwan-rt"):
        found = shutil.which(candidate)
        if found:
            return [found]
    return None


def resolve_backend(config: ChatConfig) -> ResolvedBackend:
    """Select a backend according to config, falling back to labelled demo.

    * ``echo`` always selects the deterministic demo backend.
    * ``stdio`` requires a runtime command (config or ``QWAN_CHAT_RUNTIME``)
      that exists; otherwise it falls back to demo with an explicit notice.
    * ``auto`` uses a configured/detected native runtime when present, else
      the deterministic demo backend.
    """
    model = config.normalized_model()
    kind = (config.backend_kind or "auto").lower()
    notice: Optional[str] = None
    if kind == "echo":
        return ResolvedBackend(
            LocalEchoBackend(
                model,
                delay_s=config.demo_delay_s,
                token_stream=config.token_stream,
            ),
            "echo",
            None,
        )
    command: Optional[List[str]] = None
    if kind == "stdio":
        command = configured_runtime(config)
        if not command:
            notice = (
                "stdio backend requested but no runtime command was configured "
                "(use --runtime or QWAN_CHAT_RUNTIME); using the labelled demo backend."
            )
    elif kind == "auto":
        command = configured_runtime(config)
        if command is None:
            command = detect_runtime()
    else:
        notice = f"unknown backend kind {kind!r}; using the labelled demo backend."

    if command and StdioJsonlBackend.command_available(command):
        try:
            backend = StdioJsonlBackend(
                command,
                model=model,
                timeout_s=config.timeout_s,
            )
            return ResolvedBackend(backend, "stdio", notice)
        except BackendUnavailable as exc:
            notice = f"{exc}; using the labelled demo backend."
    elif command:
        notice = (
            f"native runtime command not found: {' '.join(command)}; "
            "using the labelled demo backend."
        )

    return ResolvedBackend(
        LocalEchoBackend(
            model,
            delay_s=config.demo_delay_s,
            token_stream=config.token_stream,
        ),
        "echo",
        notice,
    )
