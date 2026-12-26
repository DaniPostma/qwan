"""Overlay manager: z-ordered layers, focus ownership, and input dispatch.

The overlay manager owns the overlay layer stack above the workspace:

* elevation/tier ordering from docs/spec/studio-design.md §2.6 (sheets and
  drawers z=3, modals/palette/help/confirm/prompt/wizard z=4, toasts and
  tooltips z=5);
* one input owner at a time — the highest open interactive entry receives
  keyboard and mouse events, and modal scrims block lower layers;
* integration with the shared :class:`~.manager.ModalManager` stack and with
  :class:`~.sheet.SheetController` panels;
* generic non-interactive layers (toasts, tooltips) that never steal focus;
* backdrop resolution for the active surface across render tiers;
* focus-save/restore coordination for sheets opened and closed through the
  manager.

Custom layers can be registered with :meth:`OverlayManager.add_layer` without
being focus-trapping; they render at their declared z-layer and do not receive
keyboard focus unless explicitly marked interactive with a handler.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Optional

from .backdrop import BackdropSpec, BackdropTreatment, RenderTier, resolve_backdrop
from .input import (
    KeyResult,
    MouseEvent,
    MouseResult,
    normalize_key,
)
from .layout import OverlayRect
from .manager import ModalManager
from .models import (
    BackdropMode,
    ModalOutcome,
    ModalState,
    OverlayLayer,
)
from .prompt import PromptDialog
from .confirm import ConfirmDialog
from .sheet import SheetController, SheetSpec
from .wizard import WizardController


@dataclass
class OverlayEntry:
    """One layer registered with :class:`OverlayManager`."""

    id: str
    layer: OverlayLayer = OverlayLayer.MODAL
    sequence: int = 0
    kind: str = ""
    manager: Optional[ModalManager] = None
    sheet: Optional[SheetController] = None
    controller: Any = None
    handler: Optional[Callable[..., Any]] = None
    interactive: bool = True
    visible: bool = True
    dismissible: bool = True
    blocks_background: bool = False
    backdrop: BackdropSpec = field(default_factory=BackdropSpec)
    rect_provider: Optional[Callable[[int, int], OverlayRect]] = None
    data: dict[str, Any] = field(default_factory=dict)
    closed: bool = False
    close_reason: str = ""

    def __post_init__(self) -> None:
        self.id = str(self.id or "overlay")
        if isinstance(self.layer, str) and not isinstance(self.layer, OverlayLayer):
            try:
                self.layer = OverlayLayer(self.layer)
            except ValueError:
                self.layer = OverlayLayer.MODAL
        if not isinstance(self.backdrop, BackdropSpec):
            if isinstance(self.backdrop, BackdropMode):
                self.backdrop = BackdropSpec(mode=self.backdrop)
            else:
                self.backdrop = BackdropSpec(mode=BackdropMode(self.backdrop))
        self.kind = str(self.kind or self.layer.value)
        self.sequence = int(self.sequence)

    @property
    def z(self) -> tuple[int, int]:
        return (self.layer.z, self.sequence)

    @property
    def is_modal(self) -> bool:
        return self.manager is not None

    @property
    def is_sheet(self) -> bool:
        return self.sheet is not None

    @property
    def is_open(self) -> bool:
        if self.closed:
            return False
        if self.manager is not None:
            return self.manager.is_open
        if self.sheet is not None:
            return self.sheet.is_open
        return True

    @property
    def active_controller(self) -> Any:
        if self.manager is not None:
            return self.manager.controller if self.manager.is_open else None
        if self.sheet is not None:
            return self.sheet
        return self.controller

    @property
    def state(self) -> Optional[ModalState]:
        if self.manager is not None:
            return self.manager.active
        return None

    @property
    def spec(self) -> Any:
        if self.manager is not None and self.manager.active is not None:
            return self.manager.active.spec
        if self.sheet is not None:
            return self.sheet.to_modal_spec()
        return None

    @property
    def focus(self) -> str:
        if self.manager is not None and self.manager.active is not None:
            return self.manager.active.focus
        if self.sheet is not None:
            return self.sheet.id
        return self.id

    def rect(self, columns: int, rows: int) -> Optional[OverlayRect]:
        if self.sheet is not None:
            return self.sheet.rect(columns, rows)
        if self.rect_provider is not None:
            return self.rect_provider(columns, rows)
        return None

    def mark_closed(self, reason: str = "") -> None:
        self.closed = True
        if reason:
            self.close_reason = reason

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "layer": self.layer.value,
            "z": self.z[0],
            "sequence": self.sequence,
            "interactive": self.interactive,
            "visible": self.visible,
            "open": self.is_open,
            "controller": type(self.active_controller).__name__ if self.active_controller is not None else "",
        }


class OverlayManager:
    """Layered overlay stack above the Studio workspace."""

    def __init__(
        self,
        modal_manager: Optional[ModalManager] = None,
        *,
        tier: Any = RenderTier.ANSI16,
        ascii_mode: bool = False,
        reduced_motion: bool = False,
    ) -> None:
        self.modal_manager: ModalManager = modal_manager if modal_manager is not None else ModalManager()
        self.owns_modal_manager = modal_manager is None
        self.entries: list[OverlayEntry] = []
        self.history: list[OverlayEntry] = []
        self._sequence = 0
        self.tier = RenderTier.parse(tier)
        self.ascii_mode = bool(ascii_mode)
        self.reduced_motion = bool(reduced_motion)
        self.modal_entry_id = "modal"
        self.background_focus: str = self.modal_manager.background_focus or "main"
        self.background_fallbacks: tuple[str, ...] = tuple(
            self.modal_manager.background_fallbacks or ("main",)
        )
        self.focus_lookup: Optional[Callable[[str], bool]] = self.modal_manager.focus_lookup
        self.announcement: str = ""
        self.last_key_result: Optional[KeyResult] = None
        self.last_mouse_result: Optional[MouseResult] = None
        self.last_outcome: Optional[ModalOutcome] = None

    # -- iteration / lookup ------------------------------------------------

    def __len__(self) -> int:
        self._prune()
        return len(self.entries)

    def __iter__(self):
        return iter(self.ordered())

    def __contains__(self, entry_id: str) -> bool:
        return self.find(entry_id) is not None

    def _next_sequence(self) -> int:
        self._sequence += 1
        return self._sequence

    def find(self, entry_id: str) -> Optional[OverlayEntry]:
        for entry in self.entries:
            if entry.id == entry_id:
                return entry
        return None

    def _modal_entry(self) -> Optional[OverlayEntry]:
        for entry in self.entries:
            if entry.manager is self.modal_manager:
                return entry
        return None

    def ordered(self) -> tuple[OverlayEntry, ...]:
        """Active entries bottom-to-top by (z-layer, registration order)."""

        self._sync_modal_entry()
        active = [entry for entry in self.entries if entry.is_open and entry.visible]
        active.sort(key=lambda entry: (entry.layer.z, entry.sequence))
        return tuple(active)

    @property
    def stack(self) -> tuple[OverlayEntry, ...]:
        return self.ordered()

    @property
    def visible_entries(self) -> tuple[OverlayEntry, ...]:
        return self.ordered()

    @property
    def top(self) -> Optional[OverlayEntry]:
        ordered = self.ordered()
        return ordered[-1] if ordered else None

    @property
    def top_interactive(self) -> Optional[OverlayEntry]:
        for entry in reversed(self.ordered()):
            if entry.interactive:
                return entry
        return None

    @property
    def top_modal(self) -> Optional[OverlayEntry]:
        for entry in reversed(self.ordered()):
            if entry.manager is not None:
                return entry
        return None

    @property
    def top_sheet(self) -> Optional[OverlayEntry]:
        for entry in reversed(self.ordered()):
            if entry.sheet is not None:
                return entry
        return None

    @property
    def active_layer(self) -> Optional[OverlayLayer]:
        entry = self.top
        return entry.layer if entry is not None else None

    @property
    def active_layer_z(self) -> int:
        layer = self.active_layer
        return layer.z if layer is not None else 0

    @property
    def active_controller(self) -> Any:
        entry = self.top_interactive
        return entry.active_controller if entry is not None else None

    @property
    def active_spec(self) -> Any:
        entry = self.top_interactive
        return entry.spec if entry is not None else None

    @property
    def focus_owner(self) -> str:
        entry = self.top_interactive
        if entry is None:
            return self.background_focus or "main"
        if entry.manager is not None:
            state = entry.manager.active
            focus = state.focus if state is not None else ""
            return f"modal:{focus}" if focus else "modal"
        if entry.sheet is not None:
            return f"sheet:{entry.id}"
        return entry.id

    @property
    def focus_order(self) -> tuple[str, ...]:
        entry = self.top_interactive
        if entry is not None and entry.manager is not None:
            return entry.manager.focus_order
        return ()

    @property
    def blocks_background(self) -> bool:
        entry = self.top_interactive
        if entry is None:
            return False
        if entry.manager is not None:
            state = entry.manager.active
            if state is None:
                return False
            spec = state.spec
            return bool(
                spec.layer.traps_focus
                or spec.backdrop is not BackdropMode.NONE
                or entry.backdrop.mode is not BackdropMode.NONE
            )
        if entry.sheet is not None:
            return bool(
                entry.sheet.blocks_background
                or entry.sheet.spec.backdrop is not BackdropMode.NONE
            )
        return bool(entry.blocks_background or entry.backdrop.block_input)

    @property
    def focus_trapped(self) -> bool:
        return self.blocks_background

    @property
    def background_blocked(self) -> bool:
        return self.blocks_background

    # -- focus context -----------------------------------------------------

    def set_background_focus(
        self,
        owner: str = "main",
        fallbacks: Iterable[str] = ("main",),
        *,
        lookup: Optional[Callable[[str], bool]] = None,
    ) -> None:
        chain: list[str] = []
        for item in fallbacks or ("main",):
            text = str(item or "")
            if text and text not in chain:
                chain.append(text)
        if "main" not in chain:
            chain.append("main")
        self.background_focus = str(owner or "main")
        self.background_fallbacks = tuple(chain)
        self.focus_lookup = lookup
        self.modal_manager.set_focus_context(self.background_focus, self.background_fallbacks, lookup=lookup)

    set_background_focus_owner = set_background_focus

    def _prepare_modal_context(self) -> None:
        if self.modal_manager.stack.is_empty:
            self.modal_manager.set_focus_context(
                self.background_focus,
                self.background_fallbacks,
                lookup=self.focus_lookup,
            )

    # -- modal entry synchronization --------------------------------------

    def _update_modal_entry(self, entry: OverlayEntry) -> None:
        manager = entry.manager
        if manager is None or not manager.is_open:
            return
        frame = manager.active_frame
        if frame is None:
            return
        spec = frame.state.spec
        entry.layer = spec.layer if isinstance(spec.layer, OverlayLayer) else entry.layer
        entry.kind = spec.kind or entry.kind
        entry.interactive = True
        entry.visible = True
        entry.dismissible = spec.dismissible
        entry.blocks_background = bool(spec.backdrop is not BackdropMode.NONE or spec.layer.traps_focus)
        entry.backdrop = frame.backdrop
        entry.controller = frame.controller
        entry.data["depth"] = manager.depth
        entry.data["focus"] = frame.state.focus
        entry.data["focus_trap"] = spec.layer.traps_focus
        entry.data["kind"] = spec.kind

    def _sync_modal_entry(self) -> Optional[OverlayEntry]:
        if self.modal_manager.is_open:
            entry = self._modal_entry()
            if entry is None:
                top = self.modal_manager.active_frame
                state = self.modal_manager.active
                if top is None or state is None:
                    return None
                entry_id = top.entry_id or self.modal_entry_id
                if self.find(entry_id) is not None and self.find(entry_id).manager is not self.modal_manager:
                    entry_id = self.modal_entry_id
                entry = OverlayEntry(
                    id=entry_id,
                    layer=state.spec.layer,
                    kind=state.spec.kind,
                    sequence=self._next_sequence(),
                    manager=self.modal_manager,
                    interactive=True,
                    dismissible=state.spec.dismissible,
                    blocks_background=True,
                )
                self.entries.append(entry)
            self._update_modal_entry(entry)
            return entry
        entry = self._modal_entry()
        if entry is not None:
            entry.mark_closed("closed")
        return None

    def _prune(self) -> tuple[OverlayEntry, ...]:
        self._sync_modal_entry()
        removed: list[OverlayEntry] = []
        kept: list[OverlayEntry] = []
        for entry in self.entries:
            if not entry.is_open:
                if not entry.closed:
                    entry.mark_closed(entry.sheet.state.last_close_reason if entry.sheet is not None else "")
                if entry not in self.history:
                    self.history.append(entry)
                removed.append(entry)
            else:
                kept.append(entry)
        self.entries = kept
        if not self.modal_manager.is_open and self.modal_manager.last_restore is not None:
            restored = self.modal_manager.last_restore.target
            if restored:
                self.background_focus = restored
        return tuple(removed)

    def _sync_background_after_sheet_close(self, target: Any) -> None:
        if isinstance(target, str) and target:
            self.background_focus = target

    # -- modal operations --------------------------------------------------

    def sync(self) -> Optional[OverlayEntry]:
        """Ensure the shared modal manager is represented in the layer stack."""

        self._prune()
        return self._modal_entry()

    def push_modal(
        self,
        spec: Any,
        *,
        controller: Any = None,
        id: Optional[str] = None,
    ) -> OverlayEntry:
        """Push a nested modal above the current modal (no queueing)."""

        self._prepare_modal_context()
        self.modal_manager.push(spec, controller=controller, entry_id=id or "")
        entry = self._sync_modal_entry()
        assert entry is not None
        return entry

    def open_modal(
        self,
        spec: Any,
        *,
        controller: Any = None,
        id: Optional[str] = None,
    ) -> bool:
        """Open a modal using legacy queue semantics; False when queued."""

        self._prepare_modal_context()
        opened = self.modal_manager.open(spec, controller=controller, entry_id=id or "")
        if opened:
            self._sync_modal_entry()
        return opened

    def push_confirm(self, dialog: ConfirmDialog) -> OverlayEntry:
        self._prepare_modal_context()
        self.modal_manager.push_state(dialog.state, controller=dialog)
        entry = self._sync_modal_entry()
        assert entry is not None
        return entry

    def open_confirm(self, dialog: ConfirmDialog) -> bool:
        self._prepare_modal_context()
        self.modal_manager.open_state(dialog.state, controller=dialog)
        self._sync_modal_entry()
        return True

    def push_prompt(self, dialog: PromptDialog) -> OverlayEntry:
        self._prepare_modal_context()
        self.modal_manager.push_state(dialog.state, controller=dialog)
        entry = self._sync_modal_entry()
        assert entry is not None
        return entry

    def open_prompt(self, dialog: PromptDialog) -> bool:
        self._prepare_modal_context()
        self.modal_manager.open_state(dialog.state, controller=dialog)
        self._sync_modal_entry()
        return True

    def push_wizard(self, controller: WizardController) -> OverlayEntry:
        self._prepare_modal_context()
        controller.open(self.modal_manager, nested=True)
        entry = self._sync_modal_entry()
        assert entry is not None
        return entry

    def open_wizard(self, controller: WizardController) -> OverlayEntry:
        self._prepare_modal_context()
        controller.open(self.modal_manager, nested=False)
        entry = self._sync_modal_entry()
        assert entry is not None
        return entry

    def close_modal(self, action: str = "cancel", value: str = "") -> Optional[ModalOutcome]:
        outcome = self.modal_manager.close(action, value)
        self._prune()
        if outcome is not None:
            self.last_outcome = outcome
            if isinstance(outcome.payload, dict) and outcome.action in ("confirm", "submit"):
                self.announcement = "Confirmed" if outcome.action == "confirm" else "Submitted"
            elif outcome.action in ("cancel", "close", "skip"):
                self.announcement = "Cancelled" if outcome.action == "cancel" else "Closed"
        return outcome

    def close_top_modal(self) -> Optional[ModalOutcome]:
        if not self.modal_manager.is_open:
            return None
        frame = self.modal_manager.active_frame
        action = "cancel" if frame is not None and frame.state.spec.kind in (
            "confirm",
            "input",
            "prompt",
            "wizard",
            "onboarding",
        ) else "close"
        return self.close_modal(action)

    # -- sheet operations --------------------------------------------------

    def open_sheet(
        self,
        sheet: SheetController | SheetSpec,
        *,
        id: Optional[str] = None,
        owner: Optional[str] = None,
        fallbacks: Optional[Iterable[str]] = None,
        existing: Optional[Callable[[str], bool]] = None,
    ) -> OverlayEntry:
        controller = sheet if isinstance(sheet, SheetController) else SheetController(sheet)
        entry_id = str(id or controller.id)
        self._prune()
        existing_entry = self.find(entry_id)
        if existing_entry is not None:
            if existing_entry.sheet is not None and existing_entry.sheet.is_open:
                return existing_entry
            if existing_entry.manager is not None:
                entry_id = f"{entry_id}-sheet"
                self._prune()
        controller.open(
            owner if owner is not None else self.background_focus,
            fallbacks if fallbacks is not None else self.background_fallbacks,
            existing=existing if existing is not None else self.focus_lookup,
        )
        entry = OverlayEntry(
            id=entry_id,
            layer=controller.layer,
            kind=controller.spec.kind,
            sequence=self._next_sequence(),
            sheet=controller,
            interactive=True,
            dismissible=controller.spec.dismissible,
            blocks_background=controller.blocks_background,
            backdrop=controller.backdrop_request(),
            data={"mode": controller.spec.mode.value, "side": controller.spec.side.value},
        )
        self.entries = [item for item in self.entries if item.id != entry_id]
        self.entries.append(entry)
        return entry

    def push_sheet(
        self,
        sheet: SheetController | SheetSpec,
        *,
        id: Optional[str] = None,
    ) -> OverlayEntry:
        return self.open_sheet(sheet, id=id)

    def close_sheet(
        self,
        entry_id: str,
        reason: str = "close",
        *,
        existing: Optional[Any] = None,
        force: bool = False,
    ) -> Optional[str]:
        entry = self.find(entry_id)
        if entry is None or entry.sheet is None:
            return None
        target = entry.sheet.close(reason, existing=existing or self.focus_lookup, force=force)
        if target is not None:
            self._sync_background_after_sheet_close(target)
            self.announcement = entry.sheet.announcement
        self._prune()
        return target

    def toggle_sheet(
        self,
        sheet: SheetController | SheetSpec,
        *,
        id: Optional[str] = None,
    ) -> bool:
        entry_id = str(id or (sheet.id if isinstance(sheet, SheetController) else sheet.id))
        entry = self.find(entry_id)
        if entry is not None and entry.sheet is not None and entry.sheet.is_open:
            self.close_sheet(entry_id, "toggle")
            return False
        self.open_sheet(sheet, id=entry_id)
        return True

    # -- generic layers ----------------------------------------------------

    def add_layer(
        self,
        id: str,
        layer: OverlayLayer | str,
        *,
        kind: str = "",
        controller: Any = None,
        handler: Optional[Callable[..., Any]] = None,
        interactive: bool = False,
        blocks_background: bool = False,
        backdrop: Any = None,
        dismissible: bool = False,
        visible: bool = True,
        rect_provider: Optional[Callable[[int, int], OverlayRect]] = None,
        data: Optional[dict[str, Any]] = None,
    ) -> OverlayEntry:
        """Register a non-modal layer (toast stack, tooltip, popover, ...)."""

        resolved_layer = layer if isinstance(layer, OverlayLayer) else OverlayLayer(str(layer))
        existing = self.find(id)
        if existing is not None:
            self.remove(id, reason="replace")
        if backdrop is None:
            resolved_backdrop = BackdropSpec(
                mode=BackdropMode.NONE,
                label=kind or id,
                block_input=bool(blocks_background),
            )
        elif isinstance(backdrop, BackdropSpec):
            resolved_backdrop = backdrop
        elif isinstance(backdrop, BackdropMode):
            resolved_backdrop = BackdropSpec(mode=backdrop, label=kind or id, block_input=bool(blocks_background))
        else:
            resolved_backdrop = BackdropSpec(
                mode=BackdropMode(str(backdrop)),
                label=kind or id,
                block_input=bool(blocks_background),
            )
        entry = OverlayEntry(
            id=str(id),
            layer=resolved_layer,
            kind=kind or resolved_layer.value,
            sequence=self._next_sequence(),
            controller=controller,
            handler=handler,
            interactive=bool(interactive),
            visible=bool(visible),
            dismissible=bool(dismissible),
            blocks_background=bool(blocks_background),
            backdrop=resolved_backdrop,
            rect_provider=rect_provider,
            data=dict(data or {}),
        )
        self.entries.append(entry)
        return entry

    register = add_layer

    def remove(self, entry_id: str, reason: str = "removed") -> bool:
        entry = self.find(entry_id)
        if entry is None:
            return False
        if entry.sheet is not None and entry.sheet.is_open:
            entry.sheet.close(reason, force=True)
        if entry.manager is not None:
            # Modal entries are removed only by closing their frames.
            return False
        entry.mark_closed(reason)
        self._prune()
        return True

    remove_layer = remove

    def hide(self, entry_id: str) -> bool:
        entry = self.find(entry_id)
        if entry is None:
            return False
        entry.visible = False
        return True

    def show(self, entry_id: str) -> bool:
        entry = self.find(entry_id)
        if entry is None:
            return False
        entry.visible = True
        return True

    def close_top(self, action: str = "cancel", value: str = "") -> Any:
        """Close the highest interactive entry (modal, sheet, or custom)."""

        entry = self.top_interactive
        if entry is None:
            return None
        if entry.manager is not None:
            return self.close_modal(action, value)
        if entry.sheet is not None:
            reason = "cancel" if action in ("cancel", "dismiss", "esc") else action
            target = self.close_sheet(entry.id, reason)
            return target
        entry.mark_closed(action)
        self._prune()
        return None

    def close_all(self) -> list[Any]:
        """Force-close every active overlay; returns outcomes/targets in order."""

        results: list[Any] = []
        if self.modal_manager.is_open:
            while self.modal_manager.is_open:
                outcome = self.modal_manager.close("close")
                if outcome is not None:
                    results.append(outcome)
                    self.last_outcome = outcome
            self.modal_manager.clear_queue()
        for entry in list(reversed(self.entries)):
            if entry.sheet is not None and entry.sheet.is_open:
                target = entry.sheet.close("close", force=True, existing=self.focus_lookup)
                if target is not None:
                    results.append(target)
                    self._sync_background_after_sheet_close(target)
            elif entry.manager is None:
                entry.mark_closed("close")
        self._prune()
        self.announcement = "Overlays closed"
        return results

    def clear(self) -> None:
        self.close_all()

    # -- focus/backdrop queries -------------------------------------------

    def backdrop_treatment(
        self,
        *,
        tier: Optional[Any] = None,
        ascii_mode: Optional[bool] = None,
        reduced_motion: Optional[bool] = None,
    ) -> Optional[BackdropTreatment]:
        entry = self.top_interactive
        if entry is None:
            return None
        resolved_tier = self.tier if tier is None else RenderTier.parse(tier)
        use_ascii = self.ascii_mode if ascii_mode is None else bool(ascii_mode)
        motion = self.reduced_motion if reduced_motion is None else bool(reduced_motion)
        if entry.manager is not None:
            return entry.manager.backdrop_treatment(
                tier=resolved_tier,
                ascii_mode=use_ascii,
                reduced_motion=motion,
            )
        if entry.sheet is not None:
            return entry.sheet.backdrop_treatment(
                tier=resolved_tier,
                ascii_mode=use_ascii,
                reduced_motion=motion,
            )
        return resolve_backdrop(
            entry.backdrop,
            tier=resolved_tier,
            ascii_mode=use_ascii,
            reduced_motion=motion,
            focus_trapped=entry.blocks_background or bool(entry.interactive and entry.dismissible is False),
        )

    def layer_snapshot(self) -> tuple[dict[str, Any], ...]:
        return tuple(entry.as_dict() for entry in self.ordered())

    # -- input dispatch ----------------------------------------------------

    def _finish_dispatch(self, result: Any, manager: Optional[ModalManager] = None) -> Any:
        if isinstance(result, KeyResult):
            self.last_key_result = result
        elif isinstance(result, MouseResult):
            self.last_mouse_result = result
        if getattr(result, "announcement", ""):
            self.announcement = result.announcement
        elif manager is not None:
            if manager.announcement:
                self.announcement = manager.announcement
        outcome = getattr(result, "outcome", None)
        if isinstance(outcome, ModalOutcome):
            self.last_outcome = outcome
        if getattr(result, "close", False):
            if isinstance(outcome, str):
                self._sync_background_after_sheet_close(outcome)
            if manager is not None and not manager.is_open and manager.last_restore is not None:
                restored = manager.last_restore.target
                if restored:
                    self.background_focus = restored
        if manager is not None and manager.is_open:
            entry = self._modal_entry()
            if entry is not None:
                self._update_modal_entry(entry)
        self._prune()
        return result

    def _handle_modal_key(self, entry: OverlayEntry, key: Any) -> KeyResult:
        manager = entry.manager
        if manager is None or not manager.is_open:
            return KeyResult(handled=False, key=normalize_key(key))
        controller = manager.controller
        if controller is not None and callable(getattr(controller, "handle_key", None)):
            result = controller.handle_key(key, manager)
        else:
            result = manager.handle_key(key)
        after = getattr(controller, "after_key", None)
        if callable(after):
            after(manager)
        if not isinstance(result, KeyResult):
            result = KeyResult(handled=bool(result), key=normalize_key(key))
        return self._finish_dispatch(result, manager)

    def handle_key(self, key: Any, *, repeat: bool = False) -> KeyResult:
        """Route one key to the highest interactive overlay layer."""

        entry = self.top_interactive
        if entry is None:
            result = KeyResult(handled=False, key=normalize_key(key))
            self.last_key_result = result
            return result
        if entry.manager is not None:
            result = self._handle_modal_key(entry, key)
            result.repeat = bool(repeat)
            return result
        if entry.sheet is not None:
            result = entry.sheet.handle_key(key)
            result.repeat = bool(repeat)
            entry.layer = entry.sheet.layer
            return self._finish_dispatch(result)
        if callable(getattr(entry.controller, "handle_key", None)):
            try:
                raw = entry.controller.handle_key(key)
            except TypeError:
                raw = entry.controller.handle_key(key, entry)
            result = raw if isinstance(raw, KeyResult) else KeyResult(
                handled=bool(raw),
                key=normalize_key(key),
                action="custom" if raw else "",
            )
            if result.handled and entry.dismissible and result.close:
                entry.mark_closed("closed")
        elif entry.handler is not None:
            try:
                raw = entry.handler(key, entry)
            except TypeError:
                raw = entry.handler(key)
            result = raw if isinstance(raw, KeyResult) else KeyResult(
                handled=bool(raw),
                key=normalize_key(key),
                action="custom" if raw else "",
            )
            if result.handled and entry.dismissible and result.close:
                entry.mark_closed("closed")
        else:
            result = KeyResult(handled=False, key=normalize_key(key))
        result.repeat = bool(repeat)
        return self._finish_dispatch(result)

    def handle_escape(self) -> KeyResult:
        return self.handle_key("Esc")

    def handle_interrupt(self) -> KeyResult:
        return self.handle_key("Ctrl-C")

    def _handle_modal_mouse(
        self,
        entry: OverlayEntry,
        event: MouseEvent,
        columns: int,
        rows: int,
    ) -> MouseResult:
        manager = entry.manager
        if manager is None or not manager.is_open:
            return MouseResult(handled=False)
        controller = manager.controller
        if controller is not None and callable(getattr(controller, "handle_mouse", None)):
            result = controller.handle_mouse(event, columns, rows, manager)
        else:
            result = manager.handle_mouse(event, columns, rows)
        after = getattr(controller, "after_key", None)
        if callable(after):
            after(manager)
        if not isinstance(result, MouseResult):
            result = MouseResult(handled=bool(result))
        return self._finish_dispatch(result, manager)

    def handle_mouse(self, event: MouseEvent, columns: int, rows: int) -> MouseResult:
        """Route one mouse event to the highest interactive overlay layer."""

        entry = self.top_interactive
        if entry is None:
            result = MouseResult(handled=False)
            self.last_mouse_result = result
            return result
        if entry.manager is not None:
            return self._handle_modal_mouse(entry, event, columns, rows)
        if entry.sheet is not None:
            result = entry.sheet.handle_mouse(event, columns, rows)
            return self._finish_dispatch(result)
        controller = entry.controller
        if controller is not None and callable(getattr(controller, "handle_mouse", None)):
            try:
                raw = controller.handle_mouse(event, columns, rows)
            except TypeError:
                raw = controller.handle_mouse(event)
        elif entry.handler is not None:
            try:
                raw = entry.handler(event, entry)
            except TypeError:
                raw = entry.handler(event)
        else:
            raw = MouseResult(handled=False)
        result = raw if isinstance(raw, MouseResult) else MouseResult(handled=bool(raw))
        if result.handled and result.close and entry.dismissible:
            entry.mark_closed("click")
        return self._finish_dispatch(result)

    # -- accessibility -----------------------------------------------------

    def accessible_summary(self) -> dict[str, Any]:
        entry = self.top_interactive
        summary: dict[str, Any] = {
            "layers": [item.as_dict() for item in self.ordered()],
            "blocks_background": self.blocks_background,
            "focus_owner": self.focus_owner,
            "background_focus": self.background_focus,
            "announcement": self.announcement,
            "active_id": entry.id if entry is not None else "",
        }
        if entry is not None:
            if entry.manager is not None:
                summary["modal"] = entry.manager.accessible_summary()
            elif entry.sheet is not None:
                summary["sheet"] = entry.sheet.accessible_summary()
            else:
                controller = entry.controller
                if controller is not None and callable(getattr(controller, "accessible_summary", None)):
                    summary["active"] = controller.accessible_summary()
        return summary


__all__ = [
    "OverlayEntry",
    "OverlayManager",
]
