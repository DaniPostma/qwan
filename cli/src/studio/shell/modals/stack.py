"""Modal frame stack with nested overlays and focus save/restore.

A :class:`ModalFrame` bundles one live modal state with its focus trap,
backdrop request, saved focus owner, and optional controller.  The stack is
LIFO: pushing a nested overlay above another never discards the underlying
frame, and popping restores focus to the exact control that opened the child
when that control is still mounted.

Legacy callers that expect one active modal continue to use
``ModalManager.open`` which queues; Run 4 callers use ``ModalManager.push``
for nested overlays.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Optional, Sequence

from .backdrop import BackdropSpec
from .focus import FocusRestore, FocusTarget, FocusTrap, modal_targets
from .models import BackdropMode, ModalSpec, ModalState


def backdrop_for_spec(spec: ModalSpec) -> BackdropSpec:
    """Build the declarative backdrop request for *spec*."""

    return BackdropSpec(
        mode=spec.backdrop,
        label=spec.accessible_name,
        block_input=spec.dismissible is False or spec.backdrop is not BackdropMode.NONE,
        mask_outside=False,
    )


def targets_for_spec(spec: ModalSpec) -> tuple[FocusTarget, ...]:
    """Focus targets for a modal spec including optional extra field targets.

    Run 4 controllers (multi-field wizards) may declare additional focusable
    widgets through ``spec.meta['extra_focus']`` as tuples of
    ``(id, label, disabled, disabled_reason)``.
    """

    targets: list[FocusTarget] = list(modal_targets(spec))
    seen = {target.id for target in targets}
    extras = spec.meta.get("extra_focus", ()) if isinstance(spec.meta, dict) else ()
    for item in extras or ():
        if isinstance(item, dict):
            target_id = str(item.get("id", ""))
            label = str(item.get("label", target_id))
            disabled = bool(item.get("disabled", False))
            reason = str(item.get("disabled_reason", ""))
        else:
            values = tuple(item)
            target_id = str(values[0]) if len(values) > 0 else ""
            label = str(values[1]) if len(values) > 1 else target_id
            disabled = bool(values[2]) if len(values) > 2 else False
            reason = str(values[3]) if len(values) > 3 else ""
        if not target_id or target_id in seen:
            continue
        targets.append(FocusTarget(target_id, label, disabled, reason, "field"))
        seen.add(target_id)
    return tuple(targets)


@dataclass
class ModalFrame:
    """One active modal in the stack."""

    state: ModalState
    trap: FocusTrap
    saved: FocusRestore
    backdrop: BackdropSpec
    controller: Any = None
    entry_id: str = ""
    sequence: int = 0

    @property
    def spec(self) -> ModalSpec:
        return self.state.spec

    @property
    def kind(self) -> str:
        return self.state.spec.kind

    @property
    def depth(self) -> int:
        return self.sequence

    def focus_order(self) -> tuple[str, ...]:
        return self.trap.enabled

    def refresh_trap(
        self,
        targets: Optional[Sequence[FocusTarget]] = None,
        *,
        initial: Optional[str] = None,
    ) -> str:
        """Rebuild or update the trap after spec/busy changes."""

        current = self.state.focus or self.trap.current
        selected = tuple(targets) if targets is not None else targets_for_spec(self.state.spec)
        self.trap.name = f"{self.kind}:{self.entry_id or self.sequence}"
        self.trap.set_targets(selected, initial=initial or current or None)
        self.state.focus = self.trap.current
        if self.state.focus:
            self.trap.focus(self.state.focus)
        return self.state.focus

    def snapshot(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "state": self.state,
            "focus": self.state.focus,
            "saved_focus": self.saved.original,
            "saved_fallbacks": self.saved.fallbacks,
            "backdrop": self.backdrop.mode.value,
            "entry_id": self.entry_id,
        }


def make_frame(
    state: ModalState,
    *,
    saved: Optional[FocusRestore] = None,
    controller: Any = None,
    entry_id: str = "",
    sequence: int = 0,
) -> ModalFrame:
    """Create a frame with a trap initialized from its spec and state."""

    spec = state.spec
    restore = saved or FocusRestore("", ("main",))
    trap = FocusTrap(
        targets_for_spec(spec),
        initial=state.focus or spec.resolved_default_focus or None,
        name=f"{spec.kind}:{entry_id or sequence}",
    )
    state.focus = trap.current or state.focus
    if state.focus and state.focus in trap.enabled:
        trap.focus(state.focus)
    if not state.saved_focus:
        state.saved_focus = restore.original
    if not state.saved_fallback:
        state.saved_fallback = restore.fallbacks
    return ModalFrame(
        state=state,
        trap=trap,
        saved=restore,
        backdrop=backdrop_for_spec(spec),
        controller=controller,
        entry_id=entry_id,
        sequence=sequence,
    )


class ModalStack:
    """LIFO stack of :class:`ModalFrame` objects."""

    def __init__(self) -> None:
        self._frames: list[ModalFrame] = []
        self._sequence: int = 0

    def __len__(self) -> int:
        return len(self._frames)

    def __bool__(self) -> bool:
        return bool(self._frames)

    def __iter__(self):
        return iter(self._frames)

    def __contains__(self, item: Any) -> bool:
        if isinstance(item, ModalFrame):
            return item in self._frames
        return any(frame.entry_id == item for frame in self._frames)

    @property
    def depth(self) -> int:
        return len(self._frames)

    @property
    def is_empty(self) -> bool:
        return not self._frames

    @property
    def top(self) -> Optional[ModalFrame]:
        return self._frames[-1] if self._frames else None

    @property
    def bottom(self) -> Optional[ModalFrame]:
        return self._frames[0] if self._frames else None

    @property
    def frames(self) -> tuple[ModalFrame, ...]:
        return tuple(self._frames)

    @property
    def states(self) -> tuple[ModalState, ...]:
        return tuple(frame.state for frame in self._frames)

    @property
    def top_state(self) -> Optional[ModalState]:
        frame = self.top
        return frame.state if frame is not None else None

    @property
    def top_kind(self) -> str:
        frame = self.top
        return frame.kind if frame is not None else ""

    def push(
        self,
        state: ModalState,
        *,
        saved: Optional[FocusRestore] = None,
        controller: Any = None,
        entry_id: str = "",
    ) -> ModalFrame:
        """Push *state*; when *saved* is omitted capture underlying focus."""

        if saved is None:
            underlying = self.top
            if underlying is not None:
                original = underlying.state.focus or underlying.trap.current or "main"
                fallbacks = ("main",)
                if original == "main":
                    fallbacks = ("main",)
                saved = FocusRestore(original, fallbacks)
            else:
                saved = FocusRestore("main", ("main",))
        self._sequence += 1
        frame = make_frame(
            state,
            saved=saved,
            controller=controller,
            entry_id=entry_id,
            sequence=self._sequence,
        )
        self._frames.append(frame)
        return frame

    def pop(self) -> Optional[ModalFrame]:
        if not self._frames:
            return None
        return self._frames.pop()

    def remove(self, entry_id: str) -> Optional[ModalFrame]:
        for index in range(len(self._frames) - 1, -1, -1):
            if self._frames[index].entry_id == entry_id:
                return self._frames.pop(index)
        return None

    def find(self, entry_id: str) -> Optional[ModalFrame]:
        for frame in reversed(self._frames):
            if frame.entry_id == entry_id:
                return frame
        return None

    def clear(self) -> tuple[ModalFrame, ...]:
        removed = tuple(self._frames)
        self._frames.clear()
        return removed

    def ordered(self) -> tuple[ModalFrame, ...]:
        """Frames bottom to top for rendering."""

        return tuple(self._frames)

    def restore_target_for(
        self,
        popped: ModalFrame,
        existing: Optional[Iterable[str] | Any] = None,
    ) -> str:
        """Resolve focus after *popped* leaves the stack.

        When another modal remains, restore the saved owner inside that
        frame's trap when mounted; otherwise normalize the underlying trap.
        When nothing remains, return the saved owner if it exists in the
        background, else the fallback chain's first existing owner (``main``).
        """

        underlying = self.top
        if underlying is not None:
            enabled = underlying.trap.enabled
            result = popped.saved.resolve(enabled)
            if result.target and result.target in enabled:
                underlying.trap.focus(result.target)
                underlying.state.focus = result.target
            else:
                underlying.state.focus = underlying.trap.normalize()
            return underlying.state.focus or "main"
        if callable(existing):
            result = popped.saved.resolve(existing)
            return result.target
        if existing is not None:
            result = popped.saved.resolve(existing)
            return result.target
        # No provider: treat "main" and the original owner as mounted.
        candidates = {popped.saved.original, "main"}
        candidates.discard("")
        result = popped.saved.resolve(candidates)
        return result.target


__all__ = [
    "ModalFrame",
    "ModalStack",
    "backdrop_for_spec",
    "make_frame",
    "targets_for_spec",
]
