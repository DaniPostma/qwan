"""GlyphSet: mode-aware glyph lookup, boxes, separators, progress, sparklines."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from .capabilities import TerminalCapabilities, detect_capabilities, normalize_mode
from .catalog import (
    ALIASES,
    CATEGORIES,
    GLYPHS,
    Glyph,
    ascii_fallback_map,
    char_to_ascii_map,
    char_to_nerd_map,
    get_glyph,
    glyph_names,
    nerd_font_map,
)
from .unicode_width import char_width, is_ambiguous, is_wide, text_width, truncate_text


@dataclass(frozen=True)
class BoxChars:
    """Characters needed to draw a box style."""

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


def _box_for_mode(style: str, mode: str) -> BoxChars:
    if mode == "ascii":
        if style == "heavy":
            return BoxChars("heavy", "+", "+", "+", "+", "=", "|", "+", "+", "+", "+", "+")
        return BoxChars("ascii", "+", "+", "+", "+", "-", "|", "+", "+", "+", "+", "+")
    if style == "rounded":
        return BoxChars("rounded", "╭", "╮", "╰", "╯", "─", "│", "├", "┤", "┬", "┴", "┼")
    if style == "heavy":
        return BoxChars("heavy", "┏", "┓", "┗", "┛", "━", "┃", "┣", "┫", "┳", "┻", "╋")
    if style == "double":
        return BoxChars("double", "╔", "╗", "╚", "╝", "═", "║", "╠", "╣", "╦", "╩", "╬")
    if style == "mixed":
        return BoxChars("mixed", "╒", "╕", "╘", "╛", "─", "│", "╞", "╡", "╤", "╧", "╪")
    if style == "dashed":
        return BoxChars("dashed", "┌", "┐", "└", "┘", "┄", "┊", "├", "┤", "┬", "┴", "┼")
    return BoxChars("light", "┌", "┐", "└", "┘", "─", "│", "├", "┤", "┬", "┴", "┼")


BOX_STYLES = ("light", "rounded", "heavy", "double", "mixed", "dashed", "ascii")

_SEPARATOR_STYLES: Dict[str, Tuple[str, str]] = {
    "line": ("─", "-"),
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
    "star": ("*", "*"),
    "space": (" ", " "),
}

_PARTIAL_BLOCKS = ("", "▏", "▎", "▍", "▌", "▋", "▊", "▉")
_SPARK_LEVELS = ("▁", "▂", "▃", "▄", "▅", "▆", "▇", "█")
_SPARK_ASCII = ("_", "_", ".", ".", "-", "-", "+", "#")
_SHADE_LEVELS = (" ", "░", "▒", "▓", "█")


class GlyphSet:
    """A resolved set of glyphs for a concrete terminal mode."""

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
            from dataclasses import replace

            capabilities = replace(
                capabilities,
                glyph_mode=explicit,
                unicode=capabilities.unicode and explicit != "ascii",
                nerd_font=capabilities.nerd_font or explicit == "nerd",
            )
        self.capabilities = capabilities
        self.mode = capabilities.glyph_mode
        self._chars_by_mode: Dict[str, Dict[str, str]] = {
            "unicode": {name: g.unicode for name, g in GLYPHS.items()},
            "ascii": ascii_fallback_map(),
            "nerd": {name: g.for_mode("nerd") for name, g in GLYPHS.items()},
        }

    @property
    def ascii_mode(self) -> bool:
        return self.mode == "ascii"

    def glyph(self, name: str, default: Optional[str] = None) -> str:
        """Return the glyph for ``name`` in this set's mode."""
        try:
            key = ALIASES.get(name.strip().lower(), name.strip().lower())
            return self._chars_by_mode[self.mode][key]
        except KeyError:
            if default is not None:
                return default
            raise KeyError(f"unknown glyph: {name!r}") from None

    # Short alias
    def g(self, name: str, default: Optional[str] = None) -> str:
        return self.glyph(name, default)

    def entry(self, name: str) -> Glyph:
        return get_glyph(name)

    def __getitem__(self, name: str) -> str:
        return self.glyph(name)

    def __contains__(self, name: object) -> bool:
        if not isinstance(name, str):
            return False
        key = ALIASES.get(name.strip().lower(), name.strip().lower())
        return key in GLYPHS

    def sequence(self, names: Iterable[str], sep: str = " ") -> str:
        return sep.join(self.glyph(n) for n in names)

    def names(self, category: Optional[str] = None) -> Tuple[str, ...]:
        return glyph_names(category)

    @property
    def categories(self) -> Tuple[str, ...]:
        return CATEGORIES

    # -- width helpers ----------------------------------------------------
    def width(self, text: str) -> int:
        return text_width(text, self.capabilities.ambiguous_width)

    def char_width(self, ch: str) -> int:
        return char_width(ch, self.capabilities.ambiguous_width)

    def truncate(self, text: str, width: int, ellipsis: str = "") -> str:
        return truncate_text(text, width, ellipsis, self.capabilities.ambiguous_width)

    def pad(self, text: str, width: int, align: str = "left") -> str:
        from .unicode_width import pad_text

        return pad_text(text, width, align, " ", self.capabilities.ambiguous_width)

    # -- boxes ------------------------------------------------------------
    def box_chars(self, style: str = "rounded") -> BoxChars:
        if style not in BOX_STYLES and style != "ascii":
            raise ValueError(f"unknown box style: {style!r}")
        effective = "ascii" if self.mode == "ascii" else style
        return _box_for_mode(effective, self.mode)

    def box(
        self,
        lines: Sequence[str],
        width: Optional[int] = None,
        style: str = "rounded",
        title: Optional[str] = None,
        padding: int = 1,
        align: str = "left",
    ) -> List[str]:
        """Render a bordered box around ``lines``.

        ``padding`` is horizontal padding inside the border.  ``width`` is the
        total outer width; when omitted it grows to fit the widest line/title.
        """
        chars = self.box_chars(style)
        content = list(lines) if lines else [""]
        inner_needed = 0
        for line in content:
            inner_needed = max(inner_needed, self.width(line))
        title_text = f" {title} " if title else ""
        title_w = self.width(title_text) if title else 0
        min_inner = max(inner_needed, title_w) + padding * 2
        if title and title_w + 2 > min_inner:
            min_inner = title_w + 2
        if width is not None:
            inner = max(min_inner, width - 2)
        else:
            inner = min_inner
        if title and title_w > inner:
            title_text = self.truncate(title_text, inner)
            title_w = self.width(title_text)

        top = chars.tl + (chars.h * inner) + chars.tr
        if title and within(title_text, inner):
            left_len = max(1, (inner - title_w) // 2)
            right_len = max(0, inner - title_w - left_len)
            top = chars.tl + chars.h * left_len + title_text + chars.h * right_len + chars.tr
        out = [top]
        for line in content:
            avail = max(0, inner - padding * 2)
            fitted = self.truncate(line, avail) if self.width(line) > avail else line
            if align == "right":
                body = self.pad(fitted, avail, "right")
            elif align == "center":
                body = self.pad(fitted, avail, "center")
            else:
                body = self.pad(fitted, avail, "left")
            pad_s = " " * padding
            out.append(chars.v + pad_s + body + pad_s + chars.v)
        out.append(chars.bl + chars.h * inner + chars.br)
        return out

    # -- separators -------------------------------------------------------
    def separator(self, width: int = 40, style: str = "line", mode: Optional[str] = None, label: Optional[str] = None) -> str:
        """Return a horizontal separator of at least ``width`` cells."""
        effective_mode = self.mode if mode is None else mode
        if effective_mode == "ascii":
            uni, asc = _SEPARATOR_STYLES.get(style, ("-", "-"))
            pattern = asc
        else:
            pattern = _SEPARATOR_STYLES.get(style, ("─", "-"))[0]
        if not pattern:
            return ""
        if label:
            lab = f" {label} "
            target = max(0, width - text_width(lab))
            left = target // 2
            right = target - left
            return self._repeat(pattern, left) + lab + self._repeat(pattern, right)
        return self._repeat(pattern, max(0, width))

    def _repeat(self, pattern: str, width: int) -> str:
        if width <= 0 or not pattern:
            return ""
        unit = text_width(pattern)
        if unit <= 1:
            return pattern * width
        reps = width // unit + 1
        return truncate_text(pattern * reps, width, "", self.capabilities.ambiguous_width)

    def vertical_separator(self, height: int = 1, style: str = "line") -> str:
        if self.mode == "ascii":
            return "|"
        mapping = {"line": "│", "dashed": "┊", "dotted": "┆", "heavy": "┃", "double": "║"}
        return mapping.get(style, "│")

    # -- progress / blocks ------------------------------------------------
    def partial_block(self, eighths: int) -> str:
        eighths = max(0, min(8, int(eighths)))
        if self.mode == "ascii":
            return "#" if eighths >= 4 else ("" if eighths == 0 else ":")
        if eighths >= 8:
            return "█"
        return _PARTIAL_BLOCKS[eighths]

    def progress_bar(
        self,
        ratio: float,
        width: int = 24,
        style: str = "block",
        show_percent: bool = False,
        palette: Optional[Sequence[str]] = None,
    ) -> str:
        """Render a horizontal progress bar.

        ``style``: ``block`` (eighth-block partial fill), ``shade``, ``solid``,
        ``line``, or ``ascii``.
        """
        ratio = 0.0 if ratio != ratio else max(0.0, min(1.0, float(ratio)))  # NaN -> 0
        width = max(1, int(width))
        if self.mode == "ascii" or style == "ascii":
            filled = int(round(ratio * width))
            if style == "line":
                bar = "=" * filled + "-" * (width - filled)
            else:
                bar = "#" * filled + "." * (width - filled)
        elif style == "shade":
            scaled = ratio * width
            full = int(scaled)
            idx = min(4, max(0, int(round((scaled - full) * 4)))) if full < width else 0
            if idx == 4:
                full += 1
                idx = 0
            bar = "█" * full + (_SHADE_LEVELS[idx] if idx else "") + "░" * max(0, width - full - (1 if idx else 0))
            bar = truncate_text(bar, width, "", self.capabilities.ambiguous_width)
        elif style == "solid":
            filled = int(round(ratio * width))
            bar = "█" * filled + "░" * (width - filled)
        elif style == "line":
            scaled = ratio * width
            full = int(scaled)
            eighths = int((scaled - full) * 8)
            bar = "━" * full
            if full < width:
                if eighths >= 4:
                    bar += "━"
                else:
                    bar += "─"
                bar += "─" * max(0, width - full - 1)
            bar = truncate_text(bar, width, "", self.capabilities.ambiguous_width)
        else:
            scaled = ratio * width
            full = int(scaled)
            eighths = int((scaled - full) * 8 + 1e-9)
            if full >= width:
                bar = "█" * width
            else:
                bar = "█" * full + _PARTIAL_BLOCKS[eighths] + " " * max(0, width - full - (1 if eighths else 0))
                bar = truncate_text(bar, width, "", self.capabilities.ambiguous_width)
                bar = self.pad(bar, width)
        prefix = ""
        suffix = f" {int(round(ratio * 100)):3d}%" if show_percent else ""
        if palette and self.capabilities.color:
            from .gradient import gradient_text

            bar = gradient_text(bar, palette, self._color_mode(), skip_spaces=True)
        return prefix + bar + suffix

    def _color_mode(self) -> str:
        if not self.capabilities.color:
            return "none"
        if self.capabilities.truecolor:
            return "truecolor"
        if self.capabilities.colors_256:
            return "256"
        return "16"

    def sparkline(
        self,
        values: Sequence[float],
        width: Optional[int] = None,
        min_value: Optional[float] = None,
        max_value: Optional[float] = None,
        palette: Optional[Sequence[str]] = None,
    ) -> str:
        """Render numeric ``values`` as a Unicode/ASCII sparkline."""
        data = [float(v) for v in values if v is not None]
        data = [v for v in data if v == v and v not in (float("inf"), float("-inf"))]
        if not data:
            return ""
        if width is not None and width > 0 and len(data) != width:
            data = _resample(data, width)
        lo = min(data) if min_value is None else float(min_value)
        hi = max(data) if max_value is None else float(max_value)
        span = hi - lo
        levels = _SPARK_ASCII if self.mode == "ascii" else _SPARK_LEVELS
        out: List[str] = []
        for v in data:
            if span <= 0:
                idx = len(levels) // 2 if v > 0 else 0
            else:
                norm = (v - lo) / span
                idx = int(round(max(0.0, min(1.0, norm)) * (len(levels) - 1)))
            out.append(levels[idx])
        text = "".join(out)
        if palette and self.capabilities.color:
            from .gradient import gradient_text

            text = gradient_text(text, palette, self._color_mode())
        return text

    def block_bar(self, ratio: float, height: int = 8, vertical: bool = True) -> List[str]:
        """Render a vertical block meter of ``height`` rows (bottom-up fill)."""
        ratio = max(0.0, min(1.0, float(ratio)))
        height = max(1, int(height))
        if self.mode == "ascii":
            filled = int(round(ratio * height))
            return ["#" if i < filled else "." for i in range(height - 1, -1, -1)]
        cells = ratio * height
        rows: List[str] = []
        for row in range(height - 1, -1, -1):
            fill = cells - row
            if fill >= 1:
                rows.append("█")
            elif fill <= 0:
                rows.append(" ")
            else:
                rows.append(self.partial_block(int(fill * 8)))
        return rows


def within(text: str, inner: int) -> bool:
    # Small helper kept for readability of box title fitting.
    return text_width(text) <= inner


def _resample(data: Sequence[float], width: int) -> List[float]:
    """Linearly resample a series to exactly ``width`` points."""
    if width <= 0:
        return []
    if not data:
        return [0.0] * width
    if len(data) == 1:
        return [data[0]] * width
    if width == 1:
        return [sum(data) / len(data)]
    out: List[float] = []
    step = (len(data) - 1) / (width - 1)
    for i in range(width):
        pos = i * step
        lo = int(pos)
        hi = min(len(data) - 1, lo + 1)
        frac = pos - lo
        out.append(data[lo] * (1.0 - frac) + data[hi] * frac)
    return out


def default_glyphset(mode: Optional[str] = None, environ=None) -> GlyphSet:
    """Create a GlyphSet using auto-detected capabilities."""
    return GlyphSet(mode=mode, environ=environ)


__all__ = [
    "BOX_STYLES",
    "BoxChars",
    "GlyphSet",
    "default_glyphset",
]
