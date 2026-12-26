"""Structured error and diagnostics UX for the QWAN CLI and shell.

Public surface:

* Error model: :class:`QwanError`, :class:`SourceSpan`, :class:`ErrorCause`,
  :class:`FixHint`, :class:`ErrorCategory`, :class:`Severity`.
* Registry: :func:`register_code`, :func:`lookup_code`, :func:`all_codes`,
  :func:`docs_url_for`, :func:`search_codes`.
* Suggestions: :func:`levenshtein_distance`, :func:`subsequence_score`,
  :func:`did_you_mean`, :func:`format_did_you_mean`, :func:`suggest_flag`.
* Source/stack: :func:`snippet_from_source`, :func:`snippet_from_file`,
  :func:`stacktrace_from_exception`, :func:`collapse_frames`.
* Rendering: :func:`render_error`, :func:`render_diagnostics`,
  :func:`build_error_box`, :class:`HumanRenderer`, :class:`PlainRenderer`,
  :class:`JsonRenderer`.
* Diagnostics bundle: :func:`collect_diagnostics`,
  :func:`export_diagnostics`, :class:`DiagnosticBundle`, :class:`Redactor`,
  :class:`ErrorHistory`, :func:`record_error`.
* Hooks/context: :func:`install_exception_hook`,
  :func:`install_uncaught_hooks`, :func:`qwan_error_context`,
  :class:`QwanErrorContext`.
* Textual screens (lazy imports): :class:`ErrorScreen`, :class:`CrashScreen`,
  :func:`push_crash_screen`, :func:`push_error_screen`.
"""

from __future__ import annotations

from typing import Any

from .box import (
    DEFAULT_THEME,
    ErrorTheme,
    build_error_box,
    build_error_group,
    print_error_box,
    render_error_box_to_str,
)
from .diagnostics import (
    REDACTED,
    DEFAULT_ENV_KEYS,
    DEFAULT_ENV_PREFIXES,
    DiagBundle,
    DiagnosticBundle,
    ErrorHistory,
    GLOBAL_HISTORY,
    Redactor,
    collect_diagnostics,
    collect_env,
    collect_system,
    collect_versions,
    discover_config_paths,
    export_diagnostics,
    load_config_snapshot,
    record_error,
    redact_data,
)
from .hooks import (
    QwanErrorContext,
    format_exception_text,
    handle_exception,
    install_exception_hook,
    install_thread_exception_hook,
    install_uncaught_hooks,
    qwan_error_context,
    uninstall_exception_hook,
    uninstall_thread_exception_hook,
    uninstall_uncaught_hooks,
)
from .models import (
    ErrorCategory,
    ErrorCause,
    FixHint,
    QwanError,
    Severity,
    SourceSpan,
)
from .registry import (
    DOCS_BASE_URL,
    ERROR_REGISTRY,
    ErrorCodeInfo,
    all_codes,
    codes_by_category,
    docs_url_for,
    has_code,
    lookup_code,
    register_code,
    search_codes,
)
from .renderers import (
    HumanRenderer,
    JsonRenderer,
    PlainRenderer,
    make_renderer,
    normalize_format,
    render_diagnostics,
    render_error,
)
from .source import (
    SnippetRow,
    SnippetView,
    caret_for_span,
    display_width,
    expand_tabs,
    snippet_from_file,
    snippet_from_source,
)
from .stack import (
    CollapsedStack,
    Frame,
    StackFold,
    StackTraceData,
    collapse_frames,
    format_stack,
    frames_from_current_stack,
    frames_from_traceback,
    is_library_frame,
    stacktrace_from_exception,
    stacktrace_from_text,
)
from .suggestions import (
    Suggestion,
    did_you_mean,
    format_did_you_mean,
    levenshtein_distance,
    rank_suggestions,
    similarity_score,
    subsequence_score,
    suggest_command,
    suggest_flag,
)

__version__ = "1.0.0"

_TEXTUAL_EXPORTS = {
    "ErrorScreen": "ErrorScreen",
    "CrashScreen": "CrashScreen",
    "push_error_screen": "push_error_screen",
    "push_crash_screen": "push_crash_screen",
}


def __getattr__(name: str) -> Any:
    if name in _TEXTUAL_EXPORTS:
        from . import textual_ui

        return getattr(textual_ui, _TEXTUAL_EXPORTS[name])
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(_TEXTUAL_EXPORTS))


__all__ = [
    "__version__",
    # models
    "ErrorCategory",
    "Severity",
    "SourceSpan",
    "ErrorCause",
    "FixHint",
    "QwanError",
    # registry
    "DOCS_BASE_URL",
    "ErrorCodeInfo",
    "ERROR_REGISTRY",
    "register_code",
    "lookup_code",
    "has_code",
    "docs_url_for",
    "all_codes",
    "codes_by_category",
    "search_codes",
    # suggestions
    "Suggestion",
    "levenshtein_distance",
    "subsequence_score",
    "similarity_score",
    "rank_suggestions",
    "did_you_mean",
    "format_did_you_mean",
    "suggest_flag",
    "suggest_command",
    # source
    "SnippetRow",
    "SnippetView",
    "display_width",
    "expand_tabs",
    "snippet_from_source",
    "snippet_from_file",
    "caret_for_span",
    # stack
    "Frame",
    "StackFold",
    "CollapsedStack",
    "StackTraceData",
    "is_library_frame",
    "frames_from_traceback",
    "frames_from_current_stack",
    "stacktrace_from_exception",
    "stacktrace_from_text",
    "collapse_frames",
    "format_stack",
    # boxes
    "ErrorTheme",
    "DEFAULT_THEME",
    "build_error_box",
    "build_error_group",
    "render_error_box_to_str",
    "print_error_box",
    # renderers
    "HumanRenderer",
    "PlainRenderer",
    "JsonRenderer",
    "make_renderer",
    "normalize_format",
    "render_error",
    "render_diagnostics",
    # diagnostics
    "REDACTED",
    "Redactor",
    "redact_data",
    "ErrorHistory",
    "GLOBAL_HISTORY",
    "record_error",
    "DEFAULT_ENV_KEYS",
    "DEFAULT_ENV_PREFIXES",
    "collect_env",
    "collect_versions",
    "collect_system",
    "discover_config_paths",
    "load_config_snapshot",
    "DiagnosticBundle",
    "DiagBundle",
    "collect_diagnostics",
    "export_diagnostics",
    # hooks
    "install_exception_hook",
    "install_thread_exception_hook",
    "install_uncaught_hooks",
    "uninstall_exception_hook",
    "uninstall_thread_exception_hook",
    "uninstall_uncaught_hooks",
    "handle_exception",
    "QwanErrorContext",
    "qwan_error_context",
    "format_exception_text",
    # textual (lazy)
    "ErrorScreen",
    "CrashScreen",
    "push_error_screen",
    "push_crash_screen",
]
