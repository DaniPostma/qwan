"""Non-colour design tokens: typography, spacing, density, radii, shadows,
motion, layers, borders and layout metrics.

These scales are shared by widgets, layout, motion, input, themes and shell
components.  Terminal geometry is expressed in cells (1 cell ~= 4 CSS px at
96 dpi); CSS/px values are included for Rich/HTML docs and future web views.

Library users should prefer the helper functions (:func:`spacing_cells`,
:func:`density_metrics`, :func:`border`, :func:`duration_ms`, :func:`ease`,
:func:`transition_css`, :func:`layer`, :func:`shadow_css`) over indexing the
raw tables directly.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum, IntEnum
from types import MappingProxyType
from typing import Optional, Union

from .tokens import (
    BorderStyle,
    Color,
    Density,
    EasingName,
    Layer,
    ThemeName,
    border_style,
    theme_name,
)

__all__ = [
    "BORDERS",
    "BREAKPOINTS",
    "BorderGlyphs",
    "BorderSpec",
    "DENSITY_METRICS",
    "Density",
    "DensityMetrics",
    "DURATION_MS",
    "EASINGS",
    "EasingName",
    "EasingToken",
    "FONTS",
    "FONT_SIZES_PX",
    "FONT_SIZES_REM",
    "FONT_STACKS",
    "FONT_WEIGHTS",
    "LAYERS",
    "LAYER_STACK",
    "LAYOUT",
    "LETTER_SPACINGS",
    "LINE_HEIGHTS",
    "LayoutMetrics",
    "Layer",
    "MOTION",
    "MotionTokens",
    "RADII",
    "SHADOWS",
    "SPACING_CELLS",
    "SPACING_PX",
    "SPACING_REM",
    "ShadowToken",
    "TextRole",
    "TYPE_SCALE",
    "TypographyToken",
    "border",
    "border_glyphs",
    "breakpoint_for_width",
    "cubic_bezier_ease",
    "density_metrics",
    "duration_css",
    "duration_ms",
    "duration_seconds",
    "ease",
    "easing",
    "layer",
    "layer_name",
    "radii_css",
    "radius",
    "scaled_spacing_cells",
    "shadow",
    "shadow_css",
    "shadow_rgb",
    "spacing_cells",
    "spacing_px",
    "spacing_rem",
    "theme_border",
    "transition_css",
    "type_css",
    "type_scale",
    "type_text_style",
    "typography",
]


# ---------------------------------------------------------------------------
# Typography
# ---------------------------------------------------------------------------


class TextRole(str, Enum):
    """Semantic text roles in the QWAN type scale."""

    DISPLAY = "display"
    TITLE = "title"
    HEADING = "heading"
    SUBHEADING = "subheading"
    BODY = "body"
    BODY_LARGE = "body_large"
    BODY_SMALL = "body_small"
    CAPTION = "caption"
    OVERLINE = "overline"
    CODE = "code"
    CODE_SMALL = "code_small"
    LABEL = "label"
    BUTTON = "button"
    KBD = "kbd"

    @classmethod
    def parse(cls, value: Union["TextRole", str]) -> "TextRole":
        if isinstance(value, cls):
            return value
        if not isinstance(value, str):
            raise TypeError("Text role must be a TextRole or string")
        key = value.strip().lower().replace("-", "_")
        for member in cls:
            if member.value == key:
                return member
        raise ValueError(f"Unknown text role {value!r}")


FONT_STACKS: Mapping[str, tuple[str, ...]] = MappingProxyType(
    {
        "mono": (
            '"JetBrains Mono"', '"SF Mono"', "ui-monospace", "SFMono-Regular",
            "Menlo", "Consolas", '"Liberation Mono"', "monospace",
        ),
        "sans": (
            '"Inter"', '"SF Pro Text"', "ui-sans-serif", "system-ui",
            "-apple-system", 'BlinkMacSystemFont', '"Segoe UI"', "Roboto",
            '"Helvetica Neue"', "Arial", "sans-serif",
        ),
        "display": (
            '"Inter"', '"SF Pro Display"', "ui-sans-serif", "system-ui",
            "sans-serif",
        ),
    }
)

#: Named font-family stacks with CSS strings.
FONTS: Mapping[str, str] = MappingProxyType(
    {name: ", ".join(families) for name, families in FONT_STACKS.items()}
)
FONT_MONO = FONTS["mono"]
FONT_SANS = FONTS["sans"]
FONT_DISPLAY = FONTS["display"]

FONT_SIZES_PX: Mapping[str, int] = MappingProxyType(
    {
        "2xs": 11,
        "xs": 12,
        "sm": 13,
        "base": 14,
        "md": 15,
        "lg": 17,
        "xl": 20,
        "2xl": 24,
        "3xl": 32,
        "4xl": 40,
    }
)
FONT_SIZES_REM: Mapping[str, str] = MappingProxyType(
    {name: f"{px / 16:g}rem" for name, px in FONT_SIZES_PX.items()}
)
FONT_WEIGHTS: Mapping[str, int] = MappingProxyType(
    {"regular": 400, "medium": 500, "semibold": 600, "bold": 700}
)
LINE_HEIGHTS: Mapping[str, float] = MappingProxyType(
    {"tight": 1.2, "snug": 1.4, "normal": 1.6, "relaxed": 1.75}
)
LETTER_SPACINGS: Mapping[str, str] = MappingProxyType(
    {"tight": "-0.02em", "normal": "0", "wide": "0.08em", "wider": "0.14em"}
)


@dataclass(frozen=True, slots=True)
class TypographyToken:
    """One role in the type scale."""

    role: TextRole
    size_key: str
    size_px: int
    line_height: float
    weight: int
    letter_spacing: str
    font_family: str
    text_style: str = ""
    uppercase: bool = False

    @property
    def size_rem(self) -> str:
        return f"{self.size_px / 16:g}rem"

    @property
    def line_height_px(self) -> int:
        return int(round(self.size_px * self.line_height))

    @property
    def font(self) -> str:
        return FONTS[self.font_family]

    @property
    def rich_style(self) -> str:
        return self.text_style

    def css(self) -> str:
        declarations = [
            f"font-family: {self.font}",
            f"font-size: {self.size_px}px",
            f"line-height: {self.line_height:g}",
            f"font-weight: {self.weight}",
            f"letter-spacing: {self.letter_spacing}",
        ]
        if self.uppercase:
            declarations.append("text-transform: uppercase")
        return "; ".join(declarations) + ";"


def _type_token(
    role: TextRole,
    size_key: str,
    line_height: float,
    weight: int,
    letter_spacing: str,
    font_family: str,
    text_style: str = "",
    uppercase: bool = False,
) -> TypographyToken:
    return TypographyToken(
        role=role,
        size_key=size_key,
        size_px=FONT_SIZES_PX[size_key],
        line_height=line_height,
        weight=weight,
        letter_spacing=letter_spacing,
        font_family=font_family,
        text_style=text_style,
        uppercase=uppercase,
    )


TYPE_SCALE: Mapping[TextRole, TypographyToken] = MappingProxyType(
    {
        TextRole.DISPLAY: _type_token(TextRole.DISPLAY, "4xl", 1.2, 700, "-0.02em", "display", "bold"),
        TextRole.TITLE: _type_token(TextRole.TITLE, "3xl", 1.2, 700, "-0.02em", "display", "bold"),
        TextRole.HEADING: _type_token(TextRole.HEADING, "2xl", 1.2, 600, "-0.02em", "display", "bold"),
        TextRole.SUBHEADING: _type_token(TextRole.SUBHEADING, "xl", 1.4, 600, "0", "sans", "bold"),
        TextRole.BODY: _type_token(TextRole.BODY, "base", 1.6, 400, "0", "sans", ""),
        TextRole.BODY_LARGE: _type_token(TextRole.BODY_LARGE, "lg", 1.6, 400, "0", "sans", ""),
        TextRole.BODY_SMALL: _type_token(TextRole.BODY_SMALL, "sm", 1.4, 400, "0", "sans", ""),
        TextRole.CAPTION: _type_token(TextRole.CAPTION, "xs", 1.4, 400, "0", "sans", "dim"),
        TextRole.OVERLINE: _type_token(TextRole.OVERLINE, "2xs", 1.4, 600, "0.14em", "sans", "bold", True),
        TextRole.CODE: _type_token(TextRole.CODE, "sm", 1.4, 400, "0", "mono", ""),
        TextRole.CODE_SMALL: _type_token(TextRole.CODE_SMALL, "xs", 1.4, 400, "0", "mono", ""),
        TextRole.LABEL: _type_token(TextRole.LABEL, "xs", 1.4, 500, "0.02em", "sans", "bold"),
        TextRole.BUTTON: _type_token(TextRole.BUTTON, "sm", 1.2, 500, "0.02em", "sans", "bold"),
        TextRole.KBD: _type_token(TextRole.KBD, "2xs", 1.2, 500, "0.02em", "mono", "bold"),
    }
)


def type_scale(role: Union[TextRole, str] = TextRole.BODY) -> TypographyToken:
    return TYPE_SCALE[TextRole.parse(role)]


typography = type_scale


def type_css(role: Union[TextRole, str] = TextRole.BODY) -> str:
    return type_scale(role).css()


def type_text_style(role: Union[TextRole, str] = TextRole.BODY) -> str:
    return type_scale(role).text_style


# ---------------------------------------------------------------------------
# Spacing and density
# ---------------------------------------------------------------------------


#: 4px base spacing scale (CSS px).
SPACING_PX: Mapping[str, int] = MappingProxyType(
    {
        "0": 0, "1": 4, "2": 8, "3": 12, "4": 16, "5": 20, "6": 24,
        "7": 28, "8": 32, "10": 40, "12": 48, "16": 64, "20": 80, "24": 96,
    }
)
SPACING_REM: Mapping[str, str] = MappingProxyType(
    {key: ("0" if px == 0 else f"{px / 16:g}rem") for key, px in SPACING_PX.items()}
)
#: Terminal cell scale (1 cell = 4px approximation).
SPACING_CELLS: Mapping[str, int] = MappingProxyType(
    {key: px // 4 for key, px in SPACING_PX.items()}
)
SPACING_ALIASES: Mapping[str, str] = MappingProxyType(
    {
        "none": "0", "xxs": "1", "xs": "2", "sm": "3", "md": "4",
        "lg": "6", "xl": "8", "xxl": "12",
    }
)


def _spacing_key(token: Union[int, str]) -> str:
    key = str(token).strip().lower()
    key = SPACING_ALIASES.get(key, key)
    if key not in SPACING_PX:
        raise KeyError(
            f"Unknown spacing token {token!r}; expected one of {', '.join(SPACING_PX)} or aliases {', '.join(SPACING_ALIASES)}"
        )
    return key


def scaled_spacing_cells(base_cells: int, density: Union["Density", str] = "comfortable") -> int:
    """Scale an integer cell count for compact/comfortable/spacious density."""
    density_value = Density.parse(density)
    base = max(0, int(base_cells))
    if density_value is Density.COMPACT:
        return (base * 3) // 4
    if density_value is Density.SPACIOUS:
        return (base * 5 + 3) // 4
    return base


def spacing_cells(
    token: Union[int, str],
    density: Union["Density", str] = "comfortable",
) -> int:
    """Spacing token in terminal cells, scaled for density."""
    key = _spacing_key(token)
    return scaled_spacing_cells(SPACING_CELLS[key], density)


def spacing_px(token: Union[int, str]) -> int:
    return SPACING_PX[_spacing_key(token)]


def spacing_rem(token: Union[int, str]) -> str:
    return SPACING_REM[_spacing_key(token)]


@dataclass(frozen=True, slots=True)
class DensityMetrics:
    """Cell measurements for one density variant (outer widget heights include borders)."""

    density: Density
    label: str
    description: str
    padding_x: int
    padding_y: int
    gap: int
    section_gap: int
    card_padding: int
    panel_padding: int
    control_height: int
    input_height: int
    button_height: int
    row_height: int
    table_header_height: int
    header_padding_x: int
    header_padding_y: int
    footer_padding_x: int
    footer_padding_y: int
    toast_padding_x: int
    toast_padding_y: int
    modal_padding: int

    def scaled(self, base_cells: int) -> int:
        return scaled_spacing_cells(base_cells, self.density)

    def as_dict(self) -> dict[str, int]:
        return {
            "padding_x": self.padding_x,
            "padding_y": self.padding_y,
            "gap": self.gap,
            "section_gap": self.section_gap,
            "card_padding": self.card_padding,
            "panel_padding": self.panel_padding,
            "control_height": self.control_height,
            "input_height": self.input_height,
            "button_height": self.button_height,
            "row_height": self.row_height,
            "table_header_height": self.table_header_height,
            "header_padding_x": self.header_padding_x,
            "header_padding_y": self.header_padding_y,
            "footer_padding_x": self.footer_padding_x,
            "footer_padding_y": self.footer_padding_y,
            "toast_padding_x": self.toast_padding_x,
            "toast_padding_y": self.toast_padding_y,
            "modal_padding": self.modal_padding,
        }


DENSITY_METRICS: Mapping[Density, DensityMetrics] = MappingProxyType(
    {
        Density.COMPACT: DensityMetrics(
            density=Density.COMPACT,
            label="Compact",
            description="Dense tables, small terminals and power-user layouts.",
            padding_x=1, padding_y=0, gap=1, section_gap=1,
            card_padding=1, panel_padding=1,
            control_height=1, input_height=1, button_height=1,
            row_height=1, table_header_height=1,
            header_padding_x=1, header_padding_y=0,
            footer_padding_x=1, footer_padding_y=0,
            toast_padding_x=1, toast_padding_y=0, modal_padding=1,
        ),
        Density.COMFORTABLE: DensityMetrics(
            density=Density.COMFORTABLE,
            label="Comfortable",
            description="Default balance of information density and breathing room.",
            padding_x=2, padding_y=1, gap=1, section_gap=2,
            card_padding=2, panel_padding=2,
            control_height=3, input_height=3, button_height=3,
            row_height=1, table_header_height=1,
            header_padding_x=2, header_padding_y=1,
            footer_padding_x=2, footer_padding_y=1,
            toast_padding_x=2, toast_padding_y=1, modal_padding=2,
        ),
        Density.SPACIOUS: DensityMetrics(
            density=Density.SPACIOUS,
            label="Spacious",
            description="Generous padding for presentations and large terminals.",
            padding_x=3, padding_y=2, gap=2, section_gap=3,
            card_padding=3, panel_padding=3,
            control_height=3, input_height=3, button_height=3,
            row_height=2, table_header_height=1,
            header_padding_x=3, header_padding_y=1,
            footer_padding_x=3, footer_padding_y=2,
            toast_padding_x=3, toast_padding_y=2, modal_padding=3,
        ),
    }
)


def density_metrics(density: Union[Density, str] = Density.COMFORTABLE) -> DensityMetrics:
    return DENSITY_METRICS[Density.parse(density)]


# ---------------------------------------------------------------------------
# Radii (CSS-facing; terminals use :class:`BorderGlyphs`)
# ---------------------------------------------------------------------------

RADII: Mapping[str, int] = MappingProxyType(
    {"none": 0, "xs": 4, "sm": 6, "md": 8, "lg": 12, "xl": 16, "2xl": 22, "pill": 999}
)


def radius(name: Union[str, int] = "md") -> int:
    key = str(name).strip().lower()
    if key not in RADII:
        raise KeyError(f"Unknown radius {name!r}; expected one of {', '.join(RADII)}")
    return RADII[key]


def radii_css(name: Union[str, int] = "md") -> str:
    return f"{radius(name)}px"


# ---------------------------------------------------------------------------
# Shadows
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ShadowToken:
    """CSS shadow spec plus terminal emulation hint."""

    name: str
    elevation: int
    offset_x: int
    offset_y: int
    blur: int
    spread: int
    alpha: float
    glow: bool = False
    terminal_hint: str = ""

    def css(self, theme: Union[ThemeName, str, None] = None) -> str:
        r, g, b = shadow_rgb(theme)
        rgba = f"rgba({r}, {g}, {b}, {self.alpha:g})"
        if self.glow:
            return f"0 0 0 1px {rgba}, 0 0 28px {rgba}"
        return f"{self.offset_x}px {self.offset_y}px {self.blur}px {self.spread}px {rgba}"


SHADOWS: Mapping[str, ShadowToken] = MappingProxyType(
    {
        "xs": ShadowToken("xs", 1, 0, 1, 2, 0, 0.35, terminal_hint="subtle border emphasis"),
        "sm": ShadowToken("sm", 2, 0, 2, 8, 0, 0.35, terminal_hint="dim outer border"),
        "md": ShadowToken("md", 3, 0, 10, 28, 0, 0.42, terminal_hint="double or heavy border"),
        "lg": ShadowToken("lg", 4, 0, 24, 64, 0, 0.55, terminal_hint="heavy border with scrim"),
        "glow": ShadowToken("glow", 2, 0, 0, 28, 0, 0.24, glow=True, terminal_hint="accent-coloured border"),
    }
)

_SHADOW_RGB: Mapping[ThemeName, tuple[int, int, int]] = MappingProxyType(
    {
        ThemeName.DARK: (2, 6, 12),
        ThemeName.LIGHT: (24, 39, 58),
        ThemeName.HIGH_CONTRAST: (0, 0, 0),
    }
)


def shadow(name: str = "sm") -> ShadowToken:
    key = name.strip().lower()
    if key not in SHADOWS:
        raise KeyError(f"Unknown shadow {name!r}; expected one of {', '.join(SHADOWS)}")
    return SHADOWS[key]


def shadow_rgb(theme: Union[ThemeName, str, None] = None) -> tuple[int, int, int]:
    return _SHADOW_RGB[theme_name(theme)]


def shadow_css(name: str = "sm", theme: Union[ThemeName, str, None] = None) -> str:
    return shadow(name).css(theme)


# ---------------------------------------------------------------------------
# Motion
# ---------------------------------------------------------------------------

DURATION_MS: Mapping[str, int] = MappingProxyType(
    {"instant": 60, "fast": 120, "base": 180, "slow": 280, "slower": 450}
)


@dataclass(frozen=True, slots=True)
class EasingToken:
    """Cubic-bezier easing curve with evaluator."""

    name: EasingName
    css: str
    points: tuple[float, float, float, float]
    description: str = ""

    def evaluate(self, t: float) -> float:
        return cubic_bezier_ease(self.points, t)

    def __call__(self, t: float) -> float:
        return self.evaluate(t)


EASINGS: Mapping[EasingName, EasingToken] = MappingProxyType(
    {
        EasingName.STANDARD: EasingToken(
            EasingName.STANDARD,
            "cubic-bezier(0.2, 0.7, 0.2, 1)",
            (0.2, 0.7, 0.2, 1.0),
            "General-purpose UI transition.",
        ),
        EasingName.OUT: EasingToken(
            EasingName.OUT,
            "cubic-bezier(0.16, 1, 0.3, 1)",
            (0.16, 1.0, 0.3, 1.0),
            "Decelerate into place (enter, expand).",
        ),
        EasingName.IN: EasingToken(
            EasingName.IN,
            "cubic-bezier(0.5, 0, 0.75, 0)",
            (0.5, 0.0, 0.75, 0.0),
            "Accelerate away (exit, collapse).",
        ),
        EasingName.SPRING: EasingToken(
            EasingName.SPRING,
            "cubic-bezier(0.34, 1.56, 0.64, 1)",
            (0.34, 1.56, 0.64, 1.0),
            "Playful overshoot for badges and toasts.",
        ),
        EasingName.LINEAR: EasingToken(
            EasingName.LINEAR,
            "linear",
            (0.0, 0.0, 1.0, 1.0),
            "Constant-rate progress and spinners.",
        ),
    }
)


def _bezier_axis(u: float, p1: float, p2: float) -> float:
    inv = 1.0 - u
    return 3.0 * inv * inv * u * p1 + 3.0 * inv * u * u * p2 + u * u * u


def cubic_bezier_ease(points: tuple[float, float, float, float], t: float) -> float:
    """Evaluate a CSS cubic-bezier easing curve at progress ``t``."""
    t = 0.0 if t < 0.0 else 1.0 if t > 1.0 else float(t)
    if t <= 0.0:
        return 0.0
    if t >= 1.0:
        return 1.0
    x1, y1, x2, y2 = points
    lo, hi = 0.0, 1.0
    for _ in range(28):
        mid = (lo + hi) / 2.0
        if _bezier_axis(mid, x1, x2) < t:
            lo = mid
        else:
            hi = mid
    u = (lo + hi) / 2.0
    return _bezier_axis(u, y1, y2)


@dataclass(frozen=True, slots=True)
class MotionTokens:
    """Timing constants shared by shell and widget animations."""

    durations_ms: Mapping[str, int]
    easings: Mapping[EasingName, EasingToken]
    stagger_ms: int = 40
    spinner_interval_ms: int = 80
    cursor_blink_ms: int = 530
    toast_visible_ms: int = 4200
    toast_fade_ms: int = 180
    pulse_period_ms: int = 1600
    progress_indeterminate_ms: int = 900


MOTION = MotionTokens(durations_ms=DURATION_MS, easings=EASINGS)


def duration_ms(
    name: Union[str, int] = "base",
    *,
    reduced_motion: bool = False,
) -> int:
    if isinstance(name, bool):
        raise TypeError("duration_ms expects a duration name or int")
    if isinstance(name, int):
        value = max(0, name)
    else:
        key = name.strip().lower()
        if key not in DURATION_MS:
            raise KeyError(f"Unknown duration {name!r}; expected one of {', '.join(DURATION_MS)}")
        value = DURATION_MS[key]
    return 0 if reduced_motion else value


def duration_seconds(
    name: Union[str, int] = "base",
    *,
    reduced_motion: bool = False,
) -> float:
    return duration_ms(name, reduced_motion=reduced_motion) / 1000.0


def duration_css(
    name: Union[str, int] = "base",
    *,
    reduced_motion: bool = False,
) -> str:
    return f"{duration_ms(name, reduced_motion=reduced_motion)}ms"


def easing(name: Union[EasingName, str] = EasingName.STANDARD) -> EasingToken:
    return EASINGS[EasingName.parse(name)]


def ease(name: Union[EasingName, str], t: float) -> float:
    """Evaluate a named easing curve at progress ``t``."""
    return easing(name).evaluate(t)


def transition_css(
    property_name: str = "all",
    duration: Union[str, int] = "base",
    easing_name: Union[EasingName, str] = EasingName.STANDARD,
    *,
    delay_ms: int = 0,
    reduced_motion: bool = False,
) -> str:
    """Build a CSS transition value, collapsing to ``0ms`` when reduced."""
    ms = duration_ms(duration, reduced_motion=reduced_motion)
    curve = easing(easing_name).css
    if ms == 0 and reduced_motion:
        return f"{property_name} 0ms linear"
    delay = max(0, int(delay_ms))
    if delay:
        return f"{property_name} {ms}ms {curve} {delay}ms"
    return f"{property_name} {ms}ms {curve}"


# ---------------------------------------------------------------------------
# Layers
# ---------------------------------------------------------------------------

LAYERS: Mapping[str, int] = MappingProxyType(
    {
        "base": int(Layer.BASE),
        "sticky": int(Layer.STICKY),
        "sidebar": int(Layer.SIDEBAR),
        "panel": int(Layer.PANEL),
        "topbar": int(Layer.TOPBAR),
        "popover": int(Layer.POPOVER),
        "dropdown": int(Layer.DROPDOWN),
        "palette": int(Layer.PALETTE),
        "modal": int(Layer.MODAL),
        "toast": int(Layer.TOAST),
        "tooltip": int(Layer.TOOLTIP),
    }
)

LAYER_STACK: tuple[str, ...] = (
    "base", "sticky", "sidebar", "panel", "topbar",
    "popover", "palette", "modal", "toast", "tooltip",
)


def layer(name: Union[Layer, str, int] = "base") -> int:
    if isinstance(name, str):
        key = name.strip().lower().replace("-", "_")
        if key in LAYERS:
            return LAYERS[key]
        return int(Layer.parse(name))
    if isinstance(name, Layer):
        return int(name)
    if isinstance(name, int):
        return int(Layer.parse(name))
    raise TypeError("layer expects a Layer, int or string")


def layer_name(value: Union[int, Layer]) -> str:
    return Layer.parse(int(value)).name.lower()


# ---------------------------------------------------------------------------
# Borders and box-drawing glyphs
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class BorderGlyphs:
    """Eleven box-drawing glyphs used to render rectangular borders."""

    top_left: str
    top_right: str
    bottom_left: str
    bottom_right: str
    horizontal: str
    vertical: str
    cross: str
    tee_down: str
    tee_up: str
    tee_right: str
    tee_left: str

    def top(self, width: int) -> str:
        inner = max(0, width - 2)
        return f"{self.top_left}{self.horizontal * inner}{self.top_right}" if width >= 2 else self.horizontal

    def bottom(self, width: int) -> str:
        inner = max(0, width - 2)
        return f"{self.bottom_left}{self.horizontal * inner}{self.bottom_right}" if width >= 2 else self.horizontal

    def middle(self, width: int) -> str:
        inner = max(0, width - 2)
        return f"{self.vertical}{' ' * inner}{self.vertical}" if width >= 2 else self.vertical

    def separator(self, width: int) -> str:
        inner = max(0, width - 2)
        return f"{self.tee_right}{self.horizontal * inner}{self.tee_left}" if width >= 2 else self.horizontal

    def top_tee(self, width: int) -> str:
        inner = max(0, width - 2)
        return f"{self.top_left}{self.tee_down * inner}{self.top_right}" if width >= 2 else self.horizontal

    def bottom_tee(self, width: int) -> str:
        inner = max(0, width - 2)
        return f"{self.bottom_left}{self.tee_up * inner}{self.bottom_right}" if width >= 2 else self.horizontal


@dataclass(frozen=True, slots=True)
class BorderSpec:
    """Glyphs plus Rich/Textual border identifiers for one border style."""

    style: BorderStyle
    glyphs: BorderGlyphs
    rich_box: str
    textual: str
    description: str


BORDERS: Mapping[BorderStyle, BorderSpec] = MappingProxyType(
    {
        BorderStyle.ROUNDED: BorderSpec(
            BorderStyle.ROUNDED,
            BorderGlyphs("╭", "╮", "╰", "╯", "─", "│", "┼", "┬", "┴", "├", "┤"),
            "ROUNDED", "round", "Default soft-corner QWAN border.",
        ),
        BorderStyle.SQUARE: BorderSpec(
            BorderStyle.SQUARE,
            BorderGlyphs("┌", "┐", "└", "┘", "─", "│", "┼", "┬", "┴", "├", "┤"),
            "SQUARE", "solid", "Crisp square corners for panels and tables.",
        ),
        BorderStyle.HEAVY: BorderSpec(
            BorderStyle.HEAVY,
            BorderGlyphs("┏", "┓", "┗", "┛", "━", "┃", "╋", "┳", "┻", "┣", "┫"),
            "HEAVY", "heavy", "Bold emphasis border for modals and focus.",
        ),
        BorderStyle.DOUBLE: BorderSpec(
            BorderStyle.DOUBLE,
            BorderGlyphs("╔", "╗", "╚", "╝", "═", "║", "╬", "╦", "╩", "╠", "╣"),
            "DOUBLE", "double", "Double-line frame for highlighted cards.",
        ),
        BorderStyle.DASHED: BorderSpec(
            BorderStyle.DASHED,
            BorderGlyphs("╭", "╮", "╰", "╯", "┄", "┆", "┼", "┬", "┴", "├", "┤"),
            "ROUNDED", "dashed", "Dashed frame for drop zones and pending states.",
        ),
        BorderStyle.ASCII: BorderSpec(
            BorderStyle.ASCII,
            BorderGlyphs("+", "+", "+", "+", "-", "|", "+", "+", "+", "+", "+"),
            "ASCII", "ascii", "7-bit safe fallback for limited terminals.",
        ),
        BorderStyle.NONE: BorderSpec(
            BorderStyle.NONE,
            BorderGlyphs(" ", " ", " ", " ", " ", " ", " ", " ", " ", " ", " "),
            "NONE", "none", "No visible border (layout still reserves padding).",
        ),
    }
)


def border(value: Union[BorderStyle, str] = BorderStyle.ROUNDED) -> BorderSpec:
    """Return the :class:`BorderSpec` for a border style name or alias."""
    return BORDERS[border_style(value)]


def border_glyphs(value: Union[BorderStyle, str] = BorderStyle.ROUNDED) -> BorderGlyphs:
    return border(value).glyphs


def theme_border(theme: Union[ThemeName, str, None] = None) -> BorderStyle:
    """Default border style per theme (rounded for dark/light, heavy for HC)."""
    return BorderStyle.HEAVY if theme_name(theme) is ThemeName.HIGH_CONTRAST else BorderStyle.ROUNDED


# ---------------------------------------------------------------------------
# Layout metrics
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class LayoutMetrics:
    """Cell-based shell and overlay dimensions."""

    topbar_height: int = 3
    statusbar_height: int = 1
    footer_height: int = 1
    sidebar_width: int = 28
    sidebar_collapsed_width: int = 6
    context_panel_width: int = 36
    min_width: int = 60
    min_height: int = 18
    narrow_width: int = 80
    medium_width: int = 100
    wide_width: int = 140
    modal_max_width: int = 80
    modal_max_height: int = 24
    palette_max_width: int = 72
    toast_max_width: int = 52
    max_content_width: int = 120


LAYOUT = LayoutMetrics()

BREAKPOINTS: Mapping[str, int] = MappingProxyType(
    {"narrow": LAYOUT.narrow_width, "medium": LAYOUT.medium_width, "wide": LAYOUT.wide_width}
)


def breakpoint_for_width(columns: int) -> str:
    """Classify a terminal width into narrow/medium/wide."""
    cols = int(columns)
    if cols < BREAKPOINTS["narrow"]:
        return "narrow"
    if cols < BREAKPOINTS["medium"]:
        return "medium"
    return "wide"
