"""Error hierarchy shared by the QWAN project package and wizard command.

Exit codes follow ``docs/spec/cli-commands.md``: 2 usage, 3 configuration /
project, 4 missing explicit path, 5 collision, 6 permission, 8 integrity or
unsupported configuration version, 12 TUI unavailable.
"""

from __future__ import annotations

from typing import Iterable, Optional, Sequence


EXIT_OK = 0
EXIT_FAILURE = 1
EXIT_USAGE = 2
EXIT_PROJECT = 3
EXIT_NOT_FOUND = 4
EXIT_CONFLICT = 5
EXIT_PERMISSION = 6
EXIT_INTEGRITY = 8
EXIT_TUI_UNAVAILABLE = 12


class ProjectError(Exception):
    """Base error for project discovery, validation, migration, and writes."""

    code = "E_PROJECT"
    exit_code = EXIT_FAILURE

    def __init__(
        self,
        message: str,
        *,
        code: Optional[str] = None,
        exit_code: Optional[int] = None,
        hint: Optional[str] = None,
        detail: Optional[str] = None,
        issues: Optional[Sequence[str]] = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code
        if exit_code is not None:
            self.exit_code = exit_code
        self.hint = hint
        self.detail = detail
        self.issues = list(issues or ())


class UsageError(ProjectError):
    code = "E_USAGE"
    exit_code = EXIT_USAGE


class TemplateError(UsageError):
    code = "E_TEMPLATE_INVALID"


class ValidationError(ProjectError):
    code = "E_VALIDATION"
    exit_code = EXIT_PROJECT


class ProjectNotFoundError(ProjectError):
    code = "E_NO_PROJECT"
    exit_code = EXIT_PROJECT


class PathNotFoundError(ProjectError):
    code = "E_PATH_NOT_FOUND"
    exit_code = EXIT_NOT_FOUND


class ProjectConflictError(ProjectError):
    code = "E_CONFLICT"
    exit_code = EXIT_CONFLICT


class ProjectIOError(ProjectError):
    code = "E_IO"
    exit_code = EXIT_PERMISSION


class ProjectPermissionError(ProjectIOError):
    code = "E_PERMISSION"
    exit_code = EXIT_PERMISSION


class ProjectIntegrityError(ProjectError):
    code = "E_INTEGRITY"
    exit_code = EXIT_INTEGRITY


class UnsupportedSchemaVersionError(ProjectIntegrityError):
    code = "E_SCHEMA_VERSION"


class MigrationError(ProjectIntegrityError):
    code = "E_MIGRATION"


class TuiUnavailableError(ProjectError):
    code = "E_TUI_UNAVAILABLE"
    exit_code = EXIT_TUI_UNAVAILABLE


def format_issues(issues: Iterable[str]) -> str:
    items = [str(item) for item in issues]
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    return "; ".join(items)
