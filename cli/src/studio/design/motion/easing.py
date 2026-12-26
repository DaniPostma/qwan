"""Easing curves for the Studio motion engine.

Every easing function accepts a normalised progress in ``[0, 1]`` and returns
a progress value.  Standard curves clamp their input; overshoot curves (back,
spring) may return values outside ``[0, 1]``.

The module provides quadratic/cubic/sine/expo/back/bounce curves, a
Newton-Raphson + bisection ``cubic_bezier`` solver (used by the four studio
design tokens), a physics-backed spring curve, and name lookup.
"""

from __future__ import annotations

import math
import re
from typing import Callable, Final, Union

from .constants import MOTION_BEZIER
from .spring import SpringConfig, SpringSolver

Easing = Callable[[float], float]
EasingSpec = Union[str, Easing]

__all__ = [
    "Easing",
    "EasingSpec",
    "DEFAULT_SPRING_STIFFNESS",
    "DEFAULT_SPRING_DAMPING",
    "DEFAULT_SPRING_MASS",
    "EASING_REGISTRY",
    "EASING_NAMES",
    "clamp_unit",
    "linear",
    "ease_in_quad",
    "ease_out_quad",
    "ease_in_out_quad",
    "ease_in_cubic",
    "ease_out_cubic",
    "ease_in_out_cubic",
    "ease_in_quart",
    "ease_out_quart",
    "ease_in_out_quart",
    "ease_in_sine",
    "ease_out_sine",
    "ease_in_out_sine",
    "ease_in_expo",
    "ease_out_expo",
    "ease_in_out_expo",
    "ease_in_back",
    "ease_out_back",
    "ease_in_out_back",
    "ease_in_bounce",
    "ease_out_bounce",
    "ease_in_out_bounce",
    "cubic_bezier",
    "parse_cubic_bezier",
    "spring_easing",
    "spring",
    "normalize_easing_name",
    "get_easing",
    "register_easing",
]

_PI: Final[float] = math.pi
_BACK_C1: Final[float] = 1.70158
_BACK_C3: Final[float] = _BACK_C1 + 1.0
_BACK_C2: Final[float] = _BACK_C1 * 1.525
_BOUNCE_N1: Final[float] = 7.5625
_BOUNCE_D1: Final[float] = 2.75
_CUBIC_BEZIER_RE: Final[re.Pattern[str]] = re.compile(
    r"^\s*cubic-bezier\s*\(([^)]*)\)\s*$", re.IGNORECASE
)

DEFAULT_SPRING_STIFFNESS: Final[float] = 170.0
DEFAULT_SPRING_DAMPING: Final[float] = 26.0
DEFAULT_SPRING_MASS: Final[float] = 1.0


def clamp_unit(value: float) -> float:
    """Clamp a time value to ``[0, 1]``; NaN and negative values become 0."""

    t = float(value)
    if not t > 0.0:  # also catches NaN
        return 0.0
    if t >= 1.0:
        return 1.0
    return t


# ---------------------------------------------------------------------------
# Linear
# ---------------------------------------------------------------------------


def linear(t: float) -> float:
    """Constant-speed progress."""

    return clamp_unit(t)


# ---------------------------------------------------------------------------
# Quadratic
# ---------------------------------------------------------------------------


def ease_in_quad(t: float) -> float:
    t = clamp_unit(t)
    return t * t


def ease_out_quad(t: float) -> float:
    t = clamp_unit(t)
    u = 1.0 - t
    return 1.0 - u * u


def ease_in_out_quad(t: float) -> float:
    t = clamp_unit(t)
    if t < 0.5:
        return 2.0 * t * t
    u = -2.0 * t + 2.0
    return 1.0 - (u * u) / 2.0


# ---------------------------------------------------------------------------
# Cubic
# ---------------------------------------------------------------------------


def ease_in_cubic(t: float) -> float:
    t = clamp_unit(t)
    return t * t * t


def ease_out_cubic(t: float) -> float:
    t = clamp_unit(t)
    u = 1.0 - t
    return 1.0 - u * u * u


def ease_in_out_cubic(t: float) -> float:
    t = clamp_unit(t)
    if t < 0.5:
        return 4.0 * t * t * t
    u = -2.0 * t + 2.0
    return 1.0 - (u * u * u) / 2.0


# ---------------------------------------------------------------------------
# Quartic
# ---------------------------------------------------------------------------


def ease_in_quart(t: float) -> float:
    t = clamp_unit(t)
    return t * t * t * t


def ease_out_quart(t: float) -> float:
    t = clamp_unit(t)
    u = 1.0 - t
    return 1.0 - u * u * u * u


def ease_in_out_quart(t: float) -> float:
    t = clamp_unit(t)
    if t < 0.5:
        return 8.0 * t * t * t * t
    u = -2.0 * t + 2.0
    return 1.0 - (u * u * u * u) / 2.0


# ---------------------------------------------------------------------------
# Sine
# ---------------------------------------------------------------------------


def ease_in_sine(t: float) -> float:
    t = clamp_unit(t)
    return 1.0 - math.cos((t * _PI) / 2.0)


def ease_out_sine(t: float) -> float:
    t = clamp_unit(t)
    return math.sin((t * _PI) / 2.0)


def ease_in_out_sine(t: float) -> float:
    t = clamp_unit(t)
    return -(math.cos(_PI * t) - 1.0) / 2.0


# ---------------------------------------------------------------------------
# Exponential
# ---------------------------------------------------------------------------


def ease_in_expo(t: float) -> float:
    t = clamp_unit(t)
    if t == 0.0:
        return 0.0
    return math.pow(2.0, 10.0 * t - 10.0)


def ease_out_expo(t: float) -> float:
    t = clamp_unit(t)
    if t == 1.0:
        return 1.0
    return 1.0 - math.pow(2.0, -10.0 * t)


def ease_in_out_expo(t: float) -> float:
    t = clamp_unit(t)
    if t == 0.0 or t == 1.0:
        return t
    if t < 0.5:
        return math.pow(2.0, 20.0 * t - 10.0) / 2.0
    return (2.0 - math.pow(2.0, -20.0 * t + 10.0)) / 2.0


# ---------------------------------------------------------------------------
# Back (anticipation / overshoot)
# ---------------------------------------------------------------------------


def ease_in_back(t: float) -> float:
    t = clamp_unit(t)
    return _BACK_C3 * t * t * t - _BACK_C1 * t * t


def ease_out_back(t: float) -> float:
    t = clamp_unit(t)
    u = t - 1.0
    return 1.0 + _BACK_C3 * u * u * u + _BACK_C1 * u * u


def ease_in_out_back(t: float) -> float:
    t = clamp_unit(t)
    if t < 0.5:
        u = 2.0 * t
        return (u * u * ((_BACK_C2 + 1.0) * u - _BACK_C2)) / 2.0
    u = 2.0 * t - 2.0
    return (u * u * ((_BACK_C2 + 1.0) * u + _BACK_C2) + 2.0) / 2.0


# ---------------------------------------------------------------------------
# Bounce
# ---------------------------------------------------------------------------


def ease_out_bounce(t: float) -> float:
    t = clamp_unit(t)
    if t < 1.0 / _BOUNCE_D1:
        return _BOUNCE_N1 * t * t
    if t < 2.0 / _BOUNCE_D1:
        u = t - 1.5 / _BOUNCE_D1
        return _BOUNCE_N1 * u * u + 0.75
    if t < 2.5 / _BOUNCE_D1:
        u = t - 2.25 / _BOUNCE_D1
        return _BOUNCE_N1 * u * u + 0.9375
    u = t - 2.625 / _BOUNCE_D1
    return _BOUNCE_N1 * u * u + 0.984375


def ease_in_bounce(t: float) -> float:
    t = clamp_unit(t)
    return 1.0 - ease_out_bounce(1.0 - t)


def ease_in_out_bounce(t: float) -> float:
    t = clamp_unit(t)
    if t < 0.5:
        return (1.0 - ease_out_bounce(1.0 - 2.0 * t)) / 2.0
    return (1.0 + ease_out_bounce(2.0 * t - 1.0)) / 2.0


# ---------------------------------------------------------------------------
# Cubic bezier (CSS style)
# ---------------------------------------------------------------------------


def _finite_float(value: object, name: str) -> float:
    if isinstance(value, bool):
        raise TypeError(f"{name} must be a number")
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError) as exc:
        raise TypeError(f"{name} must be a number") from exc
    if not math.isfinite(number):
        raise ValueError(f"{name} must be finite")
    return number


def cubic_bezier(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
) -> Easing:
    """Return an easing function for CSS ``cubic-bezier(x1, y1, x2, y2)``.

    The curve starts at ``(0, 0)`` and ends at ``(1, 1)``.  ``x1`` and ``x2``
    must lie in ``[0, 1]`` so the curve is a function of progress time; ``y``
    controls may be outside ``[0, 1]`` to produce overshoot/anticipation.

    The x parameter is found with Newton-Raphson iterations (fast when the
    derivative is well conditioned) with a bisection fallback for near-flat
    segments.
    """

    x1 = _finite_float(x1, "x1")
    y1 = _finite_float(y1, "y1")
    x2 = _finite_float(x2, "x2")
    y2 = _finite_float(y2, "y2")
    if not 0.0 <= x1 <= 1.0:
        raise ValueError("x1 must be in [0, 1]")
    if not 0.0 <= x2 <= 1.0:
        raise ValueError("x2 must be in [0, 1]")

    cx = 3.0 * x1
    bx = 3.0 * (x2 - x1) - cx
    ax = 1.0 - cx - bx
    cy = 3.0 * y1
    by = 3.0 * (y2 - y1) - cy
    ay = 1.0 - cy - by

    def sample_x(t: float) -> float:
        return ((ax * t + bx) * t + cx) * t

    def sample_y(t: float) -> float:
        return ((ay * t + by) * t + cy) * t

    def sample_dx(t: float) -> float:
        return (3.0 * ax * t + 2.0 * bx) * t + cx

    def solve_t(x: float) -> float:
        if x <= 0.0:
            return 0.0
        if x >= 1.0:
            return 1.0
        # Newton-Raphson from a good initial guess.
        t = x
        for _ in range(8):
            error = sample_x(t) - x
            if abs(error) < 1e-7:
                return t
            slope = sample_dx(t)
            if abs(slope) < 1e-8:
                break
            candidate = t - error / slope
            if candidate < 0.0 or candidate > 1.0:
                break
            t = candidate
        # Bisection guarantee.
        low = 0.0
        high = 1.0
        t = x
        for _ in range(40):
            value = sample_x(t)
            if abs(value - x) < 1e-7:
                return t
            if value < x:
                low = t
            else:
                high = t
            t = (low + high) * 0.5
        return t

    def ease(progress: float) -> float:
        p = clamp_unit(progress)
        if p <= 0.0:
            return 0.0
        if p >= 1.0:
            return 1.0
        return sample_y(solve_t(p))

    ease.__name__ = "cubic_bezier"
    ease.__qualname__ = "cubic_bezier"
    return ease


def parse_cubic_bezier(spec: str) -> Easing:
    """Parse a CSS ``cubic-bezier(...)`` string into an easing callable."""

    if not isinstance(spec, str):
        raise TypeError("spec must be a string")
    match = _CUBIC_BEZIER_RE.match(spec)
    if not match:
        raise ValueError(f"not a cubic-bezier() specification: {spec!r}")
    parts = [part.strip() for part in match.group(1).split(",")]
    if len(parts) != 4:
        raise ValueError("cubic-bezier() requires exactly four numbers")
    values: list[float] = []
    for part in parts:
        try:
            number = float(part)
        except ValueError as exc:
            raise ValueError(f"invalid cubic-bezier number {part!r}") from exc
        if not math.isfinite(number):
            raise ValueError("cubic-bezier numbers must be finite")
        values.append(number)
    return cubic_bezier(values[0], values[1], values[2], values[3])


# ---------------------------------------------------------------------------
# Physics spring easing
# ---------------------------------------------------------------------------


def spring_easing(
    *,
    stiffness: float = DEFAULT_SPRING_STIFFNESS,
    damping: float = DEFAULT_SPRING_DAMPING,
    mass: float = DEFAULT_SPRING_MASS,
) -> Easing:
    """Return a pure easing curve from a damped spring (0 -> 1).

    The curve is the closed-form spring response sampled at normalised time,
    with a linear endpoint correction so ``f(0) == 0`` and ``f(1) == 1`` while
    preserving overshoot in between.  Use :class:`SpringSolver` for
    interactive, retargetable spring motion.
    """

    config = SpringConfig(
        stiffness=stiffness,
        damping=damping,
        mass=mass,
        initial_velocity=0.0,
        rest_distance=0.0,
        rest_velocity=0.0,
    )
    end_position = SpringSolver(initial=0.0, config=config, target=1.0).step(1.0).position
    endpoint_correction = end_position - 1.0

    def curve(progress: float) -> float:
        t = clamp_unit(progress)
        if t == 0.0:
            return 0.0
        if t == 1.0:
            return 1.0
        position = SpringSolver(initial=0.0, config=config, target=1.0).step(t).position
        return position - t * endpoint_correction

    curve.__name__ = "spring_easing"
    curve.__qualname__ = "spring_easing"
    return curve


spring: Easing = spring_easing()


# ---------------------------------------------------------------------------
# Registry and lookup
# ---------------------------------------------------------------------------

EASING_REGISTRY: dict[str, Easing] = {
    "linear": linear,
    "quad_in": ease_in_quad,
    "quad_out": ease_out_quad,
    "quad_in_out": ease_in_out_quad,
    "cubic_in": ease_in_cubic,
    "cubic_out": ease_out_cubic,
    "cubic_in_out": ease_in_out_cubic,
    "quart_in": ease_in_quart,
    "quart_out": ease_out_quart,
    "quart_in_out": ease_in_out_quart,
    "sine_in": ease_in_sine,
    "sine_out": ease_out_sine,
    "sine_in_out": ease_in_out_sine,
    "expo_in": ease_in_expo,
    "expo_out": ease_out_expo,
    "expo_in_out": ease_in_out_expo,
    "back_in": ease_in_back,
    "back_out": ease_out_back,
    "back_in_out": ease_in_out_back,
    "bounce_in": ease_in_bounce,
    "bounce_out": ease_out_bounce,
    "bounce_in_out": ease_in_out_bounce,
    "spring_physics": spring,
    # Studio design-token easings (CSS cubic-bezier control points).
    "standard": cubic_bezier(*MOTION_BEZIER["standard"]),
    "out": cubic_bezier(*MOTION_BEZIER["out"]),
    "in": cubic_bezier(*MOTION_BEZIER["in"]),
    "spring": cubic_bezier(*MOTION_BEZIER["spring"]),
    # Friendly aliases.
    "ease": ease_in_out_cubic,
    "ease_in": ease_in_cubic,
    "ease_out": ease_out_cubic,
    "ease_in_out": ease_in_out_cubic,
    "ease_in_quad": ease_in_quad,
    "ease_out_quad": ease_out_quad,
    "ease_in_out_quad": ease_in_out_quad,
    "ease_in_cubic": ease_in_cubic,
    "ease_out_cubic": ease_out_cubic,
    "ease_in_out_cubic": ease_in_out_cubic,
    "ease_in_sine": ease_in_sine,
    "ease_out_sine": ease_out_sine,
    "ease_in_out_sine": ease_in_out_sine,
    "ease_in_expo": ease_in_expo,
    "ease_out_expo": ease_out_expo,
    "ease_in_out_expo": ease_in_out_expo,
    "ease_in_back": ease_in_back,
    "ease_out_back": ease_out_back,
    "ease_in_out_back": ease_in_out_back,
    "ease_in_bounce": ease_in_bounce,
    "ease_out_bounce": ease_out_bounce,
    "ease_in_out_bounce": ease_in_out_bounce,
    "ease_in_out_spring": cubic_bezier(*MOTION_BEZIER["spring"]),
    "cubic-bezier": cubic_bezier,
}

EASING_NAMES: tuple[str, ...] = tuple(EASING_REGISTRY.keys())


def normalize_easing_name(name: str) -> str:
    """Normalise a human-written easing name to its registry key."""

    if not isinstance(name, str):
        raise TypeError("easing name must be a string")
    normalised = name.strip().lower().replace("-", "_").replace(" ", "_")
    while "__" in normalised:
        normalised = normalised.replace("__", "_")
    return normalised


def register_easing(name: str, function: Easing) -> None:
    """Register a custom easing under a normalised name."""

    if not isinstance(name, str) or not name.strip():
        raise ValueError("easing name must be a non-empty string")
    if not callable(function):
        raise TypeError("easing function must be callable")
    EASING_REGISTRY[normalize_easing_name(name)] = function


def get_easing(easing: EasingSpec | None = "linear") -> Easing:
    """Resolve a callable, registry name, or cubic-bezier string to a curve."""

    if easing is None:
        return linear
    if callable(easing):
        return easing
    if isinstance(easing, str):
        text = easing.strip()
        if text.lower().startswith("cubic-bezier"):
            return parse_cubic_bezier(text)
        key = normalize_easing_name(text)
        try:
            return EASING_REGISTRY[key]
        except KeyError as exc:
            available = ", ".join(sorted(EASING_REGISTRY))
            raise ValueError(
                f"unknown easing {easing!r}; available easings: {available}"
            ) from exc
    raise TypeError("easing must be a callable, a registry name, a cubic-bezier string, or None")
