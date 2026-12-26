"""Operating-system detection for the QWAN CLI.

This module intentionally does **not** import the standard-library ``platform``
module.  The package itself is named ``platform`` and may be importable before
the standard library on some ``sys.path`` configurations; keeping this module
free of that import avoids recursion and shadowing surprises.

Everything here is pure stdlib and has injectable inputs so callers (doctor,
tests, diagnostics) can reason about a foreign environment without touching the
host::

    info = detect_os(env={"WSL_DISTRO_NAME": "Ubuntu"},
                     sys_platform="linux",
                     proc_version_text="Linux ... Microsoft ...",
                     kernel_release_text="5.15.0-microsoft-standard-WSL2")
    assert info.family is OSFamily.WSL
"""

from __future__ import annotations

import os
import re
import sys
from dataclasses import dataclass
from enum import Enum
from functools import lru_cache
from typing import Any, Mapping, Optional


class OSFamily(str, Enum):
    """Coarse operating-system family used across the CLI."""

    LINUX = "linux"
    MACOS = "macos"
    WINDOWS = "windows"
    WSL = "wsl"
    FREEBSD = "freebsd"
    OPENBSD = "openbsd"
    NETBSD = "netbsd"
    UNIX = "unix"
    UNKNOWN = "unknown"

    def __str__(self) -> str:  # pragma: no cover - trivial
        return self.value


_WSL_ENV_MARKERS = ("WSL_DISTRO_NAME", "WSL_INTEROP", "WSLENV")
_WSL_TEXT_MARKERS = ("microsoft", "wsl")
_CONTAINER_ENV_MARKERS = (
    "DOCKER_CONTAINER",
    "container",
    "KUBERNETES_SERVICE_HOST",
    "PODMAN_CONTAINER",
)
_OS_RELEASE_PATHS = ("/etc/os-release", "/usr/lib/os-release")
_PROC_VERSION_PATH = "/proc/version"
_KERNEL_RELEASE_PATH = "/proc/sys/kernel/osrelease"
_CGROUP_PATHS = ("/proc/1/cgroup", "/proc/self/cgroup")


def _read_text(path: str) -> Optional[str]:
    """Return the contents of *path*, or ``None`` when it cannot be read."""

    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            return handle.read()
    except (OSError, ValueError):
        return None


def _read_first(paths: tuple[str, ...]) -> Optional[str]:
    for path in paths:
        text = _read_text(path)
        if text is not None:
            return text
    return None


def _env_get(env: Mapping[str, str], *names: str) -> Optional[str]:
    for name in names:
        value = env.get(name)
        if value is not None and value != "":
            return value
    return None


def parse_os_release(text: str) -> dict[str, str]:
    """Parse ``/etc/os-release``-style ``KEY=VALUE`` content.

    Comments, blank lines and malformed lines are ignored.  Single- and
    double-quoted values are unquoted, and the common backslash escapes used
    by os-release are decoded.
    """

    result: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if not key or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            quote = value[0]
            value = value[1:-1]
            if quote == '"':
                value = (
                    value.replace('\\"', '"')
                    .replace("\\$", "$")
                    .replace("\\`", "`")
                    .replace("\\\\", "\\")
                )
        result[key] = value
    return result


def _has_wsl_text(*texts: Optional[str]) -> bool:
    joined = "\n".join(text for text in texts if text).lower()
    return any(marker in joined for marker in _WSL_TEXT_MARKERS)


def detect_wsl_version(
    proc_version: Optional[str] = None,
    kernel_release: Optional[str] = None,
) -> Optional[int]:
    """Return ``1`` or ``2`` when *proc_version*/*kernel_release* look like WSL.

    ``None`` means the supplied text does not identify a WSL kernel.  When the
    arguments are omitted the host files are read.
    """

    if proc_version is None:
        proc_version = _read_text(_PROC_VERSION_PATH)
    if kernel_release is None:
        kernel_release = _read_text(_KERNEL_RELEASE_PATH)

    joined = "\n".join(part for part in (proc_version, kernel_release) if part).lower()
    if not any(marker in joined for marker in _WSL_TEXT_MARKERS):
        return None
    if "wsl2" in joined or "microsoft-standard" in joined:
        return 2
    return 1


def is_wsl(
    env: Optional[Mapping[str, str]] = None,
    proc_version: Optional[str] = None,
    kernel_release: Optional[str] = None,
) -> bool:
    """Return ``True`` when running inside Windows Subsystem for Linux."""

    if env is None:
        env = os.environ
    if any(env.get(name) for name in _WSL_ENV_MARKERS):
        return True

    if proc_version is None:
        proc_version = _read_text(_PROC_VERSION_PATH)
    if kernel_release is None:
        kernel_release = _read_text(_KERNEL_RELEASE_PATH)
    return _has_wsl_text(proc_version, kernel_release)


def is_container(
    env: Optional[Mapping[str, str]] = None,
    dockerenv_exists: Optional[bool] = None,
    container_env_exists: Optional[bool] = None,
    cgroup_text: Optional[str] = None,
) -> bool:
    """Best-effort container detection (Docker, Podman, Kubernetes, LXC)."""

    if env is None:
        env = os.environ
    if any(env.get(name) for name in _CONTAINER_ENV_MARKERS):
        return True
    if "/docker/" in env.get("container", ""):
        return True

    if dockerenv_exists is None:
        dockerenv_exists = os.path.exists("/.dockerenv")
    if dockerenv_exists:
        return True

    if container_env_exists is None:
        container_env_exists = os.path.exists("/run/.containerenv")
    if container_env_exists:
        return True

    if cgroup_text is None:
        cgroup_text = _read_first(_CGROUP_PATHS)
    if cgroup_text:
        lowered = cgroup_text.lower()
        if any(
            marker in lowered
            for marker in ("docker", "kubepods", "libpod", "lxc", "containerd", "podman")
        ):
            return True
    return False


def _windows_version() -> tuple[str, str]:
    if sys.platform != "win32":
        return "", ""
    try:
        version = sys.getwindowsversion()  # type: ignore[attr-defined]
    except Exception:
        return "", ""
    release = f"{version.major}.{version.minor}.{version.build}"
    return release, release


def _posix_uname() -> tuple[str, str, str]:
    try:
        info = os.uname()
    except (AttributeError, OSError):
        return "", "", ""
    return info.release, info.version, info.machine


def _machine_from_env(env: Mapping[str, str]) -> str:
    return (
        env.get("PROCESSOR_ARCHITEW6432")
        or env.get("PROCESSOR_ARCHITECTURE")
        or ""
    )


@dataclass(frozen=True)
class OSInfo:
    """Immutable description of the detected operating system."""

    family: OSFamily
    name: str
    release: str
    version: str
    machine: str
    is_posix: bool
    is_windows: bool
    is_macos: bool
    is_linux: bool
    is_wsl: bool
    is_bsd: bool
    is_cygwin: bool
    is_msys: bool
    is_container: bool
    wsl_version: Optional[int]
    wsl_distro_name: Optional[str]
    distribution: Optional[str]
    distribution_version: Optional[str]

    @property
    def is_unix(self) -> bool:
        """True for POSIX-like systems (including WSL and macOS)."""

        return self.is_posix

    @property
    def path_separator(self) -> str:
        """Native path component separator (``/`` or ``\\``)."""

        return "\\" if self.is_windows else "/"

    @property
    def path_list_separator(self) -> str:
        """Native ``PATH`` list separator (``:`` or ``;``)."""

        return ";" if self.is_windows else ":"

    @property
    def line_ending(self) -> str:
        """Conventional text line ending for the platform."""

        return "\r\n" if self.is_windows else "\n"

    @property
    def executable_suffix(self) -> str:
        """Conventional executable suffix (``.exe`` on Windows, else empty)."""

        return ".exe" if self.is_windows else ""

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serialisable representation."""

        return {
            "family": self.family.value,
            "name": self.name,
            "release": self.release,
            "version": self.version,
            "machine": self.machine,
            "is_posix": self.is_posix,
            "is_windows": self.is_windows,
            "is_macos": self.is_macos,
            "is_linux": self.is_linux,
            "is_wsl": self.is_wsl,
            "is_bsd": self.is_bsd,
            "is_cygwin": self.is_cygwin,
            "is_msys": self.is_msys,
            "is_container": self.is_container,
            "wsl_version": self.wsl_version,
            "wsl_distro_name": self.wsl_distro_name,
            "distribution": self.distribution,
            "distribution_version": self.distribution_version,
        }


def detect_os(
    env: Optional[Mapping[str, str]] = None,
    sys_platform: Optional[str] = None,
    os_release_text: Optional[str] = None,
    proc_version_text: Optional[str] = None,
    kernel_release_text: Optional[str] = None,
    machine: Optional[str] = None,
    container: Optional[bool] = None,
) -> OSInfo:
    """Detect the current (or an injected) operating-system environment.

    ``env`` defaults to ``os.environ`` and ``sys_platform`` to ``sys.platform``.
    The textual arguments default to reading the corresponding host files;
    pass an empty string to simulate their absence.
    """

    if env is None:
        env = os.environ
    if sys_platform is None:
        sys_platform = sys.platform

    platform_lower = sys_platform.lower()
    uname_release, uname_version, uname_machine = _posix_uname()
    release = uname_release
    version = uname_version

    if os_release_text is None:
        os_release_text = _read_first(_OS_RELEASE_PATHS) or ""
    os_release = parse_os_release(os_release_text)

    wsl_detected = False
    wsl_version: Optional[int] = None
    wsl_distro = env.get("WSL_DISTRO_NAME") or None

    distribution = os_release.get("ID") or None
    distribution_version = os_release.get("VERSION_ID") or None
    pretty_name = os_release.get("PRETTY_NAME") or os_release.get("NAME") or ""

    if sys_platform == "win32" or platform_lower.startswith(("win32", "windows", "cygwin", "msys")):
        is_cygwin = platform_lower.startswith("cygwin")
        is_msys = platform_lower.startswith("msys")
    else:
        is_cygwin = False
        is_msys = False

    name = ""
    family = OSFamily.UNKNOWN

    if platform_lower.startswith(("cygwin", "msys")):
        # Cygwin/MSYS Python presents a POSIX personality on Windows.
        family = OSFamily.UNIX
        name = "Cygwin" if is_cygwin else "MSYS2"
        is_posix = True
    elif sys_platform == "win32" or platform_lower.startswith("windows"):
        family = OSFamily.WINDOWS
        name = "Windows"
        release, version = _windows_version()
        if not release:
            release = env.get("OS", "")
        if not version:
            version = release
        is_posix = False
    elif sys_platform == "darwin" or platform_lower.startswith("darwin"):
        family = OSFamily.MACOS
        name = "macOS"
        is_posix = True
    elif platform_lower.startswith("linux"):
        is_posix = True
        if proc_version_text is None:
            proc_version_text = _read_text(_PROC_VERSION_PATH) or ""
        if kernel_release_text is None:
            kernel_release_text = _read_text(_KERNEL_RELEASE_PATH) or ""
        wsl_detected = (
            any(env.get(marker) for marker in _WSL_ENV_MARKERS)
            or _has_wsl_text(proc_version_text, kernel_release_text)
        )
        if wsl_detected:
            family = OSFamily.WSL
            wsl_version = detect_wsl_version(proc_version_text, kernel_release_text)
            if wsl_version is None:
                wsl_version = 1
            name = pretty_name or "Linux"
        else:
            family = OSFamily.LINUX
            name = pretty_name or "Linux"
    elif platform_lower.startswith("freebsd"):
        family = OSFamily.FREEBSD
        name = "FreeBSD"
        is_posix = True
    elif platform_lower.startswith("openbsd"):
        family = OSFamily.OPENBSD
        name = "OpenBSD"
        is_posix = True
    elif platform_lower.startswith("netbsd"):
        family = OSFamily.NETBSD
        name = "NetBSD"
        is_posix = True
    elif platform_lower.startswith(("sunos", "aix", "hp-ux", "gnu", "hurd", "dragonfly")):
        family = OSFamily.UNIX
        name = sys_platform
        is_posix = True
    else:
        family = OSFamily.UNKNOWN
        name = parse_os_release(os_release_text).get("PRETTY_NAME") or sys_platform
        is_posix = os.name == "posix" and not platform_lower.startswith(("java", "wasm"))

    env_machine = _machine_from_env(env)
    detected_machine = machine or uname_machine or env_machine or "unknown"

    if container is None:
        container = is_container(env)

    is_windows = family is OSFamily.WINDOWS
    is_macos = family is OSFamily.MACOS
    is_linux = family is OSFamily.LINUX
    is_wsl_flag = family is OSFamily.WSL
    is_bsd = family in (OSFamily.FREEBSD, OSFamily.OPENBSD, OSFamily.NETBSD)

    return OSInfo(
        family=family,
        name=name,
        release=release,
        version=version,
        machine=detected_machine,
        is_posix=is_posix,
        is_windows=is_windows,
        is_macos=is_macos,
        is_linux=is_linux,
        is_wsl=is_wsl_flag,
        is_bsd=is_bsd,
        is_cygwin=is_cygwin,
        is_msys=is_msys,
        is_container=bool(container),
        wsl_version=wsl_version,
        wsl_distro_name=wsl_distro,
        distribution=distribution,
        distribution_version=distribution_version,
    )


@lru_cache(maxsize=1)
def current_os() -> OSInfo:
    """Return cached detection for the running host."""

    return detect_os()


def is_windows(info: Optional[OSInfo] = None) -> bool:
    """True on native Windows (not WSL/Cygwin/MSYS)."""

    return (info or current_os()).is_windows


def is_macos(info: Optional[OSInfo] = None) -> bool:
    """True on macOS."""

    return (info or current_os()).is_macos


def is_linux(info: Optional[OSInfo] = None) -> bool:
    """True on Linux excluding WSL."""

    return (info or current_os()).is_linux


def is_wsl_platform(info: Optional[OSInfo] = None) -> bool:
    """True when running under WSL."""

    return (info or current_os()).is_wsl


def is_posix(info: Optional[OSInfo] = None) -> bool:
    """True on POSIX-like platforms."""

    return (info or current_os()).is_posix


def normalize_platform_name(value: str) -> OSFamily:
    """Map a free-form platform string to :class:`OSFamily`."""

    lowered = value.strip().lower()
    if lowered in ("win32", "windows", "win", "nt", "windows_nt", "cmd"):
        return OSFamily.WINDOWS
    if lowered in ("darwin", "macos", "mac", "osx", "macosx"):
        return OSFamily.MACOS
    if lowered in ("wsl", "wsl2", "wsl1"):
        return OSFamily.WSL
    if lowered.startswith("linux"):
        return OSFamily.LINUX
    if lowered in ("freebsd",):
        return OSFamily.FREEBSD
    if lowered in ("openbsd",):
        return OSFamily.OPENBSD
    if lowered in ("netbsd",):
        return OSFamily.NETBSD
    if lowered in ("posix", "unix", "sunos", "aix"):
        return OSFamily.UNIX
    return OSFamily.UNKNOWN
