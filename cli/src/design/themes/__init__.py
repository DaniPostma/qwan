"""QWAN CLI design themes.

Public surface
--------------
- Colour primitives and quantisation: :mod:`design.themes.color`,
  :mod:`design.themes.quantize`
- Semantic token vocabulary / A02 mapping: :mod:`design.themes.tokens`
- Built-in themes: :mod:`design.themes.builtin`
- Theme value object: :mod:`design.themes.theme`
- Validation: :mod:`design.themes.validation`
- Loader / discovery / registry: :mod:`design.themes.loader`
- CSS / Textual / Rich generators: :mod:`design.themes.css`
- Active theme manager: :mod:`design.themes.manager`
"""

from __future__ import annotations

from .builtin import (
    BUILTIN_THEME_DEFINITIONS,
    BUILTIN_THEME_NAMES,
    DEFAULT_DARK_TOKENS,
    DEFAULT_LIGHT_TOKENS,
    HIGH_CONTRAST_TOKENS,
    NORD_TOKENS,
    SOLARIZED_LIGHT_TOKENS,
)
from .color import (
    ANSI16_NAMES,
    ANSI16_PALETTE,
    ANSI256_PALETTE,
    Color,
    ColorMode,
    ansi16_to_rgb,
    ansi256_to_rgb,
    color_to_ansi16,
    color_to_ansi256,
    nearest_ansi16,
    nearest_ansi256,
    quantize_color,
)
from .css import (
    RICH_STYLE_SPECS,
    TEXTUAL_TOKEN_MAP,
    RichStyleSpec,
    apply_rich_theme,
    css_variable_name,
    css_variables,
    format_rich_color,
    generate_css_variables,
    render_css_variables,
    render_textual_css,
    render_theme_stylesheet,
    rich_style_objects,
    rich_styles,
    rich_theme,
    textual_css_variables,
    textual_variables,
)
from .loader import (
    THEME_FILE_SUFFIXES,
    ThemeLoadError,
    ThemeLoader,
    ThemeRegistry,
    builtin_themes,
    default_theme_dirs,
    discover_theme_files,
    get_builtin_theme,
    load_discovered_themes,
    load_theme,
    load_theme_file,
    load_theme_string,
    normalize_theme_key,
    parse_theme_data,
    parse_toml_like,
    discover_themes,
)
from .manager import (
    DEFAULT_THEME_NAME,
    ThemeManager,
    active_css_variables,
    detect_color_mode,
    get_active_theme,
    get_color,
    get_theme,
    get_theme_manager,
    list_themes,
    reset_theme_manager,
    set_active_theme,
    subscribe_theme,
)
from .quantize import (
    format_terminal_color,
    palette_for_mode,
    palette_index,
    quantize_theme,
    quantize_tokens,
)
from .theme import Theme, theme_from_mapping
from .tokens import (
    CANONICAL_TOKENS,
    CANONICAL_TOKEN_SET,
    REQUIRED_TOKENS,
    TOKEN_ALIASES,
    TOKEN_GROUPS,
    TOKEN_SPECS,
    TOKEN_SPECS_BY_NAME,
    TokenSpec,
    canonical_token_name,
    extract_token_mapping,
    is_known_token,
    map_semantic_tokens,
    normalize_token_name,
    token_aliases,
    token_group,
)
from .validation import (
    ContrastRule,
    Severity,
    ThemeValidationError,
    ValidationIssue,
    ValidationReport,
    assert_valid_theme,
    contrast_ratio,
    contrast_rules,
    validate_theme,
    validate_theme_data,
    wcag_level,
)

__version__ = "1.0.0"

__all__ = [
    # builtin
    "BUILTIN_THEME_DEFINITIONS",
    "BUILTIN_THEME_NAMES",
    "DEFAULT_DARK_TOKENS",
    "DEFAULT_LIGHT_TOKENS",
    "HIGH_CONTRAST_TOKENS",
    "NORD_TOKENS",
    "SOLARIZED_LIGHT_TOKENS",
    # color
    "Color",
    "ColorMode",
    "ANSI16_NAMES",
    "ANSI16_PALETTE",
    "ANSI256_PALETTE",
    "nearest_ansi16",
    "nearest_ansi256",
    "color_to_ansi16",
    "color_to_ansi256",
    "ansi16_to_rgb",
    "ansi256_to_rgb",
    "quantize_color",
    # tokens
    "TokenSpec",
    "TOKEN_SPECS",
    "TOKEN_SPECS_BY_NAME",
    "CANONICAL_TOKENS",
    "CANONICAL_TOKEN_SET",
    "REQUIRED_TOKENS",
    "TOKEN_GROUPS",
    "TOKEN_ALIASES",
    "normalize_token_name",
    "canonical_token_name",
    "is_known_token",
    "token_aliases",
    "token_group",
    "extract_token_mapping",
    "map_semantic_tokens",
    # theme
    "Theme",
    "theme_from_mapping",
    # validation
    "Severity",
    "ValidationIssue",
    "ValidationReport",
    "ThemeValidationError",
    "ContrastRule",
    "contrast_rules",
    "contrast_ratio",
    "wcag_level",
    "validate_theme",
    "validate_theme_data",
    "assert_valid_theme",
    # loader
    "THEME_FILE_SUFFIXES",
    "ThemeLoadError",
    "ThemeRegistry",
    "ThemeLoader",
    "builtin_themes",
    "get_builtin_theme",
    "parse_toml_like",
    "parse_theme_data",
    "load_theme_string",
    "load_theme_file",
    "load_theme",
    "default_theme_dirs",
    "discover_theme_files",
    "load_discovered_themes",
    "discover_themes",
    "normalize_theme_key",
    # quantize
    "palette_for_mode",
    "palette_index",
    "quantize_tokens",
    "quantize_theme",
    "format_terminal_color",
    # css / styles
    "TEXTUAL_TOKEN_MAP",
    "RichStyleSpec",
    "RICH_STYLE_SPECS",
    "css_variable_name",
    "css_variables",
    "render_css_variables",
    "generate_css_variables",
    "render_theme_stylesheet",
    "textual_css_variables",
    "textual_variables",
    "render_textual_css",
    "format_rich_color",
    "rich_styles",
    "rich_theme",
    "rich_style_objects",
    "apply_rich_theme",
    # manager
    "DEFAULT_THEME_NAME",
    "ThemeManager",
    "detect_color_mode",
    "get_theme_manager",
    "reset_theme_manager",
    "get_active_theme",
    "set_active_theme",
    "get_theme",
    "get_color",
    "list_themes",
    "active_css_variables",
    "subscribe_theme",
    "__version__",
]
