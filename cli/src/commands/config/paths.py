"""Configuration path discovery and layer precedence for QWAN.

Layer order (highest to lowest precedence):

1. ``env``      — ``QWAN_*`` environment variables (per schema field).
2. ``project``  — nearest project config found from the working directory
                  upward (``qwan.toml``, ``qwan.json``, ``.qwan/config.toml``,
                  ``.qwan/config.json``), or an explicit ``--config`` file.
3. ``user``     — XDG/platform user config (``$XDG_CONFIG_HOME/qwan/config.toml``
                  or ``~/.config/qwan/config.toml``; Windows ``%APPDATA%``).
4. ``system``   — system-wide config (``/etc/qwan/config.toml``; Windows
                  ``%PROGRAMDATA%``).
5. ``default``  — schema defaults.

The module is dependency-free and testable without touching the filesystem.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping, Optional

LAYERS = ("env", "project", "user", "system", "default")
FILE_LAYERS = ("project", "user", "system")
SCOPES = ("project", "user", "system")
FORMATS = ("toml", "json")

PROJECT_FILENAMES = (
    "qwan.toml",
    "qwan.json",
    os.path.join(".qwan", "config.toml"),
    os.path.join(".qwan", "config.json"),
)

_ENV = os.environ


def _env_get(env: Mapping[str, str], name: str) -> Optional[str]:
    value = env.get(name)
    if value is None:
        return None
    value = value.strip()
    return value or None


def infer_format(path: "str | os.PathLike[str]", format_hint: Optional[str] = None) -> str:
    """Infer config format from a hint or file suffix (default TOML)."""

    if format_hint:
        normalized = format_hint.lower().lstrip(".")
        if normalized in FORMATS:
            return normalized
        if normalized in ("tml",):
            return "toml"
        raise ValueError(f"unsupported config format {format_hint!r}; use toml or json")
    suffix = Path(path).suffix.lower()
    if suffix == ".json":
        return "json"
    if suffix in (".toml", ".tml"):
        return "toml"
    return "toml"


def _default_home(env: Mapping[str, str]) -> Path:
    home = _env_get(env, "HOME") or _env_get(env, "USERPROFILE")
    if home:
        return Path(home)
    return Path.home()


def user_config_path(env: Mapping[str, str] = _ENV) -> Path:
    """Return the user config file path for the current platform."""

    explicit = _env_get(env, "QWAN_USER_CONFIG")
    if explicit:
        return Path(explicit).expanduser()

    if os.name == "nt" or _env_get(env, "APPDATA"):
        appdata = _env_get(env, "APPDATA")
        if appdata:
            return Path(appdata) / "qwan" / "config.toml"

    xdg = _env_get(env, "XDG_CONFIG_HOME")
    if xdg:
        return Path(xdg).expanduser() / "qwan" / "config.toml"

    home = _default_home(env)
    if os.name == "nt":
        return home / "AppData" / "Roaming" / "qwan" / "config.toml"
    return home / ".config" / "qwan" / "config.toml"


def system_config_path(env: Mapping[str, str] = _ENV) -> Path:
    """Return the system-wide config file path for the current platform."""

    explicit = _env_get(env, "QWAN_SYSTEM_CONFIG")
    if explicit:
        return Path(explicit)

    if os.name == "nt" or _env_get(env, "PROGRAMDATA"):
        programdata = _env_get(env, "PROGRAMDATA")
        if programdata:
            return Path(programdata) / "qwan" / "config.toml"

    return Path("/etc/qwan/config.toml")


@dataclass
class ConfigPaths:
    """Discovered config locations for one invocation."""

    cwd: Path
    project_path: Path
    project_root: Path
    project_found: bool
    user_path: Path
    system_path: Path
    explicit_config: Optional[Path] = None
    _default_paths: dict[str, Path] = field(default_factory=dict, repr=False)

    def path_for(self, layer: str) -> Optional[Path]:
        if layer == "project":
            if self.explicit_config is not None:
                return self.explicit_config
            return self.project_path
        if layer == "user":
            return self.user_path
        if layer == "system":
            return self.system_path
        return None

    def origin_for(self, layer: str) -> str:
        if layer == "env":
            return "environment"
        if layer == "default":
            return "schema defaults"
        path = self.path_for(layer)
        return str(path) if path is not None else layer

    def target_path(self, scope: str = "user", explicit_file: Optional["str | os.PathLike[str]"] = None) -> Path:
        """Resolve the file written by ``set``/``unset``/``edit``."""

        if explicit_file is not None:
            candidate = Path(explicit_file).expanduser()
            if not candidate.is_absolute():
                candidate = self.cwd / candidate
            return candidate
        if scope not in SCOPES:
            raise ValueError(f"unknown config scope {scope!r}; use one of {', '.join(SCOPES)}")
        if scope == "project":
            if self.explicit_config is not None:
                return self.explicit_config
            if self.project_found:
                return self.project_path
            return self.project_root / "qwan.toml"
        if scope == "user":
            return self.user_path
        return self.system_path

    def existing_files(self) -> list[tuple[str, Path]]:
        """Return existing file layers in precedence order."""

        result: list[tuple[str, Path]] = []
        for layer in FILE_LAYERS:
            path = self.path_for(layer)
            if path is not None and path.exists():
                result.append((layer, path))
        return result

    def describe(self) -> dict[str, object]:
        layers = []
        for layer in ("env", "project", "user", "system", "default"):
            entry: dict[str, object] = {"layer": layer, "origin": self.origin_for(layer)}
            path = self.path_for(layer)
            if path is not None:
                entry["path"] = str(path)
                entry["exists"] = path.exists()
            layers.append(entry)
        return {
            "cwd": str(self.cwd),
            "project_root": str(self.project_root),
            "project_found": self.project_found,
            "explicit_config": str(self.explicit_config) if self.explicit_config else None,
            "layers": layers,
        }


def find_project_config(
    cwd: "str | os.PathLike[str]",
    env: Mapping[str, str] = _ENV,
) -> tuple[Optional[Path], Path]:
    """Search from ``cwd`` upward for a project config.

    Stops after checking the repository root (the first ancestor containing
    ``.git``) so unrelated configs outside the repository are not picked up.
    """

    start = Path(cwd).expanduser()
    try:
        start = start.resolve()
    except OSError:
        pass
    if start.is_file():
        start = start.parent
    current = start
    git_root: Optional[Path] = None
    while True:
        for name in PROJECT_FILENAMES:
            candidate = current / name
            if candidate.is_file():
                return candidate, current
        if git_root is None and (current / ".git").exists():
            git_root = current
        parent = current.parent
        if parent == current:
            break
        if git_root is not None and current == git_root:
            break
        current = parent
    root = git_root or start
    return None, root


def discover_paths(
    cwd: Optional["str | os.PathLike[str]"] = None,
    env: Optional[Mapping[str, str]] = None,
    explicit_config: Optional["str | os.PathLike[str]"] = None,
) -> ConfigPaths:
    """Discover all config paths for the current environment."""

    environment = _ENV if env is None else env
    base_cwd = Path(cwd).expanduser() if cwd is not None else Path.cwd()
    try:
        base_cwd = base_cwd.resolve()
    except OSError:
        pass

    explicit: Optional[Path] = None
    if explicit_config is not None:
        explicit = Path(explicit_config).expanduser()
    elif _env_get(environment, "QWAN_CONFIG") or _env_get(environment, "QWAN_CONFIG_FILE"):
        raw = _env_get(environment, "QWAN_CONFIG") or _env_get(environment, "QWAN_CONFIG_FILE")
        explicit = Path(str(raw)).expanduser()
    if explicit is not None and not explicit.is_absolute():
        explicit = base_cwd / explicit

    project_path, project_root = find_project_config(base_cwd, environment)
    project_found = project_path is not None

    if explicit is not None:
        if explicit.is_dir():
            explicit = explicit / "config.toml"
        if not project_found:
            project_path = explicit
            project_root = explicit.parent
        # When an explicit file is given it is always the project layer path.
        project_found = project_found or explicit.is_file()

    if project_path is None:
        project_path = project_root / "qwan.toml"

    return ConfigPaths(
        cwd=base_cwd,
        project_path=project_path,
        project_root=project_root,
        project_found=project_found,
        user_path=user_config_path(environment),
        system_path=system_config_path(environment),
        explicit_config=explicit,
    )


__all__ = [
    "ConfigPaths",
    "FILE_LAYERS",
    "FORMATS",
    "LAYERS",
    "PROJECT_FILENAMES",
    "SCOPES",
    "discover_paths",
    "find_project_config",
    "infer_format",
    "system_config_path",
    "user_config_path",
]
