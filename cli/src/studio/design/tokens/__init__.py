"""QWAN Studio design tokens — pure-Python source of truth for visuals.

Import semantic roles and scales from here rather than hard-coding colours,
sizes, durations or glyphs in Studio views and widgets::

    from studio.design.tokens import (
        ThemeName, ColorTier, Density, get_theme, theme_from_env,
        Color, parse_color, contrast_ratio, quantize,
        spacing_px, radius_css, shadow_css, duration_ms, ease,
        state_glyph, glyph, progress_bar,
        css_variables, render_css, textual_variables, render_textual_css,
        rich_styles, rich_style, gradient_rule, validate_all, assert_valid,
    )

    theme = get_theme("dark", density="comfortable", tier=ColorTier.ANSI256)
    accent = theme.color("accent")
    vars_ = theme.css_variables()
    report = validate_all()          # or assert_valid()

Module map
----------
``color.py``
    Immutable :class:`Color`, parsing (hex/rgb/rgba/named), alpha
    compositing, WCAG luminance/contrast, ANSI-256/16 quantisation,
    monochrome quantisation and capability detection.
``palette.py``
    Raw 4 px-labelled ramps (ink/paper/mint/sky/violet/amber/rose/coral/
    orange/emerald/slate), dark / light / high-contrast / mono semantic
    palettes, retrieval categories (neural/trace/graph/index), UI state
    colours, status-bar colours, gradients and token aliases.
``states.py``
    Interaction-state token map (default/hover/focus/active/selected/
    disabled/loading/error/empty) binding each state to semantic colour
    roles, a glyph key and an ASCII marker.
``typography.py``
    Browser type scale (rem/px, weights, line heights, tracking) and the
    terminal text-role hierarchy (brand, title, eyebrow, body, code ...).
``scales.py``
    Spacing (4/8/12/16/24/32...), radii, elevation/shadows, z-index layers,
    compact/comfortable density metrics and layout geometry.
``motion.py``
    Duration tokens, cubic-bezier easings with evaluator, component recipes,
    composable transition primitives (fade/slide/pop/expand), toast dwell
    times and reduced-motion policy.
``themes.py``
    :class:`Theme`, :class:`ThemeManager`, environment detection and dotted
    :func:`token_value` / :func:`token_catalog` helpers.
``glyphs.py``
    Unicode/ASCII state glyphs, component icons, box-drawing sets, spinners
    and progress bars.
``export.py``
    ``--qw-*`` CSS variables/stylesheet (browser-compatible aliases),
    ``$qwan-*`` Textual variables/stylesheet, Rich style strings, ANSI
    styling and gradient rules with tier fallbacks.
``assets.py``
    Loader, snapshot builder and drift validator for the canonical JSON
    token mirrors (``colors.json``, ``type-scale.json``, ``spacing.json``,
    ``radius.json``, ``elevation.json``, ``motion.json``, ``density.json``,
    ``states.json``).
``validation.py``
    Pure validation checks (palette completeness, contrast floors, scales,
    motion, glyphs, tiers, exports, JSON asset parity) with
    :func:`validate_all` / :func:`assert_valid`.

Contract for consumers
----------------------
* Views consume semantic roles (or CSS/Textual variables), never raw hex.
* Translucent roles are composited before terminal/Rich use (``Color.opaque``
  / ``Theme.color``); 256/16 tiers quantise via ``ColorTier``.
* State is always conveyed by glyph **and** word; colour is never the only cue.
* Motion helpers accept ``reduced_motion=True`` to collapse timing to 0 ms.
* This package imports only the Python standard library; Rich/Textual are
  consumers of the exported strings/variables, never dependencies.
"""

from __future__ import annotations

from . import assets, color, export, glyphs, motion, palette, scales, states, themes, typography, validation
from .assets import *
from .color import *
from .export import *
from .glyphs import *
from .motion import *
from .palette import *
from .scales import *
from .states import *
from .themes import *
from .typography import *

TOKEN_API_VERSION = "1.0"
__version__ = "1.0.0"

__all__ = [
    "TOKEN_API_VERSION",
    "__version__",
    "assets",
    "color",
    "export",
    "glyphs",
    "motion",
    "palette",
    "scales",
    "states",
    "themes",
    "typography",
    "validation",
]

for _module in (assets, color, palette, typography, scales, motion, states, themes, glyphs, export, validation):
    for _name in getattr(_module, "__all__", ()):
        if not _name.startswith("_") and _name not in __all__:
            __all__.append(_name)
del _module, _name
