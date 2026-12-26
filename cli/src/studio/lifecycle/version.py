"""Version parsing, channel selection, and release artifact naming helpers."""

from __future__ import annotations

import os
import platform as _platform
from pathlib import Path
import re
from typing import Any, Iterable, Mapping, Optional, Sequence

from .models import VersionDecision
from .paths import find_repo_root


CHANNELS: tuple[str, ...] = ("stable", "beta", "alpha", "nightly")
CHANNEL_ALIASES = {
    "stable": "stable",
    "release": "stable",
    "production": "stable",
    "prod": "stable",
    "latest": "stable",
    "beta": "beta",
    "preview": "beta",
    "rc": "beta",
    "alpha": "alpha",
    "canary": "alpha",
    "nightly": "nightly",
    "dev": "nightly",
    "nightly": "nightly",
}
_VERSION_RE = re.compile(
    r"^[vV]?(?P<major>\d+)(?:\.(?P<minor>\d+))?(?:\.(?P<patch>\d+))?"
    r"(?:[-._+]?(?P<pre>[A-Za-z0-9][A-Za-z0-9._-]*))?$"
)


def normalize_channel(value: Optional[str], *, default: str = "stable") -> str:
    text = str(value or "").strip().lower()
    if not text:
        return default
    normalized = CHANNEL_ALIASES.get(text, text)
    if normalized not in CHANNELS:
        raise ValueError(f"unknown release channel {value!r}; use one of {', '.join(CHANNELS)}")
    return normalized


def channel_rank(channel: str) -> int:
    try:
        return CHANNELS.index(normalize_channel(channel))
    except ValueError:
        return 0


class Version:
    """Small SemVer-compatible comparable version value."""

    __slots__ = ("major", "minor", "patch", "prerelease", "build", "raw")

    def __init__(
        self,
        major: int = 0,
        minor: int = 0,
        patch: int = 0,
        prerelease: str = "",
        build: str = "",
        raw: Optional[str] = None,
    ) -> None:
        self.major = int(major)
        self.minor = int(minor)
        self.patch = int(patch)
        self.prerelease = prerelease.strip(".-+_") if prerelease else ""
        self.build = build.strip("+") if build else ""
        self.raw = raw or self._render()

    def _render(self) -> str:
        text = f"{self.major}.{self.minor}.{self.patch}"
        if self.prerelease:
            text += f"-{self.prerelease}"
        if self.build:
            text += f"+{self.build}"
        return text

    @classmethod
    def parse(cls, value: Any) -> "Version":
        text = str(value or "").strip()
        if not text:
            raise ValueError("empty version")
        if text.startswith(("v", "V")):
            text = text[1:]
        # Accept 2.0 and 2.0.0; reject pure junk.
        match = _VERSION_RE.match(text)
        if not match:
            raise ValueError(f"invalid version {value!r}")
        major = int(match.group("major"))
        minor = int(match.group("minor") or 0)
        patch = int(match.group("patch") or 0)
        pre = match.group("pre") or ""
        build = ""
        if "+" in pre:
            pre, _, build = pre.partition("+")
        return cls(major, minor, patch, pre, build, raw=text)

    @classmethod
    def coerce(cls, value: Any) -> "Version":
        if isinstance(value, cls):
            return value
        return cls.parse(value)

    def _compare_key(self) -> tuple[Any, ...]:
        if not self.prerelease:
            pre_key: tuple[Any, ...] = (1,)
        else:
            parts: list[Any] = [0]
            for token in re.split(r"[.-]", self.prerelease.lower()):
                if token.isdigit():
                    parts.append((0, int(token)))
                else:
                    parts.append((1, token))
            pre_key = tuple(parts)
        return (self.major, self.minor, self.patch, pre_key)

    def __eq__(self, other: object) -> bool:
        try:
            return self._compare_key() == Version.coerce(other)._compare_key()
        except (ValueError, TypeError):
            return NotImplemented

    def __lt__(self, other: object) -> bool:
        return self._compare_key() < Version.coerce(other)._compare_key()

    def __le__(self, other: object) -> bool:
        return self == other or self < other

    def __gt__(self, other: object) -> bool:
        return not self <= other

    def __ge__(self, other: object) -> bool:
        return not self < other

    def __hash__(self) -> int:
        return hash(self._compare_key())

    def __str__(self) -> str:
        return self.raw

    def __repr__(self) -> str:
        return f"Version({self.raw!r})"

    @property
    def is_prerelease(self) -> bool:
        return bool(self.prerelease)

    def to_dict(self) -> dict[str, Any]:
        return {
            "raw": self.raw,
            "major": self.major,
            "minor": self.minor,
            "patch": self.patch,
            "prerelease": self.prerelease,
            "build": self.build,
        }


def is_newer(candidate: Version | str, current: Version | str) -> bool:
    return Version.coerce(candidate) > Version.coerce(current)


def channel_allows_version(channel: str, version: Version | str) -> bool:
    """Stable rejects prereleases; beta/alpha/nightly accept matching tiers.

    Rules:
      stable  -> no prerelease (or prerelease tag ``stable``)
      beta    -> stable or beta/rc/preview
      alpha   -> stable, beta, or alpha/rc/preview/canary
      nightly -> anything
    """

    try:
        chan = normalize_channel(channel)
        ver = Version.coerce(version)
    except ValueError:
        return False
    if not ver.is_prerelease:
        return True
    pre = ver.prerelease.lower()
    if chan == "nightly":
        return True
    if pre.startswith(("nightly", "dev", "canary")) and chan != "nightly":
        return chan in {"alpha", "beta"} and pre.startswith("canary")
    if chan == "stable":
        return pre.startswith("stable")
    if chan == "alpha":
        return True
    if chan == "beta":
        return pre.startswith(("beta", "rc", "preview", "stable"))
    return False


def select_release(
    versions: Iterable[str | Version],
    channel: str,
    *,
    current: Optional[str | Version] = None,
) -> Optional[Version]:
    """Choose the newest version allowed by *channel* (optionally > current)."""

    candidates: list[Version] = []
    for item in versions:
        try:
            ver = Version.coerce(item)
        except ValueError:
            continue
        if not channel_allows_version(channel, ver):
            continue
        if current is not None:
            try:
                if ver <= Version.coerce(current):
                    continue
            except ValueError:
                pass
        candidates.append(ver)
    if not candidates:
        return None
    return max(candidates)


def check_for_update(
    current: str | Version,
    available: str | Version,
    *,
    channel: str = "stable",
    allow_downgrade: bool = False,
    force: bool = False,
) -> VersionDecision:
    """Compare current vs available under channel and downgrade rules."""

    current_v = Version.coerce(current or "0.0.0")
    available_v = Version.coerce(available or "0.0.0")
    chan = normalize_channel(channel)
    decision = VersionDecision(
        current=str(current_v),
        available=str(available_v),
        channel=chan,
        equal=current_v == available_v,
        downgrade=available_v < current_v,
    )
    if not channel_allows_version(chan, available_v):
        decision.allowed = False
        decision.reason = f"version {available_v} is not allowed on channel {chan}"
        return decision
    if decision.equal:
        decision.update_available = bool(force)
        decision.reason = "reinstall forced" if force else "already up to date"
        return decision
    if decision.downgrade:
        decision.update_available = bool(allow_downgrade)
        decision.allowed = bool(allow_downgrade)
        decision.reason = (
            "downgrade allowed" if allow_downgrade else "available version is older than current"
        )
        return decision
    decision.update_available = True
    decision.reason = "newer version available"
    return decision


def detect_platform() -> tuple[str, str]:
    raw = (os.environ.get("QWAN_OS") or _platform.system() or "linux").strip().lower()
    if raw.startswith("darwin") or raw == "macos":
        os_name = "darwin"
    elif raw.startswith("linux"):
        os_name = "linux"
    elif raw.startswith("win"):
        os_name = "windows"
    else:
        os_name = raw
    machine = (os.environ.get("QWAN_ARCH") or _platform.machine() or "unknown").strip().lower()
    arch_aliases = {
        "x86_64": "x86_64",
        "amd64": "x86_64",
        "x64": "x86_64",
        "aarch64": "aarch64",
        "arm64": "aarch64",
        "i386": "x86",
        "i686": "x86",
    }
    arch = arch_aliases.get(machine, machine)
    return os_name, arch


def artifact_name(version: str, os_name: Optional[str] = None, arch: Optional[str] = None) -> str:
    detected_os, detected_arch = detect_platform()
    ver = str(version).lstrip("vV")
    return f"qwan-{ver}-{os_name or detected_os}-{arch or detected_arch}.tar.gz"


def installer_asset_candidates(version: str, os_name: Optional[str] = None, arch: Optional[str] = None) -> list[str]:
    detected_os, detected_arch = detect_platform()
    os_value = os_name or detected_os
    arch_value = arch or detected_arch
    ver = str(version).lstrip("vV")
    names = [f"qwan-{ver}-{os_value}-{arch_value}.tar.gz"]
    if os_value == "darwin":
        names.append(f"qwan-{ver}-macos-{arch_value}.tar.gz")
    if arch_value == "aarch64":
        names.append(f"qwan-{ver}-{os_value}-arm64.tar.gz")
    if arch_value == "x86_64":
        names.append(f"qwan-{ver}-{os_value}-amd64.tar.gz")
    return list(dict.fromkeys(names))


def detect_local_version(
    env: Optional[Mapping[str, str]] = None,
    *,
    explicit: Optional[str] = None,
    repo_root: Optional[str | os.PathLike[str]] = None,
) -> str:
    """Resolve the local CLI/studio version without executing anything."""

    source = os.environ if env is None else env
    if explicit:
        return str(explicit).strip().lstrip("vV")
    for name in ("QWAN_STUDIO_VERSION", "QWAN_VERSION"):
        raw = str(source.get(name, "")).strip()
        if raw:
            try:
                return str(Version.parse(raw))
            except ValueError:
                pass
    root = find_repo_root(repo_root)
    if root is not None:
        for candidate in (root / "VERSION", root / "cli" / "src" / "qwan_cli" / "version.py"):
            if candidate.name == "VERSION" and candidate.is_file():
                try:
                    raw = candidate.read_text(encoding="utf-8").strip()
                    if raw:
                        return str(Version.parse(raw))
                except (OSError, ValueError):
                    pass
    try:
        from qwan_cli.version import __version__ as package_version  # type: ignore

        if package_version:
            return str(Version.parse(package_version))
    except Exception:
        pass
    try:
        package_root = Path(__file__).resolve().parents[4]
        version_file = package_root / "VERSION"
        if version_file.is_file():
            raw = version_file.read_text(encoding="utf-8").strip()
            if raw:
                return str(Version.parse(raw))
    except Exception:
        pass
    return "0.0.0"


def collect_manifest_versions(releases: Sequence[Any]) -> list[str]:
    versions: list[str] = []
    for item in releases:
        if isinstance(item, Mapping):
            raw = item.get("version") or item.get("tag") or item.get("name")
        else:
            raw = getattr(item, "version", item)
        if raw is None:
            continue
        try:
            versions.append(str(Version.parse(str(raw).lstrip("vV"))))
        except ValueError:
            continue
    return versions
