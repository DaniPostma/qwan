"""Glyph vocabulary, box drawing, and cell-width helpers for the shell.

The shell keeps its own compact glyph table so it can render correctly even if
``design.glyphs`` is unavailable.  Every glyph has an ASCII fallback; the
renderer never relies on color or Unicode alone.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from typing import Iterable, Optional, Sequence

from .models import Tone


def char_width(char: str) -> int:
    """Terminal cell width of a single character (0, 1, or 2)."""

    if not char:
        return 0
    if unicodedata.combining(char):
        return 0
    category = unicodedata.category(char)
    if category in ("Mn", "Me", "Cf"):
        return 0
    if unicodedata.east_asian_width(char) in ("W", "F"):
        return 2
    return 1


def text_width(text: str) -> int:
    """Display width of *text* in terminal cells."""

    return sum(char_width(ch) for ch in str(text))


def truncate(text: str, width: int, ellipsis: str = "…") -> str:
    """Truncate *text* on the right to at most *width* cells."""

    if width <= 0:
        return ""
    text = str(text)
    if text_width(text) <= width:
        return text
    ell = ellipsis if text_width(ellipsis) <= width else ""
    limit = width - text_width(ell)
    out: list[str] = []
    used = 0
    for ch in text:
        w = char_width(ch)
        if used + w > limit:
            break
        out.append(ch)
        used += w
    return "".join(out) + ell


def truncate_middle(text: str, width: int, ellipsis: str = "…") -> str:
    """Keep both ends of *text* (used for paths, hashes, model ids)."""

    if width <= 0:
        return ""
    text = str(text)
    if text_width(text) <= width:
        return text
    ell = ellipsis if text_width(ellipsis) <= width else ""
    room = width - text_width(ell)
    if room <= 0:
        return truncate(text, width, ellipsis)
    left_room = (room + 1) // 2
    right_room = room - left_room
    left = truncate(text, left_room, "")
    # take characters from the end
    right_chars: list[str] = []
    used = 0
    for ch in reversed(text):
        w = char_width(ch)
        if used + w > right_room:
            break
        right_chars.append(ch)
        used += w
    return left + ell + "".join(reversed(right_chars))


def truncate_left(text: str, width: int, ellipsis: str = "…") -> str:
    """Keep the tail of *text*, prefixing an ellipsis when clipped."""

    if width <= 0:
        return ""
    text = str(text)
    if text_width(text) <= width:
        return text
    ell = ellipsis if text_width(ellipsis) <= width else ""
    room = width - text_width(ell)
    chars: list[str] = []
    used = 0
    for ch in reversed(text):
        w = char_width(ch)
        if used + w > room:
            break
        chars.append(ch)
        used += w
    return ell + "".join(reversed(chars))


def wrap(text: str, width: int, *, max_lines: Optional[int] = None) -> list[str]:
    """Word-wrap *text* to *width* cells, preserving explicit newlines."""

    if width <= 0:
        return []
    lines: list[str] = []
    for paragraph in str(text).splitlines() or [""]:
        words = paragraph.split(" ")
        current = ""
        for word in words:
            candidate = word if not current else current + " " + word
            if text_width(candidate) <= width:
                current = candidate
                continue
            if current:
                lines.append(current)
                current = ""
            # hard-wrap a single long word
            while text_width(word) > width:
                head = truncate(word, width, "")
                if not head:
                    head = word[0]
                lines.append(head)
                word = word[len(head):]
            current = word
        lines.append(current)
        if max_lines is not None and len(lines) >= max_lines:
            break
    if max_lines is not None and len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = truncate(lines[-1] + "…", width)
    return lines


def pad(text: str, width: int, align: str = "left", fill: str = " ") -> str:
    """Pad or truncate *text* to exactly *width* cells."""

    if width <= 0:
        return ""
    clipped = truncate(str(text), width)
    remaining = max(0, width - text_width(clipped))
    if align == "right":
        return fill * remaining + clipped
    if align == "center":
        left = remaining // 2
        return fill * left + clipped + fill * (remaining - left)
    return clipped + fill * remaining


@dataclass(frozen=True)
class BoxChars:
    """Rounded box drawing characters with ASCII fallback."""

    tl: str
    tr: str
    bl: str
    br: str
    h: str
    v: str
    lt: str
    rt: str
    tt: str
    bt: str
    cross: str

    @property
    def horizontal(self) -> str:
        return self.h

    @property
    def vertical(self) -> str:
        return self.v


_UNICODE_BOX = BoxChars("╭", "╮", "╰", "╯", "─", "│", "├", "┤", "┬", "┴", "┼")
_ASCII_BOX = BoxChars("+", "+", "+", "+", "-", "|", "+", "+", "+", "+", "+")


_UNICODE_GLYPHS: dict[str, str] = {
    "brand": "◆",
    "chevron": "›",
    "chevron_left": "‹",
    "chevron_right": "›",
    "active_bar": "▌",
    "ellipsis": "…",
    "separator": "·",
    "pipe": "│",
    "rule": "─",
    "rule_double": "═",
    "underline": "━",
    "underline_ascii": "^^",
    "status_ready": "✓",
    "status_running": "●",
    "status_warning": "!",
    "status_error": "✕",
    "status_idle": "○",
    "status_cancelled": "⊘",
    "success": "✓",
    "info": "•",
    "warning": "▲",
    "error": "✕",
    "neutral": "•",
    "accent": "◆",
    "arrow_up": "↑",
    "arrow_down": "↓",
    "arrow_left": "←",
    "arrow_right": "→",
    "help": "?",
    "palette": "⌘",
    "key": "⌨",
    "search": "/",
    "check": "✓",
    "close": "✕",
    "dot": "•",
    "ring": "○",
    "folder": "▸",
    "project": "◈",
    "model": "◇",
    "home": "⌂",
    "compiler": "⚙",
    "train": "◈",
    "inspect": "◎",
    "run": "▷",
    "chat": "◌",
    "plugins": "◇",
    "doctor": "✚",
    "pin": "◆",
    "clock": "◷",
    "external": "↗",
    "spinner": "…",
    "scroll_up": "▲",
    "scroll_down": "▼",
}

_ASCII_GLYPHS: dict[str, str] = {
    "brand": "*",
    "chevron": ">",
    "chevron_left": "<",
    "chevron_right": ">",
    "active_bar": ">",
    "ellipsis": "..",
    "separator": "|",
    "pipe": "|",
    "rule": "-",
    "rule_double": "=",
    "underline": "^",
    "underline_ascii": "^^",
    "status_ready": "+",
    "status_running": "*",
    "status_warning": "!",
    "status_error": "x",
    "status_idle": "o",
    "status_cancelled": "-",
    "success": "+",
    "info": "-",
    "warning": "!",
    "error": "x",
    "neutral": "-",
    "accent": "*",
    "arrow_up": "^",
    "arrow_down": "v",
    "arrow_left": "<",
    "arrow_right": ">",
    "help": "?",
    "palette": ":",
    "key": "#",
    "search": "/",
    "check": "+",
    "close": "x",
    "dot": "-",
    "ring": "o",
    "folder": ">",
    "project": "*",
    "model": "<>",
    "home": "H",
    "compiler": "C",
    "train": "T",
    "inspect": "I",
    "run": "R",
    "chat": "M",
    "plugins": "P",
    "doctor": "+",
    "pin": "*",
    "clock": "t",
    "external": "^",
    "spinner": "...",
    "scroll_up": "^",
    "scroll_down": "v",
}


@dataclass(frozen=True)
class ShellGlyphs:
    """Unicode/ASCII glyph provider used by every shell renderer."""

    ascii: bool = False

    @property
    def mode(self) -> str:
        return "ascii" if self.ascii else "unicode"

    def glyph(self, key: str, fallback: str = "") -> str:
        table = _ASCII_GLYPHS if self.ascii else _UNICODE_GLYPHS
        if key in table:
            return table[key]
        if not self.ascii and key in _ASCII_GLYPHS:
            return fallback or _UNICODE_GLYPHS.get(key, _ASCII_GLYPHS[key])
        return fallback or _ASCII_GLYPHS.get(key, "?")

    def tone_glyph(self, tone: Tone) -> str:
        key = {
            Tone.INFO: "info",
            Tone.SUCCESS: "success",
            Tone.WARNING: "warning",
            Tone.ERROR: "error",
            Tone.NEUTRAL: "neutral",
            Tone.ACCENT: "accent",
        }.get(tone, "neutral")
        return self.glyph(key)

    @property
    def box(self) -> BoxChars:
        return _ASCII_BOX if self.ascii else _UNICODE_BOX

    @property
    def ellipsis(self) -> str:
        return self.glyph("ellipsis")

    def rule(self, width: int, char: Optional[str] = None, *, double: bool = False) -> str:
        if width <= 0:
            return ""
        symbol = char or self.glyph("rule_double" if double else "rule")
        if text_width(symbol) != 1:
            symbol = symbol[:1] or "-"
        return symbol * width

    def hline(self, width: int, left: str = "", right: str = "", char: Optional[str] = None) -> str:
        """A horizontal rule optionally capped with box corners."""

        if width <= 0:
            return ""
        inner = max(0, width - text_width(left) - text_width(right))
        return left + self.rule(inner, char) + right

    def top_border(self, width: int, title: str = "", *, accent: bool = False) -> str:
        box = self.box
        if width <= 0:
            return ""
        if width == 1:
            return box.h
        inner_width = max(0, width - 2)
        if title:
            title_text = truncate(f" {title} ", inner_width)
            fill = max(0, inner_width - text_width(title_text))
            left_fill = fill // 2
            right_fill = fill - left_fill
            return (
                box.tl
                + box.h * left_fill
                + title_text
                + box.h * right_fill
                + box.tr
            )
        return box.tl + box.h * inner_width + box.tr

    def bottom_border(self, width: int) -> str:
        box = self.box
        if width <= 0:
            return ""
        if width == 1:
            return box.h
        return box.bl + box.h * max(0, width - 2) + box.br

    def boxed(self, lines: Sequence[str], width: int, *, title: str = "") -> list[str]:
        """Wrap *lines* in a rounded border of exactly *width* cells."""

        box = self.box
        if width < 2:
            return [truncate(line, width) for line in lines]
        inner = width - 2
        out = [self.top_border(width, title)]
        for line in lines:
            out.append(box.v + pad(line, inner) + box.v)
        out.append(self.bottom_border(width))
        return out

    def keycap(self, key: str) -> str:
        if self.ascii:
            return f"[{key}]"
        return f" {key} "

    def hint_pair(self, key: str, label: str) -> str:
        return f"{self.keycap(key)} {label}"

    def separator(self, width: int) -> str:
        return self.glyph("separator") if width <= 0 else self.rule(width, self.glyph("rule"))

    def underline(self, width: int) -> str:
        if width <= 0:
            return ""
        if self.ascii:
            return ("^^" * ((width + 1) // 2))[:width]
        return "━" * width

    def gradient_rule(self, width: int, running: bool = False) -> str:
        if width <= 0:
            return ""
        if self.ascii:
            return ("=" if running else "-") * width
        return ("━" if running else "─") * width

    def progress_bar(self, fraction: float, width: int) -> str:
        width = max(1, width)
        clamped = max(0.0, min(1.0, float(fraction)))
        filled = int(round(clamped * width))
        if self.ascii:
            return "#" * filled + "-" * (width - filled)
        return "━" * filled + "─" * (width - filled)

    def spinner(self, frame: int = 0) -> str:
        if self.ascii:
            return "..."
        frames = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")
        return frames[int(frame) % len(frames)]


def join_hints(glyphs: ShellGlyphs, hints: Iterable[tuple[str, str]]) -> str:
    """Format key hints with the platform-appropriate separator."""

    sep = " | " if glyphs.ascii else " · "
    return sep.join(glyphs.hint_pair(key, label) for key, label in hints)


__all__ = [
    "BoxChars",
    "ShellGlyphs",
    "char_width",
    "join_hints",
    "pad",
    "text_width",
    "truncate",
    "truncate_left",
    "truncate_middle",
    "wrap",
]
