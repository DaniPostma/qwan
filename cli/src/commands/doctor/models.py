"""Core data contracts for the ``qwan doctor`` diagnostic framework.

Everything in this module is dependency-free (standard library only) so the
doctor framework can be imported, serialized, and rendered even when Rich or
Textual are unavailable.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
import json
import os
import platform
import socket
import sys
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence


REPORT_SCHEMA = "qwan.doctor.report.v1"

EXIT_OK = 0
EXIT_FAIL = 1
EXIT_STRICT_WARN = 2
EXIT_INTERNAL = 3
EXIT_USAGE = 64

SEVERITY_RANK = {"skip": 0, "pass": 1, "warn": 2, "fail": 3}


class Severity(str, Enum):
    """Result severity for a single check or an aggregated report."""

    PASS = "pass"
    WARN = "warn"
    FAIL = "fail"
    SKIP = "skip"

    @property
    def rank(self) -> int:
        return SEVERITY_RANK[self.value]

    @classmethod
    def coerce(cls, value: "Severity | str") -> "Severity":
        if isinstance(value, Severity):
            return value
        text = str(value).strip().lower()
        aliases = {"ok": "pass", "warning": "warn", "error": "fail", "skipped": "skip"}
        text = aliases.get(text, text)
        return cls(text)

    @classmethod
    def most_severe(cls, values: Iterable["Severity | str"]) -> "Severity":
        best = cls.SKIP
        for value in values:
            sev = cls.coerce(value)
            if sev.rank > best.rank:
                best = sev
        return best


class FixSafety(str, Enum):
    """How risky it is to apply a fix automatically."""

    SAFE = "safe"
    MANUAL = "manual"

    @classmethod
    def coerce(cls, value: "FixSafety | str") -> "FixSafety":
        if isinstance(value, FixSafety):
            return value
        return cls(str(value).strip().lower())


class FixStatus(str, Enum):
    SUGGESTED = "suggested"
    PLANNED = "planned"
    APPLIED = "applied"
    SKIPPED = "skipped"
    FAILED = "failed"


@dataclass
class FixSuggestion:
    """A concrete remediation attached to a check result.

    ``operation`` is a small declarative description understood by
    :mod:`commands.doctor.fixer`.  Only ``safety == "safe"`` operations are
    ever applied automatically, and only when the caller explicitly passes
    ``apply=True``.
    """

    id: str
    title: str
    description: str
    safety: FixSafety = FixSafety.MANUAL
    operation: Optional[dict[str, Any]] = None
    command: Optional[str] = None

    def __post_init__(self) -> None:
        self.safety = FixSafety.coerce(self.safety)
        if self.operation is None:
            self.operation = {}

    @property
    def auto_applicable(self) -> bool:
        return self.safety is FixSafety.SAFE and bool(self.operation)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "description": self.description,
            "safety": self.safety.value,
            "auto_applicable": self.auto_applicable,
            "operation": dict(self.operation or {}),
            "command": self.command,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "FixSuggestion":
        return cls(
            id=str(data.get("id", "")),
            title=str(data.get("title", "")),
            description=str(data.get("description", "")),
            safety=FixSafety.coerce(data.get("safety", "manual")),
            operation=dict(data.get("operation") or {}),
            command=data.get("command"),
        )


@dataclass
class FixResult:
    """Outcome of planning or applying a :class:`FixSuggestion`."""

    fix_id: str
    title: str
    safety: FixSafety
    status: FixStatus
    message: str = ""
    paths: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "fix_id": self.fix_id,
            "title": self.title,
            "safety": self.safety.value,
            "status": self.status.value,
            "message": self.message,
            "paths": list(self.paths),
        }


@dataclass
class CheckResult:
    """Result emitted by a check function."""

    check_id: str
    title: str
    category: str
    severity: Severity
    summary: str
    details: list[str] = field(default_factory=list)
    data: dict[str, Any] = field(default_factory=dict)
    fixes: list[FixSuggestion] = field(default_factory=list)
    duration_ms: float = 0.0
    skipped_reason: Optional[str] = None
    error: Optional[str] = None

    def __post_init__(self) -> None:
        self.severity = Severity.coerce(self.severity)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.check_id,
            "title": self.title,
            "category": self.category,
            "severity": self.severity.value,
            "summary": self.summary,
            "details": list(self.details),
            "data": _json_safe(self.data),
            "fixes": [fix.to_dict() for fix in self.fixes],
            "duration_ms": round(float(self.duration_ms), 3),
            "skipped_reason": self.skipped_reason,
            "error": self.error,
        }


@dataclass
class CheckSpec:
    """Metadata + callable registered in the doctor check registry."""

    id: str
    title: str
    category: str
    description: str
    fn: Callable[["CheckContext"], Any]
    order: float = 100.0
    tags: tuple[str, ...] = ()
    default_severity: Severity = Severity.FAIL

    def __post_init__(self) -> None:
        self.id = str(self.id).strip()
        if not self.id:
            raise ValueError("CheckSpec.id must not be empty")
        if not str(self.id).replace(".", "").replace("-", "").replace("_", "").isalnum():
            raise ValueError(f"Invalid check id: {self.id!r}")
        self.default_severity = Severity.coerce(self.default_severity)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "category": self.category,
            "description": self.description,
            "order": self.order,
            "tags": list(self.tags),
            "default_severity": self.default_severity.value,
        }


@dataclass
class ConfigFileInfo:
    """Discovered configuration file and its parse/permission state."""

    path: str
    scope: str
    exists: bool
    readable: bool = False
    writable: bool = False
    mode: Optional[int] = None
    owner_uid: Optional[int] = None
    size: int = 0
    data: dict[str, Any] = field(default_factory=dict)
    parse_error: Optional[str] = None
    source: str = ""

    @property
    def world_writable(self) -> bool:
        return self.mode is not None and bool(self.mode & 0o002)

    @property
    def group_writable(self) -> bool:
        return self.mode is not None and bool(self.mode & 0o020)

    @property
    def world_readable(self) -> bool:
        return self.mode is not None and bool(self.mode & 0o004)

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "scope": self.scope,
            "exists": self.exists,
            "readable": self.readable,
            "writable": self.writable,
            "mode": None if self.mode is None else oct(self.mode & 0o7777),
            "owner_uid": self.owner_uid,
            "size": self.size,
            "parse_error": self.parse_error,
            "source": self.source,
            "keys": sorted(_flatten_keys(self.data)),
        }


@dataclass
class ConfigState:
    """Effective configuration after applying precedence rules."""

    files: list[ConfigFileInfo] = field(default_factory=list)
    precedence: list[str] = field(default_factory=list)
    effective: dict[str, Any] = field(default_factory=dict)
    env_overrides: dict[str, str] = field(default_factory=dict)
    conflicts: list[str] = field(default_factory=list)
    origins: dict[str, str] = field(default_factory=dict)
    parser_backend: str = "unavailable"
    search_dirs: list[str] = field(default_factory=list)
    user_config_dir: str = ""
    user_config_path: str = ""
    user_home: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "files": [f.to_dict() for f in self.files],
            "precedence": list(self.precedence),
            "effective": _json_safe(self.effective),
            "env_overrides": dict(self.env_overrides),
            "conflicts": list(self.conflicts),
            "origins": dict(self.origins),
            "parser_backend": self.parser_backend,
            "search_dirs": list(self.search_dirs),
            "user_config_dir": self.user_config_dir,
            "user_config_path": self.user_config_path,
            "user_home": self.user_home,
        }


@dataclass
class DoctorOptions:
    """Runtime options that influence individual checks."""

    network: bool = False
    deep_qbin: bool = False
    qbin_paths: list[str] = field(default_factory=list)
    model_dirs: list[str] = field(default_factory=list)
    timeout: float = 3.0
    strict: bool = False
    verbose: bool = False
    config_override: Optional[str] = None
    fix_dry_run: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "network": self.network,
            "deep_qbin": self.deep_qbin,
            "qbin_paths": list(self.qbin_paths),
            "model_dirs": list(self.model_dirs),
            "timeout": self.timeout,
            "strict": self.strict,
            "verbose": self.verbose,
            "config_override": self.config_override,
            "fix_dry_run": self.fix_dry_run,
        }


@dataclass
class CheckContext:
    """Shared context passed to every check function."""

    cwd: str
    repo_root: Optional[str]
    env: Mapping[str, str]
    platform: str
    python_version: tuple[int, int, int]
    python_executable: str
    is_tty: bool
    options: DoctorOptions = field(default_factory=DoctorOptions)
    config: ConfigState = field(default_factory=ConfigState)
    started_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    _cache: dict[str, Any] = field(default_factory=dict, repr=False)

    def cached(self, key: str, factory: Callable[[], Any]) -> Any:
        if key not in self._cache:
            self._cache[key] = factory()
        return self._cache[key]

    def env_get(self, name: str, default: Optional[str] = None) -> Optional[str]:
        return self.env.get(name, default)

    def env_flag(self, name: str, default: bool = False) -> bool:
        raw = self.env.get(name)
        if raw is None or raw == "":
            return default
        return raw.strip().lower() in {"1", "true", "yes", "on", "y"}

    def to_dict(self) -> dict[str, Any]:
        return {
            "cwd": self.cwd,
            "repo_root": self.repo_root,
            "platform": self.platform,
            "python_version": ".".join(str(p) for p in self.python_version),
            "python_executable": self.python_executable,
            "is_tty": self.is_tty,
            "options": self.options.to_dict(),
            "config": self.config.to_dict(),
            "env_names": sorted(self.env.keys()),
        }


@dataclass
class DoctorReport:
    """Aggregated, serializable result of a doctor run."""

    results: list[CheckResult] = field(default_factory=list)
    fix_results: list[FixResult] = field(default_factory=list)
    started_at: str = field(default_factory=lambda: _iso_now())
    finished_at: str = ""
    duration_ms: float = 0.0
    hostname: str = ""
    platform_info: str = ""
    python_info: str = ""
    cwd: str = ""
    repo_root: Optional[str] = None
    qwan_version: str = "unknown"
    strict: bool = False
    network_checked: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def overall_severity(self) -> Severity:
        return Severity.most_severe(r.severity for r in self.results)

    @property
    def overall_status(self) -> str:
        sev = self.overall_severity
        if sev is Severity.FAIL:
            return "unhealthy"
        if sev is Severity.WARN:
            return "degraded"
        if sev is Severity.PASS:
            return "healthy"
        return "no-checks"

    @property
    def counts(self) -> dict[str, int]:
        counts = {s.value: 0 for s in Severity}
        for result in self.results:
            counts[result.severity.value] += 1
        return counts

    @property
    def exit_code(self) -> int:
        if self.counts["fail"] > 0:
            return EXIT_FAIL
        if self.strict and self.counts["warn"] > 0:
            return EXIT_STRICT_WARN
        return EXIT_OK

    @property
    def fixes_suggested(self) -> list[FixSuggestion]:
        seen: set[str] = set()
        fixes: list[FixSuggestion] = []
        for result in self.results:
            for fix in result.fixes:
                if fix.id in seen:
                    continue
                seen.add(fix.id)
                fixes.append(fix)
        return fixes

    def by_severity(self, severity: Severity | str) -> list[CheckResult]:
        sev = Severity.coerce(severity)
        return [r for r in self.results if r.severity is sev]

    def get(self, check_id: str) -> Optional[CheckResult]:
        for result in self.results:
            if result.check_id == check_id:
                return result
        return None

    def summary(self) -> dict[str, Any]:
        counts = self.counts
        return {
            "total": len(self.results),
            "pass": counts["pass"],
            "warn": counts["warn"],
            "fail": counts["fail"],
            "skip": counts["skip"],
            "fixes_suggested": len(self.fixes_suggested),
            "fixes_applied": sum(1 for f in self.fix_results if f.status is FixStatus.APPLIED),
            "fixes_planned": sum(1 for f in self.fix_results if f.status is FixStatus.PLANNED),
            "fixes_failed": sum(1 for f in self.fix_results if f.status is FixStatus.FAILED),
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": REPORT_SCHEMA,
            "tool": "qwan doctor",
            "qwan_version": self.qwan_version,
            "timestamp": self.started_at,
            "finished_at": self.finished_at,
            "duration_ms": round(float(self.duration_ms), 3),
            "hostname": self.hostname,
            "platform": self.platform_info,
            "python": self.python_info,
            "cwd": self.cwd,
            "repo_root": self.repo_root,
            "strict": self.strict,
            "network_checked": self.network_checked,
            "overall_severity": self.overall_severity.value,
            "overall_status": self.overall_status,
            "exit_code": self.exit_code,
            "precedence": {
                "ranking": ["fail", "warn", "pass", "skip"],
                "rule": "highest-ranked severity wins; skip is informational",
                "overall": self.overall_severity.value,
            },
            "summary": self.summary(),
            "checks": [r.to_dict() for r in self.results],
            "fixes": [f.to_dict() for f in self.fixes_suggested],
            "fix_results": [f.to_dict() for f in self.fix_results],
            "metadata": _json_safe(self.metadata),
        }

    def to_json(self, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent, sort_keys=False, ensure_ascii=False)

    def to_text(self, include_details: bool = True) -> str:
        from .render import render_report_text

        return render_report_text(self, include_details=include_details)

    def to_markdown(self) -> str:
        from .render import render_report_markdown

        return render_report_markdown(self)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "DoctorReport":
        results: list[CheckResult] = []
        for item in data.get("checks", []) or []:
            fixes = [FixSuggestion.from_dict(f) for f in item.get("fixes", []) or []]
            results.append(
                CheckResult(
                    check_id=str(item.get("id", "")),
                    title=str(item.get("title", "")),
                    category=str(item.get("category", "")),
                    severity=Severity.coerce(item.get("severity", "skip")),
                    summary=str(item.get("summary", "")),
                    details=list(item.get("details", []) or []),
                    data=dict(item.get("data", {}) or {}),
                    fixes=fixes,
                    duration_ms=float(item.get("duration_ms", 0.0) or 0.0),
                    skipped_reason=item.get("skipped_reason"),
                    error=item.get("error"),
                )
            )
        fix_results = []
        for item in data.get("fix_results", []) or []:
            fix_results.append(
                FixResult(
                    fix_id=str(item.get("fix_id", "")),
                    title=str(item.get("title", "")),
                    safety=FixSafety.coerce(item.get("safety", "manual")),
                    status=FixStatus(str(item.get("status", "suggested"))),
                    message=str(item.get("message", "")),
                    paths=list(item.get("paths", []) or []),
                )
            )
        report = cls(
            results=results,
            fix_results=fix_results,
            started_at=str(data.get("timestamp", _iso_now())),
            finished_at=str(data.get("finished_at", "")),
            duration_ms=float(data.get("duration_ms", 0.0) or 0.0),
            hostname=str(data.get("hostname", "")),
            platform_info=str(data.get("platform", "")),
            python_info=str(data.get("python", "")),
            cwd=str(data.get("cwd", "")),
            repo_root=data.get("repo_root"),
            qwan_version=str(data.get("qwan_version", "unknown")),
            strict=bool(data.get("strict", False)),
            network_checked=bool(data.get("network_checked", False)),
            metadata=dict(data.get("metadata", {}) or {}),
        )
        return report


def exit_code_for_severity(overall: Severity | str, strict: bool = False) -> int:
    """Map an overall severity to the documented process exit code."""

    sev = Severity.coerce(overall)
    if sev is Severity.FAIL:
        return EXIT_FAIL
    if strict and sev is Severity.WARN:
        return EXIT_STRICT_WARN
    return EXIT_OK


def _iso_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _flatten_keys(mapping: Any, prefix: str = "") -> list[str]:
    keys: list[str] = []
    if isinstance(mapping, Mapping):
        for key, value in mapping.items():
            path = f"{prefix}.{key}" if prefix else str(key)
            keys.append(path)
            if isinstance(value, Mapping):
                keys.extend(_flatten_keys(value, path))
    return keys


def _json_safe(value: Any) -> Any:
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Mapping):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(v) for v in value]
    if isinstance(value, (datetime,)):
        return value.isoformat()
    if isinstance(value, os.PathLike):
        return os.fspath(value)
    return str(value)


def base_context(
    cwd: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
    options: Optional[DoctorOptions] = None,
    config: Optional[ConfigState] = None,
) -> CheckContext:
    """Create a :class:`CheckContext` from the current interpreter/process."""

    from .config import discover_config
    from .paths import find_repo_root, read_repo_version

    actual_cwd = os.path.abspath(cwd or os.getcwd())
    actual_env = dict(os.environ if env is None else env)
    repo_root = find_repo_root(actual_cwd)
    opts = options or DoctorOptions()
    config_state = config if config is not None else discover_config(
        actual_cwd, actual_env, repo_root, override=opts.config_override
    )
    py_ver = sys.version_info[:3]
    return CheckContext(
        cwd=actual_cwd,
        repo_root=repo_root,
        env=actual_env,
        platform=platform.platform(),
        python_version=(int(py_ver[0]), int(py_ver[1]), int(py_ver[2])),
        python_executable=sys.executable or "python",
        is_tty=bool(getattr(sys.stdout, "isatty", lambda: False)()),
        options=opts,
        config=config_state,
        _cache={"qwan_version": read_repo_version(repo_root)},
    )


def hostname_safe() -> str:
    try:
        return socket.gethostname()
    except OSError:
        return "unknown"


def now_iso() -> str:
    return _iso_now()
