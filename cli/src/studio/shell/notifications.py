"""Toast queue, timers, pause-on-modal, and notification history.

Timers are driven by :meth:`ToastManager.tick` using an injectable monotonic
clock so the manager works in Textual, Rich snapshots, and tests without
background threads.  Errors never auto-dismiss; informational and warning
toasts pause while a modal is open and resume afterwards.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Optional

from .models import Tone
from .theme import MotionConfig

MAX_VISIBLE_TOASTS = 4
MAX_HISTORY = 100


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


@dataclass
class Toast:
    """A single toast notification."""

    id: int
    title: str
    body: str = ""
    tone: Tone = Tone.INFO
    dwell_ms: int = 4000
    remaining_ms: int = 4000
    created_at: str = field(default_factory=_now_iso)
    action_label: str = ""
    action_id: str = ""
    sticky: bool = False
    paused: bool = False
    dismissed: bool = False
    progress: Optional[float] = None
    source: str = "shell"

    @property
    def is_error(self) -> bool:
        return self.tone is Tone.ERROR

    @property
    def should_auto_dismiss(self) -> bool:
        return not self.sticky and not self.is_error and self.dwell_ms > 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "body": self.body,
            "tone": self.tone.value,
            "dwell_ms": self.dwell_ms,
            "created_at": self.created_at,
            "action_label": self.action_label,
            "action_id": self.action_id,
            "sticky": self.sticky,
            "dismissed": self.dismissed,
        }


@dataclass
class ToastConfig:
    """Stacking and dwell policy."""

    max_visible: int = MAX_VISIBLE_TOASTS
    info_dwell_ms: int = 4000
    warning_dwell_ms: int = 6000
    error_dwell_ms: int = 0  # sticky
    history_limit: int = MAX_HISTORY
    dedupe: bool = True


class ToastManager:
    """Visible toast stack plus persistent-in-session notification history."""

    def __init__(
        self,
        config: Optional[ToastConfig] = None,
        *,
        motion: Optional[MotionConfig] = None,
        clock: Callable[[], float] = time.monotonic,
        legacy_bridge: Optional[Callable[..., Any]] = None,
    ) -> None:
        self.config = config or ToastConfig()
        self.motion = motion or MotionConfig()
        self._clock = clock
        self._last_tick: float = self._clock()
        self._visible: list[Toast] = []
        self._history: list[Toast] = []
        self._next_id = 1
        self._paused = False
        self.legacy_bridge = legacy_bridge

    # -- queries -----------------------------------------------------------

    @property
    def visible(self) -> list[Toast]:
        return list(self._visible)

    @property
    def history(self) -> list[Toast]:
        """Newest-first history including dismissed and visible entries."""

        return list(reversed(self._history))

    @property
    def paused(self) -> bool:
        return self._paused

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

    # -- push / dismiss ----------------------------------------------------

    def push(
        self,
        title: str,
        body: str = "",
        *,
        tone: Tone = Tone.INFO,
        dwell_ms: Optional[int] = None,
        action_label: str = "",
        action_id: str = "",
        sticky: Optional[bool] = None,
        progress: Optional[float] = None,
        source: str = "shell",
    ) -> Toast:
        if self.config.dedupe:
            for existing in self._visible:
                if existing.title == title and existing.body == body and existing.tone is tone:
                    return existing
        if dwell_ms is None:
            if tone is Tone.ERROR:
                dwell_ms = self.config.error_dwell_ms
            elif tone is Tone.WARNING:
                dwell_ms = self.config.warning_dwell_ms
            else:
                dwell_ms = self.config.info_dwell_ms
        is_sticky = bool(sticky) if sticky is not None else (tone is Tone.ERROR or dwell_ms <= 0)
        dwell = 0 if is_sticky else max(1, int(dwell_ms))
        toast = Toast(
            id=self._next_id,
            title=str(title),
            body=str(body),
            tone=tone,
            dwell_ms=dwell,
            remaining_ms=dwell,
            action_label=action_label,
            action_id=action_id,
            sticky=is_sticky,
            progress=progress,
            source=source,
        )
        self._next_id += 1
        self._visible.insert(0, toast)
        self._history.append(toast)
        if len(self._history) > self.config.history_limit:
            self._history = self._history[-self.config.history_limit :]
        while len(self._visible) > self.config.max_visible:
            oldest = self._visible.pop()
            oldest.dismissed = True
        if self.legacy_bridge is not None:
            try:
                self.legacy_bridge(toast)
            except Exception:
                self.legacy_bridge = None
        return toast

    def info(self, title: str, body: str = "", **kwargs: Any) -> Toast:
        return self.push(title, body, tone=Tone.INFO, **kwargs)

    def success(self, title: str, body: str = "", **kwargs: Any) -> Toast:
        return self.push(title, body, tone=Tone.SUCCESS, **kwargs)

    def warning(self, title: str, body: str = "", **kwargs: Any) -> Toast:
        return self.push(title, body, tone=Tone.WARNING, **kwargs)

    def error(self, title: str, body: str = "", **kwargs: Any) -> Toast:
        return self.push(title, body, tone=Tone.ERROR, **kwargs)

    def dismiss(self, toast_id: int) -> bool:
        for index, toast in enumerate(self._visible):
            if toast.id == toast_id:
                toast.dismissed = True
                del self._visible[index]
                return True
        return False

    def dismiss_oldest(self) -> Optional[Toast]:
        if not self._visible:
            return None
        toast = self._visible.pop()
        toast.dismissed = True
        return toast

    def dismiss_latest(self) -> Optional[Toast]:
        if not self._visible:
            return None
        toast = self._visible.pop(0)
        toast.dismissed = True
        return toast

    def clear(self) -> int:
        count = len(self._visible)
        for toast in self._visible:
            toast.dismissed = True
        self._visible.clear()
        return count

    def activate(self, toast_id: int) -> Optional[Toast]:
        """Activate a toast action; sticky errors dismiss on activation."""

        for toast in self._visible:
            if toast.id == toast_id:
                if toast.is_error or toast.sticky:
                    self.dismiss(toast_id)
                return toast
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

    def tick(self, *, now: Optional[float] = None, modal_open: Optional[bool] = None) -> list[Toast]:
        """Advance timers and return the toasts dismissed in this tick."""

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
            if toast.should_auto_dismiss:
                toast.remaining_ms = max(0, int(toast.remaining_ms - delta_ms))
                if toast.remaining_ms <= 0:
                    toast.dismissed = True
                    dismissed.append(toast)
                    continue
            still_visible.append(toast)
        self._visible = still_visible
        return dismissed

    def update_progress(self, toast_id: int, fraction: Optional[float]) -> bool:
        for toast in self._visible:
            if toast.id == toast_id:
                toast.progress = None if fraction is None else max(0.0, min(1.0, float(fraction)))
                return True
        return False

    # -- plain fallback ----------------------------------------------------

    def plain_lines(self, *, include_history: bool = False) -> list[str]:
        source = self.history if include_history else self._visible
        lines: list[str] = []
        for toast in source:
            prefix = {
                Tone.INFO: "info",
                Tone.SUCCESS: "success",
                Tone.WARNING: "warning",
                Tone.ERROR: "error",
                Tone.NEUTRAL: "note",
                Tone.ACCENT: "note",
            }.get(toast.tone, "info")
            text = toast.title
            if toast.body:
                text = f"{text}: {toast.body}"
            lines.append(f"{prefix}: {text}")
        return lines


__all__ = [
    "MAX_HISTORY",
    "MAX_VISIBLE_TOASTS",
    "Toast",
    "ToastConfig",
    "ToastManager",
]
