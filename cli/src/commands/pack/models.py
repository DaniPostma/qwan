"""Data models shared by pack, verify, unpack, viewer, and CLI layers."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class BundleHeader:
    """Fixed-size QWPACK container header (serialized as 104 bytes)."""

    format_version: int
    header_size: int
    flags: int
    manifest_offset: int
    manifest_size: int
    manifest_crc32: int
    manifest_sha256: str
    payload_offset: int
    payload_size: int
    entry_count: int
    header_crc32: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "format_version": self.format_version,
            "header_size": self.header_size,
            "flags": self.flags,
            "manifest_offset": self.manifest_offset,
            "manifest_size": self.manifest_size,
            "manifest_crc32": f"{self.manifest_crc32:08x}",
            "manifest_sha256": self.manifest_sha256,
            "payload_offset": self.payload_offset,
            "payload_size": self.payload_size,
            "entry_count": self.entry_count,
            "header_crc32": f"{self.header_crc32:08x}",
        }


@dataclass(frozen=True)
class BundleEntry:
    """One regular-file entry described by the manifest."""

    path: str
    kind: str
    size: int
    compressed_size: int
    compression: str
    crc32: int
    sha256: str
    blob_crc32: int
    offset: int
    mode: int = 0o644
    mime: str = ""
    role: str = ""

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "path": self.path,
            "kind": self.kind,
            "size": self.size,
            "compressed_size": self.compressed_size,
            "compression": self.compression,
            "crc32": f"{self.crc32:08x}",
            "sha256": self.sha256,
            "blob_crc32": f"{self.blob_crc32:08x}",
            "offset": self.offset,
            "mode": self.mode,
        }
        if self.mime:
            data["mime"] = self.mime
        if self.role:
            data["role"] = self.role
        return data

    @classmethod
    def from_manifest_dict(cls, raw: dict[str, Any]) -> "BundleEntry":
        return cls(
            path=str(raw["path"]),
            kind=str(raw["kind"]),
            size=int(raw["size"]),
            compressed_size=int(raw["compressed_size"]),
            compression=str(raw["compression"]),
            crc32=_parse_hex32(raw["crc32"]),
            sha256=str(raw["sha256"]).lower(),
            blob_crc32=_parse_hex32(raw["blob_crc32"]),
            offset=int(raw["offset"]),
            mode=int(raw.get("mode", 0o644)),
            mime=str(raw.get("mime", "")),
            role=str(raw.get("role", "")),
        )


def _parse_hex32(value: Any) -> int:
    if isinstance(value, int):
        return value & 0xFFFFFFFF
    return int(str(value), 16) & 0xFFFFFFFF


@dataclass(frozen=True)
class BundleInfo:
    """Parsed container metadata without holding payload bytes."""

    path: str
    header: BundleHeader
    manifest: dict[str, Any]
    entries: tuple[BundleEntry, ...]
    file_size: int

    @property
    def name(self) -> str:
        bundle = self.manifest.get("bundle", {})
        return str(bundle.get("name", ""))

    @property
    def bundle_id(self) -> str:
        return str(self.manifest.get("bundle", {}).get("id", ""))

    @property
    def compression_summary(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for entry in self.entries:
            counts[entry.compression] = counts.get(entry.compression, 0) + 1
        return counts

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "name": self.name,
            "bundle_id": self.bundle_id,
            "file_size": self.file_size,
            "header": self.header.to_dict(),
            "manifest": self.manifest,
            "entries": [entry.to_dict() for entry in self.entries],
        }


@dataclass
class VerifyIssue:
    severity: str
    code: str
    message: str
    entry: str = ""

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "severity": self.severity,
            "code": self.code,
            "message": self.message,
        }
        if self.entry:
            data["entry"] = self.entry
        return data


@dataclass
class VerifyReport:
    bundle_path: str
    ok: bool
    header: dict[str, Any] = field(default_factory=dict)
    manifest: dict[str, Any] = field(default_factory=dict)
    entries_checked: int = 0
    bytes_checked: int = 0
    signature: dict[str, Any] | None = None
    issues: list[VerifyIssue] = field(default_factory=list)
    # Internal: parsed entries are kept off the public JSON payload.
    entries: tuple[BundleEntry, ...] = field(default_factory=tuple, repr=False)

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "ok": self.ok,
            "bundle": self.bundle_path,
            "entries_checked": self.entries_checked,
            "bytes_checked": self.bytes_checked,
            "header": self.header,
            "manifest": self.manifest,
            "issues": [issue.to_dict() for issue in self.issues],
        }
        if self.signature is not None:
            payload["signature"] = self.signature
        return payload


@dataclass
class PackResult:
    ok: bool
    bundle: str
    bundle_id: str
    name: str
    compression: str
    entry_count: int
    total_size: int
    bundle_size: int
    entries: list[dict[str, Any]] = field(default_factory=list)
    signature_path: str | None = None
    manifest_sha256: str = ""

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "ok": self.ok,
            "bundle": self.bundle,
            "bundle_id": self.bundle_id,
            "name": self.name,
            "compression": self.compression,
            "entry_count": self.entry_count,
            "total_size": self.total_size,
            "bundle_size": self.bundle_size,
            "compression_ratio": (
                round(self.bundle_size / self.total_size, 6)
                if self.total_size
                else 1.0
            ),
            "manifest_sha256": self.manifest_sha256,
            "entries": self.entries,
        }
        if self.signature_path:
            payload["signature_path"] = self.signature_path
        return payload


@dataclass
class UnpackResult:
    ok: bool
    bundle: str
    destination: str
    entry_count: int
    bytes_written: int
    extracted: list[dict[str, Any]] = field(default_factory=list)
    verification: VerifyReport | None = None
    signature_path: str | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "ok": self.ok,
            "bundle": self.bundle,
            "destination": self.destination,
            "entry_count": self.entry_count,
            "bytes_written": self.bytes_written,
            "extracted": self.extracted,
        }
        if self.verification is not None:
            payload["verification"] = self.verification.to_dict()
        if self.signature_path:
            payload["signature_path"] = self.signature_path
        return payload
