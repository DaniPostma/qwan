"""Value interpolation, interpolators, and time-based tweens.

The generic :func:`interpolate` function understands numbers, colours, numeric
sequences, and mappings, and falls back to a discrete swap for opaque values.
:class:`Tween` adds duration, delay, and easing; it is advanced explicitly with
``advance(dt)`` so it stays independent of any event loop.
"""

from __future__ import annotations

import math
import numbers
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from .colors import Color, mix_colors, parse_color
from .easing import Easing, EasingSpec, clamp_unit, get_easing
from .reduced_motion import ReducedMotionConfig, resolve_reduced_motion

__all__ = [
    "Tween",
    "Interpolator",
    "lerp",
    "interpolate",
    "tween",
    "make_interpolator",
    "clamp_progress",
]

_ReducedSetting = ReducedMotionConfig | str | bool | Mapping[str, Any] | None


def _is_real_number(value: Any) -> bool:
    return isinstance(value, numbers.Real) and not isinstance(value, bool)


def _factor(value: Any) -> float:
    factor = float(value)
    if math.isnan(factor):
        return 0.0
    if math.isinf(factor):
        return 1.0 if factor > 0.0 else 0.0
    return factor


def lerp(start: float, end: float, t: float) -> float:
    """Linearly interpolate two numbers; ``t`` is not clamped (overshoot OK)."""

    factor = _factor(t)
    return float(start) + (float(end) - float(start)) * factor


def _discrete(start: Any, end: Any, t: float) -> Any:
    factor = _factor(t)
    return end if factor >= 0.5 else start


def _format_mixed_color_string(
    template: str,
    first: Color,
    second: Color,
    mixed: Color,
) -> str:
    """Format a mixed colour back into the representation of ``template``."""

    text = template.strip()
    lower = text.lower()

    if lower.startswith("#"):
        include_alpha = None if (first.is_opaque and second.is_opaque) else True
        return mixed.to_hex(include_alpha=include_alpha)
    if (
        lower.startswith("color(")
        or lower.startswith("color256(")
    ):
        return f"color({mixed.to_256()})"
    if lower.startswith("ansi256("):
        return f"ansi256({mixed.to_256()})"
    if lower.startswith("256:"):
        return f"256:{mixed.to_256()}"
    if lower.isdigit():
        return str(mixed.to_256())
    if lower.startswith("rgba("):
        alpha_byte = round(mixed.a, 3)
        return f"rgba({mixed.r}, {mixed.g}, {mixed.b}, {alpha_byte})"
    if lower.startswith("rgb("):
        return f"rgb({mixed.r}, {mixed.g}, {mixed.b})"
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

    # Hex strings without '#' (only accepted when they contain a-f or are 6/8
    # characters long) keep their hex shape; everything else falls back to the
    # nearest ANSI name (the input was an ANSI colour name).
    try:
        stripped = text[1:] if text.startswith("#") else text
        Color.from_hex(stripped)
    except (TypeError, ValueError):
        return mixed.to_ansi_name()
    include_alpha = None if (first.is_opaque and second.is_opaque) else True
    return mixed.to_hex(include_alpha=include_alpha)


def interpolate(start: Any, end: Any, t: float) -> Any:
    """Interpolate between two values.

    - numbers interpolate linearly (booleans are discrete)
    - :class:`Color` values and colour strings interpolate in sRGB space
    - sequences (lists/tuples) interpolate component-wise when lengths match
    - mappings interpolate shared keys; keys present on only one side snap
    - all other values (and mismatched sequences) switch at ``t >= 0.5``

    The factor ``t`` is not clamped, so spring and back easings can overshoot
    where the value type supports it.  Colour channels are always clamped.
    """

    factor = _factor(t)

    if isinstance(start, Color) or isinstance(end, Color):
        return mix_color_values(start, end, factor)

    if _is_real_number(start) and _is_real_number(end):
        return lerp(float(start), float(end), factor)

    if isinstance(start, bool) and isinstance(end, bool):
        return _discrete(start, end, factor)

    if isinstance(start, str) and isinstance(end, str):
        if start == end:
            return start
        # Avoid treating ordinary prose as ANSI colour names; only attempt
        # colour interpolation when both endpoints parse as colours.
        try:
            first = parse_color(start)
            second = parse_color(end)
        except (TypeError, ValueError):
            return _discrete(start, end, factor)
        mixed = mix_colors(first, second, factor)
        if _is_hex_string(start):
            include_alpha = None if (first.is_opaque and second.is_opaque) else True
            return mixed.to_hex(include_alpha=include_alpha)
        return _format_mixed_color_string(start, first, second, mixed)

    if isinstance(start, (list, tuple)) and isinstance(end, (list, tuple)):
        if len(start) != len(end):
            return _discrete(start, end, factor)
        values = [interpolate(a, b, factor) for a, b in zip(start, end)]
        if isinstance(start, tuple):
            return tuple(values)
        return values

    if isinstance(start, Mapping) and isinstance(end, Mapping):
        result: dict[Any, Any] = {}
        for key, start_value in start.items():
            if key in end:
                result[key] = interpolate(start_value, end[key], factor)
            else:
                result[key] = start_value
        for key, end_value in end.items():
            if key not in start:
                result[key] = end_value
        return result

    return _discrete(start, end, factor)


def _is_hex_string(value: str) -> bool:
    """Mirror :func:`parse_color`'s decision about whether text is hex."""

    lower = value.strip().lower()
    if lower.startswith("#"):
        return True
    if len(lower) not in (3, 4, 6, 8):
        return False
    if not all(character in "0123456789abcdef" for character in lower):
        return False
    if lower.isdigit():
        # Bare short digit strings are xterm-256 indices, not hex.
        return len(lower) in (6, 8)
    return True


def mix_color_values(start: Any, end: Any, t: float) -> Color:
    """Mix two colour-like values and always return a :class:`Color`."""

    return mix_colors(start, end, t)


def clamp_progress(progress: float) -> float:
    """Clamp raw progress to ``[0, 1]``."""

    return clamp_unit(progress)


@dataclass(frozen=True)
class Interpolator:
    """A reusable ``start -> end`` value interpolator with an easing curve.

    Calling the interpolator with a progress value in ``[0, 1]`` returns the
    eased, interpolated value::

        fade = Interpolator((0, 0), (0, 8), "cubic_out")
        offset = fade(0.5)
    """

    start: Any
    end: Any
    easing: EasingSpec = "linear"
    _easing_fn: Easing = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "_easing_fn", get_easing(self.easing))

    @property
    def easing_fn(self) -> Easing:
        return self._easing_fn

    def __call__(self, progress: float) -> Any:
        return interpolate(self.start, self.end, self._easing_fn(clamp_unit(progress)))

    def at(self, progress: float) -> Any:
        """Alias for calling the interpolator."""

        return self(progress)

    def sample(self, progress: float) -> Any:
        """Alias for calling the interpolator."""

        return self(progress)

    def reversed(self) -> "Interpolator":
        """Return an interpolator running from ``end`` back to ``start``."""

        return Interpolator(self.end, self.start, self.easing)


@dataclass
class Tween:
    """A time-driven interpolation from ``start`` to ``end``.

    ``duration`` and ``delay`` are in seconds.  ``elapsed`` starts at zero;
    call :meth:`advance` with a frame delta to move the tween forward.  When
    reduced motion is active (through ``reduced_motion`` or, by default, the
    environment/config), the tween starts completed and returns the end value.
    """

    start: Any
    end: Any
    duration: float = 0.2
    easing: EasingSpec = "cubic_in_out"
    delay: float = 0.0
    reduced_motion: _ReducedSetting = None
    env: Mapping[str, str] | None = None
    elapsed: float = field(default=0.0, init=False)
    _easing_fn: Easing = field(init=False, repr=False, compare=False)
    _reduced: bool = field(default=False, init=False, repr=False, compare=False)
    _duration: float = field(default=0.0, init=False, repr=False, compare=False)
    _delay: float = field(default=0.0, init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        duration = float(self.duration)
        delay = float(self.delay)
        if not math.isfinite(duration) or duration < 0.0:
            raise ValueError("duration must be a finite number greater than or equal to 0")
        if not math.isfinite(delay) or delay < 0.0:
            raise ValueError("delay must be a finite number greater than or equal to 0")

        self._easing_fn = get_easing(self.easing)
        self._reduced = resolve_reduced_motion(self.reduced_motion, env=self.env)
        if self._reduced:
            self._duration = 0.0
            self._delay = 0.0
        else:
            self._duration = duration
            self._delay = delay
        self.elapsed = 0.0

    @property
    def eased(self) -> bool:
        """Whether reduced motion removed the tween's timing."""

        return self._reduced

    @property
    def total_duration(self) -> float:
        return self._delay + self._duration

    @property
    def progress(self) -> float:
        """Linear timeline progress in ``[0, 1]`` (includes delay)."""

        if self._duration <= 0.0:
            if self._delay <= 0.0:
                return 1.0
            return 0.0 if self.elapsed < self._delay else 1.0
        if self.elapsed <= self._delay:
            return 0.0
        raw = (self.elapsed - self._delay) / self._duration
        return clamp_unit(raw)

    @property
    def eased_progress(self) -> float:
        """Eased progress (may overshoot for spring/back curves)."""

        return float(self._easing_fn(self.progress))

    @property
    def value(self) -> Any:
        return interpolate(self.start, self.end, self.eased_progress)

    @property
    def done(self) -> bool:
        return self.elapsed >= self.total_duration

    def value_at(self, elapsed: float) -> Any:
        """Evaluate the tween at an arbitrary elapsed time without mutating it."""

        seconds = float(elapsed)
        if not math.isfinite(seconds) or seconds < 0.0:
            raise ValueError("elapsed must be a finite number greater than or equal to 0")
        if self._duration <= 0.0:
            if self._delay <= 0.0:
                return interpolate(self.start, self.end, self._easing_fn(1.0))
            if seconds < self._delay:
                return interpolate(self.start, self.end, self._easing_fn(0.0))
            return interpolate(self.start, self.end, self._easing_fn(1.0))
        if seconds <= self._delay:
            raw = 0.0
        else:
            raw = clamp_unit((seconds - self._delay) / self._duration)
        eased = self._easing_fn(raw)
        return interpolate(self.start, self.end, eased)

    def advance(self, dt: float) -> Any:
        """Advance by ``dt`` seconds and return the current value."""

        delta = float(dt)
        if not math.isfinite(delta) or delta < 0.0:
            raise ValueError("dt must be a finite number greater than or equal to 0")
        if not self.done:
            self.elapsed = min(self.total_duration, self.elapsed + delta)
        return self.value

    def update(self, dt: float) -> Any:
        """Alias for :meth:`advance`."""

        return self.advance(dt)

    def seek(self, seconds: float) -> Any:
        """Jump to an absolute elapsed time (clamped to the tween duration)."""

        value = float(seconds)
        if not math.isfinite(value) or value < 0.0:
            raise ValueError("seconds must be a finite number greater than or equal to 0")
        self.elapsed = min(self.total_duration, value)
        return self.value

    def finish(self) -> Any:
        """Jump to the end and return the final value."""

        self.elapsed = self.total_duration
        return self.value

    def reset(self) -> None:
        """Rewind to the start."""

        self.elapsed = 0.0


def tween(
    start: Any,
    end: Any,
    duration: float = 0.2,
    *,
    easing: EasingSpec = "cubic_in_out",
    delay: float = 0.0,
    reduced_motion: _ReducedSetting = None,
    env: Mapping[str, str] | None = None,
) -> Tween:
    """Convenience constructor for :class:`Tween`."""

    return Tween(
        start=start,
        end=end,
        duration=duration,
        easing=easing,
        delay=delay,
        reduced_motion=reduced_motion,
        env=env,
    )


def make_interpolator(
    start: Any,
    end: Any,
    easing: EasingSpec = "linear",
) -> Interpolator:
    """Convenience constructor for :class:`Interpolator`."""

    return Interpolator(start=start, end=end, easing=easing)
