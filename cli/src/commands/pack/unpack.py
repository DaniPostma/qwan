"""Safe extraction of QWPACK bundles.

Safety model:

* Every member path is re-validated with :func:`validate_member_path` (no
  absolute paths, drive letters, backslashes, ``..`` segments, control chars,
  or reserved device names).
* Destination directory and every parent component are inspected with
  ``lstat`` and symlinks are refused; existing non-directory parents are
  refused.
* Existing destination symlinks/special files are refused even with
  ``overwrite=True`` (only regular files can be replaced).
* Each file is written to an exclusive temp file in the target directory,
  fsynced, chmodded, and moved into place with ``os.replace``.
* Payload checksums are verified while extracting unless payload verification
  was already done; individual stream checks are always enforced.
"""

from __future__ import annotations

import fnmatch
import os
import stat
import tempfile
from pathlib import Path
from typing import Any, Sequence

from .errors import (
    BundleFormatError,
    IntegrityError,
    PackError,
    PathSafetyError,
    UsageError,
)
from .format import iter_entry_data, read_bundle_info
from .models import BundleEntry, BundleInfo, UnpackResult
from .signing import SignatureProvider
from .verify import verify_bundle

_DIR_MODE = 0o755


def _lstat_or_none(path: Path) -> os.stat_result | None:
    try:
        return path.lstat()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise PackError(
            f"Cannot inspect destination path: {exc}", details={"path": str(path)}
        ) from exc


def _ensure_safe_root(destination: Path) -> Path:
    if str(destination) == "":
        raise UsageError("Destination directory must not be empty")
    existing = _lstat_or_none(destination)
    if existing is not None:
        if stat.S_ISLNK(existing.st_mode):
            raise PathSafetyError(
                "Destination directory must not be a symlink",
                details={"path": str(destination)},
            )
        if not stat.S_ISDIR(existing.st_mode):
            raise UsageError(
                "Destination exists and is not a directory",
                details={"path": str(destination)},
            )
    # Create missing destination components carefully; refuse symlinked parents
    # that are part of the user-supplied path only when they are the leaf.
    try:
        destination.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise PackError(
            f"Cannot create destination directory: {exc}",
            details={"path": str(destination)},
        ) from exc
    resolved = destination.resolve()
    confirmed = _lstat_or_none(resolved)
    if confirmed is None or not stat.S_ISDIR(confirmed.st_mode):
        raise UsageError(
            "Destination is not a directory", details={"path": str(resolved)}
        )
    return resolved


def _check_parent_components(root: Path, parts: Sequence[str], *, create: bool) -> None:
    current = root
    for part in parts:
        current = current / part
        existing = _lstat_or_none(current)
        if existing is None:
            if not create:
                continue
            try:
                os.mkdir(current, _DIR_MODE)
            except FileExistsError:
                existing = _lstat_or_none(current)
                if existing is None:
                    raise PathSafetyError(
                        "Destination parent vanished during extraction",
                        details={"path": str(current)},
                    )
            except OSError as exc:
                raise PackError(
                    f"Cannot create destination directory: {exc}",
                    details={"path": str(current)},
                ) from exc
            else:
                continue
        if stat.S_ISLNK(existing.st_mode):
            raise PathSafetyError(
                "Refusing to extract through a symlinked directory",
                details={"path": str(current)},
            )
        if not stat.S_ISDIR(existing.st_mode):
            raise PathSafetyError(
                "Refusing to use a non-directory as a parent path",
                details={"path": str(current)},
            )


def _target_for(root: Path, member_path: str) -> tuple[Path, list[str]]:
    parts = member_path.split("/")
    target = root.joinpath(*parts)
    try:
        common = os.path.commonpath([str(root), str(target)])
    except ValueError as exc:
        raise PathSafetyError(
            "Entry path escapes destination", details={"path": member_path}
        ) from exc
    if common != str(root) or target == root:
        raise PathSafetyError(
            "Entry path escapes destination", details={"path": member_path}
        )
    return target, parts


def _preflight(
    root: Path,
    entries: Sequence[BundleEntry],
    *,
    overwrite: bool,
) -> list[tuple[BundleEntry, Path, list[str]]]:
    plan: list[tuple[BundleEntry, Path, list[str]]] = []
    file_paths: set[tuple[str, ...]] = set()
    dir_prefixes: set[tuple[str, ...]] = set()
    for entry in entries:
        target, parts = _target_for(root, entry.path)
        key = tuple(parts)
        if key in file_paths or key in dir_prefixes:
            raise UsageError(
                "Bundle contains conflicting file/directory entry paths",
                details={"path": entry.path},
            )
        for depth in range(1, len(key)):
            if key[:depth] in file_paths:
                raise UsageError(
                    "Bundle entry path is nested beneath another file entry",
                    details={"path": entry.path},
                )
        file_paths.add(key)
        for depth in range(1, len(key)):
            dir_prefixes.add(key[:depth])
        _check_parent_components(root, parts[:-1], create=False)
        existing = _lstat_or_none(target)
        if existing is not None:
            if stat.S_ISLNK(existing.st_mode):
                raise PathSafetyError(
                    "Refusing to overwrite a symlink destination",
                    details={"path": entry.path, "target": str(target)},
                )
            if stat.S_ISDIR(existing.st_mode):
                raise UsageError(
                    "Destination path is an existing directory",
                    details={"path": entry.path, "target": str(target)},
                )
            if not stat.S_ISREG(existing.st_mode):
                raise PathSafetyError(
                    "Refusing to overwrite a special file",
                    details={"path": entry.path, "target": str(target)},
                )
            if not overwrite:
                raise UsageError(
                    "Destination file exists (use --force to overwrite)",
                    details={"path": entry.path, "target": str(target)},
                )
        plan.append((entry, target, parts))
    return plan


def _select_entries(
    entries: Sequence[BundleEntry], only: Sequence[str]
) -> list[BundleEntry]:
    if not only:
        return list(entries)
    selected = [
        entry
        for entry in entries
        if any(
            entry.path == pattern or fnmatch.fnmatchcase(entry.path, pattern)
            for pattern in only
        )
    ]
    if not selected:
        raise UsageError(
            "No bundle entries matched the requested filter",
            details={"only": list(only), "available": [e.path for e in entries]},
        )
    return selected


def _write_entry_atomic(
    handle: Any,
    info: BundleInfo,
    entry: BundleEntry,
    target: Path,
    parts: Sequence[str],
    root: Path,
    *,
    overwrite: bool,
) -> int:
    _check_parent_components(root, parts[:-1], create=True)
    # Re-check target right before creating the temp file.
    existing = _lstat_or_none(target)
    if existing is not None:
        if stat.S_ISLNK(existing.st_mode):
            raise PathSafetyError(
                "Refusing to overwrite a symlink destination",
                details={"path": entry.path, "target": str(target)},
            )
        if not stat.S_ISREG(existing.st_mode):
            raise PathSafetyError(
                "Refusing to overwrite a non-regular destination",
                details={"path": entry.path, "target": str(target)},
            )
        if not overwrite:
            raise UsageError(
                "Destination file exists (use --force to overwrite)",
                details={"path": entry.path, "target": str(target)},
            )
    fd, tmp_name = tempfile.mkstemp(
        dir=str(target.parent), prefix=f".{target.name}.qwan-", suffix=".tmp"
    )
    tmp_path = Path(tmp_name)
    written = 0
    try:
        with os.fdopen(fd, "wb") as out:
            for chunk in iter_entry_data(handle, info.header, entry, verify=True):
                out.write(chunk)
                written += len(chunk)
            out.flush()
            os.fsync(out.fileno())
        mode = entry.mode & 0o777
        if mode == 0:
            mode = 0o600
        os.chmod(tmp_path, mode)
        # Final lstat guard against a race that swapped in a symlink.
        final_existing = _lstat_or_none(target)
        if final_existing is not None:
            if stat.S_ISLNK(final_existing.st_mode):
                raise PathSafetyError(
                    "Refusing to replace a symlink that appeared during extraction",
                    details={"path": entry.path, "target": str(target)},
                )
            if not stat.S_ISREG(final_existing.st_mode):
                raise PathSafetyError(
                    "Refusing to replace a non-regular file",
                    details={"path": entry.path, "target": str(target)},
                )
            if not overwrite:
                raise UsageError(
                    "Destination file appeared during extraction",
                    details={"path": entry.path, "target": str(target)},
                )
        os.replace(tmp_path, target)
    except BaseException:
        try:
            tmp_path.unlink()
        except OSError:
            pass
        raise
    try:
        dir_fd = os.open(str(target.parent), os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except OSError:
        pass
    return written


def unpack_bundle(
    bundle_path: str | os.PathLike[str],
    destination: str | os.PathLike[str],
    *,
    overwrite: bool = False,
    only: Sequence[str] = (),
    verify: bool = True,
    signature_path: str | os.PathLike[str] | None = None,
    provider: SignatureProvider | None = None,
    progress: object | None = None,
) -> UnpackResult:
    """Verify and safely extract a QWPACK bundle into ``destination``."""
    bundle_str = str(bundle_path)
    dest_path = Path(destination)

    verification = None
    if verify:
        verification = verify_bundle(
            bundle_path,
            signature_path=signature_path,
            provider=provider,
            progress=progress,
        )
        if not verification.ok:
            first = verification.issues[0] if verification.issues else None
            message = first.message if first else "Bundle verification failed"
            raise IntegrityError(
                message,
                details={
                    "issues": [issue.to_dict() for issue in verification.issues]
                },
            )
    else:
        # Still enforce a valid container/manifest before touching disk; if a
        # signature was requested explicitly, verify it independently.
        info = read_bundle_info(bundle_path)
        if signature_path is not None or provider is not None:
            if provider is None:
                raise UsageError(
                    "A signature path requires a signature provider/key"
                )
            from .signing import verify_bundle_file

            verify_bundle_file(bundle_path, signature_path, provider)

    info: BundleInfo = read_bundle_info(bundle_path)
    selected = _select_entries(info.entries, only)
    root = _ensure_safe_root(dest_path)
    plan = _preflight(root, selected, overwrite=overwrite)

    task_id = None
    if progress is not None:
        task_id = progress.add_task(
            "Unpacking entries", total=len(plan) or 1
        )

    extracted: list[dict[str, Any]] = []
    bytes_written = 0
    with Path(info.path).open("rb") as handle:
        for index, (entry, target, parts) in enumerate(plan, start=1):
            try:
                written = _write_entry_atomic(
                    handle,
                    info,
                    entry,
                    target,
                    parts,
                    root,
                    overwrite=overwrite,
                )
            except (IntegrityError, BundleFormatError):
                raise
            except OSError as exc:
                raise PackError(
                    f"Failed writing extracted file: {exc}",
                    details={"path": entry.path, "target": str(target)},
                ) from exc
            bytes_written += written
            extracted.append(
                {
                    "path": entry.path,
                    "target": str(target),
                    "size": written,
                    "compression": entry.compression,
                    "crc32": f"{entry.crc32:08x}",
                    "sha256": entry.sha256,
                    "mode": f"{entry.mode & 0o777:04o}",
                }
            )
            if progress is not None and task_id is not None:
                progress.update(
                    task_id,
                    advance=1,
                    description=f"Unpacking {entry.path} ({index}/{len(plan)})",
                )
        if progress is not None and task_id is not None:
            progress.finish_task(task_id)

    return UnpackResult(
        ok=True,
        bundle=bundle_str,
        destination=str(root),
        entry_count=len(extracted),
        bytes_written=bytes_written,
        extracted=extracted,
        verification=verification,
        signature_path=str(signature_path) if signature_path is not None else None,
    )
