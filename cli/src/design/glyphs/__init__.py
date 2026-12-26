"""QWAN CLI glyph / icon set.

A self-contained terminal glyph system providing:

* a catalog of box drawing, arrows, status, file, git, hardware, graph,
  control, UI, bullet, separator, progress, block and spinner glyphs;
* a pure-ASCII fallback for every glyph and an opt-in nerd-font map;
* Unicode width tables (East Asian Wide/Ambiguous + combining marks);
* terminal capability detection and a sanitizer that strips/downgrades
  unsupported glyphs and ANSI styling;
* box/separator builders, progress bars, sparklines, spinner frames;
* the QWAN block-letter brand mark with gradient rendering;
* render helpers (plain strings, ANSI gradients and Rich Text).

Typical use::

    from design.glyphs import GlyphSet, render_status

    gs = GlyphSet()                 # auto-detects terminal capabilities
    print(gs.separator(40, "line"))
    print(render_status("success", "compiled", mode=gs.mode))
    print(gs.glyph("check"))

Everything degrades to ASCII when the terminal or ``QWAN_GLYPH_MODE=ascii``
requires it.  Nerd fonts are opt-in via ``QWAN_NERD_FONT=1`` or mode ``nerd``.
"""

from __future__ import annotations

from typing import Dict, Optional

from .capabilities import (
    VALID_MODES,
    TerminalCapabilities,
    color_mode,
    detect_capabilities,
    normalize_mode,
    terminal_size,
)
from .catalog import (
    ALIASES,
    CATEGORIES,
    GLYPHS,
    Glyph,
    ascii_fallback_map,
    char_to_ascii_map,
    char_to_nerd_map,
    get_glyph,
    glyph_names,
    glyphs_in_category,
    nerd_font_map,
    resolve_name,
    unicode_map,
    validate_catalog,
)
from .glyphset import BOX_STYLES, BoxChars, GlyphSet, default_glyphset
from .gradient import (
    GRADIENT_PRESETS,
    NAMED_COLORS,
    RESET,
    RGB,
    clamp,
    color_at,
    fg_escape,
    gradient_blocks,
    gradient_rgb_text,
    gradient_text,
    mix_rgb,
    parse_color,
    render_gradient,
    resolve_stops,
    rgb_to_16,
    rgb_to_256,
    sample_palette,
    to_hex,
    to_rich_text,
)
from .logo import (
    LOGO_COMPACT,
    LOGO_TINY,
    LOGO_VARIANTS,
    QWAN_LOGO_ASCII,
    QWAN_LOGO_BLOCK,
    QWAN_LOGO_MARK_ASCII,
    QWAN_LOGO_MARK_BLOCK,
    logo_height,
    logo_lines,
    logo_plain,
    logo_width,
    render_logo,
    render_logo_mark,
    render_wordmark,
)
from .progress import (
    ASCII_DENSITY_RAMP,
    ASCII_RAMP_BLOCKS,
    BLOCKS_EIGHTHS,
    BLOCKS_EIGHTHS_ASCII,
    BLOCKS_FULL,
    PROGRESS_STYLES,
    QUADRANTS,
    SHADES,
    SPARK_CHARS,
    SPARK_CHARS_ASCII,
    UNICODE_DENSITY_RAMP,
    UNICODE_RAMP_BLOCKS,
    VERTICAL_BLOCKS,
    density_ramp,
    progress_bar,
    progress_parts,
    sparkline,
    sparkline_samples,
)
from .render import (
    STATUS_GLYPHS,
    Renderer,
    render_banner,
    render_box,
    render_glyph,
    render_label,
    render_progress,
    render_separator,
    render_sparkline,
    render_spinner,
    render_status,
)
from .sanitizer import (
    sanitize,
    sanitize_glyph,
    sanitize_lines,
    sanitize_text,
    strip_ansi,
    strip_unavailable,
    to_ascii,
)
from .spinners import (
    DEFAULT_SPINNER,
    SPINNER_NAMES,
    SPINNERS,
    SpinnerSpec,
    get_spinner,
    spinner_frame,
    spinner_frames,
    spinner_interval,
    spinner_names,
    spinner_sequence,
)
from .unicode_width import (
    AMBIGUOUS_RANGES,
    WIDE_RANGES,
    ZERO_WIDTH_RANGES,
    char_width,
    display_slice,
    is_ambiguous,
    is_combining,
    is_private_use,
    is_wide,
    iter_cells,
    pad_text,
    text_width,
    truncate_ansi,
    truncate_text,
    width_table,
)

__version__ = "1.0.0"


def glyph(name: str, mode: str = "unicode") -> str:
    """Return the glyph for ``name`` in ``mode`` (``ascii``/``unicode``/``nerd``)."""
    return get_glyph(name).for_mode(mode)


def icon(name: str, mode: str = "unicode") -> str:
    """Alias of :func:`glyph`."""
    return glyph(name, mode)


def get_glyphset(
    mode: Optional[str] = None,
    capabilities: Optional[TerminalCapabilities] = None,
    environ=None,
) -> GlyphSet:
    """Return a :class:`GlyphSet` for an explicit mode or detected capabilities."""
    return GlyphSet(mode=mode, capabilities=capabilities, environ=environ)


def all_glyphs(category: Optional[str] = None) -> Dict[str, Glyph]:
    """Return catalog entries, optionally filtered by category."""
    if category is None:
        return dict(GLYPHS)
    return {name: g for name, g in GLYPHS.items() if g.category == category}


def ascii_map() -> Dict[str, str]:
    """Alias of :func:`ascii_fallback_map`."""
    return ascii_fallback_map()


def nerd_map() -> Dict[str, str]:
    """Alias of :func:`nerd_font_map`."""
    return nerd_font_map()


def unicode_glyph_map() -> Dict[str, str]:
    return unicode_map()


__all__ = [
    "ALIASES",
    "AMBIGUOUS_RANGES",
    "ASCII_DENSITY_RAMP",
    "ASCII_RAMP_BLOCKS",
    "BLOCKS_EIGHTHS",
    "BLOCKS_EIGHTHS_ASCII",
    "BLOCKS_FULL",
    "BOX_STYLES",
    "BoxChars",
    "CATEGORIES",
    "DEFAULT_SPINNER",
    "GLYPHS",
    "GRADIENT_PRESETS",
    "Glyph",
    "GlyphSet",
    "LOGO_COMPACT",
    "LOGO_TINY",
    "LOGO_VARIANTS",
    "NAMED_COLORS",
    "PROGRESS_STYLES",
    "QUADRANTS",
    "QWAN_LOGO_ASCII",
    "QWAN_LOGO_BLOCK",
    "QWAN_LOGO_MARK_ASCII",
    "QWAN_LOGO_MARK_BLOCK",
    "RESET",
    "RGB",
    "Renderer",
    "SHADES",
    "SPARK_CHARS",
    "SPARK_CHARS_ASCII",
    "SPINNERS",
    "SPINNER_NAMES",
    "STATUS_GLYPHS",
    "SpinnerSpec",
    "TerminalCapabilities",
    "UNICODE_DENSITY_RAMP",
    "UNICODE_RAMP_BLOCKS",
    "VALID_MODES",
    "VERTICAL_BLOCKS",
    "WIDE_RANGES",
    "ZERO_WIDTH_RANGES",
    "__version__",
    "all_glyphs",
    "ascii_fallback_map",
    "ascii_map",
    "char_to_ascii_map",
    "char_to_nerd_map",
    "char_width",
    "clamp",
    "color_at",
    "color_mode",
    "default_glyphset",
    "density_ramp",
    "detect_capabilities",
    "display_slice",
    "fg_escape",
    "get_glyph",
    "get_glyphset",
    "glyph",
    "glyph_names",
    "glyphs_in_category",
    "gradient_blocks",
    "gradient_rgb_text",
    "gradient_text",
    "icon",
    "is_ambiguous",
    "is_combining",
    "is_private_use",
    "is_wide",
    "iter_cells",
    "logo_height",
    "logo_lines",
    "logo_plain",
    "logo_width",
    "mix_rgb",
    "nerd_font_map",
    "nerd_map",
    "normalize_mode",
    "pad_text",
    "parse_color",
    "progress_bar",
    "progress_parts",
    "render_banner",
    "render_box",
    "render_glyph",
    "render_gradient",
    "render_label",
    "render_logo",
    "render_logo_mark",
    "render_progress",
    "render_separator",
    "render_sparkline",
    "render_spinner",
    "render_status",
    "render_wordmark",
    "resolve_name",
    "resolve_stops",
    "rgb_to_16",
    "rgb_to_256",
    "sample_palette",
    "sanitize",
    "sanitize_glyph",
    "sanitize_lines",
    "sanitize_text",
    "sparkline",
    "sparkline_samples",
    "spinner_frame",
    "spinner_frames",
    "spinner_interval",
    "spinner_names",
    "spinner_sequence",
    "strip_ansi",
    "strip_unavailable",
    "terminal_size",
    "text_width",
    "to_ascii",
    "to_hex",
    "to_rich_text",
    "truncate_ansi",
    "truncate_text",
    "unicode_glyph_map",
    "unicode_map",
    "validate_catalog",
    "width_table",
]
