"""Optional Rich and Textual adapter helpers.

No third-party package is imported at module import time.  Rich is imported
lazily by :func:`render_rich_panel`; Textual helpers are duck-typed against a
widget's ``styles`` object and therefore work without importing Textual.
Adapters translate layout geometry only and never choose colors or border
glyphs, leaving visual tokens to the design token/theme layers.
"""
from __future__ import annotations

from typing import Any, Sequence

from .box import LayoutBox
from .geometry import Insets, Rect, as_insets
from .style import GridStyle, LayoutStyle


def _rect_of(box: LayoutBox | Rect) -> Rect:
    if isinstance(box, LayoutBox):
        return box.rect
    if isinstance(box, Rect):
        return box
    raise TypeError("expected a LayoutBox or Rect")


def to_rich_padding(
    value: Insets | LayoutStyle | GridStyle | int | Sequence[int],
) -> tuple[int, int, int, int]:
    """Convert insets/container style to Rich's ``(top, right, bottom, left)``."""
    if isinstance(value, (LayoutStyle, GridStyle)):
        insets = value.insets
    else:
        insets = as_insets(value)
    return (insets.top, insets.right, insets.bottom, insets.left)


def textual_padding(
    value: Insets | LayoutStyle | GridStyle | int | Sequence[int],
) -> tuple[int, int, int, int]:
    """Convert insets/container style to Textual ``styles.padding`` order.

    Textual accepts a four-tuple in ``(top, right, bottom, left)`` order,
    matching this return value.
    """
    return to_rich_padding(value)


def textual_box_styles(
    box: LayoutBox | Rect,
    *,
    relative_to: Rect | None = None,
) -> dict[str, Any]:
    """Return Textual style values for a box: width, height, and offset.

    If ``relative_to`` is given its origin is subtracted from the offset,
    which is useful when positioning inside a parent content rectangle.
    """
    rect = _rect_of(box)
    x = rect.x
    y = rect.y
    if relative_to is not None:
        if not isinstance(relative_to, Rect):
            raise TypeError("relative_to must be a Rect or None")
        x -= relative_to.x
        y -= relative_to.y
    return {"width": rect.width, "height": rect.height, "offset": (x, y)}


def apply_textual_box(
    widget: Any,
    box: LayoutBox | Rect,
    *,
    relative_to: Rect | None = None,
) -> None:
    """Apply :func:`textual_box_styles` to a Textual-like widget.

    ``widget.styles`` must expose writable ``width``, ``height``, and
    ``offset`` attributes (as Textual widgets do).  The helper is duck-typed
    to avoid importing Textual in non-TUI environments.
    """
    values = textual_box_styles(box, relative_to=relative_to)
    styles = widget.styles
    styles.width = values["width"]
    styles.height = values["height"]
    styles.offset = values["offset"]


def render_rich_panel(
    renderable: Any,
    *,
    box: LayoutBox | Rect | None = None,
    padding: Insets | int | Sequence[int] = 0,
    title: str | None = None,
    border_style: str | None = None,
    box_style: Any = None,
) -> Any:
    """Build a ``rich.panel.Panel`` sized/aligned to an optional layout box.

    Rich is imported lazily; a clear ``RuntimeError`` is raised when the
    optional dependency is unavailable.  ``border_style`` and ``box_style``
    are passed through only when provided so Rich defaults and theme-driven
    values remain in control of colors/glyphs.
    """
    try:
        from rich.panel import Panel  # type: ignore[import-not-found]
    except ImportError as exc:  # pragma: no cover - depends on environment
        raise RuntimeError(
            "Rich is required for render_rich_panel; install the 'rich' package"
        ) from exc
    rect = _rect_of(box) if box is not None else None
    kwargs: dict[str, Any] = {"padding": to_rich_padding(padding)}
    if rect is not None:
        if rect.width > 0:
            kwargs["width"] = rect.width
        if rect.height > 0:
            kwargs["height"] = rect.height
    if title is not None:
        kwargs["title"] = title
    if border_style is not None:
        kwargs["border_style"] = border_style
    if box_style is not None:
        kwargs["box"] = box_style
    return Panel(renderable, **kwargs)
