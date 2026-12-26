"""Screen renderers for the Run 4 Studio app shell.

Every renderer paints inside rectangles supplied by :class:`LayoutPlan`.
Content is derived from :class:`RetrievalSnapshot` and deterministic local
fixtures; no wall clock, network, or optional UI dependency is touched.
"""

from __future__ import annotations

from typing import Any, List, Optional, Sequence, Tuple

from studio.design.layout.geometry import Rect

from .canvas import CellCanvas, CellStyle, style
from .models import (
    CANONICAL_ROUTES,
    SCREEN_SPECS,
    FocusRegion,
    LayoutPlan,
    OverlayKind,
    ScreenSpec,
    UiState,
)
from .retrieval import (
    STATION_ORDER,
    Availability,
    Candidate,
    QueryRecord,
    RetrievalSnapshot,
    StationSnapshot,
    format_age,
    format_count,
    format_score,
    station_badge,
    station_meta,
)

Line = Tuple[str, CellStyle]


def _fit(canvas: CellCanvas, text: str, width: int, glyphs: Any) -> str:
    if width <= 0:
        return ""
    return canvas.truncate(text, width, glyphs)


def _put(
    canvas: CellCanvas,
    rect: Rect,
    x: int,
    y: int,
    text: str,
    cell_style: CellStyle,
    glyphs: Any,
) -> int:
    if y < rect.y or y >= rect.bottom:
        return 0
    if x < rect.x or x >= rect.right:
        return 0
    limit = rect.right - x
    if limit <= 0:
        return 0
    clipped = _fit(canvas, text, limit, glyphs)
    return canvas.put(x, y, clipped, cell_style)


def _fill_rect(canvas: CellCanvas, rect: Rect, cell_style: CellStyle) -> None:
    if rect.width <= 0 or rect.height <= 0:
        return
    canvas.fill(rect.x, rect.y, rect.width, rect.height, " ", cell_style)


def _pane_title(
    canvas: CellCanvas,
    rect: Rect,
    title: str,
    state: UiState,
    target: str,
    glyphs: Any,
) -> int:
    """Draw the pane header and return the first content row."""

    base = style("text_muted", "surface")
    canvas.fill(rect.x, rect.y, rect.width, 1, " ", base)
    focused = state.focus_target == target or state.focus_target.startswith(target + ".")
    marker = glyphs.glyph("selected_bar", ">") if focused else " "
    title_style = (
        style("focus_ring", "surface", ("bold", "underline"))
        if focused
        else style("text", "surface", ("bold",))
    )
    canvas.put(rect.x, rect.y, marker, style("accent", "surface", ("bold",)))
    canvas.put(
        rect.x + 1,
        rect.y,
        _fit(canvas, title, max(0, rect.width - 2), glyphs),
        title_style,
    )
    return rect.y + 1


def _scroll_lines(
    canvas: CellCanvas,
    rect: Rect,
    pane_id: str,
    lines: Sequence[Line],
    state: UiState,
    glyphs: Any,
) -> int:
    """Draw scrollable content inside ``rect`` and return visible row count."""

    if rect.width <= 0 or rect.height <= 0:
        return 0
    base = style("text", "background")
    canvas.fill(rect.x, rect.y, rect.width, rect.height, " ", base)
    offset = state.pane_scroll(pane_id)[1]
    if offset >= len(lines):
        offset = max(0, len(lines) - rect.height)
    visible = lines[offset : offset + rect.height]
    width = rect.width - (1 if len(lines) > rect.height else 0)
    for row_index, (text, cell_style) in enumerate(visible):
        y = rect.y + row_index
        if y >= rect.bottom:
            break
        clipped = _fit(canvas, text, width, glyphs)
        canvas.put(rect.x, y, clipped, cell_style)
    if len(lines) > rect.height:
        track_x = rect.right - 1
        track_style = style("scrollbar_track", "background")
        thumb_style = style("scrollbar_thumb", "background", ("bold",))
        canvas.vline(track_x, rect.y, rect.height, glyphs.glyph("box_v", "|"), track_style)
        thumb_height = max(1, (rect.height * rect.height) // max(1, len(lines)))
        max_offset = max(1, len(lines) - rect.height)
        thumb_y = rect.y + (offset * max(0, rect.height - thumb_height)) // max_offset
        canvas.vline(
            track_x,
            thumb_y,
            thumb_height,
            glyphs.glyph("chart_block_full", "#"),
            thumb_style,
        )
    return len(visible)


def _bar(value: Optional[float], width: int, glyphs: Any, *, signed: bool = False) -> str:
    if value is None:
        return "-" * max(0, width)
    number = float(value)
    if signed:
        fraction = max(0.0, min(1.0, (number + 0.5)))
    else:
        fraction = max(0.0, min(1.0, number))
    full = max(0, min(width, int(round(fraction * width))))
    fill = glyphs.glyph("chart_block_full", "#")
    empty = "-" if getattr(glyphs, "ascii_mode", False) else glyphs.glyph("chart_gauge_empty", ".")
    return "[" + fill * full + empty * (width - full) + "]"


def _station_metric(station: StationSnapshot) -> str:
    metrics = station.metrics
    pieces: List[str] = []
    if station.id == "source":
        if metrics.get("sources") is not None:
            pieces.append(format_count(metrics.get("sources")) + " sources")
        if metrics.get("changed") is not None and metrics.get("changed"):
            pieces.append(format_count(metrics.get("changed")) + " changed")
    elif station.id == "ingest":
        for key in ("running", "queued", "failed"):
            value = metrics.get(key)
            if value is not None and value:
                pieces.append(format_count(value) + " " + key)
    elif station.id == "chunk":
        if metrics.get("chunks") is not None:
            pieces.append(format_count(metrics.get("chunks")) + " chunks")
    elif station.id == "index":
        if metrics.get("chunks") is not None:
            pieces.append(format_count(metrics.get("chunks")) + " chunks")
        if station.age_s is not None:
            pieces.append("built " + format_age(station.age_s))
        elif metrics.get("model"):
            pieces.append(str(metrics.get("model")))
    elif station.id == "query":
        if metrics.get("recent") is not None:
            pieces.append(format_count(metrics.get("recent")) + " recent")
        if metrics.get("latency_ms") is not None:
            pieces.append(str(metrics.get("latency_ms")) + " ms")
    elif station.id == "candidates":
        if metrics.get("count") is not None:
            pieces.append(format_count(metrics.get("count")) + " candidates")
        if metrics.get("top_score") is not None:
            pieces.append("top " + format_score(metrics.get("top_score")))
    elif station.id == "score":
        mode = metrics.get("mode")
        if mode:
            pieces.append(str(mode))
        if metrics.get("top_score") is not None:
            pieces.append(format_score(metrics.get("top_score")))
    elif station.id == "rag":
        if metrics.get("citations") is not None:
            pieces.append(format_count(metrics.get("citations")) + " citations")
        if metrics.get("generator"):
            pieces.append(str(metrics.get("generator")))
    elif station.id == "explain":
        if metrics.get("stages") is not None:
            pieces.append(format_count(metrics.get("stages")) + " stages")
        if metrics.get("total_ms") is not None:
            pieces.append(str(metrics.get("total_ms")) + " ms")
    if not pieces:
        if station.availability in (
            Availability.EMPTY,
            Availability.DISABLED,
            Availability.UNAVAILABLE,
            Availability.ERROR,
        ):
            pieces.append(station.state_word)
        elif metrics:
            for key in ("sources", "chunks", "count", "recent", "stages"):
                if metrics.get(key) is not None:
                    pieces.append(format_count(metrics.get(key)))
                    break
        if not pieces:
            pieces.append(station.state_word or station.availability.label)
    return " / ".join(pieces[:2])


def _snapshot_line(snapshot: RetrievalSnapshot) -> str:
    if not snapshot.project_open:
        return "No project open"
    if snapshot.is_unavailable:
        err = snapshot.error
        code = err.code if err is not None else "E_RETRIEVAL_UNAVAILABLE"
        return "Retrieval unavailable (" + code + ")"
    index = snapshot.station("index")
    chunks = index.metric("chunks", snapshot.station("chunk").metric("chunks"))
    docs = index.metric("documents", snapshot.station("chunk").metric("documents"))
    bits: List[str] = []
    if chunks is not None:
        bits.append(format_count(chunks) + " chunks")
    if docs is not None:
        bits.append(format_count(docs) + " docs")
    if snapshot.is_stale:
        bits.append("stale")
    if snapshot.demo:
        bits.append("DEMO DATA")
    return " / ".join(bits) if bits else index.state_word


def _demo_stamp(
    canvas: CellCanvas,
    rect: Rect,
    snapshot: RetrievalSnapshot,
    glyphs: Any,
    *,
    y: Optional[int] = None,
) -> None:
    if not snapshot.demo:
        return
    text = "DEMO DATA"
    st = style("warning", "warning_soft", ("bold",))
    row = rect.y if y is None else y
    x = rect.right - len(text) - 1
    if x < rect.x:
        return
    canvas.put(x, row, text, st)


def _focus_style(focused: bool, selected: bool = False) -> CellStyle:
    if focused:
        return style("focus_ring", "selection_bg", ("bold", "underline"))
    if selected:
        return style("accent", "surface_raised", ("bold",))
    return style("text", "background")


def _action_line(actions: Sequence[Any], glyphs: Any) -> str:
    parts: List[str] = []
    for action in actions:
        key = getattr(action, "key", "")
        label = getattr(action, "label", str(action))
        if key:
            parts.append("[" + label + " (" + key + ")]")
        else:
            parts.append("[" + label + "]")
    return "  ".join(parts)


def _empty_panel(
    canvas: CellCanvas,
    rect: Rect,
    title: str,
    guidance: str,
    action: str,
    state: UiState,
    glyphs: Any,
    *,
    glyph_name: str = "queued",
    focus: bool = False,
) -> None:
    canvas.fill(rect.x, rect.y, rect.width, rect.height, " ", style("text", "background"))
    if rect.height < 3 or rect.width < 8:
        _put(
            canvas,
            rect,
            rect.x,
            rect.y,
            title,
            style("text", "background", ("bold",)),
            glyphs,
        )
        return
    width = min(rect.width - 2, 64)
    y = rect.y + max(1, min(2, (rect.height - 4) // 2))
    glyph = glyphs.glyph(glyph_name, "o")
    canvas.put_centered(rect.x, y, rect.width, glyph, style("text_muted", "background"))
    y += 2
    title_style = style("focus_ring" if focus else "text", "background", ("bold",))
    canvas.put_centered(
        rect.x,
        y,
        rect.width,
        _fit(canvas, title, width, glyphs),
        title_style,
    )
    y += 1
    for line in canvas.wrap(guidance, width, glyphs):
        if y >= rect.bottom:
            break
        canvas.put_centered(rect.x, y, rect.width, line, style("text_muted", "background"))
        y += 1
    if action and y < rect.bottom:
        y += 1
        action_text = "[ " + action + " ]"
        action_style = (
            style("focus_ring", "selection_bg", ("bold", "underline"))
            if focus
            else style("accent", "background", ("bold",))
        )
        canvas.put_centered(
            rect.x,
            y,
            rect.width,
            _fit(canvas, action_text, width, glyphs),
            action_style,
        )


def _error_panel(
    canvas: CellCanvas,
    rect: Rect,
    code: str,
    headline: str,
    detail: str,
    hint: str,
    state: UiState,
    glyphs: Any,
    *,
    retryable: bool = False,
) -> None:
    canvas.fill(rect.x, rect.y, rect.width, rect.height, " ", style("text", "background"))
    x = rect.x + 1
    y = rect.y
    width = max(1, rect.width - 2)
    error_glyph = glyphs.glyph("error", "x")
    head = error_glyph + " error[" + code + "] " + headline
    _put(canvas, rect, x, y, head, style("error", "background", ("bold",)), glyphs)
    y += 1
    for paragraph in (detail, hint):
        if not paragraph:
            continue
        for line in canvas.wrap(paragraph, width, glyphs):
            if y >= rect.bottom - 1:
                break
            _put(canvas, rect, x, y, line, style("text_muted", "background"), glyphs)
            y += 1
        if y >= rect.bottom - 1:
            break
    actions = ["Copy details", "Open logs"]
    if retryable:
        actions.insert(0, "Retry")
    if y < rect.bottom:
        _put(
            canvas,
            rect,
            x,
            y,
            "  ".join("[" + item + "]" for item in actions),
            style("accent", "background", ("bold",)),
            glyphs,
        )


def _station_label(station: StationSnapshot, glyphs: Any) -> str:
    return station_badge(station.id, glyphs) + " " + station_meta(station.id).label


def _render_hero(
    canvas: CellCanvas,
    rect: Rect,
    state: UiState,
    snapshot: RetrievalSnapshot,
    glyphs: Any,
) -> None:
    _fill_rect(canvas, rect, style("text", "background"))
    if rect.width < 8 or rect.height < 3:
        return
    title_y = rect.y
    eyebrow = "NEURAL RETRIEVAL NETWORK"
    _put(
        canvas,
        rect,
        rect.x + 1,
        title_y,
        eyebrow,
        style("text_muted", "background", ("bold",)),
        glyphs,
    )
    summary = _snapshot_line(snapshot)
    _put(
        canvas,
        rect,
        max(rect.x + 1, rect.right - 1 - canvas.text_width(summary)),
        title_y,
        summary,
        style("text_muted", "background"),
        glyphs,
    )
    if snapshot.demo:
        _demo_stamp(canvas, rect, snapshot, glyphs)
    y = title_y + 1

    if not snapshot.project_open:
        inner = Rect(rect.x, y, rect.width, max(0, rect.bottom - y))
        _empty_panel(
            canvas,
            inner,
            "No project open",
            "Run qwan init to create qwan.json and folders, then this network shows source, chunk, index, query, and grounding health.",
            "Initialize project",
            state,
            glyphs,
            glyph_name="ui_folder",
            focus=True,
        )
        return
    if snapshot.is_unavailable:
        err = snapshot.error
        code = err.code if err is not None else "E_RETRIEVAL_UNAVAILABLE"
        detail = (
            err.detail
            if err is not None and err.detail
            else "The local retrieval service could not report station metrics."
        )
        hint = (
            err.hint
            if err is not None and err.hint
            else "Open Doctor to check the local retrieval service, or retry after the service starts."
        )
        inner = Rect(rect.x, y, rect.width, max(0, rect.bottom - y))
        _error_panel(
            canvas,
            inner,
            code,
            "Retrieval unavailable",
            detail,
            hint,
            state,
            glyphs,
            retryable=True,
        )
        return

    headline = snapshot.headline
    for line in canvas.wrap(headline, max(8, rect.width - 2), glyphs):
        if y >= rect.bottom:
            return
        _put(
            canvas,
            rect,
            rect.x + 1,
            y,
            line,
            style("text", "background", ("bold",)),
            glyphs,
        )
        y += 1
    if y < rect.bottom:
        y += 1

    stations = snapshot.ordered_stations()
    hero_focused = state.focus_target == "hero.station" or state.focus_target.startswith(
        "hero.station."
    )
    list_mode = (
        state.hero_list_view
        or state.screen_reader_mode
        or rect.width < 60
        or rect.height < 12
    )
    footer_height = 4 if rect.height >= 12 else 2
    content_bottom = max(y, rect.bottom - footer_height)

    if list_mode:
        y = _render_station_list(
            canvas,
            rect,
            y,
            content_bottom,
            stations,
            state,
            glyphs,
            hero_focused,
        )
    else:
        y = _render_network_graph(
            canvas,
            rect,
            y,
            content_bottom,
            stations,
            state,
            glyphs,
            hero_focused,
        )

    footer_y = max(y + 1, rect.bottom - footer_height)
    _render_hero_footer(
        canvas,
        rect,
        footer_y,
        snapshot,
        state,
        glyphs,
        rect.width < 90,
    )


def _render_station_list(
    canvas: CellCanvas,
    rect: Rect,
    top: int,
    bottom: int,
    stations: Sequence[StationSnapshot],
    state: UiState,
    glyphs: Any,
    focused: bool,
) -> int:
    available = max(0, bottom - top)
    if available <= 0:
        return top
    _put(
        canvas,
        rect,
        rect.x + 1,
        top,
        "STATIONS",
        style("text_subtle", "background", ("bold",)),
        glyphs,
    )
    _put(
        canvas,
        rect,
        max(rect.x + 1, rect.right - 20),
        top,
        "glyph L list",
        style("text_subtle", "background"),
        glyphs,
    )
    top += 1
    available -= 1
    if available <= 0:
        return top
    offset = state.pane_scroll("main")[1]
    offset = max(0, min(offset, max(0, len(stations) - available)))
    selection = max(0, min(state.selected_station_index, len(stations) - 1))
    for row_index, station in enumerate(stations[offset : offset + available]):
        index = offset + row_index
        y = top + row_index
        selected = index == selection
        is_focused = focused and selected
        marker = glyphs.glyph("selected_bar", ">") if selected else " "
        row_style = _focus_style(is_focused, selected)
        if selected:
            canvas.fill(
                rect.x + 1,
                y,
                max(0, rect.width - 2),
                1,
                " ",
                style(row_style.fg, row_style.bg, row_style.attrs),
            )
        badge = station_badge(station.id, glyphs)
        label = station_meta(station.id).label
        state_text = station.state_word or station.availability.label
        detail = station.headline or _station_metric(station)
        left = marker + " " + badge + " " + label
        _put(canvas, rect, rect.x + 1, y, left, row_style, glyphs)
        state_x = rect.x + 18 if rect.width >= 44 else rect.x + 14
        if state_x < rect.right - 4:
            state_style = (
                row_style if selected else style(station.availability.token, "background")
            )
            _put(canvas, rect, state_x, y, state_text, state_style, glyphs)
            detail_x = state_x + 12
            if detail_x < rect.right - 2:
                _put(
                    canvas,
                    rect,
                    detail_x,
                    y,
                    _fit(canvas, detail, rect.right - detail_x - 2, glyphs),
                    row_style if selected else style("text_muted", "background"),
                    glyphs,
                )
    if len(stations) > available:
        _put(
            canvas,
            rect,
            max(rect.x + 1, rect.right - 9),
            bottom - 1,
            str(offset + 1) + "-" + str(min(len(stations), offset + available)) + "/" + str(len(stations)),
            style("text_subtle", "background"),
            glyphs,
        )
    return top + min(available, len(stations) - offset)


def _node_text(station: StationSnapshot, glyphs: Any) -> Tuple[str, str]:
    badge = station_badge(station.id, glyphs)
    label = station_meta(station.id).label
    state_word = station.state_word or station.availability.label
    metric = _station_metric(station)
    return badge + " " + label + " " + state_word, metric


def _render_network_graph(
    canvas: CellCanvas,
    rect: Rect,
    top: int,
    bottom: int,
    stations: Sequence[StationSnapshot],
    state: UiState,
    glyphs: Any,
    focused: bool,
) -> int:
    available = max(0, bottom - top)
    if available < 6:
        return _render_station_list(
            canvas, rect, top, bottom, stations, state, glyphs, focused
        )
    rows = (stations[:5], stations[5:])
    arrow = glyphs.glyph("arrow_right", "->")
    selection = max(0, min(state.selected_station_index, len(stations) - 1))
    y = top
    row_bottoms: List[int] = []
    for row_number, row in enumerate(rows):
        row_height = 3
        if y + row_height > bottom:
            break
        col_width = max(12, (rect.width - 2) // max(1, len(row)))
        for col_index, station in enumerate(row):
            global_index = col_index + (0 if row_number == 0 else 5)
            x = rect.x + 1 + col_index * col_width
            selected = global_index == selection
            is_focused = focused and selected
            marker = glyphs.glyph("selected_bar", ">") if selected else " "
            label_style = _focus_style(is_focused, selected)
            if selected:
                canvas.fill(
                    x,
                    y,
                    max(4, col_width - 2),
                    row_height,
                    " ",
                    style(label_style.fg, label_style.bg, label_style.attrs),
                )
            node_label, metric = _node_text(station, glyphs)
            label_text = marker + " " + node_label
            _put(
                canvas,
                rect,
                x,
                y,
                _fit(canvas, label_text, col_width - 2, glyphs),
                label_style,
                glyphs,
            )
            _put(
                canvas,
                rect,
                x + 2,
                y + 1,
                _fit(canvas, metric, col_width - 3, glyphs),
                style("text_muted", "background"),
                glyphs,
            )
            if row_number == 0 and col_index < len(row) - 1:
                arrow_x = x + col_width - 2
                if arrow_x < rect.right:
                    canvas.put(
                        arrow_x,
                        y,
                        arrow,
                        style(
                            "graph_edge_active" if focused else "graph_edge",
                            "background",
                            ("bold",),
                        ),
                    )
        row_bottoms.append(y + row_height)
        y += row_height + 1
    if len(rows) > 1 and row_bottoms:
        connector_y = row_bottoms[0]
        if connector_y < bottom:
            down = glyphs.glyph("arrow_down", "v")
            canvas.put(rect.x + 1, connector_y, down, style("graph_edge", "background"))
            canvas.hline(
                rect.x + 2,
                connector_y,
                max(0, min(rect.width - 4, 12)),
                glyphs.glyph("rule_light", "-"),
                style("graph_edge", "background"),
            )
    return y


def _render_hero_footer(
    canvas: CellCanvas,
    rect: Rect,
    y: int,
    snapshot: RetrievalSnapshot,
    state: UiState,
    glyphs: Any,
    compact: bool,
) -> None:
    del state
    primary = snapshot.primary_actions
    recommendations = snapshot.recommendations
    if y >= rect.bottom:
        return
    actions_text = _action_line(primary[:3], glyphs)
    _put(
        canvas,
        rect,
        rect.x + 1,
        y,
        actions_text,
        style("accent", "background", ("bold",)),
        glyphs,
    )
    y += 1
    if recommendations and y < rect.bottom:
        _put(
            canvas,
            rect,
            rect.x + 1,
            y,
            "Next best actions",
            style("text_subtle", "background", ("bold",)),
            glyphs,
        )
        y += 1
        bullet = glyphs.glyph("bullet", "-")
        limit = 1 if compact else len(recommendations)
        for item in list(recommendations)[:limit]:
            if y >= rect.bottom:
                break
            text = bullet + " " + item.label + " - " + item.description
            _put(
                canvas,
                rect,
                rect.x + 2,
                y,
                text,
                style("text_muted", "background"),
                glyphs,
            )
            y += 1
        if compact and len(recommendations) > 1 and y < rect.bottom:
            _put(
                canvas,
                rect,
                rect.x + 2,
                y,
                "+" + str(len(recommendations) - 1) + " more recommendation",
                style("text_subtle", "background"),
                glyphs,
            )


def _query_text(state: UiState) -> str:
    if state.query_input:
        return state.query_input
    return "Ask a question about this local corpus"


def _render_query_composer(
    canvas: CellCanvas,
    rect: Rect,
    state: UiState,
    snapshot: RetrievalSnapshot,
    glyphs: Any,
) -> int:
    y = rect.y
    focused = (
        state.focus_target == "query.composer"
        or state.text_entry == "query"
        or state.active_region is FocusRegion.MAIN
    )
    glyph = glyphs.glyph("retrieval_search", "?")
    label = glyph + " Query"
    _put(
        canvas,
        rect,
        rect.x + 1,
        y,
        label,
        style("accent", "background", ("bold",)),
        glyphs,
    )
    field_x = rect.x + 10
    field_width = max(8, rect.width - 10 - 24)
    field_style = style(
        "focus_ring" if focused else "text",
        "surface_raised" if focused else "inset",
        ("bold",) if focused else (),
    )
    canvas.fill(field_x, y, field_width, 1, " ", field_style)
    text = _query_text(state)
    if focused:
        cursor = "|" if getattr(glyphs, "ascii_mode", False) else glyphs.glyph("chart_block_full", "|")
        index = max(0, min(state.query_cursor, len(text)))
        text = text[:index] + cursor + text[index:]
    _put(
        canvas,
        rect,
        field_x + 1,
        y,
        _fit(canvas, text, field_width - 2, glyphs),
        field_style,
        glyphs,
    )
    if rect.width >= 62:
        enter = glyphs.glyph("arrow_enter", "Enter")
        run = "[Run " + enter + "]"
        _put(
            canvas,
            rect,
            max(field_x + field_width, rect.right - 22),
            y,
            run,
            style("accent", "background", ("bold",)),
            glyphs,
        )
        _put(
            canvas,
            rect,
            rect.right - 11,
            y,
            "[Clear]",
            style("text_muted", "background"),
            glyphs,
        )
    y += 1
    if y >= rect.bottom:
        return y
    options = (
        "scope: "
        + str(snapshot.station("query").metric("scope") or "local")
        + " / top "
        + str(snapshot.station("query").metric("top_k") or 8)
        + " / rerank on / RAG "
        + ("on" if snapshot.rag_enabled else "off")
    )
    _put(
        canvas,
        rect,
        rect.x + 2,
        y,
        options,
        style("text_muted", "background"),
        glyphs,
    )
    y += 1
    if state.query_running:
        spinner = glyphs.glyph("spinner_static", "...")
        _put(
            canvas,
            rect,
            rect.x + 2,
            y,
            spinner + " Querying... / cancel with Ctrl-C",
            style("info", "background", ("bold",)),
            glyphs,
        )
        y += 1
    elif state.query_cancelled:
        _put(
            canvas,
            rect,
            rect.x + 2,
            y,
            "Query cancelled - prior results kept",
            style("text_muted", "background"),
            glyphs,
        )
        y += 1
    return y


def _grounding_style(record: QueryRecord) -> CellStyle:
    token = {
        "grounded": "success",
        "partial": "warning",
        "ungrounded": "error",
        "check_failed": "error",
        "off": "text_muted",
    }.get(record.grounding, "text_muted")
    return style(token, "background", ("bold",))


def _render_answer(
    canvas: CellCanvas,
    rect: Rect,
    top: int,
    state: UiState,
    snapshot: RetrievalSnapshot,
    record: Optional[QueryRecord],
    glyphs: Any,
) -> int:
    y = top
    if record is None:
        title = glyphs.glyph("neural_attention", "*") + " Grounded answer"
        _put(
            canvas,
            rect,
            rect.x + 1,
            y,
            title,
            style("text_muted", "background", ("bold",)),
            glyphs,
        )
        y += 1
        if y < rect.bottom:
            guidance = "Type a query and press Enter to search the local index. Answers cite indexed chunks on this machine."
            for line in canvas.wrap(guidance, max(8, rect.width - 4), glyphs)[: max(0, rect.bottom - y)]:
                _put(
                    canvas,
                    rect,
                    rect.x + 2,
                    y,
                    line,
                    style("text_muted", "background"),
                    glyphs,
                )
                y += 1
        return y
    if record.error is not None:
        inner = Rect(rect.x, y, rect.width, max(0, min(6, rect.bottom - y)))
        _error_panel(
            canvas,
            inner,
            record.error.code,
            record.error.headline,
            record.error.detail,
            record.error.hint,
            state,
            glyphs,
            retryable=record.error.retryable,
        )
        return min(rect.bottom, y + 6)
    if not record.rag_enabled or record.grounding == "off":
        _put(
            canvas,
            rect,
            rect.x + 1,
            y,
            glyphs.glyph("retrieval_context", "[C]")
            + " RAG is off - showing candidates only",
            style("text_muted", "background", ("bold",)),
            glyphs,
        )
        y += 1
    else:
        label = "Grounded answer"
        if state.query_running:
            label = "Results for previous query while querying"
        badge_glyph = glyphs.glyph(
            {
                "grounded": "success",
                "partial": "warning",
                "ungrounded": "error",
                "check_failed": "error",
            }.get(record.grounding, "info"),
            "?",
        )
        _put(
            canvas,
            rect,
            rect.x + 1,
            y,
            badge_glyph + " " + label,
            style("text", "background", ("bold",)),
            glyphs,
        )
        affected = glyphs.glyph(
            {
                "grounded": "success",
                "partial": "warning",
                "ungrounded": "error",
                "check_failed": "error",
                "off": "skipped",
            }.get(record.grounding, "info"),
            "?",
        )
        _put(
            canvas,
            rect,
            rect.x + 24,
            y,
            affected + " " + record.grounding_label,
            _grounding_style(record),
            glyphs,
        )
        if state.citations_visible and record.citation_numbers:
            cites = "citations: " + " ".join(
                "[" + str(n) + "]" for n in record.citation_numbers
            )
            _put(
                canvas,
                rect,
                max(rect.x + 38, rect.right - 1 - canvas.text_width(cites)),
                y,
                cites,
                style("link", "background"),
                glyphs,
            )
        y += 1
        if record.answer:
            for line in canvas.wrap(record.answer, max(8, rect.width - 4), glyphs):
                if y >= rect.bottom:
                    break
                _put(
                    canvas,
                    rect,
                    rect.x + 2,
                    y,
                    line,
                    style("text", "background"),
                    glyphs,
                )
                y += 1
        elif y < rect.bottom:
            _put(
                canvas,
                rect,
                rect.x + 2,
                y,
                "No answer was generated for this query.",
                style("text_muted", "background"),
                glyphs,
            )
            y += 1
        supported, unsupported, not_checked = record.grounding_counts
        evidence = (
            "Evidence: "
            + str(supported)
            + " supported / "
            + str(unsupported)
            + " unsupported"
        )
        if not_checked:
            evidence += " / " + str(not_checked) + " not checked"
        if y < rect.bottom:
            _put(
                canvas,
                rect,
                rect.x + 2,
                y,
                evidence,
                style("text_muted", "background"),
                glyphs,
            )
            y += 1
        if state.citations_visible and record.claims and y < rect.bottom:
            for claim in record.claims[:2]:
                cites = " ".join("[" + str(n) + "]" for n in claim.citation_numbers)
                line = (
                    "- "
                    + claim.status_label
                    + ": "
                    + claim.text
                    + (" " + cites if cites else "")
                )
                if y >= rect.bottom:
                    break
                _put(
                    canvas,
                    rect,
                    rect.x + 2,
                    y,
                    line,
                    style("text_muted", "background"),
                    glyphs,
                )
                y += 1
    if record.latency_ms is not None and y < rect.bottom:
        meta = (
            "query "
            + str(record.latency_ms)
            + " ms / top-k "
            + str(record.top_k)
            + " / scope "
            + record.scope
        )
        _put(
            canvas,
            rect,
            rect.x + 2,
            y,
            meta,
            style("text_subtle", "background"),
            glyphs,
        )
        y += 1
    if y < rect.bottom:
        _put(
            canvas,
            rect,
            rect.x + 2,
            y,
            "[Open citations]  [Copy answer]  [View trace]",
            style("accent", "background", ("bold",)),
            glyphs,
        )
        y += 1
    return y


def _render_candidates(
    canvas: CellCanvas,
    rect: Rect,
    top: int,
    state: UiState,
    snapshot: RetrievalSnapshot,
    record: Optional[QueryRecord],
    glyphs: Any,
) -> int:
    y = top
    focused = state.focus_target == "candidates.list" or state.focus_target.startswith(
        "candidates."
    )
    marker = glyphs.glyph("selected_bar", ">") if focused else " "
    head = marker + " " + glyphs.glyph("neural_graph", "<>") + " Candidates"
    if record is not None:
        total = snapshot.station("candidates").metric("count")
        count_text = str(len(record.candidates))
        if total is not None:
            count_text += " of " + format_count(total)
        head += " (" + count_text + ")  sort: score"
    _put(
        canvas,
        rect,
        rect.x + 1,
        y,
        head,
        style("focus_ring" if focused else "text", "background", ("bold",)),
        glyphs,
    )
    y += 1
    if record is None or not record.candidates:
        query = record.query if record is not None else state.query_input.strip()
        if record is None:
            title = "No query yet"
            guidance = "Run a query to see ranked candidates with source spans, scores, and grounding evidence."
            action = "Run query"
        else:
            title = 'No candidates matched "' + query + '"'
            filters = ", ".join(record.filters) if record.filters else "none"
            guidance = (
                "Try a shorter query, widen scope to the full corpus, or check the active filters ("
                + filters
                + ")."
            )
            action = "Clear filters"
        _empty_panel(
            canvas,
            Rect(rect.x, y, rect.width, max(0, rect.bottom - y)),
            title,
            guidance,
            action,
            state,
            glyphs,
            glyph_name="retrieval_search",
        )
        return rect.bottom
    candidates = record.candidates
    selected = max(0, min(state.selected_candidate, len(candidates) - 1))
    dense = state.density == "dense"
    row_height = 1 if dense else 2
    scroll = state.pane_scroll("main")[1]
    start_offset = scroll if dense else max(0, scroll // row_height)
    rendered = 0
    while y < rect.bottom and start_offset + rendered < len(candidates):
        index = start_offset + rendered
        candidate = candidates[index]
        is_selected = index == selected
        row_marker = glyphs.glyph("selected_bar", ">") if is_selected else " "
        if is_selected and focused:
            row_style = style("focus_ring", "selection_bg", ("bold", "underline"))
        elif is_selected:
            row_style = style("accent", "surface_raised", ("bold",))
        else:
            row_style = style("text", "background")
        rank = "#" + str(candidate.rank)
        path = (
            candidate.source_path
            + "#L"
            + str(candidate.span[0])
            + "-L"
            + str(candidate.span[1])
        )
        score = format_score(candidate.score, signed=False)
        label = row_marker + " " + rank + " " + path
        score_x = max(rect.x + 1, rect.right - 1 - len(score) - 2)
        if is_selected:
            canvas.fill(
                rect.x + 1,
                y,
                max(0, rect.width - 2),
                min(row_height, rect.bottom - y),
                " ",
                style(row_style.fg, row_style.bg, row_style.attrs),
            )
        _put(
            canvas,
            rect,
            rect.x + 1,
            y,
            _fit(canvas, label, max(4, score_x - rect.x - 3), glyphs),
            row_style,
            glyphs,
        )
        _put(canvas, rect, score_x, y, score, row_style, glyphs)
        y += 1
        if row_height == 2 and y < rect.bottom:
            second = (
                "   "
                + _bar(candidate.score, 10, glyphs)
                + " "
                + candidate.score_breakdown_text(debug=state.query_debug)
            )
            if not state.explain_visible:
                second += "  e: explain"
            _put(
                canvas,
                rect,
                rect.x + 1,
                y,
                _fit(canvas, second, rect.width - 3, glyphs),
                row_style if is_selected else style("text_muted", "background"),
                glyphs,
            )
            y += 1
        rendered += 1
    total = len(candidates)
    footer = (
        "row "
        + str(min(selected + 1, total))
        + " of "
        + str(total)
        + " / Space select / Enter open source"
    )
    if y < rect.bottom:
        _put(
            canvas,
            rect,
            rect.x + 2,
            y,
            footer,
            style("text_subtle", "background"),
            glyphs,
        )
    return y + 1


def _render_score_breakdown(
    canvas: CellCanvas,
    rect: Rect,
    state: UiState,
    snapshot: RetrievalSnapshot,
    record: Optional[QueryRecord],
    glyphs: Any,
    *,
    show_title: bool = True,
) -> int:
    del snapshot
    y = rect.y
    if show_title:
        focused = state.focus_target == "explain.score" or state.active_pane == "secondary"
        marker = glyphs.glyph("selected_bar", ">") if focused else " "
        title = marker + " " + glyphs.glyph("ui_home", "E") + " Explain"
        _put(
            canvas,
            rect,
            rect.x + 1,
            y,
            title,
            style("focus_ring" if focused else "text", "background", ("bold",)),
            glyphs,
        )
        y += 1
    if record is None:
        if y < rect.bottom:
            _put(
                canvas,
                rect,
                rect.x + 2,
                y,
                "No candidate selected",
                style("text_muted", "background"),
                glyphs,
            )
        return y + 1
    candidate = record.selected_candidate(state.selected_candidate)
    if candidate is None:
        if y < rect.bottom:
            _put(
                canvas,
                rect,
                rect.x + 2,
                y,
                "Select a candidate to inspect its score breakdown.",
                style("text_muted", "background"),
                glyphs,
            )
        return y + 1
    if y < rect.bottom:
        head = (
            "candidate "
            + str(candidate.rank)
            + " of "
            + str(len(record.candidates))
            + " / score "
            + format_score(candidate.score)
        )
        _put(
            canvas,
            rect,
            rect.x + 2,
            y,
            head,
            style("text", "background", ("bold",)),
            glyphs,
        )
        y += 1
    for component in candidate.components:
        if y >= rect.bottom:
            break
        name = component.display_name().ljust(8)
        value = component.value_text(debug=state.query_debug)
        bar_width = max(4, min(12, rect.width - 34))
        if component.available and component.normalized is not None:
            bar = _bar(
                component.normalized,
                bar_width,
                glyphs,
                signed=(component.name == "rerank"),
            )
        else:
            bar = "!" * bar_width if component.available else "-" * bar_width
        line = "  " + name + " " + bar + " " + value
        comp_style = style("error" if not component.available else "text", "background")
        _put(canvas, rect, rect.x + 1, y, line, comp_style, glyphs)
        y += 1
    if candidate.has_missing_component() and y < rect.bottom:
        _put(
            canvas,
            rect,
            rect.x + 2,
            y,
            "decomposition partial - missing components listed above",
            style("warning", "background"),
            glyphs,
        )
        y += 1
    if y < rect.bottom:
        weights = (
            "weights: lex "
            + format_score(record.lexical_weight)
            + " / sem "
            + format_score(record.semantic_weight)
            + " / rr "
            + format_score(record.rerank_weight)
            + " ("
            + record.weights_source
            + ")"
        )
        _put(
            canvas,
            rect,
            rect.x + 2,
            y,
            weights,
            style("text_muted", "background"),
            glyphs,
        )
        y += 1
    if y < rect.bottom:
        latency = (
            str(record.latency_ms) + " ms"
            if record.latency_ms is not None
            else "-"
        )
        provenance = (
            "index "
            + (record.index_id or "-")
            + " / "
            + (record.embedding_model or "embedding -")
            + " / query "
            + latency
        )
        _put(
            canvas,
            rect,
            rect.x + 2,
            y,
            provenance,
            style("text_muted", "background"),
            glyphs,
        )
        y += 1
    if y < rect.bottom:
        trace_text = (
            "trace ready / " + str(len(record.trace)) + " stages / press t for pipeline"
        )
        _put(
            canvas,
            rect,
            rect.x + 2,
            y,
            trace_text,
            style("link", "background"),
            glyphs,
        )
        y += 1
    if record.trace and y < rect.bottom:
        stage = record.trace[0]
        _put(
            canvas,
            rect,
            rect.x + 2,
            y,
            "stage: " + stage.name + " (" + stage.status + ")",
            style("text_subtle", "background"),
            glyphs,
        )
        y += 1
    return y


def _render_query_screen(
    canvas: CellCanvas,
    plan: LayoutPlan,
    state: UiState,
    snapshot: RetrievalSnapshot,
    glyphs: Any,
) -> None:
    main = plan.region("main")
    secondary = plan.region("secondary")
    _fill_rect(canvas, main, style("text", "background"))
    if main.width <= 0 or main.height <= 0:
        return
    if snapshot.is_unavailable:
        err = snapshot.error
        code = err.code if err is not None else "E_RETRIEVAL_UNAVAILABLE"
        _error_panel(
            canvas,
            main,
            code,
            "Retrieval unavailable",
            err.detail
            if err and err.detail
            else "The local retrieval service could not report station metrics.",
            err.hint if err and err.hint else "Open Doctor to check the service.",
            state,
            glyphs,
            retryable=True,
        )
        return
    if not snapshot.project_open:
        _empty_panel(
            canvas,
            main,
            "No project open",
            "Run qwan init to create qwan.json and folders before querying the local index.",
            "Initialize project",
            state,
            glyphs,
            glyph_name="ui_folder",
            focus=True,
        )
        return
    composer = Rect(main.x, main.y, main.width, min(3, main.height))
    y = _render_query_composer(canvas, composer, state, snapshot, glyphs)
    if y < main.bottom:
        canvas.hline(
            main.x + 1,
            y,
            max(0, main.width - 2),
            glyphs.glyph("rule_light", "-"),
            style("border_subtle", "background"),
        )
        y += 1
    record = snapshot.recent_queries[0] if snapshot.recent_queries else None
    remaining = max(0, main.bottom - y)
    answer_rows = max(2, min(6, remaining // 2))
    answer_rect = Rect(main.x, y, main.width, min(answer_rows, remaining))
    y = _render_answer(canvas, answer_rect, y, state, snapshot, record, glyphs)
    if y < main.bottom:
        canvas.hline(
            main.x + 1,
            y,
            max(0, main.width - 2),
            glyphs.glyph("rule_light", "-"),
            style("border_subtle", "background"),
        )
        y += 1
    cand_rect = Rect(main.x, y, main.width, max(0, main.bottom - y))
    _render_candidates(canvas, cand_rect, y, state, snapshot, record, glyphs)
    if secondary.width <= 0 or secondary.height <= 0:
        if state.explain_visible and main.height >= 24:
            explain_height = min(6, main.height // 3)
            explain_rect = Rect(
                main.x, main.bottom - explain_height, main.width, explain_height
            )
            canvas.hline(
                explain_rect.x + 1,
                explain_rect.y - 1,
                max(0, explain_rect.width - 2),
                glyphs.glyph("rule_light", "-"),
                style("border_subtle", "background"),
            )
            _render_score_breakdown(
                canvas,
                explain_rect,
                state,
                snapshot,
                record,
                glyphs,
                show_title=True,
            )


def _render_secondary(
    canvas: CellCanvas,
    plan: LayoutPlan,
    state: UiState,
    snapshot: RetrievalSnapshot,
    spec: ScreenSpec,
    glyphs: Any,
) -> None:
    rect = plan.region("secondary")
    if rect.width <= 0 or rect.height <= 0:
        return
    _fill_rect(canvas, rect, style("text", "background"))
    y = _pane_title(
        canvas,
        rect,
        spec.secondary_title or "Detail",
        state,
        "secondary.content",
        glyphs,
    )
    body = Rect(rect.x, y, rect.width, max(0, rect.bottom - y))
    record = snapshot.recent_queries[0] if snapshot.recent_queries else None
    if spec.id == "retrieval":
        _render_score_breakdown(
            canvas, body, state, snapshot, record, glyphs, show_title=False
        )
        return
    lines = _secondary_lines(spec.id, state, snapshot, record, glyphs)
    _scroll_lines(canvas, body, "secondary", lines, state, glyphs)


def _wrap_text(text: str, width: int) -> List[str]:
    words = text.split()
    if not words:
        return []
    lines: List[str] = []
    current = ""
    for word in words:
        candidate = word if not current else current + " " + word
        if len(candidate) <= width:
            current = candidate
        else:
            if current:
                lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def _candidate_context(
    candidate: Optional[Candidate],
    state: UiState,
    glyphs: Any,
    width: int,
) -> List[Line]:
    del state, glyphs
    if candidate is None:
        return [
            (
                "Select a candidate to inspect its document, score, and citation.",
                style("text_muted", "background"),
            )
        ]
    lines: List[Line] = []
    lines.append((candidate.source_path, style("text", "background", ("bold",))))
    lines.append(
        (
            candidate.document_id + " / " + candidate.chunk_id,
            style("text_muted", "background"),
        )
    )
    lines.append(
        (
            "span " + candidate.span_text + " / score " + format_score(candidate.score),
            style("text", "background"),
        )
    )
    lines.append(
        (
            "evidence: "
            + candidate.citation_label
            + (" / stale" if candidate.stale else ""),
            style(
                "warning"
                if candidate.stale or candidate.evidence != "supported"
                else "success",
                "background",
            ),
        )
    )
    lines.append(("", style("text", "background")))
    for snippet_line in _wrap_text(candidate.snippet, max(8, width - 2)):
        lines.append((snippet_line, style("code_text", "code_bg")))
    lines.append(("", style("text", "background")))
    lines.append(
        ("[Open source]  [Copy citation]", style("accent", "background", ("bold",)))
    )
    return lines


def _secondary_lines(
    screen: str,
    state: UiState,
    snapshot: RetrievalSnapshot,
    record: Optional[QueryRecord],
    glyphs: Any,
) -> List[Line]:
    lines: List[Line] = []
    if screen == "home":
        lines.append(("Project", style("accent", "background", ("bold",))))
        lines.append(
            (
                "name: " + (state.project_name or "local workspace"),
                style("text", "background"),
            )
        )
        lines.append(
            ("path: " + (state.project_path or "not set"), style("text_muted", "background"))
        )
        lines.append(
            (
                "model: " + (state.model_target or "no model selected"),
                style("text_muted", "background"),
            )
        )
        lines.append(("", style("text", "background")))
        lines.append(("Activity", style("accent", "background", ("bold",))))
        for station in snapshot.ordered_stations()[:5]:
            lines.append(
                (
                    station_badge(station.id, glyphs)
                    + " "
                    + station.label
                    + " "
                    + station.state_word,
                    style(station.availability.token, "background"),
                )
            )
        if record is not None:
            lines.append(
                ("last query: " + record.query, style("text_muted", "background"))
            )
        return lines
    if screen == "ingest":
        lines.append(("Sources", style("accent", "background", ("bold",))))
        source = snapshot.station("source")
        lines.append((source.headline, style("text", "background")))
        for key in ("sources", "changed", "paths"):
            if source.metric(key) is not None:
                lines.append(
                    (
                        key + ": " + format_count(source.metric(key)),
                        style("text_muted", "background"),
                    )
                )
        lines.append(("", style("text", "background")))
        lines.append(
            ("Add source path with a / Open sources with Enter", style("text_muted", "background"))
        )
        return lines
    if screen == "index":
        lines.append(("Chunks", style("accent", "background", ("bold",))))
        chunk = snapshot.station("chunk")
        lines.append((chunk.headline, style("text", "background")))
        for key in ("chunks", "documents", "avg_size", "stale_chunks"):
            value = chunk.metric(key)
            if value is not None:
                lines.append(
                    (
                        key + ": " + format_count(value),
                        style("text_muted", "background"),
                    )
                )
        lines.append(("", style("text", "background")))
        lines.append(
            ("b rebuild / v verify / s stale filter", style("accent", "background"))
        )
        return lines
    if screen == "compiler":
        lines.append(("Diagnostics", style("accent", "background", ("bold",))))
        lines.append(("No blocking diagnostics", style("success", "background")))
        lines.append(
            (
                "Pipeline compile output is local to this machine.",
                style("text_muted", "background"),
            )
        )
        lines.append(
            (
                "qwan compile --check shows the CLI equivalent.",
                style("text_muted", "background"),
            )
        )
        return lines
    if screen == "train":
        lines.append(("Checkpoints", style("accent", "background", ("bold",))))
        lines.append(("No checkpoints saved", style("text", "background", ("bold",))))
        lines.append(
            (
                "Start a local training run to save checkpoints.",
                style("text_muted", "background"),
            )
        )
        lines.append(("[Open Train]  qwan train --help", style("accent", "background")))
        return lines
    if screen == "inspect":
        lines.append(("Detail", style("accent", "background", ("bold",))))
        lines.append((snapshot.headline, style("text", "background")))
        for key in ("chunks", "documents"):
            value = snapshot.station("chunk").metric(key)
            if value is not None:
                lines.append(
                    (
                        key + ": " + format_count(value),
                        style("text_muted", "background"),
                    )
                )
        lines.append(
            (
                "index "
                + (snapshot.index_id or "-")
                + " / "
                + (snapshot.index_version or "-"),
                style("text_muted", "background"),
            )
        )
        return lines
    if screen == "run":
        lines.append(("Parameters", style("accent", "background", ("bold",))))
        lines.append(
            (
                "model: "
                + (snapshot.generator_model or state.model_target or "local"),
                style("text", "background"),
            )
        )
        lines.append(
            ("RAG: " + ("on" if snapshot.rag_enabled else "off"), style("text_muted", "background"))
        )
        lines.append(
            (
                "top-k: " + str(snapshot.station("query").metric("top_k") or 8),
                style("text_muted", "background"),
            )
        )
        lines.append(
            ("retrieval context: local index", style("text_muted", "background"))
        )
        return lines
    if screen == "chat":
        lines.append(("Sessions", style("accent", "background", ("bold",))))
        lines.append(("Current session", style("text", "background", ("bold",))))
        if record is not None:
            lines.append(("Q: " + record.query, style("text_muted", "background")))
        else:
            lines.append(("No messages yet", style("text_muted", "background")))
        return lines
    if screen == "plugins":
        lines.append(("Detail", style("accent", "background", ("bold",))))
        lines.append(("No plugins installed", style("text", "background", ("bold",))))
        lines.append(
            (
                "Plugins are local packages that can add views or themes.",
                style("text_muted", "background"),
            )
        )
        lines.append(("[Open plugins folder]", style("accent", "background")))
        return lines
    if screen == "doctor":
        lines.append(("Detail", style("accent", "background", ("bold",))))
        lines.append(("All retrieval checks pass", style("success", "background")))
        lines.append(
            (
                "index integrity, embedding model, ingest queue, stale sources, RAG generator",
                style("text_muted", "background"),
            )
        )
        lines.append(("[Run check]  [Copy details]", style("accent", "background")))
        return lines
    if screen == "settings":
        lines.append(("Detail", style("accent", "background", ("bold",))))
        lines.append(("density: " + state.density, style("text", "background")))
        lines.append(("theme: " + state.theme, style("text_muted", "background")))
        lines.append(("keymap: " + state.keymap_mode, style("text", "background")))
        lines.append(
            (
                "changes: " + ("pending" if state.settings_dirty else "none"),
                style(
                    "warning" if state.settings_dirty else "text_muted", "background"
                ),
            )
        )
        lines.append(("s save / u revert", style("accent", "background")))
        return lines
    if screen == "onboarding":
        lines.append(("Preview", style("accent", "background", ("bold",))))
        lines.append(
            (
                "theme: " + state.theme + " / density " + state.density,
                style("text", "background"),
            )
        )
        lines.append(
            (
                "retrieval: local index, no network AI",
                style("text", "background"),
            )
        )
        lines.append(
            ("Everything stays on this machine.", style("text_muted", "background"))
        )
        return lines
    lines.append((snapshot.headline, style("text_muted", "background")))
    return lines


def _score_lines(
    state: UiState,
    record: Optional[QueryRecord],
    glyphs: Any,
    width: int,
) -> List[Line]:
    if record is None:
        return [("No candidate selected", style("text_muted", "background"))]
    candidate = record.selected_candidate(state.selected_candidate)
    if candidate is None:
        return [
            (
                "Select a candidate to inspect its score breakdown.",
                style("text_muted", "background"),
            )
        ]
    lines: List[Line] = []
    lines.append(
        (
            "candidate " + str(candidate.rank) + " score " + format_score(candidate.score),
            style("text", "background", ("bold",)),
        )
    )
    for component in candidate.components:
        value = component.value_text(debug=state.query_debug)
        if component.available:
            bar = _bar(
                component.normalized,
                max(4, min(8, width - 24)),
                glyphs,
                signed=(component.name == "rerank"),
            )
        else:
            bar = "-" * 8
        lines.append(
            (
                component.display_name() + " " + bar + " " + value,
                style("text" if component.available else "warning", "background"),
            )
        )
    if candidate.has_missing_component():
        lines.append(("decomposition partial", style("warning", "background")))
    lines.append(
        (
            "weights lex "
            + format_score(record.lexical_weight)
            + " / sem "
            + format_score(record.semantic_weight),
            style("text_muted", "background"),
        )
    )
    latency = (
        str(record.latency_ms) + " ms" if record.latency_ms is not None else "-"
    )
    lines.append(
        (
            "trace: " + str(len(record.trace)) + " stages / query " + latency,
            style("text_muted", "background"),
        )
    )
    return lines


def _context_lines(
    screen: str,
    state: UiState,
    snapshot: RetrievalSnapshot,
    glyphs: Any,
    width: int,
) -> List[Line]:
    lines: List[Line] = []
    if screen in ("home", "inspect", "compiler", "train", "doctor", "run", "chat"):
        station_id = state.station if state.station in STATION_ORDER else "index"
        station = snapshot.station(station_id)
        lines.append(
            (
                _station_label(station, glyphs) + " / " + station.availability.label,
                style(station.availability.token, "background", ("bold",)),
            )
        )
        for paragraph in _wrap_text(station.headline, max(8, width - 2)):
            lines.append((paragraph, style("text", "background")))
        for key in sorted(station.metrics):
            if key == "last_query":
                continue
            value = station.metrics.get(key)
            rendered = (
                format_score(value) if key in ("top_score",) else format_count(value)
            )
            lines.append((key + ": " + rendered, style("text_muted", "background")))
        if station.age_s is not None:
            lines.append(("age: " + format_age(station.age_s), style("text_muted", "background")))
        if station.error is not None:
            lines.append(
                (
                    "error[" + station.error.code + "] " + station.error.headline,
                    style("error", "background", ("bold",)),
                )
            )
            for paragraph in _wrap_text(station.error.detail, max(8, width - 2)):
                lines.append((paragraph, style("text_muted", "background")))
        action = station.primary_action
        lines.append(("", style("text", "background")))
        if action is not None:
            key = (" (" + action.key + ")") if action.key else ""
            lines.append(
                (
                    "[ " + action.label + key + " ]",
                    style("accent", "background", ("bold",)),
                )
            )
        if screen == "run":
            lines.append(("", style("text", "background")))
            lines.extend(_retrieval_context_lines(snapshot, glyphs, width))
        if screen == "doctor":
            lines.append(("", style("text", "background")))
            lines.append(("Retrieval checks", style("accent", "background", ("bold",))))
            lines.append(
                (
                    "index integrity: " + snapshot.station("index").state_word,
                    style("text_muted", "background"),
                )
            )
            lines.append(
                (
                    "embedding model: " + (snapshot.embedding_model or "-"),
                    style("text_muted", "background"),
                )
            )
            lines.append(
                (
                    "RAG generator: " + (snapshot.generator_model or "not configured"),
                    style("text_muted", "background"),
                )
            )
        return lines
    if screen == "ingest":
        ingest = snapshot.station("ingest")
        lines.append(("Queue", style("accent", "background", ("bold",))))
        lines.append((ingest.headline, style("text", "background")))
        for key in ("running", "queued", "done", "failed", "current"):
            value = ingest.metric(key)
            if value is not None:
                lines.append(
                    (
                        key
                        + ": "
                        + (str(value) if key == "current" else format_count(value)),
                        style("text_muted", "background"),
                    )
                )
        if ingest.error is not None:
            lines.append(
                (
                    "error[" + ingest.error.code + "] " + ingest.error.headline,
                    style("error", "background"),
                )
            )
            lines.append((ingest.error.hint, style("text_muted", "background")))
        lines.append(
            ("a add source / p pause / r retry", style("accent", "background"))
        )
        return lines
    if screen == "index":
        index = snapshot.station("index")
        lines.append(("Index health", style("accent", "background", ("bold",))))
        lines.append((index.headline, style("text", "background")))
        for key in ("chunks", "documents", "model", "size", "integrity"):
            value = index.metric(key)
            if value is not None:
                rendered = (
                    str(value)
                    if key in ("model", "integrity")
                    else format_count(value)
                )
                lines.append((key + ": " + rendered, style("text_muted", "background")))
        if snapshot.stale_reasons:
            for reason in snapshot.stale_reasons[:3]:
                lines.append(("stale: " + reason, style("warning", "background")))
        lines.append(
            ("b rebuild (confirm) / v verify", style("accent", "background"))
        )
        return lines
    if screen == "settings":
        lines.append(("Retrieval", style("accent", "background", ("bold",))))
        lines.append(
            (
                "top-k: " + str(snapshot.station("query").metric("top_k") or 8),
                style("text", "background"),
            )
        )
        lines.append(
            ("RAG: " + ("on" if snapshot.rag_enabled else "off"), style("text", "background"))
        )
        lines.append(
            (
                "embedding: " + (snapshot.embedding_model or "-"),
                style("text_muted", "background"),
            )
        )
        lines.append(
            (
                "reranker: " + (snapshot.reranker_model or "not configured"),
                style("text_muted", "background"),
            )
        )
        lines.append(
            (
                "generator: " + (snapshot.generator_model or "not configured"),
                style("text_muted", "background"),
            )
        )
        lines.append(
            (
                "weights: lex 0.35 / sem 0.65 / rr 1.00",
                style("text_muted", "background"),
            )
        )
        return lines
    if screen == "plugins":
        lines.append(("Permissions", style("accent", "background", ("bold",))))
        lines.append(("No plugins installed.", style("text", "background")))
        lines.append(
            (
                "Installed plugins declare source, embedder, reranker, and generator permissions here.",
                style("text_muted", "background"),
            )
        )
        return lines
    if screen == "onboarding":
        lines.append(("Why these defaults", style("accent", "background", ("bold",))))
        lines.append(
            (
                "Local index on this machine with no network AI, no telemetry, and no automatic model download.",
                style("text_muted", "background"),
            )
        )
        lines.append(
            (
                "RAG is off by default until a local generator is configured.",
                style("text_muted", "background"),
            )
        )
        return lines
    lines.append((snapshot.headline, style("text", "background")))
    return lines


def _retrieval_context_lines(
    snapshot: RetrievalSnapshot,
    glyphs: Any,
    width: int,
) -> List[Line]:
    del glyphs
    record = snapshot.recent_queries[0] if snapshot.recent_queries else None
    if record is None or not record.candidates:
        return [
            ("No retrieval context yet - run a query.", style("text_muted", "background"))
        ]
    lines: List[Line] = [("Retrieval context", style("accent", "background", ("bold",)))]
    for candidate in record.candidates[:3]:
        lines.append(
            (
                "["
                + str(candidate.rank)
                + "] "
                + candidate.source_path
                + " "
                + format_score(candidate.score),
                style("text", "background"),
            )
        )
        snippet = candidate.snippet[: max(8, width - 6)]
        lines.append(("    " + snippet, style("text_muted", "background")))
    lines.append(
        (
            "grounding: " + record.grounding_label,
            style(_grounding_style(record).fg, "background"),
        )
    )
    return lines


def _ingest_items(snapshot: RetrievalSnapshot) -> List[Tuple[str, str, str]]:
    ingest = snapshot.station("ingest")
    failed = ingest.metric("failed")
    queued = ingest.metric("queued")
    running = ingest.metric("running")
    items: List[Tuple[str, str, str]] = []
    current = ingest.metric("current")
    if current:
        items.append((str(current), "running", "processing local source"))
    if isinstance(failed, int) and failed > 0:
        reason = (
            ingest.error.detail
            if ingest.error is not None and ingest.error.detail
            else "permission denied on one source path"
        )
        items.append(("docs/private/handbook.md", "failed", reason))
    if isinstance(queued, int):
        for index in range(min(queued, 4)):
            items.append(
                (
                    "notes/source-" + str(index + 1) + ".md",
                    "queued",
                    "waiting for worker",
                )
            )
    if not items and not (isinstance(running, int) and running):
        return []
    return items


def _screen_lines(
    screen: str,
    state: UiState,
    snapshot: RetrievalSnapshot,
    record: Optional[QueryRecord],
    glyphs: Any,
    width: int,
    height: int,
) -> List[Line]:
    del height
    lines: List[Line] = []
    if screen == "ingest":
        lines.append(("INGEST QUEUE", style("text_muted", "background", ("bold",))))
        ingest = snapshot.station("ingest")
        state_text = ingest.state_word + (" / paused" if state.ingest_paused else "")
        lines.append((ingest.headline, style("text", "background", ("bold",))))
        metrics = ingest.metrics
        lines.append(
            (
                "state: "
                + state_text
                + " / queued "
                + format_count(metrics.get("queued"))
                + " / running "
                + format_count(metrics.get("running"))
                + " / failed "
                + format_count(metrics.get("failed")),
                style("text_muted", "background"),
            )
        )
        if ingest.availability is Availability.ERROR and ingest.error is not None:
            lines.append(
                (
                    "error[" + ingest.error.code + "] " + ingest.error.headline,
                    style("error", "background", ("bold",)),
                )
            )
            lines.append((ingest.error.hint, style("text_muted", "background")))
        lines.append(("", style("text", "background")))
        items = _ingest_items(snapshot)
        if not items:
            lines.append(("No queued ingest items", style("text", "background", ("bold",))))
            lines.append(
                (
                    "Add a local folder or file to start ingesting. Files stay on this machine.",
                    style("text_muted", "background"),
                )
            )
            lines.append(("[Add source]  a add source", style("accent", "background", ("bold",))))
        else:
            selected = max(0, min(state.ingest_selected, len(items) - 1))
            lines.append(
                (
                    "ITEM" + " " * max(4, width - 36) + "STATUS",
                    style("text_subtle", "background", ("bold",)),
                )
            )
            for index, (name, status, detail) in enumerate(items):
                marker = glyphs.glyph("selected_bar", ">") if index == selected else " "
                if index == selected and state.focus_target.startswith("ingest."):
                    row_style = style("focus_ring", "selection_bg", ("bold", "underline"))
                elif index == selected:
                    row_style = style("accent", "surface_raised", ("bold",))
                else:
                    row_style = style("text", "background")
                lines.append(
                    (
                        marker + " " + name.ljust(max(12, width - 28)) + " " + status,
                        row_style,
                    )
                )
                lines.append(("    " + detail, style("text_muted", "background")))
            lines.append(("", style("text", "background")))
            lines.append(
                (
                    "a add source / p pause-resume / r retry / Enter inspect / x cancel",
                    style("accent", "background"),
                )
            )
        return lines
    if screen == "index":
        index = snapshot.station("index")
        lines.append(("INDEX HEALTH", style("text_muted", "background", ("bold",))))
        lines.append((index.headline, style("text", "background", ("bold",))))
        lines.append(
            (
                "index: "
                + (snapshot.index_id or "-")
                + " / version "
                + (snapshot.index_version or "-")
                + " / state "
                + index.state_word,
                style("text", "background"),
            )
        )
        metrics = index.metrics
        lines.append(
            (
                "chunks: "
                + format_count(metrics.get("chunks"))
                + " / documents: "
                + format_count(metrics.get("documents"))
                + " / model: "
                + str(metrics.get("model") or snapshot.embedding_model or "-"),
                style("text_muted", "background"),
            )
        )
        lines.append(
            (
                "built: "
                + index.age_text
                + " / integrity: "
                + str(metrics.get("integrity") or "not verified"),
                style("text_muted", "background"),
            )
        )
        if snapshot.stale_reasons:
            for reason in snapshot.stale_reasons[:3]:
                lines.append(("! stale: " + reason, style("warning", "background")))
        if index.error is not None:
            lines.append(
                (
                    "error[" + index.error.code + "] " + index.error.headline,
                    style("error", "background", ("bold",)),
                )
            )
            lines.append((index.error.hint, style("text_muted", "background")))
        lines.append(("", style("text", "background")))
        lines.append(("Sections", style("accent", "background", ("bold",))))
        for section in ("sources", "chunks", "embeddings", "manifest"):
            lines.append(
                (
                    "- "
                    + section
                    + ": "
                    + ("fresh" if not snapshot.is_stale else "stale"),
                    style(
                        "text" if not snapshot.is_stale else "warning", "background"
                    ),
                )
            )
        lines.append(
            (
                "s stale-only filter: "
                + ("on" if state.index_stale_only else "off")
                + " / b rebuild (confirm) / v verify",
                style("text_muted", "background"),
            )
        )
        lines.append(("", style("text", "background")))
        lines.append(
            ("[Rebuild index]  [Verify integrity]", style("accent", "background", ("bold",)))
        )
        return lines
    if screen == "compiler":
        lines.append(("PIPELINE STAGES", style("text_muted", "background", ("bold",))))
        stages = (
            ("parse", "done", "spec and source loaded"),
            ("typecheck", "done", "0 errors"),
            ("lower", "done", "graph normalized"),
            ("optimize", "done", "local passes applied"),
            ("emit", "done", "artifact written"),
        )
        for name, status, detail in stages:
            glyph = glyphs.glyph("success", "+")
            lines.append(
                (
                    glyph + " " + name.ljust(14) + status.ljust(8) + detail,
                    style("success", "background"),
                )
            )
        lines.append(("", style("text", "background")))
        lines.append(("Output", style("accent", "background", ("bold",))))
        lines.append(
            (
                "No blocking diagnostics. Use qwan compile --check for the CLI equivalent.",
                style("text_muted", "background"),
            )
        )
        lines.append(
            (
                "Human review of generated diagnostics stays local.",
                style("text_subtle", "background"),
            )
        )
        return lines
    if screen == "train":
        lines.append(("RUN SUMMARY", style("text_muted", "background", ("bold",))))
        lines.append(("No active training run", style("text", "background", ("bold",))))
        lines.append(
            (
                "Configure a local dataset and adapter to start training. Checkpoints save under adapters/.",
                style("text_muted", "background"),
            )
        )
        lines.append(("", style("text", "background")))
        lines.append(("Metrics", style("accent", "background", ("bold",))))
        lines.append(("loss: - / step: - / epochs: -", style("text_muted", "background")))
        lines.append(
            (
                "Retrieval attachment: retrieval not used for this run",
                style("text_muted", "background"),
            )
        )
        lines.append(
            ("[Start training]  [Open settings]", style("accent", "background", ("bold",)))
        )
        return lines
    if screen == "inspect":
        lines.append(("OVERVIEW", style("text_muted", "background", ("bold",))))
        tab = state.active_tab_for("inspect")
        if tab == "index":
            index = snapshot.station("index")
            lines.append((index.headline, style("text", "background", ("bold",))))
            lines.append(
                (
                    "chunks "
                    + format_count(snapshot.station("chunk").metric("chunks"))
                    + " / docs "
                    + format_count(snapshot.station("chunk").metric("documents")),
                    style("text", "background"),
                )
            )
            lines.append(
                (
                    "embedding: " + (snapshot.embedding_model or "-"),
                    style("text_muted", "background"),
                )
            )
            lines.append(("[Verify index]  [Jump to Query]", style("accent", "background")))
        elif tab == "graph":
            lines.append(("Retrieval network graph", style("text", "background", ("bold",))))
            for station in snapshot.ordered_stations():
                lines.append(
                    (
                        station_badge(station.id, glyphs)
                        + " "
                        + station.label.ljust(11)
                        + station.state_word.ljust(12)
                        + _station_metric(station),
                        style(station.availability.token, "background"),
                    )
                )
            lines.append(
                (
                    "Use L on Home to toggle the linear station list.",
                    style("text_muted", "background"),
                )
            )
        else:
            lines.append(("Project overview", style("text", "background", ("bold",))))
            lines.append(
                (
                    "project: " + (state.project_name or "local workspace"),
                    style("text", "background"),
                )
            )
            lines.append(
                (
                    "model: " + (state.model_target or "no model selected"),
                    style("text", "background"),
                )
            )
            lines.append(
                (
                    "index: " + (snapshot.index_id or "not built"),
                    style("text", "background"),
                )
            )
            lines.append(
                (
                    "headline: " + snapshot.headline,
                    style("text_muted", "background"),
                )
            )
            lines.append(
                (
                    "tabs: Overview / Index / Graph via [ and ]",
                    style("accent", "background"),
                )
            )
        return lines
    if screen == "run":
        lines.append(("PROMPT AND OUTPUT", style("text_muted", "background", ("bold",))))
        composer = "> " + (
            state.modal_message or "Ask against the local model with retrieval context"
        )
        focused = state.focus_target.startswith("run.")
        lines.append(
            (
                composer,
                style(
                    "focus_ring" if focused else "text",
                    "surface_raised" if focused else "inset",
                    ("bold",),
                ),
            )
        )
        lines.append(
            (
                "local model: "
                + (snapshot.generator_model or state.model_target or "local")
                + " / RAG "
                + ("on" if snapshot.rag_enabled else "off"),
                style("text_muted", "background"),
            )
        )
        lines.append(("", style("text", "background")))
        lines.append(("Output", style("accent", "background", ("bold",))))
        if record is not None and record.answer:
            for line in _wrap_text(record.answer, max(8, width - 4)):
                lines.append((line, style("text", "background")))
        else:
            lines.append(("No output yet", style("text", "background", ("bold",))))
            lines.append(
                (
                    "Submit a prompt with Ctrl-Enter to stream a local response.",
                    style("text_muted", "background"),
                )
            )
        lines.append(("", style("text", "background")))
        lines.extend(_retrieval_context_lines(snapshot, glyphs, width))
        return lines
    if screen == "chat":
        lines.append(("CONVERSATION", style("text_muted", "background", ("bold",))))
        if record is None:
            lines.append(("No messages yet", style("text", "background", ("bold",))))
            lines.append(
                (
                    "Start a grounded conversation. Retrieval stays local and citations resolve to source spans.",
                    style("text_muted", "background"),
                )
            )
            lines.append(("[New message]  / focus composer", style("accent", "background")))
        else:
            lines.append(("You: " + record.query, style("text", "background", ("bold",))))
            for line in _wrap_text(
                record.answer or "No answer generated for this turn.", max(8, width - 4)
            ):
                lines.append(("  " + line, style("text", "background")))
            cites = ", ".join("[" + str(n) + "]" for n in record.citation_numbers)
            lines.append(
                (
                    "Grounding: "
                    + record.grounding_label
                    + " / citations "
                    + (cites or "none"),
                    style(_grounding_style(record).fg, "background"),
                )
            )
            lines.append(
                (
                    "[Open citations]  [Open trace]  [Copy answer]",
                    style("accent", "background", ("bold",)),
                )
            )
        lines.append(("", style("text", "background")))
        lines.append(
            (
                "Composer: / focus  Ctrl-Enter send with grounded retrieval",
                style("text_muted", "background"),
            )
        )
        return lines
    if screen == "plugins":
        lines.append(("PLUGIN LIST", style("text_muted", "background", ("bold",))))
        lines.append(("No plugins installed", style("text", "background", ("bold",))))
        lines.append(
            (
                "Plugins are local packages that can add views or themes. Installing a plugin never downloads data automatically.",
                style("text_muted", "background"),
            )
        )
        lines.append(("", style("text", "background")))
        lines.append(
            (
                "Trust model: local manifest digest, explicit enable with confirmation, no remote trust store.",
                style("text_muted", "background"),
            )
        )
        lines.append(
            (
                "[Open plugins folder]  e enable or disable",
                style("accent", "background", ("bold",)),
            )
        )
        return lines
    if screen == "doctor":
        lines.append(("CHECKS", style("text_muted", "background", ("bold",))))
        checks = (
            ("studio.tui", "ok", "Textual optional; plain and Rich fallbacks available"),
            ("studio.state", "ok", "state directory writable or --no-state active"),
            (
                "retrieval.index",
                snapshot.station("index").state_word,
                snapshot.station("index").headline,
            ),
            (
                "retrieval.ingest",
                snapshot.station("ingest").state_word,
                snapshot.station("ingest").headline,
            ),
            (
                "retrieval.embedding",
                "ok" if snapshot.embedding_model else "warning",
                snapshot.embedding_model or "no embedding model configured",
            ),
            (
                "retrieval.rag",
                "ok" if snapshot.rag_enabled else "warning",
                snapshot.generator_model or "RAG off; no local generator configured",
            ),
        )
        for check_id, status, detail in checks:
            token = (
                "success"
                if status in ("ok", "fresh", "ready", "available")
                else "warning"
            )
            glyph = glyphs.glyph("success" if token == "success" else "warning", "+")
            lines.append(
                (
                    glyph + " " + check_id.ljust(20) + status.ljust(10) + detail,
                    style(token, "background"),
                )
            )
        lines.append(("", style("text", "background")))
        lines.append(
            (
                "r recheck / p watch / f safe fix (confirm) / / filter",
                style("accent", "background"),
            )
        )
        return lines
    if screen == "settings":
        lines.append(("SETTINGS", style("text_muted", "background", ("bold",))))
        query = state.settings_query or "filter settings"
        lines.append(("/ " + query, style("text", "background", ("bold",))))
        lines.append(("", style("text", "background")))
        tab = state.active_tab_for("settings")
        if tab == "ui":
            rows = (
                ("theme", state.theme, "Built-in theme for this session; saved from Settings"),
                ("density", state.density, "Spacing tier; dense requires at least 100 columns"),
                ("glyphs", "ascii" if state.ascii_mode else "unicode", "ASCII keeps all labels and state words"),
                ("motion", "reduced" if state.reduced_motion else "full", "Reduced motion freezes edge flow and spinners"),
            )
        elif tab == "keys":
            rows = (
                ("keymap", state.keymap_mode, "default or vim; vim has no destructive verbs"),
                ("palette", "Ctrl-K", "Searchable command index; protected in text entry"),
                ("help", "? / F1", "Contextual help with live effective keymap"),
                ("quit", "Ctrl-Q", "Confirms when a job is active"),
            )
        else:
            rows = (
                (
                    "top-k",
                    str(snapshot.station("query").metric("top_k") or 8),
                    "Candidates returned per query",
                ),
                (
                    "RAG",
                    "on" if snapshot.rag_enabled else "off",
                    "Local generator only; off shows candidates only",
                ),
                (
                    "embedding",
                    snapshot.embedding_model or "-",
                    "Local embedding model for the active index",
                ),
                (
                    "reranker",
                    snapshot.reranker_model or "not configured",
                    "Optional local reranker",
                ),
                ("weights", "lex 0.35 / sem 0.65 / rr 1.00", "Default hybrid weights"),
            )
        for index, (key, value, impact) in enumerate(rows):
            selected = index == state.selected_candidate % max(1, len(rows))
            marker = glyphs.glyph("selected_bar", ">") if selected else " "
            if selected and state.focus_target.startswith("settings."):
                row_style = style("focus_ring", "selection_bg", ("bold", "underline"))
            elif selected:
                row_style = style("accent", "surface_raised", ("bold",))
            else:
                row_style = style("text", "background")
            lines.append((marker + " " + key.ljust(12) + value, row_style))
            lines.append(("    " + impact, style("text_muted", "background")))
        lines.append(("", style("text", "background")))
        lines.append(
            (
                "s save / d diff / u revert / Enter edit / unsaved changes guard on exit",
                style("accent", "background"),
            )
        )
        return lines
    if screen == "onboarding":
        steps = ("Welcome", "Project", "Preset", "Retrieval", "Theme", "Ready")
        step_index = max(0, min(5, state.selected_candidate % len(steps)))
        lines.append(
            (
                "SETUP STEP " + str(step_index + 1) + " OF 6",
                style("text_muted", "background", ("bold",)),
            )
        )
        lines.append((steps[step_index], style("text", "background", ("bold",))))
        lines.append(("", style("text", "background")))
        details = {
            "Welcome": (
                "Welcome / truth",
                "Everything stays on this machine. No network AI, no telemetry, and no model downloads. You can change these settings later.",
            ),
            "Project": (
                "Project",
                "Choose a local folder. Existing qwan.json files are reviewed, never overwritten silently.",
            ),
            "Preset": (
                "Preset",
                "Start from local retrieval defaults for source, ingest, chunk, index, query, and grounding.",
            ),
            "Retrieval": (
                "Retrieval",
                "RAG is off by default. Top-k defaults to 8 and hybrid weights stay at lex 0.35 / sem 0.65.",
            ),
            "Theme": (
                "Theme and density",
                "Preview qwan-dark, qwan-light, qwan-high-contrast, or qwan-mono at comfortable, compact, or dense spacing.",
            ),
            "Ready": (
                "Ready",
                "Review the summary and finish. Setup writes project config atomically and marks onboarding complete.",
            ),
        }
        heading, body = details[steps[step_index]]
        lines.append((heading, style("accent", "background", ("bold",))))
        for line in _wrap_text(body, max(8, width - 4)):
            lines.append((line, style("text_muted", "background")))
        lines.append(("", style("text", "background")))
        lines.append(
            (
                "theme: "
                + state.theme
                + " / density: "
                + state.density
                + " / keymap: "
                + state.keymap_mode,
                style("text", "background"),
            )
        )
        lines.append(
            ("retrieval preset: local / RAG off / top-k 8", style("text", "background"))
        )
        lines.append(("", style("text", "background")))
        fill = glyphs.glyph("chart_block_full", "#")
        progress = " ".join(
            "[" + (fill if i <= step_index else "-") + "]" for i in range(6)
        )
        lines.append(("Progress: " + progress, style("accent", "background")))
        lines.append(
            (
                "[Continue]  b back  s skip optional setup",
                style("accent", "background", ("bold",)),
            )
        )
        return lines
    lines.append((snapshot.headline, style("text", "background")))
    return lines


def _render_context(
    canvas: CellCanvas,
    plan: LayoutPlan,
    state: UiState,
    snapshot: RetrievalSnapshot,
    spec: ScreenSpec,
    glyphs: Any,
) -> None:
    rect = plan.region("context")
    if rect.width <= 0 or rect.height <= 0:
        return
    _fill_rect(canvas, rect, style("text", "background"))
    title = spec.context_title + (" [drawer]" if plan.context_mode == "overlay" else "")
    y = _pane_title(canvas, rect, title, state, "context.content", glyphs)
    body = Rect(rect.x, y, rect.width, max(0, rect.bottom - y))
    record = snapshot.recent_queries[0] if snapshot.recent_queries else None
    if not snapshot.project_open:
        lines: List[Line] = [
            ("No project open", style("text", "background", ("bold",))),
            (
                "Open or initialize a project to inspect station details.",
                style("text_muted", "background"),
            ),
        ]
    elif snapshot.is_unavailable:
        err = snapshot.error
        code = err.code if err else "E_RETRIEVAL_UNAVAILABLE"
        lines = [
            ("error[" + code + "]", style("error", "background", ("bold",))),
            (
                "Retrieval service unavailable - open Doctor.",
                style("text_muted", "background"),
            ),
        ]
    elif spec.id == "retrieval":
        candidate = (
            record.selected_candidate(state.selected_candidate)
            if record is not None
            else None
        )
        lines = _candidate_context(candidate, state, glyphs, rect.width)
        if state.explain_visible and (
            plan.secondary_collapsed or plan.region("secondary").width == 0
        ):
            lines.append(("", style("text", "background")))
            lines.extend(_score_lines(state, record, glyphs, rect.width))
    else:
        lines = _context_lines(spec.id, state, snapshot, glyphs, rect.width)
    _scroll_lines(canvas, body, "context", lines, state, glyphs)


def _render_main(
    canvas: CellCanvas,
    plan: LayoutPlan,
    state: UiState,
    snapshot: RetrievalSnapshot,
    spec: ScreenSpec,
    glyphs: Any,
) -> None:
    rect = plan.region("main")
    _fill_rect(canvas, rect, style("text", "background"))
    if rect.width <= 0 or rect.height <= 0:
        return
    if spec.id == "home":
        _render_hero(canvas, rect, state, snapshot, glyphs)
        return
    if spec.id == "retrieval":
        _render_query_screen(canvas, plan, state, snapshot, glyphs)
        return
    if snapshot.is_unavailable and spec.spine_mode != "hidden":
        err = snapshot.error
        code = err.code if err is not None else "E_RETRIEVAL_UNAVAILABLE"
        _error_panel(
            canvas,
            rect,
            code,
            "Retrieval unavailable",
            err.detail
            if err and err.detail
            else "The local retrieval service could not report station metrics.",
            err.hint if err and err.hint else "Open Doctor to check the local service.",
            state,
            glyphs,
            retryable=True,
        )
        return
    if not snapshot.project_open and spec.id in ("ingest", "index", "inspect", "doctor"):
        _empty_panel(
            canvas,
            rect,
            "No project open",
            "Run qwan init to create qwan.json and folders, then open this screen to see local data.",
            "Initialize project",
            state,
            glyphs,
            glyph_name="ui_folder",
            focus=True,
        )
        return
    has_header = spec.id not in (
        "compiler",
        "train",
        "run",
        "chat",
        "plugins",
        "settings",
        "onboarding",
    )
    if has_header:
        _pane_title(canvas, rect, spec.primary_title, state, spec.id + ".main", glyphs)
    record = snapshot.recent_queries[0] if snapshot.recent_queries else None
    body = Rect(
        rect.x,
        rect.y + (1 if has_header else 0),
        rect.width,
        max(0, rect.height - (1 if has_header else 0)),
    )
    lines = _screen_lines(
        spec.id,
        state,
        snapshot,
        record,
        glyphs,
        body.width,
        body.height,
    )
    _scroll_lines(canvas, body, "main", lines, state, glyphs)


def _sidebar_rows(glyphs: Any) -> List[Tuple[str, str, str]]:
    glyph_names = {
        "home": "ui_home",
        "retrieval": "retrieval_search",
        "ingest": "ui_download",
        "index": "retrieval_index",
        "compiler": "ui_play",
        "train": "ui_play",
        "inspect": "ui_file",
        "run": "ui_terminal",
        "chat": "ui_file",
        "plugins": "ui_folder",
        "doctor": "success",
        "settings": "ui_settings",
        "onboarding": "ui_home",
    }
    rows: List[Tuple[str, str, str]] = []
    for route in CANONICAL_ROUTES:
        spec = SCREEN_SPECS[route]
        rows.append(
            (
                route,
                glyphs.glyph(glyph_names.get(route, "ui_file"), "?"),
                spec.title,
            )
        )
    return rows


def _render_sidebar(
    canvas: CellCanvas,
    plan: LayoutPlan,
    state: UiState,
    snapshot: RetrievalSnapshot,
    glyphs: Any,
) -> None:
    rect = plan.region("sidebar")
    if rect.width <= 0 or rect.height <= 0:
        return
    _fill_rect(canvas, rect, style("text", "surface"))
    rail = plan.sidebar_mode == "rail"
    focused = (
        state.focus_target.startswith("sidebar.")
        or state.active_region is FocusRegion.SIDEBAR
    )
    rows = _sidebar_rows(glyphs)
    y = rect.y
    if not rail:
        marker = glyphs.glyph("selected_bar", ">") if focused else " "
        canvas.put(
            rect.x,
            y,
            marker + " Workspace",
            style("focus_ring" if focused else "text", "surface", ("bold",)),
        )
        if snapshot.demo and rect.width >= 20:
            canvas.put(rect.right - 8, y, "DEMO", style("warning", "surface", ("bold",)))
        y += 1
        canvas.hline(
            rect.x,
            y,
            rect.width,
            glyphs.glyph("rule_light", "-"),
            style("border_subtle", "surface"),
        )
        y += 1
    selected_route_index = 0
    for index, (route, _glyph, _title) in enumerate(rows):
        if route == state.screen:
            selected_route_index = index
            break
    max_rows = max(0, rect.bottom - y - (0 if rail else 3))
    start = 0
    if max_rows > 0 and selected_route_index >= max_rows:
        start = selected_route_index - max_rows + 1
    for row_index, (route, glyph, title) in enumerate(rows[start : start + max_rows]):
        index = start + row_index
        selected = route == state.screen
        marker = glyphs.glyph("selected_bar", ">") if selected else " "
        if selected and focused:
            row_style = style("focus_ring", "selection_bg", ("bold", "underline"))
        elif selected:
            row_style = style("accent", "surface_raised", ("bold",))
        else:
            row_style = style("text", "surface")
        if rail:
            canvas.put(rect.x + 1, y + row_index, glyph, row_style)
            if selected:
                canvas.put(rect.x, y + row_index, marker, style("accent", "surface", ("bold",)))
        else:
            canvas.put(rect.x, y + row_index, marker, style("accent", "surface", ("bold",)))
            canvas.put(
                rect.x + 2,
                y + row_index,
                glyph + " " + title,
                row_style,
                max_width=max(0, rect.width - 3),
            )
    if not rail:
        footer_y = rect.bottom - 3
        if footer_y > y + 1:
            canvas.hline(
                rect.x,
                footer_y - 1,
                rect.width,
                glyphs.glyph("rule_light", "-"),
                style("border_subtle", "surface"),
            )
            station_id = state.station if state.station in STATION_ORDER else "index"
            station = snapshot.station(station_id)
            badge = station_badge(station.id, glyphs)
            canvas.put(
                rect.x + 1,
                footer_y,
                badge + " " + station.label + " " + station.state_word,
                style("text_muted", "surface"),
                max_width=max(0, rect.width - 2),
            )
            canvas.put(
                rect.x + 1,
                footer_y + 1,
                "g chord / Ctrl-K palette",
                style("text_subtle", "surface"),
                max_width=max(0, rect.width - 2),
            )


def draw_sidebar(
    canvas: CellCanvas,
    plan: LayoutPlan,
    state: UiState,
    snapshot: RetrievalSnapshot,
    glyphs: Any,
) -> None:
    _render_sidebar(canvas, plan, state, snapshot, glyphs)


def draw_secondary(
    canvas: CellCanvas,
    plan: LayoutPlan,
    state: UiState,
    snapshot: RetrievalSnapshot,
    glyphs: Any,
) -> None:
    spec = SCREEN_SPECS.get(state.screen) or SCREEN_SPECS["home"]
    _render_secondary(canvas, plan, state, snapshot, spec, glyphs)


def draw_context(
    canvas: CellCanvas,
    plan: LayoutPlan,
    state: UiState,
    snapshot: RetrievalSnapshot,
    glyphs: Any,
) -> None:
    spec = SCREEN_SPECS.get(state.screen) or SCREEN_SPECS["home"]
    _render_context(canvas, plan, state, snapshot, spec, glyphs)


def draw_main(
    canvas: CellCanvas,
    plan: LayoutPlan,
    state: UiState,
    snapshot: RetrievalSnapshot,
    glyphs: Any,
) -> None:
    spec = SCREEN_SPECS.get(state.screen) or SCREEN_SPECS["home"]
    _render_main(canvas, plan, state, snapshot, spec, glyphs)


__all__ = [
    "draw_context",
    "draw_main",
    "draw_secondary",
    "draw_sidebar",
]
