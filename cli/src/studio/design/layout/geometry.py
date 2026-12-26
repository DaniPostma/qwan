"""Geometry primitives and deterministic rounding for the layout engine.

All coordinates are integer terminal cells.  ``x``/``y`` may be negative for
content-space calculations, while widths and heights are always non-negative.
Rounding and apportionment are deterministic across runs and platforms:
exact halves round away from zero, and largest-remainder ties go to the lower
index.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum
from fractions import Fraction
from typing import Sequence


class LayoutError(ValueError):
    """Raised for invalid layout geometry, constraints, or placement."""


class Axis(str, Enum):
    """Primary layout axis.  ``Direction`` is an alias for readability."""

    HORIZONTAL = "horizontal"
    VERTICAL = "vertical"

    @property
    def opposite(self) -> "Axis":
        return Axis.VERTICAL if self is Axis.HORIZONTAL else Axis.HORIZONTAL

    @property
    def is_horizontal(self) -> bool:
        return self is Axis.HORIZONTAL

    @property
    def is_vertical(self) -> bool:
        return self is Axis.VERTICAL

    def main(self, width: int, height: int) -> int:
        """Return the extent along this axis."""
        _require_int(width, "width", minimum=0)
        _require_int(height, "height", minimum=0)
        return width if self is Axis.HORIZONTAL else height

    def cross(self, width: int, height: int) -> int:
        """Return the extent along the opposite axis."""
        _require_int(width, "width", minimum=0)
        _require_int(height, "height", minimum=0)
        return height if self is Axis.HORIZONTAL else width


Direction = Axis


class Alignment(str, Enum):
    """Cross-axis or in-cell alignment."""

    START = "start"
    CENTER = "center"
    END = "end"
    STRETCH = "stretch"


class Justify(str, Enum):
    """Main-axis distribution of free space."""

    START = "start"
    CENTER = "center"
    END = "end"
    SPACE_BETWEEN = "space-between"
    SPACE_AROUND = "space-around"
    SPACE_EVENLY = "space-evenly"


def _require_int(value: object, name: str, *, minimum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an int, got {type(value).__name__}")
    if minimum is not None and value < minimum:
        raise ValueError(f"{name} must be >= {minimum}, got {value}")
    return value


def _require_number(value: object, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{name} must be a real number, got {type(value).__name__}")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return number


def round_half_up(value: float) -> int:
    """Round to the nearest integer, with exact halves away from zero.

    This avoids Python's banker's rounding so a 50/50 split of an odd extent
    always assigns the extra cell to the leading pane regardless of parity.
    Non-negative values behave like ``floor(x + 0.5)``.
    """
    number = _require_number(value, "value")
    if number >= 0:
        return int(math.floor(number + 0.5))
    return -int(math.floor(-number + 0.5))


def clamp(value: int, lower: int, upper: int) -> int:
    """Clamp an integer into the inclusive ``[lower, upper]`` range."""
    _require_int(value, "value")
    _require_int(lower, "lower")
    _require_int(upper, "upper")
    if lower > upper:
        raise LayoutError(f"lower ({lower}) must be <= upper ({upper})")
    if value < lower:
        return lower
    if value > upper:
        return upper
    return value


def clamp_float(value: float, lower: float, upper: float) -> float:
    """Clamp a finite float into the inclusive ``[lower, upper]`` range."""
    number = _require_number(value, "value")
    lo = _require_number(lower, "lower")
    hi = _require_number(upper, "upper")
    if lo > hi:
        raise LayoutError(f"lower ({lo}) must be <= upper ({hi})")
    if number < lo:
        return lo
    if number > hi:
        return hi
    return number


def distribute(total: int, weights: Sequence[float]) -> tuple[int, ...]:
    """Apportion ``total`` integer cells across non-negative ``weights``.

    Uses exact rational floors plus largest remainders.  Remainder ties are
    awarded in ascending index order; the result sums exactly to ``total``.
    If every weight is zero the cells are divided equally, and an empty
    weight sequence returns an empty tuple.
    """
    _require_int(total, "total", minimum=0)
    n = len(weights)
    if n == 0:
        return ()
    clean: list[Fraction] = []
    for index, weight in enumerate(weights):
        number = _require_number(weight, f"weights[{index}]")
        if number < 0:
            raise ValueError(f"weights[{index}] must be >= 0, got {weight!r}")
        clean.append(Fraction(number))
    weight_sum = sum(clean, Fraction(0))
    if weight_sum <= 0:
        clean = [Fraction(1)] * n
        weight_sum = Fraction(n)
    exact = [Fraction(total) * weight / weight_sum for weight in clean]
    floors = [share.numerator // share.denominator for share in exact]
    remainder = total - sum(floors)
    if remainder > 0:
        order = sorted(
            range(n),
            key=lambda index: (-(exact[index] - floors[index]), index),
        )
        for index in order[:remainder]:
            floors[index] += 1
    return tuple(floors)


def apportion(total: int, weights: Sequence[float]) -> tuple[int, ...]:
    """Alias of :func:`distribute` for callers using CSS grid vocabulary."""
    return distribute(total, weights)


@dataclass(frozen=True)
class Insets:
    """Non-negative spacing on four sides (padding, border, margins)."""

    top: int = 0
    right: int = 0
    bottom: int = 0
    left: int = 0

    def __post_init__(self) -> None:
        _require_int(self.top, "top", minimum=0)
        _require_int(self.right, "right", minimum=0)
        _require_int(self.bottom, "bottom", minimum=0)
        _require_int(self.left, "left", minimum=0)

    @classmethod
    def zero(cls) -> "Insets":
        return cls()

    @classmethod
    def uniform(cls, value: int) -> "Insets":
        """Equal spacing on all four sides."""
        _require_int(value, "value", minimum=0)
        return cls(value, value, value, value)

    @classmethod
    def symmetric(cls, horizontal: int = 0, vertical: int = 0) -> "Insets":
        """``horizontal`` for left/right and ``vertical`` for top/bottom."""
        _require_int(horizontal, "horizontal", minimum=0)
        _require_int(vertical, "vertical", minimum=0)
        return cls(vertical, horizontal, vertical, horizontal)

    @classmethod
    def only(
        cls,
        *,
        top: int = 0,
        right: int = 0,
        bottom: int = 0,
        left: int = 0,
    ) -> "Insets":
        return cls(top=top, right=right, bottom=bottom, left=left)

    @property
    def horizontal(self) -> int:
        return self.left + self.right

    @property
    def vertical(self) -> int:
        return self.top + self.bottom

    @property
    def is_zero(self) -> bool:
        return self.horizontal == 0 and self.vertical == 0

    def __add__(self, other: "Insets") -> "Insets":
        if not isinstance(other, Insets):
            return NotImplemented
        return Insets(
            top=self.top + other.top,
            right=self.right + other.right,
            bottom=self.bottom + other.bottom,
            left=self.left + other.left,
        )


def as_insets(value: Insets | int | Sequence[int] | None) -> Insets:
    """Coerce ``None``/int/2-tuple/4-tuple/``Insets`` into ``Insets``.

    A 2-tuple is ``(vertical, horizontal)``; a 4-tuple is CSS order
    ``(top, right, bottom, left)``.
    """
    if value is None:
        return Insets()
    if isinstance(value, Insets):
        return value
    if isinstance(value, bool):
        raise TypeError("insets cannot be a bool")
    if isinstance(value, int):
        return Insets.uniform(value)
    if isinstance(value, (tuple, list)):
        if len(value) == 2:
            return Insets.symmetric(horizontal=value[1], vertical=value[0])
        if len(value) == 4:
            return Insets(
                top=value[0], right=value[1], bottom=value[2], left=value[3]
            )
    raise TypeError("insets must be Insets, int, a 2-tuple, or a 4-tuple")


@dataclass(frozen=True)
class Size:
    """Width/height pair in terminal cells."""

    width: int = 0
    height: int = 0

    def __post_init__(self) -> None:
        _require_int(self.width, "width", minimum=0)
        _require_int(self.height, "height", minimum=0)

    @property
    def area(self) -> int:
        return self.width * self.height

    @property
    def is_empty(self) -> bool:
        return self.width == 0 or self.height == 0

    @property
    def aspect(self) -> float:
        return self.width / self.height if self.height else 0.0

    def fits_inside(self, other: "Size") -> bool:
        return self.width <= other.width and self.height <= other.height

    def clamp_to(self, bounds: "Size") -> "Size":
        """Shrink this size to fit inside ``bounds`` (never grows)."""
        if not isinstance(bounds, Size):
            raise TypeError("bounds must be a Size")
        return Size(min(self.width, bounds.width), min(self.height, bounds.height))

    def with_min(self, minimum: "Size") -> "Size":
        if not isinstance(minimum, Size):
            raise TypeError("minimum must be a Size")
        return Size(max(self.width, minimum.width), max(self.height, minimum.height))

    def as_tuple(self) -> tuple[int, int]:
        return (self.width, self.height)


@dataclass(frozen=True)
class Rect:
    """Axis-aligned rectangle in terminal cells.

    ``x``/``y`` may be negative in content space; ``width``/``height`` are
    validated non-negative.
    """

    x: int = 0
    y: int = 0
    width: int = 0
    height: int = 0

    def __post_init__(self) -> None:
        _require_int(self.x, "x")
        _require_int(self.y, "y")
        _require_int(self.width, "width", minimum=0)
        _require_int(self.height, "height", minimum=0)

    @classmethod
    def from_size(cls, size: Size, x: int = 0, y: int = 0) -> "Rect":
        if not isinstance(size, Size):
            raise TypeError("size must be a Size")
        return cls(x=x, y=y, width=size.width, height=size.height)

    @classmethod
    def from_edges(cls, left: int, top: int, right: int, bottom: int) -> "Rect":
        """Build a rectangle from edges, clamping inverted edges to zero."""
        _require_int(left, "left")
        _require_int(top, "top")
        _require_int(right, "right")
        _require_int(bottom, "bottom")
        return cls(
            x=left,
            y=top,
            width=max(0, right - left),
            height=max(0, bottom - top),
        )

    @property
    def right(self) -> int:
        return self.x + self.width

    @property
    def bottom(self) -> int:
        return self.y + self.height

    @property
    def area(self) -> int:
        return self.width * self.height

    @property
    def is_empty(self) -> bool:
        return self.width == 0 or self.height == 0

    @property
    def size(self) -> Size:
        return Size(self.width, self.height)

    @property
    def center_x(self) -> float:
        return self.x + self.width / 2

    @property
    def center_y(self) -> float:
        return self.y + self.height / 2

    def inset(self, insets: Insets) -> "Rect":
        """Shrink by ``insets`` while staying inside the original rectangle.

        Insets larger than the rectangle are absorbed deterministically from
        the left/top first, then right/bottom; the result never has negative
        width or height and never escapes the source rectangle.
        """
        if not isinstance(insets, Insets):
            raise TypeError("insets must be an Insets instance")
        left = min(insets.left, self.width)
        remaining_w = self.width - left
        right = min(insets.right, remaining_w)
        top = min(insets.top, self.height)
        remaining_h = self.height - top
        bottom = min(insets.bottom, remaining_h)
        return Rect(
            x=self.x + left,
            y=self.y + top,
            width=remaining_w - right,
            height=remaining_h - bottom,
        )

    def outset(self, insets: Insets) -> "Rect":
        """Expand the rectangle by ``insets`` on each side."""
        if not isinstance(insets, Insets):
            raise TypeError("insets must be an Insets instance")
        return Rect(
            x=self.x - insets.left,
            y=self.y - insets.top,
            width=self.width + insets.horizontal,
            height=self.height + insets.vertical,
        )

    def intersect(self, other: "Rect") -> "Rect":
        """Return the overlap of two rectangles (zero-sized if disjoint)."""
        if not isinstance(other, Rect):
            raise TypeError("other must be a Rect")
        left = max(self.x, other.x)
        top = max(self.y, other.y)
        right = min(self.right, other.right)
        bottom = min(self.bottom, other.bottom)
        return Rect(
            x=left,
            y=top,
            width=max(0, right - left),
            height=max(0, bottom - top),
        )

    def union(self, other: "Rect") -> "Rect":
        """Return the smallest rectangle containing both inputs."""
        if not isinstance(other, Rect):
            raise TypeError("other must be a Rect")
        left = min(self.x, other.x)
        top = min(self.y, other.y)
        right = max(self.right, other.right)
        bottom = max(self.bottom, other.bottom)
        return Rect.from_edges(left, top, right, bottom)

    def contains(self, x: int, y: int) -> bool:
        """Half-open containment test: right/bottom edges are exclusive."""
        _require_int(x, "x")
        _require_int(y, "y")
        return self.x <= x < self.right and self.y <= y < self.bottom

    def contains_rect(self, other: "Rect") -> bool:
        """True when ``other`` lies completely inside this rectangle."""
        if not isinstance(other, Rect):
            raise TypeError("other must be a Rect")
        return (
            other.x >= self.x
            and other.y >= self.y
            and other.right <= self.right
            and other.bottom <= self.bottom
        )

    def overlaps(self, other: "Rect") -> bool:
        if not isinstance(other, Rect):
            raise TypeError("other must be a Rect")
        return not self.intersect(other).is_empty

    def translate(self, dx: int, dy: int) -> "Rect":
        _require_int(dx, "dx")
        _require_int(dy, "dy")
        return Rect(self.x + dx, self.y + dy, self.width, self.height)

    def with_position(self, x: int, y: int) -> "Rect":
        _require_int(x, "x")
        _require_int(y, "y")
        return Rect(x, y, self.width, self.height)

    def with_size(self, width: int, height: int) -> "Rect":
        _require_int(width, "width", minimum=0)
        _require_int(height, "height", minimum=0)
        return Rect(self.x, self.y, width, height)

    def clamp_to(self, bounds: "Rect") -> "Rect":
        """Clip this rectangle to ``bounds`` (alias of intersection)."""
        return self.intersect(bounds)

    def as_tuple(self) -> tuple[int, int, int, int]:
        return (self.x, self.y, self.width, self.height)


def aligned_rect(
    cell: Rect,
    width: int,
    height: int,
    horizontal: Alignment = Alignment.STRETCH,
    vertical: Alignment = Alignment.STRETCH,
) -> Rect:
    """Place a ``width`` x ``height`` box inside ``cell`` using alignment.

    ``STRETCH`` fills the cell on that axis; other alignments clamp the box to
    the cell and distribute remaining slack.  Odd slack goes to the trailing
    side for ``CENTER`` (floor division).
    """
    if not isinstance(cell, Rect):
        raise TypeError("cell must be a Rect")
    _require_int(width, "width", minimum=0)
    _require_int(height, "height", minimum=0)
    if not isinstance(horizontal, Alignment):
        horizontal = Alignment(horizontal)
    if not isinstance(vertical, Alignment):
        vertical = Alignment(vertical)
    if horizontal is Alignment.STRETCH:
        box_w = cell.width
        x = cell.x
    else:
        box_w = min(width, cell.width)
        slack_x = cell.width - box_w
        offset_x = (
            slack_x // 2
            if horizontal is Alignment.CENTER
            else slack_x
            if horizontal is Alignment.END
            else 0
        )
        x = cell.x + offset_x
    if vertical is Alignment.STRETCH:
        box_h = cell.height
        y = cell.y
    else:
        box_h = min(height, cell.height)
        slack_y = cell.height - box_h
        offset_y = (
            slack_y // 2
            if vertical is Alignment.CENTER
            else slack_y
            if vertical is Alignment.END
            else 0
        )
        y = cell.y + offset_y
    return Rect(x=x, y=y, width=box_w, height=box_h)
