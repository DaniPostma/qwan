"""QWAN Studio shell redesign package (Run 3, A37).

A premium standalone terminal shell with a Textual front-end, Rich snapshots,
and a plain-text fallback.  Importing this package never requires Textual or
Rich; UI classes are resolved lazily.

Public integration surface
--------------------------
* Models: :class:`Breakpoint`, :class:`Tone`, :class:`Rect`,
  :class:`ViewSpec`, :class:`ActionSpec`, :class:`RecentProject`,
  :class:`TabSpec`, :class:`SessionState`, :class:`ShellSnapshot`, ...
* Engine: :class:`ShellEngine` (headless controller + snapshot builder),
  :func:`tabs_for_view`, :func:`default_key_hints`.
* Registries / integration: :class:`ViewRegistry`, :class:`CommandRegistry`,
  :class:`ShellViewContext`.
* Theming: :class:`ThemeManager`, :class:`ShellTheme`, :func:`resolve_theme`,
  :class:`StyleResolver`, :class:`ColorTier`, :class:`MotionConfig`.
* State: :class:`StateStore`.
* Overlays: :class:`PaletteController`, :class:`HelpController`,
  :class:`ToastManager`, :class:`ModalManager`.
* Rendering: :func:`render_snapshot`, :class:`Canvas`.
* Textual (lazy): :class:`ShellApp`, :class:`ShellFrame`,
  :class:`ShellScreen`, :func:`create_app`, :func:`run_textual`.
"""

from __future__ import annotations

from typing import Any

__version__ = "3.0.0"

from .canvas import Canvas, Segment, StyledLine, lines_to_canvas
from .components import RenderKit, draw_help, draw_modal, draw_notifications, draw_palette, render_snapshot
from .glyphs import (
    BoxChars,
    ShellGlyphs,
    char_width,
    join_hints,
    pad,
    text_width,
    truncate,
    truncate_left,
    truncate_middle,
    wrap,
)
from .help import (
    CANONICAL_HELP,
    HelpController,
    HelpEntry,
    HelpModel,
    HelpSection,
    HelpState,
)
from .layout import (
    LAYOUT,
    LayoutPlan,
    compute_layout,
    modal_body_geometry,
    modal_geometry,
    palette_geometry,
    resize_message,
    toast_rect,
    toast_width,
)
from .models import (
    ActionSpec,
    BreadcrumbSegment,
    Breakpoint,
    DEFAULT_ONBOARDING_STEPS,
    KeyHint,
    LayoutState,
    OnboardingStep,
    RecentProject,
    Rect,
    Region,
    ScreenKind,
    SessionState,
    ShellSnapshot,
    ShellStatus,
    SidebarItem,
    SidebarState,
    StatusState,
    TabSpec,
    Tone,
    TopBarState,
    ViewSpec,
)
from .modals import (
    ModalButton,
    ModalManager,
    ModalOutcome,
    ModalSpec,
    ModalState,
    confirm_spec,
    error_spec,
    help_spec,
    input_spec,
    notifications_spec,
    onboarding_spec,
)
from .notifications import (
    MAX_HISTORY,
    MAX_VISIBLE_TOASTS,
    Toast,
    ToastConfig,
    ToastManager,
)
from .palette import (
    PaletteController,
    PaletteEntry,
    PaletteGroup,
    PaletteHook,
    PaletteMatch,
    PaletteModel,
    PaletteState,
    fuzzy_match,
    palette_commands_from_legacy,
    palette_entries_from_registry,
)
from .registry import (
    CommandRegistry,
    DEFAULT_VIEWS,
    GROUP_ORDER,
    ShellViewContext,
    ViewRegistry,
)
from .screens import (
    ShellEngine,
    build_recent_lines,
    build_view_lines,
    default_key_hints,
    tabs_for_view,
)
from .state import (
    MAX_RECENTS,
    RECENT_SIDEBAR_COUNT,
    STATE_VERSION,
    StateStore,
    default_state_path,
)
from .theme import (
    ColorTier,
    DEFAULT_THEME,
    MotionConfig,
    ShellStyle,
    ShellTheme,
    StyleResolver,
    THEMES,
    THEME_NAMES,
    ThemeManager,
    ansi16_color,
    detect_color_tier,
    list_themes,
    resolve_glyph_mode,
    resolve_motion,
    resolve_reduced_motion,
    resolve_theme,
)


def create_engine(**kwargs: Any) -> ShellEngine:
    """Convenience factory for :class:`ShellEngine`."""

    return ShellEngine(**kwargs)


_LAZY_TEXTUAL = {
    "ShellApp",
    "ShellFrame",
    "ShellScreen",
    "TEXTUAL_AVAILABLE",
    "TEXTUAL_IMPORT_ERROR",
    "create_app",
    "normalize_key",
    "rich_available",
    "run_textual",
}


def __getattr__(name: str) -> Any:
    if name in _LAZY_TEXTUAL:
        from . import app as _app

        return getattr(_app, name)
    if name == "main":
        from .cli import main as _main

        return _main
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(set(globals()) | _LAZY_TEXTUAL | {"main"})


__all__ = [
    "ActionSpec",
    "BreadcrumbSegment",
    "Breakpoint",
    "BoxChars",
    "CANONICAL_HELP",
    "Canvas",
    "ColorTier",
    "CommandRegistry",
    "DEFAULT_ONBOARDING_STEPS",
    "DEFAULT_THEME",
    "DEFAULT_VIEWS",
    "GROUP_ORDER",
    "HelpController",
    "HelpEntry",
    "HelpModel",
    "HelpSection",
    "HelpState",
    "KeyHint",
    "LAYOUT",
    "LayoutPlan",
    "LayoutState",
    "MAX_HISTORY",
    "MAX_RECENTS",
    "MAX_VISIBLE_TOASTS",
    "ModalButton",
    "ModalManager",
    "ModalOutcome",
    "ModalSpec",
    "ModalState",
    "MotionConfig",
    "OnboardingStep",
    "PaletteController",
    "PaletteEntry",
    "PaletteGroup",
    "PaletteHook",
    "PaletteMatch",
    "PaletteModel",
    "PaletteState",
    "RECENT_SIDEBAR_COUNT",
    "RecentProject",
    "Rect",
    "Region",
    "RenderKit",
    "STATE_VERSION",
    "ScreenKind",
    "Segment",
    "SessionState",
    "ShellEngine",
    "ShellGlyphs",
    "ShellSnapshot",
    "ShellStatus",
    "ShellStyle",
    "ShellTheme",
    "ShellViewContext",
    "SidebarItem",
    "SidebarState",
    "StateStore",
    "StatusState",
    "StyledLine",
    "StyleResolver",
    "THEMES",
    "THEME_NAMES",
    "TabSpec",
    "ThemeManager",
    "Toast",
    "ToastConfig",
    "ToastManager",
    "Tone",
    "TopBarState",
    "ViewRegistry",
    "ViewSpec",
    "ansi16_color",
    "build_recent_lines",
    "build_view_lines",
    "char_width",
    "compute_layout",
    "confirm_spec",
    "create_engine",
    "default_key_hints",
    "default_state_path",
    "detect_color_tier",
    "draw_help",
    "draw_modal",
    "draw_notifications",
    "draw_palette",
    "error_spec",
    "fuzzy_match",
    "help_spec",
    "input_spec",
    "join_hints",
    "lines_to_canvas",
    "list_themes",
    "modal_body_geometry",
    "modal_geometry",
    "notifications_spec",
    "onboarding_spec",
    "pad",
    "palette_commands_from_legacy",
    "palette_entries_from_registry",
    "palette_geometry",
    "render_snapshot",
    "resize_message",
    "resolve_glyph_mode",
    "resolve_motion",
    "resolve_reduced_motion",
    "resolve_theme",
    "tabs_for_view",
    "text_width",
    "toast_rect",
    "toast_width",
    "truncate",
    "truncate_left",
    "truncate_middle",
    "wrap",
    # Lazy Textual/CLI exports (resolved via module __getattr__).
    "ShellApp",
    "ShellFrame",
    "ShellScreen",
    "TEXTUAL_AVAILABLE",
    "TEXTUAL_IMPORT_ERROR",
    "create_app",
    "main",
    "normalize_key",
    "rich_available",
    "run_textual",
]
