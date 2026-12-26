"""Filesystem/path helpers shared by doctor checks."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Iterable, Optional


REPO_MARKERS = ("CMakeLists.txt", "VERSION", "qwan.pc.in", "include", "cli")


def find_repo_root(start: Optional[str] = None) -> Optional[str]:
    """Walk upward from *start* looking for the QWAN repository root."""

    current = Path(os.path.abspath(start or os.getcwd()))
    candidates = [current]
    try:
        candidates.extend(current.parents)
    except Exception:
        pass
    for candidate in candidates:
        if _looks_like_repo(candidate):
            return str(candidate)
    return None


def _looks_like_repo(path: Path) -> bool:
    if not path.is_dir():
        return False
    marker_hits = 0
    if (path / "CMakeLists.txt").is_file():
        marker_hits += 1
    if (path / "qwan.pc.in").is_file():
        marker_hits += 1
    if (path / "VERSION").is_file() and (path / "include" / "qbin").exists():
        marker_hits += 1
    if (path / "cli" / "src").is_dir() and (path / "src").is_dir():
        marker_hits += 1
    return marker_hits >= 2


def read_repo_version(repo_root: Optional[str]) -> str:
    if not repo_root:
        return "unknown"
    version_file = Path(repo_root) / "VERSION"
    try:
        text = version_file.read_text(encoding="utf-8").strip()
        return text or "unknown"
    except OSError:
        return "unknown"


def split_path_list(value: Optional[str]) -> list[str]:
    if not value:
        return []
    sep = os.pathsep
    return [part for part in (p.strip() for p in value.split(sep)) if part]


def unique_paths(paths: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for raw in paths:
        if not raw:
            continue
        expanded = os.path.abspath(os.path.expanduser(raw))
        key = os.path.normcase(expanded)
        if key in seen:
            continue
        seen.add(key)
        out.append(expanded)
    return out


def is_executable_file(path: str) -> bool:
    try:
        return os.path.isfile(path) and os.access(path, os.X_OK)
    except OSError:
        return False


def find_executable(name: str, path_env: Optional[str] = None) -> Optional[str]:
    search = path_env if path_env is not None else os.environ.get("PATH", "")
    for directory in split_path_list(search):
        candidate = os.path.join(directory, name)
        if is_executable_file(candidate):
            return os.path.abspath(candidate)
        if os.name == "nt":
            for suffix in (".exe", ".cmd", ".bat"):
                candidate_win = candidate + suffix
                if is_executable_file(candidate_win):
                    return os.path.abspath(candidate_win)
    return None


def human_bytes(num: int) -> str:
    value = float(num)
    units = ("B", "KiB", "MiB", "GiB", "TiB")
    for unit in units:
        if abs(value) < 1024.0 or unit == units[-1]:
            if unit == "B":
                return f"{int(value)} B"
            return f"{value:.2f} {unit}"
        value /= 1024.0
    return f"{num} B"


def safe_stat(path: str) -> Optional[os.stat_result]:
    try:
        return os.stat(path)
    except OSError:
        return None


def under_any(path: str, roots: Iterable[str]) -> bool:
    target = os.path.abspath(path)
    for root in roots:
        try:
            if os.path.commonpath([target, os.path.abspath(root)]) == os.path.abspath(root):
                return True
        except (ValueError, OSError):
            continue
    return False
