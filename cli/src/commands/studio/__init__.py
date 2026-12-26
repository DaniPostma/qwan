"""``qwan studio`` - full-screen Textual front door for QWAN.

Public API:
    run_studio(argv=None) -> int   Run command (TUI or non-TTY overview).
    main(argv=None) -> int         Alias for run_studio.
    StudioStateStore / StudioState Session persistence helpers.
    build_overview(...)            JSON-serialisable session snapshot.
    render_overview(overview)      Plain-text overview string.
    StudioApp                      Textual app (lazy import via .tui to keep
                                   non-TTY paths free of Textual imports).
"""
from __future__ import annotations

from .cli import build_parser, main, run_studio
from .constants import APP_NAME, TABS, TAB_LABELS
from .fallback import build_overview, format_plain, print_overview, render_overview
from .state import RecentEntry, StudioState, StudioStateStore, state_file_path

__all__ = [
    "APP_NAME",
    "TABS",
    "TAB_LABELS",
    "RecentEntry",
    "StudioState",
    "StudioStateStore",
    "build_overview",
    "build_parser",
    "format_plain",
    "main",
    "print_overview",
    "render_overview",
    "run_studio",
    "state_file_path",
]


def __getattr__(name: str):
    # Import Textual lazily so importing this package never requires Textual.
    if name in {"StudioApp", "MainScreen", "SplashScreen"}:
        from . import tui

        return getattr(tui, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
