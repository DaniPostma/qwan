"""Polling file watcher with debounce for ``qwan compile --watch``."""

from __future__ import annotations

import os
import re
import threading
import time
from pathlib import Path
from typing import Iterable, Optional

from .manifest import manifest_candidates
from .models import CompileOptions

_IMPORT_RE = re.compile(r"""\bimport\s+(?:"([^"]+)"|'([^']+)'|\[\s*([^\]]*)\s*\])""")
_QUOTED_RE = re.compile(r""""([^"]+)"|'([^']+)'""")

SKIP_DIRS = frozenset(
    {".git", "__pycache__", ".pytest_cache", ".qwan", ".mypy_cache", ".ruff_cache", "node_modules"}
)
MAX_WATCH_FILES = 20000


def spec_imports(source_text: str) -> list[str]:
    """Best-effort extraction of ``import "path"`` entries from a model spec."""

    found: list[str] = []
    for match in _IMPORT_RE.finditer(source_text or ""):
        direct = match.group(1) or match.group(2)
        if direct:
            found.append(direct)
            continue
        block = match.group(3) or ""
        for quoted in _QUOTED_RE.finditer(block):
            path = quoted.group(1) or quoted.group(2)
            if path:
                found.append(path)
    seen: set[str] = set()
    out: list[str] = []
    for item in found:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def collect_watch_paths(options: CompileOptions, source_text: str) -> list[Path]:
    """Files/directories whose changes should trigger a recompile."""

    paths: list[Path] = []
    if options.source_path is not None:
        spec_path = options.source_path.resolve()
        paths.append(spec_path)
        base = spec_path.parent
        for imported in spec_imports(source_text):
            candidate = Path(imported)
            if not candidate.is_absolute():
                candidate = base / candidate
            paths.append(candidate.resolve())
    if options.dataset_path is not None:
        paths.append(options.dataset_path.resolve())
    if options.tokenizer_path is not None:
        paths.append(options.tokenizer_path.resolve())
    unique: list[Path] = []
    seen: set[Path] = set()
    for path in paths:
        if path not in seen:
            seen.add(path)
            unique.append(path)
    return unique


def _ignored_paths(options: CompileOptions) -> set[Path]:
    ignored: set[Path] = set()
    out = options.output_path.expanduser().resolve()
    ignored.add(out)
    for candidate in manifest_candidates(out):
        ignored.add(candidate.resolve())
    if options.manifest_override is not None:
        ignored.add(options.manifest_override.expanduser().resolve())
    return ignored


def snapshot_paths(paths: Iterable[Path], ignored: Optional[set[Path]] = None) -> dict[str, tuple[int, int]]:
    """Map existing watched paths to ``(mtime_ns, size)``."""

    ignored = ignored or set()
    state: dict[str, tuple[int, int]] = {}
    count = 0
    for raw_path in paths:
        path = Path(raw_path)
        try:
            resolved = path.resolve()
        except OSError:
            resolved = path
        if resolved in ignored:
            continue
        try:
            if path.is_dir():
                for root, dirs, files in os.walk(path):
                    dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
                    root_path = Path(root)
                    for name in sorted(files):
                        candidate = root_path / name
                        try:
                            candidate_resolved = candidate.resolve()
                        except OSError:
                            candidate_resolved = candidate
                        if candidate_resolved in ignored:
                            continue
                        try:
                            st = candidate.stat()
                        except OSError:
                            continue
                        if (st.st_mode & 0o170000) != 0o100000:
                            continue
                        state[str(candidate_resolved)] = (st.st_mtime_ns, st.st_size)
                        count += 1
                        if count >= MAX_WATCH_FILES:
                            return state
            elif path.is_file():
                try:
                    st = path.stat()
                except OSError:
                    continue
                state[str(resolved)] = (st.st_mtime_ns, st.st_size)
                count += 1
        except OSError:
            continue
    return state


def diff_snapshots(old: dict[str, tuple[int, int]], new: dict[str, tuple[int, int]]) -> list[str]:
    changed: list[str] = []
    for key in sorted(set(old) | set(new)):
        if old.get(key) != new.get(key):
            changed.append(key)
    return changed


class WatchSession:
    """Debounced polling watcher.

    ``baseline()`` captures the initial state (call before the first compile).
    ``wait_for_change(stop_event)`` blocks until the watched inputs change and
    remain quiet for ``debounce`` seconds, then returns the changed paths. If a
    file changes while a compile is running, the next wait detects it because
    the baseline predates that compile.
    """

    def __init__(
        self,
        paths: Iterable[Path],
        *,
        debounce: float = 0.35,
        poll_interval: float = 0.2,
        ignored: Optional[set[Path]] = None,
    ) -> None:
        self.paths = [Path(p) for p in paths]
        self.debounce = max(0.0, float(debounce))
        self.poll_interval = max(0.01, float(poll_interval))
        self.ignored = ignored or set()
        self._last_snapshot: dict[str, tuple[int, int]] = {}
        self._initialized = False

    def baseline(self) -> dict[str, tuple[int, int]]:
        self._last_snapshot = snapshot_paths(self.paths, self.ignored)
        self._initialized = True
        return dict(self._last_snapshot)

    def snapshot(self) -> dict[str, tuple[int, int]]:
        return snapshot_paths(self.paths, self.ignored)

    def extend_paths(self, paths: Iterable[Path]) -> None:
        """Add newly imported/dependency paths without triggering a rerun."""

        added: list[Path] = []
        existing = set(self.paths)
        for raw in paths:
            path = Path(raw)
            if path in existing:
                continue
            existing.add(path)
            self.paths.append(path)
            added.append(path)
        if added and self._initialized:
            self._last_snapshot.update(snapshot_paths(added, self.ignored))

    def wait_for_change(self, stop_event: threading.Event) -> Optional[list[str]]:
        if not self._initialized:
            self.baseline()
        base = self._last_snapshot
        while not stop_event.is_set():
            if stop_event.wait(self.poll_interval):
                return None
            current = self.snapshot()
            if current == base:
                continue
            # Change detected: collect changed paths and let changes settle.
            changed: set[str] = set(diff_snapshots(base, current))
            last_snap = current
            last_change = time.monotonic()
            while True:
                remaining = self.debounce - (time.monotonic() - last_change)
                if remaining <= 0:
                    break
                wait_time = max(0.01, min(self.poll_interval, remaining))
                if stop_event.wait(wait_time):
                    return None
                nxt = self.snapshot()
                if nxt != last_snap:
                    changed.update(diff_snapshots(last_snap, nxt))
                    last_snap = nxt
                    last_change = time.monotonic()
            self._last_snapshot = last_snap
            if stop_event.is_set():
                return None
            return sorted(changed)
        return None


def make_watch_session(options: CompileOptions, source_text: str) -> WatchSession:
    return WatchSession(
        collect_watch_paths(options, source_text),
        debounce=options.debounce,
        poll_interval=options.poll_interval,
        ignored=_ignored_paths(options),
    )
