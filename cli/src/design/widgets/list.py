"""Selectable, filterable list widget (Rich renderable + Textual widget)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, List, Mapping, Optional, Set, Tuple

from rich.console import Console, ConsoleOptions, Group
from rich.text import Text
from textual import events
from textual.message import Message

from .base import AnimatedWidget
from .theme import fit, glyph, spinner_spec, text_width, token, truncate

LIST_CURSOR_WIDTH = 3


@dataclass
class ListItem:
    """A single list entry."""

    label: str
    id: Optional[str] = None
    description: Optional[str] = None
    icon: Optional[str] = None
    badge: Optional[str] = None
    disabled: bool = False
    data: Any = None

    def __rich_repr__(self):
        yield "label", self.label
        yield "disabled", self.disabled, False


def coerce_list_item(value: Any) -> ListItem:
    """Coerce strings/mappings/ListItem into a :class:`ListItem`."""
    if isinstance(value, ListItem):
        return value
    if isinstance(value, str):
        return ListItem(label=value)
    if isinstance(value, Mapping):
        return ListItem(**dict(value))
    if isinstance(value, (tuple, list)) and value:
        label = str(value[0])
        description = str(value[1]) if len(value) > 1 and value[1] is not None else None
        return ListItem(label=label, description=description)
    raise TypeError(f"Unsupported list item: {value!r}")


def normalize_list_items(items: Optional[Iterable[Any]]) -> List[ListItem]:
    if items is None:
        return []
    if isinstance(items, (str, Mapping, ListItem)):
        return [coerce_list_item(items)]
    return [coerce_list_item(item) for item in items]


class ListModel:
    """Headless list state with filtering, cursor and selection."""

    def __init__(
        self,
        items: Optional[Iterable[Any]] = None,
        *,
        filter_text: str = "",
        selected_keys: Optional[Iterable[Any]] = None,
    ) -> None:
        self._entries: List[Tuple[Any, ListItem]] = []
        self._view: List[Tuple[Any, ListItem]] = []
        self.filter_text: str = filter_text or ""
        self.selected_keys: Set[Any] = set(selected_keys or ())
        self.cursor_index: int = 0
        self.set_items(items, keep_selection=bool(selected_keys), keep_cursor=False)

    # -- helpers -----------------------------------------------------------
    @staticmethod
    def _make_key(item: ListItem, ordinal: int) -> Any:
        key: Any = item.id if item.id is not None else ordinal
        try:
            hash(key)
        except TypeError:
            key = repr(key)
        return key

    def _matches(self, item: ListItem, query: str) -> bool:
        if not query:
            return True
        haystack = " ".join(
            part
            for part in (str(item.label), str(item.description or ""), str(item.badge or ""))
            if part
        ).casefold()
        return query in haystack

    def _rebuild(self, preferred_key: Optional[Any] = None) -> None:
        query = self.filter_text.casefold()
        if query:
            view = [(key, item) for key, item in self._entries if self._matches(item, query)]
        else:
            view = list(self._entries)
        self._view = view
        if not view:
            self.cursor_index = -1
            return
        if preferred_key is not None:
            for i, (key, _item) in enumerate(view):
                if key == preferred_key:
                    self.cursor_index = i
                    return
        first_enabled = next((i for i, (_k, item) in enumerate(view) if not item.disabled), 0)
        if self.cursor_index < 0 or self.cursor_index >= len(view):
            self.cursor_index = first_enabled
        elif view[self.cursor_index][1].disabled:
            self.cursor_index = first_enabled

    # -- properties --------------------------------------------------------
    @property
    def items(self) -> List[ListItem]:
        return [item for _key, item in self._entries]

    @property
    def visible_count(self) -> int:
        return len(self._view)

    @property
    def total_count(self) -> int:
        return len(self._entries)

    @property
    def view(self) -> List[Tuple[Any, ListItem]]:
        return self._view

    def set_items(
        self,
        items: Optional[Iterable[Any]],
        *,
        keep_selection: bool = True,
        keep_cursor: bool = True,
    ) -> None:
        current = self.cursor_entry()
        preferred = current[0] if (keep_cursor and current is not None) else None
        normalized = normalize_list_items(items)
        self._entries = [
            (self._make_key(item, ordinal), item) for ordinal, item in enumerate(normalized)
        ]
        present = {key for key, _item in self._entries}
        if keep_selection:
            self.selected_keys.intersection_update(present)
        else:
            self.selected_keys.clear()
        if not keep_cursor:
            preferred = None
            self.cursor_index = 0
        self._rebuild(preferred)

    def set_filter(self, text: str) -> None:
        self.filter_text = "" if text is None else str(text)
        current = self.cursor_entry()
        self._rebuild(current[0] if current is not None else None)

    # -- cursor ------------------------------------------------------------
    def cursor_entry(self) -> Optional[Tuple[Any, ListItem]]:
        if 0 <= self.cursor_index < len(self._view):
            return self._view[self.cursor_index]
        return None

    @property
    def cursor_key(self) -> Optional[Any]:
        entry = self.cursor_entry()
        return entry[0] if entry is not None else None

    @property
    def cursor_item(self) -> Optional[ListItem]:
        entry = self.cursor_entry()
        return entry[1] if entry is not None else None

    def set_cursor_index(self, index: int, *, allow_disabled: bool = False) -> bool:
        if not self._view:
            self.cursor_index = -1
            return False
        index = max(0, min(len(self._view) - 1, int(index)))
        if not allow_disabled and self._view[index][1].disabled:
            return False
        changed = index != self.cursor_index
        self.cursor_index = index
        return changed

    def move_cursor(self, delta: int) -> bool:
        if not self._view:
            self.cursor_index = -1
            return False
        step = 1 if delta > 0 else -1
        remaining = abs(int(delta))
        index = self.cursor_index
        if index < 0:
            index = 0 if step > 0 else len(self._view) - 1
        else:
            index += step
            remaining -= 1
            while remaining > 0:
                candidate = index + step
                if candidate < 0 or candidate >= len(self._view):
                    break
                index = candidate
                if not self._view[index][1].disabled:
                    remaining -= 1
        index = max(0, min(len(self._view) - 1, index))
        # If we landed on a disabled item, try to continue in the same direction.
        if self._view[index][1].disabled:
            probe = index + step
            while 0 <= probe < len(self._view) and self._view[probe][1].disabled:
                probe += step
            if 0 <= probe < len(self._view):
                index = probe
            else:
                return False
        changed = index != self.cursor_index
        self.cursor_index = index
        return changed

    def move_to_edge(self, *, end: bool) -> bool:
        if not self._view:
            return False
        indices = range(len(self._view) - 1, -1, -1) if end else range(len(self._view))
        for i in indices:
            if not self._view[i][1].disabled:
                changed = i != self.cursor_index
                self.cursor_index = i
                return changed
        return False

    def find_index(self, key: Any) -> int:
        for i, (k, _item) in enumerate(self._view):
            if k == key:
                return i
        return -1

    # -- selection ---------------------------------------------------------
    def is_selected(self, key: Any) -> bool:
        return key in self.selected_keys

    def select_key(self, key: Any, *, additive: bool = False) -> bool:
        before = set(self.selected_keys)
        if additive:
            self.selected_keys.add(key)
        else:
            self.selected_keys = {key}
        return self.selected_keys != before

    def toggle_key(self, key: Any) -> bool:
        if key in self.selected_keys:
            self.selected_keys.discard(key)
        else:
            self.selected_keys.add(key)
        return True

    def clear_selection(self) -> None:
        self.selected_keys.clear()

    def select_all(self, *, visible_only: bool = True) -> None:
        source = self._view if visible_only else self._entries
        for key, item in source:
            if not item.disabled:
                self.selected_keys.add(key)

    @property
    def selected_count(self) -> int:
        return sum(1 for key, _item in self._entries if key in self.selected_keys)

    def selected_items(self) -> List[ListItem]:
        return [item for key, item in self._entries if key in self.selected_keys]


def render_list_lines(
    model: ListModel,
    width: int,
    *,
    multi_select: bool = False,
    selected_keys: Optional[Iterable[Any]] = None,
    cursor_index: Optional[int] = None,
    show_filter_footer: bool = True,
    loading: bool = False,
    empty: bool = False,
    loading_text: str = "Loading…",
    empty_text: str = "No items",
    loading_frame: Optional[str] = None,
    disabled: bool = False,
) -> List[Text]:
    """Render list rows into styled Rich ``Text`` lines."""
    width = max(1, int(width))
    if selected_keys is None:
        selected = set(model.selected_keys)
    else:
        selected = set(selected_keys)
    if cursor_index is None:
        cursor_index = model.cursor_index
    if loading:
        frame = loading_frame if loading_frame is not None else glyph("running")
        line = Text(f"{frame} {loading_text}".strip(), style=token("muted") if disabled else token("primary"))
        line.truncate(width, overflow="ellipsis")
        return [line]
    entries = model.view
    if empty or not entries:
        if not entries and model.filter_text and not empty:
            message = f"No items match filter {model.filter_text!r}"
        else:
            message = empty_text
        line = Text(message, style=token("muted"))
        line.truncate(width, overflow="ellipsis")
        return [line]

    lines: List[Text] = []
    for index, (key, item) in enumerate(entries):
        cursor = index == cursor_index
        row_selected = key in selected
        row_disabled = disabled or item.disabled
        base_style = token("muted") if row_disabled else token("text")
        if row_selected and not row_disabled:
            base_style = f"{token('text')} on {token('selection')}"
        if cursor and not row_disabled:
            base_style = f"bold {base_style}"
        if row_disabled:
            base_style = f"{base_style} dim"

        line = Text()
        cursor_mark = glyph("triangle_right") if cursor else " "
        if row_disabled:
            line.append(cursor_mark, style=f"{token('muted')} dim")
            line.append(" ", style=f"{token('muted')} dim")
        else:
            line.append(cursor_mark, style=f"bold {token('primary')}" if cursor else base_style)
            line.append(" ", style=base_style)
        select_mark = glyph("check") if row_selected else " "
        line.append(select_mark, style=token("success") if row_selected and not row_disabled else base_style)
        line.append(" ", style=base_style)

        if item.icon:
            line.append(f"{item.icon} ", style=token("info") if not row_disabled else base_style)
        line.append(str(item.label), style=base_style)
        if item.description:
            desc_style = token("muted") if row_disabled else (f"{token('muted')} on {token('selection')}" if row_selected else token("muted"))
            line.append(f"  {item.description}", style=desc_style)
        if item.badge:
            badge_text = str(item.badge)
            badge_width = text_width(badge_text)
            current_width = text_width(line.plain)
            gap = width - current_width - badge_width - 1
            if gap > 0:
                line.append(" " * gap, style=base_style)
            else:
                line.append(" ", style=base_style)
            badge_style = token("muted") if row_disabled else (f"{token('info')} on {token('selection')}" if row_selected else token("info"))
            line.append(badge_text, style=badge_style)
        current_width = text_width(line.plain)
        if current_width < width:
            line.append(" " * (width - current_width), style=base_style)
        else:
            line.truncate(width, overflow="ellipsis")
        lines.append(line)

    if show_filter_footer and model.filter_text:
        footer = truncate(
            f"Filter: {model.filter_text}  ·  {len(entries)} of {model.total_count}",
            width,
        )
        lines.append(Text(footer, style=token("muted")))
    return lines


class _ListBody:
    def __init__(self, renderable: "ListRenderable") -> None:
        self.renderable = renderable

    def __rich_console__(self, console: Console, options: ConsoleOptions):
        r = self.renderable
        lines = render_list_lines(
            r.model,
            options.max_width,
            multi_select=r.multi_select,
            selected_keys=r.selected_keys,
            cursor_index=r.cursor_index,
            show_filter_footer=r.show_filter_footer,
            loading=r.loading,
            empty=r.empty,
            loading_text=r.loading_text,
            empty_text=r.empty_text,
            loading_frame=r.loading_frame,
            disabled=r.disabled,
        )
        yield Group(*lines)


class ListRenderable:
    """Pure Rich list renderable."""

    def __init__(
        self,
        items: Optional[Iterable[Any]] = None,
        *,
        model: Optional[ListModel] = None,
        multi_select: bool = False,
        filter_text: str = "",
        selected_keys: Optional[Iterable[Any]] = None,
        cursor_index: Optional[int] = None,
        show_filter_footer: bool = True,
        loading: bool = False,
        empty: bool = False,
        loading_text: str = "Loading…",
        empty_text: str = "No items",
        loading_frame: Optional[str] = None,
        disabled: bool = False,
    ) -> None:
        self.model = model if model is not None else ListModel(items, filter_text=filter_text)
        if model is not None and filter_text:
            self.model.set_filter(filter_text)
        self.multi_select = bool(multi_select)
        self.selected_keys = list(selected_keys) if selected_keys is not None else None
        if selected_keys is not None and model is None:
            self.model.selected_keys = set(selected_keys)
        self.cursor_index = cursor_index if cursor_index is not None else self.model.cursor_index
        self.show_filter_footer = show_filter_footer
        self.loading = loading
        self.empty = empty
        self.loading_text = loading_text
        self.empty_text = empty_text
        self.loading_frame = loading_frame
        self.disabled = disabled

    def __rich_console__(self, console: Console, options: ConsoleOptions):
        yield _ListBody(self)

    def __rich_repr__(self):
        yield "items", self.model.total_count
        yield "multi_select", self.multi_select, False


class ListWidget(AnimatedWidget):
    """Interactive Textual list with selection, filtering and disabled items."""

    can_focus = True

    DEFAULT_CSS = """
    ListWidget {
        width: 100%;
        height: auto;
        color: $text;
        background: transparent;
    }
    ListWidget:focus {
        background: transparent;
    }
    """

    class ItemSelected(Message):
        def __init__(self, list_widget: "ListWidget", item: ListItem, key: Any, index: int) -> None:
            super().__init__()
            self.list_widget = list_widget
            self.item = item
            self.key = key
            self.index = index

        @property
        def control(self) -> "ListWidget":
            return self.list_widget

    class ItemActivated(Message):
        def __init__(self, list_widget: "ListWidget", item: ListItem, key: Any, index: int) -> None:
            super().__init__()
            self.list_widget = list_widget
            self.item = item
            self.key = key
            self.index = index

        @property
        def control(self) -> "ListWidget":
            return self.list_widget

    class SelectionChanged(Message):
        def __init__(self, list_widget: "ListWidget", keys: Tuple[Any, ...], items: Tuple[ListItem, ...]) -> None:
            super().__init__()
            self.list_widget = list_widget
            self.keys = keys
            self.items = items

        @property
        def control(self) -> "ListWidget":
            return self.list_widget

    class FilterChanged(Message):
        def __init__(self, list_widget: "ListWidget", filter_text: str, visible_count: int) -> None:
            super().__init__()
            self.list_widget = list_widget
            self.filter_text = filter_text
            self.visible_count = visible_count

        @property
        def control(self) -> "ListWidget":
            return self.list_widget

    def __init__(
        self,
        items: Optional[Iterable[Any]] = None,
        *,
        multi_select: bool = False,
        filterable: bool = True,
        selectable: bool = True,
        filter_text: str = "",
        selected_keys: Optional[Iterable[Any]] = None,
        show_filter_footer: bool = True,
        loading: bool = False,
        empty: bool = False,
        loading_text: str = "Loading…",
        empty_text: str = "No items",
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
        self.model = ListModel(items, filter_text=filter_text, selected_keys=selected_keys)
        self.multi_select = bool(multi_select)
        self.filterable = bool(filterable)
        self.selectable = bool(selectable)
        self.show_filter_footer = show_filter_footer
        self._spinner_frames = spinner_spec("braille")[0] or (glyph("running"),)
        self._frame_index = 0

    # -- animation ---------------------------------------------------------
    def _should_animate(self) -> bool:
        return bool(self.loading)

    def _animation_tick(self) -> None:
        self._frame_index = (self._frame_index + 1) % max(1, len(self._spinner_frames))

    def _current_frame(self) -> str:
        return self._spinner_frames[self._frame_index % len(self._spinner_frames)]

    # -- data API ----------------------------------------------------------
    @property
    def items(self) -> List[ListItem]:
        return self.model.items

    @property
    def visible_count(self) -> int:
        return self.model.visible_count

    def set_items(self, items: Optional[Iterable[Any]], *, keep_selection: bool = True, keep_cursor: bool = True) -> None:
        self.model.set_items(items, keep_selection=keep_selection, keep_cursor=keep_cursor)
        self.refresh(layout=True)

    @property
    def filter_text(self) -> str:
        return self.model.filter_text

    @filter_text.setter
    def filter_text(self, text: str) -> None:
        self.set_filter(text)

    def set_filter(self, text: str) -> None:
        new = "" if text is None else str(text)
        if new == self.model.filter_text:
            return
        self.model.set_filter(new)
        self.refresh(layout=True)
        self.post_message(self.FilterChanged(self, self.model.filter_text, self.model.visible_count))

    def clear_filter(self) -> None:
        self.set_filter("")

    # -- selection / cursor ------------------------------------------------
    @property
    def selected_keys(self) -> Set[Any]:
        return set(self.model.selected_keys)

    @property
    def selected_count(self) -> int:
        return self.model.selected_count

    def selected_items(self) -> List[ListItem]:
        return self.model.selected_items()

    def is_selected(self, key: Any) -> bool:
        return self.model.is_selected(key)

    def _emit_selection_changed(self) -> None:
        self.post_message(
            self.SelectionChanged(
                self,
                tuple(self.model.selected_keys),
                tuple(self.model.selected_items()),
            )
        )

    def select_key(self, key: Any, *, additive: Optional[bool] = None) -> None:
        if not self.selectable:
            return
        add = self.multi_select if additive is None else additive
        changed = self.model.select_key(key, additive=add)
        self.refresh()
        if changed:
            self._emit_selection_changed()

    def toggle_selection(self, key: Any) -> None:
        if not self.selectable:
            return
        self.model.toggle_key(key)
        self.refresh()
        self._emit_selection_changed()

    def clear_selection(self) -> None:
        if not self.model.selected_keys:
            return
        self.model.clear_selection()
        self.refresh()
        self._emit_selection_changed()

    def select_all(self, *, visible_only: bool = True) -> None:
        if not self.selectable or not self.multi_select:
            return
        before = set(self.model.selected_keys)
        self.model.select_all(visible_only=visible_only)
        if self.model.selected_keys != before:
            self.refresh()
            self._emit_selection_changed()

    @property
    def cursor_item(self) -> Optional[ListItem]:
        return self.model.cursor_item

    @property
    def cursor_key(self) -> Optional[Any]:
        return self.model.cursor_key

    @property
    def cursor_index(self) -> int:
        return self.model.cursor_index

    def move_cursor(self, delta: int) -> None:
        if self.model.move_cursor(delta):
            self.refresh()

    def _activate_cursor(self, *, activate_event: bool = True) -> None:
        if not self.selectable or self.loading or self.empty:
            return
        entry = self.model.cursor_entry()
        if entry is None:
            return
        key, item = entry
        if item.disabled:
            return
        index = self.model.cursor_index
        if self.multi_select:
            self.model.toggle_key(key)
            selected_now = self.model.is_selected(key)
            self.refresh()
            if selected_now:
                self.post_message(self.ItemSelected(self, item, key, index))
            self._emit_selection_changed()
        else:
            changed = self.model.select_key(key, additive=False)
            self.refresh()
            self.post_message(self.ItemSelected(self, item, key, index))
            if changed:
                self._emit_selection_changed()
        if activate_event:
            self.post_message(self.ItemActivated(self, item, key, index))

    # -- events ------------------------------------------------------------
    def on_click(self, event: events.Click) -> None:
        if self.disabled or self.loading or self.empty:
            return
        y = int(event.y)
        rows = self.model.view
        if y < 0 or y >= len(rows):
            return
        self.focus()
        key, item = rows[y]
        self.model.set_cursor_index(y, allow_disabled=True)
        if item.disabled or not self.selectable:
            self.refresh()
            event.stop()
            return
        if self.multi_select:
            self.model.toggle_key(key)
            selected_now = self.model.is_selected(key)
            if selected_now:
                self.post_message(self.ItemSelected(self, item, key, y))
            self._emit_selection_changed()
        else:
            changed = self.model.select_key(key, additive=False)
            self.post_message(self.ItemSelected(self, item, key, y))
            if changed:
                self._emit_selection_changed()
        if event.chain >= 2:
            self.post_message(self.ItemActivated(self, item, key, y))
        self.refresh()
        event.stop()

    def on_key(self, event: events.Key) -> None:
        if self.disabled:
            return
        key = event.key
        if key in ("up", "down", "home", "end", "pageup", "pagedown"):
            if self.loading or self.empty or not self.model.view:
                event.stop()
                event.prevent_default()
                return
            if key == "up":
                self.model.move_cursor(-1)
            elif key == "down":
                self.model.move_cursor(1)
            elif key == "home":
                self.model.move_to_edge(end=False)
            elif key == "end":
                self.model.move_to_edge(end=True)
            elif key == "pageup":
                self.model.move_cursor(-max(1, int(self.size.height or 10) - 2))
            else:
                self.model.move_cursor(max(1, int(self.size.height or 10) - 2))
            self.refresh()
            event.stop()
            event.prevent_default()
            return
        if key == "enter":
            self._activate_cursor(activate_event=True)
            event.stop()
            event.prevent_default()
            return
        if key == "space":
            if self.filterable:
                self.set_filter(self.model.filter_text + " ")
            else:
                self._activate_cursor(activate_event=False)
            event.stop()
            event.prevent_default()
            return
        if key in ("backspace", "delete"):
            if self.filterable and self.model.filter_text:
                self.set_filter(self.model.filter_text[:-1])
                event.stop()
                event.prevent_default()
            return
        if key == "escape":
            if self.filterable and self.model.filter_text:
                self.clear_filter()
                event.stop()
                event.prevent_default()
            return
        if self.filterable and event.is_printable and event.character is not None:
            char = event.character
            if char in ("\n", "\r", "\t"):
                return
            self.set_filter(self.model.filter_text + char)
            event.stop()
            event.prevent_default()

    # -- render ------------------------------------------------------------
    def renderable(self) -> ListRenderable:
        return ListRenderable(
            model=self.model,
            multi_select=self.multi_select,
            selected_keys=self.model.selected_keys,
            cursor_index=self.model.cursor_index,
            show_filter_footer=self.show_filter_footer,
            loading=bool(self.loading),
            empty=bool(self.empty),
            loading_text=self.loading_text,
            empty_text=self.empty_text,
            loading_frame=self._current_frame() if self.loading else None,
            disabled=bool(self.disabled),
        )


__all__ = [
    "ListItem",
    "ListModel",
    "ListRenderable",
    "ListWidget",
    "coerce_list_item",
    "normalize_list_items",
    "render_list_lines",
]
