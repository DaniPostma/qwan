"""Framework-independent models for the QWAN Studio project home view.

These dataclasses are shared by the filesystem discovery layer, the state
store, the Textual view, the Rich/plain renderers and the standalone CLI.
Nothing in this module imports Textual, Rich or any optional dependency, so
it can be imported in minimal environments and serialized to JSON directly.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Iterable, Mapping, Optional


__version__ = "1.0.0"

DEFAULT_PROJECT_CONFIG = "qwan.json"
LEGACY_PROJECT_CONFIG = "qwan.toml"
PROJECT_MARKERS: tuple[str, ...] = (
    "qwan.json",
    "qwan.toml",
    "model.qms",
    ".qwan",
)

MODEL_SUFFIXES: tuple[str, ...] = (
    ".qbin",
    ".qms",
    ".gguf",
    ".safetensors",
    ".pt",
    ".pth",
    ".onnx",
    ".ckpt",
    ".qstate",
    ".weights",
)

TRACE_SUFFIXES: tuple[str, ...] = (".json", ".jsonl", ".ndjson", ".trace")

TEXT_SUFFIXES: tuple[str, ...] = (
    ".txt",
    ".md",
    ".markdown",
    ".jsonl",
    ".ndjson",
    ".csv",
    ".tsv",
    ".qms",
    ".toml",
    ".yaml",
    ".yml",
)


class ProjectStatus(str, Enum):
    """High level state of the discovered project."""

    READY = "ready"
    UNINITIALIZED = "uninitialized"
    MISSING = "missing"
    ERROR = "error"


class JobState(str, Enum):
    """Normalized lifecycle state for a running or historical job."""

    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    STALE = "stale"
    UNKNOWN = "unknown"


ACTIVE_JOB_STATES: frozenset[str] = frozenset({JobState.QUEUED.value, JobState.RUNNING.value})
TERMINAL_JOB_STATES: frozenset[str] = frozenset(
    {
        JobState.COMPLETED.value,
        JobState.FAILED.value,
        JobState.CANCELLED.value,
        JobState.STALE.value,
    }
)


def normalize_job_state(raw: Any) -> str:
    """Map loosely specified status strings onto :class:`JobState` values."""

    value = str(raw or "").strip().lower().replace("-", "_").replace(" ", "_")
    if value in ("running", "active", "in_progress", "started"):
        return JobState.RUNNING.value
    if value in ("queued", "pending", "waiting", "scheduled"):
        return JobState.QUEUED.value
    if value in ("completed", "complete", "done", "ok", "success", "succeeded", "finished"):
        return JobState.COMPLETED.value
    if value in ("failed", "error", "errored", "crashed"):
        return JobState.FAILED.value
    if value in ("cancelled", "canceled", "interrupted", "aborted"):
        return JobState.CANCELLED.value
    if value in ("stale", "dead", "orphaned", "lost"):
        return JobState.STALE.value
    if not value:
        return JobState.UNKNOWN.value
    return value


def human_size(value: Optional[int]) -> str:
    """Format a byte count without pulling in a UI dependency."""

    try:
        number = float(value or 0)
    except (TypeError, ValueError):
        return "-"
    if number < 0:
        return "-"
    units = ("B", "KiB", "MiB", "GiB", "TiB", "PiB")
    index = 0
    while number >= 1024.0 and index < len(units) - 1:
        number /= 1024.0
        index += 1
    if index == 0:
        return f"{int(number)} {units[index]}"
    return f"{number:.1f} {units[index]}"


def human_timestamp(value: Optional[float]) -> str:
    """Return a compact UTC timestamp for display (never localized)."""

    if not value:
        return "-"
    try:
        import datetime as _dt

        moment = _dt.datetime.fromtimestamp(float(value), tz=_dt.timezone.utc)
    except (TypeError, ValueError, OSError, OverflowError):
        return "-"
    return moment.strftime("%Y-%m-%d %H:%M:%S UTC")


def parse_timestamp(value: Any) -> Optional[float]:
    """Parse ISO-8601 strings or numeric epochs into a POSIX timestamp."""

    if value is None or value == "":
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
        except (TypeError, ValueError):
            return None
        # Values greater than 1e12 are likely milliseconds.
        if number > 1e12:
            number /= 1000.0
        return number if number > 0 else None
    text = str(value).strip()
    if not text:
        return None
    try:
        number = float(text)
    except ValueError:
        number = 0.0
    if number:
        if number > 1e12:
            number /= 1000.0
        return number if number > 0 else None
    normalized = text
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    try:
        import datetime as _dt

        moment = _dt.datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=_dt.timezone.utc)
    try:
        return moment.timestamp()
    except (OSError, OverflowError, ValueError):
        return None


@dataclass(frozen=True)
class FileSignature:
    """Compact stat signature used by the polling file watcher."""

    mtime_ns: int = 0
    size: int = 0
    inode: int = 0

    @classmethod
    def from_stat(cls, stat_result: Any) -> "FileSignature":
        return cls(
            mtime_ns=int(getattr(stat_result, "st_mtime_ns", 0) or 0),
            size=int(getattr(stat_result, "st_size", 0) or 0),
            inode=int(getattr(stat_result, "st_ino", 0) or 0),
        )

    def to_dict(self) -> dict[str, int]:
        return {"mtime_ns": self.mtime_ns, "size": self.size, "inode": self.inode}


@dataclass(frozen=True)
class FileNode:
    """One file or directory in the project filetree."""

    name: str
    rel_path: str
    path: str
    kind: str = "file"  # file | dir | symlink | other
    size: int = 0
    modified: float = 0.0
    extension: str = ""
    children: tuple["FileNode", ...] = ()
    error: str = ""
    truncated: bool = False

    @property
    def is_dir(self) -> bool:
        return self.kind == "dir"

    @property
    def is_file(self) -> bool:
        return self.kind == "file"

    def walk(self) -> Iterable["FileNode"]:
        yield self
        for child in self.children:
            yield from child.walk()

    def to_dict(self, include_children: bool = True) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "name": self.name,
            "rel_path": self.rel_path,
            "path": self.path,
            "kind": self.kind,
            "size": self.size,
            "modified": self.modified,
            "extension": self.extension,
        }
        if self.error:
            payload["error"] = self.error
        if self.truncated:
            payload["truncated"] = True
        if include_children and self.children:
            payload["children"] = [child.to_dict(True) for child in self.children]
        return payload

    def line_label(self) -> str:
        suffix = "/" if self.is_dir else ""
        if self.is_dir:
            return f"{self.name}{suffix}"
        return f"{self.name}{suffix}  ({human_size(self.size)})"


@dataclass(frozen=True)
class ConfigFieldSummary:
    """Flattened qwan.json leaf value for compact display/editing."""

    key: str
    value: Any
    kind: str
    section: str
    description: str = ""
    default: Any = None
    has_default: bool = False
    is_modified: bool = False
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "key": self.key,
            "value": self.value,
            "kind": self.kind,
            "section": self.section,
            "description": self.description,
            "is_modified": self.is_modified,
        }
        if self.has_default:
            payload["default"] = self.default
        if self.error:
            payload["error"] = self.error
        return payload


@dataclass(frozen=True)
class ConfigSummary:
    """Viewer/editor summary of qwan.json (or legacy qwan.toml)."""

    path: str
    exists: bool = False
    format: str = "none"  # json | toml | none
    valid: bool = True
    error: str = ""
    errors: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    sections: tuple[str, ...] = ()
    section_counts: Mapping[str, int] = field(default_factory=dict)
    name: str = ""
    slug: str = ""
    description: str = ""
    schema_version: str = ""
    project_version: str = ""
    profile: str = ""
    populated_count: int = 0
    fields: tuple[ConfigFieldSummary, ...] = ()
    data: Mapping[str, Any] = field(default_factory=dict)
    editable: bool = False
    schema_checked: bool = False
    dirty: bool = False

    def get(self, dotted_key: str, default: Any = None) -> Any:
        current: Any = self.data
        for part in dotted_key.split("."):
            if not isinstance(current, Mapping) or part not in current:
                return default
            current = current[part]
        return current

    def field_for(self, key: str) -> Optional[ConfigFieldSummary]:
        for item in self.fields:
            if item.key == key:
                return item
        return None

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "exists": self.exists,
            "format": self.format,
            "valid": self.valid,
            "error": self.error,
            "errors": list(self.errors),
            "warnings": list(self.warnings),
            "sections": list(self.sections),
            "section_counts": dict(self.section_counts),
            "name": self.name,
            "slug": self.slug,
            "description": self.description,
            "schema_version": self.schema_version,
            "project_version": self.project_version,
            "profile": self.profile,
            "populated_count": self.populated_count,
            "editable": self.editable,
            "schema_checked": self.schema_checked,
            "dirty": self.dirty,
            "fields": [item.to_dict() for item in self.fields],
        }


@dataclass(frozen=True)
class DatasetSummary:
    name: str
    path: str
    rel_path: str
    files: int = 0
    bytes: int = 0
    text_files: int = 0
    lines: int = 0
    estimated_tokens: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "path": self.path,
            "rel_path": self.rel_path,
            "files": self.files,
            "bytes": self.bytes,
            "text_files": self.text_files,
            "lines": self.lines,
            "estimated_tokens": self.estimated_tokens,
        }


@dataclass(frozen=True)
class CorpusStats:
    """Deterministic local corpus overview (no network, no fake counts)."""

    roots: tuple[str, ...] = ()
    rel_roots: tuple[str, ...] = ()
    datasets: tuple[DatasetSummary, ...] = ()
    files: int = 0
    total_bytes: int = 0
    text_files: int = 0
    text_bytes: int = 0
    lines: int = 0
    words: int = 0
    estimated_tokens: int = 0
    by_extension: Mapping[str, int] = field(default_factory=dict)
    truncated: bool = False
    errors: tuple[str, ...] = ()

    @property
    def has_corpus(self) -> bool:
        return bool(self.files)

    def to_dict(self) -> dict[str, Any]:
        return {
            "roots": list(self.roots),
            "rel_roots": list(self.rel_roots),
            "datasets": [item.to_dict() for item in self.datasets],
            "files": self.files,
            "total_bytes": self.total_bytes,
            "text_files": self.text_files,
            "text_bytes": self.text_bytes,
            "lines": self.lines,
            "words": self.words,
            "estimated_tokens": self.estimated_tokens,
            "by_extension": dict(self.by_extension),
            "truncated": self.truncated,
            "errors": list(self.errors),
        }


@dataclass(frozen=True)
class ModelEntry:
    name: str
    id: str
    path: str
    rel_path: str
    kind: str
    size: int = 0
    modified: float = 0.0
    format_version: str = ""
    valid: bool = True
    status: str = "ready"
    source: str = "workspace"
    error: str = ""
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "id": self.id,
            "path": self.path,
            "rel_path": self.rel_path,
            "kind": self.kind,
            "size": self.size,
            "modified": self.modified,
            "format_version": self.format_version,
            "valid": self.valid,
            "status": self.status,
            "source": self.source,
            "error": self.error,
            "metadata": dict(self.metadata),
        }


@dataclass(frozen=True)
class AdapterEntry:
    id: str
    name: str
    path: str
    rel_path: str
    format: str = ""
    size: int = 0
    modified: float = 0.0
    base_model: str = ""
    status: str = "ready"
    tags: tuple[str, ...] = ()
    error: str = ""
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "path": self.path,
            "rel_path": self.rel_path,
            "format": self.format,
            "size": self.size,
            "modified": self.modified,
            "base_model": self.base_model,
            "status": self.status,
            "tags": list(self.tags),
            "error": self.error,
            "metadata": dict(self.metadata),
        }


@dataclass(frozen=True)
class TraceEntry:
    id: str
    name: str
    path: str
    rel_path: str
    kind: str = "trace"
    size: int = 0
    modified: float = 0.0
    status: str = "ok"
    steps: int = 0
    summary: str = ""
    model: str = ""
    created_at: Optional[float] = None
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "path": self.path,
            "rel_path": self.rel_path,
            "kind": self.kind,
            "size": self.size,
            "modified": self.modified,
            "status": self.status,
            "steps": self.steps,
            "summary": self.summary,
            "model": self.model,
            "created_at": self.created_at,
            "error": self.error,
        }


@dataclass(frozen=True)
class IndexStatus:
    """Status of local model/artifact and corpus/retrieval indexes."""

    status: str = "missing"  # ready | partial | stale | missing | error
    message: str = ""
    model_index_path: str = ""
    model_index_exists: bool = False
    model_count: int = 0
    model_index_updated: Optional[float] = None
    model_index_stale: bool = False
    stale_models: int = 0
    artifact_registry_path: str = ""
    artifact_registry_exists: bool = False
    artifact_count: int = 0
    corpus_index_path: str = ""
    corpus_index_exists: bool = False
    corpus_docs: int = 0
    corpus_index_updated: Optional[float] = None
    corpus_index_stale: bool = False
    stale_corpus_files: int = 0
    details: Mapping[str, Any] = field(default_factory=dict)

    @property
    def is_stale(self) -> bool:
        return bool(self.model_index_stale or self.corpus_index_stale)

    @property
    def has_any_index(self) -> bool:
        return bool(
            self.model_index_exists
            or self.artifact_registry_exists
            or self.corpus_index_exists
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "message": self.message,
            "model_index_path": self.model_index_path,
            "model_index_exists": self.model_index_exists,
            "model_count": self.model_count,
            "model_index_updated": self.model_index_updated,
            "model_index_stale": self.model_index_stale,
            "stale_models": self.stale_models,
            "artifact_registry_path": self.artifact_registry_path,
            "artifact_registry_exists": self.artifact_registry_exists,
            "artifact_count": self.artifact_count,
            "corpus_index_path": self.corpus_index_path,
            "corpus_index_exists": self.corpus_index_exists,
            "corpus_docs": self.corpus_docs,
            "corpus_index_updated": self.corpus_index_updated,
            "corpus_index_stale": self.corpus_index_stale,
            "stale_corpus_files": self.stale_corpus_files,
            "details": dict(self.details),
        }


@dataclass(frozen=True)
class JobStatus:
    """Running or historical job record exposed through status hooks."""

    id: str
    kind: str = "job"
    label: str = ""
    status: str = JobState.UNKNOWN.value
    pid: Optional[int] = None
    command: tuple[str, ...] = ()
    started_at: Optional[float] = None
    updated_at: Optional[float] = None
    progress: Optional[float] = None
    message: str = ""
    exit_code: Optional[int] = None
    log_path: str = ""
    record_path: str = ""
    source: str = "record"
    process_alive: Optional[bool] = None
    metadata: Mapping[str, Any] = field(default_factory=dict)

    @property
    def is_active(self) -> bool:
        return self.status in ACTIVE_JOB_STATES

    @property
    def is_terminal(self) -> bool:
        return self.status in TERMINAL_JOB_STATES

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "label": self.label,
            "status": self.status,
            "pid": self.pid,
            "command": list(self.command),
            "started_at": self.started_at,
            "updated_at": self.updated_at,
            "progress": self.progress,
            "message": self.message,
            "exit_code": self.exit_code,
            "log_path": self.log_path,
            "record_path": self.record_path,
            "source": self.source,
            "process_alive": self.process_alive,
            "metadata": dict(self.metadata),
        }


@dataclass(frozen=True)
class ActivityEntry:
    """One item in the recent activity feed."""

    timestamp: Optional[float]
    kind: str = "activity"
    title: str = ""
    detail: str = ""
    path: str = ""
    status: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "timestamp": self.timestamp,
            "kind": self.kind,
            "title": self.title,
            "detail": self.detail,
            "path": self.path,
            "status": self.status,
        }


@dataclass(frozen=True)
class ProjectRoot:
    """Result of project root discovery."""

    root: str
    start: str
    explicit: bool = False
    status: str = ProjectStatus.UNINITIALIZED.value
    initialized: bool = False
    marker: str = ""
    config_path: str = ""
    config_format: str = "none"
    warnings: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return self.status in (ProjectStatus.READY.value, ProjectStatus.UNINITIALIZED.value)

    def to_dict(self) -> dict[str, Any]:
        return {
            "root": self.root,
            "start": self.start,
            "explicit": self.explicit,
            "status": self.status,
            "initialized": self.initialized,
            "marker": self.marker,
            "config_path": self.config_path,
            "config_format": self.config_format,
            "warnings": list(self.warnings),
            "errors": list(self.errors),
        }


@dataclass(frozen=True)
class ProjectSnapshot:
    """Complete point-in-time snapshot rendered by every surface."""

    root: str
    status: str = ProjectStatus.UNINITIALIZED.value
    initialized: bool = False
    explicit_root: bool = False
    marker: str = ""
    config_path: str = ""
    config_format: str = "none"
    name: str = ""
    snapshot_time: float = 0.0
    filetree: tuple[FileNode, ...] = ()
    file_count: int = 0
    dir_count: int = 0
    filetree_truncated: bool = False
    config: ConfigSummary = field(
        default_factory=lambda: ConfigSummary(path="", exists=False, format="none")
    )
    corpus: CorpusStats = field(default_factory=CorpusStats)
    models: tuple[ModelEntry, ...] = ()
    adapters: tuple[AdapterEntry, ...] = ()
    traces: tuple[TraceEntry, ...] = ()
    index: IndexStatus = field(default_factory=IndexStatus)
    jobs: tuple[JobStatus, ...] = ()
    activity: tuple[ActivityEntry, ...] = ()
    warnings: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()

    @property
    def is_ready(self) -> bool:
        return self.status == ProjectStatus.READY.value

    @property
    def has_config(self) -> bool:
        return bool(self.config and self.config.exists)

    @property
    def active_jobs(self) -> tuple[JobStatus, ...]:
        return tuple(job for job in self.jobs if job.is_active)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": "qwan.studio.project-snapshot/1",
            "root": self.root,
            "status": self.status,
            "initialized": self.initialized,
            "explicit_root": self.explicit_root,
            "marker": self.marker,
            "config_path": self.config_path,
            "config_format": self.config_format,
            "name": self.name,
            "snapshot_time": self.snapshot_time,
            "filetree": [node.to_dict(True) for node in self.filetree],
            "file_count": self.file_count,
            "dir_count": self.dir_count,
            "filetree_truncated": self.filetree_truncated,
            "config": self.config.to_dict(),
            "corpus": self.corpus.to_dict(),
            "models": [item.to_dict() for item in self.models],
            "adapters": [item.to_dict() for item in self.adapters],
            "traces": [item.to_dict() for item in self.traces],
            "index": self.index.to_dict(),
            "jobs": [job.to_dict() for job in self.jobs],
            "activity": [item.to_dict() for item in self.activity],
            "warnings": list(self.warnings),
            "errors": list(self.errors),
        }


def flatten_tree_count(nodes: Iterable[FileNode]) -> tuple[int, int]:
    files = 0
    dirs = 0
    for node in nodes:
        for item in node.walk():
            if item.is_dir:
                dirs += 1
            elif item.kind == "file":
                files += 1
    return files, dirs


__all__ = [
    "__version__",
    "ACTIVE_JOB_STATES",
    "AdapterEntry",
    "ActivityEntry",
    "ConfigFieldSummary",
    "ConfigSummary",
    "CorpusStats",
    "DEFAULT_PROJECT_CONFIG",
    "DatasetSummary",
    "FileNode",
    "FileSignature",
    "IndexStatus",
    "JobState",
    "JobStatus",
    "LEGACY_PROJECT_CONFIG",
    "MODEL_SUFFIXES",
    "ModelEntry",
    "PROJECT_MARKERS",
    "ProjectRoot",
    "ProjectSnapshot",
    "ProjectStatus",
    "TERMINAL_JOB_STATES",
    "TEXT_SUFFIXES",
    "TRACE_SUFFIXES",
    "TraceEntry",
    "flatten_tree_count",
    "human_size",
    "human_timestamp",
    "normalize_job_state",
    "parse_timestamp",
]
