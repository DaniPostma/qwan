"""Textual timer/repaint adapter with no hard Textual dependency.

Textual widgets/apps expose ``set_interval(interval_seconds, callback)``
returning a timer object.  This module only needs that duck-typed factory, so
headless tests, plain Rich renderers, and fake timers work without importing
Textual.  Repaint is an optional callback invoked once per scheduler tick with
the :class:`FrameTick` record.
"""

from __future__ import annotations

import importlib.util
import math
from typing import Any, Callable

from .scheduler import FrameScheduler, FrameTick

__all__ = [
    "TimerFactory",
    "RepaintCallback",
    "TextualTimerAdapter",
    "attach_textual_timer",
    "has_textual",
]

TimerFactory = Callable[[float, Callable[[], None]], Any]
RepaintCallback = Callable[[FrameTick], None]


def has_textual() -> bool:
    """Return whether Textual is importable without importing it."""

    try:
        return importlib.util.find_spec("textual") is not None
    except (ImportError, ValueError):
        return False


class TextualTimerAdapter:
    """Drive ``scheduler.tick`` from a Textual-style interval timer."""

    def __init__(
        self,
        scheduler: FrameScheduler,
        set_interval: TimerFactory,
        *,
        interval: float | None = None,
        repaint: RepaintCallback | None = None,
    ) -> None:
        if not isinstance(scheduler, FrameScheduler):
            raise TypeError("scheduler must be a FrameScheduler")
        if not callable(set_interval):
            raise TypeError("set_interval must be callable")
        resolved_interval = scheduler.frame_interval if interval is None else float(interval)
        if not math.isfinite(resolved_interval) or resolved_interval <= 0.0:
            raise ValueError("interval must be a finite number greater than 0")
        if repaint is not None and not callable(repaint):
            raise TypeError("repaint must be callable or None")

        self._scheduler = scheduler
        self._set_interval = set_interval
        self._interval = resolved_interval
        self._repaint = repaint
        self._timer: Any = None
        self._running = False
        self._paused = False
        self._callback_count = 0
        self._repaint_count = 0

    @property
    def scheduler(self) -> FrameScheduler:
        return self._scheduler

    @property
    def interval(self) -> float:
        return self._interval

    @property
    def timer(self) -> Any:
        return self._timer

    @property
    def running(self) -> bool:
        return self._running

    @property
    def paused(self) -> bool:
        return self._paused

    @property
    def callback_count(self) -> int:
        """Number of timer callbacks received (including paused ticks)."""

        return self._callback_count

    @property
    def repaint_count(self) -> int:
        return self._repaint_count

    def _on_timer(self) -> None:
        if not self._running or self._paused:
            return
        self._callback_count += 1
        tick = self._scheduler.tick()
        if self._repaint is not None:
            self._repaint_count += 1
            self._repaint(tick)

    def start(self) -> "TextualTimerAdapter":
        """Start the timer and scheduler (idempotent while running)."""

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
        """Stop the timer and scheduler (idempotent)."""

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
        if not self._running or self._paused:
            return
        timer = self._timer
        pause = getattr(timer, "pause", None)
        if callable(pause):
            pause()
        self._paused = True

    def resume(self) -> None:
        if not self._running or not self._paused:
            return
        timer = self._timer
        resume = getattr(timer, "resume", None)
        if callable(resume):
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
    repaint: RepaintCallback | None = None,
    auto_repaint: bool = True,
) -> TextualTimerAdapter:
    """Attach ``scheduler`` to a Textual widget/app or interval factory.

    ``owner`` may expose ``set_interval`` or be a bare callable
    ``(interval, callback) -> timer``.  When ``repaint`` is omitted and
    ``auto_repaint`` is true, an ``owner.refresh()`` method is used if
    present.  Pass ``autostart=False`` to start the adapter later.
    """

    set_interval = getattr(owner, "set_interval", None)
    if not callable(set_interval):
        if callable(owner):
            set_interval = owner
        else:
            raise TypeError(
                "owner must expose a callable set_interval(interval, callback) or be callable"
            )
    resolved_repaint = repaint
    if resolved_repaint is None and auto_repaint:
        refresh = getattr(owner, "refresh", None)
        if callable(refresh):
            def resolved_repaint(_tick: FrameTick) -> None:
                refresh()
    adapter = TextualTimerAdapter(
        scheduler,
        set_interval,
        interval=interval,
        repaint=resolved_repaint,
    )
    if autostart:
        adapter.start()
    return adapter
