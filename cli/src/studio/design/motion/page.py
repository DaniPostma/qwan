"""Page transition primitives and a small navigation transition controller.

TUI page switches use the same delta-time model as other transitions.  A
:class:`PageTransition` renders outgoing and incoming layers with per-layer
visual state (opacity, cell offset, scale, wipe reveal).  A
:class:`PageTransitionController` manages current/previous page ids, history,
navigation, and completion callbacks without depending on Textual.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import Enum
from typing import Any

from .constants import duration_seconds
from .easing import EasingSpec
from .reduced_motion import ReducedMotionConfig, resolve_reduced_motion
from .transitions import Transition

__all__ = [
    "PageTransitionType",
    "PageFrameState",
    "PageLayer",
    "PageTransition",
    "PageTransitionController",
]

_ReducedSetting = ReducedMotionConfig | str | bool | Mapping[str, Any] | None


class PageTransitionType(str, Enum):
    """Built-in page transition kinds."""

    CUT = "cut"
    FADE = "fade"
    SLIDE_LEFT = "slide_left"
    SLIDE_RIGHT = "slide_right"
    SLIDE_UP = "slide_up"
    SLIDE_DOWN = "slide_down"
    WIPE = "wipe"
    ZOOM = "zoom"


_KIND_ALIASES = {
    "none": "cut",
    "instant": "cut",
    "swap": "cut",
    "crossfade": "fade",
    "dissolve": "fade",
    "push": "slide_left",
    "push_left": "slide_left",
    "slide-left": "slide_left",
    "left": "slide_left",
    "push_right": "slide_right",
    "slide-right": "slide_right",
    "right": "slide_right",
    "push_up": "slide_up",
    "slide-up": "slide_up",
    "up": "slide_up",
    "push_down": "slide_down",
    "slide-down": "slide_down",
    "down": "slide_down",
    "reveal": "wipe",
    "scale": "zoom",
}


def _coerce_kind(kind: str | PageTransitionType) -> PageTransitionType:
    if isinstance(kind, PageTransitionType):
        return kind
    if not isinstance(kind, str):
        raise TypeError("transition kind must be a string or PageTransitionType")
    key = kind.strip().lower().replace(" ", "_")
    key = _KIND_ALIASES.get(key, key)
    try:
        return PageTransitionType(key)
    except ValueError as exc:
        allowed = ", ".join(item.value for item in PageTransitionType)
        raise ValueError(f"unknown page transition {kind!r}; choose from: {allowed}") from exc


def _clamp01(value: float) -> float:
    if math.isnan(value):
        return 0.0
    if value < 0.0:
        return 0.0
    if value > 1.0:
        return 1.0
    return value


def _finite(value: Any, name: str) -> float:
    if isinstance(value, bool):
        raise TypeError(f"{name} must be a number")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise TypeError(f"{name} must be a number") from exc
    if not math.isfinite(number):
        raise ValueError(f"{name} must be finite")
    return number


@dataclass(frozen=True, slots=True)
class PageFrameState:
    """Visual state of one page layer for a renderer to apply."""

    opacity: float = 1.0
    offset_x: float = 0.0
    offset_y: float = 0.0
    scale: float = 1.0
    reveal: float = 1.0

    def __post_init__(self) -> None:
        values = (
            ("opacity", self.opacity),
            ("offset_x", self.offset_x),
            ("offset_y", self.offset_y),
            ("scale", self.scale),
            ("reveal", self.reveal),
        )
        for name, value in values:
            _finite(value, name)
        if not 0.0 <= self.opacity <= 1.0:
            raise ValueError("opacity must be in [0, 1]")
        if not 0.0 <= self.reveal <= 1.0:
            raise ValueError("reveal must be in [0, 1]")
        if self.scale <= 0.0:
            raise ValueError("scale must be greater than 0")

    @property
    def visible(self) -> bool:
        return self.opacity > 1e-6 and self.reveal > 1e-6

    def is_settled_incoming(self) -> bool:
        return (
            abs(self.opacity - 1.0) <= 1e-9
            and abs(self.offset_x) <= 1e-9
            and abs(self.offset_y) <= 1e-9
            and abs(self.scale - 1.0) <= 1e-9
            and abs(self.reveal - 1.0) <= 1e-9
        )


@dataclass(frozen=True, slots=True)
class PageLayer:
    """A page id paired with its current frame state and transition role."""

    page_id: str
    state: PageFrameState
    role: str = "current"


class PageTransition(Transition[tuple[PageLayer, ...]]):
    """Animate from ``from_page`` to ``to_page``.

    The value is an ordered tuple of :class:`PageLayer` records (outgoing
    layer first, incoming layer second).  Renderers can draw layers in order,
    skipping ``state.visible == False``.
    """

    def __init__(
        self,
        from_page: str,
        to_page: str,
        kind: str | PageTransitionType = "fade",
        duration: float | str = "base",
        *,
        delay: float = 0.0,
        easing: EasingSpec = "standard",
        distance: float = 20.0,
        scale_from: float = 0.94,
        reduced_motion: _ReducedSetting = None,
        env: Mapping[str, str] | None = None,
    ) -> None:
        if not isinstance(from_page, str) or not isinstance(to_page, str):
            raise TypeError("page ids must be strings")
        self.from_page = from_page
        self.to_page = to_page
        self.kind = _coerce_kind(kind)
        self.distance = _finite(distance, "distance")
        if self.distance < 0.0:
            raise ValueError("distance must be greater than or equal to 0")
        self.scale_from = _finite(scale_from, "scale_from")
        if self.scale_from <= 0.0:
            raise ValueError("scale_from must be greater than 0")
        resolved_duration = duration_seconds(duration, default="base")
        super().__init__(
            resolved_duration,
            delay=_finite(delay, "delay"),
            easing=easing,
            reduced_motion=reduced_motion,
            env=env,
        )

    def _default_state(self) -> PageFrameState:
        return PageFrameState()

    def at(self, progress: float) -> tuple[PageLayer, ...]:
        p = _clamp01(progress)
        outgoing = PageFrameState()
        incoming = PageFrameState()
        kind = self.kind

        if kind is PageTransitionType.CUT:
            outgoing = PageFrameState(opacity=0.0)
            incoming = PageFrameState()
        elif kind is PageTransitionType.FADE:
            outgoing = PageFrameState(opacity=_clamp01(1.0 - p))
            incoming = PageFrameState(opacity=p)
        elif kind is PageTransitionType.SLIDE_LEFT:
            outgoing = PageFrameState(offset_x=-self.distance * p)
            incoming = PageFrameState(offset_x=self.distance * (1.0 - p))
        elif kind is PageTransitionType.SLIDE_RIGHT:
            outgoing = PageFrameState(offset_x=self.distance * p)
            incoming = PageFrameState(offset_x=-self.distance * (1.0 - p))
        elif kind is PageTransitionType.SLIDE_UP:
            outgoing = PageFrameState(offset_y=-self.distance * p)
            incoming = PageFrameState(offset_y=self.distance * (1.0 - p))
        elif kind is PageTransitionType.SLIDE_DOWN:
            outgoing = PageFrameState(offset_y=self.distance * p)
            incoming = PageFrameState(offset_y=-self.distance * (1.0 - p))
        elif kind is PageTransitionType.WIPE:
            outgoing = PageFrameState()
            incoming = PageFrameState(reveal=p)
        elif kind is PageTransitionType.ZOOM:
            incoming_scale = self.scale_from + (1.0 - self.scale_from) * p
            outgoing_scale = 1.0 + (1.0 - self.scale_from) * 0.35 * p
            outgoing = PageFrameState(opacity=_clamp01(1.0 - p), scale=outgoing_scale)
            incoming = PageFrameState(opacity=p, scale=incoming_scale)

        layers: list[PageLayer] = []
        if self.from_page:
            layers.append(PageLayer(page_id=self.from_page, state=outgoing, role="outgoing"))
        if self.to_page:
            layers.append(PageLayer(page_id=self.to_page, state=incoming, role="incoming"))
        return tuple(layers)

    @property
    def layers(self) -> tuple[PageLayer, ...]:
        return self.value

    def visible_layers(self) -> tuple[PageLayer, ...]:
        return tuple(layer for layer in self.layers if layer.state.visible)

    @property
    def outgoing(self) -> PageLayer | None:
        for layer in self.value:
            if layer.role == "outgoing":
                return layer
        return None

    @property
    def incoming(self) -> PageLayer | None:
        for layer in self.value:
            if layer.role == "incoming":
                return layer
        return None


_CompleteCallback = Callable[[str, str], None]


class PageTransitionController:
    """Manage page navigation, transition lifecycle, history, and layers."""

    def __init__(
        self,
        initial_page: str = "home",
        *,
        default_transition: str | PageTransitionType = "fade",
        default_duration: float | str = "base",
        default_easing: EasingSpec = "standard",
        distance: float = 20.0,
        scale_from: float = 0.94,
        reduced_motion: _ReducedSetting = None,
        env: Mapping[str, str] | None = None,
    ) -> None:
        if not isinstance(initial_page, str) or not initial_page:
            raise ValueError("initial_page must be a non-empty string")
        self._initial_page = initial_page
        self._current_page = initial_page
        self._previous_page = initial_page
        self._history: list[str] = [initial_page]
        self._default_transition = _coerce_kind(default_transition)
        self._default_duration = duration_seconds(default_duration, default="base")
        self._default_easing = default_easing
        self._distance = _finite(distance, "distance")
        self._scale_from = _finite(scale_from, "scale_from")
        self._reduced_setting = reduced_motion
        self._env = env
        self._transition: PageTransition | None = None
        self._notified = True
        self._complete_callbacks: list[_CompleteCallback] = []

    # -- state ------------------------------------------------------------

    @property
    def current_page(self) -> str:
        return self._current_page

    @property
    def previous_page(self) -> str:
        return self._previous_page

    @property
    def active_page(self) -> str:
        """Destination page (the page that owns input after the transition)."""

        return self._current_page

    @property
    def history(self) -> tuple[str, ...]:
        return tuple(self._history)

    @property
    def transition(self) -> PageTransition | None:
        return self._transition

    @property
    def in_progress(self) -> bool:
        return self._transition is not None and not self._transition.done

    @property
    def reduced(self) -> bool:
        return resolve_reduced_motion(self._reduced_setting, env=self._env)

    def on_complete(self, callback: _CompleteCallback) -> _CompleteCallback:
        if not callable(callback):
            raise TypeError("callback must be callable")
        if callback not in self._complete_callbacks:
            self._complete_callbacks.append(callback)
        return callback

    def remove_complete_listener(self, callback: _CompleteCallback) -> bool:
        try:
            self._complete_callbacks.remove(callback)
        except ValueError:
            return False
        return True

    # -- navigation -------------------------------------------------------

    def navigate(
        self,
        to_page: str,
        transition: str | PageTransitionType | None = None,
        *,
        duration: float | str | None = None,
        easing: EasingSpec | None = None,
        distance: float | None = None,
        scale_from: float | None = None,
    ) -> PageTransition | None:
        """Navigate to ``to_page`` and return the started transition.

        Returns ``None`` when already on that page.  An in-progress transition
        is finished immediately before the new one begins.
        """

        if not isinstance(to_page, str) or not to_page:
            raise ValueError("to_page must be a non-empty string")
        if to_page == self._current_page and not self.in_progress:
            return None
        return self._navigate(
            to_page,
            transition=transition,
            duration=duration,
            easing=easing,
            distance=distance,
            scale_from=scale_from,
            record_history=True,
        )

    def _navigate(
        self,
        to_page: str,
        *,
        transition: str | PageTransitionType | None,
        duration: float | str | None,
        easing: EasingSpec | None,
        distance: float | None,
        scale_from: float | None,
        record_history: bool,
    ) -> PageTransition:
        if self._transition is not None and not self._transition.done:
            self._transition.finish()
            self._notify_complete()

        previous = self._current_page
        self._previous_page = previous
        self._current_page = to_page
        if record_history and (not self._history or self._history[-1] != to_page):
            self._history.append(to_page)

        kind = self._default_transition if transition is None else _coerce_kind(transition)
        duration_value = (
            self._default_duration
            if duration is None
            else duration_seconds(duration, default="base")
        )
        easing_value = self._default_easing if easing is None else easing
        distance_value = self._distance if distance is None else _finite(distance, "distance")
        scale_value = self._scale_from if scale_from is None else _finite(scale_from, "scale_from")
        resolved = PageTransition(
            from_page=previous,
            to_page=to_page,
            kind=kind,
            duration=duration_value,
            easing=easing_value,
            distance=distance_value,
            scale_from=scale_value,
            reduced_motion=self._reduced_setting,
            env=self._env,
        )
        self._transition = resolved
        self._notified = False
        if resolved.done:
            self._notify_complete()
        return resolved

    def back(
        self,
        transition: str | PageTransitionType | None = None,
        *,
        duration: float | str | None = None,
        easing: EasingSpec | None = None,
    ) -> PageTransition | None:
        """Return to the previous history entry (if any)."""

        if len(self._history) < 2:
            return None
        self._history.pop()
        target = self._history[-1]
        if target == self._current_page and not self.in_progress:
            return None
        return self._navigate(
            target,
            transition=transition,
            duration=duration,
            easing=easing,
            distance=None,
            scale_from=None,
            record_history=False,
        )

    # -- ticking ----------------------------------------------------------

    def update(self, dt: float) -> tuple[PageLayer, ...]:
        """Advance the active transition and return current layers."""

        if self._transition is not None:
            if not self._transition.done:
                self._transition.update(dt)
            if self._transition.done:
                self._notify_complete()
            return self._transition.value
        return self.layers()

    def advance(self, dt: float) -> tuple[PageLayer, ...]:
        return self.update(dt)

    def __call__(self, dt: float) -> tuple[PageLayer, ...]:
        return self.update(dt)

    def finish(self) -> None:
        """Complete the active transition immediately."""

        if self._transition is not None:
            self._transition.finish()
            self._notify_complete()

    def layers(self, *, include_hidden: bool = False) -> tuple[PageLayer, ...]:
        """Return layers for rendering (static current page if idle)."""

        if self._transition is not None:
            layers = self._transition.value
        else:
            layers = (
                PageLayer(
                    page_id=self._current_page,
                    state=PageFrameState(),
                    role="current",
                ),
            )
        if include_hidden:
            return layers
        return tuple(layer for layer in layers if layer.state.visible)

    def _notify_complete(self) -> None:
        if self._notified:
            return
        self._notified = True
        transition = self._transition
        if transition is None:
            return
        for callback in tuple(self._complete_callbacks):
            callback(transition.from_page, transition.to_page)
