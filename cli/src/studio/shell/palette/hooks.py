"""Convenience execution hooks built on :class:`HookRegistry`.

Hooks observe the full palette lifecycle (before execute, veto, confirmation
required, argument prompt, after execute, error) and are stored in memory for
local diagnostics.  No network or persistence is involved.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Mapping, Optional

from .dispatch import HookEvent, HookRegistry
from .history import utc_now


@dataclass(frozen=True)
class AuditEntry:
    timestamp: str
    hook: str
    command_id: str
    title: str
    ok: Optional[bool]
    detail: str = ""
    values: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "timestamp": self.timestamp,
            "hook": self.hook,
            "command_id": self.command_id,
            "title": self.title,
            "ok": self.ok,
            "detail": self.detail,
            "values": dict(self.values),
        }


@dataclass
class AuditLog:
    """Bounded in-memory hook/execution audit trail."""

    entries: list[AuditEntry] = field(default_factory=list)
    limit: int = 200
    listeners: list[Callable[[AuditEntry], None]] = field(default_factory=list)

    def append(self, entry: AuditEntry) -> None:
        self.entries.append(entry)
        del self.entries[: max(0, len(self.entries) - max(1, int(self.limit)))]
        for listener in list(self.listeners):
            try:
                listener(entry)
            except Exception:
                pass

    def recent(self, limit: int = 20) -> list[AuditEntry]:
        return list(self.entries[-max(1, int(limit)):])

    def clear(self) -> None:
        self.entries.clear()

    def to_dicts(self) -> list[dict[str, Any]]:
        return [entry.to_dict() for entry in self.entries]


def _detail(event: HookEvent) -> str:
    if event.error is not None:
        return f"{type(event.error).__name__}: {event.error}"
    if event.result is not None:
        if event.result.error:
            code = event.result.error_code or ""
            return f"{code}: {event.result.error}" if code else event.result.error
        return event.result.status
    return ""


def audit_entry_from_event(event: HookEvent) -> AuditEntry:
    return AuditEntry(
        timestamp=utc_now(),
        hook=event.hook,
        command_id=event.command_id,
        title=event.title,
        ok=event.result.ok if event.result is not None else None,
        detail=_detail(event),
        values=dict(event.values),
    )


def audit_callback(log: AuditLog) -> Callable[[HookEvent], None]:
    def _hook(event: HookEvent) -> None:
        log.append(audit_entry_from_event(event))

    return _hook


def install_audit_hooks(
    target: Any,
    *,
    audit: Optional[AuditLog] = None,
    hook_types: Iterable[str] = (
        "before_execute",
        "after_execute",
        "on_error",
        "on_veto",
        "on_confirm_required",
        "on_argument_required",
        "on_execute",
    ),
) -> AuditLog:
    """Attach an audit callback to every lifecycle hook on a dispatcher/controller."""

    log = audit or AuditLog()
    hooks = _hooks_for(target)
    callback = audit_callback(log)
    for hook_type in hook_types:
        hooks.register(hook_type, callback)
    return log


def install_veto_hook(
    target: Any,
    predicate: Callable[[HookEvent], Optional[str] | bool],
) -> Callable[[HookEvent], Any]:
    """Register a veto predicate; returning a string or False blocks execution."""

    hooks = _hooks_for(target)

    def _hook(event: HookEvent) -> Optional[str] | bool:
        return predicate(event)

    hooks.register("before_execute", _hook)
    return _hook


def install_confirmation_gate(
    target: Any,
    guard: Callable[[HookEvent], bool],
    reason: str = "confirmation gate blocked execution",
) -> Callable[[HookEvent], Optional[str]]:
    """Block destructive commands when a host-level guard is not satisfied."""

    hooks = _hooks_for(target)

    def _hook(event: HookEvent) -> Optional[str]:
        if event.command is not None and event.command.destructive:
            if not guard(event):
                return reason
        return None

    hooks.register("before_execute", _hook)
    return _hook


def install_error_notifier(
    target: Any,
    notifier: Callable[[HookEvent], None],
) -> Callable[[HookEvent], None]:
    """Forward error hook events to a custom local notifier/sink."""

    hooks = _hooks_for(target)

    def _hook(event: HookEvent) -> None:
        notifier(event)

    hooks.register("on_error", _hook)
    return _hook


def hook_history_summary(log: AuditLog, limit: int = 8) -> str:
    """Plain-text audit summary for help/diagnostics views."""

    lines: list[str] = []
    for entry in log.recent(limit):
        outcome = "ok" if entry.ok else ("blocked" if entry.ok is None else "failed")
        detail = f" — {entry.detail}" if entry.detail else ""
        lines.append(f"{entry.timestamp} {entry.hook} {entry.command_id} [{outcome}]{detail}")
    return "\n".join(lines)


def _hooks_for(target: Any) -> HookRegistry:
    if isinstance(target, HookRegistry):
        return target
    hooks = getattr(target, "hooks", None)
    if isinstance(hooks, HookRegistry):
        return hooks
    registry = getattr(target, "hooks", None)
    if registry is not None and hasattr(registry, "register"):
        return registry
    raise TypeError("target must expose a HookRegistry (dispatcher/controller)")


__all__ = [
    "AuditEntry",
    "AuditLog",
    "audit_callback",
    "audit_entry_from_event",
    "hook_history_summary",
    "install_audit_hooks",
    "install_confirmation_gate",
    "install_error_notifier",
    "install_veto_hook",
]
