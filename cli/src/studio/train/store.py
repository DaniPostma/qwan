"""Observable training run store.

Holds runs, metric series, checkpoints, logs, and selection state. Without an
attached trainer/bridge it serves deterministic demo runs. The store never
talks to the network and never imports Textual, so it is shared by the TUI,
plain Rich fallback, snapshot export, and trainer-callback integration.
"""

from __future__ import annotations

import copy
import math
import time
from typing import Any, Callable, Iterable, Mapping, Sequence

from .demo import default_demo_runs, make_live_demo_run
from .hooks import CompositeHooks, dispatch_hook
from .models import (
    METRIC_LABELS,
    CheckpointInfo,
    LogEntry,
    MetricPoint,
    MetricSeries,
    TrainConfig,
    TrainRunState,
    TrainStoreState,
    is_run_status,
    normalize_metric_kind,
    normalize_status,
    now_ms,
    series_color,
)
from .util import clamp, lr_at_step, push_point, recompute_summary

_UNSET = object()
Listener = Callable[[TrainStoreState], None]


class RunStore:
    """Observable store for training runs with control hooks.

    ``hooks`` may be a single object, a list of hook objects, or ``None``.
    See :mod:`studio.train.hooks` for the optional method contract.
    """

    def __init__(
        self,
        *,
        seed_demo: bool = True,
        demo_runs: Sequence[TrainRunState] | None = None,
        hooks: Any = None,
        export_path: str | None = None,
        max_logs_per_run: int = 600,
        notice: str | None = None,
        runs: Sequence[TrainRunState] | None = None,
    ) -> None:
        initial_runs: list[TrainRunState]
        if runs is not None:
            initial_runs = list(runs)
        elif demo_runs is not None:
            initial_runs = list(demo_runs)
        elif seed_demo:
            initial_runs = default_demo_runs()
        else:
            initial_runs = []
        self._state = TrainStoreState(
            runs=initial_runs,
            selected_run_id=initial_runs[0].id if initial_runs else None,
            demo_mode=bool(initial_runs) and all(r.is_demo for r in initial_runs),
            bridge_connected=False,
            notice=(
                notice
                if notice is not None
                else ("Showing deterministic demo runs \u2014 no training bridge detected." if initial_runs else None)
            ),
            revision=0,
        )
        self._listeners: list[Listener] = []
        self._hooks: Any = None
        if hooks is not None:
            self.set_hooks(hooks)
        self.export_path = export_path
        self.max_logs_per_run = max(20, int(max_logs_per_run))
        self._demo_counter = 1

    # -- state & subscription -------------------------------------------------

    @property
    def state(self) -> TrainStoreState:
        return self._state

    def get_state(self) -> TrainStoreState:
        return self._state

    def subscribe(self, listener: Listener) -> Callable[[], None]:
        self._listeners.append(listener)

        def unsubscribe() -> None:
            try:
                self._listeners.remove(listener)
            except ValueError:
                pass

        return unsubscribe

    def _emit(self, notice: Any = _UNSET) -> None:
        if notice is not _UNSET:
            self._state.notice = notice
        self._state.revision += 1
        state = self._state
        for listener in list(self._listeners):
            try:
                listener(state)
            except Exception:
                # One broken subscriber must not stop the store or dashboard.
                continue

    def replace_state(self, state: TrainStoreState) -> None:
        self._state = state
        if state.selected_run_id is None and state.runs:
            state.selected_run_id = state.runs[0].id
        self._emit()

    def set_hooks(self, hooks: Any) -> None:
        if hooks is None:
            self._hooks = None
        elif isinstance(hooks, (list, tuple)):
            self._hooks = CompositeHooks(hooks)
        else:
            self._hooks = hooks

    def add_hooks(self, hook: Any) -> None:
        if hook is None:
            return
        if isinstance(hook, (list, tuple)):
            for item in hook:
                self.add_hooks(item)
            return
        if self._hooks is None:
            self._hooks = hook
        elif isinstance(self._hooks, CompositeHooks):
            self._hooks.add(hook)
        else:
            self._hooks = CompositeHooks([self._hooks, hook])

    def _call_hook(self, name: str, *args: Any) -> tuple[bool, str | None, Any]:
        if self._hooks is None:
            return True, None, None
        try:
            result = dispatch_hook(self._hooks, name, *args)
            return True, None, result
        except Exception as exc:  # hooks are user/trainer code
            return False, f"{type(exc).__name__}: {exc}", None

    # -- queries --------------------------------------------------------------

    def get_run(self, run_id: str | None) -> TrainRunState | None:
        return self._state.run_by_id(run_id)

    def get_selected_run(self) -> TrainRunState | None:
        return self.get_run(self._state.selected_run_id)

    def run_ids(self) -> list[str]:
        return [run.id for run in self._state.runs]

    # -- selection ------------------------------------------------------------

    def select_run(self, run_id: str) -> bool:
        if self.get_run(run_id) is None:
            return False
        if self._state.selected_run_id == run_id:
            return False
        self._state.selected_run_id = run_id
        self._emit()
        return True

    def select_checkpoint(self, run_id: str, checkpoint_id: str | None) -> bool:
        run = self.get_run(run_id)
        if run is None:
            return False
        if checkpoint_id is not None and run.checkpoint_by_id(checkpoint_id) is None:
            return False
        if run.selected_checkpoint_id == checkpoint_id:
            return False
        run.selected_checkpoint_id = checkpoint_id
        self._emit()
        return True

    def toggle_compare_checkpoint(self, run_id: str, checkpoint_id: str) -> bool:
        run = self.get_run(run_id)
        if run is None or run.checkpoint_by_id(checkpoint_id) is None:
            return False
        if checkpoint_id in run.compare_checkpoint_ids:
            run.compare_checkpoint_ids.remove(checkpoint_id)
        else:
            if len(run.compare_checkpoint_ids) >= 4:
                run.compare_checkpoint_ids.pop(0)
            run.compare_checkpoint_ids.append(checkpoint_id)
        self._emit()
        return True

    def clear_compare(self, run_id: str) -> bool:
        run = self.get_run(run_id)
        if run is None or not run.compare_checkpoint_ids:
            return False
        run.compare_checkpoint_ids = []
        self._emit()
        return True

    # -- runs -----------------------------------------------------------------

    def _recompute_demo_mode(self) -> None:
        runs = self._state.runs
        self._state.demo_mode = bool(runs) and all(run.is_demo for run in runs)

    def add_run(self, run: TrainRunState, select: bool = True) -> TrainRunState:
        runs = self._state.runs
        replaced = False
        for index, existing in enumerate(runs):
            if existing.id == run.id:
                runs[index] = run
                replaced = True
                break
        if not replaced:
            runs.insert(0, run)
        if select or self._state.selected_run_id is None:
            self._state.selected_run_id = run.id
        self._recompute_demo_mode()
        self._emit()
        return run

    upsert_run = add_run

    def remove_run(self, run_id: str) -> bool:
        run = self.get_run(run_id)
        if run is None:
            return False
        self._state.runs = [r for r in self._state.runs if r.id != run_id]
        if self._state.selected_run_id == run_id:
            self._state.selected_run_id = self._state.runs[0].id if self._state.runs else None
        self._recompute_demo_mode()
        self._emit()
        return True

    def set_run_status(self, run_id: str, status: str, error: str | None = None, *, emit: bool = True) -> bool:
        run = self.get_run(run_id)
        if run is None:
            return False
        canonical = normalize_status(status) or (status if is_run_status(status) else None)
        if canonical is None:
            return False
        run.status = canonical
        if canonical == "failed":
            run.error = error or run.error or "Run failed"
        else:
            run.error = None
        run.updated_at = now_ms()
        if canonical == "completed":
            run.summary.progress = 100.0
            run.summary.eta_ms = 0
        recompute_summary(run)
        if emit:
            self._emit()
        return True

    # -- metrics --------------------------------------------------------------

    def _ingest_metric_no_emit(
        self,
        run: TrainRunState,
        kind: str,
        point: MetricPoint,
        label: str | None = None,
    ) -> MetricPoint:
        split = point.split if point.split is not None else ("train" if kind == "loss" else None)
        point.split = split
        if label is None:
            if kind == "loss":
                label = "Validation loss" if split == "val" else "Train loss"
            else:
                label = METRIC_LABELS.get(kind, "Metric")
        existing = None
        for series in run.series:
            if series.kind == kind and (series.split or None) == (split or None) and series.label == label:
                existing = series
                break
        if existing is None:
            series_id = f"{run.id}:{kind}:{split or 'main'}:{label}"
            existing = MetricSeries(series_id, label, kind, split, series_color(kind, split))
            run.series.append(existing)
        push_point(existing, point)
        if kind == "loss" and (split or "train") == "train":
            run.sparkline.append(point.value)
            if len(run.sparkline) > 32:
                del run.sparkline[: len(run.sparkline) - 32]
        timestamp = point.timestamp if point.timestamp is not None else now_ms()
        run.updated_at = timestamp
        run.summary.elapsed_ms = max(run.summary.elapsed_ms, max(0, timestamp - run.started_at))
        recompute_summary(run)
        return point

    def ingest_metric(
        self,
        run_id: str,
        kind: str,
        point: MetricPoint | Mapping[str, Any] | None = None,
        *,
        step: int | None = None,
        epoch: int | None = None,
        value: float | None = None,
        split: str | None = None,
        timestamp: int | None = None,
        label: str | None = None,
        emit: bool = True,
    ) -> bool:
        run = self.get_run(run_id)
        if run is None:
            return False
        canonical_kind = normalize_metric_kind(kind) or kind
        if canonical_kind not in ("loss", "lr", "grad_norm", "tokens_per_sec", "accuracy", "custom"):
            canonical_kind = "custom"
        if isinstance(point, MetricPoint):
            p_step = point.step
            p_epoch = point.epoch
            p_value = point.value
            p_split = split if split is not None else point.split
            p_ts = timestamp if timestamp is not None else point.timestamp
        elif isinstance(point, Mapping):
            p_step = int(point.get("step", step if step is not None else 0))
            p_epoch = int(point.get("epoch", epoch if epoch is not None else -1))
            p_value = float(point.get("value", value if value is not None else float("nan")))
            p_split = split if split is not None else point.get("split")
            p_ts = timestamp if timestamp is not None else point.get("timestamp")
        else:
            if step is None or value is None:
                return False
            p_step = int(step)
            p_epoch = int(epoch) if epoch is not None else -1
            p_value = float(value)
            p_split = split
            p_ts = timestamp
        if p_epoch < 0:
            p_epoch = int(p_step / max(1, run.config.total_steps) * run.config.total_epochs)
        if p_split is None:
            p_split = "train" if canonical_kind == "loss" else None
        p_ts_int = int(p_ts) if p_ts is not None else now_ms()
        metric_point = MetricPoint(step=p_step, epoch=p_epoch, value=p_value, timestamp=p_ts_int, split=p_split)
        # Record whether the run was seeded with a pre-existing demo trace
        # ahead of the feed step; feeding starts from the max loss step.
        self._ingest_metric_no_emit(run, canonical_kind, metric_point, label=label)
        if emit:
            self._emit()
        return True

    def ingest_batch(self, run_id: str, kind: str, points: Iterable[Any], *, emit: bool = True) -> int:
        run = self.get_run(run_id)
        if run is None:
            return 0
        canonical_kind = normalize_metric_kind(kind) or kind
        if canonical_kind not in ("loss", "lr", "grad_norm", "tokens_per_sec", "accuracy", "custom"):
            canonical_kind = "custom"
        count = 0
        for raw in points:
            if isinstance(raw, MetricPoint):
                pt = raw
            elif isinstance(raw, Mapping):
                step = int(raw.get("step", 0))
                epoch = int(raw.get("epoch", int(step / max(1, run.config.total_steps) * run.config.total_epochs)))
                pt = MetricPoint(
                    step=step,
                    epoch=epoch,
                    value=float(raw.get("value", float("nan"))),
                    timestamp=int(raw.get("timestamp", now_ms()) or now_ms()),
                    split=raw.get("split", "train" if canonical_kind == "loss" else None),
                )
            elif isinstance(raw, (tuple, list)) and len(raw) >= 2:
                step = int(raw[0])
                value = float(raw[1])
                epoch = int(raw[2]) if len(raw) > 2 else int(step / max(1, run.config.total_steps) * run.config.total_epochs)
                pt = MetricPoint(step, epoch, value, now_ms(), "train" if canonical_kind == "loss" else None)
            else:
                continue
            self._ingest_metric_no_emit(run, canonical_kind, pt)
            count += 1
        if count and emit:
            self._emit()
        return count

    # -- checkpoints ----------------------------------------------------------

    def add_checkpoint(self, run_id: str, checkpoint: CheckpointInfo | Mapping[str, Any], *, select: bool = True, emit: bool = True) -> CheckpointInfo | None:
        run = self.get_run(run_id)
        if run is None:
            return None
        if isinstance(checkpoint, CheckpointInfo):
            cp = checkpoint
        elif isinstance(checkpoint, Mapping):
            data = dict(checkpoint)
            data.setdefault("run_id", run_id)
            data.setdefault("kind", "step")
            if not data.get("id"):
                data["id"] = f"{run_id}-ckpt-{data.get('step', 0)}"
            if not data.get("created_at"):
                data["created_at"] = now_ms()
            if not data.get("path"):
                data["path"] = f"runs/{run_id}/step-{int(data.get('step', 0)):06d}.qbin"
            if "learning_rate" not in data and "learningRate" not in data:
                data["learning_rate"] = lr_at_step(run.config, int(data.get("step", 0)))
            if "tokens_seen" not in data and "tokensSeen" not in data:
                data["tokens_seen"] = int(data.get("step", 0)) * run.config.batch_size * run.config.seq_len
            cp = CheckpointInfo.from_dict(data)
        else:
            return None
        if not cp.run_id:
            cp.run_id = run_id
        replaced = False
        for index, existing in enumerate(run.checkpoints):
            if existing.id == cp.id:
                run.checkpoints[index] = cp
                replaced = True
                break
        if not replaced:
            run.checkpoints.append(cp)
        run.checkpoints.sort(key=lambda c: c.step)
        if select or run.selected_checkpoint_id is None:
            run.selected_checkpoint_id = cp.id
        if emit:
            self._emit()
        return cp

    # -- logs -----------------------------------------------------------------

    def append_log(
        self,
        run_id: str,
        entry: LogEntry | Mapping[str, Any] | str,
        *,
        level: str = "info",
        message: str | None = None,
        step: int | None = None,
        epoch: int | None = None,
        timestamp: int | None = None,
        source: str = "trainer",
        emit: bool = True,
    ) -> LogEntry | None:
        run = self.get_run(run_id)
        if run is None:
            return None
        if isinstance(entry, LogEntry):
            log = entry
            if not log.run_id:
                log.run_id = run_id
        elif isinstance(entry, Mapping):
            data = dict(entry)
            data.setdefault("timestamp", timestamp if timestamp is not None else now_ms())
            data.setdefault("run_id", run_id)
            log = LogEntry.from_dict(data)
        else:
            text = message if message is not None else str(entry)
            log = LogEntry(
                timestamp=timestamp if timestamp is not None else now_ms(),
                level=level if level in ("debug", "info", "warn", "error") else "info",
                message=text,
                run_id=run_id,
                step=step,
                epoch=epoch,
                source=source,
            )
        run.logs.append(log)
        if len(run.logs) > self.max_logs_per_run:
            del run.logs[: len(run.logs) - self.max_logs_per_run]
        if emit:
            self._emit()
        return log

    # -- notice / bridge ------------------------------------------------------

    def set_notice(self, notice: str | None) -> None:
        if self._state.notice == notice:
            return
        self._emit(notice)

    def set_bridge_connected(self, connected: bool) -> None:
        connected = bool(connected)
        if self._state.bridge_connected == connected:
            return
        self._state.bridge_connected = connected
        self._state.notice = (
            "Connected to local trainer metrics stream."
            if connected
            else "Trainer stream disconnected \u2014 showing last known metrics."
        )
        self._emit()

    # -- controls -------------------------------------------------------------

    def start_run(self, run_id: str) -> bool:
        run = self.get_run(run_id)
        if run is None:
            return False
        if run.status == "running":
            self._emit(f"Run {run.id} is already running.")
            return False
        ok, error, _ = self._call_hook("start", run.id, run.config)
        if not ok:
            self._emit(f"Start hook failed: {error}")
            return False
        run.status = "running"
        run.error = None
        run.updated_at = now_ms()
        run.summary.eta_ms = None
        recompute_summary(run)
        self.append_log(run.id, f"start requested at step {run.summary.current_step}", step=run.summary.current_step, source="control", emit=False)
        self._emit(f"Started run {run.id}.")
        return True

    def pause_run(self, run_id: str) -> bool:
        run = self.get_run(run_id)
        if run is None or run.status != "running":
            return False
        ok, error, _ = self._call_hook("pause", run.id)
        run.status = "paused"
        run.updated_at = now_ms()
        recompute_summary(run)
        self.append_log(run.id, f"pause requested at step {run.summary.current_step}", step=run.summary.current_step, source="control", emit=False)
        notice = f"Paused run {run.id}." if ok else f"Paused locally; pause hook failed: {error}"
        self._emit(notice)
        return True

    def resume_run(self, run_id: str) -> bool:
        run = self.get_run(run_id)
        if run is None or run.status != "paused":
            return False
        ok, error, _ = self._call_hook("resume", run.id)
        run.status = "running"
        run.updated_at = now_ms()
        recompute_summary(run)
        self.append_log(run.id, f"resume requested at step {run.summary.current_step}", step=run.summary.current_step, source="control", emit=False)
        notice = f"Resumed run {run.id}." if ok else f"Resumed locally; resume hook failed: {error}"
        self._emit(notice)
        return True

    def stop_run(self, run_id: str) -> bool:
        run = self.get_run(run_id)
        if run is None or run.status not in ("running", "paused", "queued"):
            return False
        ok, error, _ = self._call_hook("stop", run.id)
        run.status = "stopped"
        run.updated_at = now_ms()
        recompute_summary(run)
        self.append_log(run.id, f"stop requested at step {run.summary.current_step}", step=run.summary.current_step, source="control", emit=False)
        notice = f"Stopped run {run.id}." if ok else f"Stopped locally; stop hook failed: {error}"
        self._emit(notice)
        return True

    def load_checkpoint(self, run_id: str, checkpoint_id: str | None = None) -> bool:
        run = self.get_run(run_id)
        if run is None:
            return False
        target_id = checkpoint_id or run.selected_checkpoint_id
        checkpoint = run.checkpoint_by_id(target_id)
        if checkpoint is None:
            self._emit(f"No checkpoint selected for run {run.id}.")
            return False
        ok, error, _ = self._call_hook("load_checkpoint", run.id, checkpoint.id)
        if not ok:
            self._emit(f"Checkpoint load hook failed: {error}")
            return False
        run.selected_checkpoint_id = checkpoint.id
        run.updated_at = now_ms()
        self.append_log(
            run.id,
            f"load checkpoint requested: {checkpoint.id} (step {checkpoint.step}, {checkpoint.kind})",
            step=checkpoint.step,
            epoch=checkpoint.epoch,
            source="control",
            emit=False,
        )
        self._emit(f"Requested load of checkpoint {checkpoint.id} (step {checkpoint.step}).")
        return True

    def create_demo_run(self, select: bool = True) -> TrainRunState:
        run = make_live_demo_run(self._demo_counter)
        self._demo_counter += 1
        self.add_run(run, select=select)
        self._emit(f"Created deterministic demo run {run.id}.")
        return run

    new_demo_run = create_demo_run

    # -- export ---------------------------------------------------------------

    def export_snapshot(self, path: str | None = None, **kwargs: Any) -> dict[str, Any] | None:
        from .snapshot import build_snapshot, write_snapshot

        target = path or self.export_path
        try:
            payload = build_snapshot(self, **kwargs)
            written_path: str | None = None
            if target:
                written_path = write_snapshot(payload, target)
            ok, error, _ = self._call_hook("snapshot", payload, written_path)
            if not ok:
                self._emit(f"Snapshot exported but snapshot hook failed: {error}")
            elif written_path:
                self._emit(f"Snapshot exported: {written_path}")
            else:
                self._emit("Snapshot built (no export path configured).")
            return payload
        except Exception as exc:
            self._emit(f"Snapshot export failed: {type(exc).__name__}: {exc}")
            return None

    # -- misc helpers ---------------------------------------------------------

    def latest_series_points(self, run_id: str, kind: str, split: str | None = None) -> list[MetricPoint]:
        run = self.get_run(run_id)
        if run is None:
            return []
        series = run.series_for(kind, split)
        return list(series.points) if series else []

    def clone_state(self) -> TrainStoreState:
        return copy.deepcopy(self._state)


def run_from_dict(data: Mapping[str, Any]) -> TrainRunState:
    return TrainRunState.from_dict(data)
