"""Confirmation dialog controller.

Destructive confirmations default focus to Cancel, state consequence and
reversibility in words, and never execute while an action is already running.
The controller supports:

* idle -> busy -> success / error (inline error with retry or cancel)
* optional typed confirmation for catastrophic actions (never pre-filled)
* cancel-without-executing on Esc/Ctrl-C via the shared escape resolver
* sync with a bound :class:`~.manager.ModalManager` state/frame

Callers that execute work asynchronously use :meth:`begin`, then
:meth:`complete` or :meth:`fail`; the failed state preserves the dialog with
focusable Retry/Cancel actions.  Synchronous callers may pass ``execute`` to
:meth:`activate`/:meth:`retry`.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any, Callable, Optional

from .input import KeyResult, normalize_key
from .models import (
    DialogStatus,
    ModalButton,
    ModalOutcome,
    ModalSpec,
    ModalState,
    confirm_spec,
)


def reversibility_note(reversible: Optional[bool]) -> str:
    if reversible is True:
        return "You can undo this."
    if reversible is False:
        return "This cannot be undone."
    return ""


def combine_consequence(consequence: str, reversible: Optional[bool]) -> str:
    note = reversibility_note(reversible)
    text = str(consequence or "").strip()
    if not note:
        return text
    if not text:
        return note
    if note in text:
        return text
    return f"{text} {note}"


class ConfirmDialog:
    """State machine for destructive and non-destructive confirmations."""

    def __init__(
        self,
        title: str,
        body: str = "",
        *,
        confirm_label: str = "Confirm",
        cancel_label: str = "Cancel",
        destructive: bool = True,
        eyebrow: str = "",
        consequence: str = "",
        reversible: Optional[bool] = None,
        typed_confirmation: str = "",
        help_text: str = "",
        meta: Optional[dict[str, Any]] = None,
        allow_busy_cancel: bool = False,
        on_confirm: Optional[Callable[[], Any]] = None,
    ) -> None:
        self.confirm_label = str(confirm_label)
        self.cancel_label = str(cancel_label)
        self.destructive = bool(destructive)
        self.typed_target = str(typed_confirmation or "")
        self.allow_busy_cancel = bool(allow_busy_cancel)
        self.on_confirm = on_confirm
        self.retryable = True
        self.outcome: Optional[ModalOutcome] = None
        self.closed = False
        self.manager: Any = None
        self.state: ModalState = self._build_state(
            title,
            body,
            eyebrow=eyebrow,
            consequence=consequence,
            reversible=reversible,
            help_text=help_text,
            meta=meta,
        )

    def _build_state(
        self,
        title: str,
        body: str,
        *,
        eyebrow: str,
        consequence: str,
        reversible: Optional[bool],
        help_text: str,
        meta: Optional[dict[str, Any]],
    ) -> ModalState:
        consequence_text = combine_consequence(consequence, reversible)
        payload_meta = dict(meta or {})
        payload_meta.setdefault("allow_busy_cancel", self.allow_busy_cancel)
        if self.typed_target:
            payload_meta["typed_confirmation"] = self.typed_target
        spec = confirm_spec(
            title,
            body,
            confirm_label=self.confirm_label,
            cancel_label=self.cancel_label,
            destructive=self.destructive,
            eyebrow=eyebrow,
            meta=payload_meta,
            consequence=consequence_text,
            reversible=reversible,
            help_text=help_text,
        )
        if self.typed_target:
            reason = f'Type "{self.typed_target}" to confirm'
            buttons = (
                ModalButton(self.cancel_label, "cancel"),
                ModalButton(
                    self.confirm_label,
                    "confirm",
                    primary=not self.destructive,
                    danger=self.destructive,
                    disabled=True,
                    disabled_reason=reason,
                ),
            )
            spec = replace(
                spec,
                has_input=True,
                input_label=reason,
                input_value="",
                input_placeholder=self.typed_target,
                input_help="Type the exact phrase to enable the confirm button.",
                default_focus="cancel",
                buttons=buttons,
            )
        return ModalState(spec=spec)

    # -- binding -----------------------------------------------------------

    def attach(self, state: ModalState, manager: Any = None) -> "ConfirmDialog":
        self.state = state
        if manager is not None:
            self.manager = manager
        meta = state.spec.meta if isinstance(state.spec.meta, dict) else {}
        if meta.get("typed_confirmation") and not self.typed_target:
            self.typed_target = str(meta.get("typed_confirmation", ""))
        if meta.get("allow_busy_cancel"):
            self.allow_busy_cancel = True
        self.closed = False
        self.outcome = None
        return self

    def bind(self, manager: Any) -> "ConfirmDialog":
        """Bind to *manager* and adopt its active modal state when present."""

        self.manager = manager
        active = getattr(manager, "active", None)
        if active is not None:
            self.attach(active, manager)
        return self

    @property
    def spec(self) -> ModalSpec:
        return self.state.spec

    @property
    def is_busy(self) -> bool:
        return bool(self.state.is_busy)

    @property
    def status(self) -> DialogStatus:
        return self.state.status

    @property
    def error(self) -> str:
        return self.state.error

    @property
    def typed_ok(self) -> bool:
        if not self.typed_target:
            return True
        value = self.state.typed_value or self.state.input_value
        return value == self.typed_target

    @property
    def outcome_payload(self) -> dict[str, Any]:
        meta = self.spec.meta if isinstance(self.spec.meta, dict) else {}
        return dict(meta)

    def _refresh(self) -> None:
        refresh = getattr(self.manager, "refresh", None)
        if callable(refresh):
            refresh()

    def _rebuild_spec(self) -> None:
        state = self.state
        busy = state.is_busy
        typed_ok = self.typed_ok
        new_buttons: list[ModalButton] = []
        for button in state.spec.buttons:
            if button.value == "cancel":
                reason = "An action is running" if busy else ""
                new_buttons.append(
                    replace(
                        button,
                        disabled=busy,
                        loading=False,
                        disabled_reason=reason,
                    )
                )
            elif button.value == "confirm":
                if busy:
                    reason = "An action is running"
                elif not typed_ok:
                    reason = f'Type "{self.typed_target}" to confirm'
                else:
                    reason = ""
                new_buttons.append(
                    replace(
                        button,
                        disabled=busy or not typed_ok,
                        loading=busy,
                        disabled_reason=reason,
                    )
                )
            else:
                new_buttons.append(button)
        new_spec = replace(state.spec, buttons=tuple(new_buttons))
        state.spec = new_spec
        if state.focus and not typed_ok and state.focus == "confirm":
            state.focus = "cancel"
        state.normalize_focus()
        self._refresh()

    def refresh(self) -> None:
        """Synchronize typed value and button availability from ``state``."""

        if self.typed_target:
            self.state.typed_value = self.state.input_value
        self._rebuild_spec()

    # -- typed confirmation ------------------------------------------------

    def set_typed_value(self, value: str) -> bool:
        state = self.state
        state.typed_value = str(value)
        state.input_value = state.typed_value
        state.cursor = len(state.typed_value)
        state.input_error = ""
        self._rebuild_spec()
        return self.typed_ok

    def validate_confirm(self) -> Optional[str]:
        if self.state.is_busy:
            message = "An action is already running"
            self.state.error = message
            return message
        if not self.typed_ok:
            message = f'Type "{self.typed_target}" to confirm'
            self.state.input_error = message
            self.state.status = DialogStatus.ERROR
            self._rebuild_spec()
            return message
        self.state.input_error = ""
        if self.state.status is DialogStatus.ERROR and not self.state.is_busy:
            self.state.status = DialogStatus.IDLE
        return None

    def validate_activation(self, state: Optional[ModalState] = None, focus: str = "") -> Optional[str]:
        """Hook used by ``ModalManager.activate`` before closing."""

        target_state = state or self.state
        focus = focus or target_state.focus
        if focus != "confirm":
            return None
        if self.typed_target and not self.typed_ok:
            message = f'Type "{self.typed_target}" to confirm'
            target_state.input_error = message
            target_state.status = DialogStatus.ERROR
            self._rebuild_spec()
            return message
        return None

    # -- lifecycle ---------------------------------------------------------

    def begin(self, text: str = "") -> bool:
        if self.state.is_busy:
            return False
        error = self.validate_confirm()
        if error:
            return False
        state = self.state
        state.busy = True
        state.status = DialogStatus.BUSY
        state.error = ""
        state.error_code = ""
        state.input_error = ""
        state.loading_text = text or state.spec.busy_label
        self._rebuild_spec()
        return True

    def fail(self, message: str, code: str = "", *, retryable: bool = True) -> None:
        state = self.state
        state.busy = False
        state.status = DialogStatus.ERROR
        state.error = str(message or "Action failed")
        if code:
            state.error_code = str(code)
        state.loading_text = ""
        state.input_error = ""
        self.retryable = bool(retryable)
        self._rebuild_spec()

    def complete(self, value: str = "confirm") -> ModalOutcome:
        state = self.state
        state.busy = False
        state.status = DialogStatus.SUCCESS
        state.error = ""
        state.error_code = ""
        state.input_error = ""
        self._rebuild_spec()
        outcome = ModalOutcome(
            kind="confirm",
            action="confirm",
            value=str(value or "confirm"),
            payload=self.outcome_payload,
            status=DialogStatus.SUCCESS,
        )
        self.outcome = outcome
        self.closed = True
        manager = self.manager
        if manager is not None and getattr(manager, "active", None) is state:
            manager.finish(outcome)
        return outcome

    def cancel(self) -> Optional[ModalOutcome]:
        state = self.state
        if state.is_busy and not self.allow_busy_cancel:
            state.error = "An action is running"
            return None
        state.busy = False
        state.status = DialogStatus.CANCELLED
        outcome = ModalOutcome(
            kind="confirm",
            action="cancel",
            value="",
            payload=self.outcome_payload,
            status=DialogStatus.CANCELLED,
        )
        self.outcome = outcome
        self.closed = True
        manager = self.manager
        if manager is not None and getattr(manager, "active", None) is state:
            manager.finish(outcome)
        return outcome

    def _run_execute(self, execute: Callable[[], Any]) -> Optional[ModalOutcome]:
        try:
            value = execute()
        except Exception as exc:  # noqa: BLE001 - surfaced as inline error state
            self.fail(str(exc) or "Action failed")
            return None
        if isinstance(value, ModalOutcome):
            self.outcome = value
            self.closed = True
            return value
        return self.complete(value if isinstance(value, str) and value else "confirm")

    def activate(
        self,
        focus: Optional[str] = None,
        execute: Optional[Callable[[], Any]] = None,
    ) -> Optional[ModalOutcome]:
        """Activate *focus* (default current focus)."""

        state = self.state
        target = focus or state.focus
        if target == "cancel":
            return self.cancel()
        if target != "confirm":
            return None
        if not self.begin():
            return None
        runner = execute if execute is not None else self.on_confirm
        if runner is not None:
            return self._run_execute(runner)
        return None

    def retry(self, execute: Optional[Callable[[], Any]] = None) -> Optional[ModalOutcome]:
        if self.state.status is not DialogStatus.ERROR:
            return None
        if not self.retryable:
            return None
        self.state.error = ""
        self.state.error_code = ""
        self.state.input_error = ""
        self.state.status = DialogStatus.IDLE
        return self.activate("confirm", execute)

    def handle_outcome(self, outcome: ModalOutcome) -> None:
        self.outcome = outcome
        self.closed = True
        if outcome.action in ("confirm", "submit"):
            self.state.status = DialogStatus.SUCCESS
            self.state.busy = False
        elif outcome.action in ("cancel", "close", "skip"):
            self.state.status = DialogStatus.CANCELLED
            self.state.busy = False

    # -- optional controller key routing (typed confirmation) --------------

    def handle_key(self, key: Any, manager: Any) -> KeyResult:
        normalized = normalize_key(key)
        if not self.typed_target:
            return manager.handle_key(key)
        if normalized in ("Esc", "Escape", "Ctrl-C", "F1") or normalized == "?":
            return manager.handle_key(key)
        state = self.state
        if state.is_busy:
            return manager.handle_key(key)
        focus = state.focus

        if normalized in ("Tab", "Shift-Tab", "BackTab", "Ctrl-Tab"):
            result = manager.handle_key(key)
            return result
        if normalized in ("Up", "Down"):
            target = manager.move_focus(-1 if normalized == "Up" else 1)
            return KeyResult(
                handled=True,
                action="focus",
                value=target,
                announcement=manager.announcement,
                key=normalized,
            )
        if normalized in ("Left", "Right"):
            if focus == "input":
                manager.move_cursor(-1 if normalized == "Left" else 1)
                return KeyResult(handled=True, action="cursor", key=normalized)
            target = manager.move_focus(-1 if normalized == "Left" else 1)
            return KeyResult(handled=True, action="focus", value=target, key=normalized)
        if normalized in ("PageUp", "PageDown"):
            manager.scroll(-5 if normalized == "PageUp" else 5)
            return KeyResult(handled=True, action="scroll", key=normalized)

        if focus == "input":
            if normalized == "Backspace":
                manager.backspace()
                self.refresh()
                return KeyResult(handled=True, action="input", key=normalized)
            if normalized == "Delete":
                manager.delete()
                self.refresh()
                return KeyResult(handled=True, action="input", key=normalized)
            if normalized in ("Home", "Ctrl-A"):
                manager.move_cursor(0)
                return KeyResult(handled=True, action="cursor", key=normalized)
            if normalized in ("End", "Ctrl-E"):
                manager.move_cursor(10000)
                return KeyResult(handled=True, action="cursor", key=normalized)
            if normalized == "Ctrl-U":
                manager.set_input("")
                self.refresh()
                return KeyResult(handled=True, action="input", key=normalized)
            if normalized == "Enter":
                error = self.validate_confirm()
                if error:
                    return KeyResult(
                        handled=True,
                        action="block",
                        blocked=True,
                        announcement=error,
                        key=normalized,
                    )
                manager.focus("confirm")
                outcome = manager.activate()
                return KeyResult(
                    handled=True,
                    action=outcome.action if outcome is not None else "activate",
                    value=outcome.value if outcome is not None else "",
                    outcome=outcome,
                    close=outcome is not None,
                    announcement=manager.announcement if outcome is None else "",
                    key=normalized,
                )
            if len(normalized) == 1 and normalized.isprintable():
                manager.insert_text(normalized)
                self.refresh()
                return KeyResult(handled=True, action="input", key=normalized)
            return KeyResult(handled=True, key=normalized)

        if normalized == " ":
            return manager.handle_key(" ")
        if len(normalized) == 1 and normalized.isprintable():
            manager.focus("input")
            manager.insert_text(normalized)
            self.refresh()
            return KeyResult(handled=True, action="input", key=normalized)
        if normalized == "Enter":
            if focus == "cancel":
                return manager.handle_key("Enter")
            error = self.validate_confirm()
            if error:
                return KeyResult(
                    handled=True,
                    action="block",
                    blocked=True,
                    announcement=error,
                    key=normalized,
                )
            outcome = manager.activate()
            return KeyResult(
                handled=True,
                action=outcome.action if outcome is not None else "activate",
                value=outcome.value if outcome is not None else "",
                outcome=outcome,
                close=outcome is not None,
                announcement=manager.announcement if outcome is None else "",
                key=normalized,
            )
        return manager.handle_key(key)

    def after_key(self, manager: Any) -> None:
        if self.typed_target:
            self.refresh()

    def accessible_summary(self) -> dict[str, Any]:
        return {
            "name": self.spec.accessible_name,
            "description": self.spec.accessible_description,
            "consequence": self.spec.consequence,
            "reversible": self.spec.reversible,
            "status": self.state.status.value,
            "busy": self.is_busy,
            "error": self.state.error,
            "typed_confirmation": self.typed_target,
            "typed_ok": self.typed_ok,
            "focus": self.state.focus,
        }


__all__ = [
    "ConfirmDialog",
    "combine_consequence",
    "reversibility_note",
]
