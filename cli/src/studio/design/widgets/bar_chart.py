"""BarChart: responsive horizontal bar chart with selectable rows.

Values are normalised into :class:`BarItem` records and drawn with themed
full/track glyphs.  Every bar carries a text value so meaning never depends on
colour.  Narrow terminals drop the label column before the bar, and long bar
lists scroll under ``max_rows`` while keeping the selected row visible.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Callable, Iterable, List, Mapping, Optional, Sequence, Tuple

from .base import Line, Widget
from .theme import display_width


@dataclass
class BarItem:
    """One bar in a :class:`BarChart`."""

    label: str
    value: float = 0.0
    description: str = ""
    tone: str = "accent"
    disabled: bool = False
    data: Any = None


def _to_float(value: Any) -> float:
    if isinstance(value, bool):
        return float(int(value))
    if isinstance(value, (int, float)):
        number = float(value)
    else:
        try:
            number = float(str(value).strip())
        except Exception:
            number = 0.0
    return number if math.isfinite(number) else 0.0


def normalize_bars(data: Any) -> List[BarItem]:
    """Coerce mapping/sequence data into :class:`BarItem` records."""
    if data is None:
        return []
    if isinstance(data, Mapping):
        inner = data.get("bars", data.get("items", data.get("data"))) if (
            "bars" in data or "items" in data or "data" in data
        ) else None
        if inner is not None and not isinstance(inner, (int, float, str)):
            return normalize_bars(inner)
        result: List[BarItem] = []
        for label, value in data.items():
            if isinstance(value, Mapping):
                result.append(
                    BarItem(
                        label=str(value.get("label", label)),
                        value=_to_float(value.get("value", value.get("amount", 0))),
                        description=str(value.get("description", value.get("caption", "")) or ""),
                        tone=str(value.get("tone", value.get("severity", "accent")) or "accent"),
                        disabled=bool(value.get("disabled", False)),
                        data=value.get("data", value),
                    )
                )
            else:
                result.append(BarItem(label=str(label), value=_to_float(value), data=value))
        return result
    if isinstance(data, BarItem):
        return [data]
    if isinstance(data, str):
        return [BarItem(label=data, value=0.0, data=data)]
    if isinstance(data, (int, float)):
        return [BarItem(label="Value", value=_to_float(data), data=data)]
    if not isinstance(data, Sequence):
        try:
            data = list(data)
        except Exception:
            return []
    result = []
    for index, item in enumerate(data):
        if isinstance(item, BarItem):
            result.append(item)
        elif isinstance(item, Mapping):
            label = item.get("label", item.get("name", item.get("key", f"#{index + 1}")))
            result.append(
                BarItem(
                    label=str(label),
                    value=_to_float(item.get("value", item.get("amount", item.get("count", 0)))),
                    description=str(item.get("description", item.get("caption", "")) or ""),
                    tone=str(item.get("tone", item.get("severity", "accent")) or "accent"),
                    disabled=bool(item.get("disabled", False)),
                    data=item.get("data", item),
                )
            )
        elif isinstance(item, (tuple, list)) and item:
            label = str(item[0])
            value = _to_float(item[1]) if len(item) > 1 else 0.0
            tone = str(item[2]) if len(item) > 2 and item[2] else "accent"
            result.append(BarItem(label=label, value=value, tone=tone, data=item))
        elif isinstance(item, (int, float, bool)):
            result.append(BarItem(label=f"#{index + 1}", value=_to_float(item), data=item))
        else:
            label = getattr(item, "label", getattr(item, "name", f"#{index + 1}"))
            result.append(
                BarItem(
                    label=str(label),
                    value=_to_float(getattr(item, "value", 0.0)),
                    description=str(getattr(item, "description", "") or ""),
                    tone=str(getattr(item, "tone", "accent") or "accent"),
                    disabled=bool(getattr(item, "disabled", False)),
                    data=getattr(item, "data", item),
                )
            )
    return result


def _format_number(value: float) -> str:
    if abs(value - round(value)) < 1e-9:
        return str(int(round(value)))
    return f"{value:.3g}"


class BarChart(Widget):
    """Selectable horizontal bar chart.

    Up/Down (or j/k) move the selection, Home/End jump, PageUp/PageDown move
    a page, and Enter/Space activates the selected bar.  Hovering highlights
    the bar under the pointer and clicking selects and activates it.  Bind a
    list/mapping through :meth:`bind` or :meth:`set_data` for live updates.
    """

    widget_name = "BarChart"
    focusable = True

    def __init__(
        self,
        data: Any = None,
        *,
        bars: Any = None,
        label: str = "",
        title: Optional[str] = None,
        width: Optional[int] = None,
        max_value: Optional[float] = None,
        max_rows: Optional[int] = None,
        max_bars: Optional[int] = None,
        show_values: bool = True,
        value_format: Any = None,
        selected: int = 0,
        on_select: Optional[Callable[..., Any]] = None,
        on_activate: Optional[Callable[..., Any]] = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self.label = str(title if title is not None else label)
        if self.label and self._accessible_label is None:
            self._accessible_label = self.label
        self.bars: List[BarItem] = normalize_bars(data if data is not None else bars)
        self.width = width
        self.max_value = float(max_value) if max_value is not None and max_value > 0 else None
        limit = max_rows if max_rows is not None else max_bars
        self.max_rows = max(1, int(limit)) if limit is not None else None
        self.show_values = bool(show_values)
        self.value_format = value_format
        self.selected = max(0, int(selected))
        self.on_select = on_select
        self.on_activate = on_activate
        self.hover_index: Optional[int] = None
        self.scroll_offset = 0
        self._row_start = 1 if self.label else 0
        self._row_indexes: List[int] = []
        self._clamp_selected()

    # -- data API ----------------------------------------------------------
    def set_bars(self, data: Any) -> "BarChart":
        self.bars = normalize_bars(data)
        self._clamp_selected()
        self.hover_index = None
        self._clamp_scroll()
        self.refresh()
        return self

    def set_data(self, value: Any) -> None:
        self.set_bars(value)

    def _first_enabled(self, start: int, step: int = 1) -> int:
        if not self.bars:
            return 0
        index = max(0, min(int(start), len(self.bars) - 1))
        while 0 <= index < len(self.bars) and self.bars[index].disabled:
            index += step
        if index < 0 or index >= len(self.bars):
            return max(0, min(int(start), len(self.bars) - 1))
        return index

    def _clamp_selected(self) -> None:
        if not self.bars:
            self.selected = 0
            self.scroll_offset = 0
            return
        self.selected = max(0, min(int(self.selected), len(self.bars) - 1))
        self.scroll_offset = max(0, min(self.scroll_offset, len(self.bars) - 1))
        self._clamp_scroll()

    def _clamp_scroll(self) -> None:
        total = len(self.bars)
        if self.max_rows is None or total <= self.max_rows:
            self.scroll_offset = 0
            return
        if self.selected < self.scroll_offset:
            self.scroll_offset = self.selected
        elif self.selected >= self.scroll_offset + self.max_rows:
            self.scroll_offset = self.selected - self.max_rows + 1
        self.scroll_offset = max(0, min(self.scroll_offset, total - self.max_rows))

    # -- formatting --------------------------------------------------------
    def _format_value(self, value: float) -> str:
        fmt = self.value_format
        if callable(fmt):
            try:
                return str(fmt(value))
            except Exception:
                pass
        elif isinstance(fmt, str) and fmt:
            try:
                return fmt.format(value)
            except Exception:
                try:
                    return format(value, fmt)
                except Exception:
                    pass
        return _format_number(value)

    def _scale_max(self) -> float:
        if self.max_value is not None:
            return self.max_value
        positives = [bar.value for bar in self.bars if bar.value > 0]
        return max(positives) if positives else 1.0

    # -- rendering ---------------------------------------------------------
    def _tone_style(self, tone: str, state: str) -> str:
        if state == "disabled":
            return self.style("text_subtle", dim=True)
        mapping = {
            "accent": "accent",
            "success": "success",
            "warning": "warning",
            "danger": "error",
            "error": "error",
            "info": "info",
            "muted": "text_muted",
            "neutral": "text_muted",
            "neutral": "text_muted",
        }
        token = mapping.get(tone.lower(), "accent")
        return self.style(token, bold=state in {"focus", "active"})

    def _row_style(self, selected: bool, hovered: bool) -> str:
        state = self.state
        if state == "disabled":
            return self.style("text_subtle", dim=True)
        if selected:
            if state == "focus":
                return self.style("accent", bg="selection", bold=True)
            if state == "active":
                return self.style("accent_hover", bg="accent_soft", bold=True)
            return self.style("accent", bg="accent_soft", bold=True)
        if hovered:
            return self.style("text", bg="hover")
        if state == "hover":
            return self.style("text", bg="hover", bold=True)
        return self.style("text")

    def _render_row(self, index: int, bar: BarItem, label_width: int, bar_width: int, value_width: int) -> Line:
        selected = index == self.selected
        hovered = index == self.hover_index
        row_style = self._row_style(selected, hovered)
        canvas_style = row_style
        if self.state == "disabled":
            canvas_style = self.style("text_subtle", dim=True)

        line = Line()
        if selected:
            marker = self.resolver.glyph("focus", ">") if self.state == "focus" else self.resolver.glyph("selected", ">")
            marker_style = self.style("focus", bold=True) if self.state == "focus" else self.style("accent", bold=True)
            if self.state == "disabled":
                marker_style = self.style("text_subtle", dim=True)
        else:
            marker = " "
            marker_style = row_style
        line.add(f"{marker} ", marker_style)

        if label_width > 0:
            label_text = self.resolver.truncate(bar.label, label_width)
            label_text = self.resolver.pad(label_text, label_width, align="left")
            label_style = self.style("text_subtle", dim=True) if bar.disabled or self.state == "disabled" else row_style
            line.add(label_text, label_style)
            line.add(" ", row_style)

        max_scale = self._scale_max()
        ratio = max(0.0, min(1.0, bar.value / max_scale)) if max_scale > 0 else 0.0
        filled = int(round(ratio * bar_width))
        filled = max(0, min(bar_width, filled))
        full_char = self.resolver.glyph("bar_full", "#")
        track_char = self.resolver.glyph("bar_empty", "-")
        if bar.disabled:
            full_style = self.style("text_subtle", dim=True)
            empty_style = self.style("text_subtle", dim=True)
        else:
            full_style = self._tone_style(bar.tone, self.state)
            if selected and self.state == "focus":
                full_style = self.style("focus", bg="selection", bold=True)
            elif selected:
                full_style = self._tone_style(bar.tone, self.state)
            empty_style = self.style("border_subtle", dim=True)
        if filled:
            line.add(full_char * filled, full_style)
        if bar_width - filled > 0:
            line.add(track_char * (bar_width - filled), empty_style)

        if self.show_values and value_width > 0:
            text = self.resolver.truncate(self._format_value(bar.value), value_width)
            text = self.resolver.pad(text, value_width, align="right")
            value_style = row_style
            if bar.disabled or self.state == "disabled":
                value_style = self.style("text_subtle", dim=True)
            elif selected and self.state == "focus":
                value_style = self.style("focus", bold=True)
            line.add(" " + text, value_style)
        return line

    def _render(self, width: int) -> List[Line]:
        outer = min(int(self.width), width) if self.width is not None else width
        outer = max(1, int(outer))
        self._last_outer_width = outer
        if self.state == "loading":
            return self.loading_lines(width)
        if self.state == "error":
            return self.error_lines(width)
        if self.state == "empty" or not self.bars:
            return self.empty_lines(width, self.empty_text if self.bars or self.state == "empty" else "No data")

        self._clamp_selected()
        lines: List[Line] = []
        if self.label:
            title_style = self.style("text_muted", bold=True)
            lines.append(Line(self.resolver.truncate(self.label, outer), title_style))
        self._row_start = len(lines)

        total = len(self.bars)
        start = 0
        end = total
        if self.max_rows is not None and total > self.max_rows:
            start = max(0, min(self.scroll_offset, total - self.max_rows))
            end = start + self.max_rows
            self.scroll_offset = start
        visible = list(range(start, end))

        marker_width = 2
        value_strings = [self._format_value(bar.value) for bar in self.bars] if self.show_values else []
        max_value_width = max((display_width(text) for text in value_strings), default=0)
        value_width = 0
        if self.show_values and max_value_width:
            value_width = min(max_value_width, max(2, outer // 4))
            if outer < marker_width + value_width + 2:
                value_width = 0
        value_area = value_width + 1 if value_width else 0

        label_width = 0
        max_label = max((display_width(bar.label) for bar in self.bars), default=0)
        if max_label and outer >= 20:
            label_width = min(max_label, max(4, min(outer // 3, outer - marker_width - value_area - 3)))
        remaining = outer - marker_width - label_width - (1 if label_width else 0) - value_area
        bar_width = max(1, remaining)

        self._row_indexes = []
        for row_offset, index in enumerate(visible):
            bar = self.bars[index]
            lines.append(self._render_row(index, bar, label_width, bar_width, value_width))
            self._row_indexes.append(index)

        if self.max_rows is not None and total > self.max_rows:
            footer = Line()
            footer.add(f"{start + 1}-{end} of {total}", self.style("text_muted"))
            if self.state == "focus":
                arrows = self.resolver.glyph("arrow_up", "^") + self.resolver.glyph("arrow_down", "v")
                footer.add(f"  {arrows} move", self.style("text_subtle"))
            lines.append(footer)
        return lines

    # -- interaction -------------------------------------------------------
    def _select(self, index: int, *, activate: bool = False) -> bool:
        if not self.bars:
            return False
        target = max(0, min(int(index), len(self.bars) - 1))
        target = self._first_enabled(target, 1 if target >= self.selected else -1)
        changed = target != self.selected
        self.selected = target
        self._clamp_scroll()
        bar = self.bars[target]
        if changed:
            if self.on_select is not None:
                try:
                    self.on_select(bar, target)
                except TypeError:
                    try:
                        self.on_select(bar)
                    except TypeError:
                        self.on_select(target)
            self._emit_change(bar, target)
        if activate:
            if bar.disabled:
                return changed
            if self.on_activate is not None:
                try:
                    self.on_activate(bar, target)
                except TypeError:
                    try:
                        self.on_activate(bar)
                    except TypeError:
                        self.on_activate(target)
            self._emit_submit(bar, target)
        self.refresh()
        return changed or activate

    def _page_size(self) -> int:
        if self.max_rows:
            return max(1, self.max_rows)
        return max(1, min(10, len(self.bars)))

    def _handle_key(self, key: str) -> bool:
        if not self.bars:
            return False
        if key in {"down", "j"}:
            return self._select(self.selected + 1)
        if key in {"up", "k"}:
            return self._select(self.selected - 1)
        if key == "home":
            return self._select(0)
        if key == "end":
            return self._select(len(self.bars) - 1)
        if key == "pagedown":
            return self._select(self.selected + self._page_size())
        if key == "pageup":
            return self._select(self.selected - self._page_size())
        if key in {"enter", "space"}:
            return self._select(self.selected, activate=True)
        return super()._handle_key(key)

    def _index_at_row(self, row: int) -> Optional[int]:
        offset = row - self._row_start
        if 0 <= offset < len(self._row_indexes):
            return self._row_indexes[offset]
        return None

    def _handle_click(self, row: int, col: int) -> bool:
        index = self._index_at_row(row)
        if index is None or self.bars[index].disabled:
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
        info["count"] = len(self.bars)
        if self.bars:
            bar = self.bars[self.selected]
            info["selected_index"] = self.selected
            info["valuenow"] = bar.value
            info["valuetext"] = f"{bar.label}: {self._format_value(bar.value)}"
        return info

    def describe(self) -> str:
        label = self.label or self.accessible_label
        if not self.bars:
            return f"{label}: {self.state}, no bars"
        bar = self.bars[self.selected]
        return (
            f"{label}: {self.state}, {bar.label} {self._format_value(bar.value)}, "
            f"{self.selected + 1} of {len(self.bars)}"
        )


BarChartWidget = BarChart

__all__ = ["BarChart", "BarChartWidget", "BarItem", "normalize_bars"]
