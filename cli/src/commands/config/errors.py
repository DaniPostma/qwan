"""Structured errors and diagnostics for ``qwan config``.

Every user-facing failure in the config command is represented as one or
more :class:`Diagnostic` records.  Diagnostics have a stable machine-readable
``code`` so JSON consumers and the TUI can render them without scraping
messages.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Optional


# Diagnostic codes (stable contract)
PARSE_ERROR = "QWAN_CFG_PARSE"
READ_ERROR = "QWAN_CFG_READ"
WRITE_ERROR = "QWAN_CFG_WRITE"
TYPE_ERROR = "QWAN_CFG_TYPE"
UNKNOWN_KEY = "QWAN_CFG_UNKNOWN_KEY"
UNKNOWN_VALUE = "QWAN_CFG_UNKNOWN_VALUE"
CHOICE_ERROR = "QWAN_CFG_CHOICE"
RANGE_ERROR = "QWAN_CFG_RANGE"
PATTERN_ERROR = "QWAN_CFG_PATTERN"
LENGTH_ERROR = "QWAN_CFG_LENGTH"
ENV_ERROR = "QWAN_CFG_ENV"
PROFILE_ERROR = "QWAN_CFG_PROFILE"
KEY_NOT_FOUND = "QWAN_CFG_KEY_NOT_FOUND"
KEY_ALREADY_SET = "QWAN_CFG_KEY_ALREADY_SET"
NO_CONFIG = "QWAN_CFG_NO_CONFIG"
TUI_UNAVAILABLE = "QWAN_CFG_TUI_UNAVAILABLE"
EDITOR_ERROR = "QWAN_CFG_EDITOR"


@dataclass
class Diagnostic:
    """A single diagnostic record."""

    severity: str = "error"
    code: str = TYPE_ERROR
    message: str = ""
    key: Optional[str] = None
    layer: Optional[str] = None
    origin: Optional[str] = None
    value: Any = None
    hint: Optional[str] = None
    line: Optional[int] = None
    column: Optional[int] = None
    extra: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "severity": self.severity,
            "code": self.code,
            "message": self.message,
        }
        for name in ("key", "layer", "origin", "hint", "line", "column"):
            value = getattr(self, name)
            if value is not None:
                out[name] = value
        if self.value is not None:
            out["value"] = self.value
        if self.extra:
            out["extra"] = dict(self.extra)
        return out

    @property
    def is_error(self) -> bool:
        return self.severity == "error"


class ConfigError(Exception):
    """Base exception carrying one or more diagnostics."""

    exit_code = 1

    def __init__(self, message: str, diagnostics: Optional[Iterable[Diagnostic]] = None):
        super().__init__(message)
        self.message = message
        self.diagnostics: list[Diagnostic] = list(diagnostics or [])
        if not self.diagnostics:
            self.diagnostics.append(Diagnostic(message=message))

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": False,
            "error": self.message,
            "diagnostics": [d.to_dict() for d in self.diagnostics],
        }


class ConfigValidationError(ConfigError):
    """Raised when a key, value, or file fails schema validation."""

    exit_code = 2


class ConfigParseError(ConfigValidationError):
    """Raised when a config file cannot be parsed."""


class ConfigIOError(ConfigError):
    """Raised when a config file cannot be read or written."""


class ConfigKeyError(ConfigError):
    """Raised when a key is unknown or absent from a target layer."""

    exit_code = 2


class ConfigTuiError(ConfigError):
    """Raised when the interactive editor is unavailable or fails to start."""

    exit_code = 1


def diag(
    code: str,
    message: str,
    *,
    key: Optional[str] = None,
    layer: Optional[str] = None,
    origin: Optional[str] = None,
    value: Any = None,
    hint: Optional[str] = None,
    severity: str = "error",
    line: Optional[int] = None,
    column: Optional[int] = None,
) -> Diagnostic:
    """Convenience constructor for a diagnostic."""

    return Diagnostic(
        severity=severity,
        code=code,
        message=message,
        key=key,
        layer=layer,
        origin=origin,
        value=value,
        hint=hint,
        line=line,
        column=column,
    )
