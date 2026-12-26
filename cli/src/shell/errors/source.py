"""Source snippet extraction with caret underlining for diagnostics."""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional, Union

from .models import SourceSpan


TAB_SIZE = 4


def _char_width(char: str) -> int:
    if char == "\t":
        return TAB_SIZE
    if unicodedata.combining(char):
        return 0
    if unicodedata.east_asian_width(char) in ("W", "F"):
        return 2
    return 1


def display_width(text: str) -> int:
    """Approximate terminal cell width (handles wide CJK and combining marks)."""
    width = 0
    for char in text:
        if char == "\t":
            width += TAB_SIZE - (width % TAB_SIZE)
        else:
            width += _char_width(char)
    return width


def expand_tabs(text: str) -> str:
    """Expand tabs to spaces using consistent tab stops."""
    out: list[str] = []
    column = 0
    for char in text:
        if char == "\t":
            spaces = TAB_SIZE - (column % TAB_SIZE)
            out.append(" " * spaces)
            column += spaces
        else:
            out.append(char)
            column += _char_width(char)
    return "".join(out)


def _visual_column(prefix: str) -> int:
    return display_width(expand_tabs(prefix))


@dataclass
class SnippetRow:
    number: int
    text: str
    target: bool = False


@dataclass
class SnippetView:
    """Rendered source context around a span."""

    path: Optional[str]
    line: int
    column: int
    width: int = 1
    label: Optional[str] = None
    rows: list[SnippetRow] = field(default_factory=list)
    caret_prefix: str = ""
    line_number_width: int = 2

    def render_plain(self, *, show_path: bool = True, caret_char: str = "^") -> str:
        lines: list[str] = []
        if show_path and self.path:
            lines.append(str(self.path))
        num_width = max(self.line_number_width, len(str(max((r.number for r in self.rows), default=self.line))))
        for row in self.rows:
            marker = ">" if row.target else " "
            lines.append(f"{marker} {row.number:>{num_width}} | {row.text}")
            if row.target:
                gutter = " " * (num_width + 3)
                prefix = " " * self.caret_prefix
                width = max(1, self.width)
                caret_text = caret_char * width
                suffix = f" {self.label}" if self.label else ""
                lines.append(f"{gutter}| {prefix}{caret_text}{suffix}")
        return "\n".join(lines)


def _split_lines(source: str) -> list[str]:
    # Keep a trailing empty line only if the source explicitly has one; line
    # numbers refer to 1-based physical lines.
    normalized = source.replace("\r\n", "\n").replace("\r", "\n")
    return normalized.split("\n")


def snippet_from_source(
    source: str,
    span: Union[SourceSpan, tuple[int, int], tuple[int, int, Optional[int], Optional[int]]],
    *,
    context_lines: int = 2,
    path: Optional[str] = None,
    label: Optional[str] = None,
) -> SnippetView:
    """Build a :class:`SnippetView` for *span* from source text."""
    if isinstance(span, SourceSpan):
        line = span.line
        column = span.column
        end_line = span.end_line
        end_column = span.end_column
        span_label = span.label
        effective_path = span.path if span.path is not None else path
    else:
        if len(span) == 2:
            line, column = span  # type: ignore[misc]
            end_line, end_column = None, None
        else:
            line, column, end_line, end_column = span  # type: ignore[misc]
        span_label = None
        effective_path = path
    label = label if label is not None else span_label

    lines = _split_lines(source)
    if not lines:
        lines = [""]
    total = len(lines)
    line = max(1, min(int(line), total))
    column = max(1, int(column))
    source_line = lines[line - 1]

    # Compute visual caret offset; clip column into the line's range.
    raw_prefix = source_line[: max(0, column - 1)]
    caret_prefix = _visual_column(raw_prefix)
    expanded_line = expand_tabs(source_line).rstrip("\n")
    line_width = display_width(expanded_line)

    if end_column is not None and (end_line is None or end_line == line):
        span_width = max(0, int(end_column) - column)
        if span_width <= 0:
            span_width = 1
    else:
        span_width = max(1, line_width - caret_prefix)
    if caret_prefix >= max(1, line_width):
        width = 1
    else:
        width = min(span_width, max(1, line_width - caret_prefix))
    if width <= 0:
        width = 1

    start = max(1, line - max(0, int(context_lines)))
    end = min(total, line + max(0, int(context_lines)))
    rows: list[SnippetRow] = []
    for number in range(start, end + 1):
        rows.append(
            SnippetRow(
                number=number,
                text=expand_tabs(lines[number - 1]),
                target=(number == line),
            )
        )
    num_width = len(str(max(end, 1)))
    return SnippetView(
        path=effective_path,
        line=line,
        column=column,
        width=width,
        label=label,
        rows=rows,
        caret_prefix=caret_prefix,
        line_number_width=num_width,
    )


def snippet_from_file(
    path: Union[str, Path],
    span: Optional[Union[SourceSpan, tuple[int, int]]] = None,
    *,
    context_lines: int = 2,
    encoding: str = "utf-8",
    errors: str = "replace",
    max_bytes: int = 4 * 1024 * 1024,
    label: Optional[str] = None,
) -> Optional[SnippetView]:
    """Read a source file and extract a snippet; returns ``None`` on failure."""
    file_path = Path(path)
    try:
        if not file_path.is_file():
            return None
        if file_path.stat().st_size > max_bytes:
            return None
        text = file_path.read_text(encoding=encoding, errors=errors)
    except (OSError, ValueError):
        return None
    if span is None:
        return snippet_from_source(text, SourceSpan(path=str(path), line=1, column=1), context_lines=context_lines, path=str(path), label=label)
    if isinstance(span, SourceSpan):
        effective = span
        if effective.path is None:
            effective = SourceSpan(
                path=str(path),
                line=span.line,
                column=span.column,
                end_line=span.end_line,
                end_column=span.end_column,
                label=span.label,
            )
        return snippet_from_source(text, effective, context_lines=context_lines, path=str(path), label=label)
    line, column = span
    return snippet_from_source(
        text,
        SourceSpan(path=str(path), line=line, column=column),
        context_lines=context_lines,
        path=str(path),
        label=label,
    )


def caret_for_span(span: SourceSpan, source_line: str) -> tuple[int, int]:
    """Return ``(prefix_width, caret_width)`` for a single source line."""
    line = expand_tabs(source_line.rstrip("\r\n"))
    prefix_width = _visual_column(source_line[: max(0, span.column - 1)])
    line_width = display_width(line)
    if span.end_column is not None and (span.end_line is None or span.end_line == span.line):
        width = max(1, span.end_column - span.column)
    else:
        width = max(1, line_width - prefix_width)
    if prefix_width >= line_width:
        prefix_width = max(0, line_width)
        width = 1
    return prefix_width, min(width, max(1, line_width - prefix_width))


__all__ = [
    "TAB_SIZE",
    "SnippetRow",
    "SnippetView",
    "display_width",
    "expand_tabs",
    "snippet_from_source",
    "snippet_from_file",
    "caret_for_span",
]
