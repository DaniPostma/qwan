"""Escape and interrupt semantics for Studio overlays.

Rules follow docs/spec/studio-design.md §4.6 and §11.7:

* ``Esc`` never quits Studio.
* An active filter clears first; a second ``Esc`` closes the overlay.
* A wizard goes back one step until the first step, then cancels.
* Destructive confirmations and prompts cancel without executing.
* Non-dismissible dialogs block escape and explain why.
* A running action blocks escape until it resolves, unless explicitly allowed.
* Clicking the scrim closes palette/help/notifications/sheets/drawers and is
  ignored for confirm/prompt unless ``close_on_backdrop`` is opted in.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Optional


class EscapeAction(str, Enum):
    """Resolved result of one Escape/Ctrl-C/backdrop event."""

    CLEAR_FILTER = "clear_filter"
    BACK = "back"
    CANCEL = "cancel"
    CLOSE = "close"
    BLOCK = "block"
    PASS = "pass"


@dataclass(frozen=True)
class EscapeContext:
    """Snapshot of the active surface used for escape resolution."""

    kind: str = "modal"
    dismissible: bool = True
    busy: bool = False
    allow_busy_cancel: bool = False
    busy_label: str = "Working…"
    filter_text: str = ""
    wizard_step: int = 0
    wizard_steps: int = 1
    pending_writes: bool = False
    close_on_backdrop: bool = False
    layer: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "kind", str(self.kind or "modal"))
        object.__setattr__(self, "wizard_step", max(0, int(self.wizard_step)))
        object.__setattr__(self, "wizard_steps", max(1, int(self.wizard_steps)))
        object.__setattr__(self, "filter_text", str(self.filter_text or ""))
        object.__setattr__(self, "busy_label", str(self.busy_label or "Working…"))

    @property
    def is_wizard(self) -> bool:
        return self.kind in ("wizard", "onboarding") or self.wizard_steps > 1

    @classmethod
    def from_modal(
        cls,
        state: Any,
        *,
        filter_text: str = "",
    ) -> "EscapeContext":
        spec = state.spec
        return cls(
            kind=spec.kind,
            dismissible=spec.dismissible,
            busy=state.is_busy,
            busy_label=spec.busy_label,
            filter_text=filter_text or state.filter_text,
            wizard_step=int(spec.meta.get("step_index", 0)) if isinstance(spec.meta, dict) else 0,
            wizard_steps=int(spec.meta.get("step_count", 1)) if isinstance(spec.meta, dict) else 1,
            pending_writes=bool(spec.meta.get("pending_writes", False))
            if isinstance(spec.meta, dict)
            else False,
            close_on_backdrop=bool(spec.close_on_backdrop),
            layer=spec.layer.value if hasattr(spec.layer, "value") else str(spec.layer),
        )


@dataclass(frozen=True)
class EscapeDecision:
    """Deterministic handling result for one escape-like event."""

    action: EscapeAction
    close: bool = False
    announce: str = ""
    hint: str = ""
    requires_confirmation: bool = False
    original_key: str = "Esc"

    @property
    def handled(self) -> bool:
        return self.action is not EscapeAction.PASS

    @property
    def keeps_open(self) -> bool:
        return not self.close

    @property
    def blocked(self) -> bool:
        return self.action is EscapeAction.BLOCK


def _close_action(kind: str) -> EscapeAction:
    if kind in ("confirm", "input", "prompt", "error", "wizard", "onboarding"):
        return EscapeAction.CANCEL
    return EscapeAction.CLOSE


def resolve_escape(context: EscapeContext, *, key: str = "Esc") -> EscapeDecision:
    """Resolve Esc semantics for the active surface."""

    if context.filter_text:
        return EscapeDecision(
            EscapeAction.CLEAR_FILTER,
            close=False,
            announce="Filter cleared",
            hint="Esc again to close",
            original_key=key,
        )
    if context.busy and not context.allow_busy_cancel:
        return EscapeDecision(
            EscapeAction.BLOCK,
            close=False,
            announce=f"{context.busy_label} · Esc disabled until the action finishes",
            hint="Wait for the action to finish",
            original_key=key,
        )
    if context.is_wizard and context.wizard_step > 0:
        if context.pending_writes:
            return EscapeDecision(
                EscapeAction.BLOCK,
                close=False,
                announce="Pending changes · confirm discard before leaving",
                hint="Finish or cancel the pending write",
                requires_confirmation=True,
                original_key=key,
            )
        return EscapeDecision(
            EscapeAction.BACK,
            close=False,
            announce="Previous step",
            hint="Esc again at the first step to cancel",
            original_key=key,
        )
    if not context.dismissible:
        return EscapeDecision(
            EscapeAction.BLOCK,
            close=False,
            announce="This dialog cannot be dismissed yet",
            hint="Choose an available action to continue",
            original_key=key,
        )
    action = _close_action(context.kind)
    return EscapeDecision(
        action,
        close=True,
        announce="Cancelled" if action is EscapeAction.CANCEL else "Closed",
        original_key=key,
    )


def resolve_interrupt(context: EscapeContext, *, key: str = "Ctrl-C") -> EscapeDecision:
    """Resolve Ctrl-C inside a modal/overlay.

    Modal Ctrl-C closes (same as Esc); an active filter clears first.  While a
    modal action is busy the trap blocks rather than abandoning it silently.
    Outside a modal, the shell handles job cancellation / armed quit itself.
    """

    return resolve_escape(context, key=key)


def resolve_backdrop_click(context: EscapeContext) -> EscapeDecision:
    """Resolve a click on the scrim outside the overlay frame."""

    if context.busy and not context.allow_busy_cancel:
        return EscapeDecision(
            EscapeAction.BLOCK,
            close=False,
            hint="The action is still running",
            original_key="Click",
        )
    if context.kind in ("confirm", "input", "prompt", "error") and not context.close_on_backdrop:
        return EscapeDecision(
            EscapeAction.BLOCK,
            close=False,
            hint="Choose an action to continue",
            original_key="Click",
        )
    if not context.dismissible:
        return EscapeDecision(
            EscapeAction.BLOCK,
            close=False,
            hint="This dialog cannot be dismissed",
            original_key="Click",
        )
    action = _close_action(context.kind)
    return EscapeDecision(
        action,
        close=True,
        announce="Cancelled" if action is EscapeAction.CANCEL else "Closed",
        original_key="Click",
    )


def resolve_back_key(context: EscapeContext) -> EscapeDecision:
    """Resolve an explicit Back button/action in a wizard or sheet."""

    if context.is_wizard and context.wizard_step > 0 and not context.busy:
        return EscapeDecision(
            EscapeAction.BACK,
            close=False,
            announce="Previous step",
            original_key="Back",
        )
    return EscapeDecision(EscapeAction.BLOCK, close=False, hint="Already at the first step", original_key="Back")


class EscapeRouter:
    """Small stateful wrapper that records the last decision/announcement."""

    def __init__(self) -> None:
        self.last_decision: Optional[EscapeDecision] = None
        self.announcement: str = ""

    def _record(self, decision: EscapeDecision) -> EscapeDecision:
        self.last_decision = decision
        if decision.announce:
            self.announcement = decision.announce
        return decision

    def handle_escape(self, context: EscapeContext) -> EscapeDecision:
        return self._record(resolve_escape(context, key="Esc"))

    def handle_interrupt(self, context: EscapeContext) -> EscapeDecision:
        return self._record(resolve_interrupt(context, key="Ctrl-C"))

    def handle_backdrop(self, context: EscapeContext) -> EscapeDecision:
        return self._record(resolve_backdrop_click(context))

    def handle_back(self, context: EscapeContext) -> EscapeDecision:
        return self._record(resolve_back_key(context))

    def handle_key(self, key: str, context: EscapeContext) -> Optional[EscapeDecision]:
        if key in ("Esc", "Escape"):
            return self.handle_escape(context)
        if key in ("Ctrl-C", "ctrl+c", "Ctrl+C"):
            return self.handle_interrupt(context)
        if key == "Back":
            return self.handle_back(context)
        return None

    def clear_announcement(self) -> None:
        self.announcement = ""


__all__ = [
    "EscapeAction",
    "EscapeContext",
    "EscapeDecision",
    "EscapeRouter",
    "resolve_back_key",
    "resolve_backdrop_click",
    "resolve_escape",
    "resolve_interrupt",
]
