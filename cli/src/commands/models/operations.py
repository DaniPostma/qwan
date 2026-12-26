"""Import, export, tag, trash and safe remove operations for models."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tempfile
import time
import uuid
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

from .qbin_meta import inspect_qbin
from .registry import ModelRegistry
from .types import (
    MANIFEST_FILENAME,
    MANIFEST_SCHEMA,
    METADATA_FILENAMES,
    SCHEMA_VERSION,
    TMP_PREFIX,
    ModelExistsError,
    ModelNotFoundError,
    ModelRecord,
    ModelValidationError,
    RegistryError,
    TrashError,
    as_tags,
    atomic_write_json,
    deep_merge,
    is_hidden_name,
    load_json_file,
    normalize_tags,
    sanitize_id,
    sha256_file,
    utc_now,
)


class OperationCancelled(RegistryError):
    code = "QWAN_CANCELLED"


@dataclass
class ImportResult:
    record: ModelRecord
    replaced: Optional[str] = None
    source: str = ""
    trash_id: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        data = {"record": self.record.to_detail(), "source": self.source}
        if self.replaced:
            data["replaced"] = self.replaced
        if self.trash_id:
            data["trash_id"] = self.trash_id
        return data


@dataclass
class ExportResult:
    path: str
    manifest_path: str
    format: str
    files: list[str] = field(default_factory=list)
    manifest: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "manifest_path": self.manifest_path,
            "format": self.format,
            "files": list(self.files),
            "manifest": dict(self.manifest),
        }


@dataclass
class RemoveResult:
    model_id: str
    name: str
    path: str
    soft: bool
    trash_id: Optional[str] = None
    dry_run: bool = False
    cancelled: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "model_id": self.model_id,
            "name": self.name,
            "path": self.path,
            "soft": self.soft,
            "trash_id": self.trash_id,
            "dry_run": self.dry_run,
            "cancelled": self.cancelled,
        }


@dataclass
class RestoreResult:
    trash_id: str
    model_id: str
    restored_path: str
    record: ModelRecord

    def to_dict(self) -> dict[str, Any]:
        return {
            "trash_id": self.trash_id,
            "model_id": self.model_id,
            "restored_path": self.restored_path,
            "record": self.record.to_detail(),
        }


def _qbin_files_in_dir(directory: Path) -> list[Path]:
    found: list[Path] = []
    for path in sorted(directory.rglob("*.qbin")):
        if not path.is_file():
            continue
        try:
            rel_parts = path.relative_to(directory).parts
        except ValueError:
            rel_parts = path.parts
        if any(is_hidden_name(part) for part in rel_parts):
            continue
        found.append(path)
    return found


def _safe_extract_zip(archive: Path, target: Path) -> None:
    target.mkdir(parents=True, exist_ok=True)
    total = 0
    limit = 4 * 1024 * 1024 * 1024
    try:
        with zipfile.ZipFile(archive, "r") as zf:
            for info in zf.infolist():
                name = info.filename
                if not name or name.endswith("/"):
                    continue
                member = Path(name)
                if member.is_absolute() or ".." in member.parts:
                    raise RegistryError(
                        f"unsafe path in bundle archive: {name!r}",
                        code="QWAN_BUNDLE_UNSAFE")
                total += info.file_size
                if total > limit:
                    raise RegistryError("bundle archive exceeds size limit",
                                        code="QWAN_BUNDLE_TOO_LARGE")
                out_path = target / member
                out_path.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info, "r") as src, out_path.open("wb") as dst:
                    shutil.copyfileobj(src, dst, length=1024 * 1024)
    except zipfile.BadZipFile as exc:
        raise RegistryError(f"invalid bundle archive {archive}: {exc}",
                            code="QWAN_BUNDLE_INVALID") from exc


def _read_optional_json(path: Optional[Path]) -> dict[str, Any]:
    if path is None or not path.is_file():
        return {}
    return load_json_file(path, label="manifest")


def _manifest_primary_name(manifest: dict[str, Any]) -> Optional[str]:
    value = manifest.get("primary_qbin")
    if isinstance(value, str) and value:
        return value
    qbins = manifest.get("qbins")
    if isinstance(qbins, list):
        for item in qbins:
            if isinstance(item, dict) and item.get("primary") and isinstance(item.get("file"), str):
                return item["file"]
        for item in qbins:
            if isinstance(item, dict) and isinstance(item.get("file"), str):
                return item["file"]
    qbin = manifest.get("qbin")
    if isinstance(qbin, str) and qbin:
        return qbin
    if isinstance(qbin, dict) and isinstance(qbin.get("file"), str):
        return qbin["file"]
    return None


def _extract_manifest_metadata(manifest: dict[str, Any]) -> dict[str, Any]:
    metadata: dict[str, Any] = {}
    raw_meta = manifest.get("metadata")
    if isinstance(raw_meta, dict):
        metadata = deep_merge(metadata, raw_meta)
    model_meta = manifest.get("model")
    if isinstance(model_meta, dict):
        metadata = deep_merge(metadata, model_meta)
    for key in (
        "name", "version", "description", "author", "license", "homepage",
        "architecture", "quantization", "parameters", "source", "notes",
        "created", "created_unix",
    ):
        if key in manifest and key not in metadata:
            metadata[key] = manifest[key]
    tags = as_tags(manifest.get("tags"))
    if tags:
        metadata["tags"] = tags
    return metadata


def _write_metadata_sidecar(path: Path, metadata: dict[str, Any], tags: list[str],
                            display_name: str) -> None:
    clean = dict(metadata)
    clean["tags"] = normalize_tags(tags)
    if not isinstance(clean.get("name"), str) or not clean["name"].strip():
        clean["name"] = display_name
    atomic_write_json(path, clean)


def _copy_tree_contents(source: Path, destination: Path) -> list[Path]:
    copied: list[Path] = []
    destination.mkdir(parents=True, exist_ok=True)
    for item in sorted(source.rglob("*")):
        if not item.is_file():
            continue
        rel = item.relative_to(source)
        if any(is_hidden_name(part) for part in rel.parts):
            continue
        if rel.name in ("index.json", MANIFEST_FILENAME):
            continue
        out = destination / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(item, out)
        copied.append(out)
    return copied


def _resolve_import_source(source: Path, staging: Path) -> tuple[Path, Optional[Path], dict[str, Any]]:
    """Return ``(payload_root, manifest_path, manifest)`` for an import source."""

    if source.is_dir():
        manifest_path = source / MANIFEST_FILENAME
        if not manifest_path.is_file():
            for name in ("bundle.json", "export.json"):
                candidate = source / name
                if candidate.is_file():
                    manifest_path = candidate
                    break
        manifest = _read_optional_json(manifest_path if manifest_path.is_file() else None)
        if not _qbin_files_in_dir(source):
            raise ModelValidationError(
                f"import directory contains no .qbin files: {source}",
                code="QWAN_IMPORT_NO_QBIN")
        return source, (manifest_path if manifest_path.is_file() else None), manifest

    if not source.exists():
        raise RegistryError(f"import source not found: {source}",
                            code="QWAN_FILE_NOT_FOUND")

    suffix = source.suffix.lower()
    if suffix in (".zip", ".qwanpack", ".bundle") or zipfile.is_zipfile(source):
        extracted = staging / "extracted"
        _safe_extract_zip(source, extracted)
        if not _qbin_files_in_dir(extracted):
            raise ModelValidationError(
                f"bundle archive contains no .qbin files: {source}",
                code="QWAN_IMPORT_NO_QBIN")
        manifest_path = extracted / MANIFEST_FILENAME
        manifest = _read_optional_json(manifest_path if manifest_path.is_file() else None)
        return extracted, (manifest_path if manifest_path.is_file() else None), manifest

    if suffix == ".json":
        manifest = load_json_file(source, label="manifest")
        primary = _manifest_primary_name(manifest)
        if primary:
            qbin = (source.parent / primary).resolve()
            if not qbin.is_file():
                raise RegistryError(
                    f"manifest references missing qbin: {primary}",
                    code="QWAN_FILE_NOT_FOUND")
            return qbin, source, manifest
        # A bare metadata sidecar next to a same-stem qbin is also accepted.
        candidate = source.with_suffix(".qbin")
        if candidate.is_file():
            return candidate, source, manifest
        raise ModelValidationError(
            f"manifest does not reference a .qbin file: {source}",
            code="QWAN_IMPORT_NO_QBIN")

    if suffix == ".qbin":
        return source, None, {}

    raise ModelValidationError(
        f"unsupported import source (expected .qbin, .json, .zip or directory): {source}",
        code="QWAN_IMPORT_UNSUPPORTED")


def _collect_import_sidecar(payload_root: Path, manifest: Optional[dict[str, Any]],
                            manifest_path: Optional[Path],
                            source: Path) -> dict[str, Any]:
    metadata: dict[str, Any] = {}
    if manifest:
        metadata = deep_merge(metadata, _extract_manifest_metadata(manifest))
    if payload_root.is_dir():
        for name in METADATA_FILENAMES:
            candidate = payload_root / name
            if candidate.is_file():
                try:
                    metadata = deep_merge(metadata, load_json_file(
                        candidate, label="metadata sidecar"))
                except RegistryError:
                    raise
        primary_name = _manifest_primary_name(manifest or {})
        qbin_candidates: list[Path] = []
        if primary_name:
            candidate = payload_root / primary_name
            if candidate.is_file():
                qbin_candidates.append(candidate)
        if not qbin_candidates:
            qbin_candidates = _qbin_files_in_dir(payload_root)[:1]
        for qbin in qbin_candidates:
            for suffix in (".json", ".metadata.json"):
                candidate = qbin.with_suffix(suffix)
                if candidate.is_file():
                    metadata = deep_merge(metadata, load_json_file(
                        candidate, label="metadata sidecar"))
    else:
        for suffix in (".json", ".metadata.json"):
            candidate = payload_root.with_suffix(suffix)
            if candidate.is_file() and candidate != manifest_path:
                metadata = deep_merge(metadata, load_json_file(
                    candidate, label="metadata sidecar"))
        if source.suffix.lower() == ".qbin":
            pass
    return metadata


def _default_confirm(prompt: str) -> bool:
    try:
        if not sys.stdin.isatty():
            return False
        answer = input(prompt).strip().lower()
    except (EOFError, KeyboardInterrupt, OSError):
        return False
    return answer in {"y", "yes"}


def import_model(
    source: str | Path,
    *,
    registry: Optional[ModelRegistry] = None,
    name: Optional[str] = None,
    force: bool = False,
    replace: bool = False,
    tags: Optional[Iterable[str]] = None,
    strict: bool = True,
) -> ImportResult:
    """Import a .qbin, manifest/bundle, zip bundle or model directory."""

    reg = registry or ModelRegistry()
    reg.ensure_root()
    src = Path(source).expanduser()
    if not src.exists():
        raise RegistryError(f"import source not found: {src}",
                            code="QWAN_FILE_NOT_FOUND")
    src = src.resolve()
    explicit_tags = normalize_tags([str(t) for t in (tags or [])])

    with tempfile.TemporaryDirectory(prefix=TMP_PREFIX, dir=str(reg.root)) as tmp:
        staging = Path(tmp)
        payload_root, manifest_path, manifest = _resolve_import_source(src, staging)
        metadata = _collect_import_sidecar(payload_root, manifest, manifest_path, src)

        # Identify candidate qbins and main qbin.
        if payload_root.is_dir():
            qbin_files = _qbin_files_in_dir(payload_root)
            primary_name = _manifest_primary_name(manifest)
            primary: Optional[Path] = None
            if primary_name:
                candidate = (payload_root / primary_name).resolve()
                for path in qbin_files:
                    if path.resolve() == candidate:
                        primary = path
                        break
                if primary is None:
                    raise RegistryError(
                        f"manifest references missing qbin: {primary_name}",
                        code="QWAN_FILE_NOT_FOUND")
            if primary is None:
                for path in qbin_files:
                    if path.name == "model.qbin":
                        primary = path
                        break
            if primary is None:
                primary = qbin_files[0]
        else:
            qbin_files = [payload_root]
            primary = payload_root

        qbin_info = inspect_qbin(primary)
        if strict and not qbin_info.valid:
            raise ModelValidationError(
                f"invalid qbin file {primary.name}: "
                + "; ".join(qbin_info.errors[:3]),
                code="QWAN_QBIN_INVALID",
                detail={"errors": qbin_info.errors})

        # Determine id and display name.
        raw_id = name
        if not raw_id and isinstance(manifest.get("id"), str):
            raw_id = manifest["id"]
        if not raw_id:
            raw_id = src.stem if src.suffix.lower() in (".qbin", ".json", ".zip") else src.name
        model_id = sanitize_id(raw_id)

        display_name = ""
        if isinstance(metadata.get("name"), str):
            display_name = metadata["name"].strip()
        if not display_name:
            if isinstance(manifest.get("name"), str) and manifest["name"].strip():
                display_name = manifest["name"].strip()
            else:
                display_name = (name or model_id).strip() or model_id
        if name:
            display_name = name.strip()

        all_tags = list(explicit_tags)
        all_tags.extend(as_tags(metadata.get("tags")))
        all_tags = normalize_tags(all_tags)
        metadata["tags"] = all_tags
        metadata["name"] = display_name

        # Build the new model directory in staging.
        new_model_dir = staging / "new_model"
        new_model_dir.mkdir(parents=True, exist_ok=True)
        copied_names: list[Path] = []
        if payload_root.is_dir():
            copied = _copy_tree_contents(payload_root, new_model_dir)
            copied_names = [p.relative_to(new_model_dir) for p in copied]
            # Ensure qbin files weren't skipped (e.g. hidden names rejected).
            if not _qbin_files_in_dir(new_model_dir):
                for path in qbin_files:
                    rel = path.relative_to(payload_root)
                    out = new_model_dir / rel
                    out.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(path, out)
        else:
            qbin_name = primary.name
            shutil.copy2(primary, new_model_dir / qbin_name)
            copied_names = [Path(qbin_name)]
        _write_metadata_sidecar(new_model_dir / "metadata.json",
                                metadata, all_tags, display_name)

        target = reg.root / model_id
        existing_record: Optional[ModelRecord] = None
        if target.exists():
            if not (force or replace):
                raise ModelExistsError(
                    f"model already exists: {model_id} "
                    "(use --replace/--force to replace, or --name)",
                    code="QWAN_MODEL_EXISTS",
                    detail={"id": model_id})
            records = reg.scan(compute_hashes=False)
            existing_record = reg.find(model_id, records=records)

        replaced_id: Optional[str] = None
        trash_id: Optional[str] = None
        if existing_record is not None:
            trash = _move_record_to_trash(reg, existing_record, reason="replace")
            replaced_id = existing_record.id
            trash_id = trash["trash_id"]

        os.replace(new_model_dir, target)

        records = reg.refresh(write=False, compute_hashes=True)
        record = reg.find(model_id, records=records)
        record.tags = all_tags
        reg._write_index(records)
        return ImportResult(record=record, replaced=replaced_id,
                            source=str(src), trash_id=trash_id)


def _hash_role_files(files: list[Path]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for path in files:
        try:
            size = path.stat().st_size
        except OSError:
            size = 0
        try:
            digest = sha256_file(path)
        except OSError:
            digest = ""
        result.append({"size": size, "sha256": digest})
    return result


def export_model(
    ref: str,
    destination: str | Path,
    *,
    registry: Optional[ModelRegistry] = None,
    fmt: str = "auto",
    force: bool = False,
    include_metadata: bool = True,
) -> ExportResult:
    """Export a model as ``qbin + manifest.json`` (directory, zip or qbin)."""

    reg = registry or ModelRegistry()
    record = reg.find(ref)
    if not record.primary_qbin:
        raise ModelValidationError(f"model has no qbin file: {record.id}",
                                   code="QWAN_EXPORT_NO_QBIN")
    primary_src = Path(record.primary_qbin)
    dest = Path(destination).expanduser()
    dest_parent = dest.parent if dest.parent != Path("") else Path(".")
    dest_parent.mkdir(parents=True, exist_ok=True)

    mode = (fmt or "auto").lower()
    if mode == "auto":
        mode = "zip" if dest.suffix.lower() == ".zip" else "dir"
    if mode not in ("dir", "zip", "qbin"):
        raise RegistryError(f"unknown export format: {fmt}",
                            code="QWAN_EXPORT_FORMAT")

    # Gather source qbins (preserve relative names for directory models).
    source_qbins: list[Path] = []
    for raw in record.qbin_paths or [record.primary_qbin]:
        path = Path(raw)
        if path.is_file():
            source_qbins.append(path)
    if primary_src not in source_qbins and primary_src.is_file():
        source_qbins.insert(0, primary_src)
    if primary_src not in source_qbins:
        raise RegistryError(f"primary qbin missing: {primary_src}",
                            code="QWAN_FILE_NOT_FOUND")

    if mode == "qbin":
        manifest_path = Path(str(dest) + ".manifest.json")
        if dest.exists() and not force:
            raise RegistryError(f"destination already exists: {dest}",
                                code="QWAN_EXPORT_EXISTS")
        # Build manifest explicitly for the renamed/relocated primary qbin.
        hashed = _hash_role_files([primary_src])[0]
        tags = normalize_tags(record.tags)
        metadata = dict(record.metadata)
        metadata["tags"] = tags
        metadata.setdefault("name", record.name)
        manifest = {
            "schema": MANIFEST_SCHEMA,
            "manifest_version": 1,
            "id": record.id,
            "name": record.name,
            "version": str(record.metadata.get("version", "")),
            "description": str(record.metadata.get("description", "")),
            "exported_at": utc_now(),
            "format_version": record.format_version,
            "tags": tags,
            "metadata": metadata,
            "primary_qbin": dest.name,
            "qbins": [{
                "file": dest.name,
                "size": hashed["size"],
                "sha256": hashed["sha256"],
                "format_version": record.format_version,
                "primary": True,
            }],
            "files": [],
        }
        shutil.copy2(primary_src, dest)
        atomic_write_json(manifest_path, manifest)
        return ExportResult(path=str(dest), manifest_path=str(manifest_path),
                            format="qbin", files=[str(dest), str(manifest_path)],
                            manifest=manifest)

    if mode == "dir":
        if dest.exists() and not dest.is_dir():
            raise RegistryError(f"destination exists and is not a directory: {dest}",
                                code="QWAN_EXPORT_EXISTS")
        if dest.is_dir() and any(dest.iterdir()) and not force:
            raise RegistryError(f"destination directory is not empty: {dest}",
                                code="QWAN_EXPORT_EXISTS")
        dest.mkdir(parents=True, exist_ok=True)
        base = Path(record.path)
        if base.is_file():
            base = base.parent
        exported_files: list[Path] = []
        qbin_entries_for_manifest: list[dict[str, Any]] = []
        used_names: dict[str, Path] = {}
        for path in source_qbins:
            try:
                rel = path.resolve().relative_to(base.resolve())
            except ValueError:
                rel = Path(path.name)
            rel_str = str(rel).replace(os.sep, "/")
            if rel_str in used_names and used_names[rel_str] != path:
                rel_str = path.name
            used_names[rel_str] = path
            out = dest / rel_str
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, out)
            exported_files.append(out)
            qbin_entries_for_manifest.append({
                "file": rel_str,
                "size": path.stat().st_size,
                "sha256": sha256_file(path),
                "format_version": inspect_qbin(path).version,
                "primary": path.resolve() == primary_src.resolve(),
            })
        primary_rel = next(
            (entry["file"] for entry in qbin_entries_for_manifest if entry["primary"]),
            qbin_entries_for_manifest[0]["file"],
        )
        tags = normalize_tags(record.tags)
        metadata = dict(record.metadata)
        metadata["tags"] = tags
        metadata.setdefault("name", record.name)
        if include_metadata:
            meta_path = dest / "metadata.json"
            atomic_write_json(meta_path, metadata)
            exported_files.append(meta_path)
        files_info = []
        for path in exported_files:
            rel_str = str(path.relative_to(dest)).replace(os.sep, "/")
            files_info.append({
                "file": rel_str,
                "size": path.stat().st_size,
                "sha256": sha256_file(path),
            })
        manifest = {
            "schema": MANIFEST_SCHEMA,
            "manifest_version": 1,
            "id": record.id,
            "name": record.name,
            "version": str(record.metadata.get("version", "")),
            "description": str(record.metadata.get("description", "")),
            "exported_at": utc_now(),
            "format_version": record.format_version,
            "tags": tags,
            "metadata": metadata,
            "primary_qbin": primary_rel,
            "qbins": qbin_entries_for_manifest,
            "files": files_info,
        }
        manifest_path = dest / MANIFEST_FILENAME
        atomic_write_json(manifest_path, manifest)
        exported_files.append(manifest_path)
        return ExportResult(path=str(dest), manifest_path=str(manifest_path),
                            format="dir",
                            files=[str(p) for p in exported_files],
                            manifest=manifest)

    # zip bundle
    if dest.exists() and not force:
        raise RegistryError(f"destination already exists: {dest}",
                            code="QWAN_EXPORT_EXISTS")
    tmp_fd, tmp_name = tempfile.mkstemp(prefix=dest.name + ".", suffix=".tmp",
                                        dir=str(dest.parent))
    os.close(tmp_fd)
    try:
        with zipfile.ZipFile(tmp_name, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            base = Path(record.path)
            if base.is_file():
                base = base.parent
            qbin_entries_for_manifest = []
            used_arc: set[str] = set()
            for path in source_qbins:
                try:
                    rel = path.resolve().relative_to(base.resolve())
                except ValueError:
                    rel = Path(path.name)
                arc = str(rel).replace(os.sep, "/")
                if arc in used_arc:
                    arc = path.name
                used_arc.add(arc)
                zf.write(path, arc)
                qbin_entries_for_manifest.append({
                    "file": arc,
                    "size": path.stat().st_size,
                    "sha256": sha256_file(path),
                    "format_version": inspect_qbin(path).version,
                    "primary": path.resolve() == primary_src.resolve(),
                })
            primary_rel = next(
                (e["file"] for e in qbin_entries_for_manifest if e["primary"]),
                qbin_entries_for_manifest[0]["file"],
            )
            tags = normalize_tags(record.tags)
            metadata = dict(record.metadata)
            metadata["tags"] = tags
            metadata.setdefault("name", record.name)
            files_info = []
            if include_metadata:
                meta_bytes = (json.dumps(metadata, indent=2) + "\n").encode("utf-8")
                zf.writestr("metadata.json", meta_bytes)
                files_info.append({
                    "file": "metadata.json",
                    "size": len(meta_bytes),
                    "sha256": hashlib.sha256(meta_bytes).hexdigest(),
                })
            manifest = {
                "schema": MANIFEST_SCHEMA,
                "manifest_version": 1,
                "id": record.id,
                "name": record.name,
                "version": str(record.metadata.get("version", "")),
                "description": str(record.metadata.get("description", "")),
                "exported_at": utc_now(),
                "format_version": record.format_version,
                "tags": tags,
                "metadata": metadata,
                "primary_qbin": primary_rel,
                "qbins": qbin_entries_for_manifest,
                "files": files_info,
            }
            zf.writestr(MANIFEST_FILENAME,
                        (json.dumps(manifest, indent=2) + "\n").encode("utf-8"))
        os.replace(tmp_name, dest)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return ExportResult(path=str(dest), manifest_path=str(dest), format="zip",
                        files=[str(dest)], manifest=manifest)


def _move_record_to_trash(reg: ModelRegistry, record: ModelRecord,
                          *, reason: str = "rm") -> dict[str, Any]:
    reg.ensure_root()
    reg.trash_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    trash_id = f"{stamp}-{record.id}-{uuid.uuid4().hex[:6]}"
    item_dir = reg.trash_dir / trash_id
    payload_dir = item_dir / "payload"
    payload_dir.mkdir(parents=True, exist_ok=True)
    source_path = Path(record.path)
    moved: list[str] = []
    target = payload_dir / source_path.name
    shutil.move(str(source_path), str(target))
    moved.append(source_path.name)
    if source_path.is_file():
        siblings = []
        for suffix in (".json", ".metadata.json"):
            candidate = source_path.with_suffix(suffix)
            if candidate.is_file():
                siblings.append(candidate)
        for sibling in siblings:
            if (payload_dir / sibling.name).exists():
                continue
            shutil.move(str(sibling), str(payload_dir / sibling.name))
            moved.append(sibling.name)
    trash_record = {
        "schema": SCHEMA_VERSION,
        "trash_id": trash_id,
        "deleted_at": utc_now(),
        "reason": reason,
        "model_id": record.id,
        "name": record.name,
        "kind": record.kind,
        "original_name": source_path.name,
        "original_path": record.path,
        "relative_path": record.relative_path,
        "primary_qbin": record.primary_qbin,
        "tags": list(record.tags),
        "metadata": dict(record.metadata),
        "payload_names": moved,
    }
    atomic_write_json(item_dir / "trash.json", trash_record)
    return trash_record


def remove_model(
    ref: str,
    *,
    registry: Optional[ModelRegistry] = None,
    assume_yes: bool = False,
    confirm: Optional[Callable[[str], bool]] = None,
    permanent: bool = False,
    dry_run: bool = False,
) -> RemoveResult:
    """Safely remove a model, moving it to trash unless ``permanent=True``."""

    reg = registry or ModelRegistry()
    records = reg.scan(compute_hashes=False)
    record = reg.find(ref, records=records)
    if dry_run:
        return RemoveResult(model_id=record.id, name=record.name,
                            path=record.path, soft=not permanent, dry_run=True)
    if not assume_yes:
        prompt = (
            f"Permanently delete model '{record.id}' at {record.path}? [y/N] "
            if permanent else
            f"Move model '{record.id}' to trash? [y/N] "
        )
        checker = confirm or _default_confirm
        if not checker(prompt):
            raise OperationCancelled(
                "removal cancelled (pass --yes to confirm non-interactively)",
                code="QWAN_CANCELLED")
    trash_id: Optional[str] = None
    if permanent:
        target = Path(record.path)
        if target.is_dir():
            shutil.rmtree(target)
        elif target.exists():
            target.unlink()
        if record.kind == "file":
            qbin_path = Path(record.path)
            for suffix in (".json", ".metadata.json"):
                sidecar = qbin_path.with_suffix(suffix)
                if sidecar.is_file():
                    sidecar.unlink()
    else:
        trash = _move_record_to_trash(reg, record, reason="rm")
        trash_id = trash["trash_id"]
    reg.refresh(write=True, compute_hashes=False)
    return RemoveResult(model_id=record.id, name=record.name, path=record.path,
                        soft=not permanent, trash_id=trash_id)


def list_trash(registry: Optional[ModelRegistry] = None) -> list[dict[str, Any]]:
    reg = registry or ModelRegistry()
    return reg.list_trash()


def restore_model(
    trash_id: Optional[str] = None,
    *,
    registry: Optional[ModelRegistry] = None,
) -> RestoreResult:
    reg = registry or ModelRegistry()
    reg.ensure_root()
    entries = reg.list_trash()
    if not entries:
        raise TrashError("trash is empty", code="QWAN_TRASH_EMPTY")
    chosen: Optional[dict[str, Any]] = None
    if trash_id is None:
        chosen = entries[0]
    else:
        for entry in entries:
            if entry.get("trash_id") == trash_id or entry.get("model_id") == trash_id:
                chosen = entry
                break
        if chosen is None:
            raise TrashError(f"trash entry not found: {trash_id}",
                             code="QWAN_TRASH_NOT_FOUND")
    item_dir = Path(chosen["trash_path"])
    payload_dir = item_dir / "payload"
    payload_names = chosen.get("payload_names")
    if not isinstance(payload_names, list) or not payload_names:
        original_name = chosen.get("original_name")
        payload_names = [original_name] if original_name else []
    if not payload_names:
        raise TrashError(f"trash entry has no payload: {chosen['trash_id']}",
                         code="QWAN_TRASH_INVALID")
    for name in payload_names:
        source = payload_dir / name
        if not source.exists():
            raise TrashError(f"trash payload missing: {source}",
                             code="QWAN_TRASH_INVALID")
        destination = reg.root / name
        if destination.exists():
            raise TrashError(
                f"restore target already exists: {destination}",
                code="QWAN_RESTORE_CONFLICT")
    restored_path = ""
    for name in payload_names:
        source = payload_dir / name
        destination = reg.root / name
        shutil.move(str(source), str(destination))
        if name == chosen.get("original_name"):
            restored_path = str(destination)
    shutil.rmtree(item_dir, ignore_errors=True)
    records = reg.refresh(write=False, compute_hashes=True)
    model_id = str(chosen.get("model_id") or "")
    try:
        record = reg.find(model_id, records=records)
    except ModelNotFoundError:
        raise TrashError("restored files were not rediscovered as a model",
                         code="QWAN_TRASH_INVALID")
    record.tags = normalize_tags([str(t) for t in chosen.get("tags", [])])
    reg._write_index(records)
    return RestoreResult(trash_id=str(chosen["trash_id"]),
                         model_id=record.id,
                         restored_path=restored_path or record.path,
                         record=record)


def purge_trash(
    trash_id: Optional[str] = None,
    *,
    registry: Optional[ModelRegistry] = None,
    assume_yes: bool = False,
    confirm: Optional[Callable[[str], bool]] = None,
) -> list[str]:
    """Permanently delete one trash entry (or all when ``trash_id`` is None)."""

    reg = registry or ModelRegistry()
    entries = reg.list_trash()
    targets = entries
    if trash_id is not None:
        targets = [
            entry for entry in entries
            if entry.get("trash_id") == trash_id or entry.get("model_id") == trash_id
        ]
        if not targets:
            raise TrashError(f"trash entry not found: {trash_id}",
                             code="QWAN_TRASH_NOT_FOUND")
    if not targets:
        return []
    if not assume_yes:
        prompt = "Permanently purge trash entries? [y/N] "
        checker = confirm or _default_confirm
        if not checker(prompt):
            raise OperationCancelled(
                "trash purge cancelled (pass --yes to confirm)",
                code="QWAN_CANCELLED")
    removed: list[str] = []
    for entry in targets:
        path = Path(entry["trash_path"])
        if path.is_dir():
            shutil.rmtree(path)
        removed.append(str(entry.get("trash_id")))
    return removed


__all__ = [
    "OperationCancelled",
    "ImportResult",
    "ExportResult",
    "RemoveResult",
    "RestoreResult",
    "import_model",
    "export_model",
    "remove_model",
    "list_trash",
    "restore_model",
    "purge_trash",
]
