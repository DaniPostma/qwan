"""Data contracts for the QWAN Studio training dashboard.

Pure Python dataclasses with no Textual/Rich imports, so the training state
model can be driven from a standalone dashboard, the studio command shell, or
an automated trainer callback without booting the TUI.

Mirrors the Run 1 Studio training view contracts (``studio/src/views/train``)
with snake_case Python field names and JSON (de)serialisation helpers.
"""

from __future__ import annotations

import math
import time
from dataclasses import asdict, dataclass, field, fields
from typing import Any, Mapping

RUN_STATUSES: tuple[str, ...] = (
    "queued",
    "running",
    "paused",
    "completed",
    "failed",
    "stopped",
)

TERMINAL_STATUSES = frozenset({"completed", "failed", "stopped"})
ACTIVE_STATUSES = frozenset({"queued", "running", "paused"})

METRIC_KINDS: tuple[str, ...] = (
    "loss",
    "lr",
    "grad_norm",
    "tokens_per_sec",
    "accuracy",
    "custom",
)

CHECKPOINT_KINDS: tuple[str, ...] = ("step", "epoch", "best", "final")
LOG_LEVELS: tuple[str, ...] = ("debug", "info", "warn", "error")

STATUS_LABELS: dict[str, str] = {
    "queued": "Queued",
    "running": "Running",
    "paused": "Paused",
    "completed": "Completed",
    "failed": "Failed",
    "stopped": "Stopped",
}

METRIC_LABELS: dict[str, str] = {
    "loss": "Loss",
    "lr": "Learning rate",
    "grad_norm": "Grad norm",
    "tokens_per_sec": "Tokens / s",
    "accuracy": "Accuracy",
    "custom": "Metric",
}

SERIES_COLORS: dict[str, str] = {
    "loss:train": "bright_cyan",
    "loss:val": "yellow",
    "lr": "bright_blue",
    "grad_norm": "magenta",
    "tokens_per_sec": "bright_magenta",
    "accuracy": "bright_green",
    "custom": "white",
}


def is_run_status(value: Any) -> bool:
    return isinstance(value, str) and value in RUN_STATUSES


def normalize_status(value: Any) -> str | None:
    """Coerce common trainer status spellings to a canonical run status."""
    if not isinstance(value, str):
        return None
    key = value.strip().lower().replace(" ", "_").replace("-", "_")
    aliases = {
        "done": "completed",
        "finished": "completed",
        "complete": "completed",
        "success": "completed",
        "succeeded": "completed",
        "error": "failed",
        "errored": "failed",
        "crashed": "failed",
        "cancelled": "stopped",
        "canceled": "stopped",
        "aborted": "stopped",
        "halted": "stopped",
        "idle": "queued",
        "pending": "queued",
        "ready": "queued",
        "active": "running",
        "in_progress": "running",
        "hold": "paused",
        "held": "paused",
    }
    if key in RUN_STATUSES:
        return key
    return aliases.get(key)


def normalize_metric_kind(value: Any) -> str | None:
    """Coerce common trainer metric names to a canonical metric kind."""
    if not isinstance(value, str):
        return None
    key = value.strip().lower().replace("-", "_").replace(" ", "_").replace("/", "_")
    aliases = {
        "train_loss": "loss",
        "training_loss": "loss",
        "val_loss": "loss",
        "validation_loss": "loss",
        "learning_rate": "lr",
        "learningrate": "lr",
        "grad": "grad_norm",
        "gradnorm": "grad_norm",
        "gradient_norm": "grad_norm",
        "gradientnorm": "grad_norm",
        "gnorm": "grad_norm",
        "tokens_per_second": "tokens_per_sec",
        "tokens_sec": "tokens_per_sec",
        "tokens/sec": "tokens_per_sec",
        "tokens_s": "tokens_per_sec",
        "tok_s": "tokens_per_sec",
        "throughput": "tokens_per_sec",
        "acc": "accuracy",
        "val_acc": "accuracy",
    }
    if key in METRIC_KINDS:
        return key
    return aliases.get(key)


def is_terminal_status(status: str) -> bool:
    return status in TERMINAL_STATUSES


def is_active_status(status: str) -> bool:
    return status in ACTIVE_STATUSES


def _finite_or_none(value: Any) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(number) or math.isinf(number):
        return None
    return number


@dataclass
class TrainConfig:
    model: str = "qwan-tiny"
    dataset: str = "qwan-corpus-v2"
    optimizer: str = "adamw"
    learning_rate: float = 3.0e-3
    min_learning_rate: float = 1.0e-4
    batch_size: int = 32
    seq_len: int = 512
    total_steps: int = 2000
    total_epochs: int = 4
    warmup_steps: int = 100
    weight_decay: float = 0.01
    grad_clip: float = 1.0
    seed: int = 1337
    precision: str = "f32"
    lora_rank: int | None = None
    lora_alpha: float | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> "TrainConfig":
        if not data:
            return cls()
        known = {f.name for f in fields(cls)}
        normalized: dict[str, Any] = {}
        for key, value in data.items():
            name = _snake(key)
            aliases = {
                "learningrate": "learning_rate",
                "minlearningrate": "min_learning_rate",
                "batchsize": "batch_size",
                "seqlen": "seq_len",
                "totalsteps": "total_steps",
                "totalepochs": "total_epochs",
                "warmupsteps": "warmup_steps",
                "weightdecay": "weight_decay",
                "gradclip": "grad_clip",
            }
            target = aliases.get(name, name)
            if target in known and target != "extra":
                normalized[target] = value
            elif target not in ("to_dict",):
                normalized.setdefault("extra", {})[str(key)] = value
        if "lora" in data and isinstance(data["lora"], Mapping):
            normalized.setdefault("lora_rank", data["lora"].get("rank"))
            normalized.setdefault("lora_alpha", data["lora"].get("alpha"))
        # Coerce numeric fields defensively.
        for numeric, caster in (
            ("learning_rate", float),
            ("min_learning_rate", float),
            ("batch_size", int),
            ("seq_len", int),
            ("total_steps", int),
            ("total_epochs", int),
            ("warmup_steps", int),
            ("weight_decay", float),
            ("grad_clip", float),
            ("seed", int),
        ):
            if numeric in normalized and normalized[numeric] is not None:
                try:
                    normalized[numeric] = caster(normalized[numeric])
                except (TypeError, ValueError):
                    normalized.pop(numeric, None)
        return cls(**normalized)


def _snake(name: str) -> str:
    out: list[str] = []
    for index, char in enumerate(str(name)):
        if char in ("-", " "):
            out.append("_")
        elif char.isupper() and index > 0 and out and out[-1] != "_":
            out.append("_")
            out.append(char.lower())
        else:
            out.append(char.lower())
    return "".join(out)


@dataclass
class MetricPoint:
    step: int
    epoch: int
    value: float
    timestamp: int | None = None
    split: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "step": self.step,
            "epoch": self.epoch,
            "value": _json_number(self.value),
            "timestamp": self.timestamp,
            "split": self.split,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "MetricPoint":
        return cls(
            step=int(data.get("step", 0)),
            epoch=int(data.get("epoch", 0)),
            value=_to_float(data.get("value")),
            timestamp=_opt_int(data.get("timestamp")),
            split=data.get("split"),
        )


def _json_number(value: float) -> float | None:
    if isinstance(value, (int, float)) and math.isfinite(float(value)):
        return float(value)
    return None


def _to_float(value: Any) -> float:
    if value is None:
        return float("nan")
    try:
        number = float(value)
    except (TypeError, ValueError):
        return float("nan")
    return number


def _opt_int(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


@dataclass
class MetricSeries:
    id: str
    label: str
    kind: str
    split: str | None = None
    color: str | None = None
    points: list[MetricPoint] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "kind": self.kind,
            "split": self.split,
            "color": self.color,
            "points": [p.to_dict() for p in self.points],
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "MetricSeries":
        return cls(
            id=str(data.get("id", "")),
            label=str(data.get("label", "")),
            kind=str(data.get("kind", "custom")),
            split=data.get("split"),
            color=data.get("color"),
            points=[MetricPoint.from_dict(p) for p in data.get("points", []) if isinstance(p, Mapping)],
        )


@dataclass
class RunSummary:
    current_step: int = 0
    total_steps: int = 0
    epoch: int = 0
    total_epochs: int = 0
    loss: float | None = None
    best_loss: float | None = None
    best_step: int | None = None
    learning_rate: float | None = None
    grad_norm: float | None = None
    tokens_per_sec: float | None = None
    tokens_seen: int = 0
    elapsed_ms: int = 0
    eta_ms: int | None = None
    progress: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        for key in ("loss", "best_loss", "learning_rate", "grad_norm", "tokens_per_sec"):
            data[key] = _json_number(data[key]) if data[key] is not None else None
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "RunSummary":
        return cls(
            current_step=int(data.get("current_step", 0)),
            total_steps=int(data.get("total_steps", 0)),
            epoch=int(data.get("epoch", 0)),
            total_epochs=int(data.get("total_epochs", 0)),
            loss=_finite_or_none(data.get("loss")),
            best_loss=_finite_or_none(data.get("best_loss")),
            best_step=_opt_int(data.get("best_step")),
            learning_rate=_finite_or_none(data.get("learning_rate")),
            grad_norm=_finite_or_none(data.get("grad_norm")),
            tokens_per_sec=_finite_or_none(data.get("tokens_per_sec")),
            tokens_seen=int(data.get("tokens_seen", 0) or 0),
            elapsed_ms=int(data.get("elapsed_ms", 0) or 0),
            eta_ms=_opt_int(data.get("eta_ms")),
            progress=float(data.get("progress", 0.0) or 0.0),
        )


@dataclass
class CheckpointInfo:
    id: str
    run_id: str
    kind: str = "step"
    step: int = 0
    epoch: int = 0
    train_loss: float | None = None
    val_loss: float | None = None
    learning_rate: float | None = None
    tokens_seen: int = 0
    size_bytes: int = 0
    created_at: int = 0
    path: str = ""
    tags: list[str] = field(default_factory=list)
    handle: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        for key in ("train_loss", "val_loss", "learning_rate"):
            data[key] = _json_number(data[key]) if data[key] is not None else None
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "CheckpointInfo":
        return cls(
            id=str(data.get("id", "")),
            run_id=str(data.get("run_id", data.get("runId", ""))),
            kind=str(data.get("kind", "step")),
            step=int(data.get("step", 0)),
            epoch=int(data.get("epoch", 0)),
            train_loss=_finite_or_none(data.get("train_loss", data.get("trainLoss"))),
            val_loss=_finite_or_none(data.get("val_loss", data.get("valLoss"))),
            learning_rate=_finite_or_none(data.get("learning_rate", data.get("learningRate"))),
            tokens_seen=int(data.get("tokens_seen", data.get("tokensSeen", 0)) or 0),
            size_bytes=int(data.get("size_bytes", data.get("sizeBytes", 0)) or 0),
            created_at=int(data.get("created_at", data.get("createdAt", 0)) or 0),
            path=str(data.get("path", "")),
            tags=[str(t) for t in data.get("tags", []) or []],
            handle=data.get("handle"),
            metadata=dict(data.get("metadata", {}) or {}),
        )


@dataclass
class LogEntry:
    timestamp: int
    level: str
    message: str
    run_id: str = ""
    step: int | None = None
    epoch: int | None = None
    source: str = "trainer"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "LogEntry":
        level = str(data.get("level", "info")).lower()
        if level in ("warning", "warn"):
            level = "warn"
        elif level in ("err", "fatal", "critical"):
            level = "error"
        elif level not in LOG_LEVELS:
            level = "info"
        return cls(
            timestamp=int(data.get("timestamp", 0) or 0),
            level=level,
            message=str(data.get("message", "")),
            run_id=str(data.get("run_id", data.get("runId", "")) or ""),
            step=_opt_int(data.get("step")),
            epoch=_opt_int(data.get("epoch")),
            source=str(data.get("source", "trainer")),
        )


@dataclass
class TrainRunState:
    id: str
    name: str
    description: str = ""
    status: str = "queued"
    config: TrainConfig = field(default_factory=TrainConfig)
    summary: RunSummary = field(default_factory=RunSummary)
    series: list[MetricSeries] = field(default_factory=list)
    checkpoints: list[CheckpointInfo] = field(default_factory=list)
    selected_checkpoint_id: str | None = None
    compare_checkpoint_ids: list[str] = field(default_factory=list)
    started_at: int = 0
    updated_at: int = 0
    error: str | None = None
    is_demo: bool = False
    source: str = "demo"
    logs: list[LogEntry] = field(default_factory=list)
    sparkline: list[float] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "status": self.status,
            "config": self.config.to_dict(),
            "summary": self.summary.to_dict(),
            "series": [s.to_dict() for s in self.series],
            "checkpoints": [c.to_dict() for c in self.checkpoints],
            "selected_checkpoint_id": self.selected_checkpoint_id,
            "compare_checkpoint_ids": list(self.compare_checkpoint_ids),
            "started_at": self.started_at,
            "updated_at": self.updated_at,
            "error": self.error,
            "is_demo": self.is_demo,
            "source": self.source,
            "logs": [entry.to_dict() for entry in self.logs],
            "sparkline": [_json_number(v) if math.isfinite(v) else None for v in self.sparkline],
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "TrainRunState":
        return cls(
            id=str(data.get("id", "")),
            name=str(data.get("name", data.get("id", "run"))),
            description=str(data.get("description", "")),
            status=normalize_status(data.get("status")) or "queued",
            config=TrainConfig.from_dict(data.get("config")),
            summary=RunSummary.from_dict(data.get("summary", {})),
            series=[MetricSeries.from_dict(s) for s in data.get("series", []) if isinstance(s, Mapping)],
            checkpoints=[CheckpointInfo.from_dict(c) for c in data.get("checkpoints", []) if isinstance(c, Mapping)],
            selected_checkpoint_id=data.get("selected_checkpoint_id"),
            compare_checkpoint_ids=[str(c) for c in data.get("compare_checkpoint_ids", []) or []],
            started_at=int(data.get("started_at", 0) or 0),
            updated_at=int(data.get("updated_at", 0) or 0),
            error=data.get("error"),
            is_demo=bool(data.get("is_demo", False)),
            source=str(data.get("source", "import")),
            logs=[LogEntry.from_dict(e) for e in data.get("logs", []) if isinstance(e, Mapping)],
            sparkline=[_to_float(v) for v in data.get("sparkline", []) or []],
        )

    # -- convenience accessors ------------------------------------------------

    def series_for(self, kind: str, split: str | None = None) -> MetricSeries | None:
        for series in self.series:
            if series.kind == kind and (series.split or None) == (split or None):
                return series
        return None

    def checkpoint_by_id(self, checkpoint_id: str | None) -> CheckpointInfo | None:
        if not checkpoint_id:
            return None
        for checkpoint in self.checkpoints:
            if checkpoint.id == checkpoint_id:
                return checkpoint
        return None

    def selected_checkpoint(self) -> CheckpointInfo | None:
        return self.checkpoint_by_id(self.selected_checkpoint_id)


@dataclass
class TrainStoreState:
    runs: list[TrainRunState] = field(default_factory=list)
    selected_run_id: str | None = None
    demo_mode: bool = True
    bridge_connected: bool = False
    notice: str | None = None
    revision: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "runs": [r.to_dict() for r in self.runs],
            "selected_run_id": self.selected_run_id,
            "demo_mode": self.demo_mode,
            "bridge_connected": self.bridge_connected,
            "notice": self.notice,
            "revision": self.revision,
        }

    def run_by_id(self, run_id: str | None) -> TrainRunState | None:
        if not run_id:
            return None
        for run in self.runs:
            if run.id == run_id:
                return run
        return None


def now_ms() -> int:
    return int(time.time() * 1000)


def empty_summary() -> RunSummary:
    return RunSummary()


def series_color(kind: str, split: str | None = None) -> str:
    key = f"{kind}:{split}" if split else kind
    return SERIES_COLORS.get(key, SERIES_COLORS.get(kind, "bright_cyan"))


def checkpoint_delta(a: CheckpointInfo, b: CheckpointInfo) -> dict[str, Any]:
    """Compute b - a deltas plus per-token sensitivity hints for two checkpoints."""
    def diff(x: Any, y: Any) -> float | None:
        if x is None or y is None:
            return None
        try:
            return float(y) - float(x)
        except (TypeError, ValueError):
            return None

    return {
        "a": a.id,
        "b": b.id,
        "step_delta": b.step - a.step,
        "epoch_delta": b.epoch - a.epoch,
        "train_loss_delta": diff(a.train_loss, b.train_loss),
        "val_loss_delta": diff(a.val_loss, b.val_loss),
        "learning_rate_delta": diff(a.learning_rate, b.learning_rate),
        "tokens_seen_delta": b.tokens_seen - a.tokens_seen,
        "size_bytes_delta": b.size_bytes - a.size_bytes,
    }
