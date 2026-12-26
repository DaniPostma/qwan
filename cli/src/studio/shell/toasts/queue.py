"""Toast queue with stacking, dwell timers, actions, history, and persistence.

The queue is framework-free: timers advance only through :meth:`tick` with an
injectable monotonic clock, modal pause is explicit through
:meth:`set_modal_open`, and every mutation is safe to call from Textual,
Rich snapshots, or a plain console.  Errors are sticky until dismissed or
resolved; info/success dwell 4 s and warnings 6 s by default; dwell pauses while
a modal is open and never pauses for hover.  Nothing here steals focus.
"""

from __future__ import annotations

import inspect
import time
from dataclasses import dataclass, replace
from typing import Any, Callable, Iterable, Optional, Sequence

from ..models import Tone
from .models import (
    NotificationSummary,
    Severity,
    Toast,
    ToastAction,
    ToastConfig,
    utc_now_iso,
)
from .sound import SoundController
from .store import NotificationStore


@dataclass(frozen=True)
class ActionResult:
    """Outcome of activating a toast or notification action."""

    ok: bool
    toast: Optional[Toast] = None
    action: Optional[ToastAction] = None
    error: str = ""
    handled: bool = False
    dismissed: bool = False


def _call_callback(callback: Callable[..., Any], toast: Toast) -> Any:
    """Invoke a callback that may accept zero or one positional argument."""

    try:
        signature = inspect.signature(callback)
    except (TypeError, ValueError):
        return callback(toast)
    positional = 0
    has_varargs = False
    for parameter in signature.parameters.values():
        if parameter.kind is inspect.Parameter.VAR_POSITIONAL:
            has_varargs = True
        elif parameter.kind in (
            inspect.Parameter.POSITIONAL_ONLY,
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
        ):
            positional += 1
    if has_varargs or positional >= 1:
        return callback(toast)
    return callback()


class ToastQueue:
    """Visible stack plus persistent history and notification records."""

    def __init__(
        self,
        config: Optional[ToastConfig] = None,
        *,
        clock: Callable[[], float] = time.monotonic,
        store: Optional[NotificationStore] = None,
        sound: Optional[SoundController] = None,
    ) -> None:
        self.config = config or ToastConfig()
        self.config.max_visible = max(1, int(self.config.max_visible))
        self.config.history_limit = max(1, int(self.config.history_limit))
        self._clock = clock
        self.store = store
        self.sound = sound
        self._last_tick: float = self._clock()
        self._visible: list[Toast] = []
        self._history: list[Toast] = []  # oldest -> newest
        self._next_id = 1
        self._paused = False
        self._last_pushed_at: dict[tuple[str, str, str, str], float] = {}
        self.last_error = ""
        self._restoring = False
        if self.store is not None:
            self.restore()

    # -- queries -----------------------------------------------------------

    @property
    def visible(self) -> list[Toast]:
        """Newest-first snapshot of the visible stack (max 4 by default)."""

        return list(self._visible)

    @property
    def history(self) -> list[Toast]:
        """Newest-first history including visible, dismissed, and resolved."""

        return list(reversed(self._history))

    @property
    def persistent(self) -> list[Toast]:
        """Unresolved persistent notifications, newest first."""

        out = [
            toast
            for toast in reversed(self._history)
            if toast.is_persistent and not toast.resolved and not toast.dismissed
        ]
        return out

    @property
    def paused(self) -> bool:
        return self._paused

    @property
    def next_id(self) -> int:
        return self._next_id

    def __len__(self) -> int:
        return len(self._visible)

    def get(self, toast_id: int) -> Optional[Toast]:
        for toast in self._visible:
            if toast.id == toast_id:
                return toast
        for toast in self._history:
            if toast.id == toast_id:
                return toast
        return None

    def latest(self) -> Optional[Toast]:
        return self._visible[0] if self._visible else None

    def oldest_visible(self) -> Optional[Toast]:
        return self._visible[-1] if self._visible else None

    def filtered_history(
        self,
        *,
        severity: Optional[Severity] = None,
        unread_only: bool = False,
        query: str = "",
    ) -> list[Toast]:
        """Newest-first history filtered for the notification center."""

        wanted = Severity.parse(severity) if severity is not None else None
        needle = str(query or "").strip().lower()
        out: list[Toast] = []
        for toast in reversed(self._history):
            if wanted is not None and toast.severity is not wanted:
                continue
            if unread_only and toast.read:
                continue
            if needle:
                haystack = f"{toast.title} {toast.body} {toast.code} {toast.source}".lower()
                if needle not in haystack:
                    continue
            out.append(toast)
        return out

    def summary(self) -> NotificationSummary:
        history = self._history
        active_persistent = sum(
            1 for toast in history if toast.is_persistent and not toast.resolved and not toast.dismissed
        )
        return NotificationSummary(
            total=len(history),
            visible=len(self._visible),
            unread=sum(1 for toast in history if not toast.read),
            unresolved_errors=sum(
                1 for toast in history if toast.is_error and not toast.resolved
            ),
            warnings=sum(
                1 for toast in history if toast.severity is Severity.WARNING and not toast.resolved
            ),
            persistent=active_persistent,
        )

    # -- push --------------------------------------------------------------

    def push(
        self,
        title: str,
        body: str = "",
        *,
        severity: Any = None,
        tone: Optional[Tone] = None,
        dwell_ms: Optional[int] = None,
        actions: Iterable[ToastAction] = (),
        action_label: str = "",
        action_id: str = "",
        action_shortcut: str = "",
        callback: Optional[Callable[..., Any]] = None,
        sticky: Optional[bool] = None,
        persistent: Optional[bool] = None,
        progress: Optional[float] = None,
        progress_label: str = "",
        source: str = "shell",
        code: str = "",
        dedupe: Optional[bool] = None,
    ) -> Toast:
        """Add a notification, deduping identical visible records when enabled."""

        sev = Severity.parse(tone if severity is None and tone is not None else severity)
        title = str(title)
        body = str(body)
        code = str(code or "")
        built_actions = self._build_actions(actions, action_label, action_id, action_shortcut, callback)

        if dwell_ms is None:
            dwell_ms = self.config.dwell_for(sev)
        dwell_value = max(0, int(dwell_ms))
        is_sticky = sev is Severity.ERROR or (
            dwell_value <= 0 if sticky is None else bool(sticky)
        )
        if sticky is True:
            is_sticky = True
        if is_sticky:
            dwell_value = 0
        if persistent is None:
            persistent_flag = sev is Severity.ERROR and self.config.persist_errors
        else:
            persistent_flag = bool(persistent)

        now = self._clock()
        fingerprint = (sev.value, title, body, code)
        use_dedupe = self.config.dedupe if dedupe is None else bool(dedupe)
        if use_dedupe:
            for existing in self._visible:
                if existing.dismissed or existing.resolved:
                    continue
                if existing.fingerprint != fingerprint:
                    continue
                last = self._last_pushed_at.get(fingerprint, -1.0)
                if last >= 0 and (now - last) * 1000.0 > max(0, self.config.dedupe_window_ms):
                    continue
                existing.count += 1
                existing.updated_at = utc_now_iso()
                existing.read = False
                existing.paused = self._paused
                if existing.dwell_ms > 0 and not existing.sticky:
                    existing.remaining_ms = existing.dwell_ms
                if progress is not None:
                    existing.progress = max(0.0, min(1.0, float(progress)))
                if progress_label:
                    existing.progress_label = str(progress_label)
                if built_actions:
                    existing.actions = built_actions
                existing.persistent = existing.persistent or persistent_flag
                self._last_pushed_at[fingerprint] = now
                self._save_state()
                return existing

        toast = Toast(
            id=self._next_id,
            title=title,
            body=body,
            severity=sev,
            dwell_ms=dwell_value,
            remaining_ms=dwell_value if not is_sticky else 0,
            created_at=utc_now_iso(),
            updated_at=utc_now_iso(),
            actions=built_actions,
            sticky=is_sticky,
            persistent=persistent_flag,
            paused=self._paused,
            progress=None if progress is None else max(0.0, min(1.0, float(progress))),
            progress_label=str(progress_label or ""),
            source=str(source or "shell"),
            code=code,
        )
        self._next_id += 1
        self._last_pushed_at[fingerprint] = now
        self._visible.insert(0, toast)
        self._history.append(toast)
        self._trim_history()
        while len(self._visible) > self.config.max_visible:
            # Overflow leaves the visible stack but stays in history for F8.
            self._visible.pop()
        self._save_state()
        if self.sound is not None:
            self.sound.notify(sev, toast)
        return toast

    def _build_actions(
        self,
        actions: Iterable[ToastAction],
        action_label: str,
        action_id: str,
        action_shortcut: str,
        callback: Optional[Callable[..., Any]],
    ) -> tuple[ToastAction, ...]:
        items = [action for action in (actions or ()) if isinstance(action, ToastAction)]
        if not items and action_label:
            items = [
                ToastAction(
                    id=action_id or "action",
                    label=action_label,
                    shortcut=action_shortcut,
                    callback=callback,
                )
            ]
        elif items and callback is not None:
            patched: list[ToastAction] = []
            for index, action in enumerate(items):
                if index == 0 and action.callback is None:
                    patched.append(replace(action, callback=callback))
                else:
                    patched.append(action)
            items = patched
        return tuple(items)

    def info(
        self,
        title: str,
        body: str = "",
        *,
        actions: Iterable[ToastAction] = (),
        **kwargs: Any,
    ) -> Toast:
        return self.push(title, body, severity=Severity.INFO, actions=actions, **kwargs)

    def success(
        self,
        title: str,
        body: str = "",
        *,
        actions: Iterable[ToastAction] = (),
        **kwargs: Any,
    ) -> Toast:
        return self.push(title, body, severity=Severity.SUCCESS, actions=actions, **kwargs)

    def warning(
        self,
        title: str,
        body: str = "",
        *,
        actions: Iterable[ToastAction] = (),
        **kwargs: Any,
    ) -> Toast:
        return self.push(title, body, severity=Severity.WARNING, actions=actions, **kwargs)

    def error(
        self,
        title: str,
        body: str = "",
        *,
        actions: Iterable[ToastAction] = (),
        code: str = "",
        **kwargs: Any,
    ) -> Toast:
        return self.push(title, body, severity=Severity.ERROR, actions=actions, code=code, **kwargs)

    # -- dismiss / clear / resolve ----------------------------------------

    def _mark_dismissed(self, toast: Toast, *, read: bool = True) -> None:
        toast.dismissed = True
        toast.read = toast.read or read
        toast.paused = False
        toast.remaining_ms = 0
        toast.updated_at = utc_now_iso()

    def dismiss(self, toast_id: int, *, silent: bool = False) -> bool:
        for index, toast in enumerate(self._visible):
            if toast.id == toast_id:
                self._mark_dismissed(toast)
                del self._visible[index]
                self._save_state()
                if self.sound is not None and not silent:
                    self.sound.dismiss(toast)
                return True
        return False

    def dismiss_oldest(self, *, silent: bool = False) -> Optional[Toast]:
        if not self._visible:
            return None
        toast = self._visible.pop()
        self._mark_dismissed(toast)
        self._save_state()
        if self.sound is not None and not silent:
            self.sound.dismiss(toast)
        return toast

    def dismiss_latest(self, *, silent: bool = False) -> Optional[Toast]:
        if not self._visible:
            return None
        toast = self._visible.pop(0)
        self._mark_dismissed(toast)
        self._save_state()
        if self.sound is not None and not silent:
            self.sound.dismiss(toast)
        return toast

    def clear(self, *, silent: bool = False) -> int:
        """Dismiss every visible toast; history records remain available."""

        if not self._visible:
            return 0
        count = len(self._visible)
        for toast in self._visible:
            self._mark_dismissed(toast)
        self._visible.clear()
        self._save_state()
        if self.sound is not None and not silent:
            self.sound.clear()
        return count

    def clear_history(self, *, include_persistent: bool = False) -> int:
        """Remove records from history; active persistent errors survive by default."""

        kept: list[Toast] = []
        removed = 0
        removed_ids: set[int] = set()
        for toast in self._history:
            keep = (
                not include_persistent
                and toast.is_persistent
                and not toast.resolved
                and not toast.dismissed
            )
            if keep:
                kept.append(toast)
            else:
                removed += 1
                removed_ids.add(toast.id)
        if removed:
            self._history = kept
            if removed_ids:
                self._visible = [toast for toast in self._visible if toast.id not in removed_ids]
            self._save_state()
            if self.sound is not None:
                self.sound.clear()
        return removed

    def resolve(self, toast_id: int, *, summary: str = "") -> Optional[Toast]:
        """Resolve a notification (usually an error) and remove it from the stack."""

        toast = self.get(toast_id)
        if toast is None:
            return None
        toast.resolved = True
        toast.dismissed = True
        toast.read = True
        toast.paused = False
        if summary:
            toast.progress_label = str(summary)
        toast.updated_at = utc_now_iso()
        self._visible = [item for item in self._visible if item.id != toast_id]
        self._save_state()
        return toast

    def mark_read(self, toast_id: int) -> bool:
        toast = self.get(toast_id)
        if toast is None:
            return False
        if not toast.read:
            toast.read = True
            toast.updated_at = utc_now_iso()
            self._save_state()
        return True

    def mark_all_read(self) -> int:
        changed = 0
        for toast in self._history:
            if not toast.read:
                toast.read = True
                toast.updated_at = utc_now_iso()
                changed += 1
        if changed:
            self._save_state()
        return changed

    # -- actions -----------------------------------------------------------

    def invoke_action(self, toast_id: int, action_id: Optional[str] = None) -> ActionResult:
        """Invoke an action button callback; errors are returned, never raised."""

        toast = self.get(toast_id)
        if toast is None:
            return ActionResult(ok=False, error="Notification not found", handled=False)
        actions = list(toast.actions)
        action: Optional[ToastAction] = None
        if action_id:
            for candidate in actions:
                if candidate.id == action_id:
                    action = candidate
                    break
        elif actions:
            action = actions[0]
        if action is None:
            if toast.severity in (Severity.INFO, Severity.SUCCESS) and toast.id in {
                item.id for item in self._visible
            }:
                self.dismiss(toast.id)
                return ActionResult(ok=True, toast=toast, handled=True, dismissed=True)
            return ActionResult(ok=False, toast=toast, error="", handled=False)
        if action.disabled:
            return ActionResult(
                ok=False,
                toast=toast,
                action=action,
                error=action.disabled_reason or "Action is disabled",
                handled=True,
            )
        toast.activated_action = action.id
        toast.updated_at = utc_now_iso()
        error = ""
        if action.callback is not None:
            try:
                _call_callback(action.callback, toast)
            except Exception as exc:
                error = f"{type(exc).__name__}: {exc}"
        if error:
            self._save_state()
            return ActionResult(ok=False, toast=toast, action=action, error=error, handled=True)
        self._save_state()
        if self.sound is not None:
            self.sound.action(toast)
        dismissed = False
        if (toast.is_error or toast.sticky) and toast.id in {item.id for item in self._visible}:
            dismissed = self.dismiss(toast.id, silent=True)
        return ActionResult(ok=True, toast=toast, action=action, handled=True, dismissed=dismissed)

    def activate(self, toast_id: int, action_id: Optional[str] = None) -> Optional[Toast]:
        """Convenience wrapper returning the toast while invoking its action."""

        result = self.invoke_action(toast_id, action_id)
        return result.toast

    def _find_action_by_shortcut(self, toast: Toast, key: str) -> Optional[ToastAction]:
        from .models import effective_shortcuts

        for action, shortcut in effective_shortcuts(toast.actions):
            if shortcut == key:
                return action
        return None

    # -- timers ------------------------------------------------------------

    def pause(self) -> None:
        self._paused = True
        for toast in self._visible:
            toast.paused = True

    def resume(self) -> None:
        self._paused = False
        self._last_tick = self._clock()
        for toast in self._visible:
            toast.paused = False

    def set_modal_open(self, is_open: bool) -> None:
        if is_open:
            self.pause()
        elif self._paused:
            self.resume()

    def tick(
        self,
        *,
        now: Optional[float] = None,
        modal_open: Optional[bool] = None,
    ) -> list[Toast]:
        """Advance dwell timers; returns newly auto-dismissed toasts."""

        current = self._clock() if now is None else float(now)
        if modal_open is not None:
            self.set_modal_open(modal_open)
        delta_ms = max(0.0, (current - self._last_tick) * 1000.0)
        self._last_tick = current
        if self._paused:
            return []
        dismissed: list[Toast] = []
        still_visible: list[Toast] = []
        for toast in self._visible:
            can_dismiss = (
                not toast.dismissed
                and not toast.resolved
                and not toast.sticky
                and not toast.is_error
                and toast.dwell_ms > 0
            )
            if can_dismiss:
                toast.remaining_ms = max(0, int(round(toast.remaining_ms - delta_ms)))
                if toast.remaining_ms <= 0:
                    self._mark_dismissed(toast, read=True)
                    dismissed.append(toast)
                    continue
            still_visible.append(toast)
        if dismissed:
            self._visible = still_visible
            self._save_state()
        return dismissed

    def update_progress(
        self,
        toast_id: int,
        fraction: Optional[float],
        label: str = "",
    ) -> bool:
        toast = self.get(toast_id)
        if toast is None:
            return False
        toast.progress = None if fraction is None else max(0.0, min(1.0, float(fraction)))
        if label:
            toast.progress_label = str(label)
        toast.updated_at = utc_now_iso()
        return True

    # -- persistence -------------------------------------------------------

    def flush(self) -> bool:
        return self._save_state()

    def _save_state(self) -> bool:
        if self.store is None or self._restoring:
            return True
        persistent = [
            toast
            for toast in self._history
            if toast.is_persistent and not toast.resolved and not toast.dismissed
        ]
        history = list(self._history) if self.config.persist_history else []
        ok = self.store.save(history=history, persistent=persistent, next_id=self._next_id)
        if not ok:
            self.last_error = self.store.last_error
        return ok

    def restore(self) -> int:
        """Reload persisted history and unresolved persistent notifications."""

        if self.store is None:
            return 0
        self._restoring = True
        restored = 0
        try:
            payload = self.store.load()
            if self.store.last_error:
                self.last_error = self.store.last_error
            history_raw = payload.get("history") or []
            persistent_raw = payload.get("persistent") or []
            loaded_history = [Toast.from_dict(item) for item in history_raw if isinstance(item, dict)]
            loaded_persistent = [
                Toast.from_dict(item) for item in persistent_raw if isinstance(item, dict)
            ]
            self._history = []
            self._visible = []
            seen: set[int] = set()
            max_id = 0
            for toast in loaded_history:
                if toast.id in seen:
                    continue
                seen.add(toast.id)
                max_id = max(max_id, toast.id)
                if self.config.persist_history and self.config.restore_history:
                    # Restored historical records are already-inactive history;
                    # active persistent records are loaded separately below.
                    toast.dismissed = True
                    self._history.append(toast)
            active_persistent: list[Toast] = []
            for toast in loaded_persistent:
                if toast.resolved or toast.dismissed:
                    continue
                toast.dismissed = False
                toast.resolved = False
                toast.sticky = True
                toast.dwell_ms = 0
                toast.remaining_ms = 0
                toast.paused = self._paused
                max_id = max(max_id, toast.id)
                active_persistent.append(toast)
                if toast.id not in seen:
                    seen.add(toast.id)
                    self._history.append(toast)
                else:
                    for index, existing in enumerate(self._history):
                        if existing.id == toast.id:
                            self._history[index] = toast
                            break
                restored += 1
            active_persistent.sort(key=lambda item: (item.created_at, item.id))
            self._history.sort(key=lambda item: (item.created_at, item.id))
            try:
                stored_next = int(payload.get("next_id", 1) or 1)
            except (TypeError, ValueError):
                stored_next = 1
            self._next_id = max(self._next_id, stored_next, max_id + 1)
            # Newest persistent notifications enter the visible stack newest-first.
            for toast in reversed(active_persistent):
                self._visible.insert(0, toast)
            while len(self._visible) > self.config.max_visible:
                self._visible.pop()
            self._last_tick = self._clock()
        finally:
            self._restoring = False
        return restored

    def _trim_history(self) -> None:
        limit = self.config.history_limit
        if len(self._history) <= limit:
            return
        visible_ids = {toast.id for toast in self._visible}
        # Drop the oldest non-visible records first so live stack entries keep
        # their history reference even when history_limit < max_visible.
        excess = len(self._history) - limit
        kept: list[Toast] = []
        for toast in self._history:
            if excess > 0 and toast.id not in visible_ids:
                excess -= 1
                continue
            kept.append(toast)
        self._history = kept[-limit:]

    def remove_record(self, toast_id: int, *, silent: bool = False) -> bool:
        """Remove a record from history and the visible stack.

        Used by the notification center's dismiss key; persistent errors are
        marked dismissed and resolved so they are not restored on restart.
        """

        found: Optional[Toast] = None
        for toast in self._history:
            if toast.id == toast_id:
                found = toast
                break
        if found is None:
            return False
        self._mark_dismissed(found)
        found.resolved = found.is_persistent or found.resolved
        self._visible = [item for item in self._visible if item.id != toast_id]
        self._history = [item for item in self._history if item.id != toast_id]
        self._save_state()
        if self.sound is not None and not silent:
            self.sound.dismiss(found)
        return True

    # -- plain fallback ----------------------------------------------------

    def plain_lines(self, *, include_history: bool = False) -> list[str]:
        source = self.history if include_history else self._visible
        lines: list[str] = []
        for toast in source:
            word = toast.severity.word
            text = toast.title
            if toast.body:
                text = f"{text}: {toast.body}"
            if toast.code:
                text = f"{text} [{toast.code}]"
            if toast.count > 1:
                text = f"{text} x{toast.count}"
            suffix = ""
            if toast.sticky and not toast.dismissed:
                suffix = " (sticky)"
            lines.append(f"{word}: {text}{suffix}")
        return lines


__all__ = ["ActionResult", "ToastQueue"]
