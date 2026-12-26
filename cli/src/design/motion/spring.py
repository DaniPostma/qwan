"""Damped spring physics for motion that can be interrupted and retargeted.

The solver integrates the damped harmonic oscillator in closed form, so a
single call is exact for any ``dt`` and stable even when a frame stalls.  It
has no dependency on a clock, event loop, or UI framework; callers decide when
to advance it (normally from :mod:`design.motion.scheduler`).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

__all__ = [
    "SpringConfig",
    "SpringSolver",
    "SpringState",
    "spring_step",
]


@dataclass(frozen=True, slots=True)
class SpringConfig:
    """Parameters of a unit-mass-normalised damped spring.

    ``stiffness`` (k) has units of force/distance, ``damping`` (c) has units of
    force/velocity, and ``mass`` (m) has units of mass.  The angular frequency
    is ``omega = sqrt(k / m)`` and the damping ratio is
    ``zeta = c / (2 * sqrt(k * m))``.

    ``rest_distance`` and ``rest_velocity`` define the settlement threshold:
    once both displacement from target and speed are below these values, the
    solver snaps to the target and reports settled.
    """

    stiffness: float = 170.0
    damping: float = 26.0
    mass: float = 1.0
    initial_velocity: float = 0.0
    rest_distance: float = 0.01
    rest_velocity: float = 0.01

    def __post_init__(self) -> None:
        stiffness = float(self.stiffness)
        damping = float(self.damping)
        mass = float(self.mass)
        initial_velocity = float(self.initial_velocity)
        rest_distance = float(self.rest_distance)
        rest_velocity = float(self.rest_velocity)

        if not math.isfinite(stiffness) or stiffness <= 0.0:
            raise ValueError("stiffness must be a finite number greater than 0")
        if not math.isfinite(damping) or damping < 0.0:
            raise ValueError("damping must be a finite number greater than or equal to 0")
        if not math.isfinite(mass) or mass <= 0.0:
            raise ValueError("mass must be a finite number greater than 0")
        if not math.isfinite(initial_velocity):
            raise ValueError("initial_velocity must be finite")
        if not math.isfinite(rest_distance) or rest_distance < 0.0:
            raise ValueError("rest_distance must be a finite number greater than or equal to 0")
        if not math.isfinite(rest_velocity) or rest_velocity < 0.0:
            raise ValueError("rest_velocity must be a finite number greater than or equal to 0")

        object.__setattr__(self, "stiffness", stiffness)
        object.__setattr__(self, "damping", damping)
        object.__setattr__(self, "mass", mass)
        object.__setattr__(self, "initial_velocity", initial_velocity)
        object.__setattr__(self, "rest_distance", rest_distance)
        object.__setattr__(self, "rest_velocity", rest_velocity)

    @property
    def omega(self) -> float:
        """Natural angular frequency in radians per second."""

        return math.sqrt(self.stiffness / self.mass)

    @property
    def damping_ratio(self) -> float:
        """Damping ratio (zeta): <1 underdamped, 1 critical, >1 overdamped."""

        return self.damping / (2.0 * math.sqrt(self.stiffness * self.mass))

    @property
    def is_underdamped(self) -> bool:
        return self.damping_ratio < 1.0

    @property
    def is_critically_damped(self) -> bool:
        return math.isclose(self.damping_ratio, 1.0, rel_tol=1e-12, abs_tol=1e-12)

    @property
    def is_overdamped(self) -> bool:
        return self.damping_ratio > 1.0 and not self.is_critically_damped

    @classmethod
    def from_damping_ratio(
        cls,
        stiffness: float = 170.0,
        damping_ratio: float = 1.0,
        mass: float = 1.0,
        *,
        initial_velocity: float = 0.0,
        rest_distance: float = 0.01,
        rest_velocity: float = 0.01,
    ) -> "SpringConfig":
        """Build a config from stiffness/mass and a damping ratio.

        ``damping_ratio=1`` is critically damped (fastest settle without
        overshoot), values below 1 bounce, and values above 1 creep.
        """

        stiffness = float(stiffness)
        damping_ratio = float(damping_ratio)
        mass = float(mass)
        if not math.isfinite(stiffness) or stiffness <= 0.0:
            raise ValueError("stiffness must be a finite number greater than 0")
        if not math.isfinite(damping_ratio) or damping_ratio < 0.0:
            raise ValueError("damping_ratio must be a finite number greater than or equal to 0")
        if not math.isfinite(mass) or mass <= 0.0:
            raise ValueError("mass must be a finite number greater than 0")
        damping = 2.0 * damping_ratio * math.sqrt(stiffness * mass)
        return cls(
            stiffness=stiffness,
            damping=damping,
            mass=mass,
            initial_velocity=initial_velocity,
            rest_distance=rest_distance,
            rest_velocity=rest_velocity,
        )

    @classmethod
    def from_response(
        cls,
        response: float = 0.3,
        damping_ratio: float = 1.0,
        mass: float = 1.0,
        *,
        initial_velocity: float = 0.0,
        rest_distance: float = 0.01,
        rest_velocity: float = 0.01,
    ) -> "SpringConfig":
        """Build a config from a perceptual response time in seconds.

        ``response`` is the period of the corresponding undamped oscillation:
        ``omega = 2*pi / response``.  Smaller values are snappier.
        """

        response = float(response)
        mass = float(mass)
        if not math.isfinite(response) or response <= 0.0:
            raise ValueError("response must be a finite number greater than 0")
        if not math.isfinite(mass) or mass <= 0.0:
            raise ValueError("mass must be a finite number greater than 0")
        omega = (2.0 * math.pi) / response
        stiffness = omega * omega * mass
        return cls.from_damping_ratio(
            stiffness=stiffness,
            damping_ratio=damping_ratio,
            mass=mass,
            initial_velocity=initial_velocity,
            rest_distance=rest_distance,
            rest_velocity=rest_velocity,
        )


@dataclass(frozen=True, slots=True)
class SpringState:
    """Immutable snapshot of a spring's position, velocity, and target."""

    position: float
    velocity: float
    target: float
    settled: bool = False
    time: float = 0.0


def _is_settled(position: float, velocity: float, target: float, config: SpringConfig) -> bool:
    return (
        abs(position - target) <= config.rest_distance
        and abs(velocity) <= config.rest_velocity
    )


def spring_step(
    position: float,
    velocity: float,
    target: float,
    dt: float,
    config: SpringConfig | None = None,
) -> tuple[float, float]:
    """Advance a spring by ``dt`` seconds and return ``(position, velocity)``.

    This is the closed-form solution of ``m*x'' + c*x' + k*(x - target) = 0``.
    ``dt`` must be non-negative.  Settlement snapping is applied using the
    config thresholds, so a settled spring returns exactly ``(target, 0.0)``.
    """

    config = config or SpringConfig()
    position = float(position)
    velocity = float(velocity)
    target = float(target)
    dt = float(dt)

    if not math.isfinite(position) or not math.isfinite(velocity) or not math.isfinite(target):
        raise ValueError("position, velocity, and target must be finite")
    if not math.isfinite(dt) or dt < 0.0:
        raise ValueError("dt must be a finite number greater than or equal to 0")

    if _is_settled(position, velocity, target, config):
        return target, 0.0
    if dt == 0.0:
        return position, velocity

    displacement = position - target
    omega = config.omega
    zeta = config.damping_ratio
    damping = zeta * omega

    if zeta < 1.0 - 1e-12:
        # Underdamped: decaying oscillation.
        damped_omega = omega * math.sqrt(1.0 - zeta * zeta)
        decay = math.exp(-damping * dt)
        cos_term = math.cos(damped_omega * dt)
        sin_term = math.sin(damped_omega * dt)
        b = (velocity + damping * displacement) / damped_omega
        new_displacement = decay * (displacement * cos_term + b * sin_term)
        new_velocity = decay * (
            velocity * cos_term
            - ((damping * velocity + omega * omega * displacement) / damped_omega) * sin_term
        )
    elif zeta <= 1.0 + 1e-12:
        # Critically damped: repeated real root at -omega.
        decay = math.exp(-omega * dt)
        c = velocity + omega * displacement
        new_displacement = (displacement + c * dt) * decay
        new_velocity = (velocity - omega * c * dt) * decay
    else:
        # Overdamped: two distinct real negative roots.
        root = math.sqrt(zeta * zeta - 1.0)
        # Stable forms of the two roots avoid catastrophic cancellation when
        # the spring is very overdamped.
        r1 = -omega / (zeta + root)
        r2 = -damping - omega * root
        exp1 = math.exp(r1 * dt)
        exp2 = math.exp(r2 * dt)
        c1 = (velocity - r2 * displacement) / (r1 - r2)
        c2 = displacement - c1
        new_displacement = c1 * exp1 + c2 * exp2
        new_velocity = c1 * r1 * exp1 + c2 * r2 * exp2

    new_position = target + new_displacement
    if _is_settled(new_position, new_velocity, target, config):
        return target, 0.0
    return new_position, new_velocity


class SpringSolver:
    """Stateful, retargetable spring.

    Typical use::

        spring = SpringSolver(initial=0.0, config=SpringConfig())
        spring.set_target(1.0)
        while not spring.is_settled:
            spring.step(1.0 / 60.0)
            use(spring.position)

    Retargeting preserves the current velocity by default, which gives the
    natural "catch it where it is" feel when a user reverses an animation.
    """

    def __init__(
        self,
        initial: float = 0.0,
        config: SpringConfig | None = None,
        *,
        target: float | None = None,
        velocity: float | None = None,
    ) -> None:
        self._config = config or SpringConfig()
        initial = float(initial)
        if not math.isfinite(initial):
            raise ValueError("initial must be finite")
        self._target = initial if target is None else float(target)
        if not math.isfinite(self._target):
            raise ValueError("target must be finite")
        self._velocity = (
            self._config.initial_velocity if velocity is None else float(velocity)
        )
        if not math.isfinite(self._velocity):
            raise ValueError("velocity must be finite")
        self._position = initial
        self._time = 0.0

    @property
    def config(self) -> SpringConfig:
        return self._config

    @property
    def position(self) -> float:
        return self._position

    @property
    def velocity(self) -> float:
        return self._velocity

    @property
    def target(self) -> float:
        return self._target

    @property
    def time(self) -> float:
        """Total simulated time in seconds."""

        return self._time

    @property
    def displacement(self) -> float:
        return self._position - self._target

    @property
    def is_settled(self) -> bool:
        return _is_settled(self._position, self._velocity, self._target, self._config)

    @property
    def state(self) -> SpringState:
        return SpringState(
            position=self._position,
            velocity=self._velocity,
            target=self._target,
            settled=self.is_settled,
            time=self._time,
        )

    def set_target(self, target: float, *, velocity: float | None = None) -> None:
        """Change the target, preserving velocity unless explicitly replaced."""

        target = float(target)
        if not math.isfinite(target):
            raise ValueError("target must be finite")
        self._target = target
        if velocity is not None:
            velocity = float(velocity)
            if not math.isfinite(velocity):
                raise ValueError("velocity must be finite")
            self._velocity = velocity
        if _is_settled(self._position, self._velocity, self._target, self._config):
            self._position = self._target
            self._velocity = 0.0

    def step(self, dt: float) -> SpringState:
        """Advance by ``dt`` seconds and return the new state."""

        dt = float(dt)
        if not math.isfinite(dt) or dt < 0.0:
            raise ValueError("dt must be a finite number greater than or equal to 0")
        position, velocity = spring_step(
            self._position,
            self._velocity,
            self._target,
            dt,
            self._config,
        )
        self._position = position
        self._velocity = velocity
        self._time += dt
        return self.state

    def advance(self, dt: float) -> float:
        """Advance by ``dt`` seconds and return the new position."""

        return self.step(dt).position

    def snap(self, value: float | None = None) -> float:
        """Jump immediately to the target (or ``value``) with zero velocity."""

        if value is not None:
            value = float(value)
            if not math.isfinite(value):
                raise ValueError("value must be finite")
            self._target = value
        self._position = self._target
        self._velocity = 0.0
        return self._position

    def reset(
        self,
        initial: float | None = None,
        *,
        target: float | None = None,
        velocity: float | None = None,
    ) -> None:
        """Restore an initial state and reset simulated time."""

        if initial is not None:
            initial = float(initial)
            if not math.isfinite(initial):
                raise ValueError("initial must be finite")
            self._position = initial
        if target is not None:
            target = float(target)
            if not math.isfinite(target):
                raise ValueError("target must be finite")
            self._target = target
        self._velocity = (
            self._config.initial_velocity if velocity is None else float(velocity)
        )
        if not math.isfinite(self._velocity):
            raise ValueError("velocity must be finite")
        self._time = 0.0
        if self.is_settled:
            self._position = self._target
            self._velocity = 0.0
