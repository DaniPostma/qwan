"""Modal specifications, focus trap, input editing, and queue management.

Only one modal is active at a time.  Destructive confirmations focus Cancel
by default; input modals validate before submitting and show errors in words
as well as color.  Rendering lives in :mod:`components`; this module is pure
state.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Callable, Optional, Sequence

from .models import DEFAULT_ONBOARDING_STEPS, Tone


@dataclass(frozen=True)
class ModalButton:
    """A footer button in a modal."""

    label: str
    value: str
    primary: bool = False
    danger: bool = False
    disabled: bool = False
    hint: str = ""


@dataclass(frozen=True)
class ModalSpec:
    """Declarative description of a modal dialog."""

    kind: str
    title: str
    body: str = ""
    eyebrow: str = ""
    buttons: tuple[ModalButton, ...] = ()
    default_focus: str = ""
    danger: bool = False
    has_input: bool = False
    input_label: str = ""
    input_value: str = ""
    input_placeholder: str = ""
    input_error: str = ""
    input_validator: Optional[Callable[[str], Optional[str]]] = None
    footer_hints: tuple[tuple[str, str], ...] = ()
    meta: dict[str, Any] = field(default_factory=dict)
    dismissible: bool = True

    def __post_init__(self) -> None:
        object.__setattr__(self, "buttons", tuple(self.buttons))
        object.__setattr__(self, "footer_hints", tuple(self.footer_hints))

    @property
    def focus_order(self) -> tuple[str, ...]:
        order: list[str] = []
        if self.has_input:
            order.append("input")
        for button in self.buttons:
            if not button.disabled:
                order.append(button.value)
        return tuple(order)

    @property
    def resolved_default_focus(self) -> str:
        order = self.focus_order
        if not order:
            return ""
        if self.default_focus and self.default_focus in order:
            return self.default_focus
        if self.danger:
            for button in self.buttons:
                if button.value in ("cancel", "close") and not button.disabled:
                    return button.value
        if self.has_input:
            return "input"
        for button in self.buttons:
            if button.primary and not button.disabled:
                return button.value
        return order[0]

    def button(self, value: str) -> Optional[ModalButton]:
        for button in self.buttons:
            if button.value == value:
                return button
        return None


@dataclass
class ModalState:
    """Live state of the active modal."""

    spec: ModalSpec
    focus: str = ""
    input_value: str = ""
    input_error: str = ""
    scroll: int = 0
    cursor: int = 0

    def __post_init__(self) -> None:
        if not self.focus:
            self.focus = self.spec.resolved_default_focus
        if not self.input_value:
            self.input_value = self.spec.input_value
        if not self.input_error:
            self.input_error = self.spec.input_error
        if self.input_value:
            self.cursor = len(self.input_value)


@dataclass(frozen=True)
class ModalOutcome:
    """Result of activating or cancelling a modal."""

    kind: str
    action: str
    value: str = ""
    payload: Any = None


def confirm_spec(
    title: str,
    body: str,
    *,
    confirm_label: str = "Confirm",
    cancel_label: str = "Cancel",
    destructive: bool = True,
    eyebrow: str = "",
    meta: Optional[dict[str, Any]] = None,
) -> ModalSpec:
    return ModalSpec(
        kind="confirm",
        title=title,
        body=body,
        eyebrow=eyebrow,
        danger=destructive,
        buttons=(
            ModalButton(cancel_label, "cancel"),
            ModalButton(confirm_label, "confirm", primary=not destructive, danger=destructive),
        ),
        default_focus="cancel" if destructive else "confirm",
        footer_hints=(("Enter", "confirm" if not destructive else "choose"), ("Esc", "cancel")),
        meta=dict(meta or {}),
    )


def input_spec(
    title: str,
    label: str,
    *,
    value: str = "",
    placeholder: str = "",
    body: str = "",
    confirm_label: str = "Save",
    validator: Optional[Callable[[str], Optional[str]]] = None,
    eyebrow: str = "",
    meta: Optional[dict[str, Any]] = None,
) -> ModalSpec:
    return ModalSpec(
        kind="input",
        title=title,
        body=body,
        eyebrow=eyebrow,
        has_input=True,
        input_label=label,
        input_value=value,
        input_placeholder=placeholder,
        input_validator=validator,
        buttons=(
            ModalButton("Cancel", "cancel"),
            ModalButton(confirm_label, "submit", primary=True),
        ),
        default_focus="input",
        footer_hints=(("Enter", "submit"), ("Esc", "cancel")),
        meta=dict(meta or {}),
    )


def help_spec() -> ModalSpec:
    return ModalSpec(
        kind="help",
        title="Help & keybindings",
        body="",
        buttons=(ModalButton("Close", "close"),),
        default_focus="close",
        footer_hints=(("↑↓", "move"), ("/", "filter"), ("Esc", "close")),
    )


def notifications_spec() -> ModalSpec:
    return ModalSpec(
        kind="notifications",
        title="Notifications",
        body="",
        buttons=(
            ModalButton("Clear", "clear"),
            ModalButton("Close", "close", primary=True),
        ),
        default_focus="close",
        footer_hints=(("Enter", "select"), ("Esc", "close")),
    )


def onboarding_spec(step_index: int = 0) -> ModalSpec:
    index = max(0, min(int(step_index), len(DEFAULT_ONBOARDING_STEPS) - 1))
    step = DEFAULT_ONBOARDING_STEPS[index]
    is_last = index == len(DEFAULT_ONBOARDING_STEPS) - 1
    buttons: list[ModalButton] = []
    if not is_last:
        buttons.append(ModalButton("Skip", "skip"))
    buttons.append(
        ModalButton(
            step.action_label or ("Finish" if is_last else "Next"),
            "next",
            primary=True,
        )
    )
    return ModalSpec(
        kind="onboarding",
        title=step.title,
        body=step.body,
        eyebrow=f"Step {index + 1} of {len(DEFAULT_ONBOARDING_STEPS)}",
        buttons=tuple(buttons),
        default_focus="next",
        footer_hints=(
            ("Enter", step.action_label or "next"),
            ("Esc", "skip" if not is_last else "close"),
        ),
        meta={"step_index": index, "step_id": step.id, "hint": step.hint},
    )


def error_spec(title: str, body: str, *, action_label: str = "Close") -> ModalSpec:
    return ModalSpec(
        kind="error",
        title=title,
        body=body,
        danger=True,
        buttons=(ModalButton(action_label, "close", primary=True),),
        default_focus="close",
        footer_hints=(("Esc", "close"),),
    )


class ModalManager:
    """One active modal with a queue and focus trap."""

    def __init__(self) -> None:
        self.active: Optional[ModalState] = None
        self.queue: list[ModalSpec] = []
        self.history: list[ModalOutcome] = []

    @property
    def is_open(self) -> bool:
        return self.active is not None

    @property
    def kind(self) -> str:
        return self.active.spec.kind if self.active is not None else ""

    def open(self, spec: ModalSpec) -> bool:
        """Open *spec*; returns False when it was queued behind an active modal."""

        if self.active is not None:
            self.queue.append(spec)
            return False
        self.active = ModalState(spec=spec)
        return True

    def next_queued(self) -> Optional[ModalState]:
        if self.active is not None or not self.queue:
            return None
        spec = self.queue.pop(0)
        self.active = ModalState(spec=spec)
        return self.active

    def replace(self, spec: ModalSpec) -> ModalState:
        """Replace the active modal (used for palette → confirm transitions)."""

        self.active = ModalState(spec=spec)
        return self.active

    def close(self, action: str = "cancel", value: str = "") -> Optional[ModalOutcome]:
        if self.active is None:
            return None
        spec = self.active.spec
        outcome = ModalOutcome(kind=spec.kind, action=action, value=value, payload=spec.meta)
        self.history.append(outcome)
        self.active = None
        return outcome

    def cancel(self) -> Optional[ModalOutcome]:
        if self.active is None:
            return None
        if not self.active.spec.dismissible:
            return None
        return self.close("cancel")

    # -- focus -------------------------------------------------------------

    def move_focus(self, delta: int) -> str:
        state = self.active
        if state is None:
            return ""
        order = state.spec.focus_order
        if not order:
            state.focus = ""
            return ""
        if state.focus not in order:
            state.focus = order[0]
            return state.focus
        index = (order.index(state.focus) + int(delta)) % len(order)
        state.focus = order[index]
        return state.focus

    def focus(self, value: str) -> str:
        state = self.active
        if state is None:
            return ""
        if value in state.spec.focus_order:
            state.focus = value
        return state.focus

    # -- input editing -----------------------------------------------------

    def _require_input(self) -> Optional[ModalState]:
        state = self.active
        if state is None or not state.spec.has_input:
            return None
        return state

    def set_input(self, value: str) -> None:
        state = self._require_input()
        if state is None:
            return
        state.input_value = str(value)
        state.cursor = len(state.input_value)
        state.input_error = ""

    def insert_text(self, text: str) -> None:
        state = self._require_input()
        if state is None:
            return
        cursor = max(0, min(state.cursor, len(state.input_value)))
        state.input_value = state.input_value[:cursor] + str(text) + state.input_value[cursor:]
        state.cursor = cursor + len(str(text))
        state.input_error = ""

    def backspace(self) -> None:
        state = self._require_input()
        if state is None or state.cursor <= 0:
            return
        cursor = state.cursor
        state.input_value = state.input_value[: cursor - 1] + state.input_value[cursor:]
        state.cursor = cursor - 1
        state.input_error = ""

    def delete(self) -> None:
        state = self._require_input()
        if state is None or state.cursor >= len(state.input_value):
            return
        cursor = state.cursor
        state.input_value = state.input_value[:cursor] + state.input_value[cursor + 1 :]
        state.input_error = ""

    def move_cursor(self, delta: int) -> None:
        state = self._require_input()
        if state is None:
            return
        if delta == 0:
            state.cursor = 0
        elif abs(delta) >= 1000:
            state.cursor = len(state.input_value)
        else:
            state.cursor = max(0, min(len(state.input_value), state.cursor + int(delta)))

    def scroll(self, delta: int, *, maximum: int = 1000) -> int:
        state = self.active
        if state is None:
            return 0
        state.scroll = max(0, min(maximum, state.scroll + int(delta)))
        return state.scroll

    # -- activation --------------------------------------------------------

    def activate(self) -> Optional[ModalOutcome]:
        """Activate the focused control; returns None on validation failure."""

        state = self.active
        if state is None:
            return None
        focus = state.focus
        if state.spec.has_input and focus in ("input", "submit"):
            value = state.input_value
            validator = state.spec.input_validator
            if validator is not None:
                try:
                    error = validator(value)
                except Exception as exc:
                    error = str(exc) or "Invalid value"
                if error:
                    state.input_error = str(error)
                    return None
            return self.close("submit", value)
        if not focus:
            return None
        button = state.spec.button(focus)
        if button is not None and button.disabled:
            return None
        if focus in ("cancel", "close", "skip"):
            return self.close(focus)
        return self.close(focus)

    def submit_input(self) -> Optional[ModalOutcome]:
        state = self._require_input()
        if state is None:
            return None
        state.focus = "input"
        return self.activate()


__all__ = [
    "ModalButton",
    "ModalManager",
    "ModalOutcome",
    "ModalSpec",
    "ModalState",
    "confirm_spec",
    "error_spec",
    "help_spec",
    "input_spec",
    "notifications_spec",
    "onboarding_spec",
]
