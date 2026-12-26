"""Color primitives for the QWAN CLI theme system.

Only the Python standard library is used.  Colours are represented as sRGB
``Color`` objects with an optional alpha channel.  The module also provides
WCAG 2.x relative-luminance / contrast-ratio math and deterministic XTerm 256
and ANSI 16 colour tables used for terminal fallbacks.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from enum import Enum
from typing import Mapping, Sequence, Tuple


class ColorMode(str, Enum):
    """Output colour capability of the terminal / renderer."""

    TRUE_COLOR = "truecolor"
    ANSI256 = "256"
    ANSI16 = "16"

    @classmethod
    def parse(cls, value: "ColorMode | str | None") -> "ColorMode":
        if isinstance(value, cls):
            return value
        if value is None:
            return cls.TRUE_COLOR
        text = str(value).strip().lower().replace("_", "-").replace(" ", "")
        aliases = {
            "truecolor": cls.TRUE_COLOR,
            "true-color": cls.TRUE_COLOR,
            "24bit": cls.TRUE_COLOR,
            "24-bit": cls.TRUE_COLOR,
            "24": cls.TRUE_COLOR,
            "rgb": cls.TRUE_COLOR,
            "full": cls.TRUE_COLOR,
            "ansi": cls.TRUE_COLOR,
            "256": cls.ANSI256,
            "ansi256": cls.ANSI256,
            "ansi-256": cls.ANSI256,
            "8bit": cls.ANSI256,
            "8-bit": cls.ANSI256,
            "xterm256": cls.ANSI256,
            "xterm-256": cls.ANSI256,
            "16": cls.ANSI16,
            "ansi16": cls.ANSI16,
            "ansi-16": cls.ANSI16,
            "4bit": cls.ANSI16,
            "4-bit": cls.ANSI16,
            "basic": cls.ANSI16,
            "tty": cls.ANSI16,
            "dumb": cls.ANSI16,
        }
        if text in aliases:
            return aliases[text]
        raise ValueError(f"unknown colour mode: {value!r}")

    @property
    def is_truecolor(self) -> bool:
        return self is ColorMode.TRUE_COLOR

    @property
    def is_256(self) -> bool:
        return self is ColorMode.ANSI256

    @property
    def is_16(self) -> bool:
        return self is ColorMode.ANSI16


_NAMED_COLORS: dict[str, str] = {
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
    "pink": "#ffc0cb",
    "brown": "#a52a2a",
    "gold": "#ffd700",
    "indigo": "#4b0082",
    "violet": "#ee82ee",
    "transparent": "#00000000",
    "none": "#00000000",
}

_HEX_RE = re.compile(r"^#?([0-9a-fA-F]{3,8})$")
_FUNC_RE = re.compile(
    r"^(rgba?|hsla?)\s*\((.+)\)$", re.IGNORECASE | re.DOTALL
)


def _clamp_int(value: float) -> int:
    if value < 0:
        return 0
    if value > 255:
        return 255
    return int(round(value))


def _parse_alpha(token: str) -> float:
    token = token.strip()
    if token.endswith("%"):
        value = float(token[:-1]) / 100.0
    else:
        value = float(token)
        if value > 1.0:
            value /= 255.0
    if not math.isfinite(value):
        raise ValueError(f"invalid alpha: {token!r}")
    return max(0.0, min(1.0, value))


def _parse_rgb_component(token: str) -> int:
    token = token.strip()
    if token.endswith("%"):
        return _clamp_int(float(token[:-1]) * 2.55)
    return _clamp_int(float(token))


def _hsl_to_rgb(hue: float, sat: float, light: float) -> Tuple[int, int, int]:
    hue = (hue % 360.0) / 360.0
    sat = max(0.0, min(1.0, sat))
    light = max(0.0, min(1.0, light))
    if sat == 0.0:
        value = _clamp_int(light * 255.0)
        return value, value, value

    def channel(p: float, q: float, t: float) -> float:
        t = t % 1.0
        if t < 1.0 / 6.0:
            return p + (q - p) * 6.0 * t
        if t < 0.5:
            return q
        if t < 2.0 / 3.0:
            return p + (q - p) * (2.0 / 3.0 - t) * 6.0
        return p

    q = light * (1.0 + sat) if light < 0.5 else light + sat - light * sat
    p = 2.0 * light - q
    return (
        _clamp_int(channel(p, q, hue + 1.0 / 3.0) * 255.0),
        _clamp_int(channel(p, q, hue) * 255.0),
        _clamp_int(channel(p, q, hue - 1.0 / 3.0) * 255.0),
    )


@dataclass(frozen=True)
class Color:
    """An immutable sRGB colour with alpha in ``[0, 1]``."""

    r: int
    g: int
    b: int
    a: float = 1.0

    def __post_init__(self) -> None:
        for channel in (self.r, self.g, self.b):
            if not isinstance(channel, int) or isinstance(channel, bool):
                raise TypeError("colour channels must be integers")
            if channel < 0 or channel > 255:
                raise ValueError(f"colour channel out of range: {channel}")
        if not isinstance(self.a, (int, float)) or isinstance(self.a, bool):
            raise TypeError("colour alpha must be numeric")
        alpha = float(self.a)
        if not math.isfinite(alpha):
            raise ValueError("colour alpha must be finite")
        object.__setattr__(self, "a", max(0.0, min(1.0, alpha)))

    # ------------------------------------------------------------------
    # Parsing / construction
    # ------------------------------------------------------------------
    @classmethod
    def from_rgb(cls, r: int, g: int, b: int, a: float = 1.0) -> "Color":
        return cls(int(r), int(g), int(b), float(a))

    @classmethod
    def from_hex(cls, value: str) -> "Color":
        text = value.strip()
        if text.startswith("#"):
            text = text[1:]
        if not re.fullmatch(r"[0-9a-fA-F]+", text or ""):
            raise ValueError(f"invalid hex colour: {value!r}")
        if len(text) == 3:
            text = "".join(ch * 2 for ch in text)
            alpha = 1.0
        elif len(text) == 4:
            text = "".join(ch * 2 for ch in text)
            alpha = int(text[6:8], 16) / 255.0
            text = text[:6]
        elif len(text) == 6:
            alpha = 1.0
        elif len(text) == 8:
            alpha = int(text[6:8], 16) / 255.0
            text = text[:6]
        else:
            raise ValueError(f"invalid hex colour: {value!r}")
        return cls(
            int(text[0:2], 16),
            int(text[2:4], 16),
            int(text[4:6], 16),
            alpha,
        )

    @classmethod
    def parse(cls, value: "Color | str | Sequence[int]") -> "Color":
        """Parse a colour from a ``Color``, CSS-ish string or RGB tuple."""
        if isinstance(value, cls):
            return value
        if isinstance(value, (tuple, list)):
            if len(value) == 3:
                return cls(int(value[0]), int(value[1]), int(value[2]), 1.0)
            if len(value) == 4:
                alpha = float(value[3])
                if alpha > 1.0:
                    alpha /= 255.0
                return cls(int(value[0]), int(value[1]), int(value[2]), alpha)
            raise ValueError(f"invalid colour tuple: {value!r}")
        if not isinstance(value, str):
            raise TypeError(f"cannot parse colour from {type(value).__name__}")
        raw = value.strip()
        if not raw:
            raise ValueError("empty colour string")
        lowered = raw.lower()
        if lowered in _NAMED_COLORS:
            return cls.from_hex(_NAMED_COLORS[lowered])
        if raw.startswith("#"):
            return cls.from_hex(raw)
        match = _FUNC_RE.match(raw)
        if match:
            func = match.group(1).lower()
            body = match.group(2).strip()
            if "/" in body:
                body, alpha_part = body.split("/", 1)
                parts = [p for p in re.split(r"[\s,]+", body.strip()) if p]
                parts.append(alpha_part.strip())
            else:
                parts = [p for p in re.split(r"[\s,]+", body) if p]
            if func.startswith("rgb"):
                if len(parts) not in (3, 4):
                    raise ValueError(f"invalid rgb colour: {value!r}")
                r = _parse_rgb_component(parts[0])
                g = _parse_rgb_component(parts[1])
                b = _parse_rgb_component(parts[2])
                alpha = _parse_alpha(parts[3]) if len(parts) == 4 else 1.0
                return cls(r, g, b, alpha)
            if len(parts) not in (3, 4):
                raise ValueError(f"invalid hsl colour: {value!r}")
            hue_token = parts[0]
            if hue_token.lower().endswith("deg"):
                hue_token = hue_token[:-3]
            hue = float(hue_token)
            sat = float(parts[1].rstrip("%")) / 100.0
            light = float(parts[2].rstrip("%")) / 100.0
            alpha = _parse_alpha(parts[3]) if len(parts) == 4 else 1.0
            r, g, b = _hsl_to_rgb(hue, sat, light)
            return cls(r, g, b, alpha)
        # Bare hex without leading '#'.
        if _HEX_RE.fullmatch(raw):
            return cls.from_hex(raw)
        raise ValueError(f"unrecognised colour: {value!r}")

    # ------------------------------------------------------------------
    # Conversion / formatting
    # ------------------------------------------------------------------
    def to_rgb(self) -> Tuple[int, int, int]:
        return (self.r, self.g, self.b)

    def to_rgba(self) -> Tuple[int, int, int, int]:
        return (self.r, self.g, self.b, _clamp_int(self.a * 255.0))

    def to_hex(self, include_alpha: bool = False, uppercase: bool = False) -> str:
        base = f"#{self.r:02x}{self.g:02x}{self.b:02x}"
        if include_alpha:
            base += f"{_clamp_int(self.a * 255.0):02x}"
        return base.upper() if uppercase else base

    def to_rgb_string(self) -> str:
        return f"rgb({self.r}, {self.g}, {self.b})"

    def to_rgba_string(self) -> str:
        alpha = f"{self.a:.3f}".rstrip("0").rstrip(".")
        if alpha in ("", "1"):
            if self.a >= 1.0:
                return self.to_rgb_string()
            alpha = "0"
        return f"rgba({self.r}, {self.g}, {self.b}, {alpha})"

    def to_css(self, alpha: bool = True) -> str:
        """Return a CSS colour string (rgba when translucent)."""
        if alpha and self.a < 1.0:
            return self.to_rgba_string()
        return self.to_hex()

    def with_alpha(self, alpha: float) -> "Color":
        return Color(self.r, self.g, self.b, alpha)

    # ------------------------------------------------------------------
    # Colour maths
    # ------------------------------------------------------------------
    def flatten(self, background: "Color | str") -> "Color":
        """Composite this (possibly translucent) colour over an opaque bg."""
        bg = Color.parse(background)
        if bg.a < 1.0:
            bg = bg.flatten(Color(0, 0, 0, 1.0))
        if self.a >= 1.0:
            return Color(self.r, self.g, self.b, 1.0)
        if self.a <= 0.0:
            return Color(bg.r, bg.g, bg.b, 1.0)
        alpha = self.a
        inv = 1.0 - alpha
        return Color(
            _clamp_int(self.r * alpha + bg.r * inv),
            _clamp_int(self.g * alpha + bg.g * inv),
            _clamp_int(self.b * alpha + bg.b * inv),
            1.0,
        )

    def mix(self, other: "Color | str", weight: float = 0.5) -> "Color":
        """Blend towards ``other``; weight 0 = self, 1 = other."""
        other_color = Color.parse(other)
        weight = max(0.0, min(1.0, float(weight)))
        inv = 1.0 - weight
        return Color(
            _clamp_int(self.r * inv + other_color.r * weight),
            _clamp_int(self.g * inv + other_color.g * weight),
            _clamp_int(self.b * inv + other_color.b * weight),
            self.a * inv + other_color.a * weight,
        )

    def lighten(self, amount: float) -> "Color":
        return self.mix(Color(255, 255, 255, self.a), amount)

    def darken(self, amount: float) -> "Color":
        return self.mix(Color(0, 0, 0, self.a), amount)

    def _linear_channels(self) -> Tuple[float, float, float]:
        def linear(channel: int) -> float:
            srgb = channel / 255.0
            if srgb <= 0.04045:
                return srgb / 12.92
            return ((srgb + 0.055) / 1.055) ** 2.4

        return (linear(self.r), linear(self.g), linear(self.b))

    def relative_luminance(self) -> float:
        """WCAG relative luminance in ``[0, 1]``."""
        r, g, b = self._linear_channels()
        return 0.2126 * r + 0.7152 * g + 0.0722 * b

    def contrast_ratio(self, other: "Color | str") -> float:
        """WCAG 2.x contrast ratio between this colour and ``other``."""
        other_color = Color.parse(other)
        lum_a = self.relative_luminance()
        lum_b = other_color.relative_luminance()
        lighter = max(lum_a, lum_b)
        darker = min(lum_a, lum_b)
        return (lighter + 0.05) / (darker + 0.05)

    def distance(self, other: "Color | str") -> float:
        """Perceptual-ish (redmean weighted) squared distance."""
        other_color = Color.parse(other)
        mean_r = (self.r + other_color.r) / 2.0
        dr = self.r - other_color.r
        dg = self.g - other_color.g
        db = self.b - other_color.b
        return (
            (2.0 + mean_r / 256.0) * dr * dr
            + 4.0 * dg * dg
            + (2.0 + (255.0 - mean_r) / 256.0) * db * db
        )

    def __str__(self) -> str:
        return self.to_css(alpha=True)


# ----------------------------------------------------------------------
# XTerm / ANSI palettes and quantisation
# ----------------------------------------------------------------------

ANSI16_NAMES: Tuple[str, ...] = (
    "black",
    "maroon",
    "green",
    "olive",
    "navy",
    "purple",
    "teal",
    "silver",
    "gray",
    "red",
    "lime",
    "yellow",
    "blue",
    "fuchsia",
    "aqua",
    "white",
)

_ANSI16_HEX: Tuple[str, ...] = (
    "#000000",
    "#800000",
    "#008000",
    "#808000",
    "#000080",
    "#800080",
    "#008080",
    "#c0c0c0",
    "#808080",
    "#ff0000",
    "#00ff00",
    "#ffff00",
    "#0000ff",
    "#ff00ff",
    "#00ffff",
    "#ffffff",
)

ANSI16_PALETTE: Tuple[Color, ...] = tuple(Color.from_hex(h) for h in _ANSI16_HEX)

_CUBE_LEVELS: Tuple[int, ...] = (0, 95, 135, 175, 215, 255)


def _build_ansi256_palette() -> Tuple[Color, ...]:
    colors: list[Color] = list(ANSI16_PALETTE)
    for r in _CUBE_LEVELS:
        for g in _CUBE_LEVELS:
            for b in _CUBE_LEVELS:
                colors.append(Color(r, g, b))
    for index in range(24):
        level = 8 + index * 10
        colors.append(Color(level, level, level))
    return tuple(colors)


ANSI256_PALETTE: Tuple[Color, ...] = _build_ansi256_palette()


def nearest_ansi256(
    color: "Color | str", palette: Sequence[Color] = ANSI256_PALETTE
) -> int:
    """Return the nearest XTerm 256 palette index (0..255)."""
    target = Color.parse(color)
    best_index = 0
    best_distance = float("inf")
    for index, candidate in enumerate(palette):
        distance = target.distance(candidate)
        if distance < best_distance:
            best_distance = distance
            best_index = index
    return best_index


def nearest_ansi16(
    color: "Color | str", palette: Sequence[Color] = ANSI16_PALETTE
) -> int:
    """Return the nearest ANSI 16 palette index (0..15)."""
    target = Color.parse(color)
    best_index = 0
    best_distance = float("inf")
    for index, candidate in enumerate(palette):
        distance = target.distance(candidate)
        if distance < best_distance:
            best_distance = distance
            best_index = index
    return best_index


def color_to_ansi256(color: "Color | str") -> int:
    """Alias for :func:`nearest_ansi256`."""
    return nearest_ansi256(color)


def color_to_ansi16(color: "Color | str") -> int:
    """Alias for :func:`nearest_ansi16`."""
    return nearest_ansi16(color)


def ansi256_to_rgb(index: int) -> Color:
    if index < 0 or index > 255:
        raise ValueError(f"ANSI 256 index out of range: {index}")
    return ANSI256_PALETTE[index]


def ansi16_to_rgb(index: int) -> Color:
    if index < 0 or index > 15:
        raise ValueError(f"ANSI 16 index out of range: {index}")
    return ANSI16_PALETTE[index]


def quantize_color(
    color: "Color | str",
    mode: "ColorMode | str",
    background: "Color | str | None" = None,
) -> Color:
    """Quantise a colour to the requested output capability.

    For truecolor with a background the alpha channel is flattened, otherwise
    the original translucent colour is retained.  Fallback modes always return
    an opaque colour from the corresponding palette.  ``background`` is used
    to flatten alpha before quantisation; if omitted, alpha is composited over
    black.
    """
    resolved_mode = ColorMode.parse(mode)
    value = Color.parse(color)
    if resolved_mode is ColorMode.TRUE_COLOR:
        if background is not None and value.a < 1.0:
            return value.flatten(background)
        return value
    if value.a < 1.0:
        value = value.flatten(background if background is not None else Color(0, 0, 0, 1.0))
    if resolved_mode is ColorMode.ANSI256:
        return ANSI256_PALETTE[nearest_ansi256(value)]
    return ANSI16_PALETTE[nearest_ansi16(value)]


__all__ = [
    "Color",
    "ColorMode",
    "ANSI16_NAMES",
    "ANSI16_PALETTE",
    "ANSI256_PALETTE",
    "nearest_ansi256",
    "nearest_ansi16",
    "color_to_ansi256",
    "color_to_ansi16",
    "ansi256_to_rgb",
    "ansi16_to_rgb",
    "quantize_color",
]
