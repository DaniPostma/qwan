"""Split-pane geometry, drag math, snapping, collapse, and multi-pane layout.

The two-pane :class:`SplitConfig` stores persistent user intent (orientation,
ratio, divider size, minimums, snap points, collapse state).  Geometry is a
pure function of config + container, so container resizes preserve ratios and
re-apply minimums predictably.  :class:`MultiSplitConfig` generalizes the same
semantics to N panes with N-1 dividers.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from enum import Enum
from fractions import Fraction
from typing import Sequence

from .geometry import (
    Axis,
    LayoutError,
    Rect,
    _require_int,
    _require_number,
    clamp,
    distribute,
    round_half_up,
)


class SplitSide(str, Enum):
    """Side of a two-pane split that can be collapsed."""

    FIRST = "first"
    SECOND = "second"


@dataclass(frozen=True)
class SplitGeometry:
    """Resolved two-pane split rectangles and effective ratio."""

    container: Rect
    orientation: Axis
    first: Rect
    divider: Rect
    second: Rect
    ratio: float
    divider_size: int = 1
    requested_ratio: float = 0.5
    collapsed_side: SplitSide | None = None

    @property
    def panes(self) -> tuple[Rect, Rect]:
        return (self.first, self.second)

    @property
    def is_collapsed(self) -> bool:
        return self.collapsed_side is not None

    @property
    def collapsed(self) -> bool:
        return self.collapsed_side is not None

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

    def hit_test(self, x: int, y: int, tolerance: int = 0) -> str | None:
        """Return ``'first'``, ``'second'``, ``'divider'``, or ``None``."""
        if self.hit_divider(x, y, tolerance):
            return "divider"
        if self.first.contains(x, y):
            return "first"
        if self.second.contains(x, y):
            return "second"
        return None


def _effective_mins(available: int, mins: Sequence[int]) -> list[int]:
    """Scale minimums proportionally when they cannot all fit."""
    values = list(mins)
    total = sum(values)
    if total <= available:
        return values
    if available <= 0 or total <= 0:
        return [0] * len(values)
    return list(distribute(available, [float(value) for value in values]))


def _two_mins(available: int, first_min: int, second_min: int) -> tuple[int, int]:
    if first_min + second_min <= available:
        return first_min, second_min
    first, second = distribute(
        available, [float(first_min), float(second_min)]
    )
    return first, second


def _split_rects_two(
    container: Rect,
    orientation: Axis,
    first_extent: int,
    divider_extent: int,
    second_extent: int,
) -> tuple[Rect, Rect, Rect]:
    if orientation is Axis.HORIZONTAL:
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
    return first, divider, second


@dataclass(frozen=True)
class SplitConfig:
    """Persistent two-pane split state.

    ``HORIZONTAL`` places panes left/right with a vertical divider; ``VERTICAL``
    stacks panes top/bottom with a horizontal divider.  ``collapsed`` names a
    side whose extent is reduced to ``collapsed_size`` (0 or a rail) while the
    other pane absorbs the rest.  The ratio is preserved across collapse and
    expand.
    """

    orientation: Axis = Axis.HORIZONTAL
    ratio: float = 0.5
    divider_size: int = 1
    first_min: int = 0
    second_min: int = 0
    snap_points: tuple[float, ...] = ()
    snap_threshold: float = 0.02
    collapsed: SplitSide | None = None
    collapsed_size: int = 0
    collapsible_first: bool = True
    collapsible_second: bool = True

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
        if self.collapsed is not None and not isinstance(self.collapsed, SplitSide):
            object.__setattr__(self, "collapsed", SplitSide(self.collapsed))
        _require_int(self.collapsed_size, "collapsed_size", minimum=0)
        points: list[float] = []
        for index, point in enumerate(self.snap_points):
            value = _require_number(point, f"snap_points[{index}]")
            if value < 0 or value > 1:
                raise ValueError("snap points must be within [0, 1]")
            points.append(value)
        object.__setattr__(self, "snap_points", tuple(sorted(set(points))))

    def with_ratio(self, ratio: float) -> "SplitConfig":
        """Return an expanded copy with ``ratio`` clamped into ``[0, 1]``."""
        number = _require_number(ratio, "ratio")
        clamped = min(1.0, max(0.0, number))
        return replace(self, ratio=clamped, collapsed=None)

    def collapse(
        self, side: SplitSide | str, size: int | None = None
    ) -> "SplitConfig":
        """Collapse ``side`` to ``size`` cells (default 0 or current size).

        Collapsing a side disabled by ``collapsible_first``/``_second`` returns
        the config unchanged.
        """
        target = side if isinstance(side, SplitSide) else SplitSide(side)
        if target is SplitSide.FIRST and not self.collapsible_first:
            return self
        if target is SplitSide.SECOND and not self.collapsible_second:
            return self
        if size is None:
            extent = self.collapsed_size if self.collapsed is target else 0
        else:
            _require_int(size, "size", minimum=0)
            extent = size
        return replace(self, collapsed=target, collapsed_size=extent)

    def expand(self) -> "SplitConfig":
        """Return an expanded copy, preserving the stored ratio."""
        if self.collapsed is None:
            return self
        return replace(self, collapsed=None)

    def toggle_collapse(
        self, side: SplitSide | str, size: int | None = None
    ) -> "SplitConfig":
        """Expand when ``side`` is collapsed, otherwise collapse it."""
        target = side if isinstance(side, SplitSide) else SplitSide(side)
        if self.collapsed is target:
            return self.expand()
        return self.collapse(target, size)

    def geometry(self, container: Rect) -> SplitGeometry:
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
        first_min, second_min = _two_mins(
            available, self.first_min, self.second_min
        )
        if self.collapsed is SplitSide.FIRST:
            max_first = max(0, available - second_min)
            first_extent = clamp(self.collapsed_size, 0, max_first)
            second_extent = available - first_extent
        elif self.collapsed is SplitSide.SECOND:
            max_second = max(0, available - first_min)
            second_extent = clamp(self.collapsed_size, 0, max_second)
            first_extent = available - second_extent
        else:
            target = round_half_up(self.ratio * available) if available > 0 else 0
            first_extent = clamp(target, first_min, available - second_min)
            second_extent = available - first_extent
        first, divider, second = _split_rects_two(
            container,
            self.orientation,
            first_extent,
            divider_extent,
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
            divider_size=divider_extent,
            requested_ratio=self.ratio,
            collapsed_side=self.collapsed,
        )

    def resize_first(self, container: Rect, first_extent: int) -> "SplitConfig":
        """Return an expanded config whose first pane targets ``first_extent``.

        The target is clamped by effective minimums, snapped to the nearest
        feasible snap point within ``snap_threshold`` of available extent,
        then converted back to a ratio.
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
        first_min, second_min = _two_mins(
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
        return replace(self, ratio=target / available, collapsed=None)

    def drag(self, container: Rect, delta: int) -> "SplitConfig":
        """Drag the divider by ``delta`` cells.

        Positive ``delta`` moves the divider right/down, growing the first pane.
        Dragging away from a collapsed side expands it; dragging toward an
        already collapsed side is a no-op.
        """
        if not isinstance(container, Rect):
            raise TypeError("container must be a Rect")
        _require_int(delta, "delta")
        if delta == 0:
            return self
        geometry = self.geometry(container)
        if geometry.available_extent <= 0:
            return self
        if self.collapsed is SplitSide.FIRST:
            if delta <= 0:
                return self
            return self.resize_first(container, geometry.first_extent + delta)
        if self.collapsed is SplitSide.SECOND:
            if delta >= 0:
                return self
            return self.resize_first(container, geometry.first_extent + delta)
        return self.resize_first(container, geometry.first_extent + delta)

    def multiple(
        self,
        container: Rect,
        counts: int,
        *,
        spacing: int | None = None,
    ) -> tuple[Rect, ...]:
        """Repeat this split's geometry across ``counts`` independent panes.

        Convenience for evenly dividing a strip with the same orientation,
        divider size, and effective gap.
        """
        _require_int(counts, "counts", minimum=0)
        if counts == 0:
            return ()
        if counts == 1:
            return (container,)
        divider = self.divider_size if spacing is None else spacing
        if not isinstance(divider, int) or isinstance(divider, bool) or divider < 0:
            raise ValueError("spacing must be a non-negative int")
        return split_rects(
            container,
            tuple(1.0 for _ in range(counts)),
            orientation=self.orientation,
            divider_size=divider,
        )[0]


def _allocate_with_mins(
    total: int,
    weights: Sequence[float],
    mins: Sequence[int],
) -> list[int]:
    """Allocate ``total`` cells by weight while respecting per-item minimums."""
    n = len(weights)
    if n == 0:
        return []
    clean_weights = [max(0.0, float(weight)) for weight in weights]
    limits = list(mins)
    if sum(limits) > total:
        limits = list(
            distribute(total, [float(value) for value in limits])
        )
    alloc = [0] * n
    active = list(range(n))
    remaining = total
    while active:
        weight_sum = sum(clean_weights[i] for i in active)
        if weight_sum <= 0:
            fractions = {i: Fraction(1, len(active)) for i in active}
        else:
            total_fraction = Fraction(weight_sum)
            fractions = {
                i: Fraction(clean_weights[i]) / total_fraction for i in active
            }
        frozen: list[int] = []
        for index in active:
            share = Fraction(remaining) * fractions[index]
            if share < limits[index]:
                frozen.append(index)
        if not frozen:
            break
        frozen_set = set(frozen)
        for index in frozen:
            alloc[index] = limits[index]
            remaining -= limits[index]
        active = [index for index in active if index not in frozen_set]
        if remaining < 0:
            # Defensive guard; the invariant sum(limits) <= total prevents this.
            remaining = 0
    if active and remaining > 0:
        if sum(clean_weights[i] for i in active) <= 0:
            shares = distribute(remaining, [1.0] * len(active))
        else:
            shares = distribute(
                remaining, [clean_weights[i] for i in active]
            )
        for index, share in zip(active, shares):
            alloc[index] += share
    return alloc


@dataclass(frozen=True)
class MultiSplitGeometry:
    """Resolved rectangles for an N-pane split."""

    container: Rect
    orientation: Axis
    panes: tuple[Rect, ...]
    dividers: tuple[Rect, ...]
    ratios: tuple[float, ...]
    divider_size: int = 1
    requested_ratios: tuple[float, ...] = ()
    collapsed: tuple[bool, ...] = ()

    @property
    def pane_count(self) -> int:
        return len(self.panes)

    @property
    def pane_rects(self) -> tuple[Rect, ...]:
        return self.panes

    @property
    def divider_rects(self) -> tuple[Rect, ...]:
        return self.dividers

    @property
    def available_extent(self) -> int:
        if self.orientation is Axis.HORIZONTAL:
            return sum(rect.width for rect in self.panes)
        return sum(rect.height for rect in self.panes)

    def pane_extents(self) -> tuple[int, ...]:
        if self.orientation is Axis.HORIZONTAL:
            return tuple(rect.width for rect in self.panes)
        return tuple(rect.height for rect in self.panes)

    def is_collapsed(self, index: int) -> bool:
        _require_int(index, "index", minimum=0)
        return index < len(self.collapsed) and self.collapsed[index]

    def pane_at(self, x: int, y: int) -> int | None:
        for index, pane in enumerate(self.panes):
            if pane.contains(x, y):
                return index
        return None

    def divider_at(self, x: int, y: int, tolerance: int = 0) -> int | None:
        _require_int(x, "x")
        _require_int(y, "y")
        _require_int(tolerance, "tolerance", minimum=0)
        for index, divider in enumerate(self.dividers):
            expanded = Rect(
                divider.x - tolerance,
                divider.y - tolerance,
                divider.width + 2 * tolerance,
                divider.height + 2 * tolerance,
            )
            if expanded.contains(x, y):
                return index
        return None

    def hit_test(
        self, x: int, y: int, tolerance: int = 0
    ) -> tuple[str, int] | None:
        divider = self.divider_at(x, y, tolerance)
        if divider is not None:
            return ("divider", divider)
        pane = self.pane_at(x, y)
        if pane is not None:
            return ("pane", pane)
        return None


@dataclass(frozen=True)
class MultiSplitConfig:
    """Persistent N-pane split state with collapse and boundary dragging."""

    orientation: Axis = Axis.HORIZONTAL
    ratios: tuple[float, ...] = (0.5, 0.5)
    divider_size: int = 1
    mins: tuple[int, ...] = ()
    snap_points: tuple[float, ...] = ()
    snap_threshold: float = 0.02
    collapsed: tuple[bool, ...] = ()
    collapsed_extents: tuple[int, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.orientation, Axis):
            object.__setattr__(self, "orientation", Axis(self.orientation))
        raw_ratios = tuple(self.ratios)
        clean: list[float] = []
        for index, ratio in enumerate(raw_ratios):
            value = _require_number(ratio, f"ratios[{index}]")
            if value < 0:
                raise ValueError("ratios must be >= 0")
            clean.append(value)
        count = len(clean)
        if count == 0:
            object.__setattr__(self, "ratios", ())
            object.__setattr__(self, "mins", ())
            object.__setattr__(self, "collapsed", ())
            object.__setattr__(self, "collapsed_extents", ())
            object.__setattr__(self, "snap_points", ())
            object.__setattr__(self, "snap_threshold", 0.0)
            return
        ratio_sum = sum(clean)
        if ratio_sum <= 0:
            clean = [1.0] * count
            ratio_sum = float(count)
        object.__setattr__(
            self, "ratios", tuple(value / ratio_sum for value in clean)
        )
        _require_int(self.divider_size, "divider_size", minimum=0)
        if len(self.mins) == 0:
            mins = [0] * count
        elif len(self.mins) == count:
            mins = []
            for index, value in enumerate(self.mins):
                _require_int(value, f"mins[{index}]", minimum=0)
                mins.append(value)
        else:
            raise LayoutError("mins must match ratios length")
        object.__setattr__(self, "mins", tuple(mins))
        if len(self.collapsed) == 0:
            collapsed = [False] * count
        elif len(self.collapsed) == count:
            collapsed = []
            for index, flag in enumerate(self.collapsed):
                if not isinstance(flag, bool):
                    raise TypeError(f"collapsed[{index}] must be a bool")
                collapsed.append(flag)
        else:
            raise LayoutError("collapsed must match ratios length")
        object.__setattr__(self, "collapsed", tuple(collapsed))
        if len(self.collapsed_extents) == 0:
            extents = [0] * count
        elif len(self.collapsed_extents) == count:
            extents = []
            for index, value in enumerate(self.collapsed_extents):
                _require_int(value, f"collapsed_extents[{index}]", minimum=0)
                extents.append(value)
        else:
            raise LayoutError("collapsed_extents must match ratios length")
        object.__setattr__(self, "collapsed_extents", tuple(extents))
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

    def with_ratios(self, ratios: Sequence[float]) -> "MultiSplitConfig":
        """Return an expanded copy with new relative ratios."""
        raw = tuple(ratios)
        if len(raw) != len(self.ratios):
            return replace(
                self,
                ratios=raw,
                mins=(),
                collapsed=(),
                collapsed_extents=(),
            )
        return replace(
            self,
            ratios=raw,
            collapsed=(),
            collapsed_extents=(),
        )

    def expand_all(self) -> "MultiSplitConfig":
        if not any(self.collapsed):
            return self
        return replace(self, collapsed=(), collapsed_extents=())

    def collapse(self, index: int, extent: int = 0) -> "MultiSplitConfig":
        _require_int(index, "index", minimum=0)
        _require_int(extent, "extent", minimum=0)
        if index >= len(self.ratios):
            raise LayoutError(f"pane index {index} out of range")
        flags = list(self.collapsed)
        extents = list(self.collapsed_extents)
        flags[index] = True
        extents[index] = extent
        return replace(
            self,
            collapsed=tuple(flags),
            collapsed_extents=tuple(extents),
        )

    def expand(self, index: int) -> "MultiSplitConfig":
        _require_int(index, "index", minimum=0)
        if index >= len(self.ratios):
            raise LayoutError(f"pane index {index} out of range")
        flags = list(self.collapsed)
        extents = list(self.collapsed_extents)
        flags[index] = False
        extents[index] = 0
        return replace(
            self,
            collapsed=tuple(flags),
            collapsed_extents=tuple(extents),
        )

    def toggle_collapse(
        self, index: int, extent: int = 0
    ) -> "MultiSplitConfig":
        _require_int(index, "index", minimum=0)
        if index >= len(self.ratios):
            raise LayoutError(f"pane index {index} out of range")
        if self.collapsed[index]:
            return self.expand(index)
        return self.collapse(index, extent)

    def geometry(self, container: Rect) -> MultiSplitGeometry:
        """Resolve pane and divider rectangles for every pane index."""
        if not isinstance(container, Rect):
            raise TypeError("container must be a Rect")
        count = len(self.ratios)
        if count == 0:
            return MultiSplitGeometry(
                container=container,
                orientation=self.orientation,
                panes=(),
                dividers=(),
                ratios=(),
                divider_size=0,
                requested_ratios=(),
                collapsed=(),
            )
        total = (
            container.width
            if self.orientation is Axis.HORIZONTAL
            else container.height
        )
        divider_extent = (
            0
            if count <= 1
            else min(self.divider_size, total // (count - 1))
        )
        available = max(0, total - divider_extent * (count - 1))
        effective_mins = _effective_mins(available, self.mins)
        sizes = [0] * count
        collapsed_indices = [
            index for index, flag in enumerate(self.collapsed) if flag
        ]
        expanded_indices = [
            index for index, flag in enumerate(self.collapsed) if not flag
        ]
        if collapsed_indices:
            if expanded_indices:
                reserved = sum(
                    effective_mins[index] for index in expanded_indices
                )
                budget = max(0, available - reserved)
            else:
                budget = available
            requested = [
                self.collapsed_extents[index] for index in collapsed_indices
            ]
            requested_sum = sum(requested)
            if requested_sum <= budget:
                for index, extent in zip(collapsed_indices, requested):
                    sizes[index] = extent
            elif requested_sum > 0:
                shares = distribute(
                    budget, [float(extent) for extent in requested]
                )
                for index, share in zip(collapsed_indices, shares):
                    sizes[index] = share
            remaining = available - sum(sizes)
            if expanded_indices:
                weights = [self.ratios[index] for index in expanded_indices]
                limits = [effective_mins[index] for index in expanded_indices]
                allocation = _allocate_with_mins(remaining, weights, limits)
                for index, value in zip(expanded_indices, allocation):
                    sizes[index] = value
            else:
                if remaining > 0:
                    shares = distribute(remaining, list(self.ratios))
                    for index, share in enumerate(shares):
                        sizes[index] += share
        else:
            sizes = _allocate_with_mins(
                available, list(self.ratios), effective_mins
            )

        panes: list[Rect] = []
        dividers: list[Rect] = []
        cursor = container.x if self.orientation is Axis.HORIZONTAL else container.y
        for index, size in enumerate(sizes):
            if self.orientation is Axis.HORIZONTAL:
                panes.append(Rect(cursor, container.y, size, container.height))
                cursor += size
                if index < count - 1:
                    dividers.append(
                        Rect(
                            cursor,
                            container.y,
                            divider_extent,
                            container.height,
                        )
                    )
                    cursor += divider_extent
            else:
                panes.append(Rect(container.x, cursor, container.width, size))
                cursor += size
                if index < count - 1:
                    dividers.append(
                        Rect(
                            container.x,
                            cursor,
                            container.width,
                            divider_extent,
                        )
                    )
                    cursor += divider_extent
        effective_ratios = tuple(
            size / available if available > 0 else 0.0 for size in sizes
        )
        return MultiSplitGeometry(
            container=container,
            orientation=self.orientation,
            panes=tuple(panes),
            dividers=tuple(dividers),
            ratios=effective_ratios,
            divider_size=divider_extent,
            requested_ratios=self.ratios,
            collapsed=self.collapsed,
        )

    def drag_boundary(
        self, container: Rect, boundary: int, delta: int
    ) -> "MultiSplitConfig":
        """Move divider ``boundary`` (between pane i and i+1) by ``delta``.

        Positive delta grows pane ``boundary`` and shrinks the next pane.
        Minimums and snap points are enforced; dragging expands collapsed
        panes so the resulting ratios reflect the visible geometry.
        """
        if not isinstance(container, Rect):
            raise TypeError("container must be a Rect")
        _require_int(boundary, "boundary", minimum=0)
        _require_int(delta, "delta")
        count = len(self.ratios)
        if count < 2:
            raise LayoutError("multi-pane drag requires at least two panes")
        if boundary >= count - 1:
            raise LayoutError(f"boundary {boundary} out of range")
        if delta == 0:
            return self
        base = self
        if self.collapsed[boundary] or self.collapsed[boundary + 1]:
            base = self.expand_all()
        geometry = base.geometry(container)
        available = geometry.available_extent
        if available <= 0:
            return self
        sizes = list(geometry.pane_extents())
        pair_total = sizes[boundary] + sizes[boundary + 1]
        if pair_total <= 0:
            return self
        effective_mins = _effective_mins(available, base.mins)
        left_min = effective_mins[boundary]
        right_min = effective_mins[boundary + 1]
        target_left = clamp(
            sizes[boundary] + delta,
            left_min,
            pair_total - right_min,
        )
        prefix = sum(sizes[:boundary])
        boundary_extent = prefix + target_left
        if base.snap_points and base.snap_threshold > 0:
            snap_distance = max(
                1, round_half_up(base.snap_threshold * available)
            )
            best: int | None = None
            best_distance: int | None = None
            for point in base.snap_points:
                candidate = round_half_up(point * available)
                distance = abs(candidate - boundary_extent)
                if distance <= snap_distance and (
                    best_distance is None or distance < best_distance
                ):
                    best = candidate
                    best_distance = distance
            if best is not None:
                target_left = clamp(
                    best - prefix, left_min, pair_total - right_min
                )
        sizes[boundary] = target_left
        sizes[boundary + 1] = pair_total - target_left
        ratios = tuple(size / available for size in sizes)
        return replace(
            self,
            ratios=ratios,
            collapsed=(),
            collapsed_extents=(),
        )


def split_rects(
    container: Rect,
    ratios: Sequence[float],
    *,
    orientation: Axis = Axis.HORIZONTAL,
    divider_size: int = 1,
    mins: Sequence[int] | None = None,
    snap_points: Sequence[float] = (),
    snap_threshold: float = 0.02,
    collapsed: Sequence[bool] | None = None,
    collapsed_extents: Sequence[int] | None = None,
) -> tuple[tuple[Rect, ...], tuple[Rect, ...]]:
    """Split a rectangle into N panes with N-1 dividers.

    Ratios are normalized, minimums are respected and scaled proportionally
    when necessary, ranges never escape the container, and collapsed panes
    honor ``collapsed_extents``.  Returns ``(pane_rects, divider_rects)``.
    """
    config = MultiSplitConfig(
        orientation=orientation,
        ratios=tuple(ratios),
        divider_size=divider_size,
        mins=tuple(mins) if mins is not None else (),
        snap_points=tuple(snap_points),
        snap_threshold=snap_threshold,
        collapsed=tuple(collapsed) if collapsed is not None else (),
        collapsed_extents=(
            tuple(collapsed_extents) if collapsed_extents is not None else ()
        ),
    )
    geometry = config.geometry(container)
    return geometry.panes, geometry.dividers


def multi_split(
    container: Rect,
    config: MultiSplitConfig,
) -> MultiSplitGeometry:
    """Convenience wrapper returning full geometry for ``config``."""
    if not isinstance(config, MultiSplitConfig):
        raise TypeError("config must be a MultiSplitConfig")
    return config.geometry(container)
