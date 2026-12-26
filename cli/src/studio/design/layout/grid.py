"""Grid layout solver with fixed/flex/fit tracks, spans, and auto-placement.

Tracks use the same :class:`Constraint` model as flex layout.  Items may be
placed explicitly or auto-placed in deterministic row-major order.  Spans and
out-of-range starts clamp into the template for a stable responsive fallback;
overlapping explicit placements raise :class:`LayoutError`.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Sequence

from .box import LayoutBox
from .constraints import Constraint, ConstraintMode, solve_constraints
from .geometry import (
    Alignment,
    LayoutError,
    Rect,
    _require_int,
    _require_number,
    aligned_rect,
    round_half_up,
)
from .style import GridStyle


@dataclass(frozen=True)
class GridTrack:
    """A grid column or row: constraint plus optional intrinsic fit size."""

    constraint: Constraint = field(default_factory=Constraint.fit)
    fit_size: int = 0

    def __post_init__(self) -> None:
        if not isinstance(self.constraint, Constraint):
            raise TypeError("constraint must be a Constraint")
        _require_int(self.fit_size, "fit_size", minimum=0)

    @classmethod
    def fixed(
        cls,
        size: int,
        *,
        min_size: int = 0,
        max_size: int | None = None,
    ) -> "GridTrack":
        return cls(
            constraint=Constraint.fixed(
                size, min_size=min_size, max_size=max_size
            )
        )

    @classmethod
    def flex(
        cls,
        weight: float = 1.0,
        *,
        min_size: int = 0,
        max_size: int | None = None,
    ) -> "GridTrack":
        return cls(
            constraint=Constraint.flex(
                weight, min_size=min_size, max_size=max_size
            )
        )

    @classmethod
    def fr(
        cls,
        weight: float = 1.0,
        *,
        min_size: int = 0,
        max_size: int | None = None,
    ) -> "GridTrack":
        """Alias of :meth:`flex` using CSS ``fr`` vocabulary."""
        return cls.flex(weight, min_size=min_size, max_size=max_size)

    @classmethod
    def fit(
        cls,
        size: int = 0,
        *,
        min_size: int = 0,
        max_size: int | None = None,
    ) -> "GridTrack":
        return cls(
            constraint=Constraint.fit(min_size=min_size, max_size=max_size),
            fit_size=size,
        )


TrackLike = GridTrack | Constraint | int


def _normalize_track(raw: TrackLike, label: str) -> GridTrack:
    if isinstance(raw, GridTrack):
        return raw
    if isinstance(raw, bool):
        raise TypeError(f"{label} cannot be a bool")
    if isinstance(raw, int):
        return GridTrack.fixed(raw)
    if isinstance(raw, Constraint):
        return GridTrack(constraint=raw)
    raise TypeError(f"{label} must be GridTrack, Constraint, or int")


@dataclass(frozen=True)
class GridItem:
    """A grid child placement and optional in-cell sizing/alignment.

    ``width_constraint`` / ``height_constraint`` size the child within its
    cell; ``None`` stretches when the effective alignment is ``STRETCH`` and
    otherwise fits content.  A ``FLEX`` constraint on an item fills its cell
    (clamped to bounds).  With ``aspect_ratio`` (width / height), width is
    resolved first and height is derived from it.
    """

    row: int | None = None
    column: int | None = None
    row_span: int = 1
    column_span: int = 1
    width_constraint: Constraint | None = None
    height_constraint: Constraint | None = None
    fit_width: int = 0
    fit_height: int = 0
    justify: Alignment | None = None
    align: Alignment | None = None
    aspect_ratio: float | None = None

    def __post_init__(self) -> None:
        if self.row is not None:
            _require_int(self.row, "row", minimum=0)
        if self.column is not None:
            _require_int(self.column, "column", minimum=0)
        _require_int(self.row_span, "row_span", minimum=1)
        _require_int(self.column_span, "column_span", minimum=1)
        for name in ("width_constraint", "height_constraint"):
            value = getattr(self, name)
            if value is not None and not isinstance(value, Constraint):
                raise TypeError(f"{name} must be a Constraint or None")
        _require_int(self.fit_width, "fit_width", minimum=0)
        _require_int(self.fit_height, "fit_height", minimum=0)
        if self.justify is not None and not isinstance(self.justify, Alignment):
            object.__setattr__(self, "justify", Alignment(self.justify))
        if self.align is not None and not isinstance(self.align, Alignment):
            object.__setattr__(self, "align", Alignment(self.align))
        if self.aspect_ratio is not None:
            ratio = _require_number(self.aspect_ratio, "aspect_ratio")
            if ratio <= 0:
                raise ValueError("aspect_ratio must be > 0")


@dataclass(frozen=True)
class GridPlacement:
    """Resolved grid coordinates and visible cell for one input item."""

    index: int
    row: int
    column: int
    row_span: int
    column_span: int
    cell: Rect


@dataclass(frozen=True)
class GridResult:
    """Output of :func:`solve_grid`."""

    container: Rect
    content_rect: Rect
    column_sizes: tuple[int, ...]
    row_sizes: tuple[int, ...]
    placements: tuple[GridPlacement, ...]
    boxes: tuple[LayoutBox, ...]
    column_gap: int = 0
    row_gap: int = 0
    column_overflow: int = 0
    row_overflow: int = 0

    @property
    def overflow(self) -> int:
        """Maximum overflow across the two axes (zero when tracks fit)."""
        return max(self.column_overflow, self.row_overflow)


def _span_free(
    occupied: set[tuple[int, int]],
    row: int,
    column: int,
    row_span: int,
    column_span: int,
) -> bool:
    for dr in range(row_span):
        for dc in range(column_span):
            if (row + dr, column + dc) in occupied:
                return False
    return True


def _reserve(
    occupied: set[tuple[int, int]],
    row: int,
    column: int,
    row_span: int,
    column_span: int,
) -> None:
    for dr in range(row_span):
        for dc in range(column_span):
            occupied.add((row + dr, column + dc))


def _first_fit(
    occupied: set[tuple[int, int]],
    rows: int,
    columns: int,
    row_span: int,
    column_span: int,
) -> tuple[int, int] | None:
    for row in range(rows - row_span + 1):
        for column in range(columns - column_span + 1):
            if _span_free(occupied, row, column, row_span, column_span):
                return row, column
    return None


def _place_items(
    items: Sequence[GridItem], rows: int, columns: int
) -> list[tuple[int, int, int, int]]:
    count = len(items)
    placements: list[tuple[int, int, int, int] | None] = [None] * count
    occupied: set[tuple[int, int]] = set()

    # Reserve explicit placements first so auto items flow around them.
    for index, item in enumerate(items):
        if item.row is None or item.column is None:
            continue
        row = min(item.row, rows - 1)
        column = min(item.column, columns - 1)
        row_span = min(item.row_span, rows - row)
        column_span = min(item.column_span, columns - column)
        if not _span_free(occupied, row, column, row_span, column_span):
            raise LayoutError(
                f"grid item {index} explicitly overlaps another item at "
                f"cell ({row}, {column})"
            )
        _reserve(occupied, row, column, row_span, column_span)
        placements[index] = (row, column, row_span, column_span)

    for index, item in enumerate(items):
        if placements[index] is not None:
            continue
        if item.row is not None:
            row = min(item.row, rows - 1)
            row_span = min(item.row_span, rows - row)
            column_span = min(item.column_span, columns)
            found = None
            for column in range(columns - column_span + 1):
                if _span_free(occupied, row, column, row_span, column_span):
                    found = (row, column, row_span, column_span)
                    break
        elif item.column is not None:
            column = min(item.column, columns - 1)
            column_span = min(item.column_span, columns - column)
            row_span = min(item.row_span, rows)
            found = None
            for row in range(rows - row_span + 1):
                if _span_free(occupied, row, column, row_span, column_span):
                    found = (row, column, row_span, column_span)
                    break
        else:
            row_span = min(item.row_span, rows)
            column_span = min(item.column_span, columns)
            candidate = _first_fit(
                occupied, rows, columns, row_span, column_span
            )
            found = (
                None
                if candidate is None
                else (candidate[0], candidate[1], row_span, column_span)
            )
        if found is None:
            raise LayoutError(
                f"grid item {index} does not fit in the {rows}x{columns} template"
            )
        _reserve(occupied, *found)
        placements[index] = found

    return [placement for placement in placements if placement is not None]


def _resolve_item_extent(
    constraint: Constraint | None,
    fit_size: int,
    cell_extent: int,
    alignment: Alignment,
) -> int:
    if constraint is None:
        value = cell_extent if alignment is Alignment.STRETCH else fit_size
    elif constraint.mode is ConstraintMode.FIXED:
        assert constraint.value is not None
        value = constraint.clamp(constraint.value)
    elif constraint.mode is ConstraintMode.FLEX:
        value = constraint.clamp(cell_extent)
    else:
        value = constraint.clamp(fit_size)
    return min(max(0, value), cell_extent)


def solve_grid(
    container: Rect,
    columns: Sequence[TrackLike],
    rows: Sequence[TrackLike],
    items: Sequence[GridItem],
    style: GridStyle | None = None,
) -> GridResult:
    """Lay out ``items`` on a grid inside ``container``.

    Args:
        container: Outer border-box rectangle in terminal cells.
        columns: Column tracks as ``GridTrack``, ``Constraint``, or fixed int.
        rows: Row tracks in the same forms.
        items: Grid items.  Missing coordinates are auto-placed row-major.
        style: Grid container style; defaults to zero gaps and no insets.

    Returns:
        A :class:`GridResult`.  Cells and boxes are clipped to the content
        rectangle; oversized spans/starts clamp to the template dimensions.
    """
    if not isinstance(container, Rect):
        raise TypeError("container must be a Rect")
    grid_style = style if style is not None else GridStyle()
    if not isinstance(grid_style, GridStyle):
        raise TypeError("style must be a GridStyle")
    column_tracks = [
        _normalize_track(track, f"columns[{i}]")
        for i, track in enumerate(columns)
    ]
    row_tracks = [
        _normalize_track(track, f"rows[{i}]") for i, track in enumerate(rows)
    ]
    for index, item in enumerate(items):
        if not isinstance(item, GridItem):
            raise TypeError(f"items[{index}] must be a GridItem")

    column_count = len(column_tracks)
    row_count = len(row_tracks)
    content = grid_style.content_rect(container)
    if items and (column_count == 0 or row_count == 0):
        raise LayoutError("grid needs at least one row and one column for items")

    column_gap = (
        min(grid_style.column_gap, content.width // (column_count - 1))
        if column_count > 1
        else 0
    )
    row_gap = (
        min(grid_style.row_gap, content.height // (row_count - 1))
        if row_count > 1
        else 0
    )
    available_columns = max(
        0, content.width - column_gap * max(0, column_count - 1)
    )
    available_rows = max(
        0, content.height - row_gap * max(0, row_count - 1)
    )
    column_solution = solve_constraints(
        available_columns,
        [track.constraint for track in column_tracks],
        [track.fit_size for track in column_tracks],
    )
    row_solution = solve_constraints(
        available_rows,
        [track.constraint for track in row_tracks],
        [track.fit_size for track in row_tracks],
    )
    column_sizes = column_solution.sizes
    row_sizes = row_solution.sizes
    column_positions: list[int] = []
    cursor = content.x
    for size in column_sizes:
        column_positions.append(cursor)
        cursor += size + column_gap
    row_positions: list[int] = []
    cursor = content.y
    for size in row_sizes:
        row_positions.append(cursor)
        cursor += size + row_gap

    resolved = _place_items(items, row_count, column_count) if items else []
    placements: list[GridPlacement] = []
    boxes: list[LayoutBox] = []
    for index, item in enumerate(items):
        row, column, row_span, column_span = resolved[index]
        cell_x = column_positions[column]
        cell_y = row_positions[row]
        cell_width = (
            sum(column_sizes[column : column + column_span])
            + column_gap * (column_span - 1)
        )
        cell_height = (
            sum(row_sizes[row : row + row_span]) + row_gap * (row_span - 1)
        )
        cell = Rect(cell_x, cell_y, cell_width, cell_height).intersect(content)
        placements.append(
            GridPlacement(
                index=index,
                row=row,
                column=column,
                row_span=row_span,
                column_span=column_span,
                cell=cell,
            )
        )
        justify = (
            item.justify
            if item.justify is not None
            else grid_style.justify_items
        )
        align = item.align if item.align is not None else grid_style.align_items
        width = _resolve_item_extent(
            item.width_constraint, item.fit_width, cell.width, justify
        )
        if item.aspect_ratio is not None:
            ratio = _require_number(item.aspect_ratio, "aspect_ratio")
            height = round_half_up(width / ratio)
            if item.height_constraint is not None:
                height = item.height_constraint.clamp(height)
            height = min(max(0, height), cell.height)
        else:
            height = _resolve_item_extent(
                item.height_constraint, item.fit_height, cell.height, align
            )
        h_align = Alignment.START if justify is Alignment.STRETCH else justify
        v_align = Alignment.START if align is Alignment.STRETCH else align
        rect = aligned_rect(
            cell, width, height, horizontal=h_align, vertical=v_align
        ).intersect(content)
        primary = item.width_constraint or item.height_constraint
        boxes.append(LayoutBox(index=index, rect=rect, constraint=primary))

    return GridResult(
        container=container,
        content_rect=content,
        column_sizes=column_sizes,
        row_sizes=row_sizes,
        placements=tuple(placements),
        boxes=tuple(boxes),
        column_gap=column_gap,
        row_gap=row_gap,
        column_overflow=column_solution.overflow,
        row_overflow=row_solution.overflow,
    )
