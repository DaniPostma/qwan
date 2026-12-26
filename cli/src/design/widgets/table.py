"""Data table: sortable, selectable, filterable (Rich + Textual)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

from rich.console import Console, ConsoleOptions, Group, RenderableType
from rich.text import Text
from textual import events
from textual.message import Message

from .base import AnimatedWidget
from .box import Box
from .theme import (
    box_chars,
    fit,
    glyph,
    spinner_spec,
    text_width,
    token,
    truncate,
)

CURSOR_WIDTH = 3
ROW_NUM_WIDTH = 4
COL_SEP = " │ "
COL_SEP_WIDTH = 3


@dataclass
class Column:
    """Column definition for :class:`TableModel` / :class:`Table`."""

    key: str
    label: Optional[str] = None
    align: str = "left"
    width: Optional[int] = None
    sortable: bool = True
    formatter: Optional[Callable[[Any], str]] = None

    def __post_init__(self) -> None:
        self.key = str(self.key)
        if self.label is None:
            self.label = self.key
        else:
            self.label = str(self.label)
        if self.align not in ("left", "center", "right"):
            self.align = "left"
        if self.width is not None:
            self.width = max(1, int(self.width))

    @property
    def max_width(self) -> Optional[int]:
        return self.width


def normalize_columns(columns: Iterable[Any]) -> List[Column]:
    """Normalize column specs (str, tuple, mapping, Column) into Columns."""
    if isinstance(columns, Mapping):
        items: Iterable[Any] = [Column(str(k), str(v) if isinstance(v, str) else None) for k, v in columns.items()]
    else:
        items = columns
    result: List[Column] = []
    seen: Set[str] = set()
    for spec in items:
        if isinstance(spec, Column):
            col = spec
        elif isinstance(spec, str):
            col = Column(spec)
        elif isinstance(spec, Mapping):
            col = Column(**spec)
        elif isinstance(spec, (tuple, list)):
            if not spec:
                continue
            if len(spec) == 1:
                col = Column(str(spec[0]))
            elif len(spec) == 2:
                col = Column(str(spec[0]), str(spec[1]))
            elif len(spec) == 3:
                col = Column(str(spec[0]), str(spec[1]), str(spec[2]))
            else:
                col = Column(str(spec[0]), str(spec[1]), str(spec[2]), int(spec[3]))
        else:
            raise TypeError(f"Unsupported column specification: {spec!r}")
        if col.key in seen:
            raise ValueError(f"Duplicate column key: {col.key!r}")
        seen.add(col.key)
        result.append(col)
    if not result:
        raise ValueError("At least one column is required")
    return result


def _normalize_rows(rows: Optional[Iterable[Any]]) -> List[Any]:
    if rows is None:
        return []
    if isinstance(rows, Mapping):
        # A single mapping row is a common convenience; a mapping of mappings
        # is treated as the sequence of its values.
        values = list(rows.values())
        if values and all(isinstance(v, Mapping) for v in values):
            return values
        return [dict(rows)]
    return list(rows)


class TableModel:
    """Headless table state: filtering, sorting, cursor and selection.

    Rows may be mappings, objects with matching attributes, or sequences
    positionally matching the columns.  Row keys default to the original
    zero-based row index; pass ``row_key`` (column name or callable) for
    stable keys across re-sorts.
    """

    def __init__(
        self,
        columns: Iterable[Any],
        rows: Optional[Iterable[Any]] = None,
        *,
        row_key: Optional[Any] = None,
        filter_text: str = "",
        sort_column: Optional[str] = None,
        sort_reverse: bool = False,
    ) -> None:
        self.columns: List[Column] = normalize_columns(columns)
        self._column_index: Dict[str, int] = {c.key: i for i, c in enumerate(self.columns)}
        self.row_key = row_key
        self.filter_text: str = filter_text or ""
        self.sort_column: Optional[str] = sort_column if sort_column in self._column_index else None
        self.sort_reverse: bool = bool(sort_reverse)
        self.selected_keys: Set[Any] = set()
        self.cursor_index: int = 0
        self._entries: List[Tuple[Any, Any, int]] = []
        self._view: List[Tuple[Any, Any, int]] = []
        self.set_rows(rows, keep_selection=False)

    # -- row helpers -------------------------------------------------------
    def _make_key(self, row: Any, ordinal: int) -> Any:
        row_key = self.row_key
        key: Any
        if callable(row_key):
            try:
                key = row_key(row)
            except Exception:
                key = ordinal
        elif isinstance(row_key, str):
            if isinstance(row, Mapping):
                key = row.get(row_key, ordinal)
            else:
                key = getattr(row, row_key, ordinal)
        elif row_key is not None:
            key = row_key(row, ordinal) if callable(row_key) else ordinal
        else:
            key = ordinal
        try:
            hash(key)
        except TypeError:
            key = repr(key)
        return key

    def cell_raw(self, row: Any, column: Column) -> Any:
        """Return the raw cell value for ``row`` / ``column``."""
        if isinstance(row, Mapping):
            if column.key in row:
                return row[column.key]
            if column.label is not None and column.label in row:
                return row[column.label]
            return None
        if isinstance(row, (list, tuple)):
            index = self._column_index.get(column.key, 0)
            return row[index] if index < len(row) else None
        if hasattr(row, column.key):
            return getattr(row, column.key)
        return None

    def cell_text(self, row: Any, column: Column) -> str:
        """Return the display string for ``row`` / ``column``."""
        raw = self.cell_raw(row, column)
        if column.formatter is not None:
            try:
                formatted = column.formatter(raw)
            except Exception:
                formatted = raw
            if isinstance(formatted, Text):
                return formatted.plain
            return "" if formatted is None else str(formatted)
        if raw is None:
            return ""
        if isinstance(raw, Text):
            return raw.plain
        return str(raw)

    @staticmethod
    def _sort_value(raw: Any) -> Tuple[int, Any]:
        if raw is None:
            return (2, "")
        if isinstance(raw, bool):
            return (1, str(raw).casefold())
        if isinstance(raw, (int, float)):
            return (0, float(raw))
        return (1, str(raw).casefold())

    def _sort_key(self, row: Any, column: Column) -> Tuple[int, Any]:
        return self._sort_value(self.cell_raw(row, column))

    # -- rebuilding --------------------------------------------------------
    def _rebuild(self, preferred_key: Optional[Any] = None) -> None:
        entries = list(self._entries)
        query = self.filter_text.casefold()
        if query:
            filtered: List[Tuple[Any, Any, int]] = []
            for entry in entries:
                _key, row, _ordinal = entry
                haystack = "\n".join(self.cell_text(row, col) for col in self.columns).casefold()
                if query in haystack:
                    filtered.append(entry)
            entries = filtered
        if self.sort_column is not None and self.sort_column in self._column_index:
            column = self.columns[self._column_index[self.sort_column]]
            try:
                entries = sorted(
                    entries,
                    key=lambda e: self._sort_key(e[1], column),
                    reverse=self.sort_reverse,
                )
            except Exception:
                pass
        self._view = entries
        if not entries:
            self.cursor_index = -1
            return
        if preferred_key is not None:
            found = next((i for i, (k, _r, _o) in enumerate(entries) if k == preferred_key), -1)
            if found >= 0:
                self.cursor_index = found
            else:
                self.cursor_index = min(max(self.cursor_index, 0), len(entries) - 1)
                if self.cursor_index < 0:
                    self.cursor_index = 0
        else:
            self.cursor_index = min(max(self.cursor_index, 0), len(entries) - 1)

    # -- rows --------------------------------------------------------------
    @property
    def rows(self) -> List[Any]:
        return [row for _key, row, _ordinal in self._entries]

    @property
    def total_count(self) -> int:
        return len(self._entries)

    @property
    def visible_count(self) -> int:
        return len(self._view)

    @property
    def view(self) -> List[Tuple[Any, Any, int]]:
        return self._view

    def set_rows(
        self,
        rows: Optional[Iterable[Any]],
        *,
        keep_selection: bool = True,
        keep_cursor: bool = True,
    ) -> None:
        current = self.cursor_entry()
        preferred = current[0] if (keep_cursor and current is not None) else None
        raw_rows = _normalize_rows(rows)
        self._entries = []
        for ordinal, row in enumerate(raw_rows):
            self._entries.append((self._make_key(row, ordinal), row, ordinal))
        if keep_selection:
            present = {key for key, _row, _ordinal in self._entries}
            self.selected_keys.intersection_update(present)
        else:
            self.selected_keys.clear()
        if not keep_cursor:
            preferred = None
            self.cursor_index = 0
        self._rebuild(preferred_key=preferred)

    def set_columns(self, columns: Iterable[Any]) -> None:
        self.columns = normalize_columns(columns)
        self._column_index = {c.key: i for i, c in enumerate(self.columns)}
        if self.sort_column not in self._column_index:
            self.sort_column = None
            self.sort_reverse = False
        self._rebuild(preferred_key=self.cursor_key)

    # -- filtering / sorting ----------------------------------------------
    def set_filter(self, text: str) -> None:
        self.filter_text = "" if text is None else str(text)
        current = self.cursor_entry()
        preferred = current[0] if current is not None else None
        self._rebuild(preferred_key=preferred)

    def set_sort(self, column_key: Optional[str], reverse: bool = False) -> None:
        if column_key is not None and column_key not in self._column_index:
            raise KeyError(f"Unknown column: {column_key!r}")
        current = self.cursor_entry()
        preferred = current[0] if current is not None else None
        self.sort_column = column_key
        self.sort_reverse = bool(reverse) if column_key is not None else False
        self._rebuild(preferred_key=preferred)

    def toggle_sort(self, column_key: str) -> bool:
        if column_key not in self._column_index:
            return False
        column = self.columns[self._column_index[column_key]]
        if not column.sortable:
            return False
        if self.sort_column == column_key:
            self.sort_reverse = not self.sort_reverse
        else:
            self.sort_column = column_key
            self.sort_reverse = False
        current = self.cursor_entry()
        preferred = current[0] if current is not None else None
        self._rebuild(preferred_key=preferred)
        return True

    def clear_sort(self) -> None:
        self.set_sort(None, False)

    # -- cursor ------------------------------------------------------------
    def cursor_entry(self) -> Optional[Tuple[Any, Any, int]]:
        if 0 <= self.cursor_index < len(self._view):
            return self._view[self.cursor_index]
        return None

    @property
    def cursor_key(self) -> Optional[Any]:
        entry = self.cursor_entry()
        return entry[0] if entry is not None else None

    def cursor_row(self) -> Optional[Any]:
        entry = self.cursor_entry()
        return entry[1] if entry is not None else None

    def move_cursor(self, delta: int, *, wrap: bool = False) -> bool:
        if not self._view:
            self.cursor_index = -1
            return False
        old = self.cursor_index
        if old < 0:
            new = 0 if delta >= 0 else len(self._view) - 1
        else:
            new = old + int(delta)
            if wrap:
                new %= len(self._view)
            else:
                new = max(0, min(len(self._view) - 1, new))
        self.cursor_index = new
        return new != old

    def set_cursor_index(self, index: int) -> bool:
        if not self._view:
            changed = self.cursor_index != -1
            self.cursor_index = -1
            return changed
        new = max(0, min(len(self._view) - 1, int(index)))
        changed = new != self.cursor_index
        self.cursor_index = new
        return changed

    def set_cursor_key(self, key: Any) -> bool:
        for i, (k, _r, _o) in enumerate(self._view):
            if k == key:
                return self.set_cursor_index(i)
        return False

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

    def deselect_key(self, key: Any) -> bool:
        if key in self.selected_keys:
            self.selected_keys.discard(key)
            return True
        return False

    def toggle_key(self, key: Any) -> bool:
        if key in self.selected_keys:
            self.selected_keys.discard(key)
        else:
            self.selected_keys.add(key)
        return True

    def set_selected_keys(self, keys: Iterable[Any]) -> None:
        self.selected_keys = set(keys)

    def clear_selection(self) -> None:
        self.selected_keys.clear()

    def select_all(self, *, visible_only: bool = True) -> None:
        source = self._view if visible_only else self._entries
        for key, _row, _ordinal in source:
            self.selected_keys.add(key)

    @property
    def selected_count(self) -> int:
        visible = sum(1 for key, _r, _o in self._view if key in self.selected_keys)
        if visible:
            return visible
        return sum(1 for key, _r, _o in self._entries if key in self.selected_keys)

    def selected_rows(self) -> List[Any]:
        return [row for key, row, _ordinal in self._entries if key in self.selected_keys]

    def selected_view_entries(self) -> List[Tuple[Any, Any, int]]:
        return [entry for entry in self._view if entry[0] in self.selected_keys]


@dataclass
class TableLayout:
    prefix_width: int
    widths: List[int]
    starts: List[int]
    total_width: int
    content_budget: int


def _natural_widths(model: TableModel, entries: List[Tuple[Any, Any, int]], sort_column: Optional[str]) -> List[int]:
    naturals: List[int] = []
    for column in model.columns:
        width = text_width(column.label or column.key)
        if sort_column == column.key:
            width += 2
        if column.width is not None:
            naturals.append(max(1, column.width))
            continue
        for _key, row, _ordinal in entries:
            cell_width = text_width(model.cell_text(row, column))
            if cell_width > width:
                width = cell_width
        naturals.append(max(3, width))
    return naturals


def _allocate_widths(columns: Sequence[Column], naturals: Sequence[int], budget: int) -> List[int]:
    n = len(columns)
    if n == 0:
        return []
    budget = max(n, int(budget))
    fixed = [c.width is not None for c in columns]
    min_flex = 3 if budget >= 3 * n else max(1, budget // n)
    widths = [max(1, int(c.width)) if c.width is not None else min_flex for c in columns]

    def total() -> int:
        return sum(widths)

    # First fit fixed columns, then shrink if over budget.
    while total() > budget:
        # Shrink the widest flexible column first, then any column above 1.
        candidates = [i for i in range(n) if not fixed[i] and widths[i] > 1]
        if not candidates:
            candidates = [i for i in range(n) if widths[i] > 1]
        if not candidates:
            break
        idx = max(candidates, key=lambda i: widths[i])
        widths[idx] -= 1

    remaining = budget - total()
    if remaining <= 0:
        return widths

    needs = [0 if fixed[i] else max(0, naturals[i] - widths[i]) for i in range(n)]
    while remaining > 0 and any(need > 0 for need in needs):
        progressed = False
        for i in range(n):
            if needs[i] > 0 and remaining > 0:
                widths[i] += 1
                needs[i] -= 1
                remaining -= 1
                progressed = True
        if not progressed:
            break
    if remaining > 0:
        flexible = [i for i in range(n) if not fixed[i]] or list(range(n))
        widths[flexible[-1]] += remaining
    return widths


def compute_table_layout(
    model: TableModel,
    width: int,
    *,
    show_row_numbers: bool = False,
    entries: Optional[List[Tuple[Any, Any, int]]] = None,
) -> TableLayout:
    """Compute column widths and x offsets for the current visible rows."""
    entries = list(model.view if entries is None else entries)
    prefix_width = CURSOR_WIDTH + (ROW_NUM_WIDTH if show_row_numbers else 0)
    n = len(model.columns)
    separators = COL_SEP_WIDTH * max(0, n - 1)
    content_budget = max(n, int(width) - prefix_width - separators)
    naturals = _natural_widths(model, entries, model.sort_column)
    widths = _allocate_widths(model.columns, naturals, content_budget)
    starts: List[int] = []
    pos = prefix_width
    for i, w in enumerate(widths):
        starts.append(pos)
        pos += w
        if i < n - 1:
            pos += COL_SEP_WIDTH
    return TableLayout(
        prefix_width=prefix_width,
        widths=widths,
        starts=starts,
        total_width=int(width),
        content_budget=content_budget,
    )


def column_at_x(layout: TableLayout, x: int) -> Optional[int]:
    """Return the column index under screen-relative ``x`` (or ``None``)."""
    for index, (start, width) in enumerate(zip(layout.starts, layout.widths)):
        if start <= x < start + width:
            return index
    return None


def _header_line(model: TableModel, layout: TableLayout, *, disabled: bool = False) -> Text:
    line = Text()
    line.append(" " * layout.prefix_width)
    base_style = token("muted") if disabled else token("primary")
    for i, column in enumerate(model.columns):
        if i > 0:
            line.append(COL_SEP, style=token("border"))
        label = column.label or column.key
        if model.sort_column == column.key:
            arrow = glyph("triangle_up") if not model.sort_reverse else glyph("triangle_down")
            label = f"{label} {arrow}"
        cell = fit(label, layout.widths[i], column.align)
        line.append(cell, style=f"bold {base_style}")
    line.truncate(max(1, layout.total_width), overflow="ellipsis")
    return line


def _separator_line(layout: TableLayout) -> Text:
    chars = box_chars("light")
    h = chars["h"]
    cross = chars["cross"]
    line = Text()
    prefix = h * layout.prefix_width
    line.append(prefix, style=token("border"))
    for i, width in enumerate(layout.widths):
        if i > 0:
            line.append(h + cross + h, style=token("border"))
        line.append(h * width, style=token("border"))
    if text_width(line.plain) < layout.total_width:
        line.append(h * (layout.total_width - text_width(line.plain)), style=token("border"))
    line.truncate(max(1, layout.total_width), overflow="ellipsis")
    return line


def _row_style(entry_index: int, *, selected: bool, cursor: bool, disabled: bool, zebra: bool) -> str:
    if disabled:
        style = token("muted")
    else:
        style = token("text")
    if selected and not disabled:
        style = f"{token('text')} on {token('selection')}"
    elif zebra and entry_index % 2 == 1:
        style = f"{style} on {token('panel')}"
    if cursor:
        style = f"bold {style}"
    if disabled:
        style = f"{style} dim"
    return style


def render_table_lines(
    model: TableModel,
    width: int,
    *,
    show_header: bool = True,
    show_row_numbers: bool = False,
    zebra: bool = True,
    selectable: bool = True,
    loading: bool = False,
    empty: bool = False,
    loading_text: str = "Loading…",
    empty_text: str = "No data",
    loading_frame: Optional[str] = None,
    disabled: bool = False,
    show_footer: bool = True,
) -> List[Text]:
    """Render table rows into plain styled Rich ``Text`` lines."""
    width = max(1, int(width))
    entries = model.view
    layout = compute_table_layout(model, width, show_row_numbers=show_row_numbers, entries=entries)
    lines: List[Text] = []

    if show_header:
        lines.append(_header_line(model, layout, disabled=disabled))
        lines.append(_separator_line(layout))

    state: Optional[Text] = None
    if loading:
        frame = loading_frame if loading_frame is not None else glyph("running")
        state = Text(f"{frame} {loading_text}".strip(), style=token("muted") if disabled else token("primary"))
    elif empty:
        state = Text(empty_text, style=token("muted"))
    elif not entries:
        if model.filter_text:
            state = Text(
                f"No rows match filter {model.filter_text!r}",
                style=token("muted"),
            )
        else:
            state = Text(empty_text, style=token("muted"))

    if state is not None:
        state.truncate(max(1, width), overflow="ellipsis")
        lines.append(state)
        return lines

    for view_index, (key, row, ordinal) in enumerate(entries):
        cursor = view_index == model.cursor_index
        selected = selectable and key in model.selected_keys
        style = _row_style(
            view_index,
            selected=selected,
            cursor=cursor,
            disabled=disabled,
            zebra=zebra,
        )
        line = Text()
        marker_cursor = glyph("triangle_right") if cursor else " "
        marker_select = glyph("check") if selected else " "
        if disabled:
            line.append(marker_cursor, style=f"{token('muted')} dim")
            line.append(marker_select, style=f"{token('muted')} dim")
            line.append(" ", style=f"{token('muted')} dim")
        else:
            line.append(
                marker_cursor,
                style=f"bold {token('primary')}" if cursor else style,
            )
            line.append(marker_select, style=token("success") if selected else style)
            line.append(" ", style=style)
        if show_row_numbers:
            number = f"{ordinal + 1:>{ROW_NUM_WIDTH - 1}} "
            line.append(number, style=style)
        for i, column in enumerate(model.columns):
            if i > 0:
                line.append(COL_SEP, style=f"{token('border')} dim" if disabled else token("border"))
            cell_text = model.cell_text(row, column)
            cell = fit(cell_text, layout.widths[i], column.align)
            line.append(cell, style=style)
        line.truncate(max(1, width), overflow="ellipsis")
        lines.append(line)

    if show_footer and entries:
        parts: List[str] = []
        if model.filter_text:
            parts.append(f"Filter: {model.filter_text}")
        if model.sort_column is not None:
            column = model.columns[model._column_index[model.sort_column]]
            direction = "desc" if model.sort_reverse else "asc"
            parts.append(f"Sort: {column.label} {direction}")
        count_text = (
            f"{len(entries)} of {model.total_count} rows"
            if model.filter_text
            else f"{model.total_count} rows"
        )
        parts.append(count_text)
        if selectable and model.selected_keys:
            selected_count = sum(1 for key, _row, _ord in entries if key in model.selected_keys)
            if selected_count:
                parts.append(f"{selected_count} selected")
        footer = " · ".join(parts)
        footer_line = Text(truncate(footer, width), style=token("muted"))
        lines.append(footer_line)
    return lines


class _TableBody:
    """Deferred renderable so the table can measure inside a framed Box."""

    def __init__(self, table: "Table") -> None:
        self.table = table

    def __rich_console__(self, console: Console, options: ConsoleOptions):
        table = self.table
        model = table.model
        # Apply render-only selections/cursor if the caller is not sharing a model.
        lines = render_table_lines(
            model,
            options.max_width,
            show_header=table.show_header,
            show_row_numbers=table.show_row_numbers,
            zebra=table.zebra,
            selectable=table.selectable,
            loading=table.loading,
            empty=table.empty,
            loading_text=table.loading_text,
            empty_text=table.empty_text,
            loading_frame=table.loading_frame,
            disabled=table.disabled,
            show_footer=table.show_footer,
        )
        yield Group(*lines)


class Table:
    """Pure Rich table renderable.

    Can be rendered standalone (e.g. ``console.print(table)``) or through
    :class:`TableWidget`.  Pass an existing :class:`TableModel` to share
    sorting/selection state; otherwise columns/rows build a model.
    """

    def __init__(
        self,
        columns: Optional[Iterable[Any]] = None,
        rows: Optional[Iterable[Any]] = None,
        *,
        model: Optional[TableModel] = None,
        row_key: Optional[Any] = None,
        filter_text: str = "",
        sort_column: Optional[str] = None,
        sort_reverse: bool = False,
        selected_keys: Optional[Iterable[Any]] = None,
        cursor_index: Optional[int] = None,
        show_header: bool = True,
        show_row_numbers: bool = False,
        zebra: bool = True,
        selectable: bool = True,
        show_footer: bool = True,
        frame: bool = False,
        frame_style: str = "rounded",
        title: Optional[str] = None,
        padding: Tuple[int, int] = (0, 1),
        loading: bool = False,
        empty: bool = False,
        loading_text: str = "Loading…",
        empty_text: str = "No data",
        loading_frame: Optional[str] = None,
        disabled: bool = False,
    ) -> None:
        if model is None:
            if columns is None:
                raise ValueError("Table requires columns or a model")
            model = TableModel(
                columns,
                rows,
                row_key=row_key,
                filter_text=filter_text,
                sort_column=sort_column,
                sort_reverse=sort_reverse,
            )
        self.model = model
        if selected_keys is not None:
            self.model.set_selected_keys(selected_keys)
        if cursor_index is not None:
            self.model.set_cursor_index(cursor_index)
        self.show_header = show_header
        self.show_row_numbers = show_row_numbers
        self.zebra = zebra
        self.selectable = selectable
        self.show_footer = show_footer
        self.frame = frame
        self.frame_style = frame_style
        self.title = title
        self.padding = padding
        self.loading = loading
        self.empty = empty
        self.loading_text = loading_text
        self.empty_text = empty_text
        self.loading_frame = loading_frame
        self.disabled = disabled

    def __rich_console__(self, console: Console, options: ConsoleOptions):
        body: RenderableType = _TableBody(self)
        if self.frame or self.title:
            yield Box(
                body,
                title=self.title,
                style=self.frame_style,
                padding=self.padding,
                disabled=self.disabled,
                loading=False,
                empty=False,
            )
        else:
            yield body

    def __rich_repr__(self):
        yield "columns", [c.key for c in self.model.columns]
        yield "rows", self.model.total_count


class TableWidget(AnimatedWidget):
    """Interactive Textual table with keyboard/mouse sort, select and filter."""

    can_focus = True

    DEFAULT_CSS = """
    TableWidget {
        width: 100%;
        height: auto;
        color: $text;
        background: transparent;
    }
    TableWidget:focus {
        background: transparent;
    }
    """

    class RowSelected(Message):
        def __init__(self, table: "TableWidget", row: Any, key: Any, index: int) -> None:
            super().__init__()
            self.table = table
            self.row = row
            self.key = key
            self.index = index

        @property
        def control(self) -> "TableWidget":
            return self.table

    class RowActivated(Message):
        def __init__(self, table: "TableWidget", row: Any, key: Any, index: int) -> None:
            super().__init__()
            self.table = table
            self.row = row
            self.key = key
            self.index = index

        @property
        def control(self) -> "TableWidget":
            return self.table

    class SelectionChanged(Message):
        def __init__(self, table: "TableWidget", keys: Tuple[Any, ...], rows: Tuple[Any, ...]) -> None:
            super().__init__()
            self.table = table
            self.keys = keys
            self.rows = rows

        @property
        def control(self) -> "TableWidget":
            return self.table

    class SortChanged(Message):
        def __init__(self, table: "TableWidget", column_key: Optional[str], reverse: bool) -> None:
            super().__init__()
            self.table = table
            self.column_key = column_key
            self.reverse = reverse

        @property
        def control(self) -> "TableWidget":
            return self.table

    class FilterChanged(Message):
        def __init__(self, table: "TableWidget", filter_text: str, visible_count: int) -> None:
            super().__init__()
            self.table = table
            self.filter_text = filter_text
            self.visible_count = visible_count

        @property
        def control(self) -> "TableWidget":
            return self.table

    def __init__(
        self,
        columns: Iterable[Any],
        rows: Optional[Iterable[Any]] = None,
        *,
        row_key: Optional[Any] = None,
        multi_select: bool = False,
        sortable: bool = True,
        filterable: bool = True,
        selectable: bool = True,
        show_header: bool = True,
        show_row_numbers: bool = False,
        zebra: bool = True,
        show_footer: bool = True,
        frame: bool = False,
        frame_style: str = "rounded",
        title: Optional[str] = None,
        padding: Tuple[int, int] = (0, 1),
        filter_text: str = "",
        sort_column: Optional[str] = None,
        sort_reverse: bool = False,
        selected_keys: Optional[Iterable[Any]] = None,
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
        self.model = TableModel(
            columns,
            rows,
            row_key=row_key,
            filter_text=filter_text,
            sort_column=sort_column,
            sort_reverse=sort_reverse,
        )
        if selected_keys is not None:
            self.model.set_selected_keys(selected_keys)
        self.multi_select = bool(multi_select)
        self.sortable = bool(sortable)
        self.filterable = bool(filterable)
        self.selectable = bool(selectable)
        self.show_header = bool(show_header)
        self.show_row_numbers = bool(show_row_numbers)
        self.zebra = bool(zebra)
        self.show_footer = bool(show_footer)
        self.frame = bool(frame)
        self.frame_style = frame_style
        self.title = title
        self.padding = padding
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
    def columns(self) -> List[Column]:
        return self.model.columns

    @property
    def rows(self) -> List[Any]:
        return self.model.rows

    @property
    def visible_count(self) -> int:
        return self.model.visible_count

    @property
    def filtered_rows(self) -> List[Any]:
        return [row for _key, row, _ordinal in self.model.view]

    def set_rows(self, rows: Optional[Iterable[Any]], *, keep_selection: bool = True, keep_cursor: bool = True) -> None:
        """Replace rows, optionally preserving cursor/selection by row key."""
        self.model.set_rows(rows, keep_selection=keep_selection, keep_cursor=keep_cursor)
        self.refresh(layout=True)

    def set_columns(self, columns: Iterable[Any]) -> None:
        self.model.set_columns(columns)
        self.refresh(layout=True)

    @property
    def filter_text(self) -> str:
        return self.model.filter_text

    @filter_text.setter
    def filter_text(self, text: str) -> None:
        self.set_filter(text)

    def set_filter(self, text: str) -> None:
        """Set the filter query; empty string clears it."""
        new = "" if text is None else str(text)
        if new == self.model.filter_text:
            return
        self.model.set_filter(new)
        self.refresh(layout=True)
        self.post_message(self.FilterChanged(self, self.filter_text, self.model.visible_count))

    def clear_filter(self) -> None:
        self.set_filter("")

    @property
    def sort_column(self) -> Optional[str]:
        return self.model.sort_column

    @property
    def sort_reverse(self) -> bool:
        return self.model.sort_reverse

    def sort_by(self, column_key: Optional[str], reverse: bool = False) -> None:
        """Sort by column key (or clear sorting with ``None``)."""
        if column_key is not None:
            if column_key not in self.model._column_index:
                raise KeyError(f"Unknown column: {column_key!r}")
            column = self.model.columns[self.model._column_index[column_key]]
            if not column.sortable:
                return
            if not self.sortable:
                return
        self.model.set_sort(column_key, reverse)
        self.refresh(layout=True)
        self.post_message(self.SortChanged(self, self.sort_column, self.sort_reverse))

    def _toggle_sort(self, column_key: str) -> None:
        if not self.sortable or column_key not in self.model._column_index:
            return
        if self.model.toggle_sort(column_key):
            self.refresh(layout=True)
            self.post_message(self.SortChanged(self, self.sort_column, self.sort_reverse))

    def clear_sort(self) -> None:
        if self.model.sort_column is not None:
            self.model.clear_sort()
            self.refresh(layout=True)
            self.post_message(self.SortChanged(self, None, False))

    def _cycle_sort(self) -> None:
        if not self.sortable:
            return
        sortable_keys = [c.key for c in self.model.columns if c.sortable]
        if not sortable_keys:
            return
        if self.model.sort_column in sortable_keys:
            index = sortable_keys.index(self.model.sort_column)
            next_key = sortable_keys[(index + 1) % len(sortable_keys)]
        else:
            next_key = sortable_keys[0]
        self._toggle_sort(next_key)

    # -- selection / cursor API -------------------------------------------
    @property
    def selected_keys(self) -> Set[Any]:
        return set(self.model.selected_keys)

    @property
    def selected_count(self) -> int:
        return self.model.selected_count

    def selected_rows(self) -> List[Any]:
        return self.model.selected_rows()

    def is_selected(self, key: Any) -> bool:
        return self.model.is_selected(key)

    def _emit_selection_changed(self) -> None:
        self.post_message(
            self.SelectionChanged(
                self,
                tuple(self.model.selected_keys),
                tuple(self.model.selected_rows()),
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
    def cursor_key(self) -> Optional[Any]:
        return self.model.cursor_key

    @property
    def cursor_index(self) -> int:
        return self.model.cursor_index

    @property
    def cursor_row(self) -> Optional[Any]:
        return self.model.cursor_row()

    def move_cursor(self, delta: int, *, wrap: bool = False) -> None:
        if self.model.move_cursor(delta, wrap=wrap):
            self.refresh()

    def _activate_cursor(self, *, activate_event: bool = True) -> None:
        if not self.selectable or self.loading or self.empty:
            return
        entry = self.model.cursor_entry()
        if entry is None:
            return
        key, row, _ordinal = entry
        index = self.model.cursor_index
        if self.multi_select:
            self.model.toggle_key(key)
            selected_now = self.model.is_selected(key)
            self.refresh()
            if selected_now:
                self.post_message(self.RowSelected(self, row, key, index))
            self._emit_selection_changed()
        else:
            changed = self.model.select_key(key, additive=False)
            self.refresh()
            self.post_message(self.RowSelected(self, row, key, index))
            if changed:
                self._emit_selection_changed()
        if activate_event:
            self.post_message(self.RowActivated(self, row, key, index))

    # -- geometry / events -------------------------------------------------
    def _geometry(self) -> Tuple[int, int, int]:
        """Return ``(x_offset, y_offset, inner_width)`` for content clicks."""
        width = int(self.size.width) if self.size.width else 80
        if self.frame or self.title:
            pad_left, pad_right, pad_top = 1, 1, 0
            padding = self.padding
            if isinstance(padding, int):
                pad_left = pad_right = padding
                pad_top = padding
            elif isinstance(padding, (tuple, list)):
                if len(padding) == 1:
                    pad_left = pad_right = pad_top = int(padding[0])
                elif len(padding) == 2:
                    pad_top, pad_left = int(padding[0]), int(padding[1])
                    pad_right = pad_left
                elif len(padding) >= 4:
                    pad_top, pad_right, pad_left = int(padding[0]), int(padding[1]), int(padding[3])
            border = 1
            x_offset = border + pad_left
            y_offset = border + pad_top
            inner_width = max(1, width - border * 2 - pad_left - pad_right)
            return x_offset, y_offset, inner_width
        return 0, 0, max(1, width)

    def _data_row_at(self, event: events.Click) -> Tuple[Optional[int], Optional[TableLayout]]:
        x_offset, y_offset, inner_width = self._geometry()
        x = int(event.x) - x_offset
        y = int(event.y) - y_offset
        if y < 0:
            return None, None
        layout = compute_table_layout(self.model, inner_width, show_row_numbers=self.show_row_numbers)
        data_start = 2 if self.show_header else 0
        if y < data_start:
            return None, layout
        row_index = y - data_start
        if 0 <= row_index < len(self.model.view):
            return row_index, layout
        return None, layout

    def on_click(self, event: events.Click) -> None:
        if self.disabled or self.loading or self.empty:
            return
        x_offset, y_offset, inner_width = self._geometry()
        x = int(event.x) - x_offset
        y = int(event.y) - y_offset
        if y < 0 or x < 0:
            return
        layout = compute_table_layout(self.model, inner_width, show_row_numbers=self.show_row_numbers)
        self.focus()
        if self.show_header and y == 0:
            col_index = column_at_x(layout, x)
            if col_index is not None and self.sortable:
                column = self.model.columns[col_index]
                if column.sortable:
                    self._toggle_sort(column.key)
            event.stop()
            return
        data_start = 2 if self.show_header else 0
        row_index = y - data_start
        if row_index < 0 or row_index >= len(self.model.view):
            event.stop()
            return
        self.model.set_cursor_index(row_index)
        key, row, _ordinal = self.model.view[row_index]
        if self.selectable:
            if self.multi_select:
                self.model.toggle_key(key)
                selected_now = self.model.is_selected(key)
                if selected_now:
                    self.post_message(self.RowSelected(self, row, key, row_index))
                self._emit_selection_changed()
            else:
                changed = self.model.select_key(key, additive=False)
                self.post_message(self.RowSelected(self, row, key, row_index))
                if changed:
                    self._emit_selection_changed()
            if event.chain >= 2:
                self.post_message(self.RowActivated(self, row, key, row_index))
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
                delta = -1
            elif key == "down":
                delta = 1
            elif key == "home":
                delta = -len(self.model.view)
            elif key == "end":
                delta = len(self.model.view)
            elif key == "pageup":
                delta = -max(1, int(self.size.height or 10) - 4)
            else:
                delta = max(1, int(self.size.height or 10) - 4)
            self.model.move_cursor(delta)
            self.refresh()
            event.stop()
            event.prevent_default()
            return
        if key in ("enter", "space"):
            if key == "space" and self.filterable:
                # Space participates in type-to-filter when filtering is enabled.
                self.set_filter(self.model.filter_text + " ")
                event.stop()
                event.prevent_default()
                return
            self._activate_cursor(activate_event=(key == "enter"))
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
        if key == "alt+s":
            self._cycle_sort()
            event.stop()
            event.prevent_default()
            return
        if key == "alt+r":
            if self.sortable and self.model.sort_column is not None:
                self.sort_by(self.model.sort_column, reverse=not self.model.sort_reverse)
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
    def renderable(self) -> Table:
        return Table(
            model=self.model,
            show_header=self.show_header,
            show_row_numbers=self.show_row_numbers,
            zebra=self.zebra,
            selectable=self.selectable,
            show_footer=self.show_footer,
            frame=self.frame,
            frame_style=self.frame_style,
            title=self.title,
            padding=self.padding,
            loading=bool(self.loading),
            empty=bool(self.empty),
            loading_text=self.loading_text,
            empty_text=self.empty_text,
            loading_frame=self._current_frame() if self.loading else None,
            disabled=bool(self.disabled),
        )


__all__ = [
    "Column",
    "TableModel",
    "TableLayout",
    "Table",
    "TableWidget",
    "compute_table_layout",
    "column_at_x",
    "render_table_lines",
    "normalize_columns",
]
