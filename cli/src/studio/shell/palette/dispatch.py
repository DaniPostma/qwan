"""Execution pipeline for palette commands: hooks, safety, and invocation."""

from __future__ import annotations

import inspect
import traceback
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Optional, Sequence

from .arguments import (
    build_argument_prompt,
    build_confirmation,
    parse_inline_arguments,
    submit_prompt,
    validate_arguments,
)
from .models import (
    ARGUMENT_ERROR,
    ArgumentPrompt,
    ConfirmationRequest,
    ExecutionResult,
    PaletteEntry,
    PaletteCommand,
)

HOOK_TYPES = (
    "before_execute",
    "after_execute",
    "on_error",
    "on_veto",
    "on_confirm_required",
    "on_argument_required",
    "on_execute",
)

E_DISABLED = "E_COMMAND_DISABLED"
E_VETO = "E_COMMAND_VETOED"
E_NOT_FOUND = "E_COMMAND_NOT_FOUND"
E_CONFIRM_REQUIRED = "E_CONFIRM_REQUIRED"
E_FAILED = "E_COMMAND_FAILED"


@dataclass
class HookEvent:
    hook: str
    command_id: str
    title: str = ""
    entry: Optional[PaletteEntry] = None
    command: Optional[PaletteCommand] = None
    values: dict[str, Any] = field(default_factory=dict)
    context: Any = None
    result: Optional[ExecutionResult] = None
    error: Optional[BaseException] = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "hook": self.hook,
            "command_id": self.command_id,
            "title": self.title,
            "values": dict(self.values),
            "ok": self.result.ok if self.result is not None else None,
            "error": str(self.error) if self.error is not None else "",
        }


class HookRegistry:
    """Ordered execution hooks with veto support."""

    def __init__(self) -> None:
        self._hooks: dict[str, list[Callable[[HookEvent], Any]]] = {
            name: [] for name in HOOK_TYPES
        }

    def register(self, hook_type: str, callback: Callable[[HookEvent], Any]) -> None:
        if hook_type not in self._hooks:
            raise ValueError(f"unknown hook type: {hook_type!r}")
        if not callable(callback):
            raise TypeError("hook callback must be callable")
        self._hooks[hook_type].append(callback)

    def unregister(self, hook_type: str, callback: Callable[[HookEvent], Any]) -> bool:
        bucket = self._hooks.get(hook_type)
        if bucket is None or callback not in bucket:
            return False
        bucket.remove(callback)
        return True

    def clear(self, hook_type: Optional[str] = None) -> None:
        if hook_type is None:
            for bucket in self._hooks.values():
                bucket.clear()
        elif hook_type in self._hooks:
            self._hooks[hook_type].clear()

    def hooks(self, hook_type: str) -> tuple[Callable[[HookEvent], Any], ...]:
        return tuple(self._hooks.get(hook_type, ()))

    def count(self, hook_type: str) -> int:
        return len(self._hooks.get(hook_type, ()))

    def emit(self, event: HookEvent) -> list[Any]:
        results: list[Any] = []
        for callback in list(self._hooks.get(event.hook, ())):
            try:
                results.append(callback(event))
            except Exception as exc:  # hooks must never break palette dispatch
                results.append(exc)
        return results


@dataclass
class PendingExecution:
    command: PaletteCommand
    entry: Optional[PaletteEntry]
    values: dict[str, Any]


def _call_callback(
    callback: Callable[..., Any],
    context: Any,
    values: Mapping[str, Any],
) -> Any:
    try:
        signature = inspect.signature(callback)
    except (TypeError, ValueError):
        signature = None
    if signature is None:
        return callback()
    positional = [
        p
        for p in signature.parameters.values()
        if p.kind
        in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    ]
    has_varargs = any(
        p.kind == inspect.Parameter.VAR_POSITIONAL
        for p in signature.parameters.values()
    )
    if has_varargs or len(positional) >= 2:
        return callback(context, dict(values))
    if len(positional) == 1:
        return callback(context)
    return callback()


def _error_tone() -> Any:
    try:
        from ..models import Tone  # type: ignore

        return Tone.ERROR
    except Exception:
        return "error"


def report_error(context: Any, code: str, title: str, detail: str) -> None:
    """Surface a sticky error toast/status without crashing the app."""

    notify = getattr(context, "notify", None)
    if callable(notify):
        try:
            notify(f"{title} ({code})", detail, tone=_error_tone(), sticky=True)
            return
        except TypeError:
            try:
                notify(f"{title} ({code})", detail, tone=_error_tone())
                return
            except Exception:
                pass
        except Exception:
            pass
    set_status = getattr(context, "set_status", None)
    if callable(set_status):
        try:
            set_status(message=f"{title} ({code}): {detail}")
        except Exception:
            pass
    extra = getattr(context, "extra", None)
    if isinstance(extra, dict):
        log = extra.setdefault("palette_error_log", [])
        if isinstance(log, list):
            log.append({"code": code, "title": title, "detail": detail})


class PaletteDispatcher:
    """Executes palette commands with preview, confirmation, and prompts."""

    def __init__(
        self,
        context: Any,
        *,
        history: Any = None,
        hooks: Optional[HookRegistry] = None,
    ) -> None:
        self.context = context
        self.history = history
        self.hooks = hooks or HookRegistry()
        self.pending: Optional[PendingExecution] = None
        self.pending_confirmation: Optional[ConfirmationRequest] = None
        self.pending_prompt: Optional[ArgumentPrompt] = None

    # -- public API --------------------------------------------------------

    def request(
        self,
        entry: Optional[PaletteEntry],
        *,
        command: Optional[PaletteCommand] = None,
        values: Optional[Mapping[str, Any]] = None,
        inline_tail: str = "",
        confirmed: bool = False,
    ) -> ExecutionResult:
        if entry is None and command is None:
            return ExecutionResult(
                ok=False,
                error="No command selected",
                error_code=E_NOT_FOUND,
            )
        if command is None and entry is not None:
            command = entry.command
        if command is None and entry is not None:
            # Shell/legacy adapter entries still flow through hooks and safety.
            command = PaletteCommand(
                id=entry.id,
                title=entry.title,
                group=entry.group,
                description=entry.subtitle,
                keys=entry.keys,
                keywords=entry.keywords,
                aliases=entry.aliases,
                enabled=entry.enabled,
                disabled_reason=entry.disabled_reason,
                route=entry.route,
                destructive=entry.dangerous or entry.destructive,
                confirm=(
                    f"Run {entry.title}? This action changes local project state."
                    if (entry.dangerous or entry.destructive)
                    else None
                ),
                arguments=entry.arguments,
                execute=None,
                source=entry.source,
                plugin=entry.plugin,
                icon=entry.icon,
                cli_hint=entry.cli_hint,
            )
        command_id = command.id if command is not None else entry.id  # type: ignore[union-attr]

        if entry is not None and not entry.enabled:
            reason = entry.disabled_reason or "unavailable"
            return ExecutionResult(
                ok=False,
                command_id=entry.id,
                status="Disabled",
                error=f"{entry.title} is disabled: {reason}",
                error_code=E_DISABLED,
            )
        if command is not None and not command.enabled:
            reason = command.disabled_reason or "unavailable"
            return ExecutionResult(
                ok=False,
                command_id=command.id,
                status="Disabled",
                error=f"{command.title} is disabled: {reason}",
                error_code=E_DISABLED,
            )

        resolved_values: dict[str, Any] = dict(values or {})
        if command is not None and command.arguments:
            if inline_tail:
                inline_values = parse_inline_arguments(command, inline_tail)
                for key, value in inline_values.items():
                    resolved_values.setdefault(key, value)
            required_fields = [arg for arg in command.arguments if arg.required]
            if values is None and not inline_tail and required_fields:
                prompt = build_argument_prompt(
                    command, history=self.history, previous=None
                )
                self.pending_prompt = prompt
                self.pending = PendingExecution(command, entry, {})
                self._emit("on_argument_required", command, entry, prompt.values, context=self.context)
                return ExecutionResult(
                    ok=False,
                    command_id=command.id,
                    status="Arguments required",
                    needs_arguments=prompt,
                )
            clean, errors = validate_arguments(command, resolved_values)
            if errors:
                prompt = build_argument_prompt(
                    command,
                    prefill=resolved_values,
                    history=self.history,
                )
                prompt.error = errors[0]
                self.pending_prompt = prompt
                self.pending = PendingExecution(command, entry, resolved_values)
                self._emit("on_argument_required", command, entry, resolved_values, context=self.context)
                return ExecutionResult(
                    ok=False,
                    command_id=command.id,
                    status="Arguments invalid",
                    error=errors[0],
                    error_code=ARGUMENT_ERROR,
                    needs_arguments=prompt,
                )
            resolved_values = clean
        elif command is None and entry is not None and inline_tail:
            resolved_values.setdefault("input", inline_tail.strip())

        if command is not None and not confirmed:
            before_event = self._emit(
                "before_execute", command, entry, resolved_values, context=self.context
            )
            for result in before_event:
                if isinstance(result, ExecutionResult):
                    return result
                if result is False or isinstance(result, str):
                    detail = result if isinstance(result, str) and result else f"{command.title} was blocked"
                    veto = ExecutionResult(
                        ok=False,
                        command_id=command.id,
                        status="Blocked",
                        error=detail,
                        error_code=E_VETO,
                    )
                    self._emit("on_veto", command, entry, resolved_values, result=veto, context=self.context)
                    return veto
            if command.destructive:
                confirmation = build_confirmation(command, resolved_values)
                self.pending_confirmation = confirmation
                self.pending = PendingExecution(command, entry, resolved_values)
                self._emit(
                    "on_confirm_required",
                    command,
                    entry,
                    resolved_values,
                    context=self.context,
                )
                return ExecutionResult(
                    ok=False,
                    command_id=command.id,
                    status="Confirmation required",
                    needs_confirmation=confirmation,
                    error_code=E_CONFIRM_REQUIRED,
                )

        return self._execute(entry, command, resolved_values, confirmed=confirmed)

    def confirm(self, accepted: bool) -> ExecutionResult:
        """Resolve the pending destructive confirmation."""

        request = self.pending_confirmation
        pending = self.pending
        self.pending_confirmation = None
        if request is None or pending is None:
            return ExecutionResult(ok=False, error="No confirmation pending", error_code=E_NOT_FOUND)
        if not accepted:
            self.pending = None
            self._emit("after_execute", pending.command, pending.entry, pending.values,
                       result=ExecutionResult(ok=False, command_id=pending.command.id, status="Cancelled"),
                       context=self.context)
            return ExecutionResult(
                ok=False,
                command_id=pending.command.id,
                status="Cancelled",
                error="Cancelled",
            )
        self.pending = None
        return self._execute(pending.entry, pending.command, pending.values, confirmed=True)

    def submit_arguments(
        self,
        values: Optional[Mapping[str, Any]] = None,
    ) -> ExecutionResult:
        """Submit an inline argument prompt and continue execution."""

        prompt = self.pending_prompt
        pending = self.pending
        if prompt is None or pending is None:
            return ExecutionResult(ok=False, error="No argument prompt pending", error_code=E_NOT_FOUND)
        command = pending.command
        clean, errors = submit_prompt(command, prompt, values)
        if errors:
            return ExecutionResult(
                ok=False,
                command_id=command.id,
                status="Arguments invalid",
                error=errors[0],
                error_code=ARGUMENT_ERROR,
                needs_arguments=prompt,
            )
        self.pending_prompt = None
        self.pending = None
        if self.history is not None:
            for name, value in clean.items():
                try:
                    self.history.remember_argument(command.id, name, value)
                except Exception:
                    pass
        return self.request(
            pending.entry,
            command=command,
            values=clean,
            confirmed=False,
        )

    def cancel(self) -> None:
        self.pending = None
        self.pending_prompt = None
        self.pending_confirmation = None

    # -- internals ---------------------------------------------------------

    def _execute(
        self,
        entry: Optional[PaletteEntry],
        command: Optional[PaletteCommand],
        values: dict[str, Any],
        *,
        confirmed: bool = False,
    ) -> ExecutionResult:
        command_id = command.id if command is not None else (entry.id if entry is not None else "")
        title = command.title if command is not None else (entry.title if entry is not None else command_id)
        self._emit("on_execute", command, entry, values, context=self.context)
        try:
            if command is not None and callable(command.execute):
                value = _call_callback(command.execute, self.context, values)
            elif entry is not None:
                value = self._invoke_entry(entry, values)
            else:
                raise RuntimeError(f"command {command_id} has no execution target")
        except Exception as exc:
            detail = f"{type(exc).__name__}: {exc}"
            extra = getattr(self.context, "extra", None)
            if isinstance(extra, dict):
                extra.setdefault("palette_error_log", []).append(
                    {
                        "code": E_FAILED,
                        "command_id": command_id,
                        "detail": detail,
                        "traceback": traceback.format_exc(limit=6),
                    }
                )
            result = ExecutionResult(
                ok=False,
                command_id=command_id,
                status="Failed",
                error=f"{title} failed: {exc}",
                error_code=E_FAILED,
            )
            report_error(self.context, E_FAILED, f"{title} failed", str(exc))
            self._emit("on_error", command, entry, values, result=result, error=exc, context=self.context)
            return result

        if self.history is not None:
            try:
                self.history.record(command_id, title=title, arguments=values)
            except Exception:
                pass
        result = ExecutionResult(
            ok=True,
            command_id=command_id,
            status=f"Ran {title}",
            value=value,
        )
        self._emit("after_execute", command, entry, values, result=result, context=self.context)
        return result

    def _invoke_entry(self, entry: PaletteEntry, values: dict[str, Any]) -> Any:
        action = entry.action
        invoke = getattr(self.context, "invoke", None)
        context_commands = getattr(self.context, "commands", None)
        target_id = entry.id
        # Resolve legacy aliases in command mode.
        aliases = self._legacy_aliases()
        raw = str(values.get("query", "")).strip().lower()
        if raw in aliases:
            target_id = aliases[raw]
        elif raw.startswith("go "):
            navigate = getattr(self.context, "navigate", None)
            if callable(navigate):
                return navigate(raw[3:].strip())
        if callable(invoke) and context_commands is not None:
            if entry.id.startswith("view.") and context_commands.get(entry.id) is None:
                return invoke(entry.id)
            if context_commands.get(target_id) is not None:
                return invoke(target_id)
        if action is not None and callable(getattr(action, "callback", None)):
            return _call_callback(action.callback, self.context, values)
        if entry.id.startswith("view."):
            navigate = getattr(self.context, "navigate", None)
            if callable(navigate):
                return navigate(entry.id.split(".", 1)[1])
        if callable(invoke):
            return invoke(target_id)
        return None

    def _legacy_aliases(self) -> dict[str, str]:
        return {
            "q": "view.quit",
            "quit": "view.quit",
            "help": "help.open",
            "theme": "view.theme-cycle",
            "palette": "view.palette",
            "sidebar": "view.sidebar",
            "context": "view.context",
            "refresh": "view.refresh",
            "redraw": "view.redraw",
        }

    def _emit(
        self,
        hook_type: str,
        command: Optional[PaletteCommand],
        entry: Optional[PaletteEntry],
        values: Mapping[str, Any],
        *,
        result: Optional[ExecutionResult] = None,
        error: Optional[BaseException] = None,
        context: Any = None,
    ) -> list[Any]:
        command_id = command.id if command is not None else (entry.id if entry is not None else "")
        title = command.title if command is not None else (entry.title if entry is not None else "")
        event = HookEvent(
            hook=hook_type,
            command_id=command_id,
            title=title,
            entry=entry,
            command=command,
            values=dict(values),
            context=context,
            result=result,
            error=error,
        )
        return self.hooks.emit(event)


__all__ = [
    "E_CONFIRM_REQUIRED",
    "E_DISABLED",
    "E_FAILED",
    "E_NOT_FOUND",
    "E_VETO",
    "HOOK_TYPES",
    "HookEvent",
    "HookRegistry",
    "PendingExecution",
    "PaletteDispatcher",
    "report_error",
]
