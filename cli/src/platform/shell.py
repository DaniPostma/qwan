"""Shell detection, quoting, and executable/``PATH`` helpers.

All helpers are cross-platform: Windows command resolution honours
``PATHEXT`` and case-insensitive matching, while POSIX resolution checks the
execute bit.  Mapping-returning PATH mutators never mutate ``os.environ`` or
the caller's mapping; they return a new environment dictionary.
"""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys
from dataclasses import dataclass
from enum import Enum
from typing import Any, Iterable, Mapping, Optional, Sequence

from .os_detect import OSInfo, current_os, detect_os
from .paths import (
    dedupe_path_list,
    expand_path,
    expand_vars,
    is_absolute_path,
    join_path_list,
    split_path_list,
)


class ShellKind(str, Enum):
    """Supported shell families recognised from executable names."""

    SH = "sh"
    BASH = "bash"
    ZSH = "zsh"
    FISH = "fish"
    DASH = "dash"
    KSH = "ksh"
    CSH = "csh"
    TCSH = "tcsh"
    NU = "nu"
    POWERSHELL = "powershell"
    PWSH = "pwsh"
    CMD = "cmd"
    XONSH = "xonsh"
    UNKNOWN = "unknown"

    def __str__(self) -> str:  # pragma: no cover - trivial
        return self.value


_POSIX_FAMILY = frozenset(
    {
        ShellKind.SH,
        ShellKind.BASH,
        ShellKind.ZSH,
        ShellKind.DASH,
        ShellKind.KSH,
        ShellKind.CSH,
        ShellKind.TCSH,
    }
)
_POWERSHELL_KINDS = frozenset({ShellKind.POWERSHELL, ShellKind.PWSH})

DEFAULT_PATHEXT = (
    ".COM",
    ".EXE",
    ".BAT",
    ".CMD",
    ".VBS",
    ".VBE",
    ".JS",
    ".JSE",
    ".WSF",
    ".WSH",
    ".MSC",
)

_SAFE_FISH_RE = re.compile(r"^[A-Za-z0-9_@%+=:,./-]+$")
_CMD_SPECIAL_CHARS = frozenset(' \t"&|<>()^;=,')
_WINDOWS_UNSAFE_SHELL_CHARS = frozenset("%!\x00\r\n")
_VERSION_SUFFIX_RE = re.compile(r"[-.]?\d+(?:\.\d+)*$")


def shell_kind_from_name(name: str) -> ShellKind:
    """Map an executable name or path to :class:`ShellKind`."""

    if not name:
        return ShellKind.UNKNOWN
    base = re.split(r"[\\/]", str(name).strip())[-1]
    if base.startswith("-") and len(base) > 1:  # login shell argv[0] marker
        base = base[1:]
    lowered = base.lower()
    for suffix in (".exe", ".cmd", ".bat", ".com"):
        if lowered.endswith(suffix):
            lowered = lowered[: -len(suffix)]
            break
    if lowered in ("powershell", "powershell_ise", "pwsh"):
        return ShellKind.PWSH if lowered == "pwsh" else ShellKind.POWERSHELL
    if lowered in ("cmd", "cmd.exe"):
        return ShellKind.CMD
    if lowered in ("bash", "rbash"):
        return ShellKind.BASH
    if lowered in ("zsh",):
        return ShellKind.ZSH
    if lowered in ("fish",):
        return ShellKind.FISH
    if lowered in ("sh",):
        return ShellKind.SH
    if lowered in ("dash",):
        return ShellKind.DASH
    if lowered in ("ksh", "ksh93", "mksh", "pdksh"):
        return ShellKind.KSH
    if lowered in ("csh",):
        return ShellKind.CSH
    if lowered in ("tcsh",):
        return ShellKind.TCSH
    if lowered in ("nu", "nushell"):
        return ShellKind.NU
    if lowered in ("xonsh",):
        return ShellKind.XONSH
    stripped = _VERSION_SUFFIX_RE.sub("", lowered)
    if stripped != lowered:
        # e.g. sh-5.2, bash-5.2, fish3
        return shell_kind_from_name(stripped)
    return ShellKind.UNKNOWN


def shell_family(kind: ShellKind) -> str:
    """Return a coarse family name for *kind*."""

    if kind in _POSIX_FAMILY:
        return "posix"
    if kind is ShellKind.FISH:
        return "fish"
    if kind in _POWERSHELL_KINDS:
        return "powershell"
    if kind is ShellKind.CMD:
        return "cmd"
    if kind is ShellKind.NU:
        return "nu"
    if kind is ShellKind.XONSH:
        return "xonsh"
    return "unknown"


@dataclass(frozen=True)
class ShellInfo:
    """Detected shell executable information."""

    kind: ShellKind
    name: str
    path: Optional[str]
    family: str

    @property
    def is_posix(self) -> bool:
        """True for POSIX-style shells (sh/bash/zsh/dash/ksh/csh/tcsh)."""

        return self.family == "posix"

    @property
    def is_fish(self) -> bool:
        return self.kind is ShellKind.FISH

    @property
    def is_powershell(self) -> bool:
        return self.family == "powershell"

    @property
    def is_cmd(self) -> bool:
        return self.kind is ShellKind.CMD

    @property
    def is_windows_shell(self) -> bool:
        """True for Windows-native command interpreters."""

        return self.family in ("powershell", "cmd")

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serialisable representation."""

        return {
            "kind": self.kind.value,
            "name": self.name,
            "path": self.path,
            "family": self.family,
            "is_posix": self.is_posix,
            "is_windows_shell": self.is_windows_shell,
        }


def _resolve_os(os_info: Optional[OSInfo], env: Optional[Mapping[str, str]]) -> OSInfo:
    if os_info is not None:
        return os_info
    if env is not None:
        return detect_os(env=env)
    return current_os()


def _parent_process_name() -> Optional[str]:
    try:
        from .proc import parent_process_name as _ppn

        return _ppn()
    except Exception:
        return None


def detect_shell(
    env: Optional[Mapping[str, str]] = None,
    os_info: Optional[OSInfo] = None,
    *,
    shell_path: Optional[str] = None,
    parent_process: Optional[str] = None,
) -> ShellInfo:
    """Detect the interactive/user shell.

    Priority: explicit ``shell_path``; ``SHELL`` environment variable (or
    Windows ``COMSPEC`` on native Windows when ``SHELL`` is unset); supplied
    ``parent_process``; the parent process name (from ``/proc`` on Linux);
    platform default (``cmd.exe`` on Windows, ``/bin/sh`` elsewhere).
    """

    mapping = os.environ if env is None else env
    info = _resolve_os(os_info, env)

    raw_path: Optional[str] = None
    source_name: Optional[str] = None

    if shell_path:
        raw_path = shell_path
    elif mapping.get("SHELL"):
        raw_path = mapping.get("SHELL")
    elif parent_process:
        source_name = parent_process
    elif info.is_windows and mapping.get("COMSPEC"):
        raw_path = mapping.get("COMSPEC")
    else:
        parent = _parent_process_name()
        if parent and parent != "init":
            source_name = parent
        elif info.is_windows:
            raw_path = mapping.get("COMSPEC") or "cmd.exe"
        else:
            raw_path = "/bin/sh"

    if raw_path:
        kind = shell_kind_from_name(raw_path)
        name = raw_path.replace("\\", "/").rsplit("/", 1)[-1] or raw_path
        if kind is ShellKind.UNKNOWN:
            # A wrapper such as /usr/bin/env or a custom name: fall back to
            # the parent process hint when available.
            if parent_process and shell_kind_from_name(parent_process) is not ShellKind.UNKNOWN:
                source_name = parent_process
                raw_path = None
            elif kind is ShellKind.UNKNOWN and not raw_path:
                raw_path = None
        if raw_path is not None:
            return ShellInfo(
                kind=kind,
                name=name,
                path=raw_path,
                family=shell_family(kind),
            )

    if source_name:
        kind = shell_kind_from_name(source_name)
        return ShellInfo(
            kind=kind,
            name=source_name,
            path=None,
            family=shell_family(kind),
        )

    fallback = "cmd.exe" if info.is_windows else "/bin/sh"
    kind = shell_kind_from_name(fallback)
    return ShellInfo(kind=kind, name=fallback.rsplit("/", 1)[-1], path=fallback, family=shell_family(kind))


def default_shell(env: Optional[Mapping[str, str]] = None, os_info: Optional[OSInfo] = None) -> ShellInfo:
    """Return the platform default shell, ignoring user overrides."""

    info = _resolve_os(os_info, env)
    if info.is_windows:
        mapping = os.environ if env is None else env
        path = mapping.get("COMSPEC") or "cmd.exe"
        kind = shell_kind_from_name(path)
        return ShellInfo(kind=kind, name=path.rsplit("\\", 1)[-1], path=path, family=shell_family(kind))
    kind = ShellKind.SH
    return ShellInfo(kind=kind, name="sh", path="/bin/sh", family=shell_family(kind))


# ---------------------------------------------------------------------------
# Shell quoting
# ---------------------------------------------------------------------------


def _reject_nul(value: str) -> None:
    if "\x00" in value:
        raise ValueError("shell arguments must not contain NUL bytes")


def quote_posix(value: str) -> str:
    """Quote one argument for POSIX shells using :func:`shlex.quote`."""

    _reject_nul(value)
    return shlex.quote(value)


def quote_fish(value: str) -> str:
    """Quote one argument for the fish shell."""

    _reject_nul(value)
    if not value:
        return "''"
    if _SAFE_FISH_RE.match(value):
        return value
    escaped = value.replace("\\", "\\\\").replace("'", "\\'")
    return f"'{escaped}'"


def quote_powershell(value: str) -> str:
    """Quote one argument for PowerShell (single-quoted literal string)."""

    _reject_nul(value)
    return "'" + value.replace("'", "''") + "'"


def _quote_windows_argv(value: str) -> str:
    """Quote one argument using Windows CreateProcess backslash rules."""

    result: list[str] = ['"']
    backslashes = 0
    for char in value:
        if char == "\\":
            backslashes += 1
        elif char == '"':
            result.append("\\" * (backslashes * 2 + 1))
            result.append('"')
            backslashes = 0
        else:
            if backslashes:
                result.append("\\" * backslashes)
                backslashes = 0
            result.append(char)
    if backslashes:
        result.append("\\" * (backslashes * 2))
    result.append('"')
    return "".join(result)


def quote_cmd(value: str) -> str:
    """Quote one argument for ``cmd.exe``.

    Rejects characters that cmd expands even inside double quotes (``%``,
    ``!``) and line breaks/NUL, which cannot be represented safely.  Prefer
    ``shell=False`` argv execution for untrusted input.
    """

    _reject_nul(value)
    if any(char in _WINDOWS_UNSAFE_SHELL_CHARS for char in value):
        raise ValueError(
            "argument contains characters that cmd.exe expands inside quotes (% ! CR LF)"
        )
    if value == "":
        return '""'
    if any(char in _CMD_SPECIAL_CHARS for char in value):
        return _quote_windows_argv(value)
    return value


def quote_nu(value: str) -> str:
    """Quote one argument for Nushell using a double-quoted string."""

    _reject_nul(value)
    escaped = (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("$", "\\$")
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
    )
    return f'"{escaped}"'


def _resolve_shell_kind(
    shell: Optional[ShellInfo | ShellKind | str],
    env: Optional[Mapping[str, str]],
    os_info: Optional[OSInfo],
) -> tuple[ShellKind, OSInfo]:
    info = _resolve_os(os_info, env)
    if shell is None:
        return detect_shell(env, info).kind, info
    if isinstance(shell, ShellInfo):
        return shell.kind, info
    if isinstance(shell, ShellKind):
        return shell, info
    if isinstance(shell, str):
        try:
            return ShellKind(shell.strip().lower()), info
        except ValueError:
            kind = shell_kind_from_name(shell)
            if kind is not ShellKind.UNKNOWN:
                return kind, info
            return detect_shell(env, info).kind, info
    raise TypeError(f"unsupported shell specification: {shell!r}")


def quote_arg(
    arg: str,
    *,
    shell: Optional[ShellInfo | ShellKind | str] = None,
    env: Optional[Mapping[str, str]] = None,
    os_info: Optional[OSInfo] = None,
) -> str:
    """Quote one argument for the selected (or detected) shell."""

    value = os.fspath(arg) if isinstance(arg, os.PathLike) else str(arg)
    kind, info = _resolve_shell_kind(shell, env, os_info)
    if kind is ShellKind.FISH:
        return quote_fish(value)
    if kind in _POWERSHELL_KINDS:
        return quote_powershell(value)
    if kind is ShellKind.CMD:
        return quote_cmd(value)
    if kind is ShellKind.NU:
        return quote_nu(value)
    if kind is ShellKind.UNKNOWN:
        if info.is_windows:
            return quote_cmd(value)
        return quote_posix(value)
    return quote_posix(value)


def join_command(
    args: Sequence[str],
    *,
    shell: Optional[ShellInfo | ShellKind | str] = None,
    env: Optional[Mapping[str, str]] = None,
    os_info: Optional[OSInfo] = None,
) -> str:
    """Join argv into a shell command line using shell-appropriate quoting."""

    if isinstance(args, (str, bytes)):
        raise TypeError("join_command expects a sequence of arguments, not a string")
    kind, info = _resolve_shell_kind(shell, env, os_info)
    return " ".join(
        quote_arg(os.fspath(arg) if isinstance(arg, os.PathLike) else str(arg), shell=kind, os_info=info)
        for arg in args
    )


# ---------------------------------------------------------------------------
# Executable / PATH helpers
# ---------------------------------------------------------------------------


class ExecutableNotFoundError(FileNotFoundError):
    """Raised when :func:`require_executable` cannot find a command."""

    def __init__(self, executable: str, message: Optional[str] = None) -> None:
        self.executable = executable
        super().__init__(message or f"executable not found on PATH: {executable}")


def default_pathext(env: Optional[Mapping[str, str]] = None) -> tuple[str, ...]:
    """Return Windows ``PATHEXT`` extensions (defaults when unset)."""

    mapping = os.environ if env is None else env
    raw = mapping.get("PATHEXT") or mapping.get("PathExt") or mapping.get("pathext")
    if raw:
        extensions = [part.strip() for part in raw.split(";") if part.strip()]
        if extensions:
            return tuple(extensions)
    return DEFAULT_PATHEXT


def path_entries(
    env: Optional[Mapping[str, str]] = None,
    *,
    pathsep: Optional[str] = None,
    expand: bool = False,
    os_info: Optional[OSInfo] = None,
) -> list[str]:
    """Return parsed ``PATH`` entries from ``env``."""

    mapping = os.environ if env is None else env
    if pathsep is None:
        info = _resolve_os(os_info, env)
        pathsep = info.path_list_separator
    raw = mapping.get("PATH")
    if raw is None:
        raw = mapping.get("Path")
    if raw is None:
        raw = mapping.get("path")
    entries = split_path_list(raw, pathsep=pathsep)
    if expand:
        entries = [expand_vars(entry, mapping) for entry in entries]
    return entries


def is_executable(
    path: os.PathLike[str] | str,
    *,
    os_info: Optional[OSInfo] = None,
    env: Optional[Mapping[str, str]] = None,
    pathext: Optional[Sequence[str]] = None,
    check_access: bool = True,
) -> bool:
    """True when *path* is a regular file that can be executed.

    On Windows, this checks that the suffix is listed in ``PATHEXT`` (defaults
    to the conventional Windows extensions).  On POSIX it checks the execute
    permission bits when ``check_access`` is true.
    """

    try:
        text = os.fspath(path)
        if not text or "\x00" in text:
            return False
        if not os.path.isfile(text):
            return False
    except (OSError, ValueError, TypeError):
        return False

    info = _resolve_os(os_info, env)
    mapping = os.environ if env is None else env
    if info.is_windows:
        extensions = pathext if pathext is not None else default_pathext(mapping)
        suffix = os.path.splitext(text)[1].lower()
        if not suffix:
            return False
        return suffix in {ext.lower() if ext.startswith(".") else f".{ext.lower()}" for ext in extensions}

    if not check_access:
        return True
    try:
        return os.access(text, os.X_OK)
    except (OSError, ValueError):
        return False


def _candidate_names(name: str, *, windows: bool, extensions: Sequence[str]) -> list[str]:
    names = [name]
    if windows:
        lower = name.lower()
        if any(lower.endswith(ext.lower()) for ext in extensions):
            return names
        for ext in extensions:
            suffix = ext if ext.startswith(".") else f".{ext}"
            names.append(name + suffix)
    return names


def _has_path_separator(value: str) -> bool:
    return any(sep in value for sep in ("/", "\\"))


def find_executable(
    name: str,
    env: Optional[Mapping[str, str]] = None,
    *,
    os_info: Optional[OSInfo] = None,
    path: Optional[str] = None,
    pathext: Optional[Sequence[str]] = None,
    check_access: bool = True,
) -> Optional[str]:
    """Locate an executable on ``PATH`` (POSIX and Windows rules).

    Returns an absolute path string to the first executable match, or
    ``None``.  The current directory is never searched implicitly: it is used
    only for names that themselves contain a path separator or when an empty
    entry is absent from the parsed PATH.
    """

    if not name or "\x00" in name:
        return None
    info = _resolve_os(os_info, env)
    mapping = os.environ if env is None else env
    extensions = (
        tuple(pathext)
        if pathext is not None
        else (default_pathext(mapping) if info.is_windows else ())
    )
    windows_rules = info.is_windows or info.is_cygwin or info.is_msys
    candidates = _candidate_names(name, windows=windows_rules, extensions=extensions)

    def probe(directory: str, raw_name: str) -> Optional[str]:
        for candidate in _candidate_names(raw_name, windows=windows_rules, extensions=extensions):
            joined = os.path.join(directory, candidate)
            if is_executable(
                joined,
                os_info=info,
                env=mapping,
                pathext=extensions,
                check_access=check_access,
            ):
                return os.path.abspath(joined)
        return None

    if _has_path_separator(name) or is_absolute_path(name):
        expanded = str(expand_path(name, mapping, os_info=info))
        return _probe_path(expanded, candidates, info, mapping, extensions, check_access)

    if path is not None:
        raw_entries = split_path_list(path, pathsep=info.path_list_separator)
        search_entries = [expand_vars(entry, mapping) for entry in raw_entries]
    else:
        search_entries = path_entries(mapping, pathsep=info.path_list_separator, expand=True)

    for entry in search_entries:
        if not entry:
            continue
        expanded_entry = str(expand_path(entry, mapping, os_info=info))
        found = probe(expanded_entry, name)
        if found is not None:
            return found
    return None


def _probe_path(
    candidate_path: str,
    candidates: Sequence[str],
    info: OSInfo,
    mapping: Mapping[str, str],
    extensions: Sequence[str],
    check_access: bool,
) -> Optional[str]:
    # ``candidate_path`` is the already-expanded name (may be relative).
    for index, candidate in enumerate(candidates):
        if index == 0:
            target = candidate_path
        else:
            suffix = candidate[len(candidates[0]):]
            target = candidate_path + suffix
        if is_executable(
            target,
            os_info=info,
            env=mapping,
            pathext=extensions,
            check_access=check_access,
        ):
            return os.path.abspath(target)
    return None


def which(
    name: str,
    env: Optional[Mapping[str, str]] = None,
    *,
    os_info: Optional[OSInfo] = None,
    path: Optional[str] = None,
    pathext: Optional[Sequence[str]] = None,
    check_access: bool = True,
) -> Optional[str]:
    """Alias for :func:`find_executable`."""

    return find_executable(
        name,
        env,
        os_info=os_info,
        path=path,
        pathext=pathext,
        check_access=check_access,
    )


def find_all_executables(
    name: str,
    env: Optional[Mapping[str, str]] = None,
    *,
    os_info: Optional[OSInfo] = None,
    path: Optional[str] = None,
    pathext: Optional[Sequence[str]] = None,
    check_access: bool = True,
) -> list[str]:
    """Return every executable match for *name* in PATH order."""

    if not name or "\x00" in name:
        return []
    info = _resolve_os(os_info, env)
    mapping = os.environ if env is None else env
    extensions = (
        tuple(pathext)
        if pathext is not None
        else (default_pathext(mapping) if info.is_windows else ())
    )
    windows_rules = info.is_windows or info.is_cygwin or info.is_msys

    if _has_path_separator(name) or is_absolute_path(name):
        expanded = str(expand_path(name, mapping, os_info=info))
        found = _probe_path(
            expanded,
            _candidate_names(name, windows=windows_rules, extensions=extensions),
            info,
            mapping,
            extensions,
            check_access,
        )
        return [found] if found else []

    if path is not None:
        raw_entries = split_path_list(path, pathsep=info.path_list_separator)
        search_entries = [expand_vars(entry, mapping) for entry in raw_entries]
    else:
        search_entries = path_entries(mapping, pathsep=info.path_list_separator, expand=True)

    matches: list[str] = []
    seen: set[str] = set()
    for entry in search_entries:
        if not entry:
            continue
        expanded_entry = str(expand_path(entry, mapping, os_info=info))
        if len(expanded_entry) >= 2 and expanded_entry[0] == expanded_entry[-1] == '"':
            expanded_entry = expanded_entry[1:-1]
        for candidate in _candidate_names(name, windows=windows_rules, extensions=extensions):
            target = os.path.join(expanded_entry, candidate)
            if is_executable(
                target,
                os_info=info,
                env=mapping,
                pathext=extensions,
                check_access=check_access,
            ):
                absolute = os.path.abspath(target)
                compare_key = absolute.casefold() if info.is_windows else absolute
                if compare_key not in seen:
                    seen.add(compare_key)
                    matches.append(absolute)
                break
    return matches


def which_all(
    name: str,
    env: Optional[Mapping[str, str]] = None,
    *,
    os_info: Optional[OSInfo] = None,
    path: Optional[str] = None,
    pathext: Optional[Sequence[str]] = None,
    check_access: bool = True,
) -> list[str]:
    """Alias for :func:`find_all_executables`."""

    return find_all_executables(
        name,
        env,
        os_info=os_info,
        path=path,
        pathext=pathext,
        check_access=check_access,
    )


def require_executable(
    name: str,
    env: Optional[Mapping[str, str]] = None,
    *,
    os_info: Optional[OSInfo] = None,
    path: Optional[str] = None,
    pathext: Optional[Sequence[str]] = None,
) -> str:
    """Return the resolved executable or raise :class:`ExecutableNotFoundError`."""

    found = find_executable(
        name,
        env,
        os_info=os_info,
        path=path,
        pathext=pathext,
        check_access=True,
    )
    if found is None:
        raise ExecutableNotFoundError(name)
    return found


def executable_name(name: str, *, os_info: Optional[OSInfo] = None) -> str:
    """Return the platform-appropriate executable file name for *name*."""

    info = current_os() if os_info is None else os_info
    if info.is_windows and not name.lower().endswith((".exe", ".cmd", ".bat", ".com", ".ps1")):
        return name + ".exe"
    return name


def _path_key(env: Mapping[str, str], info: OSInfo) -> str:
    if info.is_windows:
        for key in env:
            if key.upper() == "PATH":
                return key
        return "PATH"
    if "PATH" in env:
        return "PATH"
    if info.is_windows and "Path" in env:
        return "Path"
    return "PATH"


def _modify_path(
    env: Optional[Mapping[str, str]],
    *,
    prepend: Sequence[str] = (),
    append: Sequence[str] = (),
    remove: Sequence[str] = (),
    os_info: Optional[OSInfo] = None,
    dedupe: bool = True,
) -> dict[str, str]:
    mapping = dict(os.environ if env is None else env)
    info = _resolve_os(os_info, env)
    key = _path_key(mapping, info)
    pathsep = info.path_list_separator
    case_sensitive = not (info.is_windows or info.is_macos)

    existing = split_path_list(mapping.get(key), pathsep=pathsep)
    remove_keys = {
        entry if case_sensitive else entry.casefold()
        for entry in remove
        if entry
    }
    filtered = [
        entry
        for entry in existing
        if (entry if case_sensitive else entry.casefold()) not in remove_keys
    ]
    combined = [str(entry) for entry in prepend if entry] + filtered + [str(entry) for entry in append if entry]
    if dedupe:
        combined = dedupe_path_list(combined, case_sensitive=case_sensitive)
    mapping[key] = join_path_list(combined, pathsep=pathsep)
    return mapping


def prepend_path(
    entry: str,
    env: Optional[Mapping[str, str]] = None,
    *,
    os_info: Optional[OSInfo] = None,
    dedupe: bool = True,
) -> dict[str, str]:
    """Return a copy of *env* with *entry* prepended to ``PATH``."""

    return _modify_path(env, prepend=[entry], os_info=os_info, dedupe=dedupe)


def append_path(
    entry: str,
    env: Optional[Mapping[str, str]] = None,
    *,
    os_info: Optional[OSInfo] = None,
    dedupe: bool = True,
) -> dict[str, str]:
    """Return a copy of *env* with *entry* appended to ``PATH``."""

    return _modify_path(env, append=[entry], os_info=os_info, dedupe=dedupe)


def remove_from_path(
    entries: Iterable[str],
    env: Optional[Mapping[str, str]] = None,
    *,
    os_info: Optional[OSInfo] = None,
) -> dict[str, str]:
    """Return a copy of *env* with matching ``PATH`` entries removed."""

    if isinstance(entries, str):
        entries = [entries]
    return _modify_path(env, remove=list(entries), os_info=os_info)


def sanitize_path_entries(
    entries: Iterable[str],
    *,
    env: Optional[Mapping[str, str]] = None,
    os_info: Optional[OSInfo] = None,
    keep_relative: bool = False,
    dedupe: bool = True,
) -> list[str]:
    """Expanded, non-empty, optionally absolute-only, deduplicated entries."""

    mapping = os.environ if env is None else env
    info = _resolve_os(os_info, env)
    cleaned: list[str] = []
    for entry in entries:
        if not entry or "\x00" in entry:
            continue
        expanded = expand_vars(entry.strip(), mapping)
        if not expanded:
            continue
        expanded = str(expand_path(expanded, mapping, os_info=info))
        if not keep_relative and not is_absolute_path(expanded):
            continue
        cleaned.append(expanded)
    if dedupe:
        case_sensitive = not (info.is_windows or info.is_macos)
        cleaned = dedupe_path_list(cleaned, case_sensitive=case_sensitive)
    return cleaned


def sanitize_path_value(
    value: Optional[str],
    *,
    env: Optional[Mapping[str, str]] = None,
    os_info: Optional[OSInfo] = None,
    keep_relative: bool = False,
    dedupe: bool = True,
) -> str:
    """Sanitize a raw ``PATH`` string (drops empty, relative, and duplicate entries)."""

    info = _resolve_os(os_info, env)
    entries = split_path_list(value, pathsep=info.path_list_separator)
    cleaned = sanitize_path_entries(
        entries,
        env=env,
        os_info=info,
        keep_relative=keep_relative,
        dedupe=dedupe,
    )
    return join_path_list(cleaned, pathsep=info.path_list_separator)
