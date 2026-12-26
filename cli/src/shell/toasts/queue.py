"""Bounded visible/pending toast queue with stacking limits."""

from __future__ import annotations

from typing import Iterable

from .config import ToastConfig
from .models import Toast, ToastState


class ToastQueue:
    """Maintains the visible stack and the pending waiting queue.

    The queue is intentionally free of timers and callbacks; ``ToastManager``
    drives admission, dismissal and history.  All ordering rules live here so
    they can be reasoned about independently:

    * visible toasts are kept in display order (oldest first);
    * pending toasts are promoted by priority (descending) then sequence
      (ascending), skipping severities whose per-severity cap is full;
    * limits are enforced via :meth:`ToastConfig` and overflow helpers.
    """

    def __init__(self, config: ToastConfig) -> None:
        self.config = config
        self._visible: list[Toast] = []
        self._pending: list[Toast] = []

    # -------------------------------------------------------------- reading
    @property
    def visible(self) -> tuple[Toast, ...]:
        return tuple(self._visible)

    @property
    def pending(self) -> tuple[Toast, ...]:
        return tuple(self._pending)

    @property
    def visible_count(self) -> int:
        return len(self._visible)

    @property
    def pending_count(self) -> int:
        return len(self._pending)

    def visible_for_severity(self, severity) -> list[Toast]:
        return [
            toast for toast in self._visible if toast.severity == severity
        ]

    def count_for_severity(self, severity) -> int:
        return sum(1 for toast in self._visible if toast.severity == severity)

    def limited_by_total(self) -> bool:
        return len(self._visible) >= self.config.max_visible

    def limited_by_severity(self, severity) -> bool:
        limits = self.config.max_visible_per_severity
        if not limits:
            return False
        limit = limits.get(severity)
        if limit is None:
            return False
        return self.count_for_severity(severity) >= limit

    def is_eligible(self, toast: Toast) -> bool:
        if self.limited_by_total():
            return False
        if self.limited_by_severity(toast.severity):
            return False
        return True

    def has_free_slot(self) -> bool:
        return len(self._visible) < self.config.max_visible

    def find(self, toast_id: str) -> Toast | None:
        for toast in self._visible:
            if toast.id == toast_id:
                return toast
        for toast in self._pending:
            if toast.id == toast_id:
                return toast
        return None

    def find_visible(self, toast_id: str) -> Toast | None:
        for toast in self._visible:
            if toast.id == toast_id:
                return toast
        return None

    def find_pending(self, toast_id: str) -> Toast | None:
        for toast in self._pending:
            if toast.id == toast_id:
                return toast
        return None

    def find_by_dedup(
        self,
        dedup_key: str,
        *,
        now: float,
        window: float,
    ) -> Toast | None:
        """Find an active toast with the same key inside the dedup window."""

        candidates: Iterable[Toast] = list(self._visible) + list(self._pending)
        best: Toast | None = None
        for toast in candidates:
            if toast.dedup_key != dedup_key or not toast.is_active:
                continue
            if window > 0.0 and now - toast.updated_at > window:
                continue
            if best is None or toast.updated_at > best.updated_at:
                best = toast
        return best

    # -------------------------------------------------------------- mutating
    def show(self, toast: Toast) -> Toast:
        """Add a toast to the visible stack (caller checks eligibility)."""

        self.remove_pending(toast.id)
        toast.state = ToastState.VISIBLE
        self._visible.append(toast)
        return toast

    def enqueue(self, toast: Toast) -> Toast:
        self.remove_visible(toast.id)
        toast.state = ToastState.PENDING
        self._pending.append(toast)
        return toast

    def remove_visible(self, toast_id: str) -> Toast | None:
        for index, toast in enumerate(self._visible):
            if toast.id == toast_id:
                return self._visible.pop(index)
        return None

    def remove_pending(self, toast_id: str) -> Toast | None:
        for index, toast in enumerate(self._pending):
            if toast.id == toast_id:
                return self._pending.pop(index)
        return None

    def remove(self, toast_id: str) -> Toast | None:
        removed = self.remove_visible(toast_id)
        if removed is not None:
            return removed
        return self.remove_pending(toast_id)

    def clear(self) -> list[Toast]:
        removed = list(self._visible) + list(self._pending)
        self._visible.clear()
        self._pending.clear()
        return removed

    def next_pending(self) -> Toast | None:
        """Pop and return the next pending toast that may be shown.

        Pending toasts are ordered by priority (highest first) and then
        sequence number (oldest first).  A toast blocked by a per-severity
        cap is skipped in favour of lower-priority toasts that can be shown.
        """

        if not self._pending:
            return None
        ordered = sorted(
            self._pending,
            key=lambda toast: (-toast.severity.priority, toast.sequence),
        )
        for toast in ordered:
            if not self.is_eligible(toast):
                continue
            self.remove_pending(toast.id)
            return toast
        return None

    # -------------------------------------------------------- overflow helpers
    def eviction_candidate(
        self,
        candidate: Toast,
        *,
        policy: str = "drop_oldest",
    ) -> Toast | None:
        """Choose a visible toast to evict for an incoming toast.

        ``policy`` accepts ``"drop_oldest"``, ``"drop_lowest_priority"`` or
        ``"queue"`` (returns ``None``).  When the candidate is blocked by a
        per-severity cap, only visible toasts of that severity are eligible
        for eviction.
        """

        if policy == "queue" or not self._visible:
            return None
        if self.limited_by_severity(candidate.severity) and not self.limited_by_total():
            pool = self.visible_for_severity(candidate.severity)
        else:
            pool = list(self._visible)
        if not pool:
            return None
        if policy == "drop_oldest":
            return min(pool, key=lambda toast: toast.sequence)
        if policy == "drop_lowest_priority":
            victim = min(
                pool,
                key=lambda toast: (toast.severity.priority, toast.sequence),
            )
            if victim.severity.priority >= candidate.severity.priority:
                # Keep existing notifications on ties; drop the new one.
                return None
            return victim
        return None

    def pending_overflow_candidate(self) -> Toast | None:
        """Choose the lowest-value pending toast to drop when full."""

        if not self._pending:
            return None
        return min(
            self._pending,
            key=lambda toast: (toast.severity.priority, -toast.sequence),
        )

    def sort_pending(self) -> None:
        self._pending.sort(
            key=lambda toast: (-toast.severity.priority, toast.sequence)
        )

    def sort_visible(self) -> None:
        self._visible.sort(key=lambda toast: toast.sequence)


__all__ = ["ToastQueue"]
