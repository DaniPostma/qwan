"""Constraint model and single-axis sizing solver.

A :class:`Constraint` combines a sizing mode with optional min/max bounds:

* ``FIXED`` -- rigid size, validated inside ``[min_size, max_size]``.
* ``FLEX`` -- starts at ``min_size`` and grows proportionally to ``weight``
  when the axis has positive free space, never exceeding ``max_size``.
* ``FIT`` -- natural size is the measured content size clamped to bounds;
  shrinks toward ``min_size`` when the axis is over-subscribed.

The solver is shared by flex and grid layout so min/max sizing, overflow
accounting, and deterministic apportionment behave identically.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from enum import Enum
from typing import Sequence

from .geometry import (
    Justify,
    LayoutError,
    _require_int,
    _require_number,
    distribute,
)


class ConstraintMode(str, Enum):
    """Primary sizing mode of a :class:`Constraint`."""

    FIXED = "fixed"
    FLEX = "flex"
    FIT = "fit"


@dataclass(frozen=True)
class Constraint:
    """Size request plus lower/upper bounds for one axis.

    Prefer the :meth:`fixed`, :meth:`flex`, and :meth:`fit` factories.
    ``value`` holds the cell size for ``FIXED`` mode and is ``None`` otherwise.
    ``min_size`` and ``max_size`` are inclusive cell counts.
    """

    mode: ConstraintMode = ConstraintMode.FIT
    value: int | None = None
    weight: float = 1.0
    min_size: int = 0
    max_size: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.mode, ConstraintMode):
            try:
                object.__setattr__(self, "mode", ConstraintMode(self.mode))
            except (TypeError, ValueError) as exc:
                raise ValueError(f"unknown constraint mode: {self.mode!r}") from exc
        _require_int(self.min_size, "min_size", minimum=0)
        if self.max_size is not None:
            _require_int(self.max_size, "max_size", minimum=0)
            if self.max_size < self.min_size:
                raise ValueError(
                    f"max_size ({self.max_size}) must be >= min_size ({self.min_size})"
                )
        weight = _require_number(self.weight, "weight")
        if self.mode is ConstraintMode.FLEX and weight <= 0:
            raise ValueError("flex weight must be > 0")
        if self.mode is ConstraintMode.FIXED:
            if self.value is None:
                raise ValueError("fixed constraints require a value")
            _require_int(self.value, "value", minimum=0)
            if self.value < self.min_size:
                raise ValueError("fixed value must be >= min_size")
            if self.max_size is not None and self.value > self.max_size:
                raise ValueError("fixed value must be <= max_size")
        elif self.value is not None:
            raise ValueError(f"{self.mode.value} constraints must not set value")

    @classmethod
    def fixed(
        cls,
        size: int,
        *,
        min_size: int = 0,
        max_size: int | None = None,
    ) -> "Constraint":
        """Create a rigid size constraint; ``size`` must lie within bounds."""
        return cls(
            mode=ConstraintMode.FIXED,
            value=size,
            min_size=min_size,
            max_size=max_size,
        )

    @classmethod
    def flex(
        cls,
        weight: float = 1.0,
        *,
        min_size: int = 0,
        max_size: int | None = None,
    ) -> "Constraint":
        """Create a flex constraint growing in proportion to ``weight``."""
        return cls(
            mode=ConstraintMode.FLEX,
            weight=weight,
            min_size=min_size,
            max_size=max_size,
        )

    @classmethod
    def fit(
        cls,
        *,
        min_size: int = 0,
        max_size: int | None = None,
    ) -> "Constraint":
        """Create a fit-content constraint bounded by min/max."""
        return cls(
            mode=ConstraintMode.FIT,
            min_size=min_size,
            max_size=max_size,
        )

    def clamp(self, size: int) -> int:
        """Clamp a proposed integer size into this constraint's bounds."""
        _require_int(size, "size")
        result = max(self.min_size, size)
        if self.max_size is not None:
            result = min(result, self.max_size)
        return result

    def natural_size(self, fit_size: int = 0) -> int:
        """Return the pre-distribution size for this constraint.

        ``FIXED`` uses its value, ``FIT`` uses ``fit_size``, and ``FLEX``
        starts at ``min_size``.  All results are clamped to the bounds.
        """
        _require_int(fit_size, "fit_size", minimum=0)
        if self.mode is ConstraintMode.FIXED:
            assert self.value is not None
            return self.clamp(self.value)
        if self.mode is ConstraintMode.FIT:
            return self.clamp(fit_size)
        return self.clamp(0)

    def with_bounds(
        self, *, min_size: int | None = None, max_size: int | None = None
    ) -> "Constraint":
        """Return a copy with selected bounds replaced."""
        new_min = self.min_size if min_size is None else min_size
        new_max = self.max_size if max_size is None else max_size
        return replace(self, min_size=new_min, max_size=new_max)


@dataclass(frozen=True)
class AxisSolution:
    """Result of solving constraints along one axis.

    ``sizes`` are unclipped resolved sizes, ``overflow`` is the number of
    cells by which they exceed ``available`` (zero when they fit), and ``used``
    is ``sum(sizes)``.
    """

    sizes: tuple[int, ...]
    overflow: int = 0
    used: int = 0

    @property
    def fits(self) -> bool:
        return self.overflow == 0


def _grow_flex(
    sizes: list[int],
    constraints: Sequence[Constraint],
    extra: int,
) -> list[int]:
    remaining = extra
    while remaining > 0:
        active = [
            index
            for index, constraint in enumerate(constraints)
            if constraint.mode is ConstraintMode.FLEX
            and (constraint.max_size is None or sizes[index] < constraint.max_size)
        ]
        if not active:
            break
        weights = [constraints[index].weight for index in active]
        shares = distribute(remaining, weights)
        progressed = 0
        for index, share in zip(active, shares):
            cap = constraints[index].max_size
            room = share if cap is None else min(share, cap - sizes[index])
            if room > 0:
                sizes[index] += room
                progressed += room
        if progressed == 0:
            break
        remaining -= progressed
    return sizes


def _shrink_flexible(
    sizes: list[int],
    constraints: Sequence[Constraint],
    deficit: int,
) -> list[int]:
    remaining = deficit
    while remaining > 0:
        active = [
            index
            for index, constraint in enumerate(constraints)
            if constraint.mode in (ConstraintMode.FIT, ConstraintMode.FLEX)
            and sizes[index] > constraint.min_size
        ]
        if not active:
            break
        weights = [
            float(sizes[index] - constraints[index].min_size) for index in active
        ]
        shares = distribute(remaining, weights)
        progressed = 0
        for index, share in zip(active, shares):
            excess = sizes[index] - constraints[index].min_size
            room = min(share, excess)
            if room > 0:
                sizes[index] -= room
                progressed += room
        if progressed == 0:
            break
        remaining -= progressed
    return sizes


def solve_constraints(
    available: int,
    constraints: Sequence[Constraint],
    fit_sizes: Sequence[int] | None = None,
) -> AxisSolution:
    """Resolve constraints into integer sizes for ``available`` cells.

    * Positive free space is distributed only among ``FLEX`` items, weighted
      by ``weight``, with capped items frozen and leftover cells re-apportioned.
    * Negative free space shrinks ``FIT``/``FLEX`` items toward ``min_size``
      in proportion to their excess; ``FIXED`` items never shrink.
    * If minimums or rigid sizes still exceed ``available``, sizes stay at
      their lower bounds and ``overflow`` reports the excess.  Callers clip
      final boxes to the container for a stable tiny-terminal fallback.
    * ``fit_sizes`` is optional and must match ``constraints`` in length when
      provided; missing entries default to zero.
    """
    _require_int(available, "available", minimum=0)
    n = len(constraints)
    for index, constraint in enumerate(constraints):
        if not isinstance(constraint, Constraint):
            raise TypeError(f"constraints[{index}] must be a Constraint")
    if fit_sizes is None:
        fit = [0] * n
    else:
        if len(fit_sizes) != n:
            raise LayoutError(
                f"fit_sizes length ({len(fit_sizes)}) must match constraints ({n})"
            )
        fit = [
            _require_int(size, f"fit_sizes[{index}]", minimum=0)
            for index, size in enumerate(fit_sizes)
        ]
    if n == 0:
        return AxisSolution((), 0, 0)
    sizes = [
        constraint.natural_size(fit[index])
        for index, constraint in enumerate(constraints)
    ]
    total = sum(sizes)
    if total < available:
        sizes = _grow_flex(sizes, constraints, available - total)
    elif total > available:
        sizes = _shrink_flexible(sizes, constraints, total - available)
    used = sum(sizes)
    return AxisSolution(tuple(sizes), max(0, used - available), used)


def justify_spacing(
    free_space: int,
    count: int,
    justify: Justify,
) -> tuple[int, tuple[int, ...]]:
    """Return ``(leading, between_gaps)`` for main-axis justification.

    ``free_space`` is the unallocated main-axis extent (``>= 0``).  Remainder
    cells go to the earliest gaps for the space-* modes; integer ``CENTER``
    puts the odd cell on the trailing side.
    """
    _require_int(free_space, "free_space", minimum=0)
    _require_int(count, "count", minimum=0)
    if not isinstance(justify, Justify):
        justify = Justify(justify)
    if count == 0:
        return 0, ()
    if justify is Justify.START:
        return 0, (0,) * (count - 1)
    if justify is Justify.CENTER:
        return free_space // 2, (0,) * (count - 1)
    if justify is Justify.END:
        return free_space, (0,) * (count - 1)
    if justify is Justify.SPACE_BETWEEN:
        if count == 1:
            return 0, ()
        return 0, distribute(free_space, [1.0] * (count - 1))
    if justify is Justify.SPACE_AROUND:
        slots = distribute(free_space, [1.0] * (2 * count))
        gaps = tuple(
            slots[2 * index + 1] + slots[2 * index + 2]
            for index in range(count - 1)
        )
        return slots[0], gaps
    # SPACE_EVENLY: count + 1 equal slots, leading then between gaps.
    slots = distribute(free_space, [1.0] * (count + 1))
    return slots[0], tuple(slots[1:count])
