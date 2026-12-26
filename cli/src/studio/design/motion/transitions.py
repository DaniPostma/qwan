"""Composable transition primitives for the Studio TUI.

All timed transitions share a base class that handles duration, delay, easing,
delta-time advancement, completion, seeking, and reduced-motion resolution.
Transitions are advanced explicitly with ``update(dt)`` (or by registering
them as frame callbacks) and never touch an event loop.
"""

from __future__ import annotations

import math
from abc import ABC, abstractmethod
from collections.abc import Mapping
from typing import Any, Generic, TypeVar

from .colors import Color, ColorLike, format_color, mix_colors, parse_color
from .easing import Easing, EasingSpec, clamp_unit, get_easing
from .reduced_motion import ReducedMotionConfig, resolve_reduced_motion
from .spring import SpringConfig, SpringSolver

__all__ = [
    "Transition",
    "FadeTransition",
    "SlideTransition",
    "ColorTransition",
    "SizeTransition",
    "ProgressTransition",
    "ProgressSmoother",
    "SpringTransition",
]

T = TypeVar("T")
_ReducedSetting = ReducedMotionConfig | str | bool | Mapping[str, Any] | None


def _validate_duration(value: float, name: str) -> float:
    if isinstance(value, bool):
        raise TypeError(f"{name} must be a number")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise TypeError(f"{name} must be a number") from exc
    if not math.isfinite(number) or number < 0.0:
        raise ValueError(f"{name} must be a finite number greater than or equal to 0")
    return number


def _finite_float(value: Any, name: str) -> float:
    if isinstance(value, bool):
        raise TypeError(f"{name} must be a number")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise TypeError(f"{name} must be a number") from exc
    if not math.isfinite(number):
        raise ValueError(f"{name} must be finite")
    return number


def _clamp(value: float, lower: float, upper: float) -> float:
    if math.isnan(value):
        return lower
    if value < lower:
        return lower
    if value > upper:
        return upper
    return value


def _normalise_vector(
    value: Any,
    name: str,
    *,
    scalar: str = "x",
) -> tuple[float, float]:
    if isinstance(value, bool):
        raise TypeError(f"{name} must be a number or a 2-item sequence")
    if isinstance(value, (int, float)):
        number = _finite_float(value, name)
        if scalar == "both":
            return (number, number)
        return (number, 0.0)
    if isinstance(value, (tuple, list)):
        if len(value) != 2:
            raise ValueError(f"{name} must contain exactly 2 values")
        return (
            _finite_float(value[0], f"{name}[0]"),
            _finite_float(value[1], f"{name}[1]"),
        )
    raise TypeError(f"{name} must be a number or a 2-item sequence")


class Transition(ABC, Generic[T]):
    """Base class for time-based transitions.

    When reduced motion resolves true, the transition has zero effective
    duration/delay and immediately reports its final value and ``done == True``.
    """

    def __init__(
        self,
        duration: float = 0.18,
        *,
        delay: float = 0.0,
        easing: EasingSpec = "standard",
        reduced_motion: _ReducedSetting = None,
        env: Mapping[str, str] | None = None,
    ) -> None:
        requested_duration = _validate_duration(duration, "duration")
        requested_delay = _validate_duration(delay, "delay")
        self._requested_duration = requested_duration
        self._requested_delay = requested_delay
        self._easing_fn: Easing = get_easing(easing)
        self._reduced = resolve_reduced_motion(reduced_motion, env=env)
        if self._reduced:
            self._duration = 0.0
            self._delay = 0.0
        else:
            self._duration = requested_duration
            self._delay = requested_delay
        self._elapsed = 0.0

    # -- timing -----------------------------------------------------------

    @property
    def reduced(self) -> bool:
        return self._reduced

    @property
    def requested_duration(self) -> float:
        return self._requested_duration

    @property
    def requested_delay(self) -> float:
        return self._requested_delay

    @property
    def duration(self) -> float:
        return self._duration

    @property
    def delay(self) -> float:
        return self._delay

    @property
    def total_duration(self) -> float:
        return self._delay + self._duration

    @property
    def elapsed(self) -> float:
        return self._elapsed

    @property
    def easing_fn(self) -> Easing:
        return self._easing_fn

    @property
    def progress(self) -> float:
        total = self._delay + self._duration
        if total <= 0.0:
            return 1.0
        if self._elapsed >= total:
            return 1.0
        if self._duration <= 0.0:
            return 1.0 if self._elapsed >= self._delay else 0.0
        if self._elapsed <= self._delay:
            return 0.0
        return clamp_unit((self._elapsed - self._delay) / self._duration)

    @property
    def eased_progress(self) -> float:
        return float(self._easing_fn(self.progress))

    @property
    def done(self) -> bool:
        return self._elapsed >= self.total_duration - 1e-12

    @property
    def value(self) -> T:
        return self.at(self.eased_progress)

    # -- sampling ---------------------------------------------------------

    @abstractmethod
    def at(self, progress: float) -> T:
        """Return the transition value at eased ``progress``."""

        raise NotImplementedError("Transition subclasses must implement at()")

    def update(self, dt: float) -> T:
        delta = _finite_float(dt, "dt")
        if delta < 0.0:
            raise ValueError("dt must be greater than or equal to 0")
        if self._elapsed < self.total_duration:
            self._elapsed = min(self.total_duration, self._elapsed + delta)
        return self.value

    def advance(self, dt: float) -> T:
        return self.update(dt)

    def __call__(self, dt: float) -> T:
        """Allow a transition to be registered directly as a frame callback."""

        return self.update(dt)

    def seek(self, seconds: float) -> T:
        value = _finite_float(seconds, "seconds")
        if value < 0.0:
            raise ValueError("seconds must be greater than or equal to 0")
        self._elapsed = min(self.total_duration, value)
        return self.value

    def finish(self) -> T:
        self._elapsed = self.total_duration
        return self.value

    def reset(self) -> None:
        self._elapsed = 0.0


class FadeTransition(Transition[float]):
    """Animate an opacity value between ``start`` and ``end`` in ``[0, 1]``."""

    def __init__(
        self,
        start: float = 0.0,
        end: float = 1.0,
        duration: float = 0.18,
        *,
        delay: float = 0.0,
        easing: EasingSpec = "out",
        reduced_motion: _ReducedSetting = None,
        env: Mapping[str, str] | None = None,
    ) -> None:
        first = _finite_float(start, "start")
        last = _finite_float(end, "end")
        if first < 0.0 or first > 1.0:
            raise ValueError("start opacity must be in [0, 1]")
        if last < 0.0 or last > 1.0:
            raise ValueError("end opacity must be in [0, 1]")
        self.start = first
        self.end = last
        super().__init__(
            duration,
            delay=delay,
            easing=easing,
            reduced_motion=reduced_motion,
            env=env,
        )

    def at(self, progress: float) -> float:
        raw = self.start + (self.end - self.start) * progress
        return _clamp(raw, 0.0, 1.0)

    @property
    def opacity(self) -> float:
        return self.value

    @property
    def alpha(self) -> float:
        return self.value


def _direction_vector(direction: str, distance: float) -> tuple[float, float]:
    key = direction.strip().lower().replace("-", "_").replace(" ", "_")
    amount = _finite_float(distance, "distance")
    if key == "left":
        return (-amount, 0.0)
    if key == "right":
        return (amount, 0.0)
    if key == "up":
        return (0.0, -amount)
    if key == "down":
        return (0.0, amount)
    raise ValueError("direction must be one of: left, right, up, down")


class SlideTransition(Transition[tuple[float, float]]):
    """Animate a 2D ``(x, y)`` offset (floats; round at the render boundary)."""

    def __init__(
        self,
        start: Any = (0.0, 0.0),
        end: Any = (-1.0, 0.0),
        duration: float = 0.18,
        *,
        delay: float = 0.0,
        easing: EasingSpec = "out",
        reduced_motion: _ReducedSetting = None,
        env: Mapping[str, str] | None = None,
    ) -> None:
        self.start = _normalise_vector(start, "start", scalar="x")
        self.end = _normalise_vector(end, "end", scalar="x")
        super().__init__(
            duration,
            delay=delay,
            easing=easing,
            reduced_motion=reduced_motion,
            env=env,
        )

    def at(self, progress: float) -> tuple[float, float]:
        return (
            self.start[0] + (self.end[0] - self.start[0]) * progress,
            self.start[1] + (self.end[1] - self.start[1]) * progress,
        )

    @property
    def offset(self) -> tuple[float, float]:
        return self.value

    @property
    def x(self) -> float:
        return self.value[0]

    @property
    def y(self) -> float:
        return self.value[1]

    @classmethod
    def slide_in(
        cls,
        direction: str = "left",
        distance: float = 1.0,
        **kwargs: Any,
    ) -> "SlideTransition":
        dx, dy = _direction_vector(direction, distance)
        return cls(start=(dx, dy), end=(0.0, 0.0), **kwargs)

    @classmethod
    def slide_out(
        cls,
        direction: str = "left",
        distance: float = 1.0,
        **kwargs: Any,
    ) -> "SlideTransition":
        dx, dy = _direction_vector(direction, distance)
        return cls(start=(0.0, 0.0), end=(dx, dy), **kwargs)


_HEX_DIGITS = frozenset("0123456789abcdef")


def _looks_like_hex(text: str) -> bool:
    stripped = text.strip().lower()
    if stripped.startswith("#"):
        return True
    return len(stripped) in (6, 8) and all(ch in _HEX_DIGITS for ch in stripped)


_OUTPUT_ALIASES = {
    "colour": "color",
    "colour256": "color256",
    "#": "hex",
    "ansi_name": "ansi",
    "name": "ansi",
    "ansi_color": "ansi",
    "sgr": "ansi_code",
}


class ColorTransition(Transition[Any]):
    """Interpolate between two colour-like values in sRGB space.

    ``output="auto"`` keeps the representation of the start value (hex stays
    hex, rgb() stays rgb(), ``color(n)`` stays ``color(n)``, integer palette
    index stays an int, named ANSI stays a name).  Explicit output styles are
    those accepted by :func:`colors.format_color`.
    """

    def __init__(
        self,
        start: ColorLike,
        end: ColorLike,
        duration: float = 0.18,
        *,
        delay: float = 0.0,
        easing: EasingSpec = "standard",
        output: str = "auto",
        reduced_motion: _ReducedSetting = None,
        env: Mapping[str, str] | None = None,
    ) -> None:
        self.start = start
        self.end = end
        self._start_color = parse_color(start)
        self._end_color = parse_color(end)
        key = output.strip().lower().replace("-", "_")
        key = _OUTPUT_ALIASES.get(key, key)
        allowed = {
            "auto",
            "color",
            "hex",
            "hex6",
            "hex8",
            "256",
            "color256",
            "ansi",
            "ansi_code",
            "sgr_escape",
            "rgb",
            "rgba",
        }
        if key not in allowed:
            raise ValueError(
                f"unknown colour output {output!r}; choose from: "
                + ", ".join(sorted(allowed))
            )
        self.output = key
        self._include_alpha = not (
            self._start_color.is_opaque and self._end_color.is_opaque
        )
        super().__init__(
            duration,
            delay=delay,
            easing=easing,
            reduced_motion=reduced_motion,
            env=env,
        )

    @property
    def start_color(self) -> Color:
        return self._start_color

    @property
    def end_color(self) -> Color:
        return self._end_color

    def at(self, progress: float) -> Any:
        mixed = mix_colors(self._start_color, self._end_color, progress)
        if self.output != "auto":
            return format_color(
                mixed,
                self.output,
                include_alpha=self._include_alpha if self.output == "hex" else None,
            )
        start = self.start
        if isinstance(start, Color):
            return mixed
        if isinstance(start, int) and not isinstance(start, bool):
            return mixed.to_256()
        if isinstance(start, str):
            lower = start.strip().lower()
            if _looks_like_hex(start):
                return mixed.to_hex(
                    include_alpha=True if self._include_alpha else False
                )
            if lower.startswith("rgba("):
                return (
                    f"rgba({mixed.r}, {mixed.g}, {mixed.b}, "
                    f"{round(mixed.a, 3)})"
                )
            if lower.startswith("rgb("):
                return f"rgb({mixed.r}, {mixed.g}, {mixed.b})"
            if lower.startswith("color(") or lower.startswith("color256("):
                return f"color({mixed.to_256()})"
            if lower.startswith("ansi(") or lower.startswith("ansi:"):
                return mixed.to_ansi_name()
            return mixed.to_ansi_name()
        return mixed


class SizeTransition(Transition[tuple[float, float]]):
    """Animate a ``(width, height)`` size, clamped to ``minimum``."""

    def __init__(
        self,
        start: Any = (0.0, 0.0),
        end: Any = (1.0, 1.0),
        duration: float = 0.18,
        *,
        delay: float = 0.0,
        easing: EasingSpec = "out",
        minimum: float = 0.0,
        reduced_motion: _ReducedSetting = None,
        env: Mapping[str, str] | None = None,
    ) -> None:
        self.minimum = _finite_float(minimum, "minimum")
        self.start = _normalise_vector(start, "start", scalar="both")
        self.end = _normalise_vector(end, "end", scalar="both")
        if self.start[0] < self.minimum or self.start[1] < self.minimum:
            raise ValueError("start dimensions must be greater than or equal to minimum")
        if self.end[0] < self.minimum or self.end[1] < self.minimum:
            raise ValueError("end dimensions must be greater than or equal to minimum")
        super().__init__(
            duration,
            delay=delay,
            easing=easing,
            reduced_motion=reduced_motion,
            env=env,
        )

    def at(self, progress: float) -> tuple[float, float]:
        width = self.start[0] + (self.end[0] - self.start[0]) * progress
        height = self.start[1] + (self.end[1] - self.start[1]) * progress
        if math.isnan(width):
            width = self.minimum
        if math.isnan(height):
            height = self.minimum
        return (max(self.minimum, width), max(self.minimum, height))

    @property
    def width(self) -> float:
        return self.value[0]

    @property
    def height(self) -> float:
        return self.value[1]


class ProgressTransition(Transition[float]):
    """Eased scalar progress animation (e.g. a determinate progress bar)."""

    def __init__(
        self,
        start: float = 0.0,
        end: float = 1.0,
        duration: float = 0.28,
        *,
        delay: float = 0.0,
        easing: EasingSpec = "standard",
        minimum: float = 0.0,
        maximum: float = 1.0,
        reduced_motion: _ReducedSetting = None,
        env: Mapping[str, str] | None = None,
    ) -> None:
        self.minimum = _finite_float(minimum, "minimum")
        self.maximum = _finite_float(maximum, "maximum")
        if self.minimum > self.maximum:
            raise ValueError("minimum must be less than or equal to maximum")
        self.start = _clamp(_finite_float(start, "start"), self.minimum, self.maximum)
        self.end = _clamp(_finite_float(end, "end"), self.minimum, self.maximum)
        super().__init__(
            duration,
            delay=delay,
            easing=easing,
            reduced_motion=reduced_motion,
            env=env,
        )

    def at(self, progress: float) -> float:
        raw = self.start + (self.end - self.start) * progress
        return _clamp(raw, self.minimum, self.maximum)

    @property
    def progress_value(self) -> float:
        return self.value


class ProgressSmoother:
    """Spring-smoothed progress value for bars, meters, and counters.

    The visible value chases ``target`` with a damped spring (critical by
    default, so no overshoot) and is clamped to ``[minimum, maximum]``.
    """

    def __init__(
        self,
        initial: float = 0.0,
        *,
        target: float | None = None,
        response: float = 0.25,
        damping_ratio: float = 1.0,
        minimum: float = 0.0,
        maximum: float = 1.0,
        rest_distance: float = 0.0005,
        rest_velocity: float = 0.005,
        reduced_motion: _ReducedSetting = None,
        env: Mapping[str, str] | None = None,
    ) -> None:
        lower = _finite_float(minimum, "minimum")
        upper = _finite_float(maximum, "maximum")
        if lower > upper:
            raise ValueError("minimum must be less than or equal to maximum")
        self._minimum = lower
        self._maximum = upper
        self._reduced = resolve_reduced_motion(reduced_motion, env=env)
        first = self._clamp(_finite_float(initial, "initial"))
        wanted = first if target is None else self._clamp(_finite_float(target, "target"))
        config = SpringConfig.from_response(
            response=response,
            damping_ratio=damping_ratio,
            rest_distance=rest_distance,
            rest_velocity=rest_velocity,
        )
        if self._reduced:
            first = wanted
        self._solver = SpringSolver(initial=first, config=config, target=wanted)

    def _clamp(self, value: float) -> float:
        if value < self._minimum:
            return self._minimum
        if value > self._maximum:
            return self._maximum
        return value

    @property
    def reduced(self) -> bool:
        return self._reduced

    @property
    def minimum(self) -> float:
        return self._minimum

    @property
    def maximum(self) -> float:
        return self._maximum

    @property
    def target(self) -> float:
        return self._solver.target

    @property
    def raw_position(self) -> float:
        return self._solver.position

    @property
    def value(self) -> float:
        return self._clamp(self._solver.position)

    @property
    def progress(self) -> float:
        return self.value

    @property
    def is_settled(self) -> bool:
        return self._solver.is_settled

    @property
    def solver(self) -> SpringSolver:
        return self._solver

    def set_target(self, value: float, *, immediate: bool = False) -> float:
        wanted = self._clamp(_finite_float(value, "value"))
        if immediate or self._reduced:
            self._solver.snap(wanted)
        else:
            self._solver.set_target(wanted)
        return self.value

    def retarget(self, value: float, *, immediate: bool = False) -> float:
        return self.set_target(value, immediate=immediate)

    def advance(self, dt: float) -> float:
        if not self._reduced:
            self._solver.step(dt)
        return self.value

    def update(self, dt: float) -> float:
        return self.advance(dt)

    def __call__(self, dt: float) -> float:
        return self.advance(dt)

    def snap(self, value: float | None = None) -> float:
        if value is None:
            self._solver.snap()
        else:
            self._solver.snap(self._clamp(_finite_float(value, "value")))
        return self.value


class SpringTransition:
    """A scalar value driven by a retargetable damped spring."""

    def __init__(
        self,
        initial: float = 0.0,
        target: float | None = None,
        *,
        config: SpringConfig | None = None,
        reduced_motion: _ReducedSetting = None,
        env: Mapping[str, str] | None = None,
    ) -> None:
        self._reduced = resolve_reduced_motion(reduced_motion, env=env)
        self._config = config or SpringConfig()
        start = _finite_float(initial, "initial")
        wanted = start if target is None else _finite_float(target, "target")
        if self._reduced:
            start = wanted
        self._solver = SpringSolver(initial=start, target=wanted, config=self._config)

    @property
    def reduced(self) -> bool:
        return self._reduced

    @property
    def value(self) -> float:
        return self._solver.position

    @property
    def target(self) -> float:
        return self._solver.target

    @property
    def velocity(self) -> float:
        return self._solver.velocity

    @property
    def is_settled(self) -> bool:
        return self._solver.is_settled

    @property
    def done(self) -> bool:
        return self._solver.is_settled

    @property
    def solver(self) -> SpringSolver:
        return self._solver

    def set_target(self, target: float, *, velocity: float | None = None) -> float:
        wanted = _finite_float(target, "target")
        if self._reduced:
            return self._solver.snap(wanted)
        self._solver.set_target(wanted, velocity=velocity)
        return self.value

    def retarget(self, target: float, *, velocity: float | None = None) -> float:
        return self.set_target(target, velocity=velocity)

    def advance(self, dt: float) -> float:
        if not self._reduced:
            self._solver.step(dt)
        return self.value

    def update(self, dt: float) -> float:
        return self.advance(dt)

    def __call__(self, dt: float) -> float:
        return self.advance(dt)

    def finish(self) -> float:
        return self._solver.snap()

    def snap(self, value: float | None = None) -> float:
        if value is None:
            return self._solver.snap()
        return self._solver.snap(_finite_float(value, "value"))

    def reset(self, initial: float, target: float | None = None) -> None:
        wanted = initial if target is None else target
        self._solver.reset(initial=initial, target=wanted)
