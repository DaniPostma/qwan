"""``qwan compile`` — compile a model spec through the native compiler or Studio bridge.

Public surface for integrators:

- :func:`main` / :func:`run_from_namespace` — command entry points returning an
  integer exit code (see :class:`ExitCode`).
- :func:`build_parser` / :func:`add_arguments` / :func:`register` — argparse
  integration.
- :class:`CompileOptions`, :class:`CompileResult`, :class:`Diagnostic`,
  :func:`run_once`, :class:`RunnerCallbacks`, :class:`CancelToken` — library
  surface for embedding the compile runner without the CLI.

The module never compiles natively in Python; compilation is delegated to a
configurable ``qwan-compile`` command (subprocess transport) or the Studio
compiler bridge HTTP endpoint.
"""

from __future__ import annotations

from .cli import (
    CompileArgumentParser,
    UsageError,
    add_arguments,
    build_parser,
    cli_main,
    main,
    register,
    run_from_namespace,
    run_namespace,
)
from .models import (
    CancelToken,
    CompileOptions,
    CompileResult,
    Diagnostic,
    ExitCode,
    LogEntry,
    SectionSummary,
    Stage,
    StageState,
    StageUpdate,
    TransportCallbacks,
    TransportOutcome,
)
from .runner import RunnerCallbacks, StageTracker, error_result, run_once

# Integration aliases used by different parent dispatchers.
add_parser = register
run = run_from_namespace

__all__ = [
    "CancelToken",
    "CompileArgumentParser",
    "CompileOptions",
    "CompileResult",
    "Diagnostic",
    "ExitCode",
    "LogEntry",
    "RunnerCallbacks",
    "SectionSummary",
    "Stage",
    "StageState",
    "StageTracker",
    "StageUpdate",
    "TransportCallbacks",
    "TransportOutcome",
    "UsageError",
    "add_arguments",
    "add_parser",
    "build_parser",
    "cli_main",
    "error_result",
    "main",
    "register",
    "run",
    "run_from_namespace",
    "run_namespace",
    "run_once",
]
