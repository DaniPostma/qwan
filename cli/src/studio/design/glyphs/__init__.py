"""QWAN Studio glyph / icon set.

Pure-stdlib terminal glyph system: box drawing, arrows, status, QWAN brand
marks, chart primitives and retrieval/neural motifs.  Every glyph has an
ASCII fallback; Nerd Font code points are opt-in only; width helpers are
combining/wide/emoji aware.

Typical use::

    from studio.design.glyphs import GlyphSet, glyph

    gs = GlyphSet()
    print(gs.glyph("success"), gs.glyph("brand_wordmark"))
    print(gs.box(["hello"], title="Status"))
    print(gs.progress_bar(0.42, 20))
    print(gs.sparkline([1, 4, 2, 8]))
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
from .glyphset import (
    BOX_STYLES,
    BoxChars,
    GlyphSet,
    QWAN_EMBLEM,
    QWAN_EMBLEM_ASCII,
    QWAN_WORDMARK_ASCII,
    QWAN_WORDMARK_BLOCK,
    default_glyphset,
    get_glyphset,
    render_brand,
    sanitize_to_ascii,
)
from .unicode_width import (
    AMBIGUOUS_RANGES,
    EMOJI_RANGES,
    WIDE_RANGES,
    ZERO_WIDTH_RANGES,
    char_width,
    cluster_width,
    display_slice,
    is_ambiguous,
    is_combining,
    is_emoji,
    is_emoji_modifier,
    is_private_use,
    is_regional_indicator,
    is_variation_selector,
    is_wide,
    iter_cells,
    pad_text,
    split_clusters,
    text_width,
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


def all_glyphs(category: Optional[str] = None) -> Dict[str, Glyph]:
    """Return catalog entries, optionally filtered by category."""
    if category is None:
        return dict(GLYPHS)
    return glyphs_in_category(category)


def ascii_map() -> Dict[str, str]:
    """Alias of :func:`ascii_fallback_map`."""
    return ascii_fallback_map()


def nerd_map() -> Dict[str, str]:
    """Alias of :func:`nerd_font_map`."""
    return nerd_font_map()


def brand_lines(style: str = "compact", mode: Optional[str] = None) -> list:
    """Convenience wrapper around :func:`render_brand`."""
    return render_brand(style=style, mode=mode)


__all__ = [
    "ALIASES",
    "AMBIGUOUS_RANGES",
    "BOX_STYLES",
    "BoxChars",
    "CATEGORIES",
    "EMOJI_RANGES",
    "GLYPHS",
    "Glyph",
    "GlyphSet",
    "QWAN_EMBLEM",
    "QWAN_EMBLEM_ASCII",
    "QWAN_WORDMARK_ASCII",
    "QWAN_WORDMARK_BLOCK",
    "TerminalCapabilities",
    "VALID_MODES",
    "WIDE_RANGES",
    "ZERO_WIDTH_RANGES",
    "all_glyphs",
    "ascii_fallback_map",
    "ascii_map",
    "brand_lines",
    "char_to_ascii_map",
    "char_to_nerd_map",
    "char_width",
    "cluster_width",
    "color_mode",
    "default_glyphset",
    "detect_capabilities",
    "display_slice",
    "get_glyph",
    "get_glyphset",
    "glyph",
    "glyph_names",
    "glyphs_in_category",
    "icon",
    "is_ambiguous",
    "is_combining",
    "is_emoji",
    "is_emoji_modifier",
    "is_private_use",
    "is_regional_indicator",
    "is_variation_selector",
    "is_wide",
    "iter_cells",
    "nerd_font_map",
    "nerd_map",
    "normalize_mode",
    "pad_text",
    "render_brand",
    "resolve_name",
    "sanitize_to_ascii",
    "split_clusters",
    "terminal_size",
    "text_width",
    "truncate_text",
    "unicode_map",
    "validate_catalog",
    "width_table",
]
