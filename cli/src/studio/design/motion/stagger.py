"""Staggered list enter/exit choreography.

A :class:`StaggeredList` assigns each item a delayed start offset (computed by
:func:`stagger_delays`) and interpolates per-item progress over a shared
duration.  State snapshots are plain dataclasses so list widgets can apply
opacity/vertical offsets to rows without knowing about timing internals.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .constants import duration_seconds
from .easing import Easing, EasingSpec, clamp_unit, get_easing
from .reduced_motion import ReducedMotionConfig, resolve_reduced_motion

__all__ = [
    "STAGGER_ORDERS",
    "stagger_delays",
    "StaggerItemState",
    "StaggeredList",
]

_ReducedSetting = ReducedMotionConfig | str | bool | Mapping[str, Any] | None
STAGGER_ORDERS = ("forward", "reverse", "center", "edges")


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


def _non_negative(value: Any, name: str) -> float:
    number = _finite(value, name)
    if number < 0.0:
        raise ValueError(f"{name} must be greater than or equal to 0")
    return number


def _validate_order(order: str) -> str:
    if not isinstance(order, str):
        raise TypeError("order must be a string")
    key = order.strip().lower().replace("-", "_").replace(" ", "_")
    if key not in STAGGER_ORDERS:
        allowed = ", ".join(STAGGER_ORDERS)
        raise ValueError(f"unknown stagger order {order!r}; choose from: {allowed}")
    return key


def stagger_delays(
    count: int,
    step: float = 0.04,
    *,
    order: str = "forward",
    max_delay: float | None = None,
) -> tuple[float, ...]:
    """Return per-item start delays for ``count`` staggered items.

    Orders: ``forward`` (first item first), ``reverse``, ``center`` (middle
    first), and ``edges`` (outer items first).  ``max_delay`` optionally caps
    the computed delays without changing their ordering.
    """

    if isinstance(count, bool) or not isinstance(count, int):
        raise TypeError("count must be an int")
    if count < 0:
        raise ValueError("count must be greater than or equal to 0")
    step_value = _non_negative(step, "step")
    key = _validate_order(order)
    cap = None if max_delay is None else _non_negative(max_delay, "max_delay")

    delays: list[float] = []
    for index in range(count):
        if key == "forward":
            rank = index
        elif key == "reverse":
            rank = count - 1 - index
        elif key == "center":
            rank = abs(index - (count - 1) / 2.0)
        else:  # edges
            center = (count - 1) / 2.0
            rank = center - abs(index - center)
        delay = float(rank) * step_value
        if cap is not None and delay > cap:
            delay = cap
        delays.append(delay)
    return tuple(delays)


@dataclass(frozen=True, slots=True)
class StaggerItemState:
    """Visual state for one row of a staggered list."""

    index: int
    progress: float
    eased: float
    opacity: float
    offset_y: float
    visible: bool
    done: bool

    @property
    def offset_x(self) -> float:
        return 0.0


class StaggeredList:
    """Choreographed enter/exit state for a fixed-count list of items."""

    def __init__(
        self,
        count: int,
        *,
        step: float = 0.04,
        base_delay: float = 0.0,
        item_duration: float | str = "base",
        easing: EasingSpec = "out",
        exit_easing: EasingSpec = "in",
        order: str = "forward",
        exit_order: str = "reverse",
        enter_offset_y: float = 1.0,
        exit_offset_y: float = -1.0,
        max_delay: float | None = None,
        reduced_motion: _ReducedSetting = None,
        env: Mapping[str, str] | None = None,
    ) -> None:
        if isinstance(count, bool) or not isinstance(count, int):
            raise TypeError("count must be an int")
        if count < 0:
            raise ValueError("count must be greater than or equal to 0")
        self._step = _non_negative(step, "step")
        self._base_delay = _non_negative(base_delay, "base_delay")
        self._item_duration = duration_seconds(item_duration, default="base")
        self._enter_easing: Easing = get_easing(easing)
        self._exit_easing: Easing = get_easing(exit_easing)
        self._order = _validate_order(order)
        self._exit_order = _validate_order(exit_order)
        self._enter_offset_y = _finite(enter_offset_y, "enter_offset_y")
        self._exit_offset_y = _finite(exit_offset_y, "exit_offset_y")
        self._max_delay = None if max_delay is None else _non_negative(max_delay, "max_delay")
        self._reduced = resolve_reduced_motion(reduced_motion, env=env)
        self._count = count
        self._enter_delays = self._build_delays(count, self._order)
        self._exit_delays = self._build_delays(count, self._exit_order)
        self._phase = "idle"
        self._elapsed = 0.0

    def _build_delays(self, count: int, order: str) -> tuple[float, ...]:
        raw = stagger_delays(count, self._step, order=order, max_delay=self._max_delay)
        return tuple(self._base_delay + delay for delay in raw)

    # -- properties -------------------------------------------------------

    @property
    def count(self) -> int:
        return self._count

    @property
    def step(self) -> float:
        return self._step

    @property
    def base_delay(self) -> float:
        return self._base_delay

    @property
    def item_duration(self) -> float:
        return self._item_duration

    @property
    def phase(self) -> str:
        """One of ``idle``, ``entering``, ``visible``, ``exiting``, ``hidden``."""

        return self._phase

    @property
    def elapsed(self) -> float:
        return self._elapsed

    @property
    def reduced(self) -> bool:
        return self._reduced

    @property
    def enter_delays(self) -> tuple[float, ...]:
        return self._enter_delays

    @property
    def exit_delays(self) -> tuple[float, ...]:
        return self._exit_delays

    @property
    def total_enter_duration(self) -> float:
        if self._count == 0:
            return 0.0
        return max(self._enter_delays) + self._item_duration

    @property
    def total_exit_duration(self) -> float:
        if self._count == 0:
            return 0.0
        return max(self._exit_delays) + self._item_duration

    @property
    def is_animating(self) -> bool:
        return self._phase in ("entering", "exiting")

    @property
    def done(self) -> bool:
        return not self.is_animating

    # -- transport --------------------------------------------------------

    def enter(self, *, restart: bool = False) -> "StaggeredList":
        """Start the staggered enter animation."""

        if self._reduced or self._count == 0:
            self._phase = "visible"
            self._elapsed = 0.0
            return self
        if self._phase == "visible" and not restart:
            return self
        self._phase = "entering"
        self._elapsed = 0.0
        return self

    def exit(self, *, immediate: bool = False) -> "StaggeredList":
        """Start the staggered exit animation."""

        if immediate or self._reduced or self._count == 0:
            self._phase = "hidden"
            self._elapsed = 0.0
            return self
        self._phase = "exiting"
        self._elapsed = 0.0
        return self

    def reset(self) -> "StaggeredList":
        self._phase = "idle"
        self._elapsed = 0.0
        return self

    def finish(self) -> None:
        """Jump to the endpoint of the active enter/exit phase."""

        if self._phase == "entering":
            self._elapsed = self.total_enter_duration
            self._phase = "visible"
        elif self._phase == "exiting":
            self._elapsed = self.total_exit_duration
            self._phase = "hidden"

    def set_count(self, count: int) -> "StaggeredList":
        if isinstance(count, bool) or not isinstance(count, int):
            raise TypeError("count must be an int")
        if count < 0:
            raise ValueError("count must be greater than or equal to 0")
        if count == self._count:
            return self
        self._count = count
        self._enter_delays = self._build_delays(count, self._order)
        self._exit_delays = self._build_delays(count, self._exit_order)
        self._phase = "idle"
        self._elapsed = 0.0
        return self

    def update(self, dt: float) -> tuple[StaggerItemState, ...]:
        delta = _non_negative(dt, "dt")
        if self._phase == "entering":
            self._elapsed += delta
            if self._elapsed >= self.total_enter_duration - 1e-12:
                self._elapsed = self.total_enter_duration
                self._phase = "visible"
        elif self._phase == "exiting":
            self._elapsed += delta
            if self._elapsed >= self.total_exit_duration - 1e-12:
                self._elapsed = self.total_exit_duration
                self._phase = "hidden"
        return self.states()

    def advance(self, dt: float) -> tuple[StaggerItemState, ...]:
        return self.update(dt)

    def __call__(self, dt: float) -> tuple[StaggerItemState, ...]:
        return self.update(dt)

    # -- sampling ---------------------------------------------------------

    def progress(self, index: int) -> float:
        self._validate_index(index)
        phase = self._phase
        if phase in ("idle", "hidden"):
            return 0.0
        if phase == "visible":
            return 1.0
        if phase == "entering":
            start = self._enter_delays[index]
            if self._item_duration <= 0.0:
                return 1.0 if self._elapsed >= start - 1e-12 else 0.0
            return clamp_unit((self._elapsed - start) / self._item_duration)
        # exiting
        start = self._exit_delays[index]
        if self._item_duration <= 0.0:
            hidden = 1.0 if self._elapsed >= start - 1e-12 else 0.0
        else:
            hidden = clamp_unit((self._elapsed - start) / self._item_duration)
        return 1.0 - hidden

    def state(self, index: int) -> StaggerItemState:
        raw = self.progress(index)
        if self._phase in ("idle", "hidden"):
            return StaggerItemState(
                index=index,
                progress=0.0,
                eased=0.0,
                opacity=0.0,
                offset_y=self._exit_offset_y,
                visible=False,
                done=True,
            )
        if self._phase == "exiting":
            hide = 1.0 - raw
            eased_hide = float(self._exit_easing(hide))
            opacity = max(0.0, min(1.0, 1.0 - eased_hide))
            offset_y = self._exit_offset_y * eased_hide
            return StaggerItemState(
                index=index,
                progress=raw,
                eased=1.0 - eased_hide,
                opacity=opacity,
                offset_y=offset_y,
                visible=raw > 1e-9,
                done=raw <= 1e-9,
            )
        eased = float(self._enter_easing(raw))
        opacity = max(0.0, min(1.0, eased))
        offset_y = self._enter_offset_y * (1.0 - eased)
        return StaggerItemState(
            index=index,
            progress=raw,
            eased=eased,
            opacity=opacity,
            offset_y=offset_y,
            visible=raw > 1e-9 or self._phase == "visible",
            done=raw >= 1.0 - 1e-9,
        )

    def states(self) -> tuple[StaggerItemState, ...]:
        return tuple(self.state(index) for index in range(self._count))

    @property
    def items(self) -> tuple[StaggerItemState, ...]:
        return self.states()

    def _validate_index(self, index: int) -> None:
        if isinstance(index, bool) or not isinstance(index, int):
            raise TypeError("index must be an int")
        if index < 0 or index >= self._count:
            raise IndexError(f"stagger item index out of range: {index}")
