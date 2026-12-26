"""Plain, ASCII, and optional Rich rendering for the Studio palette.

The plain renderer is the normative fallback: it works without Rich/Textual,
emits deterministic text at any width, and keeps empty/loading/error states,
inline help, preview pane, confirmation prompts, and key hints readable.
"""

from __future__ import annotations

from typing import Any, Optional, Sequence

from .models import (
    ArgumentPrompt,
    ConfirmationRequest,
    ExecutionResult,
    PaletteEntry,
    PaletteGroup,
    PaletteMatch,
    PaletteState,
    PreviewContent,
)
from .preview import format_preview_plain
from .theme import PaletteTheme, resolve_theme

try:  # pragma: no cover - optional dependency
    from rich.text import Text as _RichText  # type: ignore

    RICH_AVAILABLE = True
except Exception:  # pragma: no cover
    _RichText = None  # type: ignore
    RICH_AVAILABLE = False


def format_keycap(key: str, ascii_only: bool = False) -> str:
    """Render a key in keycap (Unicode) or plain ASCII notation."""

    text = str(key)
    if ascii_only:
        return f"[{text}]"
    return f" {text} "


def hint_row(ascii_only: bool = False) -> str:
    if ascii_only:
        return "Keys: [Up/Down] move  [PgUp/PgDn] page  [Enter] run  [Tab] scope  [Esc] close  [Ctrl-K] toggle"
    return "Keys: ↑/↓ move · PgUp/PgDn page · Enter run · Tab scope · Esc close · Ctrl-K toggle (ASCII: [Up/Down] [Enter] [Tab] [Esc] [Ctrl-K])"


def _glyphs(ascii_only: bool, unicode_glyphs: bool) -> dict[str, str]:
    if ascii_only or not unicode_glyphs:
        return {
            "prompt_search": "> ",
            "prompt_command": ": ",
            "selected": ">",
            "rule": "-",
            "ellipsis": "...",
            "spinner": "...",
            "error": "!",
            "destructive": "!",
            "bullet": "o",
            "pipe": "|",
            "active_bar": ">",
        }
    return {
        "prompt_search": "› ",
        "prompt_command": ": ",
        "selected": "▌",
        "rule": "─",
        "ellipsis": "…",
        "spinner": "◌",
        "error": "✕",
        "destructive": "!",
        "bullet": "○",
        "pipe": "│",
        "active_bar": "▌",
    }


def _truncate(text: str, width: int, ellipsis: str = "…") -> str:
    text = str(text)
    if width <= 0:
        return ""
    if len(text) <= width:
        return text
    if width <= len(ellipsis):
        return text[:width]
    return text[: width - len(ellipsis)] + ellipsis


def _pad(text: str, width: int) -> str:
    truncated = _truncate(text, width)
    return truncated + " " * max(0, width - len(truncated))


def _highlight_segments(text: str, positions: Sequence[int], ascii_only: bool) -> str:
    if not positions:
        return text
    pos_set = set(positions)
    out: list[str] = []
    for index, char in enumerate(text):
        if index in pos_set:
            if ascii_only:
                out.append(char.upper() if char.isalpha() else char)
            else:
                out.append(char.upper() if char.isalpha() else char)
        else:
            out.append(char)
    return "".join(out)


def _render_row(
    match: PaletteMatch,
    selected: bool,
    width: int,
    glyphs: dict[str, str],
    ascii_only: bool,
) -> str:
    entry = match.entry
    marker = glyphs["selected"] if selected else " "
    key_hint = entry.hint
    key_text = format_keycap(key_hint, ascii_only) if key_hint else ""
    icon = (entry.icon[:2] + " ") if entry.icon and not ascii_only else ""
    prefix = f"{marker} {icon}"
    disabled = not entry.enabled
    suffix = ""
    if disabled:
        suffix = " [disabled]"
    elif entry.destructive:
        suffix = " [! confirm]"
    elif entry.arguments:
        suffix = " [args]"
    key_budget = min(14, len(key_text))
    title_budget = max(8, width - len(prefix) - (key_budget + 1 if key_text else 0) - len(suffix))
    title = _highlight_segments(entry.title, match.positions, ascii_only)
    title = _truncate(title, title_budget, glyphs["ellipsis"])
    body = f"{prefix}{title}{suffix}"
    if key_text:
        space = max(1, width - len(body) - len(key_text))
        body = body + " " * space + _truncate(key_text, key_budget)
    return _truncate(body, width, glyphs["ellipsis"])


def _render_footer(
    state: PaletteState,
    width: int,
    glyphs: dict[str, str],
    ascii_only: bool,
) -> list[str]:
    lines: list[str] = []
    if state.inline_help:
        lines.append(_truncate(f"  {state.inline_help}", width - 2, glyphs["ellipsis"]))
    lines.append(_truncate(f"  {hint_row(ascii_only)}", width - 2, glyphs["ellipsis"]))
    if state.overflow_count > 0:
        lines.append(
            _truncate(
                f"  {glyphs['ellipsis']} and {state.overflow_count} more · refine the query to narrow results",
                width - 2,
                glyphs["ellipsis"],
            )
        )
    return lines


def _render_confirm(
    confirm: ConfirmationRequest,
    width: int,
    glyphs: dict[str, str],
) -> list[str]:
    lines = [
        _truncate(f"  {glyphs['destructive']} Confirm: {confirm.title}", width - 2, glyphs["ellipsis"]),
    ]
    message = confirm.resolved_message()
    words = message.split()
    current = ""
    for word in words:
        if len(current) + 1 + len(word) <= max(12, width - 6):
            current = f"{current} {word}".strip()
        else:
            lines.append(_truncate(f"    {current}", width - 2, glyphs["ellipsis"]))
            current = word
    if current:
        lines.append(_truncate(f"    {current}", width - 2, glyphs["ellipsis"]))
    lines.append(
        _truncate(
            f"    [y] {confirm.confirm_label}   [n]/[Esc] {confirm.cancel_label} (default: {confirm.cancel_label})",
            width - 2,
            glyphs["ellipsis"],
        )
    )
    return lines


def _render_argument_prompt(
    prompt: ArgumentPrompt,
    width: int,
    glyphs: dict[str, str],
) -> list[str]:
    lines = [
        _truncate(f"  Arguments for {prompt.title}", width - 2, glyphs["ellipsis"]),
    ]
    for field in prompt.fields:
        value = prompt.values.get(field.name, field.default if field.default is not None else "")
        focus = "*" if field.name == prompt.focus_field else " "
        required = "required" if field.required else "optional"
        label = f"    {focus} {field.name} ({field.kind}, {required}): {value if value is not None else ''}"
        lines.append(_truncate(label, width - 2, glyphs["ellipsis"]))
        if field.choices:
            lines.append(_truncate(f"        choices: {', '.join(field.choices)}", width - 2, glyphs["ellipsis"]))
        if field.description:
            lines.append(_truncate(f"        {field.description}", width - 2, glyphs["ellipsis"]))
        if field.prompt_screen:
            lines.append(_truncate(f"        opens screen: {field.prompt_screen}", width - 2, glyphs["ellipsis"]))
    if prompt.error:
        lines.append(_truncate(f"    {glyphs['error']} {prompt.error}", width - 2, glyphs["ellipsis"]))
    lines.append(
        _truncate(
            "    Submit applies values · Esc cancels · previous values are remembered",
            width - 2,
            glyphs["ellipsis"],
        )
    )
    return lines


def format_palette_plain(
    state: PaletteState,
    preview: Optional[PreviewContent] = None,
    *,
    width: int = 80,
    height: int = 24,
    ascii_only: bool = False,
    unicode_glyphs: bool = True,
    show_preview: bool = True,
) -> str:
    """Render the full palette (list + optional preview pane) as plain text."""

    width = max(40, int(width))
    height = max(10, int(height))
    glyphs = _glyphs(ascii_only, unicode_glyphs)
    inner_width = width - 4
    lines: list[str] = []
    border_char = glyphs["rule"]

    # Header: input row + scope chip.
    prompt = glyphs["prompt_command"] if state.mode == "command" else glyphs["prompt_search"]
    scope = f"[{state.scope}]"
    field_width = max(8, inner_width - len(prompt) - len(scope) - 2)
    query = state.query
    if not query:
        placeholder = "Search commands, screens, retrieval stations, plugins…"
        field = _truncate(placeholder, field_width, glyphs["ellipsis"])
    else:
        field = _truncate(query, field_width, glyphs["ellipsis"])
    header = f"  {prompt}{_pad(field, field_width)}  {scope}"
    lines.append(_truncate(header, width, glyphs["ellipsis"]))
    lines.append("  " + border_char * max(1, inner_width))
    if state.loading:
        label = state.loading_label or "Loading commands…"
        lines.append(_truncate(f"  {glyphs['spinner']} {label}", width - 2, glyphs["ellipsis"]))
    if state.error:
        code = f"[{state.error_code}]" if state.error_code else ""
        lines.append(
            _truncate(f"  {glyphs['error']} error{code} {state.error}", width - 2, glyphs["ellipsis"])
        )
    if state.status and not state.error:
        lines.append(_truncate(f"  {state.status}", width - 2, glyphs["ellipsis"]))

    body_height = max(4, height - 7)
    preview_lines: list[str] = []
    list_width = inner_width
    if show_preview and width >= 72:
        preview_width = max(24, min(46, width // 3 + 4))
        list_width = max(20, inner_width - preview_width - 3)
        preview_lines = format_preview_plain(
            preview
            or PreviewContent(id="", title="No command selected", description="Type to filter commands."),
            width=preview_width,
            ascii_only=ascii_only,
        )

    main_lines: list[str] = []
    if state.confirm is not None:
        main_lines.extend(_render_confirm(state.confirm, list_width + 2, glyphs))
    elif state.argument_prompt is not None:
        main_lines.extend(_render_argument_prompt(state.argument_prompt, list_width + 2, glyphs))
    elif not state.matches:
        if state.loading:
            main_lines.append(_truncate("  Loading commands…", list_width + 2, glyphs["ellipsis"]))
        else:
            title = state.empty_title or "No commands available"
            guidance = state.empty_guidance or "Try a shorter query or press Esc to close."
            main_lines.append("")
            main_lines.append(
                _truncate(f"  {glyphs['bullet']} {title}", list_width + 2, glyphs["ellipsis"])
            )
            main_lines.append(_truncate(f"    {guidance}", list_width + 2, glyphs["ellipsis"]))
            main_lines.append(
                _truncate("    Press Esc to close, or Tab to change scope.", list_width + 2, glyphs["ellipsis"])
            )
    else:
        flat_index = 0
        page_size = max(1, int(state.page_size))
        scroll = max(0, int(state.scroll_offset))
        for group in state.groups:
            if len(main_lines) >= body_height:
                break
            main_lines.append(
                _truncate(f"  {group.name.upper()}", list_width + 2, glyphs["ellipsis"])
            )
            for match in group.matches:
                if len(main_lines) >= body_height:
                    break
                visible_index = flat_index - scroll
                if 0 <= visible_index < page_size:
                    selected = flat_index == state.selected_index
                    row = _render_row(match, selected, list_width, glyphs, ascii_only)
                    main_lines.append(f"  {row}")
                flat_index += 1

    footer = _render_footer(state, width, glyphs, ascii_only)
    max_main = max(1, height - len(lines) - len(footer))
    main_lines = main_lines[:max_main]

    if preview_lines:
        sep = f" {glyphs['pipe']} "
        rows = max(len(main_lines), min(len(preview_lines), max_main))
        for index in range(rows):
            left = _pad(main_lines[index] if index < len(main_lines) else "", list_width)
            right = preview_lines[index] if index < len(preview_lines) else ""
            lines.append(_truncate(f"{left}{sep}{right}", width, glyphs["ellipsis"]))
    else:
        lines.extend(main_lines)
        if show_preview and preview is not None and not state.matches and not state.loading:
            for extra in preview_lines[:3]:
                if len(lines) + len(footer) < height:
                    lines.append(_truncate("  " + extra, width, glyphs["ellipsis"]))
    lines.extend(footer)
    return "\n".join(lines[:height])


def format_palette_row_plain(
    state: PaletteState,
    *,
    ascii_only: bool = False,
) -> list[str]:
    """Return only the visible result rows (useful for diffing/fixtures)."""

    glyphs = _glyphs(ascii_only, True)
    width = 60
    rows: list[str] = []
    flat_index = 0
    scroll = max(0, int(state.scroll_offset))
    page_size = max(1, int(state.page_size))
    for group in state.groups:
        rows.append(group.name)
        for match in group.matches:
            visible_index = flat_index - scroll
            if 0 <= visible_index < page_size:
                rows.append(
                    _render_row(
                        match,
                        flat_index == state.selected_index,
                        width,
                        glyphs,
                        ascii_only,
                    )
                )
            flat_index += 1
    return rows


def format_result_plain(result: ExecutionResult, *, ascii_only: bool = False) -> str:
    glyph = "!" if ascii_only else ("✓" if result.ok else "✕")
    if result.ok:
        return f"{glyph} {result.status or 'Done'}"
    if result.needs_confirmation is not None:
        return f"{glyph} Confirmation required: {result.needs_confirmation.resolved_message()}"
    if result.needs_arguments is not None:
        return f"{glyph} Arguments required: {result.needs_arguments.title}"
    code = f"[{result.error_code}] " if result.error_code else ""
    return f"{glyph} error{code}{result.error or result.status or 'Command failed'}"


def format_discoverability_plain(
    entries: Sequence[PaletteEntry],
    *,
    width: int = 80,
    ascii_only: bool = False,
) -> str:
    """Render a compact help catalog of commands with keys and descriptions."""

    lines = ["Palette commands:"]
    for entry in sorted(entries, key=lambda e: (e.group_name, e.title.lower())):
        key = format_keycap(entry.hint, ascii_only) if entry.hint else "[unbound]"
        state = "" if entry.enabled else f" (disabled: {entry.disabled_reason or 'unavailable'})"
        desc = f" — {entry.subtitle}" if entry.subtitle else ""
        lines.append(
            _truncate(f"  {entry.group_name:<12} {key:<12} {entry.title}{desc}{state}", width, "…")
        )
    return "\n".join(lines)


def build_rich_renderable(
    state: PaletteState,
    preview: Optional[PreviewContent] = None,
    *,
    theme: Optional[PaletteTheme] = None,
    width: int = 80,
    ascii_only: bool = False,
) -> Any:
    """Return a Rich renderable when Rich is available, else plain text."""

    if not RICH_AVAILABLE or _RichText is None:
        return format_palette_plain(
            state, preview, width=width, ascii_only=ascii_only
        )
    resolved = theme or resolve_theme(ascii_only=ascii_only)
    text = _RichText()
    flat = format_palette_plain(state, preview, width=width, ascii_only=ascii_only)
    for index, line in enumerate(flat.splitlines()):
        if index:
            text.append("\n")
        selected = index > 0 and line.lstrip().startswith("▌")
        if state.error and "error[" in line:
            text.append(line, style=resolved.rich_style("danger", bold=True))
        elif selected:
            text.append(line, style=resolved.rich_style("accent", bold=True))
        elif line.strip().isupper() and line.strip():
            text.append(line, style=resolved.rich_style("text_muted", bold=True))
        else:
            text.append(line, style=resolved.rich_style("text"))
    return text


class PaletteRenderer:
    """Renderer facade preserving plain fallback and optional Rich output."""

    def __init__(
        self,
        *,
        theme: PaletteTheme | str = "qwan-dark",
        ascii_only: bool = False,
        no_color: bool = False,
        unicode_glyphs: bool = True,
    ) -> None:
        self.theme = theme if isinstance(theme, PaletteTheme) else resolve_theme(
            theme, ascii_only=ascii_only, no_color=no_color
        )
        self.ascii_only = ascii_only
        self.no_color = no_color
        self.unicode_glyphs = unicode_glyphs

    def render_plain(
        self,
        state: PaletteState,
        preview: Optional[PreviewContent] = None,
        *,
        width: int = 80,
        height: int = 24,
    ) -> str:
        return format_palette_plain(
            state,
            preview,
            width=width,
            height=height,
            ascii_only=self.ascii_only,
            unicode_glyphs=self.unicode_glyphs,
        )

    def render(
        self,
        state: PaletteState,
        preview: Optional[PreviewContent] = None,
        *,
        width: int = 80,
        height: int = 24,
    ) -> Any:
        if self.ascii_only or self.no_color or not RICH_AVAILABLE:
            return self.render_plain(state, preview, width=width, height=height)
        return build_rich_renderable(
            state,
            preview,
            theme=self.theme,
            width=width,
            ascii_only=self.ascii_only,
        )

    def __call__(self, state: PaletteState, preview: Optional[PreviewContent] = None, **kwargs: Any) -> Any:
        return self.render(state, preview, **kwargs)


def render_palette(
    state: PaletteState,
    preview: Optional[PreviewContent] = None,
    *,
    width: int = 80,
    height: int = 24,
    ascii_only: bool = False,
    theme: Optional[PaletteTheme] = None,
) -> Any:
    """Module-level render entry point."""

    if ascii_only or not RICH_AVAILABLE:
        return format_palette_plain(
            state,
            preview,
            width=width,
            height=height,
            ascii_only=ascii_only,
        )
    return build_rich_renderable(
        state,
        preview,
        theme=theme,
        width=width,
        ascii_only=ascii_only,
    )


__all__ = [
    "PaletteRenderer",
    "RICH_AVAILABLE",
    "build_rich_renderable",
    "format_discoverability_plain",
    "format_keycap",
    "format_palette_plain",
    "format_palette_row_plain",
    "format_result_plain",
    "hint_row",
    "render_palette",
]
