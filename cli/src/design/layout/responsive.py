"""Responsive rules and terminal-size breakpoints.

Breakpoints match inclusive min/max width and height bounds.  Rule selection
is deterministic: highest rule priority, then highest breakpoint priority,
greatest min width, greatest min height, and finally latest declaration.
The fallback is returned whenever no rule matches, which gives tiny or
unusual terminals a stable path.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Generic, Sequence, TypeVar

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


#: Width-first terminal classes.  Ranges are contiguous from 0 upward.
DEFAULT_WIDTH_BREAKPOINTS: tuple[Breakpoint, ...] = (
    Breakpoint("xs", min_width=0, max_width=39),
    Breakpoint("sm", min_width=40, max_width=79),
    Breakpoint("md", min_width=80, max_width=119),
    Breakpoint("lg", min_width=120, max_width=159),
    Breakpoint("xl", min_width=160),
)

#: Height classes useful for compact header/footer decisions.
DEFAULT_HEIGHT_BREAKPOINTS: tuple[Breakpoint, ...] = (
    Breakpoint("short", min_height=0, max_height=11),
    Breakpoint("normal", min_height=12, max_height=29),
    Breakpoint("tall", min_height=30),
)


def select_breakpoint(
    width: int,
    height: int,
    breakpoints: Sequence[Breakpoint] = DEFAULT_WIDTH_BREAKPOINTS,
) -> Breakpoint | None:
    """Pick the best matching breakpoint, or ``None`` if none match."""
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
