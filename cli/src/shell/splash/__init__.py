"""QWAN splash / boot sequence presentation package.

Public API
----------

Configuration & metadata
    :class:`SplashConfig`, :class:`MotionMode`, :class:`ColorDepth`,
    :class:`BuildInfo`, :func:`resolve_build_info`

Boot sequence model
    :class:`StepSpec`, :class:`StepStatus`, :class:`StepView`,
    :class:`BootSnapshot`, :class:`BootSequence`, :class:`SplashResult`

Context (first-run / session restore / recent workspaces)
    :class:`SplashContext`, :class:`RecentWorkspace`,
    :class:`SessionRestoreHint`, :class:`OnboardingState`

Brand & motion
    :func:`render_banner_ansi`, :func:`render_banner_plain`,
    :func:`rich_wordmark`, :func:`resolve_motion`, :func:`progress_bar`

Standalone Rich renderer
    :func:`build_renderable`, :func:`render_plain_text`,
    :func:`render_splash`, :func:`print_splash`, :func:`run_boot`

Textual screen (lazy, requires Textual)
    :class:`SplashScreen`, :class:`SplashApp`, :func:`run_textual_splash`

Quick start (standalone Rich)::

    from shell.splash import run_boot
    result = run_boot()          # animated unless non-TTY / reduced motion
    if result.restored:
        ...

Quick start (Textual)::

    from shell.splash import SplashScreen
    app.push_screen(SplashScreen(), callback=on_splash_done)
"""

from __future__ import annotations

from typing import Any

from .brand import (
    ASCII_WORDMARK,
    UNICODE_WORDMARK,
    render_banner_ansi,
    render_banner_plain,
    render_wordmark_ansi,
    rich_gradient_text,
    rich_key_hint,
    rich_tagline,
    rich_version_chip,
    rich_wordmark,
    wordmark_lines,
)
from .config import (
    BuildInfo,
    ColorDepth,
    DEFAULT_ONBOARDING_HINT,
    DEFAULT_TAGLINE,
    MotionMode,
    SplashConfig,
    parse_bool,
    parse_color_depth,
    parse_motion,
    read_config_mapping,
    resolve_build_info,
)
from .context import (
    OnboardingState,
    RecentWorkspace,
    SessionRestoreHint,
    SplashContext,
)
from .motion import (
    MotionSettings,
    ease_in_cubic,
    ease_in_out_cubic,
    ease_out_cubic,
    ease_out_quad,
    progress_bar,
    pulse,
    resolve_motion,
    spinner_glyph,
)
from .palette import (
    DEFAULT_BRAND_STOPS,
    SplashPalette,
    detect_color_depth,
    parse_color,
    resolve_palette,
)
from .renderer import (
    SplashRenderer,
    build_renderable,
    print_splash,
    render_plain_text,
    render_splash,
    run_boot,
)
from .steps import (
    BootSequence,
    BootSnapshot,
    DEFAULT_STEPS,
    SplashResult,
    StepSpec,
    StepStatus,
    StepView,
    specs_from_config,
)

__version__ = "2.0.0"

_SCREEN_EXPORTS = {
    "SplashScreen",
    "SplashApp",
    "run_textual_splash",
    "RESTORE_ACTION",
    "CONTINUE_ACTION",
}


def __getattr__(name: str) -> Any:
    if name in _SCREEN_EXPORTS:
        from . import screen

        value = getattr(screen, name)
        globals()[name] = value
        return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(set(globals()) | _SCREEN_EXPORTS)


__all__ = [
    # config / build
    "SplashConfig",
    "MotionMode",
    "ColorDepth",
    "BuildInfo",
    "resolve_build_info",
    "DEFAULT_TAGLINE",
    "DEFAULT_ONBOARDING_HINT",
    "parse_bool",
    "parse_motion",
    "parse_color_depth",
    "read_config_mapping",
    # steps / results
    "StepSpec",
    "StepStatus",
    "StepView",
    "BootSnapshot",
    "BootSequence",
    "SplashResult",
    "DEFAULT_STEPS",
    "specs_from_config",
    # context
    "SplashContext",
    "RecentWorkspace",
    "SessionRestoreHint",
    "OnboardingState",
    # palette / motion / brand
    "SplashPalette",
    "resolve_palette",
    "detect_color_depth",
    "parse_color",
    "DEFAULT_BRAND_STOPS",
    "MotionSettings",
    "resolve_motion",
    "progress_bar",
    "spinner_glyph",
    "pulse",
    "ease_out_cubic",
    "ease_in_cubic",
    "ease_in_out_cubic",
    "ease_out_quad",
    "render_banner_ansi",
    "render_banner_plain",
    "render_wordmark_ansi",
    "rich_gradient_text",
    "rich_wordmark",
    "rich_tagline",
    "rich_version_chip",
    "rich_key_hint",
    "wordmark_lines",
    "UNICODE_WORDMARK",
    "ASCII_WORDMARK",
    # renderer
    "SplashRenderer",
    "build_renderable",
    "render_plain_text",
    "render_splash",
    "print_splash",
    "run_boot",
    # text UI (lazy)
    "SplashScreen",
    "SplashApp",
    "run_textual_splash",
    "RESTORE_ACTION",
    "CONTINUE_ACTION",
]
