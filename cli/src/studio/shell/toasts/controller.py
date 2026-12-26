"""High-level facade wiring the toast queue, center, sound, and mouse input.

Hosts (Textual, Rich snapshots, or a plain console) drive one
:class:`NotificationSystem`: push notifications, call :meth:`tick` with an
injectable clock, route keys/mouse, and call :meth:`render` with the shell
canvas and layout plan.  No third-party package is imported at module load.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Optional

from ..canvas import Canvas
from ..glyphs import ShellGlyphs
from ..layout import toast_rect
from ..models import Rect
from .center import NotificationCenter
from .models import (
    NotificationSummary,
    Severity,
    Toast,
    ToastAction,
    ToastConfig,
)
from .queue import ActionResult, ToastQueue
from .render import draw_center, draw_toast_stack, make_kit, toast_action_layout
from .sound import SoundController, SoundPolicy
from .store import NotificationStore


@dataclass(frozen=True)
class MouseEvent:
    """Framework-neutral mouse event (cell coordinates, top-left origin)."""

    x: int
    y: int
    button: str = "left"
    clicks: int = 1
    scroll: int = 0
    shift: bool = False
    ctrl: bool = False

    @property
    def is_left(self) -> bool:
        return str(self.button).lower() in ("left", "1")

    @property
    def is_wheel(self) -> bool:
        return bool(self.scroll)


def _topbar_height(plan: Any) -> int:
    topbar = getattr(plan, "topbar", None)
    height = getattr(topbar, "height", None)
    if height is not None:
        return max(0, int(height))
    return 2


class NotificationSystem:
    """Single integration point for Run 4 notifications and toasts."""

    def __init__(
        self,
        config: Optional[ToastConfig] = None,
        *,
        clock: Callable[[], float] = time.monotonic,
        store: Optional[NotificationStore] = None,
        store_path: Optional[Any] = None,
        sound: Optional[SoundController] = None,
        sound_policy: Optional[SoundPolicy] = None,
        env: Optional[Any] = None,
        center: Optional[NotificationCenter] = None,
        glyphs: Optional[ShellGlyphs] = None,
    ) -> None:
        self.config = config or ToastConfig()
        if store is None and store_path is not None:
            store = NotificationStore(store_path)
        self.store = store
        if sound is not None:
            self.sound = sound
        elif sound_policy is not None:
            self.sound = SoundController(sound_policy, env=env)
        else:
            self.sound = SoundController.from_env(env=env)
        self.queue = ToastQueue(
            self.config,
            clock=clock,
            store=self.store,
            sound=self.sound,
        )
        self.center = center or NotificationCenter(self.queue)
        self.center.queue = self.queue
        self.glyphs = glyphs or ShellGlyphs()
        self.last_action: Optional[ActionResult] = None
        self.last_plan: Optional[Any] = None

    # -- queries -----------------------------------------------------------

    @property
    def visible(self) -> list[Toast]:
        return self.queue.visible

    @property
    def history(self) -> list[Toast]:
        return self.queue.history

    @property
    def persistent(self) -> list[Toast]:
        return self.queue.persistent

    @property
    def center_open(self) -> bool:
        return self.center.open

    def __len__(self) -> int:
        return len(self.queue)

    def summary(self) -> NotificationSummary:
        return self.queue.summary()

    def get(self, toast_id: int) -> Optional[Toast]:
        return self.queue.get(toast_id)

    # -- notifications -----------------------------------------------------

    def push(self, title: str, body: str = "", **kwargs: Any) -> Toast:
        return self.queue.push(title, body, **kwargs)

    def info(self, title: str, body: str = "", **kwargs: Any) -> Toast:
        return self.queue.info(title, body, **kwargs)

    def success(self, title: str, body: str = "", **kwargs: Any) -> Toast:
        return self.queue.success(title, body, **kwargs)

    def warning(self, title: str, body: str = "", **kwargs: Any) -> Toast:
        return self.queue.warning(title, body, **kwargs)

    def error(self, title: str, body: str = "", **kwargs: Any) -> Toast:
        return self.queue.error(title, body, **kwargs)

    def dismiss(self, toast_id: int, *, silent: bool = False) -> bool:
        return self.queue.dismiss(toast_id, silent=silent)

    def clear(self, *, silent: bool = False) -> int:
        return self.queue.clear(silent=silent)

    def resolve(self, toast_id: int, *, summary: str = "") -> Optional[Toast]:
        return self.queue.resolve(toast_id, summary=summary)

    def mark_read(self, toast_id: int) -> bool:
        return self.queue.mark_read(toast_id)

    def mark_all_read(self) -> int:
        return self.queue.mark_all_read()

    def clear_history(self, *, include_persistent: bool = False) -> int:
        return self.queue.clear_history(include_persistent=include_persistent)

    def update_progress(
        self,
        toast_id: int,
        fraction: Optional[float],
        label: str = "",
    ) -> bool:
        return self.queue.update_progress(toast_id, fraction, label)

    def invoke_action(
        self,
        toast_id: int,
        action_id: Optional[str] = None,
    ) -> ActionResult:
        result = self.queue.invoke_action(toast_id, action_id)
        self.last_action = result
        return result

    def flush(self) -> bool:
        return self.queue.flush()

    # -- timers / modal ----------------------------------------------------

    def tick(
        self,
        *,
        now: Optional[float] = None,
        modal_open: Optional[bool] = None,
    ) -> list[Toast]:
        dismissed = self.queue.tick(now=now, modal_open=modal_open)
        if self.center.open:
            self.center._clamp(self.queue)
        return dismissed

    def pause(self) -> None:
        self.queue.pause()

    def resume(self) -> None:
        self.queue.resume()

    def set_modal_open(self, is_open: bool) -> None:
        self.queue.set_modal_open(is_open)

    # -- center ------------------------------------------------------------

    def open_center(self) -> bool:
        opened = self.center.open_center(self.queue)
        if opened:
            self.center._clamp(self.queue)
        return opened

    def close_center(self) -> bool:
        return self.center.close_center(self.queue)

    def toggle_center(self) -> bool:
        if self.center.open:
            self.close_center()
            return False
        self.open_center()
        return True

    # -- input routing -----------------------------------------------------

    def handle_key(self, key: str) -> bool:
        """Handle F8/center keys; returns True when state changed."""

        raw = str(key or "")
        if self.center.open:
            if raw == "F8":
                return self.close_center()
            return self.center.handle_key(raw, self.queue)
        if raw == "F8":
            return self.open_center()
        return False

    def handle_mouse(
        self,
        event: MouseEvent,
        *,
        plan: Optional[Any] = None,
        modal_open: bool = False,
    ) -> bool:
        """Route clicks/wheel; toasts are blocked while a modal is open."""

        if modal_open:
            return False
        if self.center.open:
            return self.center.handle_mouse(event, self.queue)
        if getattr(event, "scroll", 0):
            return False
        if not getattr(event, "is_left", str(getattr(event, "button", "")).lower() in ("left", "1")):
            return False
        active_plan = plan or self.last_plan
        if active_plan is None:
            return False
        width = int(getattr(active_plan, "width", 0))
        height = int(getattr(active_plan, "height", 0))
        if width <= 0 or height <= 0:
            return False
        topbar_height = _topbar_height(active_plan)
        limit = max(1, int(self.config.max_visible))
        x = int(getattr(event, "x", -1))
        y = int(getattr(event, "y", -1))
        for index, toast in enumerate(self.queue.visible[:limit]):
            rect = toast_rect(
                index,
                width,
                height,
                topbar_height=topbar_height,
                max_visible=limit,
            )
            if rect.is_empty or not rect.contains(x, y):
                continue
            for hit in toast_action_layout(toast, rect, self.glyphs):
                if hit.rect.contains(x, y):
                    if hit.action.disabled:
                        self.last_action = ActionResult(
                            ok=False,
                            toast=toast,
                            action=hit.action,
                            error=hit.action.disabled_reason or "Action is disabled",
                            handled=True,
                        )
                        return True
                    self.last_action = self.queue.invoke_action(
                        toast.id, hit.action.id
                    )
                    return True
            if toast.severity in (Severity.INFO, Severity.SUCCESS):
                return self.queue.dismiss(toast.id)
            # Warning/error bodies stay until an explicit action or dismissal.
            return True
        return False

    # -- rendering ---------------------------------------------------------

    def render(
        self,
        canvas: Canvas,
        plan: Any,
        kit: Optional[Any] = None,
    ) -> None:
        """Draw the center if open, otherwise the toast stack."""

        active_kit = kit if kit is not None else make_kit(glyphs=self.glyphs)
        glyphs = getattr(active_kit, "glyphs", None)
        if glyphs is not None:
            self.glyphs = glyphs
        self.last_plan = plan
        if self.center.open:
            draw_center(canvas, plan, self.center, self.queue, active_kit)
        else:
            draw_toast_stack(canvas, plan, self.queue, active_kit)

    # -- plain fallback ----------------------------------------------------

    def plain_lines(self, *, include_history: bool = False) -> list[str]:
        return self.queue.plain_lines(include_history=include_history)

    def center_plain_lines(
        self,
        *,
        include_help: Optional[bool] = None,
        width: int = 72,
    ) -> list[str]:
        return self.center.plain_lines(
            self.queue,
            include_help=include_help,
            width=width,
        )


__all__ = ["MouseEvent", "NotificationSystem"]
