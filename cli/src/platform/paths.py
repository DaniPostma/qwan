"""Cross-platform path rules, config directories, and text newline helpers.

Supports the three QWAN CLI targets:

* Linux (and WSL): XDG Base Directory variables with ``~/.config``,
  ``~/.local/share``, ``~/.cache``, ``~/.local/state`` fallbacks.
* macOS: ``~/Library/Application Support/QWAN``, ``~/Library/Caches/QWAN``,
  ``~/Library/Logs/QWAN``.
* Windows: Roaming ``%APPDATA%\\QWAN`` for configuration and
  ``%LOCALAPPDATA%\\QWAN`` for data/cache/state/logs.

All functions accept an injected ``env`` mapping and (where the OS matters) an
:class:`platform.os_detect.OSInfo`, so callers can compute foreign paths in
tests or diagnostics without mutating ``os.environ``.
"""

from __future__ import annotations

import os
import re
import sys
import tempfile
import unicodedata
from dataclasses import dataclass
from enum import Enum
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Iterable, Mapping, Optional, Sequence

from .os_detect import OSFamily, OSInfo, current_os, detect_os


class LineEnding(str, Enum):
    """Text line-ending convention."""

    LF = "\n"
    CRLF = "\r\n"
    CR = "\r"

    def __str__(self) -> str:  # pragma: no cover - trivial
        return self.value


_LINE_ENDINGS = ("\r\n", "\n", "\r")
_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:")
_WINDOWS_RESERVED_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)}
)
_INVALID_FILENAME_CHARS_RE = re.compile(r'[\x00-\x1f\x7f/\\:*?"<>|]')
_VAR_RE = re.compile(
    r"\$\$|\$\{([A-Za-z_][A-Za-z0-9_]*)\}|\$([A-Za-z_][A-Za-z0-9_]*)|%([A-Za-z_][A-Za-z0-9_]*)%"
)


# ---------------------------------------------------------------------------
# OS resolution / environment expansion
# ---------------------------------------------------------------------------


def _resolve_os(
    os_info: Optional[OSInfo],
    env: Optional[Mapping[str, str]],
) -> OSInfo:
    if os_info is not None:
        return os_info
    if env is None:
        return current_os()
    return detect_os(env=env)


def _env_or_environ(env: Optional[Mapping[str, str]]) -> Mapping[str, str]:
    return os.environ if env is None else env


def expand_vars(
    text: str,
    env: Optional[Mapping[str, str]] = None,
    *,
    windows_style: bool = True,
) -> str:
    """Expand ``$VAR``/``${VAR}`` (and ``%VAR%``) using ``env``.

    ``$$`` becomes a literal ``$``.  Unknown variables are left untouched,
    matching ``os.path.expandvars``.  ``%VAR%`` expansion can be disabled with
    ``windows_style=False`` when POSIX semantics are required strictly.
    """

    mapping = _env_or_environ(env)

    def replace(match: re.Match[str]) -> str:
        whole = match.group(0)
        if whole == "$$":
            return "$"
        if not windows_style and whole.startswith("%"):
            return whole
        name = match.group(1) or match.group(2) or match.group(3)
        if not name:
            return whole
        value = mapping.get(name)
        if value is None:
            return whole
        return value

    return _VAR_RE.sub(replace, text)


def home_dir(
    env: Optional[Mapping[str, str]] = None,
    os_info: Optional[OSInfo] = None,
) -> Path:
    """Return the user's home directory without relying on ``Path.home`` env."""

    mapping = _env_or_environ(env)
    info = _resolve_os(os_info, env)

    candidates: list[str]
    if info.is_windows:
        candidates = []
        userprofile = mapping.get("USERPROFILE")
        if userprofile:
            candidates.append(userprofile)
        drive = mapping.get("HOMEDRIVE")
        path = mapping.get("HOMEPATH")
        if drive and path:
            candidates.append(drive + path)
        if mapping.get("HOME"):
            candidates.append(str(mapping["HOME"]))
    else:
        candidates = []
        if mapping.get("HOME"):
            candidates.append(str(mapping["HOME"]))
        if mapping.get("USERPROFILE"):
            candidates.append(str(mapping["USERPROFILE"]))
        drive = mapping.get("HOMEDRIVE")
        path = mapping.get("HOMEPATH")
        if drive and path:
            candidates.append(drive + path)

    for candidate in candidates:
        candidate = candidate.strip()
        if candidate:
            return Path(expand_vars(candidate, mapping))
    try:
        return Path.home()
    except RuntimeError:
        return Path(tempfile.gettempdir())


def expand_path(
    path: os.PathLike[str] | str,
    env: Optional[Mapping[str, str]] = None,
    *,
    os_info: Optional[OSInfo] = None,
    home: Optional[os.PathLike[str] | str] = None,
) -> Path:
    """Expand environment variables and a leading ``~`` in *path*."""

    mapping = _env_or_environ(env)
    text = os.fspath(path)
    text = expand_vars(text, mapping, windows_style=True)
    if text == "~" or text.startswith(("~/", "~\\")):
        base = Path(home) if home is not None else home_dir(mapping, os_info)
        remainder = text[1:].lstrip("/\\")
        if not remainder:
            return base
        if os.name == "nt" or _resolve_os(os_info, env).is_windows:
            return Path(str(PureWindowsPath(str(base)).joinpath(*re.split(r"[\\/]+", remainder))))
        return Path(str(PurePosixPath(str(base)).joinpath(*re.split(r"[\\/]+", remainder))))
    if text.startswith("~"):
        try:
            return Path(os.path.expanduser(text))
        except Exception:
            return Path(text)
    return Path(text)


def _join_path(base: Path, *parts: str, windows: bool) -> Path:
    pure = PureWindowsPath(str(base)) if windows else PurePosixPath(str(base))
    joined = pure.joinpath(*parts)
    return Path(str(joined))


# ---------------------------------------------------------------------------
# XDG / platform directories
# ---------------------------------------------------------------------------


def _xdg_home(
    env: Mapping[str, str],
    variable: str,
    default_parts: tuple[str, ...],
    home: Path,
    *,
    windows: bool,
) -> Path:
    value = env.get(variable)
    if value and value.startswith("/"):
        return Path(value)
    return _join_path(home, *default_parts, windows=windows)


def xdg_config_home(env: Optional[Mapping[str, str]] = None) -> Path:
    """Return the XDG config base directory (``~/.config`` fallback)."""

    mapping = _env_or_environ(env)
    return _xdg_home(
        mapping,
        "XDG_CONFIG_HOME",
        (".config",),
        home_dir(mapping, detect_os(env=mapping)),
        windows=False,
    )


def xdg_data_home(env: Optional[Mapping[str, str]] = None) -> Path:
    """Return the XDG data base directory (``~/.local/share`` fallback)."""

    mapping = _env_or_environ(env)
    return _xdg_home(
        mapping,
        "XDG_DATA_HOME",
        (".local", "share"),
        home_dir(mapping, detect_os(env=mapping)),
        windows=False,
    )


def xdg_cache_home(env: Optional[Mapping[str, str]] = None) -> Path:
    """Return the XDG cache base directory (``~/.cache`` fallback)."""

    mapping = _env_or_environ(env)
    return _xdg_home(
        mapping,
        "XDG_CACHE_HOME",
        (".cache",),
        home_dir(mapping, detect_os(env=mapping)),
        windows=False,
    )


def xdg_state_home(env: Optional[Mapping[str, str]] = None) -> Path:
    """Return the XDG state base directory (``~/.local/state`` fallback)."""

    mapping = _env_or_environ(env)
    return _xdg_home(
        mapping,
        "XDG_STATE_HOME",
        (".local", "state"),
        home_dir(mapping, detect_os(env=mapping)),
        windows=False,
    )


def xdg_runtime_dir(
    env: Optional[Mapping[str, str]] = None,
    uid: Optional[int] = None,
) -> Path:
    """Return the per-user XDG runtime base directory.

    Uses an absolute ``XDG_RUNTIME_DIR`` when present.  Otherwise falls back
    to ``/run/user/<uid>`` if it exists on the host, and finally a per-user
    directory under the system temporary directory.
    """

    mapping = _env_or_environ(env)
    value = mapping.get("XDG_RUNTIME_DIR")
    if value and value.startswith("/"):
        return Path(value)

    if uid is None:
        uid = getattr(os, "getuid", lambda: 0)()
    run_user = Path(f"/run/user/{uid}")
    if os.name == "posix" and run_user.is_dir():
        return run_user
    return Path(tempfile.gettempdir()) / f"qwan-runtime-{uid}"


def windows_appdata(
    env: Optional[Mapping[str, str]] = None,
    *,
    roaming: bool = True,
) -> Path:
    """Return ``%APPDATA%`` (roaming) or ``%LOCALAPPDATA%`` with fallbacks."""

    mapping = _env_or_environ(env)
    key = "APPDATA" if roaming else "LOCALAPPDATA"
    value = mapping.get(key)
    if value:
        return Path(expand_vars(value, mapping, windows_style=True))
    home = home_dir(mapping)
    default = PureWindowsPath(str(home)).joinpath(
        "AppData", "Roaming" if roaming else "Local"
    )
    return Path(str(default))


def mac_application_support(
    env: Optional[Mapping[str, str]] = None,
    home: Optional[os.PathLike[str] | str] = None,
) -> Path:
    """Return ``~/Library/Application Support``."""

    mapping = _env_or_environ(env)
    base = Path(home) if home is not None else home_dir(mapping)
    return _join_path(base, "Library", "Application Support", windows=False)


def mac_caches_dir(
    env: Optional[Mapping[str, str]] = None,
    home: Optional[os.PathLike[str] | str] = None,
) -> Path:
    """Return ``~/Library/Caches``."""

    mapping = _env_or_environ(env)
    base = Path(home) if home is not None else home_dir(mapping)
    return _join_path(base, "Library", "Caches", windows=False)


def mac_logs_dir(
    env: Optional[Mapping[str, str]] = None,
    home: Optional[os.PathLike[str] | str] = None,
) -> Path:
    """Return ``~/Library/Logs``."""

    mapping = _env_or_environ(env)
    base = Path(home) if home is not None else home_dir(mapping)
    return _join_path(base, "Library", "Logs", windows=False)


def app_folder_name(app_name: str = "qwan", os_info: Optional[OSInfo] = None) -> str:
    """Return the conventional per-OS application folder name.

    ``QWAN``/``qwan`` is styled upper-case on Windows and macOS and lower-case
    on Linux/XDG platforms.  Other names keep their case on POSIX and are
    upper-cased on Windows/macOS for convention.
    """

    info = current_os() if os_info is None else os_info
    if info.is_windows or info.is_macos:
        return app_name.upper()
    return app_name.lower()


def config_dir(
    env: Optional[Mapping[str, str]] = None,
    os_info: Optional[OSInfo] = None,
    app_name: str = "qwan",
) -> Path:
    """Return the per-user configuration directory for the application."""

    info = _resolve_os(os_info, env)
    mapping = _env_or_environ(env)
    folder = app_folder_name(app_name, info)

    if info.is_windows:
        return _join_path(windows_appdata(mapping, roaming=True), folder, windows=True)
    if info.is_macos:
        return _join_path(mac_application_support(mapping), folder, windows=False)
    return _join_path(xdg_config_home(mapping), folder, windows=False)


def data_dir(
    env: Optional[Mapping[str, str]] = None,
    os_info: Optional[OSInfo] = None,
    app_name: str = "qwan",
) -> Path:
    """Return the per-user data directory for the application."""

    info = _resolve_os(os_info, env)
    mapping = _env_or_environ(env)
    folder = app_folder_name(app_name, info)

    if info.is_windows:
        return _join_path(windows_appdata(mapping, roaming=False), folder, windows=True)
    if info.is_macos:
        return _join_path(mac_application_support(mapping), folder, windows=False)
    return _join_path(xdg_data_home(mapping), folder, windows=False)


def cache_dir(
    env: Optional[Mapping[str, str]] = None,
    os_info: Optional[OSInfo] = None,
    app_name: str = "qwan",
) -> Path:
    """Return the per-user cache directory for the application."""

    info = _resolve_os(os_info, env)
    mapping = _env_or_environ(env)
    folder = app_folder_name(app_name, info)

    if info.is_windows:
        return _join_path(
            windows_appdata(mapping, roaming=False), folder, "Cache", windows=True
        )
    if info.is_macos:
        return _join_path(mac_caches_dir(mapping), folder, windows=False)
    return _join_path(xdg_cache_home(mapping), folder, windows=False)


def state_dir(
    env: Optional[Mapping[str, str]] = None,
    os_info: Optional[OSInfo] = None,
    app_name: str = "qwan",
) -> Path:
    """Return the per-user persistent state directory for the application."""

    info = _resolve_os(os_info, env)
    mapping = _env_or_environ(env)
    folder = app_folder_name(app_name, info)

    if info.is_windows:
        return _join_path(
            windows_appdata(mapping, roaming=False), folder, "State", windows=True
        )
    if info.is_macos:
        return _join_path(
            mac_application_support(mapping), folder, "State", windows=False
        )
    return _join_path(xdg_state_home(mapping), folder, windows=False)


def log_dir(
    env: Optional[Mapping[str, str]] = None,
    os_info: Optional[OSInfo] = None,
    app_name: str = "qwan",
) -> Path:
    """Return the per-user log directory for the application."""

    info = _resolve_os(os_info, env)
    mapping = _env_or_environ(env)
    folder = app_folder_name(app_name, info)

    if info.is_windows:
        return _join_path(
            windows_appdata(mapping, roaming=False), folder, "Logs", windows=True
        )
    if info.is_macos:
        return _join_path(mac_logs_dir(mapping), folder, windows=False)
    return _join_path(xdg_state_home(mapping), folder, "logs", windows=False)


def runtime_dir(
    env: Optional[Mapping[str, str]] = None,
    os_info: Optional[OSInfo] = None,
    app_name: str = "qwan",
    uid: Optional[int] = None,
) -> Path:
    """Return a per-user, non-essential runtime directory (sockets, PIDs)."""

    info = _resolve_os(os_info, env)
    mapping = _env_or_environ(env)
    folder = app_folder_name(app_name, info)

    if info.is_windows:
        return _join_path(
            windows_appdata(mapping, roaming=False), folder, "Run", windows=True
        )
    if info.is_macos:
        base = xdg_runtime_dir(mapping, uid=uid)
        return _join_path(base, folder, windows=False)
    return _join_path(xdg_runtime_dir(mapping, uid=uid), folder, windows=False)


def config_file(
    filename: str = "config.toml",
    env: Optional[Mapping[str, str]] = None,
    os_info: Optional[OSInfo] = None,
    app_name: str = "qwan",
) -> Path:
    """Return a file path inside :func:`config_dir`."""

    return safe_join(config_dir(env, os_info, app_name), filename, env=env, os_info=os_info)


def state_file(
    filename: str = "state.json",
    env: Optional[Mapping[str, str]] = None,
    os_info: Optional[OSInfo] = None,
    app_name: str = "qwan",
) -> Path:
    """Return a file path inside :func:`state_dir`."""

    return safe_join(state_dir(env, os_info, app_name), filename, env=env, os_info=os_info)


def cache_file(
    filename: str,
    env: Optional[Mapping[str, str]] = None,
    os_info: Optional[OSInfo] = None,
    app_name: str = "qwan",
) -> Path:
    """Return a file path inside :func:`cache_dir`."""

    return safe_join(cache_dir(env, os_info, app_name), filename, env=env, os_info=os_info)


def log_file(
    filename: str = "qwan.log",
    env: Optional[Mapping[str, str]] = None,
    os_info: Optional[OSInfo] = None,
    app_name: str = "qwan",
) -> Path:
    """Return a file path inside :func:`log_dir`."""

    return safe_join(log_dir(env, os_info, app_name), filename, env=env, os_info=os_info)


@dataclass(frozen=True)
class AppPaths:
    """Resolved directory and default file locations for the QWAN CLI."""

    config_dir: Path
    data_dir: Path
    cache_dir: Path
    state_dir: Path
    log_dir: Path
    runtime_dir: Path
    config_file: Path
    state_file: Path
    cache_file: Path
    log_file: Path
    app_name: str
    os_family: str

    def directories(self) -> tuple[Path, ...]:
        """Return the six directory paths as a tuple."""

        return (
            self.config_dir,
            self.data_dir,
            self.cache_dir,
            self.state_dir,
            self.log_dir,
            self.runtime_dir,
        )

    def ensure(self, mode: int = 0o700) -> "AppPaths":
        """Create all directories with owner-only defaults and return ``self``."""

        for directory in self.directories():
            ensure_directory(directory, mode=mode)
        return self

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serialisable representation."""

        return {
            "config_dir": str(self.config_dir),
            "data_dir": str(self.data_dir),
            "cache_dir": str(self.cache_dir),
            "state_dir": str(self.state_dir),
            "log_dir": str(self.log_dir),
            "runtime_dir": str(self.runtime_dir),
            "config_file": str(self.config_file),
            "state_file": str(self.state_file),
            "cache_file": str(self.cache_file),
            "log_file": str(self.log_file),
            "app_name": self.app_name,
            "os_family": self.os_family,
        }


def app_paths(
    env: Optional[Mapping[str, str]] = None,
    os_info: Optional[OSInfo] = None,
    app_name: str = "qwan",
    *,
    config_filename: str = "config.toml",
    state_filename: str = "state.json",
    cache_filename: str = "cache.json",
    log_filename: str = "qwan.log",
) -> AppPaths:
    """Resolve all application directories and default file paths at once."""

    info = _resolve_os(os_info, env)
    mapping = _env_or_environ(env)
    c_dir = config_dir(mapping, info, app_name)
    d_dir = data_dir(mapping, info, app_name)
    ca_dir = cache_dir(mapping, info, app_name)
    s_dir = state_dir(mapping, info, app_name)
    l_dir = log_dir(mapping, info, app_name)
    r_dir = runtime_dir(mapping, info, app_name)

    return AppPaths(
        config_dir=c_dir,
        data_dir=d_dir,
        cache_dir=ca_dir,
        state_dir=s_dir,
        log_dir=l_dir,
        runtime_dir=r_dir,
        config_file=safe_join(c_dir, config_filename, env=mapping, os_info=info),
        state_file=safe_join(s_dir, state_filename, env=mapping, os_info=info),
        cache_file=safe_join(ca_dir, cache_filename, env=mapping, os_info=info),
        log_file=safe_join(l_dir, log_filename, env=mapping, os_info=info),
        app_name=app_name,
        os_family=info.family.value,
    )


def ensure_directory(path: os.PathLike[str] | str, mode: int = 0o700) -> Path:
    """Create *path* and missing parents; return it as a :class:`Path`."""

    directory = Path(path)
    os.makedirs(directory, mode=mode, exist_ok=True)
    return directory


# ---------------------------------------------------------------------------
# Path normalization / safety
# ---------------------------------------------------------------------------


def looks_windows_path(path: os.PathLike[str] | str) -> bool:
    """Heuristically detect a Windows drive, UNC, or backslash-separated path."""

    text = os.fspath(path)
    return bool(
        _WINDOWS_DRIVE_RE.match(text)
        or text.startswith("\\\\")
        or ("\\" in text and "/" not in text)
    )


def is_absolute_path(path: os.PathLike[str] | str) -> bool:
    """Cross-platform absolute-path test (POSIX or Windows syntax)."""

    text = os.fspath(path)
    if not text:
        return False
    if text.startswith("/"):
        return True
    if _WINDOWS_DRIVE_RE.match(text) and len(text) >= 3 and text[2] in ("/", "\\"):
        return True
    if text.startswith("\\\\"):
        return True
    return os.path.isabs(text)


def to_posix_path(
    path: os.PathLike[str] | str,
    *,
    windows: Optional[bool] = None,
) -> str:
    """Return *path* with forward-slash separators for display or manifests."""

    text = os.fspath(path)
    if windows is None:
        windows = os.name == "nt" or looks_windows_path(text)
    if windows:
        return PureWindowsPath(text).as_posix()
    return text.replace("\\", "/") if os.sep == "\\" else text


def from_posix_path(
    path: os.PathLike[str] | str,
    *,
    windows: Optional[bool] = None,
) -> str:
    """Convert forward-slash separators to native separators for the target."""

    text = os.fspath(path)
    if windows is None:
        windows = os.name == "nt"
    if windows:
        return text.replace("/", "\\")
    return text


def normalize_path_string(
    path: os.PathLike[str] | str,
    *,
    windows: Optional[bool] = None,
) -> str:
    """Lexically normalize separators and ``.`` components without touching FS.

    ``..`` components are preserved (path semantics can depend on symlinks).
    """

    text = os.fspath(path)
    if not text:
        return ""
    if windows is None:
        windows = os.name == "nt" or looks_windows_path(text)
    if windows:
        return str(PureWindowsPath(text.replace("/", "\\")))
    return str(PurePosixPath(text))


def normalize_path(
    path: os.PathLike[str] | str,
    *,
    base: Optional[os.PathLike[str] | str] = None,
    env: Optional[Mapping[str, str]] = None,
    os_info: Optional[OSInfo] = None,
    resolve: bool = False,
    strict: bool = False,
) -> Path:
    """Expand, absolutize, and lexically normalize *path*.

    Symlinks are only resolved when ``resolve=True`` (which touches the
    filesystem; ``strict`` is forwarded to ``Path.resolve``).
    """

    mapping = _env_or_environ(env)
    expanded = expand_path(path, mapping, os_info=os_info)
    text = str(expanded)
    if not is_absolute_path(text):
        if base is not None:
            base_text = str(expand_path(base, mapping, os_info=os_info))
            if not is_absolute_path(base_text):
                base_text = os.path.abspath(base_text)
            text = os.path.join(base_text, text)
        else:
            text = os.path.abspath(text)
    normalized = os.path.normpath(text)
    if resolve:
        return Path(normalized).resolve(strict=strict)
    return Path(normalized)


def is_case_sensitive_platform(os_info: Optional[OSInfo] = None) -> bool:
    """Default filename case sensitivity for *os_info* (or the host)."""

    info = current_os() if os_info is None else os_info
    return not (info.is_windows or info.is_macos or info.is_cygwin or info.is_msys)


def _comparison_key(
    path: os.PathLike[str] | str,
    *,
    case_sensitive: bool,
    env: Optional[Mapping[str, str]],
    os_info: Optional[OSInfo],
) -> str:
    normalized = normalize_path(path, env=env, os_info=os_info)
    key = os.path.normcase(os.fspath(normalized))
    if not case_sensitive:
        key = key.casefold()
    return key


def paths_equal(
    first: os.PathLike[str] | str,
    second: os.PathLike[str] | str,
    *,
    case_sensitive: Optional[bool] = None,
    env: Optional[Mapping[str, str]] = None,
    os_info: Optional[OSInfo] = None,
) -> bool:
    """Compare two paths after lexical normalization (no symlink resolution)."""

    if case_sensitive is None:
        case_sensitive = is_case_sensitive_platform(
            current_os() if os_info is None else os_info
        )
    a = _comparison_key(first, case_sensitive=case_sensitive, env=env, os_info=os_info)
    b = _comparison_key(second, case_sensitive=case_sensitive, env=env, os_info=os_info)
    return a == b


def is_subpath(
    child: os.PathLike[str] | str,
    parent: os.PathLike[str] | str,
    *,
    case_sensitive: Optional[bool] = None,
    env: Optional[Mapping[str, str]] = None,
    os_info: Optional[OSInfo] = None,
) -> bool:
    """True when *child* is *parent* itself or lies beneath it."""

    if case_sensitive is None:
        case_sensitive = is_case_sensitive_platform(
            current_os() if os_info is None else os_info
        )
    parent_key = _comparison_key(
        parent, case_sensitive=case_sensitive, env=env, os_info=os_info
    )
    child_key = _comparison_key(
        child, case_sensitive=case_sensitive, env=env, os_info=os_info
    )
    if child_key == parent_key:
        return True
    separator = "\\" if ("\\" in parent_key and "/" not in parent_key) else os.sep
    if not parent_key.endswith(("/", "\\")):
        parent_key = parent_key + separator
    return child_key.startswith(parent_key)


def safe_join(
    base: os.PathLike[str] | str,
    *parts: os.PathLike[str] | str,
    env: Optional[Mapping[str, str]] = None,
    os_info: Optional[OSInfo] = None,
) -> Path:
    """Join *parts* onto *base*, rejecting absolute paths and escapes.

    Raises :class:`ValueError` for ``NUL`` bytes, absolute components, any
    ``..`` component (checked for both ``/`` and ``\\``), or a final path that
    resolves lexically outside *base*.
    """

    mapping = _env_or_environ(env)
    base_path = normalize_path(base, env=mapping, os_info=os_info)
    base_abs = os.path.abspath(os.fspath(base_path))

    target = base_abs
    for raw_part in parts:
        part = os.fspath(raw_part)
        if "\x00" in part:
            raise ValueError("path component contains NUL byte")
        if not part:
            continue
        if is_absolute_path(part):
            raise ValueError(f"absolute path component not allowed: {part!r}")
        if _WINDOWS_DRIVE_RE.match(part) or part.startswith(("\\\\", "//")):
            raise ValueError(f"drive/UNC component not allowed: {part!r}")
        components = [c for c in re.split(r"[\\/]+", part) if c not in ("", ".")]
        if any(c == ".." for c in components):
            raise ValueError(f"parent traversal not allowed: {part!r}")
        target = os.path.join(target, part)

    target_abs = os.path.abspath(os.path.normpath(target))
    try:
        common = os.path.commonpath([base_abs, target_abs])
    except ValueError:
        raise ValueError(f"path escapes base directory: {target_abs!r}") from None
    if common != base_abs:
        raise ValueError(f"path escapes base directory: {target_abs!r}")
    return Path(target_abs)


def relative_path(
    path: os.PathLike[str] | str,
    base: Optional[os.PathLike[str] | str] = None,
    *,
    env: Optional[Mapping[str, str]] = None,
    os_info: Optional[OSInfo] = None,
) -> str:
    """Return a lexical relative path from *base* (default cwd) to *path*."""

    mapping = _env_or_environ(env)
    base_path = (
        normalize_path(base, env=mapping, os_info=os_info)
        if base is not None
        else Path(os.getcwd())
    )
    target_path = normalize_path(path, env=mapping, os_info=os_info)
    return os.path.relpath(os.fspath(target_path), os.fspath(base_path))


def sanitize_filename(
    name: str,
    *,
    replacement: str = "_",
    max_length: int = 255,
) -> str:
    """Make *name* safe as a single file name on POSIX and Windows.

    Control characters and ``/ \\ : * ? " < > |`` become *replacement*,
    Windows reserved device names are prefixed, trailing dots/spaces are
    stripped, and the result is truncated to *max_length* while preserving the
    original extension where practical.
    """

    if max_length <= 0:
        raise ValueError("max_length must be positive")
    if not replacement:
        replacement = "_"
    replacement = _INVALID_FILENAME_CHARS_RE.sub("", replacement) or "_"

    text = unicodedata.normalize("NFC", str(name))
    text = _INVALID_FILENAME_CHARS_RE.sub(replacement, text)
    text = text.strip().rstrip(" .")
    if text in ("", ".", ".."):
        text = replacement
    stem, dot, suffix = text.partition(".")
    base_name = stem.upper()
    if base_name in _WINDOWS_RESERVED_NAMES:
        text = replacement + text
        stem, dot, suffix = text.partition(".")
    if len(text) > max_length:
        suffix_part = dot + suffix if dot else ""
        if len(suffix_part) >= max_length:
            text = text[:max_length].rstrip(" .")
        else:
            available = max_length - len(suffix_part)
            text = (stem[:available].rstrip(" .") or replacement) + suffix_part
    text = text.rstrip(" .")
    if not text:
        text = replacement
    return text


def safe_relative_path(
    path: str,
    *,
    replacement: str = "_",
    max_segment_length: int = 255,
) -> Path:
    """Sanitize an untrusted relative path into a safe relative :class:`Path`.

    Absolute paths, drive/UNC prefixes, NUL bytes, and ``..`` segments raise
    :class:`ValueError`.  Each component is passed through
    :func:`sanitize_filename`; empty/``.`` components are dropped.
    """

    if "\x00" in path:
        raise ValueError("path contains NUL byte")
    if is_absolute_path(path) or _WINDOWS_DRIVE_RE.match(path) or path.startswith(("\\\\", "//")):
        raise ValueError(f"absolute paths are not allowed: {path!r}")

    clean: list[str] = []
    for raw in re.split(r"[\\/]+", path):
        if raw in ("", "."):
            continue
        if raw == "..":
            raise ValueError(f"parent traversal is not allowed: {path!r}")
        clean.append(sanitize_filename(raw, replacement=replacement, max_length=max_segment_length))
    if not clean:
        raise ValueError("path is empty after normalization")
    return Path(*clean)


# ---------------------------------------------------------------------------
# PATH list parsing (shared by shell/PATH helpers)
# ---------------------------------------------------------------------------


def split_path_list(
    value: Optional[str],
    *,
    pathsep: Optional[str] = None,
    include_empty: bool = False,
) -> list[str]:
    """Split a ``PATH``-style string into entries.

    Surrounding double quotes (common in Windows ``PATH`` values) are removed.
    Empty entries are skipped unless ``include_empty=True``.
    """

    if not value:
        return []
    separator = os.pathsep if pathsep is None else pathsep
    entries: list[str] = []
    for raw in value.split(separator):
        entry = raw.strip()
        if len(entry) >= 2 and entry[0] == entry[-1] == '"':
            entry = entry[1:-1]
        if not entry and not include_empty:
            continue
        entries.append(entry)
    return entries


def dedupe_path_list(
    entries: Iterable[str],
    *,
    case_sensitive: Optional[bool] = None,
) -> list[str]:
    """Deduplicate PATH entries preserving first occurrence and order."""

    if case_sensitive is None:
        case_sensitive = is_case_sensitive_platform()
    seen: set[str] = set()
    result: list[str] = []
    for entry in entries:
        if not entry:
            continue
        key = entry if case_sensitive else entry.casefold()
        if key in seen:
            continue
        seen.add(key)
        result.append(entry)
    return result


def join_path_list(
    entries: Iterable[str],
    *,
    pathsep: Optional[str] = None,
) -> str:
    """Join PATH entries with the native separator, skipping empty entries."""

    separator = os.pathsep if pathsep is None else pathsep
    return separator.join(entry for entry in entries if entry)


def normalize_path_list(
    value: Optional[str],
    *,
    env: Optional[Mapping[str, str]] = None,
    pathsep: Optional[str] = None,
    os_info: Optional[OSInfo] = None,
    dedupe: bool = True,
    expand: bool = True,
    make_absolute: bool = False,
    case_sensitive: Optional[bool] = None,
) -> str:
    """Expand, optionally absolutize, dedupe, and rejoin a PATH string."""

    mapping = _env_or_environ(env)
    entries = split_path_list(value, pathsep=pathsep)
    cleaned: list[str] = []
    for entry in entries:
        expanded = expand_vars(entry, mapping) if expand else entry
        if expand and (expanded == "~" or expanded.startswith(("~/", "~\\"))):
            expanded = str(expand_path(expanded, mapping, os_info=os_info))
        if make_absolute and not is_absolute_path(expanded):
            expanded = os.path.abspath(expanded)
        cleaned.append(expanded)
    if dedupe:
        cleaned = dedupe_path_list(cleaned, case_sensitive=case_sensitive)
    return join_path_list(cleaned, pathsep=pathsep)


# ---------------------------------------------------------------------------
# Line-ending / newline normalization
# ---------------------------------------------------------------------------


def detect_line_ending(text: str, default: str = "\n") -> str:
    """Detect the dominant line ending in *text* (``\\r\\n``, ``\\n`` or ``\\r``)."""

    crlf = text.count("\r\n")
    without_crlf = text.replace("\r\n", "")
    lf = without_crlf.count("\n")
    cr = without_crlf.count("\r")
    counts = {"\r\n": crlf, "\n": lf, "\r": cr}
    if crlf + lf + cr == 0:
        return default if default in _LINE_ENDINGS else "\n"

    order = [default] if default in _LINE_ENDINGS else []
    order.extend(ending for ending in ("\n", "\r\n", "\r") if ending not in order)
    best = order[0]
    best_count = counts[best]
    for ending in order[1:]:
        if counts[ending] > best_count:
            best = ending
            best_count = counts[ending]
    return best


def detect_newline(data: bytes | bytearray, default: str = "\n") -> str:
    """Detect the dominant line ending in raw bytes."""

    return detect_line_ending(bytes(data).decode("latin-1"), default=default)


def normalize_newlines(text: str, ending: str | LineEnding = "\n") -> str:
    """Convert all CRLF/CR/LF sequences in *text* to *ending*."""

    target = ending.value if isinstance(ending, LineEnding) else ending
    if target not in _LINE_ENDINGS:
        raise ValueError(f"unsupported line ending: {ending!r}")
    unified = text.replace("\r\n", "\n").replace("\r", "\n")
    if target == "\n":
        return unified
    return unified.replace("\n", target)


def to_lf(text: str) -> str:
    """Convert all newlines in *text* to LF."""

    return normalize_newlines(text, "\n")


def to_crlf(text: str) -> str:
    """Convert all newlines in *text* to CRLF."""

    return normalize_newlines(text, "\r\n")


def to_cr(text: str) -> str:
    """Convert all newlines in *text* to CR."""

    return normalize_newlines(text, "\r")


def convert_line_endings(text: str, ending: str | LineEnding) -> str:
    """Alias for :func:`normalize_newlines`."""

    return normalize_newlines(text, ending)


def platform_line_ending(os_info: Optional[OSInfo] = None) -> str:
    """Return the conventional newline for *os_info* (or the host)."""

    info = current_os() if os_info is None else os_info
    return "\r\n" if info.is_windows else "\n"


def normalize_text_for_platform(
    text: str,
    os_info: Optional[OSInfo] = None,
) -> str:
    """Normalize *text* newlines to the target platform convention."""

    return normalize_newlines(text, platform_line_ending(os_info))


def ensure_trailing_newline(
    text: str,
    ending: Optional[str] = None,
    *,
    os_info: Optional[OSInfo] = None,
) -> str:
    """Ensure non-empty *text* ends with a newline.

    Existing trailing newlines are left untouched; empty text stays empty.
    """

    if not text:
        return text
    if text.endswith(("\n", "\r")):
        return text
    newline = ending if ending is not None else platform_line_ending(os_info)
    if newline not in _LINE_ENDINGS:
        raise ValueError(f"unsupported line ending: {newline!r}")
    return text + newline


def strip_trailing_newlines(text: str) -> str:
    """Remove all trailing CR/LF characters from *text*."""

    return text.rstrip("\r\n")
