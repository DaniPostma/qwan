"""Pure Rich chart rendering helpers for the training dashboard.

Charts are drawn with Unicode braille cells at 2x4 sub-cell resolution, with
automatic scaling, log-scale support, legends, and axis labels. Rendering is
pure (no Textual dependency) so it can also be reused for plain Rich output.
"""

from __future__ import annotations

import math
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from rich.text import Text

from .models import MetricPoint, SeriesSpec, fmt_axis, fmt_float, fmt_sci, truncate
from .theme import Theme


_BRAILLE_BASE = 0x2800
# (pixel_x_in_cell, pixel_y_in_cell, bit)
_BRAILLE_DOTS = (
    (0, 0, 0x01),
    (0, 1, 0x02),
    (0, 2, 0x04),
    (0, 3, 0x40),
    (1, 0, 0x08),
    (1, 1, 0x10),
    (1, 2, 0x20),
    (1, 3, 0x80),
)


def _transform(value: float, log_scale: bool) -> Optional[float]:
    if math.isnan(value) or math.isinf(value):
        return None
    if log_scale:
        if value <= 0:
            return None
        return math.log10(value)
    return value


def _nice_bounds(minimum: float, maximum: float, log_scale: bool) -> Tuple[float, float]:
    if math.isnan(minimum) or math.isnan(maximum):
        return 0.0, 1.0
    if minimum == maximum:
        delta = abs(minimum) * 0.1 or 1.0
        minimum -= delta
        maximum += delta
    if log_scale:
        minimum = max(minimum, 1e-12)
    span = maximum - minimum
    pad = span * 0.08
    minimum -= pad
    maximum += pad
    if log_scale:
        minimum = max(minimum, 1e-12)
    return minimum, maximum


def _format_axis_value(transformed: float, log_scale: bool, unit: str = "") -> str:
    if log_scale:
        value = 10.0 ** transformed
        text = fmt_sci(value, 1) if (abs(value) < 1e-3 or abs(value) >= 1e4) else fmt_axis(value)
    else:
        text = fmt_axis(transformed)
    return text


def _format_latest(value: float, unit: str = "") -> str:
    if unit:
        return f"{fmt_float(value, 3)} {unit}"
    return fmt_float(value, 4)


def series_color(spec: SeriesSpec, theme: Theme) -> str:
    return theme.color(spec.color_token, theme.accent)


def render_chart_lines(
    specs: Sequence[Tuple[SeriesSpec, Sequence[MetricPoint]]],
    width: int,
    height: int,
    theme: Theme,
    *,
    log_scale: bool = False,
    show_legend: bool = True,
) -> List[Text]:
    """Render a multi-series line chart into ``height`` Rich Text lines."""
    width = max(12, int(width))
    height = max(4, int(height))
    lines: List[Text] = []

    # Gather finite points and overall ranges.
    cleaned: List[Tuple[SeriesSpec, List[MetricPoint], str]] = []
    all_steps: List[int] = []
    all_values: List[float] = []
    for spec, points in specs:
        usable = [
            p
            for p in points
            if _transform(p.value, log_scale) is not None
        ]
        color = series_color(spec, theme)
        cleaned.append((spec, usable, color))
        for point in usable:
            all_steps.append(point.step)
            all_values.append(float(point.value))

    if not all_steps or not all_values:
        lines.append(Text("waiting for live metrics…", style=theme.dim))
        while len(lines) < height:
            lines.append(Text(""))
        return lines

    transformed_values = [
        value for value in (_transform(v, log_scale) for v in all_values) if value is not None
    ]
    if not transformed_values:
        lines.append(Text("no positive values to plot on log scale", style=theme.warning))
        while len(lines) < height:
            lines.append(Text(""))
        return lines

    min_value = min(transformed_values)
    max_value = max(transformed_values)
    lo, hi = _nice_bounds(min_value, max_value, log_scale)
    step_lo = min(all_steps)
    step_hi = max(all_steps)
    if step_hi <= step_lo:
        step_hi = step_lo + 1

    legend_height = 0
    if show_legend and height >= 6:
        legend_height = 1
        legend = Text()
        for index, (spec, points, color) in enumerate(cleaned):
            if index:
                legend.append("  ")
            latest = points[-1].value if points else None
            legend.append("● ", style=color)
            label = truncate(spec.label, 18)
            legend.append(label, style=theme.muted)
            if latest is not None:
                legend.append(" " + _format_latest(latest, spec.unit), style=f"bold {color}")
        lines.append(legend)
        height -= 1
    else:
        height = max(3, height)

    # Reserve bottom row for x-axis labels.
    plot_rows = max(2, height - 1)
    gutter = 9 if width >= 34 else 7
    plot_cols = max(4, width - gutter)

    # Pixel grid (2 px per column, 4 px per row) storing series index + 1.
    pixel_w = plot_cols * 2
    pixel_h = plot_rows * 4
    grid = [[0] * pixel_w for _ in range(pixel_h)]

    pmax = pixel_w - 1
    qmax = pixel_h - 1

    def to_pixel(step: int, raw_value: float) -> Optional[Tuple[int, int]]:
        transformed = _transform(raw_value, log_scale)
        if transformed is None:
            return None
        x = int(round((step - step_lo) / float(step_hi - step_lo) * pmax))
        y = int(round(qmax - (transformed - lo) / float(hi - lo) * qmax))
        x = max(0, min(pmax, x))
        y = max(0, min(qmax, y))
        return x, y

    def plot_pixel(px: int, py: int, marker: int) -> None:
        if 0 <= px < pixel_w and 0 <= py < pixel_h:
            grid[py][px] = marker

    for series_index, (_spec, points, _color) in enumerate(cleaned):
        marker = series_index + 1
        previous: Optional[Tuple[int, int]] = None
        for point in points:
            pixel = to_pixel(point.step, float(point.value))
            if pixel is None:
                previous = None
                continue
            px, py = pixel
            if previous is not None:
                x0, y0 = previous
                x1, y1 = px, py
                dx = abs(x1 - x0)
                dy = abs(y1 - y0)
                sx = 1 if x0 < x1 else -1
                sy = 1 if y0 < y1 else -1
                err = dx - dy
                guard = 0
                while guard < 4096:
                    guard += 1
                    plot_pixel(x0, y0, marker)
                    if x0 == x1 and y0 == y1:
                        break
                    e2 = 2 * err
                    if e2 > -dy:
                        err -= dy
                        x0 += sx
                    if e2 < dx:
                        err += dx
                        y0 += sy
            else:
                plot_pixel(px, py, marker)
            previous = pixel

    tick_rows = sorted({0, plot_rows // 2, plot_rows - 1})
    tick_values = {
        row: lo + (hi - lo) * (1.0 - row / max(1, plot_rows - 1))
        for row in tick_rows
    }
    axis_labels = {
        row: _format_axis_value(value, log_scale)
        for row, value in tick_values.items()
    }
    gutter = max(gutter, max(len(label) for label in axis_labels.values()) + 2)

    for row in range(plot_rows):
        line = Text(no_wrap=True, overflow="crop")
        label = axis_labels.get(row, "")
        if label:
            line.append(label.rjust(gutter - 2), style=theme.chart_axis)
            line.append(" ┤", style=theme.chart_axis)
        else:
            line.append(" " * gutter, style=theme.chart_axis)
        for col in range(plot_cols):
            bits = 0
            dominant = 0
            for sub_x, sub_y, bit in _BRAILLE_DOTS:
                px = col * 2 + sub_x
                py = row * 4 + sub_y
                if px < pixel_w and py < pixel_h and grid[py][px]:
                    bits |= bit
                    dominant = grid[py][px]
            if bits:
                color = cleaned[min(dominant - 1, len(cleaned) - 1)][2]
                line.append(chr(_BRAILLE_BASE + bits), style=color)
            else:
                # Subtle grid marker on labeled rows.
                line.append("·" if label and col % 2 == 0 else " ", style=theme.chart_grid)
        lines.append(line)

    axis_line = Text(no_wrap=True, overflow="crop")
    axis_line.append(" " * (gutter - 1), style=theme.chart_axis)
    axis_line.append("└", style=theme.chart_axis)
    axis_line.append("─" * max(1, plot_cols - 1), style=theme.chart_axis)
    lines.append(axis_line)

    if len(lines) > height + legend_height:
        lines = lines[: height + legend_height]
    while len(lines) < height + legend_height:
        lines.append(Text(""))
    return lines


def sparkline(
    values: Sequence[float],
    width: int,
    color: str,
    empty_color: str,
) -> Text:
    """Return a compact unicode sparkline for small metric strips."""
    blocks = "▁▂▃▄▅▆▇█"
    data = [v for v in values if not (math.isnan(v) or math.isinf(v))]
    if width <= 0:
        return Text("")
    text = Text()
    if not data:
        text.append(" " * width, style=empty_color)
        return text
    if len(data) > width:
        data = data[-width:]
    lo = min(data)
    hi = max(data)
    if hi == lo:
        chars = [blocks[3]] * len(data)
    else:
        chars = []
        for value in data:
            ratio = (value - lo) / (hi - lo)
            index = int(round(ratio * (len(blocks) - 1)))
            chars.append(blocks[max(0, min(len(blocks) - 1, index))])
    text.append("".join(chars), style=color)
    if len(chars) < width:
        text.append(" " * (width - len(chars)), style=empty_color)
    return text


def render_sparkline_text(
    values: Sequence[float],
    width: int,
    theme: Theme,
    color_token: str = "accent",
) -> Text:
    return sparkline(
        values,
        width,
        theme.color(color_token, theme.accent),
        theme.bar_empty,
    )


__all__ = [
    "series_color",
    "render_chart_lines",
    "sparkline",
    "render_sparkline_text",
]
