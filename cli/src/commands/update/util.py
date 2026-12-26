"""Small filesystem/encoding helpers shared by the update package."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import secrets
import tempfile
import time
from pathlib import Path
from typing import Any, Iterator

from .errors import LockError


def utc_now() -> str:
    """Return an ISO-8601 UTC timestamp with a trailing ``Z``."""

    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def canonical_json_bytes(value: Any) -> bytes:
    """Deterministic JSON encoding used for signing and cache metadata."""

    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def pretty_json(value: Any) -> str:
    return json.dumps(value, indent=2, sort_keys=False, ensure_ascii=False)


def fsync_dir(path: Path) -> None:
    """Best-effort fsync of a directory entry update."""

    try:
        fd = os.open(str(path), os.O_RDONLY)
    except OSError:
        return
    try:
        with contextlib.suppress(OSError):
            os.fsync(fd)
    finally:
        os.close(fd)


def atomic_write_bytes(path: Path, data: bytes, *, mode: int | None = None) -> None:
    """Write *data* to *path* atomically using a sibling temp file + replace."""

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        if mode is not None:
            with contextlib.suppress(OSError):
                os.chmod(tmp, mode)
        os.replace(tmp, path)
        fsync_dir(path.parent)
    except BaseException:
        with contextlib.suppress(OSError):
            tmp.unlink()
        raise


def atomic_write_text(path: Path, text: str, *, mode: int | None = None) -> None:
    atomic_write_bytes(path, text.encode("utf-8"), mode=mode)


def atomic_write_json(path: Path, value: Any) -> None:
    atomic_write_text(path, pretty_json(value) + "\n")


def read_json(path: Path) -> Any:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def sha256_file(path: Path, *, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def hash_file(path: Path, algorithm: str, *, chunk_size: int = 1024 * 1024) -> str:
    try:
        digest = hashlib.new(algorithm)
    except ValueError as exc:
        raise ValueError(f"unsupported hash algorithm: {algorithm}") from exc
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def safe_filename(name: str, *, fallback: str = "artifact") -> str:
    """Reduce an untrusted name to a single safe path component."""

    name = str(name or "").replace("\\", "/").split("/")[-1].strip()
    cleaned = "".join(
        ch if (ch.isalnum() or ch in "._-+") else "_" for ch in name
    ).strip("._")
    return cleaned or fallback


def remove_tree(path: Path) -> None:
    """Remove a file/directory tree, ignoring missing paths."""

    import shutil

    try:
        if path.is_symlink() or path.is_file():
            path.unlink()
        elif path.is_dir():
            shutil.rmtree(path)
    except FileNotFoundError:
        pass


class FileLock:
    """Cross-process advisory lock based on exclusive lock-file creation.

    The lock is intentionally simple and portable (works without ``fcntl`` on
    every platform). A stale lock whose owner process is gone is reclaimed.
    """

    def __init__(self, path: Path, *, timeout: float = 30.0, poll: float = 0.1) -> None:
        self.path = Path(path)
        self.timeout = timeout
        self.poll = poll
        self._token = secrets.token_hex(8)
        self._acquired = False

    def acquire(self) -> "FileLock":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.monotonic() + self.timeout
        while True:
            try:
                fd = os.open(
                    str(self.path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600
                )
            except FileExistsError:
                if self._reclaim_stale():
                    continue
                if time.monotonic() >= deadline:
                    raise LockError(
                        f"another update is in progress (lock: {self.path})"
                    )
                time.sleep(self.poll)
                continue
            except OSError as exc:
                raise LockError(f"cannot create update lock {self.path}: {exc}") from exc
            try:
                os.write(fd, f"{os.getpid()}\n{self._token}\n".encode("ascii"))
            finally:
                os.close(fd)
            self._acquired = True
            return self

    def _reclaim_stale(self) -> bool:
        try:
            content = self.path.read_text(encoding="ascii").splitlines()
            pid = int(content[0]) if content else -1
        except (OSError, ValueError):
            return False
        if pid <= 0:
            return False
        if pid == os.getpid():
            return False
        try:
            os.kill(pid, 0)
            return False
        except ProcessLookupError:
            pass
        except PermissionError:
            return False
        except OSError:
            return False
        with contextlib.suppress(OSError):
            self.path.unlink()
            return True
        return False

    def release(self) -> None:
        if not self._acquired:
            return
        self._acquired = False
        try:
            content = self.path.read_text(encoding="ascii").splitlines()
            token = content[1] if len(content) > 1 else None
        except OSError:
            return
        if token == self._token:
            with contextlib.suppress(OSError):
                self.path.unlink()

    def __enter__(self) -> "FileLock":
        return self.acquire()

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.release()


@contextlib.contextmanager
def file_lock(path: Path, *, timeout: float = 30.0) -> Iterator[FileLock]:
    lock = FileLock(path, timeout=timeout)
    lock.acquire()
    try:
        yield lock
    finally:
        lock.release()
