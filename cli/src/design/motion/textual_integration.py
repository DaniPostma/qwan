"""Adapter that drives a :class:`FrameScheduler` from a Textual timer.

Textual widgets and apps expose ``set_interval(delay, callback) -> Timer``.
This module deliberately does not import Textual: it only needs that duck-typed
factory, so core scheduler tests and plain Rich fallbacks stay event-loop free,
and the adapter can be exercised with a fake timer.

Usage inside a Textual widget::

    def on_mount(self) -> None:
        self.motion = attach_textual_timer(self.motion_scheduler, self)
        self.motion_scheduler.add_callback(my_transition)

    def on_unmount(self) -> None:
        self.motion.stop()
"""

from __future__ import annotations

import math
from typing import Any, Callable

from .scheduler import FrameScheduler

__all__ = [
    "TimerFactory",
    "TextualTimerAdapter",
    "attach_textual_timer",
]

TimerFactory = Callable[[float, Callable[[], None]], Any]


class TextualTimerAdapter:
    """Drive ``scheduler.tick`` from a Textual-style interval timer.

    Parameters
    ----------
    scheduler:
        The scheduler to tick.
    set_interval:
        Callable with signature ``set_interval(interval_seconds, callback)``
        returning a timer object.  Typically the bound ``Widget.set_interval``
        or ``App.set_interval`` method.
    interval:
        Timer interval in seconds; defaults to ``scheduler.frame_interval``
        (1/60 for the default scheduler).
    """

    def __init__(
        self,
        scheduler: FrameScheduler,
        set_interval: TimerFactory,
        *,
        interval: float | None = None,
    ) -> None:
        if not isinstance(scheduler, FrameScheduler):
            raise TypeError("scheduler must be a FrameScheduler")
        if not callable(set_interval):
            raise TypeError("set_interval must be callable")
        resolved_interval = scheduler.frame_interval if interval is None else float(interval)
        if not math.isfinite(resolved_interval) or resolved_interval <= 0.0:
            raise ValueError("interval must be a finite number greater than 0")

        self._scheduler = scheduler
        self._set_interval = set_interval
        self._interval = resolved_interval
        self._timer: Any = None
        self._running = False
        self._paused = False
        self._callback_count = 0

    @property
    def scheduler(self) -> FrameScheduler:
        return self._scheduler

    @property
    def interval(self) -> float:
        return self._interval

    @property
    def timer(self) -> Any:
        """The timer object returned by the host's ``set_interval``."""

        return self._timer

    @property
    def running(self) -> bool:
        return self._running

    @property
    def paused(self) -> bool:
        return self._paused

    @property
    def callback_count(self) -> int:
        """Number of timer callbacks received (useful for diagnostics/tests)."""

        return self._callback_count

    def _on_timer(self) -> None:
        if not self._running or self._paused:
            return
        self._callback_count += 1
        self._scheduler.tick()

    def start(self) -> "TextualTimerAdapter":
        """Start the timer and reset/start the scheduler."""

        if self._running and self._timer is not None:
            return self
        self._scheduler.start()
        self._running = True
        self._paused = False
        try:
            self._timer = self._set_interval(self._interval, self._on_timer)
        except Exception:
            self._running = False
            self._timer = None
            self._scheduler.stop()
            raise
        return self

    def stop(self) -> None:
        """Stop the timer and mark the scheduler stopped (idempotent)."""

        timer = self._timer
        self._timer = None
        self._running = False
        self._paused = False
        if timer is not None:
            stop = getattr(timer, "stop", None)
            if callable(stop):
                stop()
        self._scheduler.stop()

    def pause(self) -> None:
        """Pause timer callbacks if the host timer supports ``pause()``."""

        if not self._running or self._paused:
            return
        pause = getattr(self._timer, "pause", None)
        if not callable(pause):
            raise RuntimeError("the host timer does not support pause()")
        pause()
        self._paused = True

    def resume(self) -> None:
        """Resume a paused timer if the host timer supports ``resume()``."""

        if not self._running or not self._paused:
            return
        resume = getattr(self._timer, "resume", None)
        if not callable(resume):
            raise RuntimeError("the host timer does not support resume()")
        resume()
        self._paused = False

    def __enter__(self) -> "TextualTimerAdapter":
        return self.start()

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        self.stop()


def attach_textual_timer(
    scheduler: FrameScheduler,
    owner: Any,
    *,
    interval: float | None = None,
    autostart: bool = True,
) -> TextualTimerAdapter:
    """Attach ``scheduler`` to a Textual widget/app (or any interval factory).

    ``owner`` may be a Textual ``App``/``Widget`` exposing ``set_interval`` or
    a bare callable ``(interval, callback) -> timer``.  The adapter is started
    by default; pass ``autostart=False`` to start it later.
    """

    set_interval = getattr(owner, "set_interval", None)
    if not callable(set_interval):
        if callable(owner):
            set_interval = owner
        else:
            raise TypeError(
                "owner must expose a callable set_interval(interval, callback) or be callable"
            )
    adapter = TextualTimerAdapter(scheduler, set_interval, interval=interval)
    if autostart:
        adapter.start()
    return adapter
