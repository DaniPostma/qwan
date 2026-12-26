"""Observable run state and event ingestion for the training dashboard."""

from __future__ import annotations

import threading
import time
from collections import deque
from typing import Callable, Deque, Dict, List, Optional, Sequence

from .models import (
    CheckpointInfo,
    LayerMetric,
    LogEntry,
    LogLevel,
    RunConfig,
    RunState,
    RunStatus,
    ThroughputStats,
    TrainEvent,
    as_float,
    as_int,
    coerce_config,
    normalize_metric_key,
)
from .series import SeriesStore


class TrainStore:
    """Holds the dashboard's run state, metrics, layers, checkpoints and logs.

    Listeners are notified after each mutation batch. Textual widgets normally
    poll the store on the app timer, but native integrations can also subscribe
    for programmatic updates.
    """

    def __init__(
        self,
        run: Optional[RunState] = None,
        series: Optional[SeriesStore] = None,
        *,
        is_demo: bool = False,
        max_logs: int = 4000,
        max_checkpoints: int = 500,
    ) -> None:
        self.run = run.copy() if run is not None else RunState()
        self.series = series if series is not None else SeriesStore()
        for spec in self.series.specs():
            self.series.register(spec)
        self.is_demo = bool(is_demo)
        self.layers: Dict[str, LayerMetric] = {}
        self.checkpoints: List[CheckpointInfo] = []
        self.logs: Deque[LogEntry] = deque(maxlen=max(100, int(max_logs)))
        self.max_checkpoints = max(10, int(max_checkpoints))
        self.revision = 0
        self._lock = threading.RLock()
        self._listeners: List[Callable[["TrainStore"], None]] = []

    # -- subscriptions ----------------------------------------------------
    def subscribe(self, listener: Callable[["TrainStore"], None]) -> Callable[[], None]:
        with self._lock:
            self._listeners.append(listener)

        def _unsubscribe() -> None:
            with self._lock:
                if listener in self._listeners:
                    self._listeners.remove(listener)

        return _unsubscribe

    def _notify(self) -> None:
        with self._lock:
            listeners = list(self._listeners)
        for listener in listeners:
            try:
                listener(self)
            except Exception:
                # A broken observer must never take down the training UI.
                continue

    def touch(self) -> None:
        with self._lock:
            self.revision += 1
            self.run.updated_at = time.time()
        self._notify()

    # -- direct mutators --------------------------------------------------
    def set_status(
        self,
        status: "RunStatus | str",
        *,
        error: Optional[str] = None,
        **fields: object,
    ) -> None:
        value = status if isinstance(status, RunStatus) else RunStatus(str(status).lower())
        with self._lock:
            self.run.status = value
            if error is not None:
                self.run.error = error
            elif value != RunStatus.FAILED and "error" not in fields:
                if value in (RunStatus.RUNNING, RunStatus.COMPLETED):
                    self.run.error = None
            for key, item in fields.items():
                if hasattr(self.run, key):
                    setattr(self.run, key, item)
            if value == RunStatus.RUNNING and self.run.started_at is None:
                self.run.started_at = time.time()
            if value.terminal:
                self.run.eta = 0.0
            self.revision += 1
            self.run.updated_at = time.time()
        self._notify()

    def add_metric(
        self,
        key: str,
        value: float,
        *,
        step: Optional[int] = None,
        epoch: Optional[float] = None,
        timestamp: Optional[float] = None,
    ) -> None:
        normalized = normalize_metric_key(key)
        with self._lock:
            point = self.series.append(
                normalized,
                as_float(value),
                step=step,
                epoch=epoch,
                timestamp=timestamp,
            )
            if normalized in ("loss/train", "loss"):
                self.run.loss = point.value
                if self.run.best_loss is None or point.value < self.run.best_loss:
                    self.run.best_loss = point.value
            elif normalized == "loss/val":
                self.run.val_loss = point.value
            elif normalized == "lr":
                self.run.lr = point.value
            elif normalized == "grad_norm":
                self.run.grad_norm = point.value
            if step is not None and step > self.run.step:
                self.run.step = int(step)
            if point.epoch is not None:
                self.run.epoch = max(1, min(self.run.total_epochs, int(point.epoch) + 1))
            self.revision += 1
            self.run.updated_at = time.time()
        self._notify()

    def update_layer(self, metric: LayerMetric) -> None:
        with self._lock:
            self.layers[metric.layer] = metric
            self.revision += 1
            self.run.updated_at = time.time()
        self._notify()

    def add_checkpoint(self, checkpoint: CheckpointInfo) -> None:
        with self._lock:
            replaced = False
            for index, existing in enumerate(self.checkpoints):
                if existing.id == checkpoint.id:
                    self.checkpoints[index] = checkpoint
                    replaced = True
                    break
            if not replaced:
                self.checkpoints.append(checkpoint)
            self.checkpoints.sort(key=lambda item: (item.step, item.created_at))
            if len(self.checkpoints) > self.max_checkpoints:
                self.checkpoints = self.checkpoints[-self.max_checkpoints :]
            self.run.last_checkpoint_id = checkpoint.id
            self.revision += 1
            self.run.updated_at = time.time()
        self._notify()

    def add_log(
        self,
        message: str,
        level: "LogLevel | str" = LogLevel.INFO,
        *,
        source: str = "train",
        step: Optional[int] = None,
        timestamp: Optional[float] = None,
    ) -> LogEntry:
        entry = LogEntry(
            timestamp=float(timestamp) if timestamp is not None else time.time(),
            level=LogLevel.parse(level),
            message=str(message),
            source=str(source),
            step=step,
        )
        with self._lock:
            self.logs.append(entry)
            self.revision += 1
            self.run.updated_at = time.time()
        self._notify()
        return entry

    def update_throughput(self, stats: ThroughputStats) -> None:
        with self._lock:
            previous_peak = self.run.throughput.peak_tokens_per_sec
            stats.peak_tokens_per_sec = max(previous_peak, stats.tokens_per_sec)
            self.run.throughput = stats
            if stats.total_tokens > self.run.tokens_seen:
                self.run.tokens_seen = int(stats.total_tokens)
            self.revision += 1
            self.run.updated_at = time.time()
        self._notify()

    def update_progress(self, **fields: object) -> None:
        with self._lock:
            for key, value in fields.items():
                if not hasattr(self.run, key):
                    continue
                if key in ("step", "epoch", "total_steps", "total_epochs", "tokens_seen"):
                    setattr(self.run, key, as_int(value, int(getattr(self.run, key))))
                elif key in ("elapsed",):
                    setattr(self.run, key, max(0.0, as_float(value)))
                elif key == "eta":
                    setattr(self.run, key, None if value is None else max(0.0, as_float(value)))
                elif key == "progress":
                    total = max(1, int(self.run.total_steps))
                    self.run.step = max(0, min(total, int(round(as_float(value) * total))))
                else:
                    setattr(self.run, key, value)
            self.revision += 1
            self.run.updated_at = time.time()
        self._notify()

    def update_config(self, config: "RunConfig | Dict[str, object]") -> None:
        with self._lock:
            if isinstance(config, RunConfig):
                self.run.config = config
            elif isinstance(config, dict):
                merged = self.run.config.__dict__.copy()
                merged.update({k: v for k, v in config.items() if k in merged})
                self.run.config = coerce_config(merged)
            if not self.run.total_steps:
                self.run.total_steps = max(1, self.run.config.max_steps)
            if not self.run.total_epochs:
                self.run.total_epochs = max(1, self.run.config.epochs)
            self.revision += 1
            self.run.updated_at = time.time()
        self._notify()

    # -- event ingestion --------------------------------------------------
    def apply_event(self, event: TrainEvent) -> None:
        """Apply one event from any feed and notify listeners once."""
        kind = str(event.kind).strip().lower()
        payload = event.payload or {}
        notify = True
        with self._lock:
            if kind == "metric":
                key = normalize_metric_key(str(payload.get("key", "")))
                if not key:
                    notify = False
                else:
                    point = self.series.append(
                        key,
                        as_float(payload.get("value", payload.get("loss", 0.0))),
                        step=as_int(payload["step"], self.run.step) if "step" in payload else None,
                        epoch=as_float(payload["epoch"]) if payload.get("epoch") is not None else None,
                        timestamp=event.timestamp,
                        split=payload.get("split") if isinstance(payload.get("split"), str) else None,
                    )
                    if key in ("loss/train", "loss"):
                        self.run.loss = point.value
                        if self.run.best_loss is None or point.value < self.run.best_loss:
                            self.run.best_loss = point.value
                    elif key == "loss/val":
                        self.run.val_loss = point.value
                    elif key == "lr":
                        self.run.lr = point.value
                    elif key == "grad_norm":
                        self.run.grad_norm = point.value
                    if "step" in payload:
                        step = as_int(payload.get("step"), self.run.step)
                        if step > self.run.step:
                            self.run.step = step
                    if point.epoch is not None:
                        total_epochs = max(1, self.run.total_epochs)
                        epoch_index = int(point.epoch)
                        self.run.epoch = max(1, min(total_epochs, epoch_index + 1))
            elif kind == "layer":
                metric = LayerMetric.from_mapping(payload)
                if not metric.updated_step:
                    metric.updated_step = self.run.step
                self.layers[metric.layer] = metric
            elif kind == "log":
                entry = LogEntry(
                    timestamp=event.timestamp,
                    level=LogLevel.parse(payload.get("level", "info")),
                    message=str(payload.get("message", "")),
                    source=str(payload.get("source", "train")),
                    step=as_int(payload["step"], self.run.step) if payload.get("step") is not None else None,
                )
                self.logs.append(entry)
            elif kind == "status":
                raw = payload.get("status", payload.get("state", ""))
                try:
                    status = raw if isinstance(raw, RunStatus) else RunStatus(str(raw).lower())
                except ValueError:
                    status = RunStatus.RUNNING
                self.run.status = status
                if status == RunStatus.RUNNING and self.run.started_at is None:
                    self.run.started_at = event.timestamp
                if status == RunStatus.FAILED:
                    self.run.error = str(payload.get("error") or self.run.error or "training failed")
                elif status in (RunStatus.RUNNING, RunStatus.COMPLETED):
                    self.run.error = None
                if status.terminal:
                    self.run.eta = 0.0
                for key in (
                    "step",
                    "epoch",
                    "total_steps",
                    "total_epochs",
                    "loss",
                    "val_loss",
                    "best_loss",
                    "lr",
                    "grad_norm",
                    "elapsed",
                    "eta",
                    "tokens_seen",
                    "error",
                ):
                    if key in payload and payload[key] is not None:
                        if key == "eta":
                            self.run.eta = as_float(payload[key])
                        elif key in ("step", "epoch", "total_steps", "total_epochs", "tokens_seen"):
                            setattr(self.run, key, as_int(payload[key], int(getattr(self.run, key))))
                        else:
                            setattr(self.run, key, as_float(payload[key], float(getattr(self.run, key) or 0.0)))
            elif kind == "checkpoint":
                checkpoint = CheckpointInfo.from_mapping(payload)
                replaced = False
                for index, existing in enumerate(self.checkpoints):
                    if existing.id == checkpoint.id:
                        self.checkpoints[index] = checkpoint
                        replaced = True
                        break
                if not replaced:
                    self.checkpoints.append(checkpoint)
                self.checkpoints.sort(key=lambda item: (item.step, item.created_at))
                if len(self.checkpoints) > self.max_checkpoints:
                    self.checkpoints = self.checkpoints[-self.max_checkpoints :]
                self.run.last_checkpoint_id = checkpoint.id
            elif kind == "throughput":
                previous = self.run.throughput
                stats = ThroughputStats(
                    tokens_per_sec=as_float(payload.get("tokens_per_sec", payload.get("tps")), previous.tokens_per_sec),
                    samples_per_sec=as_float(payload.get("samples_per_sec"), previous.samples_per_sec),
                    total_tokens=as_int(payload.get("total_tokens"), previous.total_tokens),
                    total_samples=as_int(payload.get("total_samples"), previous.total_samples),
                    batches=as_int(payload.get("batches"), previous.batches),
                    seq_len=as_int(payload.get("seq_len"), previous.seq_len or self.run.config.seq_len),
                    batch_size=as_int(payload.get("batch_size"), previous.batch_size or self.run.config.batch_size),
                    peak_tokens_per_sec=max(previous.peak_tokens_per_sec, as_float(payload.get("tokens_per_sec"), 0.0)),
                )
                self.run.throughput = stats
                if stats.total_tokens > self.run.tokens_seen:
                    self.run.tokens_seen = stats.total_tokens
            elif kind == "progress":
                for key in (
                    "step",
                    "epoch",
                    "total_steps",
                    "total_epochs",
                    "elapsed",
                    "tokens_seen",
                ):
                    if key in payload and payload[key] is not None:
                        if key in ("step", "epoch", "total_steps", "total_epochs", "tokens_seen"):
                            setattr(self.run, key, as_int(payload[key], int(getattr(self.run, key))))
                        else:
                            setattr(self.run, key, max(0.0, as_float(payload[key])))
                if "eta" in payload:
                    self.run.eta = None if payload["eta"] is None else max(0.0, as_float(payload["eta"]))
                if "loss" in payload and payload["loss"] is not None:
                    self.run.loss = as_float(payload["loss"], self.run.loss)
                if "lr" in payload and payload["lr"] is not None:
                    self.run.lr = as_float(payload["lr"], self.run.lr)
                if "grad_norm" in payload and payload["grad_norm"] is not None:
                    self.run.grad_norm = as_float(payload["grad_norm"], self.run.grad_norm)
            elif kind == "config":
                merged = self.run.config.__dict__.copy()
                for key, value in payload.items():
                    if key in merged:
                        current = merged[key]
                        if isinstance(current, int):
                            merged[key] = as_int(value, int(current))
                        elif isinstance(current, float):
                            merged[key] = as_float(value, float(current))
                        else:
                            merged[key] = str(value)
                self.run.config = coerce_config(merged)
                self.run.total_steps = max(1, int(self.run.config.max_steps))
                self.run.total_epochs = max(1, int(self.run.config.epochs))
            elif kind == "error":
                message = str(payload.get("message") or "training error")
                fatal = bool(payload.get("fatal", True))
                self.logs.append(
                    LogEntry(
                        timestamp=event.timestamp,
                        level=LogLevel.ERROR,
                        message=message,
                        source="train",
                        step=self.run.step,
                    )
                )
                if fatal:
                    self.run.status = RunStatus.FAILED
                    self.run.error = message
                    self.run.eta = 0.0
            else:
                notify = False
            if notify:
                self.revision += 1
                self.run.updated_at = event.timestamp or time.time()
        if notify:
            self._notify()

    def apply_events(self, events: Sequence[TrainEvent]) -> int:
        count = 0
        with self._lock:
            for event in events:
                self.apply_event(event)
                count += 1
        return count

    # -- queries ----------------------------------------------------------
    def selected_checkpoint(self, checkpoint_id: Optional[str]) -> Optional[CheckpointInfo]:
        if not checkpoint_id:
            return None
        for checkpoint in self.checkpoints:
            if checkpoint.id == checkpoint_id:
                return checkpoint
        return None

    def filtered_logs(
        self,
        query: str = "",
        minimum_level: Optional[LogLevel] = None,
    ) -> List[LogEntry]:
        with self._lock:
            entries = list(self.logs)
        if not query and minimum_level is None:
            return entries
        return [entry for entry in entries if entry.matches(query, minimum_level)]

    def snapshot(self) -> Dict[str, object]:
        with self._lock:
            return {
                "run": self.run.copy(),
                "layers": {key: LayerMetric(**value.to_dict()) for key, value in self.layers.items()},
                "checkpoints": list(self.checkpoints),
                "logs": list(self.logs),
                "series": self.series.snapshot(),
                "is_demo": self.is_demo,
                "revision": self.revision,
            }


__all__ = ["TrainStore"]
