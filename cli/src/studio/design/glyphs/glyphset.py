"""Mode-aware glyph resolution, boxes, charts and brand marks."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from .capabilities import TerminalCapabilities, detect_capabilities, normalize_mode
from .catalog import (
    ALIASES,
    CATEGORIES,
    GLYPHS,
    Glyph,
    ascii_fallback_map,
    char_to_ascii_map,
    get_glyph,
    glyph_names,
    resolve_name,
)
from .unicode_width import cluster_width, pad_text, split_clusters, text_width, truncate_text


@dataclass(frozen=True)
class BoxChars:
    """Characters needed to draw one box style."""

    style: str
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


BOX_STYLES: Tuple[str, ...] = ("light", "rounded", "heavy", "double", "mixed", "dashed", "ascii")

_BOX_STYLES: Dict[str, BoxChars] = {
    "light": BoxChars("light", "┌", "┐", "└", "┘", "─", "│", "├", "┤", "┬", "┴", "┼"),
    "rounded": BoxChars("rounded", "╭", "╮", "╰", "╯", "─", "│", "├", "┤", "┬", "┴", "┼"),
    "heavy": BoxChars("heavy", "┏", "┓", "┗", "┛", "━", "┃", "┣", "┫", "┳", "┻", "╋"),
    "double": BoxChars("double", "╔", "╗", "╚", "╝", "═", "║", "╠", "╣", "╦", "╩", "╬"),
    "mixed": BoxChars("mixed", "╒", "╕", "╘", "╛", "─", "│", "╞", "╡", "╤", "╧", "╪"),
    "dashed": BoxChars("dashed", "┌", "┐", "└", "┘", "┄", "┊", "├", "┤", "┬", "┴", "┼"),
    "ascii": BoxChars("ascii", "+", "+", "+", "+", "-", "|", "+", "+", "+", "+", "+"),
    "ascii_heavy": BoxChars("ascii_heavy", "+", "+", "+", "+", "=", "|", "+", "+", "+", "+", "+"),
}

_SEPARATORS: Dict[str, Tuple[str, str]] = {
    "line": ("─", "-"),
    "rounded": ("─", "-"),
    "heavy": ("━", "="),
    "double": ("═", "="),
    "dashed": ("┄", "-"),
    "dotted": ("┈", "."),
    "wave": ("〰", "~"),
    "arrow": ("»", ">>"),
    "bullet": ("•", "*"),
    "diamond": ("◆", "<>"),
    "ascii": ("-", "-"),
    "equals": ("=", "="),
    "dots": ("·", "."),
    "space": (" ", " "),
}

_BLOCKS: Tuple[str, ...] = ("", "▏", "▎", "▍", "▌", "▋", "▊", "▉", "█")
_BLOCKS_ASCII: Tuple[str, ...] = (" ", ".", ".", ":", ":", "|", "|", "#", "#")
_SPARKS: Tuple[str, ...] = ("▁", "▂", "▃", "▄", "▅", "▆", "▇", "█")
_SPARKS_ASCII: Tuple[str, ...] = ("_", "_", ".", ".", "-", "-", "+", "#")
_SHADES: Tuple[str, ...] = (" ", "░", "▒", "▓", "█")
_SHADES_ASCII: Tuple[str, ...] = (" ", ".", ":", "#", "#")


def _cell_fill(pattern: str, cells: int, ambiguous_width: int = 1) -> str:
    """Repeat *pattern* and clip to exactly *cells* display cells."""
    if cells <= 0 or not pattern:
        return ""
    unit = max(1, text_width(pattern, ambiguous_width))
    count = (cells + unit - 1) // unit
    return truncate_text(pattern * count, cells, "", ambiguous_width=ambiguous_width)

QWAN_WORDMARK_BLOCK: Tuple[str, ...] = (
    " ███  █   █  ███  █   █",
    "█   █ █   █ █   █ ██  █",
    "█   █ █ █ █ █████ █ █ █",
    "█   █ █ █ █ █   █ █  ██",
    " ████  █ █  █   █ █   █",
)
QWAN_WORDMARK_ASCII: Tuple[str, ...] = (
    "  ___  __   __  ___  __   __",
    " / _ \\ \\ \\ / / / _ \\ \\ \\ / /",
    "| | | | \\ V / |  _  | \\ V / ",
    "| |_| |  | |  | | | |  | |  ",
    " \\__\\_\\  |_|  |_| |_|  |_|  ",
)
QWAN_EMBLEM: Tuple[str, ...] = (
    " ▄▀▄ ",
    "█   █",
    "█   █",
    " ▀▀▀█",
)
QWAN_EMBLEM_ASCII: Tuple[str, ...] = (
    " .-. ",
    "|   |",
    "|   |",
    "'---|",
)


class GlyphSet:
    """Resolved glyph set for a concrete terminal mode.

    ``GlyphSet()`` auto-detects capabilities; pass ``mode='ascii'`` or
    ``capabilities=...`` for deterministic rendering.
    """

    def __init__(
        self,
        mode: Optional[str] = None,
        capabilities: Optional[TerminalCapabilities] = None,
        environ=None,
    ) -> None:
        explicit = normalize_mode(mode)
        if capabilities is None:
            capabilities = detect_capabilities(environ=environ, mode=explicit)
        elif explicit is not None and explicit != capabilities.glyph_mode:
            capabilities = replace(
                capabilities,
                glyph_mode=explicit,
                unicode=capabilities.unicode and explicit != "ascii",
                nerd_font=capabilities.nerd_font or explicit == "nerd",
            )
        if capabilities.glyph_mode == "nerd" and not capabilities.nerd_font:
            capabilities = replace(capabilities, nerd_font=True)
        self.capabilities = capabilities
        self.mode = capabilities.glyph_mode
        self._maps: Dict[str, Dict[str, str]] = {
            "unicode": {name: g.unicode for name, g in GLYPHS.items()},
            "ascii": ascii_fallback_map(),
            "nerd": {name: (g.nerd or g.unicode) for name, g in GLYPHS.items()},
        }

    @property
    def ascii_mode(self) -> bool:
        return self.mode == "ascii"

    @property
    def ambiguous_width(self) -> int:
        return self.capabilities.ambiguous_width

    def glyph(self, name: str, default: Optional[str] = None) -> str:
        """Return the glyph for *name* in this set's mode."""
        try:
            key = resolve_name(name)
        except KeyError:
            if default is not None:
                return default
            raise
        return self._maps[self.mode][key]

    def g(self, name: str, default: Optional[str] = None) -> str:
        return self.glyph(name, default)

    def entry(self, name: str) -> Glyph:
        return get_glyph(name)

    def __getitem__(self, name: str) -> str:
        return self.glyph(name)

    def __contains__(self, name: object) -> bool:
        if not isinstance(name, str):
            return False
        try:
            resolve_name(name)
            return True
        except KeyError:
            return False

    def names(self, category: Optional[str] = None) -> Tuple[str, ...]:
        return glyph_names(category)

    @property
    def categories(self) -> Tuple[str, ...]:
        return CATEGORIES

    def sequence(self, names: Iterable[str], sep: str = " ") -> str:
        return sep.join(self.glyph(name) for name in names)

    # -- width helpers ----------------------------------------------------
    def width(self, text: str) -> int:
        return text_width(text, self.ambiguous_width)

    def char_width(self, ch: str) -> int:
        return cluster_width(ch, self.ambiguous_width)

    def truncate(self, text: str, width: int, ellipsis: str = "…") -> str:
        effective = "..." if self.mode == "ascii" and ellipsis == "…" else ellipsis
        return truncate_text(text, width, effective, self.ambiguous_width)

    def pad(self, text: str, width: int, align: str = "left", fill: str = " ") -> str:
        return pad_text(text, width, align, fill, self.ambiguous_width)

    # -- boxes ------------------------------------------------------------
    def box_chars(self, style: str = "rounded") -> BoxChars:
        if style not in BOX_STYLES:
            raise ValueError(f"unknown box style: {style!r}")
        if self.mode == "ascii":
            return _BOX_STYLES["ascii_heavy"] if style == "heavy" else _BOX_STYLES["ascii"]
        return _BOX_STYLES[style]

    def box(
        self,
        lines: Sequence[str],
        width: Optional[int] = None,
        style: str = "rounded",
        title: Optional[str] = None,
        padding: int = 1,
        align: str = "left",
    ) -> List[str]:
        """Render a bordered box around *lines*.

        ``padding`` is horizontal inner padding.  ``width`` is the total outer
        width (grows to content when omitted).  Content is cell-width aware
        and truncated to fit.
        """
        if padding < 0:
            raise ValueError("padding must be >= 0")
        chars = self.box_chars(style)
        content = [str(line) for line in lines] if lines else [""]
        widest = max((self.width(line) for line in content), default=0)
        title_text = f" {title} " if title else ""
        title_w = self.width(title_text) if title else 0
        min_inner = max(widest + padding * 2, title_w + 2 if title else 0, 1)
        if width is not None:
            inner = max(min_inner, width - 2)
        else:
            inner = min_inner

        if title and title_w > inner - 2:
            title_text = self.truncate(title_text, max(0, inner - 2))
            title_w = self.width(title_text)

        top = chars.tl + chars.h * inner + chars.tr
        if title:
            avail = max(0, inner - title_w - 2)
            left = max(1, avail // 2)
            right = inner - title_w - left
            if right < 0:
                left = max(0, inner - title_w)
                right = 0
            top = chars.tl + chars.h * left + title_text + chars.h * right + chars.tr
        out = [top]
        avail_inner = max(0, inner - padding * 2)
        for line in content:
            fitted = self.truncate(line, avail_inner)
            body = self.pad(fitted, avail_inner, align)
            pad_s = " " * padding
            out.append(chars.v + pad_s + body + pad_s + chars.v)
        out.append(chars.bl + chars.h * inner + chars.br)
        return out

    # -- separators -------------------------------------------------------
    def separator(
        self,
        width: int = 40,
        style: str = "line",
        label: Optional[str] = None,
        mode: Optional[str] = None,
    ) -> str:
        """Return a horizontal rule of exactly ``width`` cells."""
        effective = self.mode if mode is None else mode
        if width <= 0:
            return ""
        uni, asc = _SEPARATORS.get(style, ("─", "-"))
        pattern = asc if effective == "ascii" else uni
        if not pattern:
            return ""
        if label:
            label_text = f" {label} "
            if self.width(label_text) >= width:
                return _cell_fill(pattern, width, self.ambiguous_width)
            remaining = width - self.width(label_text)
            left = remaining // 2
            right = remaining - left
            left_s = _cell_fill(pattern, left, self.ambiguous_width)
            right_s = _cell_fill(pattern, right, self.ambiguous_width)
            return left_s + label_text + right_s
        return _cell_fill(pattern, width, self.ambiguous_width)

    # -- progress / charts -------------------------------------------------
    def progress_bar(
        self,
        ratio: float,
        width: int = 20,
        *,
        ascii: Optional[bool] = None,
        show_percent: bool = True,
    ) -> str:
        """Render ``[####----] 42%`` style bar with fractional Unicode fill."""
        if width <= 0:
            return ""
        clamped = max(0.0, min(1.0, float(ratio)))
        use_ascii = self.mode == "ascii" if ascii is None else bool(ascii)
        if use_ascii:
            filled = int(round(clamped * width))
            body = "#" * filled + "-" * (width - filled)
        else:
            cells = clamped * width
            full = int(cells)
            frac = cells - full
            blocks = _BLOCKS
            body = blocks[8] * full
            if full < width:
                body += blocks[int(round(frac * 8))] if frac > 0 else " "
                body += " " * max(0, width - full - 1)
                body = body[: width]
            else:
                body = body[:width]
        bar = f"[{body}]"
        if show_percent:
            return f"{bar} {int(round(clamped * 100))}%"
        return bar

    def sparkline(self, values: Sequence[float], *, ascii: Optional[bool] = None) -> str:
        """Render a sequence of numeric values as a one-row sparkline."""
        nums = [float(v) for v in values]
        if not nums:
            return ""
        lo = min(nums)
        hi = max(nums)
        use_ascii = self.mode == "ascii" if ascii is None else bool(ascii)
        ramp = _SPARKS_ASCII if use_ascii else _SPARKS
        if hi <= lo:
            return ramp[len(ramp) // 2] * len(nums)
        out: List[str] = []
        for value in nums:
            idx = int(round((value - lo) / (hi - lo) * (len(ramp) - 1)))
            out.append(ramp[max(0, min(len(ramp) - 1, idx))])
        return "".join(out)

    def bar_chart_row(self, ratio: float, width: int = 16, *, ascii: Optional[bool] = None) -> str:
        """Render a single horizontal bar without brackets or percentage."""
        return self.progress_bar(ratio, width, ascii=ascii, show_percent=False)[1:-1]

    def shade(self, ratio: float, *, ascii: Optional[bool] = None) -> str:
        use_ascii = self.mode == "ascii" if ascii is None else bool(ascii)
        ramp = _SHADES_ASCII if use_ascii else _SHADES
        idx = int(round(max(0.0, min(1.0, float(ratio))) * (len(ramp) - 1)))
        return ramp[idx]

    # -- brand ------------------------------------------------------------
    def brand_wordmark(self) -> str:
        return self.glyph("brand_wordmark")

    def brand_mark(self) -> str:
        return self.glyph("brand_mark")

    def wordmark_block(self, *, ascii: Optional[bool] = None) -> List[str]:
        use_ascii = self.mode == "ascii" if ascii is None else bool(ascii)
        return list(QWAN_WORDMARK_ASCII if use_ascii else QWAN_WORDMARK_BLOCK)

    def emblem(self, *, ascii: Optional[bool] = None) -> List[str]:
        use_ascii = self.mode == "ascii" if ascii is None else bool(ascii)
        return list(QWAN_EMBLEM_ASCII if use_ascii else QWAN_EMBLEM)

    # -- sanitising --------------------------------------------------------
    def downgrade(self, text: str) -> str:
        """Replace unavailable glyphs with their ASCII fallback."""
        if self.mode != "ascii":
            return text
        return sanitize_to_ascii(text)

    def supports(self, char: str) -> bool:
        return self.capabilities.supports(char)


def sanitize_to_ascii(text: str) -> str:
    """Replace known Unicode glyphs with ASCII fallbacks and strip ANSI."""
    if not text:
        return ""
    mapping = char_to_ascii_map()
    out: List[str] = []
    i = 0
    length = len(text)
    while i < length:
        ch = text[i]
        cp = ord(ch)
        if cp == 0x1B:
            # Strip ESC sequences (CSI ... final / two-char ESC).
            i += 1
            if i < length and text[i] == "[":
                i += 1
                while i < length and not ("@" <= text[i] <= "~"):
                    i += 1
                i += 1
            continue
        if ch == "\t":
            out.append("    ")
        elif cp < 0x20 and ch != "\n":
            out.append(" ")
        elif ch in mapping:
            out.append(mapping[ch])
        elif cp < 0x7F:
            out.append(ch)
        elif cp in (0x200B, 0x200C, 0x200D, 0xFE0F, 0xFE0E):
            pass
        elif 0x0300 <= cp <= 0x036F:
            pass
        else:
            # Unknown non-ASCII: keep a readable placeholder only for wide /
            # emoji graphemes; drop combining residue.
            cluster_len = 1
            while i + cluster_len < length and (
                0x200D == ord(text[i + cluster_len])
                or 0x0300 <= ord(text[i + cluster_len]) <= 0x036F
                or 0xFE00 <= ord(text[i + cluster_len]) <= 0xFE0F
            ):
                cluster_len += 1
            out.append("?")
            i += cluster_len - 1
        i += 1
    return "".join(out)


def get_glyphset(
    mode: Optional[str] = None,
    capabilities: Optional[TerminalCapabilities] = None,
    environ=None,
) -> GlyphSet:
    """Return a :class:`GlyphSet` for an explicit mode or detected capabilities."""
    return GlyphSet(mode=mode, capabilities=capabilities, environ=environ)


def default_glyphset() -> GlyphSet:
    return GlyphSet()


def render_brand(style: str = "compact", mode: Optional[str] = None, environ=None) -> List[str]:
    """Return brand mark lines for ``compact``, ``block`` or ``emblem``."""
    gs = GlyphSet(mode=mode, environ=environ)
    if style == "compact":
        return [gs.brand_wordmark()]
    if style == "block":
        return gs.wordmark_block()
    if style == "emblem":
        return gs.emblem()
    raise ValueError(f"unknown brand style: {style!r}")


__all__ = [
    "BOX_STYLES",
    "BoxChars",
    "GlyphSet",
    "QWAN_EMBLEM",
    "QWAN_EMBLEM_ASCII",
    "QWAN_WORDMARK_ASCII",
    "QWAN_WORDMARK_BLOCK",
    "default_glyphset",
    "get_glyphset",
    "render_brand",
    "sanitize_to_ascii",
]
