"""Semantic-version parsing, comparison, and release-channel rules."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable, Tuple

from .errors import UsageError

CHANNELS: Tuple[str, ...] = ("stable", "beta", "nightly")

_SEMVER_RE = re.compile(
    r"^[vV]?(?P<major>0|[1-9]\d*)"
    r"\.(?P<minor>0|[1-9]\d*)"
    r"\.(?P<patch>0|[1-9]\d*)"
    r"(?:-(?P<pre>[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?"
    r"(?:\+(?P<build>[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?$"
)

_BETA_IDS = frozenset({"a", "alpha", "b", "beta", "c", "rc", "pre", "preview"})


def _parse_identifier(part: str) -> Tuple[int, object]:
    # Numeric identifiers sort before non-numeric ones and are compared as ints.
    if part.isdigit():
        return (0, int(part))
    return (1, part)


@dataclass(frozen=True)
class Version:
    """A semantic version with SemVer 2.0.0 ordering."""

    major: int
    minor: int
    patch: int
    prerelease: Tuple[str, ...] = ()
    build: Tuple[str, ...] = ()
    raw: str = ""

    @classmethod
    def parse(cls, value: "str | Version") -> "Version":
        if isinstance(value, Version):
            return value
        if not isinstance(value, str):
            raise UsageError(f"invalid version: {value!r}")
        text = value.strip()
        match = _SEMVER_RE.match(text)
        if not match:
            raise UsageError(
                f"invalid semantic version {value!r} (expected MAJOR.MINOR.PATCH)"
            )
        pre = tuple(match.group("pre").split(".")) if match.group("pre") else ()
        build = tuple(match.group("build").split(".")) if match.group("build") else ()
        return cls(
            major=int(match.group("major")),
            minor=int(match.group("minor")),
            patch=int(match.group("patch")),
            prerelease=pre,
            build=build,
            raw=text,
        )

    @classmethod
    def try_parse(cls, value: "str | Version") -> "Version | None":
        try:
            return cls.parse(value)
        except UsageError:
            return None

    @property
    def is_prerelease(self) -> bool:
        return bool(self.prerelease)

    @property
    def core(self) -> Tuple[int, int, int]:
        return (self.major, self.minor, self.patch)

    def __str__(self) -> str:
        core = f"{self.major}.{self.minor}.{self.patch}"
        if self.prerelease:
            core += "-" + ".".join(self.prerelease)
        if self.build:
            core += "+" + ".".join(self.build)
        return core

    def _precedence_key(self) -> Tuple[object, ...]:
        if not self.prerelease:
            return (self.core, 1, ())
        return (
            self.core,
            0,
            tuple(_parse_identifier(part) for part in self.prerelease),
        )

    def compare(self, other: "Version") -> int:
        a = self._precedence_key()
        b = other._precedence_key()
        return (a > b) - (a < b)

    def __lt__(self, other: object) -> bool:
        if not isinstance(other, Version):
            return NotImplemented
        return self.compare(other) < 0

    def __le__(self, other: object) -> bool:
        if not isinstance(other, Version):
            return NotImplemented
        return self.compare(other) <= 0

    def __gt__(self, other: object) -> bool:
        if not isinstance(other, Version):
            return NotImplemented
        return self.compare(other) > 0

    def __ge__(self, other: object) -> bool:
        if not isinstance(other, Version):
            return NotImplemented
        return self.compare(other) >= 0

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Version):
            return NotImplemented
        # Build metadata is ignored for precedence and equality per SemVer.
        return self.compare(other) == 0

    def __hash__(self) -> int:
        return hash(self._precedence_key())

    def release_tag(self) -> str:
        """Return the prerelease channel hint, if any (e.g. ``beta``, ``rc``)."""

        if not self.prerelease:
            return ""
        first = self.prerelease[0].lower()
        if first in {"alpha", "a"}:
            return "alpha"
        if first in {"beta", "b"}:
            return "beta"
        if first in {"rc", "pre", "preview", "c"}:
            return "rc"
        if first in {"nightly", "dev", "nightly-build"}:
            return "nightly"
        return first


def normalize_channel(value: str | None) -> str:
    if value is None or not str(value).strip():
        return "stable"
    channel = str(value).strip().lower()
    if channel in {"dev", "canary"}:
        channel = "nightly"
    if channel not in CHANNELS:
        raise UsageError(
            f"unknown update channel {value!r}; expected one of {', '.join(CHANNELS)}"
        )
    return channel


def channel_allows_version(channel: str, version: Version) -> bool:
    """Return whether *version* is visible on *channel*.

    - ``stable``: final releases only.
    - ``beta``: final releases and prereleases (alpha/beta/rc/pre).
    - ``nightly``: every release, including dev/nightly builds.
    """

    channel = normalize_channel(channel)
    if channel == "nightly":
        return True
    if not version.is_prerelease:
        return True
    if channel == "stable":
        return False
    # beta: accept prerelease identifiers that look like beta/rc/alpha.
    first = version.prerelease[0].lower() if version.prerelease else ""
    head = re.split(r"[._-]", first)[0] if first else ""
    return first in _BETA_IDS or head in _BETA_IDS


def channel_rank(channel: str) -> int:
    return CHANNELS.index(normalize_channel(channel))


def is_newer(candidate: Version, current: Version) -> bool:
    return candidate > current


def is_upgrade(current: Version, candidate: Version) -> bool:
    return candidate > current


def select_newest(
    versions: Iterable[Version], *, channel: str = "stable"
) -> Version | None:
    best: Version | None = None
    for version in versions:
        if not channel_allows_version(channel, version):
            continue
        if best is None or version > best:
            best = version
    return best
