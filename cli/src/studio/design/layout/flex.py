"""Horizontal/vertical flex layout solver.

The solver is single-line: items are resolved in order along
``style.direction``, gaps/padding/borders are removed, free space is
apportioned by constraints, then cross-axis sizes and alignment are applied.
Every returned box is clipped to the content rectangle so tiny terminals and
oversized constraints stay paint-safe.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from .box import LayoutBox
from .constraints import (
    Constraint,
    ConstraintMode,
    justify_spacing,
    solve_constraints,
)
from .geometry import (
    Alignment,
    Axis,
    LayoutError,
    Rect,
    _require_int,
    _require_number,
    round_half_up,
)
from .style import LayoutStyle


@dataclass(frozen=True)
class FlexItem:
    """One flex child: main-axis constraint, optional cross sizing, aspect."""

    constraint: Constraint = Constraint.fit()
    cross: Constraint | None = None
    fit_size: int = 0
    fit_cross: int = 0
    aspect_ratio: float | None = None
    align: Alignment | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.constraint, Constraint):
            raise TypeError("constraint must be a Constraint")
        if self.cross is not None and not isinstance(self.cross, Constraint):
            raise TypeError("cross must be a Constraint or None")
        _require_int(self.fit_size, "fit_size", minimum=0)
        _require_int(self.fit_cross, "fit_cross", minimum=0)
        if self.align is not None and not isinstance(self.align, Alignment):
            try:
                object.__setattr__(self, "align", Alignment(self.align))
            except ValueError as exc:
                raise ValueError(f"unknown alignment: {self.align!r}") from exc
        if self.aspect_ratio is not None:
            ratio = _require_number(self.aspect_ratio, "aspect_ratio")
            if ratio <= 0:
                raise ValueError("aspect_ratio must be > 0")


@dataclass(frozen=True)
class FlexResult:
    """Output of :func:`solve_flex`.

    ``main_sizes`` are resolved pre-clip sizes, ``gap`` is the effective gap
    after tiny-container compression, ``free_space`` is unallocated main-axis
    space after sizing, and ``overflow`` is main-axis excess.
    """

    container: Rect
    content_rect: Rect
    axis: Axis
    boxes: tuple[LayoutBox, ...]
    main_sizes: tuple[int, ...] = ()
    gap: int = 0
    free_space: int = 0
    overflow: int = 0


def _normalize_items(
    items: Sequence[FlexItem | Constraint],
    fit_sizes: Sequence[int] | None,
    cross_fit_sizes: Sequence[int] | None,
) -> list[tuple[FlexItem, int, int]]:
    if fit_sizes is not None and len(fit_sizes) != len(items):
        raise LayoutError("fit_sizes must match items length")
    if cross_fit_sizes is not None and len(cross_fit_sizes) != len(items):
        raise LayoutError("cross_fit_sizes must match items length")
    normalized: list[tuple[FlexItem, int, int]] = []
    for index, raw in enumerate(items):
        if isinstance(raw, Constraint):
            item = FlexItem(constraint=raw)
        elif isinstance(raw, FlexItem):
            item = raw
        else:
            raise TypeError(f"items[{index}] must be FlexItem or Constraint")
        main_fit = (
            _require_int(fit_sizes[index], f"fit_sizes[{index}]", minimum=0)
            if fit_sizes is not None
            else item.fit_size
        )
        cross_fit = (
            _require_int(
                cross_fit_sizes[index], f"cross_fit_sizes[{index}]", minimum=0
            )
            if cross_fit_sizes is not None
            else item.fit_cross
        )
        normalized.append((item, main_fit, cross_fit))
    return normalized


def _cross_size(
    item: FlexItem,
    cross_fit: int,
    main_size: int,
    axis: Axis,
    cross_available: int,
    align: Alignment,
) -> tuple[int, Alignment]:
    """Return resolved cross size and the alignment used for placement."""
    if item.aspect_ratio is not None:
        ratio = _require_number(item.aspect_ratio, "aspect_ratio")
        derived = (
            round_half_up(main_size / ratio)
            if axis is Axis.HORIZONTAL
            else round_half_up(main_size * ratio)
        )
        size = item.cross.clamp(derived) if item.cross is not None else derived
        size = min(max(0, size), cross_available)
        # An aspect-locked item cannot stretch without breaking its ratio.
        return size, (Alignment.START if align is Alignment.STRETCH else align)
    if item.cross is not None:
        constraint = item.cross
        if constraint.mode is ConstraintMode.FIXED:
            assert constraint.value is not None
            size = constraint.clamp(constraint.value)
        elif constraint.mode is ConstraintMode.FLEX:
            # Single-item cross axis has no siblings to share with: fill.
            size = constraint.clamp(cross_available)
        else:
            size = constraint.clamp(cross_fit)
        size = min(max(0, size), cross_available)
        return size, (Alignment.START if align is Alignment.STRETCH else align)
    if align is Alignment.STRETCH:
        return cross_available, Alignment.STRETCH
    return min(max(0, cross_fit), cross_available), align


def solve_flex(
    container: Rect,
    items: Sequence[FlexItem | Constraint],
    style: LayoutStyle | None = None,
    *,
    fit_sizes: Sequence[int] | None = None,
    cross_fit_sizes: Sequence[int] | None = None,
) -> FlexResult:
    """Lay out ``items`` inside ``container`` using flex semantics.

    Args:
        container: Outer border-box rectangle in terminal cells.
        items: ``FlexItem`` objects or bare main-axis ``Constraint`` values.
        style: Container style; defaults to a vertical stretch/start style.
        fit_sizes: Optional main-axis intrinsic sizes overriding item fields.
        cross_fit_sizes: Optional cross-axis intrinsic sizes overriding fields.

    Returns:
        A :class:`FlexResult` with boxes in input order clipped to the content
        rectangle.  Zero-sized containers or oversized insets/gaps degrade to
        zero-size boxes instead of negative geometry.
    """
    if not isinstance(container, Rect):
        raise TypeError("container must be a Rect")
    layout_style = style if style is not None else LayoutStyle()
    if not isinstance(layout_style, LayoutStyle):
        raise TypeError("style must be a LayoutStyle")
    normalized = _normalize_items(items, fit_sizes, cross_fit_sizes)
    axis = layout_style.direction
    content = layout_style.content_rect(container)
    count = len(normalized)
    if count == 0:
        main_available = content.width if axis is Axis.HORIZONTAL else content.height
        return FlexResult(
            container=container,
            content_rect=content,
            axis=axis,
            boxes=(),
            main_sizes=(),
            gap=0,
            free_space=main_available,
            overflow=0,
        )

    main_available = content.width if axis is Axis.HORIZONTAL else content.height
    cross_available = content.height if axis is Axis.HORIZONTAL else content.width
    raw_gap = layout_style.gap
    effective_gap = (
        min(raw_gap, main_available // (count - 1)) if count > 1 else 0
    )
    gap_total = effective_gap * (count - 1)
    item_space = max(0, main_available - gap_total)

    solution = solve_constraints(
        item_space,
        [entry[0].constraint for entry in normalized],
        [entry[1] for entry in normalized],
    )
    main_sizes = list(solution.sizes)
    free_space = max(0, item_space - sum(main_sizes))
    leading, extra_gaps = justify_spacing(
        free_space, count, layout_style.justify
    )

    cursor = (content.x if axis is Axis.HORIZONTAL else content.y) + leading
    boxes: list[LayoutBox] = []
    for index, (item, _main_fit, cross_fit) in enumerate(normalized):
        main_size = main_sizes[index]
        align = item.align if item.align is not None else layout_style.align
        cross_size, place_align = _cross_size(
            item=item,
            cross_fit=cross_fit,
            main_size=main_size,
            axis=axis,
            cross_available=cross_available,
            align=align,
        )
        slack = max(0, cross_available - cross_size)
        if place_align is Alignment.CENTER:
            cross_offset = slack // 2
        elif place_align is Alignment.END:
            cross_offset = slack
        else:
            cross_offset = 0
        cross_start = (
            (content.y if axis is Axis.HORIZONTAL else content.x) + cross_offset
        )
        if axis is Axis.HORIZONTAL:
            desired = Rect(cursor, cross_start, main_size, cross_size)
        else:
            desired = Rect(cross_start, cursor, cross_size, main_size)
        boxes.append(
            LayoutBox(
                index=index,
                rect=desired.intersect(content),
                constraint=item.constraint,
            )
        )
        cursor += main_size + effective_gap
        if index < count - 1:
            cursor += extra_gaps[index]

    return FlexResult(
        container=container,
        content_rect=content,
        axis=axis,
        boxes=tuple(boxes),
        main_sizes=tuple(main_sizes),
        gap=effective_gap,
        free_space=free_space,
        overflow=solution.overflow,
    )
