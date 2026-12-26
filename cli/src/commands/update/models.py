"""Data models for release manifests, assets, signatures, plans, and state."""

from __future__ import annotations

import platform as _platform
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .errors import ManifestError
from .semver import (
    CHANNELS,
    Version,
    channel_allows_version,
    normalize_channel,
)
from .util import canonical_json_bytes, utc_now

MANIFEST_SCHEMA = 1


def current_platform() -> Tuple[str, str]:
    """Return ``(platform, arch)`` in manifest vocabulary."""

    raw = sys.platform.lower()
    if raw.startswith("linux"):
        platform = "linux"
    elif raw.startswith("darwin"):
        platform = "macos"
    elif raw.startswith("win"):
        platform = "windows"
    else:
        platform = raw.split("-")[0]
    machine = _platform.machine().lower()
    aliases = {
        "x86_64": "x86_64",
        "amd64": "x86_64",
        "x64": "x86_64",
        "aarch64": "arm64",
        "arm64": "arm64",
        "i386": "x86",
        "i686": "x86",
        "x86": "x86",
    }
    arch = aliases.get(machine, machine or "unknown")
    return platform, arch


def _norm_platform(value: str | None) -> str:
    if not value:
        return ""
    lowered = str(value).strip().lower()
    mapping = {
        "darwin": "macos",
        "mac": "macos",
        "osx": "macos",
        "macos": "macos",
        "win32": "windows",
        "win": "windows",
        "windows": "windows",
        "linux": "linux",
        "any": "",
        "all": "",
        "*": "",
    }
    return mapping.get(lowered, lowered)


def _norm_arch(value: str | None) -> str:
    if not value:
        return ""
    lowered = str(value).strip().lower()
    mapping = {
        "x86_64": "x86_64",
        "amd64": "x86_64",
        "x64": "x86_64",
        "aarch64": "arm64",
        "arm64": "arm64",
        "armv8": "arm64",
        "i386": "x86",
        "i686": "x86",
        "x86": "x86",
        "any": "",
        "all": "",
        "*": "",
    }
    return mapping.get(lowered, lowered)


def infer_archive_format(name: str, declared: str | None = None) -> str:
    if declared:
        fmt = declared.strip().lower().lstrip(".")
        aliases = {
            "tgz": "tar.gz",
            "txz": "tar.xz",
            "tbz2": "tar.bz2",
            "zip": "zip",
            "tar": "tar",
            "tar.gz": "tar.gz",
            "tar.xz": "tar.xz",
            "tar.bz2": "tar.bz2",
        }
        if fmt in aliases:
            return aliases[fmt]
    lowered = name.lower()
    for suffix, fmt in (
        (".tar.gz", "tar.gz"),
        (".tgz", "tar.gz"),
        (".tar.xz", "tar.xz"),
        (".txz", "tar.xz"),
        (".tar.bz2", "tar.bz2"),
        (".tbz2", "tar.bz2"),
        (".zip", "zip"),
        (".tar", "tar"),
    ):
        if lowered.endswith(suffix):
            return fmt
    return "file"


def infer_kind(name: str, declared: str | None = None) -> str:
    if declared:
        kind = declared.strip().lower()
        if kind in {"archive", "file", "binary"}:
            return "file" if kind == "binary" else kind
    return "file" if infer_archive_format(name) == "file" else "archive"


def _as_str_tuple(value: Any) -> Tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        return (value,)
    if isinstance(value, (list, tuple)):
        return tuple(str(v) for v in value)
    return (str(value),)


@dataclass(frozen=True)
class AssetSignature:
    algorithm: str
    signature: str
    key_id: str = ""

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "AssetSignature":
        algorithm = str(data.get("algorithm", "ed25519")).strip().lower()
        signature = data.get("signature") or data.get("sig") or data.get("value")
        if not signature:
            raise ManifestError("asset signature is missing the 'signature' field")
        return cls(
            algorithm=algorithm,
            signature=str(signature),
            key_id=str(data.get("key_id", data.get("keyid", ""))),
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {
            "algorithm": self.algorithm,
            "signature": self.signature,
        }
        if self.key_id:
            out["key_id"] = self.key_id
        return out


@dataclass(frozen=True)
class Asset:
    name: str
    url: str
    platform: str = ""
    arch: str = ""
    kind: str = "archive"
    format: str = ""
    size: Optional[int] = None
    sha256: str = ""
    sha512: str = ""
    signature: Optional[AssetSignature] = None
    headers: Mapping[str, str] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Asset":
        name = str(data.get("name") or data.get("filename") or "").strip()
        if not name:
            raise ManifestError("asset is missing 'name'")
        url = str(data.get("url") or data.get("href") or "").strip()
        if not url:
            raise ManifestError(f"asset {name!r} is missing 'url'")
        signature = None
        raw_sig = data.get("signature")
        if isinstance(raw_sig, Mapping):
            signature = AssetSignature.from_dict(raw_sig)
        elif isinstance(raw_sig, str) and raw_sig.strip():
            signature = AssetSignature(
                algorithm=str(data.get("signature_algorithm", "ed25519")),
                signature=raw_sig.strip(),
                key_id=str(data.get("key_id", "")),
            )
        size: Optional[int] = None
        if data.get("size") is not None:
            try:
                size = int(data["size"])
            except (TypeError, ValueError) as exc:
                raise ManifestError(f"asset {name!r} has invalid size") from exc
            if size < 0:
                raise ManifestError(f"asset {name!r} has negative size")
        fmt = infer_archive_format(name, data.get("format"))
        kind = infer_kind(name, data.get("kind"))
        headers = {
            str(k): str(v)
            for k, v in dict(data.get("headers") or {}).items()
        }
        digests = data.get("checksums") or {}
        sha256 = str(data.get("sha256") or (digests.get("sha256") if isinstance(digests, Mapping) else "") or "").lower()
        sha512 = str(data.get("sha512") or (digests.get("sha512") if isinstance(digests, Mapping) else "") or "").lower()
        return cls(
            name=name,
            url=url,
            platform=_norm_platform(data.get("platform") or data.get("os")),
            arch=_norm_arch(data.get("arch") or data.get("architecture")),
            kind=kind,
            format=fmt,
            size=size,
            sha256=sha256,
            sha512=sha512,
            signature=signature,
            headers=headers,
        )

    def matches(self, platform: str, arch: str) -> bool:
        want_platform = _norm_platform(platform)
        want_arch = _norm_arch(arch)
        if self.platform and _norm_platform(self.platform) != want_platform:
            return False
        if self.arch and _norm_arch(self.arch) != want_arch:
            return False
        return True

    def has_checksum(self) -> bool:
        return bool(self.sha256 or self.sha512)

    def expected_digest(self, algorithm: str) -> str:
        algorithm = algorithm.lower()
        if algorithm == "sha256":
            return self.sha256
        if algorithm == "sha512":
            return self.sha512
        return ""

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {
            "name": self.name,
            "url": self.url,
            "platform": self.platform,
            "arch": self.arch,
            "kind": self.kind,
            "format": self.format,
        }
        if self.size is not None:
            out["size"] = self.size
        if self.sha256:
            out["sha256"] = self.sha256
        if self.sha512:
            out["sha512"] = self.sha512
        if self.signature:
            out["signature"] = self.signature.to_dict()
        if self.headers:
            out["headers"] = dict(self.headers)
        return out


@dataclass(frozen=True)
class Release:
    version: Version
    channel: str = "stable"
    published_at: str = ""
    notes: str = ""
    changelog: str = ""
    assets: Tuple[Asset, ...] = ()
    yanked: bool = False
    minimum_version: Optional[Version] = None
    maximum_version: Optional[Version] = None
    metadata: Mapping[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Release":
        if not isinstance(data, Mapping):
            raise ManifestError("release entry must be an object")
        raw_version = data.get("version")
        if raw_version is None:
            raise ManifestError("release entry is missing 'version'")
        try:
            version = Version.parse(str(raw_version))
        except Exception as exc:
            raise ManifestError(f"invalid release version {raw_version!r}") from exc
        try:
            channel = normalize_channel(data.get("channel") or "stable")
        except Exception as exc:
            raise ManifestError(
                f"release {version} has invalid channel {data.get('channel')!r}"
            ) from exc
        raw_assets = data.get("assets") or []
        if not isinstance(raw_assets, (list, tuple)):
            raise ManifestError(f"release {version} 'assets' must be a list")
        assets = tuple(Asset.from_dict(item) for item in raw_assets)
        min_raw = data.get("minimum_version") or data.get("min_version")
        max_raw = data.get("maximum_version") or data.get("max_version")
        minimum = Version.try_parse(str(min_raw)) if min_raw else None
        maximum = Version.try_parse(str(max_raw)) if max_raw else None
        notes = str(data.get("notes") or data.get("body") or "")
        changelog = str(data.get("changelog") or notes)
        return cls(
            version=version,
            channel=channel,
            published_at=str(data.get("published_at") or data.get("date") or ""),
            notes=notes,
            changelog=changelog,
            assets=assets,
            yanked=bool(data.get("yanked", False)),
            minimum_version=minimum,
            maximum_version=maximum,
            metadata=dict(data.get("metadata") or {}),
        )

    def compatible_with(self, current: Version | None) -> bool:
        if current is None:
            return True
        if self.minimum_version is not None and current < self.minimum_version:
            return False
        if self.maximum_version is not None and current > self.maximum_version:
            return False
        return True

    def select_asset(
        self, platform: str | None = None, arch: str | None = None
    ) -> Asset:
        want_platform, want_arch = current_platform()
        platform = platform or want_platform
        arch = arch or want_arch
        exact: List[Asset] = []
        generic: List[Asset] = []
        for asset in self.assets:
            if not asset.matches(platform, arch):
                continue
            if _norm_platform(asset.platform) == _norm_platform(platform) and _norm_arch(asset.arch) == _norm_arch(arch):
                exact.append(asset)
            else:
                generic.append(asset)
        if exact:
            return exact[0]
        if generic:
            # Prefer assets that declare the right platform over fully generic ones.
            generic.sort(
                key=lambda a: (
                    _norm_platform(a.platform) != _norm_platform(platform),
                    _norm_arch(a.arch) != _norm_arch(arch),
                    a.name,
                )
            )
            return generic[0]
        from .errors import AssetNotFoundError

        available = ", ".join(
            f"{a.name} ({a.platform or '*'}/{a.arch or '*'})" for a in self.assets
        ) or "none"
        raise AssetNotFoundError(
            f"release {self.version} has no asset for {platform}/{arch}",
            detail=f"available: {available}",
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {
            "version": str(self.version),
            "channel": self.channel,
            "published_at": self.published_at,
            "notes": self.notes,
            "changelog": self.changelog,
            "assets": [asset.to_dict() for asset in self.assets],
            "yanked": self.yanked,
        }
        if self.minimum_version is not None:
            out["minimum_version"] = str(self.minimum_version)
        if self.maximum_version is not None:
            out["maximum_version"] = str(self.maximum_version)
        if self.metadata:
            out["metadata"] = dict(self.metadata)
        return out


@dataclass(frozen=True)
class ManifestSignature:
    key_id: str
    algorithm: str
    signature: str

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "ManifestSignature":
        if not isinstance(data, Mapping):
            raise ManifestError("manifest signature must be an object")
        key_id = str(data.get("key_id") or data.get("keyid") or "").strip()
        if not key_id:
            raise ManifestError("manifest signature is missing 'key_id'")
        algorithm = str(data.get("algorithm", "ed25519")).strip().lower()
        signature = str(data.get("signature") or data.get("sig") or "").strip()
        if not signature:
            raise ManifestError("manifest signature is missing 'signature'")
        return cls(key_id=key_id, algorithm=algorithm, signature=signature)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "key_id": self.key_id,
            "algorithm": self.algorithm,
            "signature": self.signature,
        }


@dataclass
class UpdateManifest:
    schema: int = MANIFEST_SCHEMA
    generated_at: str = ""
    releases: List[Release] = field(default_factory=list)
    signatures: List[ManifestSignature] = field(default_factory=list)
    required_signatures: int = 1
    raw: Dict[str, Any] = field(default_factory=dict)
    source: str = ""

    @classmethod
    def from_dict(
        cls, data: Mapping[str, Any], *, source: str = ""
    ) -> "UpdateManifest":
        if not isinstance(data, Mapping):
            raise ManifestError("manifest root must be a JSON object")
        schema = data.get("schema", data.get("schema_version", MANIFEST_SCHEMA))
        try:
            schema_int = int(schema)
        except (TypeError, ValueError) as exc:
            raise ManifestError(f"invalid manifest schema {schema!r}") from exc
        if schema_int != MANIFEST_SCHEMA:
            raise ManifestError(
                f"unsupported manifest schema {schema_int} (expected {MANIFEST_SCHEMA})"
            )
        raw_releases = data.get("releases") or []
        if not isinstance(raw_releases, (list, tuple)):
            raise ManifestError("manifest 'releases' must be a list")
        releases = [Release.from_dict(item) for item in raw_releases]
        raw_sigs = data.get("signatures") or []
        if not isinstance(raw_sigs, (list, tuple)):
            raise ManifestError("manifest 'signatures' must be a list")
        signatures = [ManifestSignature.from_dict(item) for item in raw_sigs]
        required = data.get("required_signatures", 1)
        try:
            required_int = int(required)
        except (TypeError, ValueError) as exc:
            raise ManifestError("invalid required_signatures") from exc
        if required_int < 0:
            raise ManifestError("required_signatures cannot be negative")
        return cls(
            schema=schema_int,
            generated_at=str(data.get("generated_at") or ""),
            releases=releases,
            signatures=signatures,
            required_signatures=required_int,
            raw=dict(data),
            source=source,
        )

    def channels(self) -> Tuple[str, ...]:
        used = {r.channel for r in self.releases}
        return tuple(ch for ch in CHANNELS if ch in used) or CHANNELS

    def signing_payload(self) -> bytes:
        """Canonical bytes covered by manifest-level signatures.

        The payload is the canonical JSON of the manifest document with the
        ``signatures`` member removed. Fields are preserved exactly as parsed
        so no normalization can silently alter signed content.
        """

        unsigned = {
            key: value
            for key, value in self.raw.items()
            if key not in ("signatures", "signature")
        }
        return canonical_json_bytes(unsigned)

    def get_release(self, version: str | Version) -> Release | None:
        target = Version.parse(version)
        for release in self.releases:
            if release.version == target:
                return release
        return None

    def releases_for_channel(
        self, channel: str, *, include_yanked: bool = False
    ) -> List[Release]:
        channel = normalize_channel(channel)
        result = [
            release
            for release in self.releases
            if (include_yanked or not release.yanked)
            and channel_allows_version(channel, release.version)
        ]
        # A release explicitly labelled with another channel is only visible
        # on channels at least as permissive.
        from .semver import channel_rank

        filtered = []
        for release in result:
            if release.channel == "nightly" and channel != "nightly":
                continue
            if release.channel == "beta" and channel == "stable":
                continue
            filtered.append(release)
        if not filtered and channel_rank(channel) >= channel_rank("beta"):
            filtered = result
        return filtered

    def latest(
        self,
        channel: str = "stable",
        *,
        current: Version | None = None,
        allow_yanked: bool = False,
    ) -> Release | None:
        candidates = [
            release
            for release in self.releases_for_channel(
                channel, include_yanked=allow_yanked
            )
            if release.compatible_with(current)
            and (allow_yanked or not release.yanked)
        ]
        if not candidates:
            return None
        return max(candidates, key=lambda r: r.version)

    def changelog_between(
        self,
        current: Version,
        target: Version,
        *,
        channel: str = "stable",
    ) -> List[Release]:
        """Release notes for versions in ``(current, target]``, ascending."""

        entries = [
            release
            for release in self.releases_for_channel(channel, include_yanked=True)
            if current < release.version <= target
        ]
        entries.sort(key=lambda r: r.version)
        if not any(r.version == target for r in entries):
            target_release = self.get_release(target)
            if target_release is not None:
                entries.append(target_release)
        # De-duplicate by version while preserving ascending order.
        seen: Dict[str, Release] = {}
        for release in entries:
            seen[str(release.version)] = release
        return sorted(seen.values(), key=lambda r: r.version)

    def to_dict(self) -> Dict[str, Any]:
        out = dict(self.raw)
        out.setdefault("schema", self.schema)
        out["releases"] = [release.to_dict() for release in self.releases]
        if self.signatures:
            out["signatures"] = [sig.to_dict() for sig in self.signatures]
        return out


@dataclass
class ManifestFetch:
    manifest: UpdateManifest
    from_cache: bool
    stale: bool = False
    source: str = ""
    fetched_at: str = field(default_factory=utc_now)


@dataclass
class VerificationReport:
    checksums: Dict[str, str] = field(default_factory=dict)
    signature_verified: bool = False
    signature_key_ids: List[str] = field(default_factory=list)
    manifest_signature_verified: bool = False
    manifest_key_ids: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "checksums": dict(self.checksums),
            "signature_verified": self.signature_verified,
            "signature_key_ids": list(self.signature_key_ids),
            "manifest_signature_verified": self.manifest_signature_verified,
            "manifest_key_ids": list(self.manifest_key_ids),
            "warnings": list(self.warnings),
        }


@dataclass
class UpdatePlan:
    local_version: Version
    target_release: Release
    channel: str
    asset: Asset
    current_installation: str = ""
    changelog: List[Release] = field(default_factory=list)
    dry_run: bool = False
    already_current: bool = False
    downgrade: bool = False
    cached_artifact: bool = False
    from_cached_manifest: bool = False
    stale_manifest: bool = False
    warnings: List[str] = field(default_factory=list)
    verification: VerificationReport = field(default_factory=VerificationReport)

    @property
    def target_version(self) -> Version:
        return self.target_release.version

    @property
    def action(self) -> str:
        if self.already_current:
            return "reinstall"
        if self.downgrade:
            return "downgrade"
        return "update"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "action": self.action,
            "local_version": str(self.local_version),
            "target_version": str(self.target_version),
            "channel": self.channel,
            "asset": self.asset.to_dict(),
            "changelog": [
                {
                    "version": str(entry.version),
                    "published_at": entry.published_at,
                    "notes": entry.changelog or entry.notes,
                }
                for entry in self.changelog
            ],
            "dry_run": self.dry_run,
            "already_current": self.already_current,
            "downgrade": self.downgrade,
            "cached_artifact": self.cached_artifact,
            "from_cached_manifest": self.from_cached_manifest,
            "stale_manifest": self.stale_manifest,
            "warnings": list(self.warnings),
            "verification": self.verification.to_dict(),
        }


@dataclass
class CheckResult:
    local_version: Version
    channel: str
    latest_version: Optional[Version]
    update_available: bool
    target_release: Optional[Release] = None
    asset: Optional[Asset] = None
    changelog: List[Release] = field(default_factory=list)
    from_cache: bool = False
    stale: bool = False
    ahead: bool = False
    warnings: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "status": (
                "update-available"
                if self.update_available
                else "ahead"
                if self.ahead
                else "up-to-date"
            ),
            "local_version": str(self.local_version),
            "latest_version": str(self.latest_version) if self.latest_version else None,
            "channel": self.channel,
            "update_available": self.update_available,
            "ahead": self.ahead,
            "from_cache": self.from_cache,
            "stale": self.stale,
            "asset": self.asset.to_dict() if self.asset else None,
            "changelog": [
                {
                    "version": str(entry.version),
                    "published_at": entry.published_at,
                    "notes": entry.changelog or entry.notes,
                }
                for entry in self.changelog
            ],
            "warnings": list(self.warnings),
        }


@dataclass
class UpdateResult:
    success: bool
    action: str
    previous_version: str
    installed_version: str
    target_path: str = ""
    asset_name: str = ""
    checksums: Dict[str, str] = field(default_factory=dict)
    signature_verified: bool = False
    manifest_signature_verified: bool = False
    message: str = ""
    dry_run: bool = False
    from_cache: bool = False
    warnings: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "success": self.success,
            "action": self.action,
            "previous_version": self.previous_version,
            "installed_version": self.installed_version,
            "target_path": self.target_path,
            "asset_name": self.asset_name,
            "checksums": dict(self.checksums),
            "signature_verified": self.signature_verified,
            "manifest_signature_verified": self.manifest_signature_verified,
            "message": self.message,
            "dry_run": self.dry_run,
            "from_cache": self.from_cache,
            "warnings": list(self.warnings),
        }


@dataclass
class RollbackResult:
    success: bool
    from_version: str
    to_version: str
    target_path: str = ""
    message: str = ""
    dry_run: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "success": self.success,
            "from_version": self.from_version,
            "to_version": self.to_version,
            "target_path": self.target_path,
            "message": self.message,
            "dry_run": self.dry_run,
        }


@dataclass
class InstallState:
    schema: int = 1
    current_version: str = ""
    current_target: str = ""
    previous_version: str = ""
    previous_target: str = ""
    channel: str = "stable"
    asset_name: str = ""
    checksums: Dict[str, str] = field(default_factory=dict)
    updated_at: str = ""
    history: List[Dict[str, Any]] = field(default_factory=list)
    rolled_back_from: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "schema": self.schema,
            "current_version": self.current_version,
            "current_target": self.current_target,
            "previous_version": self.previous_version,
            "previous_target": self.previous_target,
            "channel": self.channel,
            "asset_name": self.asset_name,
            "checksums": dict(self.checksums),
            "updated_at": self.updated_at,
            "history": list(self.history),
            "rolled_back_from": self.rolled_back_from,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "InstallState":
        return cls(
            schema=int(data.get("schema", 1)),
            current_version=str(data.get("current_version") or ""),
            current_target=str(data.get("current_target") or ""),
            previous_version=str(data.get("previous_version") or ""),
            previous_target=str(data.get("previous_target") or ""),
            channel=str(data.get("channel") or "stable"),
            asset_name=str(data.get("asset_name") or ""),
            checksums={
                str(k): str(v)
                for k, v in dict(data.get("checksums") or {}).items()
            },
            updated_at=str(data.get("updated_at") or ""),
            history=list(data.get("history") or []),
            rolled_back_from=str(data.get("rolled_back_from") or ""),
        )
