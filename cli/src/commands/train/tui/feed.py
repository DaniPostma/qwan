"""Training data feeds for the dashboard.

Two feeds ship with the TUI:

* :class:`DemoFeed` — deterministic, self-contained mock training data so the
  full dashboard works before a native backend is wired up.
* :class:`QueueFeed` — thread-safe adapter for a real trainer/native backend.
  Events can be pushed from any thread with ``push()``/``push_many()`` and
  pause/resume/stop/load-checkpoint requests are forwarded to an optional
  controller object.

Both expose the same tiny protocol consumed by the Textual app, so A17 can
swap in a native backend without touching any widget code.
"""

from __future__ import annotations

import math
import queue
import random
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterable, List, Optional, Protocol, Sequence, runtime_checkable

from .models import (
    CheckpointInfo,
    LayerMetric,
    LogLevel,
    RunConfig,
    RunState,
    RunStatus,
    ThroughputStats,
    TrainEvent,
    as_float,
    coerce_config,
)


@runtime_checkable
class TrainController(Protocol):
    """Control surface a native trainer can implement."""

    def pause(self) -> Any: ...
    def resume(self) -> Any: ...
    def stop(self) -> Any: ...
    def load_checkpoint(self, checkpoint_id: str) -> Any: ...


@runtime_checkable
class TrainingFeed(Protocol):
    """Event + control interface consumed by :class:`TrainTUIApp`."""

    def initial_state(self) -> Optional[RunState]: ...
    def poll(self) -> List[TrainEvent]: ...
    def pause(self) -> bool: ...
    def resume(self) -> bool: ...
    def stop(self) -> bool: ...
    def load_checkpoint(self, checkpoint_id: str) -> bool: ...
    def close(self) -> None: ...


LAYER_NAMES = (
    "embed",
    "block.0.attn",
    "block.0.mlp",
    "block.1.attn",
    "block.1.mlp",
    "lm_head",
)


class DemoFeed:
    """Deterministic synthetic training run used for the demo dashboard.

    The feed advances only when :meth:`poll` is called (normally from the
    Textual app's interval timer). Progress is wall-clock paced while running,
    pausing freezes the clock, and the generated series/checkpoints/logs are
    reproducible for a given seed.
    """

    def __init__(
        self,
        config: Optional["RunConfig | Dict[str, Any]"] = None,
        *,
        seed: int = 42,
        steps_per_second: float = 12.0,
        start_delay: float = 0.35,
        max_steps: Optional[int] = None,
    ) -> None:
        base = coerce_config(config)
        if max_steps is not None:
            base.max_steps = max(10, int(max_steps))
        self.config = base
        self.seed = int(seed)
        self.steps_per_second = max(0.5, float(steps_per_second))
        self.start_delay = max(0.0, float(start_delay))
        self.rng = random.Random(self.seed)
        self._lock = threading.RLock()
        self._started = False
        self._closed = False
        self._paused = False
        self._stopped = False
        self._completed = False
        self._step = 0
        self._last_tick = 0.0
        self._first_poll_at: Optional[float] = None
        self._active_elapsed = 0.0
        self._step_accumulator = 0.0
        self._best_loss: Optional[float] = None
        self._best_val: Optional[float] = None
        self._checkpoints: Dict[str, CheckpointInfo] = {}
        self._last_checkpoint_step = -1
        self._last_eval_step = -1
        self._last_log_step = -1
        self._noise_phase = self.rng.random() * math.tau
        self._initial_state = RunState(config=self.config, status=RunStatus.IDLE)
        self._initial_state.total_steps = max(10, int(self.config.max_steps))
        self._initial_state.total_epochs = max(1, int(self.config.epochs))
        self._initial_state.lr = 0.0
        self._initial_state.loss = 0.0

    # -- feed protocol ----------------------------------------------------
    def initial_state(self) -> RunState:
        return self._initial_state.copy()

    def pause(self) -> bool:
        with self._lock:
            if self._closed or self._paused or self._completed or self._stopped:
                return False
            self._paused = True
            return True

    def resume(self) -> bool:
        with self._lock:
            if self._closed or not self._paused or self._completed or self._stopped:
                return False
            self._paused = False
            self._last_tick = time.monotonic()
            return True

    def stop(self) -> bool:
        with self._lock:
            if self._closed or self._completed or self._stopped:
                return False
            self._stopped = True
            self._paused = False
            return True

    def load_checkpoint(self, checkpoint_id: str) -> bool:
        with self._lock:
            if self._closed:
                return False
            checkpoint = self._checkpoints.get(checkpoint_id)
            if checkpoint is None:
                return False
            self._step = max(0, min(self.config.max_steps - 1, int(checkpoint.step)))
            self._step_accumulator = 0.0
            self._completed = False
            self._stopped = False
            self._paused = True
            if checkpoint.loss is not None:
                self._best_loss = min(self._best_loss or checkpoint.loss, checkpoint.loss)
            self._last_tick = time.monotonic()
            return True

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._paused = False

    # -- demo math --------------------------------------------------------
    def _noise(self, salt: float = 0.0) -> float:
        # Cheap deterministic noise in roughly [-1, 1].
        phase = self._noise_phase + self._step * 0.731 + salt
        return (math.sin(phase) * 0.65 + math.sin(phase * 2.17 + 1.3) * 0.35)

    def _warmup_steps(self) -> float:
        return max(1.0, self.config.max_steps * max(0.0, self.config.warmup_ratio))

    def _lr_at(self, step: int) -> float:
        total = max(1, self.config.max_steps)
        warmup = self._warmup_steps()
        base = float(self.config.lr)
        if step <= 0:
            return base * 0.1
        if step < warmup:
            return base * (0.1 + 0.9 * (step / warmup))
        progress = max(0.0, min(1.0, (step - warmup) / max(1.0, total - warmup)))
        cosine = 0.5 * (1.0 + math.cos(math.pi * progress))
        floor = base * float(self.config.min_lr_ratio)
        return floor + (base - floor) * cosine

    def _loss_at(self, step: int) -> float:
        total = max(1, self.config.max_steps)
        x = step / total
        trend = 0.22 + 5.9 * math.exp(-step / max(30.0, total * 0.17))
        tail = 0.55 * (1.0 - x) + 0.18
        decayed_noise = 0.12 * (1.0 - 0.65 * x)
        value = min(trend, 6.4) * 0.55 + tail * 0.68 + self._noise() * decayed_noise
        if 0.42 < x < 0.47:
            # A small deterministic instability window to exercise warnings.
            spike = math.sin((x - 0.42) / 0.05 * math.pi)
            value += 0.65 * spike
        return max(0.08, value)

    def _grad_norm_at(self, step: int, loss: float) -> float:
        total = max(1, self.config.max_steps)
        base = 0.72 + 1.6 * math.exp(-step / max(40.0, total * 0.22))
        value = base * (1.0 + 0.22 * self._noise(1.7)) + loss * 0.08
        if 0.42 < (step / total) < 0.45:
            value *= 1.85
        return max(0.05, value)

    def _eta_at(self, step: int, elapsed: float) -> float:
        remaining = max(0, self.config.max_steps - step)
        if step > 0 and elapsed > 0:
            rate = step / elapsed
            if rate > 0:
                return remaining / rate
        return remaining / self.steps_per_second

    def _epoch_for(self, step: int) -> int:
        total_steps = max(1, self.config.max_steps)
        epochs = max(1, self.config.epochs)
        steps_per_epoch = max(1, math.ceil(total_steps / epochs))
        return max(1, min(epochs, (step // steps_per_epoch) + 1))

    def _throughput_at(self, step: int, elapsed: float) -> ThroughputStats:
        total = max(1, self.config.max_steps)
        wobble = 1.0 + 0.06 * self._noise(2.9) - 0.04 * (step / total)
        tokens_per_sec = max(1.0, 19_500.0 * wobble)
        samples_per_sec = tokens_per_sec / max(1, self.config.seq_len)
        total_tokens = step * self.config.tokens_per_step
        return ThroughputStats(
            tokens_per_sec=tokens_per_sec,
            samples_per_sec=samples_per_sec,
            total_tokens=total_tokens,
            total_samples=step * self.config.batch_size,
            batches=step,
            seq_len=self.config.seq_len,
            batch_size=self.config.batch_size,
            peak_tokens_per_sec=tokens_per_sec,
        )

    def _layer_metrics(self, step: int, loss: float, lr: float, grad_norm: float) -> List[LayerMetric]:
        result: List[LayerMetric] = []
        weights = (0.55, 0.72, 0.68, 0.78, 0.74, 0.62)
        for index, name in enumerate(LAYER_NAMES):
            weight = weights[index % len(weights)]
            noise = self._noise(4.1 + index * 1.31)
            result.append(
                LayerMetric(
                    layer=name,
                    loss=round(max(0.01, loss * weight * (0.92 + 0.16 * abs(noise))), 6),
                    grad_norm=round(max(0.001, grad_norm * (0.55 + 0.14 * index) * (0.9 + 0.2 * abs(noise))), 6),
                    weight_norm=round(2.4 + 0.45 * index + 0.08 * math.sin(step / 37.0 + index), 4),
                    lr=lr * (1.0 if index > 0 else 0.5),
                    updated_step=step,
                )
            )
        return result

    def _make_checkpoint(self, step: int, loss: Optional[float], kind: str, note: str = "") -> CheckpointInfo:
        total = max(1, self.config.max_steps)
        size = int(18_500_000 + 3_200_000 * (step / total) + (len(LAYER_NAMES) * 1024))
        cid = f"{kind}-{step:06d}"
        path = f"{self.config.output_dir}/{self.config.run_name}-{kind}-{step:06d}.qbin"
        return CheckpointInfo(
            id=cid,
            step=step,
            epoch=self._epoch_for(step),
            loss=loss,
            path=path,
            kind=kind,
            size_bytes=size,
            created_at=time.time(),
            note=note,
        )

    def _checkpoint_event(self, checkpoint: CheckpointInfo) -> TrainEvent:
        self._checkpoints[checkpoint.id] = checkpoint
        return TrainEvent.checkpoint(checkpoint)

    def _base_payload(self, step: int, elapsed: float) -> Dict[str, Any]:
        return {
            "total_steps": self.config.max_steps,
            "total_epochs": self.config.epochs,
            "tokens_seen": step * self.config.tokens_per_step,
        }

    def _start_events(self) -> List[TrainEvent]:
        now = time.time()
        self._started = True
        self._last_tick = time.monotonic()
        self._active_elapsed = 0.0
        events: List[TrainEvent] = [
            TrainEvent.status(RunStatus.RUNNING, started_at=now, elapsed=0.0, step=0, epoch=1),
            TrainEvent.log(
                f"DEMO DATA: synthetic training run '{self.config.run_name}' "
                f"({self.config.model_name}) on {self.config.device}/{self.config.precision}",
                LogLevel.INFO,
                source="demo",
                step=0,
                timestamp=now,
            ),
            TrainEvent.log(
                f"config: optimizer={self.config.optimizer} lr={self.config.lr:.2e} "
                f"batch={self.config.batch_size} seq={self.config.seq_len} "
                f"steps={self.config.max_steps} epochs={self.config.epochs}",
                LogLevel.DEBUG,
                source="demo",
                step=0,
                timestamp=now,
            ),
            TrainEvent.log(
                f"dataset '{self.config.dataset}' ready; {self.config.tokens_per_step} tokens/step",
                LogLevel.INFO,
                source="data",
                step=0,
                timestamp=now,
            ),
        ]
        init_cp = self._make_checkpoint(0, None, "init", "initial weights")
        events.append(self._checkpoint_event(init_cp))
        for index, name in enumerate(LAYER_NAMES):
            events.append(
                TrainEvent.layer(
                    LayerMetric(
                        layer=name,
                        loss=0.0,
                        grad_norm=0.0,
                        weight_norm=2.4 + 0.45 * index,
                        lr=0.0,
                        updated_step=0,
                    )
                )
            )
        return events

    def _step_events(self, step: int) -> List[TrainEvent]:
        now = time.time()
        loss = self._loss_at(step)
        lr = self._lr_at(step)
        grad_norm = self._grad_norm_at(step, loss)
        epoch_number = self._epoch_for(step)
        epoch_fraction = (step / max(1, self.config.max_steps)) * max(1, self.config.epochs)
        epoch_value = min(max(0.0, epoch_fraction), float(self.config.epochs))
        eta = self._eta_at(step, self._active_elapsed)
        events: List[TrainEvent] = []

        events.append(
            TrainEvent.metric(
                "loss/train",
                round(loss, 6),
                step=step,
                epoch=epoch_value,
                timestamp=now,
            )
        )
        events.append(TrainEvent.metric("lr", lr, step=step, epoch=epoch_value, timestamp=now))
        events.append(
            TrainEvent.metric(
                "grad_norm",
                round(grad_norm, 6),
                step=step,
                epoch=epoch_value,
                timestamp=now,
            )
        )
        throughput = self._throughput_at(step, self._active_elapsed)
        events.append(TrainEvent.metric("tokens_per_sec", throughput.tokens_per_sec, step=step, timestamp=now))
        events.append(TrainEvent.throughput(throughput))

        for layer in self._layer_metrics(step, loss, lr, grad_norm):
            events.append(TrainEvent.layer(layer))

        if step > self._last_eval_step and (step % 60 == 0 or step == self.config.max_steps):
            self._last_eval_step = step
            val_loss = max(0.05, loss * 1.04 + 0.045 + 0.04 * self._noise(5.5))
            events.append(
                TrainEvent.metric(
                    "loss/val",
                    round(val_loss, 6),
                    step=step,
                    epoch=epoch_value,
                    timestamp=now,
                )
            )
            if self._best_val is None or val_loss < self._best_val:
                self._best_val = val_loss
                cp = self._make_checkpoint(step, round(val_loss, 6), "best", "best validation loss")
                events.append(self._checkpoint_event(cp))
                events.append(
                    TrainEvent.log(
                        f"new best validation loss {val_loss:.4f} at step {step}",
                        LogLevel.INFO,
                        source="eval",
                        step=step,
                    )
                )

        if self._best_loss is None or loss < self._best_loss:
            self._best_loss = loss

        if step > 0 and step % 120 == 0:
            self._last_checkpoint_step = step
            cp = self._make_checkpoint(step, round(loss, 6), "step", "periodic checkpoint")
            events.append(self._checkpoint_event(cp))
            events.append(
                TrainEvent.log(
                    f"saved checkpoint {cp.id} ({cp.path})",
                    LogLevel.INFO,
                    source="ckpt",
                    step=step,
                )
            )

        if step > self._last_log_step and (step % 20 == 0 or step == 1):
            self._last_log_step = step
            level = LogLevel.WARNING if 0.42 < (step / max(1, self.config.max_steps)) < 0.45 else LogLevel.INFO
            note = "grad norm spike detected (clipping applied)" if level == LogLevel.WARNING else ""
            events.append(
                TrainEvent.log(
                    f"step {step:>5}/{self.config.max_steps} | epoch {epoch_number}/{self.config.epochs} | "
                    f"loss {loss:.4f} | lr {lr:.2e} | grad_norm {grad_norm:.3f} | "
                    f"tok/s {throughput.tokens_per_sec:,.0f}"
                    + (f" | {note}" if note else ""),
                    level,
                    source="train",
                    step=step,
                )
            )

        events.append(
            TrainEvent.progress(
                step=step,
                epoch=epoch_number,
                elapsed=self._active_elapsed,
                eta=eta,
                tokens_seen=step * self.config.tokens_per_step,
                loss=loss,
                lr=lr,
                grad_norm=grad_norm,
                **self._base_payload(step, self._active_elapsed),
            )
        )

        steps_per_epoch = max(1, math.ceil(self.config.max_steps / max(1, self.config.epochs)))
        if step > 0 and step % steps_per_epoch == 0 and step < self.config.max_steps:
            events.append(
                TrainEvent.log(
                    f"epoch {epoch_number}/{self.config.epochs} complete at step {step}",
                    LogLevel.INFO,
                    source="train",
                    step=step,
                )
            )

        if step >= self.config.max_steps:
            self._completed = True
            final_cp = self._make_checkpoint(step, round(loss, 6), "final", "final checkpoint")
            events.append(self._checkpoint_event(final_cp))
            events.append(TrainEvent.log(f"saved final checkpoint {final_cp.id}", LogLevel.INFO, source="ckpt", step=step))
            events.append(
                TrainEvent.log(
                    f"training completed: {step} steps, final loss {loss:.4f}, "
                    f"elapsed {self._active_elapsed:.1f}s",
                    LogLevel.INFO,
                    source="train",
                    step=step,
                )
            )
            events.append(
                TrainEvent.status(
                    RunStatus.COMPLETED,
                    step=step,
                    epoch=self.config.epochs,
                    elapsed=self._active_elapsed,
                    eta=0.0,
                    loss=loss,
                    lr=lr,
                    tokens_seen=step * self.config.tokens_per_step,
                )
            )
        return events

    def poll(self) -> List[TrainEvent]:
        with self._lock:
            if self._closed or self._stopped or self._completed:
                return []
            if not self._started:
                now = time.monotonic()
                if self._first_poll_at is None:
                    self._first_poll_at = now
                if self.start_delay > 0 and (now - self._first_poll_at) < self.start_delay:
                    return []
                return self._start_events()
            if self._paused:
                self._last_tick = time.monotonic()
                return []
            now = time.monotonic()
            dt = max(0.0, min(0.5, now - self._last_tick))
            self._last_tick = now
            self._active_elapsed += dt
            self._step_accumulator += dt * self.steps_per_second
            events: List[TrainEvent] = []
            # Cap catch-up bursts so a stalled UI catches up smoothly.
            due = min(8, int(self._step_accumulator))
            if due <= 0:
                return events
            self._step_accumulator -= due
            for _ in range(due):
                if self._step >= self.config.max_steps:
                    break
                self._step += 1
                events.extend(self._step_events(self._step))
                if self._completed:
                    break
            return events


class QueueFeed:
    """Thread-safe feed backed by a queue plus an optional controller.

    Native trainers push :class:`TrainEvent` objects from their training
    thread::

        feed = QueueFeed(controller=trainer, initial_state=trainer.state())
        # training thread
        feed.push(TrainEvent.metric("loss/train", loss, step=step))
        # UI thread polls feed.poll() inside TrainTUIApp

    If a controller implements a pull-style ``poll_events()`` or
    ``drain_events()`` method, those events are collected on each poll too.
    """

    def __init__(
        self,
        controller: Optional[Any] = None,
        *,
        initial_state: Optional[RunState] = None,
        poll_callback: Optional[Callable[[], Iterable[TrainEvent]]] = None,
        max_queue: int = 20_000,
    ) -> None:
        self.controller = controller
        self._initial_state = initial_state.copy() if initial_state is not None else None
        self.poll_callback = poll_callback
        self._queue: "queue.Queue[TrainEvent]" = queue.Queue(maxsize=max(100, int(max_queue)))
        self._closed = False
        self._dropped = 0
        self._lock = threading.RLock()
        self._local_status: Optional[RunStatus] = None
        self._local_paused = False

    # -- producer side ----------------------------------------------------
    def initial_state(self) -> Optional[RunState]:
        if self._initial_state is not None:
            return self._initial_state.copy()
        state_fn = getattr(self.controller, "initial_state", None)
        if callable(state_fn):
            result = state_fn()
            if isinstance(result, RunState):
                return result.copy()
        return None

    def push(self, event: TrainEvent) -> bool:
        """Enqueue one event (non-blocking). Returns ``False`` if dropped."""
        with self._lock:
            if self._closed:
                return False
        try:
            self._queue.put_nowait(event)
            return True
        except queue.Full:
            self._dropped += 1
            return False

    def push_many(self, events: Iterable[TrainEvent]) -> int:
        count = 0
        for event in events:
            if self.push(event):
                count += 1
        return count

    @property
    def dropped(self) -> int:
        return self._dropped

    # -- consumer side ----------------------------------------------------
    def _pull_callbacks(self) -> List[TrainEvent]:
        events: List[TrainEvent] = []
        if self.poll_callback is not None:
            try:
                produced = self.poll_callback() or []
            except Exception as exc:  # surfaced as a dashboard error event
                return [TrainEvent.error(f"feed poll callback failed: {exc}")]
            if isinstance(produced, TrainEvent):
                events.append(produced)
            else:
                events.extend(produced)
        if self.controller is not None:
            for name in ("poll_events", "drain_events"):
                method = getattr(self.controller, name, None)
                if callable(method):
                    try:
                        produced = method() or []
                    except Exception as exc:
                        events.append(TrainEvent.error(f"controller {name} failed: {exc}"))
                        break
                    if isinstance(produced, TrainEvent):
                        events.append(produced)
                    else:
                        events.extend(produced)
                    break
        return events

    def poll(self) -> List[TrainEvent]:
        if self._closed:
            return []
        events: List[TrainEvent] = []
        while True:
            try:
                events.append(self._queue.get_nowait())
            except queue.Empty:
                break
        events.extend(self._pull_callbacks())
        return events

    # -- controls ---------------------------------------------------------
    def _call_controller(self, method_name: str, *args: Any) -> bool:
        if self._closed:
            return False
        if self.controller is None:
            return False
        method = getattr(self.controller, method_name, None)
        if not callable(method):
            return False
        try:
            result = method(*args)
        except Exception as exc:
            self.push(TrainEvent.error(f"{method_name} failed: {exc}", fatal=True))
            return False
        return True if result is None else bool(result)

    def pause(self) -> bool:
        ok = self._call_controller("pause")
        if ok:
            self._local_status = RunStatus.PAUSED
            self._local_paused = True
        return ok

    def resume(self) -> bool:
        ok = self._call_controller("resume")
        if ok:
            self._local_status = RunStatus.RUNNING
            self._local_paused = False
        return ok

    def stop(self) -> bool:
        ok = self._call_controller("stop")
        if ok:
            self._local_status = RunStatus.STOPPED
            self._local_paused = False
        return ok

    def load_checkpoint(self, checkpoint_id: str) -> bool:
        return self._call_controller("load_checkpoint", str(checkpoint_id))

    def close(self) -> None:
        with self._lock:
            self._closed = True
        close = getattr(self.controller, "close", None)
        if callable(close):
            try:
                close()
            except Exception:
                pass


__all__ = [
    "TrainController",
    "TrainingFeed",
    "DemoFeed",
    "QueueFeed",
    "LAYER_NAMES",
]
