"""QWAN Studio lifecycle package (A05).

Provides ``doctor``, ``update``, ``uninstall``, ``version``, ``rollback``, and
installer/entry integration hooks.  Importing the package is standard-library
only; Rich and Textual are optional lazy presentation layers.

The A03 entry bridge can call :func:`run_action` (also exposed as
``dispatch`` / ``handle_action`` / ``handle``) or the action-specific
``run_doctor``, ``run_update``, ``run_uninstall``, ``run_version`` and
``run_rollback`` helpers.
"""

from __future__ import annotations

from typing import Any, Optional

from .models import (
    Action,
    ActionKind,
    ActionStatus,
    ArtifactInfo,
    CheckResult,
    EXIT_CANCELLED,
    EXIT_CONFLICT,
    EXIT_FAIL,
    EXIT_INTEGRITY,
    EXIT_NOT_FOUND,
    EXIT_OK,
    EXIT_PERMISSION,
    EXIT_SOURCE,
    EXIT_USAGE,
    HealthReport,
    InstallManifest,
    LifecycleError,
    PreservedItem,
    REPORT_SCHEMA,
    RollbackState,
    Status,
    UninstallPlan,
    UninstallResult,
    UpdatePlan,
    UpdateResult,
    VersionDecision,
)


LIFECYCLE_ACTIONS = ("doctor", "update", "uninstall", "version", "rollback")

_MAIN_KWARGS = frozenset(
    {
        "request",
        "options",
        "argv",
        "args",
        "project",
        "project_path",
        "json_mode",
        "interactive",
        "dry_run",
        "env",
        "stdout",
        "stream",
        "out",
        "stderr",
        "err",
    }
)


def _invoke(action: Optional[str], request: Any, kwargs: dict[str, Any]) -> int:
    from .cli import main

    filtered = {key: value for key, value in kwargs.items() if key in _MAIN_KWARGS}
    return int(main(action=action, request=request, **filtered))


def run_action(
    action: Optional[str] = None,
    request: Any = None,
    **kwargs: Any,
) -> int:
    """Generic dispatch entry used by the A03 lifecycle bridge."""

    return _invoke(action, request, kwargs)


dispatch = run_action
handle_action = run_action
handle = run_action


def run_doctor(request: Any = None, **kwargs: Any) -> int:
    return _invoke("doctor", request, kwargs)


def run_update(request: Any = None, **kwargs: Any) -> int:
    return _invoke("update", request, kwargs)


def run_uninstall(request: Any = None, **kwargs: Any) -> int:
    return _invoke("uninstall", request, kwargs)


def run_version(request: Any = None, **kwargs: Any) -> int:
    return _invoke("version", request, kwargs)


def run_rollback(request: Any = None, **kwargs: Any) -> int:
    return _invoke("rollback", request, kwargs)


def main(argv: Any = None, **kwargs: Any) -> int:
    """Run the bundled lifecycle CLI and return an exit code."""

    from .cli import main as _main

    filtered = {key: value for key, value in kwargs.items() if key in _MAIN_KWARGS}
    return int(_main(argv, **filtered))


__all__ = [
    "Action",
    "ActionKind",
    "ActionStatus",
    "ArtifactInfo",
    "CheckResult",
    "EXIT_CANCELLED",
    "EXIT_CONFLICT",
    "EXIT_FAIL",
    "EXIT_INTEGRITY",
    "EXIT_NOT_FOUND",
    "EXIT_OK",
    "EXIT_PERMISSION",
    "EXIT_SOURCE",
    "EXIT_USAGE",
    "HealthReport",
    "InstallManifest",
    "LIFECYCLE_ACTIONS",
    "LifecycleError",
    "PreservedItem",
    "REPORT_SCHEMA",
    "RollbackState",
    "Status",
    "UninstallPlan",
    "UninstallResult",
    "UpdatePlan",
    "UpdateResult",
    "VersionDecision",
    "dispatch",
    "handle",
    "handle_action",
    "main",
    "run_action",
    "run_doctor",
    "run_rollback",
    "run_uninstall",
    "run_update",
    "run_version",
]
