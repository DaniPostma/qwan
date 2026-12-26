"""Toast notifications: item, renderable, widget and host/stack."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any, Iterable, List, Optional, Sequence, Union

from rich.console import Console, ConsoleOptions, Group, RenderableType
from rich.text import Text
from textual import events
from textual.app import ComposeResult
from textual.message import Message
from textual.widget import Widget

from .base import AnimatedWidget
from .box import Box
from .theme import (
    glyph,
    severity_color,
    severity_icon,
    spinner_spec,
    text_width,
    token,
    truncate,
)

_UNSET = object()


@dataclass
class ToastItem:
    """Data describing one toast notification."""

    message: str
    title: Optional[str] = None
    severity: str = "info"
    timeout: float = 4.0
    action_label: Optional[str] = None
    dismissible: bool = True
    id: Optional[str] = None
    data: Any = None

    def __post_init__(self) -> None:
        self.message = "" if self.message is None else str(self.message)
        if self.title is not None:
            self.title = str(self.title)
        self.severity = (self.severity or "info").strip().lower()
        if self.id is None:
            self.id = uuid.uuid4().hex[:8]
        self.timeout = 4.0 if self.timeout is None else float(self.timeout)

    def __rich_repr__(self):
        yield "id", self.id
        yield "severity", self.severity, "info"
        yield "message", self.message
        yield "title", self.title, None


@dataclass
class ToastAction(Message):
    """Posted when the user activates a toast's action (Enter/click)."""

    toast: "ToastWidget"
    item: ToastItem

    @property
    def control(self) -> "ToastWidget":
        return self.toast


@dataclass
class ToastDismissed(Message):
    """Posted when a toast is closed (timeout, escape, close click, API)."""

    toast: "ToastWidget"
    item: ToastItem
    reason: str = "dismissed"

    @property
    def control(self) -> "ToastWidget":
        return self.toast


class Toast:
    """Pure Rich renderable for a single toast card."""

    def __init__(
        self,
        item: Optional[ToastItem] = None,
        *,
        message: str = "",
        title: Optional[str] = None,
        severity: str = "info",
        timeout: Optional[float] = None,
        remaining: Optional[float] = None,
        action_label: Optional[str] = None,
        dismissible: bool = True,
        width: Optional[int] = None,
        focused: bool = False,
        loading: bool = False,
        empty: bool = False,
        loading_text: str = "Loading…",
        empty_text: str = "No notifications",
        loading_frame: Optional[str] = None,
        disabled: bool = False,
    ) -> None:
        self.item = item if item is not None else ToastItem(
            message=message,
            title=title,
            severity=severity,
            timeout=4.0 if timeout is None else float(timeout),
            action_label=action_label,
            dismissible=dismissible,
        )
        self.remaining = remaining
        self.width = width
        self.focused = bool(focused)
        self.loading = bool(loading)
        self.empty = bool(empty)
        self.loading_text = loading_text
        self.empty_text = empty_text
        self.loading_frame = loading_frame
        self.disabled = bool(disabled)

    def _build_lines(self, inner_width: int) -> List[Text]:
        item = self.item
        inner = max(1, int(inner_width))
        lines: List[Text] = []
        if self.loading:
            frame = self.loading_frame if self.loading_frame is not None else glyph("running")
            line = Text(f"{frame} {self.loading_text}", style=token("primary"))
            line.truncate(inner, overflow="ellipsis")
            lines.append(line)
            return lines
        if self.empty:
            line = Text(self.empty_text, style=token("muted"))
            line.truncate(inner, overflow="ellipsis")
            lines.append(line)
            return lines

        color = severity_color(item.severity)
        if self.disabled:
            color = f"{token('muted')} dim"
        icon = severity_icon(item.severity)
        title = item.title if item.title is not None else item.severity.capitalize()

        header_left = Text()
        header_left.append(f"{icon} ", style=color)
        header_left.append(title, style=f"bold {color}")
        reserve_close = 2 if item.dismissible else 0
        header_left.truncate(max(1, inner - reserve_close), overflow="ellipsis")
        header = Text()
        header.append_text(header_left)
        if item.dismissible:
            gap = max(1, inner - text_width(header_left.plain) - 1)
            header.append(" " * gap)
            close_style = token("muted") if not self.focused else f"bold {token('text')}"
            if self.disabled:
                close_style = f"{token('muted')} dim"
            header.append(glyph("close"), style=close_style)
        lines.append(header)

        message_style = token("muted") if self.disabled else token("text")
        message_lines = item.message.split("\n") if item.message else [""]
        for part in message_lines:
            mline = Text(part, style=message_style)
            mline.truncate(inner, overflow="ellipsis")
            lines.append(mline)

        footer = Text()
        if item.action_label:
            action_style = token("muted") if self.disabled else f"bold {token('primary')}"
            footer.append(f"Enter: {item.action_label}", style=action_style)
        if item.timeout and item.timeout > 0 and self.remaining is not None:
            remaining_text = f"{max(0.0, float(self.remaining)):.0f}s"
            footer_plain_width = text_width(footer.plain)
            gap = inner - footer_plain_width - text_width(remaining_text)
            if gap > 0:
                footer.append(" " * gap)
            else:
                footer.append(" ")
            footer.append(remaining_text, style=token("muted"))
        if footer.plain:
            footer.truncate(inner, overflow="ellipsis")
            lines.append(footer)
        return lines

    def __rich_console__(self, console: Console, options: ConsoleOptions):
        total_width = max(8, int(self.width or options.max_width))
        inner_width = max(1, total_width - 4)
        lines = self._build_lines(inner_width)
        color = severity_color(self.item.severity)
        if self.disabled:
            color = token("muted")
        body_style = f"{token('text')} on {token('surface')}"
        if self.disabled:
            body_style = f"{body_style} dim"
        yield Box(
            Group(*lines),
            style="rounded",
            padding=(0, 1),
            width=total_width,
            border_style=color,
            body_style=body_style,
            disabled=False,
            expand=False,
        )

    def __rich_repr__(self):
        yield "item", self.item
        yield "remaining", self.remaining, None
        yield "width", self.width, None


class ToastStack:
    """Pure Rich renderable stacking several toasts vertically."""

    def __init__(
        self,
        items: Optional[Iterable[Union[ToastItem, Toast]]] = None,
        *,
        width: Optional[int] = None,
        empty: bool = False,
        empty_text: str = "No notifications",
        disabled: bool = False,
        max_visible: Optional[int] = None,
    ) -> None:
        self.items: List[Union[ToastItem, Toast]] = list(items or ())
        if max_visible is not None and max_visible > 0:
            self.items = self.items[-int(max_visible):]
        self.width = width
        self.empty = bool(empty)
        self.empty_text = empty_text
        self.disabled = bool(disabled)

    def __rich_console__(self, console: Console, options: ConsoleOptions):
        if self.empty or not self.items:
            line = Text(self.empty_text, style=token("muted"))
            line.truncate(options.max_width, overflow="ellipsis")
            yield line
            return
        renderables: List[RenderableType] = []
        for entry in self.items:
            if isinstance(entry, Toast):
                renderables.append(entry)
            else:
                renderables.append(
                    Toast(entry, width=self.width, disabled=self.disabled)
                )
        yield Group(*renderables)

    def __rich_repr__(self):
        yield "items", len(self.items), 0


class ToastWidget(AnimatedWidget):
    """Focusable single toast with countdown, action and dismiss handling."""

    can_focus = True
    ANIMATION_INTERVAL = 0.1

    DEFAULT_CSS = """
    ToastWidget {
        width: 44;
        height: auto;
        color: $text;
        background: transparent;
    }
    ToastWidget:focus {
        background: transparent;
    }
    ToastWidget.-disabled {
        color: $text-disabled;
    }
    """

    def __init__(
        self,
        item: Optional[ToastItem] = None,
        *,
        message: str = "",
        title: Optional[str] = None,
        severity: str = "info",
        timeout: Optional[float] = None,
        action_label: Optional[str] = None,
        dismissible: bool = True,
        width: Optional[int] = None,
        loading: bool = False,
        empty: bool = False,
        loading_text: str = "Loading…",
        empty_text: str = "No notifications",
        name: Optional[str] = None,
        id: Optional[str] = None,
        classes: Optional[str] = None,
        disabled: bool = False,
    ) -> None:
        super().__init__(
            loading=loading,
            empty=empty,
            loading_text=loading_text,
            empty_text=empty_text,
            name=name,
            id=id,
            classes=classes,
            disabled=disabled,
        )
        self.item = item if item is not None else ToastItem(
            message=message,
            title=title,
            severity=severity,
            timeout=4.0 if timeout is None else float(timeout),
            action_label=action_label,
            dismissible=dismissible,
        )
        self.width = width
        self._remaining: Optional[float] = None
        if self.item.timeout and self.item.timeout > 0:
            self._remaining = float(self.item.timeout)
        self._dismissed = False
        self._paused = False
        self._spinner_frames = spinner_spec("braille")[0] or (glyph("running"),)
        self._frame_index = 0

    # -- animation ---------------------------------------------------------
    def _should_animate(self) -> bool:
        if self._dismissed:
            return False
        if bool(self.loading):
            return True
        if self.disabled:
            return False
        return self._remaining is not None and self._remaining > 0

    def _animation_tick(self) -> None:
        if self.loading:
            self._frame_index = (self._frame_index + 1) % max(1, len(self._spinner_frames))
        if self.disabled or self._dismissed or self._paused:
            return
        if self._remaining is not None:
            self._remaining = max(0.0, self._remaining - self.ANIMATION_INTERVAL)
            if self._remaining <= 0:
                self._remaining = 0.0
                self.dismiss("timeout")

    def _current_frame(self) -> str:
        return self._spinner_frames[self._frame_index % len(self._spinner_frames)]

    # -- API ---------------------------------------------------------------
    @property
    def remaining(self) -> Optional[float]:
        return self._remaining

    @property
    def toast_id(self) -> Optional[str]:
        return self.item.id

    def pause_timer(self) -> None:
        self._paused = True

    def resume_timer(self) -> None:
        self._paused = False
        self._sync_animation()

    def dismiss(self, reason: str = "dismissed") -> None:
        if self._dismissed:
            return
        self._dismissed = True
        self._remaining = 0.0
        self._stop_animation()
        self.post_message(ToastDismissed(self, self.item, reason))

    def trigger_action(self) -> None:
        if self._dismissed or self.disabled:
            return
        if self.item.action_label:
            self.post_message(ToastAction(self, self.item))
        else:
            self.dismiss("enter")

    def _is_close_click(self, event: events.Click) -> bool:
        if not self.item.dismissible:
            return False
        width = int(self.size.width or self.width or 44)
        x = int(event.x)
        y = int(event.y)
        return y <= 2 and x >= max(0, width - 5)

    # -- events ------------------------------------------------------------
    def on_click(self, event: events.Click) -> None:
        if self.disabled:
            return
        if self._is_close_click(event):
            self.dismiss("close")
            event.stop()
            return
        if self.item.action_label and int(event.y) >= 3:
            # Clicking the footer triggers the action.
            self.trigger_action()
            event.stop()
            return
        self.focus()
        event.stop()

    def on_key(self, event: events.Key) -> None:
        if self.disabled:
            return
        key = event.key
        if key == "escape":
            self.dismiss("escape")
            event.stop()
            event.prevent_default()
        elif key in ("enter", "space"):
            self.trigger_action()
            event.stop()
            event.prevent_default()

    def watch_loading(self, loading: bool) -> None:
        super().watch_loading(loading)
        self._sync_animation()

    def watch_empty(self, empty: bool) -> None:
        super().watch_empty(empty)
        self._sync_animation()

    def watch_disabled(self, disabled: bool) -> None:
        super().watch_disabled(disabled)
        self._sync_animation()

    def renderable(self) -> Toast:
        return Toast(
            self.item,
            remaining=self._remaining,
            width=self.width,
            focused=bool(self.has_focus),
            loading=bool(self.loading),
            empty=bool(self.empty),
            loading_text=self.loading_text,
            empty_text=self.empty_text,
            loading_frame=self._current_frame() if self.loading else None,
            disabled=bool(self.disabled),
        )


class ToastHost(Widget):
    """Container that mounts toast widgets, enforcing visibility limits."""

    DEFAULT_CSS = """
    ToastHost {
        width: 100%;
        height: auto;
        layout: vertical;
        align-horizontal: right;
        background: transparent;
    }
    ToastHost > ToastWidget {
        width: 44;
        height: auto;
        margin: 0 0 1 0;
    }
    ToastHost.-disabled {
        opacity: 0.6;
    }
    """

    def __init__(
        self,
        *,
        max_visible: int = 4,
        width: int = 44,
        default_timeout: float = 4.0,
        default_severity: str = "info",
        empty_text: str = "No notifications",
        name: Optional[str] = None,
        id: Optional[str] = None,
        classes: Optional[str] = None,
        disabled: bool = False,
    ) -> None:
        super().__init__(name=name, id=id, classes=classes, disabled=disabled)
        self.max_visible = max(1, int(max_visible))
        self.width = max(8, int(width))
        self.default_timeout = float(default_timeout)
        self.default_severity = default_severity
        self.empty_text = empty_text
        self._empty_static: Optional[Any] = None

    # -- helpers -----------------------------------------------------------
    @property
    def toasts(self) -> List[ToastWidget]:
        result: List[ToastWidget] = []
        try:
            for child in self.children:
                if isinstance(child, ToastWidget):
                    result.append(child)
        except Exception:
            pass
        return result

    def _toast_for(self, target: Any) -> Optional[ToastWidget]:
        for toast in self.toasts:
            if target is toast or target is toast.item or target == toast.item.id:
                return toast
        return None

    # -- API ---------------------------------------------------------------
    def notify(
        self,
        message: str = "",
        *,
        title: Optional[str] = None,
        severity: Optional[str] = None,
        timeout: Optional[float] = None,
        action_label: Optional[str] = None,
        dismissible: bool = True,
        item: Optional[ToastItem] = None,
        data: Any = None,
    ) -> ToastWidget:
        """Create and mount a toast, returning its :class:`ToastWidget`."""
        if item is None:
            item = ToastItem(
                message=message,
                title=title,
                severity=severity or self.default_severity,
                timeout=self.default_timeout if timeout is None else float(timeout),
                action_label=action_label,
                dismissible=dismissible,
                data=data,
            )
        widget = ToastWidget(item, width=self.width, disabled=bool(self.disabled))
        widget.styles.width = self.width
        # Enforce max visible: dismiss the oldest toasts first.
        existing = self.toasts
        overflow = len(existing) + 1 - self.max_visible
        if overflow > 0:
            for old in existing[:overflow]:
                old.dismiss("overflow")
        self.mount(widget)
        return widget

    def show(self, item: ToastItem) -> ToastWidget:
        return self.notify(item=item)

    def dismiss(self, target: Any = None, reason: str = "api") -> None:
        if target is None:
            for toast in list(self.toasts):
                toast.dismiss(reason)
            return
        toast = self._toast_for(target)
        if toast is not None:
            toast.dismiss(reason)

    def clear(self, reason: str = "clear") -> None:
        self.dismiss(None, reason)

    # -- message handlers --------------------------------------------------
    def on_toast_dismissed(self, event: ToastDismissed) -> None:
        toast = event.toast
        try:
            toast.remove()
        except Exception:
            pass

    def on_toast_action(self, event: ToastAction) -> None:
        # Action toasts close once activated; the message keeps bubbling so
        # parents can react via ``on_toast_action``.
        self.dismiss(event.toast, "action")


__all__ = [
    "ToastItem",
    "ToastAction",
    "ToastDismissed",
    "Toast",
    "ToastStack",
    "ToastWidget",
    "ToastHost",
]
