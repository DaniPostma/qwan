"""Responsive breakpoints, rules, and terminal size classification.

Breakpoints match inclusive width/height bounds.  Selection is deterministic:
highest rule priority, then breakpoint priority, greatest minimum width,
greatest minimum height, then latest declaration.  A fallback handles tiny
or unusual terminals.  :class:`SizeClass` exposes compact, short and wide
flags derived from the Studio breakpoint table.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Generic, Sequence, TypeVar

from .density import Density, adaptive_density
from .geometry import LayoutError, _require_int

T = TypeVar("T")


@dataclass(frozen=True)
class Breakpoint:
    """Inclusive width/height range with a name and selection priority."""

    name: str
    min_width: int = 0
    min_height: int = 0
    max_width: int | None = None
    max_height: int | None = None
    priority: int = 0

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name:
            raise ValueError("breakpoint name must be a non-empty string")
        _require_int(self.min_width, "min_width", minimum=0)
        _require_int(self.min_height, "min_height", minimum=0)
        _require_int(self.priority, "priority")
        if self.max_width is not None:
            _require_int(self.max_width, "max_width", minimum=0)
            if self.max_width < self.min_width:
                raise ValueError("max_width must be >= min_width")
        if self.max_height is not None:
            _require_int(self.max_height, "max_height", minimum=0)
            if self.max_height < self.min_height:
                raise ValueError("max_height must be >= min_height")

    def matches(self, width: int, height: int) -> bool:
        """True when the terminal size lies inside this inclusive range."""
        _require_int(width, "width")
        _require_int(height, "height")
        w = max(0, width)
        h = max(0, height)
        if w < self.min_width or h < self.min_height:
            return False
        if self.max_width is not None and w > self.max_width:
            return False
        if self.max_height is not None and h > self.max_height:
            return False
        return True


#: Generic width-first classes contiguous from 0 upward.
DEFAULT_WIDTH_BREAKPOINTS: tuple[Breakpoint, ...] = (
    Breakpoint("xs", min_width=0, max_width=39),
    Breakpoint("sm", min_width=40, max_width=79),
    Breakpoint("md", min_width=80, max_width=119),
    Breakpoint("lg", min_width=120, max_width=159),
    Breakpoint("xl", min_width=160),
)

#: Studio shell width classes (narrow 0-59, compact 60-79, standard 80-99,
#: comfortable 100-139, wide 140+).
STUDIO_WIDTH_BREAKPOINTS: tuple[Breakpoint, ...] = (
    Breakpoint("narrow", min_width=0, max_width=59),
    Breakpoint("compact", min_width=60, max_width=79),
    Breakpoint("standard", min_width=80, max_width=99),
    Breakpoint("comfortable", min_width=100, max_width=139),
    Breakpoint("wide", min_width=140),
)

#: Height classes: short <16 rows, normal 16-29, tall 30+.
DEFAULT_HEIGHT_BREAKPOINTS: tuple[Breakpoint, ...] = (
    Breakpoint("short", min_height=0, max_height=15),
    Breakpoint("normal", min_height=16, max_height=29),
    Breakpoint("tall", min_height=30),
)


def select_breakpoint(
    width: int,
    height: int,
    breakpoints: Sequence[Breakpoint] = DEFAULT_WIDTH_BREAKPOINTS,
) -> Breakpoint | None:
    """Pick the highest-key matching breakpoint, or ``None`` if none match."""
    best: Breakpoint | None = None
    best_key: tuple[int, int, int, int] | None = None
    for index, breakpoint in enumerate(breakpoints):
        if not isinstance(breakpoint, Breakpoint):
            raise TypeError(f"breakpoints[{index}] must be a Breakpoint")
        if not breakpoint.matches(width, height):
            continue
        key = (
            breakpoint.priority,
            breakpoint.min_width,
            breakpoint.min_height,
            index,
        )
        if best_key is None or key > best_key:
            best = breakpoint
            best_key = key
    return best


@dataclass(frozen=True)
class SizeClass:
    """Classified terminal size with compact/short/wide flags."""

    width: int = 0
    height: int = 0
    width_class: str = "narrow"
    height_class: str = "short"

    @classmethod
    def for_size(cls, width: int, height: int) -> "SizeClass":
        _require_int(width, "width")
        _require_int(height, "height")
        w = max(0, width)
        h = max(0, height)
        width_bp = select_breakpoint(w, h, STUDIO_WIDTH_BREAKPOINTS)
        height_bp = select_breakpoint(w, h, DEFAULT_HEIGHT_BREAKPOINTS)
        return cls(
            width=w,
            height=h,
            width_class=width_bp.name if width_bp is not None else "narrow",
            height_class=height_bp.name if height_bp is not None else "short",
        )

    @property
    def too_small(self) -> bool:
        return self.width < 48 or self.height < 16

    @property
    def short(self) -> bool:
        return self.height_class == "short" or self.height < 16

    @property
    def tall(self) -> bool:
        return self.height_class == "tall"

    @property
    def narrow(self) -> bool:
        return self.width_class == "narrow"

    @property
    def compact(self) -> bool:
        return self.width_class == "compact"

    @property
    def standard(self) -> bool:
        return self.width_class == "standard"

    @property
    def comfortable(self) -> bool:
        return self.width_class == "comfortable"

    @property
    def wide(self) -> bool:
        return self.width_class == "wide"

    @property
    def single_pane(self) -> bool:
        return self.too_small or self.narrow or self.short

    @property
    def three_pane(self) -> bool:
        return self.wide and not self.short

    def effective_density(
        self, preferred: Density | str = Density.COMFORTABLE
    ) -> Density:
        return adaptive_density(preferred, self.width, self.height)

    def as_dict(self) -> dict[str, object]:
        return {
            "width": self.width,
            "height": self.height,
            "width_class": self.width_class,
            "height_class": self.height_class,
            "too_small": self.too_small,
            "short": self.short,
            "compact": self.compact,
            "wide": self.wide,
            "single_pane": self.single_pane,
        }


def classify_size(width: int, height: int) -> SizeClass:
    """Classify a terminal size into width/height classes and flags."""
    return SizeClass.for_size(width, height)


@dataclass(frozen=True)
class ResponsiveRule(Generic[T]):
    """A breakpoint mapped to a payload (style, template, value, callback)."""

    breakpoint: Breakpoint
    value: T
    priority: int = 0

    def __post_init__(self) -> None:
        if not isinstance(self.breakpoint, Breakpoint):
            raise TypeError("breakpoint must be a Breakpoint")
        _require_int(self.priority, "priority")


@dataclass(frozen=True)
class ResponsiveRules(Generic[T]):
    """Ordered responsive rules plus a fallback payload."""

    rules: tuple[ResponsiveRule[T], ...] = field(default_factory=tuple)
    fallback: T | None = None

    def __post_init__(self) -> None:
        normalized = tuple(self.rules)
        for index, rule in enumerate(normalized):
            if not isinstance(rule, ResponsiveRule):
                raise TypeError(f"rules[{index}] must be a ResponsiveRule")
        object.__setattr__(self, "rules", normalized)

    def with_rule(self, rule: ResponsiveRule[T]) -> "ResponsiveRules[T]":
        """Return a new rule set with ``rule`` appended."""
        if not isinstance(rule, ResponsiveRule):
            raise TypeError("rule must be a ResponsiveRule")
        return ResponsiveRules(rules=self.rules + (rule,), fallback=self.fallback)

    def with_fallback(self, fallback: T) -> "ResponsiveRules[T]":
        """Return a new rule set with a different fallback payload."""
        return ResponsiveRules(rules=self.rules, fallback=fallback)

    def resolve_with_rule(
        self, width: int, height: int
    ) -> tuple[T, ResponsiveRule[T] | None]:
        """Return ``(payload, matched_rule)``; rule is ``None`` for fallback."""
        _require_int(width, "width")
        _require_int(height, "height")
        best: ResponsiveRule[T] | None = None
        best_key: tuple[int, int, int, int, int] | None = None
        for index, rule in enumerate(self.rules):
            if not rule.breakpoint.matches(width, height):
                continue
            key = (
                rule.priority,
                rule.breakpoint.priority,
                rule.breakpoint.min_width,
                rule.breakpoint.min_height,
                index,
            )
            if best_key is None or key > best_key:
                best = rule
                best_key = key
        if best is not None:
            return best.value, best
        if self.fallback is not None:
            return self.fallback, None
        raise LayoutError(
            f"no responsive rule matches {width}x{height} and no fallback is set"
        )

    def resolve(self, width: int, height: int) -> T:
        """Return the winning payload, falling back stably when unmatched."""
        value, _rule = self.resolve_with_rule(width, height)
        return value

    def match_rule(self, width: int, height: int) -> ResponsiveRule[T] | None:
        """Return the winning rule without requiring a fallback."""
        _require_int(width, "width")
        _require_int(height, "height")
        best: ResponsiveRule[T] | None = None
        best_key: tuple[int, int, int, int, int] | None = None
        for index, rule in enumerate(self.rules):
            if not rule.breakpoint.matches(width, height):
                continue
            key = (
                rule.priority,
                rule.breakpoint.priority,
                rule.breakpoint.min_width,
                rule.breakpoint.min_height,
                index,
            )
            if best_key is None or key > best_key:
                best = rule
                best_key = key
        return best
