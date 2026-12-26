"""Manifest schema, canonical serialization, path safety, and validation."""

from __future__ import annotations

import json
import re
import unicodedata
from typing import Any

from .errors import ManifestError, PathSafetyError
from .models import BundleEntry

MANIFEST_SCHEMA = "qwan.bundle.manifest"
MANIFEST_SCHEMA_VERSION = 1
FORMAT_NAME = "qwpack"
FORMAT_VERSION = 1

ENTRY_KINDS = frozenset({"qbin", "asset", "manifest", "config", "license", "other"})
COMPRESSION_NAMES = frozenset({"store", "deflate", "lzma"})

MAX_PATH_BYTES = 4096
MAX_PATH_DEPTH = 64

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_HEX32_RE = re.compile(r"^[0-9a-f]{8}$")
_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:")
_WINDOWS_RESERVED = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)


def canonical_json_bytes(payload: Any) -> bytes:
    """Deterministic UTF-8 JSON encoding used for manifests and signatures."""
    return (
        json.dumps(
            payload,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        )
        + "\n"
    ).encode("utf-8")


def validate_member_path(path: str) -> str:
    """Validate a bundle member path and return its normalized POSIX form.

    Rejects absolute paths, drive prefixes, backslashes, NUL/control characters,
    empty/``.``/``..`` segments, duplicate separators, and overly long/deep
    paths. This function is used both when packing and when reading bundles so
    hostile manifests never reach the filesystem layer.
    """
    if not isinstance(path, str) or not path:
        raise PathSafetyError("Bundle entry path is empty or not a string")
    if "\x00" in path:
        raise PathSafetyError("Bundle entry path contains a NUL byte")
    if "\\" in path:
        raise PathSafetyError(
            "Bundle entry path contains a backslash", details={"path": path}
        )
    if path.startswith("/") or _WINDOWS_DRIVE_RE.match(path):
        raise PathSafetyError(
            "Bundle entry path is absolute", details={"path": path}
        )
    if any(unicodedata.category(ch).startswith("C") for ch in path):
        raise PathSafetyError(
            "Bundle entry path contains control characters", details={"path": path}
        )
    if path.endswith("/"):
        raise PathSafetyError(
            "Bundle entry path must name a regular file", details={"path": path}
        )
    if len(path.encode("utf-8")) > MAX_PATH_BYTES:
        raise PathSafetyError("Bundle entry path is too long", details={"path": path})
    segments = path.split("/")
    if len(segments) > MAX_PATH_DEPTH:
        raise PathSafetyError("Bundle entry path is too deep", details={"path": path})
    for segment in segments:
        if segment in ("", ".", ".."):
            raise PathSafetyError(
                "Bundle entry path contains an unsafe segment",
                details={"path": path, "segment": segment},
            )
        # Refuse Windows device names even on POSIX so bundles remain portable
        # and cannot trigger reserved-name handling on a Windows extractor.
        stem = segment.split(".", 1)[0].upper()
        if stem in _WINDOWS_RESERVED:
            raise PathSafetyError(
                "Bundle entry path uses a reserved device name",
                details={"path": path, "segment": segment},
            )
        if segment != segment.rstrip(" ."):
            raise PathSafetyError(
                "Bundle entry path segment ends with a dot or space",
                details={"path": path, "segment": segment},
            )
    return path


def classify_entry(path: str) -> str:
    """Classify a bundle entry by filename/extension."""
    lower = path.lower()
    base = lower.rsplit("/", 1)[-1]
    if lower.endswith(".qbin"):
        return "qbin"
    if base in ("manifest.json", "bundle.json", "qwpack.json"):
        return "manifest"
    if lower.endswith((".qms", ".json", ".toml", ".yaml", ".yml", ".ini", ".cfg")):
        return "config"
    if base.startswith(("license", "licence", "copying", "notice")):
        return "license"
    if lower.endswith((".md", ".txt", ".rst")):
        return "other"
    return "asset"


def build_manifest(
    *,
    name: str,
    entries: list[dict[str, Any]],
    compression: str,
    created_at: str,
    generator: dict[str, str],
    metadata: dict[str, Any] | None = None,
    description: str = "",
    deterministic: bool = False,
) -> dict[str, Any]:
    """Assemble a manifest dictionary from already-computed entry records."""
    ordered = sorted(entries, key=lambda item: item["path"])
    asset_paths = [item["path"] for item in ordered if item["kind"] == "asset"]
    qbins = [
        {
            "path": item["path"],
            "size": item["size"],
            "sha256": item["sha256"],
            "crc32": item["crc32"],
        }
        for item in ordered
        if item["kind"] == "qbin"
    ]
    id_basis = {
        "format": FORMAT_NAME,
        "format_version": FORMAT_VERSION,
        "name": name,
        "entries": [
            {
                "path": item["path"],
                "kind": item["kind"],
                "size": item["size"],
                "sha256": item["sha256"],
                "crc32": item["crc32"],
            }
            for item in ordered
        ],
    }
    import hashlib

    bundle_id = hashlib.sha256(canonical_json_bytes(id_basis)).hexdigest()

    bundle: dict[str, Any] = {
        "format": FORMAT_NAME,
        "format_version": FORMAT_VERSION,
        "name": name,
        "id": bundle_id,
        "compression": compression,
        "entry_count": len(ordered),
        "total_size": sum(int(item["size"]) for item in ordered),
        "payload_size": sum(int(item["compressed_size"]) for item in ordered),
    }
    if description:
        bundle["description"] = description

    manifest: dict[str, Any] = {
        "schema": MANIFEST_SCHEMA,
        "schema_version": MANIFEST_SCHEMA_VERSION,
        "bundle": bundle,
        "created_at": created_at,
        "generator": dict(generator),
        "entries": [
            {
                "path": item["path"],
                "kind": item["kind"],
                "size": int(item["size"]),
                "compressed_size": int(item["compressed_size"]),
                "compression": item["compression"],
                "crc32": item["crc32"],
                "sha256": item["sha256"],
                "blob_crc32": item["blob_crc32"],
                "offset": int(item["offset"]),
                "mode": int(item.get("mode", 0o644)) & 0o777,
                **({"mime": item["mime"]} if item.get("mime") else {}),
                **({"role": item["role"]} if item.get("role") else {}),
            }
            for item in ordered
        ],
        "assets": asset_paths,
        "model": {
            "primary": qbins[0]["path"] if qbins else None,
            "qbins": qbins,
        },
        "metadata": dict(metadata or {}),
    }
    if deterministic:
        manifest["deterministic"] = True
    return manifest


def validate_manifest(
    manifest: Any,
) -> tuple[tuple[BundleEntry, ...], list[dict[str, Any]]]:
    """Validate a parsed manifest.

    Returns ``(entries, raw_dicts)`` in payload-offset order. Raises
    :class:`ManifestError` on the first structural error.
    """
    if not isinstance(manifest, dict):
        raise ManifestError("Manifest root must be a JSON object")
    if manifest.get("schema") != MANIFEST_SCHEMA:
        raise ManifestError(
            "Manifest schema identifier is missing or unsupported",
            details={"schema": manifest.get("schema")},
        )
    if manifest.get("schema_version") != MANIFEST_SCHEMA_VERSION:
        raise ManifestError(
            "Manifest schema version is unsupported",
            details={"schema_version": manifest.get("schema_version")},
        )
    bundle = manifest.get("bundle")
    if not isinstance(bundle, dict):
        raise ManifestError("Manifest is missing the 'bundle' object")
    if bundle.get("format") != FORMAT_NAME:
        raise ManifestError(
            "Manifest bundle format does not match container",
            details={"format": bundle.get("format")},
        )
    if bundle.get("format_version") != FORMAT_VERSION:
        raise ManifestError(
            "Manifest bundle format_version is unsupported",
            details={"format_version": bundle.get("format_version")},
        )
    if not isinstance(bundle.get("name"), str):
        raise ManifestError("Manifest bundle.name must be a string")
    if not isinstance(bundle.get("id"), str) or not bundle["id"]:
        raise ManifestError("Manifest bundle.id must be a non-empty string")

    raw_entries = manifest.get("entries")
    if not isinstance(raw_entries, list):
        raise ManifestError("Manifest 'entries' must be a list")
    if not raw_entries:
        raise ManifestError("Manifest must contain at least one entry")

    seen_paths: set[str] = set()
    seen_folded: set[str] = set()
    parsed: list[BundleEntry] = []
    raw_copy: list[dict[str, Any]] = []

    for index, raw in enumerate(raw_entries):
        label = f"entries[{index}]"
        if not isinstance(raw, dict):
            raise ManifestError(f"{label} must be an object")
        try:
            path = validate_member_path(raw.get("path"))
        except PathSafetyError as exc:
            raise ManifestError(
                f"{label} has an unsafe path: {exc.message}",
                details={"index": index, "path": raw.get("path")},
            ) from exc
        if path in seen_paths:
            raise ManifestError(
                "Manifest contains duplicate entry path",
                details={"path": path},
            )
        folded = path.casefold()
        if folded in seen_folded:
            raise ManifestError(
                "Manifest contains paths that collide case-insensitively",
                details={"path": path},
            )
        seen_paths.add(path)
        seen_folded.add(folded)

        kind = raw.get("kind")
        if kind not in ENTRY_KINDS:
            raise ManifestError(
                f"{label} has unsupported kind",
                details={"path": path, "kind": kind},
            )
        compression = raw.get("compression")
        if compression not in COMPRESSION_NAMES:
            raise ManifestError(
                f"{label} has unsupported compression",
                details={"path": path, "compression": compression},
            )
        for field_name in ("size", "compressed_size", "offset"):
            value = raw.get(field_name)
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                raise ManifestError(
                    f"{label}.{field_name} must be a non-negative integer",
                    details={"path": path, "field": field_name, "value": value},
                )
        if raw["size"] < 0 or raw["compressed_size"] < 0:
            raise ManifestError(
                f"{label} has a negative size", details={"path": path}
            )
        if compression == "store" and raw["compressed_size"] != raw["size"]:
            raise ManifestError(
                "Stored entry has compressed_size different from size",
                details={"path": path, "size": raw["size"], "compressed_size": raw["compressed_size"]},
            )
        crc32 = raw.get("crc32")
        blob_crc32 = raw.get("blob_crc32")
        if not isinstance(crc32, str) or not _HEX32_RE.match(crc32):
            raise ManifestError(
                f"{label}.crc32 must be 8 lowercase hex digits",
                details={"path": path},
            )
        if not isinstance(blob_crc32, str) or not _HEX32_RE.match(blob_crc32):
            raise ManifestError(
                f"{label}.blob_crc32 must be 8 lowercase hex digits",
                details={"path": path},
            )
        sha256 = raw.get("sha256")
        if not isinstance(sha256, str) or not _SHA256_RE.match(sha256):
            raise ManifestError(
                f"{label}.sha256 must be 64 lowercase hex digits",
                details={"path": path},
            )
        mode = raw.get("mode", 0o644)
        if not isinstance(mode, int) or isinstance(mode, bool) or not 0 <= mode <= 0o777:
            raise ManifestError(
                f"{label}.mode must be an integer between 0 and 0o777",
                details={"path": path, "mode": mode},
            )
        try:
            entry = BundleEntry.from_manifest_dict(raw)
        except (KeyError, TypeError, ValueError) as exc:
            raise ManifestError(
                f"{label} is malformed: {exc}", details={"path": path}
            ) from exc
        if path != entry.path:
            raise ManifestError(
                "Manifest entry path is not normalized",
                details={"path": entry.path, "normalized": path},
            )
        parsed.append(entry)
        raw_copy.append(raw)

    # Verify bundle totals match entries when present.
    if "entry_count" in bundle and bundle["entry_count"] != len(parsed):
        raise ManifestError(
            "Manifest bundle.entry_count does not match entries length",
            details={"entry_count": bundle.get("entry_count"), "entries": len(parsed)},
        )
    by_offset = sorted(range(len(parsed)), key=lambda i: parsed[i].offset)
    expected_offset = 0
    for i in by_offset:
        entry = parsed[i]
        if entry.offset != expected_offset:
            raise ManifestError(
                "Manifest entry offsets are not contiguous or overlap",
                details={
                    "path": entry.path,
                    "offset": entry.offset,
                    "expected": expected_offset,
                },
            )
        expected_offset += entry.compressed_size
    if "payload_size" in bundle and bundle["payload_size"] != expected_offset:
        raise ManifestError(
            "Manifest bundle.payload_size does not equal compressed entry total",
            details={"payload_size": bundle.get("payload_size"), "computed": expected_offset},
        )
    if "total_size" in bundle and bundle["total_size"] != sum(e.size for e in parsed):
        raise ManifestError(
            "Manifest bundle.total_size does not equal uncompressed entry total",
            details={
                "total_size": bundle.get("total_size"),
                "computed": sum(e.size for e in parsed),
            },
        )

    ordered_entries = tuple(parsed[i] for i in by_offset)
    return ordered_entries, raw_copy


def manifest_json_schema() -> dict[str, Any]:
    """Return a JSON Schema (draft 2020-12) describing manifest documents.

    Static structure is described here; cross-entry rules (contiguous offsets,
    unique paths, checksum formats, path safety) are additionally enforced by
    :func:`validate_manifest`.
    """
    hex32 = {"type": "string", "pattern": "^[0-9a-f]{8}$"}
    hex64 = {"type": "string", "pattern": "^[0-9a-f]{64}$"}
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "https://qwan.local/schemas/bundle-manifest-v1.json",
        "title": "QWAN QWPACK bundle manifest",
        "type": "object",
        "additionalProperties": False,
        "required": [
            "schema",
            "schema_version",
            "bundle",
            "created_at",
            "generator",
            "entries",
            "assets",
            "model",
            "metadata",
        ],
        "properties": {
            "schema": {"const": MANIFEST_SCHEMA},
            "schema_version": {"const": MANIFEST_SCHEMA_VERSION},
            "bundle": {
                "type": "object",
                "required": [
                    "format",
                    "format_version",
                    "name",
                    "id",
                    "compression",
                    "entry_count",
                    "total_size",
                    "payload_size",
                ],
                "properties": {
                    "format": {"const": FORMAT_NAME},
                    "format_version": {"const": FORMAT_VERSION},
                    "name": {"type": "string"},
                    "id": {"type": "string", "minLength": 1},
                    "description": {"type": "string"},
                    "compression": {
                        "enum": [
                            "auto",
                            "store",
                            "deflate",
                            "lzma",
                            "none",
                            "zlib",
                            "xz",
                        ]
                    },
                    "entry_count": {"type": "integer", "minimum": 1},
                    "total_size": {"type": "integer", "minimum": 0},
                    "payload_size": {"type": "integer", "minimum": 0},
                },
            },
            "created_at": {"type": "string"},
            "deterministic": {"type": "boolean"},
            "generator": {
                "type": "object",
                "required": ["name", "version"],
                "properties": {
                    "name": {"type": "string"},
                    "version": {"type": "string"},
                },
            },
            "entries": {
                "type": "array",
                "minItems": 1,
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": [
                        "path",
                        "kind",
                        "size",
                        "compressed_size",
                        "compression",
                        "crc32",
                        "sha256",
                        "blob_crc32",
                        "offset",
                        "mode",
                    ],
                    "properties": {
                        "path": {"type": "string", "minLength": 1},
                        "kind": {"enum": sorted(ENTRY_KINDS)},
                        "size": {"type": "integer", "minimum": 0},
                        "compressed_size": {"type": "integer", "minimum": 0},
                        "compression": {"enum": sorted(COMPRESSION_NAMES)},
                        "crc32": hex32,
                        "sha256": hex64,
                        "blob_crc32": hex32,
                        "offset": {"type": "integer", "minimum": 0},
                        "mode": {"type": "integer", "minimum": 0, "maximum": 0o777},
                        "mime": {"type": "string"},
                        "role": {"type": "string"},
                    },
                },
            },
            "assets": {"type": "array", "items": {"type": "string"}},
            "model": {
                "type": "object",
                "properties": {
                    "primary": {"type": ["string", "null"]},
                    "qbins": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "required": ["path", "size", "sha256", "crc32"],
                            "properties": {
                                "path": {"type": "string"},
                                "size": {"type": "integer", "minimum": 0},
                                "sha256": hex64,
                                "crc32": hex32,
                            },
                        },
                    },
                },
            },
            "metadata": {"type": "object"},
        },
    }


def parse_manifest_bytes(raw: bytes) -> dict[str, Any]:
    try:
        manifest = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ManifestError(
            f"Manifest is not valid UTF-8 JSON: {exc}"
        ) from exc
    return manifest
