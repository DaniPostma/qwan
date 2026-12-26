"""Canvas renderers for every shell component and overlay.

Every function draws from semantic tokens resolved by :class:`StyleResolver`
and glyphs from :class:`ShellGlyphs`, so the same layout renders in Unicode or
ASCII, truecolor or monochrome.  No color is ever the sole carrier of meaning.
"""

from __future__ import annotations

from typing import Any, Iterable, Optional, Sequence

from .canvas import Canvas, Segment
from .glyphs import (
    ShellGlyphs,
    pad,
    text_width,
    truncate,
    truncate_middle,
    wrap,
)
from .help import HelpController, HelpEntry
from .layout import (
    LayoutPlan,
    compute_layout,
    modal_geometry,
    palette_geometry,
    toast_rect,
)
from .models import (
    Breakpoint,
    KeyHint,
    Rect,
    Region,
    ScreenKind,
    ShellSnapshot,
    SidebarItem,
    StatusState,
    TabSpec,
    Tone,
    TopBarState,
)
from .modals import ModalButton, ModalSpec, ModalState
from .notifications import Toast, ToastManager
from .palette import PaletteController, PaletteEntry, PaletteMatch
from .theme import ShellStyle, ShellTheme, StyleResolver

TONE_TOKENS = {
    Tone.NEUTRAL: "text_muted",
    Tone.INFO: "info",
    Tone.SUCCESS: "success",
    Tone.WARNING: "warning",
    Tone.ERROR: "error",
    Tone.ACCENT: "accent",
}

TONES_BY_NAME = {tone.value: tone for tone in Tone}


def _tone_token(tone: Tone) -> str:
    return TONE_TOKENS.get(tone, "text_muted")


class RenderKit:
    """Convenience wrapper bundling resolver and glyphs."""

    def __init__(
        self,
        theme: ShellTheme,
        resolver: Optional[StyleResolver] = None,
        glyphs: Optional[ShellGlyphs] = None,
    ) -> None:
        self.theme = theme
        self.resolver = resolver or StyleResolver(theme)
        self.glyphs = glyphs or ShellGlyphs()

    def s(self, **kwargs: Any) -> ShellStyle:
        return self.resolver.style(**kwargs)

    def tone(self, tone: Tone, *, bold: bool = False) -> ShellStyle:
        return self.resolver.tone(tone, bold=bold)


# ---------------------------------------------------------------------------
# Top bar / breadcrumbs
# ---------------------------------------------------------------------------

def draw_topbar(canvas: Canvas, plan: LayoutPlan, snapshot: ShellSnapshot, kit: RenderKit) -> None:
    rect = plan.topbar
    if rect.is_empty:
        return
    bg = kit.s(fg="text_primary", bg="background_alt")
    canvas.fill(rect, " ", bg)
    y = rect.y
    x = rect.x + 1
    glyphs = kit.glyphs
    brand = f"{glyphs.glyph('brand')} {snapshot.topbar.brand}"
    canvas.put(x, y, brand, kit.s(fg="accent", bg="background_alt", bold=True))
    x += text_width(brand) + 2

    project = snapshot.topbar.project
    if snapshot.topbar.no_project:
        project = "no project !"
        project_style = kit.s(fg="warning", bg="background_alt")
    else:
        project_style = kit.s(fg="text_primary", bg="background_alt")
    if project and x < rect.right - 2:
        limit = max(0, rect.right - x - 2)
        shown = canvas.put(x, y, project, project_style, max_width=limit)
        x += shown
        if snapshot.topbar.profile and x + 4 < rect.right:
            chip = f"  [{snapshot.topbar.profile}]"
            shown = canvas.put(x, y, chip, kit.s(fg="text_muted", bg="background_alt"), max_width=rect.right - x - 1)
            x += shown

    # Center screen title on compact/narrow single-pane layouts.
    if snapshot.topbar.screen_title and plan.breakpoint in (
        Breakpoint.COMPACT,
        Breakpoint.NARROW,
        Breakpoint.STANDARD,
    ):
        title_x = rect.x + max(0, (rect.width - text_width(snapshot.topbar.screen_title)) // 2)
        if title_x > x + 1:
            canvas.put(
                title_x,
                y,
                snapshot.topbar.screen_title,
                kit.s(fg="text_secondary", bg="background_alt", bold=True),
                max_width=rect.right - title_x - 1,
            )

    # Right cluster: palette key chip + label, then optional theme chip.
    items: list[tuple[str, ShellStyle]] = []
    if snapshot.topbar.theme_chip and rect.width >= 100:
        items.append((snapshot.topbar.theme_chip, kit.s(fg="text_muted", bg="background_alt")))
        items.append(("  ", bg))
    key = snapshot.topbar.palette_key or "Ctrl-K"
    show_label = plan.breakpoint not in (Breakpoint.COMPACT, Breakpoint.NARROW) and rect.width >= 80
    keycap = glyphs.keycap(key)
    label = f" {snapshot.topbar.palette_hint}" if show_label else ""
    palette_text = keycap + label
    items.append((palette_text, kit.s(fg="text_secondary", bg="background_alt")))
    right_width = sum(text_width(text) for text, _ in items)
    if right_width + 1 < rect.width:
        cursor = rect.right - 1 - right_width
        if cursor > x:
            for text, style in items:
                used = canvas.put(cursor, y, text, style, max_width=rect.right - 1 - cursor)
                cursor += used

    if plan.show_topbar_rule and rect.height >= 2:
        rule_y = rect.y + rect.height - 1
        running = snapshot.topbar.running
        rule_style = kit.s(fg="accent" if running else "border_subtle", bg="background_alt")
        rule = glyphs.gradient_rule(rect.width, running=running)
        canvas.put(rect.x, rule_y, rule, rule_style, max_width=rect.width)


def _breadcrumb_texts(crumbs: Sequence[Any], width: int, glyphs: ShellGlyphs) -> list[str]:
    labels = [str(getattr(c, "label", c)) for c in crumbs if str(getattr(c, "label", c))]
    if not labels:
        return []
    sep = f" {glyphs.glyph('chevron')} "
    ell = glyphs.ellipsis

    def joined(parts: Sequence[str]) -> str:
        return sep.join(parts)

    while len(labels) > 3 and text_width(joined(labels)) > width:
        # Drop the earliest middle segment; keep first and last two.
        del labels[1]
        if len(labels) > 3:
            labels.insert(1, ell)
            if text_width(joined(labels)) <= width:
                break
            labels.pop(1)
    if text_width(joined(labels)) > width:
        # Truncate middle of the longest label(s) until it fits.
        for index in sorted(range(len(labels)), key=lambda i: text_width(labels[i]), reverse=True):
            overflow = text_width(joined(labels)) - width
            if overflow <= 0:
                break
            current = labels[index]
            target = max(4, text_width(current) - overflow)
            labels[index] = truncate_middle(current, target, ell)
        if text_width(joined(labels)) > width:
            return [truncate(joined(labels), width, ell)]
    return labels


def draw_breadcrumbs(canvas: Canvas, plan: LayoutPlan, snapshot: ShellSnapshot, kit: RenderKit) -> None:
    if not plan.show_breadcrumbs or plan.breadcrumbs.is_empty:
        return
    rect = plan.breadcrumbs
    canvas.fill(rect, " ", kit.s(fg="text_muted", bg="background"))
    gutter = plan.gutter
    width = rect.width - 2 * gutter
    if width <= 0:
        return
    labels = _breadcrumb_texts(snapshot.breadcrumbs, width, kit.glyphs)
    if not labels:
        return
    sep = f" {kit.glyphs.glyph('chevron')} "
    x = rect.x + gutter
    for index, label in enumerate(labels):
        is_last = index == len(labels) - 1
        style = kit.s(
            fg="text_primary" if is_last else "text_muted",
            bg="background",
            bold=is_last,
        )
        used = canvas.put(x, rect.y, label, style, max_width=rect.right - x - gutter)
        x += used
        if not is_last and x + text_width(sep) <= rect.right - gutter:
            used = canvas.put(x, rect.y, sep, kit.s(fg="text_subtle", bg="background"), max_width=rect.right - x - gutter)
            x += used


# ---------------------------------------------------------------------------
# Sidebar
# ---------------------------------------------------------------------------

def draw_sidebar(canvas: Canvas, plan: LayoutPlan, snapshot: ShellSnapshot, kit: RenderKit) -> None:
    if not plan.show_sidebar or plan.sidebar.is_empty:
        return
    rect = plan.sidebar
    glyphs = kit.glyphs
    canvas.fill(rect, " ", kit.s(fg="text_secondary", bg="background_alt"))
    if rect.width > 1:
        canvas.vline(
            rect.right - 1,
            rect.y,
            rect.height,
            style=kit.s(fg="border_subtle", bg="background_alt"),
        )
    inner_x = rect.x + 1
    inner_width = max(0, rect.width - 2)
    if inner_width <= 0:
        return
    state = snapshot.sidebar

    if plan.sidebar_collapsed or rect.width <= 5:
        # Icon rail.
        y = rect.y + 1
        for item in state.items:
            if y >= rect.bottom - 1:
                break
            if item.active:
                canvas.fill(Rect(rect.x, y, max(1, rect.width - 1), 1), " ", kit.s(bg="accent_soft"))
                canvas.put(rect.x, y, glyphs.glyph("active_bar"), kit.s(fg="accent", bg="accent_soft", bold=True), max_width=1)
            icon = glyphs.glyph(item.icon or item.id, item.label[:1])
            icon_style = (
                kit.s(fg="accent" if item.active else "text_muted", bg="accent_soft" if item.active else "background_alt", bold=item.active)
            )
            canvas.put(rect.x + 1, y, icon, icon_style, max_width=max(1, rect.width - 2))
            if item.badge and not item.active:
                canvas.put(rect.right - 2, y, glyphs.glyph("dot"), kit.s(fg="info", bg="background_alt"), max_width=1)
            y += 1
        return

    y = rect.y + 1
    bottom_limit = rect.bottom
    bg = "background_alt"
    # Workspace switcher block.
    if y < bottom_limit:
        canvas.put(inner_x, y, state.workspace_label.upper(), kit.s(fg="text_subtle", bg=bg, bold=True), max_width=inner_width)
        y += 1
    if y < bottom_limit:
        project_label = state.project_name or ("No project" if state.no_project else "Workspace")
        canvas.put(inner_x, y, project_label, kit.s(fg="text_primary", bg=bg, bold=True), max_width=inner_width)
        y += 1
    if y < bottom_limit and state.model_target:
        canvas.put(inner_x, y, truncate_middle(state.model_target, inner_width, glyphs.ellipsis), kit.s(fg="text_muted", bg=bg), max_width=inner_width)
        y += 1
    elif y < bottom_limit and state.no_project:
        canvas.put(inner_x, y, "run `qwan init`", kit.s(fg="warning", bg=bg), max_width=inner_width)
        y += 1
    if y < bottom_limit:
        y += 1

    # Navigation rows.
    for item in state.items:
        if y >= bottom_limit:
            break
        if item.section != "nav":
            continue
        active = item.active
        row_bg = "accent_soft" if active else bg
        if active:
            canvas.fill(Rect(rect.x, y, max(1, rect.width - 1), 1), " ", kit.s(bg="accent_soft"))
            canvas.put(rect.x, y, glyphs.glyph("active_bar"), kit.s(fg="accent", bg="accent_soft", bold=True), max_width=1)
        marker_x = inner_x
        if active:
            marker_x = inner_x
        else:
            marker_x = inner_x
        icon = glyphs.glyph(item.icon or item.id, item.label[:1])
        icon_style = kit.s(
            fg="accent" if active else "text_muted",
            bg=row_bg,
            bold=active,
            dim=item.disabled,
        )
        canvas.put(marker_x, y, icon, icon_style, max_width=2)
        label_x = marker_x + 2
        badge = item.badge
        badge_width = text_width(badge) + 1 if badge else 0
        label_width = max(0, inner_x + inner_width - label_x - badge_width)
        label_style = kit.s(
            fg="text_primary" if active else ("text_subtle" if item.disabled else "text_muted"),
            bg=row_bg,
            bold=active,
        )
        canvas.put(label_x, y, item.label, label_style, max_width=label_width)
        if badge:
            tone = TONES_BY_NAME.get(item.tone.value, item.tone)
            canvas.put(
                inner_x + inner_width - text_width(badge),
                y,
                badge,
                kit.s(fg=_tone_token(tone), bg=row_bg, bold=active),
                max_width=text_width(badge),
            )
        y += 1

    # Recents.
    if state.recents and y + 1 < bottom_limit:
        y += 1
        if y < bottom_limit:
            canvas.put(inner_x, y, "RECENT", kit.s(fg="text_subtle", bg=bg, bold=True), max_width=inner_width)
            y += 1
        for recent in state.recents[:5]:
            if y >= bottom_limit:
                break
            label = recent.display_label
            style = kit.s(fg="text_muted", bg=bg)
            canvas.put(inner_x, y, truncate_middle(label, inner_width, glyphs.ellipsis), style, max_width=inner_width)
            y += 1

    # Footer pinned to bottom row.
    footer_y = rect.bottom - 1
    if footer_y > rect.y and footer_y >= y:
        footer_x = inner_x
        if state.version:
            used = canvas.put(footer_x, footer_y, state.version, kit.s(fg="text_subtle", bg=bg), max_width=inner_width)
            footer_x += used + 1
        if state.health_warning and footer_x < inner_x + inner_width:
            text = f"{glyphs.glyph('warning')} {state.health_warning}"
            canvas.put(footer_x, footer_y, text, kit.s(fg="warning", bg=bg), max_width=inner_x + inner_width - footer_x)


# ---------------------------------------------------------------------------
# Tabs
# ---------------------------------------------------------------------------

def _tab_label(tab: TabSpec, glyphs: ShellGlyphs, include_badge: bool = True) -> str:
    parts: list[str] = []
    if tab.attention:
        parts.append(glyphs.glyph("warning"))
    if tab.icon:
        parts.append(glyphs.glyph(tab.icon, tab.icon))
    parts.append(tab.label)
    if include_badge and tab.badge:
        parts.append(tab.badge)
    return " ".join(parts)


def draw_tabs(canvas: Canvas, plan: LayoutPlan, snapshot: ShellSnapshot, kit: RenderKit) -> None:
    if not plan.show_tabs or plan.tabs.is_empty or not snapshot.tabs:
        return
    rect = plan.tabs
    bg = "background"
    canvas.fill(rect, " ", kit.s(fg="text_muted", bg=bg))
    glyphs = kit.glyphs
    if rect.height >= 2:
        canvas.hline(rect.x, rect.y + 1, rect.width, char=glyphs.glyph("rule"), style=kit.s(fg="border_subtle", bg=bg))
    x = rect.x + plan.gutter
    right_limit = rect.right - plan.gutter
    labels = [_tab_label(tab, glyphs) for tab in snapshot.tabs]
    widths = [text_width(label) for label in labels]
    gap = 2
    total = sum(widths) + gap * max(0, len(labels) - 1)
    overflow = total > max(0, right_limit - x)
    usable_right = right_limit - (8 if overflow else 0)
    active_index = next(
        (i for i, tab in enumerate(snapshot.tabs) if tab.id == snapshot.active_tab),
        -1,
    )
    visible_indices: list[int] = []
    for index, tab in enumerate(snapshot.tabs):
        width = widths[index]
        if x + width > usable_right:
            break
        visible_indices.append(index)
    if active_index >= 0 and active_index not in visible_indices and visible_indices:
        # Keep active tab visible by dropping from the left.
        visible_indices = [active_index]
        x = rect.x + plan.gutter
    for index in visible_indices:
        tab = snapshot.tabs[index]
        label = labels[index]
        active = index == active_index
        style = kit.s(
            fg="text_primary" if active else ("text_subtle" if tab.disabled else "text_muted"),
            bg=bg,
            bold=active,
            dim=tab.disabled,
        )
        used = canvas.put(x, rect.y, label, style, max_width=max(0, right_limit - x))
        if active and rect.height >= 2:
            underline_width = min(max(2, text_width(label)), max(0, right_limit - x))
            underline = glyphs.underline(underline_width)
            canvas.put(
                x,
                rect.y + 1,
                underline,
                kit.s(fg="accent", bg=bg, bold=True),
                max_width=underline_width,
            )
        x += used + gap
    if overflow and rect.width > 10:
        indicator = (
            f"{glyphs.glyph('chevron_left')} {glyphs.glyph('chevron_right')}"
            if glyphs.ascii
            else f"{glyphs.glyph('chevron_left')} {glyphs.glyph('chevron_right')}"
        )
        canvas.put(
            right_limit - text_width(indicator),
            rect.y,
            indicator,
            kit.s(fg="text_muted", bg=bg),
            max_width=text_width(indicator),
        )


# ---------------------------------------------------------------------------
# Key hints
# ---------------------------------------------------------------------------

def _hint_segments(
    hints: Sequence[KeyHint | tuple[str, str]],
    kit: RenderKit,
) -> list[Segment]:
    glyphs = kit.glyphs
    segments: list[Segment] = []
    sep = " | " if glyphs.ascii else " · "
    for index, hint in enumerate(hints):
        if isinstance(hint, KeyHint):
            key, label = hint.key, hint.label
        else:
            key, label = hint
        if index:
            segments.append(Segment(sep, kit.s(fg="text_subtle", bg="background")))
        segments.append(
            Segment(glyphs.keycap(key), kit.s(fg="text_primary", bg="surface_raised", bold=True))
        )
        segments.append(Segment(f" {label}", kit.s(fg="text_muted", bg="background")))
    return segments


def draw_hint_row(
    canvas: Canvas,
    rect: Rect,
    hints: Sequence[KeyHint | tuple[str, str]],
    kit: RenderKit,
    *,
    align: str = "left",
    background: str = "background",
    max_width: Optional[int] = None,
) -> None:
    if rect.is_empty or not hints:
        return
    glyphs = kit.glyphs
    if rect.width < 72:
        wanted = {"help.open", "palette.open"}
        filtered: list[KeyHint | tuple[str, str]] = []
        for hint in hints:
            if isinstance(hint, KeyHint):
                if hint.label in ("help", "commands") or hint.key in ("?", "Ctrl-K"):
                    filtered.append(hint)
            else:
                filtered.append(hint)
        if filtered:
            hints = filtered[:2]
    segments = _hint_segments(hints, kit)
    available = max_width if max_width is not None else rect.width
    if align == "right":
        total = sum(text_width(seg.text) for seg in segments)
        x = rect.x + max(0, available - total)
    else:
        x = rect.x
    cursor = x
    limit = min(canvas.width, rect.x + available)
    for seg in segments:
        if cursor >= limit:
            break
        text = truncate(seg.text, limit - cursor, glyphs.ellipsis)
        used = canvas.put(cursor, rect.y, text, seg.style, max_width=limit - cursor)
        cursor += used


def draw_key_hints(canvas: Canvas, plan: LayoutPlan, snapshot: ShellSnapshot, kit: RenderKit) -> None:
    if not plan.show_keyhints or plan.keyhints.is_empty:
        return
    rect = plan.keyhints
    canvas.fill(rect, " ", kit.s(fg="text_muted", bg="background"))
    gutter = plan.gutter
    inner = Rect(rect.x + gutter, rect.y, max(0, rect.width - 2 * gutter), rect.height)
    hints = snapshot.key_hints or (
        KeyHint("?", "help"),
        KeyHint("Ctrl-K", "commands"),
    )
    draw_hint_row(canvas, inner, hints, kit, align="left", background="background")


# ---------------------------------------------------------------------------
# Status bar
# ---------------------------------------------------------------------------

def _status_glyph(state: StatusState, glyphs: ShellGlyphs) -> str:
    key = {
        StatusState.READY: "status_ready",
        StatusState.RUNNING: "status_running",
        StatusState.WARNING: "status_warning",
        StatusState.ERROR: "status_error",
        StatusState.IDLE: "status_idle",
        StatusState.LOADING: "status_running",
        StatusState.CANCELLED: "status_cancelled",
    }.get(state, "status_idle")
    return glyphs.glyph(key)


def draw_status(canvas: Canvas, plan: LayoutPlan, snapshot: ShellSnapshot, kit: RenderKit) -> None:
    rect = plan.status
    if rect.is_empty:
        return
    glyphs = kit.glyphs
    bg = "background_alt"
    canvas.fill(rect, " ", kit.s(fg="text_muted", bg=bg))
    status = snapshot.status
    y = rect.y
    x = rect.x + 1
    tone = status.tone
    glyph = _status_glyph(status.state, glyphs)
    used = canvas.put(x, y, f"{glyph} {status.word}", kit.s(fg=_tone_token(tone), bg=bg, bold=True), max_width=rect.width - 2)
    x += used

    def add_sep() -> None:
        nonlocal x
        if x < rect.right - 1:
            sep = f" {glyphs.glyph('pipe')} "
            used_sep = canvas.put(x, y, sep, kit.s(fg="border", bg=bg), max_width=rect.right - x - 1)
            x += used_sep

    summary = status.transient or status.context
    if summary:
        add_sep()
        summary_style = kit.s(
            fg="text_primary" if status.transient else "text_secondary",
            bg=bg,
            bold=bool(status.transient),
        )
        remaining = rect.right - x - 1
        if status.progress is not None and plan.breakpoint in (Breakpoint.WIDE, Breakpoint.COMFORTABLE) and remaining > 20:
            bar = glyphs.progress_bar(status.progress, 10)
            pct = f" {int(round(status.progress * 100))}%"
            used_sum = canvas.put(x, y, truncate(summary, max(0, remaining - text_width(bar) - text_width(pct) - 2)), summary_style, max_width=remaining)
            x += used_sum + 1
            used_bar = canvas.put(x, y, bar, kit.s(fg="accent", bg=bg), max_width=rect.right - x - 1)
            x += used_bar
            canvas.put(x, y, pct, kit.s(fg="text_muted", bg=bg), max_width=max(0, rect.right - x - 1))
        elif status.elapsed_seconds is not None and remaining > 12:
            elapsed = f"{status.elapsed_seconds // 60:02d}:{status.elapsed_seconds % 60:02d}"
            text = truncate(summary, max(0, remaining - text_width(elapsed) - 1))
            used_sum = canvas.put(x, y, text, summary_style, max_width=remaining)
            x += used_sum
            canvas.put(x, y, f" {elapsed}", kit.s(fg="text_muted", bg=bg), max_width=max(0, rect.right - x - 1))
        else:
            canvas.put(x, y, summary, summary_style, max_width=remaining)

    if plan.breakpoint is Breakpoint.NARROW or rect.width < 72:
        return
    # Right cluster; drop theme → profile → help label first.
    keycap = glyphs.keycap("Ctrl-K")
    sep_text = " · " if not glyphs.ascii else " | "
    candidates: list[tuple[str, str]] = []
    if status.profile:
        candidates.append(("profile", status.profile))
    if status.theme and rect.width < 140:
        candidates.append(("theme", status.theme))
    candidates.append(("help", "? help"))
    candidates.append(("commands", f"{keycap} commands"))
    required = sum(text_width(text) for _, text in candidates) + text_width(sep_text) * max(0, len(candidates) - 1)
    while required > max(0, rect.right - x - 2) and candidates:
        # drop theme first, then profile, then help label
        names = [name for name, _ in candidates]
        if "theme" in names:
            candidates.pop(names.index("theme"))
        elif "profile" in names:
            candidates.pop(names.index("profile"))
        elif "help" in names:
            candidates.pop(names.index("help"))
        else:
            break
        required = sum(text_width(text) for _, text in candidates) + text_width(sep_text) * max(0, len(candidates) - 1)
    if not candidates:
        return
    cursor = rect.right - 1 - required
    if cursor <= x + 1:
        return
    for index, (name, text) in enumerate(candidates):
        if index:
            cursor += canvas.put(cursor, y, sep_text, kit.s(fg="text_subtle", bg=bg), max_width=rect.right - cursor - 1)
        if name == "commands":
            used_key = canvas.put(cursor, y, keycap, kit.s(fg="text_primary", bg="surface_raised", bold=True), max_width=rect.right - cursor - 1)
            cursor += used_key
            cursor += canvas.put(cursor, y, " commands", kit.s(fg="text_muted", bg=bg), max_width=max(0, rect.right - cursor - 1))
        elif name == "theme":
            cursor += canvas.put(cursor, y, text, kit.s(fg="text_subtle", bg=bg), max_width=rect.right - cursor - 1)
        elif name == "profile":
            cursor += canvas.put(cursor, y, text, kit.s(fg="text_muted", bg=bg), max_width=rect.right - cursor - 1)
        else:
            cursor += canvas.put(cursor, y, text, kit.s(fg="text_muted", bg=bg), max_width=rect.right - cursor - 1)


# ---------------------------------------------------------------------------
# Toasts
# ---------------------------------------------------------------------------

def draw_toasts(
    canvas: Canvas,
    plan: LayoutPlan,
    toasts: Sequence[Toast],
    kit: RenderKit,
    *,
    max_visible: int = 4,
) -> None:
    if not toasts:
        return
    glyphs = kit.glyphs
    for index, toast in enumerate(list(toasts)[:max_visible]):
        rect = toast_rect(
            index,
            plan.width,
            plan.height,
            topbar_height=plan.topbar.height,
            max_visible=max_visible,
        )
        if rect.is_empty or rect.y >= plan.height:
            continue
        tone = toast.tone if isinstance(toast.tone, Tone) else TONES_BY_NAME.get(str(toast.tone), Tone.INFO)
        token = _tone_token(tone)
        glyph = glyphs.tone_glyph(tone)
        title = truncate(f" {glyph} {toast.title} ", max(4, rect.width - 2), glyphs.ellipsis)
        canvas.draw_box(
            rect,
            title=title,
            fill_style=kit.s(fg="text_primary", bg="surface_raised"),
            border_style=kit.s(fg=token, bg="surface_raised"),
        )
        inner_x = rect.x + 2
        inner_width = max(0, rect.width - 4)
        if inner_width <= 0:
            continue
        row_y = rect.y + 1
        lines = wrap(toast.body, inner_width, max_lines=1) if toast.body else []
        if toast.action_label and toast.body:
            action_text = f"[Enter] {toast.action_label}"
            if text_width(lines[0] if lines else "") + text_width(action_text) + 2 <= inner_width:
                used = canvas.put(inner_x, row_y, lines[0], kit.s(fg="text_secondary", bg="surface_raised"), max_width=inner_width)
                canvas.put(inner_x + used + 1, row_y, action_text, kit.s(fg="accent", bg="surface_raised", underline=True), max_width=max(0, inner_width - used - 1))
            else:
                canvas.put(inner_x, row_y, lines[0], kit.s(fg="text_secondary", bg="surface_raised"), max_width=inner_width)
                if row_y + 1 < rect.bottom - 1:
                    canvas.put(inner_x, row_y + 1, action_text, kit.s(fg="accent", bg="surface_raised", underline=True), max_width=inner_width)
        elif toast.body:
            canvas.put(inner_x, row_y, lines[0], kit.s(fg="text_secondary", bg="surface_raised"), max_width=inner_width)
            if len(lines) > 1 and row_y + 1 < rect.bottom - 1:
                canvas.put(inner_x, row_y + 1, lines[1], kit.s(fg="text_secondary", bg="surface_raised"), max_width=inner_width)
        elif toast.action_label and row_y < rect.bottom - 1:
            canvas.put(inner_x, row_y, f"[Enter] {toast.action_label}", kit.s(fg="accent", bg="surface_raised", underline=True), max_width=inner_width)
        if toast.progress is not None and row_y + 1 < rect.bottom - 1:
            bar = glyphs.progress_bar(toast.progress, max(4, inner_width - 6))
            canvas.put(rect.x + 2, row_y + 1, bar, kit.s(fg=token, bg="surface_raised"), max_width=inner_width)


# ---------------------------------------------------------------------------
# Modals
# ---------------------------------------------------------------------------

def _button_label(button: ModalButton, focused: bool, kit: RenderKit) -> tuple[str, ShellStyle]:
    text = f"[ {button.label} ]"
    if focused:
        if button.danger:
            style = kit.s(fg="text_on_accent", bg="error", bold=True)
        else:
            style = kit.s(fg="text_on_accent", bg="accent", bold=True)
    elif button.primary:
        style = kit.s(fg="accent", bg="elevated", bold=True)
    else:
        style = kit.s(fg="text_secondary", bg="elevated")
    if button.disabled:
        style = kit.s(fg="text_subtle", bg="elevated", dim=True)
    return text, style


def draw_modal(
    canvas: Canvas,
    plan: LayoutPlan,
    state: ModalState,
    kit: RenderKit,
) -> None:
    spec = state.spec
    glyphs = kit.glyphs
    canvas.scrim(kit.s(fg="text_muted", bg="overlay"))
    rect = modal_geometry(
        plan.width,
        plan.height,
        kind=spec.kind,
        body_lines=max(1, len(wrap(spec.body, max(10, min(72, plan.width - 12))))) if spec.body else 0,
    )
    danger = spec.danger or spec.kind == "error"
    border_token = "error" if danger else ("accent" if spec.kind == "onboarding" else "border_strong")
    fill = kit.s(fg="text_primary", bg="elevated")
    canvas.draw_box(
        rect,
        title=truncate(f" {spec.title} ", max(6, rect.width - 2), glyphs.ellipsis),
        fill_style=fill,
        border_style=kit.s(fg=border_token, bg="elevated"),
    )
    inner_x = rect.x + 2
    inner_width = max(0, rect.width - 4)
    if inner_width <= 0:
        return
    y = rect.y + 1
    body_bottom = rect.bottom - 2  # reserve footer row + bottom border
    if spec.eyebrow and y < body_bottom:
        canvas.put(inner_x, y, spec.eyebrow.upper(), kit.s(fg="text_subtle", bg="elevated", bold=True), max_width=inner_width)
        y += 1
    body_lines: list[str] = []
    if spec.body:
        body_lines = wrap(spec.body, inner_width)
    for line in body_lines:
        if y >= body_bottom:
            break
        canvas.put(inner_x, y, line, kit.s(fg="text_secondary", bg="elevated"), max_width=inner_width)
        y += 1
    if spec.meta.get("hint") and y < body_bottom:
        y += 1
        if y < body_bottom:
            canvas.put(inner_x, y, spec.meta["hint"], kit.s(fg="text_muted", bg="elevated", italic=True), max_width=inner_width)
            y += 1
    if spec.has_input:
        if y < body_bottom:
            canvas.put(inner_x, y, spec.input_label, kit.s(fg="text_secondary", bg="elevated", bold=True), max_width=inner_width)
            y += 1
        input_focused = state.focus == "input"
        field_rect = Rect(inner_x, y, inner_width, 3)
        if field_rect.bottom <= body_bottom:
            field_border = "accent" if input_focused else ("error" if state.input_error else "border")
            canvas.draw_box(
                field_rect,
                fill_style=kit.s(fg="text_primary", bg="inset"),
                border_style=kit.s(fg=field_border, bg="elevated"),
            )
            value = state.input_value
            if value:
                if input_focused:
                    before = value[: state.cursor]
                    at = value[state.cursor : state.cursor + 1] or " "
                    after = value[state.cursor + 1 :]
                    segments = [
                        Segment(before, kit.s(fg="text_primary", bg="inset")),
                        Segment(at, kit.s(fg="text_inverse", bg="accent")),
                        Segment(after, kit.s(fg="text_primary", bg="inset")),
                    ]
                    canvas.put_line(y + 1, segments, x=inner_x + 1, max_width=max(0, inner_width - 2))
                else:
                    canvas.put(inner_x + 1, y + 1, value, kit.s(fg="text_primary", bg="inset"), max_width=max(0, inner_width - 2))
            else:
                placeholder = spec.input_placeholder or "Type here…"
                canvas.put(inner_x + 1, y + 1, placeholder, kit.s(fg="text_subtle", bg="inset"), max_width=max(0, inner_width - 2))
            y += 3
        if state.input_error and y < body_bottom:
            canvas.put(inner_x, y, f"{glyphs.glyph('warning')} {state.input_error}", kit.s(fg="error", bg="elevated"), max_width=inner_width)
            y += 1

    # Footer: buttons right aligned, hints left if room.
    footer_y = rect.bottom - 2
    cursor_right = rect.right - 2
    for button in reversed(spec.buttons):
        focused = button.value == state.focus
        text, style = _button_label(button, focused, kit)
        width = text_width(text)
        x = cursor_right - width
        if x < inner_x:
            break
        canvas.put(x, footer_y, text, style, max_width=width)
        cursor_right = x - 1
    if rect.width >= 64 and spec.footer_hints:
        hints_rect = Rect(inner_x, footer_y, max(0, cursor_right - inner_x - 1), 1)
        draw_hint_row(canvas, hints_rect, spec.footer_hints, kit, align="left", background="elevated", max_width=hints_rect.width)


# ---------------------------------------------------------------------------
# Palette overlay
# ---------------------------------------------------------------------------

def _highlight_segments(
    title: str,
    positions: Sequence[int],
    base: ShellStyle,
    highlight: ShellStyle,
) -> list[Segment]:
    if not positions:
        return [Segment(title, base)]
    pos_set = set(positions)
    segments: list[Segment] = []
    buffer: list[str] = []
    current_highlight = 0 in pos_set
    for index, ch in enumerate(title):
        flag = index in pos_set
        if flag != current_highlight and buffer:
            segments.append(Segment("".join(buffer), highlight if current_highlight else base))
            buffer = []
            current_highlight = flag
        buffer.append(ch)
    if buffer:
        segments.append(Segment("".join(buffer), highlight if current_highlight else base))
    return segments


def draw_palette(canvas: Canvas, plan: LayoutPlan, controller: PaletteController, kit: RenderKit) -> None:
    state = controller.state
    glyphs = kit.glyphs
    canvas.scrim(kit.s(fg="text_muted", bg="overlay"))
    rect = palette_geometry(plan.width, plan.height, topbar_height=plan.topbar.height)
    canvas.draw_box(
        rect,
        fill_style=kit.s(fg="text_primary", bg="elevated"),
        border_style=kit.s(fg="accent", bg="elevated"),
    )
    inner_x = rect.x + 2
    inner_width = max(0, rect.width - 4)
    if inner_width <= 0:
        return
    # Input row.
    input_y = rect.y + 1
    prompt = ": " if state.mode == "command" else f"{glyphs.glyph('chevron')} "
    used = canvas.put(inner_x, input_y, prompt, kit.s(fg="accent", bg="elevated", bold=True), max_width=inner_width)
    query = state.query
    scope = state.scope or "All"
    scope_width = text_width(scope) + 2
    field_width = max(0, inner_width - used - scope_width)
    if query:
        canvas.put(inner_x + used, input_y, query, kit.s(fg="text_primary", bg="elevated"), max_width=field_width)
    else:
        placeholder = "Search commands, screens, models, actions…"
        canvas.put(inner_x + used, input_y, placeholder, kit.s(fg="text_subtle", bg="elevated"), max_width=field_width)
    canvas.put(
        inner_x + inner_width - text_width(scope),
        input_y,
        scope,
        kit.s(fg="text_muted", bg="elevated"),
        max_width=text_width(scope),
    )
    # Separator.
    sep_y = input_y + 1
    canvas.hline(rect.x + 1, sep_y, max(0, rect.width - 2), char=glyphs.glyph("rule"), style=kit.s(fg="border_subtle", bg="elevated"))

    list_top = sep_y + 1
    footer_y = rect.bottom - 2
    list_bottom = footer_y
    rows_available = max(0, list_bottom - list_top)

    if not state.matches:
        msg = f"No commands match \"{state.query}\"" if state.query else "No commands available"
        mid_y = list_top + max(0, rows_available // 2)
        canvas.put(inner_x, mid_y, truncate(msg, inner_width, glyphs.ellipsis), kit.s(fg="text_secondary", bg="elevated"), max_width=inner_width, align="center")
        if mid_y + 1 < list_bottom:
            hint = "Try a screen name, action, or 'help'"
            canvas.put(inner_x, mid_y + 1, truncate(hint, inner_width, glyphs.ellipsis), kit.s(fg="text_muted", bg="elevated"), max_width=inner_width, align="center")
    else:
        row_y = list_top
        flat_index = 0
        for group in state.groups:
            if row_y >= list_bottom:
                break
            header = group.name.upper()
            canvas.put(inner_x, row_y, header, kit.s(fg="text_subtle", bg="elevated", bold=True), max_width=inner_width)
            row_y += 1
            for match in group.matches:
                if row_y >= list_bottom:
                    break
                entry = match.entry
                selected = flat_index == state.selected_index
                row_bg = "accent_soft" if selected else "elevated"
                if selected:
                    canvas.fill(Rect(rect.x + 1, row_y, max(1, rect.width - 2), 1), " ", kit.s(bg="accent_soft"))
                    canvas.put(rect.x + 1, row_y, glyphs.glyph("active_bar"), kit.s(fg="accent", bg="accent_soft", bold=True), max_width=1)
                base_style = kit.s(
                    fg="text_primary" if selected else ("text_subtle" if not entry.enabled else "text_secondary"),
                    bg=row_bg,
                    bold=selected,
                    dim=not entry.enabled,
                )
                highlight = kit.s(fg="accent" if selected else "text_primary", bg=row_bg, bold=True, underline=True)
                icon_text = ""
                if entry.icon:
                    icon_text = glyphs.glyph(entry.icon, entry.icon)
                icon_x = inner_x
                title_x = inner_x + (2 if icon_text else 0)
                if icon_text:
                    canvas.put(icon_x, row_y, icon_text, kit.s(fg="accent" if selected else "text_muted", bg=row_bg), max_width=2)
                key_hint = entry.hint
                key_width = text_width(key_hint) + 2 if key_hint else 0
                subtitle = entry.subtitle
                title_budget = max(6, inner_width - (2 if icon_text else 0) - key_width - 2)
                if subtitle and inner_width >= 60:
                    sub_width = min(28, max(8, inner_width // 3))
                    title_budget = max(6, title_budget - sub_width - 1)
                title_text = truncate(entry.title, title_budget, glyphs.ellipsis)
                segments = _highlight_segments(title_text, match.positions, base_style, highlight)
                canvas.put_line(row_y, segments, x=title_x, max_width=title_budget)
                used_x = title_x + text_width(title_text)
                if subtitle and inner_width >= 60:
                    sub_budget = max(0, inner_x + inner_width - used_x - key_width - 2)
                    if sub_budget >= 4:
                        canvas.put(used_x + 1, row_y, subtitle, kit.s(fg="text_muted", bg=row_bg), max_width=sub_budget)
                if key_hint and inner_x + inner_width - key_width >= title_x:
                    canvas.put(inner_x + inner_width - text_width(key_hint), row_y, key_hint, kit.s(fg="text_subtle", bg=row_bg), max_width=text_width(key_hint))
                row_y += 1
                flat_index += 1
        if state.overflow_count > 0 and row_y < list_bottom:
            text = f"{glyphs.ellipsis} and {state.overflow_count} more"
            canvas.put(inner_x, row_y, text, kit.s(fg="text_muted", bg="elevated"), max_width=inner_width)

    # Footer hints.
    hints = (
        (glyphs.glyph("arrow_up") + glyphs.glyph("arrow_down") if not glyphs.ascii else "Up/Down", "move"),
        ("Enter", "run"),
        ("Tab", "complete"),
        ("Esc", "close"),
    )
    hints_rect = Rect(inner_x, footer_y, inner_width, 1)
    draw_hint_row(canvas, hints_rect, hints, kit, align="left", background="elevated", max_width=inner_width)


# ---------------------------------------------------------------------------
# Help overlay
# ---------------------------------------------------------------------------

def draw_help(canvas: Canvas, plan: LayoutPlan, controller: HelpController, kit: RenderKit) -> None:
    state = controller.state
    glyphs = kit.glyphs
    canvas.scrim(kit.s(fg="text_muted", bg="overlay"))
    rect = modal_geometry(plan.width, plan.height, kind="help")
    canvas.draw_box(
        rect,
        title=" Help & keybindings ",
        fill_style=kit.s(fg="text_primary", bg="elevated"),
        border_style=kit.s(fg="border_strong", bg="elevated"),
    )
    inner_x = rect.x + 2
    inner_width = max(0, rect.width - 4)
    if inner_width <= 0:
        return
    y = rect.y + 1
    search_y = y
    prompt = f"{glyphs.glyph('search')} "
    used = canvas.put(inner_x, search_y, prompt, kit.s(fg="accent", bg="elevated", bold=True), max_width=inner_width)
    if state.query:
        canvas.put(inner_x + used, search_y, state.query, kit.s(fg="text_primary", bg="elevated"), max_width=inner_width - used)
    else:
        canvas.put(inner_x + used, search_y, "Filter bindings…", kit.s(fg="text_subtle", bg="elevated"), max_width=inner_width - used)
    y += 1
    canvas.hline(rect.x + 1, y, max(0, rect.width - 2), char=glyphs.glyph("rule"), style=kit.s(fg="border_subtle", bg="elevated"))
    y += 1
    footer_y = rect.bottom - 2
    list_bottom = footer_y
    two_column = inner_width >= 72
    left_width = int(inner_width * 0.58) if two_column else inner_width
    right_x = inner_x + left_width + 2
    right_width = inner_width - left_width - 2 if two_column else 0
    if two_column:
        canvas.vline(right_x - 1, y, max(0, list_bottom - y), char=glyphs.glyph("pipe"), style=kit.s(fg="border_subtle", bg="elevated"))

    entries = controller.entries()
    selected_index = state.selected_index
    flat_index = 0
    row_y = y
    sections = controller.sections()
    for section in sections:
        if row_y >= list_bottom:
            break
        canvas.put(inner_x, row_y, section.title.upper(), kit.s(fg="text_subtle", bg="elevated", bold=True), max_width=left_width)
        row_y += 1
        for entry in section.entries:
            if row_y >= list_bottom:
                break
            selected = flat_index == selected_index
            row_bg = "accent_soft" if selected else "elevated"
            if selected:
                canvas.fill(Rect(inner_x, row_y, left_width, 1), " ", kit.s(bg="accent_soft"))
                canvas.put(inner_x, row_y, glyphs.glyph("active_bar"), kit.s(fg="accent", bg="accent_soft", bold=True), max_width=1)
            key_label = entry.keys_label
            key_budget = min(18, max(6, left_width // 3))
            keys_text = truncate(key_label, key_budget, glyphs.ellipsis)
            title_x = inner_x + 2 + key_budget + 1
            canvas.put(inner_x + 1, row_y, keys_text, kit.s(fg="accent" if selected else "text_muted", bg=row_bg, bold=selected), max_width=key_budget)
            title_budget = max(0, inner_x + left_width - title_x)
            canvas.put(
                title_x,
                row_y,
                entry.title,
                kit.s(fg="text_primary" if selected else "text_secondary", bg=row_bg, bold=selected),
                max_width=title_budget,
            )
            row_y += 1
            flat_index += 1
        if row_y < list_bottom:
            row_y += 1
    if not entries:
        canvas.put(inner_x, y, "No matching bindings", kit.s(fg="text_muted", bg="elevated"), max_width=left_width, align="center")

    if two_column:
        detail = controller.detail_lines(right_width)
        detail_y = y
        for line in detail:
            if detail_y >= list_bottom:
                break
            style = kit.s(
                fg="text_primary" if line == detail[0] else "text_secondary",
                bg="elevated",
                bold=line == detail[0],
            )
            for wrapped in wrap(line, right_width, max_lines=2) or [""]:
                if detail_y >= list_bottom:
                    break
                canvas.put(right_x, detail_y, wrapped, style, max_width=right_width)
                detail_y += 1
            detail_y += 1 if line != detail[0] else 1

    draw_hint_row(
        canvas,
        Rect(inner_x, footer_y, inner_width, 1),
        controller.model.footer_hints(),
        kit,
        align="left",
        background="elevated",
        max_width=inner_width,
    )


# ---------------------------------------------------------------------------
# Notification history overlay
# ---------------------------------------------------------------------------

def draw_notifications(canvas: Canvas, plan: LayoutPlan, manager: ToastManager, kit: RenderKit) -> None:
    glyphs = kit.glyphs
    canvas.scrim(kit.s(fg="text_muted", bg="overlay"))
    rect = modal_geometry(plan.width, plan.height, kind="notifications")
    canvas.draw_box(
        rect,
        title=" Notifications ",
        fill_style=kit.s(fg="text_primary", bg="elevated"),
        border_style=kit.s(fg="border_strong", bg="elevated"),
    )
    inner_x = rect.x + 2
    inner_width = max(0, rect.width - 4)
    if inner_width <= 0:
        return
    y = rect.y + 1
    footer_y = rect.bottom - 2
    list_bottom = footer_y
    history = manager.history
    if not history:
        canvas.put(inner_x, y + 1, "No notifications yet", kit.s(fg="text_muted", bg="elevated"), max_width=inner_width, align="center")
    else:
        for toast in history:
            if y + 1 >= list_bottom:
                break
            tone = toast.tone if isinstance(toast.tone, Tone) else TONES_BY_NAME.get(str(toast.tone), Tone.INFO)
            token = _tone_token(tone)
            glyph = glyphs.tone_glyph(tone)
            prefix = f"{glyph} "
            title = truncate(toast.title, max(4, inner_width - 3), glyphs.ellipsis)
            canvas.put(inner_x, y, prefix, kit.s(fg=token, bg="elevated", bold=True), max_width=2)
            canvas.put(inner_x + 2, y, title, kit.s(fg="text_primary" if not toast.dismissed else "text_muted", bg="elevated", bold=not toast.dismissed), max_width=inner_width - 2)
            y += 1
            if toast.body and y < list_bottom:
                body = truncate(toast.body, inner_width - 2, glyphs.ellipsis)
                canvas.put(inner_x + 2, y, body, kit.s(fg="text_muted", bg="elevated"), max_width=inner_width - 2)
                y += 1
            if y < list_bottom:
                canvas.hline(inner_x, y, inner_width, char=glyphs.glyph("rule"), style=kit.s(fg="border_subtle", bg="elevated"))
                y += 1
    hints = (("Enter", "open latest"), ("Esc", "close"), ("F8", "toggle"))
    draw_hint_row(
        canvas,
        Rect(inner_x, footer_y, inner_width, 1),
        hints,
        kit,
        align="left",
        background="elevated",
        max_width=inner_width,
    )


# ---------------------------------------------------------------------------
# Full frame
# ---------------------------------------------------------------------------

def _content_style(line: str, kit: RenderKit) -> ShellStyle:
    stripped = line.lstrip()
    if not stripped:
        return kit.s(fg="text_secondary", bg="background")
    first = stripped[0]
    if first in ("✓", "+") and not kit.glyphs.ascii:
        return kit.s(fg="success", bg="background")
    if first in ("✕", "x") and stripped[:2] in ("✕ ", "x "):
        return kit.s(fg="error", bg="background")
    if first in ("!", "▲"):
        return kit.s(fg="warning", bg="background")
    if first in ("›", ">") and stripped[:2] in ("› ", "> "):
        return kit.s(fg="accent", bg="background")
    if first in ("●", "*") and stripped[:2] in ("● ", "* "):
        return kit.s(fg="info", bg="background")
    return kit.s(fg="text_secondary", bg="background")


def draw_main_content(canvas: Canvas, plan: LayoutPlan, snapshot: ShellSnapshot, kit: RenderKit) -> None:
    rect = plan.main
    if rect.is_empty:
        return
    canvas.fill(rect, " ", kit.s(fg="text_secondary", bg="background"))
    gutter = plan.gutter
    inner_x = rect.x + gutter
    inner_width = max(0, rect.width - 2 * gutter)
    if inner_width <= 0:
        return
    top_padding = 1 if rect.height > 4 else 0
    y = rect.y + top_padding
    for line in snapshot.main_lines:
        if y >= rect.bottom:
            break
        if line is None:
            y += 1
            continue
        text = str(line)
        if text == "":
            y += 1
            continue
        style = _content_style(text, kit)
        canvas.put(inner_x, y, text, style, max_width=inner_width)
        y += 1
    if not snapshot.main_lines and snapshot.message:
        mid_y = rect.y + max(0, rect.height // 2 - 1)
        canvas.put(inner_x, mid_y, snapshot.message, kit.s(fg="text_muted", bg="background"), max_width=inner_width, align="center")


def draw_context(canvas: Canvas, plan: LayoutPlan, snapshot: ShellSnapshot, kit: RenderKit) -> None:
    if not snapshot.show_context or not snapshot.context_lines:
        return
    if plan.show_context and plan.context.width > 0 and not plan.context_overlay:
        rect = plan.context
        canvas.fill(rect, " ", kit.s(fg="text_secondary", bg="background_alt"))
        canvas.vline(rect.x, rect.y, rect.height, style=kit.s(fg="border_subtle", bg="background_alt"))
        inner_x = rect.x + 2
        inner_width = max(0, rect.width - 3)
        y = rect.y + 1
        canvas.put(inner_x, y, "CONTEXT", kit.s(fg="text_subtle", bg="background_alt", bold=True), max_width=inner_width)
        y += 1
        for line in snapshot.context_lines:
            if y >= rect.bottom - 1:
                break
            if line == "":
                y += 1
                continue
            canvas.put(inner_x, y, line, kit.s(fg="text_muted", bg="background_alt"), max_width=inner_width)
            y += 1
    elif snapshot.show_context:
        # Overlay context panel on standard/compact widths.
        width = min(40, max(28, plan.width - 4))
        if width > plan.main.width:
            width = plan.main.width
        rect = Rect(plan.main.right - width, plan.main.y + 1, width, max(4, plan.main.height - 2))
        canvas.draw_box(
            rect,
            title=" Context ",
            fill_style=kit.s(fg="text_primary", bg="elevated"),
            border_style=kit.s(fg="border", bg="elevated"),
        )
        inner_x = rect.x + 2
        inner_width = max(0, rect.width - 4)
        y = rect.y + 1
        for line in snapshot.context_lines:
            if y >= rect.bottom - 1:
                break
            canvas.put(inner_x, y, line, kit.s(fg="text_secondary", bg="elevated"), max_width=inner_width)
            y += 1


def draw_resize_message(canvas: Canvas, plan: LayoutPlan, kit: RenderKit) -> None:
    canvas.fill(canvas.bounds, " ", kit.s(fg="text_primary", bg="background"))
    message = plan.resize_message or "Terminal too small"
    lines = wrap(message, max(10, plan.width - 4))
    start_y = max(0, (plan.height - len(lines)) // 2)
    for index, line in enumerate(lines):
        canvas.put(0, start_y + index, line, kit.s(fg="warning", bg="background", bold=True), max_width=plan.width, align="center")


def render_snapshot(
    snapshot: ShellSnapshot,
    *,
    theme: ShellTheme,
    resolver: Optional[StyleResolver] = None,
    glyphs: Optional[ShellGlyphs] = None,
    plan: Optional[LayoutPlan] = None,
) -> Canvas:
    """Render a complete shell frame into a :class:`Canvas`."""

    kit = RenderKit(theme, resolver, glyphs)
    if plan is None:
        plan = compute_layout(
            snapshot.width,
            snapshot.height,
            sidebar_collapsed=snapshot.sidebar.collapsed,
            show_keyhints=bool(snapshot.key_hints),
        )
    canvas = Canvas(plan.width, plan.height, default_style=kit.s(fg="text_primary", bg="background"), glyphs=kit.glyphs)
    canvas.fill(canvas.bounds, " ", kit.s(fg="text_primary", bg="background"))
    if plan.too_small:
        draw_resize_message(canvas, plan, kit)
        return canvas

    draw_topbar(canvas, plan, snapshot, kit)
    draw_breadcrumbs(canvas, plan, snapshot, kit)
    draw_sidebar(canvas, plan, snapshot, kit)
    draw_main_content(canvas, plan, snapshot, kit)
    draw_context(canvas, plan, snapshot, kit)
    draw_tabs(canvas, plan, snapshot, kit)
    draw_key_hints(canvas, plan, snapshot, kit)
    draw_status(canvas, plan, snapshot, kit)

    # Toasts sit above content, below modal/overlay.
    toasts = [t for t in snapshot.toasts if isinstance(t, Toast)]
    if toasts:
        draw_toasts(canvas, plan, toasts, kit)

    overlay = snapshot.overlay
    if isinstance(overlay, PaletteController):
        draw_palette(canvas, plan, overlay, kit)
    elif isinstance(overlay, HelpController):
        draw_help(canvas, plan, overlay, kit)
    elif isinstance(overlay, ToastManager):
        draw_notifications(canvas, plan, overlay, kit)
    elif overlay is not None and hasattr(overlay, "draw"):
        try:
            overlay.draw(canvas, plan, kit)
        except Exception:
            overlay = None

    modal = snapshot.modal
    if isinstance(modal, ModalState):
        draw_modal(canvas, plan, modal, kit)
    elif isinstance(modal, ModalSpec):
        draw_modal(canvas, plan, ModalState(spec=modal), kit)
    return canvas


__all__ = [
    "RenderKit",
    "draw_breadcrumbs",
    "draw_context",
    "draw_help",
    "draw_hint_row",
    "draw_key_hints",
    "draw_main_content",
    "draw_modal",
    "draw_notifications",
    "draw_palette",
    "draw_resize_message",
    "draw_sidebar",
    "draw_status",
    "draw_tabs",
    "draw_toasts",
    "draw_topbar",
    "render_snapshot",
]
