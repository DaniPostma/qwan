"""Color parsing, gradient interpolation and gradient text rendering helpers."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Sequence, Tuple, Union

RGB = Tuple[int, int, int]
Stop = Union[str, RGB, Tuple[int, int, int]]

NAMED_COLORS: Dict[str, str] = {
    "black": "#000000",
    "red": "#e05f65",
    "green": "#7ad275",
    "yellow": "#e8c36a",
    "blue": "#5fa8e8",
    "magenta": "#c678dd",
    "purple": "#a87bd8",
    "cyan": "#56c8d8",
    "white": "#e6e6e6",
    "gray": "#8a8f98",
    "grey": "#8a8f98",
    "orange": "#e8975a",
    "pink": "#e87ab0",
    "teal": "#3fb8a8",
    "gold": "#f2c14e",
    "lime": "#9be564",
    "violet": "#9b72f2",
    "indigo": "#6b7ff2",
    "sky": "#6fc3ff",
    "amber": "#ffb454",
    "slate": "#64748b",
}

# Brand-friendly preset gradients (ordered stop lists).
GRADIENT_PRESETS: Dict[str, Tuple[str, ...]] = {
    "qwan": ("#56c8d8", "#6b7ff2", "#c678dd"),
    "aurora": ("#3fb8a8", "#56c8d8", "#9b72f2"),
    "sunset": ("#f2c14e", "#e8975a", "#e87ab0"),
    "fire": ("#e8c36a", "#e8975a", "#e05f65"),
    "ocean": ("#56c8d8", "#5fa8e8", "#6b7ff2"),
    "forest": ("#9be564", "#3fb8a8", "#56c8d8"),
    "mono": ("#8a8f98", "#e6e6e6"),
    "rainbow": ("#e05f65", "#e8c36a", "#7ad275", "#56c8d8", "#c678dd"),
}

_HEX_RE = re.compile(r"^#?([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
_RGB_RE = re.compile(r"^rgb\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})\s*\)$", re.IGNORECASE)


def clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, float(value)))


def parse_color(value: Stop) -> RGB:
    """Parse a color into ``(r, g, b)``.

    Accepts RGB tuples, named colors, ``#rgb``, ``#rrggbb`` and ``rgb(r,g,b)``.
    """
    if isinstance(value, (tuple, list)) and len(value) >= 3:
        return (
            int(max(0, min(255, int(value[0])))),
            int(max(0, min(255, int(value[1])))),
            int(max(0, min(255, int(value[2])))),
        )
    if not isinstance(value, str):
        raise ValueError(f"invalid color: {value!r}")
    raw = value.strip()
    named = NAMED_COLORS.get(raw.lower())
    if named is not None:
        raw = named
    m = _RGB_RE.match(raw)
    if m:
        return tuple(int(max(0, min(255, int(part)))) for part in m.groups())  # type: ignore[return-value]
    m = _HEX_RE.match(raw)
    if m:
        digits = m.group(1)
        if len(digits) == 3:
            digits = "".join(ch * 2 for ch in digits)
        return (int(digits[0:2], 16), int(digits[2:4], 16), int(digits[4:6], 16))
    raise ValueError(f"invalid color: {value!r}")


def to_hex(color: Stop) -> str:
    r, g, b = parse_color(color)
    return f"#{r:02x}{g:02x}{b:02x}"


def resolve_stops(palette: Union[str, Sequence[Stop]]) -> Tuple[RGB, ...]:
    """Resolve a preset name or a sequence of color stops into RGB tuples."""
    if isinstance(palette, str):
        key = palette.strip().lower()
        if key in GRADIENT_PRESETS:
            stops = GRADIENT_PRESETS[key]
        else:
            stops = (palette,)
    else:
        stops = tuple(palette)
    if not stops:
        raise ValueError("gradient palette must contain at least one color")
    return tuple(parse_color(stop) for stop in stops)


def mix_rgb(a: RGB, b: RGB, t: float) -> RGB:
    t = clamp(t)
    return (
        int(round(a[0] + (b[0] - a[0]) * t)),
        int(round(a[1] + (b[1] - a[1]) * t)),
        int(round(a[2] + (b[2] - a[2]) * t)),
    )


def color_at(t: float, palette: Union[str, Sequence[Stop]]) -> RGB:
    """Sample a multi-stop gradient at position ``t`` in ``[0, 1]``."""
    stops = resolve_stops(palette)
    t = clamp(t)
    if len(stops) == 1:
        return stops[0]
    scaled = t * (len(stops) - 1)
    idx = min(len(stops) - 2, int(scaled))
    local = scaled - idx
    return mix_rgb(stops[idx], stops[idx + 1], local)


def sample_palette(palette: Union[str, Sequence[Stop]], count: int) -> List[RGB]:
    """Return ``count`` evenly sampled RGB colors from a palette."""
    if count <= 0:
        return []
    if count == 1:
        return [color_at(0.0, palette)]
    return [color_at(i / (count - 1), palette) for i in range(count)]


def rgb_to_256(color: Stop) -> int:
    """Map an RGB color to the nearest xterm-256 palette index."""
    r, g, b = parse_color(color)
    if r == g and g == b:
        if r < 8:
            return 16
        if r > 248:
            return 231
        return int(round((r - 8) / 247 * 24)) + 232
    def _cube(v: int) -> int:
        return int(round(v / 255 * 5))
    ri, gi, bi = _cube(r), _cube(g), _cube(b)
    return 16 + 36 * ri + 6 * gi + bi


def rgb_to_16(color: Stop) -> int:
    """Map an RGB color to an ANSI 16-color foreground code (30-37 / 90-97)."""
    r, g, b = parse_color(color)
    bright = max(r, g, b) > 170
    # Weighted brightness and hue classification.
    threshold = 96 if not bright else 128
    code = 30
    if r >= threshold and g >= threshold and b >= threshold:
        code = 37
    elif r >= threshold and g >= threshold:
        code = 33
    elif g >= threshold and b >= threshold:
        code = 36
    elif r >= threshold and b >= threshold:
        code = 35
    elif r >= threshold:
        code = 31
    elif g >= threshold:
        code = 32
    elif b >= threshold:
        code = 34
    else:
        code = 30 if max(r, g, b) < 64 else 37
    if bright:
        code += 60
    return code


def _normalize_mode(mode: Optional[str]) -> str:
    if mode is None:
        return "truecolor"
    value = mode.strip().lower()
    if value in ("truecolor", "true", "24bit", "24-bit", "rgb", "ansi"):
        return "truecolor"
    if value in ("256", "256color", "xterm256", "8bit"):
        return "256"
    if value in ("16", "16color", "ansi16", "basic"):
        return "16"
    if value in ("none", "plain", "off", "no", "no_color"):
        return "none"
    raise ValueError(f"unknown color mode: {mode!r}")


def fg_escape(color: Stop, mode: str = "truecolor", bold: bool = False) -> str:
    """Return an ANSI SGR foreground prefix for ``color`` in ``mode``."""
    m = _normalize_mode(mode)
    if m == "none":
        return ""
    weight = "1;" if bold else ""
    if m == "truecolor":
        r, g, b = parse_color(color)
        return f"\x1b[{weight}38;2;{r};{g};{b}m"
    if m == "256":
        return f"\x1b[{weight}38;5;{rgb_to_256(color)}m"
    return f"\x1b[{weight}{rgb_to_16(color)}m"


RESET = "\x1b[0m"


def _colored(char: str, rgb: RGB, mode: str, bold: bool) -> str:
    return fg_escape(rgb, mode, bold) + char


def gradient_text(
    text: str,
    palette: Union[str, Sequence[Stop]] = "qwan",
    mode: str = "truecolor",
    bold: bool = False,
    skip_spaces: bool = True,
    background: Optional[Stop] = None,
) -> str:
    """Apply a horizontal color gradient across ``text`` and return ANSI text.

    Spaces (and newlines/tabs) do not advance the gradient when
    ``skip_spaces`` is true, which keeps wordmark gradients smooth.
    """
    m = _normalize_mode(mode)
    if m == "none" or not text:
        return text
    positions = []
    for i, ch in enumerate(text):
        if skip_spaces and ch.isspace():
            continue
        positions.append(i)
    if not positions:
        return text
    denom = max(1, len(positions) - 1)
    bg_prefix = ""
    if background is not None:
        r, g, b = parse_color(background)
        if m == "truecolor":
            bg_prefix = f"\x1b[48;2;{r};{g};{b}m"
        elif m == "256":
            bg_prefix = f"\x1b[48;5;{rgb_to_256((r, g, b))}m"
        else:
            bg_prefix = f"\x1b[{rgb_to_16((r, g, b)) + 10}m"
    pieces: List[str] = []
    order = 0
    for i, ch in enumerate(text):
        if skip_spaces and ch.isspace():
            pieces.append(ch)
            continue
        rgb = color_at(order / denom if len(positions) > 1 else 0.0, palette)
        pieces.append(bg_prefix + _colored(ch, rgb, m, bold))
        order += 1
    return "".join(pieces) + RESET


# Alias with an explicit "render" name for callers that treat gradients as a render helper.
render_gradient = gradient_text


def gradient_blocks(
    text: str,
    palette: Union[str, Sequence[Stop]] = "qwan",
    mode: str = "truecolor",
    ramp: Union[str, Sequence[str]] = (" ", "░", "▒", "▓", "█"),
    ascii_mode: bool = False,
    bold: bool = False,
) -> str:
    """Fill block characters with a density ramp and color gradient.

    Non-space characters in ``text`` are replaced by ramp glyphs derived from
    the horizontal gradient position; spaces stay spaces.  In ASCII mode the
    ramp defaults to ``" .:-=+*#%@"``.
    """
    m = _normalize_mode(mode)
    if ascii_mode:
        ramp_chars = tuple(" .:-=+*#%@")
    elif isinstance(ramp, str):
        ramp_chars = tuple(ramp)
    else:
        ramp_chars = tuple(ramp)
    if not ramp_chars:
        ramp_chars = (" ",)
    total = len(text)
    if total == 0:
        return ""
    out: List[str] = []
    for i, ch in enumerate(text):
        if ch.isspace():
            out.append(ch)
            continue
        t = i / max(1, total - 1)
        idx = int(round(t * (len(ramp_chars) - 1)))
        glyph = ramp_chars[idx]
        if m == "none":
            out.append(glyph)
        else:
            out.append(_colored(glyph, color_at(t, palette), m, bold))
    result = "".join(out)
    if m != "none" and any(not c.isspace() for c in text):
        result += RESET
    return result


def gradient_rgb_text(text: str, palette: str = "qwan") -> str:
    """Convenience wrapper for truecolor gradient text."""
    return gradient_text(text, palette, mode="truecolor")


def to_rich_text(
    text: str,
    palette: Union[str, Sequence[Stop]] = "qwan",
    mode: str = "truecolor",
    bold: bool = False,
    skip_spaces: bool = True,
):
    """Return a ``rich.text.Text`` with per-character gradient styles.

    Falls back to an ANSI string if Rich is not importable so non-TUI paths
    keep working.
    """
    m = _normalize_mode(mode)
    try:
        from rich.text import Text
    except Exception:
        return gradient_text(text, palette, mode=m, bold=bold, skip_spaces=skip_spaces)
    if m == "none":
        return Text(text, style="bold" if bold else "")
    positions = [i for i, ch in enumerate(text) if not (skip_spaces and ch.isspace())]
    if not positions:
        return Text(text)
    denom = max(1, len(positions) - 1)
    stops = resolve_stops(palette)
    result = Text()
    order = 0
    last_pos = 0
    # Emit contiguous runs where possible; per-character styling is simplest and
    # exact for gradients, so style each glyph span.
    for pos in positions:
        if pos > last_pos:
            result.append(text[last_pos:pos])
        rgb = stops[0] if len(stops) == 1 else _sample_resolved(stops, order / denom if len(positions) > 1 else 0.0)
        color = f"#{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x}"
        if m == "256":
            style = f"bold color({rgb_to_256(rgb)})" if bold else f"color({rgb_to_256(rgb)})"
        elif m == "16":
            style = "bold" if bold else ""
        else:
            style = f"bold {color}" if bold else color
        result.append(text[pos], style=style)
        last_pos = pos + 1
        order += 1
    if last_pos < len(text):
        result.append(text[last_pos:])
    return result


def _sample_resolved(stops: Sequence[RGB], t: float) -> RGB:
    t = clamp(t)
    if len(stops) == 1:
        return stops[0]
    scaled = t * (len(stops) - 1)
    idx = min(len(stops) - 2, int(scaled))
    return mix_rgb(stops[idx], stops[idx + 1], scaled - idx)


__all__ = [
    "GRADIENT_PRESETS",
    "NAMED_COLORS",
    "RESET",
    "RGB",
    "clamp",
    "color_at",
    "fg_escape",
    "gradient_blocks",
    "gradient_rgb_text",
    "gradient_text",
    "mix_rgb",
    "parse_color",
    "render_gradient",
    "resolve_stops",
    "rgb_to_16",
    "rgb_to_256",
    "sample_palette",
    "to_hex",
    "to_rich_text",
]
