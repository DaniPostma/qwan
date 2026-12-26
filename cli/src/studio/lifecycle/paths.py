"""Filesystem discovery and safety helpers for Studio lifecycle commands.

Everything is environment-injectable for diagnostics and tests.  Paths follow
the QWAN installer contract (``QWAN_BIN_DIR``, ``QWAN_DATA_DIR``,
``QWAN_CONFIG_DIR`` plus XDG defaults) with defensive fallbacks for older
checkouts.
"""

from __future__ import annotations

import os
from pathlib import Path, PurePosixPath
import shutil
import stat
from typing import Iterable, Mapping, Optional, Sequence


ENV = os.environ


def _get(env: Optional[Mapping[str, str]], name: str) -> str:
    source = ENV if env is None else env
    value = source.get(name)
    return str(value).strip() if value is not None else ""


def _expand(value: str, env: Optional[Mapping[str, str]] = None) -> Path:
    source = ENV if env is None else env
    home = _get(source, "HOME") or _get(source, "USERPROFILE")
    text = value
    for key in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA"):
        if key in source:
            text = text.replace("${" + key + "}", str(source[key]))
            text = text.replace("$" + key, str(source[key]))
    if home:
        text = text.replace("~", home, 1) if text == "~" or text.startswith(("~/", "~\\")) else text
    return Path(text).expanduser()


def home_dir(env: Optional[Mapping[str, str]] = None) -> Path:
    raw = _get(env, "HOME") or _get(env, "USERPROFILE") or _get(env, "HOMEDRIVE") + _get(env, "HOMEPATH")
    if raw:
        return Path(raw)
    try:
        return Path.home()
    except RuntimeError:
        return Path.cwd()


def _xdg(env: Optional[Mapping[str, str]], variable: str, *fallback: str) -> Path:
    value = _get(env, variable)
    if value and Path(value).is_absolute():
        return Path(value)
    return home_dir(env).joinpath(*fallback)


def bin_dir(env: Optional[Mapping[str, str]] = None) -> Path:
    raw = _get(env, "QWAN_BIN_DIR")
    return _expand(raw, env) if raw else home_dir(env) / ".local" / "bin"


def qwan_home(env: Optional[Mapping[str, str]] = None) -> Path:
    raw = _get(env, "QWAN_HOME")
    return _expand(raw, env) if raw else home_dir(env) / ".qwan"


def data_dir(env: Optional[Mapping[str, str]] = None) -> Path:
    raw = _get(env, "QWAN_DATA_DIR")
    if raw:
        return _expand(raw, env)
    return _xdg(env, "XDG_DATA_HOME", ".local", "share") / "qwan"


def config_dir(env: Optional[Mapping[str, str]] = None) -> Path:
    raw = _get(env, "QWAN_CONFIG_DIR")
    if raw:
        return _expand(raw, env)
    if os.name == "nt" and _get(env, "APPDATA"):
        return _expand(_get(env, "APPDATA"), env) / "qwan"
    return _xdg(env, "XDG_CONFIG_HOME", ".config") / "qwan"


def state_dir(env: Optional[Mapping[str, str]] = None) -> Path:
    raw = _get(env, "QWAN_STATE_DIR")
    if raw:
        return _expand(raw, env)
    return _xdg(env, "XDG_STATE_HOME", ".local", "state") / "qwan"


def cache_dir(env: Optional[Mapping[str, str]] = None) -> Path:
    raw = _get(env, "QWAN_CACHE_DIR") or _get(env, "QWAN_UPDATE_CACHE_DIR")
    if raw:
        return _expand(raw, env)
    return _xdg(env, "XDG_CACHE_HOME", ".cache") / "qwan"


def logs_dir(env: Optional[Mapping[str, str]] = None) -> Path:
    raw = _get(env, "QWAN_LOG_DIR")
    if raw:
        return _expand(raw, env)
    return state_dir(env) / "logs"


def toolchain_root(env: Optional[Mapping[str, str]] = None) -> Path:
    raw = _get(env, "QWAN_TOOLCHAIN_DIR")
    if raw:
        return _expand(raw, env)
    raw_root = _get(env, "QWAN_INSTALL_ROOT")
    if raw_root:
        return _expand(raw_root, env) / "toolchain"
    return data_dir(env) / "toolchain"


def update_state_path(env: Optional[Mapping[str, str]] = None) -> Path:
    raw = _get(env, "QWAN_UPDATE_STATE")
    return _expand(raw, env) if raw else toolchain_root(env) / "state.json"


def studio_shell_state_path(env: Optional[Mapping[str, str]] = None) -> Path:
    raw = _get(env, "QWAN_STUDIO_STATE_DIR")
    if raw:
        return _expand(raw, env) / "shell.json"
    return state_dir(env) / "studio" / "shell.json"


def studio_command_state_path(env: Optional[Mapping[str, str]] = None) -> Path:
    raw = _get(env, "QWAN_STUDIO_STATE")
    return _expand(raw, env) if raw else qwan_home(env) / "studio-state.json"


def studio_settings_path(env: Optional[Mapping[str, str]] = None) -> Path:
    raw = _get(env, "QWAN_USER_SETTINGS") or _get(env, "QWAN_STUDIO_USER_SETTINGS")
    return _expand(raw, env) if raw else config_dir(env) / "studio" / "settings.toml"


def studio_onboarding_state_path(env: Optional[Mapping[str, str]] = None) -> Path:
    raw = _get(env, "QWAN_ONBOARDING_STATE")
    return _expand(raw, env) if raw else config_dir(env) / "studio" / "onboarding.json"


def studio_onboarding_marker_path(env: Optional[Mapping[str, str]] = None) -> Path:
    raw = _get(env, "QWAN_ONBOARDING_MARKER")
    return _expand(raw, env) if raw else config_dir(env) / "onboarding-complete"


def config_file_candidates(env: Optional[Mapping[str, str]] = None) -> list[Path]:
    """Return layered config paths in precedence order (env/project excluded)."""

    paths: list[Path] = []
    explicit = _get(env, "QWAN_USER_CONFIG")
    if explicit:
        paths.append(_expand(explicit, env))
    paths.extend(
        [
            config_dir(env) / "config.toml",
            config_dir(env) / "config.json",
            config_dir(env) / "studio" / "settings.toml",
            qwan_home(env) / "config.toml",
            qwan_home(env) / "qwan.json",
        ]
    )
    return _dedupe_paths(paths)


def manifest_candidates(
    env: Optional[Mapping[str, str]] = None,
    extra: Optional[Sequence[str | Path]] = None,
) -> list[Path]:
    """Return likely installer manifest locations."""

    paths: list[Path] = []
    explicit = _get(env, "QWAN_INSTALL_MANIFEST")
    if explicit:
        paths.append(_expand(explicit, env))
    for raw in extra or ():
        paths.append(_expand(str(raw), env))
    paths.extend(
        [
            data_dir(env) / "install-manifest",
            data_dir(env) / "install-manifest.json",
            data_dir(env) / "manifest.json",
            data_dir(env) / "installed-files.json",
            qwan_home(env) / "install-manifest",
            qwan_home(env) / "install-manifest.json",
            qwan_home(env) / "manifest.json",
            config_dir(env) / "install-manifest.json",
        ]
    )
    return _dedupe_paths(paths)


def completion_candidates(env: Optional[Mapping[str, str]] = None) -> list[Path]:
    """Return known completion install paths for bash, zsh, fish, PowerShell."""

    home = home_dir(env)
    xdg_data = _xdg(env, "XDG_DATA_HOME", ".local", "share")
    xdg_config = _xdg(env, "XDG_CONFIG_HOME", ".config")
    paths = [
        xdg_data / "bash-completion" / "completions" / "qwan",
        xdg_data / "bash-completion" / "completions" / "qwan-studio",
        xdg_config / "fish" / "completions" / "qwan.fish",
        xdg_config / "fish" / "completions" / "qwan-studio.fish",
        xdg_data / "fish" / "vendor_completions.d" / "qwan.fish",
        xdg_data / "fish" / "vendor_completions.d" / "qwan-studio.fish",
        config_dir(env) / "completions" / "qwan.bash",
        config_dir(env) / "completions" / "qwan.zsh",
        config_dir(env) / "completions" / "qwan.fish",
        home / ".zfunc" / "_qwan",
        home / ".zfunc" / "_qwan-studio",
        home / ".local" / "share" / "zsh" / "site-functions" / "_qwan",
    ]
    # Only include system completion locations when QWAN explicitly installed
    # there or a matching file already exists; never plan writes there.
    for extra in ("/usr/local/share/zsh/site-functions/_qwan",):
        candidate = Path(extra)
        if candidate.exists() or candidate.is_symlink():
            paths.append(candidate)
    return _dedupe_paths(paths)


def shell_rc_candidates(env: Optional[Mapping[str, str]] = None) -> list[Path]:
    home = home_dir(env)
    xdg_config = _xdg(env, "XDG_CONFIG_HOME", ".config")
    return _dedupe_paths(
        [
            home / ".bashrc",
            home / ".bash_profile",
            home / ".profile",
            home / ".zshrc",
            home / ".zprofile",
            xdg_config / "fish" / "config.fish",
        ]
    )


def model_dirs(
    env: Optional[Mapping[str, str]] = None,
    workspace: Optional[str | Path] = None,
) -> list[tuple[Path, str]]:
    """Return configured/known model directories with provenance labels."""

    result: list[tuple[Path, str]] = []
    explicit = _get(env, "QWAN_MODELS_DIR")
    if explicit:
        result.append((_expand(explicit, env), "QWAN_MODELS_DIR"))
    ws = Path(workspace).expanduser() if workspace else Path.cwd()
    result.append((ws / "models", "workspace/models"))
    result.append((qwan_home(env) / "models", "QWAN_HOME/models"))
    result.append((data_dir(env) / "models", "data/models"))
    seen: set[str] = set()
    unique: list[tuple[Path, str]] = []
    for path, label in result:
        key = norm(path)
        if key not in seen:
            seen.add(key)
            unique.append((path, label))
    return unique


def studio_asset_dirs(env: Optional[Mapping[str, str]] = None) -> list[tuple[Path, str]]:
    return [
        (data_dir(env) / "share" / "studio", "installed studio assets"),
        (data_dir(env) / "studio", "managed studio assets"),
        (data_dir(env) / "lib" / "qwan" / "studio", "library studio assets"),
        (qwan_home(env) / "studio", "home studio assets"),
    ]


def studio_asset_roots_for_check(env: Optional[Mapping[str, str]] = None) -> list[tuple[Path, str]]:
    paths = studio_asset_dirs(env)
    # Add repository assets for checkout installs (read-only diagnostics).
    try:
        repo_root = Path(__file__).resolve().parents[4]
        paths.append((repo_root / "studio", "repository studio"))
    except (OSError, IndexError):
        pass
    return paths


def _dedupe_paths(paths: Iterable[Path]) -> list[Path]:
    seen: set[str] = set()
    result: list[Path] = []
    for path in paths:
        key = os.path.normpath(os.path.abspath(os.path.expanduser(str(path))))
        if key not in seen:
            seen.add(key)
            result.append(Path(key))
    return result


def norm(path: str | os.PathLike[str]) -> str:
    """Normalize an absolute path without requiring it to exist."""

    text = os.path.expanduser(os.fspath(path))
    try:
        return os.path.normpath(os.path.abspath(text))
    except OSError:
        return os.path.normpath(text)


def real(path: str | os.PathLike[str]) -> str:
    """Resolve symlinks as far as possible without failing on loops."""

    try:
        return os.path.realpath(norm(path))
    except OSError:
        return norm(path)


def is_within(child: str | os.PathLike[str], root: str | os.PathLike[str]) -> bool:
    child_n = norm(child)
    root_n = norm(root)
    if child_n == root_n:
        return True
    try:
        return os.path.commonpath([child_n, root_n]) == root_n
    except (ValueError, OSError):
        return child_n.startswith(root_n + os.sep)


def is_strictly_within(child: str | os.PathLike[str], root: str | os.PathLike[str]) -> bool:
    return norm(child) != norm(root) and is_within(child, root)


def path_exists(path: str | os.PathLike[str]) -> bool:
    try:
        return os.path.lexists(path)
    except OSError:
        return False


def lstat_info(path: str | os.PathLike[str]) -> Optional[os.stat_result]:
    try:
        return os.lstat(path)
    except OSError:
        return None


def is_symlink(path: str | os.PathLike[str]) -> bool:
    info = lstat_info(path)
    return bool(info and stat.S_ISLNK(info.st_mode))


def is_directory(path: str | os.PathLike[str]) -> bool:
    info = lstat_info(path)
    return bool(info and stat.S_ISDIR(info.st_mode))


def is_file(path: str | os.PathLike[str]) -> bool:
    info = lstat_info(path)
    return bool(info and stat.S_ISREG(info.st_mode))


def is_executable(path: str | os.PathLike[str]) -> bool:
    info = lstat_info(path)
    return bool(info and stat.S_ISREG(info.st_mode) and os.access(path, os.X_OK))


def file_size(path: str | os.PathLike[str]) -> int:
    info = lstat_info(path)
    return int(info.st_size) if info else 0


def path_size(path: str | os.PathLike[str], *, limit: int = 200000) -> int:
    """Return total bytes under *path* without following symlinks."""

    info = lstat_info(path)
    if info is None:
        return 0
    if not stat.S_ISDIR(info.st_mode):
        return int(info.st_size)
    total = 0
    count = 0
    stack = [str(path)]
    while stack and count < limit:
        current = stack.pop()
        try:
            entries = list(os.scandir(current))
        except OSError:
            continue
        for entry in entries:
            count += 1
            if count >= limit:
                break
            try:
                if entry.is_symlink():
                    total += int(entry.stat(follow_symlinks=False).st_size)
                elif entry.is_dir(follow_symlinks=False):
                    stack.append(entry.path)
                else:
                    total += int(entry.stat(follow_symlinks=False).st_size)
            except OSError:
                continue
    return total


def writable(path: str | os.PathLike[str]) -> bool:
    """Check whether *path* or its nearest existing ancestor is writable."""

    candidate = Path(path)
    while True:
        if candidate.exists():
            return os.access(candidate, os.W_OK)
        if candidate.parent == candidate:
            return False
        candidate = candidate.parent


def protected_path(path: str | os.PathLike[str], env: Optional[Mapping[str, str]] = None) -> bool:
    """Return True when *path* must never be removed by lifecycle commands."""

    target = norm(path)
    roots = {
        norm("/"),
        norm(home_dir(env)),
        norm(home_dir(env) / ".config"),
        norm(home_dir(env) / ".local"),
        norm(home_dir(env) / ".local" / "share"),
        norm(home_dir(env) / ".local" / "bin"),
        norm(home_dir(env) / ".local" / "state"),
        norm(home_dir(env) / ".cache"),
        norm(home_dir(env) / ".qwan"),
        norm(Path.cwd()),
    }
    try:
        roots.add(norm(Path.cwd().parent))
    except OSError:
        pass
    if target in roots:
        return True
    base = os.path.basename(target).lower()
    if base in {"", ".", "..", ".git", "src", "models", "projects", "datasets", "examples"}:
        return True
    return False


def which(name: str, env: Optional[Mapping[str, str]] = None) -> Optional[str]:
    path_value = _get(env, "PATH") or os.environ.get("PATH", "")
    return shutil.which(name, path=path_value) if path_value else None


def env_bool(env: Optional[Mapping[str, str]], name: str, default: bool = False) -> bool:
    raw = _get(env, name).lower()
    if not raw:
        return default
    if raw in {"1", "true", "yes", "on", "y"}:
        return True
    if raw in {"0", "false", "no", "off", "n"}:
        return False
    return default


def find_repo_root(start: Optional[str | os.PathLike[str]] = None) -> Optional[Path]:
    current = Path(start or Path.cwd()).expanduser()
    try:
        current = current.resolve()
    except OSError:
        pass
    if current.is_file():
        current = current.parent
    for candidate in [current, *current.parents]:
        if (candidate / "VERSION").is_file() and (
            (candidate / "cli").is_dir() or (candidate / "scripts").is_dir()
        ):
            return candidate
    return None


def human_size(num_bytes: int) -> str:
    value = float(max(0, int(num_bytes)))
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if value < 1024.0 or unit == "TiB":
            if unit == "B":
                return f"{int(value)} B"
            return f"{value:.1f} {unit}"
        value /= 1024.0
    return f"{int(num_bytes)} B"


def human_bytes(num_bytes: int) -> str:
    return human_size(num_bytes)


def snapshot_paths(env: Optional[Mapping[str, str]] = None) -> dict[str, str]:
    return {
        "home": str(home_dir(env)),
        "bin_dir": str(bin_dir(env)),
        "data_dir": str(data_dir(env)),
        "config_dir": str(config_dir(env)),
        "state_dir": str(state_dir(env)),
        "cache_dir": str(cache_dir(env)),
        "logs_dir": str(logs_dir(env)),
        "qwan_home": str(qwan_home(env)),
        "toolchain_root": str(toolchain_root(env)),
    }
