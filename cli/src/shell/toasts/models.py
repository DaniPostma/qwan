"""Data models for toast notifications, actions and progress."""

from __future__ import annotations

import hashlib
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Mapping, Sequence

from .severity import Severity


class ToastState(str, Enum):
    """Lifecycle state of a toast inside the manager queue."""

    PENDING = "pending"
    VISIBLE = "visible"
    DISMISSED = "dismissed"

    def __str__(self) -> str:  # pragma: no cover - trivial
        return self.value


class ToastPhase(str, Enum):
    """Visual animation phase for a toast."""

    ENTERING = "entering"
    VISIBLE = "visible"
    EXITING = "exiting"
    DONE = "done"

    def __str__(self) -> str:  # pragma: no cover - trivial
        return self.value


def new_toast_id() -> str:
    """Return a short, collision-resistant identifier for a toast."""

    return uuid.uuid4().hex[:12]


def derive_dedup_key(severity: Severity, title: str, message: str = "") -> str:
    """Derive a stable content key used when no explicit key is supplied."""

    raw = f"{severity.value}\x1f{title.strip()}\x1f{message.strip()}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


@dataclass
class ToastAction:
    """An inline action button attached to a toast.

    ``callback`` is optional; when present it may accept ``(toast, action)``,
    ``(toast,)`` or no arguments.  See ``ToastManager.trigger_action``.
    The callback is not serialised into the history store, but the action
    descriptor (id, label, shortcut, flags) is.
    """

    id: str
    label: str
    callback: Callable[..., Any] | None = None
    closes: bool = True
    primary: bool = False
    disabled: bool = False
    shortcut: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.id or not isinstance(self.id, str):
            raise ValueError("ToastAction.id must be a non-empty string")
        if not self.label or not isinstance(self.label, str):
            raise ValueError("ToastAction.label must be a non-empty string")
        if self.shortcut is not None:
            self.shortcut = str(self.shortcut)

    def descriptor(self) -> dict[str, Any]:
        """Serialisable description (without callback) for history records."""

        return {
            "id": self.id,
            "label": self.label,
            "closes": self.closes,
            "primary": self.primary,
            "disabled": self.disabled,
            "shortcut": self.shortcut,
            "metadata": self.metadata,
        }


@dataclass
class ToastProgress:
    """Progress state attached to a toast.

    ``value`` is a completion fraction in ``[0.0, 1.0]`` or ``None`` for
    indeterminate work.
    """

    value: float | None = 0.0
    label: str = ""

    def __post_init__(self) -> None:
        if self.value is not None:
            self.value = clamp_progress(self.value)

    @property
    def indeterminate(self) -> bool:
        return self.value is None

    @property
    def percent(self) -> int | None:
        if self.value is None:
            return None
        return int(round(self.value * 100))

    @property
    def complete(self) -> bool:
        return self.value is not None and self.value >= 1.0

    def set_value(self, value: float | None) -> None:
        self.value = None if value is None else clamp_progress(value)

    def copy(self) -> "ToastProgress":
        return ToastProgress(value=self.value, label=self.label)


def clamp_progress(value: float) -> float:
    try:
        numeric = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"progress value must be numeric, got {value!r}") from exc
    if numeric != numeric:  # NaN
        raise ValueError("progress value must not be NaN")
    if numeric < 0.0:
        return 0.0
    if numeric > 1.0:
        return 1.0
    return numeric


@dataclass
class Toast:
    """A single notification.

    Timers are managed cooperatively by ``ToastManager``; ``remaining`` is the
    seconds left before auto-dismiss (``None`` means the toast is sticky).
    ``pause_reasons`` is a set so hover and action callbacks can pause
    independently without clobbering each other.
    """

    title: str
    severity: Severity = Severity.INFO
    message: str = ""
    id: str = field(default_factory=new_toast_id)
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    timeout: float | None = None
    persistent: bool = False
    dedup_key: str | None = None
    source: str | None = None
    actions: list[ToastAction] = field(default_factory=list)
    progress: ToastProgress | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    state: ToastState = ToastState.PENDING
    sequence: int = 0
    count: int = 1
    remaining: float | None = None
    pause_reasons: set[str] = field(default_factory=set)
    dismiss_reason: str | None = None
    lifecycle: str = "active"

    def __post_init__(self) -> None:
        self.severity = Severity.coerce(self.severity)
        if not isinstance(self.title, str):
            self.title = str(self.title)
        if self.message is None:
            self.message = ""
        elif not isinstance(self.message, str):
            self.message = str(self.message)
        if not self.title and not self.message:
            raise ValueError("a toast requires a title or message")
        if self.timeout is not None:
            timeout = float(self.timeout)
            if timeout < 0.0:
                raise ValueError("toast timeout must be >= 0 or None")
            self.timeout = timeout
        if self.persistent:
            self.persistent = True
            # Persistent notifications must survive restarts and never
            # auto-dismiss, so an explicit timeout is ignored.
            self.timeout = None
        if self.remaining is None:
            self.remaining = self.timeout
        if self.actions:
            self.actions = list(self.actions)
            seen: set[str] = set()
            for action in self.actions:
                if not isinstance(action, ToastAction):
                    raise TypeError("actions must be ToastAction instances")
                if action.id in seen:
                    raise ValueError(f"duplicate action id: {action.id!r}")
                seen.add(action.id)
        else:
            self.actions = []
        if self.progress is not None and not isinstance(
            self.progress, ToastProgress
        ):
            raise TypeError("progress must be a ToastProgress instance")
        if self.metadata:
            self.metadata = dict(self.metadata)
        else:
            self.metadata = {}
        if self.remaining is None:
            self.remaining = self.timeout

    @property
    def paused(self) -> bool:
        return bool(self.pause_reasons)

    @property
    def is_active(self) -> bool:
        return self.state in (ToastState.PENDING, ToastState.VISIBLE)

    @property
    def is_sticky(self) -> bool:
        return self.timeout is None

    @property
    def has_progress(self) -> bool:
        return self.progress is not None

    @property
    def has_actions(self) -> bool:
        return bool(self.actions)

    def pause(self, reason: str = "hover") -> bool:
        """Add a pause reason; returns True if this newly paused the toast."""

        was_paused = self.paused
        self.pause_reasons.add(reason)
        return not was_paused

    def resume(self, reason: str = "hover") -> bool:
        """Remove a pause reason; returns True if the toast became unpaused."""

        if reason not in self.pause_reasons:
            return False
        self.pause_reasons.discard(reason)
        return not self.paused

    def touch(self, wall_time: float | None = None) -> None:
        self.updated_at = time.time() if wall_time is None else wall_time

    def reset_timer(self) -> None:
        """Reset the auto-dismiss countdown to the configured timeout."""

        if self.persistent or self.timeout is None:
            self.remaining = None
        else:
            self.remaining = self.timeout

    def get_action(self, action_id: str) -> ToastAction | None:
        for action in self.actions:
            if action.id == action_id:
                return action
        return None

    def bind_action(
        self,
        action_id: str,
        callback: Callable[..., Any] | None,
        *,
        closes: bool | None = None,
    ) -> bool:
        """Attach or replace a callback on an existing action."""

        action = self.get_action(action_id)
        if action is None:
            return False
        action.callback = callback
        if closes is not None:
            action.closes = closes
        return True

    def to_progress(self) -> ToastProgress | None:
        return self.progress


def coerce_actions(
    actions: Sequence[ToastAction] | Sequence[Mapping[str, Any]] | None,
) -> list[ToastAction]:
    """Normalise a user supplied action list into ``ToastAction`` objects."""

    if not actions:
        return []
    result: list[ToastAction] = []
    for item in actions:
        if isinstance(item, ToastAction):
            result.append(item)
        elif isinstance(item, Mapping):
            data = dict(item)
            callback = data.pop("callback", None)
            result.append(ToastAction(callback=callback, **data))
        else:
            raise TypeError(
                "actions must contain ToastAction instances or mappings"
            )
    return result


__all__ = [
    "Toast",
    "ToastAction",
    "ToastProgress",
    "ToastState",
    "ToastPhase",
    "clamp_progress",
    "coerce_actions",
    "derive_dedup_key",
    "new_toast_id",
]
