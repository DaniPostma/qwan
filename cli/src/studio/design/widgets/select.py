"""Select: single-choice dropdown with typeahead and keyboard/mouse control."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Iterable, List, Mapping, Optional, Sequence, Tuple

from .base import Line, Widget
from .theme import display_width


@dataclass
class SelectOption:
    """An option in :class:`Select` or :class:`MultiSelect`."""

    value: Any
    label: str = ""
    description: str = ""
    disabled: bool = False
    group: str = ""
    icon: str = ""

    def __post_init__(self) -> None:
        if not self.label:
            self.label = str(self.value)


def normalize_options(options: Optional[Iterable[Any]]) -> List[SelectOption]:
    result: List[SelectOption] = []
    if not options:
        return result
    for option in options:
        if isinstance(option, SelectOption):
            result.append(option)
        elif isinstance(option, str):
            result.append(SelectOption(value=option, label=option))
        elif isinstance(option, Mapping):
            value = option.get("value", option.get("id", option.get("label")))
            label = option.get("label", option.get("text", option.get("title", str(value))))
            result.append(
                SelectOption(
                    value=value,
                    label=str(label),
                    description=str(option.get("description", option.get("subtitle", "")) or ""),
                    disabled=bool(option.get("disabled", False)),
                    group=str(option.get("group", "") or ""),
                    icon=str(option.get("icon", "") or ""),
                )
            )
        elif isinstance(option, (tuple, list)) and option:
            value = option[0]
            label = str(option[1]) if len(option) > 1 else str(value)
            result.append(SelectOption(value=value, label=label))
        else:
            value = getattr(option, "value", option)
            label = getattr(option, "label", str(value))
            result.append(
                SelectOption(
                    value=value,
                    label=str(label),
                    description=str(getattr(option, "description", "") or ""),
                    disabled=bool(getattr(option, "disabled", False)),
                    group=str(getattr(option, "group", "") or ""),
                    icon=str(getattr(option, "icon", "") or ""),
                )
            )
    return result


class _DropdownBase(Widget):
    """Shared dropdown field behaviour for Select and MultiSelect."""

    focusable = True

    def __init__(
        self,
        options: Optional[Iterable[Any]],
        *,
        label: str = "",
        placeholder: str = "Select…",
        open: bool = False,
        max_rows: int = 8,
        width: Optional[int] = None,
        highlighted: int = 0,
        typeahead: bool = True,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self.options: List[SelectOption] = normalize_options(options)
        self.label = str(label)
        if self.label and self._accessible_label is None:
            self._accessible_label = self.label
        self.placeholder = str(placeholder)
        self.open = bool(open)
        self.max_rows = max(1, int(max_rows))
        self.width = width
        self.highlighted = max(0, int(highlighted))
        self.typeahead = bool(typeahead)
        self._typeahead_buffer = ""
        self._field_row = 1
        self._option_row_start = 0
        self._option_row_map: List[Optional[int]] = []
        self._scroll_offset = 0
        self._clamp_highlight()

    # -- geometry / helpers -----------------------------------------------
    def _field_outer(self, width: int) -> int:
        outer = min(int(self.width), width) if self.width is not None else width
        return max(4, outer)

    def _selectable_indexes(self) -> List[int]:
        return [i for i, option in enumerate(self.options) if not option.disabled]

    def _clamp_highlight(self) -> None:
        if not self.options:
            self.highlighted = 0
            return
        self.highlighted = max(0, min(self.highlighted, len(self.options) - 1))
        if self.options[self.highlighted].disabled:
            indexes = self._selectable_indexes()
            if indexes:
                if self.highlighted <= indexes[0]:
                    self.highlighted = indexes[0]
                else:
                    candidate = [i for i in indexes if i >= self.highlighted]
                    self.highlighted = candidate[0] if candidate else indexes[-1]

    def _move_highlight(self, step: int) -> bool:
        if not self.options:
            return False
        indexes = self._selectable_indexes()
        if not indexes:
            return False
        current_pos = 0
        for pos, index in enumerate(indexes):
            if index == self.highlighted:
                current_pos = pos
                break
        new_pos = max(0, min(len(indexes) - 1, current_pos + step))
        changed = indexes[new_pos] != self.highlighted
        self.highlighted = indexes[new_pos]
        self._ensure_highlight_visible()
        self.refresh()
        return changed or step != 0

    def _ensure_highlight_visible(self) -> None:
        if len(self.options) <= self.max_rows:
            self._scroll_offset = 0
            return
        if self.highlighted < self._scroll_offset:
            self._scroll_offset = self.highlighted
        elif self.highlighted >= self._scroll_offset + self.max_rows:
            self._scroll_offset = self.highlighted - self.max_rows + 1
        self._scroll_offset = max(0, min(self._scroll_offset, len(self.options) - self.max_rows))

    def _typeahead(self, char: str) -> bool:
        if not self.typeahead or not char or len(char) != 1 or not char.isprintable():
            return False
        self._typeahead_buffer = (self._typeahead_buffer + char.lower())[-8:]
        needle = self._typeahead_buffer
        start = self.highlighted + 1
        ordered = list(range(start, len(self.options))) + list(range(0, start))
        for index in ordered:
            option = self.options[index]
            if option.disabled:
                continue
            if option.label.lower().startswith(needle) or option.label.lower().startswith(char.lower()):
                if needle != char.lower() and not option.label.lower().startswith(needle):
                    continue
                self.highlighted = index
                self._ensure_highlight_visible()
                self.refresh()
                return True
        return False

    def _border_token(self) -> str:
        state = self.state
        if state == "error":
            return "error"
        if state == "focus" or self.open:
            return "focus"
        if state == "disabled":
            return "text_subtle"
        if state == "loading":
            return "info"
        if state == "hover":
            return "border_strong"
        return "border"

    def _footer_lines(self, width: int) -> List[Line]:
        lines: List[Line] = []
        if self.error:
            icon = self.resolver.glyph("warning", "!")
            lines.append(Line(f"{icon} {self.resolver.truncate(str(self.error), max(1, width - 2))}", self.style("error", bold=True)))
        return lines

    def _value_text(self) -> str:
        return ""

    def _value_style(self) -> str:
        return self.style("text")

    def _render_field(self, outer: int, lines: List[Line]) -> Line:
        chars = self.resolver.box_chars("rounded")
        border_style = self.style(self._border_token(), bold=self.state in {"focus", "error"} or self.open)
        if self.state == "disabled":
            border_style = self.style("text_subtle", dim=True)
        inner_total = max(1, outer - 2)
        content_available = max(0, inner_total - 2)
        prompt = self.resolver.glyph("caret", ">") + " "
        value = self._value_text()
        arrow = self.resolver.glyph("expand", "v") if self.open else self.resolver.glyph("collapse", ">")
        if self.resolver.ascii_glyphs:
            arrow = "v" if self.open else ">"
        arrow_text = f" {arrow} "
        value_width = max(1, content_available - display_width(prompt) - display_width(arrow_text))
        shown = self.resolver.truncate(value, value_width)
        value_style = self._value_style() if value else self.style("text_muted")
        content = Line(chars["v"] + " ", border_style)
        content.add(prompt, self.style("accent") if self.focused or self.open else self.style("text_muted"))
        content.add(shown, value_style)
        content.add(" " * max(0, value_width - display_width(shown)))
        content.add(arrow_text, self.style("focus") if self.open else self.style("text_muted"))
        content.add(chars["v"], border_style)
        top = Line(chars["tl"] + chars["h"] * inner_total + chars["tr"], border_style)
        bottom = Line(chars["bl"] + chars["h"] * inner_total + chars["br"], border_style)
        # We return via side effect ordering: record field row index.
        self._field_row = len(lines) + 1
        lines.append(top)
        lines.append(content.truncate(outer))
        lines.append(bottom)
        return content

    def _option_lines(self, outer: int, lines: List[Line]) -> None:
        self._option_row_start = len(lines)
        self._option_row_map = []
        if not self.options:
            lines.append(Line("  " + self.resolver.truncate(self.empty_text or "No options", max(1, outer - 2)), self.style("text_muted")))
            self._option_row_map.append(None)
            return
        self._ensure_highlight_visible()
        total = len(self.options)
        start = self._scroll_offset if total > self.max_rows else 0
        end = min(total, start + self.max_rows)
        last_group = None
        chars = self.resolver.box_chars("rounded")
        for index in range(start, end):
            option = self.options[index]
            if option.group and option.group != last_group:
                last_group = option.group
                lines.append(Line("  " + self.resolver.truncate(option.group.upper(), max(1, outer - 2)), self.style("text_muted", bold=True)))
                self._option_row_map.append(None)
            is_highlighted = index == self.highlighted
            marker = self.resolver.glyph("selected", ">") if is_highlighted else " "
            line = Line()
            style = self._option_style(index, is_highlighted, option)
            line.add("  " + marker + " ", self.style("accent", bold=True) if is_highlighted else style)
            prefix = self._option_prefix(index, option)
            if prefix:
                prefix += " "
            if option.icon:
                prefix += option.icon + " "
            label = option.label
            desc = (" — " + option.description) if option.description and outer >= 30 else ""
            text = prefix + label + desc
            room = max(1, outer - 4)
            if option.disabled:
                text += " (disabled)"
            line.add(self.resolver.truncate(text, room), style)
            self._option_row_map.append(index)
            lines.append(line)
        if start > 0 or end < total:
            hint = f"  {self.resolver.glyph('arrow_up', '^')} {start + 1}-{end} of {total} {self.resolver.glyph('arrow_down', 'v')}"
            lines.append(Line(hint, self.style("text_muted")))
            self._option_row_map.append(None)

    def _option_prefix(self, index: int, option: SelectOption) -> str:
        return ""

    def _option_style(self, index: int, highlighted: bool, option: SelectOption) -> str:
        if option.disabled:
            return self.style("text_subtle", dim=True)
        if highlighted:
            bg = "selection" if self.focused or self.open else "accent_soft"
            return self.style("text", bg=bg, bold=True)
        return self.style("text")

    def _render(self, width: int) -> List[Line]:
        outer = self._field_outer(width)
        lines: List[Line] = []
        if self.label:
            lines.append(Line(self.resolver.truncate(self.label, outer), self.style("text_muted", bold=True)))
        if self.state == "loading":
            lines.extend(self.loading_lines(outer))
            return lines
        self._render_field(outer, lines)
        if self.state == "error":
            lines.extend(self._footer_lines(width))
            return lines
        if self.open and self.state not in {"disabled"}:
            if not self.options:
                lines.append(Line("  " + self.resolver.glyph("empty", "o") + " " + self.resolver.truncate(self.empty_text or "No options", max(1, outer - 4)), self.style("text_muted")))
                self._option_row_start = len(lines) - 1
                self._option_row_map = []
            else:
                self._option_lines(outer, lines)
        elif self.state in {"empty"}:
            lines.append(Line("  " + self.resolver.glyph("empty", "o") + " " + self.resolver.truncate(self.empty_text or "No options", max(1, outer - 4)), self.style("text_muted")))
        lines.extend(self._footer_lines(width))
        return lines

    # -- interaction -------------------------------------------------------
    def _option_at_row(self, row: int) -> Optional[int]:
        offset = row - self._option_row_start
        if 0 <= offset < len(self._option_row_map):
            return self._option_row_map[offset]
        return None

    def _handle_click(self, row: int, col: int) -> bool:
        if self.disabled:
            return False
        if row == self._field_row:
            self.open = not self.open
            if self.open:
                self._clamp_highlight()
            return True
        if self.open:
            index = self._option_at_row(row)
            if index is not None:
                return self._choose(index)
        return False

    def _handle_hover(self, row: int, col: int) -> bool:
        if self.open:
            index = self._option_at_row(row)
            if index is not None and not self.options[index].disabled:
                self.highlighted = index
                return True
        return False

    def _choose(self, index: int) -> bool:
        raise NotImplementedError

    def _handle_key(self, key: str) -> bool:
        if self.disabled:
            return False
        if self.open:
            if key in {"down", "j"}:
                return self._move_highlight(1)
            if key in {"up", "k"}:
                return self._move_highlight(-1)
            if key == "home":
                self.highlighted = 0
                self._clamp_highlight()
                self._ensure_highlight_visible()
                return True
            if key == "end":
                self.highlighted = len(self.options) - 1
                self._clamp_highlight()
                self._ensure_highlight_visible()
                return True
            if key in {"enter", "space"}:
                return self._choose(self.highlighted)
            if key == "escape":
                self.open = False
                return True
            if key == "tab":
                self.open = False
                return True
            if self._typeahead(key):
                return True
            return False
        if key in {"down", "space", "enter"}:
            self._open_dropdown()
            return True
        if key == "up":
            self._open_dropdown(from_end=True)
            return True
        if key == "escape":
            return False
        if self._typeahead(key):
            return True
        return False

    def _open_dropdown(self, *, from_end: bool = False) -> None:
        self.open = True
        if from_end and self.options:
            indexes = self._selectable_indexes()
            if indexes:
                self.highlighted = indexes[-1]
        self._clamp_highlight()
        self._ensure_highlight_visible()

    def _default_activate(self) -> bool:
        self.open = not self.open
        if self.open:
            self._open_dropdown()
        return True


class Select(_DropdownBase):
    """Single-select dropdown.

    The field displays the current choice (or placeholder); opening the
    dropdown reveals options with a highlight marker, group headings, disabled
    states, and a visible scroll range.  Up/Down/Home/End navigate, Enter/Space
    choose, Esc closes, and printable keys perform prefix typeahead.
    """

    widget_name = "Select"

    def __init__(
        self,
        options: Optional[Iterable[Any]] = None,
        *,
        value: Any = None,
        selected: Optional[int] = None,
        on_change: Optional[Callable[..., Any]] = None,
        on_submit: Optional[Callable[..., Any]] = None,
        **kwargs: Any,
    ) -> None:
        kwargs.setdefault("placeholder", "Select…")
        super().__init__(options, on_change=on_change, on_submit=on_submit, **kwargs)
        self._selected_index: Optional[int] = None
        if selected is not None:
            self._selected_index = max(0, min(int(selected), max(0, len(self.options) - 1)))
        elif value is not None:
            self._selected_index = self._index_for_value(value)
        if self._selected_index is not None:
            self.highlighted = self._selected_index
        self._clamp_highlight()

    def _index_for_value(self, value: Any) -> Optional[int]:
        for index, option in enumerate(self.options):
            if option.value == value:
                return index
        return None

    @property
    def value(self) -> Any:
        if self._selected_index is None or not (0 <= self._selected_index < len(self.options)):
            return None
        return self.options[self._selected_index].value

    @value.setter
    def value(self, new_value: Any) -> None:
        index = self._index_for_value(new_value)
        if index is not None:
            self._selected_index = index
            self.highlighted = index
            self.refresh()

    @property
    def selected_option(self) -> Optional[SelectOption]:
        if self._selected_index is not None and 0 <= self._selected_index < len(self.options):
            return self.options[self._selected_index]
        return None

    def set_options(self, options: Iterable[Any], *, value: Any = None) -> "Select":
        current = value if value is not None else self.value
        self.options = normalize_options(options)
        self._selected_index = self._index_for_value(current) if current is not None else None
        if self._selected_index is not None:
            self.highlighted = self._selected_index
        self._clamp_highlight()
        self.refresh()
        return self

    def select_value(self, value: Any, *, emit: bool = True) -> bool:
        index = self._index_for_value(value)
        if index is None or self.options[index].disabled:
            return False
        return self._select_index(index, emit=emit)

    def select_index(self, index: int, *, emit: bool = True) -> bool:
        if index < 0 or index >= len(self.options) or self.options[index].disabled:
            return False
        return self._select_index(index, emit=emit)

    def _select_index(self, index: int, *, emit: bool = True) -> bool:
        changed = index != self._selected_index
        self._selected_index = index
        self.highlighted = index
        self.open = False
        self.error = None
        if emit:
            option = self.options[index]
            if self.on_change is not None:
                try:
                    self.on_change(option.value, option)
                except TypeError:
                    try:
                        self.on_change(option.value)
                    except TypeError:
                        self.on_change()
            self._emit_change(option.value, option)
        self.refresh()
        return changed

    def _choose(self, index: int) -> bool:
        if index < 0 or index >= len(self.options) or self.options[index].disabled:
            return False
        self._select_index(index)
        option = self.options[index]
        self._emit_submit(option.value, option)
        return True

    def set_data(self, value: Any) -> None:
        if isinstance(value, Mapping) and ("value" in value or "selected" in value):
            value = value.get("value", value.get("selected"))
        if value is None:
            self._selected_index = None
        else:
            self.select_value(value, emit=False)
        self.refresh()

    def _value_text(self) -> str:
        option = self.selected_option
        if option is None:
            return ""
        return (option.icon + " " if option.icon else "") + option.label

    def _value_style(self) -> str:
        return self.style("text", bold=self.focused or self.open)

    def describe(self) -> str:
        option = self.selected_option
        label = self.label or self.accessible_label
        current = option.label if option is not None else "none selected"
        if self.error:
            return f"{label}: {self.state}, {current}, error: {self.error}"
        return f"{label}: {self.state}, {current}"


SelectWidget = Select

__all__ = ["Select", "SelectOption", "SelectWidget", "normalize_options"]
