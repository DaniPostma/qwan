"""Text utilities for the QWAN shell help system.

Pure standard-library helpers shared by the plain fallback renderer, the
Markdown/HTML/roff exporters, and the section builders:

* ANSI-aware visible width and truncation;
* terminal width discovery and clamping;
* width-aware word wrapping that understands bullets and code blocks;
* slug generation for anchors and man-page file names;
* a tiny, deterministic block parser for topic prose (paragraphs, bullets,
  headings and fenced code) so every exporter renders the same structure.
"""

from __future__ import annotations

import os
import re
import shutil
import textwrap
import unicodedata
from dataclasses import dataclass
from typing import Iterable, Optional

_ANSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07]*(?:\x07|\x1b\\)")

DEFAULT_WIDTH = 88
MIN_WIDTH = 24
MAX_WIDTH = 240

__all__ = [
    "DEFAULT_WIDTH",
    "MIN_WIDTH",
    "MAX_WIDTH",
    "ContentBlock",
    "parse_blocks",
    "strip_ansi",
    "visible_width",
    "truncate_text",
    "normalize_width",
    "terminal_width",
    "wrap_text",
    "wrap_paragraphs",
    "indent_block",
    "slugify",
    "pad_right",
]


def strip_ansi(text: str) -> str:
    """Remove ANSI SGR/OSC escape sequences from *text*."""
    return _ANSI_RE.sub("", str(text))


def _char_width(char: str) -> int:
    if unicodedata.combining(char):
        return 0
    if ord(char) < 32 or ord(char) == 127:
        return 0
    if unicodedata.east_asian_width(char) in ("W", "F"):
        return 2
    return 1


def visible_width(text: str) -> int:
    """Return the display-cell width of *text*, ignoring ANSI escapes."""
    plain = strip_ansi(text)
    return sum(_char_width(char) for char in plain)


def pad_right(text: str, width: int) -> str:
    """Right-pad *text* with spaces to *width* visible cells."""
    gap = max(0, int(width) - visible_width(text))
    return f"{text}{' ' * gap}"


def truncate_text(text: str, width: int, ellipsis: str = "…") -> str:
    """Truncate to *width* visible cells, appending *ellipsis* when cut."""
    text = str(text)
    limit = max(1, int(width))
    if visible_width(text) <= limit:
        return text
    if limit <= visible_width(ellipsis):
        return ellipsis[:limit]
    budget = limit - visible_width(ellipsis)
    out: list[str] = []
    used = 0
    for char in strip_ansi(text):
        cw = _char_width(char)
        if used + cw > budget:
            break
        out.append(char)
        used += cw
    return "".join(out).rstrip() + ellipsis


def normalize_width(
    width: Optional[int],
    *,
    default: int = DEFAULT_WIDTH,
    minimum: int = MIN_WIDTH,
    maximum: int = MAX_WIDTH,
) -> int:
    """Clamp an explicit width or fall back to *default*, safely."""
    if width is None:
        candidate = default
    else:
        try:
            candidate = int(width)
        except (TypeError, ValueError):
            candidate = default
    if candidate <= 0:
        candidate = default
    return max(int(minimum), min(int(maximum), candidate))


def terminal_width(default: int = DEFAULT_WIDTH) -> int:
    """Best-effort terminal width from ``$COLUMNS`` or the tty size."""
    raw = os.environ.get("COLUMNS")
    if raw:
        try:
            value = int(raw)
            if value > 0:
                return normalize_width(value, default=default)
        except ValueError:
            pass
    try:
        columns = shutil.get_terminal_size(fallback=(default, 24)).columns
    except OSError:
        columns = default
    return normalize_width(columns, default=default)


def _wrapped_lines(text: str, width: int, initial: str = "", subsequent: str = "") -> list[str]:
    width = max(8, int(width))
    text = str(text).replace("\r\n", "\n").replace("\r", "\n")
    lines: list[str] = []
    for raw_line in text.split("\n"):
        line = raw_line.rstrip()
        if not line.strip():
            lines.append("")
            continue
        stripped = line.lstrip()
        if not initial and not subsequent:
            # Preserve intentional leading indentation on preformatted lines.
            indent = line[: len(line) - len(stripped)]
            wrapped = textwrap.wrap(
                stripped,
                width=width,
                initial_indent=indent,
                subsequent_indent=indent,
                break_long_words=True,
                break_on_hyphens=False,
                replace_whitespace=False,
                drop_whitespace=True,
            )
        else:
            wrapped = textwrap.wrap(
                line.strip(),
                width=width,
                initial_indent=initial,
                subsequent_indent=subsequent,
                break_long_words=True,
                break_on_hyphens=False,
                replace_whitespace=False,
                drop_whitespace=True,
            )
        lines.extend(wrapped or [""])
    return lines


def wrap_text(
    text: str,
    width: int,
    *,
    initial_indent: str = "",
    subsequent_indent: Optional[str] = None,
) -> str:
    """Wrap *text* to *width* cells, returning a newline-joined string."""
    if subsequent_indent is None:
        subsequent_indent = initial_indent
    return "\n".join(
        _wrapped_lines(
            text,
            width,
            initial=initial_indent,
            subsequent=subsequent_indent,
        )
    )


def _wrap_bullet(item: str, width: int, marker: str = "• ") -> list[str]:
    prefix = marker
    continuation = " " * visible_width(prefix)
    return _wrapped_lines(item, width, initial=prefix, subsequent=continuation)


def wrap_paragraphs(
    text: str,
    width: int,
    *,
    bullet: str = "• ",
    indent: str = "",
) -> list[str]:
    """Wrap prose/list text to *width* cells.

    Blank lines separate paragraphs.  Markdown-style bullets (``- ``, ``* ``,
    ``+ ``) and numbered items keep a hanging indent.  Fenced code blocks are
    preserved verbatim (long lines are folded only when they exceed *width*).
    """
    width = max(8, int(width))
    inner = max(8, width - visible_width(indent))
    lines = str(text).replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out: list[str] = []
    code_fence = False
    paragraph: list[str] = []
    bullet_lines: list[str] = []
    bullet_prefix = ""

    def flush_paragraph() -> None:
        if paragraph:
            joined = " ".join(part.strip() for part in paragraph if part.strip())
            if joined:
                for wrapped in _wrapped_lines(joined, inner):
                    out.append(f"{indent}{wrapped}" if wrapped else "")
            paragraph.clear()

    def flush_bullet() -> None:
        if bullet_lines:
            joined = " ".join(part.strip() for part in bullet_lines if part.strip())
            for wrapped in _wrapped_lines(
                joined,
                inner,
                initial=f"{indent}{bullet_prefix}",
                subsequent=f"{indent}{' ' * visible_width(bullet_prefix)}",
            ):
                out.append(wrapped if wrapped else "")
            bullet_lines.clear()

    for raw in lines:
        stripped = raw.strip()
        if stripped.startswith("```"):
            flush_paragraph()
            flush_bullet()
            code_fence = not code_fence
            out.append(f"{indent}{stripped}")
            continue
        if code_fence:
            if visible_width(indent) + visible_width(raw) <= width:
                out.append(f"{indent}{raw}")
            else:
                for wrapped in _wrapped_lines(
                    raw,
                    inner,
                    initial=indent,
                    subsequent=indent,
                ):
                    out.append(wrapped)
            continue
        if not stripped:
            flush_paragraph()
            flush_bullet()
            if out and out[-1] != "":
                out.append("")
            continue
        if stripped.startswith(("- ", "* ", "+ ")):
            flush_paragraph()
            flush_bullet()
            bullet_prefix = bullet
            bullet_lines.append(stripped[2:].strip())
            continue
        number_match = re.match(r"^(\d+)[.)]\s+(.*)$", stripped)
        if number_match:
            flush_paragraph()
            flush_bullet()
            bullet_prefix = f"{number_match.group(1)}. "
            bullet_lines.append(number_match.group(2).strip())
            continue
        if bullet_lines:
            bullet_lines.append(stripped)
            continue
        paragraph.append(raw)
    flush_paragraph()
    flush_bullet()
    while out and out[-1] == "":
        out.pop()
    return out


def indent_block(text: str, prefix: str = "  ") -> str:
    """Prefix every non-empty line of *text* with *prefix*."""
    return "\n".join(
        f"{prefix}{line}" if line else "" for line in str(text).split("\n")
    )


def slugify(text: str) -> str:
    """Return a lowercase, hyphenated identifier suitable for anchors/files."""
    normalized = unicodedata.normalize("NFKD", str(text))
    ascii_text = normalized.encode("ascii", "ignore").decode("ascii")
    lowered = ascii_text.lower().strip()
    replaced = re.sub(r"[^a-z0-9]+", "-", lowered)
    return replaced.strip("-") or "item"


@dataclass(frozen=True)
class ContentBlock:
    """One parsed block of lightweight topic prose."""

    kind: str = "paragraph"  # paragraph | bullets | code | heading
    text: str = ""
    items: tuple[str, ...] = ()
    level: int = 0
    language: str = ""


_BULLET_RE = re.compile(r"^(?:[-*+]|\d+[.)])\s+(.*)$")


def parse_blocks(text: str) -> tuple[ContentBlock, ...]:
    """Parse lightweight prose into paragraphs, bullets, headings and code.

    Supported syntax:

    * ``#``..``######`` headings;
    * ``-``/``*``/``+`` or ``1.`` bullet items (continuation lines allowed);
    * fenced code blocks delimited by ```` ``` ````;
    * everything else is a blank-line separated paragraph.
    """
    lines = str(text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    blocks: list[ContentBlock] = []
    paragraph: list[str] = []
    bullets: list[str] = []
    heading_level = 0
    heading_text: list[str] = []
    code_lines: list[str] = []
    code_language = ""
    in_code = False

    def flush_paragraph() -> None:
        if paragraph:
            joined = " ".join(line.strip() for line in paragraph if line.strip())
            if joined:
                blocks.append(ContentBlock(kind="paragraph", text=joined))
            paragraph.clear()

    def flush_bullets() -> None:
        if bullets:
            blocks.append(ContentBlock(kind="bullets", items=tuple(bullets)))
            bullets.clear()

    def flush_heading() -> None:
        nonlocal heading_level
        if heading_level:
            joined = " ".join(part.strip() for part in heading_text if part.strip())
            if joined:
                blocks.append(
                    ContentBlock(kind="heading", text=joined, level=heading_level)
                )
            heading_text.clear()
            heading_level = 0

    def flush_code() -> None:
        blocks.append(
            ContentBlock(
                kind="code",
                text="\n".join(code_lines),
                language=code_language,
            )
        )
        code_lines.clear()
        code_language = ""

    for raw in lines:
        stripped = raw.strip()
        if in_code:
            if stripped.startswith("```"):
                flush_code()
                in_code = False
            else:
                code_lines.append(raw.rstrip())
            continue
        if stripped.startswith("```"):
            flush_paragraph()
            flush_bullets()
            flush_heading()
            in_code = True
            language = stripped[3:].strip()
            code_language = language or ""
            continue
        heading_match = re.match(r"^(#{1,6})\s+(.*)$", stripped)
        if heading_match:
            flush_paragraph()
            flush_bullets()
            flush_heading()
            heading_level = len(heading_match.group(1))
            heading_text.append(heading_match.group(2))
            continue
        if heading_level:
            if not stripped:
                flush_heading()
            else:
                heading_text.append(stripped)
            continue
        bullet_match = _BULLET_RE.match(stripped)
        if bullet_match:
            flush_paragraph()
            bullets.append(bullet_match.group(1).strip())
            continue
        if bullets:
            if not stripped:
                flush_bullets()
            elif raw.startswith((" ", "\t")):
                bullets[-1] = f"{bullets[-1]} {stripped}"
            else:
                flush_bullets()
                paragraph.append(raw)
            continue
        if not stripped:
            flush_paragraph()
            continue
        paragraph.append(raw)
    flush_paragraph()
    flush_bullets()
    flush_heading()
    if in_code:
        flush_code()
    return tuple(blocks)


def join_lines(lines: Iterable[str]) -> str:
    """Join non-empty lines with single spaces (used for table cells)."""
    parts = [str(line).strip() for line in lines if str(line).strip()]
    return " ".join(parts)
