"""Data models for the Studio modal and overlay system.

This module is pure Python (standard library only) so dialogs, focus traps,
wizards, and overlay managers can be imported without Rich or Textual.  The
public types preserve the Run 3 ``studio.shell.modals`` contract while adding
Run 4 overlay state (backdrop, busy/error state, inline help, accessibility
strings, and stack-aware frames).

Colour never carries meaning alone: every status is represented by a word
(``working``, ``error``, ``empty``) in addition to any glyph or tone.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Optional, Sequence


class ModalKind(str, Enum):
    """Canonical modal kinds; arbitrary string kinds remain accepted."""

    CONFIRM = "confirm"
    INPUT = "input"
    PROMPT = "prompt"
    HELP = "help"
    NOTIFICATIONS = "notifications"
    ONBOARDING = "onboarding"
    WIZARD = "wizard"
    ERROR = "error"
    SHEET = "sheet"
    DRAWER = "drawer"
    CUSTOM = "custom"


class OverlayLayer(str, Enum):
    """Elevation/z layers from docs/spec/studio-design.md §2.6."""

    BASE = "base"
    DRAWER = "drawer"
    SHEET = "sheet"
    POPOVER = "popover"
    MODAL = "modal"
    CONFIRM = "confirm"
    PROMPT = "prompt"
    WIZARD = "wizard"
    TOAST = "toast"
    TOOLTIP = "tooltip"

    @property
    def z(self) -> int:
        return {
            OverlayLayer.BASE: 0,
            OverlayLayer.DRAWER: 3,
            OverlayLayer.SHEET: 3,
            OverlayLayer.POPOVER: 3,
            OverlayLayer.MODAL: 4,
            OverlayLayer.CONFIRM: 4,
            OverlayLayer.PROMPT: 4,
            OverlayLayer.WIZARD: 4,
            OverlayLayer.TOAST: 5,
            OverlayLayer.TOOLTIP: 5,
        }[self]

    @property
    def traps_focus(self) -> bool:
        return self in {
            OverlayLayer.MODAL,
            OverlayLayer.CONFIRM,
            OverlayLayer.PROMPT,
            OverlayLayer.WIZARD,
        }


class BackdropMode(str, Enum):
    """How an overlay treats the content behind it."""

    SCRIM = "scrim"
    DIM = "dim"
    BLOCK = "block"
    NONE = "none"


class DialogStatus(str, Enum):
    """Lifecycle state for confirm, prompt, and wizard surfaces."""

    IDLE = "idle"
    BUSY = "busy"
    ERROR = "error"
    SUCCESS = "success"
    CANCELLED = "cancelled"


@dataclass(frozen=True)
class ModalButton:
    """A footer button in a modal.

    The first six fields match the Run 3 dataclass in order.  Additional Run 4
    fields are optional and default to ``False``/empty so existing positional
    construction keeps working.
    """

    label: str
    value: str
    primary: bool = False
    danger: bool = False
    disabled: bool = False
    hint: str = ""
    shortcut: str = ""
    loading: bool = False
    aria_label: str = ""
    disabled_reason: str = ""
    variant: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "label", str(self.label))
        object.__setattr__(self, "value", str(self.value))
        object.__setattr__(self, "hint", str(self.hint or ""))
        object.__setattr__(self, "shortcut", str(self.shortcut or ""))
        object.__setattr__(self, "aria_label", str(self.aria_label or ""))
        object.__setattr__(self, "disabled_reason", str(self.disabled_reason or ""))
        object.__setattr__(self, "variant", str(self.variant or ""))

    @property
    def accessible_name(self) -> str:
        if self.aria_label:
            return self.aria_label
        if self.loading:
            return f"{self.label}, working"
        if self.disabled:
            reason = self.disabled_reason or "unavailable"
            return f"{self.label}, disabled: {reason}"
        return self.label

    @property
    def display_label(self) -> str:
        if self.loading:
            return "Working…"
        return self.label


@dataclass(frozen=True)
class ModalSpec:
    """Declarative description of a modal dialog.

    Run 3 callers construct this with ``kind, title, body`` plus optional
    buttons/input configuration.  Run 4 adds backdrop, layer, error, busy,
    inline-help, and accessibility fields without changing positional order.
    """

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
    # -- Run 4 additions ---------------------------------------------------
    layer: OverlayLayer = OverlayLayer.MODAL
    backdrop: BackdropMode = BackdropMode.SCRIM
    help_text: str = ""
    input_help: str = ""
    input_required: bool = False
    busy: bool = False
    busy_label: str = "Working…"
    error: str = ""
    error_code: str = ""
    consequence: str = ""
    reversible: Optional[bool] = None
    max_width: Optional[int] = None
    close_on_backdrop: bool = False
    loading_text: str = ""
    empty_text: str = ""
    aria_label: str = ""
    aria_description: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "kind", str(self.kind))
        object.__setattr__(self, "title", str(self.title))
        object.__setattr__(self, "body", str(self.body or ""))
        object.__setattr__(self, "eyebrow", str(self.eyebrow or ""))
        object.__setattr__(
            self,
            "buttons",
            tuple(b if isinstance(b, ModalButton) else ModalButton(**b) for b in self.buttons or ()),
        )
        object.__setattr__(self, "footer_hints", tuple(tuple(h) for h in (self.footer_hints or ())))
        object.__setattr__(self, "meta", dict(self.meta or {}))
        if isinstance(self.layer, str) and not isinstance(self.layer, OverlayLayer):
            object.__setattr__(self, "layer", OverlayLayer(self.layer))
        if isinstance(self.backdrop, str) and not isinstance(self.backdrop, BackdropMode):
            object.__setattr__(self, "backdrop", BackdropMode(self.backdrop))
        object.__setattr__(self, "input_label", str(self.input_label or ""))
        object.__setattr__(self, "input_value", str(self.input_value or ""))
        object.__setattr__(self, "input_placeholder", str(self.input_placeholder or ""))
        object.__setattr__(self, "input_error", str(self.input_error or ""))
        object.__setattr__(self, "help_text", str(self.help_text or ""))
        object.__setattr__(self, "input_help", str(self.input_help or ""))
        object.__setattr__(self, "busy_label", str(self.busy_label or "Working…"))
        object.__setattr__(self, "error", str(self.error or ""))
        object.__setattr__(self, "error_code", str(self.error_code or ""))
        object.__setattr__(self, "consequence", str(self.consequence or ""))
        object.__setattr__(self, "aria_label", str(self.aria_label or self.title))
        object.__setattr__(self, "aria_description", str(self.aria_description or self.body))

    @property
    def is_destructive(self) -> bool:
        return bool(self.danger or any(button.danger for button in self.buttons))

    @property
    def is_busy(self) -> bool:
        return bool(self.busy or any(button.loading for button in self.buttons))

    @property
    def focus_order(self) -> tuple[str, ...]:
        """Enabled focus targets in visual order (used by the focus trap)."""

        order: list[str] = []
        if self.has_input:
            order.append("input")
        for button in self.buttons:
            if not button.disabled:
                order.append(button.value)
        return tuple(order)

    @property
    def all_focus_targets(self) -> tuple[str, ...]:
        """All focus targets including disabled ones (for explanation)."""

        order: list[str] = []
        if self.has_input:
            order.append("input")
        for button in self.buttons:
            order.append(button.value)
        return tuple(order)

    @property
    def resolved_default_focus(self) -> str:
        order = self.focus_order
        if not order:
            return ""
        if self.default_focus and self.default_focus in order:
            return self.default_focus
        if self.is_destructive:
            for value in ("cancel", "close", "back"):
                if value in order:
                    return value
        if self.has_input and "input" in order:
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

    @property
    def accessible_name(self) -> str:
        return self.aria_label or self.title

    @property
    def accessible_description(self) -> str:
        parts = [self.aria_description or self.body]
        if self.consequence and self.consequence not in parts[0]:
            parts.append(self.consequence)
        if self.error:
            parts.append(self.error)
        return " ".join(part.strip() for part in parts if part and part.strip())


@dataclass
class ModalState:
    """Live state of one modal frame."""

    spec: ModalSpec
    focus: str = ""
    input_value: str = ""
    input_error: str = ""
    scroll: int = 0
    cursor: int = 0
    # -- Run 4 additions ---------------------------------------------------
    status: DialogStatus = DialogStatus.IDLE
    busy: bool = False
    error: str = ""
    error_code: str = ""
    help_visible: bool = False
    filter_text: str = ""
    hover: str = ""
    pressed: str = ""
    typed_value: str = ""
    saved_focus: str = ""
    saved_fallback: tuple[str, ...] = ()
    loading_text: str = ""

    def __post_init__(self) -> None:
        if not self.focus:
            self.focus = self.spec.resolved_default_focus
        if not self.input_value:
            self.input_value = self.spec.input_value
        if not self.input_error:
            self.input_error = self.spec.input_error
        if not self.error:
            self.error = self.spec.error
        if not self.error_code:
            self.error_code = self.spec.error_code
        if not self.loading_text:
            self.loading_text = self.spec.loading_text
        if self.busy is False and self.spec.busy:
            self.busy = True
        if self.input_value and self.cursor <= 0:
            self.cursor = len(self.input_value)
        if not self.saved_fallback:
            self.saved_fallback = ("main",)

    @property
    def is_busy(self) -> bool:
        return bool(self.busy or self.spec.busy or self.spec.is_busy)

    @property
    def has_error(self) -> bool:
        return bool(self.error or self.input_error or self.spec.error)

    def normalize_focus(self) -> str:
        """Ensure focus points at an enabled target; fall back safely."""

        order = self.spec.focus_order
        if not order:
            self.focus = ""
            return ""
        if self.focus in order:
            return self.focus
        self.focus = self.spec.resolved_default_focus or order[0]
        return self.focus

    def set_busy(self, busy: bool = True, text: str = "") -> None:
        self.busy = bool(busy)
        if text:
            self.loading_text = text
        self.status = DialogStatus.BUSY if busy else DialogStatus.IDLE
        self.normalize_focus()

    def set_error(self, message: str, code: str = "") -> None:
        self.error = str(message or "")
        if code:
            self.error_code = str(code)
        self.status = DialogStatus.ERROR if self.error else DialogStatus.IDLE
        self.busy = False
        self.normalize_focus()


@dataclass(frozen=True)
class ModalOutcome:
    """Result of activating or cancelling a modal."""

    kind: str
    action: str
    value: str = ""
    payload: Any = None
    status: DialogStatus = DialogStatus.SUCCESS
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "action": self.action,
            "value": self.value,
            "status": self.status.value,
            "error": self.error,
        }


# ---------------------------------------------------------------------------
# Legacy-compatible spec factories
# ---------------------------------------------------------------------------


def confirm_spec(
    title: str,
    body: str,
    *,
    confirm_label: str = "Confirm",
    cancel_label: str = "Cancel",
    destructive: bool = True,
    eyebrow: str = "",
    meta: Optional[dict[str, Any]] = None,
    consequence: str = "",
    reversible: Optional[bool] = None,
    busy: bool = False,
    error: str = "",
    error_code: str = "",
    help_text: str = "",
) -> ModalSpec:
    """Build a confirmation dialog; destructive dialogs focus Cancel."""

    text = body if not consequence or consequence in body else f"{body}\n\n{consequence}".strip()
    return ModalSpec(
        kind=ModalKind.CONFIRM.value,
        title=title,
        body=text,
        eyebrow=eyebrow,
        danger=destructive,
        buttons=(
            ModalButton(cancel_label, "cancel", disabled=busy, disabled_reason="An action is running"),
            ModalButton(
                confirm_label,
                "confirm",
                primary=not destructive,
                danger=destructive,
                disabled=busy,
                loading=busy,
                disabled_reason="An action is running",
            ),
        ),
        default_focus="cancel" if destructive else "confirm",
        footer_hints=(("Enter", "choose"), ("Esc", "cancel")),
        meta=dict(meta or {}),
        layer=OverlayLayer.CONFIRM,
        backdrop=BackdropMode.SCRIM,
        help_text=help_text,
        busy=busy,
        busy_label="Working…",
        error=error,
        error_code=error_code,
        consequence=consequence,
        reversible=reversible,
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
    help_text: str = "",
    input_help: str = "",
    required: bool = False,
    busy: bool = False,
    error: str = "",
    error_code: str = "",
) -> ModalSpec:
    """Build a single-field prompt dialog with inline validation."""

    return ModalSpec(
        kind=ModalKind.INPUT.value,
        title=title,
        body=body,
        eyebrow=eyebrow,
        has_input=True,
        input_label=label,
        input_value=value,
        input_placeholder=placeholder,
        input_validator=validator,
        buttons=(
            ModalButton("Cancel", "cancel", disabled=busy, disabled_reason="An action is running"),
            ModalButton(
                confirm_label,
                "submit",
                primary=True,
                disabled=busy,
                loading=busy,
                disabled_reason="An action is running",
            ),
        ),
        default_focus="input",
        footer_hints=(("Enter", "submit"), ("Esc", "cancel")),
        meta=dict(meta or {}),
        layer=OverlayLayer.PROMPT,
        backdrop=BackdropMode.SCRIM,
        help_text=help_text,
        input_help=input_help,
        input_required=required,
        busy=busy,
        error=error,
        error_code=error_code,
    )


def help_spec() -> ModalSpec:
    return ModalSpec(
        kind=ModalKind.HELP.value,
        title="Help & keybindings",
        body="",
        buttons=(ModalButton("Close", "close"),),
        default_focus="close",
        footer_hints=(("↑↓", "move"), ("/", "filter"), ("Esc", "close")),
        layer=OverlayLayer.MODAL,
        backdrop=BackdropMode.SCRIM,
        help_text="Use / to filter, arrows to move, and Esc to close.",
    )


def notifications_spec() -> ModalSpec:
    return ModalSpec(
        kind=ModalKind.NOTIFICATIONS.value,
        title="Notifications",
        body="",
        buttons=(
            ModalButton("Clear", "clear"),
            ModalButton("Close", "close", primary=True),
        ),
        default_focus="close",
        footer_hints=(("Enter", "select"), ("Esc", "close")),
        layer=OverlayLayer.MODAL,
        backdrop=BackdropMode.SCRIM,
        empty_text="No notifications",
    )


def onboarding_spec(step_index: int = 0, *, step_count: Optional[int] = None) -> ModalSpec:
    from ..models import DEFAULT_ONBOARDING_STEPS

    steps = DEFAULT_ONBOARDING_STEPS
    total = len(steps)
    index = max(0, min(int(step_index), total - 1))
    step = steps[index]
    is_last = index == total - 1
    buttons: list[ModalButton] = []
    if index > 0:
        buttons.append(ModalButton("Back", "back"))
    if not is_last:
        buttons.append(ModalButton("Skip", "skip"))
    buttons.append(
        ModalButton(
            step.action_label or ("Finish" if is_last else "Next"),
            "next",
            primary=True,
        )
    )
    shown_total = int(step_count) if step_count and step_count >= total else total
    return ModalSpec(
        kind=ModalKind.ONBOARDING.value,
        title=step.title,
        body=step.body,
        eyebrow=f"Step {index + 1} of {shown_total}",
        buttons=tuple(buttons),
        default_focus="next",
        footer_hints=(
            ("Enter", step.action_label or "next"),
            ("Esc", "skip" if not is_last else "close"),
        ),
        meta={"step_index": index, "step_id": step.id, "hint": step.hint},
        layer=OverlayLayer.WIZARD,
        backdrop=BackdropMode.SCRIM,
        help_text=step.hint or "Use Enter to continue and Esc to leave setup.",
    )


def error_spec(
    title: str,
    body: str,
    *,
    action_label: str = "Close",
    error_code: str = "",
    retryable: bool = False,
    help_text: str = "",
) -> ModalSpec:
    buttons: list[ModalButton] = []
    if retryable:
        buttons.append(ModalButton("Retry", "retry", primary=True))
    buttons.append(ModalButton(action_label, "close", primary=not retryable))
    return ModalSpec(
        kind=ModalKind.ERROR.value,
        title=title,
        body=body,
        danger=True,
        error=body,
        error_code=error_code,
        buttons=tuple(buttons),
        default_focus="retry" if retryable else "close",
        footer_hints=(("Esc", "close"),),
        layer=OverlayLayer.MODAL,
        backdrop=BackdropMode.SCRIM,
        help_text=help_text or "Press Esc to close. Details are recorded in the local log.",
    )


__all__ = [
    "BackdropMode",
    "DialogStatus",
    "ModalButton",
    "ModalKind",
    "ModalOutcome",
    "ModalSpec",
    "ModalState",
    "OverlayLayer",
    "confirm_spec",
    "error_spec",
    "help_spec",
    "input_spec",
    "notifications_spec",
    "onboarding_spec",
]
