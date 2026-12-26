"""Opt-in sound hooks for Studio notifications.

Sound is **off by default**.  Enabling it requires either an explicit
``SoundPolicy(enabled=True)`` or the environment variable
``QWAN_STUDIO_SOUND=1`` (also ``true``/``on``/``yes``/``bell``/``hooks``).
``QWAN_STUDIO_SOUND=errors`` enables only error/action cues, and ``off``/``0``
disables it even if hooks are registered.

The module never imports an audio library and never launches a process.  It
exposes two local mechanisms:

* registered Python hooks, called in order with ``(event, toast)`` and fully
  error-contained; and
* an optional terminal bell byte ``"\\a"`` written to a caller-supplied stream
  (or stderr) when a bell is enabled.

All timing uses an injectable monotonic clock so the same policy works in
headless snapshots and tests without sleeping.
"""

from __future__ import annotations

import os
import sys
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Mapping, Optional, TextIO

TRUE_VALUES = frozenset({"1", "true", "yes", "on", "enable", "enabled"})
FALSE_VALUES = frozenset({"0", "false", "no", "off", "disable", "disabled"})
BELL_VALUES = frozenset({"bell", "all"})


class SoundEvent(str, Enum):
    """Semantic cue emitted by the notification system."""

    INFO = "info"
    SUCCESS = "success"
    WARNING = "warning"
    ERROR = "error"
    ACTION = "action"
    DISMISS = "dismiss"
    CLEAR = "clear"
    CENTER_OPEN = "center.open"
    CENTER_CLOSE = "center.close"

    @classmethod
    def for_severity(cls, severity: Any) -> "SoundEvent":
        value = getattr(severity, "value", severity)
        text = str(value or "").lower()
        return {
            "success": cls.SUCCESS,
            "warning": cls.WARNING,
            "warn": cls.WARNING,
            "error": cls.ERROR,
            "danger": cls.ERROR,
            "info": cls.INFO,
            "neutral": cls.INFO,
        }.get(text, cls.INFO)


SoundHook = Callable[[SoundEvent, Any], None]


@dataclass(frozen=True)
class SoundPolicy:
    """Declarative opt-in sound policy.

    ``backend`` is ``"bell"`` (terminal bell only), ``"hooks"`` (registered
    hooks only), or ``"none"`` (policy enabled but silent; useful with a custom
    ``ring`` callback).
    """

    enabled: bool = False
    backend: str = "bell"
    include_info: bool = True
    include_success: bool = True
    include_warning: bool = True
    include_error: bool = True
    include_actions: bool = True
    errors_only: bool = False
    min_interval_ms: int = 120

    def __post_init__(self) -> None:
        backend = str(self.backend or "bell").strip().lower()
        if backend not in ("bell", "hooks", "none"):
            backend = "hooks"
        object.__setattr__(self, "backend", backend)
        object.__setattr__(self, "min_interval_ms", max(0, int(self.min_interval_ms)))

    @property
    def ring_bell(self) -> bool:
        return self.enabled and self.backend == "bell"

    def allows(self, event: SoundEvent) -> bool:
        if not self.enabled:
            return False
        if event is SoundEvent.CENTER_OPEN or event is SoundEvent.CENTER_CLOSE:
            return not self.errors_only
        if event is SoundEvent.CLEAR or event is SoundEvent.DISMISS:
            return not self.errors_only
        if event is SoundEvent.ACTION:
            return self.include_actions and not self.errors_only
        if self.errors_only:
            return event is SoundEvent.ERROR
        if event is SoundEvent.INFO:
            return self.include_info
        if event is SoundEvent.SUCCESS:
            return self.include_success
        if event is SoundEvent.WARNING:
            return self.include_warning
        if event is SoundEvent.ERROR:
            return self.include_error
        return True

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "backend": self.backend,
            "include_info": self.include_info,
            "include_success": self.include_success,
            "include_warning": self.include_warning,
            "include_error": self.include_error,
            "include_actions": self.include_actions,
            "errors_only": self.errors_only,
            "min_interval_ms": self.min_interval_ms,
        }


class SoundController:
    """Collects hooks, applies policy and throttling, and rings on opt-in."""

    def __init__(
        self,
        policy: Optional[SoundPolicy] = None,
        *,
        hooks: Optional[list[SoundHook]] = None,
        env: Optional[Mapping[str, str]] = None,
        clock: Callable[[], float] = time.monotonic,
        stream: Optional[TextIO] = None,
        ring: Optional[Callable[[], None]] = None,
    ) -> None:
        self.policy = policy or SoundPolicy()
        self._env = env
        self._clock = clock
        self._stream = stream
        self._ring = ring
        self._hooks: list[SoundHook] = []
        self._last_emit: dict[SoundEvent, float] = {}
        self.last_errors: list[str] = []
        self.emitted: list[tuple[SoundEvent, Optional[Any]]] = []
        for hook in hooks or ():
            self.register(hook)

    @classmethod
    def from_env(
        cls,
        env: Optional[Mapping[str, str]] = None,
        *,
        hooks: Optional[list[SoundHook]] = None,
        **kwargs: Any,
    ) -> "SoundController":
        source = os.environ if env is None else env
        raw = str(source.get("QWAN_STUDIO_SOUND", "")).strip().lower()
        if not raw or raw in FALSE_VALUES:
            policy = SoundPolicy(enabled=False)
        elif raw in ("errors", "error", "errors-only"):
            policy = SoundPolicy(enabled=True, errors_only=True)
        elif raw in BELL_VALUES or raw in TRUE_VALUES:
            policy = SoundPolicy(enabled=True, backend="bell")
        elif raw == "hooks":
            policy = SoundPolicy(enabled=True, backend="hooks")
        else:
            policy = SoundPolicy(enabled=False)
        return cls(policy, hooks=hooks, env=source, **kwargs)

    @property
    def enabled(self) -> bool:
        return self.policy.enabled

    @property
    def hooks(self) -> tuple[SoundHook, ...]:
        return tuple(self._hooks)

    @property
    def ring_bell(self) -> bool:
        return self.policy.ring_bell

    def register(self, hook: SoundHook) -> None:
        if hook not in self._hooks:
            self._hooks.append(hook)

    def unregister(self, hook: SoundHook) -> bool:
        try:
            self._hooks.remove(hook)
            return True
        except ValueError:
            return False

    def clear_hooks(self) -> None:
        self._hooks.clear()

    def set_enabled(self, enabled: bool) -> None:
        self.policy = SoundPolicy(
            enabled=bool(enabled),
            backend=self.policy.backend,
            include_info=self.policy.include_info,
            include_success=self.policy.include_success,
            include_warning=self.policy.include_warning,
            include_error=self.policy.include_error,
            include_actions=self.policy.include_actions,
            errors_only=self.policy.errors_only,
            min_interval_ms=self.policy.min_interval_ms,
        )

    def emit(
        self,
        event: SoundEvent,
        toast: Optional[Any] = None,
        *,
        force: bool = False,
    ) -> bool:
        """Emit a cue if enabled and allowed; returns True when acted on."""

        if not self.policy.allows(event):
            return False
        now = self._clock()
        if not force and self.policy.min_interval_ms > 0:
            previous = self._last_emit.get(event)
            if previous is not None and (now - previous) * 1000.0 < self.policy.min_interval_ms:
                return False
        self._last_emit[event] = now
        self.last_errors = []
        acted = False
        for hook in list(self._hooks):
            try:
                hook(event, toast)
                acted = True
            except Exception as exc:  # hooks are best-effort, never break UI
                self.last_errors.append(f"{type(exc).__name__}: {exc}")
        if self._ring is not None and event in (
            SoundEvent.INFO,
            SoundEvent.SUCCESS,
            SoundEvent.WARNING,
            SoundEvent.ERROR,
            SoundEvent.ACTION,
        ):
            try:
                self._ring()
                acted = True
            except Exception as exc:
                self.last_errors.append(f"ring: {type(exc).__name__}: {exc}")
        elif self.policy.ring_bell and event in (
            SoundEvent.INFO,
            SoundEvent.SUCCESS,
            SoundEvent.WARNING,
            SoundEvent.ERROR,
            SoundEvent.ACTION,
        ):
            if self._write_bell():
                acted = True
        if acted:
            self.emitted.append((event, toast))
            if len(self.emitted) > 64:
                del self.emitted[:-64]
        return acted

    def notify(self, severity: Any, toast: Optional[Any] = None) -> bool:
        return self.emit(SoundEvent.for_severity(severity), toast)

    def action(self, toast: Optional[Any] = None) -> bool:
        return self.emit(SoundEvent.ACTION, toast)

    def dismiss(self, toast: Optional[Any] = None) -> bool:
        return self.emit(SoundEvent.DISMISS, toast)

    def clear(self, toast: Optional[Any] = None) -> bool:
        return self.emit(SoundEvent.CLEAR, toast)

    def center_opened(self) -> bool:
        return self.emit(SoundEvent.CENTER_OPEN, None)

    def center_closed(self) -> bool:
        return self.emit(SoundEvent.CENTER_CLOSE, None)

    def _write_bell(self) -> bool:
        stream = self._stream
        if stream is None:
            stream = sys.stderr
        try:
            stream.write("\a")
            flush = getattr(stream, "flush", None)
            if callable(flush):
                flush()
            return True
        except Exception as exc:
            self.last_errors.append(f"bell: {type(exc).__name__}: {exc}")
            return False


__all__ = [
    "SoundController",
    "SoundEvent",
    "SoundHook",
    "SoundPolicy",
]
