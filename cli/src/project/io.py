"""Atomic, symlink-aware filesystem helpers for project creation."""

from __future__ import annotations

import errno
import os
import stat
import tempfile
from pathlib import Path
from typing import Iterable, List, Optional, Sequence

from .errors import ProjectIOError, ProjectPermissionError, ValidationError

DEFAULT_FILE_MODE = 0o644
DEFAULT_DIR_MODE = 0o755


def _fsync_directory(parent: Path) -> None:
    try:
        fd = os.open(str(parent), os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        try:
            os.close(fd)
        except OSError:
            pass


def validate_relative_path(relative: str) -> Path:
    """Validate a project-relative path with no traversal or absolute parts."""
    if not isinstance(relative, str) or not relative.strip():
        raise ValidationError(
            "project-relative path must be a non-empty string",
            issues=["path is empty"],
        )
    candidate = Path(relative)
    if candidate.is_absolute() or any(part in ("..", "") for part in candidate.parts):
        raise ValidationError(
            f"unsafe project-relative path '{relative}'",
            issues=[f"{relative}: absolute paths and '..' are not allowed"],
        )
    if any(part == "." for part in candidate.parts):
        cleaned = Path(*[part for part in candidate.parts if part != "."])
        return cleaned
    return candidate


def is_within(path: Path, root: Path) -> bool:
    try:
        candidate = path.resolve(strict=False)
        base = root.resolve(strict=False)
        candidate.relative_to(base)
        return True
    except (OSError, ValueError):
        return False


def atomic_write_text(
    path: Path,
    content: str,
    *,
    encoding: str = "utf-8",
    fsync: bool = True,
    mode: Optional[int] = None,
) -> bool:
    """Write *content* to *path* atomically.

    Returns ``True`` when an existing file was replaced and ``False`` when a
    new file was created. The temporary file lives beside the destination so
    ``os.replace`` is atomic on the same filesystem. On failure the temporary
    file is removed and the previous destination is left untouched.
    """
    destination = Path(path)
    parent = destination.parent
    if destination.exists() and destination.is_dir():
        raise ProjectIOError(
            f"cannot write file '{destination}': a directory exists at that path",
            code="E_IS_DIRECTORY",
        )
    if destination.is_symlink():
        raise ProjectIOError(
            f"refusing to overwrite symlink '{destination}'",
            code="E_SYMLINK_WRITE",
        )
    try:
        parent.mkdir(parents=True, exist_ok=True)
    except PermissionError as exc:
        raise ProjectPermissionError(
            f"permission denied creating '{parent}': {exc}", detail=str(exc)
        ) from exc
    except OSError as exc:
        raise ProjectIOError(f"cannot create directory '{parent}': {exc}") from exc

    existed = destination.exists()
    target_mode = mode
    if target_mode is None:
        if existed:
            try:
                target_mode = stat.S_IMODE(destination.stat().st_mode)
            except OSError:
                target_mode = DEFAULT_FILE_MODE
        else:
            target_mode = DEFAULT_FILE_MODE

    temp_path: Optional[Path] = None
    fd = -1
    try:
        fd, temp_name = tempfile.mkstemp(
            prefix=f".{destination.name}.", suffix=".tmp", dir=str(parent)
        )
        temp_path = Path(temp_name)
        with os.fdopen(fd, "w", encoding=encoding, newline="\n") as handle:
            fd = -1
            handle.write(content)
            handle.flush()
            if fsync:
                os.fsync(handle.fileno())
        try:
            os.chmod(temp_path, target_mode)
        except OSError:
            pass
        os.replace(temp_path, destination)
        temp_path = None
        if fsync:
            _fsync_directory(parent)
        return existed
    except PermissionError as exc:
        raise ProjectPermissionError(
            f"permission denied writing '{destination}': {exc}", detail=str(exc)
        ) from exc
    except OSError as exc:
        code = "E_PERMISSION" if exc.errno in (errno.EACCES, errno.EPERM, errno.EROFS) else "E_IO"
        error_cls = ProjectPermissionError if code == "E_PERMISSION" else ProjectIOError
        raise error_cls(f"failed to write '{destination}': {exc}", code=code) from exc
    finally:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
        if temp_path is not None:
            try:
                temp_path.unlink()
            except OSError:
                pass


def atomic_write_bytes(
    path: Path,
    content: bytes,
    *,
    fsync: bool = True,
    mode: Optional[int] = None,
) -> bool:
    """Binary counterpart to :func:`atomic_write_text`."""
    destination = Path(path)
    parent = destination.parent
    if destination.exists() and destination.is_dir():
        raise ProjectIOError(
            f"cannot write file '{destination}': a directory exists at that path",
            code="E_IS_DIRECTORY",
        )
    try:
        parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ProjectIOError(f"cannot create directory '{parent}': {exc}") from exc
    existed = destination.exists()
    target_mode = mode if mode is not None else DEFAULT_FILE_MODE
    if mode is None and existed:
        try:
            target_mode = stat.S_IMODE(destination.stat().st_mode)
        except OSError:
            pass
    temp_path: Optional[Path] = None
    fd = -1
    try:
        fd, temp_name = tempfile.mkstemp(
            prefix=f".{destination.name}.", suffix=".tmp", dir=str(parent)
        )
        temp_path = Path(temp_name)
        with os.fdopen(fd, "wb") as handle:
            fd = -1
            handle.write(content)
            handle.flush()
            if fsync:
                os.fsync(handle.fileno())
        try:
            os.chmod(temp_path, target_mode)
        except OSError:
            pass
        os.replace(temp_path, destination)
        temp_path = None
        if fsync:
            _fsync_directory(parent)
        return existed
    except OSError as exc:
        code = "E_PERMISSION" if exc.errno in (errno.EACCES, errno.EPERM, errno.EROFS) else "E_IO"
        error_cls = ProjectPermissionError if code == "E_PERMISSION" else ProjectIOError
        raise error_cls(f"failed to write '{destination}': {exc}", code=code) from exc
    finally:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
        if temp_path is not None:
            try:
                temp_path.unlink()
            except OSError:
                pass


def ensure_directory(path: Path, *, mode: int = DEFAULT_DIR_MODE) -> bool:
    """Create a directory tree, returning ``True`` if anything was created."""
    target = Path(path)
    if target.exists():
        if not target.is_dir():
            raise ProjectIOError(
                f"expected directory at '{target}' but found a file",
                code="E_NOT_DIRECTORY",
            )
        return False
    missing: List[Path] = []
    cursor = target
    while not cursor.exists():
        missing.append(cursor)
        if cursor.parent == cursor:
            break
        cursor = cursor.parent
    try:
        track = os.umask(0)
        os.umask(track)
        effective = mode & (~track & 0o777)
        for directory in reversed(missing):
            directory.mkdir(mode=effective, exist_ok=True)
        return True
    except PermissionError as exc:
        raise ProjectPermissionError(
            f"permission denied creating '{target}': {exc}", detail=str(exc)
        ) from exc
    except OSError as exc:
        raise ProjectIOError(f"cannot create directory '{target}': {exc}") from exc


def read_text_file(path: Path, *, encoding: str = "utf-8") -> str:
    try:
        return Path(path).read_text(encoding=encoding)
    except FileNotFoundError as exc:
        raise ProjectIOError(f"file not found: {path}", code="E_NOT_FOUND") from exc
    except PermissionError as exc:
        raise ProjectPermissionError(f"permission denied reading '{path}': {exc}") from exc
    except UnicodeDecodeError as exc:
        raise ProjectIOError(
            f"file '{path}' is not valid {encoding}: {exc}", code="E_ENCODING"
        ) from exc
    except OSError as exc:
        raise ProjectIOError(f"cannot read '{path}': {exc}") from exc
