"""Key hint formatting and inline help for the QWAN TUI."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Sequence

from .keymap import Binding, KeyContext, KeymapRegistry, Mode, Scope

__all__ = [
    "KeyHint",
    "HelpSection",
    "collect_key_hints",
    "format_key_label",
    "format_key_hint",
    "format_key_hints",
    "truncate_hints",
    "format_hint_bar",
    "InlineHelpModel",
    "format_inline_help",
]


@dataclass(frozen=True)
class KeyHint:
    """A rendered hint: chord label + human description + action metadata."""

    chord: str
    description: str
    action: str = ""
    scope: str = ""
    group: str = ""
    mode: Mode | None = None
    hidden: bool = False

    @property
    def key(self) -> str:
        if self.chord:
            return self.chord
        return self.action


@dataclass(frozen=True)
class HelpSection:
    """Grouped hints for inline help."""

    title: str
    hints: tuple[KeyHint, ...]


def _humanize_action(action: str) -> str:
    tail = action.rsplit(".", 1)[-1]
    return tail.replace("_", " ").strip().capitalize() or action


def _binding_to_hint(binding: Binding) -> KeyHint:
    description = binding.description or _humanize_action(binding.action)
    return KeyHint(
        chord=binding.chord.serialize(),
        description=description,
        action=binding.action,
        scope=binding.scope,
        group=binding.group,
        mode=binding.mode,
        hidden=binding.hidden,
    )


def collect_key_hints(
    registry: KeymapRegistry,
    context: KeyContext | None = None,
    *,
    scopes: Sequence[str] | None = None,
    mode: Mode | str | None = None,
    include_hidden: bool = False,
    dedupe_chords: bool = True,
) -> list[KeyHint]:
    """Collect hint records for the active context.

    Bindings are ordered by precedence (most specific first).  With
    *dedupe_chords* the first binding for each rendered chord wins.
    """

    ctx = context
    if ctx is None:
        ctx = KeyContext(
            scopes=tuple(scopes) if scopes is not None else (),
            mode=Mode.coerce(mode) if mode is not None else Mode.DEFAULT,
        )
    elif mode is not None or scopes is not None:
        ctx = KeyContext(
            scopes=tuple(scopes) if scopes is not None else ctx.scopes,
            mode=Mode.coerce(mode) if mode is not None else ctx.mode,
        )
    hints: list[KeyHint] = []
    seen_chords: set[str] = set()
    seen_actions: set[tuple[str, str]] = set()
    for binding in registry.active_bindings(ctx):
        if binding.hidden and not include_hidden:
            continue
        hint = _binding_to_hint(binding)
        if dedupe_chords and hint.chord in seen_chords:
            continue
        # Do not repeat the same action under an identical visible label.
        if dedupe_chords and (hint.action, hint.description) in seen_actions:
            continue
        seen_chords.add(hint.chord)
        seen_actions.add((hint.action, hint.description))
        hints.append(hint)
    return hints


def format_key_label(chord: str, *, style: str = "plain") -> str:
    """Format a chord label for display.

    *style* is ``"plain"`` (``Ctrl-K``), ``"bracket"`` (``[Ctrl-K]``) or
    ``"braces"`` (``{Ctrl-K}``).
    """

    text = str(chord)
    if style == "plain":
        return text
    if style == "bracket":
        return f"[{text}]"
    if style == "braces":
        return f"{{{text}}}"
    if style == "parentheses":
        return f"({text})"
    if style == "colon":
        return f"{text}:"
    raise ValueError(f"unknown key label style: {style!r}")


def format_key_hint(
    hint: KeyHint | Binding,
    *,
    key_style: str = "plain",
    template: str = "{key} {description}",
    separator: str = " ",
) -> str:
    """Render one hint with configurable key label style and template."""

    if isinstance(hint, Binding):
        hint = _binding_to_hint(hint)
    key = format_key_label(hint.chord, style=key_style)
    return template.format(
        key=key,
        chord=hint.chord,
        description=hint.description,
        action=hint.action,
        group=hint.group,
        separator=separator,
    )


def format_key_hints(
    hints: Iterable[KeyHint | Binding],
    *,
    width: int | None = None,
    separator: str = "  ",
    key_style: str = "plain",
    template: str = "{key} {description}",
    max_items: int | None = None,
    overflow_template: str = "+{count} more",
) -> str:
    """Render a list of hints as a single line, optionally width-constrained."""

    rendered = [
        format_key_hint(hint, key_style=key_style, template=template)
        for hint in hints
    ]
    if max_items is not None and max_items >= 0 and len(rendered) > max_items:
        extra = len(rendered) - max_items
        rendered = rendered[:max_items]
        if extra:
            rendered.append(overflow_template.format(count=extra))
    return truncate_hints(rendered, width=width, separator=separator)


def truncate_hints(
    items: Sequence[str],
    *,
    width: int | None = None,
    separator: str = "  ",
    ellipsis: str = "…",
) -> str:
    """Join hint items while fitting inside *width* cells/characters."""

    render_items = [str(item) for item in items if str(item)]
    if not render_items:
        return ""
    full = separator.join(render_items)
    if width is None or width <= 0 or len(full) <= width:
        if width is not None and width <= 0:
            return ""
        return full
    kept: list[str] = []
    used = 0
    for index, item in enumerate(render_items):
        remaining = len(render_items) - index - 1
        sep_len = len(separator) if kept else 0
        suffix = f" +{remaining}" if remaining else ""
        projected = used + sep_len + len(item) + len(suffix)
        if projected <= width:
            kept.append(item)
            used += sep_len + len(item)
        else:
            break
    remaining_count = len(render_items) - len(kept)
    if not kept:
        if width <= len(ellipsis):
            return ellipsis[:width]
        return render_items[0][: width - len(ellipsis)] + ellipsis
    suffix = f" +{remaining_count}" if remaining_count else ""
    result = separator.join(kept)
    if remaining_count and len(result) + len(suffix) > width:
        # Replace the tail item with the overflow marker.
        while kept:
            kept.pop()
            remaining_count += 1
            suffix = f" +{remaining_count}"
            result = separator.join(kept)
            if len(result) + len(suffix) <= width or not kept:
                break
    return result + suffix


def format_hint_bar(
    registry: KeymapRegistry,
    context: KeyContext | None = None,
    *,
    width: int | None = None,
    scopes: Sequence[str] | None = None,
    mode: Mode | str | None = None,
    include_hidden: bool = False,
    key_style: str = "plain",
    template: str = "{key} {description}",
    separator: str = "  ",
    max_items: int | None = None,
) -> str:
    """One-line TUI key hint bar for the active keymap context."""

    hints = collect_key_hints(
        registry,
        context,
        scopes=scopes,
        mode=mode,
        include_hidden=include_hidden,
    )
    return format_key_hints(
        hints,
        width=width,
        separator=separator,
        key_style=key_style,
        template=template,
        max_items=max_items,
    )


class InlineHelpModel:
    """Stateful inline help panel model (visibility, filter, paging).

    Suitable for Textual/Rich screens; it has no UI dependency itself.
    """

    def __init__(
        self,
        registry: KeymapRegistry,
        context: KeyContext | None = None,
        *,
        include_hidden: bool = False,
        page_size: int = 12,
        max_width: int = 88,
    ) -> None:
        self.registry = registry
        self.context = context or KeyContext.default()
        self.include_hidden = include_hidden
        self.page_size = max(1, int(page_size))
        self.max_width = max(20, int(max_width))
        self.visible = False
        self.filter_text = ""
        self.page = 0
        self._last_query: tuple[str, Mode] | None = None

    # Visibility ---------------------------------------------------------
    def show(self) -> None:
        self.visible = True

    def hide(self) -> None:
        self.visible = False

    def toggle(self) -> bool:
        self.visible = not self.visible
        return self.visible

    def set_context(self, context: KeyContext) -> None:
        self.context = context
        self.page = 0

    def set_filter(self, text: str) -> None:
        if text != self.filter_text:
            self.filter_text = str(text)
            self.page = 0

    # Entries ------------------------------------------------------------
    def _active_hints(self, context: KeyContext | None = None) -> list[KeyHint]:
        ctx = context or self.context
        hints = collect_key_hints(
            self.registry,
            ctx,
            include_hidden=self.include_hidden,
            dedupe_chords=False,
        )
        # Prefer one chord per action for help readability while keeping any
        # chord that performs a distinct action.
        seen_actions: set[str] = set()
        unique: list[KeyHint] = []
        for hint in hints:
            if hint.action in seen_actions:
                continue
            seen_actions.add(hint.action)
            unique.append(hint)
        return unique

    def all_hints(
        self,
        context: KeyContext | None = None,
        *,
        query: str | None = None,
    ) -> list[KeyHint]:
        hints = self._active_hints(context)
        term = self.filter_text if query is None else query
        if term:
            needle = term.strip().lower()
            hints = [
                h
                for h in hints
                if needle in h.chord.lower()
                or needle in h.description.lower()
                or needle in h.action.lower()
                or needle in h.group.lower()
                or needle in h.scope.lower()
            ]
        return hints

    def sections(
        self,
        context: KeyContext | None = None,
        *,
        query: str | None = None,
    ) -> list[HelpSection]:
        hints = self.all_hints(context, query=query)
        grouped: dict[str, list[KeyHint]] = {}
        for hint in hints:
            title = hint.group or hint.scope or "General"
            grouped.setdefault(title, []).append(hint)
        sections: list[HelpSection] = []
        for title in sorted(grouped, key=lambda value: value.lower()):
            entries = sorted(
                grouped[title],
                key=lambda h: (h.chord.lower(), h.action),
            )
            sections.append(HelpSection(title=title, hints=tuple(entries)))
        return sections

    def filtered_sections(self, context: KeyContext | None = None) -> list[HelpSection]:
        return self.sections(context, query=self.filter_text)

    # Paging -------------------------------------------------------------
    def _flat_lines(self, context: KeyContext | None = None) -> list[tuple[bool, object]]:
        rows: list[tuple[bool, object]] = []
        for section in self.filtered_sections(context):
            rows.append((True, section.title))
            for hint in section.hints:
                rows.append((False, hint))
        return rows

    def page_count(self, context: KeyContext | None = None) -> int:
        total = len(self._flat_lines(context))
        return max(1, (total + self.page_size - 1) // self.page_size)

    def next_page(self, context: KeyContext | None = None) -> int:
        count = self.page_count(context)
        self.page = min(count - 1, self.page + 1)
        return self.page

    def previous_page(self, context: KeyContext | None = None) -> int:
        self.page = max(0, self.page - 1)
        return self.page

    # Rendering ----------------------------------------------------------
    def render_lines(
        self,
        context: KeyContext | None = None,
        *,
        width: int | None = None,
        page: int | None = None,
        page_size: int | None = None,
    ) -> list[str]:
        ctx = context or self.context
        render_width = min(self.max_width, width) if width is not None else self.max_width
        render_width = max(20, render_width)
        size = self.page_size if page_size is None else max(1, int(page_size))
        sections = self.sections(ctx, query=self.filter_text)
        rows: list[tuple[str, KeyHint | None]] = []
        for section in sections:
            rows.append((section.title, None))
            for hint in section.hints:
                rows.append(("  " + hint.chord, hint))
        total_pages = max(1, (len(rows) + size - 1) // size)
        current = self.page if page is None else int(page)
        current = max(0, min(total_pages - 1, current))
        page_rows = rows[current * size : (current + 1) * size]
        lines: list[str] = []
        header = "Keyboard shortcuts"
        if self.filter_text:
            header += f"  filter: {self.filter_text!r}"
        if total_pages > 1:
            header += f"  (page {current + 1}/{total_pages})"
        lines.append(header[:render_width])
        if not rows:
            lines.append("  No matching shortcuts")
            return lines
        key_width = 18
        for label, hint in page_rows:
            if hint is None:
                lines.append("")
                lines.append(f"[{label}]"[:render_width])
                continue
            chord = format_key_label(hint.chord)
            text = f"  {chord:<{key_width}} {hint.description}"
            if len(text) > render_width:
                text = text[: max(0, render_width - 1)] + "…"
            lines.append(text)
        footer_parts = []
        if total_pages > 1:
            footer_parts.append("PgUp/PgDn: page")
        footer_parts.append("Esc: close")
        if self.filter_text:
            footer_parts.append("Backspace: clear filter")
        lines.append("  " + "  ".join(footer_parts))
        return [line[:render_width] for line in lines]

    def render_text(
        self,
        context: KeyContext | None = None,
        *,
        width: int | None = None,
        page: int | None = None,
    ) -> str:
        return "\n".join(self.render_lines(context, width=width, page=page))

    def render_rich(self, context: KeyContext | None = None, *, width: int | None = None):
        """Return a ``rich.text.Text`` rendering (lazy Rich import)."""

        from rich.text import Text  # local import keeps non-TUI paths light

        lines = self.render_lines(context, width=width)
        text = Text()
        for index, line in enumerate(lines):
            if line.startswith("Keyboard shortcuts"):
                text.append(line, style="bold")
            elif line.startswith("[") and line.endswith("]"):
                text.append(line, style="bold underline")
            else:
                text.append(line)
            if index != len(lines) - 1:
                text.append("\n")
        return text

    def handle_key(self, event, *, context: KeyContext | None = None) -> str | None:
        """Handle help-navigation keys while visible.

        Returns an action string when the event was consumed (``"help.close"``,
        ``"help.page_up"``, ``"help.page_down"``) or ``None`` if not consumed.
        The caller remains responsible for dispatching other bindings.
        """

        if not self.visible:
            return None
        key = getattr(event, "key", "")
        if key in ("escape", "esc") or getattr(event, "printable", "") == "q":
            self.hide()
            return "help.close"
        if key in ("pagedown", "page_down", "right") or getattr(event, "ctrl", False) and key == "d":
            self.next_page(context)
            return "help.page_down"
        if key in ("pageup", "page_up", "left") or getattr(event, "ctrl", False) and key == "u":
            self.previous_page(context)
            return "help.page_up"
        if key == "home":
            self.page = 0
            return "help.top"
        if key == "end":
            self.page = self.page_count(context) - 1
            return "help.bottom"
        if key == "down" or getattr(event, "printable", "") == "j":
            self.page = min(self.page_count(context) - 1, self.page + 1)
            return "help.scroll_down"
        if key == "up" or getattr(event, "printable", "") == "k":
            self.page = max(0, self.page - 1)
            return "help.scroll_up"
        return None


def format_inline_help(
    registry: KeymapRegistry,
    context: KeyContext | None = None,
    *,
    width: int = 80,
    key_style: str = "plain",
    separator: str = "  ",
) -> str:
    """Compact inline help one-liner using non-hidden active bindings."""

    return format_hint_bar(
        registry,
        context,
        width=width,
        key_style=key_style,
        separator=separator,
    )
