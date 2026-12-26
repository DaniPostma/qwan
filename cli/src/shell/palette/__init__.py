"""QWAN CLI command palette package.

Public surface::

    from shell.palette import (
        Command, ParamSpec, CommandRegistry, CommandDispatcher,
        CommandHistory, PaletteController, PaletteRenderer,
        CommandPaletteModal, launch_palette, resolve_theme, resolve_motion,
        search_commands, build_preview,
    )

The package is intentionally split so core modules (models, fuzzy, history,
registry, dispatch, preview, controller, theme, render) are stdlib-only and
Textual/Rich imports are optional and defensive.
"""

from __future__ import annotations

from .bindings import (
    PALETTE_BINDINGS,
    KeyBinding,
    binding_for_action,
    format_footer,
    textual_open_bindings,
    textual_palette_bindings,
)
from .controller import ALL_CATEGORIES_LABEL, PaletteController, PaletteState
from .dispatch import (
    CommandDispatcher,
    ConfirmCallback,
    ExecutionEvent,
    HookRegistry,
    HookType,
    parse_arguments,
)
from .fuzzy import (
    FuzzyFieldMatch,
    QuerySpec,
    TypoFieldMatch,
    apply_highlights_plain,
    damerau_levenshtein,
    did_you_mean,
    fuzzy_field_match,
    match_subsequence,
    merge_highlights,
    normalize_text,
    parse_query,
    search_commands,
)
from .history import CommandHistory, HistoryEntry
from .launcher import interactive_available, launch_palette
from .models import (
    ArgumentError,
    ArgumentParseResult,
    Command,
    CommandContext,
    CommandMatch,
    CommandResult,
    ConfirmationRequired,
    DidYouMean,
    ExecutionVeto,
    Highlight,
    PaletteOutcome,
    ParamSpec,
    PreviewContent,
    SearchResult,
)
from .preview import (
    build_preview,
    build_preview_async,
    command_preview_is_async,
    format_preview_plain,
    preview_from_value,
)
from .registry import (
    ENTRY_POINT_GROUP,
    CommandRegistry,
    PluginHandle,
    PluginInfo,
    command_from_callable,
)
from .render import (
    RICH_AVAILABLE,
    PaletteRenderer,
    build_preview_renderable,
    build_preview_text,
    build_result_text,
    format_result_plain,
    render_palette,
)
from .theme import (
    MotionConfig,
    PaletteTheme,
    clear_caches,
    get_active_theme,
    resolve_motion,
    resolve_theme,
    supports_unicode,
)
from .widget import (
    TEXTUAL_AVAILABLE,
    CommandPaletteModal,
    build_palette_app,
    open_command_palette,
    palette_app_bindings,
)

__version__ = "0.1.0"

__all__ = [
    "__version__",
    # models
    "Command",
    "ParamSpec",
    "PreviewContent",
    "CommandContext",
    "Highlight",
    "CommandMatch",
    "DidYouMean",
    "SearchResult",
    "CommandResult",
    "PaletteOutcome",
    "ArgumentParseResult",
    "ArgumentError",
    "ConfirmationRequired",
    "ExecutionVeto",
    # fuzzy
    "QuerySpec",
    "FuzzyFieldMatch",
    "TypoFieldMatch",
    "parse_query",
    "normalize_text",
    "damerau_levenshtein",
    "match_subsequence",
    "fuzzy_field_match",
    "did_you_mean",
    "search_commands",
    "merge_highlights",
    "apply_highlights_plain",
    # history / registry
    "CommandHistory",
    "HistoryEntry",
    "CommandRegistry",
    "PluginHandle",
    "PluginInfo",
    "command_from_callable",
    "ENTRY_POINT_GROUP",
    # dispatch
    "CommandDispatcher",
    "HookRegistry",
    "HookType",
    "ExecutionEvent",
    "ConfirmCallback",
    "parse_arguments",
    # preview / controller
    "build_preview",
    "build_preview_async",
    "preview_from_value",
    "format_preview_plain",
    "command_preview_is_async",
    "PaletteController",
    "PaletteState",
    "ALL_CATEGORIES_LABEL",
    # theme / bindings
    "PaletteTheme",
    "MotionConfig",
    "resolve_theme",
    "get_active_theme",
    "resolve_motion",
    "supports_unicode",
    "clear_caches",
    "KeyBinding",
    "PALETTE_BINDINGS",
    "binding_for_action",
    "format_footer",
    "textual_palette_bindings",
    "textual_open_bindings",
    # renderer
    "RICH_AVAILABLE",
    "PaletteRenderer",
    "render_palette",
    "build_result_text",
    "build_preview_text",
    "build_preview_renderable",
    "format_result_plain",
    # widget / launcher
    "TEXTUAL_AVAILABLE",
    "CommandPaletteModal",
    "open_command_palette",
    "build_palette_app",
    "palette_app_bindings",
    "launch_palette",
    "interactive_available",
]
