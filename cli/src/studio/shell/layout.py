"""Responsive geometry for the Studio shell.

All sizes are integer terminal cells and follow ``docs/spec/cli-theme.md``
§5: wide ≥140, comfortable 100–139, standard 80–99, compact 60–79, narrow
48–59, and a centered resize message below 48×16.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from .models import Breakpoint, Rect


MIN_WIDTH = 48
MIN_HEIGHT = 16
MIN_MAIN_WIDTH = 40
SIDEBAR_MIN = 20
SIDEBAR_MAX = 32
CONTEXT_MIN = 28
CONTEXT_MAX = 40
RAIL_WIDTH = 4


def gutter_for(columns: int, breakpoint: Optional[Breakpoint] = None) -> int:
    bp = breakpoint or Breakpoint.for_size(columns)
    if bp in (Breakpoint.TOO_SMALL, Breakpoint.NARROW):
        return 0
    if columns >= 100:
        return 2
    return 1


def _clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, int(value)))


@dataclass(frozen=True)
class LayoutPlan:
    """Computed rectangles for one terminal size."""

    width: int
    height: int
    breakpoint: Breakpoint
    too_small: bool = False
    topbar: Rect = field(default_factory=Rect)
    breadcrumbs: Rect = field(default_factory=Rect)
    sidebar: Rect = field(default_factory=Rect)
    main: Rect = field(default_factory=Rect)
    context: Rect = field(default_factory=Rect)
    tabs: Rect = field(default_factory=Rect)
    keyhints: Rect = field(default_factory=Rect)
    status: Rect = field(default_factory=Rect)
    resize_message: str = ""
    show_topbar_rule: bool = True
    show_breadcrumbs: bool = True
    show_sidebar: bool = True
    sidebar_collapsed: bool = False
    show_context: bool = True
    context_overlay: bool = False
    show_tabs: bool = True
    show_keyhints: bool = True
    gutter: int = 1
    palette: Rect = field(default_factory=Rect)
    modal: Rect = field(default_factory=Rect)
    modal_body: Rect = field(default_factory=Rect)
    toast_origin: tuple[int, int] = (0, 0)

    @property
    def content_rect(self) -> Rect:
        """The main content rectangle after chrome (status/hints excluded)."""

        return self.main

    def to_dict(self) -> dict[str, object]:
        return {
            "width": self.width,
            "height": self.height,
            "breakpoint": self.breakpoint.value,
            "too_small": self.too_small,
            "topbar": self.topbar.as_tuple(),
            "breadcrumbs": self.breadcrumbs.as_tuple(),
            "sidebar": self.sidebar.as_tuple(),
            "main": self.main.as_tuple(),
            "context": self.context.as_tuple(),
            "status": self.status.as_tuple(),
            "keyhints": self.keyhints.as_tuple(),
            "palette": self.palette.as_tuple(),
            "modal": self.modal.as_tuple(),
        }


def compute_layout(
    width: int,
    height: int,
    *,
    sidebar_collapsed: bool = False,
    sidebar_width: int = 26,
    context_visible: bool = True,
    context_width: int = 34,
    show_tabs: bool = True,
    show_keyhints: bool = True,
) -> LayoutPlan:
    """Compute responsive pane rectangles for *width* × *height*."""

    cols = max(1, int(width))
    rows = max(1, int(height))
    bp = Breakpoint.for_size(cols, rows)
    if bp is Breakpoint.TOO_SMALL:
        message = f"Terminal too small ({cols}×{rows}). Resize to at least {MIN_WIDTH}×{MIN_HEIGHT}."
        return LayoutPlan(
            width=cols,
            height=rows,
            breakpoint=bp,
            too_small=True,
            topbar=Rect(0, 0, cols, 1),
            status=Rect(0, rows - 1, cols, 1),
            resize_message=message,
            show_topbar_rule=False,
            show_breadcrumbs=False,
            show_sidebar=False,
            show_context=False,
            show_tabs=False,
            show_keyhints=False,
            gutter=0,
            modal=Rect(0, 0, cols, rows),
            modal_body=Rect(0, 0, cols, rows),
            palette=Rect(0, 0, cols, rows),
        )

    gutter = gutter_for(cols, bp)
    show_rule = cols >= 72
    topbar_height = 2 if show_rule else 1
    topbar = Rect(0, 0, cols, topbar_height)

    y = topbar_height
    show_breadcrumbs = cols >= 72
    if show_breadcrumbs:
        breadcrumbs = Rect(0, y, cols, 1)
        y += 1
    else:
        breadcrumbs = Rect(0, y, cols, 0)

    status_height = 1
    status = Rect(0, rows - status_height, cols, status_height)
    bottom = rows - status_height

    hints_height = 1 if show_keyhints else 0
    keyhints = Rect(0, bottom - hints_height, cols, hints_height)
    if hints_height:
        bottom -= hints_height

    # Vertical space available for the workspace panes.
    body_height = max(0, bottom - y)
    workspace = Rect(0, y, cols, body_height)

    show_sidebar = False
    collapsed = False
    rail_mode = False
    sb_width = 0

    if bp is Breakpoint.WIDE or bp is Breakpoint.COMFORTABLE:
        show_sidebar = True
        if sidebar_collapsed:
            collapsed = True
            sb_width = RAIL_WIDTH
        else:
            sb_width = _clamp(sidebar_width, SIDEBAR_MIN, SIDEBAR_MAX)
        # Preserve a 40-column main pane; drop the sidebar to a rail first.
        if cols - sb_width < MIN_MAIN_WIDTH + (CONTEXT_MIN if context_visible else 0):
            collapsed = True
            sb_width = RAIL_WIDTH
        if cols - sb_width < MIN_MAIN_WIDTH:
            show_sidebar = False
            sb_width = 0
    elif bp is Breakpoint.STANDARD:
        show_sidebar = True
        if sidebar_collapsed:
            collapsed = True
            sb_width = RAIL_WIDTH
        else:
            sb_width = _clamp(min(sidebar_width, 26), SIDEBAR_MIN, 26)
        if cols - sb_width < MIN_MAIN_WIDTH:
            collapsed = True
            sb_width = RAIL_WIDTH
        if cols - sb_width < MIN_MAIN_WIDTH:
            show_sidebar = False
            sb_width = 0
    elif bp is Breakpoint.COMPACT:
        show_sidebar = True
        collapsed = True
        rail_mode = True
        sb_width = RAIL_WIDTH
        if cols - sb_width < MIN_MAIN_WIDTH:
            show_sidebar = False
            sb_width = 0
    else:  # NARROW
        show_sidebar = False

    # Context panel: first thing to collapse. Standard/compact show it as overlay.
    show_context = bool(context_visible)
    context_overlay = False
    ctx_width = 0
    if show_context:
        if bp in (Breakpoint.WIDE, Breakpoint.COMFORTABLE) and cols >= 110:
            ctx_width = _clamp(context_width, CONTEXT_MIN, CONTEXT_MAX)
            if cols - sb_width - ctx_width < MIN_MAIN_WIDTH:
                ctx_width = max(CONTEXT_MIN, cols - sb_width - MIN_MAIN_WIDTH)
            if cols - sb_width - ctx_width < MIN_MAIN_WIDTH:
                ctx_width = 0
                context_overlay = True
        elif bp in (Breakpoint.STANDARD, Breakpoint.COMPACT):
            ctx_width = 0
            context_overlay = True
        else:
            ctx_width = 0
            context_overlay = True
    if ctx_width == 0 and show_context:
        context_overlay = True

    sidebar_rect = Rect(0, y, sb_width, body_height) if show_sidebar else Rect(0, y, 0, 0)
    context_rect = (
        Rect(cols - ctx_width, y, ctx_width, body_height) if ctx_width > 0 else Rect(0, y, 0, 0)
    )
    main_x = sb_width if show_sidebar else 0
    main_right = cols - ctx_width if ctx_width > 0 else cols
    main_rect = Rect(main_x, y, max(0, main_right - main_x), body_height)

    tabs_height = 2 if (show_tabs and bp not in (Breakpoint.NARROW,)) else 0
    tabs_rect = Rect(main_rect.x, main_rect.y, main_rect.width, tabs_height) if tabs_height else Rect(main_rect.x, main_rect.y, 0, 0)
    if tabs_height:
        main_rect = Rect(main_rect.x, main_rect.y + tabs_height, main_rect.width, max(0, main_rect.height - tabs_height))

    palette_rect = palette_geometry(cols, rows, topbar_height=topbar_height)
    modal_rect = modal_geometry(cols, rows, kind="confirm")
    modal_body = Rect(
        modal_rect.x + 2,
        modal_rect.y + 1,
        max(0, modal_rect.width - 4),
        max(0, modal_rect.height - 2),
    )
    toast_x = max(0, cols - toast_width(cols) - 1)
    toast_y = min(rows - 1, topbar_height + (1 if show_breadcrumbs else 0))

    return LayoutPlan(
        width=cols,
        height=rows,
        breakpoint=bp,
        too_small=False,
        topbar=topbar,
        breadcrumbs=breadcrumbs,
        sidebar=sidebar_rect,
        main=main_rect,
        context=context_rect,
        tabs=tabs_rect,
        keyhints=keyhints,
        status=status,
        show_topbar_rule=show_rule,
        show_breadcrumbs=show_breadcrumbs,
        show_sidebar=show_sidebar,
        sidebar_collapsed=collapsed,
        show_context=show_context,
        context_overlay=context_overlay,
        show_tabs=bool(tabs_height),
        show_keyhints=bool(hints_height),
        gutter=gutter,
        palette=palette_rect,
        modal=modal_rect,
        modal_body=modal_body,
        toast_origin=(toast_x, toast_y),
    )


# ---------------------------------------------------------------------------
# Overlay geometry
# ---------------------------------------------------------------------------

def toast_width(columns: int) -> int:
    return max(16, min(38, int(columns) - 12))


def palette_geometry(columns: int, rows: int, *, topbar_height: int = 2) -> Rect:
    cols = max(1, int(columns))
    height_rows = max(1, int(rows))
    width = max(24, min(84, cols - 4))
    height = min(18, max(8, int(height_rows * 0.6)), max(4, height_rows - 2))
    height = min(height, max(1, height_rows))
    x = max(0, (cols - width) // 2)
    y = min(max(0, height_rows - height), topbar_height)
    return Rect(x, y, width, height)


def modal_geometry(
    columns: int,
    rows: int,
    *,
    kind: str = "confirm",
    body_lines: int = 0,
) -> Rect:
    cols = max(1, int(columns))
    height_rows = max(1, int(rows))
    max_width = 88 if kind in ("help", "notifications", "onboarding") else 72
    width = max(20, min(max_width, cols - 4))
    width = min(width, cols)
    max_height = max(6, height_rows - 4)
    desired = max(7, min(max_height, 8 + min(body_lines, 12)))
    if kind == "help":
        desired = max(10, min(max_height, 18))
    elif kind == "notifications":
        desired = max(8, min(max_height, 16))
    elif kind == "onboarding":
        desired = max(9, min(max_height, 14))
    height = min(desired, max_height, height_rows)
    x = max(0, (cols - width) // 2)
    y = max(0, (height_rows - height) // 2)
    return Rect(x, y, width, height)


def modal_body_geometry(modal: Rect, *, footer_rows: int = 2) -> Rect:
    top = modal.y + 1
    height = max(0, modal.height - 2 - footer_rows)
    return Rect(modal.x + 2, top, max(0, modal.width - 4), height)


def toast_rect(
    index: int,
    columns: int,
    rows: int,
    *,
    topbar_height: int = 2,
    max_visible: int = 4,
) -> Rect:
    width = toast_width(columns)
    height = 4
    x = max(0, int(columns) - width - 1)
    y = int(topbar_height) + 1 + max(0, min(int(index), max_visible - 1)) * (height + 1)
    if y + height > rows:
        y = max(0, rows - height)
    return Rect(x, y, width, height)


def resize_message(columns: int, rows: int) -> str:
    return f"Terminal too small ({columns}×{rows}). Resize to at least {MIN_WIDTH}×{MIN_HEIGHT}."


__all__ = [
    "CONTEXT_MAX",
    "CONTEXT_MIN",
    "LAYOUT",
    "LayoutPlan",
    "MIN_HEIGHT",
    "MIN_MAIN_WIDTH",
    "MIN_WIDTH",
    "RAIL_WIDTH",
    "SIDEBAR_MAX",
    "SIDEBAR_MIN",
    "compute_layout",
    "gutter_for",
    "modal_body_geometry",
    "modal_geometry",
    "palette_geometry",
    "resize_message",
    "toast_rect",
    "toast_width",
]

class _LayoutDefaults:
    """Small namespace mirroring the shared layout metrics names."""

    min_width = MIN_WIDTH
    min_height = MIN_HEIGHT
    sidebar_width = 26
    context_width = 34
    rail_width = RAIL_WIDTH


LAYOUT = _LayoutDefaults()
