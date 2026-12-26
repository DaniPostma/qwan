"""Textual widget container for the toast notification system.

``ToastHost`` is a dockable/embeddable ``Vertical`` container that mirrors the
manager's visible stack as child ``ToastWidget`` instances.  Each toast widget
renders its body via :class:`RichToastRenderer`, exposes real Textual action
buttons, pauses auto-dismiss while hovered (and while an action is hovered or
running), and refreshes when the manager emits events or animations advance.

Textual is optional at import time so non-TUI environments can still import
``shell.toasts``; instantiating these classes without Textual raises a clear
``ImportError``.
"""

from __future__ import annotations

import re
from typing import Any, Hashable

from .animation import AnimationTrack
from .manager import ToastEvent, ToastManager
from .models import Toast, ToastAction
from .render import RichToastRenderer

TEXTUAL_AVAILABLE = False
try:  # pragma: no cover - exercised only when Textual is installed
    from textual.app import ComposeResult
    from textual.containers import Horizontal, Vertical
    from textual.widgets import Button, Static

    TEXTUAL_AVAILABLE = True
except Exception:  # pragma: no cover - fallback when Textual is absent
    ComposeResult = Any  # type: ignore[assignment,misc]
    Horizontal = None  # type: ignore[assignment,misc]
    Vertical = None  # type: ignore[assignment,misc]
    Button = None  # type: ignore[assignment,misc]
    Static = None  # type: ignore[assignment,misc]


_SAFE_ID_RE = re.compile(r"[^a-zA-Z0-9_-]+")


def _safe_id(value: str) -> str:
    cleaned = _SAFE_ID_RE.sub("-", str(value)).strip("-")
    return cleaned or "toast"


if TEXTUAL_AVAILABLE:

    class _ActionButton(Button):  # type: ignore[misc,valid-type]
        """Action button that reports hover state and triggers manager callbacks."""

        def __init__(
            self,
            manager: ToastManager,
            toast_id: str,
            action: ToastAction,
            **kwargs: Any,
        ) -> None:
            super().__init__(
                action.label,
                id=f"toast-btn-{_safe_id(toast_id)}-{_safe_id(action.id)}",
                disabled=action.disabled,
                variant="primary" if action.primary else "default",
                **kwargs,
            )
            self._manager = manager
            self._toast_id = toast_id
            self._action_id = action.id

        def on_enter(self, event: Any) -> None:  # noqa: D401 - event handler
            self._manager.action_hover(self._toast_id, True)

        def on_leave(self, event: Any) -> None:  # noqa: D401 - event handler
            self._manager.action_hover(self._toast_id, False)

        def on_button_pressed(self, event: Any) -> None:
            event.stop()
            self._manager.trigger_action(self._toast_id, self._action_id)

        def update_action(self, action: ToastAction) -> None:
            try:
                self.label = action.label
                self.disabled = action.disabled
                self.variant = "primary" if action.primary else "default"
            except Exception:
                pass

    class ToastWidget(Vertical):  # type: ignore[misc,valid-type]
        """One rendered toast card with body text and action buttons."""

        DEFAULT_CSS = """
        ToastWidget {
            height: auto;
            width: 1fr;
            layout: vertical;
            padding: 0;
        }
        ToastWidget > .toast-body {
            height: auto;
            width: 1fr;
        }
        ToastWidget > .toast-actions {
            height: auto;
            width: 1fr;
            layout: horizontal;
        }
        ToastWidget > .toast-actions > Button {
            width: auto;
            min-width: 8;
            margin: 0 1 0 0;
        }
        """

        def __init__(
            self,
            manager: ToastManager,
            toast_id: str,
            *,
            renderer: RichToastRenderer | None = None,
            **kwargs: Any,
        ) -> None:
            kwargs.setdefault("id", f"toast-{_safe_id(toast_id)}")
            super().__init__(**kwargs)
            self.manager = manager
            self.toast_id = toast_id
            self.renderer = renderer or RichToastRenderer()
            self._buttons: dict[str, Any] = {}
            self._toast: Toast | None = None
            self._update_pending = False

        def compose(self) -> ComposeResult:
            toast = self.manager.get(self.toast_id)
            if toast is None:
                return
            self._toast = toast
            yield Static(
                self.renderer.render_toast(toast, compact=True),
                classes="toast-body",
                id=f"toast-body-{_safe_id(self.toast_id)}",
            )
            if toast.actions:
                with Horizontal(classes="toast-actions"):
                    for action in toast.actions:
                        button = _ActionButton(self.manager, self.toast_id, action)
                        self._buttons[action.id] = button
                        yield button

        def on_enter(self, event: Any) -> None:
            if self.manager.config.pause_on_hover:
                self.manager.pause(self.toast_id, "hover")

        def on_leave(self, event: Any) -> None:
            self.manager.resume(self.toast_id, "hover")

        def on_unmount(self) -> None:
            self.manager.resume(self.toast_id, "hover")
            self.manager.resume(self.toast_id, "action_hover")
            self._buttons.clear()

        def update_toast(self, toast: Toast | None = None) -> None:
            item = toast if toast is not None else self.manager.get(self.toast_id)
            if item is None:
                return
            self._toast = item
            try:
                body = self.query_one(f"#toast-body-{_safe_id(self.toast_id)}", Static)
                body.update(self.renderer.render_toast(item, compact=True))
            except Exception:
                pass
            for action in item.actions:
                button = self._buttons.get(action.id)
                if button is not None:
                    button.update_action(action)

    class ToastHost(Vertical):  # type: ignore[misc,valid-type]
        """Container that mirrors ``ToastManager.visible()`` as toast widgets."""

        DEFAULT_CSS = """
        ToastHost {
            height: auto;
            width: 1fr;
            layout: vertical;
        }
        """

        def __init__(
            self,
            manager: ToastManager | None = None,
            *,
            renderer: RichToastRenderer | None = None,
            **kwargs: Any,
        ) -> None:
            super().__init__(**kwargs)
            self.manager = manager or ToastManager()
            self.renderer = renderer or RichToastRenderer()
            self._unsubscribe = None
            self._timer = None
            self._widgets: dict[str, ToastWidget] = {}
            self._signatures: dict[str, Hashable] = {}
            self._mounted = False
            self._rebuilding = False
            self._pending_refresh = False

        def on_mount(self) -> None:
            self._mounted = True
            self._unsubscribe = self.manager.subscribe(self._on_event)
            interval = max(0.02, float(self.manager.config.tick_interval))
            self._timer = self.set_interval(interval, self._tick)
            self.refresh_toasts()

        def on_unmount(self) -> None:
            self._mounted = False
            if self._unsubscribe is not None:
                try:
                    self._unsubscribe()
                finally:
                    self._unsubscribe = None
            if self._timer is not None:
                try:
                    self._timer.stop()
                except Exception:
                    pass
                self._timer = None

        # ------------------------------------------------------------ events
        def _on_event(self, event: ToastEvent) -> None:
            if event.kind in (
                "notified",
                "shown",
                "queued",
                "dismissed",
                "dropped",
                "updated",
                "progress",
                "deduplicated",
                "restored",
            ):
                self.refresh_toasts()

        def _tick(self) -> None:
            try:
                self.manager.tick()
            except Exception:
                pass
            if self.manager.has_active_animations() or self.manager.exiting():
                self.refresh_toasts()

        def refresh_toasts(self) -> None:
            """Schedule a rebuild/update of the toast widgets."""

            if not self._mounted:
                return
            try:
                self.app.call_from_thread(self._start_refresh)
            except Exception:
                try:
                    self.call_later(self._start_refresh)
                except Exception:
                    self._pending_refresh = True

        def _start_refresh(self) -> None:
            if not self._mounted:
                return
            if self._rebuilding:
                self._pending_refresh = True
                return
            try:
                self.run_worker(
                    self._rebuild(),
                    exclusive=True,
                    group="toast-refresh",
                )
            except Exception:
                self._rebuilding = False
                self._pending_refresh = True

        @staticmethod
        def _signature(toast: Toast) -> Hashable:
            actions_sig = tuple(
                (
                    action.id,
                    action.label,
                    action.primary,
                    action.disabled,
                    action.closes,
                    action.shortcut,
                )
                for action in toast.actions
            )
            progress = toast.progress
            progress_sig = (
                None
                if progress is None
                else (progress.value, progress.label)
            )
            return (
                toast.id,
                toast.severity.value,
                toast.title,
                toast.message,
                toast.count,
                toast.persistent,
                toast.timeout,
                toast.paused,
                bool(toast.pause_reasons),
                toast.source,
                toast.updated_at,
                progress_sig,
                actions_sig,
            )

        async def _rebuild(self) -> None:
            self._rebuilding = True
            try:
                visible = self.manager.visible()
                wanted = {toast.id for toast in visible}
                for toast_id in list(self._widgets):
                    if toast_id not in wanted:
                        widget = self._widgets.pop(toast_id)
                        self._signatures.pop(toast_id, None)
                        try:
                            await widget.remove()
                        except Exception:
                            pass
                for toast in visible:
                    signature = self._signature(toast)
                    widget = self._widgets.get(toast.id)
                    if widget is None or self._signatures.get(toast.id) != signature:
                        if widget is not None:
                            try:
                                await widget.remove()
                            except Exception:
                                pass
                        widget = ToastWidget(
                            self.manager,
                            toast.id,
                            renderer=self.renderer,
                        )
                        self._widgets[toast.id] = widget
                        self._signatures[toast.id] = signature
                        try:
                            await self.mount(widget)
                        except Exception:
                            self._widgets.pop(toast.id, None)
                            self._signatures.pop(toast.id, None)
                    else:
                        widget.update_toast(toast)
            finally:
                self._rebuilding = False
                if self._pending_refresh:
                    self._pending_refresh = False
                    self.refresh_toasts()

        def widget_for(self, toast_id: str) -> "ToastWidget | None":
            return self._widgets.get(toast_id)

else:

    class _MissingTextual:
        """Placeholder that raises a helpful error when Textual is absent."""

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            raise ImportError(
                "Textual is required to use shell.toasts.widget; "
                "install the 'textual' package or use RichToastRenderer"
            )

    class ToastWidget(_MissingTextual):  # type: ignore[no-redef]
        pass

    class ToastHost(_MissingTextual):  # type: ignore[no-redef]
        pass


__all__ = [
    "TEXTUAL_AVAILABLE",
    "ToastHost",
    "ToastWidget",
]
