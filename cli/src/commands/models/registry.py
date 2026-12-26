"""Local model registry: discovery, metadata sidecars, index and tags."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable, Optional

from .qbin_meta import inspect_qbin
from .types import (
    METADATA_FILENAMES,
    REGISTRY_FILENAME,
    SCHEMA_VERSION,
    TRASH_DIRNAME,
    ModelNotFoundError,
    ModelRecord,
    QbinInfo,
    RegistryError,
    as_tags,
    atomic_write_json,
    deep_merge,
    default_models_root,
    is_hidden_name,
    load_json_file,
    normalize_tag,
    normalize_tags,
    safe_relative,
    sanitize_id,
    sha256_file,
    utc_now,
)


def _empty_index() -> dict[str, Any]:
    return {
        "schema": SCHEMA_VERSION,
        "generator": "qwan-models",
        "updated_at": None,
        "models": {},
    }


def _sidecar_candidates(model_dir: Path, primary_qbin: Optional[Path]) -> list[Path]:
    candidates: list[Path] = []
    for name in METADATA_FILENAMES:
        candidate = model_dir / name
        if candidate.is_file():
            candidates.append(candidate)
    if primary_qbin is not None:
        for suffix in (".json", ".metadata.json"):
            candidate = primary_qbin.with_suffix(suffix)
            if candidate.is_file() and candidate not in candidates:
                candidates.append(candidate)
    return candidates


def _loose_sidecar_candidates(qbin_path: Path) -> list[Path]:
    candidates: list[Path] = []
    for suffix in (".json", ".metadata.json"):
        candidate = qbin_path.with_suffix(suffix)
        if candidate.is_file():
            candidates.append(candidate)
    return candidates


def _read_metadata(paths: Iterable[Path], warnings: list[str]) -> tuple[dict[str, Any], Optional[str]]:
    merged: dict[str, Any] = {}
    primary_path: Optional[str] = None
    for path in paths:
        if primary_path is None:
            primary_path = str(path)
        try:
            data = load_json_file(path, label="metadata sidecar")
        except RegistryError as exc:
            warnings.append(str(exc))
            continue
        merged = deep_merge(merged, data)
    return merged, primary_path


def _path_timestamps(path: Path) -> tuple[float, float]:
    try:
        stat = path.stat()
    except OSError:
        return 0.0, 0.0
    modified = float(stat.st_mtime)
    birth = getattr(stat, "st_birthtime", None)
    created = float(birth) if birth is not None else modified
    return created, modified


def _collect_qbin_files(directory: Path) -> list[Path]:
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


def _choose_primary(qbin_files: list[Path], directory: Path,
                    sidecar: dict[str, Any]) -> Optional[Path]:
    if not qbin_files:
        return None
    declared = sidecar.get("qbin") or sidecar.get("primary_qbin")
    if isinstance(declared, str) and declared:
        candidate = (directory / declared).resolve()
        for path in qbin_files:
            if path.resolve() == candidate:
                return path
    for path in qbin_files:
        if path.name == "model.qbin":
            return path
    return sorted(qbin_files, key=lambda p: str(p.relative_to(directory)))[0]


def _record_from_directory(model_dir: Path, root: Path,
                           compute_hashes: bool) -> Optional[ModelRecord]:
    qbin_files = _collect_qbin_files(model_dir)
    if not qbin_files:
        return None
    # Read sidecars once to know whether metadata picks a primary qbin.
    prelim_metadata, _ = _read_metadata(
        [p for p in (model_dir / name for name in METADATA_FILENAMES) if p.is_file()],
        [],
    )
    primary = _choose_primary(qbin_files, model_dir, prelim_metadata)
    if primary is None:
        return None
    sidecar_paths = _sidecar_candidates(model_dir, primary)
    warnings: list[str] = []
    metadata, metadata_path = _read_metadata(sidecar_paths, warnings)
    # Re-evaluate primary if the primary sidecar declared a different qbin.
    primary = _choose_primary(qbin_files, model_dir, metadata) or primary

    qbin_info = inspect_qbin(primary)
    model_id = model_dir.name
    name = _display_name(metadata, qbin_info, model_id)
    created, modified = _path_timestamps(primary)
    if qbin_info.created_unix:
        created = min(created, float(qbin_info.created_unix)) if created else float(qbin_info.created_unix)
    sidecar_created = metadata.get("created_unix", metadata.get("created"))
    if isinstance(sidecar_created, (int, float)):
        created = float(sidecar_created)

    qbin_size = 0
    for path in qbin_files:
        try:
            qbin_size += path.stat().st_size
        except OSError:
            pass
    digest = ""
    if compute_hashes:
        try:
            digest = sha256_file(primary)
        except OSError as exc:
            warnings.append(f"cannot hash {primary.name}: {exc}")

    tags = as_tags(metadata.get("tags"))
    errors = list(qbin_info.errors)
    all_warnings = list(qbin_info.warnings) + warnings
    return ModelRecord(
        id=model_id,
        name=name,
        kind="directory",
        path=str(model_dir),
        relative_path=safe_relative(model_dir, root),
        qbin_paths=[str(p) for p in qbin_files],
        primary_qbin=str(primary),
        metadata_path=metadata_path,
        metadata=metadata,
        embedded_metadata=dict(qbin_info.embedded_metadata),
        tags=tags,
        size_bytes=qbin_size,
        qbin_size=primary.stat().st_size if primary.exists() else qbin_info.file_size,
        modified=modified,
        created=created,
        format_version=qbin_info.version,
        sha256=digest,
        qbin=qbin_info,
        valid=not errors,
        validation_errors=errors,
        warnings=all_warnings,
    )


def _record_from_loose_file(qbin_path: Path, root: Path,
                            compute_hashes: bool) -> ModelRecord:
    warnings: list[str] = []
    metadata, metadata_path = _read_metadata(
        _loose_sidecar_candidates(qbin_path), warnings)
    qbin_info = inspect_qbin(qbin_path)
    model_id = qbin_path.stem
    name = _display_name(metadata, qbin_info, model_id)
    created, modified = _path_timestamps(qbin_path)
    if qbin_info.created_unix:
        created = min(created, float(qbin_info.created_unix)) if created else float(qbin_info.created_unix)
    sidecar_created = metadata.get("created_unix", metadata.get("created"))
    if isinstance(sidecar_created, (int, float)):
        created = float(sidecar_created)
    digest = ""
    if compute_hashes:
        try:
            digest = sha256_file(qbin_path)
        except OSError as exc:
            warnings.append(f"cannot hash {qbin_path.name}: {exc}")
    try:
        size = qbin_path.stat().st_size
    except OSError:
        size = qbin_info.file_size
    errors = list(qbin_info.errors)
    return ModelRecord(
        id=model_id,
        name=name,
        kind="file",
        path=str(qbin_path),
        relative_path=safe_relative(qbin_path, root),
        qbin_paths=[str(qbin_path)],
        primary_qbin=str(qbin_path),
        metadata_path=metadata_path,
        metadata=metadata,
        embedded_metadata=dict(qbin_info.embedded_metadata),
        tags=as_tags(metadata.get("tags")),
        size_bytes=size,
        qbin_size=size,
        modified=modified,
        created=created,
        format_version=qbin_info.version,
        sha256=digest,
        qbin=qbin_info,
        valid=not errors,
        validation_errors=errors,
        warnings=list(qbin_info.warnings) + warnings,
    )


def _display_name(metadata: dict[str, Any], qbin_info: QbinInfo,
                  fallback: str) -> str:
    for candidate in (
        metadata.get("name"),
        metadata.get("display_name"),
        qbin_info.embedded_metadata.get("model.name"),
    ):
        if isinstance(candidate, str) and candidate.strip():
            return candidate.strip()
    return fallback


class ModelRegistry:
    """Filesystem-backed local model registry.

    Layout under ``root``::

        index.json                 registry index (tags, summaries, hashes)
        .trash/<id>/               soft-deleted models + trash.json record
        <model-id>/                model directory with .qbin + sidecars
        <model-id>.qbin            optional loose qbin file
    """

    def __init__(self, root: Optional[str | Path] = None) -> None:
        self.root = Path(root).expanduser().resolve() if root else default_models_root().resolve()

    # ------------------------------------------------------------------ paths
    @property
    def index_path(self) -> Path:
        return self.root / REGISTRY_FILENAME

    @property
    def trash_dir(self) -> Path:
        return self.root / TRASH_DIRNAME

    def ensure_root(self) -> None:
        if self.root.exists() and not self.root.is_dir():
            raise RegistryError(f"model root is not a directory: {self.root}",
                                code="QWAN_ROOT_INVALID")
        self.root.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------ index
    def load_index(self) -> dict[str, Any]:
        if not self.index_path.exists():
            return _empty_index()
        try:
            data = load_json_file(self.index_path, label="registry index")
        except RegistryError:
            raise
        if not isinstance(data.get("models"), dict):
            raise RegistryError(
                f"registry index has invalid 'models' field: {self.index_path}",
                code="QWAN_INDEX_INVALID")
        data.setdefault("schema", SCHEMA_VERSION)
        data.setdefault("generator", "qwan-models")
        return data

    def _load_index_tolerant(self) -> dict[str, Any]:
        try:
            return self.load_index()
        except RegistryError:
            return _empty_index()

    def _write_index(self, records: list[ModelRecord]) -> dict[str, Any]:
        self.ensure_root()
        old = self._load_index_tolerant()
        models: dict[str, Any] = {}
        for record in records:
            entry = record.to_summary()
            entry["indexed_at"] = utc_now()
            models[record.id] = entry
        index = {
            "schema": SCHEMA_VERSION,
            "generator": "qwan-models",
            "updated_at": utc_now(),
            "count": len(models),
            "models": models,
        }
        atomic_write_json(self.index_path, index)
        return index

    # ------------------------------------------------------------------- scan
    def discover(self) -> list[tuple[str, Path]]:
        """Return ``(kind, path)`` pairs discovered under the model root."""

        if not self.root.exists():
            return []
        if not self.root.is_dir():
            raise RegistryError(f"model root is not a directory: {self.root}",
                                code="QWAN_ROOT_INVALID")
        found: list[tuple[str, Path]] = []
        loose_names: set[str] = set()
        for entry in sorted(self.root.iterdir(), key=lambda p: p.name):
            if entry.name == REGISTRY_FILENAME or is_hidden_name(entry.name):
                continue
            if entry.is_dir():
                if _collect_qbin_files(entry):
                    found.append(("directory", entry))
            elif entry.is_file() and entry.suffix.lower() == ".qbin":
                loose_names.add(entry.stem)
                found.append(("file", entry))
        # A directory and loose file cannot share the same id; directory wins.
        seen_ids: set[str] = set()
        result: list[tuple[str, Path]] = []
        for kind, path in found:
            model_id = path.name if kind == "directory" else path.stem
            if model_id in seen_ids:
                continue
            seen_ids.add(model_id)
            result.append((kind, path))
        return result

    def scan(self, *, compute_hashes: bool = True,
             previous_index: Optional[dict[str, Any]] = None) -> list[ModelRecord]:
        old = previous_index if previous_index is not None else self._load_index_tolerant()
        old_models = old.get("models") if isinstance(old.get("models"), dict) else {}
        records: list[ModelRecord] = []
        for kind, path in self.discover():
            try:
                if kind == "directory":
                    record = _record_from_directory(path, self.root, compute_hashes)
                else:
                    record = _record_from_loose_file(path, self.root, compute_hashes)
            except (OSError, RegistryError) as exc:
                continue
            if record is None:
                continue
            old_entry = old_models.get(record.id)
            if isinstance(old_entry, dict):
                same_qbin = (
                    old_entry.get("qbin") == record.primary_qbin
                    and old_entry.get("qbin_size") == record.qbin_size
                )
                if same_qbin and isinstance(old_entry.get("tags"), list):
                    record.tags = normalize_tags(
                        [str(t) for t in old_entry["tags"]])
            records.append(record)
        records.sort(key=lambda item: item.id)
        return records

    def refresh(self, *, write: bool = True,
                compute_hashes: bool = True) -> list[ModelRecord]:
        self.ensure_root()
        records = self.scan(compute_hashes=compute_hashes)
        if write:
            self._write_index(records)
        return records

    def index_snapshot(self) -> dict[str, Any]:
        records = self.scan(compute_hashes=False)
        return {
            "schema": SCHEMA_VERSION,
            "generator": "qwan-models",
            "updated_at": None,
            "count": len(records),
            "models": {record.id: record.to_summary() for record in records},
        }

    # ------------------------------------------------------------------ lookup
    def find(self, ref: str, *, records: Optional[list[ModelRecord]] = None) -> ModelRecord:
        query = (ref or "").strip()
        if not query:
            raise ModelNotFoundError("model reference is empty")
        if records is None:
            records = self.scan(compute_hashes=False)
        for record in records:
            if record.id == query:
                return record
        lowered = query.lower()
        for record in records:
            if record.id.lower() == lowered:
                return record
        by_name = [record for record in records if record.name.lower() == lowered]
        if len(by_name) == 1:
            return by_name[0]
        if len(by_name) > 1:
            raise RegistryError(
                f"ambiguous model name {query!r}; matching ids: "
                + ", ".join(record.id for record in by_name),
                code="QWAN_MODEL_AMBIGUOUS")
        for record in records:
            if record.relative_path == query:
                return record
        try:
            candidate = Path(query).expanduser()
            if candidate.exists():
                resolved = candidate.resolve()
                for record in records:
                    if Path(record.path).resolve() == resolved:
                        return record
                    if record.primary_qbin and Path(record.primary_qbin).resolve() == resolved:
                        return record
        except OSError:
            pass
        raise ModelNotFoundError(f"model not found: {query}", code="QWAN_MODEL_NOT_FOUND")

    def resolve_target(self, model_id: str) -> Path:
        target = self.root / model_id
        if target.exists():
            raise RegistryError(f"model path already exists: {target}",
                                code="QWAN_PATH_EXISTS")
        return target

    # -------------------------------------------------------------------- tags
    def _set_tags(self, ref: str, tags: list[str]) -> ModelRecord:
        self.ensure_root()
        records = self.scan(compute_hashes=False)
        record = self.find(ref, records=records)
        record.tags = normalize_tags(tags)
        self._write_index(records)
        return record

    def add_tags(self, ref: str, tags: Iterable[str]) -> ModelRecord:
        new_tags = [normalize_tag(tag) for tag in tags if str(tag).strip()]
        if not new_tags:
            raise RegistryError("no tags supplied", code="QWAN_INVALID_TAG")
        record = self.find(ref)
        merged = sorted(set(record.tags) | set(new_tags))
        return self._set_tags(record.id, merged)

    def remove_tags(self, ref: str, tags: Iterable[str]) -> ModelRecord:
        if not tags:
            raise RegistryError("no tags supplied", code="QWAN_INVALID_TAG")
        remove = {normalize_tag(tag) for tag in tags if str(tag).strip()}
        record = self.find(ref)
        remaining = [tag for tag in record.tags if tag not in remove]
        return self._set_tags(record.id, remaining)

    def set_tags(self, ref: str, tags: Iterable[str]) -> ModelRecord:
        return self._set_tags(ref, normalize_tags(tags))

    def all_tags(self, *, records: Optional[list[ModelRecord]] = None) -> list[str]:
        if records is None:
            records = self.scan(compute_hashes=False)
        tags: set[str] = set()
        for record in records:
            tags.update(record.tags)
        return sorted(tags)

    # --------------------------------------------------------------- filtering
    def filter_records(
        self,
        *,
        query: Optional[str] = None,
        tags: Optional[Iterable[str]] = None,
        exclude_tags: Optional[Iterable[str]] = None,
        valid_only: bool = False,
        kind: Optional[str] = None,
        sort: str = "name",
        reverse: bool = False,
        records: Optional[list[ModelRecord]] = None,
    ) -> list[ModelRecord]:
        if records is None:
            records = self.scan(compute_hashes=False)
        items = list(records)
        needle = (query or "").strip().lower()
        if needle:
            def matches(record: ModelRecord) -> bool:
                haystack_values: list[str] = [
                    record.id,
                    record.name,
                    record.kind,
                    record.format_version,
                    str(record.metadata.get("description", "")),
                    str(record.metadata.get("version", "")),
                    str(record.metadata.get("author", "")),
                    str(record.metadata.get("architecture", "")),
                    str(record.metadata.get("quantization", "")),
                    " ".join(record.tags),
                ]
                for key, value in record.embedded_metadata.items():
                    haystack_values.append(f"{key}={value}")
                for key, value in record.metadata.items():
                    if not isinstance(value, (dict, list)):
                        haystack_values.append(f"{key}={value}")
                return needle in " ".join(haystack_values).lower()

            items = [record for record in items if matches(record)]
        include_tags = normalize_tags([str(t) for t in (tags or [])])
        for tag in include_tags:
            items = [record for record in items if tag in record.tags]
        exclude = normalize_tags([str(t) for t in (exclude_tags or [])])
        for tag in exclude:
            items = [record for record in items if tag not in record.tags]
        if valid_only:
            items = [record for record in items if record.valid]
        if kind:
            items = [record for record in items if record.kind == kind]
        key_funcs = {
            "name": lambda r: (r.name.lower(), r.id),
            "id": lambda r: r.id.lower(),
            "size": lambda r: (r.size_bytes, r.id),
            "modified": lambda r: (r.modified, r.id),
            "created": lambda r: (r.created, r.id),
            "tags": lambda r: (len(r.tags), r.id),
            "format": lambda r: (r.format_version, r.id),
            "status": lambda r: (0 if r.valid else 1, r.id),
        }
        key = (sort or "name").lower()
        if key not in key_funcs:
            raise RegistryError(
                f"unknown sort column {sort!r}; choose from: "
                + ", ".join(sorted(key_funcs)),
                code="QWAN_INVALID_SORT")
        items.sort(key=key_funcs[key], reverse=bool(reverse))
        return items

    # ------------------------------------------------------------------ trash
    def list_trash(self) -> list[dict[str, Any]]:
        if not self.trash_dir.is_dir():
            return []
        entries: list[dict[str, Any]] = []
        for item in sorted(self.trash_dir.iterdir(), key=lambda p: p.name):
            if not item.is_dir() or is_hidden_name(item.name):
                continue
            record_path = item / "trash.json"
            if not record_path.is_file():
                continue
            try:
                data = load_json_file(record_path, label="trash record")
            except RegistryError:
                continue
            data.setdefault("trash_id", item.name)
            data["trash_path"] = str(item)
            entries.append(data)
        entries.sort(key=lambda e: (float(e.get("deleted_at") or 0.0), e["trash_id"]),
                     reverse=True)
        return entries


__all__ = [
    "ModelRegistry",
    "sanitize_id",
]
