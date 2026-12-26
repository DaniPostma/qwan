"""Non-interactive renderer fallback for the command palette.

Uses Rich when available for palette styling, otherwise emits clean plain text.
Shares the same controller/search/preview code as the Textual modal widget.
"""

from __future__ import annotations

import textwrap
from typing import Any, Iterable, Sequence

from .controller import ALL_CATEGORIES_LABEL, PaletteController
from .models import Command, CommandContext, CommandMatch, Highlight, PreviewContent
from .preview import format_preview_plain
from .registry import CommandRegistry
from .theme import PaletteTheme, resolve_theme, supports_unicode

try:  # Rich is a declared stack dependency but degrade gracefully.
    from rich.console import Console  # type: ignore
    from rich.console import Group  # type: ignore
    from rich.text import Text  # type: ignore

    RICH_AVAILABLE = True
except Exception:  # pragma: no cover - exercised only without Rich
    Console = None  # type: ignore
    Group = None  # type: ignore
    Text = None  # type: ignore
    RICH_AVAILABLE = False

__all__ = [
    "RICH_AVAILABLE",
    "PaletteRenderer",
    "render_palette",
    "build_result_text",
    "build_preview_text",
    "build_preview_renderable",
    "format_result_plain",
    "format_preview_plain",
]


def _truncate(text: str, width: int, ellipsis: str = "…") -> str:
    if width <= 0:
        return ""
    if len(text) <= width:
        return text
    if width <= len(ellipsis):
        return ellipsis[:width]
    return text[: width - len(ellipsis)] + ellipsis


def _clip_spans(
    spans: Iterable[tuple[int, int]],
    width: int,
    length: int,
    ellipsis: str = "…",
) -> tuple[str, tuple[tuple[int, int], ...]]:
    """Clip span list against a string that may be shortened to *width*."""
    ordered = sorted((max(0, s), min(length, e)) for s, e in spans if e > s)
    if length <= width:
        return "", tuple((s, e) for s, e in ordered if e > s)
    if width <= len(ellipsis):
        return "", ()
    cut = width - len(ellipsis)
    clipped = []
    for s, e in ordered:
        if s >= cut:
            continue
        clipped.append((s, min(e, cut)))
    return "", tuple(clipped)


def _truncate_with_spans(
    text: str,
    spans: Iterable[tuple[int, int]],
    width: int,
    ellipsis: str = "…",
) -> tuple[str, tuple[tuple[int, int], ...]]:
    if width <= 0:
        return "", ()
    length = len(text)
    if length <= width:
        clipped = tuple((max(0, s), min(length, e)) for s, e in spans if min(length, e) > max(0, s))
        return text, clipped
    if width <= len(ellipsis):
        return ellipsis[:width], ()
    cut = width - len(ellipsis)
    clipped_list = []
    for s, e in spans:
        s = max(0, s)
        e = min(length, e)
        if s >= cut or e <= s:
            continue
        clipped_list.append((s, min(e, cut)))
    return text[:cut] + ellipsis, tuple(clipped_list)


def _field_spans(match: CommandMatch | None, field: str, length: int) -> tuple[tuple[int, int], ...]:
    if match is None:
        return ()
    out: list[tuple[int, int]] = []
    for hl in match.highlights_for(field):
        clamped = hl.clamped(length)
        if clamped is not None:
            out.append((clamped.start, clamped.end))
    return tuple(out)


def _rich_style(*parts: str | None) -> str:
    return " ".join(p for p in parts if p)


def build_result_text(
    command: Command,
    match: CommandMatch | None,
    *,
    width: int = 60,
    theme: PaletteTheme | None = None,
    selected: bool = False,
    unicode: bool | None = None,
) -> Any:
    """Build a two-line Rich ``Text`` row for a command result."""
    if not RICH_AVAILABLE:
        return format_result_plain(
            command,
            match,
            width=width,
            theme=theme,
            selected=selected,
            unicode=unicode,
        )
    theme = theme or resolve_theme()
    if unicode is None:
        unicode = supports_unicode()
    ellipsis = theme.glyph("ellipsis") if unicode else "..."
    pointer = theme.glyph("pointer") if selected and unicode else (">" if selected else " ")
    if selected and not unicode:
        pointer = ">"
    base = _rich_style("bold", theme.selection_fg if selected else theme.text, f"on {theme.selection_bg}" if selected else None)
    sub = _rich_style(theme.selection_fg if selected else theme.muted, f"on {theme.selection_bg}" if selected else None)
    dim = _rich_style(theme.selection_fg if selected else theme.muted, f"on {theme.selection_bg}" if selected else None)
    highlight_style = _rich_style("bold", theme.highlight_fg, f"on {theme.highlight_bg}")
    key_style = _rich_style(theme.selection_fg if selected else theme.accent, f"on {theme.selection_bg}" if selected else None, "bold")

    row = Text()
    # Line 1: pointer + command name + keybinding.
    row.append(pointer + " ", style=_rich_style(theme.accent if not selected else theme.selection_fg, f"on {theme.selection_bg}" if selected else None, "bold"))
    available_width = max(8, width - len(pointer) - 2)
    key_label = f"  [{command.keybinding}]" if command.keybinding else ""
    suffix_parts: list[str] = []
    if key_label:
        suffix_parts.append(key_label)
    cat_label = f"  [{command.category}]"
    suffix_width = len(key_label) + len(cat_label)
    name_width = max(8, available_width - suffix_width)
    name_text, name_spans = _truncate_with_spans(
        command.name,
        _field_spans(match, "name", len(command.name)),
        name_width,
        ellipsis,
    )
    row.append(name_text, style=base)
    for start, end in name_spans:
        row.stylize(highlight_style, start + len(pointer) + 1, end + len(pointer) + 1)
    if key_label and len(pointer) + 1 + len(name_text) + len(key_label) <= width:
        row.append(key_label, style=key_style)
    if len(pointer) + 1 + len(name_text) + len(key_label) + len(cat_label) <= width:
        row.append(cat_label, style=dim)
        suffix_parts.append(cat_label)
    elif len(pointer) + 1 + len(name_text) + len(cat_label) <= width and not key_label:
        row.append(cat_label, style=dim)

    # Line 2: title/description with highlights.
    indent = " " * (len(pointer) + 1)
    secondary_parts: list[tuple[str, str, tuple[tuple[int, int], ...]]] = []
    if command.title and command.title != command.name:
        secondary_parts.append(
            (
                command.title,
                sub,
                _field_spans(match, "title", len(command.title)),
            )
        )
    if command.description:
        secondary_parts.append(
            (
                command.description,
                dim,
                _field_spans(match, "description", len(command.description)),
            )
        )
    if not secondary_parts and command.tags:
        tag_text = " ".join(f"#{t}" for t in command.tags)
        secondary_parts.append((tag_text, dim, ()))

    row.append("\n")
    row.append(indent)
    used = len(indent)
    sep = theme.glyph("separator") if unicode else " | "
    for idx, (text_value, style, spans) in enumerate(secondary_parts):
        if idx > 0:
            sep_text = " — "
            if used + len(sep_text) >= width:
                break
            row.append(sep_text, style=dim)
            used += len(sep_text)
        remaining = max(0, width - used)
        if remaining <= 2:
            break
        shown, clipped = _truncate_with_spans(text_value, spans, remaining, ellipsis)
        offset = len(row.plain)
        row.append(shown, style=style)
        for start, end in clipped:
            row.stylize(highlight_style, offset + start, offset + end)
        used += len(shown)
        if len(shown) < len(text_value):
            break
    return row


def format_result_plain(
    command: Command,
    match: CommandMatch | None = None,
    *,
    width: int = 76,
    theme: PaletteTheme | None = None,
    selected: bool = False,
    unicode: bool | None = None,
) -> str:
    theme = theme or resolve_theme()
    if unicode is None:
        unicode = supports_unicode()
    ellipsis = theme.glyph("ellipsis") if unicode else "..."
    pointer = ">" if selected else " "
    if selected and unicode:
        pointer = theme.glyph("pointer", ">")
    line1 = f"{pointer} {command.name}"
    suffix = ""
    if command.keybinding:
        suffix += f"  [{command.keybinding}]"
    suffix += f"  [{command.category}]"
    if len(line1) + len(suffix) <= width:
        line1 += suffix
    line1 = _truncate(line1, width, ellipsis)
    pieces: list[str] = []
    if command.title and command.title != command.name:
        pieces.append(command.title)
    if command.description:
        pieces.append(command.description)
    if not pieces and command.tags:
        pieces.append(" ".join(f"#{t}" for t in command.tags))
    line2 = "  " + " — ".join(pieces) if pieces else ""
    line2 = _truncate(line2, width, ellipsis)
    return line1 + ("\n" + line2 if line2 else "")


def _wrap_label_value(label: str, value: str, width: int) -> list[str]:
    prefix = f"{label}: "
    lines: list[str] = []
    for value_index, value_line in enumerate(str(value).splitlines() or [""]):
        first = value_index == 0
        wrap_width = max(8, width - (len(prefix) if first else len(prefix)))
        wrapped = textwrap.wrap(value_line, width=wrap_width) or [""]
        for piece_index, piece in enumerate(wrapped):
            if first and piece_index == 0:
                lines.append(f"{prefix}{piece}")
            else:
                lines.append(" " * len(prefix) + piece)
    return lines


def build_preview_text(
    preview: PreviewContent,
    *,
    width: int = 38,
    theme: PaletteTheme | None = None,
    unicode: bool | None = None,
) -> Any:
    """Build a styled Rich ``Text`` for the preview pane."""
    if not RICH_AVAILABLE:
        return format_preview_plain(preview, width=width, unicode=bool(unicode if unicode is not None else supports_unicode()))
    theme = theme or resolve_theme()
    if unicode is None:
        unicode = supports_unicode()
    ellipsis = theme.glyph("ellipsis") if unicode else "..."
    width = max(12, int(width))
    text = Text()
    title = _truncate(preview.title or "", width, ellipsis)
    if title:
        text.append(title, style=_rich_style("bold", theme.danger if preview.danger else theme.accent))
        text.append("\n")
    subtitle = _truncate(preview.subtitle or "", width, ellipsis)
    if subtitle:
        text.append(subtitle, style=theme.muted)
        text.append("\n")
    if title or subtitle:
        rule_char = "─" if unicode else "-"
        text.append(rule_char * min(width, 36), style=theme.border)
        text.append("\n")
    for label, value in preview.metadata:
        for idx, line in enumerate(_wrap_label_value(label, value, width)):
            if idx == 0:
                text.append(f"{label}: ", style=_rich_style("bold", theme.muted))
                text.append(line[len(label) + 2 :] + "\n", style=theme.text)
            else:
                text.append(line + "\n", style=theme.text)
    if (preview.metadata and (preview.body or preview.tags)) or preview.metadata:
        if preview.body or preview.tags:
            text.append("\n")
    if preview.loading and not preview.body:
        text.append("Loading preview…", style=theme.muted)
        text.append("\n")
    elif preview.body:
        for raw_line in preview.body.split("\n"):
            if not raw_line.strip():
                text.append("\n")
                continue
            for wrapped in textwrap.wrap(raw_line, width=width) or [""]:
                style = theme.danger if preview.danger and wrapped.startswith("Warning") else theme.text
                text.append(wrapped + "\n", style=style)
    if preview.tags:
        tag_line = " ".join(f"#{tag}" for tag in preview.tags)
        for chunk in textwrap.wrap(tag_line, width=width) or [tag_line]:
            text.append(chunk + "\n", style=theme.muted)
    if preview.actions:
        text.append("\n")
        sep = theme.glyph("separator") if unicode else " | "
        action_line = sep.join(preview.actions)
        for chunk in textwrap.wrap(action_line, width=width) or [action_line]:
            text.append(chunk + "\n", style=theme.muted)
    if text.plain.endswith("\n"):
        try:
            # Rich Text supports slicing; drop the final newline cleanly.
            trimmed = text[:-1]
            if isinstance(trimmed, Text):
                return trimmed
        except Exception:
            pass
    return text


def build_preview_renderable(
    preview: PreviewContent,
    *,
    width: int = 38,
    theme: PaletteTheme | None = None,
    unicode: bool | None = None,
) -> Any:
    """Return preview Rich renderable, composing custom renderables if present."""
    base = build_preview_text(preview, width=width, theme=theme, unicode=unicode)
    if preview.renderable is not None and RICH_AVAILABLE:
        try:
            return Group(base, preview.renderable)
        except Exception:
            return base
    return base


class PaletteRenderer:
    """Plain/Rich non-interactive palette snapshot renderer."""

    def __init__(
        self,
        registry: CommandRegistry,
        *,
        theme: PaletteTheme | None = None,
        console: Any = None,
        width: int = 88,
        height: int = 26,
        limit: int = 50,
        context: CommandContext | None = None,
        preview: bool = True,
        use_rich: bool = True,
        unicode: bool | None = None,
        title: str = "QWAN Command Palette",
    ) -> None:
        self.registry = registry
        self.theme = theme or resolve_theme()
        self.console = console
        self.width = max(40, int(width))
        self.height = max(12, int(height))
        self.use_rich = bool(use_rich and RICH_AVAILABLE)
        self.unicode = supports_unicode() if unicode is None else bool(unicode)
        self.title = title
        self.controller = PaletteController(
            registry,
            context=context,
            limit=limit,
            page_size=max(1, self.height // 4),
            preview_visible=preview,
        )
        self._last_query: str | None = None
        self._last_category: str | None | object = object()
        self._last_selected = 0

    # ------------------------------------------------------------- snapshot
    def _prepare(
        self,
        query: str,
        category: str | None,
        selected: int,
    ) -> tuple[tuple[CommandMatch, ...], int, str | None]:
        controller = self.controller
        state = controller.state
        if query != self._last_query:
            controller.set_query(query)
            self._last_query = query
        if category != self._last_category:
            # Set category without double-searching.
            state.category = category
            controller.set_query(state.query)
            self._last_category = category
        matches = state.search.matches
        if matches:
            selected = max(0, min(int(selected), len(matches) - 1))
            if selected != state.selected_index:
                controller.select(selected)
            else:
                controller._refresh_preview()
        return matches, state.selected_index, state.category

    def _category_bar_text(self, width: int) -> str:
        state = self.controller.state
        cats = [(name, count) for name, count in self.registry.categories()]
        parts = [f"{ALL_CATEGORIES_LABEL} ({len(self.registry)})"]
        for name, count in cats:
            parts.append(f"{name} ({count})")
        sep = self.theme.glyph("separator") if self.unicode else " | "
        line = "Categories: " + sep.join(parts)
        if state.category:
            line += f"   filter: {state.category}"
        ellipsis = self.theme.glyph("ellipsis") if self.unicode else "..."
        return _truncate(line, width, ellipsis)

    def _visible_rows(self, preview_visible: bool) -> int:
        chrome = 6  # header, query, categories, separator, footer, blank
        preview_lines = min(12, max(4, self.height // 3)) + 2 if preview_visible else 0
        available = max(2, self.height - chrome - preview_lines)
        return max(1, available // 2)

    def snapshot(
        self,
        query: str = "",
        *,
        selected: int = 0,
        category: str | None = None,
        show_preview: bool | None = None,
        width: int | None = None,
        height: int | None = None,
    ) -> str:
        """Render a full plain-text snapshot (no ANSI codes)."""
        if width is not None:
            self.width = max(40, int(width))
        if height is not None:
            self.height = max(12, int(height))
        show_preview = self.controller.state.preview_visible if show_preview is None else show_preview
        matches, selected_index, active_category = self._prepare(query, category, selected)
        state = self.controller.state
        w = self.width
        theme = self.theme
        sep_char = "-" if not self.unicode else "─"
        ellipsis = "..." if not self.unicode else "…"
        lines: list[str] = []
        header = f"{self.title}  ·  {len(matches)}/{len(self.registry)} commands"
        lines.append(_truncate(header, w, ellipsis))
        prompt = ">" if not self.unicode else theme.glyph("search", ">")
        query_text = state.query if state.query else "Type a command…"
        lines.append(_truncate(f"{prompt} {query_text}", w, ellipsis))
        lines.append(_truncate(self._category_bar_text(w), w, ellipsis))
        lines.append(sep_char * min(w, 88))

        visible_rows = self._visible_rows(show_preview)
        if matches:
            start = max(0, min(selected_index - visible_rows + 1, len(matches) - visible_rows))
            end = min(len(matches), start + visible_rows)
            for idx in range(start, end):
                match = matches[idx]
                is_selected = idx == selected_index
                plain = format_result_plain(
                    match.command,
                    match,
                    width=w,
                    theme=theme,
                    selected=is_selected,
                    unicode=self.unicode,
                )
                lines.extend(plain.split("\n"))
            if end < len(matches):
                lines.append(_truncate(f"  … {len(matches) - end} more", w, ellipsis))
        else:
            lines.append("  No matching commands.")
            for suggestion in state.search.suggestions:
                lines.append(
                    _truncate(
                        f"    Did you mean: {suggestion.command.name}  ({suggestion.command.title})",
                        w,
                        ellipsis,
                    )
                )
            if not state.search.suggestions:
                lines.append("  Try a shorter query or #tag / @category filter.")

        if show_preview:
            lines.append(sep_char * min(w, 88))
            lines.append("Preview")
            preview = state.preview
            plain_preview = format_preview_plain(preview, width=w, unicode=self.unicode)
            preview_lines = plain_preview.split("\n")
            max_preview_lines = min(12, max(4, self.height // 3))
            lines.extend(preview_lines[:max_preview_lines])
            if len(preview_lines) > max_preview_lines:
                lines.append(ellipsis)
            if state.error:
                lines.append(_truncate(f"Error: {state.error}", w, ellipsis))
            if state.confirm_pending:
                lines.append(
                    _truncate(
                        f"Confirm: press Enter again to run {state.confirm_pending}, Esc to cancel.",
                        w,
                        ellipsis,
                    )
                )
        sep_text = theme.glyph("separator") if self.unicode else " | "
        footer = f"{theme.glyph('arrows') if self.unicode else '^v'} navigate{sep_text}Enter run{sep_text}Tab preview{sep_text}Esc close"
        lines.append(_truncate(footer, w, ellipsis))
        return "\n".join(lines[: self.height])

    # ------------------------------------------------------------- rich out
    def build_rich_text(
        self,
        query: str = "",
        *,
        selected: int = 0,
        category: str | None = None,
        show_preview: bool | None = None,
    ) -> Any:
        """Return a styled Rich Text snapshot (falls back to plain str)."""
        if not RICH_AVAILABLE:
            return self.snapshot(query, selected=selected, category=category, show_preview=show_preview)
        if show_preview is None:
            show_preview = self.controller.state.preview_visible
        matches, selected_index, _active_category = self._prepare(query, category, selected)
        state = self.controller.state
        w = self.width
        theme = self.theme
        ellipsis = self.theme.glyph("ellipsis") if self.unicode else "..."
        rule = ("─" if self.unicode else "-") * min(w, 88)
        out = Text()
        header = f"{self.title}  ·  {len(matches)}/{len(self.registry)} commands"
        out.append(_truncate(header, w, ellipsis), style=_rich_style("bold", theme.accent))
        out.append("\n")
        prompt = theme.glyph("search", ">") if self.unicode else ">"
        out.append(f"{prompt} ", style=_rich_style("bold", theme.accent))
        if state.query:
            out.append(_truncate(state.query, max(1, w - 2), ellipsis), style=theme.text)
        else:
            out.append(_truncate("Type a command…", max(1, w - 2), ellipsis), style=theme.muted)
        out.append("\n")
        out.append(_truncate(self._category_bar_text(w), w, ellipsis), style=theme.muted)
        out.append("\n")
        out.append(rule + "\n", style=theme.border)

        visible_rows = self._visible_rows(show_preview)
        if matches:
            start = max(0, min(selected_index - visible_rows + 1, len(matches) - visible_rows))
            end = min(len(matches), start + visible_rows)
            for idx in range(start, end):
                match = matches[idx]
                row = build_result_text(
                    match.command,
                    match,
                    width=w,
                    theme=theme,
                    selected=idx == selected_index,
                    unicode=self.unicode,
                )
                out.append(row)
                out.append("\n")
            if end < len(matches):
                out.append(_truncate(f"  … {len(matches) - end} more", w, ellipsis) + "\n", style=theme.muted)
        else:
            out.append("  No matching commands.\n", style=theme.muted)
            for suggestion in state.search.suggestions:
                out.append(
                    _truncate(
                        f"    Did you mean: {suggestion.command.name}  ({suggestion.command.title})",
                        w,
                        ellipsis,
                    )
                    + "\n",
                    style=_rich_style(theme.accent),
                )
            if not state.search.suggestions:
                out.append("  Try a shorter query or #tag / @category filter.\n", style=theme.muted)

        if show_preview:
            out.append(rule + "\n", style=theme.border)
            out.append("Preview\n", style=_rich_style("bold", theme.muted))
            preview = state.preview
            preview_text = build_preview_text(preview, width=max(20, w), theme=theme, unicode=self.unicode)
            max_preview_lines = min(12, max(4, self.height // 3))
            plain_lines = preview_text.plain.split("\n") if hasattr(preview_text, "plain") else str(preview_text).split("\n")
            # For Rich Text we can slice line ranges by rendering into the output.
            if hasattr(preview_text, "split"):
                try:
                    chunks = preview_text.split("\n", allow_blank=True)
                    for chunk in chunks[:max_preview_lines]:
                        out.append(chunk)
                        out.append("\n")
                except Exception:
                    for line in plain_lines[:max_preview_lines]:
                        out.append(line + "\n", style=theme.text)
            else:
                for line in plain_lines[:max_preview_lines]:
                    out.append(line + "\n", style=theme.text)
            if state.error:
                out.append(_truncate(f"Error: {state.error}", w, ellipsis) + "\n", style=_rich_style("bold", theme.danger))
            if state.confirm_pending:
                out.append(
                    _truncate(
                        f"Confirm: press Enter again to run {state.confirm_pending}, Esc to cancel.",
                        w,
                        ellipsis,
                    )
                    + "\n",
                    style=_rich_style("bold", theme.warning),
                )
        sep_text = theme.glyph("separator") if self.unicode else " | "
        footer = f"{theme.glyph('arrows') if self.unicode else '^v'} navigate{sep_text}Enter run{sep_text}Tab preview{sep_text}Esc close"
        out.append(_truncate(footer, w, ellipsis), style=theme.muted)
        return out

    def render(
        self,
        query: str = "",
        *,
        selected: int = 0,
        category: str | None = None,
        show_preview: bool | None = None,
        width: int | None = None,
        height: int | None = None,
        console: Any = None,
    ) -> str:
        """Print the palette snapshot and return the plain-text snapshot."""
        if width is not None:
            self.width = max(40, int(width))
        if height is not None:
            self.height = max(12, int(height))
        target = console if console is not None else self.console
        if self.use_rich and RICH_AVAILABLE:
            if target is None:
                target = Console(width=self.width, highlight=False, soft_wrap=False)
            try:
                rich_text = self.build_rich_text(
                    query,
                    selected=selected,
                    category=category,
                    show_preview=show_preview,
                )
                if isinstance(rich_text, Text):
                    target.print(rich_text, crop=False, overflow="fold")
                else:
                    target.print(rich_text)
            except Exception:
                # Rendering must never fail the CLI fallback path.
                if target is not None:
                    try:
                        target.print(self.snapshot(query, selected=selected, category=category, show_preview=show_preview))
                    except Exception:
                        pass
        else:
            snapshot = self.snapshot(query, selected=selected, category=category, show_preview=show_preview)
            if target is not None:
                try:
                    target.print(snapshot)
                except Exception:
                    print(snapshot)
            else:
                print(snapshot)
        return self.snapshot(query, selected=selected, category=category, show_preview=show_preview)


def render_palette(
    registry: CommandRegistry,
    query: str = "",
    *,
    console: Any = None,
    width: int = 88,
    height: int = 26,
    selected: int = 0,
    preview: bool = True,
    theme: PaletteTheme | None = None,
    context: CommandContext | None = None,
    show_preview: bool | None = None,
    use_rich: bool = True,
) -> str:
    """Render a palette snapshot to console/print and return the text."""
    renderer = PaletteRenderer(
        registry,
        theme=theme,
        console=console,
        width=width,
        height=height,
        context=context,
        preview=preview,
        use_rich=use_rich,
    )
    return renderer.render(
        query,
        selected=selected,
        show_preview=preview if show_preview is None else show_preview,
    )
