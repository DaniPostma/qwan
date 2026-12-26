"""Trainer data adapters: deterministic mock feed + real trainer ingestion.

* :class:`MockTrainerFeed` advances running demo runs on a timer with
  deterministic metric values (no training process or network involved).
* :class:`TrainerMetricsAdapter` normalises event dicts / callback objects
  from a real local trainer into :class:`~studio.train.store.RunStore`.
* :class:`JSONLTrainerAdapter` tails a newline-delimited JSON metrics file.
* :class:`CallbackTrainerAdapter` exposes ``on_metric``/``on_log``/... methods
  that a trainer loop can call directly.

Supported JSONL event shapes::

    {"type": "train.run", "run_id": "r1", "name": "my run", "config": {...}}
    {"type": "train.metric", "run_id": "r1", "kind": "loss", "step": 10, "value": 2.31, "split": "train"}
    {"type": "train.metric", "run_id": "r1", "kind": "lr", "step": 10, "value": 0.0003}
    {"type": "train.checkpoint", "run_id": "r1", "step": 100, "kind": "epoch", "path": "..."}
    {"type": "train.log", "run_id": "r1", "level": "info", "message": "..."}
    {"type": "train.status", "run_id": "r1", "status": "paused"}
    {"run_id": "r1", "kind": "grad_norm", "step": 10, "value": 1.2}   # implicit metric
"""

from __future__ import annotations

import json
import os
from typing import Any, Iterable, Mapping

from .demo import evaluate_demo_at
from .logs import infer_level
from .models import (
    CheckpointInfo,
    LogEntry,
    MetricPoint,
    TrainConfig,
    TrainRunState,
    normalize_metric_kind,
    normalize_status,
    now_ms,
)
from .store import RunStore

_EVENT_ALIASES = {
    "metric": "train.metric",
    "train.metric": "train.metric",
    "metrics": "train.metric",
    "status": "train.status",
    "train.status": "train.status",
    "checkpoint": "train.checkpoint",
    "train.checkpoint": "train.checkpoint",
    "log": "train.log",
    "train.log": "train.log",
    "run": "train.run",
    "train.run": "train.run",
}


def _to_mapping(event: Any) -> Mapping[str, Any] | None:
    if isinstance(event, Mapping):
        return event
    to_dict = getattr(event, "to_dict", None)
    if callable(to_dict):
        try:
            result = to_dict()
            if isinstance(result, Mapping):
                return result
        except Exception:
            pass
    if hasattr(event, "__dict__"):
        data = {k: v for k, v in vars(event).items() if not k.startswith("_")}
        if data:
            return data
    return None


def _event_type(data: Mapping[str, Any]) -> str | None:
    raw_type = data.get("type", data.get("event", data.get("event_type", data.get("eventType"))))
    if isinstance(raw_type, str):
        key = raw_type.strip().lower().replace("-", ".")
        if key in _EVENT_ALIASES:
            return _EVENT_ALIASES[key]
        if not key.startswith("train.") and f"train.{key}" in _EVENT_ALIASES:
            return _EVENT_ALIASES[f"train.{key}"]
    # Infer from fields for loose callback dicts.
    if "value" in data and ("step" in data or "step_num" in data) and any(k in data for k in ("kind", "metric", "name")):
        return "train.metric"
    if "message" in data or "msg" in data:
        return "train.log"
    if "status" in data and "value" not in data:
        return "train.status"
    if "config" in data or "run_id" in data or "runId" in data:
        return "train.run"
    return None


def _payload(data: Mapping[str, Any]) -> dict[str, Any]:
    payload = data.get("payload", data.get("data"))
    merged = dict(data)
    if isinstance(payload, Mapping):
        merged.update(payload)
    return merged


def _run_id(data: Mapping[str, Any], default: str = "trainer-run") -> str:
    value = data.get("run_id", data.get("runId", data.get("run", data.get("id"))))
    if value is None:
        return default
    return str(value)


class TrainerMetricsAdapter:
    """Normalise real-trainer events into the dashboard :class:`RunStore`."""

    def __init__(self, store: RunStore | None = None, *, auto_add_run: bool = True, select_new_runs: bool = True) -> None:
        self.store = store
        self.auto_add_run = auto_add_run
        self.select_new_runs = select_new_runs
        self.last_error: str | None = None
        self.events_ingested = 0
        if store is not None:
            self.attach(store)

    def attach(self, store: RunStore) -> None:
        self.store = store
        store.set_bridge_connected(True)

    def detach(self) -> None:
        if self.store is not None:
            self.store.set_bridge_connected(False)
        self.store = None

    def _ensure_store(self) -> RunStore | None:
        return self.store

    def _ensure_run(self, run_id: str, *, name: str | None = None, config: Any = None, description: str = "", status: str = "running") -> TrainRunState | None:
        store = self.store
        if store is None:
            return None
        existing = store.get_run(run_id)
        if existing is not None:
            return existing
        if not self.auto_add_run:
            return None
        cfg = config if isinstance(config, TrainConfig) else TrainConfig.from_dict(config if isinstance(config, Mapping) else None)
        run = TrainRunState(
            id=run_id,
            name=name or run_id,
            description=description or "Real trainer run (local metrics stream)",
            status=normalize_status(status) or "running",
            config=cfg,
            is_demo=False,
            source="trainer",
            started_at=now_ms(),
            updated_at=now_ms(),
        )
        run.summary.total_steps = cfg.total_steps
        run.summary.total_epochs = cfg.total_epochs
        store.add_run(run, select=self.select_new_runs and store.get_selected_run() is None)
        store.append_log(run_id, "trainer metrics stream attached", source="adapter")
        return run

    # -- event ingestion ------------------------------------------------------

    def ingest(self, event: Any) -> bool:
        """Ingest one event (mapping or callback object). Returns True if applied."""
        self.last_error = None
        data = _to_mapping(event)
        if data is None:
            self.last_error = f"unsupported event type: {type(event).__name__}"
            return False
        # A callback may already be nested under a "payload" key.
        merged = _payload(data)
        kind = _event_type(merged)
        if kind is None:
            self.last_error = "event has no recognised type"
            return False
        ok = False
        if kind == "train.metric":
            ok = self._ingest_metric_event(merged)
        elif kind == "train.status":
            ok = self._ingest_status_event(merged)
        elif kind == "train.checkpoint":
            ok = self._ingest_checkpoint_event(merged)
        elif kind == "train.log":
            ok = self._ingest_log_event(merged)
        elif kind == "train.run":
            ok = self._ingest_run_event(merged)
        if ok:
            self.events_ingested += 1
        return ok

    def ingest_many(self, events: Iterable[Any]) -> int:
        count = 0
        for event in events:
            if self.ingest(event):
                count += 1
        return count

    def _ingest_metric_event(self, data: Mapping[str, Any]) -> bool:
        store = self._ensure_store()
        if store is None:
            self.last_error = "adapter is not attached to a store"
            return False
        run_id = _run_id(data)
        event_run_name = data.get("run_name", data.get("runName"))
        run = self._ensure_run(
            run_id,
            name=str(event_run_name) if event_run_name else None,
            config=data.get("config"),
            description=str(data.get("description", "")),
        )
        if run is None:
            self.last_error = f"unknown run: {run_id}"
            return False
        raw_kind = data.get("metric", data.get("kind", data.get("name", "custom")))
        kind = normalize_metric_kind(str(raw_kind))
        if kind is None:
            kind = "custom"
        if "value" not in data and "val" not in data:
            self.last_error = "metric event missing value"
            return False
        try:
            step = int(data.get("step", data.get("step_num", run.summary.current_step)))
            epoch_raw = data.get("epoch")
            epoch = int(epoch_raw) if epoch_raw is not None else None
            value = float(data.get("value", data.get("val")))
        except (TypeError, ValueError) as exc:
            self.last_error = f"invalid metric number: {exc}"
            return False
        split = data.get("split")
        if split is None and kind == "loss":
            split = data.get("phase", "train")
        if split is not None:
            split = str(split).lower()
            if split in ("validation", "valid", "eval"):
                split = "val"
            elif split in ("training", "trn"):
                split = "train"
        label = data.get("label")
        if label is None and kind == "custom" and raw_kind:
            label = str(raw_kind)
        timestamp = data.get("timestamp")
        ts = int(timestamp) if isinstance(timestamp, (int, float)) else None
        return store.ingest_metric(
            run_id,
            kind,
            step=step,
            epoch=epoch,
            value=value,
            split=str(split) if split is not None else None,
            timestamp=ts,
            label=str(label) if label is not None else None,
        )

    def _ingest_status_event(self, data: Mapping[str, Any]) -> bool:
        store = self._ensure_store()
        if store is None:
            self.last_error = "adapter is not attached to a store"
            return False
        run_id = _run_id(data)
        status = normalize_status(data.get("status", data.get("state")))
        if status is None:
            self.last_error = f"unknown status: {data.get('status')!r}"
            return False
        run = self._ensure_run(run_id, config=data.get("config"))
        if run is None:
            self.last_error = f"unknown run: {run_id}"
            return False
        error = data.get("error", data.get("message") if status == "failed" else None)
        ok = store.set_run_status(run_id, status, error=str(error) if error else None)
        if ok:
            store.append_log(run_id, f"status -> {status}" + (f": {error}" if error else ""), level="error" if status == "failed" else "info", source="adapter")
        return ok

    def _ingest_checkpoint_event(self, data: Mapping[str, Any]) -> bool:
        store = self._ensure_store()
        if store is None:
            self.last_error = "adapter is not attached to a store"
            return False
        run_id = _run_id(data)
        payload = data.get("checkpoint", data)
        if isinstance(payload, CheckpointInfo):
            cp = payload
        elif isinstance(payload, Mapping):
            merged = dict(payload)
            merged.setdefault("run_id", run_id)
            if not merged.get("id"):
                merged["id"] = f"{run_id}-ckpt-{merged.get('step', 0)}"
            cp = CheckpointInfo.from_dict(merged)
        else:
            self.last_error = "checkpoint event payload is not a mapping"
            return False
        run = self._ensure_run(run_id)
        if run is None:
            self.last_error = f"unknown run: {run_id}"
            return False
        added = store.add_checkpoint(run_id, cp)
        if added is not None:
            store.append_log(run_id, f"checkpoint saved: {added.id} (step {added.step}, {added.kind})", step=added.step, source="adapter")
        return added is not None

    def _ingest_log_event(self, data: Mapping[str, Any]) -> bool:
        store = self._ensure_store()
        if store is None:
            self.last_error = "adapter is not attached to a store"
            return False
        run_id = _run_id(data)
        run = self._ensure_run(run_id)
        if run is None:
            self.last_error = f"unknown run: {run_id}"
            return False
        message = data.get("message", data.get("msg", data.get("text", "")))
        if not isinstance(message, str):
            message = str(message)
        level = data.get("level")
        if not isinstance(level, str):
            level = infer_level(message)
        level = level.lower()
        if level in ("warning", "warn"):
            level = "warn"
        elif level in ("err", "fatal", "critical"):
            level = "error"
        elif level not in ("debug", "info", "warn", "error"):
            level = "info"
        step_raw = data.get("step")
        epoch_raw = data.get("epoch")
        timestamp = data.get("timestamp")
        entry = LogEntry(
            timestamp=int(timestamp) if isinstance(timestamp, (int, float)) else now_ms(),
            level=level,
            message=message,
            run_id=run_id,
            step=int(step_raw) if isinstance(step_raw, (int, float)) else None,
            epoch=int(epoch_raw) if isinstance(epoch_raw, (int, float)) else None,
            source=str(data.get("source", "trainer")),
        )
        return store.append_log(run_id, entry) is not None

    def _ingest_run_event(self, data: Mapping[str, Any]) -> bool:
        store = self._ensure_store()
        if store is None:
            self.last_error = "adapter is not attached to a store"
            return False
        run_data = data.get("run", data)
        if isinstance(run_data, TrainRunState):
            run = run_data
        elif isinstance(run_data, Mapping):
            merged = dict(run_data)
            if not merged.get("id"):
                merged["id"] = _run_id(merged)
            if "status" not in merged:
                merged["status"] = "running"
            if "name" not in merged:
                merged["name"] = merged["id"]
            merged["is_demo"] = False
            merged["source"] = "trainer"
            # Strip non-contract keys that may be event envelope fields.
            for key in ("type", "event", "event_type", "eventType", "payload"):
                merged.pop(key, None)
            if not merged.get("started_at"):
                merged["started_at"] = now_ms()
            run = TrainRunState.from_dict(merged)
        else:
            self.last_error = "run event payload is not a mapping"
            return False
        if not run.id:
            self.last_error = "run event missing id"
            return False
        if not run.started_at:
            run.started_at = now_ms()
        if not run.updated_at:
            run.updated_at = run.started_at
        existing = store.get_run(run.id)
        if existing is not None:
            # Merge metadata/config onto existing live series rather than wiping metrics.
            existing.name = run.name or existing.name
            existing.description = run.description or existing.description
            existing.config = run.config
            if run.status:
                existing.status = run.status
            run = existing
        store.add_run(run, select=self.select_new_runs and store.get_selected_run() is None)
        return True

    # -- callback-style convenience API --------------------------------------

    def on_metric(
        self,
        run_id: str,
        kind: str,
        step: int,
        value: float,
        *,
        epoch: int | None = None,
        split: str | None = None,
        label: str | None = None,
        timestamp: int | None = None,
    ) -> bool:
        return self.ingest(
            {
                "type": "train.metric",
                "run_id": run_id,
                "kind": kind,
                "step": step,
                "value": value,
                "epoch": epoch,
                "split": split,
                "label": label,
                "timestamp": timestamp,
            }
        )

    def on_loss(self, run_id: str, step: int, loss: float, *, split: str = "train", epoch: int | None = None) -> bool:
        return self.on_metric(run_id, "loss", step, loss, epoch=epoch, split=split)

    def on_status(self, run_id: str, status: str, *, error: str | None = None) -> bool:
        return self.ingest({"type": "train.status", "run_id": run_id, "status": status, "error": error})

    def on_log(self, run_id: str, message: str, *, level: str = "info", step: int | None = None, epoch: int | None = None) -> bool:
        return self.ingest({"type": "train.log", "run_id": run_id, "message": message, "level": level, "step": step, "epoch": epoch})

    def on_checkpoint(self, run_id: str, checkpoint: CheckpointInfo | Mapping[str, Any]) -> bool:
        return self.ingest({"type": "train.checkpoint", "run_id": run_id, "checkpoint": checkpoint})

    def on_run(self, run_id: str, **fields: Any) -> bool:
        event = {"type": "train.run", "run_id": run_id, "id": run_id, **fields}
        return self.ingest(event)


class CallbackTrainerAdapter(TrainerMetricsAdapter):
    """Alias-style adapter for trainer loops that prefer ``on_*`` callbacks."""

    def step(self, run_id: str, step: int, metrics: Mapping[str, float], *, epoch: int | None = None) -> int:
        """Ingest a mapping of metric name -> value for one optimizer step."""
        count = 0
        for name, value in metrics.items():
            if not isinstance(value, (int, float)):
                continue
            kind = normalize_metric_kind(name) or "custom"
            split = "val" if str(name).lower() in ("val_loss", "validation_loss", "val_acc") else None
            if self.on_metric(run_id, kind, step, float(value), epoch=epoch, split=split, label=None if kind != "custom" else str(name)):
                count += 1
        return count


class JSONLTrainerAdapter:
    """Poll a newline-delimited JSON file for real trainer metrics/logs."""

    def __init__(
        self,
        path: str,
        store: RunStore | None = None,
        *,
        adapter: TrainerMetricsAdapter | None = None,
        from_start: bool = True,
    ) -> None:
        self.path = os.path.abspath(os.path.expanduser(path))
        self.adapter = adapter or TrainerMetricsAdapter(store)
        self._offset = 0
        self._buffer = b""
        self.lines_read = 0
        self.parse_errors = 0
        self.last_error: str | None = None
        if not from_start and os.path.exists(self.path):
            try:
                self._offset = os.path.getsize(self.path)
            except OSError:
                self._offset = 0

    def attach(self, store: RunStore) -> None:
        self.adapter.attach(store)

    def reset(self) -> None:
        self._offset = 0
        self._buffer = b""
        self.lines_read = 0
        self.parse_errors = 0
        self.last_error = None

    def poll(self) -> int:
        """Read newly appended complete JSON lines; returns events ingested."""
        if not os.path.exists(self.path):
            return 0
        try:
            size = os.path.getsize(self.path)
            if size < self._offset:
                # File was truncated/rotated; start again.
                self._offset = 0
                self._buffer = b""
            with open(self.path, "rb") as handle:
                handle.seek(self._offset)
                chunk = handle.read()
                self._offset = handle.tell()
        except OSError as exc:
            self.last_error = f"cannot read metrics file: {exc}"
            return 0
        if not chunk and not self._buffer:
            return 0
        combined = self._buffer + chunk
        raw_lines = combined.split(b"\n")
        self._buffer = raw_lines.pop() if raw_lines else b""
        ingested = 0
        for raw in raw_lines:
            line = raw.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            self.lines_read += 1
            try:
                event = json.loads(line)
            except json.JSONDecodeError as exc:
                self.parse_errors += 1
                self.last_error = f"line {self.lines_read}: invalid JSON ({exc.msg})"
                continue
            if self.adapter.ingest(event):
                ingested += 1
            else:
                self.last_error = self.adapter.last_error
        return ingested

    def read_all(self) -> int:
        """Reset to the beginning and ingest every complete line."""
        self.reset()
        return self.poll()


class MockTrainerFeed:
    """Deterministic live simulation for running demo runs.

    ``tick()`` advances each ``is_demo`` run whose status is ``running`` by a
    deterministic number of optimizer steps, appends train metrics, periodic
    checkpoints, and log lines. No background thread is created; the TUI timer
    (or a headless caller) drives :meth:`tick`.
    """

    def __init__(self, store: RunStore, *, tick_seconds: float = 0.9, steps_per_tick: int = 8, max_runs: int = 8) -> None:
        self.store = store
        self.tick_seconds = tick_seconds
        self.steps_per_tick = max(1, int(steps_per_tick))
        self.max_runs = max_runs
        self.enabled = True
        self.tick_count = 0
        # Deterministic per-run RNG state is not needed: each step is a pure
        # function of (config, seed, step) via demo.evaluate_demo_at.
        self._checkpoint_every: dict[str, int] = {}
        self._log_phase: dict[str, int] = {}

    def stop(self) -> None:
        self.enabled = False

    def start(self) -> None:
        self.enabled = True

    def _epoch(self, run: TrainRunState, step: int) -> int:
        return int(step / max(1, run.config.total_steps) * run.config.total_epochs)

    def _record_step(self, run: TrainRunState, step: int, timestamp: int) -> dict[str, float]:
        sample = evaluate_demo_at(run.config, run.config.seed, step)
        epoch = self._epoch(run, step)
        store = self.store
        points = [
            ("loss", MetricPoint(step, epoch, sample["train"], timestamp, "train"), None),
            ("loss", MetricPoint(step, epoch, sample["val"], timestamp, "val"), None),
            ("lr", MetricPoint(step, epoch, sample["lr"], timestamp, None), None),
            ("grad_norm", MetricPoint(step, epoch, sample["grad"], timestamp, None), None),
            ("tokens_per_sec", MetricPoint(step, epoch, sample["tps"], timestamp, None), None),
        ]
        for kind, pt, label in points:
            store._ingest_metric_no_emit(run, kind, pt, label=label)
        return sample

    def _add_checkpoint(self, run: TrainRunState, step: int, sample: dict[str, float]) -> CheckpointInfo | None:
        total = max(1, run.config.total_steps)
        kind = "final" if step >= total else "epoch"
        params = 38_000_000 if "small" in run.config.model.lower() else 4_200_000
        precision_bytes = 4 if run.config.precision == "f32" else 2
        size_bytes = int(params * precision_bytes + 65536 + (step * 37) % 8192)
        cp = CheckpointInfo(
            id=f"{run.id}-ckpt-{step}",
            run_id=run.id,
            kind=kind,
            step=step,
            epoch=self._epoch(run, step),
            train_loss=sample["train"] if sample["train"] == sample["train"] else None,
            val_loss=sample["val"] if sample["val"] == sample["val"] else None,
            learning_rate=sample["lr"],
            tokens_seen=step * run.config.batch_size * run.config.seq_len,
            size_bytes=size_bytes,
            created_at=run.started_at + step * 1350,
            path=f"runs/{run.id}/step-{step:06d}.qbin",
            tags=["final"] if kind == "final" else [],
        )
        return self.store.add_checkpoint(run.id, cp, select=run.selected_checkpoint_id is None or kind == "final", emit=False)

    def tick(self) -> bool:
        """Advance all running demo runs. Returns True when state changed."""
        if not self.enabled:
            return False
        self.tick_count += 1
        store = self.store
        changed = False
        for run in list(store.state.runs)[: self.max_runs]:
            if not run.is_demo or run.status != "running":
                continue
            total = max(1, run.config.total_steps)
            current = run.summary.current_step
            # Look at the furthest recorded train step to avoid re-recording.
            train_series = run.series_for("loss", "train")
            if train_series and train_series.points:
                current = max(current, train_series.points[-1].step)
            if current >= total:
                self._finish(run)
                changed = True
                continue
            step_size = max(self.steps_per_tick, int(round(total / 160)))
            new_step = min(total, current + step_size)
            timestamp = max(run.updated_at + 1350, run.started_at + new_step * 1350)
            sample = self._record_step(run, new_step, timestamp)
            run.updated_at = timestamp
            ckpt_every = self._checkpoint_every.get(run.id)
            if ckpt_every is None:
                ckpt_every = max(1, int(round(total / 4)))
                self._checkpoint_every[run.id] = ckpt_every
            crossed = new_step // ckpt_every > current // ckpt_every or new_step >= total
            if crossed:
                self._add_checkpoint(run, new_step, sample)
                store.append_log(
                    run.id,
                    f"[DEMO DATA] checkpoint saved at step {new_step} (loss={sample['train']:.4f})",
                    level="info",
                    step=new_step,
                    epoch=self._epoch(run, new_step),
                    timestamp=timestamp,
                    source="demo",
                    emit=False,
                )
            elif self.tick_count % 4 == 0:
                store.append_log(
                    run.id,
                    f"[DEMO DATA] step {new_step}/{total} loss={sample['train']:.4f} lr={sample['lr']:.2e}",
                    level="info",
                    step=new_step,
                    epoch=self._epoch(run, new_step),
                    timestamp=timestamp,
                    source="demo",
                    emit=False,
                )
            if new_step >= total:
                self._finish(run, timestamp)
            changed = True
        if changed:
            store._emit()
        return changed

    def _finish(self, run: TrainRunState, timestamp: int | None = None) -> None:
        if run.status == "completed":
            return
        ts = timestamp or max(now_ms(), run.updated_at + 1)
        run.status = "completed"
        run.updated_at = ts
        run.summary.progress = 100.0
        run.summary.eta_ms = 0
        run.error = None
        from .util import recompute_summary

        recompute_summary(run)
        self.store.append_log(
            run.id,
            f"[DEMO DATA] training completed at step {run.summary.current_step}",
            level="info",
            step=run.summary.current_step,
            epoch=run.summary.epoch,
            timestamp=ts,
            source="demo",
            emit=False,
        )
