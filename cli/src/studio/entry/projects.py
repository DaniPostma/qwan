"""Project path/name resolution for the global ``qwan-studio`` entry point.

A project argument may be:

* a directory path (``.``, ``~/work/demo``, ``/abs/path``);
* a project config or model file (``demo/qwan.json``, ``demo/model.qms``);
* a bare project name resolved against the current directory, the Studio
  recents list, and ``QWAN_PROJECT_DIRS`` (``os.pathsep``-separated).

Resolution never creates or mutates files.  A directory does not need a
``qwan.json`` to be opened, but it is marked ``has_config`` so diagnostics can
warn about a potentially incomplete project.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Mapping, Optional

from .errors import EXIT_NOT_FOUND, StudioError

PROJECT_CONFIG = "qwan.json"
PROJECT_MARKERS = (PROJECT_CONFIG, ".qwan", "model.qms", "model.qbin")
MODEL_CANDIDATES = ("model.qms", "model.qbin")
MODEL_SUFFIXES = (".qms", ".qbin")


@dataclass(frozen=True)
class ProjectRef:
    """A resolved project directory and optional model/config metadata."""

    name: str
    path: Path
    source: str = "path"
    model: str = ""
    has_config: bool = False
    config_path: Optional[Path] = None

    @property
    def path_str(self) -> str:
        return str(self.path)

    @property
    def config_str(self) -> str:
        return str(self.config_path) if self.config_path is not None else ""

    def to_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "path": self.path_str,
            "source": self.source,
            "model": self.model,
            "has_config": self.has_config,
            "config_path": self.config_str or None,
        }


def _home(env: Mapping[str, str]) -> Path:
    raw = env.get("HOME")
    if raw:
        return Path(raw)
    try:
        return Path.home()
    except Exception:
        return Path("/")


def _expand(value: str, env: Mapping[str, str]) -> str:
    text = os.path.expandvars(value)
    if text == "~" or text.startswith("~/"):
        text = str(_home(env)) + text[1:]
    return text


def _state_path(env: Mapping[str, str]) -> Path:
    override = env.get("QWAN_STUDIO_STATE_DIR")
    if override:
        return Path(_expand(override, env)) / "shell.json"
    xdg = env.get("XDG_STATE_HOME")
    if xdg:
        return Path(_expand(xdg, env)) / "qwan" / "studio" / "shell.json"
    return _home(env) / ".local" / "state" / "qwan" / "studio" / "shell.json"


def recent_entries(env: Optional[Mapping[str, str]] = None) -> list[tuple[str, str]]:
    """Return ``(name, path)`` pairs from Studio shell state, if readable."""

    source = os.environ if env is None else env
    path = _state_path(source)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return []
    if not isinstance(data, Mapping):
        return []
    raw = data.get("recents")
    if not isinstance(raw, list):
        return []
    result: list[tuple[str, str]] = []
    for item in raw:
        if not isinstance(item, Mapping):
            continue
        name = str(item.get("name", "") or "").strip()
        value = str(item.get("path", "") or "").strip()
        if not value:
            continue
        result.append((name or Path(value).name or value, value))
    return result


def _project_name(path: Path, fallback: str = "") -> str:
    config = path / PROJECT_CONFIG
    if config.is_file():
        try:
            data = json.loads(config.read_text(encoding="utf-8"))
            identity = data.get("project", {}).get("identity", {}) if isinstance(data, Mapping) else {}
            if isinstance(identity, Mapping):
                name = str(identity.get("name", "") or "").strip()
                if name:
                    return name
        except Exception:
            pass
    return path.name or fallback or "qwan-project"


def _has_marker(path: Path) -> bool:
    for marker in PROJECT_MARKERS:
        candidate = path / marker
        if candidate.exists():
            return True
    return False


def _model_in(path: Path, explicit: str = "") -> str:
    if explicit:
        return explicit
    for name in MODEL_CANDIDATES:
        if (path / name).is_file():
            return name
    return ""


def make_project_ref(path: Path, *, source: str, model: str = "") -> ProjectRef:
    directory = path
    try:
        directory = path.resolve()
    except OSError:
        directory = Path(os.path.abspath(str(path)))
    config_path = directory / PROJECT_CONFIG
    has_config = config_path.is_file()
    return ProjectRef(
        name=_project_name(directory),
        path=directory,
        source=source,
        model=_model_in(directory, model),
        has_config=has_config,
        config_path=config_path if has_config else None,
    )


def _looks_like_path(value: str) -> bool:
    return (
        value in (".", "..")
        or value.startswith(("./", "../", "~/", "/", "~"))
        or os.sep in value
        or (os.altsep is not None and os.altsep in value)
    )


def _from_path_candidate(candidate: Path, env: Mapping[str, str]) -> Optional[ProjectRef]:
    if not candidate.exists():
        return None
    if candidate.is_dir():
        return make_project_ref(candidate, source="path")
    if candidate.is_file():
        suffix = candidate.suffix.lower()
        if suffix in MODEL_SUFFIXES:
            return make_project_ref(candidate.parent, source="path", model=candidate.name)
        if candidate.name == PROJECT_CONFIG:
            return make_project_ref(candidate.parent, source="path")
        raise StudioError(
            "E_PROJECT_NOT_A_DIRECTORY",
            f"project path is not a directory: {candidate}",
            EXIT_NOT_FOUND,
            hints=("Pass a project directory, qwan.json, or model.qms/model.qbin artifact",),
        )
    return None


def _search_dirs(env: Mapping[str, str]) -> list[Path]:
    roots: list[Path] = []
    raw = env.get("QWAN_PROJECT_DIRS", "")
    if raw:
        for entry in raw.split(os.pathsep):
            entry = entry.strip()
            if not entry:
                continue
            roots.append(Path(_expand(entry, env)))
    try:
        cwd = Path.cwd()
    except OSError:
        cwd = Path(".")
    roots.append(cwd)
    return roots


def _matching_recent(
    value: str,
    env: Mapping[str, str],
) -> Optional[ProjectRef]:
    folded = value.casefold()
    for name, raw_path in recent_entries(env):
        expanded = Path(_expand(raw_path, env))
        if name.casefold() == folded or expanded.name.casefold() == folded:
            if expanded.is_dir():
                return make_project_ref(expanded, source="recent")
    return None


def resolve_project(
    value: str,
    *,
    cwd: Optional[Path] = None,
    env: Optional[Mapping[str, str]] = None,
) -> ProjectRef:
    """Resolve *value* to a :class:`ProjectRef` or raise ``E_PROJECT_NOT_FOUND``."""

    source_env = os.environ if env is None else env
    text = str(value).strip()
    if not text:
        raise StudioError("E_USAGE", "project must not be empty", 2)

    expanded = _expand(text, source_env)
    candidate = Path(expanded)
    if not candidate.is_absolute() and cwd is not None:
        candidate = cwd / candidate

    if _looks_like_path(text) or candidate.exists():
        found = _from_path_candidate(candidate, source_env)
        if found is not None:
            return found
        if _looks_like_path(text):
            raise StudioError(
                "E_PROJECT_NOT_FOUND",
                f"project path not found: {text}",
                EXIT_NOT_FOUND,
                hints=("Check the path or run 'qwan-studio --help' for project resolution rules",),
                detail={"path": expanded},
            )

    recent = _matching_recent(text, source_env)
    if recent is not None:
        return recent

    searched: list[str] = []
    for root in _search_dirs(source_env):
        searched.append(str(root))
        for child in (root / text,):
            if child.is_dir():
                return make_project_ref(child, source="search")
        if root.name.casefold() == text.casefold() and root.is_dir() and _has_marker(root):
            return make_project_ref(root, source="search")

    raise StudioError(
        "E_PROJECT_NOT_FOUND",
        f"project '{text}' was not found",
        EXIT_NOT_FOUND,
        hints=(
            "Pass a path (for example './my-project') or set QWAN_PROJECT_DIRS",
            "Recent projects are resolved from the Studio shell state file",
        ),
        detail={"searched": searched},
    )


def discover_project_names(
    *,
    cwd: Optional[Path] = None,
    env: Optional[Mapping[str, str]] = None,
    limit: int = 200,
) -> list[tuple[str, str]]:
    """Discover completable ``(value, description)`` project candidates.

    Values favour relative names for projects under the current directory and
    absolute paths for recents elsewhere so they can be inserted directly on a
    command line.  Duplicate paths are removed while preserving order.
    """

    source_env = os.environ if env is None else env
    base = Path.cwd() if cwd is None else Path(cwd)
    seen_paths: set[str] = set()
    ordered: list[tuple[str, str]] = []

    def add(value: str, description: str, path_key: str) -> None:
        if not value or path_key in seen_paths:
            return
        seen_paths.add(path_key)
        ordered.append((value, description))

    for name, raw_path in recent_entries(source_env):
        expanded = _expand(raw_path, source_env)
        if not Path(expanded).is_dir():
            continue
        add(expanded, f"recent project: {name}", os.path.abspath(expanded))

    roots = _search_dirs(source_env)
    if cwd is not None:
        roots = [base] + [root for root in roots if str(root) != str(base)]
    scan_roots: list[Path] = []
    seen_roots: set[str] = set()
    for root in roots[:8]:
        key = os.path.abspath(str(root))
        if key not in seen_roots:
            seen_roots.add(key)
            scan_roots.append(root)

    try:
        for root in scan_roots:
            if not root.is_dir():
                continue
            entries = sorted(root.iterdir(), key=lambda item: item.name.casefold())
            for entry in entries:
                if len(ordered) >= limit:
                    break
                if not entry.is_dir() or entry.name.startswith("."):
                    continue
                if not _has_marker(entry):
                    continue
                try:
                    relative = str(entry.relative_to(base))
                except ValueError:
                    relative = str(entry)
                display = "./" + relative if relative != "." and not os.path.isabs(relative) and not relative.startswith(".") else relative
                add(display, "project", os.path.abspath(str(entry)))
    except OSError:
        pass

    return ordered[:limit]


__all__ = [
    "MODEL_CANDIDATES",
    "PROJECT_CONFIG",
    "PROJECT_MARKERS",
    "ProjectRef",
    "discover_project_names",
    "make_project_ref",
    "recent_entries",
    "resolve_project",
]
