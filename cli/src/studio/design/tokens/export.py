"""Exports: CSS variables, Textual variables, Rich styles and gradients.

All exports are pure functions returning strings/mappings; Rich and Textual are
never imported here.  Rich consumers pass :meth:`TerminalStyle.rich_style` to
``rich.style.Style.parse``; Textual consumers merge
:func:`textual_variables` into a stylesheet or render
:func:`render_textual_css`; browser Studio pages can load
:func:`render_theme_css` (same ``--qw-*`` names as ``studio/src/design/tokens.css``
plus canonical semantic aliases).

Tier behaviour
--------------
* ``truecolor`` / ``None``: exact palette values, translucent roles kept as
  ``rgba(...)`` in CSS and composited before terminal use.
* ``ansi256`` / ``ansi16``: semantic colours are composited over the theme
  surface and snapped to the tier palette, so exported values never rely on
  terminal alpha support.
* ``monochrome``: CSS exports the mono palette; terminal styles carry no colour
  and use bold/dim/underline/reverse attributes instead.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Any, Iterable, Optional, Union

from .color import Color, ColorTier, contrast_ratio, parse_color, quantize
from .glyphs import STATE_GLYPHS, state_glyph
from .motion import EASINGS, EasingName, duration_ms, easing, motion_css_variables
from .palette import (
    ALIASES,
    RETRIEVAL_CATEGORIES,
    SEMANTIC_GROUPS,
    SEMANTIC_TOKENS,
    STATE_ORDER,
    THEME_SPECS,
    ThemeName,
    all_theme_gradients,
    color_for,
    gradient_for,
    mono_color_for,
    normalize_token,
    raw_palette,
    resolve_color,
    retrieval_colors,
    state_color,
    state_colors,
    status_bar_colors,
    theme_palette,
    theme_surface,
)
from .scales import (
    BREAKPOINTS,
    DENSITY_METRICS,
    LAYOUT,
    RADII_PX,
    SHADOWS,
    SPACING_PX,
    Z_LAYERS,
    Density,
    density_metrics,
    radius_css,
    shadow_css,
    spacing_css,
)
from .typography import (
    FONT_SIZES,
    FONT_SIZES_PX,
    FONTS,
    FONT_WEIGHTS,
    LETTER_SPACINGS,
    LINE_HEIGHTS,
    TERMINAL_ROLES,
    TYPE_SCALE,
    TextRole,
    terminal_role,
    type_token,
)

__all__ = [
    "BROWSER_CSS_ALIASES",
    "CORE_VARIABLES",
    "TerminalStyle",
    "all_theme_stylesheets",
    "ansi_sequence",
    "apply_style",
    "browser_css_aliases",
    "css_declaration_block",
    "css_variables",
    "gradient_cells",
    "gradient_css",
    "gradient_rule",
    "mono_attrs_for",
    "render_css",
    "render_textual_css",
    "rich_style",
    "rich_styles",
    "semantic_css_value",
    "state_style",
    "terminal_role_style",
    "terminal_style",
    "text_style",
    "textual_declaration_block",
    "textual_variables",
    "theme_css",
    "theme_textual_css",
]


# ---------------------------------------------------------------------------
# TerminalStyle
# ---------------------------------------------------------------------------


_ATTR_ORDER: tuple[str, ...] = ("bold", "dim", "italic", "underline", "reverse", "strike")
_ANSI_ATTR_CODES: Mapping[str, int] = MappingProxyType(
    {"bold": 1, "dim": 2, "italic": 3, "underline": 4, "reverse": 7, "strike": 9}
)


@dataclass(frozen=True, slots=True)
class TerminalStyle:
    """Foreground/background colours plus attribute flags for a terminal cell."""

    fg: Optional[Color] = None
    bg: Optional[Color] = None
    bold: bool = False
    dim: bool = False
    italic: bool = False
    underline: bool = False
    reverse: bool = False
    strike: bool = False

    @property
    def attributes(self) -> tuple[str, ...]:
        return tuple(
            name
            for name in _ATTR_ORDER
            if getattr(self, name)
        )

    def with_attrs(self, attrs: Iterable[str]) -> "TerminalStyle":
        flags = {name: getattr(self, name) for name in _ATTR_ORDER}
        for attr in attrs:
            key = str(attr).strip().lower()
            if key in flags:
                flags[key] = True
        return replace(self, **flags)

    def rich_style(self) -> str:
        """Rich style string, e.g. ``'bold #e8eef6 on #080c12'``."""
        parts: list[str] = list(self.attributes)
        if self.fg is not None:
            parts.append(self.fg.hex_rgb)
        if self.bg is not None:
            parts.append(f"on {self.bg.hex_rgb}")
        return " ".join(parts) if parts else "default"

    def textual_style(self) -> str:
        """Textual CSS declaration value for a widget style."""
        parts = list(self.attributes)
        if self.fg is not None:
            parts.append(self.fg.hex_rgb)
        if self.bg is not None:
            parts.append(f"on {self.bg.hex_rgb}")
        return " ".join(parts) if parts else "default"

    def ansi_prefix(self, tier: Union[ColorTier, str] = ColorTier.TRUECOLOR) -> str:
        tier_value = ColorTier.parse(tier)
        if tier_value is ColorTier.MONOCHROME:
            codes = [str(_ANSI_ATTR_CODES[a]) for a in self.attributes]
        else:
            codes = [str(_ANSI_ATTR_CODES[a]) for a in self.attributes]
            if self.fg is not None and not self.fg.is_transparent:
                seq = self.fg.ansi(tier_value, background=False)
                if seq:
                    codes.append(seq[2:-1])
            if self.bg is not None and not self.bg.is_transparent:
                seq = self.bg.ansi(tier_value, background=True)
                if seq:
                    codes.append(seq[2:-1])
        if not codes:
            return ""
        return f"\x1b[{';'.join(codes)}m"

    def apply(self, text: str, tier: Union[ColorTier, str] = ColorTier.TRUECOLOR) -> str:
        prefix = self.ansi_prefix(tier)
        if not prefix:
            return text
        return f"{prefix}{text}\x1b[0m"

    def as_dict(self) -> dict[str, Any]:
        return {
            "fg": self.fg.hex_rgb if self.fg is not None else None,
            "bg": self.bg.hex_rgb if self.bg is not None else None,
            "attrs": list(self.attributes),
        }


def ansi_sequence(style: TerminalStyle, tier: Union[ColorTier, str] = ColorTier.TRUECOLOR) -> str:
    """Return the SGR prefix for ``style`` (alias of ``style.ansi_prefix``)."""
    return style.ansi_prefix(tier)


def apply_style(
    text: str,
    style: TerminalStyle,
    tier: Union[ColorTier, str] = ColorTier.TRUECOLOR,
) -> str:
    return style.apply(text, tier)


# ---------------------------------------------------------------------------
# Monochrome attribute map
# ---------------------------------------------------------------------------


_MONO_ATTR_MAP: Mapping[str, tuple[str, ...]] = MappingProxyType(
    {
        "accent": ("bold",),
        "accent_hover": ("bold", "underline"),
        "accent_pressed": ("bold", "reverse"),
        "accent_contrast": ("bold", "reverse"),
        "accent_border": ("bold",),
        "border_subtle": ("dim",),
        "border": ("dim",),
        "border_strong": ("bold",),
        "border_accent": ("bold", "underline"),
        "text": (),
        "text_muted": ("dim",),
        "text_subtle": ("dim",),
        "text_inverse": ("bold", "reverse"),
        "text_on_accent": ("bold", "reverse"),
        "link": ("underline",),
        "hover": ("reverse",),
        "active": ("reverse",),
        "selection": ("reverse",),
        "selection_bg": ("reverse",),
        "accent_soft": ("reverse",),
        "focus": ("bold", "underline"),
        "focus_ring": ("bold", "underline"),
        "focus_soft": ("reverse",),
        "success": ("bold",),
        "status_ok": ("bold",),
        "warning": ("bold",),
        "status_warn": ("bold",),
        "error": ("bold",),
        "status_error": ("bold",),
        "info": ("bold",),
        "status_info": ("bold",),
        "status_idle": (),
        "status_muted": ("dim",),
        "code_keyword": ("bold",),
        "code_string": ("underline",),
        "code_number": ("bold", "underline"),
        "code_comment": ("dim", "italic"),
        "code_muted": ("dim",),
        "retrieval_neural": ("bold",),
        "retrieval_trace": ("underline",),
        "retrieval_graph": ("bold", "underline"),
        "retrieval_index": ("italic",),
        "graph_edge_active": ("bold",),
        "graph_grid": ("dim",),
        "graph_edge": ("dim",),
        "node_attention": ("bold",),
        "accent_glow": ("bold",),
    }
)


def mono_attrs_for(token: Union[str, Any]) -> tuple[str, ...]:
    """Attribute flags that carry meaning when colour is unavailable."""
    key = normalize_token(token)
    if key in _MONO_ATTR_MAP:
        return _MONO_ATTR_MAP[key]
    if key.endswith("_soft"):
        return ("reverse",)
    if key.startswith("border"):
        return ("dim",)
    if key.startswith("status_") or key in {"neutral", "neutral_soft", "muted"}:
        return ()
    if key.startswith("retrieval_"):
        return ("bold",)
    if key.startswith("node_") or key.startswith("viz_"):
        return ()
    return ()


# ---------------------------------------------------------------------------
# Style builders
# ---------------------------------------------------------------------------


def terminal_style(
    token: Union[str, Any],
    theme: Union[ThemeName, str, None] = None,
    tier: Union[ColorTier, str] = ColorTier.TRUECOLOR,
    *,
    on: Optional[Union[Color, str]] = None,
    attrs: Iterable[str] = (),
    background: Optional[Union[str, Any]] = None,
) -> TerminalStyle:
    """Build a :class:`TerminalStyle` for a semantic token at ``tier``."""
    theme_value = ThemeName.parse(theme or ThemeName.DARK)
    tier_value = ColorTier.parse(tier)
    extra = tuple(attrs)
    style = TerminalStyle().with_attrs(extra)
    if tier_value is ColorTier.MONOCHROME:
        mono = mono_attrs_for(token)
        style = style.with_attrs(mono)
        if background is not None:
            style = style.with_attrs(("reverse",))
        return style
    fg = color_for(token, theme_value, tier_value, on=on)
    fg_value = None if fg.is_transparent else fg
    bg_value = None
    if background is not None:
        bg = color_for(background, theme_value, tier_value, on=on)
        bg_value = None if bg.is_transparent else bg
    return replace(style, fg=fg_value, bg=bg_value)


def rich_style(
    token: Union[str, Any],
    theme: Union[ThemeName, str, None] = None,
    tier: Union[ColorTier, str] = ColorTier.TRUECOLOR,
    *,
    on: Optional[Union[Color, str]] = None,
    attrs: Iterable[str] = (),
    background: Optional[Union[str, Any]] = None,
) -> str:
    """Rich style string for a semantic token (e.g. ``'bold #ff6f7f'``)."""
    return terminal_style(token, theme, tier, on=on, attrs=attrs, background=background).rich_style()


def terminal_role_style(
    role: str,
    theme: Union[ThemeName, str, None] = None,
    tier: Union[ColorTier, str] = ColorTier.TRUECOLOR,
    *,
    on: Optional[Union[Color, str]] = None,
) -> TerminalStyle:
    """Style for a terminal text role (``brand``, ``secondary``, ``keycap`` ...)."""
    info = terminal_role(role)
    return terminal_style(info.tone, theme, tier, on=on, attrs=info.attrs)


def text_style(
    role: Union[TextRole, str],
    theme: Union[ThemeName, str, None] = None,
    tier: Union[ColorTier, str] = ColorTier.TRUECOLOR,
    *,
    on: Optional[Union[Color, str]] = None,
) -> TerminalStyle:
    """Style for a browser typography role."""
    token = type_token(role)
    return terminal_style(token.tone, theme, tier, on=on, attrs=token.terminal_attrs)


def state_style(
    state: str,
    theme: Union[ThemeName, str, None] = None,
    tier: Union[ColorTier, str] = ColorTier.TRUECOLOR,
    *,
    background: bool = False,
) -> TerminalStyle:
    """Style for a state (idle/queued/running/success/warning/error...)."""
    pair = state_color(state, theme)
    glyph = STATE_GLYPHS.get(pair.state)
    attrs = glyph.attrs if glyph is not None else ()
    tier_value = ColorTier.parse(tier)
    if tier_value is ColorTier.MONOCHROME:
        return TerminalStyle().with_attrs(attrs or mono_attrs_for(pair.fg_token))
    fg = color_for(pair.fg_token, theme, tier_value)
    bg = color_for(pair.bg_token, theme, tier_value) if background else None
    return TerminalStyle(fg=fg, bg=bg).with_attrs(attrs)


def rich_styles(
    theme: Union[ThemeName, str, None] = None,
    tier: Union[ColorTier, str] = ColorTier.TRUECOLOR,
) -> dict[str, str]:
    """Mapping of every semantic token (plus states/retrieval) to a Rich style."""
    theme_value = ThemeName.parse(theme or ThemeName.DARK)
    tier_value = ColorTier.parse(tier)
    styles: dict[str, str] = {}
    for token in SEMANTIC_TOKENS:
        if token.endswith("_soft") or token in {"overlay", "scrim", "glass", "shadow", "hover", "active"}:
            # Soft fills are backgrounds; expose them as background styles when used alone.
            color = color_for(token, theme_value, tier_value)
            if tier_value is ColorTier.MONOCHROME:
                styles[token] = TerminalStyle().with_attrs(mono_attrs_for(token)).rich_style()
            elif color.is_transparent:
                styles[token] = "default"
            else:
                styles[token] = f"on {color.hex_rgb}"
            continue
        styles[token] = terminal_style(token, theme_value, tier_value).rich_style()
    for state in STATE_ORDER:
        styles[f"state.{state}"] = state_style(state, theme_value, tier_value).rich_style()
    for category in RETRIEVAL_CATEGORIES:
        styles[f"retrieval.{category}"] = terminal_style(
            RETRIEVAL_CATEGORIES[category].color_token, theme_value, tier_value
        ).rich_style()
    for role in TERMINAL_ROLES:
        styles[f"text.{role}"] = terminal_role_style(role, theme_value, tier_value).rich_style()
    return styles


# ---------------------------------------------------------------------------
# CSS custom properties (browser Studio)
# ---------------------------------------------------------------------------

#: Studio CSS variable suffix aliases (semantic token -> tokens.css name).
BROWSER_CSS_ALIASES: Mapping[str, str] = MappingProxyType(
    {
        "background": "bg-canvas",
        "background_alt": "bg-canvas-2",
        "surface": "bg-surface",
        "surface_raised": "bg-surface-raised",
        "elevated": "bg-elevated",
        "inset": "bg-inset",
        "hover": "bg-hover",
        "active": "bg-active",
        "overlay": "bg-overlay",
        "scrim": "scrim",
        "glass": "glass",
        "topbar_bg": "topbar-bg",
        "border_subtle": "border-subtle",
        "border": "border",
        "border_strong": "border-strong",
        "border_accent": "border-accent",
        "text": "text",
        "text_muted": "text-muted",
        "text_subtle": "text-subtle",
        "text_inverse": "text-inverse",
        "text_on_accent": "text-on-accent",
        "link": "link",
        "accent": "accent",
        "accent_hover": "accent-hover",
        "accent_pressed": "accent-pressed",
        "accent_contrast": "accent-contrast",
        "accent_soft": "accent-soft",
        "accent_border": "accent-border",
        "accent_glow": "accent-glow",
        "neutral_soft": "neutral-soft",
        "info": "info",
        "info_soft": "info-soft",
        "success": "success",
        "success_soft": "success-soft",
        "warning": "warning",
        "warning_soft": "warning-soft",
        "error": "danger",
        "error_soft": "danger-soft",
        "code_bg": "code-bg",
        "code_bg_header": "code-bg-header",
        "code_border": "code-border",
        "code_text": "code-text",
        "code_muted": "code-muted",
        "code_keyword": "code-keyword",
        "code_string": "code-string",
        "code_number": "code-number",
        "code_comment": "code-comment",
        "graph_canvas": "graph-canvas",
        "graph_grid": "graph-grid",
        "graph_edge": "graph-edge",
        "graph_edge_active": "graph-edge-active",
        "graph_selection": "graph-selection",
        "node_input": "graph-node-input",
        "node_op": "graph-node-op",
        "node_weights": "graph-node-weights",
        "node_attention": "graph-node-attention",
        "node_activation": "graph-node-activation",
        "node_output": "graph-node-output",
        "node_control": "graph-node-control",
        "node_const": "graph-node-const",
        "focus": "focus-ring",
        "focus_ring": "focus-ring",
        "focus_soft": "focus-soft",
        "selection": "selection-bg",
        "selection_bg": "selection-bg",
        "scrollbar_track": "scrollbar-track",
        "scrollbar_thumb": "scrollbar-thumb",
        "scrollbar_thumb_hover": "scrollbar-thumb-hover",
        "shadow": "shadow-color",
    }
)


def browser_css_aliases() -> Mapping[str, str]:
    """Semantic token -> browser tokens.css alias (without ``--qw-`` prefix)."""
    return BROWSER_CSS_ALIASES


def semantic_css_value(
    token: Union[str, Any],
    theme: Union[ThemeName, str, None] = None,
    tier: Optional[Union[ColorTier, str]] = None,
) -> str:
    """CSS value for a semantic token: exact when truecolor, quantised otherwise."""
    theme_value = ThemeName.parse(theme or ThemeName.DARK)
    tier_value = ColorTier.parse(tier) if tier is not None else ColorTier.TRUECOLOR
    raw = theme_palette(theme_value).get(token)
    if tier_value is ColorTier.TRUECOLOR:
        if raw.is_transparent:
            return "transparent"
        return raw.css
    if tier_value is ColorTier.MONOCHROME:
        mono = mono_color_for(token, theme_value)
        return mono.css
    if raw.is_transparent:
        return "transparent"
    resolved = resolve_color(token, theme_value)
    quantised = quantize(resolved, tier_value, background=theme_surface(theme_value))
    return quantised.css


def css_variables(
    theme: Union[ThemeName, str, None] = None,
    tier: Optional[Union[ColorTier, str]] = None,
    density: Union[Density, str] = "comfortable",
    *,
    reduced_motion: bool = False,
    prefix: str = "qw",
) -> dict[str, str]:
    """Complete ``--qw-*`` custom-property map (keys omit the leading ``--``)."""
    theme_value = ThemeName.parse(theme or ThemeName.DARK)
    tier_value = ColorTier.parse(tier) if tier is not None else ColorTier.TRUECOLOR
    density_value = Density.parse(density)
    p = str(prefix or "qw").strip("-").lower()

    variables: dict[str, str] = {}
    # Canonical semantic variables + browser Studio aliases.
    for token in SEMANTIC_TOKENS:
        value = semantic_css_value(token, theme_value, tier_value)
        canonical = f"{p}-{token.replace('_', '-')}"
        variables[canonical] = value
        alias = BROWSER_CSS_ALIASES.get(token)
        if alias:
            variables[f"{p}-{alias}"] = value
    # Shadow colour + shadows.
    r, g, b = _shadow_rgb_for(theme_value)
    variables[f"{p}-shadow-rgb"] = f"{r} {g} {b}"
    for name in SHADOWS:
        variables[f"{p}-shadow-{name}"] = shadow_css(name, theme_value)

    # Typography.
    variables[f"{p}-font-sans"] = FONTS["sans"]
    variables[f"{p}-font-mono"] = FONTS["mono"]
    for key, value in FONT_SIZES.items():
        variables[f"{p}-text-{key}"] = value
    for key, value in FONT_WEIGHTS.items():
        variables[f"{p}-weight-{key}"] = str(value)
    for key, value in LINE_HEIGHTS.items():
        variables[f"{p}-leading-{key}"] = f"{value:g}"
    for key, value in LETTER_SPACINGS.items():
        variables[f"{p}-tracking-{key}"] = f"{value:g}em"
    for role, token in TYPE_SCALE.items():
        variables.update(token.css_variables())

    # Spacing (4 px grid + t-shirt aliases used by tokens.css).
    for key, px in SPACING_PX.items():
        variables[f"{p}-space-{key}"] = f"{px / 16:g}rem" if px else "0"
    for key, px in RADII_PX.items():
        variables[f"{p}-radius-{key}"] = f"{px}px"
    for layer, value in Z_LAYERS.items():
        variables[f"{p}-z-{layer}"] = str(value)

    # Motion.
    variables.update(motion_css_variables(reduced_motion=reduced_motion, prefix=p))
    variables[f"{p}-dur-base"] = f"{duration_ms('base', reduced_motion=reduced_motion)}ms"
    variables[f"{p}-dur-instant"] = f"{duration_ms('instant', reduced_motion=reduced_motion)}ms"
    variables[f"{p}-dur-fast"] = f"{duration_ms('fast', reduced_motion=reduced_motion)}ms"
    variables[f"{p}-dur-slow"] = f"{duration_ms('slow', reduced_motion=reduced_motion)}ms"
    variables[f"{p}-dur-slower"] = f"{duration_ms('slower', reduced_motion=reduced_motion)}ms"

    # Layout and density.
    variables[f"{p}-topbar-h"] = f"{LAYOUT.topbar_height_px}px"
    variables[f"{p}-statusbar-h"] = f"{LAYOUT.statusbar_height_px}px"
    variables[f"{p}-sidebar-w"] = f"{LAYOUT.sidebar_width_px}px"
    variables[f"{p}-sidebar-w-collapsed"] = f"{LAYOUT.sidebar_collapsed_px}px"
    variables[f"{p}-context-w"] = f"{LAYOUT.context_width_px}px"
    metrics = DENSITY_METRICS[density_value]
    variables[f"{p}-control-h-sm"] = f"{metrics.control_height_sm}px"
    variables[f"{p}-control-h-md"] = f"{metrics.control_height_md}px"
    variables[f"{p}-control-h-lg"] = f"{metrics.control_height_lg}px"
    variables[f"{p}-row-h"] = f"{metrics.row_height_px}px"
    variables[f"{p}-pad-x"] = f"{metrics.padding_x_px}px"
    variables[f"{p}-pad-y"] = f"{metrics.padding_y_px}px"
    variables[f"{p}-gap"] = f"{metrics.gap_px}px"
    variables[f"{p}-section-gap"] = f"{metrics.section_gap_px}px"
    variables[f"{p}-font-scale"] = f"{metrics.font_scale:g}"
    variables[f"{p}-density"] = density_value.value
    for name, value in BREAKPOINTS.items():
        variables[f"{p}-bp-{name.replace('_', '-')}"] = f"{value}px"
    return variables


def _shadow_rgb_for(theme: ThemeName) -> tuple[int, int, int]:
    from .scales import shadow_rgb

    return shadow_rgb(theme)


BASE_CSS_RULES = """\
/* QWAN Studio base rules (token-driven, no hard-coded colours) */
*, *::before, *::after { box-sizing: border-box; }
html, body {
  margin: 0;
  min-height: 100%;
  background: var(--qw-bg-canvas);
  color: var(--qw-text);
  font-family: var(--qw-font-sans);
  font-size: var(--qw-text-base);
  line-height: var(--qw-leading-normal);
  -webkit-font-smoothing: antialiased;
}
code, pre, kbd, samp {
  font-family: var(--qw-font-mono);
  font-size: var(--qw-text-sm);
}
:focus-visible {
  outline: 2px solid var(--qw-focus-ring);
  outline-offset: 2px;
}
::selection {
  background: var(--qw-selection-bg);
  color: var(--qw-text);
}
::placeholder { color: var(--qw-text-subtle); }
.qw-eyebrow {
  font-size: var(--qw-text-xs);
  font-weight: var(--qw-weight-semibold);
  letter-spacing: var(--qw-tracking-wide);
  text-transform: uppercase;
  color: var(--qw-text-muted);
}
.qw-caption { font-size: var(--qw-text-xs); color: var(--qw-text-subtle); }
.qw-mono { font-family: var(--qw-font-mono); }
.qw-surface { background: var(--qw-bg-surface); border: 1px solid var(--qw-border); border-radius: var(--qw-radius-lg); }
.qw-raised { background: var(--qw-bg-surface-raised); box-shadow: var(--qw-shadow-sm); }
.qw-elevated { background: var(--qw-bg-elevated); box-shadow: var(--qw-shadow-md); }
.qw-pad { padding: var(--qw-pad-y) var(--qw-pad-x); }
.qw-gap { gap: var(--qw-gap); }
"""


def css_declaration_block(
    theme: Union[ThemeName, str, None] = None,
    tier: Optional[Union[ColorTier, str]] = None,
    density: Union[Density, str] = "comfortable",
    *,
    reduced_motion: bool = False,
    prefix: str = "qw",
    indent: str = "  ",
) -> str:
    lines = []
    for key, value in css_variables(
        theme, tier, density, reduced_motion=reduced_motion, prefix=prefix
    ).items():
        lines.append(f"{indent}--{key}: {value};")
    return "\n".join(lines)


def render_css(
    theme: Union[ThemeName, str, None] = "dark",
    tier: Optional[Union[ColorTier, str]] = None,
    density: Union[Density, str] = "comfortable",
    *,
    reduced_motion: bool = False,
    include_base: bool = True,
    include_reduced_motion_media: bool = True,
) -> str:
    """Render a self-contained CSS block for one theme variant."""
    theme_value = ThemeName.parse(theme or ThemeName.DARK)
    spec = THEME_SPECS[theme_value]
    tier_label = ColorTier.parse(tier).value if tier is not None else "truecolor"
    header = (
        f"/* QWAN Studio design tokens — {theme_value.value} "
        f"({Density.parse(density).value}, {tier_label}) */\n"
    )
    if theme_value is ThemeName.DARK:
        selector = ':root,\n:root[data-theme="dark"]'
    else:
        selector = f':root[data-theme="{theme_value.value}"]'
    block = (
        f"{selector} {{\n"
        f"  color-scheme: {spec.color_scheme};\n"
        f"{css_declaration_block(theme_value, tier, density, reduced_motion=reduced_motion)}\n"
        f"}}\n"
    )
    parts = [header, block]
    if include_reduced_motion_media and not reduced_motion:
        zero = "\n".join(
            f"    --qw-dur-{name}: 0ms;" for name in ("instant", "fast", "base", "slow", "slower")
        )
        parts.append(
            "@media (prefers-reduced-motion: reduce) {\n"
            "  :root {\n"
            f"{zero}\n"
            "  }\n"
            "}\n"
        )
    if include_base:
        parts.append(BASE_CSS_RULES)
    return "\n".join(parts)


def theme_css(
    theme: Union[ThemeName, str, None] = "dark",
    tier: Optional[Union[ColorTier, str]] = None,
    density: Union[Density, str] = "comfortable",
    **kwargs: Any,
) -> str:
    """Alias for :func:`render_css`."""
    return render_css(theme, tier, density, **kwargs)


def all_theme_stylesheets(
    tier: Optional[Union[ColorTier, str]] = None,
    density: Union[Density, str] = "comfortable",
    **kwargs: Any,
) -> dict[str, str]:
    """CSS for every built-in theme, keyed by theme name."""
    return {
        name.value: render_css(name, tier, density, **kwargs)
        for name in THEME_SPECS
    }


# ---------------------------------------------------------------------------
# Textual variables and stylesheet
# ---------------------------------------------------------------------------

#: Standard Textual theme variables mapped to semantic roles.
CORE_VARIABLES: Mapping[str, str] = MappingProxyType(
    {
        "primary": "accent",
        "secondary": "info",
        "accent": "accent",
        "foreground": "text",
        "background": "background",
        "surface": "surface",
        "panel": "surface_raised",
        "boost": "elevated",
        "success": "success",
        "warning": "warning",
        "error": "error",
        "info": "info",
        "muted": "text_muted",
        "text": "text",
        "text-muted": "text_muted",
        "text-disabled": "text_subtle",
        "link": "link",
        "border": "border",
        "border-blurred": "border_subtle",
        "footer-key-foreground": "accent",
        "footer-key-background": "surface_raised",
        "footer-description-foreground": "text_muted",
        "footer-description-background": "surface_raised",
        "scrollbar": "scrollbar_thumb",
        "scrollbar-hover": "scrollbar_thumb_hover",
        "scrollbar-background": "scrollbar_track",
        "input-cursor": "focus",
        "input-selection-background": "selection",
        "toggle-button--on": "accent",
        "button--foreground": "text",
        "button--background": "surface_raised",
        "button--hover--background": "hover",
        "button--focus--background": "active",
        "button--disabled--background": "surface_raised",
        "button--disabled--foreground": "text_subtle",
    }
)


def textual_variables(
    theme: Union[ThemeName, str, None] = None,
    tier: Optional[Union[ColorTier, str]] = None,
    density: Union[Density, str] = "comfortable",
    *,
    reduced_motion: bool = False,
    prefix: str = "qwan",
) -> dict[str, str]:
    """Textual CSS variables (keys omit ``$``) for theme/tier/density.

    Every semantic role is ``qwan-<kebab-role>`` (e.g. ``qwan-surface-raised``)
    and standard Textual names (``primary``, ``surface``, ``error`` ...) are
    included with resolved values.  Scales use ``qwan-space-4``,
    ``qwan-radius-md``, ``qwan-duration-fast``, ``qwan-ease-out``,
    ``qwan-shadow-md``, ``qwan-pad-x``, ``qwan-control-height`` etc.
    """
    theme_value = ThemeName.parse(theme or ThemeName.DARK)
    tier_value = ColorTier.parse(tier) if tier is not None else ColorTier.TRUECOLOR
    density_value = Density.parse(density)
    p = str(prefix or "qwan").strip("-").lower()

    variables: dict[str, str] = {}
    color_values: dict[str, str] = {}
    for token in SEMANTIC_TOKENS:
        value = semantic_css_value(token, theme_value, tier_value)
        color_values[token] = value
        variables[f"{p}-{token.replace('_', '-')}"] = value
    for alias, token in CORE_VARIABLES.items():
        variables[alias] = color_values.get(token, "#000000")

    for key, px in SPACING_PX.items():
        variables[f"{p}-space-{key}"] = f"{px}px" if px else "0"
    for key in RADII_PX:
        variables[f"{p}-radius-{key}"] = radius_css(key)
    for name in SHADOWS:
        variables[f"{p}-shadow-{name}"] = shadow_css(name, theme_value)
    for name in ("instant", "fast", "base", "slow", "slower", "none"):
        variables[f"{p}-duration-{name}"] = f"{duration_ms(name, reduced_motion=reduced_motion)}ms"
    for name in ("standard", "out", "in", "spring", "linear", "none"):
        variables[f"{p}-ease-{name}"] = easing(name).css
    for layer, value in Z_LAYERS.items():
        variables[f"{p}-z-{layer}"] = str(value)
    for key, value in FONTS.items():
        variables[f"{p}-font-{key}"] = value
    for key, value in FONT_SIZES.items():
        variables[f"{p}-text-{key}"] = value
    variables[f"{p}-text-base-px"] = f"{FONT_SIZES_PX['base']}px"
    for key, value in FONT_WEIGHTS.items():
        variables[f"{p}-weight-{key}"] = str(value)
    for key, value in LINE_HEIGHTS.items():
        variables[f"{p}-leading-{key}"] = f"{value:g}"
    for key, value in LETTER_SPACINGS.items():
        variables[f"{p}-tracking-{key}"] = f"{value:g}em"

    metrics = DENSITY_METRICS[density_value]
    for key in (
        "padding_x", "padding_y", "gap", "section_gap", "card_padding", "panel_padding",
        "control_height", "input_height", "button_height", "row_height",
        "table_header_height", "header_padding_x", "header_padding_y",
        "footer_padding_x", "footer_padding_y", "toast_padding_x", "toast_padding_y",
        "modal_padding", "modal_padding_x", "modal_padding_y",
    ):
        variables[f"{p}-{key.replace('_', '-')}"] = str(getattr(metrics, key))
    variables[f"{p}-pad-x"] = str(metrics.padding_x)
    variables[f"{p}-pad-y"] = str(metrics.padding_y)
    variables[f"{p}-control-height"] = str(metrics.control_height)
    variables[f"{p}-density"] = density_value.value
    variables[f"{p}-sidebar-width"] = str(LAYOUT.sidebar_cols)
    variables[f"{p}-sidebar-rail-width"] = str(LAYOUT.sidebar_rail_cols)
    variables[f"{p}-context-width"] = str(LAYOUT.context_cols)
    variables[f"{p}-main-min-width"] = str(LAYOUT.main_min_cols)
    variables[f"{p}-topbar-height"] = str(LAYOUT.topbar_rows)
    variables[f"{p}-statusbar-height"] = str(LAYOUT.statusbar_rows)
    return variables


def textual_declaration_block(
    theme: Union[ThemeName, str, None] = None,
    tier: Optional[Union[ColorTier, str]] = None,
    density: Union[Density, str] = "comfortable",
    *,
    reduced_motion: bool = False,
    prefix: str = "qwan",
) -> str:
    lines = [
        f"${key}: {value};"
        for key, value in textual_variables(
            theme, tier, density, reduced_motion=reduced_motion, prefix=prefix
        ).items()
    ]
    return "\n".join(lines)


BASE_TEXTUAL_RULES = """\
/* QWAN Studio Textual base rules */
Screen {
    background: $qwan-background;
    color: $qwan-text;
}
Static {
    color: $qwan-text;
}
.qw-eyebrow {
    color: $qwan-text-muted;
    text-style: bold;
}
.qw-caption {
    color: $qwan-text-subtle;
}
.qw-code {
    color: $qwan-code-text;
    background: $qwan-code-bg;
}
.qw-panel {
    background: $qwan-surface;
    border: round $qwan-border;
}
.qw-raised {
    background: $qwan-surface-raised;
    border: round $qwan-border;
}
.qw-error {
    color: $qwan-error;
    text-style: bold;
}
.qw-success {
    color: $qwan-success;
    text-style: bold;
}
.qw-warning {
    color: $qwan-warning;
    text-style: bold;
}
.qw-info {
    color: $qwan-info;
}
Input {
    background: $qwan-surface;
    color: $qwan-text;
    border: round $qwan-border;
}
Input:focus {
    border: round $qwan-focus-ring;
}
Button {
    background: $qwan-surface-raised;
    color: $qwan-text;
    border: round $qwan-border;
    min-height: $qwan-control-height;
}
Button:focus {
    border: round $qwan-focus-ring;
}
Button.-primary {
    background: $qwan-accent;
    color: $qwan-text-on-accent;
    text-style: bold;
}
Toast {
    background: $qwan-surface-raised;
    border: round $qwan-border-strong;
}
"""


def render_textual_css(
    theme: Union[ThemeName, str, None] = "dark",
    tier: Optional[Union[ColorTier, str]] = None,
    density: Union[Density, str] = "comfortable",
    *,
    reduced_motion: bool = False,
    include_base: bool = True,
    prefix: str = "qwan",
) -> str:
    """Render a ready-to-embed Textual stylesheet with ``$qwan-*`` variables."""
    theme_value = ThemeName.parse(theme or ThemeName.DARK)
    tier_label = ColorTier.parse(tier).value if tier is not None else "truecolor"
    header = (
        f"/* QWAN Studio Textual theme — {theme_value.value} "
        f"({Density.parse(density).value}, {tier_label}) */\n"
    )
    declarations = textual_declaration_block(
        theme_value, tier, density, reduced_motion=reduced_motion, prefix=prefix
    )
    parts = [header, declarations]
    if include_base:
        parts.append(BASE_TEXTUAL_RULES)
    return "\n".join(parts)


def theme_textual_css(
    theme: Union[ThemeName, str, None] = "dark",
    tier: Optional[Union[ColorTier, str]] = None,
    density: Union[Density, str] = "comfortable",
    **kwargs: Any,
) -> str:
    return render_textual_css(theme, tier, density, **kwargs)


# ---------------------------------------------------------------------------
# Gradients
# ---------------------------------------------------------------------------


def gradient_css(
    name: str = "signal",
    theme: Union[ThemeName, str, None] = None,
    *,
    angle_deg: int = 90,
    tier: Optional[Union[ColorTier, str]] = None,
) -> str:
    """CSS ``linear-gradient(...)`` value for a named gradient."""
    theme_value = ThemeName.parse(theme or ThemeName.DARK)
    gradient = gradient_for(name, theme_value)
    tier_value = ColorTier.parse(tier) if tier is not None else ColorTier.TRUECOLOR
    if tier_value is not ColorTier.TRUECOLOR:
        gradient = gradient.quantized(tier_value, background=theme_surface(theme_value))
    return gradient.css(angle_deg)


def gradient_cells(
    name: str = "signal",
    width: int = 24,
    theme: Union[ThemeName, str, None] = None,
    tier: Union[ColorTier, str] = ColorTier.TRUECOLOR,
) -> tuple[Color, ...]:
    """Per-cell gradient colours with tier fallbacks.

    truecolor samples the stops; ansi256/ansi16 snap cells to the tier palette
    (16-colour collapses to the accent); monochrome yields one foreground tone.
    """
    theme_value = ThemeName.parse(theme or ThemeName.DARK)
    tier_value = ColorTier.parse(tier)
    gradient = gradient_for(name, theme_value)
    cells = gradient.strip(width)
    if tier_value is ColorTier.TRUECOLOR:
        return cells
    surface = theme_surface(theme_value)
    if tier_value is ColorTier.MONOCHROME:
        return tuple(mono_color_for("accent", theme_value) for _ in cells)
    if tier_value is ColorTier.ANSI16:
        solid = quantize(gradient.stops[0].color, ColorTier.ANSI16, background=surface)
        return tuple(solid for _ in cells)
    return tuple(quantize(color, ColorTier.ANSI256, background=surface) for color in cells)


def gradient_rule(
    name: str = "signal",
    width: int = 24,
    theme: Union[ThemeName, str, None] = None,
    tier: Union[ColorTier, str] = ColorTier.TRUECOLOR,
    *,
    ascii_mode: bool = False,
    reduced_motion: bool = False,
) -> str:
    """Render a 1-row gradient rule (top bar / brand accent).

    Falls back to a solid accent rule for 16-colour/monochrome or reduced
    motion; ASCII uses ``=``.  Includes ANSI escape sequences for terminal use.
    """
    theme_value = ThemeName.parse(theme or ThemeName.DARK)
    tier_value = ColorTier.parse(tier)
    glyph = "=" if ascii_mode else "━"
    count = max(0, int(width))
    if count == 0:
        return ""
    if reduced_motion or tier_value in (ColorTier.ANSI16, ColorTier.MONOCHROME) or (ascii_mode and tier_value is ColorTier.ANSI16):
        color = color_for("accent", theme_value, tier_value)
        if tier_value is ColorTier.MONOCHROME:
            return glyph * count
        return f"{color.ansi(tier_value, background=False)}{glyph * count}\x1b[0m"
    cells = gradient_cells(name, count, theme_value, tier_value)
    pieces: list[str] = []
    for color in cells:
        if tier_value is ColorTier.TRUECOLOR:
            pieces.append(f"\x1b[38;2;{color.r};{color.g};{color.b}m{glyph}")
        else:
            pieces.append(f"{color.ansi(tier_value, background=False)}{glyph}")
    return "".join(pieces) + "\x1b[0m"
