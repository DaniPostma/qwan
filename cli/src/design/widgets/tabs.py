"""Tab navigation component (Rich renderable + focusable Textual widget)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from rich.console import Console, ConsoleOptions, Group, RenderableType
from rich.text import Text
from textual import events
from textual.message import Message

from .base import AnimatedWidget
from .box import coerce_content
from .theme import glyph, spinner_spec, text_width, token, truncate


@dataclass
class TabItem:
    """One tab: display label plus arbitrary content renderable/value."""

    label: str
    content: Any = ""
    id: Optional[str] = None
    disabled: bool = False
    icon: Optional[str] = None
    badge: Optional[str] = None
    hidden: bool = False

    def __post_init__(self) -> None:
        self.label = "" if self.label is None else str(self.label)
        if self.icon is not None:
            self.icon = str(self.icon)
        if self.badge is not None:
            self.badge = str(self.badge)
        self.disabled = bool(self.disabled)
        self.hidden = bool(self.hidden)

    def __rich_repr__(self):
        yield "label", self.label
        yield "id", self.id, None
        yield "disabled", self.disabled, False
        yield "hidden", self.hidden, False


def normalize_tabs(tabs: Optional[Iterable[Any]]) -> List[TabItem]:
    """Normalize tab specs (TabItem / str / mapping / tuple) into items."""
    if tabs is None:
        return []
    if isinstance(tabs, (TabItem, str, Mapping)):
        raw: Iterable[Any] = [tabs]
    else:
        raw = tabs
    result: List[TabItem] = []
    for spec in raw:
        if isinstance(spec, TabItem):
            result.append(spec)
        elif isinstance(spec, str):
            result.append(TabItem(spec, spec))
        elif isinstance(spec, Mapping):
            data = dict(spec)
            label = data.pop("label", data.pop("title", data.pop("text", "")))
            content = data.pop("content", data.pop("body", label))
            result.append(TabItem(str(label), content, **data))
        elif isinstance(spec, (tuple, list)):
            if not spec:
                continue
            label = spec[0]
            content = spec[1] if len(spec) > 1 else ""
            disabled = bool(spec[2]) if len(spec) > 2 else False
            tab_id = spec[3] if len(spec) > 3 else None
            result.append(TabItem(str(label), content, id=tab_id, disabled=disabled))
        else:
            result.append(TabItem(str(spec), spec))
    return result


class TabsView:
    """Pure Rich renderable for a tab bar and its active panel."""

    def __init__(
        self,
        tabs: Optional[Iterable[Any]] = None,
        active_index: int = 0,
        *,
        focused: bool = False,
        show_content: bool = True,
        loading: bool = False,
        empty: bool = False,
        loading_text: str = "Loading…",
        empty_text: str = "No tabs",
        loading_frame: Optional[str] = None,
        disabled: bool = False,
        width: Optional[int] = None,
        markup: bool = False,
    ) -> None:
        self.tabs = normalize_tabs(tabs)
        self.active_index = int(active_index)
        self.focused = bool(focused)
        self.show_content = bool(show_content)
        self.loading = bool(loading)
        self.empty = bool(empty)
        self.loading_text = loading_text
        self.empty_text = empty_text
        self.loading_frame = loading_frame
        self.disabled = bool(disabled)
        self.width = width
        self.markup = bool(markup)

    # -- tab helpers -------------------------------------------------------
    def visible_indices(self) -> List[int]:
        return [index for index, tab in enumerate(self.tabs) if not tab.hidden]

    @staticmethod
    def tab_label(tab: TabItem) -> str:
        inner = ""
        if tab.icon:
            inner += f"{tab.icon} "
        inner += tab.label
        if tab.badge is not None:
            inner += f" [{tab.badge}]"
        return f" {inner} "

    def active_tab(self) -> Optional[TabItem]:
        if 0 <= self.active_index < len(self.tabs):
            tab = self.tabs[self.active_index]
            if not tab.hidden:
                return tab
        return None

    def tab_spans(self, width: int) -> List[Tuple[int, int, int]]:
        """Return ``(start, end, tab_index)`` clickable spans in the bar."""
        total = max(1, int(self.width or width))
        spans: List[Tuple[int, int, int]] = []
        column = 0
        for index in self.visible_indices():
            if column >= total:
                break
            label = self.tab_label(self.tabs[index])
            remaining = total - column
            shown = truncate(label, remaining, ellipsis="")
            span_width = max(0, text_width(shown))
            if span_width <= 0:
                break
            spans.append((column, column + span_width, index))
            column += span_width
            if column >= total:
                break
            # One-cell gap between tabs.
            column += 1
        return spans

    def bar_line(self, width: int) -> Text:
        total = max(1, int(self.width or width))
        line = Text()
        column = 0
        visible = self.visible_indices()
        if not visible:
            placeholder = Text(self.empty_text, style=token("muted"))
            placeholder.truncate(total, overflow="ellipsis")
            return placeholder
        for position, index in enumerate(visible):
            if column >= total:
                break
            tab = self.tabs[index]
            label = self.tab_label(tab)
            remaining = total - column
            shown = truncate(label, remaining, ellipsis="")
            span_width = max(0, text_width(shown))
            if span_width <= 0:
                break
            active = index == self.active_index and not tab.hidden
            if self.disabled or tab.disabled:
                style = f"{token('muted')} dim"
            elif active:
                style = f"bold underline {token('background')} on {token('primary')}"
            elif self.focused:
                style = f"{token('text')} on {token('selection')}"
            else:
                style = token("muted")
            line.append(shown, style=style)
            column += span_width
            if position < len(visible) - 1 and column < total:
                line.append(" ")
                column += 1
        line.truncate(total, overflow="ellipsis")
        return line

    def _content(self, width: int) -> RenderableType:
        if self.loading:
            frame = self.loading_frame if self.loading_frame is not None else glyph("running")
            return Text(f"{frame} {self.loading_text}", style=token("primary"))
        if self.empty or not self.tabs:
            return Text(self.empty_text, style=token("muted"))
        tab = self.active_tab()
        if tab is None:
            return Text(self.empty_text, style=token("muted"))
        if tab.disabled:
            return Text(f"{tab.label} is unavailable", style=token("muted"))
        return coerce_content(tab.content, markup=self.markup)

    def lines(self, width: int) -> List[Text]:
        total = max(1, int(self.width or width))
        result = [self.bar_line(total)]
        if not self.show_content:
            return result
        body = self._content(total)
        if isinstance(body, Text):
            if self.loading:
                body.truncate(total, overflow="ellipsis")
            copy = body.copy()
            result.append(copy)
        elif isinstance(body, str):
            text = Text(body, style=token("muted") if self.disabled else token("text"))
            text.truncate(total, overflow="ellipsis")
            result.append(text)
        return result

    def __rich_console__(self, console: Console, options: ConsoleOptions):
        total = max(1, int(self.width or options.max_width))
        yield self.bar_line(total)
        if self.show_content:
            body = self._content(total)
            if isinstance(body, Text):
                if self.loading:
                    body.truncate(total, overflow="ellipsis")
                yield body
            elif isinstance(body, str):
                text = Text(body, style=token("muted") if self.disabled else token("text"))
                text.truncate(total, overflow="ellipsis")
                yield text
            else:
                yield body

    def __rich_repr__(self):
        yield "tabs", len(self.tabs), 0
        yield "active_index", self.active_index, 0
        yield "loading", self.loading, False


class TabsWidget(AnimatedWidget):
    """Focusable tab widget with keyboard, mouse and state handling."""

    can_focus = True
    BINDINGS = [
        ("left", "previous_tab", "Previous tab"),
        ("right", "next_tab", "Next tab"),
        ("home", "first_tab", "First tab"),
        ("end", "last_tab", "Last tab"),
        ("enter", "activate", "Activate tab"),
        ("space", "activate", "Activate tab"),
    ]

    DEFAULT_CSS = """
    TabsWidget {
        width: 100%;
        height: auto;
        color: $text;
        background: transparent;
    }
    TabsWidget:focus {
        background: transparent;
    }
    TabsWidget.-disabled {
        color: $text-disabled;
    }
    """

    class TabChanged(Message):
        def __init__(self, tabs: "TabsWidget", index: int, tab: Optional[TabItem]) -> None:
            super().__init__()
            self.tabs = tabs
            self.index = index
            self.tab = tab

        @property
        def control(self) -> "TabsWidget":
            return self.tabs

    class TabActivated(Message):
        def __init__(self, tabs: "TabsWidget", index: int, tab: Optional[TabItem]) -> None:
            super().__init__()
            self.tabs = tabs
            self.index = index
            self.tab = tab

        @property
        def control(self) -> "TabsWidget":
            return self.tabs

    def __init__(
        self,
        tabs: Optional[Iterable[Any]] = None,
        active_index: int = 0,
        *,
        show_content: bool = True,
        markup: bool = False,
        loading: bool = False,
        empty: bool = False,
        loading_text: str = "Loading…",
        empty_text: str = "No tabs",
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
        self._tabs: List[TabItem] = normalize_tabs(tabs)
        self.show_content = bool(show_content)
        self.markup = bool(markup)
        self._active_index = self._resolve_index(int(active_index))
        self._spinner_frames = spinner_spec("braille")[0] or (glyph("running"),)
        self._frame_index = 0

    # -- animation ---------------------------------------------------------
    def _should_animate(self) -> bool:
        return bool(self.loading)

    def _animation_tick(self) -> None:
        self._frame_index = (self._frame_index + 1) % max(1, len(self._spinner_frames))

    def _current_frame(self) -> str:
        return self._spinner_frames[self._frame_index % max(1, len(self._spinner_frames))]

    # -- index helpers -----------------------------------------------------
    def _enabled_indices(self) -> List[int]:
        return [
            index
            for index, tab in enumerate(self._tabs)
            if not tab.hidden and not tab.disabled
        ]

    def _resolve_index(self, index: int) -> int:
        enabled = self._enabled_indices()
        if not enabled:
            return -1
        if index in enabled:
            return index
        for candidate in enabled:
            if candidate >= index:
                return candidate
        return enabled[0]

    @property
    def tabs(self) -> List[TabItem]:
        return list(self._tabs)

    @property
    def active_index(self) -> int:
        return self._active_index

    @active_index.setter
    def active_index(self, index: int) -> None:
        self.set_active(index, post_message=True)

    @property
    def active_tab(self) -> Optional[TabItem]:
        if 0 <= self._active_index < len(self._tabs):
            tab = self._tabs[self._active_index]
            if not tab.hidden:
                return tab
        return None

    def set_active(self, index: int, *, post_message: bool = True) -> bool:
        """Activate an enabled tab by index."""
        if self.disabled or self.loading or self.empty:
            return False
        try:
            target = int(index)
        except (TypeError, ValueError):
            return False
        if target not in self._enabled_indices():
            return False
        if target == self._active_index:
            return True
        self._active_index = target
        self.refresh()
        if post_message:
            self.post_message(self.TabChanged(self, target, self.active_tab))
        return True

    def set_tabs(
        self,
        tabs: Optional[Iterable[Any]],
        *,
        active_index: Optional[int] = None,
        post_message: bool = True,
    ) -> None:
        """Replace the tab collection, preserving tab id/index when possible."""
        previous_tab = self.active_tab
        previous_index = self._active_index
        self._tabs = normalize_tabs(tabs)
        if active_index is not None:
            target = int(active_index)
        elif previous_tab is not None and previous_tab.id is not None:
            match = next(
                (i for i, tab in enumerate(self._tabs) if tab.id == previous_tab.id),
                None,
            )
            target = match if match is not None else previous_index
        else:
            target = previous_index
        new_index = self._resolve_index(target)
        changed = new_index != self._active_index
        self._active_index = new_index
        self.refresh(layout=True)
        if changed and post_message:
            self.post_message(self.TabChanged(self, new_index, self.active_tab))

    def add_tab(self, tab: Any, *, activate: bool = False) -> int:
        """Append a tab and return its index; optionally focus it."""
        items = normalize_tabs([tab])
        if not items:
            return -1
        new_tab = items[0]
        self._tabs.append(new_tab)
        index = len(self._tabs) - 1
        if self._active_index < 0 and not new_tab.disabled and not new_tab.hidden:
            self._active_index = index
            self.post_message(self.TabChanged(self, index, self.active_tab))
        self.refresh(layout=True)
        if activate:
            self.activate(index)
        return index

    def remove_tab(self, index: int) -> Optional[TabItem]:
        """Remove a tab by index, returning it (or ``None`` if invalid)."""
        try:
            target = int(index)
        except (TypeError, ValueError):
            return None
        if target < 0 or target >= len(self._tabs):
            return None
        removed = self._tabs.pop(target)
        old_index = self._active_index
        if target == old_index:
            new_index = self._resolve_index(min(target, len(self._tabs) - 1))
            self._active_index = new_index
            if new_index != old_index:
                self.post_message(self.TabChanged(self, new_index, self.active_tab))
        elif target < old_index:
            self._active_index = old_index - 1
        self.refresh(layout=True)
        return removed

    # -- navigation/activation --------------------------------------------
    def previous_tab(self) -> bool:
        enabled = self._enabled_indices()
        if not enabled or self.disabled:
            return False
        before = [index for index in enabled if index < self._active_index]
        target = before[-1] if before else enabled[-1]
        return self.set_active(target)

    def next_tab(self) -> bool:
        enabled = self._enabled_indices()
        if not enabled or self.disabled:
            return False
        after = [index for index in enabled if index > self._active_index]
        target = after[0] if after else enabled[0]
        return self.set_active(target)

    def first_tab(self) -> bool:
        enabled = self._enabled_indices()
        if not enabled or self.disabled:
            return False
        return self.set_active(enabled[0])

    def last_tab(self) -> bool:
        enabled = self._enabled_indices()
        if not enabled or self.disabled:
            return False
        return self.set_active(enabled[-1])

    def activate(self, index: Optional[int] = None) -> bool:
        """Activate a tab and post :class:`TabActivated`."""
        if self.disabled or self.loading or self.empty:
            return False
        target = self._active_index if index is None else int(index)
        if target not in self._enabled_indices():
            return False
        if target != self._active_index:
            if not self.set_active(target):
                return False
        self.post_message(self.TabActivated(self, target, self.active_tab))
        return True

    # -- actions -----------------------------------------------------------
    def action_previous_tab(self) -> None:
        if self.disabled or self.loading or self.empty:
            return
        self.previous_tab()

    def action_next_tab(self) -> None:
        if self.disabled or self.loading or self.empty:
            return
        self.next_tab()

    def action_first_tab(self) -> None:
        if self.disabled or self.loading or self.empty:
            return
        self.first_tab()

    def action_last_tab(self) -> None:
        if self.disabled or self.loading or self.empty:
            return
        self.last_tab()

    def action_activate(self) -> None:
        if self.disabled or self.loading or self.empty:
            return
        self.activate()

    # -- events ------------------------------------------------------------
    def on_click(self, event: events.Click) -> None:
        if self.disabled:
            return
        self.focus()
        if int(event.y) == 0:
            width = int(self.size.width or 0)
            if width > 0:
                view = TabsView(
                    self._tabs,
                    self._active_index,
                    width=width,
                )
                x = int(event.x)
                for start, end, index in view.tab_spans(width):
                    if start <= x < end:
                        if self._tabs[index].disabled:
                            break
                        self.activate(index)
                        break
        event.stop()

    def watch_loading(self, loading: bool) -> None:
        super().watch_loading(loading)
        if loading:
            self._frame_index = 0

    # -- render ------------------------------------------------------------
    def renderable(self) -> TabsView:
        return TabsView(
            self._tabs,
            self._active_index,
            focused=bool(self.has_focus),
            show_content=self.show_content,
            loading=bool(self.loading),
            empty=bool(self.empty),
            loading_text=self.loading_text,
            empty_text=self.empty_text,
            loading_frame=self._current_frame() if self.loading else None,
            disabled=bool(self.disabled),
            markup=self.markup,
        )


__all__ = [
    "TabItem",
    "normalize_tabs",
    "TabsView",
    "TabsWidget",
]
