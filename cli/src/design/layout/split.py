"""Split-pane geometry and divider drag math.

A split has two panes separated by a divider.  ``Axis.HORIZONTAL`` arranges
panes left/right with a vertical divider; ``Axis.VERTICAL`` stacks them with a
horizontal divider.  Ratios are preserved across container resizes while
minimum sizes are scaled down proportionally when the container is too small.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Sequence

from .geometry import (
    Axis,
    Rect,
    _require_int,
    _require_number,
    clamp,
    clamp_float,
    distribute,
    round_half_up,
)


@dataclass(frozen=True)
class SplitConfig:
    """Persistent split state: orientation, ratio, divider, and minimums."""

    orientation: Axis = Axis.HORIZONTAL
    ratio: float = 0.5
    divider_size: int = 1
    first_min: int = 0
    second_min: int = 0
    snap_points: tuple[float, ...] = ()
    snap_threshold: float = 0.02

    def __post_init__(self) -> None:
        if not isinstance(self.orientation, Axis):
            object.__setattr__(self, "orientation", Axis(self.orientation))
        ratio = _require_number(self.ratio, "ratio")
        if ratio < 0 or ratio > 1:
            raise ValueError("ratio must be within [0, 1]")
        _require_int(self.divider_size, "divider_size", minimum=0)
        _require_int(self.first_min, "first_min", minimum=0)
        _require_int(self.second_min, "second_min", minimum=0)
        threshold = _require_number(self.snap_threshold, "snap_threshold")
        if threshold < 0:
            raise ValueError("snap_threshold must be >= 0")
        points: list[float] = []
        for index, point in enumerate(self.snap_points):
            value = _require_number(point, f"snap_points[{index}]")
            if value < 0 or value > 1:
                raise ValueError("snap points must be within [0, 1]")
            points.append(value)
        object.__setattr__(self, "snap_points", tuple(sorted(set(points))))

    def with_ratio(self, ratio: float) -> "SplitConfig":
        """Return a copy with ``ratio`` clamped into ``[0, 1]``."""
        number = _require_number(ratio, "ratio")
        return replace(self, ratio=clamp_float(number, 0.0, 1.0))

    def geometry(self, container: Rect) -> "SplitGeometry":
        """Compute pane and divider rectangles inside ``container``."""
        if not isinstance(container, Rect):
            raise TypeError("container must be a Rect")
        total = (
            container.width
            if self.orientation is Axis.HORIZONTAL
            else container.height
        )
        divider_extent = min(self.divider_size, total)
        available = max(0, total - divider_extent)
        first_min, second_min = _effective_mins(
            available, self.first_min, self.second_min
        )
        target = round_half_up(self.ratio * available) if available > 0 else 0
        first_extent = clamp(target, first_min, available - second_min)
        second_extent = available - first_extent
        if self.orientation is Axis.HORIZONTAL:
            first = Rect(container.x, container.y, first_extent, container.height)
            divider = Rect(
                container.x + first_extent,
                container.y,
                divider_extent,
                container.height,
            )
            second = Rect(
                container.x + first_extent + divider_extent,
                container.y,
                second_extent,
                container.height,
            )
        else:
            first = Rect(container.x, container.y, container.width, first_extent)
            divider = Rect(
                container.x,
                container.y + first_extent,
                container.width,
                divider_extent,
            )
            second = Rect(
                container.x,
                container.y + first_extent + divider_extent,
                container.width,
                second_extent,
            )
        effective_ratio = first_extent / available if available > 0 else 0.0
        return SplitGeometry(
            container=container,
            orientation=self.orientation,
            first=first,
            divider=divider,
            second=second,
            ratio=effective_ratio,
            divider_size=self.divider_size,
            requested_ratio=self.ratio,
        )

    def resize_first(self, container: Rect, first_extent: int) -> "SplitConfig":
        """Return a config whose first pane targets ``first_extent`` cells.

        The target is clamped by effective minimums, snapped to the nearest
        feasible snap point when within ``snap_threshold`` of the available
        extent, then converted back to a ratio.  When the container has no
        space beside the divider the config is returned unchanged so a later
        resize preserves the user's ratio.
        """
        if not isinstance(container, Rect):
            raise TypeError("container must be a Rect")
        _require_int(first_extent, "first_extent")
        total = (
            container.width
            if self.orientation is Axis.HORIZONTAL
            else container.height
        )
        divider_extent = min(self.divider_size, total)
        available = max(0, total - divider_extent)
        if available <= 0:
            return self
        first_min, second_min = _effective_mins(
            available, self.first_min, self.second_min
        )
        target = clamp(first_extent, first_min, available - second_min)
        if self.snap_points and self.snap_threshold > 0:
            snap_distance = max(
                1, round_half_up(self.snap_threshold * available)
            )
            best_first: int | None = None
            best_distance: int | None = None
            for point in self.snap_points:
                candidate = clamp(
                    round_half_up(point * available),
                    first_min,
                    available - second_min,
                )
                distance = abs(candidate - target)
                if distance <= snap_distance and (
                    best_distance is None or distance < best_distance
                ):
                    best_first = candidate
                    best_distance = distance
            if best_first is not None:
                target = best_first
        return replace(self, ratio=target / available)

    def drag(self, container: Rect, delta: int) -> "SplitConfig":
        """Return a config after dragging the divider by ``delta`` cells.

        Positive ``delta`` moves the divider right/down, growing the first
        pane; negative moves it left/up.  The current effective geometry is
        the drag origin, so clamping and minimums are respected incrementally.
        """
        if not isinstance(container, Rect):
            raise TypeError("container must be a Rect")
        _require_int(delta, "delta")
        geometry = self.geometry(container)
        first_extent = (
            geometry.first.width
            if self.orientation is Axis.HORIZONTAL
            else geometry.first.height
        )
        return self.resize_first(container, first_extent + delta)


@dataclass(frozen=True)
class SplitGeometry:
    """Resolved split rectangles and effective ratio."""

    container: Rect
    orientation: Axis
    first: Rect
    divider: Rect
    second: Rect
    ratio: float
    divider_size: int = 1
    requested_ratio: float = 0.5

    @property
    def panes(self) -> tuple[Rect, Rect]:
        return (self.first, self.second)

    @property
    def first_extent(self) -> int:
        return (
            self.first.width
            if self.orientation is Axis.HORIZONTAL
            else self.first.height
        )

    @property
    def second_extent(self) -> int:
        return (
            self.second.width
            if self.orientation is Axis.HORIZONTAL
            else self.second.height
        )

    @property
    def divider_extent(self) -> int:
        return (
            self.divider.width
            if self.orientation is Axis.HORIZONTAL
            else self.divider.height
        )

    @property
    def available_extent(self) -> int:
        return self.first_extent + self.second_extent

    def hit_divider(self, x: int, y: int, tolerance: int = 0) -> bool:
        """Hit-test the divider, optionally expanding it by ``tolerance``."""
        _require_int(x, "x")
        _require_int(y, "y")
        _require_int(tolerance, "tolerance", minimum=0)
        expanded = Rect(
            self.divider.x - tolerance,
            self.divider.y - tolerance,
            self.divider.width + 2 * tolerance,
            self.divider.height + 2 * tolerance,
        )
        return expanded.contains(x, y)


def _effective_mins(
    available: int, first_min: int, second_min: int
) -> tuple[int, int]:
    """Scale minimums down proportionally when both cannot fit."""
    if first_min + second_min <= available:
        return first_min, second_min
    first, second = distribute(
        available, [float(first_min), float(second_min)]
    )
    return first, second


def split_rects(
    container: Rect,
    ratios: Sequence[float],
    *,
    orientation: Axis = Axis.HORIZONTAL,
    divider_size: int = 1,
    mins: Sequence[int] | None = None,
) -> tuple[tuple[Rect, ...], tuple[Rect, ...]]:
    """Split a rectangle into N panes with dividers (convenience helper).

    ``ratios`` are normalized if they do not sum to 1 and zero-weight panes
    receive zero extent unless protected by a minimum.  Minimums are scaled
    proportionally if needed.  Returns ``(pane_rects, divider_rects)`` with
    all geometry inside ``container``.  A single pane fills the container and
    has no divider; zero panes returns empty tuples.
    """
    if not isinstance(container, Rect):
        raise TypeError("container must be a Rect")
    if not isinstance(orientation, Axis):
        orientation = Axis(orientation)
    _require_int(divider_size, "divider_size", minimum=0)
    count = len(ratios)
    if count == 0:
        return (), ()
    clean: list[float] = []
    for index, ratio in enumerate(ratios):
        number = _require_number(ratio, f"ratios[{index}]")
        if number < 0:
            raise ValueError("ratios must be >= 0")
        clean.append(number)
    ratio_sum = sum(clean)
    if ratio_sum <= 0:
        clean = [1.0] * count
        ratio_sum = float(count)
    weights = [ratio / ratio_sum for ratio in clean]
    min_values = [0] * count
    if mins is not None:
        if len(mins) != count:
            raise ValueError("mins must match ratios length")
        min_values = [
            _require_int(value, f"mins[{index}]", minimum=0)
            for index, value in enumerate(mins)
        ]
    total = container.width if orientation is Axis.HORIZONTAL else container.height
    divider_extent = (
        min(divider_size, total // (count - 1)) if count > 1 else 0
    )
    dividers_total = divider_extent * (count - 1)
    available = max(0, total - dividers_total)
    if sum(min_values) > available:
        min_values = list(distribute(available, [float(v) for v in min_values]))
    # Allocate proportionally from total available, then enforce minimums by
    # freezing deficit panes and redistributing the remainder deterministically.
    sizes = list(distribute(available, weights))
    for _ in range(count):
        deficits = [
            max(0, min_values[index] - sizes[index]) for index in range(count)
        ]
        if not any(deficits):
            break
        for index, deficit in enumerate(deficits):
            sizes[index] += deficit
        excess = sum(sizes) - available
        reducible = [
            index
            for index in range(count)
            if sizes[index] > min_values[index]
        ]
        if excess <= 0 or not reducible:
            break
        capacities = [sizes[index] - min_values[index] for index in reducible]
        shares = distribute(excess, [float(value) for value in capacities])
        for index, share in zip(reducible, shares):
            sizes[index] -= min(share, sizes[index] - min_values[index])

    panes: list[Rect] = []
    dividers: list[Rect] = []
    cursor = container.x if orientation is Axis.HORIZONTAL else container.y
    for index, size in enumerate(sizes):
        if orientation is Axis.HORIZONTAL:
            panes.append(Rect(cursor, container.y, size, container.height))
            cursor += size
            if index < count - 1:
                dividers.append(
                    Rect(cursor, container.y, divider_extent, container.height)
                )
                cursor += divider_extent
        else:
            panes.append(Rect(container.x, cursor, container.width, size))
            cursor += size
            if index < count - 1:
                dividers.append(
                    Rect(container.x, cursor, container.width, divider_extent)
                )
                cursor += divider_extent
    return tuple(panes), tuple(dividers)
