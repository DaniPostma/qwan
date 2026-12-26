"""Truecolor / ANSI-256 / ANSI-16 quantisation helpers for themes."""

from __future__ import annotations

from typing import Mapping

from .color import (
    ANSI16_NAMES,
    ANSI16_PALETTE,
    ANSI256_PALETTE,
    Color,
    ColorMode,
    color_to_ansi16,
    color_to_ansi256,
    nearest_ansi16,
    nearest_ansi256,
    quantize_color,
)
from .theme import Theme


def palette_for_mode(mode: ColorMode | str) -> tuple[Color, ...] | None:
    """Return the fallback palette for a mode, or ``None`` for truecolor."""
    resolved = ColorMode.parse(mode)
    if resolved is ColorMode.TRUE_COLOR:
        return None
    if resolved is ColorMode.ANSI256:
        return ANSI256_PALETTE
    return ANSI16_PALETTE


def palette_index(color: Color | str, mode: ColorMode | str) -> int | None:
    """Return the fallback palette index, or ``None`` for truecolor."""
    resolved = ColorMode.parse(mode)
    if resolved is ColorMode.TRUE_COLOR:
        return None
    if resolved is ColorMode.ANSI256:
        return nearest_ansi256(color)
    return nearest_ansi16(color)


def quantize_tokens(
    tokens: Mapping[str, Color | str],
    mode: ColorMode | str = ColorMode.TRUE_COLOR,
    *,
    background: Color | str | None = None,
    flatten: bool = True,
) -> dict[str, Color]:
    """Quantise a token mapping for the requested terminal capability."""
    resolved = ColorMode.parse(mode)
    tokens = {str(key): Color.parse(value) for key, value in tokens.items()}
    if background is None:
        background = tokens.get("bg.canvas", Color(0, 0, 0, 1.0))
    bg = Color.parse(background)
    result: dict[str, Color] = {}
    for name, color in tokens.items():
        if (flatten or resolved is not ColorMode.TRUE_COLOR) and color.a < 1.0:
            result[name] = quantize_color(color, resolved, bg)
        else:
            result[name] = quantize_color(color, resolved)
    return result


def quantize_theme(
    theme: Theme,
    mode: ColorMode | str = ColorMode.TRUE_COLOR,
    *,
    flatten: bool = True,
) -> Theme:
    """Return a copy of ``theme`` whose tokens are quantised for ``mode``."""
    quantised = theme.quantized_tokens(mode, flatten=flatten)
    return Theme(
        name=theme.name,
        mode=theme.mode,
        tokens=quantised,
        label=theme.label,
        description=theme.description,
        aliases=tuple(theme.aliases),
        source=theme.source,
        extends=theme.extends,
        extra=dict(theme.extra),
    )


def format_terminal_color(color: Color | str, mode: ColorMode | str) -> str:
    """Format an ANSI SGR foreground sequence for ``color`` (no reset)."""
    resolved = ColorMode.parse(mode)
    value = Color.parse(color)
    if resolved is ColorMode.TRUE_COLOR:
        return f"\x1b[38;2;{value.r};{value.g};{value.b}m"
    if resolved is ColorMode.ANSI256:
        return f"\x1b[38;5;{color_to_ansi256(value)}m"
    index = color_to_ansi16(value)
    if index < 8:
        return f"\x1b[{30 + index}m"
    return f"\x1b[{90 + (index - 8)}m"


__all__ = [
    "ANSI16_NAMES",
    "ANSI16_PALETTE",
    "ANSI256_PALETTE",
    "Color",
    "ColorMode",
    "palette_for_mode",
    "palette_index",
    "quantize_color",
    "quantize_tokens",
    "quantize_theme",
    "format_terminal_color",
]
