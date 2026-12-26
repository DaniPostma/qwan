"""Focus trapping, deterministic focus wrapping, and restore semantics.

The trap follows docs/spec/studio-design.md §4.5: one focus owner at a time,
disabled widgets are skipped, Tab/Shift-Tab and arrow navigation wrap inside
modal surfaces, and closing restores the exact prior owner when it still
exists, else the nearest fallback, else ``main``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Optional, Sequence


@dataclass(frozen=True)
class FocusTarget:
    """One focusable control inside a trap."""

    id: str
    label: str = ""
    disabled: bool = False
    disabled_reason: str = ""
    group: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", str(self.id))
        object.__setattr__(self, "label", str(self.label or self.id))
        object.__setattr__(self, "disabled_reason", str(self.disabled_reason or ""))
        object.__setattr__(self, "group", str(self.group or ""))

    @property
    def accessible_name(self) -> str:
        if self.disabled:
            reason = self.disabled_reason or "unavailable"
            return f"{self.label}, disabled: {reason}"
        return self.label


@dataclass(frozen=True)
class FocusSnapshot:
    """Captured trap state for save/restore across transient overlays."""

    current: str
    targets: tuple[FocusTarget, ...] = ()


@dataclass(frozen=True)
class FocusRestoreResult:
    """Resolution of a saved focus owner after an overlay closes."""

    target: str
    original: str = ""
    used_fallback: bool = False
    fallback_chain: tuple[str, ...] = ()
    announced: str = ""

    @property
    def is_default(self) -> bool:
        return self.target == "main" and self.used_fallback


class FocusTrap:
    """Ordered focus ring that skips disabled controls and wraps."""

    def __init__(
        self,
        targets: Sequence[FocusTarget] = (),
        *,
        initial: str = "",
        wrap: bool = True,
        name: str = "",
    ) -> None:
        self.name = str(name)
        self.wrap = bool(wrap)
        self._targets: list[FocusTarget] = []
        self._current: str = ""
        self.set_targets(targets, initial=initial or None)

    # -- target management -------------------------------------------------

    @property
    def targets(self) -> tuple[FocusTarget, ...]:
        return tuple(self._targets)

    @property
    def current(self) -> str:
        return self._current

    @current.setter
    def current(self, value: str) -> None:
        self.focus(value)

    @property
    def enabled(self) -> tuple[str, ...]:
        return tuple(target.id for target in self._targets if not target.disabled)

    @property
    def disabled(self) -> tuple[FocusTarget, ...]:
        return tuple(target for target in self._targets if target.disabled)

    def set_targets(
        self,
        targets: Sequence[FocusTarget],
        *,
        initial: Optional[str] = None,
        preserve: bool = True,
    ) -> str:
        previous = self._current if preserve else ""
        self._targets = list(targets)
        enabled = self.enabled
        if initial and initial in enabled:
            self._current = initial
        elif previous and previous in enabled:
            self._current = previous
        elif enabled:
            self._current = enabled[0]
        else:
            self._current = ""
        return self._current

    def add_target(self, target: FocusTarget, *, focus: bool = False) -> None:
        for index, existing in enumerate(self._targets):
            if existing.id == target.id:
                self._targets[index] = target
                break
        else:
            self._targets.append(target)
        if not self._current and not target.disabled:
            self._current = target.id
        if focus and not target.disabled:
            self._current = target.id
        elif self._current and self.target(self._current) is not None and self.target(self._current).disabled:
            self.normalize()

    def remove_target(self, target_id: str) -> Optional[FocusTarget]:
        for index, target in enumerate(self._targets):
            if target.id == target_id:
                removed = self._targets.pop(index)
                if self._current == target_id:
                    self._current = ""
                    self.normalize()
                return removed
        return None

    def update_disabled(self, target_id: str, disabled: bool, reason: str = "") -> bool:
        for index, target in enumerate(self._targets):
            if target.id == target_id:
                self._targets[index] = FocusTarget(
                    target.id,
                    target.label,
                    bool(disabled),
                    reason or target.disabled_reason if disabled else "",
                    target.group,
                )
                if disabled and self._current == target_id:
                    self.normalize()
                return True
        return False

    def target(self, target_id: str) -> Optional[FocusTarget]:
        for target in self._targets:
            if target.id == target_id:
                return target
        return None

    def index_of(self, target_id: str) -> int:
        for index, target in enumerate(self._targets):
            if target.id == target_id:
                return index
        return -1

    def contains(self, target_id: str) -> bool:
        return any(target.id == target_id for target in self._targets)

    # -- focus movement ----------------------------------------------------

    def normalize(self) -> str:
        """Keep focus on an enabled target; move to the nearest next/prev."""

        if self._current and self._current in self.enabled:
            return self._current
        if not self._targets:
            self._current = ""
            return ""
        start = self.index_of(self._current) if self._current else -1
        count = len(self._targets)
        if start >= 0:
            for step in range(1, count + 1):
                candidate = self._targets[(start + step) % count]
                if not candidate.disabled:
                    self._current = candidate.id
                    return self._current
            for step in range(1, count + 1):
                candidate = self._targets[(start - step) % count]
                if not candidate.disabled:
                    self._current = candidate.id
                    return self._current
        for target in self._targets:
            if not target.disabled:
                self._current = target.id
                return self._current
        self._current = ""
        return ""

    def focus(self, target_id: str, *, allow_disabled: bool = False) -> bool:
        target = self.target(target_id)
        if target is None:
            return False
        if target.disabled and not allow_disabled:
            return False
        self._current = target.id
        return True

    def move(self, delta: int, *, wrap: Optional[bool] = None) -> str:
        enabled = self.enabled
        if not enabled:
            self._current = ""
            return ""
        delta = int(delta)
        if delta == 0:
            if self._current not in enabled:
                self._current = enabled[0]
            return self._current
        wrap_flag = self.wrap if wrap is None else bool(wrap)
        if self._current in enabled:
            index = enabled.index(self._current)
        else:
            index = 0 if delta > 0 else len(enabled) - 1
            self._current = enabled[index]
            return self._current
        target_index = index + delta
        if wrap_flag:
            target_index %= len(enabled)
        else:
            target_index = max(0, min(len(enabled) - 1, target_index))
        self._current = enabled[target_index]
        return self._current

    def next(self) -> str:
        return self.move(1)

    def prev(self) -> str:
        return self.move(-1)

    def first(self) -> str:
        enabled = self.enabled
        self._current = enabled[0] if enabled else ""
        return self._current

    def last(self) -> str:
        enabled = self.enabled
        self._current = enabled[-1] if enabled else ""
        return self._current

    def handle_key(self, key: str, *, include_vertical: bool = False) -> bool:
        """Consume focus-navigation keys; returns True if handled."""

        name = str(key)
        if name in ("Tab", "Ctrl-Tab"):
            self.next()
            return True
        if name in ("Shift-Tab", "BackTab"):
            self.prev()
            return True
        if name in ("Home",):
            self.first()
            return True
        if name in ("End",):
            self.last()
            return True
        if include_vertical:
            if name in ("Down", "Ctrl-N"):
                self.next()
                return True
            if name in ("Up", "Ctrl-P"):
                self.prev()
                return True
        return False

    # -- snapshots ---------------------------------------------------------

    def snapshot(self) -> FocusSnapshot:
        return FocusSnapshot(self._current, self.targets)

    def restore(self, snapshot: FocusSnapshot) -> str:
        self._targets = list(snapshot.targets)
        self._current = snapshot.current
        return self.normalize()

    @property
    def has_enabled(self) -> bool:
        return bool(self.enabled)


@dataclass(frozen=True)
class FocusRestore:
    """Saved focus owner and fallback chain captured when an overlay opens."""

    original: str
    fallbacks: tuple[str, ...] = ("main",)
    reason: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "original", str(self.original or ""))
        chain: list[str] = []
        for item in self.fallbacks or ():
            text = str(item or "")
            if text and text not in chain:
                chain.append(text)
        if "main" not in chain:
            chain.append("main")
        object.__setattr__(self, "fallbacks", tuple(chain))

    def resolve(
        self,
        existing: Iterable[str] | Callable[[str], bool],
        *,
        default: str = "main",
    ) -> FocusRestoreResult:
        if callable(existing):
            present = existing  # type: ignore[assignment]
        else:
            seen = {str(item) for item in existing}
            present = lambda candidate: candidate in seen  # noqa: E731
        if self.original and present(self.original):
            return FocusRestoreResult(
                target=self.original,
                original=self.original,
                used_fallback=False,
                fallback_chain=self.fallbacks,
            )
        for fallback in self.fallbacks:
            if fallback != self.original and present(fallback):
                return FocusRestoreResult(
                    target=fallback,
                    original=self.original,
                    used_fallback=True,
                    fallback_chain=self.fallbacks,
                    announced=f"Focus returned to {fallback}",
                )
        if default and present(default):
            return FocusRestoreResult(
                target=default,
                original=self.original,
                used_fallback=True,
                fallback_chain=self.fallbacks,
                announced=f"Focus returned to {default}",
            )
        return FocusRestoreResult(
            target=default,
            original=self.original,
            used_fallback=True,
            fallback_chain=self.fallbacks,
            announced="",
        )


class FocusMemory:
    """Stack of focus-restore records for nested overlays."""

    def __init__(self) -> None:
        self._stack: list[FocusRestore] = []

    def __len__(self) -> int:
        return len(self._stack)

    @property
    def depth(self) -> int:
        return len(self._stack)

    def capture(
        self,
        owner: str,
        fallbacks: Sequence[str] = ("main",),
        *,
        reason: str = "",
    ) -> FocusRestore:
        record = FocusRestore(str(owner or ""), tuple(fallbacks), reason)
        self._stack.append(record)
        return record

    def peek(self) -> Optional[FocusRestore]:
        return self._stack[-1] if self._stack else None

    def pop(self) -> Optional[FocusRestore]:
        return self._stack.pop() if self._stack else None

    def restore(
        self,
        existing: Iterable[str] | Callable[[str], bool],
        *,
        default: str = "main",
    ) -> FocusRestoreResult:
        record = self.pop()
        if record is None:
            record = FocusRestore("", ("main",))
        return record.resolve(existing, default=default)

    def clear(self) -> None:
        self._stack.clear()


def modal_targets(spec: Any) -> tuple[FocusTarget, ...]:
    """Build focus targets for a modal spec (input first, then buttons)."""

    targets: list[FocusTarget] = []
    if getattr(spec, "has_input", False):
        targets.append(FocusTarget("input", getattr(spec, "input_label", "") or "Input"))
    for button in getattr(spec, "buttons", ()) or ():
        targets.append(
            FocusTarget(
                button.value,
                getattr(button, "label", button.value),
                disabled=bool(getattr(button, "disabled", False)),
                disabled_reason=getattr(button, "disabled_reason", ""),
                group="footer",
            )
        )
    return tuple(targets)


__all__ = [
    "FocusMemory",
    "FocusRestore",
    "FocusRestoreResult",
    "FocusSnapshot",
    "FocusTarget",
    "FocusTrap",
    "modal_targets",
]
