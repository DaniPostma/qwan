"""Shared output box model for flex and grid solvers."""
from __future__ import annotations

from dataclasses import dataclass

from .constraints import Constraint
from .geometry import Rect, _require_int


@dataclass(frozen=True)
class LayoutBox:
    """A child box assigned by a layout solver.

    ``rect`` is clipped to the container content rectangle, so boxes remain
    paint-safe on tiny terminals.  ``index`` is the child's input index and
    ``constraint`` is the main/primary constraint used for it (when known).
    """

    index: int
    rect: Rect
    constraint: Constraint | None = None

    def __post_init__(self) -> None:
        _require_int(self.index, "index", minimum=0)
        if not isinstance(self.rect, Rect):
            raise TypeError("rect must be a Rect")
        if self.constraint is not None and not isinstance(self.constraint, Constraint):
            raise TypeError("constraint must be a Constraint or None")
