"""Pure filesystem discovery of studio view modules and local models.

This module intentionally has no Textual or Rich imports so the non-TTY
fallback and the state layer can share it.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

from .constants import MODEL_SUFFIXES, TAB_LABELS


@dataclass(frozen=True)
class ViewSpec:
    """Describes where an optional studio view module lives."""

    tab: str
    label: str
    modules: tuple[str, ...]
    rel_paths: tuple[str, ...]
    description: str
    cli_hint: str = ""
    builtin: bool = False


VIEW_SPECS: dict[str, ViewSpec] = {
    "home": ViewSpec(
        tab="home",
        label="Home",
        modules=(),
        rel_paths=(),
        description="Built-in workspace overview, quick actions and recent work.",
        builtin=True,
    ),
    "models": ViewSpec(
        tab="models",
        label="Models",
        modules=("studio.explorer", "studio.models"),
        rel_paths=("studio/explorer", "studio/models"),
        description="Model explorer view provided by the studio explorer module.",
        cli_hint="qwan models list",
    ),
    "graph": ViewSpec(
        tab="graph",
        label="Graph",
        modules=("studio.graph", "studio.graph.view"),
        rel_paths=("studio/graph",),
        description="Model graph editor and model-spec view.",
        cli_hint="qwan compile --help",
    ),
    "train": ViewSpec(
        tab="train",
        label="Train",
        modules=("studio.train", "studio.train.view"),
        rel_paths=("studio/train",),
        description="Training dashboard with runs, checkpoints and metrics.",
        cli_hint="qwan train --help",
    ),
    "inspect": ViewSpec(
        tab="inspect",
        label="Inspect",
        modules=("studio.explorer", "studio.inspect"),
        rel_paths=("studio/explorer", "studio/inspect"),
        description="qbin and model inspection view.",
        cli_hint="qwan inspect --help",
    ),
    "compiler": ViewSpec(
        tab="compiler",
        label="Compiler/Jobs",
        modules=("studio.compiler", "studio.jobs"),
        rel_paths=("studio/compiler", "studio/jobs"),
        description="Compiler workbench and build job queue.",
        cli_hint="qwan compile --help",
    ),
    "settings": ViewSpec(
        tab="settings",
        label="Settings",
        modules=("studio.settings",),
        rel_paths=("studio/settings",),
        description="Extended studio settings view.",
        cli_hint="qwan config list",
    ),
}


def src_root() -> Path:
    """Return the ``cli/src`` root that contains the feature packages."""
    # .../cli/src/commands/studio/discovery.py -> parents[2] == cli/src
    return Path(__file__).resolve().parents[2]


def repo_root() -> Path:
    return src_root().parent.parent


def qwan_home() -> Path:
    env = os.environ.get("QWAN_HOME")
    if env:
        return Path(env).expanduser()
    return Path.home() / ".qwan"


def module_display_path(spec: ViewSpec) -> str:
    if not spec.rel_paths:
        return ""
    return f"cli/src/{spec.rel_paths[0]}"


def _directory_has_python(directory: Path) -> bool:
    try:
        if not directory.is_dir():
            return False
        for _name, _dirs, files in os.walk(directory):
            for filename in files:
                if filename.endswith(".py"):
                    return True
            # Only descend one extra package level; enough for view packages.
            break
        for entry in directory.iterdir():
            if entry.is_dir():
                for _n, _d, files in os.walk(entry):
                    if any(name.endswith(".py") for name in files):
                        return True
                    break
            elif entry.name.endswith(".py"):
                return True
    except OSError:
        return False
    return False


def find_view_module(spec: ViewSpec) -> tuple[str | None, str]:
    """Locate an installed view module.

    Returns ``(module_name, expected_location)``. ``module_name`` is ``None``
    when the module has not been installed yet.
    """
    root = src_root()
    expected = module_display_path(spec)
    for module_name in spec.modules:
        rel = Path(*module_name.split("."))
        py_file = root / rel.with_suffix(".py")
        pkg_init = root / rel / "__init__.py"
        pkg_dir = root / rel
        if py_file.is_file() or pkg_init.is_file():
            return module_name, expected
        if pkg_dir.is_dir() and _directory_has_python(pkg_dir):
            # Namespace-style package with real modules inside.
            return module_name, expected
    return None, expected


@dataclass(frozen=True)
class ModuleStatus:
    tab: str
    label: str
    status: str  # "builtin" | "installed" | "missing"
    module: str | None
    path: str
    description: str
    cli_hint: str = ""

    def as_dict(self) -> dict[str, str | None]:
        return {
            "tab": self.tab,
            "label": self.label,
            "status": self.status,
            "module": self.module,
            "path": self.path,
            "description": self.description,
            "cli_hint": self.cli_hint,
        }


def discover_modules() -> list[ModuleStatus]:
    result: list[ModuleStatus] = []
    for tab, spec in VIEW_SPECS.items():
        if spec.builtin:
            result.append(
                ModuleStatus(
                    tab=tab,
                    label=spec.label,
                    status="builtin",
                    module=None,
                    path=module_display_path(spec),
                    description=spec.description,
                    cli_hint=spec.cli_hint,
                )
            )
            continue
        module_name, expected = find_view_module(spec)
        result.append(
            ModuleStatus(
                tab=tab,
                label=spec.label,
                status="installed" if module_name else "missing",
                module=module_name,
                path=expected,
                description=spec.description,
                cli_hint=spec.cli_hint,
            )
        )
    return result


@dataclass(frozen=True)
class ModelCandidate:
    path: str
    title: str
    kind: str
    size: int = 0
    modified: float = 0.0
    source: str = "workspace"

    def as_dict(self) -> dict[str, object]:
        return {
            "path": self.path,
            "title": self.title,
            "kind": self.kind,
            "size": self.size,
            "modified": self.modified,
            "source": self.source,
        }


def _kind_for(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix == ".qbin":
        return "qbin model"
    if suffix == ".qms":
        return "model spec"
    if suffix == ".weights" or suffix == ".qstate":
        return "state weights"
    if suffix == ".qpack":
        return "packed model"
    return "artifact"


def _iter_files(base: Path, max_depth: int, limit: int) -> Iterable[Path]:
    if not base.is_dir():
        return
    count = 0
    base_depth = len(base.parts)
    for root, dirs, files in os.walk(base):
        current = Path(root)
        depth = len(current.parts) - base_depth
        dirs[:] = sorted(
            d for d in dirs if not d.startswith(".") and d not in {"__pycache__", "node_modules"}
        )
        if depth >= max_depth:
            dirs[:] = []
        for name in sorted(files):
            yield current / name
            count += 1
            if count >= limit:
                return


def discover_models(
    workspace: Path,
    recent_paths: Iterable[str] = (),
    limit: int = 80,
) -> list[ModelCandidate]:
    """Find local model artifacts in the workspace and QWAN home.

    Results are deterministic (newest first, then path) and never touch the
    network. Missing recent paths are still listed so the user can see that a
    previously selected model moved away.
    """
    seen: set[str] = set()
    workspace = workspace.expanduser()
    roots: list[tuple[Path, str]] = [
        (workspace, "workspace"),
        (workspace / "models", "workspace/models"),
        (workspace / "compiled", "workspace/compiled"),
        (qwan_home() / "models", "QWAN_HOME/models"),
    ]
    candidates: list[ModelCandidate] = []
    workspace_resolved = workspace.resolve() if workspace.exists() else workspace

    for base, source in roots:
        if not base.is_dir():
            continue
        for path in _iter_files(base, max_depth=2, limit=400):
            if path.suffix.lower() not in MODEL_SUFFIXES:
                continue
            try:
                resolved = path.resolve()
            except OSError:
                resolved = path
            key = str(resolved)
            if key in seen or resolved == workspace_resolved:
                continue
            seen.add(key)
            try:
                stat = path.stat()
                size = stat.st_size
                modified = stat.st_mtime
            except OSError:
                size = 0
                modified = 0.0
            try:
                title = str(path.relative_to(workspace))
            except ValueError:
                title = str(path)
            candidates.append(
                ModelCandidate(
                    path=key,
                    title=title,
                    kind=_kind_for(path),
                    size=size,
                    modified=modified,
                    source=source,
                )
            )
            if len(candidates) >= limit * 2:
                break
        if len(candidates) >= limit * 2:
            break

    for raw in recent_paths:
        if not raw:
            continue
        path = Path(raw).expanduser()
        key = str(path)
        if key in seen:
            continue
        seen.add(key)
        if path.exists():
            try:
                stat = path.stat()
                size = stat.st_size
                modified = stat.st_mtime
            except OSError:
                size = 0
                modified = 0.0
            candidates.append(
                ModelCandidate(
                    path=key,
                    title=path.name or key,
                    kind=_kind_for(path),
                    size=size,
                    modified=modified,
                    source="recent",
                )
            )
        else:
            candidates.append(
                ModelCandidate(
                    path=key,
                    title=path.name or key,
                    kind="missing " + _kind_for(path),
                    size=0,
                    modified=0.0,
                    source="recent",
                )
            )

    candidates.sort(key=lambda c: (c.source == "recent" and not Path(c.path).exists(), -c.modified, c.path))
    return candidates[:limit]


def model_tab_hint(tab: str) -> str:
    return TAB_LABELS.get(tab, tab)
