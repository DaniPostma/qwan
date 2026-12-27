"""Shared data models for QWAN Studio lifecycle management.

All models are standard-library only value objects so that diagnostics,
updates, and uninstall can run even when Rich/Textual are unavailable.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
import json
from typing import Any, Mapping, Optional, Sequence


LIFECYCLE_VERSION = "2.0.0"
REPORT_SCHEMA = "qwan.studio.lifecycle.v1"

EXIT_OK = 0
EXIT_FAIL = 1
EXIT_USAGE = 2
EXIT_SOURCE = 3
EXIT_NOT_FOUND = 4
EXIT_CONFLICT = 5
EXIT_PERMISSION = 6
EXIT_BACKEND = 7
EXIT_INTEGRITY = 8
EXIT_CANCELLED = 9


def utc_now() -> str:
    """Return an RFC3339 UTC timestamp with second precision."""

    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class Status(str, Enum):
    """Outcome vocabulary shared by checks, plans, and commands."""

    OK = "ok"
    WARN = "warn"
    FAIL = "fail"
    SKIP = "skip"

    @classmethod
    def coerce(cls, value: "Status | str") -> "Status":
        if isinstance(value, cls):
            return value
        text = str(value or "fail").strip().lower()
        aliases = {
            "pass": "ok",
            "passed": "ok",
            "healthy": "ok",
            "warning": "warn",
            "error": "fail",
            "failed": "fail",
            "skipped": "skip",
        }
        return cls(aliases.get(text, text if text in {"ok", "warn", "fail", "skip"} else "fail"))

    @property
    def rank(self) -> int:
        return {"skip": 0, "ok": 1, "warn": 2, "fail": 3}[self.value]


class ActionKind(str, Enum):
    FILE = "file"
    SYMLINK = "symlink"
    DIRECTORY = "directory"
    SHELL_RC = "shell_rc"


class ActionStatus(str, Enum):
    PLANNED = "planned"
    REMOVED = "removed"
    SKIPPED = "skipped"
    FAILED = "failed"
    KEPT = "kept"


@dataclass
class CheckResult:
    """One diagnostic check result."""

    id: str
    group: str
    title: str
    status: Status
    summary: str
    hints: list[str] = field(default_factory=list)
    details: list[str] = field(default_factory=list)
    data: dict[str, Any] = field(default_factory=dict)
    fixable: bool = False
    duration_ms: float = 0.0

    def __post_init__(self) -> None:
        self.status = Status.coerce(self.status)
        self.group = str(self.group or "general")

    @property
    def remediation(self) -> list[str]:
        return list(self.hints)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "group": self.group,
            "title": self.title,
            "status": self.status.value,
            "summary": self.summary,
            "hints": list(self.hints),
            "remediation": list(self.hints),
            "details": list(self.details),
            "data": self.data,
            "fixable": bool(self.fixable),
            "duration_ms": round(float(self.duration_ms), 3),
        }


@dataclass
class HealthReport:
    """Aggregated full-stack diagnostic report."""

    checked_at: str = field(default_factory=utc_now)
    checks: list[CheckResult] = field(default_factory=list)
    filtered_by: list[str] = field(default_factory=list)
    schema: str = REPORT_SCHEMA
    lifecycle_version: str = LIFECYCLE_VERSION
    metadata: dict[str, Any] = field(default_factory=dict)

    def summary(self) -> dict[str, int]:
        counts = {"ok": 0, "warn": 0, "fail": 0, "skip": 0}
        for check in self.checks:
            counts[check.status.value] = counts.get(check.status.value, 0) + 1
        return counts

    @property
    def overall(self) -> Status:
        status = Status.OK
        for check in self.checks:
            if check.status.rank > status.rank:
                status = check.status
        if not self.checks:
            return Status.SKIP
        return status

    def exit_code(self, *, strict: bool = False) -> int:
        counts = self.summary()
        if counts.get("fail", 0):
            return EXIT_FAIL
        if strict and counts.get("warn", 0):
            return EXIT_FAIL
        return EXIT_OK

    def grouped(self) -> dict[str, list[CheckResult]]:
        groups: dict[str, list[CheckResult]] = {}
        for check in self.checks:
            groups.setdefault(check.group, []).append(check)
        return groups

    def failing_checks(self) -> list[CheckResult]:
        return [c for c in self.checks if c.status is Status.FAIL]

    def warning_checks(self) -> list[CheckResult]:
        return [c for c in self.checks if c.status is Status.WARN]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "lifecycle_version": self.lifecycle_version,
            "checked_at": self.checked_at,
            "overall": self.overall.value,
            "summary": self.summary(),
            "checks": [check.to_dict() for check in self.checks],
            "filtered_by": list(self.filtered_by),
            "metadata": self.metadata,
        }

    def to_json(self, *, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent, sort_keys=True, ensure_ascii=False)


@dataclass
class ManifestFile:
    path: str
    kind: str = "file"
    category: str = "other"
    size: int = 0


@dataclass
class InstallManifest:
    path: str
    format: str = "tab"
    version: str = ""
    installer_version: str = ""
    os_name: str = ""
    arch: str = ""
    bin_dir: str = ""
    data_dir: str = ""
    config_dir: str = ""
    created_config_dir: bool = False
    files: list[ManifestFile] = field(default_factory=list)
    trees: list[str] = field(default_factory=list)
    rc_files: list[str] = field(default_factory=list)
    rc_created: list[str] = field(default_factory=list)
    config_files: list[str] = field(default_factory=list)
    state_dir: str = ""
    cache_dir: str = ""
    data_dirs: list[str] = field(default_factory=list)
    shell_blocks: list[dict[str, str]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class VersionDecision:
    current: str
    available: str
    channel: str
    update_available: bool = False
    downgrade: bool = False
    equal: bool = False
    allowed: bool = True
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "current": self.current,
            "available": self.available,
            "channel": self.channel,
            "update_available": self.update_available,
            "downgrade": self.downgrade,
            "equal": self.equal,
            "allowed": self.allowed,
            "reason": self.reason,
        }


@dataclass
class ArtifactInfo:
    source: str
    kind: str
    version: str = ""
    version_source: str = ""
    digest: str = ""
    size: int = 0
    files: list[dict[str, Any]] = field(default_factory=list)
    checksums_verified: bool = False
    checksum_source: str = ""
    signatures_verified: bool = False
    changelog: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "kind": self.kind,
            "version": self.version,
            "version_source": self.version_source,
            "digest": self.digest,
            "size": self.size,
            "files": list(self.files),
            "checksums_verified": self.checksums_verified,
            "checksum_source": self.checksum_source,
            "signatures_verified": self.signatures_verified,
            "changelog": self.changelog,
            "metadata": dict(self.metadata),
        }


@dataclass
class UpdatePlan:
    action: str
    current: str
    available: str
    channel: str
    update_available: bool
    downgrade: bool
    allowed: bool
    dry_run: bool = False
    id: str = ""
    artifact: Optional[ArtifactInfo] = None
    target: str = ""
    previous_id: str = ""
    restart_hint: str = ""
    reason: str = ""
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "current": self.current,
            "available": self.available,
            "channel": self.channel,
            "update_available": self.update_available,
            "downgrade": self.downgrade,
            "allowed": self.allowed,
            "dry_run": self.dry_run,
            "id": self.id,
            "artifact": self.artifact.to_dict() if self.artifact else None,
            "target": self.target,
            "previous_id": self.previous_id,
            "restart_hint": self.restart_hint,
            "reason": self.reason,
            "warnings": list(self.warnings),
        }


@dataclass
class UpdateResult:
    action: str
    status: Status
    current: str = ""
    available: str = ""
    channel: str = "stable"
    update_available: bool = False
    downgrade: bool = False
    id: str = ""
    previous_id: str = ""
    previous_current: str = ""
    target: str = ""
    dry_run: bool = False
    checksum_verified: bool = False
    signatures_verified: bool = False
    rollback_id: str = ""
    restart_hint: str = ""
    changelog: str = ""
    warnings: list[str] = field(default_factory=list)
    message: str = ""
    error: str = ""
    info: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "status": self.status.value,
            "current": self.current,
            "available": self.available,
            "channel": self.channel,
            "update_available": self.update_available,
            "downgrade": self.downgrade,
            "id": self.id,
            "previous_id": self.previous_id,
            "previous_current": self.previous_current,
            "target": self.target,
            "dry_run": self.dry_run,
            "checksum_verified": self.checksum_verified,
            "signatures_verified": self.signatures_verified,
            "rollback_id": self.rollback_id,
            "restart_hint": self.restart_hint,
            "changelog": self.changelog,
            "warnings": list(self.warnings),
            "message": self.message,
            "error": self.error,
            "info": dict(self.info),
        }


@dataclass
class Action:
    path: str
    kind: str
    category: str
    reason: str
    sources: list[str] = field(default_factory=list)
    size_bytes: int = 0
    recursive: bool = False
    status: str = "planned"
    error: str = ""
    bytes_freed: int = 0
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "path": self.path,
            "kind": self.kind,
            "category": self.category,
            "reason": self.reason,
            "sources": list(self.sources),
            "size_bytes": self.size_bytes,
            "planned_size_bytes": self.size_bytes,
            "recursive": self.recursive,
            "status": self.status,
            "bytes_freed": self.bytes_freed,
        }
        if self.error:
            result["error"] = self.error
        if self.details:
            result["details"] = self.details
        return result


@dataclass
class PreservedItem:
    path: str
    category: str
    reason: str
    size_bytes: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "category": self.category,
            "reason": self.reason,
            "size_bytes": self.size_bytes,
        }


@dataclass
class UninstallPlan:
    home: str
    bin_dir: str
    data_dir: str
    config_dir: str
    state_dir: str
    cache_dir: str
    keep_config: bool = True
    keep_data: bool = True
    dry_run: bool = False
    force: bool = False
    actions: list[Action] = field(default_factory=list)
    preserved: list[PreservedItem] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    manifests: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def planned_bytes(self) -> int:
        return sum(action.size_bytes for action in self.actions)

    def to_dict(self) -> dict[str, Any]:
        return {
            "home": self.home,
            "bin_dir": self.bin_dir,
            "data_dir": self.data_dir,
            "config_dir": self.config_dir,
            "state_dir": self.state_dir,
            "cache_dir": self.cache_dir,
            "keep_config": self.keep_config,
            "keep_data": self.keep_data,
            "dry_run": self.dry_run,
            "force": self.force,
            "planned_bytes": self.planned_bytes,
            "actions": [action.to_dict() for action in self.actions],
            "preserved": [item.to_dict() for item in self.preserved],
            "warnings": list(self.warnings),
            "manifests": list(self.manifests),
            "errors": list(self.errors),
        }


@dataclass
class Leftover:
    """A QWAN-related path that remains after uninstall."""

    path: str
    category: str = "other"
    kind: str = "file"
    size_bytes: int = 0
    reason: str = "present after uninstall"

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "category": self.category,
            "kind": self.kind,
            "size_bytes": int(self.size_bytes),
            "reason": self.reason,
        }


@dataclass
class UninstallResult:
    status: Status
    dry_run: bool
    removed: list[Action] = field(default_factory=list)
    kept: list[dict[str, Any]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    bytes_freed: int = 0
    leftovers: list[Leftover] = field(default_factory=list)
    leftover_bytes: int = 0
    package_hint: str = ""
    schema: str = REPORT_SCHEMA

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "status": self.status.value,
            "dry_run": self.dry_run,
            "removed": [item.to_dict() for item in self.removed],
            "kept": list(self.kept),
            "errors": list(self.errors),
            "warnings": list(self.warnings),
            "bytes_freed": self.bytes_freed,
            "leftovers": [item.to_dict() for item in self.leftovers],
            "leftover_count": len(self.leftovers),
            "leftover_bytes": self.leftover_bytes,
            "package_hint": self.package_hint,
        }


@dataclass
class RollbackState:
    current_id: str = ""
    current_version: str = ""
    previous_id: str = ""
    previous_version: str = ""
    history: list[dict[str, Any]] = field(default_factory=list)
    updated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "current_id": self.current_id,
            "current_version": self.current_version,
            "previous_id": self.previous_id,
            "previous_version": self.previous_version,
            "history": list(self.history),
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "RollbackState":
        history = data.get("history")
        return cls(
            current_id=str(data.get("current_id", "") or ""),
            current_version=str(data.get("current_version", "") or ""),
            previous_id=str(data.get("previous_id", "") or ""),
            previous_version=str(data.get("previous_version", "") or ""),
            history=[dict(item) for item in history if isinstance(item, Mapping)]
            if isinstance(history, Sequence) and not isinstance(history, str)
            else [],
            updated_at=str(data.get("updated_at", "") or ""),
        )


@dataclass
class LifecycleError(Exception):
    """Structured error carrying exit code and optional data."""

    message: str
    code: str = "E_LIFECYCLE"
    exit_code: int = EXIT_FAIL
    hints: list[str] = field(default_factory=list)
    data: dict[str, Any] = field(default_factory=dict)

    def __str__(self) -> str:
        return self.message

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "exit_code": self.exit_code,
            "hints": list(self.hints),
            "data": dict(self.data),
        }
