"""Severity levels for shell toast notifications.

The package intentionally avoids depending on a specific design module at
import time.  Static defaults live here so callers can use the notification
engine without the full TUI stack installed; renderers resolve colours and
glyphs through :mod:`shell.toasts.theme`, which can be wired to the design
token system by the integrator.
"""

from __future__ import annotations

from enum import Enum


class Severity(str, Enum):
    """Notification severity, ordered from least to most important."""

    DEBUG = "debug"
    INFO = "info"
    SUCCESS = "success"
    WARN = "warn"
    ERROR = "error"

    def __str__(self) -> str:  # pragma: no cover - trivial
        return self.value

    @classmethod
    def coerce(cls, value: "Severity | str") -> "Severity":
        """Convert strings and aliases to a :class:`Severity`.

        Accepted aliases are case-insensitive and trimmed.  Unknown values
        raise ``ValueError`` rather than silently downgrading to info so that
        typos in call sites are caught early.
        """

        if isinstance(value, cls):
            return value
        if not isinstance(value, str):
            raise ValueError(f"unsupported severity value: {value!r}")
        key = value.strip().lower().replace("-", "_")
        aliases = {
            "debug": cls.DEBUG,
            "dbg": cls.DEBUG,
            "trace": cls.DEBUG,
            "verbose": cls.DEBUG,
            "info": cls.INFO,
            "information": cls.INFO,
            "notice": cls.INFO,
            "note": cls.INFO,
            "success": cls.SUCCESS,
            "ok": cls.SUCCESS,
            "done": cls.SUCCESS,
            "warn": cls.WARN,
            "warning": cls.WARN,
            "caution": cls.WARN,
            "error": cls.ERROR,
            "err": cls.ERROR,
            "fatal": cls.ERROR,
            "failure": cls.ERROR,
            "critical": cls.ERROR,
        }
        try:
            return aliases[key]
        except KeyError as exc:
            allowed = ", ".join(s.value for s in cls)
            raise ValueError(
                f"unknown severity {value!r}; expected one of: {allowed}"
            ) from exc

    @property
    def priority(self) -> int:
        """Numeric priority used for stacking and overflow decisions."""

        return _PRIORITY[self]

    @property
    def label(self) -> str:
        """Human-readable display label."""

        return _LABELS[self]

    @property
    def is_problem(self) -> bool:
        return self in (Severity.WARN, Severity.ERROR)


_PRIORITY = {
    Severity.DEBUG: 0,
    Severity.INFO: 10,
    Severity.SUCCESS: 20,
    Severity.WARN: 30,
    Severity.ERROR: 40,
}

_LABELS = {
    Severity.DEBUG: "Debug",
    Severity.INFO: "Info",
    Severity.SUCCESS: "Success",
    Severity.WARN: "Warning",
    Severity.ERROR: "Error",
}


__all__ = ["Severity"]
