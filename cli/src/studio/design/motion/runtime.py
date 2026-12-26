"""Motion runtime facade, repaint tracking, and plain/no-op fallback.

:class:`MotionRuntime` combines a :class:`FrameScheduler`, reduced-motion
policy, active animation list, and a dirty-repaint flag.  Hosts either attach a
Textual timer via :meth:`MotionRuntime.attach_textual` (duck-typed, no Textual
import) or drive it manually with ``tick(now)`` / ``advance(dt)``.

:class:`NoopMotionRuntime` is the plain fallback: animations are completed
immediately when possible and no timers/callbacks are scheduled.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from typing import Any

from .reduced_motion import (
    MotionPolicy,
    ReducedMotionConfig,
    get_motion_policy,
)
from .scheduler import FrameScheduler, FrameTick, TimingSnapshot
from .textual_integration import attach_textual_timer

__all__ = [
    "MotionRuntime",
    "NoopMotionRuntime",
    "NullTimerHandle",
    "make_motion_runtime",
]

_ReducedSetting = ReducedMotionConfig | str | bool | Mapping[str, Any] | None


def _validate_positive(value: Any, name: str) -> float:
    if isinstance(value, bool):
        raise TypeError(f"{name} must be a number")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise TypeError(f"{name} must be a number") from exc
    if not math.isfinite(number) or number <= 0.0:
        raise ValueError(f"{name} must be a finite number greater than 0")
    return number


def _advance_animation(animation: Any, dt: float) -> None:
    update = getattr(animation, "update", None)
    if callable(update):
        update(dt)
        return
    advance = getattr(animation, "advance", None)
    if callable(advance):
        advance(dt)
        return
    if callable(animation):
        animation(dt)
        return
    raise TypeError(
        "animation must expose update(dt), advance(dt), or be callable with dt"
    )


def _is_done(animation: Any) -> bool:
    done = getattr(animation, "done", False)
    if callable(done):
        try:
            done = done()
        except TypeError:
            done = False
    return bool(done)


def _finish_immediately(animation: Any) -> None:
    finish = getattr(animation, "finish", None)
    if callable(finish):
        finish()
        return
    snap = getattr(animation, "snap", None)
    if callable(snap):
        try:
            snap()
        except TypeError:
            pass


class MotionRuntime:
    """Runtime facade over the frame scheduler and animation collection."""

    def __init__(
        self,
        *,
        reduced_motion: _ReducedSetting = None,
        env: Mapping[str, str] | None = None,
        target_fps: float = 60.0,
        scheduler: FrameScheduler | None = None,
        measure_work: bool = True,
    ) -> None:
        self._policy = get_motion_policy(reduced_motion, env=env)
        if scheduler is not None and not isinstance(scheduler, FrameScheduler):
            raise TypeError("scheduler must be a FrameScheduler or None")
        self._scheduler = (
            scheduler
            if scheduler is not None
            else FrameScheduler(target_fps=target_fps, measure_work=measure_work)
        )
        self._animations: list[Any] = []
        self._repaint_listeners: list[Callable[[], None]] = []
        self._dirty = False
        self._scheduler.add_callback(self._on_frame)

    # -- properties -------------------------------------------------------

    @property
    def policy(self) -> MotionPolicy:
        return self._policy

    @property
    def reduced(self) -> bool:
        return self._policy.reduced

    @property
    def enabled(self) -> bool:
        return True

    @property
    def plain(self) -> bool:
        return False

    @property
    def scheduler(self) -> FrameScheduler:
        return self._scheduler

    @property
    def animations(self) -> tuple[Any, ...]:
        return tuple(self._animations)

    @property
    def animation_count(self) -> int:
        return len(self._animations)

    @property
    def has_pending(self) -> bool:
        return bool(self._animations)

    @property
    def needs_repaint(self) -> bool:
        return self._dirty

    @property
    def frame_interval(self) -> float:
        return self._scheduler.frame_interval

    @property
    def budget_ms(self) -> float:
        return self._scheduler.budget_ms

    # -- animation management --------------------------------------------

    def add_animation(self, animation: Any, *, reduced_finish: bool = True) -> Any:
        """Register an animation/transition object (anything with update/advance).

        Under reduced motion the animation is completed immediately (via
        ``finish()``/``snap()``) and never scheduled.
        """

        if not any(
            callable(getattr(animation, name, None))
            for name in ("update", "advance")
        ) and not callable(animation):
            raise TypeError(
                "animation must expose update(dt), advance(dt), or be callable"
            )
        if self._policy.reduced:
            if reduced_finish:
                _finish_immediately(animation)
            self._dirty = True
            return animation
        if not any(item is animation for item in self._animations):
            self._animations.append(animation)
        self._dirty = True
        return animation

    def remove_animation(self, animation: Any) -> bool:
        for index, item in enumerate(self._animations):
            if item is animation:
                del self._animations[index]
                return True
        return False

    def clear_animations(self) -> None:
        self._animations.clear()

    def finish_animations(self) -> None:
        for animation in tuple(self._animations):
            _finish_immediately(animation)
        self._animations.clear()
        self._dirty = True

    def _on_frame(self, dt: float) -> None:
        if not self._animations:
            return
        changed = False
        for animation in tuple(self._animations):
            if not any(item is animation for item in self._animations):
                continue
            _advance_animation(animation, dt)
            changed = True
            if _is_done(animation):
                for index, item in enumerate(self._animations):
                    if item is animation:
                        del self._animations[index]
                        break
        if changed:
            self._dirty = True

    # -- repaint tracking -------------------------------------------------

    def request_repaint(self) -> None:
        self._dirty = True

    def consume_repaint(self) -> bool:
        """Return whether a repaint is needed and clear the dirty flag."""

        was_dirty = self._dirty
        self._dirty = False
        return was_dirty

    def add_repaint_listener(self, callback: Callable[[], None]) -> Callable[[], None]:
        if not callable(callback):
            raise TypeError("callback must be callable")
        if callback not in self._repaint_listeners:
            self._repaint_listeners.append(callback)
        return callback

    def remove_repaint_listener(self, callback: Callable[[], None]) -> bool:
        try:
            self._repaint_listeners.remove(callback)
        except ValueError:
            return False
        return True

    def _notify_repaint(self) -> None:
        for callback in tuple(self._repaint_listeners):
            callback()

    # -- ticking ----------------------------------------------------------

    def tick(self, now: float | None = None) -> FrameTick:
        return self._scheduler.tick(now)

    def advance(self, dt: float) -> FrameTick:
        return self._scheduler.advance(dt)

    def start(self, now: float | None = None) -> "MotionRuntime":
        self._scheduler.start(now)
        self._dirty = True
        return self

    def stop(self) -> None:
        self._scheduler.stop()

    def reset(self, *, clear_animations: bool = True) -> None:
        self._scheduler.reset()
        if clear_animations:
            self._animations.clear()
        self._dirty = False

    # -- scheduler callbacks / diagnostics --------------------------------

    def add_callback(self, callback: Callable[[float], None]) -> Callable[[float], None]:
        return self._scheduler.add_callback(callback)

    def remove_callback(self, callback: Callable[[float], None]) -> bool:
        return self._scheduler.remove_callback(callback)

    def add_hook(self, hook: Callable[[FrameTick], None]) -> Callable[[FrameTick], None]:
        return self._scheduler.add_hook(hook)

    def remove_hook(self, hook: Callable[[FrameTick], None]) -> bool:
        return self._scheduler.remove_hook(hook)

    def timing_snapshot(self) -> TimingSnapshot:
        return self._scheduler.diagnostics.snapshot()

    def format_summary(self) -> str:
        return self._scheduler.diagnostics.snapshot().format_summary()

    # -- Textual integration ----------------------------------------------

    def attach_textual(
        self,
        owner: Any,
        *,
        interval: float | None = None,
        autostart: bool = True,
        auto_repaint: bool = True,
        repaint: Callable[[FrameTick], None] | None = None,
    ) -> Any:
        """Attach a duck-typed Textual timer; repaint only on dirty frames."""

        if repaint is not None and not callable(repaint):
            raise TypeError("repaint must be callable or None")
        refresh = getattr(owner, "refresh", None)

        def _repaint(tick: FrameTick) -> None:
            if not self.consume_repaint():
                return
            if repaint is not None:
                repaint(tick)
                return
            if callable(refresh):
                refresh()
            self._notify_repaint()

        repaint_callback: Callable[[FrameTick], None] | None = None
        if repaint is not None or auto_repaint:
            repaint_callback = _repaint
        return attach_textual_timer(
            self._scheduler,
            owner,
            interval=interval,
            autostart=autostart,
            repaint=repaint_callback,
            auto_repaint=False,
        )


class NullTimerHandle:
    """No-op timer handle returned by :class:`NoopMotionRuntime`."""

    def __init__(self, interval: float = 1.0 / 60.0) -> None:
        self.interval = interval
        self.running = False
        self.paused = False
        self.callback_count = 0
        self.repaint_count = 0

    @property
    def timer(self) -> Any:
        return None

    @property
    def scheduler(self) -> None:
        return None

    def start(self) -> "NullTimerHandle":
        return self

    def stop(self) -> None:
        self.running = False
        self.paused = False

    def pause(self) -> None:
        self.paused = True

    def resume(self) -> None:
        self.paused = False

    def __enter__(self) -> "NullTimerHandle":
        return self

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        self.stop()


class NoopMotionRuntime:
    """Plain fallback runtime: completes animations without scheduling ticks."""

    def __init__(self, *, policy: MotionPolicy | None = None) -> None:
        self._policy = policy if policy is not None else MotionPolicy(reduced=True)
        self._scheduler: None = None
        self._animations: list[Any] = []
        self._repaint_listeners: list[Callable[[], None]] = []
        self._dirty = False

    @property
    def policy(self) -> MotionPolicy:
        return self._policy

    @property
    def reduced(self) -> bool:
        return True

    @property
    def enabled(self) -> bool:
        return False

    @property
    def plain(self) -> bool:
        return True

    @property
    def scheduler(self) -> None:
        return None

    @property
    def animations(self) -> tuple[Any, ...]:
        return ()

    @property
    def animation_count(self) -> int:
        return 0

    @property
    def has_pending(self) -> bool:
        return False

    @property
    def needs_repaint(self) -> bool:
        return False

    @property
    def frame_interval(self) -> float:
        return 1.0 / 60.0

    @property
    def budget_ms(self) -> float:
        return 1000.0 / 60.0

    def add_animation(self, animation: Any, *, reduced_finish: bool = True) -> Any:
        if reduced_finish:
            _finish_immediately(animation)
        return animation

    def remove_animation(self, animation: Any) -> bool:
        return False

    def clear_animations(self) -> None:
        return None

    def finish_animations(self) -> None:
        return None

    def request_repaint(self) -> None:
        return None

    def consume_repaint(self) -> bool:
        return False

    def add_repaint_listener(self, callback: Callable[[], None]) -> Callable[[], None]:
        if not callable(callback):
            raise TypeError("callback must be callable")
        if callback not in self._repaint_listeners:
            self._repaint_listeners.append(callback)
        return callback

    def remove_repaint_listener(self, callback: Callable[[], None]) -> bool:
        try:
            self._repaint_listeners.remove(callback)
        except ValueError:
            return False
        return True

    def tick(self, now: float | None = None) -> None:
        return None

    def advance(self, dt: float) -> None:
        return None

    def start(self, now: float | None = None) -> "NoopMotionRuntime":
        return self

    def stop(self) -> None:
        return None

    def reset(self, *, clear_animations: bool = True) -> None:
        return None

    def add_callback(self, callback: Callable[[float], None]) -> Callable[[float], None]:
        return callback

    def remove_callback(self, callback: Callable[[float], None]) -> bool:
        return False

    def add_hook(self, hook: Callable[[FrameTick], None]) -> Callable[[FrameTick], None]:
        return hook

    def remove_hook(self, hook: Callable[[FrameTick], None]) -> bool:
        return False

    def timing_snapshot(self) -> None:
        return None

    def format_summary(self) -> str:
        return "plain (motion disabled)"

    def attach_textual(
        self,
        owner: Any,
        *,
        interval: float | None = None,
        autostart: bool = True,
        auto_repaint: bool = True,
        repaint: Callable[[FrameTick], None] | None = None,
    ) -> NullTimerHandle:
        resolved = 1.0 / 60.0 if interval is None else _validate_positive(interval, "interval")
        return NullTimerHandle(resolved)


def make_motion_runtime(
    *,
    plain: bool = False,
    **kwargs: Any,
) -> MotionRuntime | NoopMotionRuntime:
    """Build a :class:`MotionRuntime`, or the no-op fallback when ``plain``."""

    return NoopMotionRuntime() if plain else MotionRuntime(**kwargs)
