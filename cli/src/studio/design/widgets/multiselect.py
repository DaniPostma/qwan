"""MultiSelect: checkbox dropdown with multiple values and typeahead."""

from __future__ import annotations

from typing import Any, Callable, Iterable, List, Mapping, Optional, Sequence

from .base import Line
from .select import SelectOption, _DropdownBase, normalize_options
from .theme import display_width


class MultiSelect(_DropdownBase):
    """Multiple-choice dropdown.

    The closed field summarises selected labels (or a count plus first labels)
    and the open dropdown shows ``[x]`` / ``[ ]`` checkboxes with a highlight
    cursor.  Space toggles the highlighted option without closing; Enter
    confirms and closes; Esc cancels.  ``min_selected`` / ``max_selected``
    enforce validation on confirm and on change.
    """

    widget_name = "MultiSelect"

    def __init__(
        self,
        options: Optional[Iterable[Any]] = None,
        *,
        values: Optional[Iterable[Any]] = None,
        selected: Optional[Iterable[int]] = None,
        min_selected: int = 0,
        max_selected: Optional[int] = None,
        on_change: Optional[Callable[..., Any]] = None,
        on_submit: Optional[Callable[..., Any]] = None,
        **kwargs: Any,
    ) -> None:
        kwargs.setdefault("placeholder", "Select…")
        super().__init__(options, on_change=on_change, on_submit=on_submit, **kwargs)
        self.min_selected = max(0, int(min_selected))
        self.max_selected = int(max_selected) if max_selected is not None else None
        self._selected_indexes: List[int] = []
        if selected is not None:
            for idx in selected:
                if 0 <= int(idx) < len(self.options) and not self.options[int(idx)].disabled:
                    self._selected_indexes.append(int(idx))
        if values is not None:
            for value in values:
                idx = self._index_for_value(value)
                if idx is not None and not self.options[idx].disabled and idx not in self._selected_indexes:
                    self._selected_indexes.append(idx)
        self._selected_indexes = sorted(set(self._selected_indexes))
        if self._selected_indexes:
            self.highlighted = self._selected_indexes[0]
        self._clamp_highlight()

    # -- value API ---------------------------------------------------------
    def _index_for_value(self, value: Any) -> Optional[int]:
        for index, option in enumerate(self.options):
            if option.value == value:
                return index
        return None

    @property
    def values(self) -> List[Any]:
        return [self.options[index].value for index in self._selected_indexes if 0 <= index < len(self.options)]

    @property
    def selected_indexes(self) -> List[int]:
        return list(self._selected_indexes)

    @property
    def selected_options(self) -> List[SelectOption]:
        return [self.options[index] for index in self._selected_indexes if 0 <= index < len(self.options)]

    def is_selected(self, index: int) -> bool:
        return index in self._selected_indexes

    def set_values(self, values: Iterable[Any], *, emit: bool = False) -> "MultiSelect":
        indexes: List[int] = []
        for value in values or []:
            index = self._index_for_value(value)
            if index is not None and not self.options[index].disabled and index not in indexes:
                indexes.append(index)
        self._selected_indexes = sorted(indexes)
        self._validate_selection(emit_error=False)
        if emit:
            self._emit_change(self.values, self.selected_options)
            if self.on_change is not None:
                try:
                    self.on_change(self.values, self.selected_options)
                except TypeError:
                    try:
                        self.on_change(self.values)
                    except TypeError:
                        self.on_change()
        self.refresh()
        return self

    def set_options(self, options: Iterable[Any], *, values: Optional[Iterable[Any]] = None) -> "MultiSelect":
        keep = list(values) if values is not None else self.values
        self.options = normalize_options(options)
        self._selected_indexes = []
        for value in keep:
            index = self._index_for_value(value)
            if index is not None and not self.options[index].disabled:
                self._selected_indexes.append(index)
        self._selected_indexes = sorted(set(self._selected_indexes))
        self._clamp_highlight()
        self._validate_selection(emit_error=False)
        self.refresh()
        return self

    def set_data(self, value: Any) -> None:
        if isinstance(value, Mapping):
            if "selected" in value or "values" in value:
                self.set_values(value.get("selected", value.get("values", [])))
            elif "options" in value:
                self.set_options(value["options"], values=value.get("values"))
            return
        if value is None:
            self.set_values([])
            return
        if isinstance(value, (list, tuple, set)):
            self.set_values(value)
        else:
            self.set_values([value])

    def _validate_selection(self, *, emit_error: bool = True) -> bool:
        count = len(self._selected_indexes)
        if count < self.min_selected:
            message = f"Select at least {self.min_selected} option{'s' if self.min_selected != 1 else ''}"
            if emit_error:
                self.set_error(message)
            return False
        if self.max_selected is not None and count > self.max_selected:
            message = f"Select at most {self.max_selected} option{'s' if self.max_selected != 1 else ''}"
            if emit_error:
                self.set_error(message)
            return False
        if self.error:
            self.error = None
        return True

    def toggle_index(self, index: int, *, emit: bool = True) -> bool:
        if index < 0 or index >= len(self.options) or self.options[index].disabled:
            return False
        if index in self._selected_indexes:
            self._selected_indexes.remove(index)
            changed = True
        else:
            if self.max_selected is not None and len(self._selected_indexes) >= self.max_selected:
                if emit:
                    self.set_error(f"Select at most {self.max_selected} option{'s' if self.max_selected != 1 else ''}")
                return False
            self._selected_indexes.append(index)
            self._selected_indexes.sort()
            changed = True
        self._validate_selection(emit_error=False)
        if emit and changed:
            if self.on_change is not None:
                try:
                    self.on_change(self.values, self.selected_options)
                except TypeError:
                    try:
                        self.on_change(self.values)
                    except TypeError:
                        self.on_change()
            self._emit_change(self.values, self.selected_options)
        self.refresh()
        return changed

    def toggle_value(self, value: Any, *, emit: bool = True) -> bool:
        index = self._index_for_value(value)
        if index is None:
            return False
        return self.toggle_index(index, emit=emit)

    def clear(self, *, emit: bool = True) -> "MultiSelect":
        self._selected_indexes = []
        self._validate_selection(emit_error=False)
        if emit:
            self._emit_change(self.values, self.selected_options)
        self.refresh()
        return self

    # -- rendering ---------------------------------------------------------
    def _option_prefix(self, index: int, option: SelectOption) -> str:
        checked = index in self._selected_indexes
        if self.resolver.ascii_glyphs:
            return "[x]" if checked else "[ ]"
        return "[✓]" if checked else "[ ]"

    def _option_style(self, index: int, highlighted: bool, option: SelectOption) -> str:
        if option.disabled:
            return self.style("text_subtle", dim=True)
        if highlighted:
            bg = "selection" if self.focused or self.open else "accent_soft"
            return self.style("text", bg=bg, bold=True)
        if index in self._selected_indexes:
            return self.style("accent", bold=True)
        return self.style("text")

    def _value_text(self) -> str:
        selected = self.selected_options
        if not selected:
            return ""
        if len(selected) == 1:
            option = selected[0]
            return (option.icon + " " if option.icon else "") + option.label
        labels = ", ".join(option.label for option in selected[:2])
        if len(selected) == 2:
            return labels
        return f"{len(selected)} selected: {labels}"

    def _value_style(self) -> str:
        if not self._selected_indexes:
            return self.style("text_muted")
        return self.style("text", bold=self.focused or self.open)

    def _footer_lines(self, width: int) -> List[Line]:
        lines = super()._footer_lines(width)
        if not lines and self.open:
            hint = f"{self.resolver.glyph('arrow_up', '^')}{self.resolver.glyph('arrow_down', 'v')} move  space toggle  enter confirm  esc cancel"
            lines.append(Line(self.resolver.truncate(hint, width), self.style("text_muted")))
        return lines

    # -- interaction -------------------------------------------------------
    def _choose(self, index: int) -> bool:
        # Used by base class enter handling when open.
        return self.toggle_index(index)

    def _confirm(self) -> bool:
        if not self._validate_selection(emit_error=True):
            return False
        self.open = False
        self._emit_submit(self.values, self.selected_options)
        if self.on_submit is not None:
            # Base submit callback is invoked via _emit_submit; support an
            # optional legacy signature by calling only when not already used.
            pass
        self.refresh()
        return True

    def _open_dropdown(self, *, from_end: bool = False) -> None:
        super()._open_dropdown(from_end=from_end)
        if self._selected_indexes:
            indexes = [i for i in self._selected_indexes if not self.options[i].disabled]
            if indexes:
                self.highlighted = indexes[-1] if from_end else indexes[0]
        self._clamp_highlight()
        self._ensure_highlight_visible()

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
            if key == "space":
                return self.toggle_index(self.highlighted)
            if key == "enter":
                return self._confirm()
            if key in {"escape", "tab"}:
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
        if self._typeahead(key):
            return True
        return False

    def _handle_click(self, row: int, col: int) -> bool:
        if self.disabled:
            return False
        if row == self._field_row:
            self.open = not self.open
            if self.open:
                self._open_dropdown()
            return True
        if self.open:
            index = self._option_at_row(row)
            if index is not None:
                return self.toggle_index(index)
        return False

    def describe(self) -> str:
        label = self.label or self.accessible_label
        selected = self.selected_options
        if not selected:
            current = "none selected"
        else:
            current = f"{len(selected)} selected: " + ", ".join(option.label for option in selected[:3])
            if len(selected) > 3:
                current += f" (+{len(selected) - 3})"
        if self.error:
            return f"{label}: {self.state}, {current}, error: {self.error}"
        return f"{label}: {self.state}, {current}"


MultiSelectWidget = MultiSelect

__all__ = ["MultiSelect", "MultiSelectOption", "MultiSelectWidget", "SelectOption", "normalize_options"]

# Convenience alias for users who expect an option type specific to multi.
MultiSelectOption = SelectOption
