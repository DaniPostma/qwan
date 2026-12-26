"""Studio widget library (Run 4, A08).

A complete, theme-aware terminal widget kit for the QWAN studio: widgets render
to Rich when available, degrade to plain text without Rich, resolve tokens from
the studio design tokens with safe fallbacks, and expose optional Textual
adapters.  See :mod:`studio.design.widgets.theme`, :mod:`studio.design.widgets.base`
and the individual widget modules for details.
"""

from __future__ import annotations

from .adapters import (
    CORE_CSS_TOKENS,
    TEXTUAL_AVAILABLE,
    TextualWidgetAdapter,
    adapt,
    css_variables,
    make_textual_adapter,
    theme_stylesheet,
)
from .base import (
    DEFAULT_EMPTY_TEXT,
    DEFAULT_ERROR_TEXT,
    DEFAULT_LOADING_TEXT,
    RICH_AVAILABLE,
    STATES,
    KeyEvent,
    Line,
    MouseEvent,
    Widget,
    join_lines,
    lines_from_text,
    normalize_key,
)
from .binding import BindingHub, BindingRecord, DataBinding, subscribe
from .theme import (
    ThemeResolver,
    display_width,
    env_ascii_glyphs,
    env_reduced_motion,
    normalize_theme,
    normalize_tier,
    pad_text,
    resolve_theme,
    truncate_middle,
    truncate_text,
    wrap_text,
)

__version__ = "4.0.0"

__all__ = [
    "CORE_CSS_TOKENS",
    "DEFAULT_EMPTY_TEXT",
    "DEFAULT_ERROR_TEXT",
    "DEFAULT_LOADING_TEXT",
    "RICH_AVAILABLE",
    "STATES",
    "TEXTUAL_AVAILABLE",
    "BindingHub",
    "BindingRecord",
    "DataBinding",
    "KeyEvent",
    "Line",
    "MouseEvent",
    "TextualWidgetAdapter",
    "ThemeResolver",
    "Widget",
    "adapt",
    "css_variables",
    "display_width",
    "env_ascii_glyphs",
    "env_reduced_motion",
    "join_lines",
    "lines_from_text",
    "make_textual_adapter",
    "normalize_key",
    "normalize_theme",
    "normalize_tier",
    "pad_text",
    "resolve_theme",
    "subscribe",
    "theme_stylesheet",
    "truncate_middle",
    "truncate_text",
    "wrap_text",
]
