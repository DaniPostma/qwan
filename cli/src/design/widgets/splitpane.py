"""Resizable split-pane layout (Rich renderable + Textual widget)."""

from __future__ import annotations

from typing import Any, Iterable, List, Optional, Tuple, Union

from rich.console import Console, ConsoleOptions, Group, RenderableType
from rich.constrain import Constrain
from rich.table import Column, Table
from rich.text import Text
from textual import events
from textual.app import ComposeResult
from textual.message import Message
from textual.widget import Widget
from textual.widgets import Static

from .base import AnimatedWidget
from .box import coerce_content
from .theme import box_chars, glyph, spinner_spec, token


def normalize_orientation(orientation: Optional[str]) -> str:
    """Normalize orientation names to ``"horizontal"`` or ``"vertical"``."""
    key = (orientation or "horizontal").strip().lower().replace("_", "-")
    if key in ("vertical", "v", "column", "col", "stacked", "stack", "top-bottom"):
        return "vertical"
    return "horizontal"


class _DividerFill:
    """Rich renderable filling the available width with a divider glyph."""

    def __init__(self, char: str, style: str) -> None:
        self.char = char
        self.style = style

    def __rich_console__(self, console: Console, options: ConsoleOptions):
        width = max(1, int(options.max_width))
        yield Text(self.char * width, style=self.style)

    def __rich_repr__(self):
        yield "char", self.char
        yield "style", self.style, ""


class SplitPane:
    """Pure Rich renderable splitting two panes with an adjustable ratio.

    The layout uses ``rich.table.Table.grid`` with ratio-based columns so it
    works in any Rich console.  ``ratio`` is the fraction allocated to the
    first pane, clamped to ``[min_ratio, max_ratio]``.
    """

    def __init__(
        self,
        first: Any = "",
        second: Any = "",
        *,
        orientation: str = "horizontal",
        ratio: float = 0.5,
        min_ratio: float = 0.1,
        max_ratio: float = 0.9,
        divider: Optional[str] = None,
        divider_style: Optional[str] = None,
        show_divider: bool = True,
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
        self.first = first
        self.second = second
        self.orientation = normalize_orientation(orientation)
        low = max(0.0, min(1.0, float(min_ratio)))
        high = max(0.0, min(1.0, float(max_ratio)))
        if low > high:
            low, high = high, low
        self.min_ratio = low
        self.max_ratio = high
        self.ratio = max(low, min(high, float(ratio)))
        chars = box_chars("rounded")
        default_divider = chars["v"] if self.orientation == "horizontal" else chars["h"]
        self.divider = str(divider) if divider is not None else default_divider
        self.divider_style = divider_style
        self.show_divider = bool(show_divider)
        self.width = width
        self.loading = bool(loading)
        self.empty = bool(empty)
        self.loading_text = loading_text
        self.empty_text = empty_text
        self.loading_frame = loading_frame
        self.disabled = bool(disabled)
        self.focused = bool(focused)
        self.markup = bool(markup)

    def _resolved_divider_style(self) -> str:
        if self.divider_style:
            return self.divider_style
        if self.disabled:
            return token("muted")
        if self.loading:
            return token("primary")
        if self.focused:
            return token("focus")
        if self.empty:
            return token("muted")
        return token("border")

    def _orientation_divider(self) -> str:
        if self.divider:
            return self.divider
        chars = box_chars("rounded")
        return chars["v"] if self.orientation == "horizontal" else chars["h"]

    def _state_line(self, width: int) -> Text:
        if self.loading:
            frame = self.loading_frame if self.loading_frame is not None else glyph("running")
            message = f"{frame} {self.loading_text}".strip()
            line = Text(message, style=token("primary"))
        else:
            line = Text(self.empty_text, style=token("muted"))
        line.truncate(max(1, width), overflow="ellipsis")
        return line

    def _table(self, available_width: int) -> RenderableType:
        divider_glyph = self._orientation_divider()
        divider_style = self._resolved_divider_style()
        left_ratio = max(0.0001, self.ratio)
        right_ratio = max(0.0001, 1.0 - self.ratio)
        if self.orientation == "horizontal":
            columns: List[Column] = [Column(ratio=left_ratio)]
            if self.show_divider:
                columns.append(Column(width=1, no_wrap=True))
            columns.append(Column(ratio=right_ratio))
            table = Table.grid(*columns, padding=0, collapse_padding=True, expand=True)
            first = coerce_content(self.first, markup=self.markup)
            second = coerce_content(self.second, markup=self.markup)
            if self.show_divider:
                table.add_row(
                    first,
                    Text(divider_glyph, style=divider_style),
                    second,
                )
            else:
                table.add_row(first, second)
            return table
        # Vertical orientation: one full-width column with a divider row.
        table = Table.grid(Column(ratio=1), padding=0, collapse_padding=True, expand=True)
        table.add_row(coerce_content(self.first, markup=self.markup))
        if self.show_divider:
            table.add_row(_DividerFill(divider_glyph, divider_style))
        table.add_row(coerce_content(self.second, markup=self.markup))
        return table

    def __rich_console__(self, console: Console, options: ConsoleOptions):
        total_width = int(self.width) if self.width is not None else int(options.max_width)
        total_width = max(1, total_width)
        if self.loading or self.empty:
            line = self._state_line(total_width)
            yield line
            return
        table = self._table(total_width)
        if self.width is not None:
            table = Constrain(table, width=total_width)
        if self.disabled:
            # Keep layout intact; disabled presentation is driven by muted
            # dividers and the widget CSS.  Rich has no generic dim wrapper.
            pass
        yield table

    def __rich_repr__(self):
        yield "orientation", self.orientation, "horizontal"
        yield "ratio", self.ratio, 0.5
        yield "min_ratio", self.min_ratio, 0.1
        yield "max_ratio", self.max_ratio, 0.9
        yield "show_divider", self.show_divider, True


class _SplitHandle(Static):
    """Clickable/draggable divider handle for :class:`SplitPaneWidget`."""

    DEFAULT_CSS = """
    _SplitHandle {
        background: transparent;
    }
    _SplitHandle:hover {
        background: $selection;
    }
    _SplitHandle.-active {
        background: $selection;
    }
    """

    def __init__(self, split_pane: "SplitPaneWidget") -> None:
        super().__init__(Text(""), classes="split-pane-handle")
        self.split_pane = split_pane
        self._dragging = False
        self._grab_offset = 0

    @property
    def is_horizontal(self) -> bool:
        return self.split_pane.orientation == "horizontal"

    def update_divider(self, char: str, style: str) -> None:
        self.update(Text(char, style=style))

    # -- mouse drag --------------------------------------------------------
    def on_mouse_down(self, event: events.MouseDown) -> None:
        parent = self.split_pane
        if parent.disabled or not parent.show_divider or parent.loading or parent.empty:
            return
        try:
            parent.focus()
        except Exception:
            pass
        if not parent._start_drag():
            return
        if self.is_horizontal:
            self._grab_offset = event.screen_x - self.region.x
        else:
            self._grab_offset = event.screen_y - self.region.y
        self._dragging = True
        self.add_class("-active")
        self.capture_mouse()
        event.stop()
        event.prevent_default()

    def on_mouse_move(self, event: events.MouseMove) -> None:
        if not self._dragging:
            return
        parent = self.split_pane
        parent._drag_to(event.screen_x, event.screen_y, self._grab_offset)
        event.stop()

    def on_mouse_up(self, event: events.MouseUp) -> None:
        if not self._dragging:
            return
        self._end_drag()
        event.stop()

    def on_unmount(self) -> None:
        if self._dragging:
            self._end_drag()

    def _end_drag(self) -> None:
        self._dragging = False
        try:
            self.release_mouse()
        except Exception:
            pass
        self.remove_class("-active")
        self.split_pane._end_drag()

    def on_click(self, event: events.Click) -> None:
        # Focus the owning pane so keyboard resizing works after a click.
        try:
            self.split_pane.focus()
        except Exception:
            pass
        event.stop()


class SplitPaneWidget(AnimatedWidget):
    """Focusable, resizable split pane composed of two panes and a handle."""

    can_focus = True
    BINDINGS = [
        ("left", "shrink_width", "Shrink first pane"),
        ("right", "grow_width", "Grow first pane"),
        ("up", "shrink_height", "Shrink first pane"),
        ("down", "grow_height", "Grow first pane"),
    ]

    DEFAULT_CSS = """
    SplitPaneWidget {
        width: 100%;
        height: 100%;
        layout: horizontal;
        color: $text;
        background: transparent;
    }
    SplitPaneWidget.-vertical {
        layout: vertical;
    }
    SplitPaneWidget > .split-pane-pane {
        width: 100%;
        height: 100%;
    }
    SplitPaneWidget > Static.split-pane-state {
        width: 100%;
        height: 100%;
    }
    SplitPaneWidget.-disabled {
        color: $text-disabled;
    }
    """

    class RatioChanged(Message):
        def __init__(
            self,
            split_pane: "SplitPaneWidget",
            ratio: float,
            previous_ratio: float,
        ) -> None:
            super().__init__()
            self.split_pane = split_pane
            self.ratio = ratio
            self.previous_ratio = previous_ratio

        @property
        def control(self) -> "SplitPaneWidget":
            return self.split_pane

    class OrientationChanged(Message):
        def __init__(self, split_pane: "SplitPaneWidget", orientation: str) -> None:
            super().__init__()
            self.split_pane = split_pane
            self.orientation = orientation

        @property
        def control(self) -> "SplitPaneWidget":
            return self.split_pane

    def __init__(
        self,
        first: Any = "",
        second: Any = "",
        *,
        orientation: str = "horizontal",
        ratio: float = 0.5,
        min_ratio: float = 0.1,
        max_ratio: float = 0.9,
        resize_step: float = 0.05,
        divider: Optional[str] = None,
        show_divider: bool = True,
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
        self.orientation = normalize_orientation(orientation)
        low = max(0.0, min(1.0, float(min_ratio)))
        high = max(0.0, min(1.0, float(max_ratio)))
        if low > high:
            low, high = high, low
        self.min_ratio = low
        self.max_ratio = high
        self._ratio = max(low, min(high, float(ratio)))
        self.resize_step = max(0.001, float(resize_step))
        self.show_divider = bool(show_divider)
        self.markup = bool(markup)
        self._dragging = False
        chars = box_chars("rounded")
        self._custom_divider = divider
        default_divider = chars["v"] if self.orientation == "horizontal" else chars["h"]
        self._divider = str(divider) if divider is not None else default_divider

        self._first = first if isinstance(first, Widget) else Static(
            coerce_content(first, markup=self.markup), classes="split-pane-pane"
        )
        self._second = second if isinstance(second, Widget) else Static(
            coerce_content(second, markup=self.markup), classes="split-pane-pane"
        )
        if isinstance(first, Widget) and not first.has_class("split-pane-pane"):
            first.add_class("split-pane-pane")
        if isinstance(second, Widget) and not second.has_class("split-pane-pane"):
            second.add_class("split-pane-pane")
        self._handle = _SplitHandle(self)
        self._status = Static("", classes="split-pane-state")
        self._spinner_frames = spinner_spec("braille")[0] or (glyph("running"),)
        self._frame_index = 0
        self.set_class(self.orientation == "vertical", "-vertical")

    # -- animation ---------------------------------------------------------
    def _should_animate(self) -> bool:
        return bool(self.loading)

    def _animation_tick(self) -> None:
        self._frame_index = (self._frame_index + 1) % max(1, len(self._spinner_frames))
        if self.loading:
            self._update_status()

    def _current_frame(self) -> str:
        return self._spinner_frames[self._frame_index % max(1, len(self._spinner_frames))]

    # -- properties / API --------------------------------------------------
    @property
    def first(self) -> Widget:
        return self._first

    @property
    def second(self) -> Widget:
        return self._second

    @property
    def handle(self) -> _SplitHandle:
        return self._handle

    @property
    def ratio(self) -> float:
        return self._ratio

    @ratio.setter
    def ratio(self, value: float) -> None:
        self.resize_to(value, post_message=True)

    @property
    def is_horizontal(self) -> bool:
        return self.orientation == "horizontal"

    @property
    def divider(self) -> str:
        if self._custom_divider is not None:
            return str(self._custom_divider)
        chars = box_chars("rounded")
        return chars["v"] if self.is_horizontal else chars["h"]

    def _clamp_ratio(self, value: float) -> float:
        try:
            numeric = float(value)
        except (TypeError, ValueError):
            return self._ratio
        return max(self.min_ratio, min(self.max_ratio, numeric))

    def resize_to(self, ratio: float, *, post_message: bool = True) -> None:
        """Set the first-pane ratio (clamped and optionally posted)."""
        new_ratio = self._clamp_ratio(ratio)
        if abs(new_ratio - self._ratio) < 1e-9:
            return
        previous = self._ratio
        self._ratio = new_ratio
        self._apply_ratio()
        self.refresh()
        if post_message:
            self.post_message(self.RatioChanged(self, new_ratio, previous))

    def resize_by(self, delta: float, *, post_message: bool = True) -> None:
        """Adjust the ratio by ``delta`` (clamped)."""
        self.resize_to(self._ratio + float(delta), post_message=post_message)

    def set_orientation(
        self, orientation: str, *, post_message: bool = True
    ) -> None:
        new_orientation = normalize_orientation(orientation)
        if new_orientation == self.orientation:
            return
        self.orientation = new_orientation
        self.set_class(self.orientation == "vertical", "-vertical")
        self._apply_ratio()
        self.refresh(layout=True)
        if post_message:
            self.post_message(self.OrientationChanged(self, self.orientation))

    def set_show_divider(self, show: bool) -> None:
        self.show_divider = bool(show)
        self._sync_state()
        self._apply_ratio()
        self.refresh(layout=True)

    def reset_ratio(self) -> None:
        self.resize_to(0.5)

    # -- layout helpers ----------------------------------------------------
    def _current_size(self) -> Tuple[int, int]:
        width = int(self.size.width or 0)
        height = int(self.size.height or 0)
        if width <= 0:
            try:
                width = int(self.region.width)
            except Exception:
                width = 0
        if height <= 0:
            try:
                height = int(self.region.height)
            except Exception:
                height = 0
        return max(0, width), max(0, height)

    def _apply_ratio(self) -> None:
        """Apply the current ratio to child width/height styles."""
        if not getattr(self, "is_mounted", False):
            return
        width, height = self._current_size()
        divider_visible = bool(self.show_divider)
        if self.is_horizontal:
            usable = max(0, width - (1 if divider_visible else 0))
            if width > 1:
                left = int(round(usable * self._ratio))
                left = max(0, min(usable, left))
                right = max(0, usable - left)
                self._first.styles.width = left
                self._second.styles.width = right
                self._handle.styles.width = 1
            else:
                self._first.styles.width = f"{max(0.0001, self._ratio):.4f}fr"
                self._second.styles.width = f"{max(0.0001, 1.0 - self._ratio):.4f}fr"
                self._handle.styles.width = 1
            self._first.styles.height = "100%"
            self._second.styles.height = "100%"
            self._handle.styles.height = "100%"
        else:
            usable = max(0, height - (1 if divider_visible else 0))
            if height > 1:
                top = int(round(usable * self._ratio))
                top = max(0, min(usable, top))
                bottom = max(0, usable - top)
                self._first.styles.height = top
                self._second.styles.height = bottom
                self._handle.styles.height = 1
            else:
                self._first.styles.height = f"{max(0.0001, self._ratio):.4f}fr"
                self._second.styles.height = f"{max(0.0001, 1.0 - self._ratio):.4f}fr"
                self._handle.styles.height = 1
            self._first.styles.width = "100%"
            self._second.styles.width = "100%"
            self._handle.styles.width = "100%"
        self._sync_handle()

    def _sync_handle(self) -> None:
        if self.disabled:
            style = token("muted")
        elif self.loading:
            style = token("primary")
        elif self._dragging:
            style = token("focus")
        else:
            style = token("border")
        self._handle.update_divider(self.divider, style)

    def _update_status(self) -> None:
        if self.loading:
            frame = self._current_frame()
            self._status.update(
                Text(f"{frame} {self.loading_text}".strip(), style=token("primary"))
            )
        elif self.empty:
            self._status.update(Text(self.empty_text, style=token("muted")))
        else:
            self._status.update("")

    def _sync_state(self) -> None:
        if not getattr(self, "is_mounted", False):
            return
        busy = bool(self.loading) or bool(self.empty)
        self._first.display = not busy
        self._second.display = not busy
        self._handle.display = (not busy) and bool(self.show_divider)
        self._status.display = busy
        if busy:
            self._status.styles.width = "100%"
            self._status.styles.height = "100%"
            self._update_status()
        else:
            self._status.update("")
        self.set_class(bool(self.loading), "-loading")
        self.set_class(bool(self.empty), "-empty")
        self.set_class(bool(self.disabled), "-disabled")
        self._sync_handle()

    # -- drag plumbing used by _SplitHandle --------------------------------
    def _start_drag(self) -> bool:
        if self.disabled or self.loading or self.empty or not self.show_divider:
            return False
        self._dragging = True
        self.add_class("-dragging")
        self._sync_handle()
        return True

    def _end_drag(self) -> None:
        self._dragging = False
        self.remove_class("-dragging")
        self._sync_handle()

    def _drag_to(self, screen_x: float, screen_y: float, grab_offset: float = 0) -> None:
        if not self._dragging:
            return
        try:
            region = self.region
        except Exception:
            return
        if self.is_horizontal:
            span = max(1, int(region.width) - 1)
            pointer = (float(screen_x) - float(grab_offset)) - float(region.x)
        else:
            span = max(1, int(region.height) - 1)
            pointer = (float(screen_y) - float(grab_offset)) - float(region.y)
        self.resize_to(max(0.0, min(1.0, pointer / float(span))))

    # -- lifecycle / events ------------------------------------------------
    def compose(self) -> ComposeResult:
        yield self._first
        yield self._handle
        yield self._second
        yield self._status

    def on_mount(self) -> None:
        super().on_mount()
        self._sync_state()
        self._apply_ratio()

    def on_resize(self, event: events.Resize) -> None:
        self._apply_ratio()

    def watch_loading(self, loading: bool) -> None:
        super().watch_loading(loading)
        self._sync_state()
        if loading:
            self._frame_index = 0

    def watch_empty(self, empty: bool) -> None:
        super().watch_empty(empty)
        self._sync_state()

    def watch_disabled(self, disabled: bool) -> None:
        super().watch_disabled(disabled)
        self._sync_state()

    def watch_has_focus(self, has_focus: bool) -> None:
        super().watch_has_focus(has_focus)
        self._sync_handle()

    def on_click(self, event: events.Click) -> None:
        if not self.disabled:
            try:
                self.focus()
            except Exception:
                pass

    # -- keyboard actions --------------------------------------------------
    def action_shrink_width(self) -> None:
        if self.is_horizontal and not self.disabled and not self.loading and not self.empty:
            self.resize_by(-self.resize_step)

    def action_grow_width(self) -> None:
        if self.is_horizontal and not self.disabled and not self.loading and not self.empty:
            self.resize_by(self.resize_step)

    def action_shrink_height(self) -> None:
        if not self.is_horizontal and not self.disabled and not self.loading and not self.empty:
            self.resize_by(-self.resize_step)

    def action_grow_height(self) -> None:
        if not self.is_horizontal and not self.disabled and not self.loading and not self.empty:
            self.resize_by(self.resize_step)


__all__ = [
    "normalize_orientation",
    "SplitPane",
    "SplitPaneWidget",
]
