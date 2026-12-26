"""QWAN first-open project wizard command package.

The wizard creates a project filetree (``qwan.json`` plus ``corpus/``,
``models/``, ``adapters/``, ``traces/``, ``indexes/``, ``logs/``, optional
``README.md`` and ``.qwan/project.json``) from a template preset, or opens,
validates, and migrates an existing project.

Integration surface:

* :func:`register_parser` / :func:`add_parser` / :func:`register` attach the
  ``wizard`` (alias ``project``) subcommand to an ``argparse`` subparsers
  action and dispatch to :func:`run_from_namespace`.
* :func:`build_parser`, :func:`run`, :func:`main` support standalone
  ``python -m commands.wizard`` execution.
* :func:`first_open` and :class:`FirstOpenOptions` are the programmatic flow.
* Project APIs (schema, templates, creation, open/discovery, migration) live in
  the sibling ``project`` package and are re-exported here for convenience.
"""

from __future__ import annotations

from project import (
    CURRENT_SCHEMA_VERSION,
    LAYOUT_DIRECTORIES,
    TEMPLATE_ALIASES,
    TEMPLATE_IDS,
    TEMPLATES,
    CreationResult,
    KnobDiff,
    Project,
    ProjectConflictError,
    ProjectCreationOptions,
    ProjectError,
    ProjectPaths,
    ProjectPlan,
    SettingsSchema,
    TemplateInfo,
    ValidationError,
    create_project,
    discover_project,
    discover_project_roots,
    execute_plan,
    find_project_root,
    get_template,
    list_templates,
    normalize_template,
    open_project,
    plan_project,
    reopen_project,
)

from .cli import (
    COMMAND_ALIASES,
    COMMAND_NAME,
    FORMATS,
    add_command_parser,
    add_parser,
    build_parser,
    emit_json_envelope,
    main,
    register,
    register_parser,
    run,
    run_from_namespace,
)
from .flow import (
    MODES,
    FirstOpenOptions,
    FirstOpenOutcome,
    first_open,
    validate_only,
)
from .prompts import PromptAnswers, PromptCancelled, collect_line_answers
from .render import (
    render_cancelled,
    render_error,
    render_outcome,
    render_templates,
    rich_available,
)
from .tui import run_tui, tui_available

__version__ = "0.1.0"

__all__ = [
    "__version__",
    # command wiring
    "COMMAND_NAME",
    "COMMAND_ALIASES",
    "FORMATS",
    "build_parser",
    "register_parser",
    "add_parser",
    "add_command_parser",
    "register",
    "run",
    "run_from_namespace",
    "emit_json_envelope",
    "main",
    # flow / interaction
    "MODES",
    "FirstOpenOptions",
    "FirstOpenOutcome",
    "first_open",
    "validate_only",
    "PromptAnswers",
    "PromptCancelled",
    "collect_line_answers",
    "run_tui",
    "tui_available",
    "render_outcome",
    "render_templates",
    "render_error",
    "render_cancelled",
    "rich_available",
    # project re-exports
    "CURRENT_SCHEMA_VERSION",
    "LAYOUT_DIRECTORIES",
    "TEMPLATE_ALIASES",
    "TEMPLATE_IDS",
    "TEMPLATES",
    "TemplateInfo",
    "SettingsSchema",
    "KnobDiff",
    "ProjectPaths",
    "Project",
    "ProjectCreationOptions",
    "ProjectPlan",
    "CreationResult",
    "ProjectError",
    "ValidationError",
    "ProjectConflictError",
    "normalize_template",
    "get_template",
    "list_templates",
    "plan_project",
    "execute_plan",
    "create_project",
    "open_project",
    "reopen_project",
    "discover_project",
    "discover_project_roots",
    "find_project_root",
]
