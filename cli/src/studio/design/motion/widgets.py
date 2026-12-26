"""Widget enter/exit/focus motion with per-widget visual state.

:class:`WidgetMotionController` drives one widget's presence (enter/exit) and
focus intensity as delta-time channels.  It is renderer-agnostic: callers read
:attr:`WidgetMotionController.visual` (or the return value of ``update``) and
apply opacity/offsets/scale/focus styling in their TUI widget.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .constants import duration_seconds
from .easing import EasingSpec, clamp_unit, get_easing
from .reduced_motion import ReducedMotionConfig, resolve_reduced_motion

__all__ = [
    "WidgetVisual",
    "WidgetTransitionConfig",
    "WidgetMotionController",
]

_ReducedSetting = ReducedMotionConfig | str | bool | Mapping[str, Any] | None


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


def _normalise_offset(value: Any, name: str) -> tuple[float, float]:
    if isinstance(value, bool):
        raise TypeError(f"{name} must be a number or a 2-item sequence")
    if isinstance(value, (int, float)):
        return (0.0, _finite(value, name))
    if isinstance(value, (tuple, list)):
        if len(value) != 2:
            raise ValueError(f"{name} must contain exactly 2 values")
        return (_finite(value[0], f"{name}[0]"), _finite(value[1], f"{name}[1]"))
    raise TypeError(f"{name} must be a number or a 2-item sequence")


@dataclass(frozen=True, slots=True)
class WidgetVisual:
    """Resolved visual state for a widget at the current motion frame."""

    visible: bool
    opacity: float
    offset_x: float
    offset_y: float
    scale: float
    focus: float

    def __post_init__(self) -> None:
        if not isinstance(self.visible, bool):
            raise TypeError("visible must be a bool")
        for name, value in (
            ("opacity", self.opacity),
            ("offset_x", self.offset_x),
            ("offset_y", self.offset_y),
            ("scale", self.scale),
            ("focus", self.focus),
        ):
            _finite(value, name)
        if not 0.0 <= self.opacity <= 1.0:
            raise ValueError("opacity must be in [0, 1]")
        if not 0.0 <= self.focus <= 1.0:
            raise ValueError("focus must be in [0, 1]")
        if self.scale < 0.0:
            raise ValueError("scale must be greater than or equal to 0")

    @property
    def focus_strength(self) -> float:
        return self.focus

    @property
    def hidden(self) -> bool:
        return not self.visible

    @property
    def interactive(self) -> bool:
        """Visible and opaque enough to receive pointer/focus input."""

        return self.visible and self.opacity > 0.5


@dataclass(frozen=True, slots=True)
class WidgetTransitionConfig:
    """Durations, curves, and offsets for widget enter/exit/focus motion."""

    enter_duration: float = 0.18
    exit_duration: float = 0.12
    focus_duration: float = 0.12
    enter_easing: EasingSpec = "out"
    exit_easing: EasingSpec = "in"
    focus_easing: EasingSpec = "standard"
    enter_offset: tuple[float, float] = (0.0, 1.0)
    exit_offset: tuple[float, float] = (0.0, -1.0)
    enter_scale: float = 0.98
    exit_scale: float = 0.98

    def __post_init__(self) -> None:
        enter_ms = duration_seconds(self.enter_duration, default="base")
        exit_ms = duration_seconds(self.exit_duration, default="fast")
        focus_ms = duration_seconds(self.focus_duration, default="fast")
        object.__setattr__(self, "enter_duration", enter_ms)
        object.__setattr__(self, "exit_duration", exit_ms)
        object.__setattr__(self, "focus_duration", focus_ms)
        get_easing(self.enter_easing)
        get_easing(self.exit_easing)
        get_easing(self.focus_easing)
        object.__setattr__(
            self, "enter_offset", _normalise_offset(self.enter_offset, "enter_offset")
        )
        object.__setattr__(
            self, "exit_offset", _normalise_offset(self.exit_offset, "exit_offset")
        )
        enter_scale = _finite(self.enter_scale, "enter_scale")
        exit_scale = _finite(self.exit_scale, "exit_scale")
        if enter_scale <= 0.0:
            raise ValueError("enter_scale must be greater than 0")
        if exit_scale <= 0.0:
            raise ValueError("exit_scale must be greater than 0")
        object.__setattr__(self, "enter_scale", enter_scale)
        object.__setattr__(self, "exit_scale", exit_scale)


class WidgetMotionController:
    """Presence/focus animation controller for one widget."""

    def __init__(
        self,
        *,
        config: WidgetTransitionConfig | None = None,
        reduced_motion: _ReducedSetting = None,
        env: Mapping[str, str] | None = None,
        visible: bool = False,
        focused: bool = False,
        widget_id: str = "",
    ) -> None:
        if config is not None and not isinstance(config, WidgetTransitionConfig):
            raise TypeError("config must be a WidgetTransitionConfig or None")
        if not isinstance(visible, bool):
            raise TypeError("visible must be a bool")
        if not isinstance(focused, bool):
            raise TypeError("focused must be a bool")
        self._config = config or WidgetTransitionConfig()
        self._reduced = resolve_reduced_motion(reduced_motion, env=env)
        self._enter_easing = get_easing(self._config.enter_easing)
        self._exit_easing = get_easing(self._config.exit_easing)
        self._focus_easing = get_easing(self._config.focus_easing)
        self._widget_id = str(widget_id)
        self._presence = 1.0 if visible else 0.0
        self._presence_target = 1.0 if visible else 0.0
        self._focus = 1.0 if focused else 0.0
        self._focus_target = 1.0 if focused else 0.0
        self._direction = 1 if visible else -1
        if visible:
            self._state = "visible"
        else:
            self._state = "hidden"

    # -- properties -------------------------------------------------------

    @property
    def widget_id(self) -> str:
        return self._widget_id

    @property
    def config(self) -> WidgetTransitionConfig:
        return self._config

    @property
    def reduced(self) -> bool:
        return self._reduced

    @property
    def presence(self) -> float:
        return self._presence

    @property
    def focus(self) -> float:
        return self._focus

    @property
    def state(self) -> str:
        """One of ``hidden``, ``entering``, ``visible``, ``exiting``."""

        return self._state

    @property
    def target_visible(self) -> bool:
        return self._presence_target >= 0.5

    @property
    def target_focused(self) -> bool:
        return self._focus_target >= 0.5

    @property
    def visible(self) -> bool:
        return self._presence > 0.0

    @property
    def is_animating(self) -> bool:
        return (
            abs(self._presence - self._presence_target) > 1e-9
            or abs(self._focus - self._focus_target) > 1e-9
        )

    @property
    def done(self) -> bool:
        return not self.is_animating

    @property
    def visual(self) -> WidgetVisual:
        return self._compute_visual()

    # -- presence ---------------------------------------------------------

    def enter(self, *, immediate: bool = False) -> "WidgetMotionController":
        """Animate the widget into view."""

        if immediate or self._reduced:
            self._presence = 1.0
            self._presence_target = 1.0
            self._direction = 1
            self._state = "visible"
            return self
        self._presence_target = 1.0
        self._direction = 1
        if self._presence >= 1.0 - 1e-9:
            self._presence = 1.0
            self._state = "visible"
        else:
            self._state = "entering"
        return self

    def exit(self, *, immediate: bool = False) -> "WidgetMotionController":
        """Animate the widget out of view."""

        if immediate or self._reduced:
            self._presence = 0.0
            self._presence_target = 0.0
            self._direction = -1
            self._state = "hidden"
            return self
        self._presence_target = 0.0
        self._direction = -1
        if self._presence <= 1e-9:
            self._presence = 0.0
            self._state = "hidden"
        else:
            self._state = "exiting"
        return self

    def show(self, *, immediate: bool = False) -> "WidgetMotionController":
        return self.enter(immediate=immediate)

    def hide(self, *, immediate: bool = False) -> "WidgetMotionController":
        return self.exit(immediate=immediate)

    def set_visible(self, visible: bool, *, immediate: bool = False) -> "WidgetMotionController":
        if not isinstance(visible, bool):
            raise TypeError("visible must be a bool")
        return self.enter(immediate=immediate) if visible else self.exit(immediate=immediate)

    # -- focus ------------------------------------------------------------

    def focus(self, *, immediate: bool = False) -> "WidgetMotionController":
        if immediate or self._reduced:
            self._focus = 1.0
            self._focus_target = 1.0
        elif self._config.focus_duration <= 0.0:
            self._focus = 1.0
            self._focus_target = 1.0
        else:
            self._focus_target = 1.0
        return self

    def blur(self, *, immediate: bool = False) -> "WidgetMotionController":
        if immediate or self._reduced:
            self._focus = 0.0
            self._focus_target = 0.0
        elif self._config.focus_duration <= 0.0:
            self._focus = 0.0
            self._focus_target = 0.0
        else:
            self._focus_target = 0.0
        return self

    def set_focus(self, focused: bool, *, immediate: bool = False) -> "WidgetMotionController":
        if not isinstance(focused, bool):
            raise TypeError("focused must be a bool")
        return self.focus(immediate=immediate) if focused else self.blur(immediate=immediate)

    # -- ticking ----------------------------------------------------------

    def update(self, dt: float) -> WidgetVisual:
        delta = _finite(dt, "dt")
        if delta < 0.0:
            raise ValueError("dt must be greater than or equal to 0")
        if self._reduced:
            self.finish()
            return self._compute_visual()

        if self._presence < self._presence_target:
            duration = self._config.enter_duration
            if duration <= 0.0:
                self._presence = self._presence_target
            else:
                self._presence = min(
                    self._presence_target, self._presence + delta / duration
                )
        elif self._presence > self._presence_target:
            duration = self._config.exit_duration
            if duration <= 0.0:
                self._presence = self._presence_target
            else:
                self._presence = max(
                    self._presence_target, self._presence - delta / duration
                )
        if abs(self._presence - self._presence_target) <= 1e-9:
            self._presence = self._presence_target
            self._direction = 1 if self._presence_target >= 0.5 else -1
            self._state = "visible" if self._presence_target >= 0.5 else "hidden"

        if self._focus < self._focus_target:
            duration = self._config.focus_duration
            if duration <= 0.0:
                self._focus = self._focus_target
            else:
                self._focus = min(self._focus_target, self._focus + delta / duration)
        elif self._focus > self._focus_target:
            duration = self._config.focus_duration
            if duration <= 0.0:
                self._focus = self._focus_target
            else:
                self._focus = max(self._focus_target, self._focus - delta / duration)
        if abs(self._focus - self._focus_target) <= 1e-9:
            self._focus = self._focus_target
        return self._compute_visual()

    def advance(self, dt: float) -> WidgetVisual:
        return self.update(dt)

    def __call__(self, dt: float) -> WidgetVisual:
        return self.update(dt)

    def finish(self) -> WidgetVisual:
        """Jump presence/focus to their targets."""

        self._presence = self._presence_target
        self._focus = self._focus_target
        self._direction = 1 if self._presence >= 0.5 else -1
        if self._presence >= 0.5:
            self._state = "visible"
        elif self._presence <= 0.0:
            self._state = "hidden"
        return self._compute_visual()

    def reset(self, *, visible: bool = False, focused: bool = False) -> WidgetVisual:
        self._presence = 1.0 if visible else 0.0
        self._presence_target = self._presence
        self._focus = 1.0 if focused else 0.0
        self._focus_target = self._focus
        self._direction = 1 if visible else -1
        self._state = "visible" if visible else "hidden"
        return self._compute_visual()

    # -- visual computation ----------------------------------------------

    def _compute_visual(self) -> WidgetVisual:
        presence = clamp_unit(self._presence)
        if self._direction >= 0:
            eased = float(self._enter_easing(presence))
            opacity = eased
            offset = self._config.enter_offset
            offset_x = offset[0] * (1.0 - eased)
            offset_y = offset[1] * (1.0 - eased)
            scale = self._config.enter_scale + (1.0 - self._config.enter_scale) * eased
        else:
            exit_progress = clamp_unit(1.0 - presence)
            eased = float(self._exit_easing(exit_progress))
            opacity = 1.0 - eased
            offset = self._config.exit_offset
            offset_x = offset[0] * eased
            offset_y = offset[1] * eased
            scale = 1.0 + (self._config.exit_scale - 1.0) * eased
        focus = float(self._focus_easing(clamp_unit(self._focus)))
        opacity = max(0.0, min(1.0, opacity))
        focus = max(0.0, min(1.0, focus))
        return WidgetVisual(
            visible=self._presence > 1e-9,
            opacity=opacity,
            offset_x=offset_x,
            offset_y=offset_y,
            scale=max(0.0, scale),
            focus=focus,
        )
