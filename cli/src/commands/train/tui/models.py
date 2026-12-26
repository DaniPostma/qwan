"""Data contracts for the QWAN training dashboard TUI.

These types are deliberately UI-agnostic. A17 (or any native trainer backend)
can construct ``TrainEvent`` objects, put them on a :class:`QueueFeed`, and let
the dashboard render live progress without depending on Textual internals.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple


class RunStatus(str, Enum):
    IDLE = "idle"
    RUNNING = "running"
    PAUSED = "paused"
    STOPPING = "stopping"
    STOPPED = "stopped"
    COMPLETED = "completed"
    FAILED = "failed"

    @property
    def active(self) -> bool:
        return self in (RunStatus.RUNNING, RunStatus.PAUSED)

    @property
    def terminal(self) -> bool:
        return self in (
            RunStatus.STOPPED,
            RunStatus.COMPLETED,
            RunStatus.FAILED,
        )


class LogLevel(str, Enum):
    DEBUG = "debug"
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"

    @classmethod
    def parse(cls, value: "str | LogLevel") -> "LogLevel":
        if isinstance(value, LogLevel):
            return value
        key = str(value).strip().lower()
        aliases = {
            "warn": cls.WARNING,
            "warning": cls.WARNING,
            "err": cls.ERROR,
            "error": cls.ERROR,
            "dbg": cls.DEBUG,
            "debug": cls.DEBUG,
            "info": cls.INFO,
            "inf": cls.INFO,
        }
        return aliases.get(key, cls.INFO)


LOG_LEVEL_ORDER = {
    LogLevel.DEBUG: 10,
    LogLevel.INFO: 20,
    LogLevel.WARNING: 30,
    LogLevel.ERROR: 40,
}


@dataclass(frozen=True)
class MetricPoint:
    """A single time-series observation."""

    step: int
    value: float
    timestamp: float = field(default_factory=time.time)
    epoch: Optional[float] = None
    split: Optional[str] = None


@dataclass(frozen=True)
class SeriesSpec:
    """Declarative metadata for one plotted series."""

    key: str
    label: str
    unit: str = ""
    color_token: str = "chart_loss"
    log_scale: bool = False
    min_value: Optional[float] = None
    max_value: Optional[float] = None


DEFAULT_SERIES: Tuple[SeriesSpec, ...] = (
    SeriesSpec("loss/train", "train loss", color_token="chart_loss"),
    SeriesSpec("loss/val", "val loss", color_token="chart_loss_val"),
    SeriesSpec("loss", "loss", color_token="chart_loss"),
    SeriesSpec("lr", "learning rate", color_token="chart_lr"),
    SeriesSpec("grad_norm", "grad norm", color_token="chart_grad"),
    SeriesSpec("tokens_per_sec", "tokens/s", unit="tok/s", color_token="accent"),
)

_SERIES_ALIASES: Dict[str, SeriesSpec] = {
    "train_loss": SeriesSpec("loss/train", "train loss", color_token="chart_loss"),
    "training_loss": SeriesSpec("loss/train", "train loss", color_token="chart_loss"),
    "loss_train": SeriesSpec("loss/train", "train loss", color_token="chart_loss"),
    "val_loss": SeriesSpec("loss/val", "val loss", color_token="chart_loss_val"),
    "validation_loss": SeriesSpec("loss/val", "val loss", color_token="chart_loss_val"),
    "loss_val": SeriesSpec("loss/val", "val loss", color_token="chart_loss_val"),
    "learning_rate": SeriesSpec("lr", "learning rate", color_token="chart_lr"),
    "grad_norm": SeriesSpec("grad_norm", "grad norm", color_token="chart_grad"),
    "gradnorm": SeriesSpec("grad_norm", "grad norm", color_token="chart_grad"),
    "token_rate": SeriesSpec("tokens_per_sec", "tokens/s", unit="tok/s", color_token="accent"),
    "throughput": SeriesSpec("tokens_per_sec", "tokens/s", unit="tok/s", color_token="accent"),
}


def normalize_metric_key(key: str) -> str:
    """Map common backend metric names onto dashboard series keys."""
    raw = str(key).strip()
    lowered = raw.lower().replace("-", "_").replace(" ", "_")
    alias = _SERIES_ALIASES.get(lowered)
    if alias is not None:
        return alias.key
    if lowered in ("loss/train", "loss/val", "lr", "grad_norm", "tokens_per_sec"):
        return lowered
    return raw


def default_series_spec(key: str) -> SeriesSpec:
    key = normalize_metric_key(key)
    for spec in DEFAULT_SERIES:
        if spec.key == key:
            return spec
    alias = _SERIES_ALIASES.get(key)
    if alias is not None:
        return alias
    lowered = key.lower()
    if lowered.endswith("loss") or "/loss" in lowered:
        return SeriesSpec(key, key, color_token="chart_loss")
    if lowered in ("lr", "learning_rate"):
        return SeriesSpec(key, key, color_token="chart_lr")
    if "grad" in lowered:
        return SeriesSpec(key, key, color_token="chart_grad")
    return SeriesSpec(key, key, color_token="accent")


@dataclass
class RunConfig:
    """Static run configuration displayed in the status panel."""

    run_name: str = "demo-tiny-lm"
    model_name: str = "qwan-tiny-64m"
    dataset: str = "qwan-demo-corpus"
    optimizer: str = "adamw"
    lr: float = 3e-4
    min_lr_ratio: float = 0.05
    weight_decay: float = 0.01
    batch_size: int = 8
    seq_len: int = 256
    max_steps: int = 1200
    epochs: int = 3
    device: str = "cpu"
    precision: str = "fp32"
    seed: int = 42
    grad_clip: float = 1.0
    warmup_ratio: float = 0.05
    output_dir: str = "checkpoints"

    @property
    def tokens_per_step(self) -> int:
        return max(1, int(self.batch_size) * int(self.seq_len))


@dataclass
class LayerMetric:
    """Per-layer training diagnostics."""

    layer: str
    loss: float = 0.0
    grad_norm: float = 0.0
    weight_norm: float = 0.0
    lr: float = 0.0
    updated_step: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "layer": self.layer,
            "loss": self.loss,
            "grad_norm": self.grad_norm,
            "weight_norm": self.weight_norm,
            "lr": self.lr,
            "updated_step": self.updated_step,
        }

    @classmethod
    def from_mapping(cls, payload: Mapping[str, Any]) -> "LayerMetric":
        return cls(
            layer=str(payload.get("layer") or payload.get("name") or "?"),
            loss=as_float(payload.get("loss"), 0.0),
            grad_norm=as_float(payload.get("grad_norm", payload.get("grad")), 0.0),
            weight_norm=as_float(payload.get("weight_norm", payload.get("weight")), 0.0),
            lr=as_float(payload.get("lr", payload.get("learning_rate")), 0.0),
            updated_step=as_int(payload.get("updated_step", payload.get("step")), 0),
        )


@dataclass
class CheckpointInfo:
    """A saved checkpoint shown in the timeline/list."""

    id: str
    step: int
    epoch: int = 0
    loss: Optional[float] = None
    path: str = ""
    kind: str = "step"
    size_bytes: int = 0
    created_at: float = field(default_factory=time.time)
    note: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "step": self.step,
            "epoch": self.epoch,
            "loss": self.loss,
            "path": self.path,
            "kind": self.kind,
            "size_bytes": self.size_bytes,
            "created_at": self.created_at,
            "note": self.note,
        }

    @classmethod
    def from_mapping(cls, payload: Mapping[str, Any]) -> "CheckpointInfo":
        step = as_int(payload.get("step"), 0)
        kind = str(payload.get("kind") or "step")
        cid = str(payload.get("id") or f"{kind}-{step:06d}")
        loss_raw = payload.get("loss")
        loss = as_float(loss_raw, 0.0) if loss_raw is not None else None
        return cls(
            id=cid,
            step=step,
            epoch=as_int(payload.get("epoch"), 0),
            loss=loss,
            path=str(payload.get("path") or ""),
            kind=kind,
            size_bytes=as_int(payload.get("size_bytes", payload.get("size")), 0),
            created_at=as_float(payload.get("created_at", payload.get("timestamp")), time.time()),
            note=str(payload.get("note") or ""),
        )


@dataclass(frozen=True)
class LogEntry:
    """One log line in the dashboard log stream."""

    timestamp: float
    level: LogLevel
    message: str
    source: str = "train"
    step: Optional[int] = None

    def matches(self, query: str, minimum_level: Optional[LogLevel] = None) -> bool:
        if minimum_level is not None and LOG_LEVEL_ORDER[self.level] < LOG_LEVEL_ORDER[minimum_level]:
            return False
        if not query:
            return True
        needle = query.lower()
        haystack = f"{self.source} {self.level.value} {self.message}"
        if self.step is not None:
            haystack += f" step={self.step}"
        return needle in haystack.lower()


@dataclass
class ThroughputStats:
    tokens_per_sec: float = 0.0
    samples_per_sec: float = 0.0
    total_tokens: int = 0
    total_samples: int = 0
    batches: int = 0
    seq_len: int = 0
    batch_size: int = 0
    peak_tokens_per_sec: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "tokens_per_sec": self.tokens_per_sec,
            "samples_per_sec": self.samples_per_sec,
            "total_tokens": self.total_tokens,
            "total_samples": self.total_samples,
            "batches": self.batches,
            "seq_len": self.seq_len,
            "batch_size": self.batch_size,
            "peak_tokens_per_sec": self.peak_tokens_per_sec,
        }


@dataclass
class RunState:
    """Mutable snapshot of the current training run."""

    config: RunConfig = field(default_factory=RunConfig)
    status: RunStatus = RunStatus.IDLE
    step: int = 0
    epoch: int = 1
    total_steps: int = 0
    total_epochs: int = 0
    loss: float = 0.0
    val_loss: Optional[float] = None
    best_loss: Optional[float] = None
    lr: float = 0.0
    grad_norm: float = 0.0
    elapsed: float = 0.0
    eta: Optional[float] = None
    tokens_seen: int = 0
    throughput: ThroughputStats = field(default_factory=ThroughputStats)
    last_checkpoint_id: Optional[str] = None
    error: Optional[str] = None
    started_at: Optional[float] = None
    updated_at: float = field(default_factory=time.time)

    def __post_init__(self) -> None:
        if not self.total_steps:
            self.total_steps = max(1, int(self.config.max_steps))
        if not self.total_epochs:
            self.total_epochs = max(1, int(self.config.epochs))
        if not self.throughput.seq_len:
            self.throughput.seq_len = int(self.config.seq_len)
        if not self.throughput.batch_size:
            self.throughput.batch_size = int(self.config.batch_size)
        if not self.lr:
            self.lr = float(self.config.lr)

    @property
    def progress(self) -> float:
        if self.total_steps <= 0:
            return 0.0
        return max(0.0, min(1.0, self.step / float(self.total_steps)))

    @property
    def epoch_progress(self) -> float:
        if self.total_epochs <= 0:
            return 0.0
        value = self.progress * self.total_epochs
        return max(0.0, min(1.0, value - math.floor(value) if value < self.total_epochs else 1.0))

    @property
    def steps_per_epoch(self) -> int:
        return max(1, int(math.ceil(self.total_steps / max(1, self.total_epochs))))

    def copy(self) -> "RunState":
        return replace(self, throughput=replace(self.throughput), config=replace(self.config))


@dataclass
class TrainEvent:
    """Event emitted by a training feed/backend and consumed by the store.

    ``kind`` is one of: ``metric``, ``layer``, ``log``, ``status``,
    ``checkpoint``, ``throughput``, ``progress``, ``config``, ``error``.
    """

    kind: str
    payload: Dict[str, Any] = field(default_factory=dict)
    timestamp: float = field(default_factory=time.time)

    @classmethod
    def metric(
        cls,
        key: str,
        value: float,
        *,
        step: Optional[int] = None,
        epoch: Optional[float] = None,
        timestamp: Optional[float] = None,
    ) -> "TrainEvent":
        payload: Dict[str, Any] = {"key": key, "value": value}
        if step is not None:
            payload["step"] = step
        if epoch is not None:
            payload["epoch"] = epoch
        return cls("metric", payload, timestamp if timestamp is not None else time.time())

    @classmethod
    def layer(cls, metric: "LayerMetric | Mapping[str, Any]", step: Optional[int] = None) -> "TrainEvent":
        payload = metric.to_dict() if isinstance(metric, LayerMetric) else dict(metric)
        if step is not None:
            payload.setdefault("updated_step", step)
        return cls("layer", payload)

    @classmethod
    def log(
        cls,
        message: str,
        level: "LogLevel | str" = LogLevel.INFO,
        *,
        source: str = "train",
        step: Optional[int] = None,
        timestamp: Optional[float] = None,
    ) -> "TrainEvent":
        payload: Dict[str, Any] = {
            "message": str(message),
            "level": LogLevel.parse(level).value,
            "source": source,
        }
        if step is not None:
            payload["step"] = step
        return cls("log", payload, timestamp if timestamp is not None else time.time())

    @classmethod
    def status(
        cls,
        status: "RunStatus | str",
        *,
        error: Optional[str] = None,
        **fields: Any,
    ) -> "TrainEvent":
        value = status.value if isinstance(status, RunStatus) else str(status).lower()
        payload: Dict[str, Any] = {"status": value, **fields}
        if error is not None:
            payload["error"] = error
        return cls("status", payload)

    @classmethod
    def checkpoint(cls, checkpoint: "CheckpointInfo | Mapping[str, Any]") -> "TrainEvent":
        payload = checkpoint.to_dict() if isinstance(checkpoint, CheckpointInfo) else dict(checkpoint)
        return cls("checkpoint", payload)

    @classmethod
    def throughput(cls, stats: "ThroughputStats | Mapping[str, Any]") -> "TrainEvent":
        payload = stats.to_dict() if isinstance(stats, ThroughputStats) else dict(stats)
        return cls("throughput", payload)

    @classmethod
    def progress(cls, **fields: Any) -> "TrainEvent":
        return cls("progress", dict(fields))

    @classmethod
    def config(cls, config: "RunConfig | Mapping[str, Any]") -> "TrainEvent":
        payload = config.__dict__.copy() if isinstance(config, RunConfig) else dict(config)
        return cls("config", payload)

    @classmethod
    def error(cls, message: str, *, fatal: bool = True) -> "TrainEvent":
        return cls("error", {"message": str(message), "fatal": bool(fatal)})


def as_float(value: Any, default: float = 0.0) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return default
    if math.isnan(result) or math.isinf(result):
        return default
    return result


def as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        try:
            return int(float(value))
        except (TypeError, ValueError):
            return default


def coerce_config(config: "RunConfig | Mapping[str, Any] | None") -> RunConfig:
    """Build a :class:`RunConfig` from a mapping, config object, or ``None``."""
    if config is None:
        return RunConfig()
    if isinstance(config, RunConfig):
        return config
    if isinstance(config, Mapping):
        base = RunConfig()
        data = base.__dict__.copy()
        for key, value in config.items():
            if key in data:
                current = data[key]
                if isinstance(current, bool):
                    data[key] = bool(value)
                elif isinstance(current, int):
                    data[key] = as_int(value, int(current))
                elif isinstance(current, float):
                    data[key] = as_float(value, float(current))
                else:
                    data[key] = str(value)
        return RunConfig(**data)
    # Loose attribute bag (e.g. CLI args namespace).
    base = RunConfig()
    data = base.__dict__.copy()
    for key in list(data):
        if hasattr(config, key):
            value = getattr(config, key)
            current = data[key]
            if isinstance(current, int):
                data[key] = as_int(value, int(current))
            elif isinstance(current, float):
                data[key] = as_float(value, float(current))
            elif isinstance(current, str):
                data[key] = str(value)
            else:
                data[key] = value
    return RunConfig(**data)


# ---------------------------------------------------------------------------
# Formatting helpers (shared by widgets, palette, and fallbacks)
# ---------------------------------------------------------------------------


def fmt_int(value: Optional[float]) -> str:
    if value is None:
        return "—"
    try:
        return f"{int(round(float(value))):,}"
    except (TypeError, ValueError, OverflowError):
        return "—"


def fmt_bytes(value: Optional[float]) -> str:
    if value is None or value < 0:
        return "—"
    size = float(value)
    units = ("B", "KB", "MB", "GB", "TB")
    index = 0
    while size >= 1024.0 and index < len(units) - 1:
        size /= 1024.0
        index += 1
    if index == 0:
        return f"{int(size)} B"
    return f"{size:.1f} {units[index]}"


def fmt_float(value: Optional[float], digits: int = 4) -> str:
    if value is None:
        return "—"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "—"
    if math.isnan(number) or math.isinf(number):
        return "—"
    magnitude = abs(number)
    if magnitude != 0.0 and (magnitude < 10 ** (-digits) or magnitude >= 1_000_000):
        return f"{number:.3e}"
    return f"{number:.{digits}f}"


def fmt_sci(value: Optional[float], digits: int = 2) -> str:
    if value is None:
        return "—"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "—"
    if math.isnan(number) or math.isinf(number):
        return "—"
    if number == 0:
        return "0"
    return f"{number:.{digits}e}"


def fmt_lr(value: Optional[float]) -> str:
    if value is None:
        return "—"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "—"
    if math.isnan(number) or math.isinf(number):
        return "—"
    if number == 0:
        return "0"
    return f"{number:.3e}"


def fmt_percent(value: Optional[float], digits: int = 1) -> str:
    if value is None:
        return "—"
    try:
        return f"{float(value) * 100.0:.{digits}f}%"
    except (TypeError, ValueError):
        return "—"


def fmt_duration(seconds: Optional[float]) -> str:
    if seconds is None:
        return "—"
    try:
        total = float(seconds)
    except (TypeError, ValueError):
        return "—"
    if math.isnan(total) or math.isinf(total) or total < 0:
        return "—"
    total_int = int(round(total))
    hours, rem = divmod(total_int, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}h {minutes:02d}m {secs:02d}s"
    if minutes:
        return f"{minutes}m {secs:02d}s"
    return f"{secs}s"


def fmt_clock(timestamp: Optional[float] = None) -> str:
    import datetime as _dt

    if timestamp is None:
        timestamp = time.time()
    return _dt.datetime.fromtimestamp(timestamp).strftime("%H:%M:%S")


def fmt_timestamp(timestamp: float, *, with_date: bool = False) -> str:
    import datetime as _dt

    dt = _dt.datetime.fromtimestamp(timestamp)
    return dt.strftime("%Y-%m-%d %H:%M:%S" if with_date else "%H:%M:%S")


def fmt_axis(value: float) -> str:
    if value == 0:
        return "0"
    magnitude = abs(value)
    if magnitude >= 100_000 or magnitude < 0.001:
        return f"{value:.1e}"
    if magnitude >= 100:
        return f"{value:.0f}"
    if magnitude >= 10:
        return f"{value:.1f}"
    return f"{value:.3f}".rstrip("0").rstrip(".")


def fmt_step(step: int, total: Optional[int] = None) -> str:
    if total:
        return f"{fmt_int(step)}/{fmt_int(total)}"
    return fmt_int(step)


def truncate(text: str, width: int, ellipsis: str = "…") -> str:
    if width <= 0:
        return ""
    if len(text) <= width:
        return text
    if width <= len(ellipsis):
        return text[:width]
    return text[: width - len(ellipsis)] + ellipsis


def pad_text(text: str, width: int, align: str = "left") -> str:
    if width <= 0:
        return ""
    clipped = truncate(text, width)
    if align == "right":
        return clipped.rjust(width)
    if align == "center":
        return clipped.center(width)
    return clipped.ljust(width)


def iter_chunks(items: Sequence[Any], size: int) -> Iterable[Sequence[Any]]:
    if size <= 0:
        return
    for index in range(0, len(items), size):
        yield items[index : index + size]


__all__ = [
    "RunStatus",
    "LogLevel",
    "LOG_LEVEL_ORDER",
    "MetricPoint",
    "SeriesSpec",
    "DEFAULT_SERIES",
    "normalize_metric_key",
    "default_series_spec",
    "RunConfig",
    "LayerMetric",
    "CheckpointInfo",
    "LogEntry",
    "ThroughputStats",
    "RunState",
    "TrainEvent",
    "as_float",
    "as_int",
    "coerce_config",
    "fmt_int",
    "fmt_bytes",
    "fmt_float",
    "fmt_sci",
    "fmt_lr",
    "fmt_percent",
    "fmt_duration",
    "fmt_clock",
    "fmt_timestamp",
    "fmt_axis",
    "fmt_step",
    "truncate",
    "pad_text",
    "iter_chunks",
]
