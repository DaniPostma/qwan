"""Shared data types and small helpers for the QWAN model registry commands.

This package is intentionally self-contained: it only depends on the Python
standard library, with Rich and Textual imported opportunistically by the
presentation modules.  All paths written by the registry live under the model
root (default ``$QWAN_HOME/models`` or ``~/.qwan/models``).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Optional

SCHEMA_VERSION = 1
MANIFEST_SCHEMA = "qwan.model.bundle/1"
REGISTRY_FILENAME = "index.json"
TRASH_DIRNAME = ".trash"
TMP_PREFIX = ".tmp-"
METADATA_FILENAMES = ("metadata.json", "model.json", "qwan.json")
MANIFEST_FILENAME = "manifest.json"
QBIN_MAGIC = b"QWBIN2\x00\x00"


class RegistryError(Exception):
    """Base error for model registry operations."""

    code = "QWAN_MODELS_ERROR"

    def __init__(self, message: str, *, code: Optional[str] = None,
                 detail: Optional[dict[str, Any]] = None) -> None:
        super().__init__(message)
        if code:
            self.code = code
        self.message = message
        self.detail = detail or {}

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.detail:
            data["detail"] = self.detail
        return data


class ModelNotFoundError(RegistryError):
    code = "QWAN_MODEL_NOT_FOUND"


class ModelExistsError(RegistryError):
    code = "QWAN_MODEL_EXISTS"


class ModelValidationError(RegistryError):
    code = "QWAN_MODEL_INVALID"


class TrashError(RegistryError):
    code = "QWAN_TRASH_ERROR"


@dataclass
class CommandResult:
    """Uniform result object returned by programmatic command helpers."""

    ok: bool
    command: str
    data: Any = None
    message: str = ""
    exit_code: int = 0
    error: Optional[dict[str, Any]] = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "ok": self.ok,
            "command": self.command,
            "exit_code": self.exit_code,
        }
        if self.message:
            payload["message"] = self.message
        if self.error is not None:
            payload["error"] = self.error
        if self.data is not None:
            payload["data"] = self.data
        return payload


@dataclass
class QbinInfo:
    """Lightweight, read-only view of a .qbin v2 file."""

    path: str = ""
    valid: bool = False
    magic: str = ""
    version: str = ""
    header_size: int = 0
    file_size: int = 0
    flags: int = 0
    feature_bits: int = 0
    section_count: int = 0
    created_unix: Optional[int] = None
    checksum_alg: int = 0
    embedded_metadata: dict[str, Any] = field(default_factory=dict)
    sections: list[dict[str, Any]] = field(default_factory=list)
    groups: list[str] = field(default_factory=list)
    tensor_count: int = 0
    graph_node_count: int = 0
    graph_edge_count: int = 0
    vocab_size: int = 0
    doc_count: int = 0
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "valid": self.valid,
            "magic": self.magic,
            "version": self.version,
            "header_size": self.header_size,
            "file_size": self.file_size,
            "flags": self.flags,
            "feature_bits": self.feature_bits,
            "section_count": self.section_count,
            "created_unix": self.created_unix,
            "checksum_alg": self.checksum_alg,
            "embedded_metadata": dict(self.embedded_metadata),
            "sections": [dict(s) for s in self.sections],
            "groups": list(self.groups),
            "tensor_count": self.tensor_count,
            "graph_node_count": self.graph_node_count,
            "graph_edge_count": self.graph_edge_count,
            "vocab_size": self.vocab_size,
            "doc_count": self.doc_count,
            "errors": list(self.errors),
            "warnings": list(self.warnings),
        }


@dataclass
class ModelRecord:
    """A discovered model with sidecar metadata, qbin facts and tags."""

    id: str
    name: str
    kind: str  # "directory" | "file"
    path: str
    relative_path: str
    qbin_paths: list[str] = field(default_factory=list)
    primary_qbin: Optional[str] = None
    metadata_path: Optional[str] = None
    metadata: dict[str, Any] = field(default_factory=dict)
    embedded_metadata: dict[str, Any] = field(default_factory=dict)
    tags: list[str] = field(default_factory=list)
    size_bytes: int = 0
    qbin_size: int = 0
    modified: float = 0.0
    created: float = 0.0
    format_version: str = ""
    sha256: str = ""
    qbin: Optional[QbinInfo] = None
    valid: bool = False
    validation_errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def to_summary(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "kind": self.kind,
            "path": self.path,
            "relative_path": self.relative_path,
            "qbin": self.primary_qbin,
            "qbin_paths": list(self.qbin_paths),
            "metadata_path": self.metadata_path,
            "tags": list(self.tags),
            "size_bytes": self.size_bytes,
            "qbin_size": self.qbin_size,
            "modified": self.modified,
            "created": self.created,
            "format_version": self.format_version,
            "sha256": self.sha256,
            "valid": self.valid,
            "description": self.metadata.get("description", ""),
            "version": self.metadata.get("version", ""),
            "metadata": dict(self.metadata),
        }

    def to_detail(self) -> dict[str, Any]:
        data = self.to_summary()
        data.update({
            "embedded_metadata": dict(self.embedded_metadata),
            "qbin_info": self.qbin.to_dict() if self.qbin else None,
            "validation_errors": list(self.validation_errors),
            "warnings": list(self.warnings),
        })
        return data


def default_models_root() -> Path:
    """Resolve the default local model registry directory.

    Precedence:
      1. ``QWAN_MODELS_DIR`` (explicit registry root)
      2. ``QWAN_HOME`` / ``models``
      3. ``~/.qwan/models``
    """

    env_dir = os.environ.get("QWAN_MODELS_DIR")
    if env_dir:
        return Path(env_dir).expanduser()
    home = os.environ.get("QWAN_HOME")
    if home:
        return Path(home).expanduser() / "models"
    return Path.home() / ".qwan" / "models"


def utc_now() -> float:
    return time.time()


def iso_time(timestamp: Optional[float]) -> str:
    if timestamp is None:
        return ""
    try:
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(float(timestamp)))
    except (OverflowError, OSError, ValueError):
        return ""


def human_size(num_bytes: int) -> str:
    try:
        value = float(num_bytes)
    except (TypeError, ValueError):
        value = 0.0
    units = ["B", "KiB", "MiB", "GiB", "TiB"]
    index = 0
    while abs(value) >= 1024.0 and index < len(units) - 1:
        value /= 1024.0
        index += 1
    if index == 0:
        return f"{int(value)} {units[index]}"
    return f"{value:.1f} {units[index]}"


def sanitize_id(value: str, *, fallback: str = "model") -> str:
    """Convert a user or manifest supplied name into a safe directory id."""

    raw = (value or "").strip()
    lowered = raw.lower()
    cleaned = re.sub(r"[^a-z0-9._-]+", "-", lowered)
    cleaned = re.sub(r"-{2,}", "-", cleaned).strip("-._")
    if not cleaned:
        cleaned = fallback
    if len(cleaned) > 96:
        cleaned = cleaned[:96].rstrip("-._")
    return cleaned or fallback


def normalize_tag(tag: str) -> str:
    value = (tag or "").strip().lower()
    value = re.sub(r"\s+", "-", value)
    value = re.sub(r"[^a-z0-9._:/-]+", "-", value)
    value = re.sub(r"-{2,}", "-", value).strip("-")
    if not value:
        raise RegistryError(f"invalid tag: {tag!r}", code="QWAN_INVALID_TAG")
    if len(value) > 64:
        raise RegistryError(f"tag too long (max 64 chars): {tag!r}",
                            code="QWAN_INVALID_TAG")
    return value


def normalize_tags(tags: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for tag in tags:
        if not isinstance(tag, str):
            continue
        try:
            clean = normalize_tag(tag)
        except RegistryError:
            continue
        if clean not in seen:
            seen.add(clean)
            result.append(clean)
    return sorted(result)


def as_tags(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        parts = re.split(r"[,\n]", value)
        return normalize_tags(parts)
    if isinstance(value, (list, tuple, set)):
        return normalize_tags([str(v) for v in value])
    return []


def safe_relative(path: Path, root: Path) -> str:
    try:
        return str(path.resolve().relative_to(root.resolve()))
    except (ValueError, OSError):
        return str(path)


def sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def load_json_file(path: Path, *, label: str = "JSON") -> dict[str, Any]:
    try:
        with path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
    except FileNotFoundError as exc:
        raise RegistryError(f"{label} file not found: {path}",
                            code="QWAN_FILE_NOT_FOUND") from exc
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RegistryError(f"cannot read {label} file {path}: {exc}",
                            code="QWAN_FILE_INVALID") from exc
    if not isinstance(data, dict):
        raise RegistryError(f"{label} file must contain a JSON object: {path}",
                            code="QWAN_FILE_INVALID")
    return data


def atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp",
                                    dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, sort_keys=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def deep_merge(base: dict[str, Any], overlay: dict[str, Any]) -> dict[str, Any]:
    """Merge two JSON-like dictionaries without mutating either input."""

    result: dict[str, Any] = {}
    for key, value in base.items():
        if isinstance(value, dict):
            result[key] = deep_merge(value, {})
        elif isinstance(value, list):
            result[key] = list(value)
        else:
            result[key] = value
    for key, value in overlay.items():
        if key in result and isinstance(result[key], dict) and isinstance(value, dict):
            result[key] = deep_merge(result[key], value)
        elif isinstance(value, list):
            result[key] = list(value)
        else:
            result[key] = value
    return result


def is_hidden_name(name: str) -> bool:
    return name.startswith(".")


def validate_model_id(value: str) -> str:
    clean = sanitize_id(value)
    if not clean or clean in {".", ".."}:
        raise RegistryError(f"invalid model id: {value!r}",
                            code="QWAN_INVALID_ID")
    return clean
