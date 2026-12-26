"""QWAN CLI design tokens — the single source of truth for visuals.

Import from this package instead of hard-coding colours, spacing, glyphs or
timings in widgets, shell components, commands or studio views::

    from design.tokens import (
        ThemeName, ColorTier, Density, SemanticToken, BorderStyle,
        theme_semantic, state_colors, terminal_style, detect_color_tier,
        textual_variables, render_theme_css, border, spacing_cells,
        duration_ms, ease, shadow_css, sample_gradient,
    )

    theme = ThemeName.DARK
    sem = theme_semantic(theme)
    style = terminal_style(SemanticToken.ERROR, theme, ColorTier.ANSI256)
    css_vars = textual_variables(theme, ColorTier.TRUECOLOR, Density.COMFORTABLE)
    rounded = border(BorderStyle.ROUNDED).glyphs

Module map
----------
``tokens.py``
    Color value object (hex/rgba/alpha compositing/WCAG contrast/ANSI-16 and
    ANSI-256 quantisation), theme/tier/token/density/easing/layer/border enums,
    gradient definitions, capability detection.
``palette.py``
    Raw palettes, dark/light/high-contrast semantic colour tables, state
    colours, composite/quantise helpers, Rich/Textual terminal styles,
    theme-aware gradients.
``metrics.py``
    Typography scale, spacing, density variants, radii, shadows, motion
    durations/easings, layers, box-drawing borders, layout metrics.
``theme_css.py``
    Textual CSS variable mapping (standard + ``$qwan-*`` roles/scales) and
    stylesheet rendering for any theme, tier and density.
``validation.py``
    Token invariants: palette order, theme completeness, WCAG floors, scale
    monotonicity, easing endpoints, border glyph shapes, gradient stops, CSS
    coverage and terminal-tier fallbacks.

Contract for consumers
----------------------
* Widgets/shell must read semantic roles (or CSS variables) rather than raw
  hex values; theme switches then require no widget changes.
* Translucent tokens are composited by :func:`resolve_semantic` /
  :func:`tier_hex`; do not emit 8-digit hex to terminals that lack alpha.
* Monochrome tiers carry meaning through attribute flags from
  :func:`terminal_style` / :func:`mono_attrs_for`; never rely on colour alone.
* Motion helpers accept ``reduced_motion=True`` to collapse durations to 0.
* ``python -m``-free verification is available via :func:`validate_all` and
  :func:`assert_valid`; the swarm does not execute them during authoring.
"""

from __future__ import annotations

from . import metrics, palette, theme_css, tokens, validation
from .tokens import *
from .palette import *
from .metrics import *
from .theme_css import *
from .validation import *

TOKEN_API_VERSION = "1.0"

__all__ = [
    "TOKEN_API_VERSION",
    "metrics",
    "palette",
    "theme_css",
    "tokens",
    "validation",
]

for _module in (tokens, palette, metrics, theme_css, validation):
    for _name in getattr(_module, "__all__", ()):
        if _name not in __all__:
            __all__.append(_name)
del _module, _name
