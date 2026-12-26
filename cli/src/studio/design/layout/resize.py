"""Terminal/container resize classification and reflow semantics.

Resize behavior is expressed as pure functions over immutable state:

* Viewports preserve content size, clamp offsets, and support corner anchors
  so a log tail or prompt stays pinned across growth/shrink.
* Split panes preserve their stored ratios unless configured to reset.
* Density tiers classify compact/minimal terminals and events classify
  growth, shrink, or mixed resizes deterministically.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from .geometry import LayoutError, Rect, Size, _require_int, _require_number
from .responsive import SizeClass
from .split import MultiSplitConfig, SplitConfig
from .viewport import ScrollRegion, ScrollViewport, ViewportAnchor


class ResizeKind(str, Enum):
    """Direction of a viewport size change."""

    SAME = "same"
    GROW = "grow"
    SHRINK = "shrink"
    MIXED = "mixed"


class LayoutDensity(str, Enum):
    """Coarse fallback tier chosen from terminal dimensions."""

    NORMAL = "normal"
    COMPACT = "compact"
    MINIMAL = "minimal"


class ResizeAnchor(str, Enum):
    """Compatibility alias enum matching :class:`ViewportAnchor` values."""

    TOP_LEFT = "top-left"
    TOP_RIGHT = "top-right"
    BOTTOM_LEFT = "bottom-left"
    BOTTOM_RIGHT = "bottom-right"

    @property
    def horizontal_right(self) -> bool:
        return self in (ResizeAnchor.TOP_RIGHT, ResizeAnchor.BOTTOM_RIGHT)

    @property
    def vertical_bottom(self) -> bool:
        return self in (ResizeAnchor.BOTTOM_LEFT, ResizeAnchor.BOTTOM_RIGHT)

    def as_viewport_anchor(self) -> ViewportAnchor:
        return ViewportAnchor(self.value)


@dataclass(frozen=True)
class ResizePolicy:
    """Minimum dimensions and compact/minimal fallback thresholds."""

    min_width: int = 1
    min_height: int = 1
    compact_width: int = 40
    compact_height: int = 12
    minimal_width: int = 20
    minimal_height: int = 6

    def __post_init__(self) -> None:
        for name in (
            "min_width",
            "min_height",
            "compact_width",
            "compact_height",
            "minimal_width",
            "minimal_height",
        ):
            _require_int(getattr(self, name), name, minimum=0)
        if self.minimal_width > self.compact_width:
            raise LayoutError("minimal_width must be <= compact_width")
        if self.minimal_height > self.compact_height:
            raise LayoutError("minimal_height must be <= compact_height")
        if self.min_width > self.compact_width:
            raise LayoutError("min_width must be <= compact_width")
        if self.min_height > self.compact_height:
            raise LayoutError("min_height must be <= compact_height")

    def normalize(self, size: Size) -> Size:
        """Clamp a requested size to at least the policy's minimums."""
        if not isinstance(size, Size):
            raise TypeError("size must be a Size")
        return Size(
            width=max(self.min_width, size.width),
            height=max(self.min_height, size.height),
        )

    def density(self, size: Size) -> LayoutDensity:
        """Return NORMAL, COMPACT, or MINIMAL for the given size."""
        if not isinstance(size, Size):
            raise TypeError("size must be a Size")
        if size.width < self.minimal_width or size.height < self.minimal_height:
            return LayoutDensity.MINIMAL
        if size.width < self.compact_width or size.height < self.compact_height:
            return LayoutDensity.COMPACT
        return LayoutDensity.NORMAL

    def size_class(self, size: Size) -> SizeClass:
        """Return the responsive :class:`SizeClass` for ``size``."""
        if not isinstance(size, Size):
            raise TypeError("size must be a Size")
        return SizeClass.for_size(size.width, size.height)

    def classify(self, previous: Size, current: Size) -> ResizeKind:
        """Classify a resize after normalizing both sizes."""
        if not isinstance(previous, Size) or not isinstance(current, Size):
            raise TypeError("previous and current must be Size values")
        old = self.normalize(previous)
        new = self.normalize(current)
        if old == new:
            return ResizeKind.SAME
        grows_w = new.width >= old.width
        grows_h = new.height >= old.height
        if grows_w and grows_h:
            return ResizeKind.GROW
        shrinks_w = new.width <= old.width
        shrinks_h = new.height <= old.height
        if shrinks_w and shrinks_h:
            return ResizeKind.SHRINK
        return ResizeKind.MIXED


@dataclass(frozen=True)
class ResizeEvent:
    """Normalized description of a resize transition."""

    previous: Size
    current: Size
    kind: ResizeKind
    density: LayoutDensity

    @classmethod
    def between(
        cls,
        previous: Size,
        current: Size,
        policy: ResizePolicy | None = None,
    ) -> "ResizeEvent":
        """Build an event using ``policy`` (or a default policy)."""
        active = policy if policy is not None else ResizePolicy()
        if not isinstance(active, ResizePolicy):
            raise TypeError("policy must be a ResizePolicy")
        old = active.normalize(previous)
        new = active.normalize(current)
        return cls(
            previous=old,
            current=new,
            kind=active.classify(old, new),
            density=active.density(new),
        )

    @property
    def size_class(self) -> SizeClass:
        return SizeClass.for_size(self.current.width, self.current.height)

    @property
    def compact(self) -> bool:
        return self.density is LayoutDensity.COMPACT or self.size_class.compact

    @property
    def short(self) -> bool:
        return self.size_class.short

    @property
    def wide(self) -> bool:
        return self.size_class.wide

    @property
    def too_small(self) -> bool:
        return self.density is LayoutDensity.MINIMAL or self.size_class.too_small

    @property
    def changed(self) -> bool:
        return self.kind is not ResizeKind.SAME


@dataclass(frozen=True)
class ResizeSemantics:
    """High-level resize behavior for viewports and split panes."""

    policy: ResizePolicy = field(default_factory=ResizePolicy)
    scroll_anchor: ViewportAnchor | ResizeAnchor | str = ViewportAnchor.TOP_LEFT
    preserve_split_ratio: bool = True
    reset_split_ratio: float = 0.5

    def __post_init__(self) -> None:
        if not isinstance(self.policy, ResizePolicy):
            raise TypeError("policy must be a ResizePolicy")
        anchor = self.scroll_anchor
        if isinstance(anchor, ResizeAnchor):
            anchor = anchor.as_viewport_anchor()
        elif not isinstance(anchor, ViewportAnchor):
            try:
                anchor = ViewportAnchor(anchor)
            except ValueError as exc:
                raise ValueError(f"unknown scroll anchor: {anchor!r}") from exc
        object.__setattr__(self, "scroll_anchor", anchor)
        ratio = _require_number(self.reset_split_ratio, "reset_split_ratio")
        if ratio < 0 or ratio > 1:
            raise ValueError("reset_split_ratio must be within [0, 1]")

    def event(self, previous: Size, current: Size) -> ResizeEvent:
        """Return the normalized event for a terminal resize."""
        return ResizeEvent.between(previous, current, self.policy)

    def normalize(self, size: Size) -> Size:
        return self.policy.normalize(size)

    def density(self, size: Size) -> LayoutDensity:
        return self.policy.density(size)

    def size_class(self, size: Size) -> SizeClass:
        return self.policy.size_class(size)

    def resize_viewport(
        self,
        viewport: ScrollViewport,
        new_size: Size,
        *,
        content: Size | None = None,
    ) -> ScrollViewport:
        """Resize a scroll viewport with anchor-aware, clamped offsets.

        ``new_size`` is the requested viewport size after normalization.  When
        ``content`` is omitted the existing content size is retained.
        """
        if not isinstance(viewport, ScrollViewport):
            raise TypeError("viewport must be a ScrollViewport")
        size = self.policy.normalize(new_size)
        if content is not None and not isinstance(content, Size):
            raise TypeError("content must be a Size or None")
        content_width = viewport.content_width if content is None else content.width
        content_height = (
            viewport.content_height if content is None else content.height
        )
        return viewport.resize(
            size.width,
            size.height,
            content_width=content_width,
            content_height=content_height,
            anchor=self.scroll_anchor,  # type: ignore[arg-type]
        )

    def resize_region(
        self,
        region: ScrollRegion,
        new_size: Size,
        *,
        content: Size | None = None,
    ) -> ScrollRegion:
        """Resize a screen-space scroll region preserving its anchor."""
        if not isinstance(region, ScrollRegion):
            raise TypeError("region must be a ScrollRegion")
        size = self.policy.normalize(new_size)
        content_width = (
            region.content_width if content is None else content.width
        )
        content_height = (
            region.content_height if content is None else content.height
        )
        return region.resize(
            size.width,
            size.height,
            content_width=content_width,
            content_height=content_height,
            anchor=self.scroll_anchor,  # type: ignore[arg-type]
        )

    def resize_split(self, split: SplitConfig, container: Rect) -> SplitConfig:
        """Return split state for a resized container.

        With ``preserve_split_ratio`` the config (and therefore ratio and
        minimums) is returned unchanged; otherwise the ratio resets to
        ``reset_split_ratio`` and any collapse state is cleared.  Call
        ``config.geometry(container)`` for the new pane rectangles.
        """
        if not isinstance(split, SplitConfig):
            raise TypeError("split must be a SplitConfig")
        if not isinstance(container, Rect):
            raise TypeError("container must be a Rect")
        if self.preserve_split_ratio:
            return split
        return split.with_ratio(self.reset_split_ratio)

    def resize_multi_split(
        self, split: MultiSplitConfig, container: Rect
    ) -> MultiSplitConfig:
        """Return N-pane split state for a resized container.

        Preserves ratios by default; otherwise resets all panes to equal
        relative ratios and expands collapsed panes.
        """
        if not isinstance(split, MultiSplitConfig):
            raise TypeError("split must be a MultiSplitConfig")
        if not isinstance(container, Rect):
            raise TypeError("container must be a Rect")
        if self.preserve_split_ratio or not split.ratios:
            return split
        return split.with_ratios(tuple(1.0 for _ in split.ratios))


def classify_resize(
    previous: Size,
    current: Size,
    policy: ResizePolicy | None = None,
) -> ResizeEvent:
    """Convenience wrapper around :meth:`ResizeEvent.between`."""
    return ResizeEvent.between(previous, current, policy)
