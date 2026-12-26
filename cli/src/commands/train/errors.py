"""Error types, diagnostics, and stable exit codes for ``qwan train``.

The command returns small integer exit codes so scripts and the TUI can reason
about failures without parsing terminal text.  The values follow common CLI
conventions (2 for usage errors, 130 for SIGINT) while reserving 3..9 for the
training-specific failure classes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import IntEnum
from typing import Any, Dict, Iterable, List, Optional


class ExitCode(IntEnum):
    """Stable process exit codes emitted by the train command."""

    SUCCESS = 0
    FAILURE = 1
    USAGE = 2
    CONFIG = 3
    VALIDATION = 4
    NOT_FOUND = 5
    LAUNCH = 6
    RUNTIME = 7
    INTERRUPTED = 130
    TERMINATED = 143


@dataclass
class Diagnostic:
    """A single validation or configuration diagnostic."""

    severity: str
    code: str
    message: str
    field: Optional[str] = None
    source: Optional[str] = None

    @property
    def is_error(self) -> bool:
        return self.severity == "error"

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {
            "severity": self.severity,
            "code": self.code,
            "message": self.message,
        }
        if self.field is not None:
            out["field"] = self.field
        if self.source is not None:
            out["source"] = self.source
        return out

    def format_line(self) -> str:
        location = ""
        if self.field:
            location = f" [{self.field}]"
        code = f" {self.code}" if self.code else ""
        return f"{self.severity}:{code}{location}: {self.message}"


class TrainError(Exception):
    """Base exception carrying an exit code and optional structured details."""

    exit_code: ExitCode = ExitCode.FAILURE
    error_kind: str = "error"

    def __init__(
        self,
        message: str,
        *,
        exit_code: Optional[ExitCode] = None,
        diagnostics: Optional[Iterable[Diagnostic]] = None,
        details: Optional[Dict[str, Any]] = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        if exit_code is not None:
            self.exit_code = exit_code
        self.diagnostics: List[Diagnostic] = list(diagnostics or [])
        self.details: Dict[str, Any] = dict(details or {})

    def to_dict(self) -> Dict[str, Any]:
        return {
            "ok": False,
            "error": self.error_kind,
            "message": self.message,
            "exit_code": int(self.exit_code),
            "diagnostics": [d.to_dict() for d in self.diagnostics],
            "details": self.details,
        }


class UsageError(TrainError):
    exit_code = ExitCode.USAGE
    error_kind = "usage"


class ConfigError(TrainError):
    exit_code = ExitCode.CONFIG
    error_kind = "config"


class ValidationError(TrainError):
    exit_code = ExitCode.VALIDATION
    error_kind = "validation"


class NotFoundError(TrainError):
    exit_code = ExitCode.NOT_FOUND
    error_kind = "not_found"


class LaunchError(TrainError):
    exit_code = ExitCode.LAUNCH
    error_kind = "launch"


class RuntimeFailure(TrainError):
    exit_code = ExitCode.RUNTIME
    error_kind = "runtime"


def map_returncode(returncode: int) -> ExitCode:
    """Map a child process return code to a stable command exit code."""

    if returncode == 0:
        return ExitCode.SUCCESS
    if returncode < 0:
        # POSIX killed-by-signal convention (e.g. -15 -> 143).
        signum = -returncode
        mapped = 128 + signum
        if mapped == int(ExitCode.INTERRUPTED):
            return ExitCode.INTERRUPTED
        if mapped == int(ExitCode.TERMINATED):
            return ExitCode.TERMINATED
        # Preserve the conventional 128+signal value as a plain failure code
        # only when it fits ExitCode's int domain; callers may need the raw
        # number, so expose it through ProcessResult and return FAILURE here.
        return ExitCode.FAILURE
    if returncode == int(ExitCode.INTERRUPTED):
        return ExitCode.INTERRUPTED
    if returncode == int(ExitCode.TERMINATED):
        return ExitCode.TERMINATED
    if 1 <= returncode <= 9:
        try:
            return ExitCode(returncode)
        except ValueError:
            pass
    return ExitCode.RUNTIME


def signal_exit_code(signum: int) -> ExitCode:
    if signum == 2:  # SIGINT
        return ExitCode.INTERRUPTED
    if signum == 15:  # SIGTERM
        return ExitCode.TERMINATED
    return ExitCode.INTERRUPTED
