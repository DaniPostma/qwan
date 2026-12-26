"""QWAN brand mark: block-letter logo with gradient and ASCII fallbacks."""

from __future__ import annotations

from typing import Dict, List, Optional, Sequence, Tuple, Union

from .capabilities import TerminalCapabilities, color_mode as caps_color_mode, detect_capabilities
from .gradient import gradient_blocks, gradient_text, parse_color, RESET, fg_escape

# 5x5 block letters, one column between letters (23 columns wide).
_QWAN_BLOCK: Tuple[str, ...] = (
    " ███  █   █  ███  █   █",
    "█   █ █   █ █   █ ██  █",
    "█   █ █ █ █ █████ █ █ █",
    "█   █ █ █ █ █   █ █  ██",
    " ████  █ █  █   █ █   █",
)

_QWAN_ASCII: Tuple[str, ...] = (
    " ###  #   #  ###  #   #",
    "#   # #   # #   # ##  #",
    "#   # # # # ##### # # #",
    "#   # # # # #   # #  ##",
    " ####  # #  #   # #   #",
)

_LOGO_MARK_BLOCK: Tuple[str, ...] = (
    " ▄▀▀▄ ",
    "█    █",
    "█    █",
    " ▀▀▀█ ",
)

_LOGO_MARK_ASCII: Tuple[str, ...] = (
    " ### ",
    "#   #",
    "#   #",
    " ####",
)

# Compact one-line variants (single line, plain text friendly).
LOGO_COMPACT: Dict[str, str] = {
    "unicode": "◆ QWAN",
    "ascii": "* QWAN",
    "nerd": "\uf0c8 QWAN",
}

# Small one-line block rendering of "QWAN" using half-block-ish glyphs.
LOGO_TINY: Dict[str, str] = {
    "unicode": "▛▀▜ ▛▄▌ ▛▀▜ ▛  ▛",
    "ascii": "/Q\\ /W\\ /A\\ /N\\",
    "nerd": "\uf0c8 QWAN",
}

LOGO_VARIANTS = ("full", "mark", "compact", "tiny")


def logo_lines(mode: str = "unicode", variant: str = "full") -> List[str]:
    """Return plain (uncolored) logo lines for a mode and variant.

    ``variant`` is one of ``full`` (block wordmark), ``mark`` (5x4 emblem),
    ``compact`` (single-line mark + wordmark), ``tiny`` (single-line blocks).
    """
    effective = "ascii" if str(mode).lower() in ("ascii", "plain") else "unicode"
    if variant == "full":
        return list(_QWAN_ASCII if effective == "ascii" else _QWAN_BLOCK)
    if variant == "mark":
        return list(_LOGO_MARK_ASCII if effective == "ascii" else _LOGO_MARK_BLOCK)
    if variant == "compact":
        if mode == "nerd":
            return [LOGO_COMPACT["nerd"]]
        return [LOGO_COMPACT[effective]]
    if variant == "tiny":
        if mode == "nerd":
            return [LOGO_TINY["nerd"]]
        return [LOGO_TINY[effective]]
    raise ValueError(f"unknown logo variant: {variant!r} (expected one of {', '.join(LOGO_VARIANTS)})")


def logo_width(variant: str = "full") -> int:
    lines = logo_lines("unicode", variant)
    return max(len(line) for line in lines)


def logo_height(variant: str = "full") -> int:
    return len(logo_lines("unicode", variant))


def render_logo(
    mode: str = "unicode",
    palette: Union[str, Sequence] = "qwan",
    color_mode: Optional[str] = None,
    variant: str = "full",
    bold: bool = True,
    shade: bool = False,
    capabilities: Optional[TerminalCapabilities] = None,
) -> str:
    """Render the QWAN logo for a glyph mode with an optional color gradient.

    * ``mode``: ``unicode`` (block letters), ``ascii`` (``#`` letters), or
      ``nerd`` (compact glyph mark).
    * ``palette``: preset name (see ``GRADIENT_PRESETS``) or color stop list.
    * ``color_mode``: ``truecolor``, ``256``, ``16`` or ``none``.  When omitted,
      it is derived from ``capabilities`` or terminal detection.
    * ``shade``: apply a density ramp across each logo row (decorative
      gradient-block fill).
    """
    if capabilities is not None and color_mode is None:
        color_mode = caps_color_mode(capabilities)
        if mode == "ascii" and capabilities.glyph_mode != "ascii":
            mode = capabilities.glyph_mode
    if color_mode is None:
        color_mode = caps_color_mode(detect_capabilities())

    if mode == "nerd":
        # Nerd mode keeps the compact glyph mark so it is safe at any width.
        lines = logo_lines("nerd", "compact")
        plain = "\n".join(lines)
        if color_mode == "none":
            return plain
        return gradient_text(plain, palette, color_mode, bold=bold)

    effective = "ascii" if mode == "ascii" else "unicode"
    lines = logo_lines(effective, variant)
    if color_mode == "none":
        return "\n".join(lines)
    rendered: List[str] = []
    for line in lines:
        if shade:
            rendered.append(gradient_blocks(line, palette, color_mode, bold=bold))
        else:
            rendered.append(gradient_text(line, palette, color_mode, bold=bold, skip_spaces=True))
    return "\n".join(rendered)


def render_logo_mark(
    mode: str = "unicode",
    palette: Union[str, Sequence] = "qwan",
    color_mode: Optional[str] = None,
    capabilities: Optional[TerminalCapabilities] = None,
) -> str:
    """Render just the square QWAN emblem."""
    return render_logo(mode, palette, color_mode, variant="mark", capabilities=capabilities)


def render_wordmark(
    text: str = "QWAN",
    mode: str = "unicode",
    palette: Union[str, Sequence] = "qwan",
    color_mode: str = "truecolor",
    bold: bool = True,
) -> str:
    """Render arbitrary text with the brand gradient."""
    effective = "ascii" if mode == "ascii" else mode
    result = gradient_text(text, palette, color_mode, bold=bold) if color_mode != "none" else text
    if effective == "nerd":
        return result
    return result


def logo_plain(variant: str = "full", mode: str = "unicode") -> str:
    """Return the logo as an unstyled multi-line string."""
    return "\n".join(logo_lines(mode, variant))


# Explicit named exports for consumers that want raw rows.
QWAN_LOGO_BLOCK = _QWAN_BLOCK
QWAN_LOGO_ASCII = _QWAN_ASCII
QWAN_LOGO_MARK_BLOCK = _LOGO_MARK_BLOCK
QWAN_LOGO_MARK_ASCII = _LOGO_MARK_ASCII


__all__ = [
    "LOGO_COMPACT",
    "LOGO_TINY",
    "LOGO_VARIANTS",
    "QWAN_LOGO_ASCII",
    "QWAN_LOGO_BLOCK",
    "QWAN_LOGO_MARK_ASCII",
    "QWAN_LOGO_MARK_BLOCK",
    "logo_height",
    "logo_lines",
    "logo_plain",
    "logo_width",
    "render_logo",
    "render_logo_mark",
    "render_wordmark",
]
