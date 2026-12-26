"""Raw palettes, semantic themes and terminal-tier resolution for QWAN.

``tokens.py`` defines the value types and role names; this module supplies the
QWAN "dark lab" visual language (mirroring the studio tokens), its light and
high-contrast variants, raw colour ramps, curated ANSI-16 fallbacks, and the
translation from semantic roles to Rich/Textual-ready styles for each terminal
colour capability tier (truecolor, 256, 16, monochrome).

All colours are :class:`~design.tokens.tokens.Color` values.  Translucent
semantic roles (soft fills, borders, hover washes) must be composited over a
surface before rendering; use :func:`composite_background_for` and
:func:`resolve_semantic` for that.  Consumers should prefer semantic roles in
widgets and reserve raw palette ramps for charts, graphs, and gradients.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, fields
from types import MappingProxyType
from typing import Optional, Union

from .tokens import (
    ANSI16_NAMES,
    ANSI16_RGB,
    Color,
    ColorTier,
    Gradient,
    GradientDirection,
    GradientStop,
    SemanticToken,
    ThemeName,
    parse_color,
    theme_name,
)

__all__ = [
    "ANSI16_TOKEN_OVERRIDES",
    "PALETTE",
    "RAW_PALETTES",
    "SEMANTIC_GROUPS",
    "SemanticColors",
    "TerminalStyle",
    "THEME_SEMANTIC",
    "THEME_SPECS",
    "ThemeSpec",
    "all_theme_gradients",
    "ansi16_index_for",
    "composite_background_for",
    "get_semantic",
    "mono_attrs_for",
    "mono_hex_for",
    "quantize_color",
    "raw_color",
    "raw_palette",
    "resolve_semantic",
    "semantic_map",
    "semantic_terminal_styles",
    "state_colors",
    "terminal_style",
    "theme_gradient",
    "theme_semantic",
    "tier_hex",
]


def _hex(value: str) -> Color:
    return parse_color(value)


def _rgba(hex_color: str, alpha: float) -> Color:
    return parse_color(hex_color).with_alpha(alpha)


# ---------------------------------------------------------------------------
# Raw palettes (light 50 -> dark 950 ramps)
# ---------------------------------------------------------------------------

_RAW_PALETTES: dict[str, dict[str, Color]] = {
    "ink": {
        "50": _hex("#f4f7fb"),
        "100": _hex("#e8eef6"),
        "200": _hex("#cbd6e3"),
        "300": _hex("#9aa9bd"),
        "400": _hex("#6f7f94"),
        "500": _hex("#4a5a6f"),
        "600": _hex("#2f3d50"),
        "700": _hex("#182331"),
        "800": _hex("#0f1620"),
        "900": _hex("#0b111a"),
        "950": _hex("#080c12"),
    },
    "paper": {
        "50": _hex("#fbfcfe"),
        "100": _hex("#f7f9fc"),
        "150": _hex("#eef2f6"),
        "200": _hex("#e7edf3"),
        "300": _hex("#d7e0ea"),
        "400": _hex("#bcc9d8"),
        "500": _hex("#98a8ba"),
    },
    "mint": {
        "50": _hex("#ecfdf8"),
        "100": _hex("#d1faee"),
        "200": _hex("#a5f3dc"),
        "300": _hex("#7cefd6"),
        "400": _hex("#57e3c2"),
        "500": _hex("#2ec9aa"),
        "600": _hex("#078672"),
        "700": _hex("#066c5c"),
        "800": _hex("#075548"),
        "900": _hex("#06443b"),
    },
    "sky": {
        "50": _hex("#edf7ff"),
        "100": _hex("#d6ecff"),
        "200": _hex("#b0dcff"),
        "300": _hex("#8bcbff"),
        "400": _hex("#62b6ff"),
        "500": _hex("#349be8"),
        "600": _hex("#1668c7"),
        "700": _hex("#11529c"),
        "800": _hex("#0d3e75"),
        "900": _hex("#0a2d54"),
    },
    "violet": {
        "50": _hex("#f4f1ff"),
        "100": _hex("#e7e0ff"),
        "200": _hex("#d1c4ff"),
        "300": _hex("#b49cff"),
        "400": _hex("#9a7cf5"),
        "500": _hex("#7d5fe0"),
        "600": _hex("#6b4fd8"),
        "700": _hex("#5538b8"),
        "800": _hex("#40298f"),
        "900": _hex("#2d1c66"),
    },
    "amber": {
        "50": _hex("#fff9ec"),
        "100": _hex("#fef0cf"),
        "200": _hex("#fde0a1"),
        "300": _hex("#f9cf7a"),
        "400": _hex("#f6be5c"),
        "500": _hex("#e5a23a"),
        "600": _hex("#a8620a"),
        "700": _hex("#85500c"),
        "800": _hex("#633c0c"),
        "900": _hex("#452a09"),
    },
    "rose": {
        "50": _hex("#fff0f5"),
        "100": _hex("#ffe0ea"),
        "200": _hex("#ffc4d4"),
        "300": _hex("#ffa8bd"),
        "400": _hex("#ff8fab"),
        "500": _hex("#f06a8e"),
        "600": _hex("#c73b74"),
        "700": _hex("#9c2e5a"),
        "800": _hex("#742244"),
        "900": _hex("#501731"),
    },
    "coral": {
        "50": _hex("#fff1f2"),
        "100": _hex("#ffe0e3"),
        "200": _hex("#ffc2c9"),
        "300": _hex("#ff9da7"),
        "400": _hex("#ff7f8a"),
        "500": _hex("#ff6f7f"),
        "600": _hex("#d94a5c"),
        "700": _hex("#b03645"),
        "800": _hex("#832834"),
        "900": _hex("#5c1c25"),
    },
    "orange": {
        "50": _hex("#fff5ed"),
        "100": _hex("#ffe7d4"),
        "200": _hex("#ffcfae"),
        "300": _hex("#ffb585"),
        "400": _hex("#ff9e64"),
        "500": _hex("#e67e42"),
        "600": _hex("#c2521a"),
        "700": _hex("#9a3f14"),
        "800": _hex("#702d0f"),
        "900": _hex("#4c1e0a"),
    },
    "emerald": {
        "50": _hex("#ecfdf4"),
        "100": _hex("#d1fae3"),
        "200": _hex("#a5f3c8"),
        "300": _hex("#73e9ac"),
        "400": _hex("#47df9a"),
        "500": _hex("#22c07c"),
        "600": _hex("#0f8a5f"),
        "700": _hex("#0b6e4c"),
        "800": _hex("#08543a"),
        "900": _hex("#063d2b"),
    },
    "slate": {
        "50": _hex("#f8fafc"),
        "100": _hex("#f1f5f9"),
        "200": _hex("#e2e8f0"),
        "300": _hex("#cbd5e1"),
        "400": _hex("#94a3b8"),
        "500": _hex("#64748b"),
        "600": _hex("#475569"),
        "700": _hex("#334155"),
        "800": _hex("#1e293b"),
        "900": _hex("#0f172a"),
        "950": _hex("#020617"),
    },
}

RAW_PALETTES: Mapping[str, Mapping[str, Color]] = MappingProxyType(
    {family: MappingProxyType(ramp) for family, ramp in _RAW_PALETTES.items()}
)
PALETTE = RAW_PALETTES


def raw_palette(family: str) -> Mapping[str, Color]:
    """Return a raw colour ramp (``ink``, ``paper``, ``mint``, ``sky`` ...)."""
    try:
        return RAW_PALETTES[family.strip().lower()]
    except KeyError as exc:
        raise KeyError(f"Unknown palette family {family!r}; expected one of {', '.join(RAW_PALETTES)}") from exc


def raw_color(family: str, step: Union[str, int]) -> Color:
    """Return one step from a raw ramp, e.g. ``raw_color("mint", 400)``."""
    ramp = raw_palette(family)
    key = str(step)
    try:
        return ramp[key]
    except KeyError as exc:
        raise KeyError(f"Palette {family!r} has no step {step!r}; expected one of {', '.join(ramp)}") from exc


# ---------------------------------------------------------------------------
# Theme metadata
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ThemeSpec:
    """Human-readable metadata for a theme."""

    name: ThemeName
    label: str
    is_dark: bool
    color_scheme: str
    description: str

    @property
    def css_class(self) -> str:
        return self.name.css_class


THEME_SPECS: Mapping[ThemeName, ThemeSpec] = MappingProxyType(
    {
        ThemeName.DARK: ThemeSpec(
            name=ThemeName.DARK,
            label="QWAN Dark Lab",
            is_dark=True,
            color_scheme="dark",
            description="Default deep-ink lab theme with mint signal accent.",
        ),
        ThemeName.LIGHT: ThemeSpec(
            name=ThemeName.LIGHT,
            label="QWAN Light Lab",
            is_dark=False,
            color_scheme="light",
            description="Paper-toned daylight theme with teal signal accent.",
        ),
        ThemeName.HIGH_CONTRAST: ThemeSpec(
            name=ThemeName.HIGH_CONTRAST,
            label="QWAN High Contrast",
            is_dark=True,
            color_scheme="dark",
            description="Accessibility theme: black canvas, white ink, yellow signal.",
        ),
    }
)


# ---------------------------------------------------------------------------
# Semantic colours
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SemanticColors:
    """Complete semantic colour table for one theme (all roles required)."""

    background: Color
    background_alt: Color
    surface: Color
    surface_raised: Color
    elevated: Color
    inset: Color
    hover: Color
    active: Color
    overlay: Color
    border_subtle: Color
    border: Color
    border_strong: Color
    border_accent: Color
    text: Color
    text_muted: Color
    text_subtle: Color
    text_inverse: Color
    text_on_accent: Color
    link: Color
    accent: Color
    accent_hover: Color
    accent_pressed: Color
    accent_contrast: Color
    accent_soft: Color
    accent_border: Color
    accent_glow: Color
    neutral: Color
    neutral_soft: Color
    info: Color
    info_soft: Color
    success: Color
    success_soft: Color
    warning: Color
    warning_soft: Color
    error: Color
    error_soft: Color
    muted: Color
    muted_soft: Color
    focus: Color
    focus_soft: Color
    selection: Color
    scrollbar: Color
    scrollbar_hover: Color
    scrollbar_track: Color
    shadow: Color
    code_bg: Color
    code_header_bg: Color
    code_border: Color
    code_text: Color
    code_muted: Color
    code_keyword: Color
    code_string: Color
    code_number: Color
    code_comment: Color
    graph_canvas: Color
    graph_grid: Color
    graph_edge: Color
    graph_edge_active: Color
    graph_selection: Color
    graph_node_input: Color
    graph_node_op: Color
    graph_node_weights: Color
    graph_node_attention: Color
    graph_node_activation: Color
    graph_node_output: Color
    graph_node_control: Color
    graph_node_const: Color

    def get(self, token: Union[SemanticToken, str]) -> Color:
        """Fetch a role by enum or name (aliases such as ``warn`` accepted)."""
        key = SemanticToken.parse(token).value
        return getattr(self, key)

    def as_dict(self) -> dict[str, Color]:
        return {token.value: getattr(self, token.value) for token in SemanticToken}

    def __getitem__(self, token: Union[SemanticToken, str]) -> Color:
        return self.get(token)


SEMANTIC_GROUPS: Mapping[str, tuple[str, ...]] = MappingProxyType(
    {
        "surface": ("background", "background_alt", "surface", "surface_raised", "elevated", "inset", "hover", "active", "overlay"),
        "border": ("border_subtle", "border", "border_strong", "border_accent"),
        "text": ("text", "text_muted", "text_subtle", "text_inverse", "text_on_accent", "link"),
        "brand": ("accent", "accent_hover", "accent_pressed", "accent_contrast", "accent_soft", "accent_border", "accent_glow"),
        "state": ("neutral", "neutral_soft", "info", "info_soft", "success", "success_soft", "warning", "warning_soft", "error", "error_soft", "muted", "muted_soft", "focus", "focus_soft"),
        "code": ("code_bg", "code_header_bg", "code_border", "code_text", "code_muted", "code_keyword", "code_string", "code_number", "code_comment"),
        "graph": ("graph_canvas", "graph_grid", "graph_edge", "graph_edge_active", "graph_selection", "graph_node_input", "graph_node_op", "graph_node_weights", "graph_node_attention", "graph_node_activation", "graph_node_output", "graph_node_control", "graph_node_const"),
        "chrome": ("selection", "scrollbar", "scrollbar_hover", "scrollbar_track", "shadow"),
    }
)


_DARK_SPEC: dict[str, str] = {
    "background": "#080c12",
    "background_alt": "#0b111a",
    "surface": "#0f1620",
    "surface_raised": "#131c28",
    "elevated": "#182331",
    "inset": "#0a1018",
    "hover": "rgba(148, 180, 214, 0.08)",
    "active": "rgba(87, 227, 194, 0.10)",
    "overlay": "rgba(3, 6, 10, 0.74)",
    "border_subtle": "rgba(148, 180, 214, 0.10)",
    "border": "rgba(148, 180, 214, 0.16)",
    "border_strong": "rgba(148, 180, 214, 0.28)",
    "border_accent": "rgba(87, 227, 194, 0.42)",
    "text": "#e8eef6",
    "text_muted": "#9aa9bd",
    "text_subtle": "#6f7f94",
    "text_inverse": "#06110f",
    "text_on_accent": "#05201a",
    "link": "#62b6ff",
    "accent": "#57e3c2",
    "accent_hover": "#72eed1",
    "accent_pressed": "#3cc9a9",
    "accent_contrast": "#05201a",
    "accent_soft": "rgba(87, 227, 194, 0.12)",
    "accent_border": "rgba(87, 227, 194, 0.32)",
    "accent_glow": "rgba(87, 227, 194, 0.24)",
    "neutral": "#94a3b8",
    "neutral_soft": "rgba(148, 180, 214, 0.10)",
    "info": "#62b6ff",
    "info_soft": "rgba(98, 182, 255, 0.12)",
    "success": "#47df9a",
    "success_soft": "rgba(71, 223, 154, 0.12)",
    "warning": "#f6be5c",
    "warning_soft": "rgba(246, 190, 92, 0.13)",
    "error": "#ff6f7f",
    "error_soft": "rgba(255, 111, 127, 0.12)",
    "muted": "#6f7f94",
    "muted_soft": "rgba(148, 180, 214, 0.08)",
    "focus": "#7cefd6",
    "focus_soft": "rgba(124, 239, 214, 0.22)",
    "selection": "rgba(87, 227, 194, 0.26)",
    "scrollbar": "rgba(148, 180, 214, 0.22)",
    "scrollbar_hover": "rgba(148, 180, 214, 0.38)",
    "scrollbar_track": "transparent",
    "shadow": "rgba(2, 6, 12, 0.55)",
    "code_bg": "#070c12",
    "code_header_bg": "#0c131d",
    "code_border": "rgba(148, 180, 214, 0.14)",
    "code_text": "#c9d5e4",
    "code_muted": "#6f8198",
    "code_keyword": "#ff9ac2",
    "code_string": "#9be7b4",
    "code_number": "#f6be5c",
    "code_comment": "#67788e",
    "graph_canvas": "#090f17",
    "graph_grid": "rgba(148, 180, 214, 0.075)",
    "graph_edge": "rgba(148, 180, 214, 0.34)",
    "graph_edge_active": "#57e3c2",
    "graph_selection": "rgba(87, 227, 194, 0.30)",
    "graph_node_input": "#5eb8ff",
    "graph_node_op": "#b49cff",
    "graph_node_weights": "#f7c15c",
    "graph_node_attention": "#ff8fab",
    "graph_node_activation": "#57e3c2",
    "graph_node_output": "#ff9e64",
    "graph_node_control": "#94a3b8",
    "graph_node_const": "#4dd4c6",
}

_LIGHT_SPEC: dict[str, str] = {
    **_DARK_SPEC,
    "background": "#eef2f6",
    "background_alt": "#e7edf3",
    "surface": "#ffffff",
    "surface_raised": "#f7f9fc",
    "elevated": "#ffffff",
    "inset": "#eef2f7",
    "hover": "rgba(15, 42, 66, 0.06)",
    "active": "rgba(7, 134, 114, 0.10)",
    "overlay": "rgba(16, 30, 46, 0.42)",
    "border_subtle": "rgba(20, 45, 70, 0.08)",
    "border": "rgba(20, 45, 70, 0.14)",
    "border_strong": "rgba(20, 45, 70, 0.25)",
    "border_accent": "rgba(7, 134, 114, 0.40)",
    "text": "#12202f",
    "text_muted": "#4f6176",
    "text_subtle": "#718197",
    "text_inverse": "#ffffff",
    "text_on_accent": "#ffffff",
    "link": "#1668c7",
    "accent": "#078672",
    "accent_hover": "#0a9a83",
    "accent_pressed": "#066c5c",
    "accent_contrast": "#ffffff",
    "accent_soft": "rgba(7, 134, 114, 0.10)",
    "accent_border": "rgba(7, 134, 114, 0.30)",
    "accent_glow": "rgba(7, 134, 114, 0.18)",
    "neutral": "#52657a",
    "neutral_soft": "rgba(20, 45, 70, 0.07)",
    "info": "#1668c7",
    "info_soft": "rgba(22, 104, 199, 0.10)",
    "success": "#0f8a5f",
    "success_soft": "rgba(15, 138, 95, 0.10)",
    "warning": "#a8620a",
    "warning_soft": "rgba(168, 98, 10, 0.11)",
    "error": "#c72f45",
    "error_soft": "rgba(199, 47, 69, 0.10)",
    "muted": "#718197",
    "muted_soft": "rgba(20, 45, 70, 0.07)",
    "focus": "#078672",
    "focus_soft": "rgba(7, 134, 114, 0.20)",
    "selection": "rgba(7, 134, 114, 0.20)",
    "scrollbar": "rgba(20, 45, 70, 0.20)",
    "scrollbar_hover": "rgba(20, 45, 70, 0.36)",
    "scrollbar_track": "transparent",
    "shadow": "rgba(24, 39, 58, 0.22)",
    "code_bg": "#0c1420",
    "code_header_bg": "#101a28",
    "code_border": "rgba(20, 45, 70, 0.20)",
    "code_text": "#d5e0ee",
    "code_muted": "#7b8da4",
    "code_keyword": "#ff9ac2",
    "code_string": "#9be7b4",
    "code_number": "#f6be5c",
    "code_comment": "#75869c",
    "graph_canvas": "#f7f9fc",
    "graph_grid": "rgba(20, 45, 70, 0.06)",
    "graph_edge": "rgba(20, 45, 70, 0.30)",
    "graph_edge_active": "#078672",
    "graph_selection": "rgba(7, 134, 114, 0.22)",
    "graph_node_input": "#1b7fd0",
    "graph_node_op": "#6b4fd8",
    "graph_node_weights": "#a86b08",
    "graph_node_attention": "#c73b74",
    "graph_node_activation": "#078672",
    "graph_node_output": "#c2521a",
    "graph_node_control": "#52657a",
    "graph_node_const": "#0f766e",
}

_HIGH_CONTRAST_SPEC: dict[str, str] = {
    **_DARK_SPEC,
    "background": "#000000",
    "background_alt": "#050505",
    "surface": "#0a0a0a",
    "surface_raised": "#121212",
    "elevated": "#1a1a1a",
    "inset": "#000000",
    "hover": "rgba(255, 255, 255, 0.18)",
    "active": "rgba(255, 225, 77, 0.22)",
    "overlay": "rgba(0, 0, 0, 0.86)",
    "border_subtle": "rgba(255, 255, 255, 0.32)",
    "border": "rgba(255, 255, 255, 0.52)",
    "border_strong": "rgba(255, 255, 255, 0.78)",
    "border_accent": "rgba(255, 225, 77, 0.85)",
    "text": "#ffffff",
    "text_muted": "#e0e0e0",
    "text_subtle": "#b8b8b8",
    "text_inverse": "#000000",
    "text_on_accent": "#000000",
    "link": "#7fd6ff",
    "accent": "#ffe14d",
    "accent_hover": "#fff09a",
    "accent_pressed": "#ffd000",
    "accent_contrast": "#000000",
    "accent_soft": "rgba(255, 225, 77, 0.20)",
    "accent_border": "rgba(255, 225, 77, 0.80)",
    "accent_glow": "rgba(255, 225, 77, 0.35)",
    "neutral": "#d0d0d0",
    "neutral_soft": "rgba(255, 255, 255, 0.16)",
    "info": "#6fdcff",
    "info_soft": "rgba(111, 220, 255, 0.20)",
    "success": "#5dff9b",
    "success_soft": "rgba(93, 255, 155, 0.20)",
    "warning": "#ffd166",
    "warning_soft": "rgba(255, 209, 102, 0.22)",
    "error": "#ff6b81",
    "error_soft": "rgba(255, 107, 129, 0.22)",
    "muted": "#b8b8b8",
    "muted_soft": "rgba(255, 255, 255, 0.12)",
    "focus": "#ffd400",
    "focus_soft": "rgba(255, 212, 0, 0.32)",
    "selection": "rgba(255, 225, 77, 0.35)",
    "scrollbar": "rgba(255, 255, 255, 0.50)",
    "scrollbar_hover": "rgba(255, 255, 255, 0.78)",
    "scrollbar_track": "transparent",
    "shadow": "rgba(0, 0, 0, 0.85)",
    "code_bg": "#000000",
    "code_header_bg": "#101010",
    "code_border": "rgba(255, 255, 255, 0.42)",
    "code_text": "#ffffff",
    "code_muted": "#c0c0c0",
    "code_keyword": "#ffb3d1",
    "code_string": "#a8ffc4",
    "code_number": "#ffe08a",
    "code_comment": "#9e9e9e",
    "graph_canvas": "#000000",
    "graph_grid": "rgba(255, 255, 255, 0.16)",
    "graph_edge": "rgba(255, 255, 255, 0.62)",
    "graph_edge_active": "#ffe14d",
    "graph_selection": "rgba(255, 225, 77, 0.40)",
    "graph_node_input": "#7fd6ff",
    "graph_node_op": "#d4b8ff",
    "graph_node_weights": "#ffe08a",
    "graph_node_attention": "#ff9fbc",
    "graph_node_activation": "#5dff9b",
    "graph_node_output": "#ffb07a",
    "graph_node_control": "#e0e0e0",
    "graph_node_const": "#8fffe8",
}


def _build_semantics(spec: Mapping[str, str], label: str) -> SemanticColors:
    expected = {field.name for field in fields(SemanticColors)}
    provided = set(spec)
    missing = sorted(expected - provided)
    extra = sorted(provided - expected)
    if missing or extra:
        raise ValueError(f"Semantic spec {label} mismatch: missing={missing} extra={extra}")
    return SemanticColors(**{key: parse_color(value) for key, value in spec.items()})


THEME_SEMANTIC: Mapping[ThemeName, SemanticColors] = MappingProxyType(
    {
        ThemeName.DARK: _build_semantics(_DARK_SPEC, "dark"),
        ThemeName.LIGHT: _build_semantics(_LIGHT_SPEC, "light"),
        ThemeName.HIGH_CONTRAST: _build_semantics(_HIGH_CONTRAST_SPEC, "high-contrast"),
    }
)


def theme_semantic(theme: Union[ThemeName, str, None] = None) -> SemanticColors:
    """Return the semantic colour table for ``theme`` (default dark)."""
    return THEME_SEMANTIC[theme_name(theme)]


get_semantic = theme_semantic


def semantic_map(theme: Union[ThemeName, str, None] = None) -> dict[str, Color]:
    """Return a plain ``name -> Color`` dictionary for a theme."""
    return theme_semantic(theme).as_dict()


def state_colors(theme: Union[ThemeName, str, None] = None) -> dict[str, Color]:
    """Return the canonical state palette (solid and soft variants)."""
    sem = theme_semantic(theme)
    return {
        "accent": sem.accent,
        "neutral": sem.neutral,
        "info": sem.info,
        "info_soft": sem.info_soft,
        "success": sem.success,
        "success_soft": sem.success_soft,
        "warning": sem.warning,
        "warning_soft": sem.warning_soft,
        "error": sem.error,
        "error_soft": sem.error_soft,
        "muted": sem.muted,
        "muted_soft": sem.muted_soft,
        "focus": sem.focus,
        "focus_soft": sem.focus_soft,
    }


def composite_background_for(
    token: Union[SemanticToken, str],
    theme: Union[ThemeName, str, None] = None,
) -> Color:
    """Pick the opaque surface a translucent role should be composited over."""
    key = SemanticToken.parse(token).value
    sem = theme_semantic(theme)
    if key in {
        "graph_grid", "graph_edge", "graph_selection", "graph_canvas",
        "graph_node_input", "graph_node_op", "graph_node_weights",
        "graph_node_attention", "graph_node_activation", "graph_node_output",
        "graph_node_control", "graph_node_const",
    }:
        return sem.graph_canvas
    if key in {"code_bg", "code_header_bg", "code_border", "code_text", "code_muted",
               "code_keyword", "code_string", "code_number", "code_comment"}:
        return sem.code_bg
    if key in {"text_inverse", "text_on_accent", "accent_contrast"}:
        return sem.accent
    return sem.background


def resolve_semantic(
    token: Union[SemanticToken, str],
    theme: Union[ThemeName, str, None] = None,
    *,
    on: Optional[Union[Color, str]] = None,
) -> Color:
    """Return an opaque colour for ``token`` composited over its surface."""
    sem = theme_semantic(theme)
    color = sem.get(token)
    if color.is_opaque:
        return color
    background = parse_color(on) if on is not None else composite_background_for(token, theme)
    return color.composite(background)


# ---------------------------------------------------------------------------
# Terminal tiers
# ---------------------------------------------------------------------------

# Curated ANSI-16 roles. Anything not listed falls back to nearest-colour.
_DARK_ANSI16: dict[str, int] = {
    "background": 0, "background_alt": 0, "surface": 0, "surface_raised": 0,
    "elevated": 0, "inset": 0, "overlay": 0, "hover": 8, "active": 14,
    "border_subtle": 8, "border": 8, "border_strong": 7, "border_accent": 14,
    "text": 15, "text_muted": 7, "text_subtle": 8, "text_inverse": 0,
    "text_on_accent": 0, "accent": 14, "accent_hover": 14, "accent_pressed": 6,
    "accent_contrast": 0, "accent_soft": 6, "accent_border": 14, "accent_glow": 14,
    "neutral": 7, "neutral_soft": 8, "info": 12, "info_soft": 12,
    "success": 10, "success_soft": 10, "warning": 11, "warning_soft": 11,
    "error": 9, "error_soft": 9, "muted": 8, "muted_soft": 8,
    "focus": 14, "focus_soft": 14, "selection": 6, "scrollbar": 8,
    "scrollbar_hover": 7, "shadow": 0, "code_bg": 0, "code_header_bg": 0,
    "code_border": 8, "code_text": 7, "code_muted": 8, "code_keyword": 13,
    "code_string": 10, "code_number": 11, "code_comment": 8,
    "graph_canvas": 0, "graph_grid": 8, "graph_edge": 8, "graph_edge_active": 14,
    "graph_selection": 6, "graph_node_input": 12, "graph_node_op": 13,
    "graph_node_weights": 11, "graph_node_attention": 13, "graph_node_activation": 14,
    "graph_node_output": 9, "graph_node_control": 7, "graph_node_const": 14,
}

_LIGHT_ANSI16: dict[str, int] = {
    **_DARK_ANSI16,
    "background": 15, "background_alt": 15, "surface": 15, "surface_raised": 15,
    "elevated": 15, "inset": 7, "overlay": 8, "hover": 7, "active": 6,
    "border_subtle": 8, "border": 8, "border_strong": 0, "border_accent": 6,
    "text": 0, "text_muted": 8, "text_subtle": 8, "text_inverse": 15,
    "text_on_accent": 15, "accent": 6, "accent_hover": 6, "accent_pressed": 6,
    "accent_contrast": 15, "accent_soft": 6, "accent_border": 6, "accent_glow": 6,
    "neutral": 8, "neutral_soft": 7, "info": 4, "info_soft": 4,
    "success": 2, "success_soft": 2, "warning": 3, "warning_soft": 3,
    "error": 1, "error_soft": 1, "muted": 8, "muted_soft": 7,
    "focus": 6, "focus_soft": 6, "selection": 6, "scrollbar": 8,
    "scrollbar_hover": 8, "shadow": 8, "code_bg": 0, "code_header_bg": 0,
    "code_border": 8, "code_text": 7, "code_muted": 8, "code_keyword": 13,
    "code_string": 10, "code_number": 11, "code_comment": 8,
    "graph_canvas": 15, "graph_grid": 7, "graph_edge": 8, "graph_edge_active": 6,
    "graph_selection": 6, "graph_node_input": 4, "graph_node_op": 5,
    "graph_node_weights": 3, "graph_node_attention": 5, "graph_node_activation": 6,
    "graph_node_output": 3, "graph_node_control": 8, "graph_node_const": 6,
}

_HC_ANSI16: dict[str, int] = {
    **_DARK_ANSI16,
    "background": 0, "background_alt": 0, "surface": 0, "surface_raised": 0,
    "elevated": 8, "inset": 0, "border": 15, "border_strong": 15,
    "border_subtle": 7, "border_accent": 11, "text": 15, "text_muted": 15,
    "text_subtle": 7, "accent": 11, "accent_hover": 11, "accent_pressed": 11,
    "accent_contrast": 0, "focus": 11, "focus_soft": 11, "selection": 11,
    "success": 10, "warning": 11, "error": 9, "info": 14, "link": 14,
    "graph_edge_active": 11, "graph_node_activation": 10, "graph_node_const": 14,
}

ANSI16_TOKEN_OVERRIDES: Mapping[ThemeName, Mapping[str, int]] = MappingProxyType(
    {
        ThemeName.DARK: MappingProxyType(_DARK_ANSI16),
        ThemeName.LIGHT: MappingProxyType(_LIGHT_ANSI16),
        ThemeName.HIGH_CONTRAST: MappingProxyType(_HC_ANSI16),
    }
)


def ansi16_index_for(
    token: Union[SemanticToken, str],
    theme: Union[ThemeName, str, None] = None,
    *,
    on: Optional[Union[Color, str]] = None,
) -> int:
    """Curated ANSI-16 index for a semantic token (falls back to nearest)."""
    theme_name_value = theme_name(theme)
    key = SemanticToken.parse(token).value
    overrides = ANSI16_TOKEN_OVERRIDES[theme_name_value]
    if key in overrides:
        return overrides[key]
    color = resolve_semantic(key, theme_name_value, on=on)
    return color.to_ansi16()


def quantize_color(
    color: Color,
    tier: Union[ColorTier, str],
    *,
    background: Optional[Color] = None,
) -> Color:
    """Quantise an opaque colour to the palette available in ``tier``."""
    tier_value = ColorTier.parse(tier)
    resolved = color.opaque(background if background is not None else Color(0, 0, 0, 1.0))
    if tier_value is ColorTier.TRUECOLOR:
        return resolved
    if tier_value is ColorTier.ANSI256:
        return Color.from_ansi256(resolved.to_ansi256())
    if tier_value is ColorTier.ANSI16:
        return Color.from_ansi16(resolved.to_ansi16())
    return resolved


_MONO_BG_DARK = Color(0, 0, 0, 1.0)
_MONO_FG_DARK = Color(255, 255, 255, 1.0)
_MONO_MUTED_DARK = Color(192, 192, 192, 1.0)
_MONO_SUBTLE_DARK = Color(144, 144, 144, 1.0)
_MONO_BORDER_DARK = Color(128, 128, 128, 1.0)


def mono_hex_for(
    token: Union[SemanticToken, str],
    theme: Union[ThemeName, str, None] = None,
) -> Color:
    """Grayscale stand-in for a semantic token in monochrome terminals."""
    theme_value = theme_name(theme)
    key = SemanticToken.parse(token).value
    dark = theme_value.is_dark
    bg = _MONO_BG_DARK if dark else Color(255, 255, 255, 1.0)
    fg = _MONO_FG_DARK if dark else Color(0, 0, 0, 1.0)
    muted = _MONO_MUTED_DARK if dark else Color(64, 64, 64, 1.0)
    subtle = _MONO_SUBTLE_DARK if dark else Color(112, 112, 112, 1.0)
    border = _MONO_BORDER_DARK if dark else Color(128, 128, 128, 1.0)
    if key in {
        "background", "background_alt", "surface", "surface_raised", "elevated",
        "inset", "overlay", "code_bg", "code_header_bg", "graph_canvas", "shadow",
        "scrollbar_track",
    }:
        return bg
    if key in {"text", "text_inverse", "text_on_accent", "code_text", "graph_edge"}:
        return fg
    if key in {"text_muted", "muted", "muted_soft"}:
        return muted
    if key in {"text_subtle", "code_muted", "code_comment", "graph_grid"}:
        return subtle
    if key.startswith("border") or key.startswith("code_border") or key in {"scrollbar", "scrollbar_hover"}:
        return border
    if key in {"hover", "active", "selection", "accent_soft", "focus_soft", "graph_selection"} or key.endswith("_soft"):
        return subtle
    return fg


def tier_hex(
    token: Union[SemanticToken, str],
    theme: Union[ThemeName, str, None] = None,
    tier: Union[ColorTier, str] = ColorTier.TRUECOLOR,
    *,
    on: Optional[Union[Color, str]] = None,
) -> str:
    """Hex colour for a semantic token in the given capability tier.

    Truecolor keeps the exact composited colour; 256 and 16 quantise; mono
    maps to a readable grayscale stand-in.  ``transparent`` roles stay
    ``"transparent"``.
    """
    theme_value = theme_name(theme)
    tier_value = ColorTier.parse(tier)
    key = SemanticToken.parse(token).value
    sem = theme_semantic(theme_value)
    raw = sem.get(key)
    if raw.is_transparent:
        return "transparent"
    if tier_value is ColorTier.MONOCHROME:
        return mono_hex_for(key, theme_value).hex_rgb
    bg = parse_color(on) if on is not None else composite_background_for(key, theme_value)
    resolved = resolve_semantic(key, theme_value, on=bg)
    if tier_value is ColorTier.TRUECOLOR:
        return resolved.hex_rgb
    if tier_value is ColorTier.ANSI256:
        return Color.from_ansi256(resolved.to_ansi256()).hex_rgb
    index = ansi16_index_for(key, theme_value, on=bg)
    r, g, b = ANSI16_RGB[index]
    return Color(r, g, b, 1.0).hex_rgb


# ---------------------------------------------------------------------------
# Rich / Textual terminal styles
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class TerminalStyle:
    """A foreground/background colour plus Rich attribute flags."""

    fg: Optional[str] = None
    bg: Optional[str] = None
    bold: bool = False
    dim: bool = False
    italic: bool = False
    underline: bool = False
    reverse: bool = False
    strike: bool = False

    def attributes(self) -> tuple[str, ...]:
        flags = (
            ("bold", self.bold),
            ("dim", self.dim),
            ("italic", self.italic),
            ("underline", self.underline),
            ("reverse", self.reverse),
            ("strike", self.strike),
        )
        return tuple(name for name, enabled in flags if enabled)

    def rich_style(self) -> str:
        """Render as a Rich style string (e.g. ``"bold #ff6f7f on #080c12"``)."""
        parts: list[str] = list(self.attributes())
        if self.fg:
            parts.append(self.fg)
        if self.bg:
            parts.append(f"on {self.bg}")
        return " ".join(parts)

    def textual_style(self) -> str:
        """Render as a Textual/Rich CSS declaration string."""
        parts: list[str] = []
        if self.fg:
            parts.append(f"color: {self.fg}")
        if self.bg:
            parts.append(f"background: {self.bg}")
        attrs = self.attributes()
        if attrs:
            parts.append(f"text-style: {' '.join(attrs)}")
        return "; ".join(parts)


_MONO_ATTR_GROUPS: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (("text_muted", "text_subtle", "muted", "code_muted", "code_comment", "graph_grid", "border_subtle"), ("dim",)),
    (("accent", "accent_hover", "accent_pressed", "link", "info", "focus", "focus_soft", "border_accent", "graph_edge_active", "graph_node_activation"), ("bold",)),
    (("success", "success_soft", "code_string", "graph_node_const"), ("bold",)),
    (("warning", "warning_soft", "code_number", "graph_node_weights"), ("underline",)),
    (("error", "error_soft", "graph_node_attention"), ("bold", "underline")),
    (("hover", "active", "selection", "graph_selection", "scrollbar_hover"), ("reverse",)),
    (("code_keyword",), ("italic",)),
)


def mono_attrs_for(token: Union[SemanticToken, str]) -> tuple[str, ...]:
    """Monochrome attribute fallbacks so roles remain distinguishable."""
    key = SemanticToken.parse(token).value
    for names, attrs in _MONO_ATTR_GROUPS:
        if key in names:
            return attrs
    return ()


def _rich_color(color: Color, tier: ColorTier, index: int) -> str:
    if tier is ColorTier.TRUECOLOR:
        return color.hex_rgb
    if tier is ColorTier.ANSI256:
        return f"color({index})"
    if tier is ColorTier.ANSI16:
        return ANSI16_NAMES[index]
    return ""


def terminal_style(
    token: Union[SemanticToken, str],
    theme: Union[ThemeName, str, None] = None,
    tier: Union[ColorTier, str] = ColorTier.TRUECOLOR,
    *,
    on: Optional[Union[Color, str]] = None,
    include_background: bool = False,
) -> TerminalStyle:
    """Resolve a semantic token into a Rich/Textual-ready :class:`TerminalStyle`.

    In monochrome tiers foreground/background colours are omitted and
    information is conveyed through attribute flags (bold/dim/underline/...).
    """
    theme_value = theme_name(theme)
    tier_value = ColorTier.parse(tier)
    key = SemanticToken.parse(token).value
    if tier_value is ColorTier.MONOCHROME:
        attrs = mono_attrs_for(key)
        return TerminalStyle(
            bold="bold" in attrs,
            dim="dim" in attrs,
            italic="italic" in attrs,
            underline="underline" in attrs,
            reverse="reverse" in attrs,
        )
    sem = theme_semantic(theme_value)
    raw = sem.get(key)
    if raw.is_transparent:
        fg: Optional[str] = None
    else:
        bg_surface = parse_color(on) if on is not None else composite_background_for(key, theme_value)
        resolved = resolve_semantic(key, theme_value, on=bg_surface)
        if tier_value is ColorTier.TRUECOLOR:
            fg = resolved.hex_rgb
        elif tier_value is ColorTier.ANSI256:
            fg = _rich_color(resolved, tier_value, resolved.to_ansi256())
        else:
            fg = ANSI16_NAMES[ansi16_index_for(key, theme_value, on=bg_surface)]
    bg_value: Optional[str] = None
    if include_background:
        surface = parse_color(on) if on is not None else sem.background
        if tier_value is ColorTier.TRUECOLOR:
            bg_value = surface.hex_rgb
        elif tier_value is ColorTier.ANSI256:
            bg_value = _rich_color(surface, tier_value, surface.to_ansi256())
        else:
            bg_value = ANSI16_NAMES[surface.to_ansi16()]
    attrs = ("bold",) if key in {"accent", "focus", "link", "text_on_accent"} else ()
    return TerminalStyle(
        fg=fg,
        bg=bg_value,
        bold="bold" in attrs,
        dim=False,
        italic=key == "code_keyword",
        underline=False,
    )


def semantic_terminal_styles(
    theme: Union[ThemeName, str, None] = None,
    tier: Union[ColorTier, str] = ColorTier.TRUECOLOR,
    *,
    include_background: bool = False,
) -> dict[str, TerminalStyle]:
    """Resolve every canonical semantic token for a theme and tier."""
    return {
        token.value: terminal_style(token, theme, tier, include_background=include_background)
        for token in SemanticToken
    }


# ---------------------------------------------------------------------------
# Theme-aware gradients
# ---------------------------------------------------------------------------

_THEME_GRADIENT_COLORS: dict[ThemeName, dict[str, tuple[Color, ...]]] = {
    ThemeName.DARK: {},
    ThemeName.LIGHT: {
        "aurora": (parse_color("#078672"), parse_color("#1668c7"), parse_color("#6b4fd8")),
        "splash": (parse_color("#078672"), parse_color("#0a9a83"), parse_color("#1668c7")),
        "spectrum": (
            parse_color("#078672"), parse_color("#1668c7"), parse_color("#6b4fd8"),
            parse_color("#c73b74"), parse_color("#a8620a"),
        ),
        "matrix": (parse_color("#0f8a5f"), parse_color("#078672"), parse_color("#0f766e")),
        "progress": (parse_color("#078672"), parse_color("#1668c7"), parse_color("#6b4fd8")),
        "fade": (parse_color("#eef2f600"), parse_color("#eef2f6aa"), parse_color("#eef2f6")),
        "glass": (parse_color("#ffffffcc"), parse_color("#f7f9fccc")),
    },
    ThemeName.HIGH_CONTRAST: {
        "aurora": (parse_color("#ffe14d"), parse_color("#6fdcff"), parse_color("#d4b8ff")),
        "splash": (parse_color("#ffe14d"), parse_color("#ffd400"), parse_color("#6fdcff")),
        "spectrum": (
            parse_color("#ffe14d"), parse_color("#6fdcff"), parse_color("#d4b8ff"),
            parse_color("#ff9fbc"), parse_color("#ffd166"),
        ),
        "matrix": (parse_color("#5dff9b"), parse_color("#8fffe8"), parse_color("#6fdcff")),
        "warning": (parse_color("#ffd166"), parse_color("#ffb07a")),
        "progress": (parse_color("#ffe14d"), parse_color("#6fdcff"), parse_color("#d4b8ff")),
        "fade": (parse_color("#00000000"), parse_color("#000000aa"), parse_color("#000000")),
        "glass": (parse_color("#121212cc"), parse_color("#1a1a1acc")),
    },
}


def _recolor_gradient(gradient: Gradient, colors: tuple[Color, ...]) -> Gradient:
    if len(colors) != len(gradient.stops):
        return gradient
    stops = tuple(
        GradientStop(stop.position, color)
        for stop, color in zip(gradient.stops, colors)
    )
    return Gradient(gradient.name, stops, gradient.direction, gradient.description)


def theme_gradient(
    theme: Union[ThemeName, str, None],
    name: str,
) -> Gradient:
    """Return a built-in gradient recoloured for a theme."""
    from .tokens import get_gradient

    base = get_gradient(name)
    overrides = _THEME_GRADIENT_COLORS[theme_name(theme)].get(base.name)
    if overrides is None:
        return base
    return _recolor_gradient(base, overrides)


def all_theme_gradients(theme: Union[ThemeName, str, None] = None) -> dict[str, Gradient]:
    from .tokens import GRADIENT_NAMES

    return {name: theme_gradient(theme, name) for name in GRADIENT_NAMES}
