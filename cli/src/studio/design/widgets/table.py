"""Table: theme-aware data table with selection, sorting, and live rows."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .base import Line, Widget
from .theme import display_width


@dataclass
class Column:
    """Column descriptor for :class:`Table`."""

    key: Optional[str] = None
    label: str = ""
    width: Optional[int] = None
    align: str = "auto"
    priority: int = 1
    formatter: Optional[Callable[[Any], str]] = None
    sortable: bool = True

    def __post_init__(self) -> None:
        if self.key is None:
            self.key = self.label
        if not self.label:
            self.label = str(self.key or "")
        self.align = str(self.align or "auto").lower()
        if self.align not in {"auto", "left", "right", "center"}:
            self.align = "auto"


def normalize_columns(columns: Optional[Iterable[Any]], rows: Optional[Sequence[Any]] = None) -> List[Column]:
    result: List[Column] = []
    if columns:
        for index, column in enumerate(columns):
            if isinstance(column, Column):
                result.append(column)
            elif isinstance(column, str):
                result.append(Column(key=column, label=column))
            elif isinstance(column, Mapping):
                data = dict(column)
                key = data.pop("key", data.get("label", data.get("name", f"col{index}")))
                label = data.pop("label", data.get("title", key))
                result.append(Column(key=str(key), label=str(label), **{k: v for k, v in data.items() if k in {"width", "align", "priority", "formatter", "sortable"}}))
            elif isinstance(column, (tuple, list)) and column:
                key = str(column[0])
                label = str(column[1]) if len(column) > 1 else key
                result.append(Column(key=key, label=label))
            else:
                key = getattr(column, "key", getattr(column, "label", str(column)))
                label = getattr(column, "label", getattr(column, "title", str(key)))
                result.append(Column(key=str(key), label=str(label)))
    if not result and rows:
        first = rows[0]
        if isinstance(first, Mapping):
            result = [Column(key=str(key), label=str(key)) for key in first.keys()]
        elif isinstance(first, (tuple, list)):
            result = [Column(key=str(i), label=f"Column {i + 1}") for i in range(len(first))]
    return result


def _row_value(row: Any, key: Any, index: int) -> Any:
    if isinstance(row, Mapping):
        if key in row:
            return row[key]
        # Case-insensitive fallback helps JSON sources.
        for existing, value in row.items():
            if str(existing).lower() == str(key).lower():
                return value
        return ""
    if isinstance(row, (tuple, list)):
        try:
            return row[int(key)]
        except Exception:
            return row[index] if index < len(row) else ""
    return getattr(row, str(key), "")


class Table(Widget):
    """Selectable data table.

    States: default, hover (row under pointer), focus (selection marker ring),
    active (Enter/selection), disabled, loading, error, empty.  Numeric cells
    are right-aligned when the column alignment is ``auto``.  Narrow widths
    drop low-priority columns and append a compact hidden-column hint.
    """

    widget_name = "Table"
    focusable = True

    def __init__(
        self,
        columns: Optional[Iterable[Any]] = None,
        rows: Optional[Iterable[Any]] = None,
        *,
        columns_hint: Optional[Iterable[Any]] = None,
        selected: int = 0,
        max_rows: Optional[int] = None,
        show_header: bool = True,
        show_index: bool = False,
        sort_key: Optional[str] = None,
        sort_desc: bool = False,
        on_select: Optional[Callable[..., Any]] = None,
        on_activate: Optional[Callable[..., Any]] = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(on_submit=on_activate, **kwargs)
        self.columns: List[Column] = normalize_columns(columns if columns is not None else columns_hint, rows=list(rows) if rows is not None else None)
        self.rows: List[Any] = list(rows) if rows is not None else []
        self.selected = max(0, int(selected))
        self.max_rows = max_rows
        self.show_header = bool(show_header)
        self.show_index = bool(show_index)
        self.sort_key = sort_key
        self.sort_desc = bool(sort_desc)
        self.on_select = on_select
        self.on_activate = on_activate
        self.hover_row: Optional[int] = None
        self.scroll_offset = 0
        self._row_start = 1 if self.show_header else 0
        self._visible_count = 0
        self._row_indexes: List[int] = []
        if self.sort_key is not None:
            self._apply_sort()

    # -- data API ----------------------------------------------------------
    def set_rows(self, rows: Iterable[Any], *, columns: Optional[Iterable[Any]] = None) -> "Table":
        self.rows = list(rows)
        if columns is not None:
            self.columns = normalize_columns(columns, self.rows)
        elif not self.columns:
            self.columns = normalize_columns(None, self.rows)
        self.selected = min(self.selected, max(0, len(self.rows) - 1))
        if self.sort_key is not None:
            self._apply_sort()
        self._clamp_scroll()
        self.refresh()
        return self

    def set_columns(self, columns: Iterable[Any]) -> "Table":
        self.columns = normalize_columns(columns, self.rows)
        self.refresh()
        return self

    def set_data(self, value: Any) -> None:
        if isinstance(value, Mapping):
            if "rows" in value:
                if "columns" in value:
                    self.columns = normalize_columns(value["columns"], list(value["rows"]))
                self.rows = list(value["rows"])
            else:
                self.rows = [value]
        elif isinstance(value, tuple) and len(value) == 2 and isinstance(value[1], (list, tuple)):
            self.columns = normalize_columns(value[0], list(value[1]))
            self.rows = list(value[1])
        elif isinstance(value, (list, tuple)):
            self.rows = list(value)
            if not self.columns:
                self.columns = normalize_columns(None, self.rows)
        else:
            self.rows = []
        self.selected = min(self.selected, max(0, len(self.rows) - 1))
        if self.sort_key is not None:
            self._apply_sort()
        self._clamp_scroll()
        self.refresh()

    def sort_by(self, key: Optional[str], descending: Optional[bool] = None) -> "Table":
        if key is None:
            self.sort_key = None
            self._apply_sort()
            self.refresh()
            return self
        if descending is None:
            descending = not self.sort_desc if self.sort_key == key else False
        self.sort_key = key
        self.sort_desc = bool(descending)
        self._apply_sort()
        self.refresh()
        return self

    def _apply_sort(self) -> None:
        if not self.sort_key:
            return
        keys = [c.key for c in self.columns]
        if self.sort_key not in keys:
            return
        column_index = keys.index(self.sort_key)
        column = self.columns[column_index]

        def sort_value(row: Any) -> Any:
            raw = _row_value(row, self.sort_key, column_index)
            if isinstance(raw, (int, float)):
                return (0, float(raw), "")
            return (1, 0.0, str(raw).lower())

        try:
            self.rows.sort(key=sort_value, reverse=self.sort_desc)
        except Exception:
            pass

    # -- sizing ------------------------------------------------------------
    def _format_cell(self, row: Any, column: Column, index: int) -> str:
        raw = _row_value(row, column.key, index)
        if column.formatter is not None:
            try:
                value = column.formatter(raw)
            except Exception:
                value = str(raw)
        else:
            value = "" if raw is None else str(raw)
        return value.replace("\n", " ")

    def _column_align(self, column: Column, rows: Sequence[Any], index: int) -> str:
        if column.align != "auto":
            return column.align
        sample = rows[:5] if rows else []
        values = [_row_value(row, column.key, index) for row in sample]
        if values and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in values):
            return "right"
        return "left"

    def _natural_widths(self, rows: Sequence[Any], columns: Sequence[Column], indexes: Sequence[int]) -> List[int]:
        widths: List[int] = []
        for col in columns:
            idx = indexes[len(widths)]
            if col.width is not None:
                widths.append(max(1, int(col.width)))
                continue
            natural = display_width(col.label.upper())
            for row in rows[:40]:
                natural = max(natural, display_width(self._format_cell(row, col, idx)))
            widths.append(min(max(natural, 3), 32))
        return widths

    def _layout(self, width: int) -> Tuple[List[int], List[int], List[Column], int]:
        columns = list(self.columns)
        indexes = list(range(len(columns)))
        if not columns:
            return [], [], [], 0
        header_prefix = 2 if self.show_header else 0
        available = max(1, width - header_prefix)
        # Ensure enough room for at least one column.
        hidden = 0
        while len(columns) > 1:
            minimum_total = sum(3 for _ in columns)
            if minimum_total <= available:
                break
            drop_index = min(range(len(columns)), key=lambda i: (columns[i].priority, -i))
            columns.pop(drop_index)
            indexes.pop(drop_index)
            hidden += 1
        if not columns:
            return [], [], [], 0
        desired = self._natural_widths(self.rows, columns, indexes)
        mins = [min(d, 3) for d in desired]
        visible = list(columns)
        vis_indexes = list(indexes)
        while len(visible) > 1 and sum(mins) > available:
            drop_index = min(range(len(visible)), key=lambda i: (visible[i].priority, -i))
            visible.pop(drop_index)
            vis_indexes.pop(drop_index)
            desired.pop(drop_index)
            mins.pop(drop_index)
            hidden += 1
        if not visible:
            return [], [], [], hidden
        total_min = sum(mins)
        if total_min >= available:
            widths = mins
            # Trim to exact available width.
            excess = sum(widths) - available
            i = len(widths) - 1
            while excess > 0 and i >= 0:
                take = min(excess, max(0, widths[i] - 1))
                widths[i] -= take
                excess -= take
                i -= 1
        else:
            widths = list(mins)
            remaining = available - total_min
            # Distribute toward natural widths first.
            for _ in range(3):
                capacities = [max(0, desired[i] - widths[i]) for i in range(len(widths))]
                cap_total = sum(capacities)
                if remaining <= 0 or cap_total <= 0:
                    break
                for i in range(len(widths)):
                    if remaining <= 0:
                        break
                    share = remaining if i == len(widths) - 1 else int(round(remaining * capacities[i] / cap_total))
                    give = min(capacities[i], remaining, share)
                    widths[i] += give
                    remaining -= give
            if remaining > 0:
                widths[-1] += remaining
        if sum(widths) > available:
            excess = sum(widths) - available
            for i in range(len(widths) - 1, -1, -1):
                if excess <= 0:
                    break
                take = min(excess, max(0, widths[i] - 1))
                widths[i] -= take
                excess -= take
        return widths, vis_indexes, visible, hidden

    def _visible_window(self) -> Tuple[int, int]:
        total = len(self.rows)
        if self.max_rows is None or self.max_rows <= 0:
            return 0, total
        limit = int(self.max_rows)
        if total <= limit:
            return 0, total
        start = min(self.scroll_offset, max(0, total - limit))
        start = max(0, start)
        return start, min(total, start + limit)

    def _clamp_scroll(self) -> None:
        total = len(self.rows)
        if self.max_rows is None or total <= self.max_rows:
            self.scroll_offset = 0
            return
        if self.selected < self.scroll_offset:
            self.scroll_offset = self.selected
        elif self.selected >= self.scroll_offset + self.max_rows:
            self.scroll_offset = self.selected - self.max_rows + 1
        self.scroll_offset = max(0, min(self.scroll_offset, total - self.max_rows))

    # -- rendering ---------------------------------------------------------
    def _row_style(self, index: int, selected: bool, hovered: bool) -> str:
        state = self.state
        if state == "disabled":
            return self.style("text_subtle", dim=True)
        if selected:
            bg = "selection" if state == "focus" else "accent_soft"
            return self.style("accent", bg=bg, bold=state == "focus")
        if hovered or index == self.hover_row:
            return self.style("text", bg="hover")
        return self.style("text")

    def _render_row(self, row: Any, index: int, widths: Sequence[int], columns: Sequence[Column], indexes: Sequence[int], selected: bool, hovered: bool) -> Line:
        style = self._row_style(index, selected, hovered)
        marker = self.resolver.glyph("selected", ">") if selected else " "
        line = Line()
        line.add(f"{marker} ", self.style("accent", bold=True) if selected else style)
        for col_pos, column in enumerate(columns):
            col_idx = indexes[col_pos]
            value = self._format_cell(row, column, col_idx)
            width = widths[col_pos]
            align = self._column_align(column, [row], col_idx)
            text = self.resolver.truncate(value, width)
            text = self.resolver.pad(text, width, align=align)
            if col_pos:
                line.add(" ", style)
            line.add(text, style)
        return line

    def _render(self, width: int) -> List[Line]:
        if self.state in {"loading", "error"}:
            return self.loading_lines(width) if self.state == "loading" else self.error_lines(width)
        if not self.rows or not self.columns:
            return self.empty_lines(width)
        widths, indexes, columns, hidden = self._layout(width)
        if not columns:
            return self.empty_lines(width)
        lines: List[Line] = []
        header_style = self.style("text_muted", bold=True)
        if self.show_header:
            header = Line()
            header.add("  ", header_style)
            for pos, column in enumerate(columns):
                if pos:
                    header.add(" ", header_style)
                label = column.label.upper()
                if self.sort_key == column.key:
                    label += " " + (self.resolver.glyph("arrow_down", "v") if self.sort_desc else self.resolver.glyph("arrow_up", "^"))
                align = "right" if column.align == "right" else "left"
                header.add(self.resolver.pad(self.resolver.truncate(label, widths[pos]), widths[pos], align=align), header_style)
            if hidden:
                hint = f" +{hidden}"
                if header.width + display_width(hint) <= width:
                    header.add(hint, self.style("text_subtle"))
            lines.append(header)
            rule_style = self.style("border_subtle")
            lines.append(Line(self.resolver.glyph("light_rule", "-") * min(width, max(1, header.width)), rule_style))
        start, end = self._visible_window()
        self._row_start = len(lines)
        self._row_indexes = []
        selected_clamped = max(0, min(self.selected, len(self.rows) - 1))
        for offset, row_index in enumerate(range(start, end)):
            row = self.rows[row_index]
            is_selected = row_index == selected_clamped
            displayed_index = row_index
            line = self._render_row(row, displayed_index, widths, columns, indexes, is_selected, row_index == self.hover_row)
            lines.append(line)
            self._row_indexes.append(row_index)
        self._visible_count = len(self._row_indexes)
        if hidden:
            lines.append(Line(self.resolver.truncate(f"{self.resolver.glyph('ellipsis', '...')} {hidden} more column(s) hidden", width), self.style("text_subtle")))
        if self.max_rows is not None and len(self.rows) > self.max_rows:
            footer = Line()
            shown = f"{start + 1}-{end} of {len(self.rows)}"
            footer.add(shown, self.style("text_muted"))
            if self.state == "focus":
                footer.add("  " + self.resolver.glyph("arrow_up", "^") + self.resolver.glyph("arrow_down", "v") + " move", self.style("text_subtle"))
            lines.append(footer)
        return lines

    # -- interaction -------------------------------------------------------
    def _select(self, index: int, *, activate: bool = False) -> bool:
        if not self.rows:
            return False
        new_index = max(0, min(int(index), len(self.rows) - 1))
        changed = new_index != self.selected
        self.selected = new_index
        self._clamp_scroll()
        if changed and self.on_select is not None:
            row = self.rows[self.selected]
            try:
                self.on_select(self.selected, row)
            except TypeError:
                try:
                    self.on_select(row)
                except TypeError:
                    self.on_select(self)
        if activate:
            row = self.rows[self.selected]
            if self.on_activate is not None:
                try:
                    self.on_activate(self.selected, row)
                except TypeError:
                    try:
                        self.on_activate(row)
                    except TypeError:
                        self.on_activate(self)
            self._emit_submit(self.selected, row)
        self.refresh()
        return changed or activate

    def _page_size(self) -> int:
        if self.max_rows is not None and self.max_rows > 0:
            return max(1, int(self.max_rows))
        return max(1, min(10, len(self.rows)))

    def _handle_key(self, key: str) -> bool:
        if not self.rows:
            return False
        if key in {"down", "j"}:
            return self._select(self.selected + 1)
        if key in {"up", "k"}:
            return self._select(self.selected - 1)
        if key == "home":
            return self._select(0)
        if key == "end":
            return self._select(len(self.rows) - 1)
        if key == "pagedown":
            return self._select(self.selected + self._page_size())
        if key == "pageup":
            return self._select(self.selected - self._page_size())
        if key in {"enter"}:
            return self._select(self.selected, activate=True)
        if key in {"space", " "}:
            return self._select(self.selected)
        if key == "s" and self.columns:
            keys = [c.key for c in self.columns]
            try:
                idx = keys.index(self.sort_key) if self.sort_key in keys else -1
            except Exception:
                idx = -1
            next_idx = (idx + 1) % len(keys)
            self.sort_by(keys[next_idx], False)
            return True
        return super()._handle_key(key)

    def _handle_click(self, row: int, col: int) -> bool:
        data_row = row - self._row_start
        if 0 <= data_row < len(self._row_indexes):
            self._select(self._row_indexes[data_row], activate=True)
            return True
        return False

    def _handle_hover(self, row: int, col: int) -> bool:
        data_row = row - self._row_start
        if 0 <= data_row < len(self._row_indexes):
            self.hover_row = self._row_indexes[data_row]
        else:
            self.hover_row = None
        return True

    def selected_row(self) -> Any:
        if not self.rows:
            return None
        return self.rows[max(0, min(self.selected, len(self.rows) - 1))]

    def describe(self) -> str:
        if not self.rows:
            return f"{self.accessible_label}: {self.state}, no rows"
        row = self.rows[max(0, min(self.selected, len(self.rows) - 1))]
        summary = ", ".join(
            f"{column.label} {self._format_cell(row, column, idx)}"
            for idx, column in enumerate(self.columns[:4])
        )
        return f"{self.accessible_label}: {self.state}, row {self.selected + 1} of {len(self.rows)}: {summary}"


TableWidget = Table

__all__ = ["Column", "Table", "TableWidget", "normalize_columns"]
