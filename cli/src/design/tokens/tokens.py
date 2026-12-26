"""Core design tokens for the QWAN command-line interface.

This module is the dependency-free source of truth for the token system.  It
owns the immutable :class:`Color` value object (hex/RGBA parsing, alpha
compositing, WCAG contrast, ANSI-256/ANSI-16 quantisation), the theme, colour
capability, semantic-token, density, easing, layer, and border enums, and the
gradient definitions.  No project module in ``cli/src`` should hard-code a
colour or glyph; import values from :mod:`design.tokens`.

Every value here is plain Python (standard library only).  Textual/Rich are
consumers, never imports of this module.

Typical use::

    from design.tokens import Color, ThemeName, ColorTier, parse_color
    from design.tokens import GRADIENTS, detect_color_tier, sample_gradient

    bg = parse_color("#080c12")
    fg = Color.from_hex("#e8eef6")
    assert fg.contrast_ratio(bg) >= 4.5
    tier = detect_color_tier()
    mid = sample_gradient("aurora", 0.5)
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
from typing import Iterable, Iterator, Optional, Sequence, Union

__all__ = [
    "ANSI16_NAMES",
    "ANSI16_RGB",
    "Color",
    "ColorTier",
    "Density",
    "EasingName",
    "Gradient",
    "GradientDirection",
    "GradientStop",
    "GRADIENTS",
    "GRADIENT_NAMES",
    "Layer",
    "SemanticToken",
    "ThemeName",
    "BORDER_ALIASES",
    "BorderStyle",
    "border_style",
    "detect_color_tier",
    "get_gradient",
    "is_hex_color",
    "iter_semantic_tokens",
    "parse_color",
    "sample_gradient",
    "semantic_token",
    "theme_name",
    "theme_name_from_env",
]


# ---------------------------------------------------------------------------
# ANSI-16 reference palette (standard xterm ordering)
# ---------------------------------------------------------------------------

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

_ANSI256_LEVELS: tuple[int, ...] = (0, 95, 135, 175, 215, 255)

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
    "transparent": "#00000000",
}

_HEX_RE = re.compile(r"^#?[0-9a-fA-F]{3,4}([0-9a-fA-F]{2}){0,2}$")
_RGB_RE = re.compile(
    r"^rgba?\(\s*([0-9]+(?:\.[0-9]+)?)\s*[, ]\s*([0-9]+(?:\.[0-9]+)?)\s*[, ]\s*"
    r"([0-9]+(?:\.[0-9]+)?)(?:\s*[,/]\s*([0-9]*\.?[0-9]+%?))?\s*\)$",
    re.IGNORECASE,
)


def _srgb_to_linear(channel: int) -> float:
    value = channel / 255.0
    if value <= 0.04045:
        return value / 12.92
    return ((value + 0.055) / 1.055) ** 2.4


def _clamp01(value: float) -> float:
    return 0.0 if value < 0.0 else 1.0 if value > 1.0 else value


def _clamp_channel(value: float) -> int:
    return max(0, min(255, int(round(value))))


# ---------------------------------------------------------------------------
# Color value object
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Color:
    """An immutable sRGB colour with an optional alpha channel in ``[0, 1]``.

    Instances are hashable and can be used as dictionary keys or cached.
    Alpha is composited explicitly over a background with :meth:`composite`;
    terminal output should resolve translucent semantic roles over an opaque
    surface before emitting a colour code.
    """

    r: int
    g: int
    b: int
    a: float = 1.0

    def __post_init__(self) -> None:
        for name, value in (("r", self.r), ("g", self.g), ("b", self.b)):
            if isinstance(value, bool) or not isinstance(value, int):
                raise TypeError(f"Color channel {name!r} must be int, got {type(value).__name__}")
            if not 0 <= value <= 255:
                raise ValueError(f"Color channel {name!r} must be in 0..255, got {value}")
        if isinstance(self.a, bool) or not isinstance(self.a, (int, float)):
            raise TypeError("Color alpha must be a float in 0.0..1.0")
        alpha = float(self.a)
        if not 0.0 <= alpha <= 1.0:
            raise ValueError(f"Color alpha must be in 0.0..1.0, got {alpha}")
        object.__setattr__(self, "a", alpha)

    # -- constructors -------------------------------------------------------

    @classmethod
    def from_hex(cls, value: str) -> "Color":
        """Parse ``#rgb``, ``#rgba``, ``#rrggbb`` or ``#rrggbbaa``."""
        if not isinstance(value, str):
            raise TypeError("from_hex expects a string")
        raw = value.strip()
        if raw.startswith("#"):
            raw = raw[1:]
        if len(raw) in (3, 4):
            raw = "".join(ch * 2 for ch in raw)
        if len(raw) not in (6, 8) or any(ch not in "0123456789abcdefABCDEF" for ch in raw):
            raise ValueError(f"Invalid hex colour: {value!r}")
        r = int(raw[0:2], 16)
        g = int(raw[2:4], 16)
        b = int(raw[4:6], 16)
        a = int(raw[6:8], 16) / 255.0 if len(raw) == 8 else 1.0
        return cls(r, g, b, a)

    @classmethod
    def from_rgb(cls, r: int, g: int, b: int, a: float = 1.0) -> "Color":
        return cls(int(r), int(g), int(b), float(a))

    from_rgba = from_rgb

    @classmethod
    def from_ansi16(cls, index: int) -> "Color":
        if not isinstance(index, int) or not 0 <= index <= 15:
            raise ValueError(f"ANSI-16 index must be 0..15, got {index!r}")
        r, g, b = ANSI16_RGB[index]
        return cls(r, g, b, 1.0)

    @classmethod
    def from_ansi256(cls, index: int) -> "Color":
        if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index <= 255:
            raise ValueError(f"ANSI-256 index must be 0..255, got {index!r}")
        if index < 16:
            return cls.from_ansi16(index)
        if index < 232:
            n = index - 16
            r = _ANSI256_LEVELS[n // 36]
            g = _ANSI256_LEVELS[(n // 6) % 6]
            b = _ANSI256_LEVELS[n % 6]
            return cls(r, g, b, 1.0)
        gray = 8 + (index - 232) * 10
        return cls(gray, gray, gray, 1.0)

    # -- representation -----------------------------------------------------

    @property
    def hex_rgb(self) -> str:
        """Opaque ``#rrggbb`` representation, ignoring alpha."""
        return f"#{self.r:02x}{self.g:02x}{self.b:02x}"

    @property
    def hex(self) -> str:
        """``#rrggbb`` when opaque, ``#rrggbbaa`` otherwise."""
        if self.a >= 1.0 - 1e-9:
            return self.hex_rgb
        return f"{self.hex_rgb}{_clamp_channel(self.a * 255.0):02x}"

    @property
    def is_opaque(self) -> bool:
        return self.a >= 1.0 - 1e-9

    @property
    def is_transparent(self) -> bool:
        return self.a <= 1e-9

    @property
    def rgb_tuple(self) -> tuple[int, int, int]:
        return (self.r, self.g, self.b)

    @property
    def rgba_tuple(self) -> tuple[int, int, int, float]:
        return (self.r, self.g, self.b, self.a)

    def to_rgb_string(self) -> str:
        return f"rgb({self.r}, {self.g}, {self.b})"

    def to_rgba_string(self) -> str:
        return f"rgba({self.r}, {self.g}, {self.b}, {self.a:.3f})"

    def css(self, background: Optional["Color"] = None) -> str:
        """CSS-safe colour (composited to hex when a background is given)."""
        if background is not None and not self.is_opaque:
            return self.composite(background).hex_rgb
        return self.hex

    def __str__(self) -> str:
        return self.hex

    # -- colour maths -------------------------------------------------------

    def with_alpha(self, alpha: float) -> "Color":
        return Color(self.r, self.g, self.b, alpha)

    def composite(self, background: "Color") -> "Color":
        """Alpha-composite ``self`` over ``background`` (source-over)."""
        if self.a >= 1.0 - 1e-9:
            return Color(self.r, self.g, self.b, 1.0)
        if self.a <= 1e-9:
            if background.a >= 1.0 - 1e-9:
                return Color(background.r, background.g, background.b, 1.0)
            return Color(background.r, background.g, background.b, 1.0)
        ba = background.a
        out_a = self.a + ba * (1.0 - self.a)
        if out_a <= 1e-9:
            return Color(0, 0, 0, 0.0)
        r = (self.r * self.a + background.r * ba * (1.0 - self.a)) / out_a
        g = (self.g * self.a + background.g * ba * (1.0 - self.a)) / out_a
        b = (self.b * self.a + background.b * ba * (1.0 - self.a)) / out_a
        return Color(_clamp_channel(r), _clamp_channel(g), _clamp_channel(b), _clamp01(out_a))

    def opaque(self, background: "Color") -> "Color":
        """Return an opaque version of this colour over ``background``."""
        if self.is_opaque and background.is_opaque:
            return self
        return self.composite(background)

    def mix(self, other: "Color", t: float) -> "Color":
        """Linear sRGB interpolation (``t=0`` -> self, ``t=1`` -> other)."""
        t = _clamp01(float(t))
        return Color(
            _clamp_channel(self.r + (other.r - self.r) * t),
            _clamp_channel(self.g + (other.g - self.g) * t),
            _clamp_channel(self.b + (other.b - self.b) * t),
            _clamp01(self.a + (other.a - self.a) * t),
        )

    def lighten(self, amount: float) -> "Color":
        return self.mix(Color(255, 255, 255, self.a), amount)

    def darken(self, amount: float) -> "Color":
        return self.mix(Color(0, 0, 0, self.a), amount)

    def luminance(self) -> float:
        """WCAG 2.x relative luminance of the colour (alpha ignored)."""
        return (
            0.2126 * _srgb_to_linear(self.r)
            + 0.7152 * _srgb_to_linear(self.g)
            + 0.0722 * _srgb_to_linear(self.b)
        )

    def contrast_ratio(self, other: "Color") -> float:
        """WCAG contrast ratio between ``self`` and ``other`` (1.0..21.0)."""
        fg = self
        bg = other
        if not fg.is_opaque:
            fg = fg.composite(bg if bg.is_opaque else Color(255, 255, 255, 1.0))
        if not bg.is_opaque:
            bg = bg.composite(Color(255, 255, 255, 1.0))
        l1 = fg.luminance()
        l2 = bg.luminance()
        lighter, darker = (l1, l2) if l1 >= l2 else (l2, l1)
        return (lighter + 0.05) / (darker + 0.05)

    # -- terminal quantisation ---------------------------------------------

    def _resolved(self, background: Optional["Color"]) -> "Color":
        if self.is_opaque:
            return self
        return self.composite(background if background is not None else Color(0, 0, 0, 1.0))

    def to_ansi256(self, background: Optional["Color"] = None) -> int:
        """Nearest xterm-256 index (16..255) using cube + grey ramp."""
        color = self._resolved(background)
        r, g, b = color.r, color.g, color.b
        ri = min(range(6), key=lambda i: abs(_ANSI256_LEVELS[i] - r))
        gi = min(range(6), key=lambda i: abs(_ANSI256_LEVELS[i] - g))
        bi = min(range(6), key=lambda i: abs(_ANSI256_LEVELS[i] - b))
        cube_index = 16 + 36 * ri + 6 * gi + bi
        cube = Color.from_ansi256(cube_index)
        gray_avg = (r + g + b) / 3.0
        if gray_avg <= 8.0:
            gray_index = 232
        elif gray_avg >= 238.0:
            gray_index = 255
        else:
            gray_index = 232 + int(round((gray_avg - 8.0) / 10.0))
        gray_index = max(232, min(255, gray_index))
        gray = Color.from_ansi256(gray_index)

        def dist(a: Color) -> int:
            return (
                2 * (a.r - r) ** 2 + 4 * (a.g - g) ** 2 + 3 * (a.b - b) ** 2
            )

        return gray_index if dist(gray) < dist(cube) else cube_index

    def to_ansi16(self, background: Optional["Color"] = None) -> int:
        """Nearest ANSI-16 palette index (0..15)."""
        color = self._resolved(background)

        def dist(rgb: tuple[int, int, int]) -> int:
            return (
                2 * (rgb[0] - color.r) ** 2
                + 4 * (rgb[1] - color.g) ** 2
                + 3 * (rgb[2] - color.b) ** 2
            )

        return min(range(16), key=lambda i: dist(ANSI16_RGB[i]))

    def to_ansi16_name(self, background: Optional["Color"] = None) -> str:
        return ANSI16_NAMES[self.to_ansi16(background)]


def is_hex_color(value: object) -> bool:
    """True when ``value`` is a valid 3/4/6/8-digit hex colour string."""
    if not isinstance(value, str):
        return False
    raw = value.strip()
    if raw.startswith("#"):
        raw = raw[1:]
    return len(raw) in (3, 4, 6, 8) and all(ch in "0123456789abcdefABCDEF" for ch in raw)


def parse_color(value: Union["Color", str]) -> Color:
    """Parse a :class:`Color`, hex string, ``rgb()/rgba()`` string or name."""
    if isinstance(value, Color):
        return value
    if not isinstance(value, str):
        raise TypeError(f"Expected Color or str, got {type(value).__name__}")
    raw = value.strip()
    if not raw:
        raise ValueError("Cannot parse empty colour")
    lowered = raw.lower()
    if lowered in _NAMED_COLORS:
        return Color.from_hex(_NAMED_COLORS[lowered])
    if lowered.startswith("#") or _HEX_RE.match(raw):
        return Color.from_hex(raw)
    match = _RGB_RE.match(raw)
    if match:
        r = _clamp_channel(float(match.group(1)))
        g = _clamp_channel(float(match.group(2)))
        b = _clamp_channel(float(match.group(3)))
        alpha_raw = match.group(4)
        if alpha_raw is None:
            a = 1.0
        elif alpha_raw.endswith("%"):
            a = _clamp01(float(alpha_raw[:-1]) / 100.0)
        else:
            a = float(alpha_raw)
            if a > 1.0:
                a = a / 255.0
            a = _clamp01(a)
        return Color(r, g, b, a)
    raise ValueError(f"Unrecognised colour: {value!r}")


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------


class ThemeName(str, Enum):
    """Supported QWAN themes."""

    DARK = "dark"
    LIGHT = "light"
    HIGH_CONTRAST = "high-contrast"

    @classmethod
    def parse(cls, value: Union["ThemeName", str]) -> "ThemeName":
        if isinstance(value, cls):
            return value
        if not isinstance(value, str):
            raise TypeError("Theme must be a ThemeName or string")
        key = value.strip().lower().replace("_", "-").replace(" ", "-")
        aliases = {"hc": cls.HIGH_CONTRAST, "highcontrast": cls.HIGH_CONTRAST}
        if key in aliases:
            return aliases[key]
        for member in cls:
            if member.value == key:
                return member
        raise ValueError(f"Unknown theme {value!r}; expected one of dark, light, high-contrast")

    @property
    def label(self) -> str:
        return {
            ThemeName.DARK: "QWAN Dark Lab",
            ThemeName.LIGHT: "QWAN Light Lab",
            ThemeName.HIGH_CONTRAST: "QWAN High Contrast",
        }[self]

    @property
    def is_dark(self) -> bool:
        return self is not ThemeName.LIGHT

    @property
    def css_class(self) -> str:
        return f"theme-{self.value}"


def theme_name(value: Union[ThemeName, str, None] = None) -> ThemeName:
    """Coerce a theme name, defaulting to dark when ``value`` is ``None``."""
    if value is None:
        return ThemeName.DARK
    return ThemeName.parse(value)


class ColorTier(str, Enum):
    """Terminal colour capability tiers, richest to poorest."""

    TRUECOLOR = "truecolor"
    ANSI256 = "256"
    ANSI16 = "16"
    MONOCHROME = "monochrome"

    @classmethod
    def parse(cls, value: Union["ColorTier", str]) -> "ColorTier":
        if isinstance(value, cls):
            return value
        if not isinstance(value, str):
            raise TypeError("Color tier must be a ColorTier or string")
        key = value.strip().lower().replace("_", "").replace("-", "")
        table = {
            "truecolor": cls.TRUECOLOR,
            "true": cls.TRUECOLOR,
            "24bit": cls.TRUECOLOR,
            "24": cls.TRUECOLOR,
            "256": cls.ANSI256,
            "256color": cls.ANSI256,
            "ansi256": cls.ANSI256,
            "8bit": cls.ANSI256,
            "16": cls.ANSI16,
            "16color": cls.ANSI16,
            "ansi16": cls.ANSI16,
            "4bit": cls.ANSI16,
            "mono": cls.MONOCHROME,
            "monochrome": cls.MONOCHROME,
            "none": cls.MONOCHROME,
            "no_color": cls.MONOCHROME,
            "nocolor": cls.MONOCHROME,
        }
        try:
            return table[key]
        except KeyError as exc:
            raise ValueError(
                f"Unknown colour tier {value!r}; expected truecolor, 256, 16 or monochrome"
            ) from exc

    @property
    def has_color(self) -> bool:
        return self is not ColorTier.MONOCHROME

    @property
    def supports_truecolor(self) -> bool:
        return self is ColorTier.TRUECOLOR

    @property
    def supports_ansi256(self) -> bool:
        return self in (ColorTier.TRUECOLOR, ColorTier.ANSI256)

    @property
    def rank(self) -> int:
        return {
            ColorTier.MONOCHROME: 0,
            ColorTier.ANSI16: 1,
            ColorTier.ANSI256: 2,
            ColorTier.TRUECOLOR: 4,
        }[self]


class Density(str, Enum):
    """UI density variants."""

    COMPACT = "compact"
    COMFORTABLE = "comfortable"
    SPACIOUS = "spacious"

    @classmethod
    def parse(cls, value: Union["Density", str]) -> "Density":
        if isinstance(value, cls):
            return value
        if not isinstance(value, str):
            raise TypeError("Density must be a Density or string")
        key = value.strip().lower()
        aliases = {"cozy": cls.COMFORTABLE, "default": cls.COMFORTABLE, "dense": cls.COMPACT}
        if key in aliases:
            return aliases[key]
        for member in cls:
            if member.value == key:
                return member
        raise ValueError(f"Unknown density {value!r}")


class EasingName(str, Enum):
    """Named motion easing curves."""

    STANDARD = "standard"
    OUT = "out"
    IN = "in"
    SPRING = "spring"
    LINEAR = "linear"

    @classmethod
    def parse(cls, value: Union["EasingName", str]) -> "EasingName":
        if isinstance(value, cls):
            return value
        if not isinstance(value, str):
            raise TypeError("Easing must be an EasingName or string")
        key = value.strip().lower()
        aliases = {"ease": cls.STANDARD, "ease-out": cls.OUT, "ease-in": cls.IN}
        if key in aliases:
            return aliases[key]
        for member in cls:
            if member.value == key:
                return member
        raise ValueError(f"Unknown easing {value!r}")


class Layer(int, Enum):
    """Ordered z-index / Textual layer values."""

    BASE = 0
    STICKY = 100
    SIDEBAR = 200
    PANEL = 250
    TOPBAR = 300
    POPOVER = 600
    DROPDOWN = 600
    PALETTE = 800
    MODAL = 900
    TOAST = 1000
    TOOLTIP = 1100

    @classmethod
    def parse(cls, value: Union["Layer", str, int]) -> "Layer":
        if isinstance(value, cls):
            return value
        if isinstance(value, int) and not isinstance(value, bool):
            for member in cls:
                if int(member) == value:
                    return member
            raise ValueError(f"No layer with z-index {value}")
        if not isinstance(value, str):
            raise TypeError("Layer must be a Layer, int or string")
        key = value.strip().lower().replace("-", "_")
        names = {member.name.lower(): member for member in cls}
        if key in names:
            return names[key]
        raise ValueError(f"Unknown layer {value!r}")

    @property
    def z_index(self) -> int:
        return int(self)


class BorderStyle(str, Enum):
    """Border glyph families available to widgets."""

    ROUNDED = "rounded"
    SQUARE = "square"
    HEAVY = "heavy"
    DOUBLE = "double"
    DASHED = "dashed"
    ASCII = "ascii"
    NONE = "none"


BORDER_ALIASES: dict[str, BorderStyle] = {
    "round": BorderStyle.ROUNDED,
    "rounded": BorderStyle.ROUNDED,
    "solid": BorderStyle.SQUARE,
    "square": BorderStyle.SQUARE,
    "single": BorderStyle.SQUARE,
    "heavy": BorderStyle.HEAVY,
    "thick": BorderStyle.HEAVY,
    "double": BorderStyle.DOUBLE,
    "dashed": BorderStyle.DASHED,
    "ascii": BorderStyle.ASCII,
    "none": BorderStyle.NONE,
    "hidden": BorderStyle.NONE,
    "blank": BorderStyle.NONE,
}


def border_style(value: Union[BorderStyle, str]) -> BorderStyle:
    """Resolve a border style name or alias."""
    if isinstance(value, BorderStyle):
        return value
    if not isinstance(value, str):
        raise TypeError("Border style must be a BorderStyle or string")
    key = value.strip().lower()
    if key in BORDER_ALIASES:
        return BORDER_ALIASES[key]
    for member in BorderStyle:
        if member.value == key:
            return member
    raise ValueError(f"Unknown border style {value!r}")


class SemanticToken(str, Enum):
    """Every semantic colour role exposed by the token system."""

    BACKGROUND = "background"
    BACKGROUND_ALT = "background_alt"
    SURFACE = "surface"
    SURFACE_RAISED = "surface_raised"
    ELEVATED = "elevated"
    INSET = "inset"
    HOVER = "hover"
    ACTIVE = "active"
    OVERLAY = "overlay"
    BORDER_SUBTLE = "border_subtle"
    BORDER = "border"
    BORDER_STRONG = "border_strong"
    BORDER_ACCENT = "border_accent"
    TEXT = "text"
    TEXT_MUTED = "text_muted"
    TEXT_SUBTLE = "text_subtle"
    TEXT_INVERSE = "text_inverse"
    TEXT_ON_ACCENT = "text_on_accent"
    LINK = "link"
    ACCENT = "accent"
    ACCENT_HOVER = "accent_hover"
    ACCENT_PRESSED = "accent_pressed"
    ACCENT_CONTRAST = "accent_contrast"
    ACCENT_SOFT = "accent_soft"
    ACCENT_BORDER = "accent_border"
    ACCENT_GLOW = "accent_glow"
    NEUTRAL = "neutral"
    NEUTRAL_SOFT = "neutral_soft"
    INFO = "info"
    INFO_SOFT = "info_soft"
    SUCCESS = "success"
    SUCCESS_SOFT = "success_soft"
    WARNING = "warning"
    WARNING_SOFT = "warning_soft"
    ERROR = "error"
    ERROR_SOFT = "error_soft"
    MUTED = "muted"
    MUTED_SOFT = "muted_soft"
    FOCUS = "focus"
    FOCUS_SOFT = "focus_soft"
    SELECTION = "selection"
    SCROLLBAR = "scrollbar"
    SCROLLBAR_HOVER = "scrollbar_hover"
    SCROLLBAR_TRACK = "scrollbar_track"
    SHADOW = "shadow"
    CODE_BG = "code_bg"
    CODE_HEADER_BG = "code_header_bg"
    CODE_BORDER = "code_border"
    CODE_TEXT = "code_text"
    CODE_MUTED = "code_muted"
    CODE_KEYWORD = "code_keyword"
    CODE_STRING = "code_string"
    CODE_NUMBER = "code_number"
    CODE_COMMENT = "code_comment"
    GRAPH_CANVAS = "graph_canvas"
    GRAPH_GRID = "graph_grid"
    GRAPH_EDGE = "graph_edge"
    GRAPH_EDGE_ACTIVE = "graph_edge_active"
    GRAPH_SELECTION = "graph_selection"
    GRAPH_NODE_INPUT = "graph_node_input"
    GRAPH_NODE_OP = "graph_node_op"
    GRAPH_NODE_WEIGHTS = "graph_node_weights"
    GRAPH_NODE_ATTENTION = "graph_node_attention"
    GRAPH_NODE_ACTIVATION = "graph_node_activation"
    GRAPH_NODE_OUTPUT = "graph_node_output"
    GRAPH_NODE_CONTROL = "graph_node_control"
    GRAPH_NODE_CONST = "graph_node_const"

    # Friendly aliases (not yielded by iteration)
    BG = "background"
    FG = "text"
    PRIMARY = "accent"
    WARN = "warning"
    DANGER = "error"

    @classmethod
    def parse(cls, value: Union["SemanticToken", str]) -> "SemanticToken":
        if isinstance(value, cls):
            return value
        if not isinstance(value, str):
            raise TypeError("Semantic token must be a SemanticToken or string")
        key = value.strip().lower().replace("-", "_").replace(" ", "_")
        aliases = {
            "bg": cls.BACKGROUND,
            "fg": cls.TEXT,
            "primary": cls.ACCENT,
            "warn": cls.WARNING,
            "danger": cls.ERROR,
            "text_muted_color": cls.TEXT_MUTED,
        }
        if key in aliases:
            return aliases[key]
        for member in cls:
            if member.value == key:
                return member
        raise ValueError(f"Unknown semantic token {value!r}")


def semantic_token(value: Union[SemanticToken, str]) -> SemanticToken:
    return SemanticToken.parse(value)


def iter_semantic_tokens() -> Iterator[SemanticToken]:
    """Yield canonical semantic tokens (aliases excluded)."""
    return iter(tuple(SemanticToken))


def theme_name_from_env(env: Optional[Mapping[str, str]] = None) -> ThemeName:
    """Read ``QWAN_THEME`` (if present), defaulting to dark."""
    source = os.environ if env is None else env
    raw = source.get("QWAN_THEME", "").strip()
    if not raw:
        return ThemeName.DARK
    try:
        return ThemeName.parse(raw)
    except ValueError:
        return ThemeName.DARK


# ---------------------------------------------------------------------------
# Gradients
# ---------------------------------------------------------------------------


class GradientDirection(str, Enum):
    HORIZONTAL = "horizontal"
    VERTICAL = "vertical"
    DIAGONAL = "diagonal"
    RADIAL = "radial"

    @classmethod
    def parse(cls, value: Union["GradientDirection", str]) -> "GradientDirection":
        if isinstance(value, cls):
            return value
        if not isinstance(value, str):
            raise TypeError("Gradient direction must be a GradientDirection or string")
        key = value.strip().lower()
        for member in cls:
            if member.value == key:
                return member
        raise ValueError(f"Unknown gradient direction {value!r}")

    @property
    def css_angle(self) -> Optional[str]:
        return {
            GradientDirection.HORIZONTAL: "90deg",
            GradientDirection.VERTICAL: "180deg",
            GradientDirection.DIAGONAL: "135deg",
            GradientDirection.RADIAL: None,
        }[self]


@dataclass(frozen=True, slots=True)
class GradientStop:
    """One colour stop in ``[0, 1]``."""

    position: float
    color: Color

    def __post_init__(self) -> None:
        pos = float(self.position)
        if not 0.0 <= pos <= 1.0:
            raise ValueError(f"Gradient stop position must be 0..1, got {self.position}")
        object.__setattr__(self, "position", pos)
        if isinstance(self.color, str):
            object.__setattr__(self, "color", parse_color(self.color))
        elif not isinstance(self.color, Color):
            raise TypeError("Gradient stop colour must be a Color or colour string")

    @property
    def percent(self) -> str:
        return f"{self.position * 100:g}%"

    def css(self) -> str:
        return f"{self.color.hex} {self.percent}"


@dataclass(frozen=True, slots=True)
class Gradient:
    """An ordered multi-stop colour gradient."""

    name: str
    stops: tuple[GradientStop, ...]
    direction: GradientDirection = GradientDirection.HORIZONTAL
    description: str = ""

    def __post_init__(self) -> None:
        if isinstance(self.direction, str):
            object.__setattr__(self, "direction", GradientDirection.parse(self.direction))
        stops = tuple(self.stops)
        if len(stops) < 2:
            raise ValueError(f"Gradient {self.name!r} needs at least two stops")
        if any(stops[i].position > stops[i + 1].position for i in range(len(stops) - 1)):
            raise ValueError(f"Gradient {self.name!r} stops must be non-decreasing")
        object.__setattr__(self, "stops", stops)

    @property
    def start(self) -> Color:
        return self.stops[0].color

    @property
    def end(self) -> Color:
        return self.stops[-1].color

    def sample(self, t: float) -> Color:
        """Interpolate the gradient at ``t`` in ``[0, 1]``."""
        t = _clamp01(float(t))
        stops = self.stops
        if t <= stops[0].position:
            return stops[0].color
        if t >= stops[-1].position:
            return stops[-1].color
        for left, right in zip(stops, stops[1:]):
            if left.position <= t <= right.position:
                span = right.position - left.position
                if span <= 1e-9:
                    return right.color
                local = (t - left.position) / span
                return left.color.mix(right.color, local)
        return stops[-1].color

    def sample_hex(self, t: float) -> str:
        return self.sample(t).hex

    def hex_stops(self) -> tuple[str, ...]:
        return tuple(stop.color.hex for stop in self.stops)

    def css_kind(self) -> str:
        return "radial-gradient" if self.direction is GradientDirection.RADIAL else "linear-gradient"

    def css(self, angle: Optional[str] = None) -> str:
        """CSS gradient function string."""
        stops = ", ".join(stop.css() for stop in self.stops)
        if self.direction is GradientDirection.RADIAL:
            return f"radial-gradient(circle, {stops})"
        deg = angle if angle is not None else self.direction.css_angle
        return f"linear-gradient({deg}, {stops})"

    def reversed(self) -> "Gradient":
        stops = tuple(
            GradientStop(1.0 - stop.position, stop.color) for stop in reversed(self.stops)
        )
        return Gradient(f"{self.name}-rev", stops, self.direction, self.description)

    def with_color_override(self, overrides: Mapping[int, Color]) -> "Gradient":
        """Return a copy replacing individual stop colours by index."""
        stops = tuple(
            GradientStop(stop.position, overrides.get(i, stop.color))
            for i, stop in enumerate(self.stops)
        )
        return Gradient(self.name, stops, self.direction, self.description)


def _grad(
    name: str,
    raw_stops: Sequence[tuple[float, str]],
    direction: GradientDirection = GradientDirection.HORIZONTAL,
    description: str = "",
) -> Gradient:
    stops = tuple(GradientStop(pos, parse_color(color)) for pos, color in raw_stops)
    return Gradient(name, stops, direction, description)


GRADIENTS: Mapping[str, Gradient] = {
    "aurora": _grad(
        "aurora",
        ((0.0, "#57e3c2"), (0.5, "#62b6ff"), (1.0, "#b49cff")),
        GradientDirection.HORIZONTAL,
        "Signature QWAN mint to sky to violet sweep",
    ),
    "splash": _grad(
        "splash",
        ((0.0, "#7cefd6"), (0.45, "#57e3c2"), (1.0, "#62b6ff")),
        GradientDirection.DIAGONAL,
        "Splash screen accent wash",
    ),
    "spectrum": _grad(
        "spectrum",
        ((0.0, "#57e3c2"), (0.25, "#62b6ff"), (0.5, "#b49cff"), (0.75, "#ff8fab"), (1.0, "#f6be5c")),
        GradientDirection.HORIZONTAL,
        "Full QWAN spectrum for headers and banners",
    ),
    "matrix": _grad(
        "matrix",
        ((0.0, "#0f8a5f"), (0.5, "#47df9a"), (1.0, "#7cefd6")),
        GradientDirection.VERTICAL,
        "Emerald data-flow gradient",
    ),
    "heatmap": _grad(
        "heatmap",
        ((0.0, "#62b6ff"), (0.33, "#57e3c2"), (0.66, "#f6be5c"), (1.0, "#ff6f7f")),
        GradientDirection.HORIZONTAL,
        "Cool-to-warm activation heatmap",
    ),
    "warning": _grad(
        "warning",
        ((0.0, "#f6be5c"), (1.0, "#ff9e64")),
        GradientDirection.HORIZONTAL,
        "Warning banner ramp",
    ),
    "danger": _grad(
        "danger",
        ((0.0, "#ff8fab"), (1.0, "#ff6f7f")),
        GradientDirection.HORIZONTAL,
        "Error and destructive-action ramp",
    ),
    "info": _grad(
        "info",
        ((0.0, "#62b6ff"), (1.0, "#b49cff")),
        GradientDirection.HORIZONTAL,
        "Informational callout ramp",
    ),
    "progress": _grad(
        "progress",
        ((0.0, "#57e3c2"), (0.6, "#62b6ff"), (1.0, "#b49cff")),
        GradientDirection.HORIZONTAL,
        "Progress and training bar fill",
    ),
    "fade": _grad(
        "fade",
        ((0.0, "#080c1200"), (0.65, "#080c12aa"), (1.0, "#080c12")),
        GradientDirection.VERTICAL,
        "Canvas fade into the dark background",
    ),
    "glass": _grad(
        "glass",
        ((0.0, "#0f1620cc"), (1.0, "#182331cc")),
        GradientDirection.VERTICAL,
        "Translucent panel sheen",
    ),
}

GRADIENT_NAMES: tuple[str, ...] = tuple(GRADIENTS)


def get_gradient(name: str) -> Gradient:
    """Look up a built-in gradient by name."""
    key = name.strip().lower()
    try:
        return GRADIENTS[key]
    except KeyError as exc:
        raise KeyError(f"Unknown gradient {name!r}; expected one of {', '.join(GRADIENT_NAMES)}") from exc


def sample_gradient(name: str, t: float) -> Color:
    return get_gradient(name).sample(t)


# ---------------------------------------------------------------------------
# Terminal colour capability detection
# ---------------------------------------------------------------------------


def detect_color_tier(
    env: Optional[Mapping[str, str]] = None,
    *,
    force: Optional[Union[ColorTier, str]] = None,
    is_tty: bool = True,
) -> ColorTier:
    """Detect the best terminal colour tier for the current environment.

    Honours ``NO_COLOR`` (non-empty disables colour), ``FORCE_COLOR``,
    ``COLORTERM`` (``truecolor``/``24bit``), ``TERM`` (``*256color``,
    ``dumb``), ``WT_SESSION`` and ``TERM_PROGRAM``.  ``force`` short-circuits
    detection and is intended for ``--color``/config overrides.  When
    ``is_tty`` is false (pipes, files) monochrome is returned unless
    ``FORCE_COLOR`` is set to a non-zero value.
    """
    if force is not None:
        return ColorTier.parse(force)
    source = os.environ if env is None else env
    no_color = source.get("NO_COLOR", "")
    if no_color.strip() != "":
        return ColorTier.MONOCHROME
    force_color = source.get("FORCE_COLOR", "").strip().lower()
    forced = force_color not in ("", "0", "false", "no")
    if not is_tty and not forced:
        return ColorTier.MONOCHROME
    if force_color in ("3", "truecolor"):
        return ColorTier.TRUECOLOR
    if force_color in ("2", "256"):
        return ColorTier.ANSI256
    term = source.get("TERM", "").strip().lower()
    colorterm = source.get("COLORTERM", "").strip().lower()
    if term == "dumb":
        return ColorTier.MONOCHROME
    if colorterm in ("truecolor", "24bit"):
        return ColorTier.TRUECOLOR
    if "256color" in term:
        return ColorTier.ANSI256
    if (
        forced
        or "color" in term
        or term.startswith(("xterm", "screen", "tmux", "rxvt", "linux", "vt", "ansi", "cygwin", "msys"))
        or source.get("WT_SESSION")
        or source.get("TERM_PROGRAM")
    ):
        return ColorTier.ANSI16
    return ColorTier.MONOCHROME if not is_tty else ColorTier.ANSI16
