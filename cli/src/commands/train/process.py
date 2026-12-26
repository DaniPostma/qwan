"""Process launcher, subprocess abstraction, and signal handling for training.

The native training executable is the self-based C++ ``qwan-train`` binary
(``src/train``) or any compatible executable passed via ``--runner`` /
``$QWAN_TRAIN_BIN``.  The launcher is abstracted behind ``ProcessLauncher`` so
tests, the A18 TUI, or embedders can inject an in-memory/fake process without
touching signal handling or log parsing.
"""

from __future__ import annotations

import os
import queue
import shutil
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from .checkpoints import RunHistoryWriter
from .config import TrainConfig
from .errors import (
    ExitCode,
    LaunchError,
    RuntimeFailure,
    TrainError,
    map_returncode,
    signal_exit_code,
)
from .log_parser import LogParser, TrainEvent

EventCallback = Callable[[TrainEvent], None]


def runner_arguments_for(config: TrainConfig, executable: str = "qwan-train", *, include_executable: bool = True) -> List[str]:
    args = config.runner_arguments()
    if include_executable:
        return [executable, *args]
    return list(args)


def _is_executable_file(path: Path) -> bool:
    try:
        return path.is_file() and (os.name == "nt" or os.access(str(path), os.X_OK))
    except OSError:
        return False


def _resolve_candidate(candidate: str) -> Optional[str]:
    if not candidate:
        return None
    expanded = os.path.expanduser(candidate)
    has_sep = os.sep in expanded or (os.altsep is not None and os.altsep in expanded)
    path = Path(expanded)
    if has_sep or path.suffix.lower() in (".exe", ".cmd", ".bat"):
        if _is_executable_file(path):
            try:
                return str(path.resolve())
            except OSError:
                return str(path)
        found = shutil.which(expanded)
        return found
    return shutil.which(expanded)


def _repo_root_guess() -> Optional[Path]:
    # .../cli/src/commands/train/process.py -> repository root is 4 levels up
    # from cli/src (train -> commands -> src -> cli -> repo).
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "src" / "train").is_dir() and (parent / "CMakeLists.txt").exists():
            return parent
    return None


def find_train_executable(
    config: Optional[TrainConfig] = None,
    *,
    environ: Optional[Dict[str, str]] = None,
    cwd: Optional[str] = None,
    autodiscover: bool = True,
) -> Optional[str]:
    """Locate the native qwan-train executable.

    Order: ``--runner`` / config.runner, ``$QWAN_TRAIN_BIN``, repository build
    directories, then ``$PATH``.  Returns ``None`` when nothing is found.
    """

    env = os.environ if environ is None else environ
    explicit: List[str] = []
    if config is not None and config.runner:
        explicit.append(config.runner)
    env_bin = env.get("QWAN_TRAIN_BIN")
    if env_bin:
        explicit.append(env_bin)
    for candidate in explicit:
        found = _resolve_candidate(candidate)
        if found:
            return found
        # Explicit paths that do not exist should not silently fall through to
        # a different binary; report as unresolved.
        if os.sep in candidate or Path(candidate).suffix.lower() in (".exe", ".cmd", ".bat"):
            return None
        # A bare explicit name not on PATH also should not resolve elsewhere.
        return None

    if autodiscover:
        search_roots: List[Path] = []
        cwd_path = Path(cwd or os.getcwd()).expanduser()
        search_roots.append(cwd_path)
        repo = _repo_root_guess()
        if repo is not None and repo not in search_roots:
            search_roots.append(repo)
        rel_candidates = (
            Path("build") / "qwan-train",
            Path("build") / "bin" / "qwan-train",
            Path("build") / "train" / "qwan-train",
            Path("build") / "Release" / "qwan-train",
            Path("build") / "Debug" / "qwan-train",
            Path("bin") / "qwan-train",
        )
        for root in search_roots:
            for rel in rel_candidates:
                candidate = root / rel
                if _is_executable_file(candidate):
                    try:
                        return str(candidate.resolve())
                    except OSError:
                        return str(candidate)
        found = shutil.which("qwan-train")
        if found:
            return found
    return None


@dataclass
class RunnerSpec:
    executable: str
    argv: List[str]
    env: Dict[str, str]
    cwd: Optional[str] = None
    log_format: Optional[str] = None

    @property
    def command(self) -> str:
        return " ".join(self.argv)


def build_runner_spec(
    config: TrainConfig,
    executable: Optional[str] = None,
    *,
    environ: Optional[Dict[str, str]] = None,
    cwd: Optional[str] = None,
) -> RunnerSpec:
    env = dict(os.environ if environ is None else environ)
    exe = executable or find_train_executable(config, environ=env, cwd=cwd)
    if not exe:
        configured = config.runner or env.get("QWAN_TRAIN_BIN")
        if configured:
            message = f"configured training runner not found or not executable: {configured}"
        else:
            message = (
                "native qwan-train executable not found; build the self-based C++ trainer "
                "(build/qwan-train) or pass --runner PATH / set QWAN_TRAIN_BIN"
            )
        raise LaunchError(message, details={"runner": configured or "qwan-train"})
    argv = runner_arguments_for(config, exe, include_executable=True)
    env["PYTHONUNBUFFERED"] = "1"
    env["QWAN_TRAIN_LOG_FORMAT"] = config.log_format
    return RunnerSpec(
        executable=exe,
        argv=argv,
        env=env,
        cwd=cwd,
        log_format=config.log_format,
    )


# ----------------------------------------------------------------------
# Process abstraction
# ----------------------------------------------------------------------
class ProcessHandle:
    """Minimal process interface used by the training session."""

    pid: int = 0

    def poll(self) -> Optional[int]:  # pragma: no cover - interface
        raise NotImplementedError

    def wait(self, timeout: Optional[float] = None) -> int:  # pragma: no cover
        raise NotImplementedError

    def send_signal(self, sig: int) -> None:  # pragma: no cover
        raise NotImplementedError

    def terminate(self) -> None:
        self.send_signal(getattr(signal, "SIGTERM", 15))

    def kill(self) -> None:
        self.send_signal(getattr(signal, "SIGKILL", 9))

    @property
    def stdout(self) -> Any:
        return None

    @property
    def stderr(self) -> Any:
        return None

    def close(self) -> None:
        pass


class SubprocessHandle(ProcessHandle):
    def __init__(self, proc: "subprocess.Popen[str]") -> None:
        self._proc = proc
        self.pid = proc.pid
        self.posix_new_session = False

    def poll(self) -> Optional[int]:
        return self._proc.poll()

    def wait(self, timeout: Optional[float] = None) -> int:
        return self._proc.wait(timeout=timeout)

    def send_signal(self, sig: int) -> None:
        if os.name != "nt":
            try:
                pgid = os.getpgid(self._proc.pid)
                if pgid == self._proc.pid and self.posix_new_session:
                    os.killpg(pgid, sig)
                    return
            except (OSError, ProcessLookupError):
                pass
        try:
            self._proc.send_signal(sig)
        except ProcessLookupError:
            pass
        except OSError:
            if sig == getattr(signal, "SIGKILL", 9):
                try:
                    self._proc.kill()
                except OSError:
                    pass

    @property
    def stdout(self) -> Any:
        return self._proc.stdout

    @property
    def stderr(self) -> Any:
        return self._proc.stderr

    def close(self) -> None:
        for stream in (self._proc.stdout, self._proc.stderr):
            if stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass


class ProcessLauncher:
    """Factory for process handles; overridable for tests and embedding."""

    def launch(self, spec: RunnerSpec, *, stdin: Any = None) -> ProcessHandle:  # pragma: no cover
        raise NotImplementedError


class SubprocessLauncher(ProcessLauncher):
    def launch(self, spec: RunnerSpec, *, stdin: Any = None) -> ProcessHandle:
        kwargs: Dict[str, Any] = {
            "args": spec.argv,
            "stdin": subprocess.DEVNULL if stdin is None else stdin,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "bufsize": 1,
            "env": spec.env,
            "cwd": spec.cwd,
        }
        if os.name == "nt":
            creationflags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            if creationflags:
                kwargs["creationflags"] = creationflags
        else:
            kwargs["start_new_session"] = True
        try:
            proc = subprocess.Popen(**kwargs)  # type: ignore[arg-type]
        except FileNotFoundError as exc:
            raise LaunchError(f"training executable not found: {spec.executable}") from exc
        except PermissionError as exc:
            raise LaunchError(f"training executable is not executable: {spec.executable}") from exc
        except OSError as exc:
            raise LaunchError(f"failed to launch training process: {exc}") from exc
        handle = SubprocessHandle(proc)
        handle.posix_new_session = os.name != "nt"
        return handle


# ----------------------------------------------------------------------
# Signal handling
# ----------------------------------------------------------------------
class SignalManager:
    """Install temporary SIGINT/SIGTERM handlers that forward to the child.

    Handlers are only installed on the main thread; in non-main contexts the
    session relies on KeyboardInterrupt handling instead.  Previous handlers
    are always restored.
    """

    def __init__(self, on_signal: Callable[[int], None]) -> None:
        self.on_signal = on_signal
        self.signals: List[int] = []
        self._installed = False
        self._previous: Dict[int, Any] = {}
        self._lock = threading.Lock()

    def _handler(self, signum: int, frame: Any) -> None:
        with self._lock:
            self.signals.append(signum)
        try:
            self.on_signal(signum)
        except Exception:
            pass

    def install(self) -> bool:
        if threading.current_thread() is not threading.main_thread():
            return False
        names = ["SIGINT", "SIGTERM"]
        if hasattr(signal, "SIGBREAK"):
            names.append("SIGBREAK")
        for name in names:
            sig = getattr(signal, name, None)
            if sig is None:
                continue
            try:
                self._previous[sig] = signal.getsignal(sig)
                signal.signal(sig, self._handler)
                self._installed = True
            except (ValueError, OSError):
                continue
        return self._installed

    def restore(self) -> None:
        if not self._installed:
            return
        for sig, previous in self._previous.items():
            try:
                signal.signal(sig, previous)
            except (ValueError, OSError):
                pass
        self._previous.clear()
        self._installed = False

    def __enter__(self) -> "SignalManager":
        self.install()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.restore()


# ----------------------------------------------------------------------
# Process execution
# ----------------------------------------------------------------------
@dataclass
class ProcessResult:
    returncode: int
    exit_code: ExitCode
    duration: float
    command: List[str]
    run_id: Optional[str] = None
    interrupted: bool = False
    signal_received: Optional[int] = None
    cancelled: bool = False
    started_at: float = 0.0
    finished_at: float = 0.0
    events: int = 0
    errors: List[str] = field(default_factory=list)
    parser_errors: int = 0
    last_event: Optional[TrainEvent] = None
    error_message: Optional[str] = None

    @property
    def ok(self) -> bool:
        return self.exit_code == ExitCode.SUCCESS and not self.interrupted

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {
            "returncode": self.returncode,
            "exit_code": int(self.exit_code),
            "ok": bool(self.ok),
            "duration": self.duration,
            "command": list(self.command),
            "interrupted": self.interrupted,
            "cancelled": self.cancelled,
            "events": self.events,
        }
        if self.run_id:
            out["run_id"] = self.run_id
        if self.signal_received is not None:
            out["signal"] = self.signal_received
        if self.error_message:
            out["error"] = self.error_message
        if self.errors:
            out["errors"] = list(self.errors)
        return out


class TrainRunner:
    """Interface implemented by subprocess and in-process training runners."""

    name: str = "base"

    def run(
        self,
        config: TrainConfig,
        on_event: Optional[EventCallback] = None,
        *,
        history_writer: Optional[RunHistoryWriter] = None,
        environ: Optional[Dict[str, str]] = None,
        cwd: Optional[str] = None,
        stdin: Any = None,
    ) -> ProcessResult:  # pragma: no cover - interface
        raise NotImplementedError


class SubprocessTrainRunner(TrainRunner):
    """Run the native ``qwan-train`` executable and stream parsed events."""

    name = "subprocess"

    def __init__(
        self,
        launcher: Optional[ProcessLauncher] = None,
        *,
        executable: Optional[str] = None,
        poll_interval: float = 0.05,
    ) -> None:
        self.launcher = launcher or SubprocessLauncher()
        self.executable = executable
        self.poll_interval = poll_interval

    def prepare(
        self,
        config: TrainConfig,
        *,
        environ: Optional[Dict[str, str]] = None,
        cwd: Optional[str] = None,
    ) -> RunnerSpec:
        return build_runner_spec(config, self.executable, environ=environ, cwd=cwd)

    def run(
        self,
        config: TrainConfig,
        on_event: Optional[EventCallback] = None,
        *,
        history_writer: Optional[RunHistoryWriter] = None,
        environ: Optional[Dict[str, str]] = None,
        cwd: Optional[str] = None,
        stdin: Any = None,
    ) -> ProcessResult:
        spec = self.prepare(config, environ=environ, cwd=cwd)
        return run_process(
            spec,
            config,
            on_event,
            launcher=self.launcher,
            history_writer=history_writer,
            stdin=stdin,
            cwd=cwd,
            poll_interval=self.poll_interval,
        )


class CallableTrainRunner(TrainRunner):
    """Adapter for an in-process native binding or test double.

    The callable receives ``(config, emit_event)`` and returns either an int
    return code or a mapping with ``returncode``/``exit_code``/``message``.
    It is useful for embedding native C++ bindings without a subprocess while
    keeping the same event/log contract.
    """

    name = "callable"

    def __init__(self, fn: Callable[[TrainConfig, EventCallback], Any]) -> None:
        self.fn = fn

    def run(
        self,
        config: TrainConfig,
        on_event: Optional[EventCallback] = None,
        *,
        history_writer: Optional[RunHistoryWriter] = None,
        environ: Optional[Dict[str, str]] = None,
        cwd: Optional[str] = None,
        stdin: Any = None,
    ) -> ProcessResult:
        parser = LogParser()
        events_count = 0
        last_event: Optional[TrainEvent] = None
        errors: List[str] = []

        def emit_event(event: TrainEvent) -> None:
            nonlocal events_count, last_event
            events_count += 1
            last_event = event
            if history_writer is not None:
                history_writer.record_event(event)
            if on_event is not None:
                try:
                    on_event(event)
                except Exception as exc:  # renderer failures must not abort
                    errors.append(f"event callback failed: {exc}")

        def emit_line(line: str, stream: str = "stdout") -> TrainEvent:
            event = parser.parse_line(line, stream)
            emit_event(event)
            return event

        started = time.time()
        started_wall = time.monotonic()
        returncode = 0
        message: Optional[str] = None
        try:
            raw = self.fn(config, emit_line)
            if isinstance(raw, bool):
                returncode = 0 if raw else 1
            elif isinstance(raw, int):
                returncode = int(raw)
            elif isinstance(raw, dict):
                if raw.get("exit_code") is not None:
                    returncode = int(raw.get("exit_code"))
                else:
                    returncode = int(raw.get("returncode", 0) or 0)
                message = raw.get("message") or raw.get("error")
            elif raw is not None:
                returncode = int(raw)
        except KeyboardInterrupt:
            returncode = int(ExitCode.INTERRUPTED)
            message = "interrupted"
        except Exception as exc:
            returncode = 1
            message = str(exc)
        finished_wall = time.monotonic()
        exit_code = map_returncode(returncode)
        if returncode == 0 and message and message.lower() == "interrupted":
            exit_code = ExitCode.INTERRUPTED
        return ProcessResult(
            returncode=returncode,
            exit_code=exit_code,
            duration=finished_wall - started_wall,
            command=[f"in-process:{self.name}"],
            interrupted=exit_code in (ExitCode.INTERRUPTED, ExitCode.TERMINATED),
            started_at=started,
            finished_at=time.time(),
            events=events_count,
            errors=errors,
            parser_errors=parser.errors,
            last_event=last_event,
            error_message=message if returncode != 0 else None,
        )


def _pump_stream(stream: Any, stream_name: str, out_queue: "queue.Queue[Tuple[str, Optional[str]]]") -> None:
    try:
        if stream is None:
            return
        while True:
            line = stream.readline()
            if line == "":
                break
            if line is None:
                break
            out_queue.put((stream_name, line))
    except Exception as exc:  # pragma: no cover - defensive IO guard
        out_queue.put(("__ioerror__", f"{stream_name}: {exc}"))
    finally:
        out_queue.put((stream_name, None))


def run_process(
    spec: RunnerSpec,
    config: TrainConfig,
    on_event: Optional[EventCallback] = None,
    *,
    launcher: Optional[ProcessLauncher] = None,
    history_writer: Optional[RunHistoryWriter] = None,
    stdin: Any = None,
    cwd: Optional[str] = None,
    poll_interval: float = 0.05,
) -> ProcessResult:
    """Launch a prepared process, stream/parse output, and forward signals."""

    launch = launcher or SubprocessLauncher()
    started_at = time.time()
    started_mono = time.monotonic()
    events_count = 0
    callback_errors: List[str] = []
    parser = LogParser()
    last_event: Optional[TrainEvent] = None
    command = list(spec.argv)
    extra_errors: List[str] = []

    def emit(event: TrainEvent) -> None:
        nonlocal events_count, last_event
        events_count += 1
        last_event = event
        if history_writer is not None:
            history_writer.record_event(event)
        if on_event is not None:
            try:
                on_event(event)
            except Exception as exc:
                callback_errors.append(f"event callback failed: {exc}")

    handle: Optional[ProcessHandle] = None
    signal_mgr: Optional[SignalManager] = None
    signals_received: List[int] = []
    interrupted = False
    cancelled = False
    io_queue: "queue.Queue[Tuple[str, Optional[str]]]" = queue.Queue()
    threads: List[threading.Thread] = []

    def forward_signal(signum: int) -> None:
        nonlocal interrupted, cancelled
        signals_received.append(signum)
        if signum == getattr(signal, "SIGINT", 2):
            interrupted = True
        if len(signals_received) >= 2:
            # Second signal escalates to a hard kill.
            if handle is not None:
                try:
                    handle.kill()
                except Exception as exc:
                    extra_errors.append(f"failed to kill process: {exc}")
            return
        if handle is not None:
            try:
                handle.send_signal(signum)
            except Exception as exc:
                extra_errors.append(f"failed to forward signal {signum}: {exc}")

    try:
        handle = launch.launch(spec, stdin=stdin)
        signal_mgr = SignalManager(forward_signal)
        signal_mgr.install()

        for stream, name in ((handle.stdout, "stdout"), (handle.stderr, "stderr")):
            if stream is None:
                continue
            thread = threading.Thread(
                target=_pump_stream,
                args=(stream, name, io_queue),
                name=f"qwan-train-{name}",
                daemon=True,
            )
            thread.start()
            threads.append(thread)

        eof_streams = 0
        expected_streams = sum(1 for stream in (handle.stdout, handle.stderr) if stream is not None)
        while True:
            try:
                stream_name, line = io_queue.get(timeout=poll_interval)
            except queue.Empty:
                stream_name, line = "", None
                if handle.poll() is not None and eof_streams >= expected_streams:
                    break
                continue
            if stream_name == "__ioerror__":
                if line:
                    extra_errors.append(line)
                continue
            if line is None:
                if stream_name:
                    eof_streams += 1
                if handle.poll() is not None and eof_streams >= expected_streams:
                    break
                continue
            event = parser.parse_line(line, stream_name or "stdout")
            emit(event)

        # Drain any lines buffered right as the process exited.
        while True:
            try:
                stream_name, line = io_queue.get_nowait()
            except queue.Empty:
                break
            if line is None or stream_name == "__ioerror__":
                if stream_name == "__ioerror__" and line:
                    extra_errors.append(line)
                continue
            event = parser.parse_line(line, stream_name or "stdout")
            emit(event)

        try:
            returncode = handle.wait(timeout=5.0)
        except subprocess.TimeoutExpired:
            extra_errors.append("training process did not exit after pipes closed; killing")
            try:
                handle.kill()
                returncode = handle.wait(timeout=2.0)
            except Exception:
                returncode = -9
        if returncode is None:
            returncode = 0

    except KeyboardInterrupt:
        interrupted = True
        if handle is not None:
            try:
                handle.send_signal(getattr(signal, "SIGINT", 2))
                handle.wait(timeout=5.0)
            except Exception:
                try:
                    handle.kill()
                except Exception:
                    pass
        returncode = int(ExitCode.INTERRUPTED)
    finally:
        if signal_mgr is not None:
            signal_mgr.restore()
        if handle is not None:
            try:
                handle.close()
            except Exception:
                pass
        for thread in threads:
            thread.join(timeout=0.5)

    elapsed = time.monotonic() - started_mono
    if interrupted or signals_received:
        signum = signals_received[0] if signals_received else getattr(signal, "SIGINT", 2)
        exit_code = signal_exit_code(signum)
        interrupted = True
    else:
        exit_code = map_returncode(returncode)
    error_message: Optional[str] = None
    if returncode != 0 and exit_code != ExitCode.SUCCESS:
        if last_event is not None and last_event.kind == "error" and last_event.message:
            error_message = last_event.message
        elif extra_errors:
            error_message = extra_errors[0]
        else:
            error_message = f"training process exited with code {returncode}"
    result = ProcessResult(
        returncode=returncode,
        exit_code=exit_code,
        duration=elapsed,
        command=command,
        interrupted=interrupted,
        signal_received=signals_received[0] if signals_received else None,
        cancelled=cancelled,
        started_at=started_at,
        finished_at=time.time(),
        events=events_count,
        errors=callback_errors + extra_errors,
        parser_errors=parser.errors,
        last_event=last_event,
        error_message=error_message,
    )
    return result


def run_training(
    config: TrainConfig,
    on_event: Optional[EventCallback] = None,
    *,
    runner: Optional[TrainRunner] = None,
    history_writer: Optional[RunHistoryWriter] = None,
    environ: Optional[Dict[str, str]] = None,
    cwd: Optional[str] = None,
    stdin: Any = None,
) -> ProcessResult:
    """Convenience entry point used by the CLI, TUI bridge, and embedders."""

    active_runner = runner or SubprocessTrainRunner()
    return active_runner.run(
        config,
        on_event,
        history_writer=history_writer,
        environ=environ,
        cwd=cwd,
        stdin=stdin,
    )
