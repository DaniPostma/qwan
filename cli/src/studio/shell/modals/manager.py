"""Modal manager: Run 3 queue compatibility plus Run 4 stacking and routing.

``ModalManager`` keeps the public contract used by ``shell/screens.py``:

* ``open(spec)`` returns ``False`` and queues when a modal is already active.
* ``active``, ``is_open``, ``kind``, ``queue`` and ``history`` are available.
* ``next_queued``, ``replace``, ``close``, ``cancel``, ``move_focus``,
  ``focus``, input editing, ``scroll``, ``activate`` and ``submit_input``
  behave as before.

Run 4 adds nested ``push`` (a child overlay above the current modal while the
parent frame stays mounted), a real focus trap with deterministic restore, Esc
and Ctrl-C resolution through :mod:`escape`, inline help, busy/error states,
and mouse/keyboard dispatch through :func:`handle_key`/``handle_mouse``.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any, Callable, Optional, Sequence

from .backdrop import BackdropTreatment, RenderTier, resolve_backdrop
from .escape import (
    EscapeAction,
    EscapeContext,
    EscapeRouter,
    resolve_backdrop_click,
    resolve_escape,
)
from .focus import FocusRestore, FocusRestoreResult
from .input import (
    HitKind,
    KeyResult,
    MouseButton,
    MouseEvent,
    MouseResult,
    geometry_hit,
    normalize_key,
)
from .layout import ModalGeometry, modal_layout
from .models import (
    DialogStatus,
    ModalOutcome,
    ModalSpec,
    ModalState,
)
from .stack import (
    ModalFrame,
    ModalStack,
    targets_for_spec,
)


class ModalManager:
    """Stack, queue, focus trap, and input router for modal dialogs."""

    def __init__(self) -> None:
        self.stack = ModalStack()
        self.queue: list[ModalSpec] = []
        self.history: list[ModalOutcome] = []
        self.escape = EscapeRouter()
        self.background_focus: str = "main"
        self.background_fallbacks: tuple[str, ...] = ("main",)
        self.focus_lookup: Optional[Callable[[str], bool]] = None
        self.last_restore: Optional[FocusRestoreResult] = None
        self.announcement: str = ""
        self.filter_active: bool = False

    # -- basic state -------------------------------------------------------

    @property
    def active_frame(self) -> Optional[ModalFrame]:
        return self.stack.top

    @property
    def active(self) -> Optional[ModalState]:
        return self.stack.top_state

    @property
    def controller(self) -> Any:
        frame = self.stack.top
        return frame.controller if frame is not None else None

    @property
    def is_open(self) -> bool:
        return self.stack.top is not None

    @property
    def kind(self) -> str:
        return self.stack.top_kind

    @property
    def depth(self) -> int:
        return self.stack.depth

    @property
    def frames(self) -> tuple[ModalFrame, ...]:
        return self.stack.frames

    @property
    def focus_order(self) -> tuple[str, ...]:
        frame = self.stack.top
        return frame.trap.enabled if frame is not None else ()

    def set_focus_context(
        self,
        owner: str = "main",
        fallbacks: Sequence[str] = ("main",),
        *,
        lookup: Optional[Callable[[str], bool]] = None,
    ) -> None:
        """Record the background focus owner to restore after the last modal."""

        self.background_focus = str(owner or "main")
        chain: list[str] = []
        for item in fallbacks or ():
            text = str(item or "")
            if text and text not in chain:
                chain.append(text)
        if "main" not in chain:
            chain.append("main")
        self.background_fallbacks = tuple(chain)
        self.focus_lookup = lookup

    def _focus_exists(self, candidate: str) -> bool:
        if self.focus_lookup is not None:
            try:
                return bool(self.focus_lookup(candidate))
            except Exception:
                return False
        if not candidate:
            return False
        return (
            candidate == self.background_focus
            or candidate == "main"
            or candidate in self.background_fallbacks
        )

    def _saved_for_open(self) -> FocusRestore:
        frame = self.stack.top
        if frame is not None:
            original = frame.state.focus or frame.trap.current or "main"
            return FocusRestore(original, ("main",))
        return FocusRestore(self.background_focus, self.background_fallbacks)

    # -- opening / closing -------------------------------------------------

    def open(
        self,
        spec: ModalSpec,
        *,
        controller: Any = None,
        entry_id: str = "",
    ) -> bool:
        """Open *spec*; returns False when it was queued behind an active modal."""

        if self.active is not None:
            self.queue.append(spec)
            return False
        self._open_frame(
            ModalState(spec=spec),
            saved=self._saved_for_open(),
            controller=controller,
            entry_id=entry_id,
        )
        return True

    def push(
        self,
        spec: ModalSpec,
        *,
        controller: Any = None,
        entry_id: str = "",
    ) -> ModalState:
        """Open a nested modal above the active frame without queuing."""

        state = ModalState(spec=spec)
        frame = self._open_frame(
            state,
            saved=self._saved_for_open(),
            controller=controller,
            entry_id=entry_id,
        )
        return frame.state

    def open_state(
        self,
        state: ModalState,
        *,
        controller: Any = None,
        entry_id: str = "",
        nested: bool = False,
    ) -> ModalState:
        """Open a prebuilt :class:`ModalState` (used by dialog controllers)."""

        saved = self._saved_for_open()
        explicit_fallbacks = state.saved_fallback != ("main",)
        if state.saved_focus or explicit_fallbacks:
            original = state.saved_focus or saved.original
            fallbacks = state.saved_fallback if explicit_fallbacks else saved.fallbacks
            saved = FocusRestore(original, fallbacks)
        frame = self._open_frame(state, saved=saved, controller=controller, entry_id=entry_id)
        if nested and self.stack.depth == 1:
            return frame.state
        return frame.state

    def push_state(
        self,
        state: ModalState,
        *,
        controller: Any = None,
        entry_id: str = "",
    ) -> ModalState:
        """Push a prebuilt state nested above the current frame."""

        return self.open_state(state, controller=controller, entry_id=entry_id, nested=True)

    def _open_frame(
        self,
        state: ModalState,
        *,
        saved: FocusRestore,
        controller: Any = None,
        entry_id: str = "",
    ) -> ModalFrame:
        if controller is not None and hasattr(controller, "attach"):
            attach = getattr(controller, "attach")
            if callable(attach):
                try:
                    attach(state, self)
                except TypeError:
                    attach(state)
        frame = self.stack.push(
            state,
            saved=saved,
            controller=controller,
            entry_id=entry_id,
        )
        self.filter_active = False
        self.announcement = ""
        return frame

    def next_queued(self) -> Optional[ModalState]:
        if self.active is not None or not self.queue:
            return None
        spec = self.queue.pop(0)
        frame = self._open_frame(
            ModalState(spec=spec),
            saved=FocusRestore(self.background_focus, self.background_fallbacks),
        )
        return frame.state

    def replace(
        self,
        spec: ModalSpec,
        *,
        controller: Any = None,
    ) -> ModalState:
        """Replace the active modal (used for palette → confirm transitions)."""

        old = self.stack.top
        if old is None:
            state = ModalState(spec=spec)
            self._open_frame(state, saved=self._saved_for_open(), controller=controller)
            return state
        state = ModalState(spec=spec)
        state.saved_focus = old.saved.original
        state.saved_fallback = old.saved.fallbacks
        return self._replace_frame(old, state, controller=controller)

    def replace_state(
        self,
        state: ModalState,
        *,
        controller: Any = None,
    ) -> ModalState:
        """Replace the active frame with a controller-owned state."""

        old = self.stack.top
        if old is None:
            self._open_frame(state, saved=self._saved_for_open(), controller=controller)
            return state
        if not state.saved_focus:
            state.saved_focus = old.saved.original
        if not state.saved_fallback:
            state.saved_fallback = old.saved.fallbacks
        return self._replace_frame(old, state, controller=controller)

    def _replace_frame(
        self,
        old: ModalFrame,
        state: ModalState,
        *,
        controller: Any = None,
    ) -> ModalState:
        self.stack.pop()
        if controller is not None and hasattr(controller, "attach"):
            attach = getattr(controller, "attach")
            if callable(attach):
                try:
                    attach(state, self)
                except TypeError:
                    attach(state)
        frame = self.stack.push(
            state,
            saved=old.saved,
            controller=controller,
            entry_id=old.entry_id,
        )
        self.filter_active = False
        self.announcement = ""
        return frame.state

    def set_controller(self, controller: Any, *, attach: bool = True) -> None:
        frame = self.stack.top
        if frame is None:
            return None
        frame.controller = controller
        if attach and controller is not None and hasattr(controller, "attach"):
            method = getattr(controller, "attach")
            if callable(method):
                try:
                    method(frame.state, self)
                except TypeError:
                    method(frame.state)
        self._refresh_frame(frame)

    def finish(self, outcome: ModalOutcome) -> Optional[ModalOutcome]:
        """Close the top frame recording a caller-supplied outcome."""

        frame = self.stack.pop()
        if frame is None:
            return None
        return self._after_pop(frame, outcome)

    def close(self, action: str = "cancel", value: str = "") -> Optional[ModalOutcome]:
        frame = self.stack.top
        if frame is None:
            return None
        spec = frame.state.spec
        if action in ("cancel", "dismiss", "close", "skip"):
            status = DialogStatus.CANCELLED if action in ("cancel", "dismiss") else DialogStatus.SUCCESS
        elif action in ("error", "fail"):
            status = DialogStatus.ERROR
        else:
            status = DialogStatus.SUCCESS
        outcome = ModalOutcome(
            kind=spec.kind,
            action=str(action),
            value=str(value or ""),
            payload=spec.meta,
            status=status,
            error=frame.state.error or "",
        )
        self.stack.pop()
        return self._after_pop(frame, outcome)

    def _after_pop(self, frame: ModalFrame, outcome: ModalOutcome) -> ModalOutcome:
        self.history.append(outcome)
        handler = getattr(frame.controller, "handle_outcome", None)
        if callable(handler):
            try:
                handler(outcome)
            except Exception:
                pass
        self._restore_focus(frame)
        self.filter_active = False
        if frame.state.spec.kind == "wizard" or frame.controller is not None:
            self.announcement = ""
        return outcome

    def _restore_focus(self, popped: ModalFrame) -> FocusRestoreResult:
        remaining = self.stack.top
        if remaining is not None:
            before = remaining.trap.enabled
            resolved = popped.saved.resolve(before)
            if resolved.target and resolved.target in before:
                remaining.trap.focus(resolved.target)
                remaining.state.focus = resolved.target
                result = resolved
            else:
                remaining.state.focus = remaining.trap.normalize()
                result = FocusRestoreResult(
                    target=remaining.state.focus or "main",
                    original=popped.saved.original,
                    used_fallback=True,
                    fallback_chain=popped.saved.fallbacks,
                    announced=f"Focus returned to {remaining.state.focus or 'main'}",
                )
            self.last_restore = result
            if result.announced:
                self.announcement = result.announced
            return result
        result = popped.saved.resolve(self._focus_exists)
        self.last_restore = result
        self.background_focus = result.target or "main"
        if result.announced:
            self.announcement = result.announced
        return result

    def cancel(self) -> Optional[ModalOutcome]:
        frame = self.stack.top
        if frame is None:
            return None
        state = frame.state
        context = replace(self._escape_context_for(state), filter_text="")
        decision = resolve_escape(context, key="Esc")
        if decision.action is EscapeAction.BLOCK:
            self.escape.last_decision = decision
            self.announcement = decision.announce or decision.hint
            return None
        if not state.spec.dismissible:
            return None
        return self.close("cancel")

    def clear_queue(self) -> tuple[ModalSpec, ...]:
        queued = tuple(self.queue)
        self.queue.clear()
        return queued

    # -- focus -------------------------------------------------------------

    def _sync_focus(self, frame: ModalFrame) -> str:
        frame.state.focus = frame.trap.current or ""
        return frame.state.focus

    def move_focus(self, delta: int) -> str:
        frame = self.stack.top
        if frame is None:
            return ""
        if not frame.trap.has_enabled:
            frame.state.focus = ""
            return ""
        target = frame.trap.move(int(delta))
        frame.state.focus = target
        self.announcement = self._focus_announcement(frame, target)
        return target

    def next_focus(self) -> str:
        return self.move_focus(1)

    def prev_focus(self) -> str:
        return self.move_focus(-1)

    def focus(self, value: str) -> str:
        frame = self.stack.top
        if frame is None:
            return ""
        if frame.trap.focus(value):
            frame.state.focus = value
            self.announcement = self._focus_announcement(frame, value)
        return frame.state.focus

    def _focus_announcement(self, frame: ModalFrame, target: str) -> str:
        if not target:
            return ""
        if target == "input":
            label = frame.state.spec.input_label or "Input"
            return f"Focus: {label}"
        button = frame.state.spec.button(target)
        if button is not None:
            return f"Focus: {button.accessible_name}"
        focus_target = frame.trap.target(target)
        if focus_target is not None:
            return f"Focus: {focus_target.accessible_name}"
        return f"Focus: {target}"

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
        text = str(text)
        cursor = max(0, min(state.cursor, len(state.input_value)))
        state.input_value = state.input_value[:cursor] + text + state.input_value[cursor:]
        state.cursor = cursor + len(text)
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
        delta = int(delta)
        if delta == 0:
            state.cursor = 0
        elif abs(delta) >= 1000:
            state.cursor = len(state.input_value)
        else:
            state.cursor = max(0, min(len(state.input_value), state.cursor + delta))

    def set_filter(self, text: str) -> None:
        state = self.active
        if state is None:
            return
        state.filter_text = str(text)
        self.filter_active = True

    def clear_filter(self) -> None:
        state = self.active
        if state is not None:
            state.filter_text = ""
        self.filter_active = False

    def scroll(self, delta: int, *, maximum: int = 1000) -> int:
        state = self.active
        if state is None:
            return 0
        state.scroll = max(0, min(int(maximum), state.scroll + int(delta)))
        return state.scroll

    # -- busy / error / help ----------------------------------------------

    def _refresh_frame(self, frame: ModalFrame) -> str:
        focus = frame.trap.current or frame.state.focus
        frame.trap.set_targets(targets_for_spec(frame.state.spec), initial=focus or None)
        if frame.trap.current:
            frame.state.focus = frame.trap.current
        elif frame.state.focus and not frame.trap.has_enabled:
            frame.state.focus = ""
        return frame.state.focus

    def refresh(self) -> str:
        """Recompute focus targets after a controller updates the live spec."""

        frame = self.stack.top
        if frame is None:
            return ""
        return self._refresh_frame(frame)

    def set_busy(self, busy: bool = True, text: str = "") -> bool:
        frame = self.stack.top
        if frame is None:
            return False
        frame.state.set_busy(busy, text)
        if busy:
            frame.state.error = ""
        self._refresh_frame(frame)
        self.announcement = text or frame.state.loading_text or frame.state.spec.busy_label
        return True

    def set_error(self, message: str, code: str = "") -> bool:
        frame = self.stack.top
        if frame is None:
            return False
        frame.state.set_error(message, code)
        self._refresh_frame(frame)
        self.announcement = str(message or "")
        return True

    def clear_error(self) -> bool:
        frame = self.stack.top
        if frame is None:
            return False
        frame.state.error = ""
        frame.state.error_code = ""
        frame.state.input_error = ""
        frame.state.status = DialogStatus.IDLE
        frame.state.busy = False
        self._refresh_frame(frame)
        return True

    def toggle_help(self) -> bool:
        state = self.active
        if state is None:
            return False
        state.help_visible = not state.help_visible
        self.announcement = "Inline help shown" if state.help_visible else "Inline help hidden"
        return state.help_visible

    def show_help(self) -> bool:
        state = self.active
        if state is None:
            return False
        state.help_visible = True
        self.announcement = "Inline help shown"
        return True

    def hide_help(self) -> bool:
        state = self.active
        if state is None:
            return False
        state.help_visible = False
        return True

    # -- activation --------------------------------------------------------

    def _validate_input(self, spec: ModalSpec, value: str) -> Optional[str]:
        if getattr(spec, "input_required", False) and not str(value or "").strip():
            label = spec.input_label or "This field"
            return f"{label} is required"
        validator = spec.input_validator
        if validator is not None:
            try:
                error = validator(value)
            except Exception as exc:
                error = str(exc) or "Invalid value"
            if error:
                return str(error)
        return None

    def activate(self) -> Optional[ModalOutcome]:
        """Activate the focused control; returns None on validation failure."""

        frame = self.stack.top
        if frame is None:
            return None
        state = frame.state
        spec = state.spec
        if state.is_busy:
            self.announcement = state.loading_text or spec.busy_label
            return None
        focus = state.focus
        validate_hook = getattr(frame.controller, "validate_activation", None)
        if callable(validate_hook):
            try:
                hook_error = validate_hook(state, focus)
            except Exception:
                hook_error = None
            if hook_error:
                self.announcement = str(hook_error)
                return None
        if spec.has_input and focus in ("input", "submit"):
            value = state.input_value
            error = self._validate_input(spec, value)
            if error:
                state.input_error = str(error)
                state.status = DialogStatus.ERROR
                self.announcement = str(error)
                return None
            state.status = DialogStatus.SUCCESS
            return self.close("submit", value)
        if not focus:
            return None
        button = spec.button(focus)
        if button is not None:
            if button.loading:
                self.announcement = f"{button.label} · working"
                return None
            if button.disabled:
                reason = button.disabled_reason or "unavailable"
                self.announcement = f"{button.label} disabled: {reason}"
                return None
        if focus.startswith("field:"):
            return None
        if focus in ("cancel", "close", "skip"):
            return self.close(focus)
        if focus in ("submit",) and not spec.has_input:
            return self.close("submit")
        return self.close(focus)

    def submit_input(self) -> Optional[ModalOutcome]:
        state = self._require_input()
        if state is None:
            return None
        state.focus = "input"
        frame = self.stack.top
        if frame is not None:
            frame.trap.focus("input")
        return self.activate()

    # -- keyboard routing --------------------------------------------------

    def _escape_context_for(self, state: ModalState) -> EscapeContext:
        context = EscapeContext.from_modal(state)
        meta = state.spec.meta if isinstance(state.spec.meta, dict) else {}
        allow = bool(meta.get("allow_busy_cancel", False))
        if allow != context.allow_busy_cancel:
            context = replace(context, allow_busy_cancel=allow)
        if meta.get("pending_writes"):
            context = replace(context, pending_writes=True)
        return context

    def handle_key(self, key: Any, *, repeat: bool = False) -> KeyResult:
        """Route one key into the active modal and return a :class:`KeyResult`."""

        frame = self.stack.top
        if frame is None:
            return KeyResult(handled=False, key=str(key))
        normalized = normalize_key(key)
        state = frame.state
        spec = state.spec
        result = KeyResult(key=normalized, repeat=bool(repeat))

        if normalized == "F1":
            toggled = self.toggle_help()
            result.handled = True
            result.action = "help"
            result.announcement = self.announcement
            return result

        # Active filter input (help/notifications search) takes precedence.
        if self.filter_active:
            if normalized in ("Esc", "Escape"):
                decision = self.escape.handle_escape(self._escape_context_for(state))
                if decision.action is EscapeAction.CLEAR_FILTER:
                    self.clear_filter()
                    result.handled = True
                    result.action = "clear_filter"
                    result.announcement = decision.announce
                    return result
                self.filter_active = False
                # Fall through to resolve the same Esc against the modal.
            elif normalized == "Enter":
                self.filter_active = False
                result.handled = True
                result.action = "filter"
                result.announcement = f"Filter: {state.filter_text or 'all'}"
                return result
            elif normalized == "Backspace":
                state.filter_text = state.filter_text[:-1]
                result.handled = True
                result.action = "filter"
                result.announcement = f"Filter: {state.filter_text or 'all'}"
                return result
            elif len(normalized) == 1 and normalized.isprintable():
                state.filter_text += normalized
                result.handled = True
                result.action = "filter"
                result.announcement = f"Filter: {state.filter_text}"
                return result
            elif normalized in ("Tab", "Shift-Tab", "BackTab"):
                self.filter_active = False
            else:
                return result

        # Escape / Ctrl-C / Back resolution.
        if normalized in ("Esc", "Escape", "Ctrl-C") or normalized.startswith("Ctrl-C"):
            context = self._escape_context_for(state)
            if normalized == "Esc" or normalized == "Escape":
                decision = self.escape.handle_escape(context)
            else:
                decision = self.escape.handle_interrupt(context)
            if decision.action is EscapeAction.CLEAR_FILTER:
                state.filter_text = ""
                self.filter_active = False
                result.handled = True
                result.action = "clear_filter"
                result.announcement = decision.announce
                return result
            if decision.action is EscapeAction.BLOCK:
                result.handled = True
                result.blocked = True
                result.action = "block"
                result.announcement = decision.announce or decision.hint
                self.announcement = result.announcement
                return result
            if decision.action is EscapeAction.BACK:
                result.handled = True
                result.action = "back"
                result.announcement = decision.announce
                self.announcement = decision.announce
                return result
            if decision.action in (EscapeAction.CANCEL, EscapeAction.CLOSE):
                action = "cancel" if decision.action is EscapeAction.CANCEL else "close"
                outcome = self.close(action)
                result.handled = True
                result.action = action
                result.outcome = outcome
                result.close = outcome is not None
                result.announcement = decision.announce
                return result
            return result

        if normalized == "?" and not (spec.has_input and state.focus == "input"):
            self.toggle_help()
            result.handled = True
            result.action = "help"
            result.announcement = self.announcement
            return result

        if normalized == "/" and spec.kind in ("help", "notifications") and not (
            spec.has_input and state.focus == "input"
        ):
            self.filter_active = True
            result.handled = True
            result.action = "filter"
            result.announcement = "Filter: type to narrow, Esc to clear"
            return result

        busy_blocked_keys = {"Tab", "Shift-Tab", "BackTab", "Up", "Down", "PageUp", "PageDown", "Home", "End"}
        if state.is_busy and normalized not in busy_blocked_keys:
            result.handled = True
            result.blocked = True
            result.action = "block"
            result.announcement = state.loading_text or spec.busy_label
            return result

        # Focus navigation keys.
        if normalized in ("Tab", "Shift-Tab", "BackTab", "Ctrl-Tab"):
            key_name = "Shift-Tab" if normalized in ("BackTab", "Shift-Tab") else normalized
            if frame.trap.handle_key(key_name, include_vertical=False):
                result.handled = True
                result.action = "focus"
                result.value = self._sync_focus(frame)
                result.announcement = self._focus_announcement(frame, result.value)
                return result

        input_focused = bool(spec.has_input and state.focus == "input")
        if normalized in ("Home", "End") and not input_focused:
            if frame.trap.handle_key(normalized):
                result.handled = True
                result.action = "focus"
                result.value = self._sync_focus(frame)
                result.announcement = self._focus_announcement(frame, result.value)
                return result

        if normalized in ("Up", "Down"):
            if input_focused:
                return result
            delta = -1 if normalized == "Up" else 1
            target = self.move_focus(delta)
            result.handled = True
            result.action = "focus"
            result.value = target
            result.announcement = self.announcement
            return result

        if normalized in ("Left", "Right"):
            if input_focused:
                self.move_cursor(-1 if normalized == "Left" else 1)
                result.handled = True
                result.action = "cursor"
                result.value = str(state.cursor)
                return result
            target = self.move_focus(-1 if normalized == "Left" else 1)
            result.handled = True
            result.action = "focus"
            result.value = target
            result.announcement = self.announcement
            return result

        if normalized in ("PageUp", "PageDown"):
            self.scroll(-5 if normalized == "PageUp" else 5)
            result.handled = True
            result.action = "scroll"
            result.value = str(state.scroll)
            return result

        if normalized == "Enter":
            outcome = self.activate()
            result.handled = True
            result.close = outcome is not None
            if outcome is not None:
                result.action = outcome.action
                result.value = outcome.value
                result.outcome = outcome
            else:
                result.action = "activate"
                result.blocked = True
                result.announcement = self.announcement or state.input_error or state.error
            return result

        if normalized == " ":
            if input_focused:
                self.insert_text(" ")
                result.handled = True
                result.action = "input"
                return result
            focus_button = spec.button(state.focus)
            if focus_button is not None:
                outcome = self.activate()
                result.handled = True
                result.close = outcome is not None
                result.action = outcome.action if outcome is not None else "activate"
                result.value = outcome.value if outcome is not None else ""
                result.outcome = outcome
                result.blocked = outcome is None
                result.announcement = self.announcement
                return result
            return result

        if spec.has_input:
            if state.focus != "input":
                if normalized in ("Backspace", "Delete"):
                    return result
                if len(normalized) == 1 and normalized.isprintable():
                    self.focus("input")
                elif normalized not in ("Ctrl-A", "Ctrl-E", "Ctrl-U"):
                    return result
            if normalized == "Backspace":
                self.backspace()
                result.handled = True
                result.action = "input"
                return result
            if normalized == "Delete":
                self.delete()
                result.handled = True
                result.action = "input"
                return result
            if normalized in ("Home", "Ctrl-A"):
                self.move_cursor(0)
                result.handled = True
                result.action = "cursor"
                result.value = "0"
                return result
            if normalized in ("End", "Ctrl-E"):
                self.move_cursor(10000)
                result.handled = True
                result.action = "cursor"
                result.value = str(len(state.input_value))
                return result
            if normalized == "Ctrl-U":
                self.set_input("")
                result.handled = True
                result.action = "input"
                return result
            if len(normalized) == 1 and normalized.isprintable():
                self.insert_text(normalized)
                result.handled = True
                result.action = "input"
                return result
            return result

        # Button shortcut activation for modals without inputs.
        if len(normalized) == 1 and normalized.isprintable():
            for button in spec.buttons:
                if button.shortcut and button.shortcut.lower() == normalized.lower():
                    if button.disabled:
                        result.handled = True
                        result.blocked = True
                        result.action = "focus"
                        result.value = button.value
                        result.announcement = f"{button.label} disabled: {button.disabled_reason or 'unavailable'}"
                        return result
                    self.focus(button.value)
                    outcome = self.activate()
                    result.handled = True
                    result.action = outcome.action if outcome is not None else "activate"
                    result.value = outcome.value if outcome is not None else ""
                    result.outcome = outcome
                    result.close = outcome is not None
                    result.announcement = self.announcement
                    return result

        return result

    # -- mouse routing -----------------------------------------------------

    def geometry(
        self,
        columns: int,
        rows: int,
        *,
        body_lines: Optional[int] = None,
    ) -> Optional[ModalGeometry]:
        state = self.active
        if state is None:
            return None
        return modal_layout(columns, rows, state.spec, body_lines=body_lines)

    def handle_mouse(
        self,
        event: MouseEvent,
        columns: int,
        rows: int,
        *,
        geometry: Optional[ModalGeometry] = None,
    ) -> MouseResult:
        frame = self.stack.top
        if frame is None:
            return MouseResult(handled=False)
        state = frame.state
        spec = state.spec
        geo = geometry or modal_layout(columns, rows, spec)

        if event.is_wheel:
            delta = event.wheel_delta
            if spec.has_input and state.focus == "input" and not spec.meta.get("mouse_wheel_scrolls"):
                return MouseResult(handled=False)
            new_scroll = self.scroll(delta)
            return MouseResult(
                handled=True,
                hit=HitKind.BODY,
                action="scroll",
                scroll=new_scroll,
                value=str(new_scroll),
            )

        hit = geometry_hit(geo, event.x, event.y)

        if event.button is MouseButton.MOVE or event.action in ("hover", "move"):
            target = ""
            if hit.kind is HitKind.BUTTON:
                button_hovered = spec.button(hit.value)
                target = hit.value
                if button_hovered is not None and button_hovered.disabled:
                    self.announcement = f"{button_hovered.label} disabled: {button_hovered.disabled_reason or 'unavailable'}"
            elif hit.kind is HitKind.INPUT:
                target = "input"
            elif hit.kind is HitKind.CLOSE:
                target = "close"
            state.hover = target
            state.pressed = ""
            return MouseResult(handled=hit.is_inside, hit=hit.kind, value=hit.value, action="hover")

        state.pressed = ""
        if event.button is not MouseButton.LEFT:
            # Right/middle clicks never trigger destructive actions; inside
            # clicks are consumed by the trap, outside clicks are ignored.
            return MouseResult(
                handled=hit.is_inside,
                hit=hit.kind,
                value=hit.value,
                action="ignored",
                blocked=not hit.is_inside,
            )

        if hit.kind is HitKind.OUTSIDE:
            context = self._escape_context_for(state)
            decision = resolve_backdrop_click(context)
            self.escape.last_decision = decision
            if decision.close:
                action = "cancel" if decision.action is EscapeAction.CANCEL else "close"
                outcome = self.close(action)
                return MouseResult(
                    handled=True,
                    hit=HitKind.OUTSIDE,
                    action=action,
                    outcome=outcome,
                    close=outcome is not None,
                    announcement=decision.announce,
                )
            announcement = decision.announce or decision.hint
            self.announcement = announcement
            return MouseResult(
                handled=True,
                hit=HitKind.OUTSIDE,
                action="block",
                blocked=True,
                announcement=announcement,
            )

        if hit.kind is HitKind.CLOSE:
            if state.is_busy:
                self.announcement = state.loading_text or spec.busy_label
                return MouseResult(
                    handled=True,
                    hit=hit.kind,
                    action="block",
                    blocked=True,
                    announcement=self.announcement,
                )
            if not spec.dismissible:
                self.announcement = "This dialog cannot be dismissed yet"
                return MouseResult(
                    handled=True,
                    hit=hit.kind,
                    action="block",
                    blocked=True,
                    announcement=self.announcement,
                )
            outcome = self.close("close")
            return MouseResult(
                handled=True,
                hit=hit.kind,
                action="close",
                outcome=outcome,
                close=outcome is not None,
                announcement="Closed",
            )

        if hit.kind is HitKind.BUTTON:
            button = spec.button(hit.value)
            state.pressed = hit.value
            if button is None:
                return MouseResult(handled=True, hit=hit.kind, value=hit.value, action="ignored")
            if button.disabled:
                announcement = f"{button.label} disabled: {button.disabled_reason or 'unavailable'}"
                self.announcement = announcement
                state.pressed = ""
                return MouseResult(
                    handled=True,
                    hit=hit.kind,
                    value=hit.value,
                    action="block",
                    blocked=True,
                    announcement=announcement,
                )
            if state.is_busy:
                self.announcement = state.loading_text or spec.busy_label
                state.pressed = ""
                return MouseResult(
                    handled=True,
                    hit=hit.kind,
                    value=hit.value,
                    action="block",
                    blocked=True,
                    announcement=self.announcement,
                )
            frame.trap.focus(hit.value)
            state.focus = hit.value
            outcome = self.activate()
            state.pressed = ""
            return MouseResult(
                handled=True,
                hit=hit.kind,
                value=hit.value,
                action=outcome.action if outcome is not None else "activate",
                outcome=outcome,
                close=outcome is not None,
                blocked=outcome is None,
                announcement=self.announcement if outcome is None else "",
            )

        if hit.kind is HitKind.INPUT:
            self.focus("input")
            return MouseResult(handled=True, hit=hit.kind, value="input", action="focus")

        return MouseResult(handled=True, hit=hit.kind, value=hit.value, action="click")

    # -- backdrop / accessibility -----------------------------------------

    def backdrop_treatment(
        self,
        *,
        tier: Any = RenderTier.ANSI16,
        ascii_mode: bool = False,
        reduced_motion: bool = False,
    ) -> Optional[BackdropTreatment]:
        frame = self.stack.top
        if frame is None:
            return None
        return resolve_backdrop(
            frame.backdrop,
            tier=tier,
            ascii_mode=ascii_mode,
            reduced_motion=reduced_motion,
            focus_trapped=frame.spec.layer.traps_focus or frame.spec.backdrop.value != "none",
        )

    def accessible_summary(self) -> dict[str, Any]:
        state = self.active
        if state is None:
            return {}
        spec = state.spec
        return {
            "name": spec.accessible_name,
            "description": spec.accessible_description,
            "kind": spec.kind,
            "focus": state.focus,
            "busy": state.is_busy,
            "error": state.error or state.input_error or "",
            "help": spec.help_text if state.help_visible else "",
            "depth": self.depth,
        }


__all__ = ["ModalManager"]
