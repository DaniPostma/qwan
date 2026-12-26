"""``qwan doctor`` — full-stack diagnostics for the QWAN CLI.

Public API:
  * :func:`main` / :func:`run` — standalone command entry point returning an
    exit code (0 ok, 1 failures, 2 strict warnings, 3 internal, 64 usage).
  * :func:`build_parser` / :func:`add_parser` — CLI parser integration.
  * :func:`run_doctor` — programmatic diagnostic run returning a report.
  * :class:`DoctorEngine`, :class:`CheckRegistry`, :func:`get_registry`,
    :func:`register_check` — extensible check framework.
  * :func:`run_tui` — interactive Textual view (optional dependency).
  * :func:`export_report` — text/json/markdown report export.
"""

from __future__ import annotations

from .cli import (
    DoctorUsageError,
    add_parser,
    build_parser,
    dispatch,
    main,
    run,
)
from .fixer import apply_fixes, format_fix_line
from .models import (
    EXIT_FAIL,
    EXIT_INTERNAL,
    EXIT_OK,
    EXIT_STRICT_WARN,
    EXIT_USAGE,
    REPORT_SCHEMA,
    CheckContext,
    CheckResult,
    CheckSpec,
    ConfigFileInfo,
    ConfigState,
    DoctorOptions,
    DoctorReport,
    FixResult,
    FixSafety,
    FixStatus,
    FixSuggestion,
    Severity,
    base_context,
    exit_code_for_severity,
)
from .registry import (
    CheckRegistry,
    DoctorEngine,
    RegistryError,
    get_registry,
    register_check,
    reset_registry,
    resolve_precedence,
)
from .render import (
    detect_glyph_mode,
    print_report,
    render_report_markdown,
    render_report_rich,
    render_report_text,
)
from .runner import export_report, run_doctor
from .tui import DoctorTUI, run_tui, textual_available

__version__ = "2.0.0"

__all__ = [
    "__version__",
    "add_parser",
    "apply_fixes",
    "base_context",
    "build_parser",
    "CheckContext",
    "CheckRegistry",
    "CheckResult",
    "CheckSpec",
    "ConfigFileInfo",
    "ConfigState",
    "detect_glyph_mode",
    "dispatch",
    "DoctorEngine",
    "DoctorOptions",
    "DoctorReport",
    "DoctorTUI",
    "DoctorUsageError",
    "EXIT_FAIL",
    "EXIT_INTERNAL",
    "EXIT_OK",
    "EXIT_STRICT_WARN",
    "EXIT_USAGE",
    "exit_code_for_severity",
    "export_report",
    "FixResult",
    "FixSafety",
    "FixStatus",
    "FixSuggestion",
    "format_fix_line",
    "get_registry",
    "main",
    "print_report",
    "register_check",
    "REPORT_SCHEMA",
    "RegistryError",
    "render_report_markdown",
    "render_report_rich",
    "render_report_text",
    "reset_registry",
    "resolve_precedence",
    "run",
    "run_doctor",
    "run_tui",
    "Severity",
    "textual_available",
]
