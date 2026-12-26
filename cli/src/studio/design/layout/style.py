"""Box model and container style dataclasses.

``LayoutStyle`` configures flex containers; ``GridStyle`` configures grid
containers.  Both describe a border-box: borders are removed first, then
padding.  Insets and gaps are compressed deterministically when they exceed
the container, so content rectangles never become negative or escape their
source rectangle.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Sequence

from .geometry import (
    Alignment,
    Axis,
    Insets,
    Justify,
    Rect,
    _require_int,
    as_insets,
)


@dataclass(frozen=True)
class LayoutStyle:
    """Flex container style (direction, gap, box model, alignment)."""

    direction: Axis = Axis.VERTICAL
    gap: int = 0
    padding: Insets | int | Sequence[int] = field(default_factory=Insets)
    border: Insets | int | Sequence[int] = field(default_factory=Insets)
    align: Alignment = Alignment.STRETCH
    justify: Justify = Justify.START

    def __post_init__(self) -> None:
        if not isinstance(self.direction, Axis):
            object.__setattr__(self, "direction", Axis(self.direction))
        if not isinstance(self.align, Alignment):
            object.__setattr__(self, "align", Alignment(self.align))
        if not isinstance(self.justify, Justify):
            object.__setattr__(self, "justify", Justify(self.justify))
        _require_int(self.gap, "gap", minimum=0)
        object.__setattr__(self, "padding", as_insets(self.padding))
        object.__setattr__(self, "border", as_insets(self.border))

    @property
    def horizontal(self) -> bool:
        return self.direction is Axis.HORIZONTAL

    @property
    def insets(self) -> Insets:
        """Total border + padding insets removed from the border-box."""
        return self.border + self.padding  # type: ignore[operator]

    def padding_rect(self, container: Rect) -> Rect:
        """Area inside the border, before padding is removed."""
        if not isinstance(container, Rect):
            raise TypeError("container must be a Rect")
        return container.inset(self.border)  # type: ignore[arg-type]

    def content_rect(self, container: Rect) -> Rect:
        """Area available to children after border and padding."""
        return self.padding_rect(container).inset(self.padding)  # type: ignore[arg-type]


@dataclass(frozen=True)
class GridStyle:
    """Grid container style: independent row/column gaps and box model."""

    column_gap: int = 0
    row_gap: int = 0
    padding: Insets | int | Sequence[int] = field(default_factory=Insets)
    border: Insets | int | Sequence[int] = field(default_factory=Insets)
    justify_items: Alignment = Alignment.STRETCH
    align_items: Alignment = Alignment.STRETCH

    def __post_init__(self) -> None:
        if not isinstance(self.justify_items, Alignment):
            object.__setattr__(
                self, "justify_items", Alignment(self.justify_items)
            )
        if not isinstance(self.align_items, Alignment):
            object.__setattr__(self, "align_items", Alignment(self.align_items))
        _require_int(self.column_gap, "column_gap", minimum=0)
        _require_int(self.row_gap, "row_gap", minimum=0)
        object.__setattr__(self, "padding", as_insets(self.padding))
        object.__setattr__(self, "border", as_insets(self.border))

    @classmethod
    def uniform(
        cls,
        gap: int = 0,
        *,
        padding: Insets | int | Sequence[int] = Insets(),
        border: Insets | int | Sequence[int] = Insets(),
        justify_items: Alignment = Alignment.STRETCH,
        align_items: Alignment = Alignment.STRETCH,
    ) -> "GridStyle":
        """Convenience constructor with equal row and column gaps."""
        return cls(
            column_gap=gap,
            row_gap=gap,
            padding=padding,
            border=border,
            justify_items=justify_items,
            align_items=align_items,
        )

    @property
    def insets(self) -> Insets:
        return self.border + self.padding  # type: ignore[operator]

    def padding_rect(self, container: Rect) -> Rect:
        """Area inside the border, before padding is removed."""
        if not isinstance(container, Rect):
            raise TypeError("container must be a Rect")
        return container.inset(self.border)  # type: ignore[arg-type]

    def content_rect(self, container: Rect) -> Rect:
        """Area available to grid tracks after border and padding."""
        return self.padding_rect(container).inset(self.padding)  # type: ignore[arg-type]
