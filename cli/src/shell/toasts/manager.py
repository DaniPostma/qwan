"""Central toast manager: queueing, timers, actions, history and progress."""

from __future__ import annotations

import asyncio
import inspect
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

from .animation import (
    AnimationTrack,
    MotionController,
    MotionSpec,
    detect_reduced_motion,
)
from .config import DedupPolicy, OverflowPolicy, ToastConfig
from .history import (
    HistoryRecord,
    HistoryStore,
    default_history_path,
    json_safe,
)
from .models import (
    Toast,
    ToastAction,
    ToastPhase,
    ToastProgress,
    clamp_progress,
    coerce_actions,
    derive_dedup_key,
    new_toast_id,
)
from .queue import ToastQueue
from .severity import Severity
from .theme import ToastTokenResolver, get_token_resolver

_UNSET: Any = object()


@dataclass(frozen=True)
class ToastEvent:
    """Event emitted to listeners on manager state changes."""

    kind: str
    toast: Toast | None = None
    toast_id: str | None = None
    reason: str | None = None
    action_id: str | None = None
    animation: AnimationTrack | None = None
    record: HistoryRecord | None = None
    data: dict[str, Any] = field(default_factory=dict)


class ToastManager:
    """Owns visible/pending queues, timers, actions and notification history.

    All public methods are thread-safe.  Timers are deadline based on a
    monotonic clock supplied at construction (default ``time.monotonic``) and
    are advanced either by calling :meth:`tick` from a UI loop or by starting
    the built-in background ticker via :meth:`start_auto_tick`.
    """

    def __init__(
        self,
        config: ToastConfig | None = None,
        *,
        history: HistoryStore | None = None,
        resolver: ToastTokenResolver | None = None,
        monotonic: Callable[[], float] | None = None,
        wall_clock: Callable[[], float] | None = None,
    ) -> None:
        self.config = config or ToastConfig()
        self.resolver = resolver or get_token_resolver()
        self._monotonic = monotonic or time.monotonic
        self._wall = wall_clock or time.time
        self._lock = threading.RLock()
        self._queue = ToastQueue(self.config)

        if history is not None:
            self.history = history
        else:
            path: Path | None = None
            if self.config.persist_history:
                path = (
                    Path(self.config.history_path).expanduser()
                    if self.config.history_path is not None
                    else default_history_path()
                )
            autosave = self.config.persist_history and path is not None
            self.history = HistoryStore(
                path,
                max_records=self.config.max_history,
                max_persistent=self.config.max_persistent_history,
                autosave=autosave,
            )

        self._motion = MotionController(
            MotionSpec(
                enter_duration=self.config.motion_enter_duration,
                exit_duration=self.config.motion_exit_duration,
            ),
            enabled=self.config.animation_enabled,
            reduced_motion=detect_reduced_motion(self.config.reduced_motion),
        )
        self._exiting: dict[str, Toast] = {}
        self._listeners: dict[int, Callable[[ToastEvent], Any]] = {}
        self._next_listener_token = 1
        self._sequence = 0
        self._last_tick: float = self._monotonic()
        self._ticker_thread: threading.Thread | None = None
        self._ticker_stop: threading.Event | None = None
        self.last_action_error: Exception | None = None
        self.last_listener_error: Exception | None = None
        self.last_ticker_error: Exception | None = None

        if self.config.auto_restore_persistent:
            self.restore_persistent()

    # ----------------------------------------------------------- properties
    @property
    def motion(self) -> MotionController:
        return self._motion

    @property
    def reduced_motion(self) -> bool:
        return self._motion.reduced_motion

    def set_reduced_motion(self, reduced: bool | None) -> None:
        """Update reduced-motion mode at runtime (``None`` re-detects)."""

        with self._lock:
            self._motion.reduced_motion = (
                detect_reduced_motion(reduced) if reduced is not None else detect_reduced_motion(None)
            )
            if self._motion.reduced_motion:
                self._motion.cancel_all()
            self._emit_locked(
                ToastEvent(
                    "updated",
                    data={"reduced_motion": self._motion.reduced_motion},
                )
            )

    # -------------------------------------------------------------- events
    def subscribe(self, callback: Callable[[ToastEvent], Any]) -> Callable[[], None]:
        """Register a listener and return an unsubscribe callable."""

        with self._lock:
            token = self._next_listener_token
            self._next_listener_token += 1
            self._listeners[token] = callback

        def _unsubscribe() -> None:
            self.unsubscribe(token)

        return _unsubscribe

    def unsubscribe(self, token_or_callback: Any) -> bool:
        with self._lock:
            if isinstance(token_or_callback, int):
                return self._listeners.pop(token_or_callback, None) is not None
            for token, callback in list(self._listeners.items()):
                if callback is token_or_callback:
                    del self._listeners[token]
                    return True
            return False

    def _emit_locked(self, event: ToastEvent) -> None:
        for token, callback in list(self._listeners.items()):
            try:
                callback(event)
            except Exception as exc:  # never let listeners break the manager
                self.last_listener_error = exc

    # -------------------------------------------------------------- queries
    def visible(self) -> list[Toast]:
        with self._lock:
            return list(self._queue.visible)

    def pending(self) -> list[Toast]:
        with self._lock:
            return list(self._queue.pending)

    def get(self, toast_id: str) -> Toast | None:
        with self._lock:
            return self._queue.find(toast_id)

    def active_toasts(self) -> list[Toast]:
        with self._lock:
            return list(self._queue.visible) + list(self._queue.pending)

    def exiting(self) -> list[Toast]:
        with self._lock:
            return list(self._exiting.values())

    def animation_for(self, toast_id: str) -> AnimationTrack | None:
        with self._lock:
            track = self._motion.track_for(toast_id)
            if track is not None:
                return track
            return None

    def animations(self) -> list[AnimationTrack]:
        with self._lock:
            return self._motion.snapshots(self._monotonic())

    def has_active_animations(self) -> bool:
        with self._lock:
            return self._motion.has_active()

    def animation_snapshot(self, toast_id: str, now: float | None = None) -> AnimationTrack | None:
        """Return a track snapshot evaluated at ``now`` (or current clock)."""

        with self._lock:
            moment = self._monotonic() if now is None else now
            track = self._motion.track_for(toast_id)
            if track is None:
                return None
            # Active tracks are stored internally; synchronise snapshot time.
            for snapshot in self._motion.snapshots(moment):
                if snapshot.toast_id == toast_id:
                    return snapshot
            return track

    # ------------------------------------------------------------- notifying
    def notify(
        self,
        title: str,
        message: str = "",
        *,
        severity: Severity | str = Severity.INFO,
        timeout: float | None | Any = _UNSET,
        persistent: bool | None = None,
        dedup_key: str | None = None,
        actions: Sequence[ToastAction] | Sequence[Mapping[str, Any]] | None = None,
        progress: ToastProgress | None = None,
        metadata: Mapping[str, Any] | None = None,
        source: str | None = None,
        toast_id: str | None = None,
    ) -> Toast:
        """Publish a toast, applying dedup, limits and overflow policy."""

        level = Severity.coerce(severity)
        with self._lock:
            now_mono = self._monotonic()
            wall = self._wall()
            self._dismiss_due_locked(now_mono, wall)

            if persistent is None:
                is_persistent = self.config.is_persistent_severity(level)
            else:
                is_persistent = bool(persistent)

            if is_persistent:
                resolved_timeout: float | None = None
            elif timeout is _UNSET:
                resolved_timeout = self.config.timeout_for(level, persistent=False)
            elif timeout is None:
                resolved_timeout = None
            else:
                resolved_timeout = float(timeout)
                if resolved_timeout < 0:
                    raise ValueError("toast timeout must be >= 0 or None")

            key = dedup_key
            if key is None:
                key = derive_dedup_key(level, title, message)

            if self.config.dedup:
                existing = self._queue.find_by_dedup(
                    key, now=wall, window=self.config.dedup_window
                )
                if existing is not None:
                    if self.config.dedup_policy == DedupPolicy.REPLACE:
                        self._dismiss_locked(
                            existing,
                            "replaced",
                            wall,
                            now_mono=now_mono,
                            promote=False,
                        )
                    elif self.config.dedup_policy == DedupPolicy.IGNORE:
                        self._emit_locked(
                            ToastEvent(
                                "deduplicated",
                                toast=existing,
                                toast_id=existing.id,
                                data={
                                    "count": existing.count,
                                    "ignored": True,
                                },
                            )
                        )
                        return existing
                    else:
                        return self._dedupe_locked(
                            existing,
                            level=level,
                            timeout=timeout,
                            timeout_unset=timeout is _UNSET,
                            resolved_timeout=resolved_timeout,
                            persistent=is_persistent,
                            actions=actions,
                            progress=progress,
                            metadata=metadata,
                            wall=wall,
                        )

            if toast_id is not None:
                if self._queue.find(toast_id) is not None:
                    raise ValueError(f"toast id already active: {toast_id!r}")
                toast_identifier = toast_id
            else:
                toast_identifier = new_toast_id()
                while self._queue.find(toast_identifier) is not None:
                    toast_identifier = new_toast_id()

            action_list = coerce_actions(actions)
            toast = Toast(
                title=title,
                message=message,
                severity=level,
                id=toast_identifier,
                created_at=wall,
                updated_at=wall,
                timeout=resolved_timeout,
                persistent=is_persistent,
                dedup_key=key,
                source=source,
                actions=action_list,
                progress=progress.copy() if progress is not None else None,
                metadata=dict(metadata or {}),
                sequence=self._next_sequence_locked(),
            )
            toast.remaining = toast.timeout if toast.timeout is not None else None
            self._history_record_locked(toast, lifecycle="active", reason=None, wall=wall)
            self._emit_locked(ToastEvent("notified", toast=toast, toast_id=toast.id))
            self._admit_locked(toast, wall, now_mono)
            self._flush_history()
            return toast

    def _dedupe_locked(
        self,
        existing: Toast,
        *,
        level: Severity,
        timeout: Any,
        timeout_unset: bool,
        resolved_timeout: float | None,
        persistent: bool,
        actions: Any,
        progress: ToastProgress | None,
        metadata: Mapping[str, Any] | None,
        wall: float,
    ) -> Toast:
        existing.count += 1
        existing.touch(wall)
        if not timeout_unset and not existing.persistent:
            existing.timeout = resolved_timeout
            existing.remaining = resolved_timeout
        elif (
            self.config.dedup_refresh_timeout
            and existing.timeout is not None
            and not existing.persistent
        ):
            existing.remaining = existing.timeout
        if persistent and not existing.persistent:
            existing.persistent = True
            existing.timeout = None
            existing.remaining = None
        if actions:
            try:
                incoming = coerce_actions(actions)
            except Exception:
                incoming = []
            known = {action.id for action in existing.actions}
            for action in incoming:
                if action.id not in known:
                    existing.actions.append(action)
                    known.add(action.id)
        if progress is not None:
            existing.progress = progress.copy()
        if metadata:
            existing.metadata.update(json_safe(dict(metadata)))
        self._history_record_locked(existing, lifecycle="active", reason=None, wall=wall)
        self._emit_locked(
            ToastEvent(
                "deduplicated",
                toast=existing,
                toast_id=existing.id,
                data={"count": existing.count},
            )
        )
        self._flush_history()
        return existing

    def _admit_locked(self, toast: Toast, wall: float, now_mono: float) -> None:
        policy = self.config.overflow_policy
        if not self._queue.is_eligible(toast):
            if policy == OverflowPolicy.DROP_NEWEST:
                self._drop_locked(toast, "overflow", wall)
                self._flush_history()
                return
            if policy in (
                OverflowPolicy.DROP_OLDEST,
                OverflowPolicy.DROP_LOWEST_PRIORITY,
            ):
                victim = self._queue.eviction_candidate(toast, policy=policy.value)
                if victim is not None:
                    self._dismiss_locked(
                        victim,
                        "overflow",
                        wall,
                        now_mono=now_mono,
                        promote=False,
                    )
                elif policy == OverflowPolicy.DROP_LOWEST_PRIORITY:
                    self._drop_locked(toast, "overflow", wall)
                    self._promote_pending_locked(wall, now_mono)
                    self._flush_history()
                    return

        if self._queue.is_eligible(toast):
            self._show_locked(toast, wall, now_mono)
            self._promote_pending_locked(wall, now_mono)
        else:
            self._enqueue_or_drop_locked(toast, wall)
        self._flush_history()

    def _enqueue_or_drop_locked(self, toast: Toast, wall: float) -> None:
        if self._queue.pending_count < self.config.max_pending:
            self._queue.enqueue(toast)
            self._emit_locked(
                ToastEvent(
                    "queued",
                    toast=toast,
                    toast_id=toast.id,
                    data={"pending": self._queue.pending_count},
                )
            )
            return
        if self.config.overflow_policy == OverflowPolicy.DROP_NEWEST:
            self._drop_locked(toast, "overflow", wall)
            return
        victim = self._queue.pending_overflow_candidate()
        if victim is not None and toast.severity.priority > victim.severity.priority:
            self._queue.remove_pending(victim.id)
            self._drop_locked(victim, "overflow", wall)
            self._queue.enqueue(toast)
            self._emit_locked(
                ToastEvent(
                    "queued",
                    toast=toast,
                    toast_id=toast.id,
                    data={"pending": self._queue.pending_count},
                )
            )
        else:
            self._drop_locked(toast, "overflow", wall)

    def _show_locked(self, toast: Toast, wall: float, now_mono: float) -> None:
        from .models import ToastState

        self._queue.show(toast)
        toast.state = ToastState.VISIBLE
        toast.remaining = toast.timeout if toast.timeout is not None else None
        animation = self._motion.begin_enter(toast.id, now_mono)
        if animation.phase == ToastPhase.VISIBLE:
            animation = None
        self._history_record_locked(toast, lifecycle="active", reason=None, wall=wall)
        self._emit_locked(
            ToastEvent(
                "shown",
                toast=toast,
                toast_id=toast.id,
                animation=animation,
            )
        )

    def _promote_pending_locked(self, wall: float, now_mono: float) -> None:
        if not self._queue.has_free_slot():
            return
        while self._queue.has_free_slot():
            candidate = self._queue.next_pending()
            if candidate is None:
                break
            self._show_locked(candidate, wall, now_mono)

    # ------------------------------------------------------------- dismissing
    def dismiss(self, toast_id: str, *, reason: str = "user") -> bool:
        with self._lock:
            now_mono = self._monotonic()
            wall = self._wall()
            self._dismiss_due_locked(now_mono, wall)
            toast = self._queue.find(toast_id)
            if toast is None:
                return False
            removed = self._dismiss_locked(
                toast, reason, wall, now_mono=now_mono, promote=True
            )
            self._flush_history()
            return removed

    def dismiss_all(
        self,
        *,
        reason: str = "user",
        severity: Severity | str | None = None,
        include_pending: bool = True,
    ) -> int:
        level = Severity.coerce(severity) if severity is not None else None
        with self._lock:
            now_mono = self._monotonic()
            wall = self._wall()
            self._dismiss_due_locked(now_mono, wall)
            targets: list[Toast] = []
            for toast in list(self._queue.visible):
                if level is None or toast.severity == level:
                    targets.append(toast)
            if include_pending:
                for toast in list(self._queue.pending):
                    if level is None or toast.severity == level:
                        targets.append(toast)
            count = 0
            for toast in targets:
                if self._dismiss_locked(
                    toast, reason, wall, now_mono=now_mono, promote=False
                ):
                    count += 1
            self._promote_pending_locked(wall, now_mono)
            if count:
                self._flush_history()
            return count

    def _dismiss_due_locked(self, now_mono: float, wall: float) -> list[Toast]:
        expired_ids = self._advance_timers(now_mono)
        expired: list[Toast] = []
        for toast_id in expired_ids:
            toast = self._queue.find_visible(toast_id)
            if toast is None:
                continue
            if self._dismiss_locked(
                toast, "expired", wall, now_mono=now_mono, promote=False
            ):
                expired.append(toast)
        if expired:
            self._promote_pending_locked(wall, now_mono)
            self._flush_history()
        return expired

    def _dismiss_locked(
        self,
        toast: Toast,
        reason: str,
        wall: float,
        *,
        now_mono: float,
        promote: bool,
    ) -> bool:
        from .models import ToastState

        if not toast.is_active:
            return False
        was_visible = toast.state == ToastState.VISIBLE
        if was_visible:
            self._queue.remove_visible(toast.id)
        else:
            self._queue.remove_pending(toast.id)
        toast.state = ToastState.DISMISSED
        toast.dismiss_reason = reason
        if reason == "expired":
            toast.lifecycle = "expired"
        elif reason == "replaced":
            toast.lifecycle = "replaced"
        else:
            toast.lifecycle = "dismissed"
        toast.touch(wall)
        self._history_record_locked(
            toast, lifecycle=toast.lifecycle, reason=reason, wall=wall
        )

        animation: AnimationTrack | None = None
        if was_visible:
            self._motion.cancel(toast.id, ToastPhase.ENTERING)
            track = self._motion.begin_exit(toast.id, now_mono)
            if track.phase == ToastPhase.EXITING:
                animation = track
                self._exiting[toast.id] = toast
            else:
                self._exiting.pop(toast.id, None)
        else:
            self._motion.cancel(toast.id)
            self._exiting.pop(toast.id, None)
        self._emit_locked(
            ToastEvent(
                "dismissed",
                toast=toast,
                toast_id=toast.id,
                reason=reason,
                animation=animation,
                data={"visible": was_visible},
            )
        )
        if promote and was_visible:
            self._promote_pending_locked(wall, now_mono)
        return True

    def _drop_locked(self, toast: Toast, reason: str, wall: float) -> None:
        from .models import ToastState

        if toast.is_active:
            self._queue.remove(toast.id)
        toast.state = ToastState.DISMISSED
        toast.dismiss_reason = reason
        toast.lifecycle = "dismissed"
        toast.touch(wall)
        self._history_record_locked(
            toast, lifecycle="dismissed", reason=reason, wall=wall
        )
        self._emit_locked(
            ToastEvent(
                "dropped",
                toast=toast,
                toast_id=toast.id,
                reason=reason,
            )
        )

    # ------------------------------------------------------------- timers
    def _advance_timers(self, now_mono: float) -> list[str]:
        last = self._last_tick
        self._last_tick = now_mono
        if last is None:
            return []
        dt = now_mono - last
        if dt <= 0.0:
            return []
        expired: list[str] = []
        for toast in self._queue.visible:
            if toast.timeout is None or toast.remaining is None:
                continue
            if toast.paused:
                continue
            toast.remaining -= dt
            if toast.remaining <= 1e-9:
                toast.remaining = 0.0
                expired.append(toast.id)
        return expired

    def tick(self, now: float | None = None) -> list[Toast]:
        """Advance auto-dismiss timers and animations.

        Returns the list of toasts that expired on this tick.  ``now`` is a
        monotonic timestamp; callers normally omit it.
        """

        with self._lock:
            moment = self._monotonic() if now is None else float(now)
            wall = self._wall()
            expired = self._dismiss_due_locked(moment, wall)
            finished = self._motion.advance(moment)
            for track in finished:
                if track.phase == ToastPhase.DONE or track.phase == ToastPhase.VISIBLE:
                    self._exiting.pop(track.toast_id, None)
            if finished:
                self._emit_locked(
                    ToastEvent(
                        "animation",
                        data={
                            "finished": [
                                {
                                    "toast_id": track.toast_id,
                                    "phase": track.phase.value,
                                }
                                for track in finished
                            ]
                        },
                    )
                )
            return expired

    # ------------------------------------------------------- pause / hover
    def pause(self, toast_id: str, reason: str = "hover") -> bool:
        with self._lock:
            toast = self._queue.find(toast_id)
            if toast is None:
                return False
            self._advance_timers(self._monotonic())
            newly = toast.pause(reason)
            if newly:
                self._emit_locked(
                    ToastEvent(
                        "updated",
                        toast=toast,
                        toast_id=toast.id,
                        data={"paused": True, "reason": reason},
                    )
                )
            return newly

    def resume(self, toast_id: str, reason: str = "hover") -> bool:
        with self._lock:
            toast = self._queue.find(toast_id)
            if toast is None:
                return False
            self._advance_timers(self._monotonic())
            changed = toast.resume(reason)
            if changed:
                self._emit_locked(
                    ToastEvent(
                        "updated",
                        toast=toast,
                        toast_id=toast.id,
                        data={"paused": False, "reason": reason},
                    )
                )
            return changed

    def hover(self, toast_id: str, entering: bool) -> bool:
        if not self.config.pause_on_hover:
            return False
        return self.pause(toast_id, "hover") if entering else self.resume(toast_id, "hover")

    def action_hover(self, toast_id: str, entering: bool) -> bool:
        if not self.config.pause_on_action:
            return False
        return (
            self.pause(toast_id, "action_hover")
            if entering
            else self.resume(toast_id, "action_hover")
        )

    # ------------------------------------------------------------- actions
    def bind_action(
        self,
        toast_id: str,
        action_id: str,
        callback: Callable[..., Any] | None,
        *,
        closes: bool | None = None,
    ) -> bool:
        with self._lock:
            toast = self._queue.find(toast_id)
            if toast is None:
                return False
            return toast.bind_action(action_id, callback, closes=closes)

    def rebind_action(
        self,
        toast_id: str,
        action_id: str,
        callback: Callable[..., Any] | None,
        *,
        closes: bool | None = None,
    ) -> bool:
        """Alias of :meth:`bind_action`, useful for restored toasts."""

        return self.bind_action(toast_id, action_id, callback, closes=closes)

    def trigger_action(self, toast_id: str, action_id: str) -> bool:
        with self._lock:
            toast = self._queue.find(toast_id)
            if toast is None:
                return False
            action = toast.get_action(action_id)
            if action is None or action.disabled:
                return False
            callback = action.callback
            closes = action.closes
            pause_callback = self.config.pause_on_action
            if pause_callback:
                toast.pause("action")
            self._emit_locked(
                ToastEvent(
                    "action",
                    toast=toast,
                    toast_id=toast.id,
                    action_id=action_id,
                    reason="started",
                )
            )

        result: Any = None
        error: Exception | None = None
        if callback is not None:
            try:
                result = self._invoke_callback(callback, toast, action)
            except Exception as exc:
                error = exc

        if error is None and inspect.isawaitable(result):
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                close = getattr(result, "close", None)
                if callable(close):
                    close()
                error = RuntimeError(
                    "async toast action callback requires a running event loop"
                )
                result = None
            else:
                loop.create_task(
                    self._finish_async_action(
                        result, toast, action_id, closes, pause_callback
                    )
                )
                return True

        return self._finish_action(
            toast,
            action_id,
            closes=closes,
            pause_callback=pause_callback,
            result=result,
            error=error,
        )

    async def _finish_async_action(
        self,
        awaitable: Any,
        toast: Toast,
        action_id: str,
        closes: bool,
        pause_callback: bool,
    ) -> None:
        result: Any = None
        error: Exception | None = None
        try:
            result = await awaitable
        except Exception as exc:
            error = exc
        self._finish_action(
            toast,
            action_id,
            closes=closes,
            pause_callback=pause_callback,
            result=result,
            error=error,
        )

    def _finish_action(
        self,
        toast: Toast,
        action_id: str,
        *,
        closes: bool,
        pause_callback: bool,
        result: Any,
        error: Exception | None,
    ) -> bool:
        with self._lock:
            wall = self._wall()
            now_mono = self._monotonic()
            if error is not None:
                self.last_action_error = error
                if pause_callback:
                    toast.resume("action")
                self._emit_locked(
                    ToastEvent(
                        "action",
                        toast=toast,
                        toast_id=toast.id,
                        action_id=action_id,
                        reason="error",
                        data={"error": str(error)},
                    )
                )
                return False
            self._emit_locked(
                ToastEvent(
                    "action",
                    toast=toast,
                    toast_id=toast.id,
                    action_id=action_id,
                    reason="completed",
                    data={"result": result},
                )
            )
            if closes and toast.is_active:
                toast.resume("action")
                self._dismiss_locked(
                    toast,
                    "action",
                    wall,
                    now_mono=now_mono,
                    promote=True,
                )
                self._flush_history()
            elif pause_callback:
                toast.resume("action")
                self._emit_locked(
                    ToastEvent(
                        "updated",
                        toast=toast,
                        toast_id=toast.id,
                        data={"paused": toast.paused},
                    )
                )
            return True

    @staticmethod
    def _invoke_callback(
        callback: Callable[..., Any],
        toast: Toast,
        action: ToastAction,
    ) -> Any:
        """Invoke a callback accepting ``()``, ``(toast)`` or ``(toast, action)``."""

        args = (toast, action)
        try:
            signature = inspect.signature(callback)
        except (TypeError, ValueError):
            return callback(*args)
        positional = 0
        accepts_varargs = False
        for parameter in signature.parameters.values():
            if parameter.kind in (
                inspect.Parameter.POSITIONAL_ONLY,
                inspect.Parameter.POSITIONAL_OR_KEYWORD,
            ):
                positional += 1
            elif parameter.kind == inspect.Parameter.VAR_POSITIONAL:
                accepts_varargs = True
        if accepts_varargs:
            return callback(*args)
        if positional <= 0:
            return callback()
        if positional == 1:
            return callback(toast)
        return callback(*args[:positional])

    # ------------------------------------------------------------ progress
    def progress(
        self,
        title: str,
        message: str = "",
        *,
        value: float | None = 0.0,
        label: str = "",
        indeterminate: bool = False,
        severity: Severity | str = Severity.INFO,
        persistent: bool | None = None,
        dedup_key: str | None = None,
        actions: Sequence[ToastAction] | Sequence[Mapping[str, Any]] | None = None,
        metadata: Mapping[str, Any] | None = None,
        source: str | None = None,
        toast_id: str | None = None,
    ) -> Toast:
        """Create a sticky progress toast.

        Pass ``indeterminate=True`` or ``value=None`` for spinner-style work.
        The toast stays visible until :meth:`complete_progress`,
        :meth:`cancel_progress` or :meth:`dismiss` is called.
        """

        progress = ToastProgress(
            value=None if indeterminate or value is None else value,
            label=label,
        )
        return self.notify(
            title,
            message,
            severity=severity,
            timeout=None,
            persistent=persistent,
            dedup_key=dedup_key,
            actions=actions,
            progress=progress,
            metadata=metadata,
            source=source,
            toast_id=toast_id,
        )

    def update_progress(
        self,
        toast_id: str,
        value: float | None | Any = _UNSET,
        *,
        label: str | Any = _UNSET,
        indeterminate: bool | None = None,
        message: str | Any = _UNSET,
        severity: Severity | str | Any = _UNSET,
        timeout: float | None | Any = _UNSET,
        auto_complete: bool = True,
    ) -> Toast | None:
        with self._lock:
            toast = self._queue.find(toast_id)
            if toast is None or not toast.is_active:
                return None
            now_mono = self._monotonic()
            wall = self._wall()
            self._advance_timers(now_mono)
            if toast.progress is None:
                toast.progress = ToastProgress(value=0.0)
            if indeterminate is True:
                toast.progress.value = None
            elif indeterminate is False and toast.progress.value is None:
                toast.progress.value = 0.0
            if value is not _UNSET:
                if value is None:
                    toast.progress.value = None
                else:
                    toast.progress.value = clamp_progress(value)
            if label is not _UNSET:
                toast.progress.label = str(label)
            if message is not _UNSET:
                toast.message = str(message)
            severity_explicit = severity is not _UNSET
            if severity_explicit:
                toast.severity = Severity.coerce(severity)
            if timeout is not _UNSET:
                if toast.persistent:
                    toast.timeout = None
                else:
                    toast.timeout = None if timeout is None else float(timeout)
                    if toast.timeout is not None and toast.timeout < 0:
                        raise ValueError("toast timeout must be >= 0 or None")
                toast.remaining = toast.timeout
            toast.touch(wall)
            if (
                auto_complete
                and toast.progress is not None
                and toast.progress.value is not None
                and toast.progress.value >= 1.0
            ):
                return self._complete_progress_locked(
                    toast,
                    success=True,
                    message=None,
                    timeout=timeout,
                    timeout_unset=timeout is _UNSET,
                    update_severity=not severity_explicit,
                    wall=wall,
                )
            self._history_record_locked(toast, lifecycle="active", reason=None, wall=wall)
            self._emit_locked(
                ToastEvent(
                    "progress",
                    toast=toast,
                    toast_id=toast.id,
                    data={
                        "value": toast.progress.value,
                        "completed": False,
                    },
                )
            )
            self._flush_history()
            return toast

    def complete_progress(
        self,
        toast_id: str,
        *,
        success: bool = True,
        message: str | None = None,
        timeout: float | None | Any = _UNSET,
        severity: Severity | str | None = None,
        update_severity: bool = True,
    ) -> Toast | None:
        with self._lock:
            toast = self._queue.find(toast_id)
            if toast is None or not toast.is_active:
                return None
            wall = self._wall()
            self._advance_timers(self._monotonic())
            return self._complete_progress_locked(
                toast,
                success=success,
                message=message,
                timeout=timeout,
                timeout_unset=timeout is _UNSET,
                update_severity=update_severity,
                wall=wall,
                severity_override=severity,
            )

    def _complete_progress_locked(
        self,
        toast: Toast,
        *,
        success: bool,
        message: str | None,
        timeout: Any,
        timeout_unset: bool,
        update_severity: bool,
        wall: float,
        severity_override: Severity | str | None = None,
    ) -> Toast:
        if toast.progress is None:
            toast.progress = ToastProgress(value=1.0)
        toast.progress.value = 1.0
        if not toast.progress.label:
            toast.progress.label = "Done" if success else "Failed"
        if message is not None:
            toast.message = message
        if severity_override is not None:
            toast.severity = Severity.coerce(severity_override)
        elif update_severity:
            toast.severity = Severity.SUCCESS if success else Severity.ERROR
        if toast.persistent:
            resolved_timeout: float | None = None
        elif timeout_unset:
            resolved_timeout = (
                self.config.progress_complete_timeout
                if success
                else self.config.timeout_for(Severity.ERROR)
            )
        elif timeout is None:
            resolved_timeout = None
        else:
            resolved_timeout = float(timeout)
            if resolved_timeout < 0:
                raise ValueError("toast timeout must be >= 0 or None")
        toast.timeout = resolved_timeout
        toast.remaining = resolved_timeout
        toast.touch(wall)
        self._history_record_locked(toast, lifecycle="active", reason=None, wall=wall)
        self._emit_locked(
            ToastEvent(
                "progress",
                toast=toast,
                toast_id=toast.id,
                data={"value": 1.0, "completed": True, "success": success},
            )
        )
        self._flush_history()
        return toast

    def cancel_progress(
        self,
        toast_id: str,
        *,
        message: str | None = None,
        dismiss: bool = True,
    ) -> Toast | None:
        with self._lock:
            toast = self._queue.find(toast_id)
            if toast is None or not toast.is_active:
                return None
            wall = self._wall()
            now_mono = self._monotonic()
            if message is not None:
                toast.message = message
                toast.touch(wall)
            if dismiss:
                self._dismiss_locked(
                    toast,
                    "cancelled",
                    wall,
                    now_mono=now_mono,
                    promote=True,
                )
                self._flush_history()
                return toast
            toast.progress = None
            toast.touch(wall)
            self._history_record_locked(toast, lifecycle="active", reason=None, wall=wall)
            self._emit_locked(
                ToastEvent(
                    "progress",
                    toast=toast,
                    toast_id=toast.id,
                    data={"cancelled": True, "value": None},
                )
            )
            self._flush_history()
            return toast

    # --------------------------------------------------------------- history
    def _history_record_locked(
        self,
        toast: Toast,
        *,
        lifecycle: str,
        reason: str | None,
        wall: float,
    ) -> HistoryRecord:
        record = HistoryRecord.from_toast(
            toast,
            lifecycle=lifecycle,
            reason=reason,
            now=wall,
        )
        self.history.upsert(record, save=False)
        return record

    def _flush_history(self) -> None:
        if self.history.autosave:
            self.history.save()

    def history_records(
        self,
        *,
        severities: Iterable[Severity | str] | None = None,
        text: str | None = None,
        persistent_only: bool = False,
        lifecycle: str | None = None,
        limit: int | None = None,
        newest_first: bool = True,
    ) -> list[HistoryRecord]:
        return self.history.query(
            severities=severities,
            text=text,
            persistent_only=persistent_only,
            lifecycle=lifecycle,
            limit=limit,
            newest_first=newest_first,
        )

    def clear_history(
        self,
        *,
        include_persistent: bool = False,
        dismiss_persistent: bool = False,
    ) -> int:
        """Clear stored history.

        By default persistent records are preserved.  Set
        ``include_persistent=True`` to remove them too, optionally dismissing
        their active toasts with ``dismiss_persistent=True``.
        """

        with self._lock:
            if dismiss_persistent:
                self.dismiss_all(reason="cleared", include_pending=True)
                removed = self.history.clear(include_persistent=True, save=False)
                self._flush_history()
                return removed
            removed = self.history.clear(
                include_persistent=include_persistent, save=False
            )
            self._flush_history()
            self._emit_locked(
                ToastEvent(
                    "history_cleared",
                    data={"removed": removed, "include_persistent": include_persistent},
                )
            )
            return removed

    def restore_persistent(self) -> list[Toast]:
        """Re-enqueue persistent notifications still marked active on disk.

        Action callbacks are not persisted; bind them with
        :meth:`bind_action` after restoring if needed.
        """

        with self._lock:
            wall = self._wall()
            now_mono = self._monotonic()
            self._dismiss_due_locked(now_mono, wall)
            restored: list[Toast] = []
            for record in self.history.active_persistent():
                if self._queue.find(record.id) is not None:
                    continue
                toast = record.to_toast()
                toast.persistent = True
                toast.timeout = None
                toast.remaining = None
                toast.sequence = self._next_sequence_locked()
                toast.lifecycle = "active"
                toast.dismiss_reason = None
                toast.updated_at = wall
                self._history_record_locked(toast, lifecycle="active", reason=None, wall=wall)
                self._admit_locked(toast, wall, now_mono)
                restored.append(toast)
                self._emit_locked(
                    ToastEvent("restored", toast=toast, toast_id=toast.id)
                )
            if restored:
                self._flush_history()
            return restored

    # ---------------------------------------------------------- background ticker
    def start_auto_tick(self, interval: float | None = None) -> None:
        """Start a daemon thread that calls :meth:`tick` periodically."""

        with self._lock:
            if self._ticker_thread is not None and self._ticker_thread.is_alive():
                return
            period = self.config.tick_interval if interval is None else float(interval)
            if period <= 0:
                raise ValueError("tick interval must be > 0")
            stop_event = threading.Event()
            thread = threading.Thread(
                target=self._ticker_loop,
                args=(stop_event, period),
                name="qwan-toast-ticker",
                daemon=True,
            )
            self._ticker_stop = stop_event
            self._ticker_thread = thread
            thread.start()

    def _ticker_loop(self, stop_event: threading.Event, interval: float) -> None:
        while not stop_event.wait(interval):
            try:
                self.tick()
            except Exception as exc:  # keep the ticker alive
                self.last_ticker_error = exc

    def stop_auto_tick(self, timeout: float = 1.0) -> None:
        with self._lock:
            stop_event = self._ticker_stop
            thread = self._ticker_thread
            self._ticker_stop = None
            self._ticker_thread = None
        if stop_event is not None:
            stop_event.set()
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=timeout)

    @property
    def auto_tick_running(self) -> bool:
        with self._lock:
            return self._ticker_thread is not None and self._ticker_thread.is_alive()

    def _next_sequence_locked(self) -> int:
        self._sequence += 1
        return self._sequence


__all__ = ["ToastEvent", "ToastManager"]
