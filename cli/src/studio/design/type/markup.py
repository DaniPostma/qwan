"""Inline markup-safe helpers for terminal and Rich/Textual output.

Two escape layers are handled without third-party imports:

* ANSI/VT control sequences (CSI, OSC, two-byte ESC) are stripped;
* Rich/Textual-style ``[tag]`` markup is escaped with ``\\[`` / stripped.

All untrusted values (paths, model ids, prompts, logs) should pass through
``sanitize_inline`` + ``escape_markup`` before being interpolated into a
styled string, or use ``safe_format`` / ``safe_join`` which do both.
"""

from __future__ import annotations

import re
import unicodedata
from string import Formatter
from typing import Any, Iterable, Mapping, Optional, Tuple

from ..glyphs.unicode_width import text_width

# CSI: ESC [ ... final byte; OSC: ESC ] ... BEL or ST; other two-byte ESC.
_ANSI_RE = re.compile(
    r"\x1b\[[0-?]*[ -/]*[@-~]"
    r"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"
    r"|\x1b[P^_][^\x1b]*\x1b\\"
    r"|\x1b[@-Z\\-_]"
)
_MARKUP_TAG_RE = re.compile(r"(?<!\\)\[/?[A-Za-z][^\[\]]*\]")
_ESCAPED_OPEN_RE = re.compile(r"(?<!\\)\[")


def strip_ansi(text: str) -> str:
    """Remove ANSI/VT escape sequences from *text*."""
    if not text:
        return ""
    return _ANSI_RE.sub("", str(text))


def strip_control(text: str, *, keep_newlines: bool = True, keep_tabs: bool = False) -> str:
    """Drop control characters; normalise CRLF/CR to LF by default."""
    raw = str(text).replace("\r\n", "\n").replace("\r", "\n")
    out = []
    for ch in raw:
        if ch == "\n":
            if keep_newlines:
                out.append(ch)
            else:
                out.append(" ")
            continue
        if ch == "\t":
            out.append("    " if keep_tabs else " ")
            continue
        if ch == "\x1b":
            continue
        category = unicodedata.category(ch)
        if category in ("Cc", "Cf") and ch not in ("\u200d",):
            continue
        out.append(ch)
    return "".join(out)


def sanitize_inline(text: Any) -> str:
    """Sanitise a single-line inline value: no ANSI, controls → spaces."""
    raw = strip_ansi(str(text))
    raw = raw.replace("\r\n", " ").replace("\r", " ").replace("\n", " ").replace("\t", " ")
    out = []
    for ch in raw:
        if ch == "\x1b":
            continue
        category = unicodedata.category(ch)
        if category in ("Cc", "Cf") and ch != "\u200d":
            continue
        out.append(ch)
    return "".join(out).strip()


def escape_markup(text: Any) -> str:
    """Escape Rich/Textual markup brackets so *text* renders literally."""
    raw = str(text)
    if not raw:
        return ""
    out = []
    i = 0
    length = len(raw)
    while i < length:
        ch = raw[i]
        if ch == "[":
            if i > 0 and raw[i - 1] == "\\":
                out.append(ch)
            else:
                out.append("\\[")
        elif ch == "\\" and i + 1 < length and raw[i + 1] == "[":
            # Preserve already-escaped bracket as a literal bracket pair.
            out.append("\\[")
            i += 1
        else:
            out.append(ch)
        i += 1
    return "".join(out)


def unescape_markup(text: str) -> str:
    """Unescape ``\\[`` back to literal ``[``."""
    return str(text).replace("\\[", "[")


def strip_markup(text: str) -> str:
    """Remove Rich/Textual markup tags and unescape literal brackets."""
    if not text:
        return ""
    without = _MARKUP_TAG_RE.sub("", str(text))
    return unescape_markup(without)


def has_markup(text: str) -> bool:
    return bool(_MARKUP_TAG_RE.search(str(text)))


def plain_text(text: str) -> str:
    """Return unstyled visible text (strip ANSI and markup, control chars)."""
    return strip_control(strip_markup(strip_ansi(str(text))))


def visible_width(text: str, ambiguous_width: int = 1) -> int:
    """Display width of *text* ignoring ANSI escapes and markup tags."""
    return text_width(plain_text(text), ambiguous_width)


def visible_text(text: str) -> str:
    """Alias of :func:`plain_text`."""
    return plain_text(text)


class _SafeFormatter(Formatter):
    def __init__(self, missing: str = "", escape: bool = True) -> None:
        self._missing = missing
        self._escape = escape

    def get_value(self, key, args, kwargs):
        if isinstance(key, int):
            if key < len(args):
                return args[key]
            return self._missing
        if key in kwargs:
            return kwargs[key]
        return self._missing

    def format_field(self, value, format_spec):
        if value is None:
            value = ""
        try:
            rendered = super().format_field(value, format_spec)
        except (ValueError, TypeError):
            rendered = str(value)
        clean = sanitize_inline(rendered)
        return escape_markup(clean) if self._escape else clean


def safe_format(template: str, /, *args: Any, missing: str = "", escape: bool = True, **kwargs: Any) -> str:
    """Format *template* while escaping interpolated values for markup.

    Missing keys/positions render as ``missing`` (default empty string)
    instead of raising.  The template itself is trusted; values are sanitised
    (ANSI stripped, control chars removed, Rich markup escaped) before any
    style wrapper is applied by the caller.
    """
    formatter = _SafeFormatter(missing=missing, escape=escape)
    try:
        return formatter.vformat(str(template), args, kwargs)
    except (ValueError, IndexError, KeyError):
        return str(template)


def escape_braces(text: str) -> str:
    """Escape ``{``/``}`` for literal use in a format template."""
    return str(text).replace("{", "{{").replace("}", "}}")


def safe_join(parts: Iterable[Any], sep: str = ", ", escape: bool = True) -> str:
    """Join untrusted values, sanitising each element."""
    rendered = []
    for part in parts:
        clean = sanitize_inline(part)
        rendered.append(escape_markup(clean) if escape else clean)
    return sep.join(rendered)


def inline_code(text: Any, *, escape: bool = True) -> str:
    """Wrap *text* in a backtick code span that cannot break out of the span.

    Uses a longer backtick fence whenever the value itself contains backticks.
    Single-line only; newlines become spaces.
    """
    clean = sanitize_inline(text)
    if escape:
        clean = escape_markup(clean)
    longest = 0
    run = 0
    for ch in clean:
        if ch == "`":
            run += 1
            longest = max(longest, run)
        else:
            run = 0
    fence = "`" * (longest + 1)
    # Markdown convention: pad with spaces when the content starts/ends with a
    # backtick so the fence stays unambiguous.
    needs_pad = clean.startswith("`") or clean.endswith("`")
    body = f" {clean} " if needs_pad and clean else clean
    return f"{fence}{body}{fence}"


def heading_markup(text: Any, style: str = "bold") -> str:
    """Wrap trusted heading text in markup after escaping untrusted brackets."""
    escaped = escape_markup(sanitize_inline(text))
    return f"[{style}]{escaped}[/{style}]" if style else escaped


def truncate_plain(text: str, width: int, ellipsis: str = "…", ambiguous_width: int = 1) -> str:
    """Truncate the plain text of a styled string, dropping all markup."""
    from ..glyphs.unicode_width import truncate_text

    return truncate_text(plain_text(text), width, ellipsis, ambiguous_width)


__all__ = [
    "escape_braces",
    "escape_markup",
    "has_markup",
    "heading_markup",
    "inline_code",
    "plain_text",
    "safe_format",
    "safe_join",
    "sanitize_inline",
    "strip_ansi",
    "strip_control",
    "strip_markup",
    "truncate_plain",
    "unescape_markup",
    "visible_text",
    "visible_width",
]
