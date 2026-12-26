"""Cell-width-aware text layout: wrapping, truncation, ellipsis, padding.

All functions operate in terminal display cells using
``studio.design.glyphs.unicode_width`` so wide CJK characters, combining marks
and emoji clusters align correctly.  Pure stdlib, no global state.
"""

from __future__ import annotations

import unicodedata
from typing import Iterable, List, Optional, Sequence

from ..glyphs.unicode_width import (
    cluster_width,
    pad_text,
    split_clusters,
    text_width,
    truncate_text,
)

DEFAULT_ELLIPSIS = "…"
ASCII_ELLIPSIS = "..."


def normalize_newlines(text: str) -> str:
    return str(text).replace("\r\n", "\n").replace("\r", "\n")


def expand_tabs(text: str, tabsize: int = 4, ambiguous_width: int = 1) -> str:
    """Expand tabs to the next tab stop based on display cells."""
    if tabsize <= 0:
        return str(text)
    out: List[str] = []
    col = 0
    for ch in str(text):
        if ch == "\n":
            out.append(ch)
            col = 0
        elif ch == "\t":
            spaces = tabsize - (col % tabsize)
            out.append(" " * spaces)
            col += spaces
        else:
            out.append(ch)
            col += cluster_width(ch, ambiguous_width)
    return "".join(out)


def _split_long_word(word: str, width: int, ambiguous_width: int = 1) -> List[str]:
    """Split an overlong word into chunks of at most *width* cells."""
    if width <= 0:
        return []
    chunks: List[str] = []
    current: List[str] = []
    used = 0
    for cluster in split_clusters(word):
        w = cluster_width(cluster, ambiguous_width)
        if w > width:
            # A single wide cluster cannot fit: emit a placeholder so the
            # output never exceeds the requested width.
            if current:
                chunks.append("".join(current))
                current = []
                used = 0
            chunks.append("?" if width >= 1 else "")
            continue
        if used + w > width:
            chunks.append("".join(current))
            current = [cluster]
            used = w
        else:
            current.append(cluster)
            used += w
    if current:
        chunks.append("".join(current))
    return chunks


def wrap(
    text: str,
    width: int,
    *,
    max_lines: Optional[int] = None,
    ellipsis: str = DEFAULT_ELLIPSIS,
    ascii_ellipsis: bool = False,
    initial_indent: str = "",
    subsequent_indent: str = "",
    break_long_words: bool = True,
    ambiguous_width: int = 1,
    keep_trailing_newline: bool = False,
) -> List[str]:
    """Word-wrap *text* to *width* display cells.

    Explicit newlines start new paragraphs (blank lines are preserved).
    Words longer than the line are hard-broken in cell space.  When
    ``max_lines`` is set, overflowing lines are dropped and the last line is
    truncated with an ellipsis.  Indents count toward the width.
    """
    if width <= 0:
        return []
    raw = normalize_newlines(str(text))
    ell = ASCII_ELLIPSIS if ascii_ellipsis else ellipsis
    if max_lines is not None and max_lines <= 0:
        return []

    paragraphs = raw.split("\n")
    if keep_trailing_newline and raw.endswith("\n"):
        paragraphs.append("")

    lines: List[str] = []
    for p_index, paragraph in enumerate(paragraphs):
        first_indent = initial_indent if p_index == 0 else subsequent_indent
        if not paragraph.strip():
            indent = initial_indent if p_index == 0 else subsequent_indent
            line = truncate(indent, width, "", ambiguous_width=ambiguous_width)
            lines.append(line)
            continue

        words = paragraph.split()
        current = ""
        current_indent = first_indent
        avail_full = max(0, width - text_width(current_indent, ambiguous_width))
        if avail_full <= 0:
            lines.append(truncate(current_indent, width, "", ambiguous_width=ambiguous_width))
            continue

        def emit(word: str) -> None:
            nonlocal current, current_indent, avail_full
            candidate = word if not current else current + " " + word
            if text_width(candidate, ambiguous_width) <= avail_full:
                current = candidate
                return
            if current:
                lines.append(current_indent + current)
                current_indent = subsequent_indent
                avail_full = max(0, width - text_width(current_indent, ambiguous_width))
                current = ""
            if avail_full <= 0:
                return
            if text_width(word, ambiguous_width) <= avail_full:
                current = word
                return
            if not break_long_words:
                current = truncate(word, avail_full, ell, ambiguous_width=ambiguous_width)
                return
            chunks = _split_long_word(word, avail_full, ambiguous_width)
            if not chunks:
                return
            for chunk in chunks[:-1]:
                lines.append(current_indent + chunk)
                current_indent = subsequent_indent
                avail_full = max(0, width - text_width(current_indent, ambiguous_width))
                if avail_full <= 0:
                    break
            current = chunks[-1]
            if avail_full <= 0:
                if current:
                    # No room left after indentation; flush remaining content.
                    lines.append(truncate(current_indent + current, width, "", ambiguous_width=ambiguous_width))
                    current = ""

        for word in words:
            emit(word)
        if current or not lines or p_index > 0:
            if current_indent:
                line = current_indent + current
            else:
                line = current
            lines.append(line)

    # Trim accidental overlong final lines caused by wide clusters/indents.
    lines = [truncate(line, width, "", ambiguous_width=ambiguous_width) if text_width(line, ambiguous_width) > width else line for line in lines]

    if max_lines is not None and len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = truncate(lines[-1], width, ell, ambiguous_width=ambiguous_width)
    return lines


def wrap_text(text: str, width: int, **kwargs) -> str:
    """Word-wrap and join lines with ``\\n``."""
    return "\n".join(wrap(text, width, **kwargs))


def truncate(
    text: str,
    width: int,
    ellipsis: str = DEFAULT_ELLIPSIS,
    *,
    mode: str = "right",
    ascii_fallback: bool = False,
    ambiguous_width: int = 1,
) -> str:
    """Truncate *text* to at most *width* cells.

    ``mode`` is ``right`` (keep head), ``left`` (keep tail) or ``middle``
    (keep both ends).  ``ascii_fallback`` forces a three-dot ellipsis.
    """
    if width <= 0:
        return ""
    raw = str(text)
    ell = ASCII_ELLIPSIS if ascii_fallback else ellipsis
    if text_width(raw, ambiguous_width) <= width:
        return raw
    if mode == "right":
        return truncate_right(raw, width, ell, ambiguous_width=ambiguous_width)
    if mode == "left":
        return truncate_left(raw, width, ell, ambiguous_width=ambiguous_width)
    if mode == "middle":
        return truncate_middle(raw, width, ell, ambiguous_width=ambiguous_width)
    raise ValueError(f"unknown truncation mode: {mode!r}")


def truncate_right(text: str, width: int, ellipsis: str = DEFAULT_ELLIPSIS, *, ambiguous_width: int = 1) -> str:
    """Keep the beginning of *text* and append an ellipsis."""
    if width <= 0:
        return ""
    raw = str(text)
    if text_width(raw, ambiguous_width) <= width:
        return raw
    ell = ellipsis
    if text_width(ell, ambiguous_width) > width:
        ell = ""
    limit = width - text_width(ell, ambiguous_width)
    out: List[str] = []
    used = 0
    for cluster in split_clusters(raw):
        w = cluster_width(cluster, ambiguous_width)
        if w == 0:
            if out:
                out.append(cluster)
            continue
        if used + w > limit:
            break
        out.append(cluster)
        used += w
    return "".join(out).rstrip() + ell


def truncate_left(text: str, width: int, ellipsis: str = DEFAULT_ELLIPSIS, *, ambiguous_width: int = 1) -> str:
    """Keep the tail of *text* and prepend an ellipsis."""
    if width <= 0:
        return ""
    raw = str(text)
    if text_width(raw, ambiguous_width) <= width:
        return raw
    ell = ellipsis
    if text_width(ell, ambiguous_width) > width:
        ell = ""
    limit = width - text_width(ell, ambiguous_width)
    kept: List[str] = []
    used = 0
    for cluster in reversed(split_clusters(raw)):
        w = cluster_width(cluster, ambiguous_width)
        if w == 0:
            if kept:
                kept.append(cluster)
            continue
        if used + w > limit:
            break
        kept.append(cluster)
        used += w
    return ell + "".join(reversed(kept)).lstrip()


def truncate_middle(text: str, width: int, ellipsis: str = DEFAULT_ELLIPSIS, *, ambiguous_width: int = 1) -> str:
    """Keep both ends of *text* (paths, hashes, model ids)."""
    if width <= 0:
        return ""
    raw = str(text)
    if text_width(raw, ambiguous_width) <= width:
        return raw
    ell = ellipsis
    if text_width(ell, ambiguous_width) > width:
        ell = ""
    room = width - text_width(ell, ambiguous_width)
    if room <= 0:
        return truncate_right(raw, width, ellipsis, ambiguous_width=ambiguous_width)
    left_room = (room + 1) // 2
    right_room = room - left_room
    left = truncate_right(raw, left_room, "", ambiguous_width=ambiguous_width)
    right = truncate_left(raw, right_room, "", ambiguous_width=ambiguous_width)
    return left + ell + right


def ellipsize(text: str, width: int, ellipsis: str = DEFAULT_ELLIPSIS, *, ambiguous_width: int = 1) -> str:
    """Alias for right-truncation with an ellipsis."""
    return truncate_right(text, width, ellipsis, ambiguous_width=ambiguous_width)


def pad(
    text: str,
    width: int,
    align: str = "left",
    fill: str = " ",
    *,
    ambiguous_width: int = 1,
    truncate_overflow: bool = True,
) -> str:
    """Pad or truncate *text* to exactly ``width`` cells."""
    if width <= 0:
        return ""
    raw = str(text)
    if not truncate_overflow and text_width(raw, ambiguous_width) > width:
        raw = truncate_right(raw, width, "", ambiguous_width=ambiguous_width)
    return pad_text(raw, width, align, fill, ambiguous_width)


def pad_left(text: str, width: int, fill: str = " ", *, ambiguous_width: int = 1) -> str:
    return pad(text, width, "right", fill, ambiguous_width=ambiguous_width)


def pad_right(text: str, width: int, fill: str = " ", *, ambiguous_width: int = 1) -> str:
    return pad(text, width, "left", fill, ambiguous_width=ambiguous_width)


def pad_center(text: str, width: int, fill: str = " ", *, ambiguous_width: int = 1) -> str:
    return pad(text, width, "center", fill, ambiguous_width=ambiguous_width)


def indent(text: str, prefix: str = "  ", *, first: Optional[str] = None) -> str:
    """Prefix each non-empty line; ``first`` overrides the first line prefix."""
    raw = normalize_newlines(str(text))
    first_prefix = prefix if first is None else first
    lines = raw.split("\n")
    out: List[str] = []
    for idx, line in enumerate(lines):
        p = first_prefix if idx == 0 else prefix
        out.append(p + line if line else (p.rstrip() if p.strip() else ""))
    return "\n".join(out)


def dedent(text: str) -> str:
    """Remove common leading whitespace from non-empty lines."""
    raw = normalize_newlines(str(text))
    lines = raw.split("\n")
    indents = []
    for line in lines:
        if line.strip():
            expanded = expand_tabs(line)
            indents.append(len(expanded) - len(expanded.lstrip(" ")))
    common = min(indents) if indents else 0
    if not common:
        return raw
    out = []
    for line in lines:
        expanded = expand_tabs(line)
        out.append(expanded[common:] if len(expanded) >= common else expanded.lstrip(" "))
    return "\n".join(out)


def fit(text: str, width: int, align: str = "left", *, ellipsis: str = DEFAULT_ELLIPSIS, fill: str = " ", ambiguous_width: int = 1) -> str:
    """One-shot truncate-and-pad to exactly ``width`` cells."""
    if width <= 0:
        return ""
    clipped = truncate(text, width, ellipsis, mode="right", ambiguous_width=ambiguous_width)
    return pad(clipped, width, align, fill, ambiguous_width=ambiguous_width)


def justify(text: str, width: int, *, ambiguous_width: int = 1) -> List[str]:
    """Word-wrap then distribute extra spaces between words per line."""
    lines = wrap(text, width, ambiguous_width=ambiguous_width)
    out: List[str] = []
    for idx, line in enumerate(lines):
        is_last = idx == len(lines) - 1
        words = line.split(" ")
        if is_last or len(words) < 2:
            out.append(line)
            continue
        cells = text_width(line, ambiguous_width)
        gaps = len(words) - 1
        extra = width - cells
        if extra <= 0:
            out.append(line)
            continue
        base = extra // gaps
        rem = extra % gaps
        parts: List[str] = []
        for w_idx, word in enumerate(words):
            parts.append(word)
            if w_idx < gaps:
                spaces = 1 + base + (1 if w_idx < rem else 0)
                parts.append(" " * spaces)
        out.append("".join(parts))
    return out


def center_in_width(text: str, width: int, *, ambiguous_width: int = 1) -> List[str]:
    """Center multi-line text inside *width* cells, preserving relative indent."""
    lines = normalize_newlines(str(text)).split("\n")
    out: List[str] = []
    for line in lines:
        w = text_width(line, ambiguous_width)
        if w >= width:
            out.append(truncate(line, width, "", ambiguous_width=ambiguous_width))
            continue
        left = (width - w) // 2
        out.append(" " * left + line + " " * (width - w - left))
    return out


__all__ = [
    "ASCII_ELLIPSIS",
    "DEFAULT_ELLIPSIS",
    "center_in_width",
    "dedent",
    "ellipsize",
    "expand_tabs",
    "fit",
    "indent",
    "justify",
    "normalize_newlines",
    "pad",
    "pad_center",
    "pad_left",
    "pad_right",
    "truncate",
    "truncate_left",
    "truncate_middle",
    "truncate_right",
    "wrap",
    "wrap_text",
]
