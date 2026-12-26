"""Data model for the QWAN per-component installer.

The installer is intentionally dependency-light: this module uses only the
Python standard library so plans, state manifests and JSON output can be
produced in minimal environments and CI.  UI integration lives in
``progress.py`` and is optional at runtime.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple
import time

SCHEMA_VERSION = 1
MANIFEST_VERSION = 2

EXIT_OK = 0
EXIT_FAILURE = 1
EXIT_USAGE = 2
EXIT_CHECKSUM = 3
EXIT_ROLLBACK = 4


def utc_now() -> str:
    """Return an RFC 3339 UTC timestamp without requiring tzdata."""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def jsonable(value: Any) -> Any:
    """Recursively convert installer values into JSON-serialisable objects."""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Mapping):
        return {str(k): jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [jsonable(v) for v in value]
    to_dict = getattr(value, "to_dict", None)
    if callable(to_dict):
        return jsonable(to_dict())
    return str(value)


class InstallError(Exception):
    """Base error with a stable machine-readable ``code``."""

    exit_code = EXIT_FAILURE
    code = "install.error"

    def __init__(
        self,
        message: str,
        *,
        code: Optional[str] = None,
        component: Optional[str] = None,
        details: Optional[Mapping[str, Any]] = None,
        exit_code: Optional[int] = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code
        if exit_code is not None:
            self.exit_code = exit_code
        self.component = component
        self.details: Dict[str, Any] = dict(details or {})

    def to_dict(self) -> Dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "component": self.component,
            "details": jsonable(self.details),
        }


class ResolutionError(InstallError):
    code = "install.resolution-failed"
    exit_code = EXIT_USAGE


class PlanError(InstallError):
    code = "install.plan-failed"
    exit_code = EXIT_USAGE


class ArtifactError(InstallError):
    code = "install.artifact-failed"


class ChecksumError(InstallError):
    code = "install.checksum-failed"
    exit_code = EXIT_CHECKSUM


class StateError(InstallError):
    code = "install.state-failed"


class VerificationError(InstallError):
    code = "install.verify-failed"


class RollbackError(InstallError):
    code = "install.rollback-failed"
    exit_code = EXIT_ROLLBACK


@dataclass(frozen=True)
class Dependency:
    """A component dependency with an optional version constraint."""

    target: str
    constraint: str = "*"
    optional: bool = False
    platforms: Tuple[str, ...] = ()

    def active_on(self, platform_system: str, platform_key: str = "") -> bool:
        if not self.platforms:
            return True
        candidates = {platform_system, platform_key}
        for entry in self.platforms:
            entry = entry.strip()
            if not entry:
                continue
            if entry in candidates:
                return True
            if entry == "posix" and platform_system in {"linux", "darwin"}:
                return True
            if entry.startswith("not:") and entry[4:] in candidates:
                return False
        return False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "target": self.target,
            "constraint": self.constraint,
            "optional": self.optional,
            "platforms": list(self.platforms),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Dependency":
        return cls(
            target=str(data["target"]),
            constraint=str(data.get("constraint", "*")),
            optional=bool(data.get("optional", False)),
            platforms=tuple(str(p) for p in data.get("platforms", ())),
        )


@dataclass(frozen=True)
class ArtifactSpec:
    """A single file, tree, archive or generated file in a component."""

    name: str
    kind: str  # file | tree | archive | generated
    destination: str
    candidates: Tuple[str, ...] = ()
    archive_format: str = "auto"  # auto | zip | tar | tar.gz | tar.bz2 | tar.xz
    generated_content: Optional[str] = None
    executable: bool = False
    optional: bool = False
    mode: Optional[int] = None
    sha256: Optional[str] = None
    url: Optional[str] = None
    exclude: Tuple[str, ...] = ()
    media_type: str = "application/octet-stream"
    platforms: Tuple[str, ...] = ()
    description: str = ""

    def active_on(self, platform_system: str, platform_key: str = "") -> bool:
        if not self.platforms:
            return True
        candidates = {platform_system, platform_key}
        for entry in self.platforms:
            entry = entry.strip()
            if entry in candidates:
                return True
            if entry == "posix" and platform_system in {"linux", "darwin"}:
                return True
            if entry == "windows" and platform_system == "windows":
                return True
            if entry.startswith("not:") and entry[4:] in candidates:
                return False
        return False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "kind": self.kind,
            "destination": self.destination,
            "candidates": list(self.candidates),
            "archive_format": self.archive_format,
            "generated_content": self.generated_content,
            "executable": self.executable,
            "optional": self.optional,
            "mode": self.mode,
            "sha256": self.sha256,
            "url": self.url,
            "exclude": list(self.exclude),
            "media_type": self.media_type,
            "platforms": list(self.platforms),
            "description": self.description,
        }


@dataclass(frozen=True)
class Component:
    """A selectable, installable unit tracked in the manifest."""

    name: str
    title: str
    version: str
    description: str
    category: str
    depends_on: Tuple[Dependency, ...] = ()
    conflicts: Tuple[str, ...] = ()
    artifacts: Tuple[ArtifactSpec, ...] = ()
    default_selected: bool = False
    platforms: Tuple[str, ...] = ()
    tags: Tuple[str, ...] = ()
    post_install_hint: str = ""

    def supports_platform(self, platform_system: str, platform_key: str = "") -> bool:
        if not self.platforms:
            return True
        candidates = {platform_system, platform_key}
        for entry in self.platforms:
            entry = entry.strip()
            if entry in candidates:
                return True
            if entry == "posix" and platform_system in {"linux", "darwin"}:
                return True
            if entry.startswith("not:") and entry[4:] in candidates:
                return False
        return False

    def artifacts_for(self, platform_system: str, platform_key: str = "") -> List[ArtifactSpec]:
        return [a for a in self.artifacts if a.active_on(platform_system, platform_key)]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "title": self.title,
            "version": self.version,
            "description": self.description,
            "category": self.category,
            "depends_on": [d.to_dict() for d in self.depends_on],
            "conflicts": list(self.conflicts),
            "artifacts": [a.to_dict() for a in self.artifacts],
            "default_selected": self.default_selected,
            "platforms": list(self.platforms),
            "tags": list(self.tags),
            "post_install_hint": self.post_install_hint,
        }


class ActionKind(str, Enum):
    INSTALL = "install"
    UPGRADE = "upgrade"
    REPLACE = "replace"
    SKIP = "skip"
    REMOVE = "remove"
    KEEP = "keep"


class Operation(str, Enum):
    INSTALL = "install"
    UNINSTALL = "uninstall"
    VERIFY = "verify"
    LIST = "list"


class ChecksumPolicy(str, Enum):
    REQUIRE = "require"
    VERIFY_IF_PRESENT = "verify-if-present"
    OFF = "off"

    @classmethod
    def parse(cls, value: str) -> "ChecksumPolicy":
        normalized = value.strip().lower().replace("_", "-")
        for item in cls:
            if item.value == normalized:
                return item
        if normalized in {"if-present", "present"}:
            return cls.VERIFY_IF_PRESENT
        raise ValueError(f"unknown checksum policy: {value!r}")


@dataclass
class PlanIssue:
    code: str
    message: str
    severity: str = "error"  # error | warning
    component: Optional[str] = None
    artifact: Optional[str] = None
    path: Optional[str] = None

    @property
    def is_error(self) -> bool:
        return self.severity == "error"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "severity": self.severity,
            "component": self.component,
            "artifact": self.artifact,
            "path": self.path,
        }


@dataclass
class ArtifactAction:
    """One concrete action the executor will perform."""

    component: str
    artifact: str
    kind: str  # file | tree | archive | generated
    relative_destination: str
    destination: str
    source: Optional[str] = None
    url: Optional[str] = None
    source_kind: str = "local"  # local | url | generated | missing
    source_label: str = ""
    archive_format: str = "auto"
    size_bytes: Optional[int] = None
    sha256_expected: Optional[str] = None
    sha256_content: Optional[str] = None
    executable: bool = False
    mode: Optional[int] = None
    optional: bool = False
    exclude: Tuple[str, ...] = ()
    media_type: str = "application/octet-stream"
    generated_content: Optional[str] = None
    available: bool = True
    candidates: Tuple[str, ...] = ()

    def to_dict(self) -> Dict[str, Any]:
        # Generated file bodies can be large; include a digest/size instead.
        return {
            "component": self.component,
            "artifact": self.artifact,
            "kind": self.kind,
            "relative_destination": self.relative_destination,
            "destination": self.destination,
            "source": self.source,
            "url": self.url,
            "source_kind": self.source_kind,
            "source_label": self.source_label,
            "archive_format": self.archive_format,
            "size_bytes": self.size_bytes,
            "sha256_expected": self.sha256_expected,
            "sha256_content": self.sha256_content,
            "executable": self.executable,
            "mode": self.mode,
            "optional": self.optional,
            "exclude": list(self.exclude),
            "media_type": self.media_type,
            "available": self.available,
            "candidates": list(self.candidates),
        }


@dataclass
class ComponentPlan:
    name: str
    version: str
    action: ActionKind
    reason: str = ""
    installed_version: Optional[str] = None
    dependencies: List[str] = field(default_factory=list)
    artifacts: List[ArtifactAction] = field(default_factory=list)
    total_bytes: Optional[int] = None
    warnings: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "version": self.version,
            "action": self.action.value,
            "reason": self.reason,
            "installed_version": self.installed_version,
            "dependencies": list(self.dependencies),
            "artifacts": [a.to_dict() for a in self.artifacts],
            "total_bytes": self.total_bytes,
            "warnings": list(self.warnings),
        }


@dataclass
class InstallPlan:
    operation: Operation
    dry_run: bool
    requested: List[str]
    order: List[str]
    components: List[ComponentPlan]
    prefix: str
    state_dir: str
    manifest_path: str
    platform: Dict[str, Any]
    source_root: Optional[str] = None
    source_url_base: Optional[str] = None
    issues: List[PlanIssue] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    created_at: str = field(default_factory=utc_now)
    checksum_policy: str = ChecksumPolicy.VERIFY_IF_PRESENT.value
    force: bool = False

    @property
    def errors(self) -> List[PlanIssue]:
        return [issue for issue in self.issues if issue.is_error]

    @property
    def ok(self) -> bool:
        return not self.errors

    def component(self, name: str) -> Optional[ComponentPlan]:
        for item in self.components:
            if item.name == name:
                return item
        return None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "operation": self.operation.value,
            "dry_run": self.dry_run,
            "requested": list(self.requested),
            "order": list(self.order),
            "components": [c.to_dict() for c in self.components],
            "prefix": self.prefix,
            "state_dir": self.state_dir,
            "manifest_path": self.manifest_path,
            "platform": jsonable(self.platform),
            "source_root": self.source_root,
            "source_url_base": self.source_url_base,
            "issues": [i.to_dict() for i in self.issues],
            "warnings": list(self.warnings),
            "created_at": self.created_at,
            "checksum_policy": self.checksum_policy,
            "force": self.force,
            "ok": self.ok,
        }


@dataclass
class FileRecord:
    """A file owned by an installed component."""

    path: str
    relative_path: str
    sha256: str
    size: int
    mode: Optional[int] = None
    artifact: str = ""
    generated: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "path": self.path,
            "relative_path": self.relative_path,
            "sha256": self.sha256,
            "size": self.size,
            "mode": self.mode,
            "artifact": self.artifact,
            "generated": self.generated,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "FileRecord":
        return cls(
            path=str(data["path"]),
            relative_path=str(data.get("relative_path", "")),
            sha256=str(data.get("sha256", "")),
            size=int(data.get("size", 0)),
            mode=data.get("mode"),
            artifact=str(data.get("artifact", "")),
            generated=bool(data.get("generated", False)),
        )


@dataclass
class InstalledComponent:
    name: str
    version: str
    installed_at: str
    updated_at: str
    files: List[FileRecord] = field(default_factory=list)
    dependencies: List[str] = field(default_factory=list)
    source: str = ""
    platform: str = ""
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "version": self.version,
            "installed_at": self.installed_at,
            "updated_at": self.updated_at,
            "files": [f.to_dict() for f in self.files],
            "dependencies": list(self.dependencies),
            "source": self.source,
            "platform": self.platform,
            "metadata": jsonable(self.metadata),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "InstalledComponent":
        return cls(
            name=str(data["name"]),
            version=str(data.get("version", "")),
            installed_at=str(data.get("installed_at", "")),
            updated_at=str(data.get("updated_at", "")),
            files=[FileRecord.from_dict(f) for f in data.get("files", [])],
            dependencies=[str(d) for d in data.get("dependencies", [])],
            source=str(data.get("source", "")),
            platform=str(data.get("platform", "")),
            metadata=dict(data.get("metadata", {})),
        )


@dataclass
class InstallManifest:
    schema_version: int = SCHEMA_VERSION
    manifest_version: int = MANIFEST_VERSION
    prefix: str = ""
    platform: str = ""
    created_at: str = field(default_factory=utc_now)
    updated_at: str = field(default_factory=utc_now)
    components: Dict[str, InstalledComponent] = field(default_factory=dict)
    history: List[Dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "manifest_version": self.manifest_version,
            "prefix": self.prefix,
            "platform": self.platform,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "components": {name: comp.to_dict() for name, comp in self.components.items()},
            "history": jsonable(self.history),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "InstallManifest":
        schema = int(data.get("schema_version", SCHEMA_VERSION))
        if schema > SCHEMA_VERSION:
            raise StateError(
                f"manifest schema {schema} is newer than supported schema {SCHEMA_VERSION}",
                code="install.manifest-newer",
            )
        components = {}
        raw_components = data.get("components", {})
        if not isinstance(raw_components, Mapping):
            raise StateError("manifest 'components' must be an object", code="install.manifest-invalid")
        for name, raw in raw_components.items():
            components[str(name)] = InstalledComponent.from_dict(raw)
        return cls(
            schema_version=schema,
            manifest_version=int(data.get("manifest_version", MANIFEST_VERSION)),
            prefix=str(data.get("prefix", "")),
            platform=str(data.get("platform", "")),
            created_at=str(data.get("created_at", utc_now())),
            updated_at=str(data.get("updated_at", utc_now())),
            components=components,
            history=list(data.get("history", [])),
        )

    def record_history(self, entry: Mapping[str, Any], limit: int = 100) -> None:
        self.history.append(jsonable(dict(entry)))
        if len(self.history) > limit:
            self.history = self.history[-limit:]


@dataclass
class ExecutionResult:
    ok: bool
    applied: bool
    operation: str
    dry_run: bool
    installed: List[str] = field(default_factory=list)
    removed: List[str] = field(default_factory=list)
    skipped: List[str] = field(default_factory=list)
    files_written: int = 0
    files_removed: int = 0
    bytes_written: int = 0
    rolled_back: bool = False
    transaction_id: Optional[str] = None
    errors: List[Dict[str, Any]] = field(default_factory=list)
    manifest_path: str = ""
    duration_seconds: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "ok": self.ok,
            "applied": self.applied,
            "operation": self.operation,
            "dry_run": self.dry_run,
            "installed": list(self.installed),
            "removed": list(self.removed),
            "skipped": list(self.skipped),
            "files_written": self.files_written,
            "files_removed": self.files_removed,
            "bytes_written": self.bytes_written,
            "rolled_back": self.rolled_back,
            "transaction_id": self.transaction_id,
            "errors": jsonable(self.errors),
            "manifest_path": self.manifest_path,
            "duration_seconds": round(self.duration_seconds, 4),
        }


@dataclass
class VerificationIssue:
    component: str
    path: str
    kind: str  # missing | modified | size-mismatch | unregistered | version-mismatch
    message: str
    expected: Optional[str] = None
    actual: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "component": self.component,
            "path": self.path,
            "kind": self.kind,
            "message": self.message,
            "expected": self.expected,
            "actual": self.actual,
        }


@dataclass
class VerificationReport:
    ok: bool
    prefix: str
    manifest_path: str
    components: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    issues: List[VerificationIssue] = field(default_factory=list)
    checked_files: int = 0
    verified_at: str = field(default_factory=utc_now)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "ok": self.ok,
            "prefix": self.prefix,
            "manifest_path": self.manifest_path,
            "components": jsonable(self.components),
            "issues": [i.to_dict() for i in self.issues],
            "checked_files": self.checked_files,
            "verified_at": self.verified_at,
        }


@dataclass
class Resolution:
    order: List[str] = field(default_factory=list)
    requested: List[str] = field(default_factory=list)
    dependencies: Dict[str, List[str]] = field(default_factory=dict)
    selected_versions: Dict[str, str] = field(default_factory=dict)
    skipped_optional: Dict[str, List[str]] = field(default_factory=dict)
    issues: List[PlanIssue] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not any(i.is_error for i in self.issues)

    @property
    def errors(self) -> List[PlanIssue]:
        return [i for i in self.issues if i.is_error]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "order": list(self.order),
            "requested": list(self.requested),
            "dependencies": {k: list(v) for k, v in self.dependencies.items()},
            "selected_versions": dict(self.selected_versions),
            "skipped_optional": {k: list(v) for k, v in self.skipped_optional.items()},
            "issues": [i.to_dict() for i in self.issues],
            "warnings": list(self.warnings),
            "ok": self.ok,
        }


def relative_destination_is_safe(relative: str) -> bool:
    """Return True when ``relative`` is a safe prefix-relative path."""
    if not relative or relative.strip() != relative:
        return False
    if "\x00" in relative:
        return False
    candidate = Path(relative)
    if candidate.is_absolute():
        return False
    parts = candidate.parts
    if not parts:
        return False
    if any(part in ("", ".", "..") for part in parts):
        return False
    # Windows drive letters (C:) or UNC-like prefixes.
    if ":" in parts[0]:
        return False
    return True


def iter_text(items: Iterable[str]) -> str:
    return ", ".join(items)
