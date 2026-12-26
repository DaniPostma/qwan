"""Multi-step wizard shell and step rail.

A wizard owns ordered steps, per-step fields, per-step validation, Back
navigation, Skip on optional steps, inline help, and busy/error states.  It
rides on the shared modal manager: each step renders through a normal
:class:`ModalSpec` (with ``kind='wizard'``, step metadata, and controller
focus targets), while this controller keeps entered values, cursor positions,
field errors, and visited/skipped history.

Navigation rules follow docs/spec/studio-design.md §4.6/§5.2:

* Esc goes back one step until the first step, then cancels.
* Back is unavailable on the first step (and while busy).
* Next validates the current step; failures keep the step open, move focus to
  the first invalid field, and preserve all entered values.
* Skip advances without validating optional steps; on the last step it leaves
  setup without saving (``action='skip'``).
* Busy blocks activation, Back, Skip, and Esc unless the spec opts into
  cancelling a running action.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Callable, Mapping, Optional, Sequence

from .escape import (
    EscapeAction,
    EscapeContext,
    resolve_backdrop_click,
    resolve_escape,
)
from .input import (
    HitKind,
    KeyResult,
    MouseButton,
    MouseEvent,
    MouseResult,
    geometry_hit,
    normalize_key,
)
from .layout import modal_layout
from .models import (
    BackdropMode,
    DialogStatus,
    ModalButton,
    ModalKind,
    ModalOutcome,
    ModalSpec,
    ModalState,
    OverlayLayer,
)


@dataclass(frozen=True)
class WizardField:
    """One editable field within a wizard step."""

    key: str
    label: str = ""
    value: str = ""
    placeholder: str = ""
    help: str = ""
    required: bool = False
    validator: Optional[Callable[[str], Optional[str]]] = None
    disabled: bool = False
    disabled_reason: str = "unavailable"

    def __post_init__(self) -> None:
        object.__setattr__(self, "key", str(self.key))
        object.__setattr__(self, "label", str(self.label or self.key))
        object.__setattr__(self, "value", str(self.value or ""))
        object.__setattr__(self, "placeholder", str(self.placeholder or ""))
        object.__setattr__(self, "help", str(self.help or ""))
        object.__setattr__(self, "required", bool(self.required))
        object.__setattr__(self, "disabled", bool(self.disabled))
        object.__setattr__(self, "disabled_reason", str(self.disabled_reason or "unavailable"))

    @property
    def accessible_name(self) -> str:
        if self.disabled:
            return f"{self.label}, disabled: {self.disabled_reason}"
        state = "required" if self.required else "optional"
        return f"{self.label}, {state}"


@dataclass(frozen=True)
class WizardStep:
    """One page of a wizard."""

    id: str
    title: str
    body: str = ""
    fields: tuple[WizardField, ...] = ()
    eyebrow: str = ""
    help_text: str = ""
    skippable: bool = True
    validate: Optional[Callable[[Mapping[str, str]], Optional[str]]] = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", str(self.id))
        object.__setattr__(self, "title", str(self.title or self.id))
        object.__setattr__(self, "body", str(self.body or ""))
        object.__setattr__(self, "eyebrow", str(self.eyebrow or ""))
        object.__setattr__(self, "help_text", str(self.help_text or ""))
        object.__setattr__(self, "skippable", bool(self.skippable))
        normalized: list[WizardField] = []
        for item in self.fields or ():
            if isinstance(item, WizardField):
                normalized.append(item)
            elif isinstance(item, Mapping):
                normalized.append(WizardField(**dict(item)))
        object.__setattr__(self, "fields", tuple(normalized))

    def field(self, key: str) -> Optional[WizardField]:
        for item in self.fields:
            if item.key == key:
                return item
        return None


@dataclass(frozen=True)
class WizardSpec:
    """Declarative wizard definition."""

    title: str
    steps: tuple[WizardStep, ...]
    eyebrow: str = ""
    help_text: str = ""
    cancel_label: str = "Cancel"
    back_label: str = "Back"
    next_label: str = "Next"
    finish_label: str = "Finish"
    skip_label: str = "Skip"
    loading_text: str = "Working…"
    allow_busy_cancel: bool = False
    backdrop: BackdropMode = BackdropMode.SCRIM
    close_on_backdrop: bool = False
    meta: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "title", str(self.title or "Setup"))
        steps: list[WizardStep] = []
        for item in self.steps or ():
            if isinstance(item, WizardStep):
                steps.append(item)
            elif isinstance(item, Mapping):
                steps.append(WizardStep(**dict(item)))
        if not steps:
            raise ValueError("WizardSpec requires at least one step")
        object.__setattr__(self, "steps", tuple(steps))
        object.__setattr__(self, "eyebrow", str(self.eyebrow or ""))
        object.__setattr__(self, "help_text", str(self.help_text or ""))
        object.__setattr__(self, "cancel_label", str(self.cancel_label or "Cancel"))
        object.__setattr__(self, "back_label", str(self.back_label or "Back"))
        object.__setattr__(self, "next_label", str(self.next_label or "Next"))
        object.__setattr__(self, "finish_label", str(self.finish_label or "Finish"))
        object.__setattr__(self, "skip_label", str(self.skip_label or "Skip"))
        object.__setattr__(self, "loading_text", str(self.loading_text or "Working…"))
        object.__setattr__(self, "backdrop", BackdropMode(self.backdrop))
        object.__setattr__(self, "meta", dict(self.meta or {}))

    @property
    def total_steps(self) -> int:
        return len(self.steps)


@dataclass
class WizardState:
    """Mutable live state for one wizard session."""

    values: dict[str, str] = field(default_factory=dict)
    step_index: int = 0
    visited: tuple[int, ...] = ()
    skipped: tuple[str, ...] = ()
    field_errors: dict[str, str] = field(default_factory=dict)
    step_error: str = ""
    status: DialogStatus = DialogStatus.IDLE
    busy: bool = False
    error: str = ""
    error_code: str = ""
    loading_text: str = ""
    last_action: str = ""
    outcome: Optional[ModalOutcome] = None
    closed: bool = False


class WizardController:
    """Controller + rendering model for a :class:`WizardSpec`."""

    def __init__(
        self,
        spec: WizardSpec,
        values: Optional[Mapping[str, str]] = None,
        *,
        on_finish: Optional[Callable[[Mapping[str, str]], Any]] = None,
    ) -> None:
        self.spec = spec
        self.on_finish = on_finish
        self.manager: Any = None
        initial: dict[str, str] = {}
        for step in spec.steps:
            for item in step.fields:
                initial[item.key] = item.value
        if values:
            for key, value in values.items():
                initial[str(key)] = str(value)
        self.state = WizardState(values=initial)
        self._cursors: dict[str, int] = {key: len(value) for key, value in initial.items()}
        self._modal_state: Optional[ModalState] = None

    # -- binding -----------------------------------------------------------

    @property
    def step_index(self) -> int:
        return self.state.step_index

    @property
    def current_step(self) -> WizardStep:
        index = max(0, min(self.state.step_index, self.spec.total_steps - 1))
        return self.spec.steps[index]

    @property
    def total_steps(self) -> int:
        return self.spec.total_steps

    @property
    def is_first(self) -> bool:
        return self.state.step_index <= 0

    @property
    def is_last(self) -> bool:
        return self.state.step_index >= self.spec.total_steps - 1

    @property
    def can_back(self) -> bool:
        return not self.is_first

    @property
    def can_skip(self) -> bool:
        return current_step_skippable(self.current_step) and not self.is_last

    @property
    def busy(self) -> bool:
        return bool(self.state.busy)

    @property
    def status(self) -> DialogStatus:
        return self.state.status

    @property
    def error(self) -> str:
        if self.state.error:
            return self.state.error
        if self.state.step_error:
            return self.state.step_error
        for message in self.state.field_errors.values():
            return message
        return ""

    @property
    def values(self) -> dict[str, str]:
        return dict(self.state.values)

    @property
    def field_errors(self) -> dict[str, str]:
        return dict(self.state.field_errors)

    @property
    def outcome(self) -> Optional[ModalOutcome]:
        return self.state.outcome

    @property
    def progress_text(self) -> str:
        return f"Step {self.state.step_index + 1} of {self.total_steps}"

    @property
    def help_text(self) -> str:
        step = self.current_step
        if step.help_text:
            return step.help_text
        return self.spec.help_text

    def attach(self, state: ModalState, manager: Any = None) -> "WizardController":
        """Adopt the manager's live modal state without resetting progress."""

        self._modal_state = state
        if manager is not None:
            self.manager = manager
        self._sync_modal(state)
        return self

    def bind(self, manager: Any) -> "WizardController":
        self.manager = manager
        active = getattr(manager, "active", None)
        if active is not None:
            self.attach(active, manager)
        return self

    def _manager_state(self) -> Optional[ModalState]:
        manager = self.manager
        if manager is not None:
            active = getattr(manager, "active", None)
            if isinstance(active, ModalState):
                return active
        return self._modal_state

    def _refresh(self) -> None:
        refresh = getattr(self.manager, "refresh", None)
        if callable(refresh):
            refresh()

    # -- field state -------------------------------------------------------

    def _focus_key(self, modal_state: Optional[ModalState] = None) -> str:
        state = modal_state or self._manager_state()
        focus = state.focus if state is not None else ""
        current = self.current_step
        if focus.startswith("field:"):
            key = focus[len("field:") :]
            if current.field(key) is not None:
                return key
        if focus == "input":
            enabled = [item for item in current.fields if not item.disabled]
            if len(enabled) == 1:
                return enabled[0].key
        return ""

    def _first_enabled_field(self) -> Optional[WizardField]:
        for item in self.current_step.fields:
            if not item.disabled:
                return item
        return None

    def field_value(self, key: str) -> str:
        return self.state.values.get(str(key), "")

    def set_field(self, key: str, value: str) -> bool:
        step = self.current_step
        item = step.field(str(key))
        if item is None or item.disabled or self.state.busy:
            return False
        text = str(value)
        self.state.values[item.key] = text
        self._cursors[item.key] = len(text)
        self._clear_field_error(item.key)
        self._sync_modal()
        return True

    def _clear_field_error(self, key: str) -> None:
        self.state.field_errors.pop(key, None)
        if not self.state.field_errors:
            self.state.step_error = ""
        if self.state.status is DialogStatus.ERROR and not self.state.error:
            self.state.status = DialogStatus.IDLE if not self.state.field_errors else DialogStatus.ERROR

    def _field_target(self, item: WizardField) -> str:
        step = self.current_step
        enabled = [entry for entry in step.fields if not entry.disabled]
        if len(enabled) == 1 and enabled[0].key == item.key:
            return "input"
        return f"field:{item.key}"

    # -- validation --------------------------------------------------------

    def validate_current(self) -> bool:
        self.sync_from_modal()
        step = self.current_step
        errors: dict[str, str] = {}
        for item in step.fields:
            if item.disabled:
                continue
            value = self.state.values.get(item.key, "")
            if item.required and not value.strip():
                errors[item.key] = f"{item.label} is required"
                continue
            validator = item.validator
            if validator is not None:
                try:
                    error = validator(value)
                except Exception as exc:  # noqa: BLE001 - render as inline error
                    error = str(exc) or "Invalid value"
                if error:
                    errors[item.key] = str(error)
        step_error = ""
        if step.validate is not None:
            try:
                result = step.validate(dict(self.state.values))
            except Exception as exc:  # noqa: BLE001
                result = str(exc) or "Step validation failed"
            if result:
                step_error = str(result)
        self.state.field_errors = errors
        self.state.step_error = step_error
        if errors or step_error:
            self.state.status = DialogStatus.ERROR
            if not self.state.error_code:
                self.state.error = ""
            self._sync_modal()
            self._focus_first_invalid()
            return False
        if self.state.status is DialogStatus.ERROR and not self.state.error_code:
            self.state.error = ""
            self.state.status = DialogStatus.IDLE
        self._sync_modal()
        return True

    def _focus_first_invalid(self) -> None:
        step = self.current_step
        target = ""
        for item in step.fields:
            if item.key in self.state.field_errors:
                target = self._field_target(item)
                break
        if not target:
            target = "next"
        manager = self.manager
        if manager is not None:
            manager.focus(target)
        elif self._modal_state is not None:
            self._modal_state.focus = target
        self._sync_modal()

    # -- modal spec / state ------------------------------------------------

    def _wizard_fields_meta(self, modal_state: Optional[ModalState] = None) -> list[dict[str, Any]]:
        step = self.current_step
        focused_key = self._focus_key(modal_state)
        entries: list[dict[str, Any]] = []
        for item in step.fields:
            entries.append(
                {
                    "key": item.key,
                    "label": item.label,
                    "value": self.state.values.get(item.key, item.value),
                    "placeholder": item.placeholder,
                    "help": item.help,
                    "required": item.required,
                    "disabled": item.disabled,
                    "disabled_reason": item.disabled_reason,
                    "error": self.state.field_errors.get(item.key, ""),
                    "focused": item.key == focused_key,
                    "accessible_name": item.accessible_name,
                }
            )
        return entries

    def to_modal_spec(self, modal_state: Optional[ModalState] = None) -> ModalSpec:
        """Build the ModalSpec for the current step and live state."""

        step = self.current_step
        busy = self.state.busy
        reason = "An action is running" if busy else ""
        buttons: list[ModalButton] = []
        buttons.append(
            ModalButton(
                self.spec.cancel_label,
                "cancel",
                disabled=busy,
                disabled_reason=reason,
            )
        )
        if self.can_back:
            buttons.append(
                ModalButton(
                    self.spec.back_label,
                    "back",
                    disabled=busy,
                    disabled_reason=reason,
                )
            )
        if self.can_skip:
            buttons.append(
                ModalButton(
                    self.spec.skip_label,
                    "skip",
                    disabled=busy,
                    disabled_reason=reason,
                )
            )
        next_label = self.spec.finish_label if self.is_last else self.spec.next_label
        buttons.append(
            ModalButton(
                next_label,
                "next",
                primary=True,
                disabled=busy,
                loading=busy,
                disabled_reason=reason,
            )
        )
        enabled_fields = [item for item in step.fields if not item.disabled]
        single = enabled_fields[0] if len(enabled_fields) == 1 and len(step.fields) == 1 else None
        extra_focus: list[tuple[str, str, bool, str]] = []
        if single is None:
            for item in step.fields:
                if not item.disabled:
                    extra_focus.append(("field:" + item.key, item.label, False, ""))
                else:
                    extra_focus.append(
                        (
                            "field:" + item.key,
                            item.label,
                            True,
                            item.disabled_reason,
                        )
                    )
        eyebrow = step.eyebrow or self.spec.eyebrow or self.progress_text
        if step.eyebrow and self.spec.eyebrow and step.eyebrow != self.spec.eyebrow:
            eyebrow = f"{self.spec.eyebrow} · {step.eyebrow}"
        elif not step.eyebrow and self.spec.eyebrow:
            eyebrow = f"{self.spec.eyebrow} · {self.progress_text}"
        hints: list[tuple[str, str]] = [("Enter", next_label.lower())]
        if self.can_back:
            hints.append(("Esc", "back"))
        else:
            hints.append(("Esc", "cancel"))
        hints.append(("Tab", "focus"))
        meta: dict[str, Any] = dict(self.spec.meta)
        meta.update(
            {
                "step_index": self.state.step_index,
                "step_count": self.total_steps,
                "step_id": step.id,
                "wizard_fields": self._wizard_fields_meta(modal_state),
                "allow_busy_cancel": self.spec.allow_busy_cancel,
                "pending_writes": bool(self.spec.meta.get("pending_writes", False)),
                "hint": step.help_text or self.spec.help_text,
            }
        )
        if extra_focus:
            meta["extra_focus"] = tuple(extra_focus)
        if self.spec.close_on_backdrop:
            meta["close_on_backdrop"] = True
        spec = ModalSpec(
            kind=ModalKind.WIZARD.value,
            title=step.title or self.spec.title,
            body=step.body,
            eyebrow=eyebrow,
            buttons=tuple(buttons),
            default_focus="next",
            footer_hints=tuple(hints),
            meta=meta,
            dismissible=True,
            layer=OverlayLayer.WIZARD,
            backdrop=self.spec.backdrop,
            help_text=step.help_text or self.spec.help_text,
            busy=busy,
            busy_label=self.spec.loading_text,
            loading_text=self.state.loading_text,
            error=self.state.error or self.state.step_error,
            error_code=self.state.error_code,
            close_on_backdrop=self.spec.close_on_backdrop,
            aria_label=f"{self.spec.title}: {step.title}",
            aria_description=step.body,
        )
        if single is not None:
            value = self.state.values.get(single.key, single.value)
            field_error = self.state.field_errors.get(single.key, "")
            spec = replace(
                spec,
                has_input=True,
                input_label=single.label,
                input_value=value,
                input_placeholder=single.placeholder,
                input_error=field_error,
                input_help=single.help or ("Required" if single.required else ""),
                input_required=single.required,
            )
        return spec

    def _build_modal_state(self) -> ModalState:
        spec = self.to_modal_spec()
        modal = ModalState(spec=spec)
        step = self.current_step
        enabled_fields = [item for item in step.fields if not item.disabled]
        if len(enabled_fields) == 1 and len(step.fields) == 1:
            item = enabled_fields[0]
            modal.focus = "input"
        elif enabled_fields:
            modal.focus = "field:" + enabled_fields[0].key
        else:
            modal.focus = spec.resolved_default_focus
        self._modal_state = modal
        self._sync_modal(modal)
        return modal

    def _sync_modal(self, modal_state: Optional[ModalState] = None) -> None:
        modal = modal_state or self._manager_state()
        if modal is None:
            return
        step = self.current_step
        focused_key = self._focus_key(modal)
        single = None
        enabled_fields = [item for item in step.fields if not item.disabled]
        if len(enabled_fields) == 1 and len(step.fields) == 1:
            single = enabled_fields[0]
        meta = modal.spec.meta if isinstance(modal.spec.meta, dict) else None
        if meta is not None:
            meta["wizard_fields"] = self._wizard_fields_meta(modal)
            meta["step_index"] = self.state.step_index
            meta["step_count"] = self.total_steps
            meta["step_id"] = step.id
        if single is not None:
            value = self.state.values.get(single.key, single.value)
            modal.input_value = value
            modal.cursor = min(self._cursors.get(single.key, len(value)), len(value))
            modal.input_error = self.state.field_errors.get(single.key, "")
        elif focused_key:
            value = self.state.values.get(focused_key, "")
            modal.input_value = value
            modal.cursor = min(self._cursors.get(focused_key, len(value)), len(value))
        modal.error = self.state.error or self.state.step_error
        modal.error_code = self.state.error_code
        modal.busy = self.state.busy
        modal.status = self.state.status
        modal.loading_text = self.state.loading_text

    def sync_from_modal(self) -> None:
        modal = self._manager_state()
        if modal is None:
            return
        step = self.current_step
        enabled_fields = [item for item in step.fields if not item.disabled]
        if len(enabled_fields) == 1 and len(step.fields) == 1:
            item = enabled_fields[0]
            self.state.values[item.key] = modal.input_value
            self._cursors[item.key] = max(0, min(modal.cursor, len(modal.input_value)))
            if modal.input_error:
                self.state.field_errors[item.key] = modal.input_error
            elif modal.input_error == "" and item.key in self.state.field_errors and not self.state.step_error:
                self.state.field_errors.pop(item.key, None)

    def sync_to_modal(self) -> None:
        self._sync_modal()

    # -- lifecycle / opening ----------------------------------------------

    def create_state(self) -> ModalState:
        return self._build_modal_state()

    def open(self, manager: Any, *, nested: bool = False) -> ModalState:
        """Open the wizard's current step in *manager*."""

        self.manager = manager
        modal = self._build_modal_state()
        if nested and hasattr(manager, "push_state"):
            manager.push_state(modal, controller=self)
        else:
            manager.open_state(modal, controller=self)
        self._modal_state = manager.active if getattr(manager, "active", None) is not None else modal
        step = self.current_step
        enabled_fields = [item for item in step.fields if not item.disabled]
        target = "input" if len(enabled_fields) == 1 and len(step.fields) == 1 else (
            "field:" + enabled_fields[0].key if enabled_fields else ""
        )
        if target:
            manager.focus(target)
        self._sync_modal()
        return self._modal_state or modal

    def _deliver(self, outcome: ModalOutcome) -> Optional[ModalOutcome]:
        manager = self.manager
        modal = self._manager_state()
        if manager is not None and modal is not None and getattr(manager, "active", None) is modal:
            manager.finish(outcome)
        return outcome

    def _payload(self) -> dict[str, Any]:
        payload = dict(self.spec.meta)
        payload.update(
            {
                "step_id": self.current_step.id,
                "step_index": self.state.step_index,
                "values": dict(self.state.values),
                "steps": tuple(step.id for step in self.spec.steps),
                "skipped": tuple(self.state.skipped),
            }
        )
        return payload

    def _finish_outcome(
        self,
        action: str = "finish",
        *,
        status: DialogStatus = DialogStatus.SUCCESS,
    ) -> ModalOutcome:
        self.state.busy = False
        self.state.loading_text = ""
        self.state.status = status
        self.state.last_action = action
        outcome = ModalOutcome(
            kind=ModalKind.WIZARD.value,
            action=action,
            value="",
            payload=self._payload(),
            status=status,
        )
        self.state.outcome = outcome
        self.state.closed = True
        self._deliver(outcome)
        return outcome

    def handle_outcome(self, outcome: ModalOutcome) -> None:
        self.state.outcome = outcome
        self.state.closed = True
        self.state.busy = False
        self.state.loading_text = ""
        if outcome.action in ("cancel", "skip", "close"):
            self.state.status = DialogStatus.CANCELLED
        elif outcome.action in ("finish", "next", "submit"):
            self.state.status = DialogStatus.SUCCESS
        elif outcome.action in ("error", "fail"):
            self.state.status = DialogStatus.ERROR

    # -- navigation --------------------------------------------------------

    def _commit_navigation(self, index: int) -> None:
        self.sync_from_modal()
        self.state.step_index = max(0, min(index, self.total_steps - 1))
        visited = list(self.state.visited)
        if self.state.step_index not in visited:
            visited.append(self.state.step_index)
        self.state.visited = tuple(visited)
        self.state.field_errors = {}
        self.state.step_error = ""
        if self.state.status is DialogStatus.ERROR and not self.state.error:
            self.state.status = DialogStatus.IDLE
        if not self.state.error:
            self.state.error = ""
        self.state.error_code = ""
        self.state.loading_text = ""
        previous = self._manager_state()
        new_state = self._build_modal_state()
        manager = self.manager
        if manager is not None and previous is not None and getattr(manager, "active", None) is previous:
            manager.replace_state(new_state, controller=self)
            self._modal_state = manager.active or new_state
            step = self.current_step
            enabled_fields = [item for item in step.fields if not item.disabled]
            target = "input" if len(enabled_fields) == 1 and len(step.fields) == 1 else (
                "field:" + enabled_fields[0].key if enabled_fields else "next"
            )
            manager.focus(target)
        else:
            self._modal_state = new_state
        self._sync_modal()
        self._refresh()

    def go_to(self, index: int, *, record: bool = True) -> bool:
        if self.state.busy:
            return False
        target = max(0, min(int(index), self.total_steps - 1))
        if not record and target == self.state.step_index:
            return False
        if target == self.state.step_index:
            return True
        self._commit_navigation(target)
        return True

    def next(self, execute: Optional[Callable[[Mapping[str, str]], Any]] = None) -> Optional[ModalOutcome]:
        if self.state.busy:
            return None
        self.state.last_action = ""
        self.sync_from_modal()
        if not self.validate_current():
            return None
        if self.is_last:
            return self._finish(execute)
        self._commit_navigation(self.state.step_index + 1)
        self.state.last_action = "next"
        return None

    def _finish(self, execute: Optional[Callable[[Mapping[str, str]], Any]] = None) -> Optional[ModalOutcome]:
        runner = execute if execute is not None else self.on_finish
        if runner is None:
            return self._finish_outcome("finish")
        if not self.begin():
            return None
        try:
            result = runner(dict(self.state.values))
        except Exception as exc:  # noqa: BLE001 - surfaced as inline error state
            self.fail(str(exc) or "Action failed")
            return None
        if isinstance(result, ModalOutcome):
            self.state.outcome = result
            self.state.closed = True
            self.state.busy = False
            self.state.status = result.status
            self._deliver(result)
            return result
        return self._finish_outcome("finish")

    def back(self) -> bool:
        if self.state.busy or self.is_first:
            return False
        self.sync_from_modal()
        self._commit_navigation(self.state.step_index - 1)
        self.state.last_action = "back"
        return True

    def skip(self) -> Optional[ModalOutcome]:
        if self.state.busy:
            return None
        if self.is_last:
            return self.skip_all()
        if not self.can_skip:
            return None
        skipped = list(self.state.skipped)
        if self.current_step.id not in skipped:
            skipped.append(self.current_step.id)
        self.state.skipped = tuple(skipped)
        self.state.last_action = "skip"
        self._commit_navigation(self.state.step_index + 1)
        self.state.last_action = "skip"
        return None

    def skip_all(self) -> ModalOutcome:
        self.state.skipped = tuple(
            step.id for step in self.spec.steps if step.id not in self.state.skipped
        ) + self.state.skipped
        return self._finish_outcome("skip", status=DialogStatus.CANCELLED)

    def cancel(self) -> Optional[ModalOutcome]:
        if self.state.busy and not self.spec.allow_busy_cancel:
            self.state.error = "An action is running"
            return None
        outcome = self._finish_outcome("cancel", status=DialogStatus.CANCELLED)
        return outcome

    # -- busy / errors -----------------------------------------------------

    def begin(self, text: str = "") -> bool:
        if self.state.busy:
            return False
        self.sync_from_modal()
        self.state.busy = True
        self.state.status = DialogStatus.BUSY
        self.state.error = ""
        self.state.error_code = ""
        self.state.loading_text = str(text or self.spec.loading_text)
        modal = self._manager_state()
        if modal is not None:
            modal.spec = self.to_modal_spec(modal)
        self._sync_modal()
        self._refresh()
        return True

    def fail(self, message: str, code: str = "") -> None:
        self.state.busy = False
        self.state.status = DialogStatus.ERROR
        self.state.error = str(message or "Action failed")
        if code:
            self.state.error_code = str(code)
        self.state.loading_text = ""
        modal = self._manager_state()
        if modal is not None:
            modal.spec = self.to_modal_spec(modal)
        self._sync_modal()
        self._refresh()

    def clear_error(self) -> None:
        self.state.error = ""
        self.state.error_code = ""
        if self.state.status is DialogStatus.ERROR:
            self.state.status = DialogStatus.IDLE
        self._sync_modal()
        self._refresh()

    def retry(self, execute: Optional[Callable[[Mapping[str, str]], Any]] = None) -> Optional[ModalOutcome]:
        if self.state.status is not DialogStatus.ERROR and not self.state.error:
            return None
        self.clear_error()
        if execute is not None:
            return self.next(execute=execute)
        if self.is_last:
            return self._finish(execute)
        return None

    # -- step rail ---------------------------------------------------------

    def step_rail(self) -> tuple[dict[str, Any], ...]:
        """Deterministic step rail entries with visited/current/upcoming state."""

        rail: list[dict[str, Any]] = []
        for index, step in enumerate(self.spec.steps):
            if index == self.state.step_index:
                state = "current"
            elif step.id in self.state.skipped:
                state = "skipped"
            elif index in self.state.visited:
                state = "done"
            else:
                state = "upcoming"
            rail.append(
                {
                    "index": index,
                    "id": step.id,
                    "title": step.title,
                    "state": state,
                    "current": index == self.state.step_index,
                    "visited": index in self.state.visited,
                    "skipped": step.id in self.state.skipped,
                    "position": f"{index + 1}/{self.total_steps}",
                    "accessible_name": f"Step {index + 1} of {self.total_steps}: {step.title} ({state})",
                }
            )
        return tuple(rail)

    # -- keyboard / mouse routing -----------------------------------------

    def _field_for_focus(self, modal: ModalState) -> Optional[WizardField]:
        key = self._focus_key(modal)
        if not key:
            return None
        item = self.current_step.field(key)
        if item is None or item.disabled:
            return None
        return item

    def _focus_field(self, modal: ModalState, item: WizardField, manager: Any = None) -> str:
        target = self._field_target(item)
        if manager is not None:
            manager.focus(target)
        modal.focus = target
        self._sync_modal(modal)
        return target

    def _edit_insert(self, modal: ModalState, item: WizardField, text: str) -> None:
        value = self.state.values.get(item.key, "")
        cursor = max(0, min(self._cursors.get(item.key, len(value)), len(value)))
        new_value = value[:cursor] + text + value[cursor:]
        self.state.values[item.key] = new_value
        self._cursors[item.key] = cursor + len(text)
        self.state.field_errors.pop(item.key, None)
        if not self.state.field_errors:
            self.state.step_error = ""
        if self.state.error and self.state.status is DialogStatus.ERROR:
            self.state.error = ""
            self.state.status = DialogStatus.IDLE
        self._sync_modal(modal)

    def _edit_backspace(self, modal: ModalState, item: WizardField) -> None:
        value = self.state.values.get(item.key, "")
        cursor = max(0, min(self._cursors.get(item.key, len(value)), len(value)))
        if cursor <= 0:
            return
        self.state.values[item.key] = value[: cursor - 1] + value[cursor:]
        self._cursors[item.key] = cursor - 1
        self.state.field_errors.pop(item.key, None)
        self._sync_modal(modal)

    def _edit_delete(self, modal: ModalState, item: WizardField) -> None:
        value = self.state.values.get(item.key, "")
        cursor = max(0, min(self._cursors.get(item.key, len(value)), len(value)))
        if cursor >= len(value):
            return
        self.state.values[item.key] = value[:cursor] + value[cursor + 1 :]
        self.state.field_errors.pop(item.key, None)
        self._sync_modal(modal)

    def _edit_move(self, modal: ModalState, item: WizardField, delta: int) -> None:
        value = self.state.values.get(item.key, "")
        cursor = max(0, min(self._cursors.get(item.key, len(value)), len(value)))
        if delta == 0:
            cursor = 0
        elif abs(delta) >= 1000:
            cursor = len(value)
        else:
            cursor = max(0, min(len(value), cursor + int(delta)))
        self._cursors[item.key] = cursor
        self._sync_modal(modal)

    def _escape_context(self, modal: ModalState) -> EscapeContext:
        return EscapeContext(
            kind=ModalKind.WIZARD.value,
            dismissible=True,
            busy=bool(self.state.busy),
            allow_busy_cancel=bool(self.spec.allow_busy_cancel),
            busy_label=self.spec.loading_text,
            filter_text=modal.filter_text,
            wizard_step=self.state.step_index,
            wizard_steps=self.total_steps,
            pending_writes=bool(self.spec.meta.get("pending_writes", False)),
            close_on_backdrop=bool(self.spec.close_on_backdrop),
            layer=OverlayLayer.WIZARD.value,
        )

    def handle_key(self, key: Any, manager: Any = None) -> KeyResult:
        normalized = normalize_key(key)
        modal = self._manager_state()
        if modal is None:
            modal = self._build_modal_state()
        self.sync_from_modal()
        result = KeyResult(key=normalized)

        if normalized in ("Esc", "Escape", "Ctrl-C") or normalized.startswith("Ctrl-C"):
            context = self._escape_context(modal)
            if normalized in ("Esc", "Escape"):
                decision = resolve_escape(context, key="Esc")
            else:
                decision = resolve_escape(context, key="Ctrl-C")
            if decision.action is EscapeAction.CLEAR_FILTER:
                modal.filter_text = ""
                result.handled = True
                result.action = "clear_filter"
                result.announcement = decision.announce
                return result
            if decision.action is EscapeAction.BLOCK:
                self.state.error = decision.announce or decision.hint
                result.handled = True
                result.blocked = True
                result.action = "block"
                result.announcement = self.state.error
                return result
            if decision.action is EscapeAction.BACK and not self.is_first:
                if self.back():
                    result.handled = True
                    result.action = "back"
                    result.announcement = decision.announce or "Previous step"
                    return result
                result.handled = True
                result.blocked = True
                result.action = "block"
                result.announcement = "Already at the first step"
                return result
            outcome = self.cancel()
            result.handled = True
            result.action = "cancel"
            result.outcome = outcome
            result.close = outcome is not None
            result.blocked = outcome is None
            result.announcement = decision.announce if outcome is not None else (self.state.error or decision.hint)
            return result

        if normalized == "F1":
            if manager is not None:
                inner = manager.handle_key(key)
                result.handled = True
                result.action = "help"
                result.announcement = inner.announcement
                return result
            modal.help_visible = not modal.help_visible
            result.handled = True
            result.action = "help"
            result.announcement = "Inline help shown" if modal.help_visible else "Inline help hidden"
            return result

        if normalized == "?" and not self._field_for_focus(modal):
            modal.help_visible = not modal.help_visible
            result.handled = True
            result.action = "help"
            result.announcement = "Inline help shown" if modal.help_visible else "Inline help hidden"
            return result

        if self.state.busy:
            allowed = {"Tab", "Shift-Tab", "BackTab", "Up", "Down", "PageUp", "PageDown", "Home", "End"}
            result.handled = True
            if normalized in allowed and manager is not None:
                inner = manager.handle_key(key)
                result.action = inner.action or "focus"
                result.value = inner.value
                result.blocked = inner.blocked
                result.announcement = inner.announcement
            else:
                result.blocked = True
                result.action = "block"
                result.announcement = self.state.loading_text or self.spec.loading_text
            return result

        if normalized in ("Tab", "Shift-Tab", "BackTab", "Ctrl-Tab"):
            if manager is not None:
                inner = manager.handle_key(key)
                # Manager's spec focus order may include "input" for single
                # field; keep controller field map aligned.
                modal = self._manager_state() or modal
                result.handled = True
                result.action = "focus"
                result.value = inner.value
                result.announcement = inner.announcement
                self._sync_modal(modal)
                return result
            fields = [item for item in self.current_step.fields if not item.disabled]
            if not fields:
                return result
            keys = [self._field_target(item) for item in fields] + ["next"]
            current = modal.focus
            if current in keys:
                delta = -1 if normalized in ("Shift-Tab", "BackTab") else 1
                nxt = keys[(keys.index(current) + delta) % len(keys)]
            else:
                nxt = keys[0]
            result.handled = True
            result.action = "focus"
            result.value = nxt
            result.announcement = f"Focus: {nxt}"
            modal.focus = nxt
            self._sync_modal(modal)
            return result

        focus = modal.focus
        focus_field = self._field_for_focus(modal)

        if normalized in ("Up", "Down"):
            if focus_field is not None and len([f for f in self.current_step.fields if not f.disabled]) <= 1:
                result.handled = False
                return result
            if manager is not None:
                inner = manager.handle_key(key)
                result.handled = inner.handled
                result.action = inner.action
                result.value = inner.value
                result.announcement = inner.announcement
                self._sync_modal(self._manager_state() or modal)
                return result
            return result

        if normalized in ("Left", "Right"):
            if focus_field is not None:
                self._edit_move(modal, focus_field, -1 if normalized == "Left" else 1)
                result.handled = True
                result.action = "cursor"
                return result
            if manager is not None:
                inner = manager.handle_key(key)
                result.handled = inner.handled
                result.action = inner.action
                result.value = inner.value
                result.announcement = inner.announcement
                self._sync_modal(self._manager_state() or modal)
                return result
            return result

        if normalized in ("Home", "Ctrl-A"):
            if focus_field is not None:
                self._edit_move(modal, focus_field, 0)
                result.handled = True
                result.action = "cursor"
                return result
            if manager is not None:
                inner = manager.handle_key(key)
                result.handled = inner.handled
                result.action = inner.action
                result.value = inner.value
                result.announcement = inner.announcement
                return result
            return result

        if normalized in ("End", "Ctrl-E"):
            if focus_field is not None:
                self._edit_move(modal, focus_field, 10000)
                result.handled = True
                result.action = "cursor"
                return result
            if manager is not None:
                inner = manager.handle_key(key)
                result.handled = inner.handled
                result.action = inner.action
                result.value = inner.value
                result.announcement = inner.announcement
                return result
            return result

        if normalized in ("PageUp", "PageDown"):
            modal.scroll = max(0, modal.scroll + (-5 if normalized == "PageUp" else 5))
            result.handled = True
            result.action = "scroll"
            result.value = str(modal.scroll)
            return result

        if normalized == "Ctrl-U":
            if focus_field is not None:
                self.state.values[focus_field.key] = ""
                self._cursors[focus_field.key] = 0
                self.state.field_errors.pop(focus_field.key, None)
                self._sync_modal(modal)
                result.handled = True
                result.action = "input"
                return result
            return result

        if normalized == "Backspace":
            if focus_field is not None:
                self._edit_backspace(modal, focus_field)
                result.handled = True
                result.action = "input"
                return result
            return result

        if normalized == "Delete":
            if focus_field is not None:
                self._edit_delete(modal, focus_field)
                result.handled = True
                result.action = "input"
                return result
            return result

        if normalized == "Enter":
            if focus == "back":
                if self.back():
                    result.handled = True
                    result.action = "back"
                    result.announcement = "Previous step"
                else:
                    result.handled = True
                    result.blocked = True
                    result.action = "block"
                    result.announcement = "Already at the first step"
                return result
            if focus == "skip":
                outcome = self.skip()
                result.handled = True
                result.action = "skip"
                result.outcome = outcome
                result.close = outcome is not None
                return result
            if focus == "cancel":
                outcome = self.cancel()
                result.handled = True
                result.action = "cancel"
                result.outcome = outcome
                result.close = outcome is not None
                return result
            outcome = self.next()
            result.handled = True
            result.action = "finish" if outcome is not None else "next"
            result.outcome = outcome
            result.close = outcome is not None
            if outcome is None and (self.state.field_errors or self.state.step_error or self.state.error):
                result.blocked = True
                result.announcement = self.error
            elif outcome is None:
                result.value = str(self.state.step_index)
                result.announcement = self.progress_text
            return result

        if normalized == " ":
            if focus_field is not None:
                self._edit_insert(modal, focus_field, " ")
                result.handled = True
                result.action = "input"
                return result
            if focus == "back":
                return self.handle_key("Enter", manager)
            if focus == "skip":
                outcome = self.skip()
                result.handled = True
                result.action = "skip"
                result.outcome = outcome
                result.close = outcome is not None
                return result
            if focus == "cancel":
                outcome = self.cancel()
                result.handled = True
                result.action = "cancel"
                result.outcome = outcome
                result.close = outcome is not None
                return result
            if focus == "next":
                outcome = self.next()
                result.handled = True
                result.action = "finish" if outcome is not None else "next"
                result.outcome = outcome
                result.close = outcome is not None
                return result
            return result

        if len(normalized) == 1 and normalized.isprintable():
            item = focus_field or self._first_enabled_field()
            if item is None:
                return result
            if focus_field is None:
                self._focus_field(modal, item, manager)
            self._edit_insert(modal, item, normalized)
            result.handled = True
            result.action = "input"
            return result

        return result

    def after_key(self, manager: Any = None) -> None:
        """Refresh wizard-field metadata after external focus movement."""

        self._sync_modal()

    def handle_mouse(self, event: MouseEvent, columns: int, rows: int, manager: Any = None) -> MouseResult:
        modal = self._manager_state()
        if modal is None:
            modal = self._build_modal_state()
        geo = modal_layout(columns, rows, modal.spec)
        if event.is_wheel:
            new_scroll = max(0, modal.scroll + event.wheel_delta)
            modal.scroll = new_scroll
            return MouseResult(handled=True, hit=HitKind.BODY, action="scroll", scroll=new_scroll, value=str(new_scroll))
        hit = geometry_hit(geo, event.x, event.y)
        if event.button is MouseButton.MOVE or event.action in ("hover", "move"):
            modal.hover = hit.value if hit.kind in (HitKind.BUTTON, HitKind.INPUT) else ""
            return MouseResult(handled=hit.is_inside, hit=hit.kind, value=hit.value, action="hover")
        if event.button is not MouseButton.LEFT:
            return MouseResult(
                handled=hit.is_inside,
                hit=hit.kind,
                value=hit.value,
                action="ignored",
                blocked=not hit.is_inside,
            )
        if hit.kind is HitKind.OUTSIDE:
            decision = resolve_backdrop_click(self._escape_context(modal))
            if decision.close:
                outcome = self.cancel()
                return MouseResult(
                    handled=True,
                    hit=hit.kind,
                    action="cancel",
                    outcome=outcome,
                    close=outcome is not None,
                    blocked=outcome is None,
                    announcement=decision.announce or self.state.error,
                )
            return MouseResult(
                handled=True,
                hit=hit.kind,
                action="block",
                blocked=True,
                announcement=decision.announce or decision.hint,
            )
        if hit.kind is HitKind.CLOSE:
            outcome = self.cancel()
            return MouseResult(
                handled=True,
                hit=hit.kind,
                action="cancel",
                outcome=outcome,
                close=outcome is not None,
                blocked=outcome is None,
                announcement="Cancelled" if outcome is not None else self.state.error,
            )
        if hit.kind is HitKind.INPUT:
            if manager is not None:
                manager.focus("input")
            modal.focus = "input"
            self._sync_modal(modal)
            return MouseResult(handled=True, hit=hit.kind, value="input", action="focus")
        if hit.kind is HitKind.BUTTON:
            value = hit.value
            button = modal.spec.button(value)
            if button is not None and button.disabled:
                return MouseResult(
                    handled=True,
                    hit=hit.kind,
                    value=value,
                    action="block",
                    blocked=True,
                    announcement=f"{button.label} disabled: {button.disabled_reason or 'unavailable'}",
                )
            if manager is not None:
                manager.focus(value)
            modal.focus = value
            if value == "back":
                if self.back():
                    return MouseResult(handled=True, hit=hit.kind, value=value, action="back")
                return MouseResult(handled=True, hit=hit.kind, value=value, action="block", blocked=True, announcement="Already at the first step")
            if value == "skip":
                outcome = self.skip()
                return MouseResult(
                    handled=True,
                    hit=hit.kind,
                    value=value,
                    action="skip",
                    outcome=outcome,
                    close=outcome is not None,
                )
            if value == "cancel":
                outcome = self.cancel()
                return MouseResult(
                    handled=True,
                    hit=hit.kind,
                    value=value,
                    action="cancel",
                    outcome=outcome,
                    close=outcome is not None,
                    blocked=outcome is None,
                    announcement=self.state.error if outcome is None else "Cancelled",
                )
            if value == "next":
                outcome = self.next()
                return MouseResult(
                    handled=True,
                    hit=hit.kind,
                    value=value,
                    action="finish" if outcome is not None else "next",
                    outcome=outcome,
                    close=outcome is not None,
                    blocked=outcome is None and bool(self.state.error),
                    announcement=self.state.error if outcome is None else "",
                )
            return MouseResult(handled=True, hit=hit.kind, value=value, action="focus")
        if hit.kind is HitKind.BODY:
            # Clicking the body focuses the first editable field when present.
            item = self._first_enabled_field()
            if item is not None:
                self._focus_field(modal, item, manager)
                return MouseResult(handled=True, hit=hit.kind, value=item.key, action="focus")
            return MouseResult(handled=True, hit=hit.kind, action="click")
        return MouseResult(handled=True, hit=hit.kind, value=hit.value, action="click")

    def accessible_summary(self) -> dict[str, Any]:
        modal = self._manager_state()
        return {
            "name": self.spec.title,
            "step": self.current_step.title,
            "progress": self.progress_text,
            "status": self.state.status.value,
            "busy": self.state.busy,
            "error": self.error,
            "field_errors": dict(self.state.field_errors),
            "help": self.help_text,
            "rail": self.step_rail(),
            "focus": modal.focus if modal is not None else "",
        }


def current_step_skippable(step: WizardStep) -> bool:
    return bool(step.skippable)


def wizard_spec(
    title: str,
    steps: Sequence[WizardStep | Mapping[str, Any]],
    **kwargs: Any,
) -> WizardSpec:
    """Convenience factory accepting step mappings or WizardStep objects."""

    return WizardSpec(title=title, steps=tuple(steps), **kwargs)


def onboarding_wizard(
    title: str,
    steps: Sequence[Mapping[str, Any]],
    **kwargs: Any,
) -> WizardController:
    """Build a controller from simple step dicts for onboarding-style flows."""

    return WizardController(wizard_spec(title, tuple(WizardStep(**dict(step)) for step in steps), **kwargs))


__all__ = [
    "WizardController",
    "WizardField",
    "WizardSpec",
    "WizardState",
    "WizardStep",
    "onboarding_wizard",
    "wizard_spec",
]
