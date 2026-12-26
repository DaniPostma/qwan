"""Textual CSS variable mapping and stylesheet generation for QWAN themes.

Textual themes expose a flat mapping of variable names (without ``$``) to CSS
values.  :func:`textual_variables` produces that mapping from the design
tokens for any theme, colour tier, and density; :func:`render_theme_css`
renders a ready-to-embed Textual stylesheet with ``$qwan-*`` declarations plus
minimal base shell rules.

Every semantic colour is available as ``$qwan-<kebab-role>`` (for example
``$qwan-accent``, ``$qwan-surface-raised``, ``$qwan-error-soft``) and the
standard Textual names (``$primary``, ``$background``, ``$surface``,
``$success`` ...) are aliased to the matching semantic roles.  Scales use
``$qwan-space-4``, ``$qwan-radius-md``, ``$qwan-duration-fast``,
``$qwan-ease-out``, ``$qwan-z-modal``, ``$qwan-shadow-md`` and density metrics
such as ``$qwan-pad-x``/``$qwan-control-height``.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Union

from .metrics import (
    BORDERS,
    BREAKPOINTS,
    DENSITY_METRICS,
    DURATION_MS,
    EASINGS,
    FONTS,
    LAYERS,
    LAYOUT,
    RADII,
    SHADOWS,
    Density,
    border,
    density_metrics,
    duration_ms,
    shadow_css,
    spacing_cells,
    theme_border,
)
from .palette import (
    SemanticColors,
    mono_attrs_for,
    theme_semantic,
    tier_hex,
)
from .tokens import (
    ColorTier,
    EasingName,
    SemanticToken,
    ThemeName,
    theme_name,
)

__all__ = [
    "BASE_CSS_RULES",
    "CORE_VARIABLES",
    "CSS_VARIABLE_PREFIX",
    "all_theme_stylesheets",
    "base_css_rules",
    "css_var_name",
    "css_var_ref",
    "kebab_case",
    "metric_css_variables",
    "mono_css_text_styles",
    "render_theme_css",
    "render_theme_variables",
    "semantic_css_variables",
    "textual_theme_variables",
    "textual_variables",
    "theme_css_variables",
    "qwan_variables",
]

CSS_VARIABLE_PREFIX = "qwan"


def kebab_case(name: str) -> str:
    """Convert ``surface_raised`` to ``surface-raised``."""
    return name.strip().replace("_", "-").lower()


def css_var_name(name: str, prefix: str = CSS_VARIABLE_PREFIX) -> str:
    """Return an unprefixed variable name, e.g. ``qwan-surface-raised``."""
    return f"{prefix}-{kebab_case(name)}"


def css_var_ref(name: str) -> str:
    """Return a Textual variable reference, e.g. ``$qwan-surface-raised``."""
    return f"${css_var_name(name)}"


#: Standard Textual CSS variables mapped to QWAN semantic roles.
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
        "scrollbar": "scrollbar",
        "scrollbar-hover": "scrollbar_hover",
        "scrollbar-background": "background",
        "scrollbar-corner-color": "background",
        "input-selection-background": "selection",
    }
)


def semantic_css_variables(
    theme: Union[ThemeName, str, None] = None,
    tier: Union[ColorTier, str] = ColorTier.TRUECOLOR,
) -> dict[str, str]:
    """Every semantic role as ``qwan-<kebab>`` -> CSS colour."""
    theme_value = theme_name(theme)
    tier_value = ColorTier.parse(tier)
    return {
        css_var_name(token.value): tier_hex(token, theme_value, tier_value)
        for token in SemanticToken
    }


def metric_css_variables(
    density: Union[Density, str] = Density.COMFORTABLE,
    theme: Union[ThemeName, str, None] = ThemeName.DARK,
) -> dict[str, str]:
    """Typography, spacing, shape, motion, layer and density CSS variables."""
    density_value = Density.parse(density)
    theme_value = theme_name(theme)
    metrics = density_metrics(density_value)
    variables: dict[str, str] = {}

    for family in ("mono", "sans", "display"):
        variables[css_var_name(f"font-{family}")] = FONTS[family]

    for token in ("0", "1", "2", "3", "4", "5", "6", "7", "8", "10", "12", "16", "20", "24"):
        variables[css_var_name(f"space-{token}")] = str(
            spacing_cells(token, density_value)
        )
    for name, value in RADII.items():
        variables[css_var_name(f"radius-{name}")] = f"{value}px"
    for name, token in SHADOWS.items():
        variables[css_var_name(f"shadow-{name}")] = shadow_css(name, theme_value)
    for name, value in DURATION_MS.items():
        variables[css_var_name(f"duration-{name}")] = f"{value}ms"
    for name, token in EASINGS.items():
        variables[css_var_name(f"ease-{name.value}")] = token.css
    for name, value in LAYERS.items():
        variables[css_var_name(f"z-{name}")] = str(value)

    variables.update(
        {
            css_var_name("theme"): theme_value.value,
            css_var_name("density"): density_value.value,
            css_var_name("border-style"): border(theme_border(theme_value)).textual,
            css_var_name("border-glyph-h"): border(theme_border(theme_value)).glyphs.horizontal,
            css_var_name("border-glyph-v"): border(theme_border(theme_value)).glyphs.vertical,
            css_var_name("topbar-height"): str(LAYOUT.topbar_height),
            css_var_name("statusbar-height"): str(LAYOUT.statusbar_height),
            css_var_name("footer-height"): str(LAYOUT.footer_height),
            css_var_name("sidebar-width"): str(LAYOUT.sidebar_width),
            css_var_name("sidebar-collapsed-width"): str(LAYOUT.sidebar_collapsed_width),
            css_var_name("context-panel-width"): str(LAYOUT.context_panel_width),
            css_var_name("modal-max-width"): str(LAYOUT.modal_max_width),
            css_var_name("modal-max-height"): str(LAYOUT.modal_max_height),
            css_var_name("palette-max-width"): str(LAYOUT.palette_max_width),
            css_var_name("toast-max-width"): str(LAYOUT.toast_max_width),
            css_var_name("max-content-width"): str(LAYOUT.max_content_width),
        }
    )
    for name, value in metrics.as_dict().items():
        variables[css_var_name(name)] = str(value)
    variables[css_var_name("pad-x")] = str(metrics.padding_x)
    variables[css_var_name("pad-y")] = str(metrics.padding_y)
    for name, value in BREAKPOINTS.items():
        variables[css_var_name(f"breakpoint-{name}")] = str(value)
    return variables


def textual_variables(
    theme: Union[ThemeName, str, None] = ThemeName.DARK,
    tier: Union[ColorTier, str] = ColorTier.TRUECOLOR,
    density: Union[Density, str] = Density.COMFORTABLE,
) -> dict[str, str]:
    """Full Textual variable mapping (no ``$`` prefix) for a theme setup."""
    theme_value = theme_name(theme)
    tier_value = ColorTier.parse(tier)
    density_value = Density.parse(density)
    semantic_vars = semantic_css_variables(theme_value, tier_value)
    variables: dict[str, str] = dict(semantic_vars)
    for name, role in CORE_VARIABLES.items():
        variables[name] = semantic_vars[css_var_name(role)]
    variables["dark"] = "true" if theme_value.is_dark else "false"
    variables["light"] = "false" if theme_value.is_dark else "true"
    variables.update(metric_css_variables(density_value, theme_value))
    variables[css_var_name("tier")] = tier_value.value
    variables[css_var_name("color-enabled")] = "true" if tier_value.has_color else "false"
    return variables


textual_theme_variables = textual_variables
theme_css_variables = textual_variables
qwan_variables = textual_variables


def mono_css_text_styles(
    theme: Union[ThemeName, str, None] = ThemeName.DARK,
) -> dict[str, str]:
    """Map semantic roles to Textual ``text-style`` strings for monochrome use."""
    theme_name(theme)
    styles: dict[str, str] = {}
    for token in SemanticToken:
        attrs = mono_attrs_for(token)
        if attrs:
            styles[token.value] = " ".join(attrs)
    return styles


def render_theme_variables(
    theme: Union[ThemeName, str, None] = ThemeName.DARK,
    tier: Union[ColorTier, str] = ColorTier.TRUECOLOR,
    density: Union[Density, str] = Density.COMFORTABLE,
) -> str:
    """Render the ``$name: value;`` declarations for one theme."""
    theme_value = theme_name(theme)
    variables = textual_variables(theme_value, tier, density)
    lines = [
        f"/* QWAN theme: {theme_value.value} | tier: {ColorTier.parse(tier).value} | density: {Density.parse(density).value} */"
    ]
    for name, value in variables.items():
        lines.append(f"${name}: {value};")
    return "\n".join(lines)


BASE_CSS_RULES = """\
Screen {
    background: $qwan-background;
    color: $qwan-text;
}

Header {
    background: $qwan-surface;
    color: $qwan-text;
    border-bottom: $qwan-border-style $qwan-border;
}

Footer {
    background: $qwan-surface-raised;
    color: $qwan-text-muted;
}

Button {
    border: $qwan-border-style $qwan-border-strong;
    background: $qwan-surface-raised;
    color: $qwan-text;
    padding: 0 $qwan-pad-x;
}
Button:hover {
    background: $qwan-hover;
    border: $qwan-border-style $qwan-accent-border;
}
Button:focus {
    border: $qwan-border-style $qwan-focus;
}
Button.-primary {
    background: $qwan-accent;
    color: $qwan-text-on-accent;
    border: $qwan-border-style $qwan-accent;
}
Button.-primary:hover {
    background: $qwan-accent-hover;
}
Button.-error {
    background: $qwan-error-soft;
    color: $qwan-error;
    border: $qwan-border-style $qwan-error;
}

Input, TextArea {
    background: $qwan-inset;
    color: $qwan-text;
    border: $qwan-border-style $qwan-border;
}
Input:focus, TextArea:focus {
    border: $qwan-border-style $qwan-focus;
}

Panel, Card {
    background: $qwan-surface;
    border: $qwan-border-style $qwan-border;
    padding: $qwan-card-padding;
}

Toast {
    background: $qwan-elevated;
    color: $qwan-text;
    border: $qwan-border-style $qwan-border-strong;
}
"""


def base_css_rules() -> str:
    return BASE_CSS_RULES


def render_theme_css(
    theme: Union[ThemeName, str, None] = ThemeName.DARK,
    tier: Union[ColorTier, str] = ColorTier.TRUECOLOR,
    density: Union[Density, str] = Density.COMFORTABLE,
    *,
    include_base_styles: bool = True,
    include_header: bool = True,
) -> str:
    """Render a self-contained Textual CSS snippet for a theme configuration.

    Declare the returned text in a Textual stylesheet (or inject the mapping
    from :func:`textual_variables` through ``App.get_css_variables``).
    """
    blocks: list[str] = []
    if include_header:
        blocks.append(
            "/* QWAN design tokens -> Textual CSS variables.\n"
            " * Generated by design.tokens.theme_css; do not edit by hand.\n"
            f" * theme={theme_name(theme).value} tier={ColorTier.parse(tier).value} "
            f"density={Density.parse(density).value}\n"
            " */"
        )
    blocks.append(render_theme_variables(theme, tier, density))
    if include_base_styles:
        blocks.append(BASE_CSS_RULES.rstrip())
    return "\n\n".join(blocks) + "\n"


def all_theme_stylesheets(
    tier: Union[ColorTier, str] = ColorTier.TRUECOLOR,
    density: Union[Density, str] = Density.COMFORTABLE,
    *,
    include_base_styles: bool = False,
) -> dict[ThemeName, str]:
    """Render one stylesheet per theme (useful for theme switching/tests)."""
    return {
        theme: render_theme_css(theme, tier, density, include_base_styles=include_base_styles)
        for theme in ThemeName
    }
