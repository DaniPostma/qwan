"""Frame scheduler and timing diagnostics for 60 fps motion.

The scheduler owns no event loop and never blocks in :meth:`tick`.  Hosts drive
it either with an explicit timestamp (deterministic tests/headless) or by
letting it read ``time.perf_counter`` from a Textual-style interval timer.  It
clamps long stall deltas, tracks dropped frame slots against the 60 fps frame
budget, and records callback processing time.
"""

from __future__ import annotations

import math
import time
from collections import deque
from dataclasses import asdict, dataclass
from typing import Any, Callable, Final

from .constants import (
    DEFAULT_MAX_DELTA,
    FRAME_BUDGET_MS,
    FRAME_INTERVAL,
    FRAME_RATE,
)

__all__ = [
    "DEFAULT_FPS",
    "DEFAULT_FRAME_INTERVAL",
    "DEFAULT_FRAME_BUDGET_MS",
    "DEFAULT_MAX_DELTA",
    "DEFAULT_BUDGET_MS",
    "FrameCallback",
    "FrameHook",
    "FrameSample",
    "FrameTick",
    "TimingSnapshot",
    "FrameDiagnostics",
    "FrameScheduler",
    "estimate_dropped_frames",
]

DEFAULT_FPS: Final[float] = FRAME_RATE
DEFAULT_FRAME_INTERVAL: Final[float] = FRAME_INTERVAL
DEFAULT_FRAME_BUDGET_MS: Final[float] = FRAME_BUDGET_MS
DEFAULT_BUDGET_MS: Final[float] = FRAME_BUDGET_MS

FrameCallback = Callable[[float], None]
FrameHook = Callable[["FrameTick"], None]


@dataclass(frozen=True, slots=True)
class FrameSample:
    """One recorded frame interval."""

    index: int
    delta_ms: float
    budget_ms: float
    over_budget: bool
    dropped_frames: int
    work_ms: float = 0.0
    work_over_budget: bool = False


@dataclass(frozen=True, slots=True)
class FrameTick:
    """Timing record for a single scheduler tick.

    ``raw_delta`` is the interval since the previous tick; ``delta`` is that
    interval clamped to ``max_delta`` and is what callbacks receive.  ``elapsed``
    is the sum of clamped deltas since the scheduler started/reset.
    """

    index: int
    now: float
    delta: float
    raw_delta: float
    elapsed: float
    target_delta: float
    budget_ms: float
    over_budget: bool
    dropped_frames: int
    clamped: bool
    work_ms: float = 0.0
    work_over_budget: bool = False

    @property
    def delta_ms(self) -> float:
        return self.delta * 1000.0

    @property
    def raw_delta_ms(self) -> float:
        return self.raw_delta * 1000.0

    @property
    def elapsed_ms(self) -> float:
        return self.elapsed * 1000.0

    @property
    def budget_utilization(self) -> float:
        """Interval length as a fraction of the frame budget."""

        if self.target_delta <= 0.0:
            return 0.0
        return self.raw_delta / self.target_delta

    @property
    def budget_remaining_ms(self) -> float:
        """Unclamped nominal frame time left (never negative)."""

        return max(0.0, self.budget_ms - self.raw_delta_ms)


@dataclass(frozen=True, slots=True)
class TimingSnapshot:
    """Aggregated frame timing metrics.

    Unqualified fields describe the rolling window; cumulative counters cover
    everything since the last :meth:`FrameDiagnostics.reset`.
    """

    frames: int
    window_frames: int
    budget_ms: float
    avg_ms: float
    p50_ms: float
    p95_ms: float
    p99_ms: float
    min_ms: float
    max_ms: float
    jitter_ms: float
    fps: float
    over_budget_frames: int
    over_budget_ratio: float
    dropped_frames: int
    window_over_budget_frames: int
    window_over_budget_ratio: float
    window_dropped_frames: int
    total_elapsed_ms: float
    avg_work_ms: float = 0.0
    p95_work_ms: float = 0.0
    max_work_ms: float = 0.0
    work_over_budget_frames: int = 0
    work_over_budget_ratio: float = 0.0

    @property
    def budget_utilization(self) -> float:
        """Average frame interval as a fraction of the frame budget."""

        if self.budget_ms <= 0.0:
            return 0.0
        return self.avg_ms / self.budget_ms

    @property
    def healthy(self) -> bool:
        """True when the window's p95 interval and work fit the budget."""

        if self.window_frames == 0:
            return True
        return (
            self.p95_ms <= self.budget_ms + 1e-9
            and self.p95_work_ms <= self.budget_ms + 1e-9
        )

    @property
    def within_budget(self) -> bool:
        return self.healthy

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    def format_summary(self) -> str:
        return (
            f"{self.fps:.1f} fps | avg {self.avg_ms:.2f} ms | "
            f"p95 {self.p95_ms:.2f} ms | max {self.max_ms:.2f} ms | "
            f"work p95 {self.p95_work_ms:.2f} ms | "
            f"budget {self.budget_ms:.2f} ms | "
            f"over {self.over_budget_ratio * 100.0:.1f}% | "
            f"dropped {self.dropped_frames}"
        )


def _percentile(sorted_values: list[float], quantile: float) -> float:
    count = len(sorted_values)
    if count == 0:
        return 0.0
    if count == 1:
        return sorted_values[0]
    position = (count - 1) * quantile
    lower = int(math.floor(position))
    upper = int(math.ceil(position))
    if lower == upper:
        return sorted_values[lower]
    fraction = position - lower
    return sorted_values[lower] + (sorted_values[upper] - sorted_values[lower]) * fraction


def estimate_dropped_frames(raw_delta: float, target_delta: float) -> int:
    """Estimate how many target frame slots elapsed during ``raw_delta``.

    A delta equal to one frame interval yields 0 dropped frames; 2.5 intervals
    counts as 2 missed slots.
    """

    if not math.isfinite(raw_delta) or raw_delta <= 0.0:
        return 0
    if not math.isfinite(target_delta) or target_delta <= 0.0:
        raise ValueError("target_delta must be a finite number greater than 0")
    slots = max(1, int(math.ceil(raw_delta / target_delta - 1e-9)))
    return slots - 1


class FrameDiagnostics:
    """Bounded rolling-window collector for frame timings in milliseconds."""

    def __init__(
        self,
        budget_ms: float = DEFAULT_BUDGET_MS,
        *,
        window_size: int = 600,
    ) -> None:
        budget = float(budget_ms)
        if not math.isfinite(budget) or budget <= 0.0:
            raise ValueError("budget_ms must be a finite number greater than 0")
        if isinstance(window_size, bool) or not isinstance(window_size, int):
            raise TypeError("window_size must be an int")
        if window_size < 1:
            raise ValueError("window_size must be at least 1")
        self._budget_ms = budget
        self._window_size = window_size
        self._samples: deque[FrameSample] = deque(maxlen=window_size)
        self._total_frames = 0
        self._total_elapsed_ms = 0.0
        self._total_over_budget_frames = 0
        self._total_dropped_frames = 0
        self._total_work_ms = 0.0
        self._total_work_over_budget_frames = 0

    @property
    def budget_ms(self) -> float:
        return self._budget_ms

    @property
    def window_size(self) -> int:
        return self._window_size

    @property
    def total_frames(self) -> int:
        return self._total_frames

    @property
    def total_elapsed_ms(self) -> float:
        return self._total_elapsed_ms

    @property
    def total_over_budget_frames(self) -> int:
        return self._total_over_budget_frames

    @property
    def total_dropped_frames(self) -> int:
        return self._total_dropped_frames

    @property
    def total_work_ms(self) -> float:
        return self._total_work_ms

    @property
    def total_work_over_budget_frames(self) -> int:
        return self._total_work_over_budget_frames

    @property
    def samples(self) -> tuple[FrameSample, ...]:
        return tuple(self._samples)

    def record(
        self,
        delta_ms: float,
        *,
        dropped_frames: int = 0,
        over_budget: bool | None = None,
        work_ms: float = 0.0,
        work_over_budget: bool | None = None,
    ) -> FrameSample:
        delta = float(delta_ms)
        if not math.isfinite(delta) or delta < 0.0:
            raise ValueError("delta_ms must be a finite number greater than or equal to 0")
        if isinstance(dropped_frames, bool) or not isinstance(dropped_frames, int):
            raise TypeError("dropped_frames must be an int")
        if dropped_frames < 0:
            raise ValueError("dropped_frames must be greater than or equal to 0")
        work = float(work_ms)
        if not math.isfinite(work) or work < 0.0:
            raise ValueError("work_ms must be a finite number greater than or equal to 0")
        if over_budget is None:
            over = delta > self._budget_ms + 1e-9
        elif isinstance(over_budget, bool):
            over = over_budget
        else:
            raise TypeError("over_budget must be a bool or None")
        if work_over_budget is None:
            work_over = work > self._budget_ms + 1e-9
        elif isinstance(work_over_budget, bool):
            work_over = work_over_budget
        else:
            raise TypeError("work_over_budget must be a bool or None")

        sample = FrameSample(
            index=self._total_frames,
            delta_ms=delta,
            budget_ms=self._budget_ms,
            over_budget=over,
            dropped_frames=dropped_frames,
            work_ms=work,
            work_over_budget=work_over,
        )
        self._samples.append(sample)
        self._total_frames += 1
        self._total_elapsed_ms += delta
        self._total_work_ms += work
        if over:
            self._total_over_budget_frames += 1
        if work_over:
            self._total_work_over_budget_frames += 1
        self._total_dropped_frames += dropped_frames
        return sample

    def record_seconds(
        self,
        delta_seconds: float,
        *,
        dropped_frames: int = 0,
        over_budget: bool | None = None,
        work_seconds: float = 0.0,
        work_over_budget: bool | None = None,
    ) -> FrameSample:
        seconds = float(delta_seconds)
        if not math.isfinite(seconds) or seconds < 0.0:
            raise ValueError(
                "delta_seconds must be a finite number greater than or equal to 0"
            )
        work_seconds = float(work_seconds)
        if not math.isfinite(work_seconds) or work_seconds < 0.0:
            raise ValueError(
                "work_seconds must be a finite number greater than or equal to 0"
            )
        return self.record(
            seconds * 1000.0,
            dropped_frames=dropped_frames,
            over_budget=over_budget,
            work_ms=work_seconds * 1000.0,
            work_over_budget=work_over_budget,
        )

    def snapshot(self) -> TimingSnapshot:
        samples = list(self._samples)
        window_frames = len(samples)
        if window_frames == 0:
            avg_ms = 0.0
            p50_ms = 0.0
            p95_ms = 0.0
            p99_ms = 0.0
            min_ms = 0.0
            max_ms = 0.0
            jitter_ms = 0.0
            fps = 0.0
            window_over = 0
            window_dropped = 0
            window_ratio = 0.0
            avg_work = 0.0
            p95_work = 0.0
            max_work = 0.0
        else:
            deltas = [sample.delta_ms for sample in samples]
            ordered = sorted(deltas)
            avg_ms = math.fsum(deltas) / window_frames
            p50_ms = _percentile(ordered, 0.50)
            p95_ms = _percentile(ordered, 0.95)
            p99_ms = _percentile(ordered, 0.99)
            min_ms = ordered[0]
            max_ms = ordered[-1]
            if window_frames > 1:
                variance = math.fsum((delta - avg_ms) ** 2 for delta in deltas) / window_frames
                jitter_ms = math.sqrt(max(0.0, variance))
            else:
                jitter_ms = 0.0
            fps = 1000.0 / avg_ms if avg_ms > 0.0 else 0.0
            window_over = sum(1 for sample in samples if sample.over_budget)
            window_dropped = sum(sample.dropped_frames for sample in samples)
            window_ratio = window_over / window_frames
            works = [sample.work_ms for sample in samples]
            ordered_work = sorted(works)
            avg_work = math.fsum(works) / window_frames
            p95_work = _percentile(ordered_work, 0.95)
            max_work = ordered_work[-1]

        cumulative_ratio = (
            self._total_over_budget_frames / self._total_frames
            if self._total_frames
            else 0.0
        )
        cumulative_work_ratio = (
            self._total_work_over_budget_frames / self._total_frames
            if self._total_frames
            else 0.0
        )
        return TimingSnapshot(
            frames=self._total_frames,
            window_frames=window_frames,
            budget_ms=self._budget_ms,
            avg_ms=avg_ms,
            p50_ms=p50_ms,
            p95_ms=p95_ms,
            p99_ms=p99_ms,
            min_ms=min_ms,
            max_ms=max_ms,
            jitter_ms=jitter_ms,
            fps=fps,
            over_budget_frames=self._total_over_budget_frames,
            over_budget_ratio=cumulative_ratio,
            dropped_frames=self._total_dropped_frames,
            window_over_budget_frames=window_over,
            window_over_budget_ratio=window_ratio,
            window_dropped_frames=window_dropped,
            total_elapsed_ms=self._total_elapsed_ms,
            avg_work_ms=avg_work,
            p95_work_ms=p95_work,
            max_work_ms=max_work,
            work_over_budget_frames=self._total_work_over_budget_frames,
            work_over_budget_ratio=cumulative_work_ratio,
        )

    def reset(self) -> None:
        self._samples.clear()
        self._total_frames = 0
        self._total_elapsed_ms = 0.0
        self._total_over_budget_frames = 0
        self._total_dropped_frames = 0
        self._total_work_ms = 0.0
        self._total_work_over_budget_frames = 0


def _validate_positive(value: float, name: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise TypeError(f"{name} must be a number") from exc
    if not math.isfinite(number) or number <= 0.0:
        raise ValueError(f"{name} must be a finite number greater than 0")
    return number


class FrameScheduler:
    """Delta-time frame scheduler targeting a configurable frame budget.

    Parameters
    ----------
    target_fps:
        Target refresh rate; defaults to 60.  ``frame_interval`` and
        ``budget_ms`` derive from it.
    max_delta:
        Maximum delta delivered to callbacks (clamps long stalls).  The raw
        delta is still reported in the tick and diagnostics.
    time_source:
        Zero-argument clock returning seconds; defaults to ``time.perf_counter``.
    sleep_fn:
        One-argument sleep callable used only by ``sleep_until_next_frame``.
    diagnostics:
        Optional shared :class:`FrameDiagnostics`.
    measure_work:
        Measure callback processing time with ``time.perf_counter`` (default
        true).  Disable for purely deterministic diagnostics in tests.
    """

    def __init__(
        self,
        target_fps: float = DEFAULT_FPS,
        *,
        max_delta: float = DEFAULT_MAX_DELTA,
        time_source: Callable[[], float] = time.perf_counter,
        sleep_fn: Callable[[float], None] = time.sleep,
        diagnostics: FrameDiagnostics | None = None,
        diagnostics_window: int = 600,
        measure_work: bool = True,
    ) -> None:
        self._target_fps = _validate_positive(target_fps, "target_fps")
        self._target_delta = 1.0 / self._target_fps
        self._budget_ms = self._target_delta * 1000.0
        self._max_delta = _validate_positive(max_delta, "max_delta")
        if not callable(time_source):
            raise TypeError("time_source must be callable")
        if not callable(sleep_fn):
            raise TypeError("sleep_fn must be callable")
        if diagnostics is not None and not isinstance(diagnostics, FrameDiagnostics):
            raise TypeError("diagnostics must be a FrameDiagnostics instance or None")
        if not isinstance(measure_work, bool):
            raise TypeError("measure_work must be a bool")
        self._time_source = time_source
        self._sleep_fn = sleep_fn
        self._measure_work = measure_work
        self._diagnostics = (
            diagnostics
            if diagnostics is not None
            else FrameDiagnostics(self._budget_ms, window_size=diagnostics_window)
        )
        self._callbacks: list[FrameCallback] = []
        self._hooks: list[FrameHook] = []
        self._clock_started = False
        self._last_now = 0.0
        self._elapsed = 0.0
        self._frame_index = 0
        self._last_tick: FrameTick | None = None
        self._running = False

    # -- properties -------------------------------------------------------

    @property
    def target_fps(self) -> float:
        return self._target_fps

    @property
    def frame_interval(self) -> float:
        return self._target_delta

    @property
    def budget_ms(self) -> float:
        return self._budget_ms

    @property
    def max_delta(self) -> float:
        return self._max_delta

    @property
    def diagnostics(self) -> FrameDiagnostics:
        return self._diagnostics

    @property
    def running(self) -> bool:
        return self._running

    @property
    def elapsed(self) -> float:
        return self._elapsed

    @property
    def frame_index(self) -> int:
        return self._frame_index

    @property
    def last_tick(self) -> FrameTick | None:
        return self._last_tick

    @property
    def callbacks(self) -> tuple[FrameCallback, ...]:
        return tuple(self._callbacks)

    @property
    def hooks(self) -> tuple[FrameHook, ...]:
        return tuple(self._hooks)

    # -- lifecycle --------------------------------------------------------

    def start(self, now: float | None = None) -> "FrameScheduler":
        """Reset timing state, mark running, and return ``self``."""

        self.reset()
        if now is not None:
            value = float(now)
            if not math.isfinite(value):
                raise ValueError("now must be finite")
            self._clock_started = True
            self._last_now = value
        self._running = True
        return self

    def stop(self) -> None:
        self._running = False

    def reset(
        self,
        *,
        clear_callbacks: bool = False,
        clear_hooks: bool = False,
    ) -> None:
        self._clock_started = False
        self._last_now = 0.0
        self._elapsed = 0.0
        self._frame_index = 0
        self._last_tick = None
        self._diagnostics.reset()
        if clear_callbacks:
            self._callbacks.clear()
        if clear_hooks:
            self._hooks.clear()

    # -- registration -----------------------------------------------------

    def add_callback(self, callback: FrameCallback) -> FrameCallback:
        if not callable(callback):
            raise TypeError("callback must be callable")
        if callback not in self._callbacks:
            self._callbacks.append(callback)
        return callback

    def remove_callback(self, callback: FrameCallback) -> bool:
        try:
            self._callbacks.remove(callback)
        except ValueError:
            return False
        return True

    def clear_callbacks(self) -> None:
        self._callbacks.clear()

    def add_hook(self, hook: FrameHook) -> FrameHook:
        if not callable(hook):
            raise TypeError("hook must be callable")
        if hook not in self._hooks:
            self._hooks.append(hook)
        return hook

    def remove_hook(self, hook: FrameHook) -> bool:
        try:
            self._hooks.remove(hook)
        except ValueError:
            return False
        return True

    def clear_hooks(self) -> None:
        self._hooks.clear()

    # -- ticking ----------------------------------------------------------

    def tick(self, now: float | None = None) -> FrameTick:
        """Advance one frame using an explicit or clock-sourced timestamp."""

        timestamp = float(self._time_source() if now is None else now)
        if not math.isfinite(timestamp):
            raise ValueError("now must be finite")

        if not self._clock_started:
            self._clock_started = True
            self._last_now = timestamp
            raw_delta = 0.0
        elif timestamp >= self._last_now:
            raw_delta = timestamp - self._last_now
            self._last_now = timestamp
        else:
            # Clock regression: hold the last timestamp and deliver no time.
            raw_delta = 0.0

        return self._process(raw_delta, self._last_now)

    def advance(self, dt: float) -> FrameTick:
        """Advance by an explicit delta in seconds (deterministic headless tick).

        Unlike the first :meth:`tick` (which anchors the clock with zero
        delta), the first ``advance(dt)`` delivers ``dt`` to callbacks.
        """

        delta_input = float(dt)
        if not math.isfinite(delta_input) or delta_input < 0.0:
            raise ValueError("dt must be a finite number greater than or equal to 0")
        if not self._clock_started:
            self._clock_started = True
            self._last_now = 0.0
        self._last_now += delta_input
        return self._process(delta_input, self._last_now)

    def _process(self, raw_delta: float, effective_now: float) -> FrameTick:
        clamped = raw_delta > self._max_delta
        delta = min(raw_delta, self._max_delta)
        self._elapsed += delta
        over_budget = raw_delta > self._target_delta + 1e-9
        dropped_frames = estimate_dropped_frames(raw_delta, self._target_delta)
        index = self._frame_index
        self._frame_index += 1

        work_ms = 0.0
        if self._measure_work:
            work_start = time.perf_counter()
            for callback in tuple(self._callbacks):
                callback(delta)
            work_ms = (time.perf_counter() - work_start) * 1000.0
        else:
            for callback in tuple(self._callbacks):
                callback(delta)
        work_over_budget = (
            self._measure_work and work_ms > self._budget_ms + 1e-9
        )

        tick = FrameTick(
            index=index,
            now=effective_now,
            delta=delta,
            raw_delta=raw_delta,
            elapsed=self._elapsed,
            target_delta=self._target_delta,
            budget_ms=self._budget_ms,
            over_budget=over_budget,
            dropped_frames=dropped_frames,
            clamped=clamped,
            work_ms=work_ms,
            work_over_budget=work_over_budget,
        )
        self._last_tick = tick
        if raw_delta > 0.0:
            self._diagnostics.record(
                raw_delta * 1000.0,
                dropped_frames=dropped_frames,
                over_budget=over_budget,
                work_ms=work_ms,
                work_over_budget=work_over_budget,
            )
        for hook in tuple(self._hooks):
            hook(tick)
        return tick

    def as_callback(self) -> Callable[[], FrameTick]:
        """Return a zero-argument callable suitable for ``set_interval``."""

        return self.tick

    # -- pacing helpers (optional; tick never sleeps) ---------------------

    def time_until_next_frame(self, now: float | None = None) -> float:
        if not self._clock_started:
            return 0.0
        timestamp = float(self._time_source() if now is None else now)
        if not math.isfinite(timestamp):
            raise ValueError("now must be finite")
        deadline = self._last_now + self._target_delta
        remaining = deadline - timestamp
        return remaining if remaining > 0.0 else 0.0

    def sleep_until_next_frame(self, now: float | None = None) -> float:
        remaining = self.time_until_next_frame(now)
        if remaining > 0.0:
            self._sleep_fn(remaining)
        return remaining
