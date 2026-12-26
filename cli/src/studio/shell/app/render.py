"""Top-level frame renderer for the Run 4 Studio shell.

The renderer composes chrome, panes, overlays, toasts, and a deterministic
demo stamp onto one :class:`CellCanvas`.  Each pane is isolated behind an
error boundary so a single failing panel degrades to an inline ErrorPanel
while the rest of the shell stays interactive.  Plain and Rich adapters
share the exact same canvas; the Rich adapter imports Rich lazily.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, List, Optional, Sequence, Tuple

from studio.design.glyphs.glyphset import GlyphSet

from .canvas import CellCanvas, CellStyle, style
from .chrome import (
    draw_breadcrumbs,
    draw_dividers,
    draw_hints,
    draw_spine,
    draw_status,
    draw_tabs,
    draw_toasts,
    draw_topbar,
)
from .layout import plan_layout
from .models import (
    Breakpoint,
    FocusRegion,
    LayoutPlan,
    SCREEN_SPECS,
    ScreenSpec,
    StatusState,
    UiState,
)
from .overlays import draw_overlay, overlay_summary
from .retrieval import RetrievalSnapshot, station_badge
from .screens import draw_context, draw_main, draw_secondary, draw_sidebar

LOGGER = logging.getLogger("studio.shell.app.render")

_DEMO_STAMP = "DEMO DATA"


@dataclass(frozen=True)
class RenderResult:
    """Canvas plus the layout plan used to paint it and any pane errors."""

    canvas: CellCanvas
    plan: LayoutPlan
    errors: Tuple[str, ...] = ()


def make_glyphs(
    state: UiState,
    *,
    environ: Optional[dict[str, str]] = None,
) -> GlyphSet:
    """Return the deterministic glyph set for the session state."""

    if getattr(state, "ascii_mode", False):
        return GlyphSet(mode="ascii", environ=environ)
    return GlyphSet(mode="unicode", environ=environ)


def _fit(canvas: CellCanvas, text: str, width: int, glyphs: Any) -> str:
    if width <= 0:
        return ""
    return canvas.truncate(text, width, glyphs)


def _error_panel(
    canvas: CellCanvas,
    rect: Any,
    component_id: str,
    exc: BaseException,
    glyphs: Any,
) -> None:
    from studio.design.layout.geometry import Rect

    if not isinstance(rect, Rect):
        rect = Rect(0, 0, 0, 0)
    if rect.width <= 0 or rect.height <= 0:
        return
    canvas.fill(
        rect.x,
        rect.y,
        rect.width,
        rect.height,
        " ",
        style("text", "background"),
    )
    detail = type(exc).__name__
    message = str(exc).strip().splitlines()[0] if str(exc).strip() else ""
    if message:
        detail += ": " + message
    error_glyph = glyphs.glyph("error", "x")
    x = rect.x + 1
    width = max(1, rect.width - 2)
    y = rect.y
    head = (
        error_glyph
        + " error[E_RENDER_PANE] "
        + component_id
        + " failed to render"
    )
    canvas.put(
        x,
        y,
        _fit(canvas, head, width, glyphs),
        style("error", "background", ("bold",)),
    )
    y += 1
    for piece in canvas.wrap(detail, width, glyphs):
        if y >= rect.bottom - 1:
            break
        canvas.put(
            x,
            y,
            _fit(canvas, piece, width, glyphs),
            style("text_muted", "background"),
        )
        y += 1
    if y < rect.bottom:
        canvas.put(
            x,
            y,
            "  ".join("[" + item + "]" for item in ("Retry", "Copy details")),
            style("accent", "background", ("bold",)),
        )


def _paint_pane(
    name: str,
    drawer: Any,
    canvas: CellCanvas,
    plan: LayoutPlan,
    state: UiState,
    snapshot: RetrievalSnapshot,
    glyphs: Any,
    errors: List[str],
) -> None:
    try:
        drawer(canvas, plan, state, snapshot, glyphs)
    except Exception as exc:  # pane boundary containment
        LOGGER.warning("pane render failed: %s (%s)", name, exc)
        errors.append(name)
        pane = plan.pane(name)
        rect = pane.rect if pane is not None else plan.region(name)
        if rect.width <= 0 or rect.height <= 0:
            rect = plan.region("main")
        _error_panel(canvas, rect, name, exc, glyphs)


def _paint_chrome(
    name: str,
    painter: Any,
    canvas: CellCanvas,
    plan: LayoutPlan,
    state: UiState,
    spec: ScreenSpec,
    snapshot: RetrievalSnapshot,
    glyphs: Any,
    errors: List[str],
) -> None:
    try:
        painter()
    except Exception as exc:  # chrome containment keeps panes visible
        LOGGER.warning("chrome render failed: %s (%s)", name, exc)
        errors.append("chrome." + name)
        rect = plan.region(name)
        if name == "tabs":
            rect = plan.tabs_rect
        _error_panel(canvas, rect, "chrome." + name, exc, glyphs)


def _clear_row(canvas: CellCanvas, x: int, y: int, width: int) -> bool:
    if y < 0 or y >= canvas.height:
        return False
    for col in range(x, x + width):
        if col < 0 or col >= canvas.width:
            return False
        if canvas.cell(col, y).ch not in ("", " "):
            return False
    return True


def _stamp_demo(
    canvas: CellCanvas,
    plan: LayoutPlan,
    snapshot: RetrievalSnapshot,
) -> None:
    if not snapshot.demo or plan.too_small:
        return
    width = len(_DEMO_STAMP)
    candidates: List[Tuple[Any, str]] = []
    crumbs = plan.region("breadcrumbs")
    if crumbs.width >= width + 2 and crumbs.height > 0:
        candidates.append((crumbs, "background"))
    for pane_id in ("main", "secondary", "context", "sidebar"):
        pane = plan.pane(pane_id)
        rect = pane.rect if pane is not None else plan.region(pane_id)
        if rect.width >= width + 2 and rect.height > 0:
            candidates.append((rect, "background"))
    for rect, background in candidates:
        x = rect.right - width - 1
        if x < rect.x:
            continue
        if _clear_row(canvas, x, rect.y, width):
            canvas.put(
                x,
                rect.y,
                _DEMO_STAMP,
                style("warning", background, ("bold",)),
            )
            return


def render_shell(
    cols: int,
    rows: int,
    state: UiState,
    snapshot: Optional[RetrievalSnapshot] = None,
    *,
    glyphs: Optional[Any] = None,
    environ: Optional[dict[str, str]] = None,
) -> RenderResult:
    """Render one complete shell frame and return canvas, plan, and errors."""

    if snapshot is None:
        snapshot = RetrievalSnapshot.empty_placeholder() if hasattr(
            RetrievalSnapshot, "empty_placeholder"
        ) else _fallback_snapshot()
    if glyphs is None:
        glyphs = make_glyphs(state, environ=environ)
    cols = max(0, int(cols))
    rows = max(0, int(rows))
    spec = SCREEN_SPECS.get(state.screen) or SCREEN_SPECS["home"]
    plan = plan_layout(cols, rows, spec.id, state, snapshot)
    canvas = CellCanvas(cols, rows)
    errors: List[str] = []

    if plan.too_small:
        canvas.fill(
            0,
            0,
            cols,
            rows,
            " ",
            style("text_muted", "background"),
        )
        message = plan.message or "Terminal too small"
        lines = canvas.wrap(message, max(8, cols - 2), glyphs) or [message]
        start_y = max(0, (rows - len(lines)) // 2)
        for offset, line in enumerate(lines):
            canvas.put_centered(
                0,
                start_y + offset,
                cols,
                _fit(canvas, line, max(1, cols), glyphs),
                style("warning", "background", ("bold",)),
            )
        return RenderResult(canvas=canvas, plan=plan, errors=())

    _paint_chrome(
        "topbar",
        lambda: draw_topbar(canvas, plan, state, spec, glyphs),
        canvas,
        plan,
        state,
        spec,
        snapshot,
        glyphs,
        errors,
    )
    _paint_chrome(
        "spine",
        lambda: draw_spine(canvas, plan, state, snapshot, glyphs),
        canvas,
        plan,
        state,
        spec,
        snapshot,
        glyphs,
        errors,
    )
    _paint_chrome(
        "breadcrumbs",
        lambda: draw_breadcrumbs(canvas, plan, state, spec, glyphs),
        canvas,
        plan,
        state,
        spec,
        snapshot,
        glyphs,
        errors,
    )
    _paint_pane(
        "sidebar",
        draw_sidebar,
        canvas,
        plan,
        state,
        snapshot,
        glyphs,
        errors,
    )
    _paint_pane(
        "main",
        draw_main,
        canvas,
        plan,
        state,
        snapshot,
        glyphs,
        errors,
    )
    _paint_pane(
        "secondary",
        draw_secondary,
        canvas,
        plan,
        state,
        snapshot,
        glyphs,
        errors,
    )
    _paint_pane(
        "context",
        draw_context,
        canvas,
        plan,
        state,
        snapshot,
        glyphs,
        errors,
    )
    _paint_chrome(
        "tabs",
        lambda: draw_tabs(canvas, plan, state, spec, glyphs),
        canvas,
        plan,
        state,
        spec,
        snapshot,
        glyphs,
        errors,
    )
    _paint_chrome(
        "hints",
        lambda: draw_hints(canvas, plan, state, spec, glyphs),
        canvas,
        plan,
        state,
        spec,
        snapshot,
        glyphs,
        errors,
    )
    _paint_chrome(
        "status",
        lambda: draw_status(canvas, plan, state, spec, glyphs, snapshot),
        canvas,
        plan,
        state,
        spec,
        snapshot,
        glyphs,
        errors,
    )
    _paint_chrome(
        "dividers",
        lambda: draw_dividers(canvas, plan, state, glyphs),
        canvas,
        plan,
        state,
        spec,
        snapshot,
        glyphs,
        errors,
    )
    _stamp_demo(canvas, plan, snapshot)
    try:
        draw_toasts(canvas, plan, state, glyphs)
    except Exception as exc:
        LOGGER.warning("toast render failed: %s", exc)
        errors.append("toasts")
    try:
        draw_overlay(canvas, plan, state, glyphs)
    except Exception as exc:
        LOGGER.warning("overlay render failed: %s", exc)
        errors.append("overlay")
        if plan.overlays:
            _error_panel(canvas, plan.overlays[0], "overlay", exc, glyphs)
    return RenderResult(canvas=canvas, plan=plan, errors=tuple(errors))


def _fallback_snapshot() -> RetrievalSnapshot:
    from .retrieval import default_snapshot

    return default_snapshot(demo=True)


def render_canvas(
    cols: int,
    rows: int,
    state: UiState,
    snapshot: Optional[RetrievalSnapshot] = None,
    *,
    glyphs: Optional[Any] = None,
    environ: Optional[dict[str, str]] = None,
) -> CellCanvas:
    """Render one frame and return only the :class:`CellCanvas`."""

    return render_shell(
        cols,
        rows,
        state,
        snapshot,
        glyphs=glyphs,
        environ=environ,
    ).canvas


def _linear_lines(
    state: UiState,
    snapshot: RetrievalSnapshot,
    cols: int,
) -> List[str]:
    spec = SCREEN_SPECS.get(state.screen) or SCREEN_SPECS["home"]
    width = max(24, int(cols) - 2)
    lines: List[str] = []
    header = "QWAN Studio / " + spec.title
    if snapshot.demo:
        header += " / " + _DEMO_STAMP
    lines.append(header)
    lines.append("Route: " + spec.id + " | Station: " + state.station)
    if state.project_name:
        lines.append(
            "Project: "
            + state.project_name
            + (" at " + state.project_path if state.project_path else "")
        )
    else:
        lines.append("Project: none open")
    lines.append(
        "Status: "
        + (StatusState.RUNNING.label if state.query_running else state.status.label)
        + " | Clock: "
        + str(state.clock or "")
        + " | Theme: "
        + state.theme
        + " | Density: "
        + state.density
    )
    if state.screen_reader_mode:
        lines.append("Mode: screen reader linear list")
    lines.append("")
    lines.append("Summary:")
    for piece in _wrap_plain(spec.summary, width):
        lines.append("  " + piece)
    lines.append("")
    lines.append("Retrieval network:")
    for piece in _wrap_plain(snapshot.accessible_summary(), width):
        lines.append("  " + piece)
    lines.append("Stations:")
    focused_station = state.station
    for station in snapshot.ordered_stations():
        badge = station_badge(station.id, None)
        marker = "> " if station.id == focused_station else "  "
        text = marker + badge + " " + station.derived_aria_label()
        for index, piece in enumerate(_wrap_plain(text, width)):
            lines.append(("  " if index else "") + piece)
    lines.append("")
    if snapshot.recent_queries:
        record = snapshot.recent_queries[0]
        lines.append("Latest query:")
        for piece in _wrap_plain(record.accessible_summary(), width):
            lines.append("  " + piece)
    else:
        lines.append("Latest query: none yet")
    if state.overlay.value != "none":
        summary = overlay_summary(state)
        if summary:
            lines.append("")
            lines.append("Overlay: " + summary)
    actions = snapshot.primary_actions
    if actions:
        lines.append("")
        lines.append("Primary actions: " + "  ".join("[" + item.label + "]" for item in actions))
    if snapshot.recommendations:
        lines.append(
            "Recommended: "
            + "  ".join("[" + item.label + "]" for item in snapshot.recommendations)
        )
    lines.append("")
    lines.append(
        "Hints: ? help  Ctrl-K commands  Tab focus  F1 help  F2 theme  "
        "Ctrl-Y density  Ctrl-B sidebar  Ctrl-\\ context  F8 notifications  Ctrl-Q quit"
    )
    return lines


def _wrap_plain(text: str, width: int) -> List[str]:
    words = str(text or "").split()
    if not words:
        return [""]
    width = max(8, int(width))
    out: List[str] = []
    current = ""
    for word in words:
        candidate = word if not current else current + " " + word
        if len(candidate) <= width:
            current = candidate
        else:
            if current:
                out.append(current)
            current = word
    if current:
        out.append(current)
    return out


def render_accessible_linear(
    state: UiState,
    snapshot: Optional[RetrievalSnapshot] = None,
    *,
    cols: int = 80,
) -> str:
    """Accessible linear representation used by screen-reader and plain modes."""

    if snapshot is None:
        snapshot = _fallback_snapshot()
    return "\n".join(_linear_lines(state, snapshot, cols))


def render_plain(
    cols: int,
    rows: int,
    state: UiState,
    snapshot: Optional[RetrievalSnapshot] = None,
    *,
    glyphs: Optional[Any] = None,
    linear: Optional[bool] = None,
    environ: Optional[dict[str, str]] = None,
) -> str:
    """Return deterministic plain text for a frame (no ANSI escapes)."""

    if snapshot is None:
        snapshot = _fallback_snapshot()
    if linear is None:
        linear = bool(state.screen_reader_mode)
    if linear:
        return render_accessible_linear(state, snapshot, cols=cols)
    canvas = render_canvas(
        cols,
        rows,
        state,
        snapshot,
        glyphs=glyphs,
        environ=environ,
    )
    return canvas.to_plain()


def resolve_theme_for_state(state: UiState) -> Any:
    """Build the design :class:`Theme` for the current session state."""

    from studio.design.tokens.scales import Density
    from studio.design.tokens.themes import get_theme

    density = Density.parse("compact" if state.density in ("compact", "dense") else "comfortable")
    tier: Optional[str] = None
    if state.no_color or state.color_tier in ("mono", "monochrome", "none", "no-color"):
        tier = "monochrome"
    elif state.color_tier in ("16", "ansi16", "256", "ansi256", "truecolor", "24bit"):
        tier = state.color_tier
    return get_theme(state.theme, density, tier)


def render_rich(
    cols: int,
    rows: int,
    state: UiState,
    snapshot: Optional[RetrievalSnapshot] = None,
    *,
    glyphs: Optional[Any] = None,
    theme: Optional[Any] = None,
    tier: Optional[Any] = None,
    environ: Optional[dict[str, str]] = None,
) -> Any:
    """Return a Rich ``Text`` renderable; imports Rich lazily."""

    if snapshot is None:
        snapshot = _fallback_snapshot()
    canvas = render_canvas(
        cols,
        rows,
        state,
        snapshot,
        glyphs=glyphs,
        environ=environ,
    )
    if theme is None:
        theme = resolve_theme_for_state(state)
    effective_tier = tier
    if effective_tier is None:
        effective_tier = getattr(theme, "effective_tier", None)
    if hasattr(effective_tier, "value"):
        effective_tier = effective_tier.value
    return canvas.to_rich(theme, effective_tier)


def render_summary_text(
    cols: int,
    rows: int,
    state: UiState,
    snapshot: Optional[RetrievalSnapshot] = None,
) -> str:
    """One-line accessible status summary for headers and test fixtures."""

    if snapshot is None:
        snapshot = _fallback_snapshot()
    spec = SCREEN_SPECS.get(state.screen) or SCREEN_SPECS["home"]
    parts = ["QWAN Studio", spec.title, "screen " + spec.id]
    if snapshot.demo:
        parts.append(_DEMO_STAMP)
    parts.append("station " + state.station)
    if state.overlay.value != "none":
        parts.append(overlay_summary(state) or ("overlay " + state.overlay.value))
    return " / ".join(part for part in parts if part)


__all__ = [
    "RenderResult",
    "make_glyphs",
    "render_accessible_linear",
    "render_canvas",
    "render_plain",
    "render_rich",
    "render_shell",
    "render_summary_text",
    "resolve_theme_for_state",
]
