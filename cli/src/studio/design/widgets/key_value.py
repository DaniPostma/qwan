"""KeyValue: responsive definition list with selection and activation.

Mappings, pairs, mappings-of-attributes and :class:`KeyValueItem` records are
all accepted.  Wide layouts align keys in a column; below ``stack_below`` cells
each key sits above its wrapped value.  Long values wrap with a hanging indent,
rows can scroll under ``max_rows``, and every item can be selected by keyboard
or mouse.  Use ``on_copy`` with the ``c`` key to hook clipboard integration in
the host application (this widget performs no I/O itself).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Iterable, List, Mapping, Optional, Sequence, Tuple

from .base import Line, Widget
from .theme import display_width, wrap_text


@dataclass
class KeyValueItem:
    """A key/value pair in a :class:`KeyValue` widget."""

    key: str
    value: Any = ""
    description: str = ""
    tone: str = "neutral"
    copyable: bool = False
    disabled: bool = False
    data: Any = None

    @property
    def label(self) -> str:
        return self.key


KeyValueEntry = KeyValueItem


def normalize_entries(data: Any) -> List[KeyValueItem]:
    """Coerce supported inputs into :class:`KeyValueItem` records."""
    if data is None:
        return []
    if isinstance(data, Mapping):
        wrapper = None
        for key in ("items", "entries", "pairs"):
            if key in data and isinstance(data[key], (list, tuple)):
                wrapper = data[key]
                break
        if wrapper is not None:
            return normalize_entries(wrapper)
        result: List[KeyValueItem] = []
        for key, value in data.items():
            if isinstance(value, KeyValueItem):
                item = value
                if not item.key:
                    item.key = str(key)
                result.append(item)
            elif isinstance(value, Mapping) and any(k in value for k in ("value", "text", "tone", "description")):
                result.append(
                    KeyValueItem(
                        key=str(value.get("key", value.get("label", key))),
                        value=value.get("value", value.get("text", "")),
                        description=str(value.get("description", value.get("caption", "")) or ""),
                        tone=str(value.get("tone", value.get("severity", "neutral")) or "neutral"),
                        copyable=bool(value.get("copyable", False)),
                        disabled=bool(value.get("disabled", False)),
                        data=value.get("data", value),
                    )
                )
            else:
                result.append(KeyValueItem(key=str(key), value=value, data=value))
        return result
    if isinstance(data, KeyValueItem):
        return [data]
    if isinstance(data, str):
        return [KeyValueItem(key=data, value="")]
    if not isinstance(data, Sequence):
        try:
            data = list(data)
        except Exception:
            return []
    result = []
    for index, item in enumerate(data):
        if isinstance(item, KeyValueItem):
            result.append(item)
        elif isinstance(item, Mapping):
            key = item.get("key", item.get("label", item.get("name", f"#{index + 1}")))
            result.append(
                KeyValueItem(
                    key=str(key),
                    value=item.get("value", item.get("text", "")),
                    description=str(item.get("description", item.get("caption", "")) or ""),
                    tone=str(item.get("tone", item.get("severity", "neutral")) or "neutral"),
                    copyable=bool(item.get("copyable", False)),
                    disabled=bool(item.get("disabled", False)),
                    data=item.get("data", item),
                )
            )
        elif isinstance(item, (tuple, list)) and len(item) >= 2:
            description = str(item[2]) if len(item) > 2 and item[2] is not None else ""
            tone = str(item[3]) if len(item) > 3 and item[3] else "neutral"
            result.append(KeyValueItem(key=str(item[0]), value=item[1], description=description, tone=tone, data=item))
        else:
            key = getattr(item, "key", getattr(item, "label", getattr(item, "name", f"#{index + 1}")))
            result.append(
                KeyValueItem(
                    key=str(key),
                    value=getattr(item, "value", getattr(item, "text", "")),
                    description=str(getattr(item, "description", "") or ""),
                    tone=str(getattr(item, "tone", "neutral") or "neutral"),
                    copyable=bool(getattr(item, "copyable", False)),
                    disabled=bool(getattr(item, "disabled", False)),
                    data=getattr(item, "data", item),
                )
            )
    return result


def _value_to_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, Mapping):
        return ", ".join(f"{key}: {_value_to_text(item)}" for key, item in value.items())
    if isinstance(value, (list, tuple, set)):
        return ", ".join(_value_to_text(item) for item in value)
    if callable(value) and not isinstance(value, type):
        try:
            return _value_to_text(value())
        except Exception:
            return str(value)
    return str(value)


class KeyValue(Widget):
    """Responsive, selectable key/value definition list."""

    widget_name = "KeyValue"
    focusable = True

    def __init__(
        self,
        data: Any = None,
        *,
        items: Any = None,
        label: str = "",
        width: Optional[int] = None,
        key_width: Optional[int] = None,
        separator: str = ": ",
        stack_below: int = 32,
        max_rows: Optional[int] = None,
        show_descriptions: bool = True,
        selected: int = 0,
        on_select: Optional[Callable[..., Any]] = None,
        on_activate: Optional[Callable[..., Any]] = None,
        on_copy: Optional[Callable[..., Any]] = None,
        on_change: Optional[Callable[..., Any]] = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(on_change=on_change, **kwargs)
        self.label = str(label)
        if self.label and self._accessible_label is None:
            self._accessible_label = self.label
        self.items: List[KeyValueItem] = normalize_entries(data if data is not None else items)
        self.width = width
        self.key_width = int(key_width) if key_width is not None else None
        self.separator = str(separator)
        self.stack_below = int(stack_below)
        self.max_rows = max(1, int(max_rows)) if max_rows is not None else None
        self.show_descriptions = bool(show_descriptions)
        self.selected = max(0, int(selected))
        self.on_select = on_select
        self.on_activate = on_activate
        self.on_copy = on_copy
        self.hover_index: Optional[int] = None
        self.scroll_offset = 0
        self._row_start = 0
        self._row_to_item: List[int] = []
        self._clamp_selected()

    # -- data API ----------------------------------------------------------
    def set_items(self, data: Any) -> "KeyValue":
        self.items = normalize_entries(data)
        self._clamp_selected()
        self.hover_index = None
        self.refresh()
        return self

    def set_data(self, value: Any) -> None:
        self.set_items(value)

    def set_value(self, key: str, value: Any) -> "KeyValue":
        for item in self.items:
            if item.key == key:
                item.value = value
                self.refresh()
                return self
        self.items.append(KeyValueItem(key=str(key), value=value, data=value))
        self.refresh()
        return self

    def _clamp_selected(self) -> None:
        if not self.items:
            self.selected = 0
            self.scroll_offset = 0
            return
        self.selected = max(0, min(int(self.selected), len(self.items) - 1))
        self._clamp_scroll()

    def _clamp_scroll(self) -> None:
        total = len(self.items)
        if self.max_rows is None or total <= self.max_rows:
            self.scroll_offset = 0
            return
        if self.selected < self.scroll_offset:
            self.scroll_offset = self.selected
        elif self.selected >= self.scroll_offset + self.max_rows:
            self.scroll_offset = self.selected - self.max_rows + 1
        self.scroll_offset = max(0, min(self.scroll_offset, total - self.max_rows))

    # -- value layout ------------------------------------------------------
    def _value_lines(self, value: Any, width: int) -> List[str]:
        if isinstance(value, Widget):
            try:
                rendered = [line.plain for line in value.render_lines(max(1, width))]
            except Exception:
                rendered = [str(value)]
            return rendered or [""]
        text = _value_to_text(value)
        if not text:
            return [""]
        lines: List[str] = []
        for raw in text.splitlines() or [""]:
            if width > 0:
                lines.extend(wrap_text(raw, width) or [""])
            else:
                lines.append(raw)
        return lines or [""]

    def _tone_token(self, tone: str) -> str:
        mapping = {
            "neutral": "text",
            "default": "text",
            "muted": "text_muted",
            "accent": "accent",
            "success": "success",
            "ok": "success",
            "warning": "warning",
            "warn": "warning",
            "danger": "error",
            "error": "error",
            "info": "info",
        }
        return mapping.get((tone or "neutral").lower(), "text")

    def _key_style(self, selected: bool, disabled: bool, hovered: bool) -> str:
        if disabled:
            return self.style("text_subtle", dim=True)
        if selected:
            if self.state == "focus":
                return self.style("focus", bg="selection", bold=True)
            return self.style("accent", bg="accent_soft", bold=True)
        if hovered:
            return self.style("text", bg="hover", bold=True)
        return self.style("text_muted", bold=True)

    def _value_style(self, item: KeyValueItem, selected: bool, hovered: bool) -> str:
        if item.disabled:
            return self.style("text_subtle", dim=True)
        token = self._tone_token(item.tone)
        if selected:
            if self.state == "focus":
                return self.style(token, bg="selection", bold=True)
            return self.style(token, bg="accent_soft", bold=True)
        if hovered:
            return self.style(token, bg="hover")
        return self.style(token)

    def _marker(self, selected: bool) -> Tuple[str, str]:
        if selected:
            if self.state == "focus":
                return self.resolver.glyph("focus", ">"), self.style("focus", bold=True)
            return self.resolver.glyph("selected", ">"), self.style("accent", bold=True)
        return " ", self.style("text_subtle")

    def _item_block(self, index: int, outer: int, stacked: bool, key_col: int, sep_width: int) -> List[Line]:
        item = self.items[index]
        selected = index == self.selected
        hovered = index == self.hover_index
        disabled = item.disabled or self.state == "disabled"
        marker, marker_style = self._marker(selected)
        if disabled and selected:
            marker_style = self.style("text_subtle", dim=True)
        key_style = self._key_style(selected, disabled, hovered)
        value_style = self._value_style(item, selected, hovered)
        if self.state == "disabled":
            key_style = self.style("text_subtle", dim=True)
            value_style = self.style("text_subtle", dim=True)
        desc_style = self.style("text_subtle") if not selected else self.style("text_muted")
        if disabled:
            desc_style = self.style("text_subtle", dim=True)

        lines: List[Line] = []
        if stacked:
            value_width = max(1, outer - 2)
            value_lines = self._value_lines(item.value, value_width)
            first = Line()
            first.add(f"{marker} ", marker_style)
            first.add(self.resolver.truncate(item.key, max(1, outer - 2)), key_style)
            lines.append(first)
            is_empty = len(value_lines) == 1 and value_lines[0] == ""
            for value_line in value_lines:
                row = Line("  ")
                if is_empty:
                    row.add("-" if self.resolver.ascii_glyphs else "—", self.style("text_subtle"))
                else:
                    row.add(self.resolver.truncate(value_line, value_width), value_style)
                lines.append(row)
            if self.show_descriptions and item.description:
                for desc_line in wrap_text(item.description, value_width) or [""]:
                    row = Line("  ")
                    row.add(self.resolver.truncate(desc_line, value_width), desc_style)
                    lines.append(row)
            return lines

        prefix_width = 2 + key_col + sep_width
        value_width = max(1, outer - prefix_width)
        value_lines = self._value_lines(item.value, value_width)
        is_empty = len(value_lines) == 1 and value_lines[0] == ""
        indent = " " * prefix_width
        for line_index, value_line in enumerate(value_lines):
            row = Line()
            if line_index == 0:
                row.add(f"{marker} ", marker_style)
                key_text = self.resolver.truncate(item.key, key_col)
                key_text = self.resolver.pad(key_text, key_col, align="left")
                row.add(key_text, key_style)
                row.add(self.resolver.truncate(self.separator, sep_width).ljust(sep_width), self.style("text_subtle"))
            else:
                row.add(indent)
            if is_empty:
                row.add("-" if self.resolver.ascii_glyphs else "—", self.style("text_subtle"))
            else:
                row.add(self.resolver.truncate(value_line, value_width), value_style)
            lines.append(row)
        if self.show_descriptions and item.description:
            for desc_line in wrap_text(item.description, value_width) or [""]:
                row = Line(indent)
                row.add(self.resolver.truncate(desc_line, value_width), desc_style)
                lines.append(row)
        return lines

    def _render(self, width: int) -> List[Line]:
        outer = min(int(self.width), width) if self.width is not None else width
        outer = max(4, int(outer))
        if self.state == "loading":
            return self.loading_lines(width)
        if self.state == "error":
            return self.error_lines(width)
        if self.state == "empty" or not self.items:
            return self.empty_lines(width, self.empty_text if self.items or self.state == "empty" else "No entries")

        self._clamp_selected()
        lines: List[Line] = []
        if self.label:
            lines.append(Line(self.resolver.truncate(self.label, outer), self.style("text_muted", bold=True)))
        self._row_start = len(lines)

        stacked = self.stack_below > 0 and outer < self.stack_below
        sep_width = min(display_width(self.separator), max(0, outer // 3))
        if stacked:
            key_col = 0
            sep_width = 0
        else:
            max_key = max((display_width(item.key) for item in self.items), default=0)
            if self.key_width is not None:
                key_col = max(1, min(int(self.key_width), max(1, outer - 10)))
            else:
                key_col = min(max_key, max(4, outer // 3))
                key_col = max(1, min(key_col, max(1, outer - 10 - sep_width)))
            if key_col + 2 + sep_width + 2 > outer:
                stacked = True
                key_col = 0
                sep_width = 0

        total = len(self.items)
        start = 0
        end = total
        if self.max_rows is not None and total > self.max_rows:
            start = max(0, min(self.scroll_offset, total - self.max_rows))
            end = start + self.max_rows
            self.scroll_offset = start

        self._row_to_item = []
        for index in range(start, end):
            block = self._item_block(index, outer, stacked, key_col, sep_width)
            for line in block:
                lines.append(line.truncate(outer))
            self._row_to_item.extend([index] * len(block))

        if self.max_rows is not None and total > self.max_rows:
            footer = Line()
            footer.add(f"{start + 1}-{end} of {total}", self.style("text_muted"))
            if self.state == "focus":
                arrows = self.resolver.glyph("arrow_up", "^") + self.resolver.glyph("arrow_down", "v")
                footer.add(f"  {arrows} move  enter activate", self.style("text_subtle"))
            lines.append(footer)
        return lines

    # -- interaction -------------------------------------------------------
    def _select(self, index: int, *, activate: bool = False) -> bool:
        if not self.items:
            return False
        target = max(0, min(int(index), len(self.items) - 1))
        if target != self.selected:
            step = 1 if target > self.selected else -1
            cursor = target
            while 0 <= cursor < len(self.items) and self.items[cursor].disabled:
                cursor += step
            if 0 <= cursor < len(self.items):
                target = cursor
        changed = target != self.selected
        self.selected = target
        self._clamp_scroll()
        item = self.items[target]
        if changed:
            if self.on_select is not None:
                try:
                    self.on_select(item, target)
                except TypeError:
                    try:
                        self.on_select(item.key, item.value)
                    except TypeError:
                        self.on_select(item)
            self._emit_change(item, target)
        if activate:
            if item.disabled:
                return changed
            if self.on_activate is not None:
                try:
                    self.on_activate(item, target)
                except TypeError:
                    try:
                        self.on_activate(item.key, item.value)
                    except TypeError:
                        self.on_activate(item)
            self._emit_submit(item, target)
        self.refresh()
        return changed or activate

    def _copy_selected(self) -> bool:
        if not self.items:
            return False
        item = self.items[self.selected]
        if item.disabled:
            return False
        if self.on_copy is not None:
            try:
                self.on_copy(item.key, _value_to_text(item.value), item)
            except TypeError:
                try:
                    self.on_copy(_value_to_text(item.value))
                except TypeError:
                    self.on_copy(item)
        self.refresh()
        return True

    def _page_size(self) -> int:
        if self.max_rows:
            return max(1, self.max_rows)
        return max(1, min(10, len(self.items)))

    def _handle_key(self, key: str) -> bool:
        if not self.items:
            return False
        if key in {"down", "j"}:
            return self._select(self.selected + 1)
        if key in {"up", "k"}:
            return self._select(self.selected - 1)
        if key == "home":
            return self._select(0)
        if key == "end":
            return self._select(len(self.items) - 1)
        if key == "pagedown":
            return self._select(self.selected + self._page_size())
        if key == "pageup":
            return self._select(self.selected - self._page_size())
        if key in {"enter", "space"}:
            return self._select(self.selected, activate=True)
        if key in {"c", "ctrl+c"}:
            return self._copy_selected()
        return super()._handle_key(key)

    def _default_activate(self) -> bool:
        return self._select(self.selected, activate=True)

    def _index_at_row(self, row: int) -> Optional[int]:
        offset = row - self._row_start
        if 0 <= offset < len(self._row_to_item):
            return self._row_to_item[offset]
        return None

    def _handle_click(self, row: int, col: int) -> bool:
        index = self._index_at_row(row)
        if index is None or self.items[index].disabled:
            return False
        if index != self.selected:
            self._select(index)
        return self._select(index, activate=True)

    def _handle_hover(self, row: int, col: int) -> bool:
        index = self._index_at_row(row)
        if index != self.hover_index:
            self.hover_index = index
            return True
        return False

    # -- accessibility -----------------------------------------------------
    def aria(self) -> dict:
        info = super().aria()
        info["role"] = "list"
        info["count"] = len(self.items)
        if self.items:
            item = self.items[self.selected]
            info["selected_index"] = self.selected
            info["valuetext"] = f"{item.key}: {_value_to_text(item.value)}"
        return info

    def describe(self) -> str:
        label = self.label or self.accessible_label
        if not self.items:
            return f"{label}: {self.state}, no entries"
        item = self.items[self.selected]
        text = _value_to_text(item.value).replace("\n", " ")
        return (
            f"{label}: {self.state}, {item.key}: {text or 'empty'}, "
            f"{self.selected + 1} of {len(self.items)}"
        )


KeyValueWidget = KeyValue

__all__ = [
    "KeyValue",
    "KeyValueEntry",
    "KeyValueItem",
    "KeyValueWidget",
    "normalize_entries",
]
