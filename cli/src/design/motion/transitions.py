"""Composable transition primitives for the TUI.

All timed transitions share a small base class that handles duration, delay,
easing, delta-time advancement, completion, and reduced-motion resolution.
They are advanced explicitly with ``update(dt)`` (or by registering the
transition itself as a scheduler callback) and never touch an event loop.

Provided primitives:

- :class:`FadeTransition` -- opacity between two values in ``[0, 1]``
- :class:`SlideTransition` -- 2D offset in cells/units
- :class:`ColorTransition` -- colour mixing for hex, xterm-256, ANSI names/codes
- :class:`SizeTransition` -- width/height interpolation
- :class:`ProgressSmoother` -- spring-smoothed progress for bars and meters
"""

from __future__ import annotations

import math
from abc import ABC, abstractmethod
from collections.abc import Mapping
from typing import Any, Generic, TypeVar

from .colors import Color, ColorLike, mix_colors, parse_color
from .easing import Easing, EasingSpec, clamp_unit, get_easing
from .reduced_motion import ReducedMotionConfig, resolve_reduced_motion
from .spring import SpringConfig, SpringSolver

__all__ = [
    "Transition",
    "FadeTransition",
    "SlideTransition",
    "ColorTransition",
    "SizeTransition",
    "ProgressSmoother",
]

T = TypeVar("T")
_ReducedSetting = ReducedMotionConfig | str | bool | Mapping[str, Any] | None


def _validate_duration(value: float, name: str) -> float:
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
    """Normalise a scalar or 2-item sequence to ``(x, y)`` floats.

    ``scalar="x"`` maps a number to ``(n, 0)``; ``scalar="both"`` maps it to
    ``(n, n)``.
    """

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

    Parameters
    ----------
    duration:
        Transition duration in seconds (after any delay).
    delay:
        Seconds to hold at the start value before animating.
    easing:
        Registry name or callable from :mod:`design.motion.easing`.
    reduced_motion:
        Explicit reduced-motion override/config.  When omitted, the environment
        (``QWAN_REDUCED_MOTION`` / ``QWAN_REDUCE_MOTION``) is consulted.  When
        reduced motion resolves true, the transition has zero duration/delay
        and immediately reports its final value and ``done == True``.
    env:
        Optional environment mapping used instead of ``os.environ`` when
        resolving reduced motion (useful for tests and config injection).
    """

    def __init__(
        self,
        duration: float = 0.2,
        *,
        delay: float = 0.0,
        easing: EasingSpec = "cubic_in_out",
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
        """Effective duration (zero under reduced motion)."""

        return self._duration

    @property
    def delay(self) -> float:
        """Effective delay (zero under reduced motion)."""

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
        """Linear timeline progress in ``[0, 1]`` including delay."""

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
        """Eased progress (may overshoot for spring/back curves)."""

        return float(self._easing_fn(self.progress))

    @property
    def done(self) -> bool:
        return self._elapsed >= self.total_duration

    @property
    def value(self) -> T:
        return self.at(self.eased_progress)

    # -- sampling ---------------------------------------------------------

    @abstractmethod
    def at(self, progress: float) -> T:
        """Return the transition value at eased ``progress``."""

        raise NotImplementedError("Transition subclasses must implement at()")

    def update(self, dt: float) -> T:
        """Advance by ``dt`` seconds and return the current value."""

        delta = _finite_float(dt, "dt")
        if delta < 0.0:
            raise ValueError("dt must be greater than or equal to 0")
        if self._elapsed < self.total_duration:
            self._elapsed = min(self.total_duration, self._elapsed + delta)
        return self.value

    def advance(self, dt: float) -> T:
        """Alias for :meth:`update`."""

        return self.update(dt)

    def __call__(self, dt: float) -> T:
        """Allow a transition to be registered directly as a frame callback."""

        return self.update(dt)

    def seek(self, seconds: float) -> T:
        """Jump to an absolute elapsed time and return the value."""

        value = _finite_float(seconds, "seconds")
        if value < 0.0:
            raise ValueError("seconds must be greater than or equal to 0")
        self._elapsed = min(self.total_duration, value)
        return self.value

    def finish(self) -> T:
        """Complete immediately and return the final value."""

        self._elapsed = self.total_duration
        return self.value

    def reset(self) -> None:
        """Rewind to the start value."""

        self._elapsed = 0.0


class FadeTransition(Transition[float]):
    """Animate an opacity value between ``start`` and ``end`` (both 0..1)."""

    def __init__(
        self,
        start: float = 0.0,
        end: float = 1.0,
        duration: float = 0.18,
        *,
        delay: float = 0.0,
        easing: EasingSpec = "cubic_out",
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
        # Opacity is always clamped even when the easing overshoots.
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
    """Animate a 2D ``(x, y)`` offset.

    A scalar start/end is treated as a horizontal (x) offset.  Tuples/lists are
    used as ``(x, y)`` directly, usually in terminal cells.  Values are floats
    and may overshoot; round at the rendering boundary.
    """

    def __init__(
        self,
        start: Any = (0.0, 0.0),
        end: Any = (-1.0, 0.0),
        duration: float = 0.2,
        *,
        delay: float = 0.0,
        easing: EasingSpec = "cubic_out",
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
        """Start offset ``distance`` cells in ``direction`` and move to (0, 0)."""

        dx, dy = _direction_vector(direction, distance)
        return cls(start=(dx, dy), end=(0.0, 0.0), **kwargs)

    @classmethod
    def slide_out(
        cls,
        direction: str = "left",
        distance: float = 1.0,
        **kwargs: Any,
    ) -> "SlideTransition":
        """Move from (0, 0) to an offset ``distance`` cells in ``direction``."""

        dx, dy = _direction_vector(direction, distance)
        return cls(start=(0.0, 0.0), end=(dx, dy), **kwargs)


def _is_hex_text(value: str) -> bool:
    text = value.strip().lower()
    if text.startswith("#"):
        return True
    if len(text) not in (3, 4, 6, 8):
        return False
    if not all(character in "0123456789abcdef" for character in text):
        return False
    if text.isdigit():
        return len(text) in (6, 8)
    return True


_COLOR_OUTPUTS = frozenset(
    {
        "auto",
        "color",
        "hex",
        "hex6",
        "hex8",
        "256",
        "color256",
        "ansi",
        "ansi_name",
        "name",
        "ansi_code",
        "sgr",
        "sgr_escape",
        "rgb",
        "rgba",
    }
)
_COLOR_OUTPUT_ALIASES = {
    "colour": "color",
    "colour256": "color256",
    "#": "hex",
    "ansi-color": "ansi",
}


def _format_color_output(
    mixed: Color,
    output: str,
    *,
    start_raw: Any,
    include_alpha: bool,
) -> Color | str | int:
    if output == "color":
        return mixed
    if output == "hex":
        return mixed.to_hex(include_alpha=include_alpha)
    if output == "hex6":
        return mixed.to_hex(include_alpha=False)
    if output == "hex8":
        return mixed.to_hex(include_alpha=True)
    if output == "256":
        return mixed.to_256()
    if output == "color256":
        return f"color({mixed.to_256()})"
    if output in ("ansi", "ansi_name", "name"):
        return mixed.to_ansi_name()
    if output in ("ansi_code", "sgr"):
        return str(mixed.to_ansi_code())
    if output == "sgr_escape":
        return f"\x1b[{mixed.to_ansi_code()}m"
    if output == "rgb":
        return f"rgb({mixed.r}, {mixed.g}, {mixed.b})"
    if output == "rgba":
        return f"rgba({mixed.r}, {mixed.g}, {mixed.b}, {round(mixed.a, 3)})"

    # output == "auto": mirror the representation of the start value.
    if isinstance(start_raw, Color):
        return mixed
    if isinstance(start_raw, int) and not isinstance(start_raw, bool):
        return mixed.to_256()
    if isinstance(start_raw, str):
        lower = start_raw.strip().lower()
        if _is_hex_text(lower):
            return mixed.to_hex(include_alpha=include_alpha)
        if lower.startswith("rgba("):
            return f"rgba({mixed.r}, {mixed.g}, {mixed.b}, {round(mixed.a, 3)})"
        if lower.startswith("rgb("):
            return f"rgb({mixed.r}, {mixed.g}, {mixed.b})"
        if lower.startswith("color(") or lower.startswith("color256("):
            return f"color({mixed.to_256()})"
        if lower.startswith("ansi256("):
            return f"ansi256({mixed.to_256()})"
        if lower.startswith("256:"):
            return f"256:{mixed.to_256()}"
        if lower.isdigit():
            return str(mixed.to_256())
        if lower.startswith("ansi("):
            return f"ansi({mixed.to_ansi_code()})"
        if lower.startswith("ansi:"):
            return f"ansi:{mixed.to_ansi_code()}"
        if lower.startswith("sgr:"):
            return f"sgr:{mixed.to_ansi_code()}"
        if lower.startswith("\x1b["):
            return f"\x1b[{mixed.to_ansi_code()}m"
        if lower.startswith("[") and lower.endswith("m"):
            return f"[{mixed.to_ansi_code()}m"
        return mixed.to_ansi_name()
    return mixed


class ColorTransition(Transition[Any]):
    """Interpolate between two colours.

    ``start``/``end`` accept any :data:`design.motion.colors.ColorLike` value
    (hex, xterm-256 index/string, ANSI name/SGR, RGB tuple, or ``Color``).
    ``output`` selects the result form:

    - ``"auto"`` (default): keep the start representation (hex -> hex string,
      palette int -> 256 int, ANSI name -> nearest ANSI name, ``Color`` ->
      ``Color``, Rich-style ``color(n)`` -> ``color(n)``)
    - ``"color"``: :class:`Color`
    - ``"hex"`` / ``"hex6"`` / ``"hex8"``: hex string; auto includes alpha when
      either endpoint has alpha
    - ``"256"``: nearest xterm-256 index as int
    - ``"color256"``: Rich-style ``"color(n)"`` string
    - ``"ansi"`` / ``"ansi_name"``: nearest named ANSI colour
    - ``"ansi_code"`` / ``"sgr"`` / ``"sgr_escape"``: ANSI foreground code
    - ``"rgb"`` / ``"rgba"``: CSS-style function string

    Interpolation happens in sRGB space; channels are clamped for overshoot.
    """

    def __init__(
        self,
        start: ColorLike,
        end: ColorLike,
        duration: float = 0.2,
        *,
        delay: float = 0.0,
        easing: EasingSpec = "cubic_in_out",
        output: str = "auto",
        reduced_motion: _ReducedSetting = None,
        env: Mapping[str, str] | None = None,
    ) -> None:
        self.start = start
        self.end = end
        self._start_color = parse_color(start)
        self._end_color = parse_color(end)
        key = output.strip().lower().replace("_", "-")
        key = _COLOR_OUTPUT_ALIASES.get(key, key).replace("-", "_")
        if key not in _COLOR_OUTPUTS:
            allowed = ", ".join(sorted(_COLOR_OUTPUTS))
            raise ValueError(f"unknown colour output {output!r}; choose from: {allowed}")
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
        return _format_color_output(
            mixed,
            self.output,
            start_raw=self.start,
            include_alpha=self._include_alpha,
        )


class SizeTransition(Transition[tuple[float, float]]):
    """Animate a ``(width, height)`` size.

    A scalar start/end applies to both dimensions.  Start and end values must
    be at least ``minimum`` (default 0); interpolation is clamped to that
    minimum so overshooting easings never yield negative dimensions.
    """

    def __init__(
        self,
        start: Any = (0.0, 0.0),
        end: Any = (1.0, 1.0),
        duration: float = 0.2,
        *,
        delay: float = 0.0,
        easing: EasingSpec = "cubic_out",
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


class ProgressSmoother:
    """Spring-smoothed progress value for progress bars and meters.

    The visible value chases ``target`` with a critically damped spring by
    default (no overshoot), using the same closed-form solver as
    :class:`design.motion.spring.SpringSolver`.  Values are clamped to
    ``[minimum, maximum]`` (default ``[0, 1]``).  Call :meth:`set_target` when
    progress changes and :meth:`advance` with the frame delta.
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
    ) -> None:
        lower = _finite_float(minimum, "minimum")
        upper = _finite_float(maximum, "maximum")
        if lower > upper:
            raise ValueError("minimum must be less than or equal to maximum")
        self._minimum = lower
        self._maximum = upper

        first = self._clamp(_finite_float(initial, "initial"))
        wanted = first if target is None else self._clamp(_finite_float(target, "target"))
        config = SpringConfig.from_response(
            response=response,
            damping_ratio=damping_ratio,
            rest_distance=rest_distance,
            rest_velocity=rest_velocity,
        )
        self._solver = SpringSolver(initial=first, config=config, target=wanted)

    def _clamp(self, value: float) -> float:
        if value < self._minimum:
            return self._minimum
        if value > self._maximum:
            return self._maximum
        return value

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
        """Unclamped spring position (useful for diagnostics/overshoot tests)."""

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
        """Set the goal progress.

        With ``immediate=True`` the visible value snaps to the new goal with
        zero velocity (the reduced-motion path); otherwise velocity is
        preserved for a smooth retarget.  Returns the clamped value.
        """

        wanted = self._clamp(_finite_float(value, "value"))
        if immediate:
            self._solver.snap(wanted)
        else:
            self._solver.set_target(wanted)
        return self.value

    def retarget(self, value: float, *, immediate: bool = False) -> float:
        """Alias for :meth:`set_target`."""

        return self.set_target(value, immediate=immediate)

    def advance(self, dt: float) -> float:
        """Advance by ``dt`` seconds and return the visible progress."""

        self._solver.step(dt)
        return self.value

    def update(self, dt: float) -> float:
        """Alias for :meth:`advance`."""

        return self.advance(dt)

    def __call__(self, dt: float) -> float:
        """Allow the smoother to be registered directly as a frame callback."""

        return self.advance(dt)

    def snap(self, value: float | None = None) -> float:
        """Jump to ``value`` (or the current target) immediately."""

        if value is None:
            self._solver.snap()
        else:
            wanted = self._clamp(_finite_float(value, "value"))
            self._solver.snap(wanted)
        return self.value
