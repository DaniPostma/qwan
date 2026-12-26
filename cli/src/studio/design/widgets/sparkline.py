"""Sparkline: compact time-series trend line with cursor inspection.

The sparkline scales numeric samples into the theme's nine-level spark glyph
set (Braille-like blocks in Unicode modes, ASCII-safe steps otherwise).  It
supports live snapshots through :meth:`Sparkline.set_data`, a moving window
for streaming series, and keyboard/mouse inspection of individual points.
All colour is resolved from semantic tokens; plain rendering keeps the glyph
shape and numbers.
"""

from __future__ import annotations

import math
import re
from typing import Any, Callable, List, Mapping, Optional, Sequence, Tuple

from .base import Line, Widget
from .theme import display_width


def _to_float(value: Any) -> Optional[float]:
    if isinstance(value, Mapping):
        value = value.get("value", value.get("y", value.get("data")))
    elif isinstance(value, (tuple, list)) and value:
        value = value[0]
    if isinstance(value, bool):
        return float(int(value))
    if isinstance(value, (int, float)):
        number = float(value)
    else:
        try:
            number = float(str(value).strip())
        except Exception:
            return None
    return number if math.isfinite(number) else None


def normalize_spark_values(data: Any) -> List[float]:
    """Coerce a bound value into a list of finite numeric samples."""
    if data is None:
        return []
    if isinstance(data, Mapping):
        data = data.get("values", data.get("data", []))
    if isinstance(data, str):
        tokens = [token for token in re.split(r"[\s,;]+", data.strip()) if token]
        numbers = [_to_float(token) for token in tokens]
        return [number for number in numbers if number is not None]
    if isinstance(data, (int, float, bool)):
        number = _to_float(data)
        return [number] if number is not None else []
    if not isinstance(data, Sequence):
        try:
            data = list(data)
        except Exception:
            return []
    result: List[float] = []
    for item in data:
        number = _to_float(item)
        if number is not None:
            result.append(number)
    return result


def _format_number(value: float) -> str:
    if abs(value - round(value)) < 1e-9:
        return str(int(round(value)))
    return f"{value:.3g}"


class Sparkline(Widget):
    """A responsive nine-level trend sparkline.

    Samples are scaled between ``0``/explicit ``min_value``/``max_value`` or
    the series minimum/maximum.  ``max_points`` limits the window stored for
    display; when the terminal is narrower than the series the visible window
    follows the cursor (latest sample by default).  Left/Right/Home/End move
    the cursor and Enter/Space selects the point; clicking a glyph selects it.
    """

    widget_name = "Sparkline"
    focusable = True

    def __init__(
        self,
        values: Any = None,
        *,
        data: Any = None,
        label: str = "",
        width: Optional[int] = None,
        max_points: Optional[int] = None,
        min_value: Optional[float] = None,
        max_value: Optional[float] = None,
        show_bounds: bool = False,
        show_last: bool = True,
        levels: Optional[Sequence[str]] = None,
        selected: Optional[int] = None,
        on_select: Optional[Callable[..., Any]] = None,
        on_activate: Optional[Callable[..., Any]] = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self.label = str(label)
        if self.label and self._accessible_label is None:
            self._accessible_label = self.label
        self.values: List[float] = normalize_spark_values(values if values is not None else data)
        self.width = width
        self.max_points = max(1, int(max_points)) if max_points is not None else None
        self.min_value = float(min_value) if min_value is not None else None
        self.max_value = float(max_value) if max_value is not None else None
        self.show_bounds = bool(show_bounds)
        self.show_last = bool(show_last)
        self._custom_levels = tuple(str(level) for level in levels) if levels else None
        self._cursor: Optional[int] = int(selected) if selected is not None else None
        self.on_select = on_select
        self.on_activate = on_activate
        self.hover_index: Optional[int] = None
        self._window_start = 0
        self._window_len = 0
        self._bar_start_col = 0
        self._cursor_col: Optional[int] = None
        self._clamp_cursor()

    # -- data API ----------------------------------------------------------
    def set_values(self, values: Any) -> "Sparkline":
        self.values = normalize_spark_values(values)
        if self.max_points is not None:
            self.values = self.values[-self.max_points :]
        self._clamp_cursor()
        self.refresh()
        return self

    def set_data(self, value: Any) -> None:
        self.set_values(value)

    def append(self, value: Any) -> "Sparkline":
        number = _to_float(value)
        if number is not None:
            self.values.append(number)
            if self.max_points is not None:
                self.values = self.values[-self.max_points :]
            if self._cursor is not None:
                self._cursor = min(len(self.values) - 1, self._cursor + 1)
        self.refresh()
        return self

    def clear(self) -> "Sparkline":
        self.values = []
        self._cursor = None
        self.hover_index = None
        self.refresh()
        return self

    def _clamp_cursor(self) -> None:
        if not self.values:
            self._cursor = None
            return
        if self._cursor is not None:
            self._cursor = max(0, min(int(self._cursor), len(self.values) - 1))

    def _effective_cursor(self) -> int:
        if not self.values:
            return -1
        return len(self.values) - 1 if self._cursor is None else max(0, min(self._cursor, len(self.values) - 1))

    @property
    def selected_index(self) -> int:
        return self._effective_cursor()

    def selected_value(self) -> Optional[float]:
        if not self.values:
            return None
        return self.values[self._effective_cursor()]

    def _levels(self) -> Tuple[str, ...]:
        if self._custom_levels:
            return self._custom_levels
        return tuple(self.resolver.spark_levels())

    def _range(self) -> Tuple[float, float]:
        if self.values:
            series_min = min(self.values)
            series_max = max(self.values)
        else:
            series_min = 0.0
            series_max = 1.0
        low = self.min_value if self.min_value is not None else series_min
        high = self.max_value if self.max_value is not None else series_max
        if high < low:
            low, high = high, low
        return low, high

    # -- rendering ---------------------------------------------------------
    def _bar_style(self, *, cursor: bool, hovered: bool) -> str:
        state = self.state
        if state == "disabled":
            return self.style("text_subtle", dim=True)
        if state == "error":
            return self.style("error", bold=True)
        if state == "active":
            return self.style("accent_hover", bold=True, reverse=True)
        if state == "focus":
            if cursor:
                return self.style("focus", bg="selection", bold=True, reverse=True)
            return self.style("accent", bold=True)
        if state == "hover" or hovered:
            return self.style("accent_hover", bold=True)
        if state == "loading":
            return self.style("info")
        if cursor and self._cursor is not None:
            return self.style("accent", bg="selection", bold=True)
        return self.style("accent")

    def _label_prefix(self, outer: int, suffix_width: int) -> Tuple[Line, int]:
        line = Line()
        if self.state == "focus":
            marker = self.resolver.glyph("focus", ">") + " "
            line.add(marker, self.style("focus", bold=True))
        if self.label:
            room = max(1, min(display_width(self.label), max(4, outer // 3 - line.width)))
            if outer - line.width - suffix_width >= room + 2:
                line.add(self.resolver.truncate(self.label, room), self.style("text_muted"))
                line.add(" ")
        return line, line.width

    def _suffix(self, low: float, high: float) -> str:
        parts: List[str] = []
        if self.show_last and self.values:
            parts.append(_format_number(self.values[-1]))
        if self.show_bounds:
            parts.append(f"{_format_number(low)}..{_format_number(high)}")
        return " ".join(parts)

    def _render(self, width: int) -> List[Line]:
        outer = min(int(self.width), width) if self.width is not None else width
        outer = max(1, int(outer))
        if self.state == "loading":
            return self.loading_lines(width)
        if self.state == "error":
            return self.error_lines(width)
        if self.state == "empty" or not self.values:
            return self.empty_lines(width, self.empty_text if self.values or self.state == "empty" else "No samples")

        low, high = self._range()
        levels = self._levels()
        if not levels:
            levels = ("*",)
        cursor_abs = self._effective_cursor()

        # Reserve a small value readout only when it does not crowd the chart.
        suffix = self._suffix(low, high)
        suffix_text = ""
        if suffix:
            probe = Line()
            probe.add(suffix, self.style("text_muted"))
            if outer >= 16 and len(levels) > 0:
                # Decide after prefix width is known; pessimistic reserve.
                if display_width(suffix) + 4 <= outer // 2:
                    suffix_text = suffix
        prefix, prefix_width = self._label_prefix(outer, display_width(suffix_text) + (1 if suffix_text else 0))
        suffix_width = (display_width(suffix_text) + 1) if suffix_text else 0
        budget = max(1, outer - prefix_width - suffix_width)

        count = len(self.values)
        window_start = max(0, cursor_abs - budget + 1) if count > budget else 0
        window_len = min(budget, count - window_start)
        self._window_start = window_start
        self._window_len = window_len

        line = Line()
        for chunk, style in prefix.parts:
            line.add(chunk, style)
        self._bar_start_col = line.width
        highest = high - low
        base_style = self._bar_style(cursor=False, hovered=False)
        for offset in range(window_len):
            absolute = window_start + offset
            value = self.values[absolute]
            if highest <= 0:
                level_index = len(levels) // 2
            else:
                ratio = (value - low) / highest
                level_index = int(round(max(0.0, min(1.0, ratio)) * (len(levels) - 1)))
            glyph = levels[max(0, min(len(levels) - 1, level_index))]
            is_cursor = absolute == cursor_abs
            is_hovered = absolute == self.hover_index
            style = self._bar_style(cursor=is_cursor, hovered=is_hovered) if (is_cursor or is_hovered) else base_style
            line.add(glyph, style)
            if is_cursor:
                self._cursor_col = line.width - 1
        if suffix_text:
            line.add(" ", base_style)
            line.add(suffix_text, self.style("text_muted"))
        return [line.truncate(outer)]

    # -- interaction -------------------------------------------------------
    def _select(self, index: int, *, activate: bool = False) -> bool:
        if not self.values:
            return False
        new_index = max(0, min(int(index), len(self.values) - 1))
        changed = new_index != self._effective_cursor() or self._cursor != new_index
        self._cursor = new_index
        if changed:
            value = self.values[new_index]
            if self.on_select is not None:
                try:
                    self.on_select(value, new_index)
                except TypeError:
                    try:
                        self.on_select(value)
                    except TypeError:
                        self.on_select(new_index)
            self._emit_change(value, new_index)
        if activate:
            value = self.values[new_index]
            if self.on_activate is not None:
                try:
                    self.on_activate(value, new_index)
                except TypeError:
                    try:
                        self.on_activate(value)
                    except TypeError:
                        self.on_activate(new_index)
            self._emit_submit(value, new_index)
        self.refresh()
        return changed or activate

    def _handle_key(self, key: str) -> bool:
        if not self.values:
            return False
        cursor = self._effective_cursor()
        if key in {"left", "k"}:
            return self._select(cursor - 1)
        if key in {"right", "j"}:
            return self._select(cursor + 1)
        if key == "home":
            return self._select(0)
        if key == "end":
            return self._select(len(self.values) - 1)
        if key in {"enter", "space"}:
            return self._select(cursor, activate=True)
        return super()._handle_key(key)

    def _index_at_col(self, col: int) -> Optional[int]:
        if self._window_len <= 0:
            return None
        offset = col - self._bar_start_col
        if 0 <= offset < self._window_len:
            return self._window_start + offset
        return None

    def _handle_click(self, row: int, col: int) -> bool:
        if row != 0:
            return False
        index = self._index_at_col(col)
        if index is None:
            return False
        return self._select(index, activate=False)

    def _handle_hover(self, row: int, col: int) -> bool:
        if row == 0:
            index = self._index_at_col(col)
            if index != self.hover_index:
                self.hover_index = index
                return True
        elif self.hover_index is not None:
            self.hover_index = None
            return True
        return False

    # -- accessibility -----------------------------------------------------
    def aria(self) -> dict:
        info = super().aria()
        low, high = self._range()
        info.update({"role": "img", "count": len(self.values), "min": low, "max": high})
        if self.values:
            info["latest"] = self.values[-1]
            info["valuenow"] = self.selected_value()
            info["valuetext"] = _format_number(float(self.selected_value() or 0.0))
            info["selected_index"] = self._effective_cursor()
        return info

    def describe(self) -> str:
        label = self.label or self.accessible_label
        if not self.values:
            return f"{label}: {self.state}, no samples"
        low, high = self._range()
        cursor = self._effective_cursor()
        return (
            f"{label}: {self.state}, {len(self.values)} samples, "
            f"range {_format_number(low)} to {_format_number(high)}, "
            f"selected {_format_number(self.values[cursor])} ({cursor + 1} of {len(self.values)})"
        )


SparklineWidget = Sparkline

__all__ = ["Sparkline", "SparklineWidget", "normalize_spark_values"]
