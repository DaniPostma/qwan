"""Raw colour ramps, semantic theme palettes, gradients and token aliases.

The semantic tables here are the single source of truth for Studio Python UI
(colour roles).  Values mirror ``studio/src/design/tokens.css`` for dark and
light, the high-contrast theme from ``docs/spec/cli-theme.md`` §3.2, and add a
grayscale mono theme for ``--color never`` terminals.  Retrieval categories
(``retrieval_neural``/``retrieval_trace``/``retrieval_graph``/``retrieval_index``)
follow the same signal palette so retrieval views stay visually consistent
across the browser studio, TUI and CLI.

All values are :class:`~studio.design.tokens.color.Color` objects.  Translucent
roles carry alpha; use :func:`resolve_color` to composite them over a theme
surface before handing them to a terminal or Rich style.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
from types import MappingProxyType
from typing import Any, Iterable, Optional, Union

from .color import Color, ColorTier, parse_color, quantize

__all__ = [
    "ALIASES",
    "GRADIENTS",
    "PALETTE",
    "RAW_PALETTES",
    "RETRIEVAL_CATEGORIES",
    "SEMANTIC_GROUPS",
    "SEMANTIC_TOKENS",
    "STATE_ORDER",
    "ThemeName",
    "ThemeSpec",
    "THEME_SPECS",
    "RetrievalCategory",
    "SemanticToken",
    "StateColor",
    "ThemePalette",
    "Gradient",
    "GradientStop",
    "all_theme_gradients",
    "ansi16_for_token",
    "color_for",
    "gradient_colors",
    "gradient_for",
    "iter_tokens",
    "mono_color_for",
    "normalize_token",
    "raw_color",
    "raw_palette",
    "resolve_color",
    "retrieval_colors",
    "sample_gradient",
    "semantic_colors",
    "semantic_map",
    "state_color",
    "state_colors",
    "status_bar_colors",
    "theme_palette",
    "theme_spec",
    "theme_surface",
    "tier_hex",
]


# ---------------------------------------------------------------------------
# Theme names
# ---------------------------------------------------------------------------


class ThemeName(str, Enum):
    """Built-in Studio theme variants."""

    DARK = "dark"
    LIGHT = "light"
    HIGH_CONTRAST = "high-contrast"
    MONO = "mono"

    @classmethod
    def parse(cls, value: Any) -> "ThemeName":
        if isinstance(value, cls):
            return value
        text = str(value or "").strip().lower().replace("_", "-")
        aliases = {
            "dark": cls.DARK,
            "qwan-dark": cls.DARK,
            "default": cls.DARK,
            "light": cls.LIGHT,
            "qwan-light": cls.LIGHT,
            "day": cls.LIGHT,
            "high-contrast": cls.HIGH_CONTRAST,
            "highcontrast": cls.HIGH_CONTRAST,
            "hc": cls.HIGH_CONTRAST,
            "qwan-high-contrast": cls.HIGH_CONTRAST,
            "contrast": cls.HIGH_CONTRAST,
            "mono": cls.MONO,
            "monochrome": cls.MONO,
            "qwan-mono": cls.MONO,
            "none": cls.MONO,
        }
        if text in aliases:
            return aliases[text]
        raise ValueError(f"Unknown Studio theme {value!r}; expected dark, light, high-contrast or mono")

    @property
    def is_dark(self) -> bool:
        return self in (ThemeName.DARK, ThemeName.HIGH_CONTRAST, ThemeName.MONO)

    @property
    def is_high_contrast(self) -> bool:
        return self is ThemeName.HIGH_CONTRAST

    @property
    def css_selector(self) -> str:
        return f'[data-theme="{self.value}"]'


@dataclass(frozen=True, slots=True)
class ThemeSpec:
    """Metadata describing one theme variant."""

    name: ThemeName
    label: str
    color_scheme: str
    is_dark: bool
    high_contrast: bool
    monochrome: bool
    description: str
    default_tier: ColorTier = ColorTier.TRUECOLOR


THEME_SPECS: Mapping[ThemeName, ThemeSpec] = MappingProxyType(
    {
        ThemeName.DARK: ThemeSpec(
            ThemeName.DARK,
            "QWAN Dark Lab",
            "dark",
            True,
            False,
            False,
            "Default deep-ink lab canvas with the mint signal accent.",
        ),
        ThemeName.LIGHT: ThemeSpec(
            ThemeName.LIGHT,
            "QWAN Light Lab",
            "light",
            False,
            False,
            False,
            "Paper-toned daylight lab with a teal signal accent.",
        ),
        ThemeName.HIGH_CONTRAST: ThemeSpec(
            ThemeName.HIGH_CONTRAST,
            "QWAN High Contrast",
            "dark",
            True,
            True,
            False,
            "Black canvas, white ink, bright semantic signals; no dim text.",
            default_tier=ColorTier.TRUECOLOR,
        ),
        ThemeName.MONO: ThemeSpec(
            ThemeName.MONO,
            "QWAN Mono",
            "dark",
            True,
            False,
            True,
            "No colour; hierarchy via bold, reverse, underline and glyphs.",
            default_tier=ColorTier.MONOCHROME,
        ),
    }
)


def theme_spec(theme: Union[ThemeName, str, None] = None) -> ThemeSpec:
    return THEME_SPECS[ThemeName.parse(theme or "dark")]


# ---------------------------------------------------------------------------
# Raw palette ramps
# ---------------------------------------------------------------------------


def _hex(value: str) -> Color:
    return parse_color(value)


def _rgba(hex_color: str, alpha: float) -> Color:
    return parse_color(hex_color).with_alpha(alpha)


_RAW_RAMPS: dict[str, dict[str, str]] = {
    "ink": {
        "50": "#f4f7fb",
        "100": "#e8eef6",
        "200": "#cbd6e3",
        "300": "#9aa9bd",
        "400": "#6f7f94",
        "500": "#4a5a6f",
        "600": "#2f3d50",
        "700": "#223044",
        "750": "#182331",
        "800": "#131c28",
        "850": "#0f1620",
        "900": "#0b111a",
        "950": "#080c12",
    },
    "paper": {
        "50": "#ffffff",
        "100": "#f7f9fc",
        "150": "#eef2f6",
        "200": "#e7edf3",
        "300": "#d7e0ea",
        "400": "#c5d0dc",
        "500": "#a8b8ca",
    },
    "mint": {
        "50": "#ecfdf8",
        "100": "#d1faee",
        "200": "#a5f3dc",
        "300": "#7cefd6",
        "400": "#57e3c2",
        "500": "#2ec9aa",
        "600": "#078672",
        "700": "#066c5c",
        "800": "#075548",
        "900": "#06443b",
        "950": "#05201a",
        "1000": "#04120f",
    },
    "sky": {
        "50": "#edf7ff",
        "100": "#d6ecff",
        "200": "#b0dcff",
        "300": "#8bcbff",
        "400": "#62b6ff",
        "500": "#349be8",
        "600": "#1668c7",
        "700": "#11529c",
        "800": "#0d3e75",
        "900": "#0a2d54",
    },
    "violet": {
        "50": "#f4f1ff",
        "100": "#e7e0ff",
        "200": "#d1c4ff",
        "300": "#b49cff",
        "400": "#9a7cf5",
        "500": "#7d5fe0",
        "600": "#6b4fd8",
        "700": "#5538b8",
        "800": "#40298f",
        "900": "#2d1c66",
    },
    "amber": {
        "50": "#fff9ec",
        "100": "#fef0cf",
        "200": "#fde0a1",
        "300": "#f9cf7a",
        "400": "#f6be5c",
        "500": "#e5a23a",
        "600": "#a8620a",
        "700": "#85500c",
        "800": "#633c0c",
        "900": "#452a09",
    },
    "rose": {
        "50": "#fff0f5",
        "100": "#ffe0ea",
        "200": "#ffc4d4",
        "300": "#ffa8bd",
        "400": "#ff8fab",
        "500": "#f06a8e",
        "600": "#c73b74",
        "700": "#9c2e5a",
        "800": "#742244",
        "900": "#501731",
    },
    "coral": {
        "50": "#fff1f2",
        "100": "#ffe0e3",
        "200": "#ffc2c9",
        "300": "#ff9da7",
        "400": "#ff7f8a",
        "500": "#ff6f7f",
        "600": "#d94a5c",
        "700": "#b03645",
        "800": "#832834",
        "900": "#5c1c25",
    },
    "orange": {
        "50": "#fff5ed",
        "100": "#ffe7d4",
        "200": "#ffcfae",
        "300": "#ffb585",
        "400": "#ff9e64",
        "500": "#e67e42",
        "600": "#c2521a",
        "700": "#9a3f14",
        "800": "#702d0f",
        "900": "#4c1e0a",
    },
    "emerald": {
        "50": "#ecfdf4",
        "100": "#d1fae3",
        "200": "#a5f3c8",
        "300": "#73e9ac",
        "400": "#47df9a",
        "500": "#22c07c",
        "600": "#0f8a5f",
        "700": "#0b6e4c",
        "800": "#08543a",
        "900": "#063d2b",
    },
    "slate": {
        "50": "#f8fafc",
        "100": "#f1f5f9",
        "200": "#e2e8f0",
        "300": "#cbd5e1",
        "400": "#94a3b8",
        "500": "#64748b",
        "600": "#475569",
        "700": "#334155",
        "800": "#1e293b",
        "900": "#0f172a",
        "950": "#020617",
    },
}

RAW_PALETTES: Mapping[str, Mapping[str, Color]] = MappingProxyType(
    {
        family: MappingProxyType({step: _hex(value) for step, value in ramp.items()})
        for family, ramp in _RAW_RAMPS.items()
    }
)
PALETTE = RAW_PALETTES


def raw_palette(family: str) -> Mapping[str, Color]:
    """Return one raw ramp (``ink``, ``paper``, ``mint``, ``sky`` ...)."""
    key = family.strip().lower()
    if key not in RAW_PALETTES:
        raise KeyError(f"Unknown palette family {family!r}; expected one of {', '.join(RAW_PALETTES)}")
    return RAW_PALETTES[key]


def raw_color(family: str, step: Union[str, int]) -> Color:
    """Return one step from a ramp, e.g. ``raw_color('mint', 400)``."""
    ramp = raw_palette(family)
    key = str(step)
    if key not in ramp:
        raise KeyError(f"Palette {family!r} has no step {step!r}; expected one of {', '.join(ramp)}")
    return ramp[key]


# ---------------------------------------------------------------------------
# Semantic token names
# ---------------------------------------------------------------------------


class SemanticToken(str, Enum):
    """Every semantic colour role required in each theme."""

    # surfaces
    background = "background"
    background_alt = "background_alt"
    surface = "surface"
    surface_raised = "surface_raised"
    elevated = "elevated"
    inset = "inset"
    hover = "hover"
    active = "active"
    overlay = "overlay"
    scrim = "scrim"
    glass = "glass"
    topbar_bg = "topbar_bg"
    # borders
    border_subtle = "border_subtle"
    border = "border"
    border_strong = "border_strong"
    border_accent = "border_accent"
    # ink
    text = "text"
    text_muted = "text_muted"
    text_subtle = "text_subtle"
    text_inverse = "text_inverse"
    text_on_accent = "text_on_accent"
    link = "link"
    # accent
    accent = "accent"
    accent_hover = "accent_hover"
    accent_pressed = "accent_pressed"
    accent_contrast = "accent_contrast"
    accent_soft = "accent_soft"
    accent_border = "accent_border"
    accent_glow = "accent_glow"
    # signal / state
    neutral = "neutral"
    neutral_soft = "neutral_soft"
    info = "info"
    info_soft = "info_soft"
    success = "success"
    success_soft = "success_soft"
    warning = "warning"
    warning_soft = "warning_soft"
    error = "error"
    error_soft = "error_soft"
    # status bar
    status_bg = "status_bg"
    status_fg = "status_fg"
    status_muted = "status_muted"
    status_ok = "status_ok"
    status_warn = "status_warn"
    status_error = "status_error"
    status_info = "status_info"
    status_idle = "status_idle"
    # focus / selection / scrollbars
    focus = "focus"
    focus_ring = "focus_ring"
    focus_soft = "focus_soft"
    selection = "selection"
    selection_bg = "selection_bg"
    scrollbar_track = "scrollbar_track"
    scrollbar_thumb = "scrollbar_thumb"
    scrollbar_thumb_hover = "scrollbar_thumb_hover"
    # code
    code_bg = "code_bg"
    code_bg_header = "code_bg_header"
    code_border = "code_border"
    code_text = "code_text"
    code_muted = "code_muted"
    code_keyword = "code_keyword"
    code_string = "code_string"
    code_number = "code_number"
    code_comment = "code_comment"
    # graph / visualisation
    graph_canvas = "graph_canvas"
    graph_grid = "graph_grid"
    graph_edge = "graph_edge"
    graph_edge_active = "graph_edge_active"
    graph_selection = "graph_selection"
    node_input = "node_input"
    node_op = "node_op"
    node_weights = "node_weights"
    node_attention = "node_attention"
    node_activation = "node_activation"
    node_output = "node_output"
    node_control = "node_control"
    node_const = "node_const"
    viz_series2 = "viz_series2"
    viz_axis = "viz_axis"
    # retrieval categories
    retrieval_neural = "retrieval_neural"
    retrieval_neural_soft = "retrieval_neural_soft"
    retrieval_trace = "retrieval_trace"
    retrieval_trace_soft = "retrieval_trace_soft"
    retrieval_graph = "retrieval_graph"
    retrieval_graph_soft = "retrieval_graph_soft"
    retrieval_index = "retrieval_index"
    retrieval_index_soft = "retrieval_index_soft"
    # elevation
    shadow = "shadow"

    @classmethod
    def parse(cls, value: Any) -> "SemanticToken":
        if isinstance(value, cls):
            return value
        key = normalize_token(value)
        try:
            return cls(key)
        except ValueError as exc:
            raise KeyError(f"Unknown semantic token {value!r}; expected one of {', '.join(t.value for t in cls)}") from exc

    def __str__(self) -> str:
        return self.value


ALIASES: Mapping[str, str] = MappingProxyType(
    {
        "bg": "background",
        "canvas": "background",
        "bg_canvas": "background",
        "background_2": "background_alt",
        "bg_canvas_alt": "background_alt",
        "canvas_alt": "background_alt",
        "bg_surface": "surface",
        "bg_surface_raised": "surface_raised",
        "raised": "surface_raised",
        "bg_elevated": "elevated",
        "bg_inset": "inset",
        "bg_hover": "hover",
        "bg_active": "active",
        "bg_overlay": "overlay",
        "bg_topbar": "topbar_bg",
        "topbar": "topbar_bg",
        "border_default": "border",
        "border_default_strong": "border_strong",
        "fg": "text",
        "text_primary": "text",
        "text_secondary": "text_muted",
        "text_disabled": "text_subtle",
        "text_caption": "text_subtle",
        "muted": "text_muted",
        "subtle": "text_subtle",
        "inverse": "text_inverse",
        "on_accent": "text_on_accent",
        "primary": "accent",
        "accent_fg": "text_on_accent",
        "warn": "warning",
        "warn_soft": "warning_soft",
        "warn_bg": "warning_soft",
        "danger": "error",
        "danger_soft": "error_soft",
        "err": "error",
        "err_soft": "error_soft",
        "ok": "success",
        "ok_soft": "success_soft",
        "info_bg": "info_soft",
        "success_bg": "success_soft",
        "error_bg": "error_soft",
        "focus_ring_color": "focus_ring",
        "focus_border": "focus",
        "selected": "selection",
        "selection_background": "selection_bg",
        "scrollbar": "scrollbar_thumb",
        "shadow_color": "shadow",
        "code_header_bg": "code_bg_header",
        "graph_node_input": "node_input",
        "graph_node_op": "node_op",
        "graph_node_weights": "node_weights",
        "graph_node_attention": "node_attention",
        "graph_node_activation": "node_activation",
        "graph_node_output": "node_output",
        "graph_node_control": "node_control",
        "graph_node_const": "node_const",
        "retrieval_neural_bg": "retrieval_neural_soft",
        "retrieval_trace_bg": "retrieval_trace_soft",
        "retrieval_graph_bg": "retrieval_graph_soft",
        "retrieval_index_bg": "retrieval_index_soft",
        "statusbar_bg": "status_bg",
        "status_bar_bg": "status_bg",
        "status_bar_fg": "status_fg",
        "status_bar_muted": "status_muted",
        # self aliases for kebab-case ingestion
        **{t.value.replace("_", "-"): t.value for t in SemanticToken},
    }
)

SEMANTIC_TOKENS: tuple[str, ...] = tuple(token.value for token in SemanticToken)

SEMANTIC_GROUPS: Mapping[str, tuple[str, ...]] = MappingProxyType(
    {
        "surface": (
            "background", "background_alt", "surface", "surface_raised", "elevated",
            "inset", "hover", "active", "overlay", "scrim", "glass", "topbar_bg",
        ),
        "border": ("border_subtle", "border", "border_strong", "border_accent"),
        "text": ("text", "text_muted", "text_subtle", "text_inverse", "text_on_accent", "link"),
        "accent": (
            "accent", "accent_hover", "accent_pressed", "accent_contrast",
            "accent_soft", "accent_border", "accent_glow",
        ),
        "state": (
            "neutral", "neutral_soft", "info", "info_soft", "success", "success_soft",
            "warning", "warning_soft", "error", "error_soft",
        ),
        "status_bar": (
            "status_bg", "status_fg", "status_muted", "status_ok", "status_warn",
            "status_error", "status_info", "status_idle",
        ),
        "focus": (
            "focus", "focus_ring", "focus_soft", "selection", "selection_bg",
            "scrollbar_track", "scrollbar_thumb", "scrollbar_thumb_hover",
        ),
        "code": (
            "code_bg", "code_bg_header", "code_border", "code_text", "code_muted",
            "code_keyword", "code_string", "code_number", "code_comment",
        ),
        "graph": (
            "graph_canvas", "graph_grid", "graph_edge", "graph_edge_active",
            "graph_selection", "node_input", "node_op", "node_weights",
            "node_attention", "node_activation", "node_output", "node_control",
            "node_const", "viz_series2", "viz_axis",
        ),
        "retrieval": (
            "retrieval_neural", "retrieval_neural_soft", "retrieval_trace",
            "retrieval_trace_soft", "retrieval_graph", "retrieval_graph_soft",
            "retrieval_index", "retrieval_index_soft",
        ),
        "elevation": ("shadow",),
    }
)


def normalize_token(name: Any) -> str:
    """Normalise ``AccentHover``/``accent-hover``/``accent_hover`` to snake_case."""
    if isinstance(name, SemanticToken):
        return name.value
    text = str(name or "").strip()
    if not text:
        raise KeyError("Empty token name")
    chunks: list[str] = []
    current = ""
    for index, ch in enumerate(text):
        if ch in "-_ ":
            if current:
                chunks.append(current)
                current = ""
            continue
        if ch.isupper():
            prev = text[index - 1] if index > 0 else ""
            if current and (prev.islower() or prev.isdigit() or (prev.isupper() and index + 1 < len(text) and text[index + 1].islower())):
                chunks.append(current)
                current = ""
            current += ch.lower()
        else:
            current += ch
    if current:
        chunks.append(current)
    snake = "_".join(chunks)
    if snake.startswith("qw_"):
        snake = snake[3:]
    snake = ALIASES.get(snake, snake)
    return snake


# ---------------------------------------------------------------------------
# Theme colour tables
# ---------------------------------------------------------------------------


def _build_spec(entries: Mapping[str, Union[str, Color]]) -> dict[str, Color]:
    built: dict[str, Color] = {}
    for key, value in entries.items():
        built[normalize_token(key)] = parse_color(value) if isinstance(value, str) else value
    return built


_DARK: dict[str, Union[str, Color]] = {
    "background": "#080c12",
    "background_alt": "#0b111a",
    "surface": "#0f1620",
    "surface_raised": "#131c28",
    "elevated": "#182331",
    "inset": "#0a1018",
    "hover": _rgba("#94b4d6", 0.08),
    "active": _rgba("#57e3c2", 0.10),
    "overlay": _rgba("#03060a", 0.74),
    "scrim": _rgba("#03060a", 0.64),
    "glass": _rgba("#0f1620", 0.78),
    "topbar_bg": _rgba("#0a0f17", 0.84),
    "border_subtle": _rgba("#94b4d6", 0.10),
    "border": _rgba("#94b4d6", 0.16),
    "border_strong": _rgba("#94b4d6", 0.28),
    "border_accent": _rgba("#57e3c2", 0.42),
    "text": "#e8eef6",
    "text_muted": "#9aa9bd",
    "text_subtle": "#6f7f94",
    "text_inverse": "#06110f",
    "text_on_accent": "#05201a",
    "link": "#57e3c2",
    "accent": "#57e3c2",
    "accent_hover": "#72eed1",
    "accent_pressed": "#3cc9a9",
    "accent_contrast": "#05201a",
    "accent_soft": _rgba("#57e3c2", 0.12),
    "accent_border": _rgba("#57e3c2", 0.32),
    "accent_glow": _rgba("#57e3c2", 0.24),
    "neutral": "#9aa9bd",
    "neutral_soft": _rgba("#94b4d6", 0.10),
    "info": "#62b6ff",
    "info_soft": _rgba("#62b6ff", 0.12),
    "success": "#47df9a",
    "success_soft": _rgba("#47df9a", 0.12),
    "warning": "#f6be5c",
    "warning_soft": _rgba("#f6be5c", 0.13),
    "error": "#ff6f7f",
    "error_soft": _rgba("#ff6f7f", 0.12),
    "status_bg": "#0b111a",
    "status_fg": "#9aa9bd",
    "status_muted": "#6f7f94",
    "status_ok": "#47df9a",
    "status_warn": "#f6be5c",
    "status_error": "#ff6f7f",
    "status_info": "#62b6ff",
    "status_idle": "#9aa9bd",
    "focus": "#7cefd6",
    "focus_ring": "#7cefd6",
    "focus_soft": _rgba("#7cefd6", 0.18),
    "selection": _rgba("#57e3c2", 0.26),
    "selection_bg": _rgba("#57e3c2", 0.26),
    "scrollbar_track": _rgba("#000000", 0.0),
    "scrollbar_thumb": _rgba("#94b4d6", 0.22),
    "scrollbar_thumb_hover": _rgba("#94b4d6", 0.38),
    "code_bg": "#070c12",
    "code_bg_header": "#0c131d",
    "code_border": _rgba("#94b4d6", 0.14),
    "code_text": "#c9d5e4",
    "code_muted": "#6f8198",
    "code_keyword": "#ff9ac2",
    "code_string": "#9be7b4",
    "code_number": "#f6be5c",
    "code_comment": "#67788e",
    "graph_canvas": "#090f17",
    "graph_grid": _rgba("#94b4d6", 0.075),
    "graph_edge": _rgba("#94b4d6", 0.34),
    "graph_edge_active": "#57e3c2",
    "graph_selection": _rgba("#57e3c2", 0.30),
    "node_input": "#5eb8ff",
    "node_op": "#b49cff",
    "node_weights": "#f7c15c",
    "node_attention": "#ff8fab",
    "node_activation": "#57e3c2",
    "node_output": "#ff9e64",
    "node_control": "#94a3b8",
    "node_const": "#4dd4c6",
    "viz_series2": "#b49cff",
    "viz_axis": _rgba("#94b4d6", 0.28),
    "retrieval_neural": "#b49cff",
    "retrieval_neural_soft": _rgba("#b49cff", 0.14),
    "retrieval_trace": "#62b6ff",
    "retrieval_trace_soft": _rgba("#62b6ff", 0.12),
    "retrieval_graph": "#57e3c2",
    "retrieval_graph_soft": _rgba("#57e3c2", 0.12),
    "retrieval_index": "#f6be5c",
    "retrieval_index_soft": _rgba("#f6be5c", 0.13),
    "shadow": "#02060c",
}

_LIGHT: dict[str, Union[str, Color]] = {
    "background": "#eef2f6",
    "background_alt": "#e7edf3",
    "surface": "#ffffff",
    "surface_raised": "#f7f9fc",
    "elevated": "#ffffff",
    "inset": "#eef2f7",
    "hover": _rgba("#0f2a42", 0.06),
    "active": _rgba("#078672", 0.10),
    "overlay": _rgba("#101e2e", 0.42),
    "scrim": _rgba("#101e2e", 0.36),
    "glass": _rgba("#ffffff", 0.82),
    "topbar_bg": _rgba("#ffffff", 0.86),
    "border_subtle": _rgba("#142d46", 0.08),
    "border": _rgba("#142d46", 0.14),
    "border_strong": _rgba("#142d46", 0.25),
    "border_accent": _rgba("#078672", 0.40),
    "text": "#12202f",
    "text_muted": "#4f6176",
    "text_subtle": "#718197",
    "text_inverse": "#ffffff",
    "text_on_accent": "#ffffff",
    "link": "#078672",
    "accent": "#078672",
    "accent_hover": "#0a9a83",
    "accent_pressed": "#066c5c",
    "accent_contrast": "#ffffff",
    "accent_soft": _rgba("#078672", 0.10),
    "accent_border": _rgba("#078672", 0.30),
    "accent_glow": _rgba("#078672", 0.18),
    "neutral": "#4f6176",
    "neutral_soft": _rgba("#142d46", 0.07),
    "info": "#1668c7",
    "info_soft": _rgba("#1668c7", 0.10),
    "success": "#0f8a5f",
    "success_soft": _rgba("#0f8a5f", 0.10),
    "warning": "#a8620a",
    "warning_soft": _rgba("#a8620a", 0.11),
    "error": "#c72f45",
    "error_soft": _rgba("#c72f45", 0.10),
    "status_bg": "#e7edf3",
    "status_fg": "#4f6176",
    "status_muted": "#718197",
    "status_ok": "#0f8a5f",
    "status_warn": "#a8620a",
    "status_error": "#c72f45",
    "status_info": "#1668c7",
    "status_idle": "#4f6176",
    "focus": "#078672",
    "focus_ring": "#078672",
    "focus_soft": _rgba("#078672", 0.16),
    "selection": _rgba("#078672", 0.20),
    "selection_bg": _rgba("#078672", 0.20),
    "scrollbar_track": _rgba("#000000", 0.0),
    "scrollbar_thumb": _rgba("#142d46", 0.20),
    "scrollbar_thumb_hover": _rgba("#142d46", 0.36),
    "code_bg": "#0c1420",
    "code_bg_header": "#101a28",
    "code_border": _rgba("#142d46", 0.20),
    "code_text": "#d5e0ee",
    "code_muted": "#7b8da4",
    "code_keyword": "#ff9ac2",
    "code_string": "#9be7b4",
    "code_number": "#f6be5c",
    "code_comment": "#75869c",
    "graph_canvas": "#f7f9fc",
    "graph_grid": _rgba("#142d46", 0.06),
    "graph_edge": _rgba("#142d46", 0.30),
    "graph_edge_active": "#078672",
    "graph_selection": _rgba("#078672", 0.22),
    "node_input": "#1b7fd0",
    "node_op": "#6b4fd8",
    "node_weights": "#a86b08",
    "node_attention": "#c73b74",
    "node_activation": "#078672",
    "node_output": "#c2521a",
    "node_control": "#52657a",
    "node_const": "#0f766e",
    "viz_series2": "#6b4fd8",
    "viz_axis": _rgba("#142d46", 0.25),
    "retrieval_neural": "#6b4fd8",
    "retrieval_neural_soft": _rgba("#6b4fd8", 0.12),
    "retrieval_trace": "#1668c7",
    "retrieval_trace_soft": _rgba("#1668c7", 0.10),
    "retrieval_graph": "#078672",
    "retrieval_graph_soft": _rgba("#078672", 0.10),
    "retrieval_index": "#a8620a",
    "retrieval_index_soft": _rgba("#a8620a", 0.11),
    "shadow": "#18273a",
}

_HIGH_CONTRAST: dict[str, Union[str, Color]] = {
    "background": "#000000",
    "background_alt": "#000000",
    "surface": "#000000",
    "surface_raised": "#0a0a0a",
    "elevated": "#0d0d0d",
    "inset": "#000000",
    "hover": "#1f1f1f",
    "active": "#173a36",
    "overlay": _rgba("#000000", 0.85),
    "scrim": _rgba("#000000", 0.80),
    "glass": "#000000",
    "topbar_bg": "#000000",
    "border_subtle": "#5a5a5a",
    "border": "#9a9a9a",
    "border_strong": "#ffffff",
    "border_accent": "#5fffe0",
    "text": "#ffffff",
    "text_muted": "#e6e6e6",
    "text_subtle": "#a8a8a8",
    "text_inverse": "#000000",
    "text_on_accent": "#000000",
    "link": "#5fffe0",
    "accent": "#5fffe0",
    "accent_hover": "#9dfff0",
    "accent_pressed": "#3fe0c4",
    "accent_contrast": "#000000",
    "accent_soft": "#173a36",
    "accent_border": "#5fffe0",
    "accent_glow": _rgba("#5fffe0", 0.30),
    "neutral": "#e0e0e0",
    "neutral_soft": "#262626",
    "info": "#8fd3ff",
    "info_soft": "#102c44",
    "success": "#8dffb8",
    "success_soft": "#10351f",
    "warning": "#ffd479",
    "warning_soft": "#3b2b08",
    "error": "#ff9aa5",
    "error_soft": "#401018",
    "status_bg": "#000000",
    "status_fg": "#ffffff",
    "status_muted": "#e6e6e6",
    "status_ok": "#8dffb8",
    "status_warn": "#ffd479",
    "status_error": "#ff9aa5",
    "status_info": "#8fd3ff",
    "status_idle": "#e6e6e6",
    "focus": "#ffffff",
    "focus_ring": "#ffffff",
    "focus_soft": "#262626",
    "selection": "#173a36",
    "selection_bg": "#173a36",
    "scrollbar_track": "#000000",
    "scrollbar_thumb": "#9a9a9a",
    "scrollbar_thumb_hover": "#ffffff",
    "code_bg": "#0a0a0a",
    "code_bg_header": "#141414",
    "code_border": "#9a9a9a",
    "code_text": "#ffffff",
    "code_muted": "#c8c8c8",
    "code_keyword": "#ff9ac2",
    "code_string": "#9dffb8",
    "code_number": "#ffd479",
    "code_comment": "#e6e6e6",
    "graph_canvas": "#000000",
    "graph_grid": "#3a3a3a",
    "graph_edge": "#b0b0b0",
    "graph_edge_active": "#5fffe0",
    "graph_selection": "#173a36",
    "node_input": "#8fd3ff",
    "node_op": "#d0b0ff",
    "node_weights": "#ffd479",
    "node_attention": "#ffb3cf",
    "node_activation": "#5fffe0",
    "node_output": "#ffb27a",
    "node_control": "#ffffff",
    "node_const": "#7fffe8",
    "viz_series2": "#d0b0ff",
    "viz_axis": "#b0b0b0",
    "retrieval_neural": "#d0b0ff",
    "retrieval_neural_soft": "#2a1740",
    "retrieval_trace": "#8fd3ff",
    "retrieval_trace_soft": "#102c44",
    "retrieval_graph": "#5fffe0",
    "retrieval_graph_soft": "#173a36",
    "retrieval_index": "#ffd479",
    "retrieval_index_soft": "#3b2b08",
    "shadow": "#000000",
}

_MONO: dict[str, Union[str, Color]] = {
    "background": "#000000",
    "background_alt": "#000000",
    "surface": "#000000",
    "surface_raised": "#111111",
    "elevated": "#161616",
    "inset": "#000000",
    "hover": "#222222",
    "active": "#303030",
    "overlay": _rgba("#000000", 0.80),
    "scrim": _rgba("#000000", 0.80),
    "glass": "#000000",
    "topbar_bg": "#000000",
    "border_subtle": "#4a4a4a",
    "border": "#6e6e6e",
    "border_strong": "#b0b0b0",
    "border_accent": "#e0e0e0",
    "text": "#f0f0f0",
    "text_muted": "#a8a8a8",
    "text_subtle": "#808080",
    "text_inverse": "#000000",
    "text_on_accent": "#000000",
    "link": "#f0f0f0",
    "accent": "#f0f0f0",
    "accent_hover": "#ffffff",
    "accent_pressed": "#c0c0c0",
    "accent_contrast": "#000000",
    "accent_soft": "#2a2a2a",
    "accent_border": "#e0e0e0",
    "accent_glow": "#333333",
    "neutral": "#c0c0c0",
    "neutral_soft": "#202020",
    "info": "#d0d0d0",
    "info_soft": "#1c1c1c",
    "success": "#e8e8e8",
    "success_soft": "#1a1a1a",
    "warning": "#d8d8d8",
    "warning_soft": "#222222",
    "error": "#ffffff",
    "error_soft": "#303030",
    "status_bg": "#000000",
    "status_fg": "#f0f0f0",
    "status_muted": "#a8a8a8",
    "status_ok": "#e8e8e8",
    "status_warn": "#d8d8d8",
    "status_error": "#ffffff",
    "status_info": "#d0d0d0",
    "status_idle": "#f0f0f0",
    "focus": "#ffffff",
    "focus_ring": "#ffffff",
    "focus_soft": "#262626",
    "selection": "#303030",
    "selection_bg": "#303030",
    "scrollbar_track": "#000000",
    "scrollbar_thumb": "#6e6e6e",
    "scrollbar_thumb_hover": "#b0b0b0",
    "code_bg": "#000000",
    "code_bg_header": "#141414",
    "code_border": "#6e6e6e",
    "code_text": "#f0f0f0",
    "code_muted": "#a8a8a8",
    "code_keyword": "#ffffff",
    "code_string": "#e8e8e8",
    "code_number": "#d8d8d8",
    "code_comment": "#a8a8a8",
    "graph_canvas": "#000000",
    "graph_grid": "#3a3a3a",
    "graph_edge": "#b0b0b0",
    "graph_edge_active": "#ffffff",
    "graph_selection": "#303030",
    "node_input": "#d0d0d0",
    "node_op": "#e8e8e8",
    "node_weights": "#d8d8d8",
    "node_attention": "#ffffff",
    "node_activation": "#f0f0f0",
    "node_output": "#c8c8c8",
    "node_control": "#b0b0b0",
    "node_const": "#e0e0e0",
    "viz_series2": "#c8c8c8",
    "viz_axis": "#808080",
    "retrieval_neural": "#e8e8e8",
    "retrieval_neural_soft": "#202020",
    "retrieval_trace": "#d0d0d0",
    "retrieval_trace_soft": "#1c1c1c",
    "retrieval_graph": "#f0f0f0",
    "retrieval_graph_soft": "#1a1a1a",
    "retrieval_index": "#d8d8d8",
    "retrieval_index_soft": "#222222",
    "shadow": "#000000",
}


@dataclass(frozen=True, slots=True)
class ThemePalette:
    """Validated semantic colour table for one theme."""

    theme: ThemeName
    colors: Mapping[str, Color]

    def get(self, token: Union[SemanticToken, str]) -> Color:
        key = normalize_token(token)
        if key not in self.colors:
            raise KeyError(f"Unknown semantic token {token!r}")
        return self.colors[key]

    def __getitem__(self, token: Union[SemanticToken, str]) -> Color:
        return self.get(token)

    def __contains__(self, token: object) -> bool:
        try:
            return normalize_token(token) in self.colors
        except (KeyError, TypeError):
            return False

    def as_dict(self) -> dict[str, Color]:
        return dict(self.colors)

    def items(self):
        return self.colors.items()

    def values(self):
        return self.colors.values()

    def keys(self):
        return self.colors.keys()


_THEME_PALETTES: dict[ThemeName, ThemePalette] = {
    ThemeName.DARK: ThemePalette(ThemeName.DARK, MappingProxyType(_build_spec(_DARK))),
    ThemeName.LIGHT: ThemePalette(ThemeName.LIGHT, MappingProxyType(_build_spec(_LIGHT))),
    ThemeName.HIGH_CONTRAST: ThemePalette(ThemeName.HIGH_CONTRAST, MappingProxyType(_build_spec(_HIGH_CONTRAST))),
    ThemeName.MONO: ThemePalette(ThemeName.MONO, MappingProxyType(_build_spec(_MONO))),
}


def theme_palette(theme: Union[ThemeName, str, None] = None) -> ThemePalette:
    """Return the full semantic palette for ``theme`` (default dark)."""
    return _THEME_PALETTES[ThemeName.parse(theme or ThemeName.DARK)]


def semantic_colors(theme: Union[ThemeName, str, None] = None) -> Mapping[str, Color]:
    """Read-only mapping of semantic token name -> :class:`Color`."""
    return theme_palette(theme).colors


def semantic_map(theme: Union[ThemeName, str, None] = None) -> dict[str, Color]:
    """Mutable copy of the semantic token table for ``theme``."""
    return theme_palette(theme).as_dict()


def resolve_color(
    token: Union[SemanticToken, str],
    theme: Union[ThemeName, str, None] = None,
    *,
    on: Optional[Union[Color, str]] = None,
) -> Color:
    """Resolve a token to an opaque colour composited over ``on``.

    By default translucent roles are composited over the theme ``surface``;
    pass ``on=...`` for a different background (``elevated``, ``background``).
    Fully transparent roles such as ``scrollbar_track`` return transparent.
    """
    palette = theme_palette(theme)
    color = palette.get(token)
    if color.is_transparent:
        return color
    if color.is_opaque:
        return color
    background = parse_color(on) if on is not None else palette.get("surface")
    if not background.is_opaque:
        background = background.opaque(palette.get("background"))
    return color.composite(background)


def color_for(
    token: Union[SemanticToken, str],
    theme: Union[ThemeName, str, None] = None,
    tier: Union[ColorTier, str] = ColorTier.TRUECOLOR,
    *,
    on: Optional[Union[Color, str]] = None,
) -> Color:
    """Resolve and quantise a semantic token for ``tier``."""
    theme_value = ThemeName.parse(theme or ThemeName.DARK)
    tier_value = ColorTier.parse(tier)
    raw = theme_palette(theme_value).get(token)
    if raw.is_transparent:
        return raw
    if tier_value is ColorTier.MONOCHROME:
        return mono_color_for(token, theme_value)
    background = parse_color(on) if on is not None else theme_palette(theme_value).get("surface")
    resolved = resolve_color(token, theme_value, on=background)
    return quantize(resolved, tier_value, background=background)


def theme_surface(theme: Union[ThemeName, str, None] = None) -> Color:
    """The canvas/surface background used for alpha compositing."""
    palette = theme_palette(theme)
    surface = palette.get("surface")
    if surface.is_opaque:
        return surface
    return surface.opaque(palette.get("background"))


_MONO_LIGHT = Color(255, 255, 255, 1.0)
_MONO_DARK = Color(0, 0, 0, 1.0)


def mono_color_for(
    token: Union[SemanticToken, str],
    theme: Union[ThemeName, str, None] = None,
) -> Color:
    """Grayscale stand-in used by the monochrome tier."""
    key = normalize_token(token)
    palette = theme_palette(theme)
    if palette.theme is ThemeName.MONO:
        return resolve_color(key, palette.theme)
    spec = theme_spec(theme)
    dark = spec.is_dark
    bg = _MONO_DARK if dark else _MONO_LIGHT
    fg = _MONO_LIGHT if dark else _MONO_DARK
    muted = Color(192, 192, 192) if dark else Color(64, 64, 64)
    subtle = Color(144, 144, 144) if dark else Color(112, 112, 112)
    border = Color(128, 128, 128) if dark else Color(144, 144, 144)
    if key in {
        "background", "background_alt", "surface", "surface_raised", "elevated",
        "inset", "overlay", "scrim", "glass", "topbar_bg", "code_bg",
        "code_bg_header", "graph_canvas", "shadow", "scrollbar_track", "status_bg",
    }:
        return bg
    if key in {"text", "text_inverse", "text_on_accent", "code_text", "graph_edge", "status_fg"}:
        return fg
    if key in {"text_muted", "muted", "neutral", "status_muted", "code_muted", "code_comment", "viz_axis"}:
        return muted
    if key in {"text_subtle", "graph_grid"}:
        return subtle
    if key.startswith("border") or key in {"code_border", "scrollbar_thumb", "scrollbar_thumb_hover", "viz_axis"}:
        return border
    if key in {"hover", "active", "selection", "selection_bg", "accent_soft", "focus_soft", "graph_selection"} or key.endswith("_soft"):
        return subtle
    return fg


def tier_hex(
    token: Union[SemanticToken, str],
    theme: Union[ThemeName, str, None] = None,
    tier: Union[ColorTier, str] = ColorTier.TRUECOLOR,
    *,
    on: Optional[Union[Color, str]] = None,
) -> str:
    """Hex string for a token at a capability tier (``transparent`` preserved)."""
    raw = theme_palette(theme).get(token)
    if raw.is_transparent:
        return "transparent"
    return color_for(token, theme, tier, on=on).hex_rgb


def ansi16_for_token(
    token: Union[SemanticToken, str],
    theme: Union[ThemeName, str, None] = None,
    *,
    on: Optional[Union[Color, str]] = None,
) -> int:
    """Nearest ANSI-16 index (0..15) for a semantic token."""
    return color_for(token, theme, ColorTier.ANSI16, on=on).to_ansi16()


# ---------------------------------------------------------------------------
# State, status bar and retrieval maps
# ---------------------------------------------------------------------------


STATE_ORDER: tuple[str, ...] = (
    "idle",
    "queued",
    "running",
    "success",
    "warning",
    "error",
    "cancelled",
    "disabled",
    "selected",
    "focused",
)

_STATE_TOKENS: dict[str, tuple[str, str, str]] = {
    "idle": ("status_idle", "neutral_soft", "idle"),
    "queued": ("info", "info_soft", "queued"),
    "running": ("accent", "accent_soft", "running"),
    "success": ("success", "success_soft", "passed"),
    "warning": ("warning", "warning_soft", "warning"),
    "error": ("error", "error_soft", "failed"),
    "cancelled": ("text_muted", "neutral_soft", "cancelled"),
    "disabled": ("text_subtle", "neutral_soft", "disabled"),
    "selected": ("text", "selection", "selected"),
    "focused": ("focus_ring", "focus_soft", "focused"),
}


@dataclass(frozen=True, slots=True)
class StateColor:
    """Colour pair and label for one UI state."""

    state: str
    fg_token: str
    bg_token: str
    label: str
    fg: Color
    bg: Color

    def as_dict(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "fg_token": self.fg_token,
            "bg_token": self.bg_token,
            "label": self.label,
            "fg": self.fg.hex,
            "bg": self.bg.hex,
        }


def state_color(
    state: str,
    theme: Union[ThemeName, str, None] = None,
) -> StateColor:
    """Colour pair for a UI state (``idle``, ``running``, ``error`` ...)."""
    key = str(state or "").strip().lower()
    aliases = {"ok": "success", "warn": "warning", "fail": "error", "failed": "error", "done": "success", "loading": "running", "selected_row": "selected"}
    key = aliases.get(key, key)
    if key not in _STATE_TOKENS:
        raise KeyError(f"Unknown state {state!r}; expected one of {', '.join(STATE_ORDER)}")
    fg_token, bg_token, label = _STATE_TOKENS[key]
    palette = theme_palette(theme)
    fg = resolve_color(fg_token, palette.theme, on=palette.get("surface"))
    bg = resolve_color(bg_token, palette.theme, on=palette.get("surface"))
    return StateColor(key, fg_token, bg_token, label, fg, bg)


def state_colors(theme: Union[ThemeName, str, None] = None) -> dict[str, StateColor]:
    """All UI state colour pairs in :data:`STATE_ORDER`."""
    return {state: state_color(state, theme) for state in STATE_ORDER}


_STATUS_KEYS: tuple[str, ...] = (
    "bg", "fg", "muted", "ok", "warn", "error", "info", "idle",
)


def status_bar_colors(theme: Union[ThemeName, str, None] = None) -> dict[str, Color]:
    """Resolved colours for the one-row bottom status bar."""
    palette = theme_palette(theme)
    return {
        "bg": resolve_color("status_bg", palette.theme),
        "fg": resolve_color("status_fg", palette.theme, on=palette.get("status_bg")),
        "muted": resolve_color("status_muted", palette.theme, on=palette.get("status_bg")),
        "ok": resolve_color("status_ok", palette.theme, on=palette.get("status_bg")),
        "warn": resolve_color("status_warn", palette.theme, on=palette.get("status_bg")),
        "error": resolve_color("status_error", palette.theme, on=palette.get("status_bg")),
        "info": resolve_color("status_info", palette.theme, on=palette.get("status_bg")),
        "idle": resolve_color("status_idle", palette.theme, on=palette.get("status_bg")),
    }


@dataclass(frozen=True, slots=True)
class RetrievalCategory:
    """Metadata + colour roles for one retrieval signal category."""

    key: str
    label: str
    color_token: str
    soft_token: str
    glyph: str
    ascii_glyph: str
    description: str


RETRIEVAL_CATEGORIES: Mapping[str, RetrievalCategory] = MappingProxyType(
    {
        "neural": RetrievalCategory(
            "neural", "Neural", "retrieval_neural", "retrieval_neural_soft",
            "◈", "N", "Dense embedding / neural retrieval hits.",
        ),
        "trace": RetrievalCategory(
            "trace", "Trace", "retrieval_trace", "retrieval_trace_soft",
            "⌁", "T", "Reasoning trace, citation and provenance links.",
        ),
        "graph": RetrievalCategory(
            "graph", "Graph", "retrieval_graph", "retrieval_graph_soft",
            "⬡", "G", "Knowledge/neural graph nodes and multi-hop links.",
        ),
        "index": RetrievalCategory(
            "index", "Index", "retrieval_index", "retrieval_index_soft",
            "▤", "I", "Lexical/BM25 index shards and corpus postings.",
        ),
    }
)


def retrieval_colors(theme: Union[ThemeName, str, None] = None) -> dict[str, Color]:
    """Resolved category colours: ``neural``, ``trace``, ``graph``, ``index``."""
    palette = theme_palette(theme)
    result: dict[str, Color] = {}
    for key, category in RETRIEVAL_CATEGORIES.items():
        result[key] = resolve_color(category.color_token, palette.theme)
        result[f"{key}_soft"] = resolve_color(category.soft_token, palette.theme)
    return result


# ---------------------------------------------------------------------------
# Gradients
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class GradientStop:
    """One colour stop at ``position`` in ``[0, 1]``."""

    position: float
    color: Color

    def __post_init__(self) -> None:
        if not 0.0 <= self.position <= 1.0:
            raise ValueError(f"Gradient stop position out of range: {self.position}")


@dataclass(frozen=True, slots=True)
class Gradient:
    """Named linear gradient; only the three documented UI uses are allowed."""

    name: str
    stops: tuple[GradientStop, ...]
    usage: str
    truecolor_only: bool = True

    def sample(self, t: float) -> Color:
        value = 0.0 if t < 0.0 else 1.0 if t > 1.0 else float(t)
        if not self.stops:
            raise ValueError(f"Gradient {self.name!r} has no stops")
        if value <= self.stops[0].position:
            return self.stops[0].color
        if value >= self.stops[-1].position:
            return self.stops[-1].color
        for left, right in zip(self.stops, self.stops[1:]):
            if left.position <= value <= right.position:
                span = right.position - left.position
                weight = 0.0 if span == 0 else (value - left.position) / span
                return left.color.mix(right.color, weight)
        return self.stops[-1].color

    def strip(self, width: int) -> tuple[Color, ...]:
        count = max(0, int(width))
        if count == 0:
            return ()
        if count == 1:
            return (self.sample(0.5),)
        return tuple(self.sample(i / (count - 1)) for i in range(count))

    def css(self, angle_deg: int = 90) -> str:
        stops = ", ".join(f"{stop.color.css} {stop.position * 100:g}%" for stop in self.stops)
        return f"linear-gradient({angle_deg}deg, {stops})"

    def quantized(self, tier: Union[ColorTier, str], background: Optional[Color] = None) -> "Gradient":
        """Return a gradient whose stops are quantised for ``tier`` and 3 bands max."""
        tier_value = ColorTier.parse(tier)
        if tier_value is ColorTier.TRUECOLOR:
            return self
        return Gradient(
            self.name,
            tuple(
                GradientStop(stop.position, quantize(stop.color, tier_value, background=background))
                for stop in self.stops
            ),
            self.usage,
            truecolor_only=False,
        )


GRADIENTS: Mapping[str, Gradient] = MappingProxyType(
    {
        "signal": Gradient(
            "signal",
            (
                GradientStop(0.0, _hex("#57e3c2")),
                GradientStop(0.55, _hex("#62b6ff")),
                GradientStop(1.0, _hex("#b49cff")),
            ),
            "Top-bar 1-row accent rule and brand signal dot while jobs run.",
        ),
        "progress": Gradient(
            "progress",
            (
                GradientStop(0.0, _hex("#57e3c2")),
                GradientStop(1.0, _hex("#62b6ff")),
            ),
            "Progress fill on truecolor terminals.",
        ),
        "retrieval": Gradient(
            "retrieval",
            (
                GradientStop(0.0, _hex("#b49cff")),
                GradientStop(0.35, _hex("#62b6ff")),
                GradientStop(0.65, _hex("#57e3c2")),
                GradientStop(1.0, _hex("#f6be5c")),
            ),
            "Retrieval category legend / pipeline strip (neural -> trace -> graph -> index).",
        ),
    }
)

_THEME_GRADIENT_STOPS: Mapping[ThemeName, Mapping[str, tuple[str, ...]]] = MappingProxyType(
    {
        ThemeName.DARK: {
            "signal": ("#57e3c2", "#62b6ff", "#b49cff"),
            "progress": ("#57e3c2", "#62b6ff"),
            "retrieval": ("#b49cff", "#62b6ff", "#57e3c2", "#f6be5c"),
        },
        ThemeName.LIGHT: {
            "signal": ("#078672", "#1668c7", "#6b4fd8"),
            "progress": ("#078672", "#1668c7"),
            "retrieval": ("#6b4fd8", "#1668c7", "#078672", "#a8620a"),
        },
        ThemeName.HIGH_CONTRAST: {
            "signal": ("#5fffe0", "#8fd3ff", "#d0b0ff"),
            "progress": ("#5fffe0", "#8fd3ff"),
            "retrieval": ("#d0b0ff", "#8fd3ff", "#5fffe0", "#ffd479"),
        },
        ThemeName.MONO: {
            "signal": ("#f0f0f0", "#c0c0c0", "#808080"),
            "progress": ("#f0f0f0", "#a8a8a8"),
            "retrieval": ("#e8e8e8", "#d0d0d0", "#f0f0f0", "#d8d8d8"),
        },
    }
)


def gradient_for(
    name: str = "signal",
    theme: Union[ThemeName, str, None] = None,
) -> Gradient:
    """Theme-specific gradient (light/hc/mono collapse to their signal set)."""
    key = str(name or "signal").strip().lower()
    if key not in GRADIENTS:
        raise KeyError(f"Unknown gradient {name!r}; expected one of {', '.join(GRADIENTS)}")
    theme_value = ThemeName.parse(theme or ThemeName.DARK)
    base = GRADIENTS[key]
    colors = _THEME_GRADIENT_STOPS[theme_value][key]
    positions = [stop.position for stop in base.stops]
    if len(colors) != len(positions):
        # Retrieval on dark has 4 stops; normalise evenly.
        positions = [i / max(1, len(colors) - 1) for i in range(len(colors))]
    stops = tuple(GradientStop(p, _hex(c)) for p, c in zip(positions, colors))
    return Gradient(base.name, stops, base.usage, truecolor_only=theme_value is ThemeName.DARK)


def gradient_colors(
    name: str = "signal",
    theme: Union[ThemeName, str, None] = None,
) -> tuple[Color, ...]:
    return tuple(stop.color for stop in gradient_for(name, theme).stops)


def sample_gradient(
    name: str = "signal",
    t: float = 0.5,
    theme: Union[ThemeName, str, None] = None,
) -> Color:
    return gradient_for(name, theme).sample(t)


def all_theme_gradients(theme: Union[ThemeName, str, None] = None) -> dict[str, Gradient]:
    return {name: gradient_for(name, theme) for name in GRADIENTS}


def iter_tokens() -> Iterable[SemanticToken]:
    return iter(SemanticToken)
