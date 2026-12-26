"""QWAN uninstaller command module.

Public API (integrator friendly)::

    from commands.uninstall import run_uninstall, build_plan, execute_plan, build_report

    # Full CLI behavior, returns an exit code:
    code = run_uninstall(["--dry-run", "--json"])

    # Programmatic plan/execute/report:
    plan, errors = build_plan(keep_config=True)
    execute_plan(plan, dry_run=True)
    report = build_report(plan, dry_run=True, force=False)

For argparse integration, :func:`register_parser` attaches an ``uninstall``
subcommand, and :func:`run_uninstall` accepts ``stdin``/``stdout``/``stderr``/
``env`` overrides for embedding in tests.
"""

from __future__ import annotations

from .cli import build_parser, main, register_parser, run_uninstall
from .discovery import UninstallError, build_environment, build_plan
from .execute import execute_plan
from .models import (
    KIND_DIRECTORY,
    KIND_FILE,
    KIND_SHELL_RC,
    KIND_SYMLINK,
    Action,
    Leftover,
    ManifestInfo,
    PreservedItem,
    UninstallPlan,
)
from .report import (
    REPORT_SCHEMA,
    UNINSTALLER_VERSION,
    build_report,
    compute_leftovers,
    render_plan,
    render_result,
    report_to_json,
    write_report_json,
)

__version__ = UNINSTALLER_VERSION

__all__ = [
    "Action",
    "KIND_DIRECTORY",
    "KIND_FILE",
    "KIND_SHELL_RC",
    "KIND_SYMLINK",
    "Leftover",
    "ManifestInfo",
    "PreservedItem",
    "REPORT_SCHEMA",
    "UNINSTALLER_VERSION",
    "UninstallError",
    "UninstallPlan",
    "build_environment",
    "build_parser",
    "build_plan",
    "build_report",
    "compute_leftovers",
    "execute_plan",
    "main",
    "register_parser",
    "render_plan",
    "render_result",
    "report_to_json",
    "run_uninstall",
    "write_report_json",
]
