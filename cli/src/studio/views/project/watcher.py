"""Polling file watcher interface for the studio project view.

The studio must work without optional third-party watcher packages, so this
module defines a small protocol plus a deterministic polling implementation.
The Textual view drives :meth:`PollingFileWatcher.poll` on an interval; headless
callers can call it directly.  No background threads are started here.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Optional, Protocol, runtime_checkable

from .models import FileSignature


DEFAULT_IGNORED_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        "__pycache__",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".venv",
        "venv",
        "node_modules",
        ".idea",
    }
)


class ChangeKind:
    CREATED = "created"
    MODIFIED = "modified"
    DELETED = "deleted"
    CREATED_DIR = "created_dir"
    DELETED_DIR = "deleted_dir"

    ALL = frozenset({CREATED, MODIFIED, DELETED, CREATED_DIR, DELETED_DIR})


@dataclass(frozen=True)
class WatchEvent:
    """A single change detected between two polling snapshots."""

    kind: str
    path: str
    rel_path: str
    old_signature: Optional[FileSignature] = None
    new_signature: Optional[FileSignature] = None
    timestamp: float = 0.0

    @property
    def is_directory(self) -> bool:
        return self.kind in (ChangeKind.CREATED_DIR, ChangeKind.DELETED_DIR)

    def to_dict(self) -> dict[str, object]:
        return {
            "kind": self.kind,
            "path": self.path,
            "rel_path": self.rel_path,
            "old_signature": self.old_signature.to_dict() if self.old_signature else None,
            "new_signature": self.new_signature.to_dict() if self.new_signature else None,
            "timestamp": self.timestamp,
        }


@runtime_checkable
class FileWatcher(Protocol):
    """Interface implemented by all project file watchers."""

    root: str

    def snapshot(self) -> dict[str, FileSignature]:
        """Return the current relative-path → signature mapping."""

    def poll(self) -> list[WatchEvent]:
        """Return changes since the previous poll (empty on the first poll)."""

    def reset(self) -> None:
        """Forget the previous snapshot."""


def _normalize_rel(path: str) -> str:
    return path.replace(os.sep, "/")


def diff_signatures(
    old: dict[str, FileSignature],
    new: dict[str, FileSignature],
    *,
    root: str = "",
    timestamp: Optional[float] = None,
    include_unchanged: bool = False,
) -> list[WatchEvent]:
    """Diff two relative-path snapshots deterministic sorted by path."""

    stamp = time.time() if timestamp is None else float(timestamp)
    events: list[WatchEvent] = []
    old_keys = set(old)
    new_keys = set(new)
    paths = sorted(old_keys | new_keys)
    base = Path(root) if root else None
    for rel in paths:
        before = old.get(rel)
        after = new.get(rel)
        if before == after and not include_unchanged:
            continue
        full = str(base / rel) if base is not None else rel
        is_dir = rel.endswith("/") or (after is not None and before is None and rel.endswith("/"))
        if before is None and after is not None:
            kind = ChangeKind.CREATED_DIR if is_dir else ChangeKind.CREATED
        elif before is not None and after is None:
            kind = ChangeKind.DELETED_DIR if is_dir else ChangeKind.DELETED
        else:
            kind = ChangeKind.MODIFIED
        events.append(
            WatchEvent(
                kind=kind,
                path=full,
                rel_path=rel.rstrip("/"),
                old_signature=before,
                new_signature=after,
                timestamp=stamp,
            )
        )
    return events


class PollingFileWatcher:
    """Portable mtime/size/inode polling watcher.

    Parameters mirror the filetree builder: hidden directories are included
    unless ignored, symlinks are recorded but never followed, and depth/entry
    limits keep scans bounded on very large workspaces.
    """

    def __init__(
        self,
        root: str | os.PathLike[str],
        *,
        max_depth: int = 4,
        max_entries: int = 2000,
        ignored_dirs: Iterable[str] = DEFAULT_IGNORED_DIRS,
        include_dirs: bool = True,
        follow_symlinks: bool = False,
    ) -> None:
        self.root = str(Path(root).expanduser())
        self.max_depth = max(0, int(max_depth))
        self.max_entries = max(1, int(max_entries))
        self.ignored_dirs = frozenset(ignored_dirs)
        self.include_dirs = bool(include_dirs)
        self.follow_symlinks = bool(follow_symlinks)
        self._previous: Optional[dict[str, FileSignature]] = None
        self.last_errors: list[str] = []

    def _scan(self) -> dict[str, FileSignature]:
        result: dict[str, FileSignature] = {}
        root_path = Path(self.root)
        self.last_errors = []
        if not root_path.is_dir():
            return result
        try:
            root_real = root_path.resolve()
        except OSError:
            root_real = root_path
        base_depth = len(root_real.parts)
        for current, dirs, files in os.walk(root_path, topdown=True, followlinks=self.follow_symlinks):
            current_path = Path(current)
            try:
                rel_dir = current_path.resolve().relative_to(root_real).as_posix()
            except (OSError, ValueError):
                dirs[:] = []
                continue
            depth = 0 if rel_dir == "." else rel_dir.count("/") + 1
            dirs[:] = sorted(d for d in dirs if d not in self.ignored_dirs)
            if depth >= self.max_depth:
                dirs[:] = []
            try:
                for name in sorted(files):
                    if len(result) >= self.max_entries:
                        break
                    full = current_path / name
                    rel = _normalize_rel(f"{rel_dir}/{name}" if rel_dir != "." else name)
                    try:
                        stat_result = full.stat(follow_symlinks=self.follow_symlinks)
                    except OSError as exc:
                        self.last_errors.append(f"{rel}: {exc}")
                        continue
                    result[rel] = FileSignature.from_stat(stat_result)
                if self.include_dirs:
                    for name in sorted(dirs):
                        if len(result) >= self.max_entries:
                            break
                        full = current_path / name
                        rel = _normalize_rel(f"{rel_dir}/{name}" if rel_dir != "." else name)
                        try:
                            stat_result = full.stat(follow_symlinks=False)
                        except OSError as exc:
                            self.last_errors.append(f"{rel}: {exc}")
                            continue
                        result[rel + "/"] = FileSignature.from_stat(stat_result)
            except OSError as exc:
                self.last_errors.append(f"{rel_dir}: {exc}")
            if len(result) >= self.max_entries:
                break
        return result

    def snapshot(self) -> dict[str, FileSignature]:
        return self._scan()

    def prime(self) -> dict[str, FileSignature]:
        self._previous = self._scan()
        return dict(self._previous)

    def poll(self) -> list[WatchEvent]:
        current = self._scan()
        if self._previous is None:
            self._previous = current
            return []
        previous = self._previous
        self._previous = current
        events = diff_signatures(previous, current, root=self.root)
        # Do not report file events for content inside a deleted directory when
        # the directory itself is already reported as deleted.
        deleted_dirs = {e.rel_path for e in events if e.kind == ChangeKind.DELETED_DIR}
        if deleted_dirs:
            events = [
                e
                for e in events
                if not (
                    not e.is_directory
                    and any(e.rel_path.startswith(d + "/") for d in deleted_dirs)
                )
            ]
        return events

    def reset(self) -> None:
        self._previous = None
        self.last_errors = []

    @property
    def has_snapshot(self) -> bool:
        return self._previous is not None


def make_watcher(
    root: str | os.PathLike[str],
    *,
    callback: Optional[Callable[[list[WatchEvent]], None]] = None,
    **kwargs: object,
) -> PollingFileWatcher:
    """Factory kept small so hosts can swap in another :class:`FileWatcher`."""

    watcher = PollingFileWatcher(root, **kwargs)  # type: ignore[arg-type]
    if callback is not None:
        original_poll = watcher.poll

        def _poll_with_callback() -> list[WatchEvent]:
            events = original_poll()
            if events:
                callback(events)
            return events

        watcher.poll = _poll_with_callback  # type: ignore[method-assign]
    return watcher


__all__ = [
    "ChangeKind",
    "DEFAULT_IGNORED_DIRS",
    "FileWatcher",
    "PollingFileWatcher",
    "WatchEvent",
    "diff_signatures",
    "make_watcher",
]
