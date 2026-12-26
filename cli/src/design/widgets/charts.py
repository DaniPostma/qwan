"""Charts: sparkline, bar chart and gauge (Rich renderables + Textual widgets)."""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple, Union

from rich.console import Console, ConsoleOptions, Group
from rich.text import Text

from .base import AnimatedWidget
from .progress import EasingFunction, resolve_easing
from .theme import (
    bar_levels,
    blend,
    glyph,
    progress_chars,
    severity_color,
    spark_levels,
    spinner_spec,
    text_width,
    token,
    truncate,
)

Number = Union[int, float]


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        if isinstance(value, bool):
            return float(int(value))
        return float(value)
    except (TypeError, ValueError):
        return default


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


# ---------------------------------------------------------------------------
# Sparkline
# ---------------------------------------------------------------------------


class Sparkline:
    """Pure Rich renderable for a compact single-line sparkline."""

    def __init__(
        self,
        data: Optional[Sequence[Number]] = None,
        *,
        width: Optional[int] = None,
        min_value: Optional[float] = None,
        max_value: Optional[float] = None,
        levels: Optional[Sequence[str]] = None,
        min_color: Optional[str] = None,
        max_color: Optional[str] = None,
        color: Optional[str] = None,
        label: Optional[str] = None,
        show_values: bool = True,
        show_last: bool = True,
        value_format: str = "{:g}",
        loading: bool = False,
        empty: bool = False,
        loading_text: str = "Loading…",
        empty_text: str = "No data",
        loading_frame: Optional[str] = None,
        disabled: bool = False,
        focused: bool = False,
    ) -> None:
        self.data: List[float] = [_safe_float(v) for v in (data or ())]
        self.width = width
        self.min_value = min_value
        self.max_value = max_value
        self.levels = tuple(levels) if levels else spark_levels()
        self.min_color = min_color
        self.max_color = max_color
        self.color = color
        self.label = label
        self.show_values = bool(show_values)
        self.show_last = bool(show_last)
        self.value_format = value_format
        self.loading = bool(loading)
        self.empty = bool(empty)
        self.loading_text = loading_text
        self.empty_text = empty_text
        self.loading_frame = loading_frame
        self.disabled = bool(disabled)
        self.focused = bool(focused)

    def _color_for(self, fraction: float) -> str:
        if self.disabled:
            return token("muted")
        if self.color:
            return self.color
        low = self.min_color or token("info")
        high = self.max_color or token("primary")
        return blend(low, high, _clamp(fraction, 0.0, 1.0))

    def render_spark(self, width: int) -> Text:
        levels = self.levels or spark_levels()
        max_cells = max(1, int(self.width if self.width is not None else width))
        values = list(self.data)
        if len(values) > max_cells:
            values = values[-max_cells:]
        if not values:
            return Text("")
        lo = self.min_value if self.min_value is not None else min(values)
        hi = self.max_value if self.max_value is not None else max(values)
        span = hi - lo
        out = Text()
        for value in values:
            if span <= 0:
                fraction = 0.5
            else:
                fraction = _clamp((value - lo) / span, 0.0, 1.0)
            index = int(round(fraction * (len(levels) - 1)))
            index = max(0, min(len(levels) - 1, index))
            out.append(levels[index], style=self._color_for(fraction))
        return out

    def lines(self, width: int) -> List[Text]:
        total = max(1, int(self.width or width))
        if self.loading:
            frame = self.loading_frame if self.loading_frame is not None else glyph("running")
            line = Text(f"{frame} {self.loading_text}", style=token("primary"))
            line.truncate(total, overflow="ellipsis")
            return [line]
        if self.empty or not self.data:
            line = Text(self.empty_text, style=token("muted"))
            line.truncate(total, overflow="ellipsis")
            return [line]
        line = Text()
        if self.label:
            line.append(f"{self.label} ", style=token("muted") if self.disabled else token("text"))
        spark = self.render_spark(total)
        line.append_text(spark)
        if self.disabled:
            line.stylize("dim")
        if self.show_values:
            lo = self.min_value if self.min_value is not None else min(self.data)
            hi = self.max_value if self.max_value is not None else max(self.data)
            try:
                parts = [
                    self.value_format.format(lo),
                    self.value_format.format(hi),
                ]
                if self.show_last:
                    parts.append(self.value_format.format(self.data[-1]))
                summary = f"  {parts[0]}–{parts[1]} · last {parts[2]}" if self.show_last else f"  {parts[0]}–{parts[1]}"
            except Exception:
                summary = ""
            if summary:
                line.append(summary, style=token("muted"))
        line.truncate(total, overflow="ellipsis")
        return [line]

    def __rich_console__(self, console: Console, options: ConsoleOptions):
        yield Group(*self.lines(options.max_width))

    def __rich_repr__(self):
        yield "points", len(self.data), 0
        yield "label", self.label, None


class SparklineWidget(AnimatedWidget):
    """Textual sparkline widget with live data updates."""

    DEFAULT_CSS = """
    SparklineWidget {
        width: 100%;
        height: auto;
        color: $text;
        background: transparent;
    }
    """

    def __init__(
        self,
        data: Optional[Sequence[Number]] = None,
        *,
        label: Optional[str] = None,
        width: Optional[int] = None,
        min_value: Optional[float] = None,
        max_value: Optional[float] = None,
        min_color: Optional[str] = None,
        max_color: Optional[str] = None,
        color: Optional[str] = None,
        show_values: bool = True,
        show_last: bool = True,
        value_format: str = "{:g}",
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
        self.data: List[float] = [_safe_float(v) for v in (data or ())]
        self.label = label
        self.width = width
        self.min_value = min_value
        self.max_value = max_value
        self.min_color = min_color
        self.max_color = max_color
        self.color = color
        self.show_values = bool(show_values)
        self.show_last = bool(show_last)
        self.value_format = value_format
        self._spinner_frames = spinner_spec("braille")[0] or (glyph("running"),)
        self._frame_index = 0

    def _should_animate(self) -> bool:
        return bool(self.loading)

    def _animation_tick(self) -> None:
        self._frame_index = (self._frame_index + 1) % max(1, len(self._spinner_frames))

    def _current_frame(self) -> str:
        return self._spinner_frames[self._frame_index % len(self._spinner_frames)]

    def set_data(self, data: Optional[Sequence[Number]]) -> None:
        self.data = [_safe_float(v) for v in (data or ())]
        self.refresh(layout=True)

    def append(self, value: Number, *, max_points: Optional[int] = None) -> None:
        self.data.append(_safe_float(value))
        if max_points is not None and max_points > 0 and len(self.data) > max_points:
            self.data = self.data[-max_points:]
        self.refresh()

    def clear(self) -> None:
        self.data.clear()
        self.refresh()

    def renderable(self) -> Sparkline:
        return Sparkline(
            self.data,
            width=self.width,
            min_value=self.min_value,
            max_value=self.max_value,
            min_color=self.min_color,
            max_color=self.max_color,
            color=self.color,
            label=self.label,
            show_values=self.show_values,
            show_last=self.show_last,
            value_format=self.value_format,
            loading=bool(self.loading),
            empty=bool(self.empty),
            loading_text=self.loading_text,
            empty_text=self.empty_text,
            loading_frame=self._current_frame() if self.loading else None,
            disabled=bool(self.disabled),
            focused=bool(self.has_focus),
        )


# ---------------------------------------------------------------------------
# Bar chart
# ---------------------------------------------------------------------------


def _normalize_bar_data(
    data: Optional[Union[Sequence[Any], Mapping[str, Number]]]
) -> List[Tuple[str, float]]:
    entries: List[Tuple[str, float]] = []
    if data is None:
        return entries
    if isinstance(data, Mapping):
        for label, value in data.items():
            entries.append((str(label), _safe_float(value)))
        return entries
    for index, item in enumerate(data):
        if isinstance(item, (tuple, list)) and len(item) >= 2:
            entries.append((str(item[0]), _safe_float(item[1])))
        elif isinstance(item, (tuple, list)) and len(item) == 1:
            entries.append((str(index + 1), _safe_float(item[0])))
        else:
            entries.append((str(index + 1), _safe_float(item)))
    return entries


class BarChart:
    """Pure Rich renderable for a vertical or horizontal bar chart."""

    def __init__(
        self,
        data: Optional[Union[Sequence[Any], Mapping[str, Number]]] = None,
        *,
        orientation: str = "vertical",
        height: int = 8,
        width: Optional[int] = None,
        show_labels: bool = True,
        show_values: bool = True,
        value_format: str = "{:g}",
        max_value: Optional[float] = None,
        color: Optional[str] = None,
        min_color: Optional[str] = None,
        max_color: Optional[str] = None,
        gap: int = 1,
        label: Optional[str] = None,
        loading: bool = False,
        empty: bool = False,
        loading_text: str = "Loading…",
        empty_text: str = "No data",
        loading_frame: Optional[str] = None,
        disabled: bool = False,
        focused: bool = False,
    ) -> None:
        self.data = _normalize_bar_data(data)
        self.orientation = (orientation or "vertical").strip().lower()
        if self.orientation not in ("vertical", "horizontal"):
            self.orientation = "vertical"
        self.height = max(1, int(height))
        self.width = width
        self.show_labels = bool(show_labels)
        self.show_values = bool(show_values)
        self.value_format = value_format
        self.max_value = max_value
        self.color = color
        self.min_color = min_color
        self.max_color = max_color
        self.gap = max(0, int(gap))
        self.label = label
        self.loading = bool(loading)
        self.empty = bool(empty)
        self.loading_text = loading_text
        self.empty_text = empty_text
        self.loading_frame = loading_frame
        self.disabled = bool(disabled)
        self.focused = bool(focused)

    def _format(self, value: float) -> str:
        try:
            return self.value_format.format(value)
        except Exception:
            return f"{value:g}"

    def _color_for(self, fraction: float) -> str:
        if self.disabled:
            return token("muted")
        if self.color:
            return self.color
        low = self.min_color or token("info")
        high = self.max_color or token("primary")
        return blend(low, high, _clamp(fraction, 0.0, 1.0))

    def _scale(self) -> float:
        values = [max(0.0, value) for _label, value in self.data]
        if self.max_value is not None:
            return float(self.max_value) if float(self.max_value) > 0 else 1.0
        peak = max(values) if values else 0.0
        return peak if peak > 0 else 1.0

    def _lines_vertical(self, width: int) -> List[Text]:
        total_width = max(1, int(self.width or width))
        entries = self.data
        max_value = self._scale()
        levels = bar_levels()
        formatted_values = [self._format(value) for _label, value in entries]
        col_widths = []
        for i, (label_text, _value) in enumerate(entries):
            cw = 1
            if self.show_labels:
                cw = max(cw, text_width(label_text))
            if self.show_values:
                cw = max(cw, text_width(formatted_values[i]))
            col_widths.append(cw)
        total_cols = sum(col_widths) + self.gap * max(0, len(entries) - 1)
        lines: List[Text] = []

        if self.show_values:
            row = Text()
            for i, (cw, text) in enumerate(zip(col_widths, formatted_values)):
                style = token("muted") if self.disabled else token("text")
                row.append(text.center(cw), style=style)
                if i < len(entries) - 1:
                    row.append(" " * self.gap)
            row.truncate(total_width, overflow="ellipsis")
            lines.append(row)

        eighths = [max(0.0, value) / max_value * self.height * 8.0 for _label, value in entries]
        for row_index in range(self.height - 1, -1, -1):
            row = Text()
            for i, cw in enumerate(col_widths):
                remaining = eighths[i] - row_index * 8.0
                if remaining >= 8.0:
                    glyph_char = levels[-1]
                elif remaining > 0:
                    idx = int(remaining)
                    idx = max(1, min(len(levels) - 1, idx))
                    glyph_char = levels[idx]
                else:
                    glyph_char = " "
                pad_left = (cw - 1) // 2
                pad_right = cw - 1 - pad_left
                if glyph_char == " ":
                    row.append(" " * cw)
                else:
                    if self.disabled:
                        style = f"{token('muted')} dim"
                    else:
                        fraction = max(0.0, min(1.0, (max(0.0, entries[i][1]) / max_value)))
                        style = self._color_for(fraction)
                    row.append(" " * pad_left)
                    row.append(glyph_char, style=style)
                    row.append(" " * pad_right)
                if i < len(entries) - 1:
                    row.append(" " * self.gap)
            row.truncate(total_width, overflow="ellipsis")
            lines.append(row)

        if self.show_labels:
            row = Text()
            for i, ((label_text, _value), cw) in enumerate(zip(entries, col_widths)):
                style = token("muted") if self.disabled else token("text")
                row.append(label_text.center(cw), style=style)
                if i < len(entries) - 1:
                    row.append(" " * self.gap)
            row.truncate(total_width, overflow="ellipsis")
            lines.append(row)
        return lines

    def _lines_horizontal(self, width: int) -> List[Text]:
        total_width = max(1, int(self.width or width))
        entries = self.data
        max_value = self._scale()
        full_glyph, partials, empty_glyph = progress_chars("block")
        lines: List[Text] = []
        label_width = max((text_width(label_text) for label_text, _v in entries), default=0) if self.show_labels else 0
        value_width = max((text_width(self._format(v)) for _l, v in entries), default=0) if self.show_values else 0
        overhead = label_width + (1 if label_width else 0) + (1 if value_width else 0) + value_width
        bar_width = max(1, total_width - overhead)
        if self.width is not None:
            bar_width = max(1, min(bar_width, int(self.width)))
        for label_text, value in entries:
            line = Text()
            if self.show_labels:
                line.append(label_text.rjust(label_width), style=token("muted") if self.disabled else token("text"))
                line.append(" ")
            fraction = _clamp(max(0.0, value) / max_value, 0.0, 1.0)
            exact = fraction * bar_width
            full_cells = int(exact)
            remainder = exact - full_cells
            full_cells = min(bar_width, full_cells)
            style = self._color_for(fraction)
            line.append(full_glyph * full_cells, style=style)
            used = full_cells
            if remainder > 0 and partials and used < bar_width:
                idx = min(len(partials) - 1, max(0, int(remainder * len(partials))))
                line.append(partials[idx], style=style)
                used += 1
            if used < bar_width:
                line.append(empty_glyph * (bar_width - used), style=token("muted"))
            if self.show_values:
                line.append(" ")
                line.append(self._format(value), style=token("muted") if self.disabled else token("text"))
            if self.disabled:
                line.stylize("dim")
            line.truncate(total_width, overflow="ellipsis")
            lines.append(line)
        return lines

    def lines(self, width: int) -> List[Text]:
        total = max(1, int(self.width or width))
        if self.loading:
            frame = self.loading_frame if self.loading_frame is not None else glyph("running")
            line = Text(f"{frame} {self.loading_text}", style=token("primary"))
            line.truncate(total, overflow="ellipsis")
            return [line]
        if self.empty or not self.data:
            line = Text(self.empty_text, style=token("muted"))
            line.truncate(total, overflow="ellipsis")
            return [line]
        lines: List[Text] = []
        if self.label:
            head = Text(str(self.label), style=token("muted") if self.disabled else token("text"))
            head.truncate(total, overflow="ellipsis")
            lines.append(head)
        if self.orientation == "horizontal":
            lines.extend(self._lines_horizontal(total))
        else:
            lines.extend(self._lines_vertical(total))
        return lines

    def __rich_console__(self, console: Console, options: ConsoleOptions):
        yield Group(*self.lines(options.max_width))

    def __rich_repr__(self):
        yield "bars", len(self.data), 0
        yield "orientation", self.orientation, "vertical"
        yield "height", self.height, 8


class BarChartWidget(AnimatedWidget):
    """Textual bar chart widget (vertical or horizontal)."""

    DEFAULT_CSS = """
    BarChartWidget {
        width: 100%;
        height: auto;
        color: $text;
        background: transparent;
    }
    """

    def __init__(
        self,
        data: Optional[Union[Sequence[Any], Mapping[str, Number]]] = None,
        *,
        orientation: str = "vertical",
        height: int = 8,
        width: Optional[int] = None,
        show_labels: bool = True,
        show_values: bool = True,
        value_format: str = "{:g}",
        max_value: Optional[float] = None,
        color: Optional[str] = None,
        min_color: Optional[str] = None,
        max_color: Optional[str] = None,
        gap: int = 1,
        label: Optional[str] = None,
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
        self.data = _normalize_bar_data(data)
        self.orientation = orientation
        self.height = height
        self.width = width
        self.show_labels = show_labels
        self.show_values = show_values
        self.value_format = value_format
        self.max_value = max_value
        self.color = color
        self.min_color = min_color
        self.max_color = max_color
        self.gap = gap
        self.label = label
        self._spinner_frames = spinner_spec("braille")[0] or (glyph("running"),)
        self._frame_index = 0

    def _should_animate(self) -> bool:
        return bool(self.loading)

    def _animation_tick(self) -> None:
        self._frame_index = (self._frame_index + 1) % max(1, len(self._spinner_frames))

    def _current_frame(self) -> str:
        return self._spinner_frames[self._frame_index % len(self._spinner_frames)]

    def set_data(self, data: Optional[Union[Sequence[Any], Mapping[str, Number]]]) -> None:
        self.data = _normalize_bar_data(data)
        self.refresh(layout=True)

    def set_value(self, label_value: str, value: Number) -> None:
        for i, (label_text, _v) in enumerate(self.data):
            if label_text == str(label_value):
                self.data[i] = (label_text, _safe_float(value))
                self.refresh()
                return
        self.data.append((str(label_value), _safe_float(value)))
        self.refresh(layout=True)

    def renderable(self) -> BarChart:
        return BarChart(
            self.data,
            orientation=self.orientation,
            height=self.height,
            width=self.width,
            show_labels=self.show_labels,
            show_values=self.show_values,
            value_format=self.value_format,
            max_value=self.max_value,
            color=self.color,
            min_color=self.min_color,
            max_color=self.max_color,
            gap=self.gap,
            label=self.label,
            loading=bool(self.loading),
            empty=bool(self.empty),
            loading_text=self.loading_text,
            empty_text=self.empty_text,
            loading_frame=self._current_frame() if self.loading else None,
            disabled=bool(self.disabled),
            focused=bool(self.has_focus),
        )


# ---------------------------------------------------------------------------
# Gauge
# ---------------------------------------------------------------------------


class Gauge:
    """Pure Rich renderable for a gauge/meter with colored zones and needle."""

    def __init__(
        self,
        value: float = 0.0,
        *,
        min_value: float = 0.0,
        max_value: float = 100.0,
        label: Optional[str] = None,
        zones: Optional[Sequence[Tuple[float, str]]] = None,
        show_value: bool = True,
        show_min_max: bool = True,
        show_needle: bool = True,
        value_format: str = "{:g}",
        style: str = "block",
        width: Optional[int] = None,
        empty: bool = False,
        loading: bool = False,
        empty_text: str = "No data",
        loading_text: str = "Loading…",
        loading_frame: Optional[str] = None,
        disabled: bool = False,
        focused: bool = False,
    ) -> None:
        self.value = _safe_float(value)
        self.min_value = _safe_float(min_value)
        self.max_value = _safe_float(max_value)
        if self.max_value <= self.min_value:
            self.max_value = self.min_value + 1.0
        self.label = label
        self.zones: List[Tuple[float, str]] = list(
            zones if zones is not None else ((0.5, "success"), (0.8, "warning"), (1.0, "error"))
        )
        self.show_value = bool(show_value)
        self.show_min_max = bool(show_min_max)
        self.show_needle = bool(show_needle)
        self.value_format = value_format
        self.style = style or "block"
        self.width = width
        self.empty = bool(empty)
        self.loading = bool(loading)
        self.empty_text = empty_text
        self.loading_text = loading_text
        self.loading_frame = loading_frame
        self.disabled = bool(disabled)
        self.focused = bool(focused)

    @property
    def fraction(self) -> float:
        span = self.max_value - self.min_value
        if span <= 0:
            return 0.0
        return _clamp((self.value - self.min_value) / span, 0.0, 1.0)

    def _zone_fraction(self, stop: float) -> float:
        # Stops <= 1 are fractions of the range; larger stops are absolute values.
        if stop <= 1.0:
            return _clamp(float(stop), 0.0, 1.0)
        span = self.max_value - self.min_value
        if span <= 0:
            return 1.0
        return _clamp((float(stop) - self.min_value) / span, 0.0, 1.0)

    def _zone_color(self, fraction: float) -> str:
        if self.disabled:
            return token("muted")
        ordered = sorted(
            ((self._zone_fraction(stop), name) for stop, name in self.zones),
            key=lambda item: item[0],
        )
        for stop, name in ordered:
            if fraction <= stop:
                return severity_color(name)
        if ordered:
            return severity_color(ordered[-1][1])
        return token("primary")

    def _format(self, value: float) -> str:
        try:
            return self.value_format.format(value)
        except Exception:
            return f"{value:g}"

    def lines(self, width: int) -> List[Text]:
        total = max(1, int(self.width or width))
        if self.loading:
            frame = self.loading_frame if self.loading_frame is not None else glyph("running")
            line = Text(f"{frame} {self.loading_text}", style=token("primary"))
            line.truncate(total, overflow="ellipsis")
            return [line]
        if self.empty:
            line = Text(self.empty_text, style=token("muted"))
            line.truncate(total, overflow="ellipsis")
            return [line]
        lines: List[Text] = []
        value_text = self._format(self.value)

        header = Text()
        if self.label:
            header.append(str(self.label), style=token("muted") if self.disabled else token("text"))
        if self.show_value:
            if self.label:
                header.append(" ")
            value_style = token("muted") if self.disabled else self._zone_color(self.fraction)
            header.append(value_text, style=f"bold {value_style}")
        if header.plain:
            header.truncate(total, overflow="ellipsis")
            lines.append(header)

        # Reserve room for value when no header has been printed yet.
        if not header.plain and self.show_value:
            kv = Text(f"{value_text}", style=self._zone_color(self.fraction))
            kv.truncate(total, overflow="ellipsis")
            lines.append(kv)

        full_glyph, partials, empty_glyph = progress_chars(self.style)
        fraction = self.fraction
        exact = fraction * total
        full_cells = min(total, int(exact))
        remainder = exact - full_cells
        bar = Text()
        for cell in range(total):
            cell_fraction = (cell + 0.5) / total
            color = self._zone_color(cell_fraction)
            if cell < full_cells:
                bar.append(full_glyph, style=color)
            elif cell == full_cells and remainder > 0 and partials:
                idx = min(len(partials) - 1, max(0, int(remainder * len(partials))))
                bar.append(partials[idx], style=self._zone_color(fraction))
            else:
                empty_color = f"{token('muted')} dim" if self.disabled else token("muted")
                bar.append(empty_glyph, style=empty_color)
        bar.truncate(total, overflow="ellipsis")
        lines.append(bar)

        if self.show_needle:
            needle_pos = int(round(fraction * max(0, total - 1)))
            needle_pos = max(0, min(total - 1, needle_pos))
            needle = Text(" " * needle_pos, style=token("muted"))
            needle.append(glyph("triangle_up"), style=token("muted") if self.disabled else self._zone_color(fraction))
            needle.truncate(total, overflow="ellipsis")
            lines.append(needle)

        if self.show_min_max:
            lo_text = self._format(self.min_value)
            hi_text = self._format(self.max_value)
            scale = Text()
            scale.append(lo_text, style=token("muted"))
            middle_space = total - text_width(lo_text) - text_width(hi_text)
            if middle_space > 0:
                scale.append(" " * middle_space)
                scale.append(hi_text, style=token("muted"))
            else:
                scale = Text(f"{lo_text} {hi_text}", style=token("muted"))
            scale.truncate(total, overflow="ellipsis")
            lines.append(scale)

        if self.disabled:
            for line in lines:
                line.stylize("dim")
        return lines

    def __rich_console__(self, console: Console, options: ConsoleOptions):
        yield Group(*self.lines(options.max_width))

    def __rich_repr__(self):
        yield "value", self.value, 0.0
        yield "min_value", self.min_value, 0.0
        yield "max_value", self.max_value, 100.0
        yield "style", self.style, "block"


class GaugeWidget(AnimatedWidget):
    """Textual gauge widget with eased value transitions and zones."""

    ANIMATION_INTERVAL = 0.04

    DEFAULT_CSS = """
    GaugeWidget {
        width: 100%;
        height: auto;
        color: $text;
        background: transparent;
    }
    """

    def __init__(
        self,
        value: float = 0.0,
        *,
        min_value: float = 0.0,
        max_value: float = 100.0,
        label: Optional[str] = None,
        zones: Optional[Sequence[Tuple[float, str]]] = None,
        show_value: bool = True,
        show_min_max: bool = True,
        show_needle: bool = True,
        value_format: str = "{:g}",
        style: str = "block",
        width: Optional[int] = None,
        easing: Optional[Union[str, EasingFunction]] = "out_cubic",
        empty: bool = False,
        loading: bool = False,
        empty_text: str = "No data",
        loading_text: str = "Loading…",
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
        self.min_value = _safe_float(min_value)
        self.max_value = _safe_float(max_value)
        if self.max_value <= self.min_value:
            self.max_value = self.min_value + 1.0
        self._target_value = _safe_float(value)
        self._display_value = self._target_value
        self._start_value = self._target_value
        self._animating = False
        self._anim_elapsed = 0.0
        self._anim_duration = 0.3
        self.label = label
        self.zones = zones
        self.show_value = show_value
        self.show_min_max = show_min_max
        self.show_needle = show_needle
        self.value_format = value_format
        self.style = style
        self.width = width
        self.easing = easing
        self._spinner_frames = spinner_spec("braille")[0] or (glyph("running"),)
        self._frame_index = 0

    def _should_animate(self) -> bool:
        return bool(self.loading) or bool(self._animating)

    def _animation_tick(self) -> None:
        if self.loading:
            self._frame_index = (self._frame_index + 1) % max(1, len(self._spinner_frames))
        if self._animating:
            self._anim_elapsed += self.ANIMATION_INTERVAL
            t = _clamp(self._anim_elapsed / max(0.0001, self._anim_duration), 0.0, 1.0)
            fn = resolve_easing(self.easing)
            try:
                eased = _clamp(float(fn(t)), 0.0, 1.0)
            except Exception:
                eased = t
            self._display_value = self._start_value + (self._target_value - self._start_value) * eased
            if t >= 1.0:
                self._display_value = self._target_value
                self._animating = False
                self._anim_elapsed = 0.0

    def _current_frame(self) -> str:
        return self._spinner_frames[self._frame_index % len(self._spinner_frames)]

    @property
    def value(self) -> float:
        return self._display_value

    @value.setter
    def value(self, new_value: float) -> None:
        self.set_value(new_value, animate=False)

    @property
    def fraction(self) -> float:
        span = self.max_value - self.min_value
        if span <= 0:
            return 0.0
        return _clamp((self._display_value - self.min_value) / span, 0.0, 1.0)

    def set_value(
        self,
        value: float,
        *,
        min_value: Optional[float] = None,
        max_value: Optional[float] = None,
        animate: bool = True,
        duration: float = 0.3,
    ) -> None:
        if min_value is not None:
            self.min_value = _safe_float(min_value)
        if max_value is not None:
            self.max_value = _safe_float(max_value)
        if self.max_value <= self.min_value:
            self.max_value = self.min_value + 1.0
        target = _safe_float(value)
        self._target_value = target
        if animate and duration > 0 and abs(target - self._display_value) > 1e-9:
            self._start_value = self._display_value
            self._anim_elapsed = 0.0
            self._anim_duration = max(0.01, float(duration))
            self._animating = True
        else:
            self._start_value = target
            self._display_value = target
            self._animating = False
        self._sync_animation()
        self.refresh()

    def renderable(self) -> Gauge:
        return Gauge(
            self._display_value,
            min_value=self.min_value,
            max_value=self.max_value,
            label=self.label,
            zones=self.zones,
            show_value=self.show_value,
            show_min_max=self.show_min_max,
            show_needle=self.show_needle,
            value_format=self.value_format,
            style=self.style,
            width=self.width,
            empty=bool(self.empty),
            loading=bool(self.loading),
            empty_text=self.empty_text,
            loading_text=self.loading_text,
            loading_frame=self._current_frame() if self.loading else None,
            disabled=bool(self.disabled),
            focused=bool(self.has_focus),
        )


__all__ = [
    "Sparkline",
    "SparklineWidget",
    "BarChart",
    "BarChartWidget",
    "Gauge",
    "GaugeWidget",
]
