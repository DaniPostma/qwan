"""Explicit frame scheduler for 60 fps motion with delta-time updates.

The scheduler owns no event loop and never blocks in :meth:`FrameScheduler.tick`.
A host drives it either by passing explicit timestamps (for deterministic tests)
or by letting it read ``time.perf_counter`` from a Textual timer callback.  Each
tick computes a clamped delta, records frame timing, calls registered animation
callbacks with the delta in seconds, then calls frame hooks with the complete
:class:`FrameTick` diagnostic record.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import Callable, Final

from .diagnostics import FrameDiagnostics

__all__ = [
    "DEFAULT_FPS",
    "DEFAULT_FRAME_INTERVAL",
    "DEFAULT_FRAME_BUDGET_MS",
    "DEFAULT_MAX_DELTA",
    "FrameCallback",
    "FrameHook",
    "FrameTick",
    "FrameScheduler",
]

DEFAULT_FPS: Final[float] = 60.0
DEFAULT_FRAME_INTERVAL: Final[float] = 1.0 / DEFAULT_FPS
DEFAULT_FRAME_BUDGET_MS: Final[float] = DEFAULT_FRAME_INTERVAL * 1000.0
DEFAULT_MAX_DELTA: Final[float] = 0.1

FrameCallback = Callable[[float], None]
FrameHook = Callable[["FrameTick"], None]


@dataclass(frozen=True, slots=True)
class FrameTick:
    """Timing record for a single scheduler tick.

    ``raw_delta`` is the wall-clock interval since the previous tick (zero on
    the first tick); ``delta`` is ``raw_delta`` clamped to the scheduler's
    ``max_delta`` and is the value passed to animation callbacks.  ``elapsed``
    is the sum of clamped deltas since the scheduler started.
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

    @property
    def delta_ms(self) -> float:
        return self.delta * 1000.0

    @property
    def raw_delta_ms(self) -> float:
        return self.raw_delta * 1000.0

    @property
    def elapsed_ms(self) -> float:
        return self.elapsed * 1000.0


def _validate_positive(value: float, name: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise TypeError(f"{name} must be a number") from exc
    if not math.isfinite(number) or number <= 0.0:
        raise ValueError(f"{name} must be a finite number greater than 0")
    return number


def _estimate_dropped_frames(raw_delta: float, target_delta: float) -> int:
    if raw_delta <= 0.0:
        return 0
    # A tiny epsilon prevents floating-point noise on an exactly-on-time frame
    # from being counted as a missed slot.
    slots = max(1, int(math.ceil(raw_delta / target_delta - 1e-9)))
    return slots - 1


class FrameScheduler:
    """Delta-time frame scheduler with a target fps budget and diagnostics.

    Parameters
    ----------
    target_fps:
        Target refresh rate; defaults to 60.  ``frame_interval`` and
        ``budget_ms`` are derived from this value.
    max_delta:
        Largest delta in seconds delivered to callbacks.  Long stalls (laptop
        sleep, debugger break, suspended process) are clamped so physics and
        transitions do not jump; the raw delta is still reported in the tick
        and diagnostics.
    time_source:
        Zero-argument clock returning seconds; defaults to
        ``time.perf_counter``.
    sleep_fn:
        One-argument sleep callable used only by
        :meth:`sleep_until_next_frame`; defaults to ``time.sleep``.
    diagnostics:
        Optional shared :class:`FrameDiagnostics`; otherwise one is created
        with ``budget_ms`` and ``diagnostics_window``.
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

        self._time_source = time_source
        self._sleep_fn = sleep_fn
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
        """Target frame interval in seconds (1 / target_fps)."""

        return self._target_delta

    @property
    def budget_ms(self) -> float:
        """Target frame budget in milliseconds."""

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
        """Sum of clamped deltas in seconds since the last reset/start."""

        return self._elapsed

    @property
    def frame_index(self) -> int:
        """Index that the next tick will receive."""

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

    # -- lifecycle and registration --------------------------------------

    def start(self, now: float | None = None) -> "FrameScheduler":
        """Reset timing state, mark running, and return ``self``.

        Without ``now``, the first subsequent :meth:`tick` anchors the clock and
        has a zero delta.  When ``now`` is supplied, it anchors the clock
        immediately, so the first tick's delta is measured from that timestamp.
        """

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
        """Mark the scheduler as stopped; timing state is preserved."""

        self._running = False

    def reset(
        self,
        *,
        clear_callbacks: bool = False,
        clear_hooks: bool = False,
    ) -> None:
        """Reset clocks, frame index, and diagnostics.

        Callbacks and hooks are kept unless explicitly cleared.  The ``running``
        flag is not changed by ``reset`` (use :meth:`start`/:meth:`stop`).
        """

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

    def add_callback(self, callback: FrameCallback) -> FrameCallback:
        """Register a ``callback(dt_seconds)`` animation callback.

        Returns the callback so it can be used as a decorator.  Registering the
        same callable twice is a no-op.
        """

        if not callable(callback):
            raise TypeError("callback must be callable")
        if callback not in self._callbacks:
            self._callbacks.append(callback)
        return callback

    def remove_callback(self, callback: FrameCallback) -> bool:
        """Unregister a callback; returns ``True`` if it was present."""

        try:
            self._callbacks.remove(callback)
        except ValueError:
            return False
        return True

    def clear_callbacks(self) -> None:
        self._callbacks.clear()

    def add_hook(self, hook: FrameHook) -> FrameHook:
        """Register a ``hook(tick)`` callback invoked after animation updates.

        Returns the hook so it can be used as a decorator.  Registering the same
        callable twice is a no-op.
        """

        if not callable(hook):
            raise TypeError("hook must be callable")
        if hook not in self._hooks:
            self._hooks.append(hook)
        return hook

    def remove_hook(self, hook: FrameHook) -> bool:
        """Unregister a frame hook; returns ``True`` if it was present."""

        try:
            self._hooks.remove(hook)
        except ValueError:
            return False
        return True

    def clear_hooks(self) -> None:
        self._hooks.clear()

    # -- ticking ----------------------------------------------------------

    def tick(self, now: float | None = None) -> FrameTick:
        """Advance one frame, run callbacks/hooks, and return the frame record.

        ``now`` is in seconds.  When omitted, the configured ``time_source`` is
        read.  A timestamp earlier than the previous tick is treated as zero
        delta rather than moving the animation clock backwards.
        """

        timestamp = float(self._time_source() if now is None else now)
        if not math.isfinite(timestamp):
            raise ValueError("now must be finite")

        if not self._clock_started:
            self._clock_started = True
            effective_now = timestamp
            self._last_now = timestamp
            raw_delta = 0.0
        elif timestamp >= self._last_now:
            effective_now = timestamp
            raw_delta = timestamp - self._last_now
            self._last_now = timestamp
        else:
            # Clock regression: hold the last timestamp and deliver no time.
            effective_now = self._last_now
            raw_delta = 0.0

        clamped = raw_delta > self._max_delta
        delta = min(raw_delta, self._max_delta)
        self._elapsed += delta

        over_budget = raw_delta > self._target_delta + 1e-9
        dropped_frames = _estimate_dropped_frames(raw_delta, self._target_delta)

        index = self._frame_index
        self._frame_index += 1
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
        )
        self._last_tick = tick
        if raw_delta > 0.0:
            # The first tick (and any duplicate/regressed timestamp) carries no
            # measurable interval, so it is excluded from timing statistics.
            self._diagnostics.record(
                raw_delta * 1000.0,
                dropped_frames=dropped_frames,
                over_budget=over_budget,
            )

        # Snapshot registrations so callbacks can add/remove callbacks safely.
        for callback in tuple(self._callbacks):
            callback(delta)
        for hook in tuple(self._hooks):
            hook(tick)
        return tick

    def as_callback(self) -> Callable[[], FrameTick]:
        """Return a zero-argument callable suitable for ``set_interval``."""

        return self.tick

    # -- pacing helpers (optional; tick itself never sleeps) --------------

    def time_until_next_frame(self, now: float | None = None) -> float:
        """Seconds remaining until the next target frame deadline.

        Returns 0 before the first tick or once the deadline has passed.
        """

        if not self._clock_started:
            return 0.0
        timestamp = float(self._time_source() if now is None else now)
        if not math.isfinite(timestamp):
            raise ValueError("now must be finite")
        deadline = self._last_now + self._target_delta
        remaining = deadline - timestamp
        return remaining if remaining > 0.0 else 0.0

    def sleep_until_next_frame(self, now: float | None = None) -> float:
        """Sleep for the remaining frame budget using ``sleep_fn``.

        Returns the requested sleep duration (0 when no sleep was needed).
        Hosts using a Textual timer normally do not call this directly.
        """

        remaining = self.time_until_next_frame(now)
        if remaining > 0.0:
            self._sleep_fn(remaining)
        return remaining
