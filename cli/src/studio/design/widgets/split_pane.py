"""SplitPane: two-pane horizontal/vertical split with resizable divider.

A split contains two :class:`Pane` records (title + content).  Horizontal
splits show panes side by side with a vertical divider; vertical splits stack
them over a horizontal divider.  The divider can be dragged or clicked,
keyboard arrows (or ``+``/``-``) adjust the ratio within ``min_ratio`` /
``max_ratio``, and panes can collapse to a compact expandable strip.

Responsive behaviour: a horizontal split stacks vertically when narrower than
``stack_below`` cells, and pane titles/bodies truncate or wrap to their column.
When no ``height`` is supplied a vertical split sizes naturally; the first
ratio adjustment captures that height so subsequent resizing remains stable.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .base import Line, Widget, lines_from_text
from .theme import display_width, wrap_text


@dataclass
class Pane:
    """One side of a :class:`SplitPane`."""

    content: Any = ""
    title: str = ""
    id: str = ""
    collapsed: bool = False
    data: Any = None

    @property
    def label(self) -> str:
        return self.title


def normalize_panes(data: Any) -> List[Pane]:
    """Coerce mappings, pairs, strings and records into :class:`Pane`s."""
    if data is None:
        return []
    if isinstance(data, Pane):
        return [data]
    if isinstance(data, Mapping):
        wrapper = None
        for key in ("panes", "items"):
            if key in data and isinstance(data[key], (list, tuple)):
                wrapper = data[key]
                break
        if wrapper is not None:
            return normalize_panes(wrapper)
        result: List[Pane] = []
        for key, value in data.items():
            if isinstance(value, Pane):
                pane = value
                if not pane.title:
                    pane.title = str(key)
                if not pane.id:
                    pane.id = str(key)
                result.append(pane)
            elif isinstance(value, Mapping) and any(
                field in value for field in ("content", "body", "title", "label", "collapsed")
            ):
                result.append(
                    Pane(
                        content=value.get("content", value.get("body", "")),
                        title=str(value.get("title", value.get("label", key))),
                        id=str(value.get("id", key)),
                        collapsed=bool(value.get("collapsed", False)),
                        data=value.get("data", value),
                    )
                )
            else:
                result.append(Pane(content=value, title=str(key), id=str(key), data=value))
        return result
    if isinstance(data, str):
        return [Pane(content=data, data=data)]
    if not isinstance(data, Sequence):
        try:
            data = list(data)
        except Exception:
            return []
    result: List[Pane] = []
    for index, item in enumerate(data):
        if isinstance(item, Pane):
            result.append(item)
        elif isinstance(item, Mapping):
            result.append(
                Pane(
                    content=item.get("content", item.get("body", item.get("text", ""))),
                    title=str(item.get("title", item.get("label", item.get("name", ""))) or ""),
                    id=str(item.get("id", item.get("key", f"pane-{index + 1}"))),
                    collapsed=bool(item.get("collapsed", False)),
                    data=item.get("data", item),
                )
            )
        elif isinstance(item, (tuple, list)) and item:
            title = str(item[0])
            content = item[1] if len(item) > 1 else ""
            collapsed = bool(item[2]) if len(item) > 2 else False
            result.append(
                Pane(content=content, title=title, id=title, collapsed=collapsed, data=item)
            )
        elif isinstance(item, str):
            result.append(Pane(content=item, title="", data=item))
        else:
            result.append(
                Pane(
                    content=getattr(item, "content", getattr(item, "body", "")),
                    title=str(getattr(item, "title", getattr(item, "label", "")) or ""),
                    id=str(getattr(item, "id", f"pane-{index + 1}")),
                    collapsed=bool(getattr(item, "collapsed", False)),
                    data=getattr(item, "data", item),
                )
            )
    return result


class SplitPane(Widget):
    """Two-pane resizable split with drag, keyboard resize and collapse."""

    widget_name = "SplitPane"
    focusable = True

    def __init__(
        self,
        panes: Any = None,
        *,
        items: Any = None,
        orientation: str = "horizontal",
        ratio: float = 0.5,
        min_ratio: float = 0.1,
        max_ratio: float = 0.9,
        collapse_side: Optional[int] = None,
        collapsed: Optional[int] = None,
        width: Optional[int] = None,
        height: Optional[int] = None,
        stack_below: int = 24,
        border: str = "line",
        label: str = "",
        on_resize: Optional[Callable[..., Any]] = None,
        on_collapse: Optional[Callable[..., Any]] = None,
        on_change: Optional[Callable[..., Any]] = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(on_change=on_change, **kwargs)
        self.label = str(label)
        if self.label and self._accessible_label is None:
            self._accessible_label = self.label
        self.orientation = self._normalize_orientation(orientation)
        self.width = int(width) if width is not None else None
        self.height = int(height) if height is not None else None
        self.stack_below = max(1, int(stack_below))
        self.border = str(border or "line")
        self.on_resize = on_resize
        self.on_collapse = on_collapse
        lo = float(min_ratio)
        hi = float(max_ratio)
        lo = max(0.0, min(0.95, lo))
        hi = max(lo + 0.01, min(1.0, hi))
        self.min_ratio = lo
        self.max_ratio = hi
        self.ratio = self._clamp_ratio(float(ratio))
        source = panes if panes is not None else items
        normalized = normalize_panes(source)
        if len(normalized) > 2:
            # Keep the component a true two-pane split: fold extra panes into
            # the secondary pane's content rather than dropping data silently.
            primary = normalized[0]
            secondary = normalized[1]
            extras: List[Any] = [secondary.content] + [pane.content for pane in normalized[2:]]
            secondary.content = extras
            self.panes: List[Pane] = [primary, secondary]
        else:
            self.panes = normalized
        while len(self.panes) < 2:
            self.panes.append(Pane())
        collapse_value = collapsed if collapsed is not None else collapse_side
        self.collapsed_side: Optional[int] = self._normalize_side(collapse_value)
        self._manual_height: Optional[int] = None
        self._last_height = 0
        self._last_natural_height = 0
        self._rendered_axis = "columns" if self.orientation == "horizontal" else "rows"
        self._divider_coord = 0
        self._render_outer = 80
        self._divider_hovered = False
        self._dragging = False
        self._collapsed_span: Optional[Tuple[str, int, int]] = None
        self._render_panes_collapsed: List[bool] = [False, False]

    # -- normalisation -----------------------------------------------------
    @staticmethod
    def _normalize_orientation(value: Any) -> str:
        key = str(value or "horizontal").strip().lower()
        if key in {"v", "vertical", "rows", "row", "column", "columns-stacked"}:
            return "vertical"
        return "horizontal"

    @staticmethod
    def _normalize_side(value: Any) -> Optional[int]:
        if value is None:
            return None
        if isinstance(value, str):
            key = value.strip().lower()
            if key in {"", "none", "off", "false"}:
                return None
            if key in {"0", "first", "primary", "left", "top", "a"}:
                return 0
            if key in {"1", "second", "secondary", "right", "bottom", "b"}:
                return 1
            if key in {"both"}:
                return 1
            return None
        try:
            number = int(value)
        except Exception:
            return None
        if number <= 0:
            return 0 if number == 0 else None
        return 1

    def _clamp_ratio(self, value: float) -> float:
        try:
            number = float(value)
        except Exception:
            number = 0.5
        if number != number:  # NaN
            number = 0.5
        return max(self.min_ratio, min(self.max_ratio, number))

    # -- data API ----------------------------------------------------------
    def set_panes(self, panes: Any) -> "SplitPane":
        normalized = normalize_panes(panes)
        if len(normalized) > 2:
            primary = normalized[0]
            secondary = normalized[1]
            secondary.content = [secondary.content] + [pane.content for pane in normalized[2:]]
            normalized = [primary, secondary]
        while len(normalized) < 2:
            normalized.append(Pane())
        self.panes = normalized[:2]
        self.collapsed_side = None
        self.refresh()
        return self

    def set_data(self, value: Any) -> None:
        if isinstance(value, Mapping):
            inner = value.get("panes", value.get("items"))
            if inner is not None:
                self.set_panes(inner)
                if "ratio" in value:
                    self.ratio = self._clamp_ratio(value.get("ratio"))
                if "orientation" in value:
                    self.orientation = self._normalize_orientation(value.get("orientation"))
                if "collapsed_side" in value or "collapsed" in value:
                    self.collapsed_side = self._normalize_side(
                        value.get("collapsed_side", value.get("collapsed"))
                    )
                if "height" in value:
                    limit = value.get("height")
                    self.height = int(limit) if limit is not None else None
                    self._manual_height = None
                self.refresh()
                return
        self.set_panes(value)

    def set_pane(self, index: int, pane: Any) -> "SplitPane":
        if index not in (0, 1):
            return self
        items = normalize_panes([pane])
        replacement = items[0] if items else Pane(content=pane)
        self.panes[index] = replacement
        self.refresh()
        return self

    def set_ratio(self, value: float, *, emit: bool = True) -> float:
        before = self.ratio
        self.ratio = self._clamp_ratio(value)
        changed = self.ratio != before
        if emit and changed:
            if self.on_resize is not None:
                try:
                    self.on_resize(self.ratio, self.orientation)
                except TypeError:
                    try:
                        self.on_resize(self.ratio)
                    except TypeError:
                        self.on_resize(self, self.ratio)
            self._emit_change(self.ratio, self.orientation)
        self.refresh()
        return self.ratio

    def adjust_ratio(self, delta: float) -> bool:
        before = self.ratio
        # Vertical auto-height needs a stable viewport before ratio math.
        if self.orientation == "vertical" and self.height is None and self._manual_height is None:
            if self._last_natural_height > 1:
                self._manual_height = self._last_natural_height
        self.ratio = self._clamp_ratio(self.ratio + float(delta))
        changed = self.ratio != before
        if changed:
            if self.on_resize is not None:
                try:
                    self.on_resize(self.ratio, self.orientation)
                except TypeError:
                    try:
                        self.on_resize(self.ratio)
                    except TypeError:
                        self.on_resize(self, self.ratio)
            self._emit_change(self.ratio, self.orientation)
        self.refresh()
        return changed

    def reset_ratio(self, value: float = 0.5) -> bool:
        before = self.ratio
        self.set_ratio(value)
        return self.ratio != before

    def collapse(self, side: Any = None, *, emit: bool = True) -> bool:
        target = self._normalize_side(side)
        if target == self.collapsed_side:
            return False
        self.collapsed_side = target
        self._collapse_state_changed(target, emit=emit)
        return True

    def _collapse_state_changed(self, side: Optional[int], *, emit: bool = True) -> None:
        if emit:
            if self.on_collapse is not None:
                try:
                    self.on_collapse(side, self)
                except TypeError:
                    try:
                        self.on_collapse(side)
                    except TypeError:
                        self.on_collapse()
            self._emit_change(side, self.ratio)
        self.refresh()

    def toggle_collapse(self, side: Any = 1, *, emit: bool = True) -> bool:
        target = self._normalize_side(side)
        new_side = None if self.collapsed_side == target else target
        if new_side == self.collapsed_side:
            return False
        self.collapsed_side = new_side
        self._collapse_state_changed(new_side, emit=emit)
        return True

    def set_orientation(self, orientation: str) -> "SplitPane":
        self.orientation = self._normalize_orientation(orientation)
        self._manual_height = None
        self.refresh()
        return self

    def set_size(self, *, width: Optional[int] = None, height: Optional[int] = None) -> "SplitPane":
        if width is not None:
            self.width = int(width)
        if height is not None:
            self.height = int(height) if height > 0 else None
            self._manual_height = None
        self.refresh()
        return self

    # -- styling -----------------------------------------------------------
    def _divider_style(self) -> str:
        state = self.state
        if state == "disabled":
            return self.style("text_subtle", dim=True)
        if state in {"focus", "active"} or self._dragging:
            return self.style("focus" if state == "focus" else "accent", bold=True, reverse=self._dragging or state == "active")
        if self._divider_hovered or state == "hover":
            return self.style("accent_hover", bold=True)
        if state == "error":
            return self.style("error", bold=True)
        return self.style("border")

    def _title_style(self) -> str:
        if self.state == "disabled":
            return self.style("text_subtle", dim=True)
        if self.state in {"focus", "active"}:
            return self.style("focus" if self.state == "focus" else "accent", bold=True)
        if self.state == "error":
            return self.style("error", bold=True)
        return self.style("text_muted", bold=True)

    def _body_style(self) -> str:
        if self.state == "disabled":
            return self.style("text_subtle", dim=True)
        if self.state == "error":
            return self.style("error")
        return self.style("text")

    def _divider_char(self, axis: str) -> str:
        if axis == "columns":
            return self.resolver.glyph("vertical", "|")
        return self.resolver.glyph("light_rule", "-")

    def _collapsed_marker(self, side: int, axis: str) -> str:
        if axis == "columns":
            return self.resolver.glyph("arrow_right", ">") if side == 0 else self.resolver.glyph("arrow_left", "<")
        return self.resolver.glyph("arrow_down", "v") if side == 0 else self.resolver.glyph("arrow_up", "^")

    # -- pane rendering ----------------------------------------------------
    def _pane_content_lines(self, pane: Pane, width: int) -> List[Line]:
        width = max(1, int(width))
        if pane.content is None or (isinstance(pane.content, str) and pane.content == ""):
            return []
        rendered = lines_from_text(pane.content, width=width)
        if not rendered:
            return []
        result: List[Line] = []
        ellipsis = self.resolver.glyph("ellipsis", "...")
        body_style = self._body_style()
        for line in rendered:
            if self.state == "disabled":
                converted = Line()
                if line.width == 0:
                    converted = Line("", body_style)
                for chunk, _style in line.parts:
                    converted.add(chunk, body_style)
                line = converted
            if line.width > width:
                wrapped = line.wrap(width, ellipsis=ellipsis)
                result.extend(wrapped or [Line("", body_style)])
            else:
                result.append(line.copy())
        return result

    def _pane_lines(self, pane: Pane, width: int) -> List[Line]:
        width = max(1, int(width))
        lines: List[Line] = []
        if pane.title:
            title_text = self.resolver.truncate(pane.title, width)
            lines.append(Line(title_text, self._title_style()))
        content = self._pane_content_lines(pane, width)
        lines.extend(content)
        if not lines:
            lines.append(Line("", self._body_style()))
        return lines

    def _collapsed_lines(self, pane: Pane, axis: str, side: int, width: int, height: int) -> List[Line]:
        width = max(1, int(width))
        height = max(1, int(height))
        marker = self._collapsed_marker(side, axis)
        style = self._title_style()
        if axis == "columns":
            if width >= 4 and pane.title:
                text = self.resolver.truncate(f"{marker} {pane.title}", width)
            else:
                text = self.resolver.truncate(marker, width)
            lines = [Line(text, style)]
            while len(lines) < height:
                lines.append(Line("", self._body_style()))
            return lines[:height]
        header = marker
        if pane.title:
            header = f"{marker} {pane.title}"
        lines = [Line(self.resolver.truncate(header, width), style)]
        while len(lines) < height:
            lines.append(Line("", self._body_style()))
        return lines[:height]

    @staticmethod
    def _fit_block(lines: List[Line], rows: int, width: int) -> List[Line]:
        result = [line.copy().truncate(width) for line in lines[: max(0, rows)]]
        while len(result) < rows:
            result.append(Line(""))
        return result

    def _render_columns(self, outer: int, default_width: bool) -> List[Line]:
        usable = outer - 1 if outer >= 3 else outer
        show_divider = outer >= 3 and usable >= 2
        if not show_divider:
            return self._render_stacked(outer, force_natural=True)
        first = self.panes[0]
        second = self.panes[1]
        side = self.collapsed_side
        collapsed_width = max(1, min(4, max(1, outer // 8)))
        if side == 0:
            primary_width = min(collapsed_width, max(1, usable - 1))
        elif side == 1:
            primary_width = max(1, usable - collapsed_width)
        else:
            primary_width = int(round(self.ratio * usable))
            primary_width = max(1, min(usable - 1, primary_width))
        secondary_width = max(1, usable - primary_width)
        if primary_width + secondary_width > usable:
            secondary_width = max(0, usable - primary_width)

        if side == 0:
            # Build blocks after knowing the partner height.
            other = self._pane_lines(second, secondary_width)
            height = max(1, len(other))
            left = self._collapsed_lines(first, "columns", side, primary_width, height)
            right = self._fit_block(other, height, secondary_width)
        elif side == 1:
            other = self._pane_lines(first, primary_width)
            height = max(1, len(other))
            left = self._fit_block(other, height, primary_width)
            right = self._collapsed_lines(second, "columns", side, secondary_width, height)
        else:
            left = self._pane_lines(first, primary_width)
            right = self._pane_lines(second, secondary_width)
            height = max(len(left), len(right))
            left = self._fit_block(left, height, primary_width)
            right = self._fit_block(right, height, secondary_width)

        divider = self._divider_char("columns")
        divider_style = self._divider_style()
        lines: List[Line] = []
        for index in range(height):
            row = left[index].copy()
            if row.width > primary_width:
                row = row.truncate(primary_width)
            row = row.pad(primary_width)
            row.add(divider, divider_style)
            for chunk, style in right[index].parts:
                row.add(chunk, style)
            lines.append(row.truncate(outer))

        self._rendered_axis = "columns"
        self._divider_coord = primary_width
        self._last_height = len(lines)
        if side is None:
            self._collapsed_span = None
        elif side == 0:
            self._collapsed_span = ("columns", 0, primary_width)
        else:
            self._collapsed_span = ("columns", primary_width + 1, outer)
        return lines

    def _render_stacked(self, outer: int, *, force_natural: bool = False) -> List[Line]:
        side = self.collapsed_side
        first = self.panes[0]
        second = self.panes[1]
        fixed_height: Optional[int] = None
        if not force_natural:
            if self.height is not None:
                fixed_height = max(3, self.height)
            elif self._manual_height is not None:
                fixed_height = max(3, self._manual_height)

        if fixed_height is None:
            top = self._pane_lines(first, outer)
            if side == 0:
                top = self._collapsed_lines(first, "rows", 0, outer, 1)
            elif side == 1:
                top = self._pane_lines(first, outer)
            bottom = self._pane_lines(second, outer)
            if side == 1:
                bottom = self._collapsed_lines(second, "rows", 1, outer, 1)
            divider_row = len(top)
            rule = self._divider_char("rows") * outer
            divider_line = Line(rule, self._divider_style())
            lines = top + [divider_line] + bottom
            self._rendered_axis = "rows"
            self._divider_coord = divider_row
            self._last_height = len(lines)
            self._last_natural_height = len(lines)
            if side is None:
                self._collapsed_span = None
            elif side == 0:
                self._collapsed_span = ("rows", 0, len(top))
            else:
                self._collapsed_span = ("rows", divider_row + 1, len(lines))
            return lines

        available = max(2, fixed_height - 1)
        collapse_rows = 1
        if side == 0:
            primary_rows = min(collapse_rows, max(1, available - 1))
        elif side == 1:
            primary_rows = max(1, available - collapse_rows)
        else:
            primary_rows = int(round(self.ratio * available))
            primary_rows = max(1, min(available - 1, primary_rows))
        secondary_rows = max(0, available - primary_rows)

        if side == 0:
            top = self._collapsed_lines(first, "rows", 0, outer, primary_rows)
        else:
            top = self._fit_block(self._pane_lines(first, outer), primary_rows, outer)
        if side == 1:
            bottom = self._collapsed_lines(second, "rows", 1, outer, secondary_rows)
        else:
            bottom = self._fit_block(self._pane_lines(second, outer), secondary_rows, outer)

        rule = self._divider_char("rows") * outer
        divider_line = Line(rule, self._divider_style())
        lines = top + [divider_line] + bottom
        self._rendered_axis = "rows"
        self._divider_coord = primary_rows
        self._last_height = len(lines)
        if side is None:
            self._collapsed_span = None
        elif side == 0:
            self._collapsed_span = ("rows", 0, primary_rows)
        else:
            self._collapsed_span = ("rows", primary_rows + 1, len(lines))
        return lines

    def _render(self, width: int) -> List[Line]:
        outer = min(self.width, width) if self.width is not None else width
        outer = max(1, int(outer))
        self._render_outer = outer
        self._collapsed_span = None
        if self.state == "loading":
            return self.loading_lines(width)
        if self.state == "error":
            return self.error_lines(width)
        if self.state == "empty":
            return self.empty_lines(width)

        if outer < 4:
            # One/two-cell-wide windows cannot show a divider: stack compactly.
            lines = self._pane_lines(self.panes[0], outer) + self._pane_lines(self.panes[1], outer)
            self._rendered_axis = "columns"
            self._divider_coord = -1
            self._last_height = len(lines)
            return [line.truncate(outer) for line in lines]
        if self.orientation == "horizontal" and outer >= self.stack_below:
            return self._render_columns(outer, default_width=self.width is None)
        return self._render_stacked(outer)

    # -- mouse geometry ----------------------------------------------------
    def _divider_hit(self, row: int, col: int) -> bool:
        if self._divider_coord < 0:
            return False
        if self._rendered_axis == "columns":
            return col == self._divider_coord and 0 <= row < max(0, self._last_height)
        return row == self._divider_coord and 0 <= col < max(1, self._render_outer)

    def _in_collapsed_span(self, row: int, col: int) -> bool:
        span = self._collapsed_span
        if span is None:
            return False
        axis, start, end = span
        if axis == "columns":
            return 0 <= row < max(0, self._last_height) and start <= col < end
        return start <= row < end and 0 <= col < max(1, self._render_outer)

    def _ensure_vertical_viewport(self) -> None:
        if self.orientation == "vertical" or self._rendered_axis == "rows":
            if self.height is None and self._manual_height is None:
                if self._last_natural_height > 1:
                    self._manual_height = self._last_natural_height
                elif self._last_height > 1:
                    self._manual_height = self._last_height

    def _ratio_from_pointer(self, row: int, col: int) -> Optional[float]:
        if self._rendered_axis == "columns":
            usable = self._render_outer - 1
            if usable < 2:
                return None
            target = max(1, min(usable - 1, int(col)))
            return target / float(usable)
        self._ensure_vertical_viewport()
        fixed = self.height is not None
        total = self.height if fixed else self._manual_height
        if not total or total < 3:
            return None
        available = max(2, int(total) - 1)
        target = max(1, min(available - 1, int(row)))
        return target / float(available)

    def _set_from_pointer(self, row: int, col: int) -> bool:
        ratio = self._ratio_from_pointer(row, col)
        if ratio is None:
            return False
        before = self.ratio
        self.ratio = self._clamp_ratio(ratio)
        changed = self.ratio != before
        if self.on_resize is not None:
            try:
                self.on_resize(self.ratio, self.orientation)
            except TypeError:
                try:
                    self.on_resize(self.ratio)
                except TypeError:
                    self.on_resize(self, self.ratio)
        if changed:
            self._emit_change(self.ratio, self.orientation)
        self.refresh()
        return True

    def _handle_click(self, row: int, col: int) -> bool:
        if self.disabled:
            return False
        if self._in_collapsed_span(row, col):
            self.collapse(None)
            return True
        if self._divider_hit(row, col):
            self._dragging = True
            handled = self._set_from_pointer(row, col)
            self._dragging = False
            return handled
        return False

    def _handle_drag(self, row: int, col: int) -> bool:
        if self.disabled or self._divider_coord < 0:
            return False
        self._dragging = True
        try:
            return self._set_from_pointer(row, col)
        finally:
            self._dragging = False

    def _handle_hover(self, row: int, col: int) -> bool:
        hovered = self._divider_hit(row, col)
        changed = hovered != self._divider_hovered
        self._divider_hovered = hovered
        return changed

    # -- keyboard ----------------------------------------------------------
    def _handle_key(self, key: str) -> bool:
        step = 0.05
        base_key = key
        if key.startswith("shift+"):
            step = 0.1
            base_key = key[len("shift+") :]
        axis_columns = self._rendered_axis == "columns"
        if base_key in {"left", "h"}:
            return self.adjust_ratio(-step) if axis_columns else False
        if base_key in {"right", "l"}:
            return self.adjust_ratio(step) if axis_columns else False
        if base_key in {"up", "k"}:
            return self.adjust_ratio(-step) if not axis_columns else False
        if base_key in {"down", "j"}:
            return self.adjust_ratio(step) if not axis_columns else False
        if base_key in {"plus", "+"}:
            return self.adjust_ratio(step)
        if base_key in {"minus", "-"}:
            return self.adjust_ratio(-step)
        if key == "home":
            return self.collapse(0)
        if key == "end":
            return self.collapse(1)
        if key == "1":
            return self.toggle_collapse(0)
        if key == "2":
            return self.toggle_collapse(1)
        if key in {"c", "escape", "0"}:
            return self.collapse(None)
        if key == "r":
            return self.reset_ratio(0.5)
        return super()._handle_key(key)

    # -- accessibility -----------------------------------------------------
    def _percentages(self) -> Tuple[int, int]:
        if self.collapsed_side == 0:
            return 0, 100
        if self.collapsed_side == 1:
            return 100, 0
        first = int(round(self.ratio * 100))
        return first, max(0, 100 - first)

    def aria(self) -> dict:
        info = super().aria()
        info["role"] = "group"
        info["orientation"] = self.orientation
        info["rendered_axis"] = self._rendered_axis
        info["panes"] = [
            {"title": pane.title, "collapsed": self.collapsed_side == index}
            for index, pane in enumerate(self.panes)
        ]
        info["ratio"] = round(self.ratio, 4)
        info["collapsed_side"] = self.collapsed_side
        first, second = self._percentages()
        info["valuetext"] = f"{first}/{second}"
        return info

    def describe(self) -> str:
        label = self.label or self.accessible_label
        first, second = self._percentages()
        names = [pane.title or f"pane {index + 1}" for index, pane in enumerate(self.panes)]
        state_bits = [f"{self.state}", self.orientation, f"{first}/{second}"]
        if self.collapsed_side is not None:
            state_bits.append(f"{names[self.collapsed_side]} collapsed")
        return f"{label}: " + ", ".join(state_bits) + f", {names[0]} | {names[1]}"


SplitPaneWidget = SplitPane

__all__ = ["Pane", "SplitPane", "SplitPaneWidget", "normalize_panes"]
