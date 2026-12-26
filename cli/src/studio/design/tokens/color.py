"""Colour value object, WCAG contrast helpers and terminal quantisation.

This module is dependency-free (Python standard library only).  It is the
lowest layer of :mod:`studio.design.tokens`: every other module deals in
:class:`Color` values or token names, never raw RGB tuples.

Capability tiers
----------------
``truecolor``
    Exact 24-bit sRGB.
``ansi256``
    xterm 6x6x6 cube + 24-step greyscale (indices 16..255); 0..15 are the
    terminal's theme-defined ANSI colours and are deliberately not used for
    quantisation targets.
``ansi16``
    The 16 standard terminal slots (xterm reference RGB used for distance).
``monochrome``
    No colour; callers keep meaning through bold/reverse/underline and glyphs.

Typical use::

    from studio.design.tokens import Color, ColorTier, quantize

    bg = Color.from_hex("#080c12")
    fg = Color.from_hex("#e8eef6")
    contrast_ratio(fg, bg)          # >= 12
    quantize(fg, ColorTier.ANSI256)
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, replace
from enum import Enum
from typing import Any, Mapping, Optional, Union

__all__ = [
    "ANSI16_NAMES",
    "ANSI16_RGB",
    "ANSI256_CUBE_LEVELS",
    "Color",
    "ColorTier",
    "contrast_ratio",
    "contrast_rating",
    "detect_color_tier",
    "ensure_contrast",
    "is_dark_color",
    "parse_color",
    "quantize",
    "relative_luminance",
    "to_ansi256",
    "to_ansi16",
]

# Standard xterm ANSI-16 reference RGB values.  Real terminals remap these per
# theme, so they are only used as distance targets and for documentation.
ANSI16_NAMES: tuple[str, ...] = (
    "black",
    "red",
    "green",
    "yellow",
    "blue",
    "magenta",
    "cyan",
    "white",
    "bright_black",
    "bright_red",
    "bright_green",
    "bright_yellow",
    "bright_blue",
    "bright_magenta",
    "bright_cyan",
    "bright_white",
)

ANSI16_RGB: tuple[tuple[int, int, int], ...] = (
    (0, 0, 0),
    (128, 0, 0),
    (0, 128, 0),
    (128, 128, 0),
    (0, 0, 128),
    (128, 0, 128),
    (0, 128, 128),
    (192, 192, 192),
    (128, 128, 128),
    (255, 0, 0),
    (0, 255, 0),
    (255, 255, 0),
    (0, 0, 255),
    (255, 0, 255),
    (0, 255, 255),
    (255, 255, 255),
)

ANSI256_CUBE_LEVELS: tuple[int, ...] = (0, 95, 135, 175, 215, 255)

_HEX_RE = re.compile(r"^#?([0-9a-fA-F]{3,4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")
_RGB_RE = re.compile(
    r"^rgba?\(\s*([0-9]+(?:\.[0-9]+)?)\s*[, ]\s*([0-9]+(?:\.[0-9]+)?)\s*[, ]\s*"
    r"([0-9]+(?:\.[0-9]+)?)(?:\s*[,/]\s*([0-9]*\.?[0-9]+%?))?\s*\)$",
    re.IGNORECASE,
)

_NAMED_COLORS: dict[str, str] = {
    "transparent": "#00000000",
    "black": "#000000",
    "silver": "#c0c0c0",
    "gray": "#808080",
    "grey": "#808080",
    "white": "#ffffff",
    "maroon": "#800000",
    "red": "#ff0000",
    "purple": "#800080",
    "fuchsia": "#ff00ff",
    "magenta": "#ff00ff",
    "green": "#008000",
    "lime": "#00ff00",
    "olive": "#808000",
    "yellow": "#ffff00",
    "navy": "#000080",
    "blue": "#0000ff",
    "teal": "#008080",
    "aqua": "#00ffff",
    "cyan": "#00ffff",
    "orange": "#ffa500",
}


def _clamp01(value: float) -> float:
    return 0.0 if value < 0.0 else 1.0 if value > 1.0 else float(value)


def _channel(value: float) -> int:
    return max(0, min(255, int(round(value))))


def _srgb_to_linear(channel: int) -> float:
    c = channel / 255.0
    if c <= 0.04045:
        return c / 12.92
    return ((c + 0.055) / 1.055) ** 2.4


@dataclass(frozen=True, slots=True)
class Color:
    """Immutable sRGB colour with optional alpha in ``[0, 1]``."""

    r: int
    g: int
    b: int
    a: float = 1.0

    def __post_init__(self) -> None:
        object.__setattr__(self, "r", _channel(self.r))
        object.__setattr__(self, "g", _channel(self.g))
        object.__setattr__(self, "b", _channel(self.b))
        object.__setattr__(self, "a", _clamp01(self.a))

    # -- constructors -----------------------------------------------------
    @classmethod
    def from_hex(cls, value: str) -> "Color":
        """Parse ``#rgb``, ``#rgba``, ``#rrggbb`` or ``#rrggbbaa``."""
        return parse_color(value)

    @classmethod
    def from_rgb(cls, r: int, g: int, b: int, a: float = 1.0) -> "Color":
        return cls(r, g, b, a)

    @classmethod
    def from_ansi16(cls, index: int) -> "Color":
        idx = int(index) % 16
        r, g, b = ANSI16_RGB[idx]
        return cls(r, g, b, 1.0)

    @classmethod
    def from_ansi256(cls, index: int) -> "Color":
        idx = int(index)
        if idx < 0 or idx > 255:
            raise ValueError(f"ANSI-256 index out of range: {index}")
        if idx < 16:
            return cls.from_ansi16(idx)
        if idx < 232:
            offset = idx - 16
            r = ANSI256_CUBE_LEVELS[offset // 36]
            g = ANSI256_CUBE_LEVELS[(offset // 6) % 6]
            b = ANSI256_CUBE_LEVELS[offset % 6]
            return cls(r, g, b, 1.0)
        level = 8 + (idx - 232) * 10
        return cls(level, level, level, 1.0)

    # -- derived values ---------------------------------------------------
    @property
    def rgb(self) -> tuple[int, int, int]:
        return (self.r, self.g, self.b)

    @property
    def rgba(self) -> tuple[int, int, int, float]:
        return (self.r, self.g, self.b, self.a)

    @property
    def is_transparent(self) -> bool:
        return self.a <= 0.0

    @property
    def is_opaque(self) -> bool:
        return self.a >= 1.0

    @property
    def hex_rgb(self) -> str:
        return f"#{self.r:02x}{self.g:02x}{self.b:02x}"

    @property
    def hex(self) -> str:
        """``#rrggbb`` when opaque, ``#rrggbbaa`` when translucent."""
        if self.is_opaque:
            return self.hex_rgb
        return f"{self.hex_rgb}{_channel(self.a * 255):02x}"

    @property
    def css(self) -> str:
        if self.is_opaque:
            return self.hex_rgb
        return f"rgba({self.r}, {self.g}, {self.b}, {self.a:g})"

    def css_with_alpha(self, alpha: Optional[float] = None) -> str:
        a = self.a if alpha is None else _clamp01(alpha)
        return self.hex_rgb if a >= 1.0 else f"rgba({self.r}, {self.g}, {self.b}, {a:g})"

    def with_alpha(self, alpha: float) -> "Color":
        return replace(self, a=_clamp01(alpha))

    def opaque(self, background: Optional["Color"] = None) -> "Color":
        """Composite over ``background``; defaults to opaque black."""
        return self.composite(background if background is not None else Color(0, 0, 0, 1.0))

    def composite(self, background: "Color") -> "Color":
        """Alpha-composite ``self`` over an opaque-like ``background``."""
        if self.is_opaque:
            return self
        if self.is_transparent:
            return background.with_alpha(1.0)
        bg = background.opaque() if not background.is_opaque else background
        a = self.a
        inv = 1.0 - a
        r = self.r * a + bg.r * inv
        g = self.g * a + bg.g * inv
        b = self.b * a + bg.b * inv
        return Color(_channel(r), _channel(g), _channel(b), 1.0)

    def mix(self, other: "Color", weight: float = 0.5) -> "Color":
        """Linear sRGB blend: ``weight=0`` is self, ``1`` is ``other``."""
        w = _clamp01(weight)
        inv = 1.0 - w
        return Color(
            _channel(self.r * inv + other.r * w),
            _channel(self.g * inv + other.g * w),
            _channel(self.b * inv + other.b * w),
            _clamp01(self.a * inv + other.a * w),
        )

    def lighten(self, amount: float) -> "Color":
        return self.mix(Color(255, 255, 255, self.a), amount)

    def darken(self, amount: float) -> "Color":
        return self.mix(Color(0, 0, 0, self.a), amount)

    def saturate(self, amount: float) -> "Color":
        """Nudge away from the grey axis by ``amount`` in ``[0, 1]``."""
        grey = 0.2126 * self.r + 0.7152 * self.g + 0.0722 * self.b
        k = 1.0 + _clamp01(amount)
        return Color(
            _channel(grey + (self.r - grey) * k),
            _channel(grey + (self.g - grey) * k),
            _channel(grey + (self.b - grey) * k),
            self.a,
        )

    # -- perceptual helpers ----------------------------------------------
    @property
    def relative_luminance(self) -> float:
        return relative_luminance(self)

    def contrast_ratio(self, other: "Color") -> float:
        return contrast_ratio(self, other)

    def distance_sq(self, other: "Color") -> float:
        """Squared Euclidean distance in composited sRGB (0..195075)."""
        a = self.opaque()
        b = other.opaque()
        return float((a.r - b.r) ** 2 + (a.g - b.g) ** 2 + (a.b - b.b) ** 2)

    def quantize(self, tier: "ColorTier", background: Optional["Color"] = None) -> "Color":
        return quantize(self, tier, background=background)

    def to_ansi256(self, background: Optional["Color"] = None) -> int:
        return to_ansi256(self, background)

    def to_ansi16(self, background: Optional["Color"] = None) -> int:
        return to_ansi16(self, background)

    def ansi(self, tier: "ColorTier", *, background: bool = False) -> str:
        """ANSI SGR colour sequence for ``tier`` (empty for monochrome)."""
        tier_value = ColorTier.parse(tier)
        resolved = self.opaque() if not self.is_opaque else self
        if tier_value is ColorTier.MONOCHROME:
            return ""
        if tier_value is ColorTier.TRUECOLOR:
            return f"\x1b[{48 if background else 38};2;{resolved.r};{resolved.g};{resolved.b}m"
        if tier_value is ColorTier.ANSI256:
            idx = resolved.to_ansi256()
            return f"\x1b[{48 if background else 38};5;{idx}m"
        idx = resolved.to_ansi16()
        # 30-37 / 90-97 foreground, 40-47 / 100-107 background.
        base = 40 if background else 30
        offset = base + idx if idx < 8 else base + 60 + (idx - 8)
        return f"\x1b[{offset}m"

    def __str__(self) -> str:  # pragma: no cover - display only
        return self.hex


def parse_color(value: Union[Color, str, tuple[int, int, int]]) -> Color:
    """Parse a colour from a ``Color``, CSS string or RGB triple."""
    if isinstance(value, Color):
        return value
    if isinstance(value, (tuple, list)):
        parts = tuple(value)
        if len(parts) == 3:
            return Color(int(parts[0]), int(parts[1]), int(parts[2]), 1.0)
        if len(parts) == 4:
            return Color(int(parts[0]), int(parts[1]), int(parts[2]), float(parts[3]))
        raise ValueError(f"Expected 3 or 4 colour components, got {len(parts)}")
    if not isinstance(value, str):
        raise TypeError(f"Cannot parse colour from {type(value).__name__}")
    text = value.strip().lower()
    if not text:
        raise ValueError("Empty colour string")
    if text in _NAMED_COLORS:
        text = _NAMED_COLORS[text]
    match = _RGB_RE.match(text)
    if match:
        r, g, b = (float(match.group(i)) for i in (1, 2, 3))
        alpha_text = match.group(4)
        if alpha_text is None:
            alpha = 1.0
        elif alpha_text.endswith("%"):
            alpha = float(alpha_text[:-1]) / 100.0
        else:
            alpha = float(alpha_text)
            alpha = alpha if alpha <= 1.0 else alpha / 255.0
        return Color(_channel(r), _channel(g), _channel(b), _clamp01(alpha))
    hex_match = _HEX_RE.match(text)
    if not hex_match:
        raise ValueError(f"Invalid colour literal: {value!r}")
    digits = hex_match.group(1)
    if len(digits) in (3, 4):
        r = int(digits[0] * 2, 16)
        g = int(digits[1] * 2, 16)
        b = int(digits[2] * 2, 16)
        a = int(digits[3] * 2, 16) / 255.0 if len(digits) == 4 else 1.0
    else:
        r = int(digits[0:2], 16)
        g = int(digits[2:4], 16)
        b = int(digits[4:6], 16)
        a = int(digits[6:8], 16) / 255.0 if len(digits) == 8 else 1.0
    return Color(r, g, b, a)


def relative_luminance(color: Color) -> float:
    """WCAG 2.1 relative luminance of the opaque-composited colour."""
    c = color.opaque() if not color.is_opaque else color
    r = _srgb_to_linear(c.r)
    g = _srgb_to_linear(c.g)
    b = _srgb_to_linear(c.b)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(foreground: Color, background: Color) -> float:
    """WCAG contrast ratio (1.0..21.0) between two colours."""
    fg = foreground.opaque(background if not foreground.is_opaque else None)
    bg = background.opaque() if not background.is_opaque else background
    l1 = relative_luminance(fg)
    l2 = relative_luminance(bg)
    lighter, darker = (l1, l2) if l1 >= l2 else (l2, l1)
    return (lighter + 0.05) / (darker + 0.05)


def contrast_rating(ratio: float) -> str:
    """Return ``AAA``/``AA``/``AA-large``/``fail`` for a contrast ratio."""
    if ratio >= 7.0:
        return "AAA"
    if ratio >= 4.5:
        return "AA"
    if ratio >= 3.0:
        return "AA-large"
    return "fail"


def ensure_contrast(
    foreground: Color,
    background: Color,
    minimum: float = 4.5,
    *,
    lighter: Optional[bool] = None,
) -> Color:
    """Return ``foreground`` or a lightened/darkened variant meeting ``minimum``.

    Used as a safety net for user-supplied plugin tokens; built-in palettes are
    validated to meet their targets without adjustment.
    """
    if contrast_ratio(foreground, background) >= minimum:
        return foreground
    towards_white = lighter if lighter is not None else relative_luminance(background) < 0.5
    candidate = foreground
    for step in range(1, 21):
        blend = step / 20.0
        adjusted = candidate.mix(Color(255, 255, 255, 1.0) if towards_white else Color(0, 0, 0, 1.0), blend * 0.85)
        if contrast_ratio(adjusted, background) >= minimum:
            return adjusted
    return Color(255, 255, 255, 1.0) if towards_white else Color(0, 0, 0, 1.0)


def is_dark_color(color: Color) -> bool:
    return relative_luminance(color) < 0.179


class ColorTier(str, Enum):
    """Terminal colour capability tier."""

    TRUECOLOR = "truecolor"
    ANSI256 = "ansi256"
    ANSI16 = "ansi16"
    MONOCHROME = "monochrome"

    @classmethod
    def parse(cls, value: Any) -> "ColorTier":
        if isinstance(value, cls):
            return value
        text = str(value or "").strip().lower()
        aliases = {
            "truecolor": cls.TRUECOLOR,
            "true": cls.TRUECOLOR,
            "24bit": cls.TRUECOLOR,
            "24-bit": cls.TRUECOLOR,
            "color": cls.TRUECOLOR,
            "ansi256": cls.ANSI256,
            "256": cls.ANSI256,
            "256color": cls.ANSI256,
            "8bit": cls.ANSI256,
            "ansi16": cls.ANSI16,
            "16": cls.ANSI16,
            "16color": cls.ANSI16,
            "ansi": cls.ANSI16,
            "basic": cls.ANSI16,
            "monochrome": cls.MONOCHROME,
            "mono": cls.MONOCHROME,
            "none": cls.MONOCHROME,
            "no": cls.MONOCHROME,
            "no-color": cls.MONOCHROME,
            "nocolor": cls.MONOCHROME,
        }
        if text in aliases:
            return aliases[text]
        raise ValueError(f"Unknown colour tier {value!r}; expected truecolor, ansi256, ansi16 or monochrome")

    @property
    def supports_color(self) -> bool:
        return self is not ColorTier.MONOCHROME

    @property
    def supports_alpha(self) -> bool:
        return self is ColorTier.TRUECOLOR

    @property
    def is_downgraded(self) -> bool:
        return self in (ColorTier.ANSI256, ColorTier.ANSI16, ColorTier.MONOCHROME)


def detect_color_tier(
    env: Optional[Mapping[str, str]] = None,
    *,
    is_tty: bool = True,
    force: Optional[Union[ColorTier, str]] = None,
) -> ColorTier:
    """Detect the best colour tier from environment variables.

    Order: explicit ``force``, ``NO_COLOR`` (monochrome), ``QWAN_COLOR`` /
    ``COLORTERM``, ``TERM`` suffixes, ``FORCE_COLOR``, then ``is_tty``.
    """
    if force is not None:
        return ColorTier.parse(force)
    source = os.environ if env is None else env
    if source.get("NO_COLOR") not in (None, ""):
        return ColorTier.MONOCHROME
    override = source.get("QWAN_COLOR") or source.get("QWAN_THEME_TIER")
    if override:
        try:
            return ColorTier.parse(override)
        except ValueError:
            pass
    if not is_tty:
        return ColorTier.MONOCHROME
    colorterm = (source.get("COLORTERM") or "").lower()
    term = (source.get("TERM") or "").lower()
    if "truecolor" in colorterm or "24bit" in colorterm or "direct" in term:
        return ColorTier.TRUECOLOR
    if "256" in term or colorterm == "8bit":
        return ColorTier.ANSI256
    if term in ("dumb", ""):
        return ColorTier.MONOCHROME
    force_color = source.get("FORCE_COLOR")
    if force_color not in (None, "", "0"):
        try:
            level = int(force_color)
        except ValueError:
            level = 1
        if level >= 3:
            return ColorTier.TRUECOLOR
        if level == 2:
            return ColorTier.ANSI256
        return ColorTier.ANSI16
    if term.startswith(("xterm", "screen", "tmux", "rxvt", "linux", "vt")):
        return ColorTier.ANSI16
    return ColorTier.ANSI16


def _nearest_ansi16(rgb: tuple[int, int, int]) -> int:
    best_idx = 0
    best_dist = None
    for idx, (r, g, b) in enumerate(ANSI16_RGB):
        dist = (rgb[0] - r) ** 2 + (rgb[1] - g) ** 2 + (rgb[2] - b) ** 2
        if best_dist is None or dist < best_dist:
            best_dist = dist
            best_idx = idx
    return best_idx


def to_ansi256(color: Color, background: Optional[Color] = None) -> int:
    """Nearest xterm-256 index in 16..255 (cube or greyscale)."""
    c = color.opaque(background) if not color.is_opaque else color
    rgb = c.rgb
    # Nearest 6x6x6 cube entry.
    cube_indices = []
    for value in rgb:
        nearest = min(range(6), key=lambda i: abs(ANSI256_CUBE_LEVELS[i] - value))
        cube_indices.append(nearest)
    cube_rgb = tuple(ANSI256_CUBE_LEVELS[i] for i in cube_indices)
    cube_dist = sum((rgb[i] - cube_rgb[i]) ** 2 for i in range(3))
    cube_index = 16 + 36 * cube_indices[0] + 6 * cube_indices[1] + cube_indices[2]
    # Nearest greyscale entry.
    grey_avg = (rgb[0] + rgb[1] + rgb[2]) / 3.0
    grey_step = max(0, min(23, int(round((grey_avg - 8) / 10.0))))
    grey_level = 8 + grey_step * 10
    grey_dist = sum((rgb[i] - grey_level) ** 2 for i in range(3))
    if grey_dist < cube_dist:
        return 232 + grey_step
    return cube_index


def to_ansi16(color: Color, background: Optional[Color] = None) -> int:
    """Nearest ANSI-16 index in 0..15 using the xterm reference RGBs."""
    c = color.opaque(background) if not color.is_opaque else color
    return _nearest_ansi16(c.rgb)


def quantize(
    color: Color,
    tier: Union[ColorTier, str],
    *,
    background: Optional[Color] = None,
) -> Color:
    """Snap a colour to the palette available in ``tier``."""
    tier_value = ColorTier.parse(tier)
    resolved = color.opaque(background) if not color.is_opaque else color
    if tier_value is ColorTier.TRUECOLOR:
        return resolved
    if tier_value is ColorTier.ANSI256:
        return Color.from_ansi256(resolved.to_ansi256())
    if tier_value is ColorTier.ANSI16:
        return Color.from_ansi16(resolved.to_ansi16())
    # Monochrome callers should use export.mono_color_for(); quantising keeps
    # an opaque grayscale-safe value by luminance.
    lum = _channel(relative_luminance(resolved) * 255.0)
    return Color(lum, lum, lum, 1.0)
