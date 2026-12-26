"""Easing curves for UI motion.

Every easing function accepts a normalised time in ``[0, 1]`` and returns a
progress value.  Standard curves are clamped to ``[0, 1]`` at the input;
``back``, ``bounce``, and ``spring`` intentionally overshoot or undershoot the
output range to produce anticipation and bounce.
"""

from __future__ import annotations

import math
from typing import Callable, Final, Union

from .spring import SpringConfig, SpringSolver

Easing = Callable[[float], float]
EasingSpec = Union[str, Easing]

__all__ = [
    "Easing",
    "EasingSpec",
    "EASING_REGISTRY",
    "EASING_NAMES",
    "DEFAULT_SPRING_STIFFNESS",
    "DEFAULT_SPRING_DAMPING",
    "DEFAULT_SPRING_MASS",
    "clamp_unit",
    "linear",
    "ease_in_quad",
    "ease_out_quad",
    "ease_in_out_quad",
    "ease_in_cubic",
    "ease_out_cubic",
    "ease_in_out_cubic",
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
    "spring",
    "spring_easing",
    "normalize_easing_name",
    "get_easing",
]

_PI: Final[float] = math.pi
_BACK_C1: Final[float] = 1.70158
_BACK_C3: Final[float] = _BACK_C1 + 1.0
_BACK_C2: Final[float] = _BACK_C1 * 1.525
_BOUNCE_N1: Final[float] = 7.5625
_BOUNCE_D1: Final[float] = 2.75

DEFAULT_SPRING_STIFFNESS: Final[float] = 100.0
DEFAULT_SPRING_DAMPING: Final[float] = 10.0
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
    return 1.0 - (1.0 - t) * (1.0 - t)


def ease_in_out_quad(t: float) -> float:
    t = clamp_unit(t)
    if t < 0.5:
        return 2.0 * t * t
    return 1.0 - ((-2.0 * t + 2.0) ** 2) / 2.0


# ---------------------------------------------------------------------------
# Cubic
# ---------------------------------------------------------------------------


def ease_in_cubic(t: float) -> float:
    t = clamp_unit(t)
    return t * t * t


def ease_out_cubic(t: float) -> float:
    t = clamp_unit(t)
    return 1.0 - ((1.0 - t) ** 3)


def ease_in_out_cubic(t: float) -> float:
    t = clamp_unit(t)
    if t < 0.5:
        return 4.0 * t * t * t
    return 1.0 - ((-2.0 * t + 2.0) ** 3) / 2.0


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
# Spring
# ---------------------------------------------------------------------------


def spring_easing(
    *,
    stiffness: float = DEFAULT_SPRING_STIFFNESS,
    damping: float = DEFAULT_SPRING_DAMPING,
    mass: float = DEFAULT_SPRING_MASS,
) -> Easing:
    """Return a spring easing curve for a damped oscillator.

    The curve solves a real spring from 0 to 1 over normalised time and applies
    a linear endpoint correction so ``f(0) == 0`` and ``f(1) == 1`` exactly
    while preserving the physical overshoot in between.  Use
    :class:`design.motion.spring.SpringSolver` directly when the animation must
    respond to live retargeting or carry velocity between interruptions.
    """

    config = SpringConfig(
        stiffness=stiffness,
        damping=damping,
        mass=mass,
        initial_velocity=0.0,
        # The easing function must be a pure curve; settlement snapping belongs
        # to the interactive solver, not to evaluating a point of the curve.
        rest_distance=0.0,
        rest_velocity=0.0,
    )
    end_position = SpringSolver(initial=0.0, config=config, target=1.0).step(1.0).position
    endpoint_correction = end_position - 1.0

    def curve(t: float) -> float:
        tt = clamp_unit(t)
        if tt == 0.0:
            return 0.0
        if tt == 1.0:
            return 1.0
        position = SpringSolver(initial=0.0, config=config, target=1.0).step(tt).position
        return position - tt * endpoint_correction

    curve.__name__ = "spring"
    curve.__qualname__ = "spring"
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
    "spring": spring,
    # Friendly aliases for the common "ease_*" spelling.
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
    "ease_in_out_spring": spring,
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


def get_easing(easing: EasingSpec | None = "linear") -> Easing:
    """Resolve a callable or registry name to an easing callable.

    ``None`` resolves to :func:`linear`.  Unknown names raise ``ValueError``
    with the available registry keys.
    """

    if easing is None:
        return linear
    if callable(easing):
        return easing
    if isinstance(easing, str):
        key = normalize_easing_name(easing)
        try:
            return EASING_REGISTRY[key]
        except KeyError as exc:
            available = ", ".join(sorted(EASING_REGISTRY))
            raise ValueError(
                f"unknown easing {easing!r}; available easings: {available}"
            ) from exc
    raise TypeError("easing must be a callable, a registry name, or None")
