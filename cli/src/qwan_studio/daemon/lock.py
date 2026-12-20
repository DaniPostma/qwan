"""Single-instance daemon lock via flock on a lock file."""

from __future__ import annotations

import fcntl
import os

__all__ = ["DaemonLock", "DaemonAlreadyRunning"]


class DaemonAlreadyRunning(Exception):
    pass


class DaemonLock:
    def __init__(self, lock_path: str) -> None:
        self.lock_path = lock_path
        self._fd: int | None = None

    def acquire(self) -> None:
        import pathlib
        pathlib.Path(self.lock_path).parent.mkdir(parents=True, exist_ok=True)
        self._fd = os.open(self.lock_path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(self._fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(self._fd)
            self._fd = None
            pid = self._read_pid()
            raise DaemonAlreadyRunning(f"daemon already running (pid {pid})")

    def release(self) -> None:
        if self._fd is not None:
            try:
                fcntl.flock(self._fd, fcntl.LOCK_UN)
            finally:
                os.close(self._fd)
                self._fd = None

    def _read_pid(self) -> int | None:
        try:
            with open(self.lock_path) as f:
                return int(f.read().strip() or "0")
        except Exception:
            return None

    def write_pid(self) -> None:
        if self._fd is not None:
            os.ftruncate(self._fd, 0)
            os.lseek(self._fd, 0, os.SEEK_SET)
            os.write(self._fd, str(os.getpid()).encode())

    def __enter__(self):
        self.acquire()
        self.write_pid()
        return self

    def __exit__(self, *exc):
        self.release()
