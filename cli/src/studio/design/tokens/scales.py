"""Spacing, radius, elevation, density and layout scales for Studio.

The pixel scales line up with the browser Studio tokens (4 px base, radii,
shadows) and with terminal cell metrics from ``docs/spec/cli-theme.md``.
Every value can be exported to CSS/Textual via :mod:`studio.design.tokens.export`.

Spacing contract
----------------
``SPACING_PX`` holds the 4 px grid steps.  The required core t-shirt steps
are ``xs`` = 4, ``sm`` = 8, ``md`` = 16, ``lg`` = 24, ``xl`` = 32, with
``2xl`` = 48 and ``3xl`` = 64 for hero/layout spacing.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
from types import MappingProxyType
from typing import Any, Union

from .color import Color
from .palette import ThemeName, theme_palette

__all__ = [
    "BREAKPOINTS",
    "CELL_SPACING",
    "DENSITY_METRICS",
    "DENSITY_ORDER",
    "ELEVATION",
    "ELEVATION_TERMINAL",
    "LAYOUT",
    "RADII",
    "RADII_PX",
    "SHADOWS",
    "SPACING_PX",
    "SPACING_REM",
    "SPACING_SCALE",
    "SPACING_NAMED",
    "Z_LAYERS",
    "Density",
    "DensityMetrics",
    "ElevationHint",
    "LayoutMetrics",
    "ShadowToken",
    "density_metrics",
    "elevation_hint",
    "elevation_level",
    "layout_metrics",
    "modal_width",
    "palette_width",
    "radius",
    "radius_css",
    "shadow",
    "shadow_css",
    "shadow_rgb",
    "spacing_cells",
    "spacing_css",
    "spacing_px",
    "spacing_rem",
    "toast_width",
]


# ---------------------------------------------------------------------------
# Spacing
# ---------------------------------------------------------------------------

SPACING_PX: Mapping[str, int] = MappingProxyType(
    {
        "0": 0,
        "1": 4,
        "2": 8,
        "3": 12,
        "4": 16,
        "5": 20,
        "6": 24,
        "7": 28,
        "8": 32,
        "10": 40,
        "12": 48,
        "16": 64,
        "20": 80,
    }
)

SPACING_REM: Mapping[str, str] = MappingProxyType(
    {key: ("0" if px == 0 else f"{px / 16:g}rem") for key, px in SPACING_PX.items()}
)

#: T-shirt aliases required by components: 4 / 8 / 16 / 24 / 32.
SPACING_NAMED: Mapping[str, int] = MappingProxyType(
    {
        "none": 0,
        "xxs": 2,
        "xs": 4,
        "sm": 8,
        "md": 16,
        "lg": 24,
        "xl": 32,
        "2xl": 48,
        "3xl": 64,
    }
)

SPACING_SCALE: Mapping[str, int] = MappingProxyType(
    {**SPACING_PX, **SPACING_NAMED}
)

#: Terminal-cell approximation of the spacing scale (0..4 cells).
CELL_SPACING: Mapping[str, int] = MappingProxyType(
    {
        "0": 0, "none": 0,
        "xxs": 1, "1": 1, "xs": 1,
        "2": 1, "sm": 1,
        "3": 2, "4": 2, "md": 2,
        "5": 2, "6": 3, "lg": 3,
        "7": 3, "8": 4, "xl": 4,
        "10": 4, "12": 4, "16": 4, "20": 4,
        "2xl": 4, "3xl": 4,
    }
)


def _spacing_key(token: Union[int, str]) -> str:
    if isinstance(token, bool):
        raise TypeError("spacing token must be a step or t-shirt name, not bool")
    if isinstance(token, int):
        return str(token)
    key = str(token or "0").strip().lower()
    aliases = {
        "2xs": "xxs",
        "3xs": "xxs",
        "small": "sm",
        "medium": "md",
        "large": "lg",
        "xlarge": "xl",
        "xxl": "2xl",
        "xxxl": "3xl",
        "space-1": "1",
        "space-2": "2",
        "space-4": "4",
        "space-6": "6",
        "space-8": "8",
    }
    key = aliases.get(key, key)
    if key.startswith("space-"):
        key = key[6:]
    if key not in SPACING_PX and key not in SPACING_NAMED:
        raise KeyError(f"Unknown spacing token {token!r}; expected one of {', '.join(SPACING_SCALE)}")
    return key


def _resolve_spacing_px(token: Union[int, str]) -> int:
    key = _spacing_key(token)
    if key in SPACING_PX:
        return SPACING_PX[key]
    return SPACING_NAMED[key]


def spacing_px(token: Union[int, str]) -> int:
    """Spacing in CSS pixels, e.g. ``spacing_px('md') == 16``."""
    return _resolve_spacing_px(token)


def spacing_rem(token: Union[int, str]) -> str:
    """Spacing as a CSS rem string, e.g. ``spacing_rem('lg') == '1.5rem'``."""
    px = _resolve_spacing_px(token)
    return "0" if px == 0 else f"{px / 16:g}rem"


def spacing_css(token: Union[int, str]) -> str:
    """Spacing as CSS px (stable across root font size), e.g. ``'16px'``."""
    return f"{spacing_px(token)}px"


def spacing_cells(
    token: Union[int, str],
    density: Union["Density", str] = "comfortable",
) -> int:
    """Spacing in terminal cells, optionally nudged by density."""
    base = CELL_SPACING[_spacing_key(token)]
    mode = Density.parse(density)
    if mode is Density.COMPACT:
        return base if base <= 1 else max(1, base - 1)
    return base


# ---------------------------------------------------------------------------
# Radius
# ---------------------------------------------------------------------------

RADII_PX: Mapping[str, int] = MappingProxyType(
    {
        "none": 0,
        "xs": 4,
        "sm": 6,
        "md": 8,
        "lg": 12,
        "xl": 16,
        "2xl": 22,
        "full": 999,
        "pill": 999,
    }
)
RADII = RADII_PX


def radius(name: Union[str, int] = "md") -> int:
    """Radius in CSS pixels (``none``/``xs``/``sm``/``md``/``lg``/``xl``/``2xl``/``full``)."""
    key = str(name if name is not None else "md").strip().lower()
    aliases = {"2xs": "xs", "3xs": "xs", "round": "full", "circle": "full", "4xl": "pill"}
    key = aliases.get(key, key)
    if key not in RADII_PX:
        raise KeyError(f"Unknown radius {name!r}; expected one of {', '.join(RADII_PX)}")
    return RADII_PX[key]


def radius_css(name: Union[str, int] = "md") -> str:
    """CSS border-radius value; ``full``/``pill`` becomes ``999px``."""
    return f"{radius(name)}px"


# ---------------------------------------------------------------------------
# Elevation / shadows
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ShadowToken:
    """CSS shadow spec plus a terminal elevation hint."""

    name: str
    level: int
    offset_x: int
    offset_y: int
    blur: int
    spread: int
    alpha: float
    glow: bool = False
    terminal_border: str = "border_subtle"
    terminal_bg: str = "surface"
    terminal_scrim: bool = False
    description: str = ""

    def css(self, theme: Union[ThemeName, str, None] = None) -> str:
        theme_value = ThemeName.parse(theme or ThemeName.DARK)
        r, g, b, alpha = _shadow_rgba(self.name, theme_value)
        if self.glow:
            return (
                f"0 0 0 1px rgba({r}, {g}, {b}, {alpha:g}), "
                f"0 0 28px rgba({r}, {g}, {b}, {alpha * 0.78:g})"
            )
        return f"{self.offset_x}px {self.offset_y}px {self.blur}px {self.spread}px rgba({r}, {g}, {b}, {alpha:g})"


SHADOWS: Mapping[str, ShadowToken] = MappingProxyType(
    {
        "xs": ShadowToken(
            "xs", 1, 0, 1, 2, 0, 0.35,
            terminal_border="border_subtle", terminal_bg="surface",
            description="Subtle lift for inputs and chips.",
        ),
        "sm": ShadowToken(
            "sm", 2, 0, 2, 8, 0, 0.35,
            terminal_border="border", terminal_bg="surface_raised",
            description="Cards, dropdowns and small panels.",
        ),
        "md": ShadowToken(
            "md", 3, 0, 10, 28, 0, 0.42,
            terminal_border="border_strong", terminal_bg="elevated",
            description="Popovers, menus and palettes.",
        ),
        "lg": ShadowToken(
            "lg", 4, 0, 24, 64, 0, 0.55,
            terminal_border="border_strong", terminal_bg="elevated",
            terminal_scrim=True,
            description="Modals and full overlays with scrim.",
        ),
        "glow": ShadowToken(
            "glow", 2, 0, 0, 28, 0, 0.24, glow=True,
            terminal_border="border_accent", terminal_bg="surface",
            description="Accent focus/active halo (truecolor only).",
        ),
    }
)

ELEVATION: Mapping[str, ShadowToken] = SHADOWS

_SHADOW_RGB: Mapping[ThemeName, tuple[int, int, int]] = MappingProxyType(
    {
        ThemeName.DARK: (2, 6, 12),
        ThemeName.LIGHT: (24, 39, 58),
        ThemeName.HIGH_CONTRAST: (0, 0, 0),
        ThemeName.MONO: (0, 0, 0),
    }
)

_SHADOW_ALPHA: Mapping[ThemeName, Mapping[str, float]] = MappingProxyType(
    {
        ThemeName.DARK: {"xs": 0.35, "sm": 0.35, "md": 0.42, "lg": 0.55, "glow": 0.24},
        ThemeName.LIGHT: {"xs": 0.08, "sm": 0.10, "md": 0.14, "lg": 0.22, "glow": 0.12},
        ThemeName.HIGH_CONTRAST: {"xs": 0.0, "sm": 0.0, "md": 0.0, "lg": 0.0, "glow": 0.0},
        ThemeName.MONO: {"xs": 0.0, "sm": 0.0, "md": 0.0, "lg": 0.0, "glow": 0.0},
    }
)


def _shadow_rgba(name: str, theme: ThemeName) -> tuple[int, int, int, float]:
    r, g, b = _SHADOW_RGB[theme]
    alpha = _SHADOW_ALPHA[theme].get(name, 0.0)
    return r, g, b, alpha


def shadow_rgb(theme: Union[ThemeName, str, None] = None) -> tuple[int, int, int]:
    return _SHADOW_RGB[ThemeName.parse(theme or ThemeName.DARK)]


def shadow(name: str = "sm") -> ShadowToken:
    """Return an elevation/shadow token by name."""
    key = str(name or "sm").strip().lower()
    aliases = {"0": "xs", "1": "xs", "2": "sm", "3": "md", "4": "lg", "focus": "glow", "ring": "glow"}
    key = aliases.get(key, key)
    if key not in SHADOWS:
        raise KeyError(f"Unknown shadow {name!r}; expected one of {', '.join(SHADOWS)}")
    return SHADOWS[key]


def shadow_css(name: str = "sm", theme: Union[ThemeName, str, None] = None) -> str:
    """CSS box-shadow value for ``name`` in ``theme``.

    High-contrast and mono themes deliberately emit no shadow; use borders.
    """
    token = shadow(name)
    return token.css(theme)


def elevation_level(name: str = "sm") -> int:
    return shadow(name).level


@dataclass(frozen=True, slots=True)
class ElevationHint:
    """How to express one elevation level in a terminal (no real shadows)."""

    name: str
    level: int
    border_token: str
    background_token: str
    scrim: bool
    description: str

    def border_color(self, theme: Union[ThemeName, str, None] = None) -> Color:
        from .palette import resolve_color

        return resolve_color(self.border_token, theme)

    def background_color(self, theme: Union[ThemeName, str, None] = None) -> Color:
        from .palette import resolve_color

        return resolve_color(self.background_token, theme)


ELEVATION_TERMINAL: Mapping[str, ElevationHint] = MappingProxyType(
    {
        "xs": ElevationHint("xs", 1, "border_subtle", "surface", False, "A subtle 1-cell border."),
        "sm": ElevationHint("sm", 2, "border", "surface_raised", False, "Raised surface with a default border."),
        "md": ElevationHint("md", 3, "border_strong", "elevated", False, "Popover/panel with strong border and elevated fill."),
        "lg": ElevationHint("lg", 4, "border_strong", "elevated", True, "Modal over a dimmed scrim."),
        "glow": ElevationHint("glow", 2, "border_accent", "surface", False, "Accent border for focus/active affordance."),
    }
)


def elevation_hint(name: str = "sm") -> ElevationHint:
    return ELEVATION_TERMINAL[shadow(name).name]


# ---------------------------------------------------------------------------
# Density modes
# ---------------------------------------------------------------------------


class Density(str, Enum):
    """Layout density mode."""

    COMPACT = "compact"
    COMFORTABLE = "comfortable"

    @classmethod
    def parse(cls, value: Any) -> "Density":
        if isinstance(value, cls):
            return value
        text = str(value or "comfortable").strip().lower()
        aliases = {
            "compact": cls.COMPACT,
            "dense": cls.COMPACT,
            "tight": cls.COMPACT,
            "small": cls.COMPACT,
            "comfortable": cls.COMFORTABLE,
            "cozy": cls.COMFORTABLE,
            "default": cls.COMFORTABLE,
            "normal": cls.COMFORTABLE,
            "regular": cls.COMFORTABLE,
        }
        if text in aliases:
            return aliases[text]
        raise ValueError(f"Unknown density {value!r}; expected compact or comfortable")

    @property
    def label(self) -> str:
        return "Compact" if self is Density.COMPACT else "Comfortable"


DENSITY_ORDER: tuple[Density, ...] = (Density.COMPACT, Density.COMFORTABLE)


@dataclass(frozen=True, slots=True)
class DensityMetrics:
    """Pixel and terminal-cell metrics for one density mode."""

    density: Density
    label: str
    description: str
    # Browser pixels
    space_unit_px: int
    control_height_sm: int
    control_height_md: int
    control_height_lg: int
    row_height_px: int
    table_header_px: int
    padding_x_px: int
    padding_y_px: int
    gap_px: int
    card_padding_px: int
    panel_padding_px: int
    section_gap_px: int
    font_scale: float
    # Terminal cells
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
    modal_padding_x: int
    modal_padding_y: int

    def spacing_px(self, token: Union[int, str]) -> int:
        """Scale a spacing token by the density (compact = 75 %, rounded to 2 px)."""
        base = spacing_px(token)
        if self.density is Density.COMPACT and base > 0:
            return max(2, int(round(base * 0.75 / 2.0)) * 2)
        return base

    def spacing_cells(self, token: Union[int, str]) -> int:
        return spacing_cells(token, self.density)

    def as_dict(self) -> dict[str, Any]:
        return {
            "density": self.density.value,
            "label": self.label,
            "space_unit_px": self.space_unit_px,
            "control_height_sm": self.control_height_sm,
            "control_height_md": self.control_height_md,
            "control_height_lg": self.control_height_lg,
            "row_height_px": self.row_height_px,
            "table_header_px": self.table_header_px,
            "padding_x_px": self.padding_x_px,
            "padding_y_px": self.padding_y_px,
            "gap_px": self.gap_px,
            "card_padding_px": self.card_padding_px,
            "panel_padding_px": self.panel_padding_px,
            "section_gap_px": self.section_gap_px,
            "font_scale": self.font_scale,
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
            "modal_padding": self.modal_padding,
        }


DENSITY_METRICS: Mapping[Density, DensityMetrics] = MappingProxyType(
    {
        Density.COMPACT: DensityMetrics(
            density=Density.COMPACT,
            label="Compact",
            description="Dense tables, small terminals and power-user layouts.",
            space_unit_px=4,
            control_height_sm=26,
            control_height_md=32,
            control_height_lg=38,
            row_height_px=28,
            table_header_px=26,
            padding_x_px=8,
            padding_y_px=4,
            gap_px=8,
            card_padding_px=12,
            panel_padding_px=12,
            section_gap_px=16,
            font_scale=0.9375,
            padding_x=1,
            padding_y=0,
            gap=1,
            section_gap=1,
            card_padding=1,
            panel_padding=1,
            control_height=1,
            input_height=1,
            button_height=1,
            row_height=1,
            table_header_height=1,
            header_padding_x=1,
            header_padding_y=0,
            footer_padding_x=1,
            footer_padding_y=0,
            toast_padding_x=1,
            toast_padding_y=0,
            modal_padding=1,
            modal_padding_x=1,
            modal_padding_y=1,
        ),
        Density.COMFORTABLE: DensityMetrics(
            density=Density.COMFORTABLE,
            label="Comfortable",
            description="Default balance of information density and breathing room.",
            space_unit_px=4,
            control_height_sm=30,
            control_height_md=36,
            control_height_lg=42,
            row_height_px=36,
            table_header_px=32,
            padding_x_px=12,
            padding_y_px=8,
            gap_px=12,
            card_padding_px=16,
            panel_padding_px=20,
            section_gap_px=24,
            font_scale=1.0,
            padding_x=2,
            padding_y=1,
            gap=1,
            section_gap=2,
            card_padding=2,
            panel_padding=2,
            control_height=3,
            input_height=3,
            button_height=3,
            row_height=1,
            table_header_height=1,
            header_padding_x=2,
            header_padding_y=1,
            footer_padding_x=2,
            footer_padding_y=1,
            toast_padding_x=2,
            toast_padding_y=1,
            modal_padding=2,
            modal_padding_x=2,
            modal_padding_y=1,
        ),
    }
)


def density_metrics(density: Union[Density, str] = Density.COMFORTABLE) -> DensityMetrics:
    """Return metrics for ``compact`` or ``comfortable`` density."""
    return DENSITY_METRICS[Density.parse(density)]


#: z-index stacking order (matches studio tokens.css).
Z_LAYERS: Mapping[str, int] = MappingProxyType(
    {
        "base": 0,
        "sticky": 100,
        "sidebar": 200,
        "panel": 250,
        "topbar": 300,
        "popover": 600,
        "palette": 800,
        "modal": 900,
        "toast": 1000,
        "tooltip": 1100,
    }
)


# ---------------------------------------------------------------------------
# Layout metrics
# ---------------------------------------------------------------------------

BREAKPOINTS: Mapping[str, int] = MappingProxyType(
    {
        "mobile": 820,
        "tablet": 900,
        "panel_overlay": 1100,
        "wide": 1400,
        # Terminal column breakpoints (docs/spec/cli-theme.md §5)
        "narrow": 60,
        "compact": 72,
        "standard": 80,
        "comfortable": 100,
        "wide_terminal": 140,
    }
)


@dataclass(frozen=True, slots=True)
class LayoutMetrics:
    """Chrome sizes shared by browser and terminal shells."""

    topbar_height_px: int = 56
    statusbar_height_px: int = 28
    sidebar_width_px: int = 244
    sidebar_collapsed_px: int = 68
    context_width_px: int = 332
    topbar_rows: int = 2
    statusbar_rows: int = 1
    breadcrumb_rows: int = 1
    key_hint_rows: int = 1
    tab_rows: int = 2
    sidebar_cols: int = 26
    sidebar_min_cols: int = 24
    sidebar_max_cols: int = 32
    sidebar_rail_cols: int = 4
    context_cols: int = 34
    context_min_cols: int = 32
    context_max_cols: int = 40
    main_min_cols: int = 40
    min_cols: int = 48
    min_rows: int = 16
    comfortable_cols: int = 80
    comfortable_rows: int = 24
    compact_cols: int = 60
    compact_rows: int = 20
    modal_confirm_cols: int = 72
    modal_help_cols: int = 88
    palette_cols: int = 84
    toast_cols: int = 38
    gutter_standard: int = 1
    gutter_wide: int = 2

    def gutter(self, columns: int) -> int:
        if columns < 60:
            return 0
        if columns >= 100:
            return 2
        return 1

    def modal_width(self, columns: int, *, help: bool = False) -> int:
        cap = self.modal_help_cols if help else self.modal_confirm_cols
        return max(20, min(cap, columns - 4))

    def palette_width(self, columns: int) -> int:
        return max(24, min(self.palette_cols, columns - 4))

    def toast_width(self, columns: int) -> int:
        return max(16, min(self.toast_cols, columns - 12))

    def sidebar_width(self, columns: int) -> int:
        if columns < 60:
            return 0
        if columns < 100:
            return self.sidebar_rail_cols
        return self.sidebar_cols

    def context_width(self, columns: int, *, visible: bool = True) -> int:
        if not visible or columns < 110:
            return 0
        return min(self.context_cols, max(0, columns - self.sidebar_width(columns) - self.main_min_cols))

    def as_dict(self) -> dict[str, int]:
        return {name: getattr(self, name) for name in self.__dataclass_fields__}


LAYOUT = LayoutMetrics()


def layout_metrics() -> LayoutMetrics:
    return LAYOUT


def modal_width(columns: int, *, help: bool = False) -> int:
    return LAYOUT.modal_width(columns, help=help)


def palette_width(columns: int) -> int:
    return LAYOUT.palette_width(columns)


def toast_width(columns: int) -> int:
    return LAYOUT.toast_width(columns)
