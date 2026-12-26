"""Pure layout planning for the Run 4 Studio shell.

``plan_layout`` maps ``(cols, rows, screen, state)`` to integer cell
rectangles for every chrome region, pane, divider, and overlay.  Renderers
consume the returned :class:`LayoutPlan` and never compute alternate
geometry.  The function is deterministic and performs no terminal queries.
"""

from __future__ import annotations

from typing import Dict, List, Optional, Tuple

from studio.design.layout.geometry import Axis, Rect
from studio.design.layout.split import SplitConfig, SplitSide

from .models import (
    CONTEXT_DEFAULT,
    CONTEXT_MAX,
    CONTEXT_MIN,
    GUTTER_MID,
    GUTTER_NARROW,
    GUTTER_WIDE,
    MAIN_MIN,
    MIN_HEIGHT,
    MIN_WIDTH,
    SIDEBAR_DEFAULT,
    SIDEBAR_MAX,
    SIDEBAR_MIN,
    SIDEBAR_RAIL,
    SCREEN_SPECS,
    Breakpoint,
    DensityMode,
    DividerPlan,
    LayoutPlan,
    OverlayKind,
    PanePlan,
    ScreenSpec,
    UiState,
)

SECONDARY_MIN = 24

OVERLAY_SIZES: Dict[str, Tuple[int, int, int, int]] = {
    # kind -> (preferred width, max width, preferred height, min height)
    OverlayKind.PALETTE.value: (72, 640, 18, 10),
    OverlayKind.HELP.value: (84, 760, 22, 12),
    OverlayKind.NOTIFICATIONS.value: (64, 560, 18, 10),
    OverlayKind.CONFIRM.value: (60, 480, 11, 8),
    OverlayKind.INPUT.value: (60, 480, 8, 6),
}


def build_too_small_message(cols: int, rows: int) -> str:
    """Resize guidance using an explicit multiplication sign (ASCII source)."""

    times = chr(215)
    return (
        f"Terminal too small ({int(cols)}{times}{int(rows)}). "
        f"Resize to at least {MIN_WIDTH}{times}{MIN_HEIGHT}."
    )


def _clamp(value: int, lower: int, upper: int) -> int:
    if upper < lower:
        return lower
    if value < lower:
        return lower
    if value > upper:
        return upper
    return value


def _overlay_rect(cols: int, rows: int, kind: str) -> Rect:
    pref_w, max_w, pref_h, min_h = OVERLAY_SIZES.get(kind, (60, 480, 14, 8))
    width = min(pref_w, max_w, max(1, cols - 2))
    width = max(min(width, max(1, cols - 2)), min(20, max(1, cols - 2)))
    height = min(pref_h, max(min_h, min(rows - 2, pref_h)))
    height = max(1, min(height, max(1, rows - 2)))
    x = max(0, (cols - width) // 2)
    y = max(0, (rows - height) // 2)
    return Rect(x, y, width, height)


def _empty_rect(x: int = 0, y: int = 0, height: int = 0) -> Rect:
    return Rect(x, y, 0, height)


def plan_layout(
    cols: int,
    rows: int,
    screen: str,
    state: UiState,
    snapshot: object = None,
) -> LayoutPlan:
    """Compute the full layout plan for one frame."""

    cols = max(0, int(cols))
    rows = max(0, int(rows))
    del snapshot  # layout is purely a function of geometry and UI state
    spec: ScreenSpec = SCREEN_SPECS.get(screen) or SCREEN_SPECS["home"]
    breakpoint = Breakpoint.for_size(cols, rows)
    density = DensityMode.parse(state.density)

    if breakpoint is Breakpoint.TOO_SMALL:
        return LayoutPlan(
            cols=cols,
            rows=rows,
            breakpoint=breakpoint,
            density=density,
            regions={},
            panes=(),
            overlays=(),
            overlay_roles=(),
            scrim=Rect(0, 0, cols, rows),
            dividers=(),
            tabs_rect=Rect(0, 0, 0, 0),
            gutter=0,
            too_small=True,
            message=build_too_small_message(cols, rows),
            show_rule=False,
            topbar_rows=0,
            spine_mode=spec.spine_mode,
        )

    regions: Dict[str, Rect] = {}
    panes: List[PanePlan] = []
    dividers: List[DividerPlan] = []

    show_rule = cols >= 72
    topbar_rows = 2 if cols >= 72 else 1
    topbar_height = topbar_rows + (1 if show_rule else 0)
    topbar = Rect(0, 0, cols, topbar_height)
    regions["topbar"] = topbar
    cursor_y = topbar_height

    show_spine = (
        cols >= 80
        and spec.spine_mode != "hidden"
        and (spec.spine_mode == "required" or cols >= 100)
    )
    spine = Rect(0, cursor_y, cols, 1) if show_spine else _empty_rect(0, cursor_y)
    regions["spine"] = spine
    if show_spine:
        cursor_y += 1

    show_crumbs = cols >= 72 and spec.spine_mode != "hidden"
    breadcrumbs = Rect(0, cursor_y, cols, 1) if show_crumbs else _empty_rect(0, cursor_y)
    regions["breadcrumbs"] = breadcrumbs
    if show_crumbs:
        cursor_y += 1

    status = Rect(0, rows - 1, cols, 1)
    hints = Rect(0, rows - 2, cols, 1)
    regions["status"] = status
    regions["hints"] = hints
    body_top = min(cursor_y, max(0, rows - 2))
    body_bottom = max(body_top, rows - 2)

    gutter = GUTTER_WIDE if cols >= 140 else GUTTER_MID if cols >= 80 else GUTTER_NARROW
    body = Rect(
        gutter,
        body_top,
        max(0, cols - 2 * gutter),
        max(0, body_bottom - body_top),
    )
    regions["body"] = body

    # -- sidebar ---------------------------------------------------------
    sidebar_mode = "hidden"
    sidebar_width = 0
    if body.width > 0:
        if breakpoint is Breakpoint.WIDE:
            if state.sidebar_collapsed:
                sidebar_mode = "rail"
                sidebar_width = SIDEBAR_RAIL
            else:
                sidebar_mode = "expanded"
                sidebar_width = _clamp(state.sidebar_width, SIDEBAR_MIN, SIDEBAR_MAX)
        elif breakpoint is Breakpoint.COMFORTABLE:
            if state.sidebar_collapsed:
                sidebar_mode = "rail"
                sidebar_width = SIDEBAR_RAIL
            else:
                sidebar_mode = "expanded"
                sidebar_width = _clamp(state.sidebar_width, SIDEBAR_MIN, 26)
        elif breakpoint is Breakpoint.STANDARD:
            if state.sidebar_collapsed:
                sidebar_mode = "rail"
                sidebar_width = SIDEBAR_RAIL
            else:
                sidebar_mode = "expanded"
                sidebar_width = _clamp(state.sidebar_width, SIDEBAR_MIN, 26)
        elif breakpoint is Breakpoint.COMPACT:
            sidebar_mode = "rail"
            sidebar_width = SIDEBAR_RAIL
        else:
            sidebar_mode = "hidden"
            sidebar_width = 0

    sidebar_rect = _empty_rect(body.x, body.y, body.height)
    if sidebar_mode != "hidden" and sidebar_width > 0:
        max_sidebar = body.width - 1 - MAIN_MIN
        if max_sidebar < SIDEBAR_MIN:
            sidebar_mode = "hidden"
            sidebar_width = 0
        else:
            sidebar_width = min(sidebar_width, max_sidebar)
            sidebar_rect = Rect(body.x, body.y, sidebar_width, body.height)
            divider_rect = Rect(body.x + sidebar_width, body.y, 1, body.height)
            dividers.append(
                DividerPlan(
                    id="sidebar_main",
                    orientation="horizontal",
                    rect=divider_rect,
                    first_pane="sidebar",
                    second_pane="main",
                    default_ratio=SIDEBAR_DEFAULT / max(1, body.width - 1),
                    min_first=SIDEBAR_MIN if sidebar_mode == "expanded" else SIDEBAR_RAIL,
                    max_first=max(
                        SIDEBAR_MIN,
                        min(SIDEBAR_MAX, body.width - 1 - MAIN_MIN),
                    ),
                    collapsible=True,
                    first_extent=sidebar_width,
                )
            )
    regions["sidebar"] = sidebar_rect

    remaining_x = (
        sidebar_rect.right + 1 if sidebar_mode != "hidden" and sidebar_width > 0 else body.x
    )
    remaining_w = max(0, body.right - remaining_x)

    # -- context panel ---------------------------------------------------
    context_mode = "hidden"
    context_rect = _empty_rect(body.x, body.y, body.height)
    desired_context_w = _clamp(state.context_width, CONTEXT_MIN, CONTEXT_MAX)
    main_area = Rect(remaining_x, body.y, remaining_w, body.height)

    if state.context_visible and remaining_w > 0:
        want_dock = breakpoint is Breakpoint.WIDE or (
            breakpoint is Breakpoint.COMFORTABLE and cols >= 110
        )
        if want_dock:
            can_dock_w = remaining_w - 1 - MAIN_MIN
            if can_dock_w >= CONTEXT_MIN:
                context_mode = "docked"
                docked_w = min(desired_context_w, can_dock_w, CONTEXT_MAX)
                context_rect = Rect(
                    body.right - docked_w,
                    body.y,
                    docked_w,
                    body.height,
                )
                divider_rect = Rect(context_rect.x - 1, body.y, 1, body.height)
                main_area = Rect(
                    remaining_x,
                    body.y,
                    max(0, context_rect.x - 1 - remaining_x),
                    body.height,
                )
                dividers.append(
                    DividerPlan(
                        id="main_context",
                        orientation="horizontal",
                        rect=divider_rect,
                        first_pane="main",
                        second_pane="context",
                        default_ratio=0.7,
                        min_first=MAIN_MIN,
                        max_first=max(MAIN_MIN, main_area.width + context_rect.width),
                        collapsible=True,
                        first_extent=main_area.width,
                    )
                )
            else:
                context_mode = "overlay"
        else:
            context_mode = "overlay"

    if context_mode == "overlay":
        if state.context_open:
            drawer_w = min(desired_context_w, max(12, body.width - 4))
            drawer_w = max(1, min(drawer_w, remaining_w if remaining_w > 0 else body.width))
            context_rect = Rect(body.right - drawer_w, body.y, drawer_w, body.height)
        else:
            context_rect = _empty_rect(body.right, body.y, body.height)
    elif context_mode == "hidden":
        context_rect = _empty_rect(body.right, body.y, body.height)

    # -- main / secondary split -----------------------------------------
    has_secondary = bool(spec.secondary_title)
    can_split = (
        has_secondary
        and breakpoint in (Breakpoint.WIDE, Breakpoint.COMFORTABLE)
        and main_area.width >= MAIN_MIN + 1 + SECONDARY_MIN
    )
    secondary_collapsed = True
    secondary_rect = _empty_rect(main_area.x, main_area.y, main_area.height)
    main_full_rect = main_area
    if can_split:
        ratio = max(0.2, min(0.8, float(state.split_ratio or spec.default_split_ratio)))
        config = SplitConfig(
            orientation=Axis.HORIZONTAL,
            ratio=ratio,
            divider_size=1,
            first_min=MAIN_MIN,
            second_min=SECONDARY_MIN,
            collapsible_first=False,
            collapsible_second=True,
        )
        if state.split_collapsed:
            config = config.collapse(SplitSide.SECOND, 0)
        geom = config.geometry(main_area)
        main_full_rect = geom.first
        secondary_rect = geom.second
        secondary_collapsed = geom.second.width == 0
        dividers.append(
            DividerPlan(
                id="main_secondary",
                orientation="horizontal",
                rect=geom.divider,
                first_pane="main",
                second_pane="secondary",
                default_ratio=spec.default_split_ratio,
                min_first=MAIN_MIN,
                max_first=max(MAIN_MIN, geom.available_extent - SECONDARY_MIN),
                collapsible=True,
                first_extent=geom.first.width,
            )
        )
    regions["secondary"] = secondary_rect

    # -- tabs ------------------------------------------------------------
    show_tabs = bool(spec.tabs) and cols >= 80 and main_full_rect.width > 0
    tab_row = 1 if show_tabs and main_full_rect.height >= 3 else 0
    tabs_rect = (
        Rect(main_full_rect.x, main_full_rect.y, main_full_rect.width, 1)
        if tab_row
        else Rect(0, 0, 0, 0)
    )
    regions["tabs"] = tabs_rect

    main_rect = Rect(
        main_full_rect.x,
        main_full_rect.y + tab_row,
        main_full_rect.width,
        max(0, main_full_rect.height - tab_row),
    )
    regions["main"] = main_rect
    regions["context"] = context_rect

    # -- panes -----------------------------------------------------------
    focus_by_screen: Dict[str, Tuple[str, ...]] = {
        "home": ("hero.station", "hero.actions"),
        "retrieval": ("query.composer", "candidates.list", "explain.score"),
        "ingest": ("ingest.queue", "ingest.actions"),
        "index": ("index.health", "index.controls"),
        "settings": ("settings.search", "settings.list"),
    }
    main_focus = focus_by_screen.get(spec.id, ("main.content",))
    if sidebar_mode in ("expanded", "rail"):
        panes.append(
            PanePlan(
                id="sidebar",
                rect=sidebar_rect,
                label="Sidebar",
                region="sidebar",
                min_w=SIDEBAR_MIN,
                min_h=4,
                collapsed=False,
                scrollable=True,
                focus_order=("sidebar.nav",),
                kind="sidebar",
                priority=3,
            )
        )
    panes.append(
        PanePlan(
            id="main",
            rect=main_rect,
            label=spec.primary_title,
            region="main",
            min_w=MAIN_MIN,
            min_h=8,
            collapsed=False,
            scrollable=True,
            focus_order=main_focus,
            kind="main",
            priority=1,
        )
    )
    if has_secondary:
        panes.append(
            PanePlan(
                id="secondary",
                rect=secondary_rect,
                label=spec.secondary_title,
                region="secondary",
                min_w=SECONDARY_MIN,
                min_h=8,
                collapsed=secondary_collapsed,
                scrollable=True,
                focus_order=("secondary.content",),
                kind="secondary",
                priority=2,
            )
        )
    if context_rect.width > 0 and context_rect.height > 0:
        panes.append(
            PanePlan(
                id="context",
                rect=context_rect,
                label=spec.context_title,
                region="context",
                min_w=CONTEXT_MIN if context_mode == "docked" else 12,
                min_h=4,
                collapsed=False,
                scrollable=True,
                focus_order=("context.content",),
                kind="context",
                priority=2,
            )
        )

    # -- modal overlays --------------------------------------------------
    overlay_value = state.overlay.value
    overlay_rects: Tuple[Rect, ...] = ()
    overlay_roles: Tuple[str, ...] = ()
    scrim = Rect(0, 0, 0, 0)
    if state.overlay is not OverlayKind.NONE:
        rect = _overlay_rect(cols, rows, overlay_value)
        overlay_rects = (rect,)
        overlay_roles = (overlay_value,)
        scrim = Rect(0, 0, cols, rows)
        regions["overlay"] = rect

    return LayoutPlan(
        cols=cols,
        rows=rows,
        breakpoint=breakpoint,
        density=density,
        regions=regions,
        panes=tuple(panes),
        overlays=overlay_rects,
        overlay_roles=overlay_roles,
        scrim=scrim,
        dividers=tuple(dividers),
        tabs_rect=tabs_rect,
        gutter=gutter,
        too_small=False,
        message="",
        show_rule=show_rule,
        topbar_rows=topbar_top_rows(cols),
        spine_mode=spec.spine_mode,
        sidebar_mode=sidebar_mode,
        context_mode=context_mode,
        secondary_collapsed=secondary_collapsed,
    )


def topbar_top_rows(cols: int) -> int:
    return 2 if cols >= 72 else 1


def overlay_at(plan: LayoutPlan, x: int, y: int) -> Optional[int]:
    for index, rect in enumerate(plan.overlays):
        if rect.contains(x, y):
            return index
    return None


def divider_at(plan: LayoutPlan, x: int, y: int, tolerance: int = 0) -> Optional[DividerPlan]:
    pad = max(0, int(tolerance))
    for divider in plan.dividers:
        rect = divider.rect
        expanded = Rect(
            rect.x - pad,
            rect.y - pad,
            rect.width + 2 * pad,
            rect.height + 2 * pad,
        )
        if expanded.contains(x, y):
            return divider
    for divider in plan.dividers:
        if divider.rect.contains(x, y):
            return divider
    return None


def divider_by_id(plan: LayoutPlan, divider_id: str) -> Optional[DividerPlan]:
    for divider in plan.dividers:
        if divider.id == divider_id:
            return divider
    return None


def pane_at(plan: LayoutPlan, x: int, y: int) -> Optional[PanePlan]:
    for pane in reversed(plan.panes):
        if pane.collapsed or pane.rect.width <= 0 or pane.rect.height <= 0:
            continue
        if pane.rect.contains(x, y):
            return pane
    return None


def region_at(plan: LayoutPlan, x: int, y: int) -> str:
    """Return the topmost hit region name for a cell, or ``""``."""

    if plan.too_small:
        return "toosmall"
    if plan.overlays:
        if overlay_at(plan, x, y) is not None:
            return "overlay"
        if plan.scrim.contains(x, y):
            return "scrim"
    if divider_at(plan, x, y) is not None:
        return "divider"
    pane = pane_at(plan, x, y)
    if pane is not None:
        return pane.id
    for name in (
        "tabs",
        "topbar",
        "spine",
        "breadcrumbs",
        "sidebar",
        "context",
        "hints",
        "status",
    ):
        rect = plan.regions.get(name)
        if rect is not None and rect.width > 0 and rect.height > 0 and rect.contains(x, y):
            return name
    return ""


def overlay_focusables(plan: LayoutPlan, kind: str, state: Optional[UiState] = None) -> Tuple[str, ...]:
    """Return stable focusable ids inside one overlay, in tab order."""

    if kind == OverlayKind.PALETTE.value:
        return ("palette.input", "palette.list")
    if kind == OverlayKind.HELP.value:
        return ("help.tabs", "help.search", "help.body")
    if kind == OverlayKind.NOTIFICATIONS.value:
        return ("notifications.list", "notifications.clear")
    if kind == OverlayKind.CONFIRM.value:
        return ("confirm.cancel", "confirm.ok")
    if kind == OverlayKind.INPUT.value:
        return ("input.field", "input.submit")
    return ()


__all__ = [
    "OVERLAY_SIZES",
    "build_too_small_message",
    "divider_at",
    "divider_by_id",
    "overlay_at",
    "overlay_focusables",
    "pane_at",
    "plan_layout",
    "region_at",
    "topbar_top_rows",
]
