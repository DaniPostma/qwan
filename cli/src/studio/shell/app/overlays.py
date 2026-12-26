"""Overlay renderers for the Run 4 Studio app shell.

Overlays are painted into the single rectangle supplied by the layout plan.
The module is standard-library only and consumes semantic token names and
catalog glyph names; it never reads a clock, file, or network.
"""

from __future__ import annotations

from typing import Any, List, Optional, Sequence, Tuple

from studio.design.layout.geometry import Rect

from .canvas import CellCanvas, CellStyle, style
from .keymap import (
    ALT_ROUTES,
    GLOBAL_BINDINGS,
    HELP_TABS,
    MOUSE_HELP_ROWS,
    base_palette_actions,
    filter_palette_actions,
    help_lines_for_screen,
)
from .models import (
    ActionSpec,
    Notification,
    OverlayKind,
    ScreenSpec,
    SCREEN_SPECS,
    Severity,
    UiState,
)

Line = Tuple[str, CellStyle]


def _fit(canvas: CellCanvas, text: str, width: int, glyphs: Any) -> str:
    if width <= 0:
        return ""
    return canvas.truncate(text, width, glyphs)


def _put(
    canvas: CellCanvas,
    x: int,
    y: int,
    text: str,
    cell_style: CellStyle,
    width: int,
    glyphs: Any,
) -> int:
    if width <= 0:
        return 0
    return canvas.put(x, y, _fit(canvas, text, width, glyphs), cell_style)


def _wrap_lines(canvas: CellCanvas, text: str, width: int, glyphs: Any) -> List[str]:
    if width <= 0 or not text:
        return []
    return canvas.wrap(text, width, glyphs)


def palette_actions(state: UiState) -> List[ActionSpec]:
    """Return the ordered full palette catalog for the current screen."""

    actions = base_palette_actions(state.screen)
    if state.last_action:
        for action in actions:
            if action.id == state.last_action:
                ordered = [action] + [item for item in actions if item.id != action.id]
                return ordered
    return actions


def palette_visible_actions(state: UiState) -> List[ActionSpec]:
    """Return actions matching the palette query in deterministic order."""

    return filter_palette_actions(palette_actions(state), state.overlay_query)


def _draw_frame(
    canvas: CellCanvas,
    rect: Rect,
    title: str,
    glyphs: Any,
    *,
    style_name: str = "overlay",
) -> Rect:
    canvas.fill(
        rect.x,
        rect.y,
        rect.width,
        rect.height,
        " ",
        style("text", style_name),
    )
    canvas.box(
        rect.x,
        rect.y,
        rect.width,
        rect.height,
        glyphs,
        style("border_strong", style_name),
        fill_style=style("text", style_name),
        title=title,
        title_style=style("accent", style_name, ("bold",)),
    )
    return Rect(rect.x + 2, rect.y + 1, max(0, rect.width - 4), max(0, rect.height - 2))


def _button(
    canvas: CellCanvas,
    x: int,
    y: int,
    label: str,
    focused: bool,
    glyphs: Any,
    *,
    destructive: bool = False,
    width: int = 0,
) -> int:
    text = "[ " + label + " ]"
    text_width = canvas.text_width(text)
    if width > 0:
        text = _fit(canvas, text, width, glyphs)
    if focused:
        cell_style = style(
            "focus_ring",
            "selection_bg",
            ("bold", "underline"),
        )
    elif destructive:
        cell_style = style("error", "overlay", ("bold",))
    else:
        cell_style = style("accent", "overlay", ("bold",))
    canvas.put(x, y, text, cell_style)
    return x + text_width + 2


def _draw_palette(
    canvas: CellCanvas,
    rect: Rect,
    state: UiState,
    glyphs: Any,
) -> None:
    inner = _draw_frame(canvas, rect, "Commands", glyphs)
    if inner.width <= 0 or inner.height <= 0:
        return
    x = inner.x
    y = inner.y
    width = inner.width
    query = state.overlay_query
    input_style = style("focus_ring", "inset", ("bold",))
    canvas.fill(x, y, width, 1, " ", input_style)
    prefix = ":" if query.startswith(":") else glyphs.glyph("caret_right", ">")
    caret = "|" if getattr(glyphs, "ascii_mode", False) else glyphs.glyph("chart_block_full", "|")
    shown = query + caret
    _put(canvas, x + 1, y, prefix + " " + shown, input_style, width - 2, glyphs)
    y += 1
    if y >= inner.bottom:
        return
    _put(
        canvas,
        x,
        y,
        "Type to filter / Up-Down select / Enter run / Esc close",
        style("text_subtle", "overlay"),
        width,
        glyphs,
    )
    y += 1
    if y < inner.bottom:
        canvas.hline(x, y, width, glyphs.glyph("box_h", "-"), style("border_subtle", "overlay"))
        y += 1
    actions = palette_visible_actions(state)
    footer_height = 2 if inner.height >= 10 else 1
    list_bottom = max(y, inner.bottom - footer_height)
    if not actions:
        _put(
            canvas,
            x + 1,
            y,
            "No commands match the current query",
            style("text_muted", "overlay", ("bold",)),
            width - 2,
            glyphs,
        )
        y = min(inner.bottom, y + 2)
        _put(
            canvas,
            x + 1,
            y,
            "Clear the search or press Esc to close.",
            style("text_muted", "overlay"),
            width - 2,
            glyphs,
        )
        return

    selected = max(0, min(state.overlay_index, len(actions) - 1))
    row_height = 2 if inner.height >= 14 else 1
    if row_height == 2:
        visible_rows = max(1, (list_bottom - y) // 2)
    else:
        visible_rows = max(1, list_bottom - y)
    start = 0
    if selected >= visible_rows:
        start = selected - visible_rows + 1
    row = 0
    last_group = ""
    for index in range(start, min(len(actions), start + visible_rows)):
        action = actions[index]
        if y + row * row_height >= list_bottom:
            break
        if action.group != last_group:
            last_group = action.group
            _put(
                canvas,
                x,
                y + row * row_height,
                action.group,
                style("text_subtle", "overlay", ("bold",)),
                width,
                glyphs,
            )
            row += 1
            if y + row * row_height >= list_bottom:
                break
        is_selected = index == selected
        is_disabled = not action.enabled
        if is_selected:
            row_style = style("focus_ring", "selection_bg", ("bold", "underline"))
        elif is_disabled:
            row_style = style("text_subtle", "overlay", ("dim",))
        else:
            row_style = style("text", "overlay")
        row_y = y + row * row_height
        if is_selected:
            canvas.fill(x, row_y, width, 1, " ", style(row_style.fg, row_style.bg, row_style.attrs))
            if row_height == 2 and row_y + 1 < list_bottom:
                canvas.fill(
                    x,
                    row_y + 1,
                    width,
                    1,
                    " ",
                    style("text_muted", "selection_bg"),
                )
        marker = glyphs.glyph("selected_bar", ">") if is_selected else " "
        key = action.key
        key_text = ("  " + key) if key else ""
        label_width = max(4, width - canvas.text_width(key_text) - 3)
        label = marker + " " + action.label
        _put(canvas, x, row_y, label, row_style, label_width, glyphs)
        if key_text:
            canvas.put_right(
                x + width,
                row_y,
                key_text,
                style("accent", "overlay", ("bold",)) if is_selected else style("text_muted", "overlay"),
                min_x=x + label_width,
            )
        if row_height == 2 and row_y + 1 < list_bottom:
            detail = action.description
            if is_disabled and action.disabled_reason:
                detail = "disabled: " + action.disabled_reason
            _put(
                canvas,
                x + 3,
                row_y + 1,
                detail,
                style("text_muted", "selection_bg" if is_selected else "overlay"),
                width - 3,
                glyphs,
            )
        row += 1

    selected_action = actions[selected]
    if inner.height >= 8:
        footer_y = inner.bottom - 1
        detail = selected_action.description
        if not selected_action.enabled and selected_action.disabled_reason:
            detail = "Disabled: " + selected_action.disabled_reason
        detail_style = (
            style("warning", "overlay", ("bold",))
            if not selected_action.enabled
            else style("text_muted", "overlay")
        )
        _put(canvas, x, footer_y, detail, detail_style, width, glyphs)
    _put(
        canvas,
        x,
        inner.bottom - (2 if inner.height >= 8 else 1),
        str(selected + 1) + " of " + str(len(actions)) + " commands",
        style("text_subtle", "overlay"),
        width,
        glyphs,
    )


def _help_body_lines(state: UiState, glyphs: Any) -> List[Line]:
    tab_index = max(0, min(state.help_tab, len(HELP_TABS) - 1))
    tab = HELP_TABS[tab_index]
    spec: ScreenSpec = SCREEN_SPECS.get(state.screen) or SCREEN_SPECS["home"]
    lines: List[Line] = []
    heading_style = style("accent", "overlay", ("bold",))
    body_style = style("text", "overlay")
    muted_style = style("text_muted", "overlay")
    key_style = style("accent", "overlay", ("bold",))
    if tab == "Overview":
        lines.append(("Studio workspace", heading_style))
        lines.append(
            (
                "Studio is a local terminal workspace for retrieval, indexing, chat, runs, and diagnostics.",
                body_style,
            )
        )
        lines.append(("Current screen: " + spec.title, body_style))
        for line in _wrap_text(spec.summary, 72):
            lines.append((line, muted_style))
        lines.append(("Access and truth", heading_style))
        lines.append(("Everything stays on this machine. No network AI or telemetry is started by the shell.", muted_style))
        lines.append(("Theme: " + state.theme + " / density " + state.density + " / keymap " + state.keymap_mode, muted_style))
        lines.append(("Press Ctrl-K for every command, or F8 for notification history.", muted_style))
    elif tab == "Navigation":
        lines.append(("Global keys", heading_style))
        for keys, description in GLOBAL_BINDINGS:
            lines.append((keys.ljust(22) + description, body_style))
        lines.append(("Direct routes", heading_style))
        for key in sorted(ALT_ROUTES):
            lines.append((key.ljust(22) + ALT_ROUTES[key], body_style))
        lines.append(("g chord", heading_style))
        lines.append(("g then g home / g d doctor / g i ingest / g q query / g x index", body_style))
        lines.append(("g c compiler / g t train / g s settings / g p plugins / g e trace", body_style))
        lines.append(("Chords wait 800 ms and cancel with Esc or an invalid second key.", muted_style))
    elif tab == "Screen":
        lines.append((spec.title + " shortcuts", heading_style))
        for line in help_lines_for_screen(spec.id):
            lines.append((line, body_style))
        lines.append(("Tab moves focus, Enter opens, Space selects, and Esc returns.", muted_style))
        lines.append(("Every screen action is also available from Ctrl-K commands.", muted_style))
    elif tab == "Commands":
        lines.append(("Command schema", heading_style))
        for action in palette_actions(state):
            key = (" [" + action.key + "]") if action.key else ""
            state_word = "" if action.enabled else " (disabled: " + (action.disabled_reason or "unavailable") + ")"
            lines.append((action.label + key + state_word, body_style))
            lines.append(("    " + action.description, muted_style))
    else:
        lines.append(("Mouse", heading_style))
        for label, description in MOUSE_HELP_ROWS:
            lines.append((label.ljust(20) + description, body_style))
        lines.append(("Keys", heading_style))
        lines.append(("Ctrl-K commands / ? or F1 help / Esc close overlay", body_style))
        lines.append(("Tab focus / Shift-Tab back / F6 next region / Shift-F6 previous region", body_style))
        lines.append(("Ctrl-B sidebar / Ctrl-\\ context / F2 theme / Ctrl-Y density", body_style))
        lines.append(("Ctrl-R refresh / Ctrl-L redraw / F8 notifications / Ctrl-Q quit", body_style))
        lines.append(("Screen-reader mode uses the linear station list and ASCII fallback when needed.", muted_style))
    return lines


def _wrap_text(text: str, width: int) -> List[str]:
    words = str(text or "").split()
    if not words:
        return [""]
    width = max(8, width)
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


def _draw_help(
    canvas: CellCanvas,
    rect: Rect,
    state: UiState,
    glyphs: Any,
) -> None:
    inner = _draw_frame(canvas, rect, "Help", glyphs)
    if inner.width <= 0 or inner.height <= 0:
        return
    x = inner.x
    y = inner.y
    width = inner.width
    tab_index = max(0, min(state.help_tab, len(HELP_TABS) - 1))
    cursor = x
    for index, label in enumerate(HELP_TABS):
        text = "[" + label + "]"
        if index == tab_index:
            cell_style = style("focus_ring", "selection_bg", ("bold", "underline"))
        else:
            cell_style = style("text_muted", "overlay")
        text_width = canvas.text_width(text)
        if cursor + text_width > x + width:
            break
        canvas.put(cursor, y, text, cell_style)
        cursor += text_width + 1
    y += 1
    if y >= inner.bottom:
        return
    search_style = style("focus_ring", "inset", ("bold",))
    canvas.fill(x, y, width, 1, " ", search_style)
    caret = "|" if getattr(glyphs, "ascii_mode", False) else glyphs.glyph("chart_block_full", "|")
    search = state.help_search
    _put(canvas, x + 1, y, "Search: " + search + caret, search_style, width - 2, glyphs)
    y += 1
    if y < inner.bottom:
        canvas.hline(x, y, width, glyphs.glyph("box_h", "-"), style("border_subtle", "overlay"))
        y += 1
    lines = _help_body_lines(state, glyphs)
    query = state.help_search.strip().lower()
    if query:
        lines = [
            (text, cell_style)
            for text, cell_style in lines
            if query in text.lower()
        ]
        if not lines:
            lines = [
                (
                    'No help entries match "' + state.help_search + '"',
                    style("text_muted", "overlay", ("bold",)),
                )
            ]
    footer_rows = 2 if inner.height >= 9 else 1
    body_bottom = max(y, inner.bottom - footer_rows)
    wrapped: List[Line] = []
    for text, cell_style in lines:
        for piece in _wrap_lines(canvas, text, width, glyphs) or [""]:
            wrapped.append((piece, cell_style))
    offset = max(0, int(state.overlay_index)) if state.overlay_query == "__help_scroll__" else 0
    if offset >= len(wrapped):
        offset = 0
    row = 0
    for text, cell_style in wrapped[offset : offset + max(0, body_bottom - y)]:
        _put(canvas, x, y + row, text, cell_style, width, glyphs)
        row += 1
    _put(
        canvas,
        x,
        inner.bottom - 1,
        "Tab or 1-5 switch tabs / type to search / Esc close help",
        style("text_subtle", "overlay"),
        width,
        glyphs,
    )


def _notification_line(
    item: Notification,
    glyphs: Any,
    selected: bool,
    width: int,
) -> Tuple[str, CellStyle]:
    glyph = glyphs.glyph(item.severity.glyph_name, "?")
    prefix = ("[" + str(item.seq) + "] " if item.seq else "") + glyph + " " + item.severity.value + " "
    body = item.message
    if item.code:
        body = "error[" + item.code + "] " + body
    if item.sticky:
        body += " (sticky)"
    marker = glyphs.glyph("selected_bar", ">") + " " if selected else "  "
    if selected:
        cell_style = style("focus_ring", "selection_bg", ("bold", "underline"))
    else:
        cell_style = style(item.severity.token, "overlay", ("bold",) if item.severity is Severity.ERROR else ())
    return marker + prefix + body, cell_style


def _draw_notifications(
    canvas: CellCanvas,
    rect: Rect,
    state: UiState,
    glyphs: Any,
) -> None:
    inner = _draw_frame(canvas, rect, "Notifications", glyphs)
    if inner.width <= 0 or inner.height <= 0:
        return
    x = inner.x
    y = inner.y
    width = inner.width
    items = list(reversed(state.notifications))
    if not items:
        _put(
            canvas,
            x + 1,
            y,
            "No notifications yet",
            style("text_muted", "overlay", ("bold",)),
            width - 2,
            glyphs,
        )
        _put(
            canvas,
            x + 1,
            y + 2,
            "Errors, warnings, and completed jobs will appear here.",
            style("text_muted", "overlay"),
            width - 2,
            glyphs,
        )
    else:
        selected = max(0, min(state.overlay_index, len(items) - 1))
        footer_rows = 2 if inner.height >= 9 else 1
        list_bottom = max(y, inner.bottom - footer_rows)
        visible = max(1, list_bottom - y)
        start = max(0, selected - visible + 1)
        for row, item in enumerate(items[start : start + visible]):
            index = start + row
            text, cell_style = _notification_line(item, glyphs, index == selected, width)
            row_y = y + row
            if index == selected:
                canvas.fill(x, row_y, width, 1, " ", style(cell_style.fg, cell_style.bg, cell_style.attrs))
            _put(canvas, x, row_y, text, cell_style, width, glyphs)
        count_text = str(selected + 1) + " of " + str(len(items)) + " notifications / unread " + str(state.unread_notifications)
        _put(
            canvas,
            x,
            inner.bottom - 2 if inner.height >= 9 else inner.bottom - 1,
            count_text,
            style("text_subtle", "overlay"),
            width,
            glyphs,
        )
    _put(
        canvas,
        x,
        inner.bottom - 1,
        "Up-Down select / c clear all / Esc close",
        style("text_subtle", "overlay"),
        width,
        glyphs,
    )


def _draw_confirm(
    canvas: CellCanvas,
    rect: Rect,
    state: UiState,
    glyphs: Any,
) -> None:
    title = state.modal_title or ("Confirm action" if not state.modal_destructive else "Confirm destructive action")
    inner = _draw_frame(canvas, rect, title, glyphs)
    if inner.width <= 0 or inner.height <= 0:
        return
    x = inner.x
    y = inner.y
    width = inner.width
    icon = glyphs.glyph("warning" if state.modal_destructive else "info", "!")
    head_style = style("error" if state.modal_destructive else "text", "overlay", ("bold",))
    _put(canvas, x, y, icon + " " + (state.modal_title or title), head_style, width, glyphs)
    y += 1
    message = state.modal_message or "Apply this action?"
    for piece in _wrap_lines(canvas, message, width, glyphs):
        if y >= inner.bottom - 3:
            break
        _put(canvas, x, y, piece, style("text", "overlay"), width, glyphs)
        y += 1
    if state.modal_destructive and y < inner.bottom - 3:
        _put(
            canvas,
            x,
            y,
            "This changes local data and requires deliberate confirmation.",
            style("warning", "overlay"),
            width,
            glyphs,
        )
        y += 1
    button_y = inner.bottom - 2
    focus = 0 if state.modal_focus <= 0 else 1
    cancel_style = (
        style("focus_ring", "selection_bg", ("bold", "underline"))
        if focus == 0
        else style("text", "overlay", ("bold",))
    )
    canvas.put(x, button_y, "[ Cancel ]", cancel_style)
    confirm_label = state.modal_confirm_label or "Confirm"
    confirm_x = x + canvas.text_width("[ Cancel ]") + 2
    confirm_width = max(4, x + width - confirm_x)
    _button(
        canvas,
        confirm_x,
        button_y,
        confirm_label,
        focus == 1,
        glyphs,
        destructive=state.modal_destructive,
        width=confirm_width,
    )
    _put(
        canvas,
        x,
        inner.bottom - 1,
        "Tab or Left-Right switch focus / Enter activate / Esc cancel",
        style("text_subtle", "overlay"),
        width,
        glyphs,
    )


def _draw_input(
    canvas: CellCanvas,
    rect: Rect,
    state: UiState,
    glyphs: Any,
) -> None:
    title = state.modal_title or "Input"
    inner = _draw_frame(canvas, rect, title, glyphs)
    if inner.width <= 0 or inner.height <= 0:
        return
    x = inner.x
    y = inner.y
    width = inner.width
    label = state.input_label or "Value"
    _put(canvas, x, y, label, style("text", "overlay", ("bold",)), width, glyphs)
    y += 1
    if y < inner.bottom:
        field_style = style("focus_ring", "inset", ("bold",))
        canvas.fill(x, y, width, 1, " ", field_style)
        caret = "|" if getattr(glyphs, "ascii_mode", False) else glyphs.glyph("chart_block_full", "|")
        value = state.input_value
        cursor = max(0, min(state.input_cursor, len(value)))
        shown = value[:cursor] + caret + value[cursor:]
        _put(canvas, x + 1, y, shown, field_style, width - 2, glyphs)
        y += 1
    if y < inner.bottom - 2:
        _put(
            canvas,
            x,
            y,
            "Enter submit / Esc cancel / Ctrl-U clear field",
            style("text_muted", "overlay"),
            width,
            glyphs,
        )
    button_y = inner.bottom - 2
    focus = 0 if state.modal_focus <= 0 else 1
    canvas.put(
        x,
        button_y,
        "[ Cancel ]",
        style("focus_ring", "selection_bg", ("bold", "underline"))
        if focus == 0
        else style("text", "overlay", ("bold",)),
    )
    confirm_x = x + canvas.text_width("[ Cancel ]") + 2
    submit_label = state.modal_confirm_label or "Submit"
    _button(
        canvas,
        confirm_x,
        button_y,
        submit_label,
        focus == 1,
        glyphs,
        width=max(4, x + width - confirm_x),
    )
    _put(
        canvas,
        x,
        inner.bottom - 1,
        "Tab switches between the field and submit controls",
        style("text_subtle", "overlay"),
        width,
        glyphs,
    )


def draw_overlay(
    canvas: CellCanvas,
    plan: Any,
    state: UiState,
    glyphs: Any,
) -> None:
    """Paint the active overlay, scrim, and modal frame."""

    if state.overlay is OverlayKind.NONE or not plan.overlays:
        return
    scrim = plan.scrim
    if scrim.width > 0 and scrim.height > 0:
        canvas.style_rect(
            scrim.x,
            scrim.y,
            scrim.width,
            scrim.height,
            style("text_muted", "scrim"),
        )
    rect = plan.overlays[0]
    if rect.width <= 0 or rect.height <= 0:
        return
    if state.overlay is OverlayKind.PALETTE:
        _draw_palette(canvas, rect, state, glyphs)
    elif state.overlay is OverlayKind.HELP:
        _draw_help(canvas, rect, state, glyphs)
    elif state.overlay is OverlayKind.NOTIFICATIONS:
        _draw_notifications(canvas, rect, state, glyphs)
    elif state.overlay is OverlayKind.CONFIRM:
        _draw_confirm(canvas, rect, state, glyphs)
    elif state.overlay is OverlayKind.INPUT:
        _draw_input(canvas, rect, state, glyphs)


def overlay_summary(state: UiState) -> str:
    """Plain accessible summary for the currently active overlay."""

    if state.overlay is OverlayKind.NONE:
        return ""
    if state.overlay is OverlayKind.PALETTE:
        actions = palette_visible_actions(state)
        selected = max(0, min(state.overlay_index, len(actions) - 1)) if actions else -1
        if selected >= 0:
            action = actions[selected]
            return (
                "Command palette, "
                + str(len(actions))
                + " results, selected "
                + action.label
                + (", disabled: " + action.disabled_reason if not action.enabled else "")
            )
        return "Command palette, no results"
    if state.overlay is OverlayKind.HELP:
        tab = HELP_TABS[max(0, min(state.help_tab, len(HELP_TABS) - 1))]
        return "Help overlay, tab " + tab + ", screen " + state.screen
    if state.overlay is OverlayKind.NOTIFICATIONS:
        return "Notifications overlay, " + str(len(state.notifications)) + " items"
    if state.overlay is OverlayKind.CONFIRM:
        return (
            "Confirmation dialog, "
            + (state.modal_title or "Confirm action")
            + ", initial focus "
            + ("Cancel" if state.modal_focus <= 0 else (state.modal_confirm_label or "Confirm"))
        )
    if state.overlay is OverlayKind.INPUT:
        return "Input dialog, " + (state.input_label or "Value")
    return ""


__all__ = [
    "draw_overlay",
    "overlay_summary",
    "palette_actions",
    "palette_visible_actions",
]
