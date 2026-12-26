"""Project layout markers, workspace directories, and path helpers."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional

from .errors import ValidationError
from .io import is_within, validate_relative_path
from .templates import LAYOUT_DIRECTORIES

PROJECT_FILE = "qwan.json"
METADATA_DIR = ".qwan"
METADATA_FILE = ".qwan/project.json"
README_FILE = "README.md"
PROJECT_MARKERS = (PROJECT_FILE,)
LAYOUT_ROOT_DIRS = LAYOUT_DIRECTORIES


@dataclass(frozen=True)
class ProjectPaths:
    """Resolved filesystem paths for a project root."""

    root: Path
    config_path: Path
    metadata_path: Path
    readme_path: Path
    corpus_dir: Path
    models_dir: Path
    adapters_dir: Path
    traces_dir: Path
    indexes_dir: Path
    logs_dir: Path

    def as_dict(self) -> Dict[str, str]:
        return {
            "root": self.root.as_posix(),
            "config": self.config_path.as_posix(),
            "metadata": self.metadata_path.as_posix(),
            "readme": self.readme_path.as_posix(),
            "corpus": self.corpus_dir.as_posix(),
            "models": self.models_dir.as_posix(),
            "adapters": self.adapters_dir.as_posix(),
            "traces": self.traces_dir.as_posix(),
            "indexes": self.indexes_dir.as_posix(),
            "logs": self.logs_dir.as_posix(),
        }


def resolve_project_paths(
    root: Path,
    config: Optional[Mapping[str, Any]] = None,
) -> ProjectPaths:
    """Resolve the canonical layout paths relative to *root*.

    ``project.workspace.data_dir`` and ``models_dir`` in qwan.json are honoured
    for corpus/models when they point to safe relative paths; the remaining
    first-open folders have fixed names because the schema does not define
    dedicated knobs for them.
    """
    base = Path(root).expanduser().resolve(strict=False)
    data_rel = "corpus"
    models_rel = "models"
    if isinstance(config, Mapping):
        project_section = config.get("project")
        workspace = project_section.get("workspace", {}) if isinstance(project_section, Mapping) else {}
        if isinstance(workspace, Mapping):
            candidate_data = workspace.get("data_dir")
            if isinstance(candidate_data, str) and candidate_data not in ("", "."):
                try:
                    data_rel = validate_relative_path(candidate_data).as_posix()
                except ValidationError:
                    data_rel = "corpus"
            candidate_models = workspace.get("models_dir")
            if isinstance(candidate_models, str) and candidate_models not in ("", "."):
                try:
                    models_rel = validate_relative_path(candidate_models).as_posix()
                except ValidationError:
                    models_rel = "models"
    return ProjectPaths(
        root=base,
        config_path=base / PROJECT_FILE,
        metadata_path=base / METADATA_FILE,
        readme_path=base / README_FILE,
        corpus_dir=base / data_rel,
        models_dir=base / models_rel,
        adapters_dir=base / "adapters",
        traces_dir=base / "traces",
        indexes_dir=base / "indexes",
        logs_dir=base / "logs",
    )


def layout_directories() -> List[str]:
    return list(LAYOUT_DIRECTORIES)


def missing_layout_directories(paths: ProjectPaths) -> List[str]:
    """Return relative names of standard first-open folders that are absent."""
    mapping = {
        "corpus": paths.corpus_dir,
        "models": paths.models_dir,
        "adapters": paths.adapters_dir,
        "traces": paths.traces_dir,
        "indexes": paths.indexes_dir,
        "logs": paths.logs_dir,
    }
    missing: List[str] = []
    for name in LAYOUT_DIRECTORIES:
        directory = mapping[name]
        if not directory.is_dir():
            try:
                rel = directory.relative_to(paths.root).as_posix()
            except ValueError:
                rel = name
            missing.append(rel)
    return missing


def project_marker(root: Path) -> Path:
    return Path(root) / PROJECT_FILE


def has_project_marker(directory: Path) -> bool:
    marker = Path(directory) / PROJECT_FILE
    return marker.is_file()


def find_project_root(
    start: Optional[Path] = None,
    *,
    stop_at: Optional[Path] = None,
) -> Optional[Path]:
    """Walk upward from *start* and return the nearest directory with qwan.json."""
    try:
        current = Path(start).expanduser() if start is not None else Path.cwd()
        current = current.resolve(strict=False)
    except OSError:
        current = Path.cwd()
    if current.is_file():
        current = current.parent
    stop_resolved: Optional[Path] = None
    if stop_at is not None:
        stop_resolved = Path(stop_at).expanduser().resolve(strict=False)
    visited = set()
    while True:
        key = str(current)
        if key in visited:
            break
        visited.add(key)
        if has_project_marker(current):
            return current
        if stop_resolved is not None and current == stop_resolved:
            return None
        parent = current.parent
        if parent == current:
            return None
        current = parent


def discover_projects(
    base: Optional[Path] = None,
    *,
    max_depth: int = 3,
    skip_hidden: bool = True,
) -> List[Path]:
    """Find project roots beneath *base* up to *max_depth* levels deep."""
    try:
        start = Path(base).expanduser().resolve() if base is not None else Path.cwd().resolve()
    except OSError:
        return []
    if not start.is_dir():
        return []
    found: List[Path] = []
    if has_project_marker(start):
        found.append(start)
    skip_names = {".git", ".hg", ".svn", "node_modules", "__pycache__", ".venv", "venv"}
    queue: List[tuple[Path, int]] = [(start, 0)]
    while queue:
        directory, depth = queue.pop(0)
        if depth >= max_depth:
            continue
        try:
            entries = sorted(directory.iterdir(), key=lambda p: p.name)
        except OSError:
            continue
        for entry in entries:
            try:
                if not entry.is_dir() or entry.is_symlink():
                    continue
            except OSError:
                continue
            if entry.name in skip_names:
                continue
            if skip_hidden and entry.name.startswith("."):
                continue
            if has_project_marker(entry):
                found.append(entry.resolve())
                # Do not descend into a discovered project's internals.
                continue
            queue.append((entry, depth + 1))
    unique: List[Path] = []
    seen = set()
    for path in found:
        key = str(path)
        if key not in seen:
            seen.add(key)
            unique.append(path)
    return unique


def safe_project_path(root: Path, relative: str) -> Path:
    """Join *relative* under *root*, refusing escapes and symlink escapes."""
    rel = validate_relative_path(relative)
    candidate = (Path(root) / rel)
    if not is_within(candidate, Path(root)):
        raise ValidationError(
            f"path '{relative}' escapes the project root",
            issues=[f"{relative}: outside project root"],
        )
    return candidate
