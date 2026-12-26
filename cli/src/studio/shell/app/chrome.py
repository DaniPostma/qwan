"""Chrome renderers: top bar, retrieval spine, breadcrumbs, tabs, hints,
status bar, toasts, and split dividers.

All geometry comes from the :class:`LayoutPlan`; this module only paints
cells on a :class:`CellCanvas` using semantic token names and glyph names.
"""

from __future__ import annotations

from typing import Any, List, Optional, Sequence, Tuple

from studio.design.tokens.export import terminal_style

from .canvas import CellCanvas, CellStyle, style
from .keymap import (
    KEY_CTRL_ENTER,
    KEY_HELP,
    default_key_hints,
)
from .models import (
    Breakpoint,
    FocusRegion,
    LayoutPlan,
    Notification,
    OverlayKind,
    ScreenSpec,
    Severity,
    StatusState,
    UiState,
)
from .retrieval import (
    Availability,
    RetrievalSnapshot,
    StationSnapshot,
    format_count,
    format_score,
    station_badge,
    station_meta,
)


def _fit(canvas: CellCanvas, text: str, width: int, glyphs: Any) -> str:
    if width <= 0:
        return ""
    return canvas.truncate(text, width, glyphs)


def _theme_tier(state: UiState) -> str:
    if state.no_color or state.color_tier == "mono":
        return "monochrome"
    return str(state.color_tier or "auto")


def _is_running(state: UiState, snapshot: Optional[RetrievalSnapshot]) -> bool:
    if state.query_running or state.status is StatusState.RUNNING:
        return True
    if snapshot is not None and snapshot.project_open:
        ingest = snapshot.station("ingest")
        if ingest.availability is Availability.LOADING:
            return True
    return False


def _put_right_segments(
    canvas: CellCanvas,
    right_x: int,
    y: int,
    segments: Sequence[Tuple[str, CellStyle]],
    min_x: int,
) -> int:
    """Draw segments right-to-left, returning the leftmost x used."""

    remaining_width = max(0, right_x - min_x)
    chosen: List[Tuple[str, CellStyle]] = []
    used = 0
    for index, (text, cell_style) in enumerate(segments):
        width = canvas.text_width(text) + (3 if index > 0 else 0)
        if used + width > remaining_width:
            break
        chosen.append((text, cell_style))
        used += width
    if not chosen:
        return right_x
    cursor = right_x
    for index, (text, cell_style) in enumerate(chosen):
        if index > 0:
            cursor -= 3
            canvas.put(cursor, y, " / ", style("border_subtle", None))
        cursor -= canvas.text_width(text)
        canvas.put(cursor, y, text, cell_style)
    return cursor


def _status_segments(
    state: UiState, snapshot: Optional[RetrievalSnapshot], cols: int
) -> List[Tuple[str, CellStyle]]:
    """Right-side status clusters ordered least to most important.

    The drawing helper consumes from the right, so the final entry
    (``Ctrl-K``) is never dropped while ``theme`` is the first to go.
    """

    segments: List[Tuple[str, CellStyle]] = []
    muted = style("status_muted", "status_bg")
    strong = style("status_fg", "status_bg", ("bold",))
    if cols >= 120:
        segments.append((f"theme {state.theme}", muted))
    if cols >= 100:
        segments.append((f"profile {state.profile or 'local'}", muted))
    if cols >= 96:
        segments.append(("? help", muted))
    mode = "default"
    if state.keymap_mode == "vim":
        mode = "vim " + (state.vim_submode or "normal")
        if state.text_entry:
            mode = "insert"
    if cols >= 72:
        segments.append((f"mode {mode}", strong))
    unread = state.unread_notifications
    if cols >= 60:
        segments.append((f"F8 [{unread}]", strong if unread else muted))
    segments.append(("Ctrl-K", style("accent", "status_bg", ("bold",))))
    return segments


def _station_brief(station: StationSnapshot, mode: str) -> str:
    metrics = station.metrics
    if mode == "full":
        return station.state_word or station.headline
    if mode == "compact":
        label = station_meta(station.id).label
        value: Any
        if station.id == "source":
            value = metrics.get("sources")
        elif station.id == "ingest":
            value = metrics.get("queued")
            if not value and metrics.get("running"):
                value = metrics.get("running")
        elif station.id == "chunk":
            value = metrics.get("chunks")
        elif station.id == "index":
            return f"{label} {station.state_word}"
        elif station.id == "query":
            value = metrics.get("recent")
        elif station.id == "candidates":
            value = metrics.get("count")
        elif station.id == "score":
            value = metrics.get("top_score")
        elif station.id == "rag":
            return f"{label} {station.state_word}"
        else:
            value = metrics.get("stages")
        if value is None:
            return f"{label} {station.state_word}"
        if station.id == "score":
            return f"{label} {format_score(value)}"
        return f"{label} {format_count(value)}"
    # icon mode: one short count/health token
    if station.id == "source":
        value = metrics.get("sources")
        return format_count(value) if value is not None else station.state_word
    if station.id == "ingest":
        failed = metrics.get("failed")
        if isinstance(failed, int) and failed > 0:
            return f"{format_count(failed)}!"
        value = metrics.get("queued")
        if not value:
            value = metrics.get("running")
        return format_count(value) if value is not None else station.state_word
    if station.id == "chunk":
        value = metrics.get("chunks")
        return format_count(value) if value is not None else station.state_word
    if station.id == "index":
        return station.state_word
    if station.id == "query":
        value = metrics.get("recent")
        return format_count(value) if value is not None else station.state_word
    if station.id == "candidates":
        value = metrics.get("count")
        return format_count(value) if value is not None else station.state_word
    if station.id == "score":
        value = metrics.get("top_score")
        return format_score(value) if value is not None else station.state_word
    if station.id == "rag":
        return station.state_word
    value = metrics.get("stages")
    return format_count(value) if value is not None else station.state_word


def _station_style(station: StationSnapshot, active: bool, focused: bool) -> CellStyle:
    if active:
        return style("accent", "surface_raised", ("bold",))
    if focused:
        return style("focus_ring", "surface_raised", ("bold",))
    if station.availability is Availability.ERROR:
        return style("error", None, ("bold",))
    if station.availability is Availability.STALE:
        return style("warning", None, ("bold",))
    if station.availability in (Availability.UNAVAILABLE, Availability.DISABLED):
        return style("text_muted", None, ("dim",))
    return style("status_fg", "status_bg")


def spine_layout(
    plan: LayoutPlan,
    state: UiState,
    snapshot: Optional[RetrievalSnapshot],
    glyphs: Any,
) -> List[Tuple[str, int, int]]:
    """Return ``(station_id, x_start, x_end)`` spans for the visible spine."""

    rect = plan.region("spine")
    if rect.width <= 0 or rect.height <= 0 or snapshot is None:
        return []
    cols = plan.cols
    if cols >= 120:
        mode = "full"
    elif cols >= 100:
        mode = "compact"
    else:
        mode = "icon"
    spans: List[Tuple[str, int, int]] = []
    cursor = rect.x + 1
    right_limit = rect.right - 1
    stations = snapshot.ordered_stations()
    for index, station in enumerate(stations):
        badge = station_badge(station.id, glyphs)
        brief = _station_brief(station, mode)
        if mode == "full":
            text = f"{badge} {station_meta(station.id).label} {station.state_word}"
        elif mode == "compact":
            text = f"{badge} {brief}"
        else:
            text = f"{badge} {brief}"
        chip_w = CellCanvas.text_width(text) + (1 if index > 0 else 0)
        reserved_overflow = 4 if index < len(stations) - 1 else 0
        if cursor + chip_w > right_limit - reserved_overflow:
            break
        if index > 0:
            cursor += 1
        start = cursor
        cursor += CellCanvas.text_width(text)
        spans.append((station.id, start, cursor))
    return spans


def draw_topbar(
    canvas: CellCanvas,
    plan: LayoutPlan,
    state: UiState,
    spec: ScreenSpec,
    glyphs: Any,
) -> None:
    rect = plan.region("topbar")
    if rect.width <= 0 or rect.height <= 0:
        return
    x = rect.x
    y = rect.y
    canvas.fill(rect.x, rect.y, rect.width, rect.height, " ", style("text", "topbar_bg"))
    brand = glyphs.glyph("brand_diamond", "*") + " QWAN"
    brand_style = style("accent", "topbar_bg", ("bold",))
    canvas.put(x + 1, y, brand, brand_style, max_width=max(0, rect.width - 2))
    left_x = x + 1 + canvas.text_width(brand) + 2
    project = state.project_name or "no project"
    right_items: List[Tuple[str, CellStyle]] = []
    clock_text = str(state.clock or "")
    if clock_text:
        right_items.append(
            (glyphs.glyph("clock", "o") + " " + clock_text, style("text", "topbar_bg", ("bold",)))
        )
    commands_focused = (
        state.active_region is FocusRegion.TOPBAR
        or state.overlay is OverlayKind.PALETTE
    )
    command_style = (
        style("focus_ring", "topbar_bg", ("bold",))
        if commands_focused
        else style("text", "topbar_bg")
    )
    publish_cmd = (
        glyphs.glyph("caret_right", ">") + " "
        if plan.cols >= 60
        else ""
    )
    right_items.append((publish_cmd + "[Ctrl-K] Commands", command_style))
    right_start = rect.right - 1
    for index, (text, cell_style) in enumerate(reversed(right_items)):
        width = canvas.text_width(text) + (2 if index > 0 else 0)
        if right_start - width <= left_x + 4:
            break
        right_start -= width
        if index > 0:
            canvas.put(right_start + 1, y, "  ", style("topbar_bg", None))
        canvas.put(right_start + 1, y, text, cell_style)
    title = spec.title
    if rect.height >= 4 or plan.topbar_rows >= 2:
        row1 = y + 1
        parts: List[str] = []
        if state.project_path:
            parts.append(state.project_path)
        if state.model_target:
            parts.append("model " + state.model_target)
        if not parts:
            parts.append("local workspace")
        if plan.cols >= 100:
            parts.append(f"theme {state.theme}")
            parts.append(f"density {state.density}")
        row1_text = " / ".join(parts)
        row1_width = max(0, rect.width - 4)
        canvas.put(
            x + 1,
            row1,
            _fit(canvas, row1_text, row1_width, glyphs),
            style("text_muted", "topbar_bg"),
        )
    left_text = f"{project} / {title}"
    left_width = max(0, right_start - left_x - 1)
    if left_width >= 4:
        canvas.put(
            left_x,
            y,
            _fit(canvas, left_text, left_width, glyphs),
            style("text", "topbar_bg"),
        )
    if plan.show_rule:
        rule_y = y + plan.topbar_rows
        if rule_y < rect.bottom:
            glyph_name = "rule_light"
            rule_style = style("border_subtle", "topbar_bg")
            if (
                _is_running(state, None)
                and _theme_tier(state) == "truecolor"
                and not state.reduced_motion
            ):
                rule_style = style("graph_edge_active", "topbar_bg")
            ch = glyphs.glyph("rule_light", "-")
            canvas.hline(x, rule_y, rect.width, ch, rule_style)


def draw_spine(
    canvas: CellCanvas,
    plan: LayoutPlan,
    state: UiState,
    snapshot: Optional[RetrievalSnapshot],
    glyphs: Any,
) -> None:
    rect = plan.region("spine")
    if rect.width <= 0 or rect.height <= 0:
        return
    base_style = style("status_fg", "status_bg")
    canvas.fill(rect.x, rect.y, rect.width, rect.height, " ", base_style)
    if snapshot is None or not snapshot.project_open:
        text = "No project open - initialize or open a local project to see retrieval stations."
        canvas.put(rect.x + 1, rect.y, canvas.truncate(text, rect.width - 2, glyphs), base_style)
        return
    if snapshot.is_unavailable:
        err = snapshot.error
        code = err.code if err is not None else "E_RETRIEVAL_UNAVAILABLE"
        text = f"{glyphs.glyph('error', 'x')} retrieval unavailable ({code}) - see Doctor"
        canvas.put(
            rect.x + 1,
            rect.y,
            canvas.truncate(text, rect.width - 2, glyphs),
            style("error", "status_bg", ("bold",)),
        )
        return
    spans = spine_layout(plan, state, snapshot, glyphs)
    if not spans:
        return
    cols = plan.cols
    mode = "full" if cols >= 120 else "compact" if cols >= 100 else "icon"
    station_by_id = {item.id: item for item in snapshot.ordered_stations()}
    spine_active = state.active_region is FocusRegion.SPINE or state.focus_target.startswith(
        "spine."
    )
    selected = station_by_id.get(state.station)
    focused_index = state.selected_station_index
    ordered = snapshot.ordered_stations()
    for offset, (station_id, start, end) in enumerate(spans):
        station = station_by_id.get(station_id)
        if station is None:
            continue
        is_selected = False
        if spine_active:
            if 0 <= focused_index < len(ordered):
                is_selected = ordered[focused_index].id == station_id
        else:
            is_selected = selected is not None and selected.id == station_id
        badge = station_badge(station_id, glyphs)
        brief = _station_brief(station, mode)
        if mode == "full":
            text = f"{badge} {station_meta(station_id).label} {station.state_word}"
        else:
            text = f"{badge} {brief}"
        marker = glyphs.glyph("selected_bar", ">") if is_selected else " "
        cell_style = _station_style(station, is_selected, spine_active and is_selected)
        canvas.put(start, rect.y, marker, style("accent", "status_bg", ("bold",)))
        canvas.put(start + 1, rect.y, text, cell_style)
    last_end = spans[-1][2] if spans else rect.x
    hidden = len(ordered) - len(spans)
    if hidden > 0:
        more = f"+{hidden}"
        canvas.put(
            min(rect.right - 1 - canvas.text_width(more), rect.right - 1),
            rect.y,
            more,
            style("text_muted", "status_bg"),
        )
    del last_end


def draw_breadcrumbs(
    canvas: CellCanvas,
    plan: LayoutPlan,
    state: UiState,
    spec: ScreenSpec,
    glyphs: Any,
) -> None:
    rect = plan.region("breadcrumbs")
    if rect.width <= 0 or rect.height <= 0:
        return
    canvas.fill(rect.x, rect.y, rect.width, rect.height, " ", style("text_muted", "background"))
    sep = " " + glyphs.glyph("breadcrumb", ">") + " "
    workspace = "Workspace"
    project = state.project_name or "local"
    model = state.model_target or "no model"
    segments = [workspace, project, model, spec.title]
    def render(parts: Sequence[str]) -> str:
        return sep.join(parts)
    full = render(segments)
    if canvas.text_width(full) > rect.width - 2:
        segments = [segments[0], segments[-1]]
        full = render(segments)
    if canvas.text_width(full) > rect.width - 2:
        segments = [segments[-1]]
        full = render(segments)
    text = canvas.truncate(full, max(1, rect.width - 2), glyphs)
    canvas.put(rect.x + 1, rect.y, text, style("text_muted", "background"))
    if segments:
        title_width = canvas.text_width(segments[-1])
        start = rect.x + 1 + max(0, canvas.text_width(text) - title_width)
        canvas.put(
            start,
            rect.y,
            segments[-1][: max(0, rect.right - 1 - start)],
            style("text", "background", ("bold",)),
        )


def tab_spans(
    plan: LayoutPlan,
    state: UiState,
    spec: ScreenSpec,
    glyphs: Any,
) -> List[Tuple[str, int, int]]:
    rect = plan.tabs_rect
    if rect.width <= 0 or not spec.tabs:
        return []
    active_id = state.active_tab_for(spec.id)
    spans: List[Tuple[str, int, int]] = []
    cursor = rect.x + 1
    right_limit = rect.right - 1
    reserved = 6
    for tab in spec.tabs:
        glyph = glyphs.glyph(tab.glyph_name, "?")
        marker = glyphs.glyph("selected_bar", ">") if tab.id == active_id else " "
        text = f"{marker}{glyph} {tab.label}"
        width = canvas_text_width_for(text)
        if cursor + width > right_limit - reserved:
            break
        spans.append((tab.id, cursor, cursor + width))
        cursor += width + 2
    return spans


def canvas_text_width_for(text: str) -> int:
    from studio.design.glyphs.unicode_width import text_width

    return text_width(text, 1)


def draw_tabs(
    canvas: CellCanvas,
    plan: LayoutPlan,
    state: UiState,
    spec: ScreenSpec,
    glyphs: Any,
) -> None:
    rect = plan.tabs_rect
    if rect.width <= 0 or rect.height <= 0:
        return
    canvas.fill(rect.x, rect.y, rect.width, rect.height, " ", style("text_muted", "background_alt"))
    spans = tab_spans(plan, state, spec, glyphs)
    active_id = state.active_tab_for(spec.id)
    tabs_by_id = {tab.id: tab for tab in spec.tabs}
    focused = state.focus_target.startswith("tabs.")
    for tab_id, start, end in spans:
        tab = tabs_by_id.get(tab_id)
        if tab is None:
            continue
        glyph = glyphs.glyph(tab.glyph_name, "?")
        marker = glyphs.glyph("selected_bar", ">") if tab_id == active_id else " "
        if tab_id == active_id:
            cell_style = style("accent", "background_alt", ("bold",))
            if focused:
                cell_style = style("focus_ring", "background_alt", ("bold", "underline"))
        else:
            cell_style = style("text_muted", "background_alt")
        canvas.put(start, rect.y, f"{marker}{glyph} {tab.label}", cell_style)
    hidden = len(spec.tabs) - len(spans)
    if hidden > 0:
        over = glyphs.glyph("chevron_left", "<") + " " + glyphs.glyph("chevron_right", ">") + f" +{hidden}"
        canvas.put_right(
            rect.right - 1,
            rect.y,
            over,
            style("text_muted", "background_alt"),
            min_x=rect.x,
        )


def draw_hints(
    canvas: CellCanvas,
    plan: LayoutPlan,
    state: UiState,
    spec: ScreenSpec,
    glyphs: Any,
) -> None:
    rect = plan.region("hints")
    if rect.width <= 0 or rect.height <= 0:
        return
    canvas.fill(rect.x, rect.y, rect.width, rect.height, " ", style("text_muted", "surface"))
    hints = default_key_hints(
        spec.id,
        plan.breakpoint,
        overlay=state.overlay.value,
        modal_label=state.modal_confirm_label,
        keymap_mode=state.keymap_mode,
    )
    right_mode = "default"
    if state.keymap_mode == "vim":
        right_mode = "vim " + (state.vim_submode or "normal")
        if state.text_entry:
            right_mode = "insert"
    mode_text = f"[{right_mode}]"
    mode_style = style("accent", "surface", ("bold",))
    right_x = rect.right - 1
    if canvas.text_width(mode_text) + 6 <= rect.width:
        right_x -= canvas.text_width(mode_text)
        canvas.put(right_x, rect.y, mode_text, mode_style)
        right_x -= 2
    cursor = rect.x + 1
    for index, hint in enumerate(hints):
        key_text = hint.key
        label_text = " " + hint.label
        separator = "  " if index > 0 else ""
        needed = canvas.text_width(separator) + canvas.text_width(key_text) + canvas.text_width(label_text)
        if cursor + needed > right_x:
            if index == 0:
                break
            break
        if separator:
            canvas.put(cursor, rect.y, separator, style("text_subtle", "surface"))
            cursor += canvas.text_width(separator)
        canvas.put(cursor, rect.y, key_text, style("accent", "surface", ("bold",)))
        cursor += canvas.text_width(key_text)
        canvas.put(cursor, rect.y, label_text, style("text_muted", "surface"))
        cursor += canvas.text_width(label_text)
    if not hints:
        canvas.put(
            rect.x + 1,
            rect.y,
            canvas.truncate("? help  Ctrl-K commands", rect.width - 2, glyphs),
            style("text_muted", "surface"),
        )


def _status_context(
    state: UiState,
    snapshot: Optional[RetrievalSnapshot],
    cols: int,
) -> str:
    if snapshot is None:
        return ""
    if not snapshot.project_open:
        return "no project open"
    if snapshot.is_unavailable:
        return "retrieval unavailable"
    index = snapshot.station("index")
    if cols < 60:
        kicker = index
        if index.availability in (Availability.ERROR, Availability.UNAVAILABLE):
            kicker = index
        glyph = station_badge(kicker.id, None)
        return f"{glyph} index {kicker.state_word}"
    chunks = index.metrics.get("chunks")
    chunk_text = format_count(chunks) + " chunks" if chunks is not None else "chunks unavailable"
    text = f"index {index.state_word} / {chunk_text}"
    if state.query_running:
        text = "Querying... / cancel with Ctrl-C"
    elif snapshot.recent_queries:
        record = snapshot.recent_queries[0]
        latency = (
            str(record.latency_ms) + " ms"
            if record.latency_ms is not None
            else "latency unavailable"
        )
        text += f" / query {latency}"
    if snapshot.stale_reasons and index.availability is not Availability.STALE:
        text += " / stale"
    return text


def draw_status(
    canvas: CellCanvas,
    plan: LayoutPlan,
    state: UiState,
    spec: ScreenSpec,
    glyphs: Any,
    snapshot: Optional[RetrievalSnapshot] = None,
) -> None:
    rect = plan.region("status")
    if rect.width <= 0 or rect.height <= 0:
        return
    base = style("status_fg", "status_bg")
    canvas.fill(rect.x, rect.y, rect.width, rect.height, " ", base)
    status = state.status
    if state.query_running:
        status = StatusState.RUNNING
    glyph = glyphs.glyph(status.glyph_name, "?")
    state_text = f"{glyph} {status.label}"
    state_style = style(status.token, "status_bg", ("bold",))
    cursor = rect.x + 1
    canvas.put(cursor, rect.y, state_text, state_style)
    cursor += canvas.text_width(state_text)
    context = _status_context(state, snapshot, plan.cols)
    transient = str(state.transient_message or "")
    if transient:
        transient_style = style(
            "error" if state.transient_is_error else "info",
            "status_bg",
            ("bold",) if state.transient_is_error else (),
        )
        candidate = transient
    else:
        transient_style = style("status_muted", "status_bg")
        candidate = context
    if candidate and cursor + 3 < rect.right:
        canvas.put(cursor, rect.y, " / ", style("status_muted", "status_bg"))
        cursor += 3
        avail = max(0, rect.right - cursor - 1)
        canvas.put(cursor, rect.y, canvas.truncate(candidate, avail, glyphs), transient_style)
    segments = _status_segments(state, snapshot, plan.cols)
    _put_right_segments(
        canvas,
        rect.right - 1,
        rect.y,
        segments,
        cursor + 2,
    )


def draw_toasts(
    canvas: CellCanvas,
    plan: LayoutPlan,
    state: UiState,
    glyphs: Any,
) -> None:
    if plan.too_small or not state.toasts:
        return
    hints = plan.region("hints")
    bottom_y = hints.y - 1
    if bottom_y <= plan.region("topbar").bottom:
        return
    width = min(48, max(12, plan.cols - 4))
    newest_first = list(reversed(state.toasts[-4:]))
    for index, toast in enumerate(newest_first):
        y = bottom_y - index
        if y < 0:
            break
        x = plan.cols - width - 1 if plan.cols > width + 2 else 0
        bg = "elevated" if toast.severity is not Severity.ERROR else "error_soft"
        cell_style = style(
            toast.severity.token,
            bg,
            ("bold",) if toast.severity in (Severity.ERROR, Severity.WARNING) else (),
        )
        canvas.fill(x, y, width, 1, " ", cell_style)
        glyph = glyphs.glyph(toast.severity.glyph_name, "?")
        prefix = glyph + " "
        message = toast.message
        if toast.code:
            message = f"error[{toast.code}] {message}"
        if toast.sticky:
            message += " (sticky)"
        text = prefix + message
        canvas.put(
            x + 1,
            y,
            canvas.truncate(text, max(1, width - 2), glyphs),
            cell_style,
        )


def draw_dividers(
    canvas: CellCanvas,
    plan: LayoutPlan,
    state: UiState,
    glyphs: Any,
) -> None:
    for divider in plan.dividers:
        rect = divider.rect
        if rect.width <= 0 or rect.height <= 0:
            continue
        focused = state.focus_target == "divider." + divider.id or (
            state.active_region is FocusRegion.OVERLAY and state.focus_target.startswith("divider.")
        )
        hovered = state.hover_target in ("divider." + divider.id, divider.id)
        dragging = state.dragging_divider == divider.id
        if focused:
            cell_style = style("focus_ring", "background", ("bold", "underline"))
        elif dragging:
            cell_style = style("accent", "background", ("reverse",))
        elif hovered:
            cell_style = style("accent", "background", ("bold",))
        else:
            cell_style = style("border_subtle", "background")
        if divider.orientation == "horizontal":
            ch = glyphs.glyph("box_v", "|")
            canvas.vline(rect.x, rect.y, rect.height, ch, cell_style)
        else:
            ch = glyphs.glyph("box_h", "-")
            canvas.hline(rect.x, rect.y, rect.width, ch, cell_style)


__all__ = [
    "draw_breadcrumbs",
    "draw_dividers",
    "draw_hints",
    "draw_spine",
    "draw_status",
    "draw_tabs",
    "draw_toasts",
    "draw_topbar",
    "spine_layout",
    "tab_spans",
]
