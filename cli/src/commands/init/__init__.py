"""QWAN project scaffolding command (``qwan init`` / ``qwan new``).

Public integration surface:

- :func:`register` / :func:`register_commands` attach both subcommands to an
  ``argparse`` subparsers action.
- :func:`build_parser` and :func:`main` provide a standalone parser/entry.
- :func:`execute_init`, :func:`plan_project`, :func:`write_plan` are the
  programmatic API used by the CLI and wizard.
- :func:`run_wizard` launches the full-screen Textual wizard lazily so the
  Textual dependency is not imported for non-interactive commands.

The package only depends on the Python standard library, Rich (optional plain
fallback), and Textual (interactive wizard only).
"""

from __future__ import annotations

from typing import Optional

from .cli import (
    EXIT_CANCELLED,
    EXIT_FAILURE,
    EXIT_OK,
    EXIT_USAGE,
    add_command_parser,
    build_parser,
    main,
    namespace_to_options,
    register,
    register_commands,
    run_from_namespace,
)
from .models import (
    DEFAULT_CHECKPOINT_DIR,
    DEFAULT_DATASET,
    GENERATOR_VERSION,
    TEMPLATE_ALIASES,
    TEMPLATE_IDS,
    TEMPLATES,
    InitError,
    InitOptions,
    InitResult,
    ModelSettings,
    PlannedFile,
    ResolvedProject,
    ScaffoldError,
    TemplateInfo,
    ValidationError,
)
from .scaffold import (
    ProgressCallback,
    execute_init,
    plan_project,
    plan_summary,
    write_plan,
)
from .validation import (
    derive_model_name,
    normalize_template,
    resolve_project,
    validate_dataset_path,
    validate_description,
    validate_model_name,
    validate_project_name,
    validate_settings,
)

COMMANDS = ("init", "new")


def run_wizard(initial: InitOptions) -> Optional[InitResult]:
    """Lazily run the Textual wizard (imports Textual only when called)."""
    from .wizard import run_wizard as _run_wizard

    return _run_wizard(initial)


__all__ = [
    "COMMANDS",
    "DEFAULT_CHECKPOINT_DIR",
    "DEFAULT_DATASET",
    "EXIT_CANCELLED",
    "EXIT_FAILURE",
    "EXIT_OK",
    "EXIT_USAGE",
    "GENERATOR_VERSION",
    "InitError",
    "InitOptions",
    "InitResult",
    "ModelSettings",
    "PlannedFile",
    "ProgressCallback",
    "ResolvedProject",
    "ScaffoldError",
    "TEMPLATE_ALIASES",
    "TEMPLATE_IDS",
    "TEMPLATES",
    "TemplateInfo",
    "ValidationError",
    "add_command_parser",
    "build_parser",
    "derive_model_name",
    "execute_init",
    "main",
    "namespace_to_options",
    "normalize_template",
    "plan_project",
    "plan_summary",
    "register",
    "register_commands",
    "resolve_project",
    "run_from_namespace",
    "run_wizard",
    "validate_dataset_path",
    "validate_description",
    "validate_model_name",
    "validate_project_name",
    "validate_settings",
    "write_plan",
]
