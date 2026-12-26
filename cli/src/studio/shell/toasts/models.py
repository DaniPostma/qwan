"""Value models for the Run 4 Studio notification and toast system.

Everything here is pure standard-library Python so importing the module never
requires Rich or Textual.  Colour and glyph decisions stay in the renderer;
models only carry semantic severity, state, and policy.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Callable, Mapping, Optional, Sequence

from ..models import Tone


class Severity(str, Enum):
    """Notification severity ladder from ``studio-design.md`` §12.3."""

    INFO = "info"
    SUCCESS = "success"
    WARNING = "warning"
    ERROR = "error"

    @classmethod
    def parse(cls, value: Any, default: "Severity" = None) -> "Severity":  # type: ignore[assignment]
        if isinstance(value, cls):
            return value
        if isinstance(value, Tone):
            return {
                Tone.INFO: cls.INFO,
                Tone.SUCCESS: cls.SUCCESS,
                Tone.WARNING: cls.WARNING,
                Tone.ERROR: cls.ERROR,
                Tone.NEUTRAL: cls.INFO,
                Tone.ACCENT: cls.INFO,
            }.get(value, cls.INFO)
        text = str(value or "").strip().lower()
        aliases = {
            "info": cls.INFO,
            "information": cls.INFO,
            "note": cls.INFO,
            "neutral": cls.INFO,
            "accent": cls.INFO,
            "success": cls.SUCCESS,
            "ok": cls.SUCCESS,
            "done": cls.SUCCESS,
            "passed": cls.SUCCESS,
            "warning": cls.WARNING,
            "warn": cls.WARNING,
            "warned": cls.WARNING,
            "error": cls.ERROR,
            "danger": cls.ERROR,
            "critical": cls.ERROR,
            "failed": cls.ERROR,
            "failure": cls.ERROR,
        }
        if text in aliases:
            return aliases[text]
        if default is not None:
            return default
        return cls.INFO

    @property
    def label(self) -> str:
        return self.value

    @property
    def word(self) -> str:
        return self.value

    @property
    def glyph_key(self) -> str:
        return {
            Severity.INFO: "info",
            Severity.SUCCESS: "success",
            Severity.WARNING: "warning",
            Severity.ERROR: "error",
        }[self]

    @property
    def tone(self) -> Tone:
        return {
            Severity.INFO: Tone.INFO,
            Severity.SUCCESS: Tone.SUCCESS,
            Severity.WARNING: Tone.WARNING,
            Severity.ERROR: Tone.ERROR,
        }[self]

    @property
    def token(self) -> str:
        return {
            Severity.INFO: "info",
            Severity.SUCCESS: "success",
            Severity.WARNING: "warning",
            Severity.ERROR: "error",
        }[self]

    @property
    def sticky(self) -> bool:
        return self is Severity.ERROR

    @property
    def default_dwell_ms(self) -> int:
        return {
            Severity.INFO: 4000,
            Severity.SUCCESS: 4000,
            Severity.WARNING: 6000,
            Severity.ERROR: 0,
        }[self]

    @property
    def rank(self) -> int:
        return {
            Severity.INFO: 0,
            Severity.SUCCESS: 1,
            Severity.WARNING: 2,
            Severity.ERROR: 3,
        }[self]


def utc_now_iso() -> str:
    """Second-precision UTC ISO-8601 timestamp used in persisted records."""

    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def short_timestamp(value: str) -> str:
    """Compact ``HH:MM:SSZ`` form for overlay rows; fall back to the raw text."""

    text = str(value or "").strip()
    if not text:
        return "--:--:--"
    candidate = text.replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError:
        return text[:8]
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).strftime("%H:%M:%SZ")


@dataclass(frozen=True)
class ToastAction:
    """One action button rendered on a toast or notification row."""

    id: str
    label: str
    shortcut: str = ""
    destructive: bool = False
    disabled: bool = False
    disabled_reason: str = ""
    payload: Any = None
    callback: Optional[Callable[..., Any]] = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", str(self.id or "action"))
        object.__setattr__(self, "label", str(self.label or self.id or "Action"))
        object.__setattr__(self, "shortcut", str(self.shortcut or ""))

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "shortcut": self.shortcut,
            "destructive": self.destructive,
            "disabled": self.disabled,
            "disabled_reason": self.disabled_reason,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "ToastAction":
        return cls(
            id=str(data.get("id", "action")),
            label=str(data.get("label", "Action")),
            shortcut=str(data.get("shortcut", "")),
            destructive=bool(data.get("destructive", False)),
            disabled=bool(data.get("disabled", False)),
            disabled_reason=str(data.get("disabled_reason", "")),
        )


def effective_shortcuts(actions: Sequence[ToastAction]) -> tuple[tuple[ToastAction, str], ...]:
    """Assign stable keyboard shortcuts: Enter, a, b, c... per stack card."""

    fallback = ("Enter", "a", "b", "c", "d")
    out: list[tuple[ToastAction, str]] = []
    for index, action in enumerate(actions):
        key = action.shortcut or (fallback[index] if index < len(fallback) else "")
        out.append((action, key))
    return tuple(out)


@dataclass
class Toast:
    """A live or historical notification record."""

    id: int
    title: str
    body: str = ""
    severity: Severity = Severity.INFO
    dwell_ms: int = 4000
    remaining_ms: int = 4000
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = ""
    actions: tuple[ToastAction, ...] = ()
    sticky: bool = False
    persistent: bool = False
    paused: bool = False
    dismissed: bool = False
    resolved: bool = False
    read: bool = False
    progress: Optional[float] = None
    progress_label: str = ""
    source: str = "shell"
    code: str = ""
    count: int = 1
    activated_action: str = ""

    def __post_init__(self) -> None:
        self.severity = Severity.parse(self.severity)
        self.actions = tuple(self.actions or ())
        self.title = str(self.title)
        self.body = str(self.body)
        self.code = str(self.code or "")
        if not self.updated_at:
            self.updated_at = self.created_at
        if self.severity is Severity.ERROR:
            self.sticky = True
        if self.sticky:
            self.dwell_ms = 0
            self.remaining_ms = 0
        if self.severity is Severity.ERROR:
            self.persistent = bool(self.persistent)

    @property
    def tone(self) -> Tone:
        return self.severity.tone

    @property
    def is_error(self) -> bool:
        return self.severity is Severity.ERROR

    @property
    def should_auto_dismiss(self) -> bool:
        return (
            not self.dismissed
            and not self.resolved
            and not self.sticky
            and not self.is_error
            and self.dwell_ms > 0
            and self.remaining_ms > 0
        )

    @property
    def is_persistent(self) -> bool:
        return self.persistent or self.is_error or self.sticky

    @property
    def action_label(self) -> str:
        return self.actions[0].label if self.actions else ""

    @property
    def action_id(self) -> str:
        return self.actions[0].id if self.actions else ""

    @property
    def has_enabled_action(self) -> bool:
        return any(not action.disabled for action in self.actions)

    @property
    def fingerprint(self) -> tuple[str, str, str, str]:
        return (self.severity.value, self.title, self.body, self.code)

    def as_read(self) -> "Toast":
        return replace(self, read=True)

    def to_dict(self, *, include_visible_state: bool = False) -> dict[str, Any]:
        data: dict[str, Any] = {
            "id": self.id,
            "title": self.title,
            "body": self.body,
            "severity": self.severity.value,
            "dwell_ms": self.dwell_ms,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "actions": [action.to_dict() for action in self.actions],
            "sticky": self.sticky,
            "persistent": self.persistent,
            "dismissed": self.dismissed,
            "resolved": self.resolved,
            "read": self.read,
            "source": self.source,
            "code": self.code,
            "count": self.count,
            "activated_action": self.activated_action,
        }
        if include_visible_state:
            data["remaining_ms"] = self.remaining_ms
            data["progress"] = self.progress
            data["progress_label"] = self.progress_label
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Toast":
        raw_actions = data.get("actions") or ()
        actions = tuple(
            ToastAction.from_dict(item)
            for item in raw_actions
            if isinstance(item, Mapping)
        )
        severity = Severity.parse(data.get("severity") or data.get("tone"))
        raw_progress = data.get("progress")
        progress = None
        if raw_progress is not None:
            try:
                progress = max(0.0, min(1.0, float(raw_progress)))
            except (TypeError, ValueError):
                progress = None
        return cls(
            id=max(1, int(data.get("id", 1) or 1)),
            title=str(data.get("title", "Notification")),
            body=str(data.get("body", "")),
            severity=severity,
            dwell_ms=max(0, int(data.get("dwell_ms", severity.default_dwell_ms) or 0)),
            remaining_ms=max(0, int(data.get("remaining_ms", 0) or 0)),
            created_at=str(data.get("created_at", "") or utc_now_iso()),
            updated_at=str(data.get("updated_at", "") or ""),
            actions=actions,
            sticky=bool(data.get("sticky", severity.sticky)),
            persistent=bool(data.get("persistent", False)),
            dismissed=bool(data.get("dismissed", False)),
            resolved=bool(data.get("resolved", False)),
            read=bool(data.get("read", False)),
            progress=progress,
            progress_label=str(data.get("progress_label", "")),
            source=str(data.get("source", "shell")),
            code=str(data.get("code", "")),
            count=max(1, int(data.get("count", 1) or 1)),
            activated_action=str(data.get("activated_action", "")),
        )


@dataclass
class ToastConfig:
    """Stacking, dwell, history, and persistence policy."""

    max_visible: int = 4
    info_dwell_ms: int = 4000
    warning_dwell_ms: int = 6000
    error_dwell_ms: int = 0
    history_limit: int = 100
    dedupe: bool = True
    dedupe_window_ms: int = 2500
    persist_history: bool = False
    restore_history: bool = True
    persist_errors: bool = True

    def dwell_for(self, severity: Severity) -> int:
        if severity is Severity.ERROR:
            return max(0, int(self.error_dwell_ms))
        if severity is Severity.WARNING:
            return max(1, int(self.warning_dwell_ms))
        return max(1, int(self.info_dwell_ms))


@dataclass(frozen=True)
class NotificationSummary:
    """Aggregate counts used by the status bar, palette, and center header."""

    total: int = 0
    visible: int = 0
    unread: int = 0
    unresolved_errors: int = 0
    warnings: int = 0
    persistent: int = 0

    def to_dict(self) -> dict[str, int]:
        return {
            "total": self.total,
            "visible": self.visible,
            "unread": self.unread,
            "unresolved_errors": self.unresolved_errors,
            "warnings": self.warnings,
            "persistent": self.persistent,
        }


__all__ = [
    "NotificationSummary",
    "Severity",
    "Toast",
    "ToastAction",
    "ToastConfig",
    "effective_shortcuts",
    "short_timestamp",
    "utc_now_iso",
]
