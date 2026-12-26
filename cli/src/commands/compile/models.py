"""Core data types for the ``qwan compile`` command.

The module is dependency-free so transports, renderers, the Textual TUI, and
the command entry point can share one vocabulary without importing each other.
"""

from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass, field
from enum import Enum, IntEnum
from pathlib import Path
from typing import Any, Callable, Optional


# ---------------------------------------------------------------------------
# Exit codes
# ---------------------------------------------------------------------------


class ExitCode(IntEnum):
    """Process exit codes used by ``qwan compile``."""

    OK = 0
    COMPILE_ERROR = 1
    USAGE_ERROR = 2
    TRANSPORT_ERROR = 3
    CANCELLED = 4
    INTERNAL_ERROR = 5
    INTERRUPTED = 130


# ---------------------------------------------------------------------------
# Pipeline stages
# ---------------------------------------------------------------------------


class Stage(str, Enum):
    PARSE = "parse"
    LOWER = "lower"
    FOLD = "fold"
    FUSE = "fuse"
    LAYOUT = "layout"
    EMIT = "emit"


STAGE_ORDER: tuple[Stage, ...] = (
    Stage.PARSE,
    Stage.LOWER,
    Stage.FOLD,
    Stage.FUSE,
    Stage.LAYOUT,
    Stage.EMIT,
)

STAGE_LABELS: dict[Stage, str] = {
    Stage.PARSE: "Parse model spec",
    Stage.LOWER: "Lower to IR",
    Stage.FOLD: "Fold constants",
    Stage.FUSE: "Fuse ops",
    Stage.LAYOUT: "Layout tensors",
    Stage.EMIT: "Emit qbin",
}


class StageState(str, Enum):
    PENDING = "pending"
    ACTIVE = "active"
    DONE = "done"
    ERROR = "error"
    SKIPPED = "skipped"
    CANCELLED = "cancelled"


_RAW_STAGE_ALIASES: dict[str, Stage] = {
    "queued": Stage.PARSE,
    "preflight": Stage.PARSE,
    "parse": Stage.PARSE,
    "parsing": Stage.PARSE,
    "frontend": Stage.PARSE,
    "lex": Stage.PARSE,
    "sema": Stage.PARSE,
    "lower": Stage.LOWER,
    "lowering": Stage.LOWER,
    "ir": Stage.LOWER,
    "verify": Stage.LOWER,
    "fold": Stage.FOLD,
    "folding": Stage.FOLD,
    "constant-folding": Stage.FOLD,
    "constant_fold": Stage.FOLD,
    "constfold": Stage.FOLD,
    "fuse": Stage.FUSE,
    "fusion": Stage.FUSE,
    "op-fusion": Stage.FUSE,
    "op_fusion": Stage.FUSE,
    "fusing": Stage.FUSE,
    "layout": Stage.LAYOUT,
    "placing": Stage.LAYOUT,
    "placement": Stage.LAYOUT,
    "tensor-layout": Stage.LAYOUT,
    "emit": Stage.EMIT,
    "emission": Stage.EMIT,
    "checksums": Stage.EMIT,
    "checksum": Stage.EMIT,
    "write": Stage.EMIT,
    "writing": Stage.EMIT,
    "manifest": Stage.EMIT,
    "emit-qbin": Stage.EMIT,
    "done": Stage.EMIT,
    "complete": Stage.EMIT,
    "completed": Stage.EMIT,
    "cancel": Stage.EMIT,
    "canceled": Stage.EMIT,
    "cancelled": Stage.EMIT,
}


def normalize_stage(raw: Optional[str]) -> Optional[Stage]:
    """Map a transport/native stage name onto one of the six canonical stages."""

    if not raw:
        return None
    key = str(raw).strip().lower().replace(" ", "-")
    if key in _RAW_STAGE_ALIASES:
        return _RAW_STAGE_ALIASES[key]
    # Tolerate names such as "stage:parse" or "parse.enter".
    for part in re.split(r"[.:/|>]+", key):
        if part in _RAW_STAGE_ALIASES:
            return _RAW_STAGE_ALIASES[part]
    for stage in STAGE_ORDER:
        if stage.value in key:
            return stage
    return None


def stage_index(stage: Stage) -> int:
    return STAGE_ORDER.index(stage)


QUANTIZATIONS: tuple[str, ...] = ("fp32", "int8", "int4")
ALIGNMENTS: tuple[int, ...] = (64, 128, 256, 512, 1024, 2048, 4096, 8192, 16384, 32768, 65536)


def is_valid_alignment(value: int) -> bool:
    return 64 <= value <= 65536 and (value & (value - 1)) == 0


# ---------------------------------------------------------------------------
# Cancellation
# ---------------------------------------------------------------------------


class CancelToken:
    """Thread-safe cooperative cancellation hook.

    Transports register best-effort abort callbacks (``Popen.terminate`` and
    ``HTTPResponse.close``) so a TUI Cancel or Ctrl-C can interrupt a blocked
    read. Callbacks run exactly once, on the thread that calls :meth:`cancel`.
    """

    def __init__(self) -> None:
        self._event = threading.Event()
        self._lock = threading.Lock()
        self._callbacks: list[Callable[[], None]] = []

    def cancel(self, reason: str = "") -> None:
        with self._lock:
            if self._event.is_set():
                return
            self._event.set()
            self._reason = reason
            callbacks = list(self._callbacks)
        for cb in callbacks:
            try:
                cb()
            except Exception:
                pass

    # Alias for callers that think in terms of "set".
    set = cancel

    def is_cancelled(self) -> bool:
        return self._event.is_set()

    @property
    def reason(self) -> str:
        return getattr(self, "_reason", "")

    def add_callback(self, callback: Callable[[], None]) -> None:
        run_now = False
        with self._lock:
            if self._event.is_set():
                run_now = True
            else:
                self._callbacks.append(callback)
        if run_now:
            try:
                callback()
            except Exception:
                pass


# ---------------------------------------------------------------------------
# Diagnostics and logs
# ---------------------------------------------------------------------------

SEVERITIES: tuple[str, ...] = ("error", "warning", "info")

_SEVERITY_ALIASES = {
    "error": "error",
    "err": "error",
    "fatal": "error",
    "critical": "error",
    "warning": "warning",
    "warn": "warning",
    "info": "info",
    "note": "info",
    "hint": "info",
    "debug": "info",
}


def normalize_severity(value: Any, default: str = "error") -> str:
    if value is None:
        return default
    key = str(value).strip().lower()
    return _SEVERITY_ALIASES.get(key, default if key not in SEVERITIES else key)


@dataclass
class Diagnostic:
    severity: str = "error"
    code: str = ""
    message: str = ""
    file: Optional[str] = None
    line: Optional[int] = None
    column: Optional[int] = None

    def location(self) -> str:
        if not self.file:
            return "<compiler>" if not self.line else f"<compiler>:{self.line}:{self.column or 1}"
        if self.line is None:
            return self.file
        if self.column is None:
            return f"{self.file}:{self.line}"
        return f"{self.file}:{self.line}:{self.column}"

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "severity": self.severity,
            "code": self.code,
            "message": self.message,
        }
        if self.file is not None:
            out["file"] = self.file
        if self.line is not None:
            out["line"] = self.line
        if self.column is not None:
            out["column"] = self.column
        return out

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "Diagnostic":
        severity = normalize_severity(raw.get("severity", raw.get("level", raw.get("type"))))
        code = raw.get("code", raw.get("id", "")) or ""
        message = raw.get("message", raw.get("msg", raw.get("text", ""))) or ""
        file = raw.get("file", raw.get("path", raw.get("source")))
        line = raw.get("line", raw.get("lineNumber"))
        column = raw.get("column", raw.get("col", raw.get("columnNumber")))
        return cls(
            severity=severity,
            code=str(code),
            message=str(message),
            file=str(file) if file not in (None, "") else None,
            line=_optional_int(line),
            column=_optional_int(column),
        )

    def key(self) -> tuple[Any, ...]:
        return (
            self.severity,
            self.code,
            self.message,
            self.file,
            self.line,
            self.column,
        )


def _optional_int(value: Any) -> Optional[int]:
    if value is None or value == "":
        return None
    try:
        iv = int(value)
    except (TypeError, ValueError):
        return None
    return iv if iv > 0 else None


@dataclass
class LogEntry:
    level: str
    message: str
    timestamp: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return {"level": self.level, "message": self.message, "timestamp": self.timestamp}


def dedupe_diagnostics(items: list[Diagnostic]) -> list[Diagnostic]:
    seen: set[tuple[Any, ...]] = set()
    out: list[Diagnostic] = []
    for diag in items:
        key = diag.key()
        if key in seen:
            continue
        seen.add(key)
        out.append(diag)
    return out


# ---------------------------------------------------------------------------
# Options
# ---------------------------------------------------------------------------


def sanitize_model_name(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "-", (name or "").strip())
    cleaned = cleaned.strip("-")
    return cleaned[:96] or "qwan-model"


@dataclass
class CompileOptions:
    """Fully resolved options for one compile invocation."""

    input_spec: str
    source_path: Optional[Path]
    output_path: Path
    quantization: str = "fp32"
    alignment: int = 64
    model_name: str = "qwan-model"
    include_tokenizer: bool = True
    include_index: bool = True
    include_patterns: bool = True
    dataset_path: Optional[Path] = None
    tokenizer_path: Optional[Path] = None
    threads: int = 1
    verbose: int = 0
    transport: str = "auto"
    command: Optional[str] = None
    endpoint: Optional[str] = None
    timeout: float = 0.0
    transport_args: tuple[str, ...] = ()
    watch: bool = False
    debounce: float = 0.35
    poll_interval: float = 0.2
    manifest_override: Optional[Path] = None

    def bridge_options(self, source_path: Optional[Path] = None) -> dict[str, Any]:
        options: dict[str, Any] = {
            "modelName": self.model_name,
            "quantization": self.quantization,
            "alignment": self.alignment,
            "includeTokenizer": self.include_tokenizer,
            "includeIndex": self.include_index,
            "includePatterns": self.include_patterns,
            "outputPath": str(self.output_path),
            "threads": self.threads,
        }
        dataset = self.dataset_path
        if dataset is not None:
            options["datasetPath"] = str(dataset)
        if self.tokenizer_path is not None:
            options["tokenizerPath"] = str(self.tokenizer_path)
        return options


# ---------------------------------------------------------------------------
# Result / transport records
# ---------------------------------------------------------------------------


@dataclass
class SectionSummary:
    id: int
    kind: int
    name: str
    offset: int = 0
    size: int = 0
    count: int = 0
    alignment: int = 64
    crc32c: str = ""
    crc32: str = ""
    payload_version: int = 1
    flags: Optional[int] = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "id": self.id,
            "kind": self.kind,
            "name": self.name,
            "offset": self.offset,
            "size": self.size,
            "count": self.count,
            "alignment": self.alignment,
            "crc32c": self.crc32c,
            "crc32": self.crc32,
            "payloadVersion": self.payload_version,
        }
        if self.flags is not None:
            out["flags"] = self.flags
        return out

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "SectionSummary":
        return cls(
            id=_int_or(raw.get("id"), 0),
            kind=_int_or(raw.get("kind"), 0),
            name=str(raw.get("name", "")),
            offset=_int_or(raw.get("offset"), 0),
            size=_int_or(raw.get("size"), 0),
            count=_int_or(raw.get("count"), 0),
            alignment=_int_or(raw.get("alignment"), 64),
            crc32c=_hex_or_str(raw.get("crc32c", raw.get("crc32C"))),
            crc32=_hex_or_str(raw.get("crc32")),
            payload_version=_int_or(raw.get("payloadVersion", raw.get("payload_version")), 1),
            flags=_optional_int(raw.get("flags")),
        )


def _int_or(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _hex_or_str(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, int):
        return f"{value & 0xFFFFFFFF:08x}"
    return str(value)


@dataclass
class TransportOutcome:
    """What a transport returns after a compile attempt."""

    success: bool
    result: Optional[dict[str, Any]] = None
    diagnostics: list[Diagnostic] = field(default_factory=list)
    logs: list[LogEntry] = field(default_factory=list)
    error_code: str = ""
    error_message: str = ""
    canceled: bool = False
    exit_code: int = 0
    backend: str = ""
    stdout_lines: list[str] = field(default_factory=list)
    stderr_lines: list[str] = field(default_factory=list)


@dataclass
class StageUpdate:
    stage: Stage
    state: StageState
    fraction: float
    overall: float
    message: str = ""
    raw_stage: str = ""


@dataclass
class CompileResult:
    ok: bool
    exit_code: int
    input_spec: str
    output_path: str
    model_name: str
    quantization: str
    alignment: int
    duration_ms: float
    size: Optional[int] = None
    sections: list[SectionSummary] = field(default_factory=list)
    checksums: dict[str, Any] = field(default_factory=dict)
    manifest: Optional[dict[str, Any]] = None
    diagnostics: list[Diagnostic] = field(default_factory=list)
    logs: list[LogEntry] = field(default_factory=list)
    preview: bool = False
    backend: str = ""
    build_id: Optional[str] = None
    error: Optional[dict[str, str]] = None
    watch_iteration: int = 0
    changed_files: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "schema": "qwan.compile.result.v1",
            "ok": self.ok,
            "exitCode": int(self.exit_code),
            "input": self.input_spec,
            "output": self.output_path,
            "model": self.model_name,
            "quantization": self.quantization,
            "alignment": self.alignment,
            "durationMs": round(self.duration_ms, 3),
            "preview": self.preview,
            "backend": self.backend,
            "size": self.size,
            "sections": [s.to_dict() for s in self.sections],
            "checksums": self.checksums,
            "manifest": self.manifest,
            "diagnostics": [d.to_dict() for d in self.diagnostics],
            "error": self.error,
        }
        if self.build_id:
            payload["buildId"] = self.build_id
        if self.watch_iteration:
            payload["watch"] = {
                "iteration": self.watch_iteration,
                "changed": list(self.changed_files),
            }
        if self.logs:
            payload["logs"] = [entry.to_dict() for entry in self.logs]
        return payload


# ---------------------------------------------------------------------------
# Transport callback bundle
# ---------------------------------------------------------------------------


@dataclass
class TransportCallbacks:
    on_progress: Callable[[str, float, str], None] = lambda raw_stage, fraction, message: None
    on_diagnostic: Callable[[Diagnostic], None] = lambda diag: None
    on_log: Callable[[LogEntry], None] = lambda entry: None
