"""Configuration for the shell toast system."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Mapping

from .severity import Severity


class OverflowPolicy(str, Enum):
    """Behaviour when visible or pending toast limits are reached."""

    QUEUE = "queue"
    DROP_OLDEST = "drop_oldest"
    DROP_NEWEST = "drop_newest"
    DROP_LOWEST_PRIORITY = "drop_lowest_priority"

    def __str__(self) -> str:  # pragma: no cover - trivial
        return self.value


class DedupPolicy(str, Enum):
    """Behaviour when a duplicate notification is detected."""

    REFRESH = "refresh"
    IGNORE = "ignore"
    REPLACE = "replace"

    def __str__(self) -> str:  # pragma: no cover - trivial
        return self.value


def default_timeouts() -> dict[Severity, float | None]:
    """Default auto-dismiss timeouts per severity (seconds).

    Errors are sticky by default so users do not miss failures; callers can
    override via ``timeout=``, ``persistent=True`` or this mapping.
    """

    return {
        Severity.DEBUG: 3.0,
        Severity.INFO: 5.0,
        Severity.SUCCESS: 4.0,
        Severity.WARN: 8.0,
        Severity.ERROR: None,
    }


@dataclass
class ToastConfig:
    """Runtime configuration for :class:`ToastManager`.

    ``max_visible`` caps simultaneously displayed toasts.  An optional
    ``max_visible_per_severity`` mapping applies tighter per-level caps.
    ``max_pending`` bounds the waiting queue.  History caps are split between
    regular records (``max_history``) and persistent notifications
    (``max_persistent_history``) so critical notices are not evicted by noisy
    debug/info traffic.
    """

    max_visible: int = 4
    max_visible_per_severity: dict[Severity, int] | None = None
    max_pending: int = 32
    max_history: int = 200
    max_persistent_history: int = 100
    overflow_policy: OverflowPolicy | str = OverflowPolicy.QUEUE
    dedup: bool = True
    dedup_policy: DedupPolicy | str = DedupPolicy.REFRESH
    dedup_window: float = 3.0
    dedup_refresh_timeout: bool = True
    default_timeouts: dict[Severity, float | None] = field(
        default_factory=default_timeouts
    )
    persistent_severities: frozenset[Severity] = field(default_factory=frozenset)
    pause_on_hover: bool = True
    pause_on_action: bool = True
    animation_enabled: bool = True
    reduced_motion: bool | None = None
    motion_enter_duration: float = 0.14
    motion_exit_duration: float = 0.10
    progress_complete_timeout: float | None = 3.0
    auto_restore_persistent: bool = False
    history_path: str | Path | None = None
    persist_history: bool = True
    tick_interval: float = 0.1

    def __post_init__(self) -> None:
        self.overflow_policy = _coerce_enum(
            OverflowPolicy, self.overflow_policy, "overflow_policy"
        )
        self.dedup_policy = _coerce_enum(
            DedupPolicy, self.dedup_policy, "dedup_policy"
        )
        if not isinstance(self.max_visible, int) or self.max_visible < 1:
            raise ValueError("max_visible must be an integer >= 1")
        if not isinstance(self.max_pending, int) or self.max_pending < 0:
            raise ValueError("max_pending must be an integer >= 0")
        if not isinstance(self.max_history, int) or self.max_history < 0:
            raise ValueError("max_history must be an integer >= 0")
        if (
            not isinstance(self.max_persistent_history, int)
            or self.max_persistent_history < 0
        ):
            raise ValueError("max_persistent_history must be an integer >= 0")
        if self.dedup_window < 0:
            raise ValueError("dedup_window must be >= 0")
        if self.motion_enter_duration < 0 or self.motion_exit_duration < 0:
            raise ValueError("motion durations must be >= 0")
        if self.tick_interval <= 0:
            raise ValueError("tick_interval must be > 0")
        if self.progress_complete_timeout is not None:
            if self.progress_complete_timeout < 0:
                raise ValueError("progress_complete_timeout must be >= 0")

        normalised: dict[Severity, float | None] = {}
        for key, value in dict(self.default_timeouts).items():
            severity = Severity.coerce(key)
            if value is not None:
                value = float(value)
                if value < 0:
                    raise ValueError(
                        f"timeout for {severity.value} must be >= 0 or None"
                    )
            normalised[severity] = value
        self.default_timeouts = normalised

        self.persistent_severities = frozenset(
            Severity.coerce(item) for item in self.persistent_severities
        )

        if self.max_visible_per_severity is not None:
            per_sev: dict[Severity, int] = {}
            for key, value in dict(self.max_visible_per_severity).items():
                severity = Severity.coerce(key)
                if not isinstance(value, int) or value < 0:
                    raise ValueError(
                        "max_visible_per_severity values must be integers >= 0"
                    )
                per_sev[severity] = value
            self.max_visible_per_severity = per_sev

        if self.history_path is not None:
            self.history_path = Path(self.history_path)

    def timeout_for(
        self,
        severity: Severity | str,
        *,
        persistent: bool = False,
    ) -> float | None:
        """Resolve the default timeout for a severity."""

        level = Severity.coerce(severity)
        if persistent or level in self.persistent_severities:
            return None
        return self.default_timeouts.get(level)

    def is_persistent_severity(self, severity: Severity | str) -> bool:
        return Severity.coerce(severity) in self.persistent_severities

    def replace(self, **changes: Any) -> "ToastConfig":
        """Return a copy with the provided fields replaced."""

        data: dict[str, Any] = {
            "max_visible": self.max_visible,
            "max_visible_per_severity": (
                None
                if self.max_visible_per_severity is None
                else dict(self.max_visible_per_severity)
            ),
            "max_pending": self.max_pending,
            "max_history": self.max_history,
            "max_persistent_history": self.max_persistent_history,
            "overflow_policy": self.overflow_policy,
            "dedup": self.dedup,
            "dedup_policy": self.dedup_policy,
            "dedup_window": self.dedup_window,
            "dedup_refresh_timeout": self.dedup_refresh_timeout,
            "default_timeouts": dict(self.default_timeouts),
            "persistent_severities": self.persistent_severities,
            "pause_on_hover": self.pause_on_hover,
            "pause_on_action": self.pause_on_action,
            "animation_enabled": self.animation_enabled,
            "reduced_motion": self.reduced_motion,
            "motion_enter_duration": self.motion_enter_duration,
            "motion_exit_duration": self.motion_exit_duration,
            "progress_complete_timeout": self.progress_complete_timeout,
            "auto_restore_persistent": self.auto_restore_persistent,
            "history_path": self.history_path,
            "persist_history": self.persist_history,
            "tick_interval": self.tick_interval,
        }
        data.update(changes)
        return ToastConfig(**data)


def _coerce_enum(enum_cls: type, value: Any, field_name: str) -> Any:
    if isinstance(value, enum_cls):
        return value
    if isinstance(value, str):
        try:
            return enum_cls(value.strip().lower())
        except ValueError as exc:
            allowed = ", ".join(item.value for item in enum_cls)
            raise ValueError(
                f"unknown {field_name} {value!r}; expected one of: {allowed}"
            ) from exc
    raise ValueError(f"unsupported {field_name} value: {value!r}")


__all__ = [
    "DedupPolicy",
    "OverflowPolicy",
    "ToastConfig",
    "default_timeouts",
]
