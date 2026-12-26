"""Heading, code, status and key-cap renderers built on type roles.

Rendering is plain text by default (safe for logs, docs and non-TTY output).
``ansi=True`` adds only the emphasis attributes from the role (bold, dim,
italic, underline, reverse); semantic colors remain owned by the theme layer
and are never hardcoded here.
"""

from __future__ import annotations

from typing import Iterable, List, Optional, Sequence, Tuple

from ..glyphs import GlyphSet
from ..glyphs.unicode_width import pad_text, text_width, truncate_text
from .scale import TYPE_ROLES, TypeRole, apply_transform, get_role
from .text import DEFAULT_ELLIPSIS, pad, truncate, wrap

ANSI_RESET = "\x1b[0m"
ANSI_CODES = {
    "bold": "1",
    "dim": "2",
    "italic": "3",
    "underline": "4",
    "reverse": "7",
    "strike": "9",
}

_HEADING_LEVELS = {
    1: "screen_title",
    2: "section_heading",
    3: "subsection_heading",
    4: "label",
}

_STATUS_GLYPHS = {
    "ok": "success",
    "success": "success",
    "pass": "success",
    "passed": "success",
    "error": "error",
    "fail": "error",
    "failed": "error",
    "warn": "warning",
    "warning": "warning",
    "info": "info",
    "running": "running",
    "active": "running",
    "queued": "queued",
    "pending": "queued",
    "idle": "idle",
    "skip": "skipped",
    "skipped": "skipped",
    "cancelled": "skipped",
    "blocked": "blocked",
}


def ansi_wrap(text: str, emphasis: Sequence[str]) -> str:
    """Wrap *text* in SGR codes for the listed emphasis attributes."""
    codes = [ANSI_CODES[a] for a in emphasis if a in ANSI_CODES]
    if not codes:
        return text
    return f"\x1b[{';'.join(codes)}m{text}{ANSI_RESET}"


def apply_role(
    role: str,
    text: str,
    *,
    ansi: bool = False,
    glyphs: Optional[GlyphSet] = None,
    prefix: bool = True,
    transform: Optional[str] = None,
) -> str:
    """Apply a semantic role's transform, optional prefix and emphasis."""
    spec = get_role(role) if isinstance(role, str) else role
    rendered = apply_transform(str(text), spec.transform if transform is None else transform)
    if prefix and spec.prefix_glyph:
        gs = glyphs or GlyphSet(mode="unicode")
        rendered = f"{gs.glyph(spec.prefix_glyph)} {rendered}".rstrip()
    if ansi:
        rendered = ansi_wrap(rendered, spec.emphasis)
    return rendered


def heading_lines(
    text: str,
    level: int = 2,
    *,
    width: int = 80,
    ansi: bool = False,
    glyphs: Optional[GlyphSet] = None,
    blank_before: Optional[int] = None,
    wrap_text: bool = True,
) -> List[str]:
    """Render a heading level (1–4) as a list of lines fitting *width*.

    Levels: 1 = screen title, 2 = section heading, 3 = subsection heading,
    4 = label.  ``blank_before`` overrides the role's ``gap_before``.
    """
    if level not in _HEADING_LEVELS:
        raise ValueError(f"unknown heading level: {level!r} (expected 1-4)")
    role = get_role(_HEADING_LEVELS[level])
    max_width = min(width, role.max_width or width) if width > 0 else role.max_width or 80
    rendered = apply_role(role, text, ansi=False, glyphs=glyphs, prefix=True)
    if wrap_text and role.wrap:
        lines = wrap(rendered, max_width, ellipsis=DEFAULT_ELLIPSIS)
    else:
        lines = [truncate(rendered, max_width, DEFAULT_ELLIPSIS)]
    if ansi:
        lines = [ansi_wrap(line, role.emphasis) for line in lines]
    gap = role.gap_before if blank_before is None else max(0, int(blank_before))
    return [""] * gap + lines


def render_heading(
    text: str,
    level: int = 2,
    *,
    width: int = 80,
    ansi: bool = False,
    glyphs: Optional[GlyphSet] = None,
    blank_before: Optional[int] = None,
    trailing_blank: bool = False,
) -> str:
    """Render a heading as a newline-joined string."""
    lines = heading_lines(
        text, level=level, width=width, ansi=ansi, glyphs=glyphs, blank_before=blank_before
    )
    if trailing_blank:
        lines.append("")
    return "\n".join(lines)


def render_section(
    title: str,
    body: str | Iterable[str] = (),
    *,
    width: int = 80,
    level: int = 2,
    ansi: bool = False,
    glyphs: Optional[GlyphSet] = None,
    role: str = "body",
) -> List[str]:
    """Render a section heading followed by role-styled body lines."""
    lines = heading_lines(title, level=level, width=width, ansi=ansi, glyphs=glyphs)
    if isinstance(body, str):
        body_lines = wrap(body, width) if body else []
    else:
        body_lines = [str(line) for line in body]
    spec = get_role(role)
    for line in body_lines:
        styled = apply_role(spec, line, ansi=ansi, glyphs=glyphs, prefix=False)
        lines.append(styled)
    return lines


def render_eyebrow(text: str, *, width: int = 80, ansi: bool = False, glyphs: Optional[GlyphSet] = None) -> str:
    """Render an uppercase eyebrow label (truncated, never wrapped)."""
    role = get_role("eyebrow")
    rendered = apply_role(role, text, ansi=ansi, glyphs=glyphs, prefix=False)
    return truncate(rendered, width, DEFAULT_ELLIPSIS)


def render_key_cap(label: str, *, ansi: bool = False, glyphs: Optional[GlyphSet] = None) -> str:
    """Render a key chip: `` Ctrl-K `` (reverse/bold) or ``[Ctrl-K]`` ASCII."""
    gs = glyphs or GlyphSet(mode="unicode")
    clean = str(label).strip()
    if gs.mode == "ascii":
        rendered = f"[{clean}]"
    else:
        rendered = f" {clean} "
    return ansi_wrap(rendered, ("reverse", "bold")) if ansi else rendered


def render_status(
    status: str,
    text: str,
    *,
    ansi: bool = False,
    glyphs: Optional[GlyphSet] = None,
    width: Optional[int] = None,
) -> str:
    """Render a status line as ``glyph word``; the word is never omitted."""
    key = str(status).strip().lower()
    if key not in _STATUS_GLYPHS:
        raise ValueError(f"unknown status: {status!r}")
    gs = glyphs or GlyphSet(mode="unicode")
    glyph = gs.glyph(_STATUS_GLYPHS[key])
    label = str(text).strip() or _STATUS_GLYPHS[key]
    rendered = f"{glyph} {label}"
    if width is not None:
        rendered = truncate(rendered, width, "...")
    return ansi_wrap(rendered, ("bold",)) if ansi else rendered


def code_lines(
    code: str,
    *,
    width: int = 80,
    padding: int = 1,
    max_lines: Optional[int] = None,
    ansi: bool = False,
    line_numbers: bool = False,
) -> List[str]:
    """Render code lines with left padding and truncation to *width* cells.

    Code is never word-wrapped; long lines truncate on the right with an
    ellipsis.  Tabs expand to four spaces.
    """
    from .text import expand_tabs

    if width <= 0:
        return []
    raw = expand_tabs(str(code).replace("\r\n", "\n").replace("\r", "\n"))
    source_lines = raw.split("\n")
    if max_lines is not None and max_lines > 0 and len(source_lines) > max_lines:
        source_lines = source_lines[:max_lines]
        source_lines[-1] = truncate(source_lines[-1] + DEFAULT_ELLIPSIS, max(0, width - padding * 2))
    prefix = " " * max(0, padding)
    out: List[str] = []
    number_width = len(str(len(source_lines))) if line_numbers else 0
    for idx, line in enumerate(source_lines):
        avail = max(0, width - len(prefix) - (number_width + 2 if line_numbers else 0))
        fitted = truncate(line, avail, DEFAULT_ELLIPSIS)
        if line_numbers:
            num = f"{idx + 1:>{number_width}}  "
            body = prefix + num + fitted
        else:
            body = prefix + fitted
        out.append(ansi_wrap(body, ("dim",)) if ansi else body)
    return out


def code_block(
    code: str,
    *,
    title: Optional[str] = None,
    width: int = 80,
    padding: int = 1,
    line_numbers: bool = False,
    show_copy_hint: bool = True,
    glyphs: Optional[GlyphSet] = None,
) -> List[str]:
    """Render a code block header + body lines (no surrounding card border)."""
    gs = glyphs or GlyphSet(mode="unicode")
    lines: List[str] = []
    if title is not None or show_copy_hint:
        left = truncate(str(title or "code"), max(1, width - 10), DEFAULT_ELLIPSIS)
        hint = "copy" if show_copy_hint else ""
        if gs.mode == "ascii":
            header = f" {left}" + (f" [{hint}]" if hint else "")
        else:
            header = f" {left}" + (f" · {hint}" if hint else "")
        lines.append(truncate(header, width, DEFAULT_ELLIPSIS))
    lines.extend(
        code_lines(
            code,
            width=width,
            padding=padding,
            ansi=False,
            line_numbers=line_numbers,
        )
    )
    return lines


def inline_code_text(text: str) -> str:
    """Wrap *text* in backticks safe for inline use."""
    clean = str(text).replace("\n", " ").replace("\r", " ")
    if "`" in clean:
        return f"`` {clean} ``"
    return f"`{clean}`"


def format_numeric(value: object, width: int, *, unit: str = "", align: str = "right", glyphs: Optional[GlyphSet] = None) -> str:
    """Format a numeric value right-aligned in *width* with optional muted unit."""
    gs = glyphs or GlyphSet(mode="unicode")
    suffix = f" {unit}" if unit else ""
    body = f"{value}{suffix}"
    if text_width(body, gs.ambiguous_width) > width:
        return truncate(body, width, "...", ambiguous_width=gs.ambiguous_width)
    return pad(body, width, align if not suffix else "right", ambiguous_width=gs.ambiguous_width)


def table_header(
    columns: Sequence[str],
    widths: Sequence[int],
    *,
    alignments: Optional[Sequence[str]] = None,
    gap: int = 2,
    uppercase: bool = True,
    glyphs: Optional[GlyphSet] = None,
) -> str:
    """Render a table header row with cell-accurate column widths."""
    if len(columns) != len(widths):
        raise ValueError("columns and widths must have the same length")
    gs = glyphs or GlyphSet(mode="unicode")
    alignments = alignments or ["left"] * len(columns)
    cells: List[str] = []
    for idx, (label, width) in enumerate(zip(columns, widths)):
        text = str(label).upper() if uppercase else str(label)
        text = truncate(text, width, DEFAULT_ELLIPSIS, ambiguous_width=gs.ambiguous_width)
        align = alignments[idx] if idx < len(alignments) else "left"
        cells.append(pad(text, width, align, ambiguous_width=gs.ambiguous_width))
    return (" " * gap).join(cells)


def parse_heading_level(name: str) -> int:
    """Map a role name to a heading level (or raise ValueError)."""
    for level, role in _HEADING_LEVELS.items():
        if role == name:
            return level
    raise ValueError(f"not a heading role: {name!r}")


__all__ = [
    "ANSI_CODES",
    "ANSI_RESET",
    "ansi_wrap",
    "apply_role",
    "code_block",
    "code_lines",
    "format_numeric",
    "heading_lines",
    "inline_code_text",
    "parse_heading_level",
    "render_eyebrow",
    "render_heading",
    "render_key_cap",
    "render_section",
    "render_status",
    "table_header",
]
