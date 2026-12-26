"""Key-value display component (Rich renderable + Textual widget)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Tuple, Union

from rich.console import Console, ConsoleOptions, Group
from rich.text import Text

from .base import AnimatedWidget
from .theme import (
    glyph,
    severity_color,
    spinner_spec,
    text_width,
    token,
    truncate,
)


@dataclass
class KeyValueItem:
    """A single key/value pair."""

    key: str
    value: Any = ""
    description: Optional[str] = None
    icon: Optional[str] = None
    status: Optional[str] = None
    hidden: bool = False

    def __post_init__(self) -> None:
        self.key = str(self.key)
        if self.description is not None:
            self.description = str(self.description)

    def __rich_repr__(self):
        yield "key", self.key
        yield "value", self.value, ""
        yield "hidden", self.hidden, False


def coerce_key_value_item(value: Any, fallback_key: str = "") -> KeyValueItem:
    """Coerce mapping/tuple/KeyValueItem into :class:`KeyValueItem`."""
    if isinstance(value, KeyValueItem):
        return value
    if isinstance(value, Mapping):
        data = dict(value)
        if "key" in data:
            key = data.pop("key")
            val = data.pop("value", "")
            return KeyValueItem(str(key), val, **data)
        return KeyValueItem(str(fallback_key), data)
    if isinstance(value, (tuple, list)) and value:
        key = str(value[0])
        val = value[1] if len(value) > 1 else ""
        description = str(value[2]) if len(value) > 2 and value[2] is not None else None
        return KeyValueItem(key, val, description=description)
    return KeyValueItem(str(fallback_key), value)


def normalize_kv_items(items: Optional[Any]) -> List[KeyValueItem]:
    """Normalize mappings and iterables of pairs into KeyValueItems."""
    if items is None:
        return []
    if isinstance(items, KeyValueItem):
        return [items]
    if isinstance(items, Mapping):
        # Support a single item mapping {"key": ..., "value": ...} as well.
        if "key" in items and ("value" in items or len(items) <= 3):
            return [coerce_key_value_item(items)]
        return [KeyValueItem(str(k), v) for k, v in items.items()]
    if isinstance(items, (str, bytes)):
        return [KeyValueItem("value", items)]
    return [coerce_key_value_item(item, fallback_key=str(index)) for index, item in enumerate(items)]


class KeyValue:
    """Pure Rich renderable showing key/value pairs."""

    def __init__(
        self,
        items: Optional[Any] = None,
        *,
        orientation: str = "horizontal",
        title: Optional[str] = None,
        separator: str = " : ",
        key_style: Optional[str] = None,
        value_style: Optional[str] = None,
        key_align: str = "left",
        key_width: Optional[int] = None,
        value_format: Optional[Union[str, Callable[[Any], str]]] = None,
        show_description: bool = True,
        width: Optional[int] = None,
        loading: bool = False,
        empty: bool = False,
        loading_text: str = "Loading…",
        empty_text: str = "No data",
        loading_frame: Optional[str] = None,
        disabled: bool = False,
    ) -> None:
        self.items = normalize_kv_items(items)
        self.orientation = (orientation or "horizontal").strip().lower()
        if self.orientation not in ("horizontal", "vertical"):
            self.orientation = "horizontal"
        self.title = title
        self.separator = separator
        self.key_style = key_style
        self.value_style = value_style
        self.key_align = key_align if key_align in ("left", "right", "center") else "left"
        self.key_width = key_width
        self.value_format = value_format
        self.show_description = bool(show_description)
        self.width = width
        self.loading = bool(loading)
        self.empty = bool(empty)
        self.loading_text = loading_text
        self.empty_text = empty_text
        self.loading_frame = loading_frame
        self.disabled = bool(disabled)

    def _format_value(self, item: KeyValueItem) -> str:
        value = item.value
        if self.value_format is not None:
            try:
                if callable(self.value_format):
                    return str(self.value_format(value))
                return str(self.value_format).format(value)
            except Exception:
                return str(value)
        if isinstance(value, Text):
            return value.plain
        if value is None:
            return ""
        return str(value)

    def _visible_items(self) -> List[KeyValueItem]:
        return [item for item in self.items if not item.hidden]

    def lines(self, width: int) -> List[Text]:
        total = max(1, int(self.width or width))
        lines: List[Text] = []
        if self.title:
            title = Text(str(self.title), style=token("muted") if self.disabled else token("text"))
            title.stylize("bold")
            title.truncate(total, overflow="ellipsis")
            lines.append(title)
        if self.loading:
            frame = self.loading_frame if self.loading_frame is not None else glyph("running")
            line = Text(f"{frame} {self.loading_text}", style=token("primary"))
            line.truncate(total, overflow="ellipsis")
            return lines + [line]
        visible = self._visible_items()
        if self.empty or not visible:
            line = Text(self.empty_text, style=token("muted"))
            line.truncate(total, overflow="ellipsis")
            return lines + [line]

        base_key_style = self.key_style or (token("muted") if self.disabled else token("muted"))
        base_value_style = self.value_style or (token("muted") if self.disabled else token("text"))
        if self.disabled:
            base_key_style = f"{base_key_style} dim"
            base_value_style = f"{base_value_style} dim"

        if self.orientation == "vertical":
            for item in visible:
                key_line = Text()
                if item.icon:
                    key_line.append(f"{item.icon} ", style=token("info"))
                key_line.append(item.key, style=f"bold {base_key_style}")
                if item.description and self.show_description:
                    key_line.append(f"  {item.description}", style=token("muted"))
                key_line.truncate(total, overflow="ellipsis")
                lines.append(key_line)
                value_text = self._format_value(item)
                value_lines = value_text.split("\n") if value_text != "" else [""]
                value_style = base_value_style
                if item.status:
                    value_style = severity_color(item.status)
                    if self.disabled:
                        value_style = f"{value_style} dim"
                for part in value_lines:
                    vline = Text(part, style=value_style)
                    vline.truncate(total, overflow="ellipsis")
                    lines.append(vline)
            return lines

        # Horizontal layout: shared key column.
        if self.key_width is not None:
            kw = max(1, int(self.key_width))
        else:
            kw = max(text_width(item.key) for item in visible)
        sep_width = text_width(self.separator)
        # Leave at least some room for values when width is tight.
        max_key_width = max(1, min(kw, total - sep_width - 1)) if total > sep_width + 1 else 1
        kw = max_key_width
        for item in visible:
            key_plain = truncate(item.key, kw, ellipsis="")
            if self.key_align == "right":
                key_display = key_plain.rjust(kw)
            elif self.key_align == "center":
                key_display = key_plain.center(kw)
            else:
                key_display = key_plain.ljust(kw)
            value_text = self._format_value(item)
            value_lines = value_text.split("\n") if value_text != "" else [""]
            value_style = base_value_style
            if item.status:
                value_style = severity_color(item.status)
                if self.disabled:
                    value_style = f"{value_style} dim"
            indent = " " * (kw + sep_width)
            for line_index, part in enumerate(value_lines):
                line = Text()
                if line_index == 0:
                    if item.icon:
                        line.append(f"{item.icon} ", style=token("info"))
                    line.append(key_display, style=f"bold {base_key_style}" if not self.disabled else base_key_style)
                    line.append(self.separator, style=base_key_style)
                else:
                    line.append(indent)
                line.append(part, style=value_style)
                if line_index == 0 and item.description and self.show_description and part == "":
                    line.append(item.description, style=token("muted"))
                line.truncate(total, overflow="ellipsis")
                lines.append(line)
        return lines

    def __rich_console__(self, console: Console, options: ConsoleOptions):
        yield Group(*self.lines(options.max_width))

    def __rich_repr__(self):
        yield "items", len(self.items), 0
        yield "orientation", self.orientation, "horizontal"
        yield "title", self.title, None


class KeyValueWidget(AnimatedWidget):
    """Textual key-value widget with dynamic updates and state handling."""

    DEFAULT_CSS = """
    KeyValueWidget {
        width: 100%;
        height: auto;
        color: $text;
        background: transparent;
    }
    """

    def __init__(
        self,
        items: Optional[Any] = None,
        *,
        orientation: str = "horizontal",
        title: Optional[str] = None,
        separator: str = " : ",
        key_style: Optional[str] = None,
        value_style: Optional[str] = None,
        key_align: str = "left",
        key_width: Optional[int] = None,
        value_format: Optional[Union[str, Callable[[Any], str]]] = None,
        show_description: bool = True,
        width: Optional[int] = None,
        loading: bool = False,
        empty: bool = False,
        loading_text: str = "Loading…",
        empty_text: str = "No data",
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
        self.items: List[KeyValueItem] = normalize_kv_items(items)
        self.orientation = orientation
        self.title = title
        self.separator = separator
        self.key_style = key_style
        self.value_style = value_style
        self.key_align = key_align
        self.key_width = key_width
        self.value_format = value_format
        self.show_description = show_description
        self.width = width
        self._spinner_frames = spinner_spec("braille")[0] or (glyph("running"),)
        self._frame_index = 0

    def _should_animate(self) -> bool:
        return bool(self.loading)

    def _animation_tick(self) -> None:
        self._frame_index = (self._frame_index + 1) % max(1, len(self._spinner_frames))

    def _current_frame(self) -> str:
        return self._spinner_frames[self._frame_index % len(self._spinner_frames)]

    # -- API ---------------------------------------------------------------
    def set_items(self, items: Optional[Any]) -> None:
        self.items = normalize_kv_items(items)
        self.refresh(layout=True)

    def set_value(self, key: str, value: Any, *, status: Optional[str] = None) -> None:
        for item in self.items:
            if item.key == str(key):
                item.value = value
                if status is not None:
                    item.status = status
                self.refresh(layout=True)
                return
        self.items.append(KeyValueItem(str(key), value, status=status))
        self.refresh(layout=True)

    def get_value(self, key: str, default: Any = None) -> Any:
        for item in self.items:
            if item.key == str(key):
                return item.value
        return default

    def remove(self, key: str) -> bool:
        for index, item in enumerate(self.items):
            if item.key == str(key):
                del self.items[index]
                self.refresh(layout=True)
                return True
        return False

    def clear_items(self) -> None:
        self.items = []
        self.refresh(layout=True)

    def renderable(self) -> KeyValue:
        return KeyValue(
            self.items,
            orientation=self.orientation,
            title=self.title,
            separator=self.separator,
            key_style=self.key_style,
            value_style=self.value_style,
            key_align=self.key_align,
            key_width=self.key_width,
            value_format=self.value_format,
            show_description=self.show_description,
            width=self.width,
            loading=bool(self.loading),
            empty=bool(self.empty),
            loading_text=self.loading_text,
            empty_text=self.empty_text,
            loading_frame=self._current_frame() if self.loading else None,
            disabled=bool(self.disabled),
        )


__all__ = [
    "KeyValueItem",
    "coerce_key_value_item",
    "normalize_kv_items",
    "KeyValue",
    "KeyValueWidget",
]
