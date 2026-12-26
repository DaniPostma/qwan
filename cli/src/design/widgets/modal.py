"""Modal dialog component: renderable, widget and full-screen ModalScreen."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, List, Optional, Sequence, Tuple, Union

from rich.console import Console, ConsoleOptions, Group, RenderableType
from rich.text import Text
from textual import events, on
from textual.app import ComposeResult
from textual.message import Message
from textual.screen import ModalScreen as _BaseModalScreen

from .base import AnimatedWidget
from .box import Box, coerce_content
from .theme import (
    glyph,
    severity_color,
    spinner_spec,
    text_width,
    token,
    truncate,
)


@dataclass
class ModalButton:
    """A button displayed in a :class:`Modal` footer."""

    label: str
    value: Optional[str] = None
    variant: str = "default"
    disabled: bool = False

    def __post_init__(self) -> None:
        self.label = str(self.label)
        if self.value is None:
            self.value = self.label
        else:
            self.value = str(self.value)
        self.variant = (self.variant or "default").strip().lower()
        self.disabled = bool(self.disabled)

    def __rich_repr__(self):
        yield "label", self.label
        yield "value", self.value
        yield "variant", self.variant, "default"
        yield "disabled", self.disabled, False


def normalize_buttons(buttons: Optional[Iterable[Any]]) -> List[ModalButton]:
    if buttons is None:
        return []
    result: List[ModalButton] = []
    for spec in buttons:
        if isinstance(spec, ModalButton):
            result.append(spec)
        elif isinstance(spec, str):
            result.append(ModalButton(spec))
        elif isinstance(spec, dict):
            result.append(ModalButton(**spec))
        elif isinstance(spec, (tuple, list)):
            if not spec:
                continue
            label = str(spec[0])
            value = spec[1] if len(spec) > 1 else None
            variant = str(spec[2]) if len(spec) > 2 else "default"
            disabled = bool(spec[3]) if len(spec) > 3 else False
            result.append(ModalButton(label, value, variant, disabled))
        else:
            result.append(ModalButton(str(spec)))
    return result


_VARIANT_COLORS = {
    "default": "text",
    "neutral": "text",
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


def _button_color(button: ModalButton) -> str:
    return token(_VARIANT_COLORS.get(button.variant, "text"))


def _button_plain(button: ModalButton) -> str:
    return f"[ {button.label} ]"


@dataclass
class _ButtonLayout:
    labels: List[str]
    widths: List[int]
    offsets: List[int]
    total_width: int


def _layout_buttons(buttons: Sequence[ModalButton], inner_width: int) -> _ButtonLayout:
    labels = [_button_plain(button) for button in buttons]
    widths = [text_width(label) for label in labels]
    offsets: List[int] = []
    total = sum(widths) + max(0, len(widths) - 1)
    if total <= inner_width:
        start = max(0, inner_width - total)
    else:
        start = 0
    pos = start
    for width in widths:
        offsets.append(pos)
        pos += width + 1
    return _ButtonLayout(labels=labels, widths=widths, offsets=offsets, total_width=total)


def _button_line(
    buttons: Sequence[ModalButton],
    focused_index: int,
    inner_width: int,
    *,
    disabled: bool = False,
) -> Text:
    layout = _layout_buttons(buttons, max(1, inner_width))
    line = Text()
    for index, button in enumerate(buttons):
        offset = layout.offsets[index]
        current = text_width(line.plain)
        if offset > current:
            line.append(" " * (offset - current))
        label = layout.labels[index]
        color = _button_color(button)
        if disabled or button.disabled:
            style = f"{token('muted')} dim"
        elif index == focused_index:
            style = f"bold {token('background')} on {color}"
        else:
            style = color
        line.append(label, style=style)
    line.truncate(max(1, inner_width), overflow="ellipsis")
    return line


class Modal:
    """Pure Rich renderable for a modal dialog."""

    def __init__(
        self,
        body: Any = "",
        *,
        title: Optional[str] = None,
        subtitle: Optional[str] = None,
        buttons: Optional[Iterable[Any]] = None,
        focused_index: int = 0,
        width: Optional[int] = None,
        markup: bool = False,
        loading: bool = False,
        empty: bool = False,
        loading_text: str = "Loading…",
        empty_text: str = "Nothing to display",
        loading_frame: Optional[str] = None,
        disabled: bool = False,
        focused: bool = False,
    ) -> None:
        self.body = body
        self.title = title
        self.subtitle = subtitle
        self.buttons = normalize_buttons(buttons)
        self.focused_index = int(focused_index)
        self.width = width
        self.markup = bool(markup)
        self.loading = bool(loading)
        self.empty = bool(empty)
        self.loading_text = loading_text
        self.empty_text = empty_text
        self.loading_frame = loading_frame
        self.disabled = bool(disabled)
        self.focused = bool(focused)

    def _body_renderable(self, inner_width: int) -> RenderableType:
        if self.loading:
            frame = self.loading_frame if self.loading_frame is not None else glyph("running")
            line = Text(f"{frame} {self.loading_text}", style=token("primary"))
            line.truncate(max(1, inner_width), overflow="ellipsis")
            return line
        if self.empty:
            line = Text(self.empty_text, style=token("muted"))
            line.truncate(max(1, inner_width), overflow="ellipsis")
            return line
        return coerce_content(self.body, markup=self.markup)

    def __rich_console__(self, console: Console, options: ConsoleOptions):
        total_width = int(self.width) if self.width is not None else int(options.max_width)
        total_width = max(12, total_width)
        inner_width = max(1, total_width - 6)
        body = self._body_renderable(inner_width)
        parts: List[RenderableType] = [body]
        if self.buttons:
            parts.append(Text(""))
            parts.append(
                _button_line(
                    self.buttons,
                    self.focused_index,
                    inner_width,
                    disabled=self.disabled,
                )
            )
        content: RenderableType = Group(*parts)
        border = token("muted") if self.disabled else (token("focus") if self.focused else token("primary"))
        body_style = f"{token('text')} on {token('surface')}"
        if self.disabled:
            body_style = f"{token('muted')} dim on {token('surface')}"
        yield Box(
            content,
            title=self.title,
            subtitle=self.subtitle,
            style="rounded",
            padding=(1, 2),
            width=self.width,
            border_style=border,
            body_style=body_style,
            disabled=False,
            expand=self.width is None,
        )

    def __rich_repr__(self):
        yield "title", self.title, None
        yield "focused_index", self.focused_index, 0
        yield "width", self.width, None


class ModalWidget(AnimatedWidget):
    """Focusable modal dialog with keyboard and mouse button activation."""

    can_focus = True

    DEFAULT_CSS = """
    ModalWidget {
        width: 100%;
        height: auto;
        color: $text;
        background: transparent;
    }
    ModalWidget:focus {
        background: transparent;
    }
    """

    class ActionSelected(Message):
        def __init__(
            self,
            modal: "ModalWidget",
            button: ModalButton,
            index: int,
            value: Optional[str],
        ) -> None:
            super().__init__()
            self.modal = modal
            self.button = button
            self.index = index
            self.value = value

        @property
        def control(self) -> "ModalWidget":
            return self.modal

    class Dismissed(Message):
        def __init__(self, modal: "ModalWidget", reason: str = "dismissed") -> None:
            super().__init__()
            self.modal = modal
            self.reason = reason

        @property
        def control(self) -> "ModalWidget":
            return self.modal

    def __init__(
        self,
        body: Any = "",
        *,
        title: Optional[str] = None,
        subtitle: Optional[str] = None,
        buttons: Optional[Iterable[Any]] = None,
        focused_index: Optional[int] = None,
        width: Optional[int] = None,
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
        self.body = body
        self.title = title
        self.subtitle = subtitle
        self.buttons: List[ModalButton] = normalize_buttons(buttons)
        self.width = width
        self.markup = bool(markup)
        if focused_index is None:
            self._focused_index = self._first_enabled_index()
        else:
            self._focused_index = self._clamp_focus(int(focused_index))
        self._spinner_frames = spinner_spec("braille")[0] or (glyph("running"),)
        self._frame_index = 0

    # -- animation ---------------------------------------------------------
    def _should_animate(self) -> bool:
        return bool(self.loading)

    def _animation_tick(self) -> None:
        self._frame_index = (self._frame_index + 1) % max(1, len(self._spinner_frames))

    def _current_frame(self) -> str:
        return self._spinner_frames[self._frame_index % max(1, len(self._spinner_frames))]

    # -- focus helpers -----------------------------------------------------
    def _first_enabled_index(self) -> int:
        for index, button in enumerate(self.buttons):
            if not button.disabled:
                return index
        return 0

    def _clamp_focus(self, index: int) -> int:
        if not self.buttons:
            return 0
        index = max(0, min(len(self.buttons) - 1, int(index)))
        if not self.buttons[index].disabled:
            return index
        for probe in range(len(self.buttons)):
            candidate = (index + probe) % len(self.buttons)
            if not self.buttons[candidate].disabled:
                return candidate
        return index

    @property
    def focused_index(self) -> int:
        return self._focused_index

    @focused_index.setter
    def focused_index(self, index: int) -> None:
        self.set_focused_index(index)

    @property
    def focused_button(self) -> Optional[ModalButton]:
        if 0 <= self._focused_index < len(self.buttons):
            return self.buttons[self._focused_index]
        return None

    def set_focused_index(self, index: int) -> None:
        new_index = self._clamp_focus(index)
        if new_index != self._focused_index:
            self._focused_index = new_index
            self.refresh()

    def move_focus(self, delta: int) -> None:
        if not self.buttons:
            return
        step = 1 if delta >= 0 else -1
        count = len(self.buttons)
        index = self._focused_index
        for _ in range(count):
            index = (index + step) % count
            if not self.buttons[index].disabled:
                break
        if index != self._focused_index:
            self._focused_index = index
            self.refresh()

    # -- data API ----------------------------------------------------------
    def set_body(self, body: Any) -> None:
        self.body = body
        self.refresh(layout=True)

    def set_title(self, title: Optional[str], subtitle: Optional[str] = None) -> None:
        self.title = title
        if subtitle is not None:
            self.subtitle = subtitle
        self.refresh(layout=True)

    def set_buttons(
        self,
        buttons: Optional[Iterable[Any]],
        *,
        focused_index: Optional[int] = None,
    ) -> None:
        self.buttons = normalize_buttons(buttons)
        if focused_index is not None:
            self._focused_index = self._clamp_focus(int(focused_index))
        else:
            self._focused_index = self._first_enabled_index()
        self.refresh(layout=True)

    # -- actions -----------------------------------------------------------
    def activate(self, index: Optional[int] = None) -> None:
        if self.disabled or self.loading or self.empty:
            return
        if not self.buttons:
            return
        target = self._focused_index if index is None else self._clamp_focus(int(index))
        button = self.buttons[target]
        if button.disabled:
            return
        self._focused_index = target
        self.refresh()
        self.post_message(self.ActionSelected(self, button, target, button.value))

    def dismiss(self, reason: str = "dismissed") -> None:
        if self.disabled:
            return
        self.post_message(self.Dismissed(self, reason))

    # -- geometry / events -------------------------------------------------
    def _button_hit(self, event: events.Click) -> Optional[int]:
        if not self.buttons:
            return None
        width = int(self.size.width or self.width or 60)
        height = int(self.size.height or 0)
        total_width = max(12, width)
        inner_width = max(1, total_width - 6)
        layout = _layout_buttons(self.buttons, inner_width)
        start_x = 3 + (layout.offsets[0] if layout.offsets else 0)
        x = int(event.x)
        y = int(event.y)
        # Button row is the last content line inside the box:
        # bottom border at height-1, bottom padding at height-2, buttons at height-3.
        if height and abs(y - (height - 3)) <= 1:
            for index, width_i in enumerate(layout.widths):
                left = start_x + (layout.offsets[index] - (layout.offsets[0] if layout.offsets else 0))
                right = left + width_i
                if left <= x < right:
                    return index
        return None

    def on_click(self, event: events.Click) -> None:
        if self.disabled:
            return
        self.focus()
        hit = self._button_hit(event)
        if hit is not None:
            button = self.buttons[hit]
            if not button.disabled:
                self.activate(hit)
        event.stop()

    def on_key(self, event: events.Key) -> None:
        if self.disabled:
            return
        key = event.key
        if key in ("left", "shift+tab", "up"):
            self.move_focus(-1)
            event.stop()
            event.prevent_default()
        elif key in ("right", "tab", "down"):
            self.move_focus(1)
            event.stop()
            event.prevent_default()
        elif key in ("enter", "space"):
            self.activate()
            event.stop()
            event.prevent_default()
        elif key == "escape":
            self.dismiss("escape")
            event.stop()
            event.prevent_default()

    def watch_loading(self, loading: bool) -> None:
        super().watch_loading(loading)
        if loading:
            self.focus()

    # -- render ------------------------------------------------------------
    def renderable(self) -> Modal:
        return Modal(
            self.body,
            title=self.title,
            subtitle=self.subtitle,
            buttons=self.buttons,
            focused_index=self._focused_index,
            width=self.width,
            markup=self.markup,
            loading=bool(self.loading),
            empty=bool(self.empty),
            loading_text=self.loading_text,
            empty_text=self.empty_text,
            loading_frame=self._current_frame() if self.loading else None,
            disabled=bool(self.disabled),
            focused=bool(self.has_focus),
        )


class ModalScreen(_BaseModalScreen[Optional[str]]):
    """Full-screen modal overlay hosting a :class:`ModalWidget`."""

    DEFAULT_CSS = """
    ModalScreen {
        align: center middle;
        background: $background 60%;
    }
    ModalScreen > ModalWidget {
        width: 60;
        max-width: 100%;
        height: auto;
    }
    """

    BINDINGS = [
        ("escape", "dismiss_modal", "Dismiss"),
    ]

    def __init__(
        self,
        title: Optional[str] = None,
        body: Any = "",
        *,
        subtitle: Optional[str] = None,
        buttons: Optional[Iterable[Any]] = None,
        width: Optional[int] = None,
        markup: bool = False,
        loading: bool = False,
        empty: bool = False,
        name: Optional[str] = None,
        id: Optional[str] = None,
        classes: Optional[str] = None,
    ) -> None:
        super().__init__(name=name, id=id, classes=classes)
        self.title = title
        self.body = body
        self.subtitle = subtitle
        if buttons is None:
            self.buttons: List[ModalButton] = [
                ModalButton("Cancel", "cancel", "default"),
                ModalButton("OK", "ok", "primary"),
            ]
        else:
            self.buttons = normalize_buttons(buttons)
        self.width = width
        self.markup = markup
        self.loading = bool(loading)
        self.empty = bool(empty)

    def compose(self) -> ComposeResult:
        yield ModalWidget(
            self.body,
            title=self.title,
            subtitle=self.subtitle,
            buttons=self.buttons,
            width=self.width,
            markup=self.markup,
            loading=self.loading,
            empty=self.empty,
            id="modal-dialog",
        )

    def on_mount(self) -> None:
        try:
            self.query_one("#modal-dialog", ModalWidget).focus()
        except Exception:
            pass

    @on(ModalWidget.ActionSelected)
    def _on_modal_action(self, event: ModalWidget.ActionSelected) -> None:
        event.stop()
        self.dismiss(event.value)

    @on(ModalWidget.Dismissed)
    def _on_modal_dismissed(self, event: ModalWidget.Dismissed) -> None:
        event.stop()
        self.dismiss(None)

    def action_dismiss_modal(self) -> None:
        self.dismiss(None)


__all__ = [
    "ModalButton",
    "normalize_buttons",
    "Modal",
    "ModalWidget",
    "ModalScreen",
]
