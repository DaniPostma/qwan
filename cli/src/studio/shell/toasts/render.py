"""Canvas renderers for the Run 4 toast stack and notification center.

All colour comes from semantic tokens resolved by a :class:`StyleResolver`
(including ANSI-16 and monochrome tiers) and all symbols come from
:class:`ShellGlyphs` (Unicode or ASCII).  Severity, unread, sticky, selected,
loading, empty, error, and help states always carry text words or glyphs in
addition to colour.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional, Sequence

from ..canvas import Canvas
from ..glyphs import (
    ShellGlyphs,
    pad,
    text_width,
    truncate,
    wrap,
)
from ..layout import LayoutPlan, modal_geometry, toast_rect
from ..models import Rect, Tone
from ..theme import ColorTier, ShellStyle, ShellTheme, StyleResolver, resolve_theme
from .center import NotificationCenter
from .help import center_help_lines
from .models import Severity, Toast, ToastAction, effective_shortcuts, short_timestamp
from .queue import ToastQueue


@dataclass
class ToastRenderKit:
    """Minimal kit accepted by the toast renderers."""

    resolver: StyleResolver
    glyphs: ShellGlyphs

    def s(self, **kwargs: Any) -> ShellStyle:
        return self.resolver.style(**kwargs)

    def tone(self, tone: Tone, *, bold: bool = False) -> ShellStyle:
        return self.resolver.tone(tone, bold=bold)


def make_kit(
    theme: Optional[ShellTheme] = None,
    *,
    tier: Any = None,
    ascii: bool = False,
    no_color: bool = False,
    glyphs: Optional[ShellGlyphs] = None,
) -> ToastRenderKit:
    """Build a render kit for a colour tier (``ansi16`` for 16-colour fallback)."""

    resolved_theme = theme or resolve_theme()
    parsed_tier = ColorTier.parse(tier) if tier is not None else ColorTier.TRUECOLOR
    resolver = StyleResolver(resolved_theme, tier=parsed_tier, no_color=no_color)
    return ToastRenderKit(
        resolver=resolver,
        glyphs=glyphs or ShellGlyphs(ascii=ascii),
    )


def _kit_or_default(kit: Optional[Any]) -> Any:
    return kit if kit is not None else make_kit()


SEVERITY_TOKENS = {
    Severity.INFO: "info",
    Severity.SUCCESS: "success",
    Severity.WARNING: "warning",
    Severity.ERROR: "error",
}


def _severity_token(severity: Severity) -> str:
    return SEVERITY_TOKENS.get(severity, "text_muted")


def _plan_topbar_height(plan: Any) -> int:
    topbar = getattr(plan, "topbar", None)
    height = getattr(topbar, "height", None)
    if height is not None:
        return max(0, int(height))
    row = getattr(plan, "topbar_height", None)
    if row is not None:
        return max(0, int(row))
    return 2


@dataclass(frozen=True)
class ToastActionHit:
    """Clickable action-button rectangle within one toast card."""

    action: ToastAction
    shortcut: str
    rect: Rect


def _toast_meta(toast: Toast) -> str:
    bits: list[str] = []
    if toast.sticky or toast.is_error:
        bits.append("sticky")
    elif toast.paused:
        bits.append("paused")
    else:
        bits.append(f"{max(0, int(round(toast.remaining_ms / 1000.0)))}s")
    if toast.paused and toast.sticky:
        bits.append("paused")
    if toast.count > 1:
        bits.append(f"x{toast.count}")
    if toast.progress is not None:
        bits.append(f"{int(round(max(0.0, min(1.0, toast.progress)) * 100))}%")
    return " ".join(bits)


def _toast_meta_display(
    toast: Toast,
    inner_width: int,
    glyphs: ShellGlyphs,
) -> tuple[str, int]:
    meta = _toast_meta(toast)
    if not meta or inner_width <= 0:
        return "", 0
    if text_width(meta) > inner_width:
        meta = truncate(meta, inner_width, glyphs.ellipsis)
    return meta, min(inner_width, text_width(meta))


def toast_action_layout(
    toast: Toast,
    rect: Rect,
    glyphs: ShellGlyphs,
    *,
    reserve_right: Optional[int] = None,
) -> list[ToastActionHit]:
    """Compute action-button hit rectangles shared by rendering and clicks."""

    if rect.is_empty or rect.height < 4 or not toast.actions:
        return []
    row_y = rect.y + 2
    if row_y >= rect.bottom - 1:
        return []
    inner_x = rect.x + 2
    inner_right = rect.right - 2
    inner_width = inner_right - inner_x
    if inner_width <= 0:
        return []
    if reserve_right is not None:
        reserve = reserve_right
    else:
        _meta, meta_w = _toast_meta_display(toast, inner_width, glyphs)
        reserve = (meta_w + 1) if meta_w and meta_w < inner_width else (inner_width if meta_w else 0)
    limit = max(inner_x, inner_right - reserve)
    sep = " " + glyphs.glyph("separator") + " "
    sep_width = text_width(sep)
    cursor = inner_x
    hits: list[ToastActionHit] = []
    for action, shortcut in effective_shortcuts(toast.actions):
        label = action.label
        if action.disabled:
            label = f"{label} (disabled)"
        hint = glyphs.hint_pair(shortcut, label) if shortcut else label
        hint_width = text_width(hint)
        needed = hint_width + (sep_width if hits else 0)
        if cursor + needed > limit:
            break
        if hits:
            cursor += sep_width
        hits.append(
            ToastActionHit(
                action=action,
                shortcut=shortcut,
                rect=Rect(cursor, row_y, hint_width, 1),
            )
        )
        cursor += hint_width
    return hits


def _as_toast_list(source: Any) -> tuple[list[Toast], int]:
    if isinstance(source, ToastQueue):
        return source.visible, source.config.max_visible
    return list(source or ()), 4


def draw_toast_stack(
    canvas: Canvas,
    plan: Any,
    source: Any,
    kit: Optional[Any] = None,
    *,
    max_visible: Optional[int] = None,
) -> None:
    """Draw newest-first toast cards; *source* is a queue or toast sequence."""

    kit = _kit_or_default(kit)
    glyphs = kit.glyphs
    toasts, configured_max = _as_toast_list(source)
    limit = configured_max if max_visible is None else max(1, int(max_visible))
    width = int(getattr(plan, "width", canvas.width))
    height = int(getattr(plan, "height", canvas.height))
    topbar_height = _plan_topbar_height(plan)
    for index, toast in enumerate(toasts[:limit]):
        rect = toast_rect(
            index,
            width,
            height,
            topbar_height=topbar_height,
            max_visible=limit,
        )
        if rect.is_empty or rect.y >= height:
            continue
        token = _severity_token(toast.severity)
        bg = "surface_raised"
        fill_style = kit.s(fg="text_primary", bg=bg)
        border_style = kit.s(
            fg=token,
            bg=bg,
            bold=toast.severity in (Severity.WARNING, Severity.ERROR),
        )
        glyph = glyphs.tone_glyph(toast.tone)
        title = truncate(
            f" {glyph} {toast.severity.word.upper()} {toast.title} ",
            max(4, rect.width - 2),
            glyphs.ellipsis,
        )
        canvas.draw_box(
            rect,
            title=title,
            fill_style=fill_style,
            border_style=border_style,
        )
        inner_x = rect.x + 2
        inner_width = max(0, rect.width - 4)
        if inner_width <= 0:
            continue
        row1 = rect.y + 1
        row2 = rect.y + 2
        can_row2 = row2 < rect.bottom - 1
        body_style = kit.s(
            fg="text_secondary" if not toast.dismissed else "text_muted",
            bg=bg,
        )
        progress_style = kit.s(fg=token, bg=bg, bold=True)
        if can_row2:
            if toast.progress is not None:
                clamped = max(0.0, min(1.0, float(toast.progress)))
                bar_width = max(4, min(12, inner_width // 3))
                pct = int(round(clamped * 100))
                prog_text = f"{glyphs.progress_bar(clamped, bar_width)} {pct}%"
                if toast.progress_label:
                    prog_text = f"{prog_text} {toast.progress_label}"
                prog_w = min(inner_width, text_width(prog_text))
                prog_draw = truncate(prog_text, prog_w, glyphs.ellipsis)
                if toast.body:
                    body_w = inner_width - prog_w - 1
                    if body_w >= 4:
                        canvas.put(
                            inner_x,
                            row1,
                            truncate(toast.body, body_w, glyphs.ellipsis),
                            body_style,
                            max_width=body_w,
                        )
                        canvas.put(
                            inner_x + inner_width - prog_w,
                            row1,
                            prog_draw,
                            progress_style,
                            max_width=prog_w,
                        )
                    else:
                        canvas.put(inner_x, row1, prog_draw, progress_style, max_width=inner_width)
                else:
                    canvas.put(inner_x, row1, prog_draw, progress_style, max_width=inner_width)
            elif toast.body:
                canvas.put(
                    inner_x,
                    row1,
                    wrap(toast.body, inner_width, max_lines=1)[0] if inner_width > 0 else "",
                    body_style,
                    max_width=inner_width,
                )
            elif toast.progress_label:
                canvas.put(
                    inner_x,
                    row1,
                    toast.progress_label,
                    body_style,
                    max_width=inner_width,
                )

            meta, meta_w = _toast_meta_display(toast, inner_width, glyphs)
            # Draw action hints into their computed hit rectangles.  Meta is
            # right-aligned at the card edge, actions occupy the left side.
            hits = toast_action_layout(toast, rect, glyphs)
            sep = " " + glyphs.glyph("separator") + " "
            sep_w = text_width(sep)
            for hit_index, hit in enumerate(hits):
                if hit_index:
                    sep_x = hit.rect.x - sep_w
                    if sep_x >= inner_x:
                        canvas.put(
                            sep_x,
                            row2,
                            sep,
                            kit.s(fg="text_subtle", bg=bg),
                            max_width=sep_w,
                        )
                action_token = (
                    "error" if hit.action.destructive else "accent"
                )
                style = kit.s(
                    fg="text_subtle" if hit.action.disabled else action_token,
                    bg=bg,
                    underline=not hit.action.disabled,
                    dim=hit.action.disabled,
                    bold=hit.action.destructive and not hit.action.disabled,
                )
                label = hit.action.label + (" (disabled)" if hit.action.disabled else "")
                hint = (
                    glyphs.hint_pair(hit.shortcut, label)
                    if hit.shortcut
                    else label
                )
                canvas.put(
                    hit.rect.x,
                    hit.rect.y,
                    hint,
                    style,
                    max_width=hit.rect.width,
                )
            # Place meta at the right edge.
            if meta and meta_w > 0:
                meta_x = inner_x + inner_width - meta_w
                canvas.put(
                    meta_x,
                    row2,
                    truncate(meta, meta_w, glyphs.ellipsis),
                    kit.s(fg="text_muted", bg=bg),
                    max_width=meta_w,
                )
            elif not toast.body and not toast.actions and not toast.progress_label and toast.progress is None:
                source_text = f"{toast.source} {short_timestamp(toast.created_at)}"
                canvas.put(
                    inner_x,
                    row1,
                    truncate(source_text, inner_width, glyphs.ellipsis),
                    kit.s(fg="text_muted", bg=bg),
                    max_width=inner_width,
                )


# ---------------------------------------------------------------------------
# Notification center
# ---------------------------------------------------------------------------

def _hint_text(glyphs: ShellGlyphs, key: str, label: str) -> str:
    return f"{glyphs.keycap(key)} {label}"


def _select_hints(
    glyphs: ShellGlyphs,
    items: Sequence[tuple[str, str, str]],
    width: int,
) -> list[tuple[str, str, str, str]]:
    """Choose hint items that fit, always reserving the ``close`` hint."""

    if width <= 0:
        return []
    sep = " " + glyphs.glyph("separator") + " "
    sep_w = text_width(sep)
    close_item = next((item for item in items if item[0] == "close"), None)
    decorated: list[tuple[str, str, str, str, int]] = []
    for token, key, label in items:
        text = _hint_text(glyphs, key, label)
        decorated.append((token, key, label, text, text_width(text)))
    close = next((entry for entry in decorated if entry[0] == "close"), None)
    used = close[4] if close is not None else 0
    if used > width:
        return []
    chosen: list[tuple[str, str, str, str, int]] = []
    for entry in decorated:
        if entry is close or entry[0] == "close":
            continue
        has_tail = bool(chosen) or close is not None
        needed = entry[4] + (sep_w if has_tail else 0)
        if used + needed > width:
            continue
        chosen.append(entry)
        used += needed
    if close is not None:
        chosen.append(close)
    return [(token, key, label, text) for token, key, label, text, _ in chosen]


def _draw_hint_row(
    canvas: Canvas,
    x: int,
    y: int,
    width: int,
    items: Sequence[tuple[str, str, str]],
    kit: Any,
    *,
    bg: str,
    record_hits: Optional[list[tuple[str, Rect]]] = None,
) -> None:
    if width <= 0:
        return
    glyphs = kit.glyphs
    selected = _select_hints(glyphs, items, width)
    if not selected:
        return
    sep = " " + glyphs.glyph("separator") + " "
    sep_w = text_width(sep)
    cursor = x
    for index, (token, key, label, text) in enumerate(selected):
        if index:
            canvas.put(cursor, y, sep, kit.s(fg="text_subtle", bg=bg), max_width=separator_width(glyphs))
            cursor += sep_w
        if cursor + text_width(text) > x + width:
            break
        canvas.put(cursor, y, text, kit.s(fg="text_muted", bg=bg), max_width=x + width - cursor)
        if record_hits is not None and token:
            record_hits.append((token, Rect(cursor, y, text_width(text), 1)))
        cursor += text_width(text)


def separator_width(glyphs: ShellGlyphs) -> int:
    return text_width(" " + glyphs.glyph("separator") + " ")


def _center_row(
    canvas: Canvas,
    y: int,
    inner_x: int,
    inner_width: int,
    toast: Toast,
    *,
    selected: bool,
    kit: Any,
    glyphs: ShellGlyphs,
) -> None:
    bg = "selection" if selected else "elevated"
    if selected:
        canvas.fill(
            Rect(inner_x, y, inner_width, 1),
            " ",
            kit.s(fg="text_primary", bg=bg),
        )
    token = _severity_token(toast.severity)
    cursor = inner_x
    marker = glyphs.glyph("active_bar") if selected else " "
    canvas.put(cursor, y, marker, kit.s(fg="accent", bg=bg, bold=True), max_width=1)
    cursor += 1
    canvas.put(cursor, y, " ", kit.s(fg="text_primary", bg=bg), max_width=1)
    cursor += 1
    glyph = glyphs.tone_glyph(toast.tone)
    canvas.put(
        cursor,
        y,
        f"{glyph} ",
        kit.s(fg=token, bg=bg, bold=True),
        max_width=2,
    )
    cursor += 2
    word = pad(toast.severity.word.upper(), 8)
    canvas.put(
        cursor,
        y,
        word,
        kit.s(fg=token, bg=bg, bold=selected),
        max_width=8,
    )
    cursor += 8
    if inner_width >= 40:
        unread_text = "unread" if not toast.read else "      "
        canvas.put(
            cursor,
            y,
            unread_text,
            kit.s(fg="accent" if not toast.read else "text_subtle", bg=bg, bold=not toast.read),
            max_width=6,
        )
        cursor += 7
    show_time = inner_width >= 30
    timestamp = short_timestamp(toast.created_at) if show_time else ""
    time_w = text_width(timestamp) if show_time else 0
    if show_time and time_w:
        time_x = inner_x + inner_width - time_w
        if time_x > cursor:
            canvas.put(
                time_x,
                y,
                timestamp,
                kit.s(fg="text_muted", bg=bg),
                max_width=time_w,
            )
    title_right = inner_x + inner_width - (time_w + 1 if show_time and time_w else 0)
    title_width = max(0, title_right - cursor)
    if title_width > 0:
        composed = toast.title
        if toast.body:
            composed = f"{composed}: {toast.body}"
        if toast.code:
            composed = f"{composed} [{toast.code}]"
        if toast.sticky and not toast.dismissed:
            composed = f"{composed} [sticky]"
        dim = toast.dismissed or toast.resolved
        style = kit.s(
            fg="text_primary" if (selected or not toast.read) else "text_secondary",
            bg=bg,
            bold=selected or not toast.read,
            dim=dim and not selected,
        )
        canvas.put(
            cursor,
            y,
            truncate(composed, title_width, glyphs.ellipsis),
            style,
            max_width=title_width,
        )


def _center_actions_text(toast: Toast, glyphs: ShellGlyphs) -> str:
    if not toast.actions:
        return ""
    parts: list[str] = []
    for action, shortcut in effective_shortcuts(toast.actions):
        label = action.label + (" (disabled)" if action.disabled else "")
        hint = glyphs.hint_pair(shortcut, label) if shortcut else label
        parts.append(hint)
    return "Actions: " + (" " + glyphs.glyph("separator") + " ").join(parts)


def draw_center(
    canvas: Canvas,
    plan: Any,
    center: NotificationCenter,
    queue: Optional[ToastQueue] = None,
    kit: Optional[Any] = None,
) -> None:
    """Draw the notification center overlay and record hit regions."""

    kit = _kit_or_default(kit)
    glyphs = kit.glyphs
    if queue is not None:
        center.queue = queue
    q = center.queue
    center.row_hits = []
    center.footer_hits = []
    width = int(getattr(plan, "width", canvas.width))
    height = int(getattr(plan, "height", canvas.height))
    canvas.scrim(kit.s(fg="text_muted", bg="overlay"))
    rect = modal_geometry(width, height, kind="notifications")
    center.center_rect = rect
    if rect.is_empty:
        return
    border_token = "error" if center.error else "border_strong"
    canvas.draw_box(
        rect,
        title=" Notifications ",
        fill_style=kit.s(fg="text_primary", bg="elevated"),
        border_style=kit.s(fg=border_token, bg="elevated"),
    )
    inner_x = rect.x + 2
    inner_width = max(0, rect.width - 4)
    if inner_width <= 0:
        return
    header_y = rect.y + 1
    rule_y = rect.y + 2
    list_top = rect.y + 3
    footer_meta_y = rect.bottom - 3
    footer_hint_y = rect.bottom - 2
    list_bottom = footer_meta_y

    # Header: summary counts + filter/query state.
    summary = center.summary(q)
    sep = " " + glyphs.glyph("separator") + " "
    summary_text = sep.join(
        [
            f"Total {summary.total}",
            f"Unread {summary.unread}",
            f"Errors {summary.unresolved_errors}",
            f"Warnings {summary.warnings}",
        ]
    )
    if center.editing_query:
        filter_text = f"Search: {center.query}_"
    else:
        filter_text = f"Filter: {center.filter_label()}"
    if text_width(filter_text) > max(12, inner_width - 4):
        filter_text = truncate(filter_text, max(8, inner_width // 2), glyphs.ellipsis)
    filter_w = min(inner_width, text_width(filter_text))
    filter_x = inner_x + inner_width - filter_w
    summary_limit = max(0, filter_x - inner_x - 1)
    if summary_limit > 0:
        canvas.put(
            inner_x,
            header_y,
            truncate(summary_text, summary_limit, glyphs.ellipsis),
            kit.s(fg="text_secondary", bg="elevated"),
            max_width=summary_limit,
        )
    canvas.put(
        filter_x,
        header_y,
        filter_text,
        kit.s(
            fg="accent" if (center.has_filters or center.editing_query) else "text_muted",
            bg="elevated",
            bold=center.has_filters or center.editing_query,
            reverse=center.editing_query,
        ),
        max_width=filter_w,
    )
    if rule_y < list_top:
        canvas.hline(
            inner_x,
            rule_y,
            inner_width,
            char=glyphs.glyph("rule"),
            style=kit.s(fg="border_subtle", bg="elevated"),
        )

    body_top = list_top
    if center.error:
        err_text = f"{glyphs.glyph('error')} error: {center.error} (r retry)"
        canvas.put(
            inner_x,
            body_top,
            truncate(err_text, inner_width, glyphs.ellipsis),
            kit.s(fg="error", bg="elevated", bold=True),
            max_width=inner_width,
        )
        body_top += 1
    list_height = max(0, list_bottom - body_top)

    if center.loading:
        if list_height > 0:
            mid = body_top + max(0, (list_height - 1) // 2)
            loading_text = f"{glyphs.glyph('spinner')} {center.loading_message}"
            canvas.put(
                inner_x,
                mid,
                loading_text,
                kit.s(fg="info", bg="elevated", bold=True),
                max_width=inner_width,
                align="center",
            )
    elif center.help_visible:
        help_lines = center_help_lines(glyphs, width=inner_width)
        for offset, line in enumerate(help_lines[:list_height]):
            style = kit.s(
                fg="text_primary" if offset == 0 else "text_secondary",
                bg="elevated",
                bold=offset == 0,
            )
            canvas.put(
                inner_x,
                body_top + offset,
                truncate(line, inner_width, glyphs.ellipsis),
                style,
                max_width=inner_width,
            )
    else:
        records = center.records(q)
        if not records:
            center.row_hits = []
            if list_height > 0:
                if center.has_filters:
                    message = "No notifications match the current filter (x clear)"
                else:
                    message = "No notifications"
                canvas.put(
                    inner_x,
                    body_top + max(0, (list_height - 1) // 2),
                    message,
                    kit.s(fg="text_muted", bg="elevated"),
                    max_width=inner_width,
                    align="center",
                )
                if list_height > 1:
                    hint = "New alerts appear here; errors stay until dismissed."
                    canvas.put(
                        inner_x,
                        body_top + min(list_height - 1, (list_height - 1) // 2 + 1),
                        truncate(hint, inner_width, glyphs.ellipsis),
                        kit.s(fg="text_subtle", bg="elevated"),
                        max_width=inner_width,
                        align="center",
                    )
        elif list_height > 0:
            window, start, _end = center.window(list_height, q)
            for offset, toast in enumerate(window):
                y = body_top + offset
                selected = (start + offset) == center.selection
                _center_row(
                    canvas,
                    y,
                    inner_x,
                    inner_width,
                    toast,
                    selected=selected,
                    kit=kit,
                    glyphs=glyphs,
                )
                center.row_hits.append((Rect(inner_x, y, inner_width, 1), toast.id))
        else:
            center.row_hits = []

    # Selected detail / status row.
    if footer_meta_y >= list_top and footer_meta_y >= body_top:
        status_text = center.status
        selected_toast = center.selected(q) if not center.loading and not center.help_visible else None
        if selected_toast is not None:
            detail = f"{selected_toast.severity.word.upper()}: {selected_toast.title}"
            if selected_toast.body:
                detail = f"{detail} - {selected_toast.body}"
            if selected_toast.code:
                detail = f"{detail} [{selected_toast.code}]"
            if not selected_toast.read:
                detail = f"{detail} (unread)"
            actions_text = _center_actions_text(selected_toast, glyphs)
            if actions_text:
                detail = f"{detail}  {actions_text}"
        elif center.error and not status_text:
            detail = center.error
        else:
            detail = status_text
        if status_text and selected_toast is not None:
            detail_limit = inner_width
            status_w = text_width(status_text)
            if status_w + 8 < inner_width:
                canvas.put(
                    inner_x + inner_width - status_w,
                    footer_meta_y,
                    truncate(status_text, status_w, glyphs.ellipsis),
                    kit.s(fg="accent", bg="elevated"),
                    max_width=status_w,
                )
                detail_limit = inner_width - status_w - 1
            if detail_limit > 0:
                canvas.put(
                    inner_x,
                    footer_meta_y,
                    truncate(detail, detail_limit, glyphs.ellipsis),
                    kit.s(
                        fg="error" if center.error else "text_secondary",
                        bg="elevated",
                    ),
                    max_width=detail_limit,
                )
        elif detail:
            canvas.put(
                inner_x,
                footer_meta_y,
                truncate(detail, inner_width, glyphs.ellipsis),
                kit.s(
                    fg="error" if center.error else "text_secondary",
                    bg="elevated",
                    bold=bool(center.error),
                ),
                max_width=inner_width,
            )

    # Footer key hints with mouse hit targets.
    if footer_hint_y >= list_top:
        if center.editing_query:
            hints = [
                ("", "Enter", "apply"),
                ("", "Backspace", "delete"),
                ("close", "Esc", "cancel search"),
            ]
        elif center.help_visible:
            hints = [
                ("", "?", "back to list"),
                ("close", "Esc", "close help"),
            ]
        elif center.loading or (center.error and q is not None and not center.records(q)):
            hints = [
                ("retry", "r", "retry"),
                ("close", "Esc", "close"),
            ]
        else:
            hints = [
                ("", "Up/Down", "select"),
                ("", "Enter", "action"),
                ("", "d", "dismiss"),
                ("clear", "c", "clear"),
                ("filter", "f", "filter"),
                ("search", "/", "search"),
                ("help", "?", "help"),
                ("close", "Esc", "close"),
            ]
        _draw_hint_row(
            canvas,
            inner_x,
            footer_hint_y,
            inner_width,
            hints,
            kit,
            bg="elevated",
            record_hits=center.footer_hits,
        )


def render_scene(
    canvas: Canvas,
    plan: Any,
    center: NotificationCenter,
    queue: ToastQueue,
    kit: Optional[Any] = None,
) -> None:
    """Draw the center when open, otherwise the toast stack."""

    if center.open:
        draw_center(canvas, plan, center, queue, kit)
    else:
        draw_toast_stack(canvas, plan, queue, kit)


# ---------------------------------------------------------------------------
# Plain / fallback helpers
# ---------------------------------------------------------------------------

def toast_plain_lines(queue: ToastQueue, *, include_history: bool = False) -> list[str]:
    return queue.plain_lines(include_history=include_history)


def center_plain_lines(
    center: NotificationCenter,
    queue: ToastQueue,
    *,
    include_help: Optional[bool] = None,
    width: int = 72,
) -> list[str]:
    return [truncate(line, width, "...") for line in center.plain_lines(queue, include_help=include_help, width=width)]


def render_center_plain(
    center: NotificationCenter,
    queue: ToastQueue,
    *,
    width: int = 72,
    include_help: Optional[bool] = None,
) -> str:
    return "\n".join(center_plain_lines(center, queue, include_help=include_help, width=width))


def render_toast_stack_plain(
    queue: ToastQueue,
    *,
    include_history: bool = False,
    width: int = 72,
) -> str:
    return "\n".join(truncate(line, width, "...") for line in queue.plain_lines(include_history=include_history))


__all__ = [
    "SEVERITY_TOKENS",
    "ToastActionHit",
    "ToastRenderKit",
    "center_plain_lines",
    "draw_center",
    "draw_toast_stack",
    "make_kit",
    "render_center_plain",
    "render_scene",
    "render_toast_stack_plain",
    "toast_action_layout",
    "toast_plain_lines",
]
