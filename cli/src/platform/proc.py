"""Process, signal, and safe subprocess helpers.

The subprocess wrapper never invokes a shell unless the caller explicitly
passes ``shell=True`` with a single command string.  It drains stdout/stderr
on background threads (avoiding pipe deadlocks), always closes stdin
(``DEVNULL`` unless ``input`` is supplied), enforces a wall-clock timeout and
cooperative cancellation token, and terminates the whole process tree via a
new process group when a timeout or cancellation occurs.
"""

from __future__ import annotations

import codecs
import errno
import os
import signal
import subprocess
import threading
import time
from dataclasses import dataclass
from enum import Enum
from typing import Any, Callable, Mapping, Optional, Sequence, Union


class SignalName(str, Enum):
    """Portable signal names accepted by :func:`signal_number`."""

    HUP = "SIGHUP"
    INT = "SIGINT"
    QUIT = "SIGQUIT"
    KILL = "SIGKILL"
    TERM = "SIGTERM"
    BREAK = "SIGBREAK"
    ABRT = "SIGABRT"
    ALRM = "SIGALRM"
    USR1 = "SIGUSR1"
    USR2 = "SIGUSR2"

    def __str__(self) -> str:  # pragma: no cover - trivial
        return self.value


_KNOWN_SIGNALS: dict[str, str] = {
    "SIGHUP": "SIGHUP",
    "SIGINT": "SIGINT",
    "SIGQUIT": "SIGQUIT",
    "SIGILL": "SIGILL",
    "SIGTRAP": "SIGTRAP",
    "SIGABRT": "SIGABRT",
    "SIGBUS": "SIGBUS",
    "SIGFPE": "SIGFPE",
    "SIGKILL": "SIGKILL",
    "SIGUSR1": "SIGUSR1",
    "SIGSEGV": "SIGSEGV",
    "SIGUSR2": "SIGUSR2",
    "SIGPIPE": "SIGPIPE",
    "SIGALRM": "SIGALRM",
    "SIGTERM": "SIGTERM",
    "SIGCHLD": "SIGCHLD",
    "SIGCONT": "SIGCONT",
    "SIGSTOP": "SIGSTOP",
    "SIGTSTP": "SIGTSTP",
    "SIGTTIN": "SIGTTIN",
    "SIGTTOU": "SIGTTOU",
    "SIGWINCH": "SIGWINCH",
    "SIGBREAK": "SIGBREAK",
    "SIGINFO": "SIGINFO",
}

_WINDOWS_SIGNAL_ALIASES = {
    "SIGHUP": "SIGTERM",
    "SIGQUIT": "SIGTERM",
    "SIGKILL": "SIGTERM",
    "SIGUSR1": "SIGTERM",
    "SIGUSR2": "SIGTERM",
    "SIGALRM": "SIGTERM",
    "SIGPIPE": "SIGTERM",
    "SIGCHLD": "SIGTERM",
    "SIGCONT": "SIGTERM",
    "SIGSTOP": "SIGTERM",
    "SIGTSTP": "SIGTERM",
    "SIGTTIN": "SIGTERM",
    "SIGTTOU": "SIGTERM",
    "SIGWINCH": "SIGTERM",
}

CancelToken = Union[threading.Event, Callable[[], bool]]


def _is_windows() -> bool:
    return os.name == "nt"


def _validate_pid(pid: int) -> int:
    if isinstance(pid, bool) or not isinstance(pid, int):
        raise TypeError("pid must be an integer")
    if pid <= 0:
        raise ValueError("pid must be a positive integer")
    return pid


# ---------------------------------------------------------------------------
# Signals
# ---------------------------------------------------------------------------


def signal_number(sig: Union[int, str, SignalName]) -> int:
    """Resolve a signal name/number to the platform's signal integer.

    Accepts ``"TERM"``, ``"SIGTERM"``, ``SignalName.TERM``, a numeric string,
    or an integer (including ``0`` for existence probes).  On Windows,
    POSIX-only signals alias to ``SIGTERM``.
    """

    if isinstance(sig, SignalName):
        sig = sig.value
    if isinstance(sig, bool):
        raise TypeError("signal must be a name or integer")
    if isinstance(sig, int):
        if sig < 0:
            raise ValueError("signal number must be non-negative")
        return sig
    if not isinstance(sig, str):
        raise TypeError("signal must be a name or integer")
    text = sig.strip().upper()
    if not text:
        raise ValueError("empty signal name")
    if text.isdigit():
        return int(text)
    if not text.startswith("SIG"):
        text = "SIG" + text
    attr_name = _KNOWN_SIGNALS.get(text, text)
    value = getattr(signal, attr_name, None)
    if value is not None:
        return int(value)
    if _is_windows() and text in _WINDOWS_SIGNAL_ALIASES:
        alias = getattr(signal, _WINDOWS_SIGNAL_ALIASES[text], None)
        if alias is not None:
            return int(alias)
    raise ValueError(f"unsupported signal: {sig!r}")


def signal_name(number: int) -> str:
    """Return the canonical signal name for *number* (e.g. ``SIGTERM``)."""

    if not isinstance(number, int) or isinstance(number, bool):
        raise TypeError("signal number must be an integer")
    if number == 0:
        return "SIG0"
    for name in (
        "SIGHUP",
        "SIGINT",
        "SIGQUIT",
        "SIGILL",
        "SIGTRAP",
        "SIGABRT",
        "SIGBUS",
        "SIGFPE",
        "SIGKILL",
        "SIGUSR1",
        "SIGSEGV",
        "SIGUSR2",
        "SIGPIPE",
        "SIGALRM",
        "SIGTERM",
        "SIGCHLD",
        "SIGCONT",
        "SIGSTOP",
        "SIGTSTP",
        "SIGTTIN",
        "SIGTTOU",
        "SIGWINCH",
        "SIGBREAK",
    ):
        value = getattr(signal, name, None)
        if value is not None and int(value) == number:
            return name
    try:
        return signal.Signals(number).name
    except (ValueError, AttributeError):
        return f"SIG{number}"


def available_signals() -> dict[str, int]:
    """Return the mapping of known signal names to numbers on this platform."""

    result: dict[str, int] = {}
    for name in _KNOWN_SIGNALS:
        value = getattr(signal, name, None)
        if value is not None:
            result[name] = int(value)
    return result


def process_exists(pid: int) -> bool:
    """Return whether a process with *pid* currently exists."""

    pid = _validate_pid(pid)
    if _is_windows():
        return _windows_process_exists(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError as exc:
        if exc.errno in (errno.ESRCH,):
            return False
        if exc.errno in (errno.EPERM, errno.EACCES):
            return True
        return False
    return True


pid_alive = process_exists


def _windows_process_exists(pid: int) -> bool:
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(0x1000, False, int(pid))
        if not handle:
            # Access denied generally means the process exists.
            return ctypes.get_last_error() == 5 or kernel32.GetLastError() == 5
        try:
            exit_code = ctypes.c_ulong()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return False
            return int(exit_code.value) == 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    except Exception:
        return False


def send_signal(
    pid: int,
    sig: Union[int, str, SignalName] = SignalName.TERM,
    *,
    group: bool = False,
) -> bool:
    """Send *sig* to *pid* (or process group *pid* when ``group=True``).

    Returns ``True`` when the signal was delivered, ``False`` when the target
    does not exist.  Invalid PIDs raise :class:`ValueError`; permission errors
    propagate as :class:`PermissionError`.
    """

    pid = _validate_pid(pid)
    number = signal_number(sig)

    if _is_windows():
        if group:
            ctrl_break = getattr(signal, "CTRL_BREAK_EVENT", None)
            if ctrl_break is not None and number in (
                int(getattr(signal, "SIGINT", 2)),
                int(getattr(signal, "SIGTERM", 15)),
            ):
                try:
                    os.kill(pid, ctrl_break)
                    return True
                except ProcessLookupError:
                    return False
                except OSError:
                    pass  # fall back to direct termination
        try:
            os.kill(pid, number)
            return True
        except ProcessLookupError:
            return False
        except PermissionError:
            raise
        except OSError as exc:
            if exc.errno in (errno.ESRCH,):
                return False
            if getattr(exc, "winerror", None) in (87, 1168):
                return False
            raise

    try:
        if group:
            os.killpg(pid, number)
        else:
            os.kill(pid, number)
    except ProcessLookupError:
        return False
    except PermissionError:
        raise
    except OSError as exc:
        if exc.errno == errno.ESRCH:
            return False
        if exc.errno == errno.EPERM:
            raise PermissionError(exc.strerror) from exc
        raise
    return True


def signal_process_group(pgid: int, sig: Union[int, str, SignalName] = SignalName.TERM) -> bool:
    """Send *sig* to process group *pgid*."""

    return send_signal(pgid, sig, group=True)


def process_group_exists(pgid: int) -> bool:
    """Return whether POSIX process group *pgid* has any live member."""

    pgid = _validate_pid(pgid)
    if _is_windows():
        return process_exists(pgid)
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError as exc:
        return exc.errno in (errno.EPERM, errno.EACCES)
    return True


def current_pid() -> int:
    """Return the current process ID."""

    return os.getpid()


def parent_pid() -> int:
    """Return the parent process ID (``0`` when unavailable)."""

    try:
        return int(os.getppid())
    except (AttributeError, OSError):
        return 0


def process_group_id(pid: int = 0) -> int:
    """Return the process group ID for *pid* (default: current process)."""

    if pid < 0:
        raise ValueError("pid must be non-negative")
    if _is_windows():
        return os.getpid() if pid == 0 else pid
    try:
        return int(os.getpgid(pid))
    except (AttributeError, OSError):
        return os.getpid() if pid == 0 else pid


def parent_process_name(pid: Optional[int] = None) -> Optional[str]:
    """Return a process command name when cheaply available.

    With no argument this reads the parent of the current process.  When
    *pid* is supplied, that process's name is read instead.  On Linux this
    reads ``/proc/<pid>/comm``; on other platforms it returns ``None`` rather
    than spawning an external process.
    """

    target = parent_pid() if pid is None else pid
    if target <= 0:
        return None
    try:
        with open(f"/proc/{target}/comm", "r", encoding="utf-8", errors="replace") as handle:
            name = handle.read().strip()
            if name:
                return name
    except OSError:
        return None
    return None


def terminate_process(
    pid: int,
    *,
    timeout: float = 5.0,
    poll_interval: float = 0.05,
    group: bool = False,
) -> bool:
    """Politely terminate *pid*, escalating to SIGKILL after *timeout*.

    Returns ``True`` if the process/group is gone afterwards.  This does not
    reap children; callers managing a ``Popen`` should use ``wait()``.
    """

    pid = _validate_pid(pid)
    if timeout < 0:
        raise ValueError("timeout must be non-negative")
    if poll_interval <= 0:
        raise ValueError("poll_interval must be positive")

    def alive() -> bool:
        return process_group_exists(pid) if group else process_exists(pid)

    try:
        send_signal(pid, SignalName.TERM, group=group)
    except PermissionError:
        return not alive()

    deadline = time.monotonic() + timeout
    while alive() and time.monotonic() < deadline:
        time.sleep(min(poll_interval, max(0.0, deadline - time.monotonic())))
    if alive():
        try:
            send_signal(pid, SignalName.KILL, group=group)
        except (PermissionError, OSError):
            pass
        kill_deadline = time.monotonic() + max(timeout, 1.0)
        while alive() and time.monotonic() < kill_deadline:
            time.sleep(min(poll_interval, max(0.0, kill_deadline - time.monotonic())))
    return not alive()


def kill_process(pid: int, *, group: bool = False) -> bool:
    """Forcefully kill *pid* (or process group *pid*) with SIGKILL."""

    try:
        return send_signal(pid, SignalName.KILL, group=group)
    except PermissionError:
        return False


# ---------------------------------------------------------------------------
# Subprocess wrapper
# ---------------------------------------------------------------------------


class CommandError(RuntimeError):
    """Raised by :meth:`CommandResult.check` / ``run_command(check=True)``."""

    def __init__(self, result: "CommandResult") -> None:
        self.result = result
        command = " ".join(result.argv)
        if result.timed_out:
            reason = "timed out"
        elif result.cancelled:
            reason = "cancelled"
        else:
            reason = f"exited with status {result.returncode}"
        super().__init__(f"command {reason}: {command}")


@dataclass(frozen=True)
class CommandResult:
    """Result of :func:`run_command`."""

    argv: tuple[str, ...]
    returncode: Optional[int]
    stdout: str
    stderr: str
    duration_s: float
    timed_out: bool = False
    cancelled: bool = False
    truncated: bool = False
    signal: Optional[int] = None

    @property
    def ok(self) -> bool:
        """True when the command exited 0 and was neither timed out nor cancelled."""

        return self.returncode == 0 and not self.timed_out and not self.cancelled

    @property
    def output(self) -> str:
        """Alias for :attr:`stdout`."""

        return self.stdout

    @property
    def combined_output(self) -> str:
        """Stdout followed by stderr."""

        return self.stdout + self.stderr

    def check(self) -> "CommandResult":
        """Return ``self`` when :attr:`ok` is true, else raise :class:`CommandError`."""

        if not self.ok:
            raise CommandError(self)
        return self

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serialisable representation."""

        return {
            "argv": list(self.argv),
            "returncode": self.returncode,
            "stdout": self.stdout,
            "stderr": self.stderr,
            "duration_s": self.duration_s,
            "timed_out": self.timed_out,
            "cancelled": self.cancelled,
            "truncated": self.truncated,
            "signal": self.signal,
            "ok": self.ok,
        }


def _is_cancelled(token: Optional[CancelToken]) -> bool:
    if token is None:
        return False
    is_set = getattr(token, "is_set", None)
    if callable(is_set):
        return bool(is_set())
    if callable(token):
        return bool(token())
    return bool(token)


def _read_stream(
    stream: Any,
    buffer: bytearray,
    max_bytes: Optional[int],
    state: dict[str, bool],
) -> None:
    try:
        while True:
            chunk = stream.read(65536)
            if not chunk:
                break
            if max_bytes is not None:
                if len(buffer) >= max_bytes:
                    state["truncated"] = True
                    continue
                if len(buffer) + len(chunk) > max_bytes:
                    remaining = max_bytes - len(buffer)
                    if remaining > 0:
                        buffer.extend(chunk[:remaining])
                    state["truncated"] = True
                    continue
            buffer.extend(chunk)
    except (OSError, ValueError):
        pass
    finally:
        try:
            stream.close()
        except (OSError, ValueError):
            pass


def _write_input(stream: Any, data: bytes) -> None:
    try:
        if data:
            stream.write(data)
            stream.flush()
    except (BrokenPipeError, OSError, ValueError):
        pass
    finally:
        try:
            stream.close()
        except (OSError, ValueError):
            pass


def _signal_popen_group(proc: subprocess.Popen[bytes], number: int) -> None:
    try:
        os.killpg(proc.pid, number)
    except (ProcessLookupError, PermissionError, OSError):
        pass


def _send_stop(proc: subprocess.Popen[bytes], new_process_group: bool) -> None:
    if proc.poll() is not None:
        return
    if _is_windows():
        if new_process_group:
            ctrl_break = getattr(signal, "CTRL_BREAK_EVENT", None)
            if ctrl_break is not None:
                try:
                    os.kill(proc.pid, ctrl_break)
                    return
                except (ProcessLookupError, PermissionError, OSError):
                    pass
        try:
            proc.terminate()
        except (ProcessLookupError, OSError):
            pass
        return

    if new_process_group:
        _signal_popen_group(proc, int(signal.SIGTERM))
    try:
        proc.terminate()
    except (ProcessLookupError, OSError):
        pass


def _kill_windows_tree(proc: subprocess.Popen[bytes]) -> None:
    try:
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5.0,
            check=False,
        )
    except Exception:
        pass


def _send_kill(proc: subprocess.Popen[bytes], new_process_group: bool) -> None:
    if proc.poll() is not None:
        return
    if _is_windows():
        if new_process_group:
            _kill_windows_tree(proc)
        try:
            proc.kill()
        except (ProcessLookupError, OSError):
            pass
        return
    if new_process_group:
        _signal_popen_group(proc, int(signal.SIGKILL))
    try:
        proc.kill()
    except (ProcessLookupError, OSError):
        pass


def _terminate_process_tree(
    proc: subprocess.Popen[bytes],
    new_process_group: bool,
    grace_period: float,
) -> None:
    if proc.poll() is not None:
        return
    _send_stop(proc, new_process_group)
    deadline = time.monotonic() + max(0.0, grace_period)
    while proc.poll() is None and time.monotonic() < deadline:
        time.sleep(0.02)
    if proc.poll() is None:
        _send_kill(proc, new_process_group)
        try:
            proc.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            try:
                proc.kill()
            except OSError:
                pass
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                pass


def _join_threads(
    threads: Sequence[threading.Thread],
    proc: subprocess.Popen[bytes],
    timeout: float = 2.0,
) -> None:
    for thread in threads:
        thread.join(timeout=timeout)
    if any(thread.is_alive() for thread in threads):
        for stream in (proc.stdout, proc.stderr, proc.stdin):
            try:
                if stream is not None:
                    stream.close()
            except (OSError, ValueError):
                pass
        for thread in threads:
            thread.join(timeout=0.5)


def _normalize_argv(args: Any, *, shell: bool) -> tuple[str, ...]:
    if shell:
        if not isinstance(args, str):
            raise TypeError("shell=True requires a single command string")
        if "\x00" in args:
            raise ValueError("command must not contain NUL bytes")
        return (args,)

    if isinstance(args, (str, bytes)):
        raise TypeError("args must be a sequence of strings when shell=False")
    try:
        items = list(args)
    except TypeError as exc:
        raise TypeError("args must be a sequence of strings") from exc
    if not items:
        raise ValueError("args must not be empty")
    argv: list[str] = []
    for item in items:
        if isinstance(item, bytes):
            text = os.fsdecode(item)
        elif isinstance(item, os.PathLike):
            text = os.fspath(item)
            if isinstance(text, bytes):
                text = os.fsdecode(text)
        elif isinstance(item, str):
            text = item
        else:
            raise TypeError(f"command arguments must be strings or paths, got {type(item).__name__}")
        if "\x00" in text:
            raise ValueError("command arguments must not contain NUL bytes")
        argv.append(text)
    if not argv[0]:
        raise ValueError("executable name must not be empty")
    return tuple(argv)


def run_command(
    args: Union[Sequence[Union[str, os.PathLike[str]]], str],
    *,
    timeout: Optional[float] = None,
    cancel: Optional[CancelToken] = None,
    cwd: Optional[Union[os.PathLike[str], str]] = None,
    env: Optional[Mapping[str, str]] = None,
    input: Optional[Union[str, bytes]] = None,
    encoding: str = "utf-8",
    errors: str = "replace",
    shell: bool = False,
    check: bool = False,
    new_process_group: bool = True,
    max_output_bytes: Optional[int] = 16 * 1024 * 1024,
    grace_period: float = 0.5,
    poll_interval: float = 0.02,
) -> CommandResult:
    """Run a command safely with timeout and cancellation support.

    Parameters
    ----------
    args:
        argv sequence (``shell=False``, default) or a single command string
        when ``shell=True``.
    timeout:
        Wall-clock limit in seconds; ``None`` disables it.
    cancel:
        A :class:`threading.Event` or zero-argument callable returning true
        to request cancellation.
    cwd, env:
        Working directory and complete child environment (pass a sanitized
        environment from :mod:`platform.env` when needed).
    input:
        Optional stdin content (``str`` is encoded with ``encoding``).
    shell:
        Explicit shell execution.  Disabled by default; when true, ``args``
        must be a single string.
    check:
        Raise :class:`CommandError` when the result is not :attr:`ok`.
    new_process_group:
        Start the child in a new session/process group (default) so timeout
        or cancellation can terminate descendants as well.
    max_output_bytes:
        Per-stream capture cap; excess bytes are drained and discarded and
        ``truncated`` becomes true.  ``None`` captures without limit.
    grace_period:
        Seconds between polite termination and forced kill.
    poll_interval:
        Polling interval for completion/cancellation checks.

    Returns
    -------
    CommandResult
        Decoded stdout/stderr plus status flags.  Spawn errors (missing
        executable, permission denied, bad cwd) propagate as ``OSError``.
    """

    argv = _normalize_argv(args, shell=shell)
    if timeout is not None:
        timeout = float(timeout)
        if timeout <= 0:
            raise ValueError("timeout must be positive or None")
    if grace_period < 0:
        raise ValueError("grace_period must be non-negative")
    if poll_interval <= 0:
        raise ValueError("poll_interval must be positive")
    if max_output_bytes is not None:
        if not isinstance(max_output_bytes, int) or isinstance(max_output_bytes, bool):
            raise TypeError("max_output_bytes must be an int or None")
        if max_output_bytes < 0:
            raise ValueError("max_output_bytes must be non-negative or None")
    try:
        codecs.lookup(encoding)
    except LookupError as exc:
        raise ValueError(f"unknown encoding: {encoding!r}") from exc

    child_env: Optional[dict[str, str]] = None
    if env is not None:
        child_env = {}
        for key, value in env.items():
            key_text = str(key)
            value_text = str(value)
            if "\x00" in key_text or "\x00" in value_text or "=" in key_text:
                raise ValueError("environment keys/values must not contain NUL or '=' in keys")
            child_env[key_text] = value_text

    input_bytes: Optional[bytes]
    if input is None:
        input_bytes = None
    elif isinstance(input, str):
        input_bytes = input.encode(encoding)
    elif isinstance(input, (bytes, bytearray)):
        input_bytes = bytes(input)
    else:
        raise TypeError("input must be str, bytes, or None")

    if _is_cancelled(cancel):
        return CommandResult(
            argv=argv,
            returncode=None,
            stdout="",
            stderr="",
            duration_s=0.0,
            cancelled=True,
        )

    popen_kwargs: dict[str, Any] = {
        "stdin": subprocess.PIPE if input_bytes is not None else subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "cwd": os.fspath(cwd) if cwd is not None else None,
        "env": child_env,
        "shell": shell,
        "bufsize": 0,
        "close_fds": True,
    }
    if _is_windows():
        if new_process_group:
            creationflags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
            popen_kwargs["creationflags"] = creationflags
    else:
        if new_process_group:
            popen_kwargs["start_new_session"] = True

    started = time.monotonic()
    proc = subprocess.Popen(argv if not shell else argv[0], **popen_kwargs)
    stdout_buffer = bytearray()
    stderr_buffer = bytearray()
    stdout_state = {"truncated": False}
    stderr_state = {"truncated": False}

    threads: list[threading.Thread] = []
    stdout_thread = threading.Thread(
        target=_read_stream,
        args=(proc.stdout, stdout_buffer, max_output_bytes, stdout_state),
        name="qwan-subprocess-stdout",
        daemon=True,
    )
    stderr_thread = threading.Thread(
        target=_read_stream,
        args=(proc.stderr, stderr_buffer, max_output_bytes, stderr_state),
        name="qwan-subprocess-stderr",
        daemon=True,
    )
    threads.extend([stdout_thread, stderr_thread])
    if input_bytes is not None:
        writer_thread = threading.Thread(
            target=_write_input,
            args=(proc.stdin, input_bytes),
            name="qwan-subprocess-stdin",
            daemon=True,
        )
        threads.append(writer_thread)
    else:
        writer_thread = None

    for thread in threads:
        thread.start()

    deadline = started + timeout if timeout is not None else None
    timed_out = False
    cancelled = False

    try:
        while True:
            if _is_cancelled(cancel):
                cancelled = True
                _terminate_process_tree(proc, new_process_group, grace_period)
                break
            if proc.poll() is not None:
                break
            now = time.monotonic()
            if deadline is not None and now >= deadline:
                timed_out = True
                _terminate_process_tree(proc, new_process_group, grace_period)
                break
            sleep_for = poll_interval
            if deadline is not None:
                remaining = deadline - now
                if remaining > 0:
                    sleep_for = min(sleep_for, remaining)
            time.sleep(max(0.0, sleep_for))
    except BaseException:
        _terminate_process_tree(proc, new_process_group, grace_period)
        try:
            proc.wait(timeout=1.0)
        except Exception:
            pass
        _join_threads(threads, proc)
        raise

    if proc.poll() is None:
        try:
            proc.wait(timeout=max(grace_period, 1.0))
        except subprocess.TimeoutExpired:
            _terminate_process_tree(proc, new_process_group, 0.0)

    _join_threads(threads, proc)
    if writer_thread is not None and writer_thread.is_alive():
        writer_thread.join(timeout=0.5)

    duration = time.monotonic() - started
    returncode = proc.returncode
    stdout_text = bytes(stdout_buffer).decode(encoding, errors)
    stderr_text = bytes(stderr_buffer).decode(encoding, errors)
    signal_value: Optional[int] = None
    if returncode is not None and returncode < 0 and not _is_windows():
        signal_value = -returncode
    truncated = bool(stdout_state["truncated"] or stderr_state["truncated"])

    result = CommandResult(
        argv=argv,
        returncode=returncode,
        stdout=stdout_text,
        stderr=stderr_text,
        duration_s=duration,
        timed_out=timed_out,
        cancelled=cancelled,
        truncated=truncated,
        signal=signal_value,
    )
    if check and not result.ok:
        raise CommandError(result)
    return result
