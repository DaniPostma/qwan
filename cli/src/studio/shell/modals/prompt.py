"""Single-field prompt dialog controller.

Prompts always show a persistent label, an optional placeholder/helper line,
inline validation error below the field, and the submit action disabled with a
reason while busy.  Failed submissions and failed async actions preserve the
user's draft and focus so nothing typed is lost.

The controller can be used standalone (``validate``/``submit``/``cancel``) or
bound to a :class:`~.manager.ModalManager`; its state is shared with the
manager frame so keyboard editing in the manager immediately updates the
prompt's value.
"""

from __future__ import annotations

from typing import Any, Callable, Optional

from .models import (
    DialogStatus,
    ModalOutcome,
    ModalSpec,
    ModalState,
    input_spec,
)


class PromptDialog:
    """State machine for a single-field input dialog."""

    def __init__(
        self,
        title: str,
        label: str = "Value",
        *,
        value: str = "",
        placeholder: str = "",
        body: str = "",
        confirm_label: str = "Save",
        cancel_label: str = "Cancel",
        validator: Optional[Callable[[str], Optional[str]]] = None,
        required: bool = False,
        eyebrow: str = "",
        meta: Optional[dict[str, Any]] = None,
        help_text: str = "",
        input_help: str = "",
        busy: bool = False,
        error: str = "",
        error_code: str = "",
        allow_busy_cancel: bool = False,
        on_submit: Optional[Callable[[str], Any]] = None,
    ) -> None:
        self.title = str(title)
        self.label = str(label or "Value")
        self.required = bool(required)
        self.base_validator = validator
        self.confirm_label = str(confirm_label)
        self.cancel_label = str(cancel_label)
        self.allow_busy_cancel = bool(allow_busy_cancel)
        self.on_submit = on_submit
        self.outcome: Optional[ModalOutcome] = None
        self.closed = False
        self.manager: Any = None
        payload = dict(meta or {})
        payload.setdefault("allow_busy_cancel", self.allow_busy_cancel)
        spec = input_spec(
            title,
            label,
            value=value,
            placeholder=placeholder,
            body=body,
            confirm_label=confirm_label,
            validator=self.validate_value,
            eyebrow=eyebrow,
            meta=payload,
            help_text=help_text,
            input_help=input_help,
            required=required,
            busy=busy,
            error=error,
            error_code=error_code,
        )
        if cancel_label != "Cancel":
            # Rebuild the footer with a custom dismiss label while keeping
            # the legacy submit/default-focus contract.
            from dataclasses import replace

            buttons = tuple(
                replace(button, label=cancel_label) if button.value == "cancel" else button
                for button in spec.buttons
            )
            spec = replace(spec, buttons=buttons)
        self.state = ModalState(spec=spec)

    # -- binding -----------------------------------------------------------

    def attach(self, state: ModalState, manager: Any = None) -> "PromptDialog":
        self.state = state
        if manager is not None:
            self.manager = manager
        spec = state.spec
        if spec.input_label:
            self.label = spec.input_label
        self.required = bool(getattr(spec, "input_required", False) or self.required)
        meta = spec.meta if isinstance(spec.meta, dict) else {}
        if meta.get("allow_busy_cancel"):
            self.allow_busy_cancel = True
        self.closed = False
        self.outcome = None
        return self

    def bind(self, manager: Any) -> "PromptDialog":
        self.manager = manager
        active = getattr(manager, "active", None)
        if active is not None:
            self.attach(active, manager)
        return self

    @property
    def spec(self) -> ModalSpec:
        return self.state.spec

    @property
    def value(self) -> str:
        return self.state.input_value

    @property
    def draft(self) -> str:
        return self.state.input_value

    @property
    def cursor(self) -> int:
        return self.state.cursor

    @property
    def error(self) -> str:
        return self.state.input_error or self.state.error

    @property
    def status(self) -> DialogStatus:
        return self.state.status

    @property
    def is_busy(self) -> bool:
        return bool(self.state.is_busy)

    @property
    def input_help(self) -> str:
        return self.state.spec.input_help

    @property
    def helper_text(self) -> str:
        """Inline helper line under the field ('' when none)."""

        spec = self.state.spec
        if spec.input_help:
            return spec.input_help
        if self.required:
            return "Required"
        if spec.input_placeholder:
            return f"Example: {spec.input_placeholder}"
        return ""

    @property
    def outcome_payload(self) -> dict[str, Any]:
        meta = self.spec.meta if isinstance(self.spec.meta, dict) else {}
        return dict(meta)

    def _refresh(self) -> None:
        refresh = getattr(self.manager, "refresh", None)
        if callable(refresh):
            refresh()

    # -- editing -----------------------------------------------------------

    def set_value(self, value: str) -> None:
        self.state.input_value = str(value)
        self.state.cursor = len(self.state.input_value)
        self.state.input_error = ""
        if self.state.status is DialogStatus.ERROR:
            self.state.status = DialogStatus.IDLE

    def insert_text(self, text: str) -> None:
        text = str(text)
        cursor = max(0, min(self.state.cursor, len(self.state.input_value)))
        self.state.input_value = self.state.input_value[:cursor] + text + self.state.input_value[cursor:]
        self.state.cursor = cursor + len(text)
        self.state.input_error = ""

    def backspace(self) -> None:
        if self.state.cursor <= 0:
            return
        cursor = self.state.cursor
        self.state.input_value = self.state.input_value[: cursor - 1] + self.state.input_value[cursor:]
        self.state.cursor = cursor - 1
        self.state.input_error = ""

    def delete(self) -> None:
        cursor = self.state.cursor
        if cursor >= len(self.state.input_value):
            return
        self.state.input_value = self.state.input_value[:cursor] + self.state.input_value[cursor + 1 :]
        self.state.input_error = ""

    def move_cursor(self, delta: int) -> int:
        delta = int(delta)
        if delta == 0:
            self.state.cursor = 0
        elif abs(delta) >= 1000:
            self.state.cursor = len(self.state.input_value)
        else:
            self.state.cursor = max(0, min(len(self.state.input_value), self.state.cursor + delta))
        return self.state.cursor

    def clear(self) -> None:
        self.set_value("")

    # -- validation --------------------------------------------------------

    def validate_value(self, value: str) -> Optional[str]:
        text = str(value if value is not None else "")
        if self.required and not text.strip():
            return f"{self.label} is required"
        validator = self.base_validator
        if validator is not None:
            try:
                error = validator(text)
            except Exception as exc:  # noqa: BLE001 - surfaced as inline error
                error = str(exc) or "Invalid value"
            if error:
                return str(error)
        return None

    def validate(self) -> Optional[str]:
        error = self.validate_value(self.state.input_value)
        if error:
            self.state.input_error = str(error)
            self.state.status = DialogStatus.ERROR
            return str(error)
        self.state.input_error = ""
        if self.state.status is DialogStatus.ERROR and not self.state.is_busy:
            self.state.status = DialogStatus.IDLE
        return None

    # -- lifecycle ---------------------------------------------------------

    def _finish(self, action: str, value: str = "", status: DialogStatus = DialogStatus.SUCCESS) -> ModalOutcome:
        outcome = ModalOutcome(
            kind="input",
            action=action,
            value=value,
            payload=self.outcome_payload,
            status=status,
        )
        self.outcome = outcome
        self.closed = True
        return outcome

    def _deliver(self, outcome: ModalOutcome) -> ModalOutcome:
        manager = self.manager
        if manager is not None and getattr(manager, "active", None) is self.state:
            manager.finish(outcome)
        return outcome

    def submit(self) -> Optional[ModalOutcome]:
        if self.state.is_busy:
            return None
        if self.validate() is not None:
            return None
        self.state.busy = False
        self.state.status = DialogStatus.SUCCESS
        self.state.error = ""
        self.state.error_code = ""
        outcome = self._finish("submit", self.state.input_value)
        return self._deliver(outcome)

    def complete(self, value: Optional[str] = None) -> ModalOutcome:
        """Complete a previously started async submit."""

        self.state.busy = False
        self.state.status = DialogStatus.SUCCESS
        self.state.error = ""
        self.state.error_code = ""
        text = self.state.input_value if value is None else str(value)
        outcome = self._finish("submit", text)
        return self._deliver(outcome)

    def begin(self, text: str = "") -> bool:
        if self.state.is_busy:
            return False
        if self.validate() is not None:
            return False
        self.state.busy = True
        self.state.status = DialogStatus.BUSY
        self.state.error = ""
        self.state.error_code = ""
        self.state.input_error = ""
        self.state.loading_text = text or self.spec.busy_label
        self._refresh()
        return True

    def fail(self, message: str, code: str = "") -> None:
        """Record an async failure while preserving the entered draft."""

        self.state.busy = False
        self.state.status = DialogStatus.ERROR
        self.state.error = str(message or "Action failed")
        if code:
            self.state.error_code = str(code)
        self.state.loading_text = ""
        self._refresh()

    def cancel(self) -> Optional[ModalOutcome]:
        if self.state.is_busy and not self.allow_busy_cancel:
            return None
        self.state.busy = False
        self.state.status = DialogStatus.CANCELLED
        outcome = self._finish("cancel", "", status=DialogStatus.CANCELLED)
        return self._deliver(outcome)

    def retry(self, execute: Optional[Callable[[str], Any]] = None) -> Optional[ModalOutcome]:
        if self.state.status is not DialogStatus.ERROR:
            return None
        self.state.error = ""
        self.state.error_code = ""
        self.state.input_error = ""
        self.state.status = DialogStatus.IDLE
        if not self.begin():
            return None
        if execute is not None:
            return self._run_execute(execute)
        return None

    def _run_execute(self, execute: Callable[[str], Any]) -> Optional[ModalOutcome]:
        try:
            result = execute(self.state.input_value)
        except Exception as exc:  # noqa: BLE001 - surfaced as inline error state
            self.fail(str(exc) or "Action failed")
            return None
        if isinstance(result, ModalOutcome):
            self.outcome = result
            self.closed = True
            return result
        return self.complete()

    def submit_with(self, execute: Optional[Callable[[str], Any]] = None) -> Optional[ModalOutcome]:
        """Validate, enter busy, run *execute* if supplied, then settle."""

        if self.state.is_busy:
            return None
        if self.validate() is not None:
            return None
        runner = execute if execute is not None else self.on_submit
        if runner is None:
            return self.submit()
        self.state.busy = True
        self.state.status = DialogStatus.BUSY
        self.state.loading_text = self.spec.busy_label
        self._refresh()
        return self._run_execute(runner)

    def handle_outcome(self, outcome: ModalOutcome) -> None:
        self.outcome = outcome
        self.closed = True
        if outcome.action == "submit":
            self.state.status = DialogStatus.SUCCESS
            self.state.busy = False
        elif outcome.action in ("cancel", "close"):
            self.state.status = DialogStatus.CANCELLED
            self.state.busy = False

    def after_key(self, manager: Any) -> None:
        """Keep status consistent after typing clears an inline error."""

        if getattr(manager, "active", None) is not self.state:
            return
        if (
            not self.state.input_error
            and not self.state.error
            and self.state.status is DialogStatus.ERROR
            and not self.state.is_busy
        ):
            self.state.status = DialogStatus.IDLE

    def accessible_summary(self) -> dict[str, Any]:
        return {
            "name": self.spec.accessible_name,
            "description": self.spec.accessible_description,
            "label": self.state.spec.input_label,
            "value": self.state.input_value,
            "required": self.required,
            "help": self.helper_text,
            "error": self.error,
            "status": self.state.status.value,
            "busy": self.is_busy,
            "focus": self.state.focus,
        }


# Friendly alias kept for callers that model the dialog as a form model.
PromptModel = PromptDialog


__all__ = [
    "PromptDialog",
    "PromptModel",
]
