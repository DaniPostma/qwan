"""Scroll regions, viewport offsets, reveal logic, scrollbars, and anchoring.

``ScrollViewport`` is an immutable scroll frame: content coordinates form a
plane whose origin is the content top-left, viewport coordinates are
``(0, 0) .. (viewport_width, viewport_height)``.  Offsets are normalized on
construction so every instance is valid, including zero-sized viewports and
content smaller than the viewport.  ``ScrollRegion`` attaches such a state to
a screen-space frame for multi-region layouts.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from enum import Enum

from .geometry import (
    Axis,
    Rect,
    _require_int,
    _require_number,
    clamp,
    round_half_up,
)


class Reveal(str, Enum):
    """How ``ensure_visible`` aligns an item on one axis."""

    AUTO = "auto"
    START = "start"
    CENTER = "center"
    END = "end"


class ViewportAnchor(str, Enum):
    """Which viewport corner stays pinned when the viewport is resized."""

    TOP_LEFT = "top-left"
    TOP_RIGHT = "top-right"
    BOTTOM_LEFT = "bottom-left"
    BOTTOM_RIGHT = "bottom-right"

    @property
    def horizontal_right(self) -> bool:
        return self in (ViewportAnchor.TOP_RIGHT, ViewportAnchor.BOTTOM_RIGHT)

    @property
    def vertical_bottom(self) -> bool:
        return self in (ViewportAnchor.BOTTOM_LEFT, ViewportAnchor.BOTTOM_RIGHT)


@dataclass(frozen=True)
class ScrollbarThumb:
    """Scrollbar thumb metrics for one axis."""

    track_size: int
    content_size: int
    offset: int
    thumb_start: int
    thumb_size: int
    max_offset: int

    @property
    def scrollable(self) -> bool:
        return self.max_offset > 0

    @property
    def thumb_end(self) -> int:
        return self.thumb_start + self.thumb_size

    @property
    def travel(self) -> int:
        return max(0, self.track_size - self.thumb_size)


def _thumb_metrics(
    track_size: int,
    content_size: int,
    offset: int,
    min_thumb: int,
) -> tuple[int, int, int, int]:
    """Return ``(thumb_start, thumb_size, max_offset, clamped_offset)``."""
    _require_int(track_size, "track_size", minimum=0)
    _require_int(content_size, "content_size", minimum=0)
    _require_int(offset, "offset")
    _require_int(min_thumb, "min_thumb", minimum=1)
    max_offset = max(0, content_size - track_size)
    offset = clamp(offset, 0, max_offset)
    if track_size == 0:
        return 0, 0, max_offset, offset
    if content_size <= track_size:
        return 0, track_size, 0, 0
    lower = min(min_thumb, track_size)
    raw = round_half_up(track_size * track_size / content_size)
    thumb_size = clamp(raw, lower, track_size)
    travel = track_size - thumb_size
    thumb_start = (
        round_half_up(offset * travel / max_offset) if max_offset > 0 else 0
    )
    return clamp(thumb_start, 0, travel), thumb_size, max_offset, offset


def scroll_thumb(
    track_size: int,
    content_size: int,
    offset: int,
    *,
    min_thumb: int = 1,
) -> ScrollbarThumb:
    """Compute thumb position/size for a scrollbar track."""
    start, size, max_offset, safe_offset = _thumb_metrics(
        track_size, content_size, offset, min_thumb
    )
    return ScrollbarThumb(
        track_size=track_size,
        content_size=content_size,
        offset=safe_offset,
        thumb_start=start,
        thumb_size=size,
        max_offset=max_offset,
    )


def offset_for_thumb(
    thumb_start: int,
    track_size: int,
    content_size: int,
    *,
    min_thumb: int = 1,
) -> int:
    """Inverse of thumb positioning for scrollbar dragging."""
    _require_int(thumb_start, "thumb_start")
    _require_int(track_size, "track_size", minimum=0)
    _require_int(content_size, "content_size", minimum=0)
    _require_int(min_thumb, "min_thumb", minimum=1)
    if track_size == 0:
        return 0
    _, thumb_size, max_offset, _ = _thumb_metrics(
        track_size, content_size, 0, min_thumb
    )
    travel = track_size - thumb_size
    if max_offset <= 0 or travel <= 0:
        return 0
    start = clamp(thumb_start, 0, travel)
    return round_half_up(start * max_offset / travel)


def thumb_start_for_offset(
    offset: int,
    track_size: int,
    content_size: int,
    *,
    min_thumb: int = 1,
) -> int:
    """Return the thumb start corresponding to an offset."""
    return scroll_thumb(
        track_size, content_size, offset, min_thumb=min_thumb
    ).thumb_start


def offset_after_thumb_drag(
    thumb_start: int,
    delta: int,
    track_size: int,
    content_size: int,
    *,
    min_thumb: int = 1,
) -> int:
    """Return the scroll offset after dragging a thumb by ``delta`` cells."""
    _require_int(thumb_start, "thumb_start")
    _require_int(delta, "delta")
    _require_int(track_size, "track_size", minimum=0)
    _require_int(content_size, "content_size", minimum=0)
    _require_int(min_thumb, "min_thumb", minimum=1)
    thumb = scroll_thumb(track_size, content_size, 0, min_thumb=min_thumb)
    travel = max(0, track_size - thumb.thumb_size)
    new_start = clamp(thumb_start + delta, 0, travel)
    return offset_for_thumb(
        new_start, track_size, content_size, min_thumb=min_thumb
    )


@dataclass(frozen=True)
class ScrollbarGeometry:
    """Placed scrollbar thumb geometry and drag mapping for a track rect."""

    track_rect: Rect
    orientation: Axis
    thumb: ScrollbarThumb
    thumb_rect: Rect
    content_size: int

    @property
    def track_size(self) -> int:
        return (
            self.track_rect.width
            if self.orientation is Axis.HORIZONTAL
            else self.track_rect.height
        )

    @property
    def thumb_travel(self) -> int:
        return self.thumb.travel

    def hit_track(self, x: int, y: int) -> bool:
        return self.track_rect.contains(x, y)

    def hit_thumb(self, x: int, y: int) -> bool:
        return self.thumb_rect.contains(x, y)

    def offset_for_thumb_start(self, thumb_start: int, *, min_thumb: int = 1) -> int:
        return offset_for_thumb(
            thumb_start,
            self.track_size,
            self.content_size,
            min_thumb=min_thumb,
        )

    def offset_after_drag(self, delta: int, *, min_thumb: int = 1) -> int:
        """Return the offset after dragging the thumb by ``delta`` cells."""
        return offset_after_thumb_drag(
            self.thumb.thumb_start,
            delta,
            self.track_size,
            self.content_size,
            min_thumb=min_thumb,
        )

    def offset_for_pointer(
        self,
        pointer_x: int,
        pointer_y: int,
        *,
        grab_offset: int = 0,
        min_thumb: int = 1,
    ) -> int:
        """Map a pointer coordinate to an offset using a thumb grab offset."""
        _require_int(pointer_x, "pointer_x")
        _require_int(pointer_y, "pointer_y")
        _require_int(grab_offset, "grab_offset", minimum=0)
        if self.orientation is Axis.HORIZONTAL:
            start = pointer_x - self.track_rect.x - grab_offset
        else:
            start = pointer_y - self.track_rect.y - grab_offset
        return self.offset_for_thumb_start(start, min_thumb=min_thumb)


def scrollbar_geometry(
    track_rect: Rect,
    orientation: Axis,
    content_size: int,
    offset: int,
    *,
    min_thumb: int = 1,
) -> ScrollbarGeometry:
    """Build geometry for a scrollbar thumb placed in ``track_rect``."""
    if not isinstance(track_rect, Rect):
        raise TypeError("track_rect must be a Rect")
    if not isinstance(orientation, Axis):
        orientation = Axis(orientation)
    _require_int(content_size, "content_size", minimum=0)
    _require_int(offset, "offset")
    _require_int(min_thumb, "min_thumb", minimum=1)
    track_size = (
        track_rect.width
        if orientation is Axis.HORIZONTAL
        else track_rect.height
    )
    thumb = scroll_thumb(
        track_size, content_size, offset, min_thumb=min_thumb
    )
    if orientation is Axis.HORIZONTAL:
        thumb_rect = Rect(
            track_rect.x + thumb.thumb_start,
            track_rect.y,
            thumb.thumb_size,
            track_rect.height,
        )
    else:
        thumb_rect = Rect(
            track_rect.x,
            track_rect.y + thumb.thumb_start,
            track_rect.width,
            thumb.thumb_size,
        )
    return ScrollbarGeometry(
        track_rect=track_rect,
        orientation=orientation,
        thumb=thumb,
        thumb_rect=thumb_rect,
        content_size=content_size,
    )


def _reveal_axis(
    offset: int,
    viewport_size: int,
    item_start: int,
    item_size: int,
    margin: int,
    reveal: Reveal,
) -> int:
    """Compute an unclamped offset that reveals an item on one axis."""
    if viewport_size <= 0:
        return offset
    if item_size >= viewport_size:
        margin_eff = 0
    else:
        margin_eff = min(margin, (viewport_size - item_size) // 2)
    if reveal is Reveal.START:
        return item_start - margin_eff
    if reveal is Reveal.END:
        return item_start + item_size + margin_eff - viewport_size
    if reveal is Reveal.CENTER:
        return item_start + item_size // 2 - viewport_size // 2
    # AUTO: keep the current offset when the item is already fully visible.
    if item_size >= viewport_size:
        return item_start
    view_start = offset + margin_eff
    view_end = offset + viewport_size - margin_eff
    if item_start < view_start:
        return item_start - margin_eff
    if item_start + item_size > view_end:
        return item_start + item_size + margin_eff - viewport_size
    return offset


@dataclass(frozen=True)
class ScrollViewport:
    """Immutable scroll frame with normalized offsets."""

    viewport_width: int
    viewport_height: int
    content_width: int
    content_height: int
    offset_x: int = 0
    offset_y: int = 0

    def __post_init__(self) -> None:
        _require_int(self.viewport_width, "viewport_width", minimum=0)
        _require_int(self.viewport_height, "viewport_height", minimum=0)
        _require_int(self.content_width, "content_width", minimum=0)
        _require_int(self.content_height, "content_height", minimum=0)
        max_x = max(0, self.content_width - self.viewport_width)
        max_y = max(0, self.content_height - self.viewport_height)
        object.__setattr__(self, "offset_x", clamp(self.offset_x, 0, max_x))
        object.__setattr__(self, "offset_y", clamp(self.offset_y, 0, max_y))

    @property
    def max_offset_x(self) -> int:
        return max(0, self.content_width - self.viewport_width)

    @property
    def max_offset_y(self) -> int:
        return max(0, self.content_height - self.viewport_height)

    @property
    def offset(self) -> tuple[int, int]:
        return (self.offset_x, self.offset_y)

    @property
    def viewport_rect(self) -> Rect:
        return Rect(0, 0, self.viewport_width, self.viewport_height)

    @property
    def content_rect(self) -> Rect:
        return Rect(0, 0, self.content_width, self.content_height)

    @property
    def visible_content_rect(self) -> Rect:
        """Content-space rectangle currently visible in the viewport."""
        return Rect(
            self.offset_x,
            self.offset_y,
            min(
                self.viewport_width,
                max(0, self.content_width - self.offset_x),
            ),
            min(
                self.viewport_height,
                max(0, self.content_height - self.offset_y),
            ),
        )

    @property
    def can_scroll_x(self) -> bool:
        return self.max_offset_x > 0

    @property
    def can_scroll_y(self) -> bool:
        return self.max_offset_y > 0

    @property
    def at_home(self) -> bool:
        return self.offset_x == 0 and self.offset_y == 0

    @property
    def at_end(self) -> bool:
        return (
            self.offset_x == self.max_offset_x
            and self.offset_y == self.max_offset_y
        )

    def scroll_by(self, dx: int = 0, dy: int = 0) -> "ScrollViewport":
        """Return a frame moved by a bounded ``(dx, dy)`` delta."""
        _require_int(dx, "dx")
        _require_int(dy, "dy")
        return self.scroll_to(self.offset_x + dx, self.offset_y + dy)

    def scroll_to(
        self, x: int | None = None, y: int | None = None
    ) -> "ScrollViewport":
        """Return a frame with absolute offsets (``None`` keeps an axis)."""
        new_x = self.offset_x if x is None else x
        new_y = self.offset_y if y is None else y
        return replace(self, offset_x=new_x, offset_y=new_y)

    def scroll_home(self) -> "ScrollViewport":
        return self.scroll_to(0, 0)

    def scroll_end(self) -> "ScrollViewport":
        return self.scroll_to(self.max_offset_x, self.max_offset_y)

    def page_by(
        self, *, x_pages: float = 0.0, y_pages: float = 0.0
    ) -> "ScrollViewport":
        """Scroll by a fraction of the viewport size (rounded half away)."""
        px = _require_number(x_pages, "x_pages")
        py = _require_number(y_pages, "y_pages")
        dx = round_half_up(px * self.viewport_width)
        dy = round_half_up(py * self.viewport_height)
        return self.scroll_by(dx, dy)

    def ensure_visible(
        self,
        rect: Rect,
        *,
        margin: int = 0,
        reveal_x: Reveal = Reveal.AUTO,
        reveal_y: Reveal = Reveal.AUTO,
    ) -> "ScrollViewport":
        """Return a frame that reveals ``rect`` (content coordinates).

        ``AUTO`` changes an axis only when the target is outside the inset
        viewport; oversized targets align their leading edge.  ``START``,
        ``CENTER``, and ``END`` align explicitly.  ``margin`` is capped so the
        target always has a feasible position.
        """
        if not isinstance(rect, Rect):
            raise TypeError("rect must be a Rect")
        _require_int(margin, "margin", minimum=0)
        if not isinstance(reveal_x, Reveal):
            reveal_x = Reveal(reveal_x)
        if not isinstance(reveal_y, Reveal):
            reveal_y = Reveal(reveal_y)
        new_x = _reveal_axis(
            self.offset_x,
            self.viewport_width,
            rect.x,
            rect.width,
            margin,
            reveal_x,
        )
        new_y = _reveal_axis(
            self.offset_y,
            self.viewport_height,
            rect.y,
            rect.height,
            margin,
            reveal_y,
        )
        return self.scroll_to(new_x, new_y)

    def reveal(
        self,
        rect: Rect,
        *,
        margin: int = 0,
        reveal_x: Reveal = Reveal.AUTO,
        reveal_y: Reveal = Reveal.AUTO,
    ) -> "ScrollViewport":
        """Alias of :meth:`ensure_visible`."""
        return self.ensure_visible(
            rect, margin=margin, reveal_x=reveal_x, reveal_y=reveal_y
        )

    def ensure_visible_point(
        self,
        x: int,
        y: int,
        *,
        width: int = 1,
        height: int = 1,
        margin: int = 0,
        reveal_x: Reveal = Reveal.AUTO,
        reveal_y: Reveal = Reveal.AUTO,
    ) -> "ScrollViewport":
        """Reveal a point (or small cell) in content coordinates."""
        _require_int(x, "x")
        _require_int(y, "y")
        _require_int(width, "width", minimum=0)
        _require_int(height, "height", minimum=0)
        return self.ensure_visible(
            Rect(x, y, width, height),
            margin=margin,
            reveal_x=reveal_x,
            reveal_y=reveal_y,
        )

    def to_screen_rect(self, content_rect: Rect) -> Rect:
        """Map a content-space rectangle to viewport space and clip it."""
        if not isinstance(content_rect, Rect):
            raise TypeError("content_rect must be a Rect")
        moved = content_rect.translate(-self.offset_x, -self.offset_y)
        return moved.intersect(self.viewport_rect)

    def to_content_rect(self, screen_rect: Rect) -> Rect:
        """Map a viewport-space rectangle back to content space and clip it."""
        if not isinstance(screen_rect, Rect):
            raise TypeError("screen_rect must be a Rect")
        moved = screen_rect.translate(self.offset_x, self.offset_y)
        return moved.intersect(self.content_rect)

    def to_screen_point(self, x: int, y: int) -> tuple[int, int]:
        _require_int(x, "x")
        _require_int(y, "y")
        return (x - self.offset_x, y - self.offset_y)

    def to_content_point(self, x: int, y: int) -> tuple[int, int]:
        _require_int(x, "x")
        _require_int(y, "y")
        return (x + self.offset_x, y + self.offset_y)

    def with_viewport(
        self,
        width: int,
        height: int,
        *,
        content_width: int | None = None,
        content_height: int | None = None,
    ) -> "ScrollViewport":
        """Resize the viewport/content, preserving top-left offsets clamped."""
        return ScrollViewport(
            viewport_width=width,
            viewport_height=height,
            content_width=(
                self.content_width if content_width is None else content_width
            ),
            content_height=(
                self.content_height if content_height is None else content_height
            ),
            offset_x=self.offset_x,
            offset_y=self.offset_y,
        )

    def resize(
        self,
        width: int,
        height: int,
        *,
        content_width: int | None = None,
        content_height: int | None = None,
        anchor: ViewportAnchor = ViewportAnchor.TOP_LEFT,
    ) -> "ScrollViewport":
        """Resize with anchor-aware clamping.

        Right anchors preserve the distance from the old right scroll limit;
        bottom anchors preserve the distance from the old bottom limit.  This
        keeps a log tail or prompt pinned when the viewport grows or shrinks.
        """
        _require_int(width, "width", minimum=0)
        _require_int(height, "height", minimum=0)
        if not isinstance(anchor, ViewportAnchor):
            anchor = ViewportAnchor(anchor)
        new_content_w = (
            self.content_width if content_width is None else content_width
        )
        new_content_h = (
            self.content_height if content_height is None else content_height
        )
        _require_int(new_content_w, "content_width", minimum=0)
        _require_int(new_content_h, "content_height", minimum=0)
        old_max_x = self.max_offset_x
        old_max_y = self.max_offset_y
        new_max_x = max(0, new_content_w - width)
        new_max_y = max(0, new_content_h - height)
        if anchor.horizontal_right:
            right_gap = old_max_x - self.offset_x
            offset_x = new_max_x - right_gap
        else:
            offset_x = self.offset_x
        if anchor.vertical_bottom:
            bottom_gap = old_max_y - self.offset_y
            offset_y = new_max_y - bottom_gap
        else:
            offset_y = self.offset_y
        return ScrollViewport(
            viewport_width=width,
            viewport_height=height,
            content_width=new_content_w,
            content_height=new_content_h,
            offset_x=offset_x,
            offset_y=offset_y,
        )

    def scrollbar_x(self, *, min_thumb: int = 1) -> ScrollbarThumb:
        return scroll_thumb(
            self.viewport_width,
            self.content_width,
            self.offset_x,
            min_thumb=min_thumb,
        )

    def scrollbar_y(self, *, min_thumb: int = 1) -> ScrollbarThumb:
        return scroll_thumb(
            self.viewport_height,
            self.content_height,
            self.offset_y,
            min_thumb=min_thumb,
        )

    def scrollbar_geometry(
        self,
        orientation: Axis,
        track_rect: Rect,
        *,
        min_thumb: int = 1,
    ) -> ScrollbarGeometry:
        """Place a scrollbar thumb for ``orientation`` in ``track_rect``."""
        if not isinstance(orientation, Axis):
            orientation = Axis(orientation)
        if orientation is Axis.HORIZONTAL:
            return scrollbar_geometry(
                track_rect,
                orientation,
                self.content_width,
                self.offset_x,
                min_thumb=min_thumb,
            )
        return scrollbar_geometry(
            track_rect,
            orientation,
            self.content_height,
            self.offset_y,
            min_thumb=min_thumb,
        )

    def scroll_to_thumb_x(
        self, thumb_start: int, *, min_thumb: int = 1
    ) -> "ScrollViewport":
        offset = offset_for_thumb(
            thumb_start,
            self.viewport_width,
            self.content_width,
            min_thumb=min_thumb,
        )
        return self.scroll_to(x=offset)

    def scroll_to_thumb_y(
        self, thumb_start: int, *, min_thumb: int = 1
    ) -> "ScrollViewport":
        offset = offset_for_thumb(
            thumb_start,
            self.viewport_height,
            self.content_height,
            min_thumb=min_thumb,
        )
        return self.scroll_to(y=offset)

    def drag_scrollbar_x(
        self,
        delta: int,
        *,
        start_thumb: int | None = None,
        min_thumb: int = 1,
    ) -> "ScrollViewport":
        """Drag the horizontal thumb by ``delta`` cells from its current start."""
        _require_int(delta, "delta")
        thumb_start = (
            thumb_start_for_offset(
                self.offset_x,
                self.viewport_width,
                self.content_width,
                min_thumb=min_thumb,
            )
            if start_thumb is None
            else start_thumb
        )
        offset = offset_after_thumb_drag(
            thumb_start,
            delta,
            self.viewport_width,
            self.content_width,
            min_thumb=min_thumb,
        )
        return self.scroll_to(x=offset)

    def drag_scrollbar_y(
        self,
        delta: int,
        *,
        start_thumb: int | None = None,
        min_thumb: int = 1,
    ) -> "ScrollViewport":
        """Drag the vertical thumb by ``delta`` cells from its current start."""
        _require_int(delta, "delta")
        thumb_start = (
            thumb_start_for_offset(
                self.offset_y,
                self.viewport_height,
                self.content_height,
                min_thumb=min_thumb,
            )
            if start_thumb is None
            else start_thumb
        )
        offset = offset_after_thumb_drag(
            thumb_start,
            delta,
            self.viewport_height,
            self.content_height,
            min_thumb=min_thumb,
        )
        return self.scroll_to(y=offset)


@dataclass(frozen=True)
class ScrollRegion:
    """A screen-space frame with its own content size and scroll offsets."""

    frame: Rect
    content_width: int
    content_height: int
    offset_x: int = 0
    offset_y: int = 0

    def __post_init__(self) -> None:
        if not isinstance(self.frame, Rect):
            raise TypeError("frame must be a Rect")
        _require_int(self.content_width, "content_width", minimum=0)
        _require_int(self.content_height, "content_height", minimum=0)
        state = ScrollViewport(
            viewport_width=self.frame.width,
            viewport_height=self.frame.height,
            content_width=self.content_width,
            content_height=self.content_height,
            offset_x=self.offset_x,
            offset_y=self.offset_y,
        )
        object.__setattr__(self, "offset_x", state.offset_x)
        object.__setattr__(self, "offset_y", state.offset_y)

    @classmethod
    def from_viewport(
        cls, frame: Rect, viewport: ScrollViewport
    ) -> "ScrollRegion":
        if not isinstance(viewport, ScrollViewport):
            raise TypeError("viewport must be a ScrollViewport")
        return cls(
            frame=frame,
            content_width=viewport.content_width,
            content_height=viewport.content_height,
            offset_x=viewport.offset_x,
            offset_y=viewport.offset_y,
        )

    @property
    def viewport(self) -> ScrollViewport:
        return ScrollViewport(
            viewport_width=self.frame.width,
            viewport_height=self.frame.height,
            content_width=self.content_width,
            content_height=self.content_height,
            offset_x=self.offset_x,
            offset_y=self.offset_y,
        )

    @property
    def visible_content_rect(self) -> Rect:
        return self.viewport.visible_content_rect

    def _with_viewport(self, viewport: ScrollViewport) -> "ScrollRegion":
        return ScrollRegion(
            frame=self.frame,
            content_width=viewport.content_width,
            content_height=viewport.content_height,
            offset_x=viewport.offset_x,
            offset_y=viewport.offset_y,
        )

    def scroll_by(self, dx: int = 0, dy: int = 0) -> "ScrollRegion":
        return self._with_viewport(self.viewport.scroll_by(dx, dy))

    def scroll_to(
        self, x: int | None = None, y: int | None = None
    ) -> "ScrollRegion":
        return self._with_viewport(self.viewport.scroll_to(x, y))

    def scroll_home(self) -> "ScrollRegion":
        return self._with_viewport(self.viewport.scroll_home())

    def scroll_end(self) -> "ScrollRegion":
        return self._with_viewport(self.viewport.scroll_end())

    def ensure_visible(
        self,
        rect: Rect,
        *,
        margin: int = 0,
        reveal_x: Reveal = Reveal.AUTO,
        reveal_y: Reveal = Reveal.AUTO,
    ) -> "ScrollRegion":
        return self._with_viewport(
            self.viewport.ensure_visible(
                rect,
                margin=margin,
                reveal_x=reveal_x,
                reveal_y=reveal_y,
            )
        )

    def to_screen_rect(self, content_rect: Rect) -> Rect:
        local = self.viewport.to_screen_rect(content_rect)
        return local.translate(self.frame.x, self.frame.y)

    def to_content_rect(self, screen_rect: Rect) -> Rect:
        if not isinstance(screen_rect, Rect):
            raise TypeError("screen_rect must be a Rect")
        local = screen_rect.translate(-self.frame.x, -self.frame.y)
        local = local.intersect(Rect(0, 0, self.frame.width, self.frame.height))
        return self.viewport.to_content_rect(local)

    def scrollbar_geometry(
        self,
        orientation: Axis,
        track_rect: Rect | None = None,
        *,
        min_thumb: int = 1,
    ) -> ScrollbarGeometry:
        if not isinstance(orientation, Axis):
            orientation = Axis(orientation)
        if track_rect is None:
            if orientation is Axis.HORIZONTAL:
                track_rect = Rect(
                    self.frame.x,
                    self.frame.y + max(0, self.frame.height - 1),
                    self.frame.width,
                    1 if self.frame.height > 0 else 0,
                )
            else:
                track_rect = Rect(
                    self.frame.x + max(0, self.frame.width - 1),
                    self.frame.y,
                    1 if self.frame.width > 0 else 0,
                    self.frame.height,
                )
        return self.viewport.scrollbar_geometry(
            orientation, track_rect, min_thumb=min_thumb
        )

    def resize(
        self,
        width: int,
        height: int,
        *,
        content_width: int | None = None,
        content_height: int | None = None,
        anchor: ViewportAnchor = ViewportAnchor.TOP_LEFT,
    ) -> "ScrollRegion":
        """Resize the frame at its current position with anchor semantics."""
        _require_int(width, "width", minimum=0)
        _require_int(height, "height", minimum=0)
        new_frame = Rect(self.frame.x, self.frame.y, width, height)
        viewport = self.viewport.resize(
            width,
            height,
            content_width=content_width,
            content_height=content_height,
            anchor=anchor,
        )
        return ScrollRegion.from_viewport(new_frame, viewport)
