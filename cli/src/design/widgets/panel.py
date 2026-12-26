"""Panel component: a titled, optionally collapsible section card."""

from __future__ import annotations

from typing import Any, Optional, Tuple

from rich.console import Console, ConsoleOptions, Group, RenderableType
from rich.text import Text
from textual import events
from textual.message import Message

from .base import AnimatedWidget, state_text
from .box import Box, coerce_content
from .theme import (
    glyph,
    severity_color,
    severity_icon,
    spinner_spec,
    token,
)

_VARIANT_TOKENS = {
    "default": "border",
    "neutral": "border",
    "muted": "muted",
    "primary": "primary",
    "accent": "accent",
    "info": "info",
    "success": "success",
    "ok": "success",
    "warning": "warning",
    "warn": "warning",
    "error": "error",
    "danger": "error",
    "critical": "error",
}


def _variant_color(variant: str) -> str:
    key = (variant or "default").strip().lower()
    return token(_VARIANT_TOKENS.get(key, key), token("border"))


class Panel:
    """Pure Rich renderable for a section panel.

    Supports header icon/badge/status, description, collapsible state,
    loading/empty bodies and disabled styling.
    """

    def __init__(
        self,
        content: Any = "",
        *,
        title: Optional[str] = None,
        description: Optional[str] = None,
        footer: Optional[str] = None,
        icon: Optional[str] = None,
        badge: Optional[str] = None,
        status: Optional[str] = None,
        variant: str = "default",
        show_header: bool = True,
        collapsible: bool = False,
        collapsed: bool = False,
        box_style: str = "rounded",
        padding: Tuple[int, int] = (1, 2),
        width: Optional[int] = None,
        loading: bool = False,
        empty: bool = False,
        loading_text: str = "Loading…",
        empty_text: str = "Nothing to display",
        loading_frame: Optional[str] = None,
        disabled: bool = False,
        focused: bool = False,
        markup: bool = False,
    ) -> None:
        self.content = content
        self.title = title
        self.description = description
        self.footer = footer
        self.icon = icon
        self.badge = badge
        self.status = status
        self.variant = variant
        self.show_header = show_header
        self.collapsible = collapsible
        self.collapsed = collapsed and collapsible
        self.box_style = box_style
        self.padding = padding
        self.width = width
        self.loading = loading
        self.empty = empty
        self.loading_text = loading_text
        self.empty_text = empty_text
        self.loading_frame = loading_frame
        self.disabled = disabled
        self.focused = focused
        self.markup = markup

    def _header_renderable(self) -> Optional[RenderableType]:
        if not self.show_header:
            return None
        if not any(
            (
                self.title is not None,
                self.description is not None,
                self.icon is not None,
                self.badge is not None,
                self.status is not None,
            )
        ):
            return None
        accent = _variant_color(self.variant)
        if self.disabled:
            accent = token("muted")
        lines = []
        first = Text()
        if self.collapsible:
            expander = glyph("triangle_down") if not self.collapsed else glyph("triangle_right")
            first.append(f"{expander} ", style=token("muted"))
        icon = self.icon
        if icon is None and self.status:
            icon = severity_icon(self.status)
        if icon:
            first.append(f"{icon} ", style=accent)
        if self.title is not None:
            first.append(str(self.title), style=f"bold {accent}")
        if self.status:
            status_color = token("muted") if self.disabled else severity_color(self.status)
            first.append(" " + severity_icon(self.status), style=status_color)
        if self.badge:
            badge_style = token("muted") if self.disabled else token("info")
            first.append("  ")
            first.append(str(self.badge), style=f"bold {badge_style}")
        lines.append(first)
        if self.description:
            lines.append(Text(str(self.description), style=token("muted")))
        return Group(*lines)

    def _body_renderable(self) -> Optional[RenderableType]:
        state = state_text(
            loading=self.loading,
            empty=self.empty,
            loading_text=self.loading_text,
            empty_text=self.empty_text,
            loading_frame=self.loading_frame,
            disabled=self.disabled,
        )
        if state is not None:
            return state
        if self.collapsed:
            return None
        content = coerce_content(self.content, markup=self.markup)
        if self.footer:
            return Group(content, Text(""), Text(str(self.footer), style=token("muted")))
        return content

    def __rich_console__(self, console: Console, options: ConsoleOptions):
        parts = []
        header = self._header_renderable()
        if header is not None:
            parts.append(header)
            body = self._body_renderable()
            if body is not None:
                # Separate header from body with a blank line for readability.
                from rich.console import Group

                parts.append(Group(Text(""), body))
        else:
            body = self._body_renderable()
            if body is not None:
                parts.append(body)
        inner: RenderableType = parts[0] if len(parts) == 1 else Group(*parts)
        border = _variant_color(self.variant) if self.variant not in ("default", "neutral") else None
        yield Box(
            inner,
            style=self.box_style,
            padding=self.padding,
            width=self.width,
            border_style=border,
            loading=False,
            empty=False,
            disabled=self.disabled,
            focused=self.focused,
            body_style=f"on {token('surface')}",
        )

    def __rich_repr__(self):
        yield "title", self.title, None
        yield "variant", self.variant, "default"
        yield "collapsible", self.collapsible, False
        yield "collapsed", self.collapsed, False


class PanelWidget(AnimatedWidget):
    """Textual panel card with optional collapse/expand interaction."""

    can_focus = True

    DEFAULT_CSS = """
    PanelWidget {
        width: 100%;
        height: auto;
        padding: 0;
        margin: 0;
    }
    PanelWidget:focus {
        background: transparent;
    }
    """

    class Toggled(Message):
        """Posted when a collapsible panel is expanded or collapsed."""

        def __init__(self, panel: "PanelWidget", collapsed: bool) -> None:
            super().__init__()
            self.panel = panel
            self.collapsed = collapsed

        @property
        def control(self) -> "PanelWidget":
            return self.panel

    def __init__(
        self,
        content: Any = "",
        *,
        title: Optional[str] = None,
        description: Optional[str] = None,
        footer: Optional[str] = None,
        icon: Optional[str] = None,
        badge: Optional[str] = None,
        status: Optional[str] = None,
        variant: str = "default",
        show_header: bool = True,
        collapsible: bool = False,
        collapsed: bool = False,
        box_style: str = "rounded",
        padding: Tuple[int, int] = (1, 2),
        markup: bool = False,
        loading: bool = False,
        empty: bool = False,
        loading_text: str = "Loading…",
        empty_text: str = "Nothing to display",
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
        self.content = content
        self.title = title
        self.description = description
        self.footer = footer
        self.icon = icon
        self.badge = badge
        self.status = status
        self.variant = variant
        self.show_header = show_header
        self.collapsible = bool(collapsible)
        self._collapsed = bool(collapsed) and self.collapsible
        self.box_style = box_style
        self.padding = padding
        self.markup = markup
        self._spinner_frames = spinner_spec("braille")[0] or (glyph("running"),)
        self._frame_index = 0

    # -- state -------------------------------------------------------------
    @property
    def collapsed(self) -> bool:
        return self._collapsed

    @collapsed.setter
    def collapsed(self, value: bool) -> None:
        self.set_collapsed(value)

    @property
    def expanded(self) -> bool:
        return not self._collapsed

    def _should_animate(self) -> bool:
        return bool(self.loading)

    def _animation_tick(self) -> None:
        self._frame_index = (self._frame_index + 1) % max(1, len(self._spinner_frames))

    def _current_frame(self) -> str:
        return self._spinner_frames[self._frame_index % len(self._spinner_frames)]

    # -- public API --------------------------------------------------------
    def set_content(self, content: Any) -> None:
        self.content = content
        self.refresh(layout=True)

    def set_title(self, title: Optional[str], *, description: Optional[str] = None) -> None:
        self.title = title
        if description is not None:
            self.description = description
        self.refresh(layout=True)

    def set_badge(self, badge: Optional[str], *, status: Optional[str] = None) -> None:
        self.badge = badge
        if status is not None:
            self.status = status
        self.refresh(layout=True)

    def set_collapsed(self, collapsed: bool, *, post_message: bool = True) -> None:
        if not self.collapsible:
            return
        new_value = bool(collapsed)
        if new_value == self._collapsed:
            return
        self._collapsed = new_value
        self.refresh(layout=True)
        if post_message:
            self.post_message(self.Toggled(self, self._collapsed))

    def toggle(self) -> None:
        if self.collapsible and not self.disabled:
            self.set_collapsed(not self._collapsed)

    def expand(self) -> None:
        self.set_collapsed(False)

    def collapse(self) -> None:
        self.set_collapsed(True)

    # -- events ------------------------------------------------------------
    def on_click(self, event: events.Click) -> None:
        if self.collapsible and not self.disabled:
            self.focus()
            self.toggle()
            event.stop()

    def on_key(self, event: events.Key) -> None:
        if event.key in ("enter", "space") and self.collapsible and not self.disabled:
            self.toggle()
            event.stop()
            event.prevent_default()

    def watch_has_focus(self, has_focus: bool) -> None:
        super().watch_has_focus(has_focus)
        self.refresh()

    # -- render ------------------------------------------------------------
    def renderable(self) -> Panel:
        return Panel(
            self.content,
            title=self.title,
            description=self.description,
            footer=self.footer,
            icon=self.icon,
            badge=self.badge,
            status=self.status,
            variant=self.variant,
            show_header=self.show_header,
            collapsible=self.collapsible,
            collapsed=self._collapsed,
            box_style=self.box_style,
            padding=self.padding,
            loading=bool(self.loading),
            empty=bool(self.empty),
            loading_text=self.loading_text,
            empty_text=self.empty_text,
            loading_frame=self._current_frame() if self.loading else None,
            disabled=bool(self.disabled),
            focused=bool(self.has_focus),
            markup=self.markup,
        )


__all__ = ["Panel", "PanelWidget"]
