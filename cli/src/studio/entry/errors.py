"""Error model, exit codes and diagnostics for ``qwan-studio``.

Exit codes follow the QWAN CLI contract (``docs/spec/cli-output.md``):
0 OK, 1 failed, 2 usage, 3 config, 4 not found, 5 conflict, 6 permission,
7 backend, 8 integrity, 9 cancelled, 12 TUI unavailable, 14 platform,
130 interrupted.
"""

from __future__ import annotations

import json
import os
import sys
import traceback
from dataclasses import dataclass, field
from typing import Any, Mapping, Optional, TextIO

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_USAGE = 2
EXIT_CONFIG = 3
EXIT_NOT_FOUND = 4
EXIT_CONFLICT = 5
EXIT_PERMISSION = 6
EXIT_BACKEND = 7
EXIT_INTEGRITY = 8
EXIT_CANCELLED = 9
EXIT_TUI_UNAVAILABLE = 12
EXIT_PLATFORM = 14
EXIT_SIGNAL = 130

EXIT_CODES = {
    EXIT_OK: "OK",
    EXIT_FAILED: "FAILED",
    EXIT_USAGE: "USAGE",
    EXIT_CONFIG: "CONFIG",
    EXIT_NOT_FOUND: "NOT_FOUND",
    EXIT_CONFLICT: "CONFLICT",
    EXIT_PERMISSION: "PERMISSION",
    EXIT_BACKEND: "BACKEND",
    EXIT_INTEGRITY: "INTEGRITY",
    EXIT_CANCELLED: "CANCELLED",
    EXIT_TUI_UNAVAILABLE: "TUI_UNAVAILABLE",
    EXIT_PLATFORM: "PLATFORM",
    EXIT_SIGNAL: "SIGNAL",
}


@dataclass
class StudioError(Exception):
    """Normalized entry-point error with a stable code and exit class."""

    code: str
    message: str
    exit_code: int = EXIT_FAILED
    hints: tuple[str, ...] = ()
    detail: Any = None

    def __str__(self) -> str:  # pragma: no cover - convenience only
        return f"{self.code}: {self.message}"

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "code": self.code,
            "message": self.message,
            "exit_code": self.exit_code,
        }
        if self.hints:
            payload["hints"] = list(self.hints)
        if self.detail is not None:
            payload["detail"] = self.detail
        return payload


@dataclass
class Diagnostic:
    """A single doctor/check result."""

    name: str
    status: str  # "ok" | "warn" | "error"
    detail: str
    hint: str = ""
    exit_code: int = EXIT_OK
    meta: Mapping[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.status != "error"

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "name": self.name,
            "status": self.status,
            "detail": self.detail,
        }
        if self.hint:
            payload["hint"] = self.hint
        if self.exit_code:
            payload["exit_code"] = self.exit_code
        if self.meta:
            payload["meta"] = dict(self.meta)
        return payload


def emit_error(
    error: StudioError,
    *,
    prog: str = "qwan-studio",
    stream: Optional[TextIO] = None,
    json_mode: bool = False,
) -> int:
    """Write *error* to stderr (or a JSON envelope to stdout) and return its code."""

    if json_mode:
        envelope = {
            "schema_version": "1.0",
            "ok": False,
            "status": "error",
            "command": "qwan-studio",
            "data": None,
            "error": error.to_dict(),
        }
        target = sys.stdout
        try:
            target.write(json.dumps(envelope, ensure_ascii=False) + "\n")
            target.flush()
        except BrokenPipeError:
            return EXIT_OK
        except OSError:
            pass
        return int(error.exit_code)

    out = stream if stream is not None else sys.stderr
    try:
        out.write(f"{prog}: error [{error.code}]: {error.message}\n")
        for hint in error.hints:
            out.write(f"  hint: {hint}\n")
        if error.detail is not None and os.environ.get("QWAN_DEBUG"):
            out.write(f"  detail: {error.detail}\n")
        out.flush()
    except BrokenPipeError:
        pass
    except OSError:
        pass
    return int(error.exit_code)


def debug_traceback(exc: BaseException) -> None:
    """Print a traceback only when ``QWAN_DEBUG`` is truthy."""

    if os.environ.get("QWAN_DEBUG"):
        traceback.print_exception(type(exc), exc, exc.__traceback__, file=sys.stderr)
    return
