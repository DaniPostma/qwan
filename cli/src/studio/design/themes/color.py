"""Colour primitives, WCAG contrast math and XTerm palette tables.

Only the Python standard library is used.  :class:`Color` is an immutable sRGB
value with an optional alpha channel.  The module also owns the canonical
ANSI-16 and ANSI-256 palettes used by the fallback quantiser.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Sequence

__all__ = [
    "ANSI16_NAMES",
    "ANSI16_RGB",
    "ANSI16_PALETTE",
    "ANSI16_INDEX",
    "ANSI256_PALETTE",
    "Color",
    "ansi16_to_rgb",
    "ansi256_to_rgb",
    "ansi16_index",
    "nearest_ansi16",
    "nearest_ansi256",
    "parse_color",
    "contrast_ratio",
    "wcag_level",
]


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

ANSI16_INDEX: dict[str, int] = {}
for _index, _name in enumerate(ANSI16_NAMES):
    ANSI16_INDEX[_name] = _index
ANSI16_INDEX.update(
    {
        "grey": 8,
        "gray": 8,
        "dark_gray": 8,
        "dark_grey": 8,
        "bright-black": 8,
        "bright-red": 9,
        "bright-green": 10,
        "bright-yellow": 11,
        "bright-blue": 12,
        "bright-magenta": 13,
        "bright-cyan": 14,
        "bright-white": 15,
        "light_black": 8,
        "light_red": 9,
        "light_green": 10,
        "light_yellow": 11,
        "light_blue": 12,
        "light_magenta": 13,
        "light_cyan": 14,
        "light_white": 15,
    }
)
del _index, _name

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
_FUNC_RE = re.compile(r"^(rgba?|hsla?|color|ansi)\s*\((.+)\)$", re.IGNORECASE | re.DOTALL)


def _clamp_byte(value: float) -> int:
    if value <= 0:
        return 0
    if value >= 255:
        return 255
    return int(round(value))


def _clamp_alpha(value: float) -> float:
    if not math.isfinite(value):
        raise ValueError("colour alpha must be finite")
    return max(0.0, min(1.0, float(value)))


def _parse_alpha(token: str) -> float:
    text = token.strip()
    if text.endswith("%"):
        value = float(text[:-1]) / 100.0
    else:
        value = float(text)
        if value > 1.0:
            value /= 255.0
    return _clamp_alpha(value)


def _parse_component(token: str) -> int:
    text = token.strip()
    if text.endswith("%"):
        return _clamp_byte(float(text[:-1]) * 2.55)
    return _clamp_byte(float(text))


def _split_color_args(body: str) -> list[str]:
    normalized = body.replace("/", " ").replace(",", " ")
    return [part for part in normalized.split() if part]


def _hsl_to_rgb(hue: float, saturation: float, lightness: float) -> tuple[int, int, int]:
    hue = (hue % 360.0) / 360.0
    saturation = max(0.0, min(1.0, saturation))
    lightness = max(0.0, min(1.0, lightness))
    if saturation == 0.0:
        value = _clamp_byte(lightness * 255.0)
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

    q = (
        lightness * (1.0 + saturation)
        if lightness < 0.5
        else lightness + saturation - lightness * saturation
    )
    p = 2.0 * lightness - q
    return (
        _clamp_byte(channel(p, q, hue + 1.0 / 3.0) * 255.0),
        _clamp_byte(channel(p, q, hue) * 255.0),
        _clamp_byte(channel(p, q, hue - 1.0 / 3.0) * 255.0),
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
        object.__setattr__(self, "a", _clamp_alpha(float(self.a)))

    # ------------------------------------------------------------------
    # Construction / parsing
    # ------------------------------------------------------------------
    @classmethod
    def from_rgb(cls, r: int, g: int, b: int, a: float = 1.0) -> "Color":
        return cls(int(r), int(g), int(b), float(a))

    @classmethod
    def from_hex(cls, value: str) -> "Color":
        text = str(value).strip()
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
        return cls(int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16), alpha)

    @classmethod
    def parse(cls, value: "Color | str | Sequence[int] | Sequence[float]") -> "Color":
        """Parse a colour from a :class:`Color`, CSS-ish string or sequence."""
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
        match = _HEX_RE.match(raw)
        if match:
            return cls.from_hex(match.group(1))
        match = _FUNC_RE.match(raw)
        if not match:
            raise ValueError(f"invalid colour: {value!r}")
        kind = match.group(1).lower()
        args = _split_color_args(match.group(2))
        if kind in ("color", "ansi"):
            if len(args) != 1:
                raise ValueError(f"invalid palette colour: {value!r}")
            index = int(args[0])
            palette = ANSI256_PALETTE if kind == "color" else ANSI16_PALETTE
            if index < 0 or index >= len(palette):
                raise ValueError(f"palette index out of range: {index}")
            return palette[index]
        if kind in ("rgb", "rgba"):
            if len(args) not in (3, 4):
                raise ValueError(f"invalid rgb colour: {value!r}")
            r = _parse_component(args[0])
            g = _parse_component(args[1])
            b = _parse_component(args[2])
            a = _parse_alpha(args[3]) if len(args) == 4 else 1.0
            return cls(r, g, b, a)
        # hsla()
        if len(args) not in (3, 4):
            raise ValueError(f"invalid hsl colour: {value!r}")
        hue_text = args[0].lower()
        if hue_text.endswith("deg"):
            hue = float(hue_text[:-3])
        elif hue_text.endswith("turn"):
            hue = float(hue_text[:-4]) * 360.0
        elif hue_text.endswith("rad"):
            hue = math.degrees(float(hue_text[:-3]))
        else:
            hue = float(hue_text)
        saturation = float(args[1].rstrip("%")) / 100.0
        lightness = float(args[2].rstrip("%")) / 100.0
        r, g, b = _hsl_to_rgb(hue, saturation, lightness)
        a = _parse_alpha(args[3]) if len(args) == 4 else 1.0
        return cls(r, g, b, a)

    # ------------------------------------------------------------------
    # Accessors / serialisation
    # ------------------------------------------------------------------
    @property
    def rgb(self) -> tuple[int, int, int]:
        return self.r, self.g, self.b

    def to_rgb(self) -> tuple[int, int, int]:
        return self.r, self.g, self.b

    def to_tuple(self, include_alpha: bool = False) -> tuple[int, ...]:
        if include_alpha:
            return self.r, self.g, self.b, self.a
        return self.r, self.g, self.b

    def to_hex(self, include_alpha: bool = False) -> str:
        base = f"#{self.r:02x}{self.g:02x}{self.b:02x}"
        if include_alpha and self.a < 1.0:
            return f"{base}{_clamp_byte(self.a * 255.0):02x}"
        return base

    hex = to_hex

    def to_rgba_string(self, alpha: bool = True) -> str:
        if alpha and self.a < 1.0:
            return f"rgba({self.r}, {self.g}, {self.b}, {self.a:.3f})"
        return self.to_hex()

    def to_css(self, alpha: bool = True, force_rgba: bool = False) -> str:
        if force_rgba or (alpha and self.a < 1.0):
            return f"rgba({self.r}, {self.g}, {self.b}, {self.a:.3f})"
        return self.to_hex()

    def __str__(self) -> str:
        return self.to_css(alpha=True)

    def __repr__(self) -> str:
        return f"Color({self.r}, {self.g}, {self.b}, {self.a:.3f})"

    # ------------------------------------------------------------------
    # Colour operations
    # ------------------------------------------------------------------
    def with_alpha(self, alpha: float) -> "Color":
        return Color(self.r, self.g, self.b, _clamp_alpha(alpha))

    def flatten(self, background: "Color | str") -> "Color":
        """Composite this colour over ``background`` and return an opaque colour."""
        bg = Color.parse(background)
        if self.a >= 1.0:
            return self
        if bg.a < 1.0:
            bg = bg.flatten(Color(0, 0, 0, 1.0))
        alpha = self.a
        return Color(
            _clamp_byte(self.r * alpha + bg.r * (1.0 - alpha)),
            _clamp_byte(self.g * alpha + bg.g * (1.0 - alpha)),
            _clamp_byte(self.b * alpha + bg.b * (1.0 - alpha)),
            1.0,
        )

    composite = flatten

    def mix(self, other: "Color | str", weight: float = 0.5) -> "Color":
        other_color = Color.parse(other)
        w = max(0.0, min(1.0, float(weight)))
        return Color(
            _clamp_byte(self.r * (1.0 - w) + other_color.r * w),
            _clamp_byte(self.g * (1.0 - w) + other_color.g * w),
            _clamp_byte(self.b * (1.0 - w) + other_color.b * w),
            self.a * (1.0 - w) + other_color.a * w,
        )

    def lighten(self, amount: float) -> "Color":
        return self.mix(Color(255, 255, 255, self.a), amount)

    def darken(self, amount: float) -> "Color":
        return self.mix(Color(0, 0, 0, self.a), amount)

    # ------------------------------------------------------------------
    # Luminance / contrast
    # ------------------------------------------------------------------
    def relative_luminance(self) -> float:
        def linear(channel: int) -> float:
            value = channel / 255.0
            if value <= 0.04045:
                return value / 12.92
            return ((value + 0.055) / 1.055) ** 2.4

        return 0.2126 * linear(self.r) + 0.7152 * linear(self.g) + 0.0722 * linear(self.b)

    luminance = relative_luminance

    def contrast_ratio(self, other: "Color | str") -> float:
        other_color = Color.parse(other)
        fg = self.flatten(other_color) if self.a < 1.0 else self
        bg = other_color.flatten(fg) if other_color.a < 1.0 else other_color
        lighter = max(fg.relative_luminance(), bg.relative_luminance())
        darker = min(fg.relative_luminance(), bg.relative_luminance())
        return (lighter + 0.05) / (darker + 0.05)

    def wcag_level(self, *, large: bool = False) -> str:
        ratio = self.contrast_ratio(Color(0, 0, 0, 1.0))
        return wcag_level(ratio, large=large)

    def distance(self, other: "Color | str") -> float:
        """Deterministic perceptual-ish RGB distance between two opaque colours."""
        other_color = Color.parse(other)
        mean_r = (self.r + other_color.r) / 2.0
        dr = self.r - other_color.r
        dg = self.g - other_color.g
        db = self.b - other_color.b
        return math.sqrt(
            (2.0 + mean_r / 256.0) * dr * dr
            + 4.0 * dg * dg
            + (2.0 + (255.0 - mean_r) / 256.0) * db * db
        )


ANSI16_PALETTE: tuple[Color, ...] = tuple(
    Color(r, g, b, 1.0) for r, g, b in ANSI16_RGB
)


def _build_ansi256() -> tuple[Color, ...]:
    entries: list[Color] = list(ANSI16_PALETTE)
    levels = (0, 95, 135, 175, 215, 255)
    for r in levels:
        for g in levels:
            for b in levels:
                entries.append(Color(r, g, b, 1.0))
    for index in range(24):
        value = 8 + index * 10
        entries.append(Color(value, value, value, 1.0))
    return tuple(entries)


ANSI256_PALETTE: tuple[Color, ...] = _build_ansi256()


def ansi16_to_rgb(index: int) -> tuple[int, int, int]:
    if index < 0 or index >= len(ANSI16_RGB):
        raise IndexError(f"ANSI-16 index out of range: {index}")
    return ANSI16_RGB[index]


def ansi256_to_rgb(index: int) -> tuple[int, int, int]:
    if index < 0 or index >= len(ANSI256_PALETTE):
        raise IndexError(f"ANSI-256 index out of range: {index}")
    color = ANSI256_PALETTE[index]
    return color.r, color.g, color.b


def ansi16_index(value: int | str) -> int:
    """Resolve an ANSI-16 index/name; ``-1`` means terminal default."""
    if isinstance(value, bool):
        raise ValueError("boolean is not an ANSI-16 index")
    if isinstance(value, int):
        if value < -1 or value > 15:
            raise ValueError(f"ANSI-16 index out of range: {value}")
        return value
    text = str(value).strip().lower()
    if not text:
        raise ValueError("empty ANSI-16 name")
    if text in ("default", "none", "transparent", "-1"):
        return -1
    if text in ANSI16_INDEX:
        return ANSI16_INDEX[text]
    if text.isdigit():
        index = int(text)
        if index > 15:
            raise ValueError(f"ANSI-16 index out of range: {index}")
        return index
    raise ValueError(f"unknown ANSI-16 colour: {value!r}")


def nearest_ansi16(
    color: "Color | str",
    *,
    background: "Color | str | None" = None,
) -> int:
    """Return the nearest ANSI-16 palette index for ``color`` (0..15)."""
    value = Color.parse(color)
    if value.a < 1.0:
        value = value.flatten(background if background is not None else Color(0, 0, 0, 1.0))
    best_index = 0
    best_distance = float("inf")
    for index, candidate in enumerate(ANSI16_PALETTE):
        distance = value.distance(candidate)
        if distance < best_distance:
            best_distance = distance
            best_index = index
    return best_index


def nearest_ansi256(
    color: "Color | str",
    *,
    background: "Color | str | None" = None,
) -> int:
    """Return the nearest XTerm-256 palette index for ``color`` (0..255)."""
    value = Color.parse(color)
    if value.a < 1.0:
        value = value.flatten(background if background is not None else Color(0, 0, 0, 1.0))
    best_index = 0
    best_distance = float("inf")
    for index, candidate in enumerate(ANSI256_PALETTE):
        distance = value.distance(candidate)
        if distance < best_distance:
            best_distance = distance
            best_index = index
    return best_index


def parse_color(value: "Color | str | Sequence[int]") -> Color:
    """Convenience wrapper around :meth:`Color.parse`."""
    return Color.parse(value)


def contrast_ratio(
    foreground: "Color | str",
    background: "Color | str",
    *,
    canvas: "Color | str | None" = None,
) -> float:
    """WCAG contrast ratio with alpha colours flattened over ``canvas``."""
    fg = Color.parse(foreground)
    bg = Color.parse(background)
    base = Color.parse(canvas) if canvas is not None else Color(0, 0, 0, 1.0)
    if bg.a < 1.0:
        bg = bg.flatten(base)
    if fg.a < 1.0:
        fg = fg.flatten(bg)
    lighter = max(fg.relative_luminance(), bg.relative_luminance())
    darker = min(fg.relative_luminance(), bg.relative_luminance())
    return (lighter + 0.05) / (darker + 0.05)


def wcag_level(ratio: float, *, large: bool = False) -> str:
    """Return a short WCAG conformance label for a contrast ratio."""
    if ratio >= 7.0:
        return "AAA"
    if ratio >= 4.5 or (large and ratio >= 3.0):
        return "AA"
    return "Fail"
