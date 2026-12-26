"""Terminal chart primitives: sparklines and multi-series block plots.

Pure-text rendering built on Rich ``Text`` (no plotting dependency). The block
plot uses a 2x4-dot Braille canvas under Unicode terminals and degrades to an
ASCII cell plot when ``unicode=False``. Non-finite values (NaN from diverged
runs) are treated as gaps rather than breaking the scale.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Iterable, Sequence

from rich.text import Text

SPARK_GLYPHS = " \u2581\u2582\u2583\u2584\u2585\u2586\u2587\u2588"
SPARK_GLYPHS_ASCII = " ._-=+*#@"
PROGRESS_GLYPHS = ("\u2588", "\u2591")
PROGRESS_GLYPHS_ASCII = ("#", "-")

_BRAILLE_BASE = 0x2800
_BRAILLE_BITS = (
    (0x01, 0x08),
    (0x02, 0x10),
    (0x04, 0x20),
    (0x40, 0x80),
)

ASCII_MARKERS = "*+xo#@%&"


@dataclass
class ChartSeries:
    label: str
    points: list[tuple[float, float]] = field(default_factory=list)
    color: str = "bright_cyan"

    @classmethod
    def from_points(cls, label: str, points: Iterable[tuple[float, float]], color: str = "bright_cyan") -> "ChartSeries":
        return cls(label=label, points=[(float(x), float(y)) for x, y in points], color=color)


def _finite(value: float) -> bool:
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def downsample(values: Sequence[float], width: int) -> list[float]:
    """Evenly downsample a sequence to at most ``width`` samples."""
    if width <= 0:
        return []
    vals = list(values)
    if len(vals) <= width:
        return vals
    if width == 1:
        return [vals[-1]]
    out: list[float] = []
    span = len(vals) - 1
    for i in range(width):
        idx = int(round(i * span / (width - 1)))
        out.append(vals[idx])
    return out


def sparkline(
    values: Sequence[float],
    width: int | None = None,
    *,
    glyphs: str | None = None,
    unicode: bool = True,
    min_value: float | None = None,
    max_value: float | None = None,
    missing: str = " ",
) -> str:
    """Render a one-line sparkline, preserving NaNs as gaps."""
    if width is not None:
        if width <= 0:
            return ""
        values = downsample(values, width)
    vals = list(values)
    if not vals:
        return ""
    glyph_set = glyphs if glyphs is not None else (SPARK_GLYPHS if unicode else SPARK_GLYPHS_ASCII)
    levels = len(glyph_set) - 1
    finite_vals = [float(v) for v in vals if _finite(v)]
    if not finite_vals:
        return missing * len(vals)
    lo = min(finite_vals) if min_value is None else float(min_value)
    hi = max(finite_vals) if max_value is None else float(max_value)
    if hi <= lo:
        hi = lo + 1.0
    out: list[str] = []
    for value in vals:
        if not _finite(value):
            out.append(missing)
            continue
        norm = (float(value) - lo) / (hi - lo)
        idx = int(round(max(0.0, min(1.0, norm)) * levels))
        out.append(glyph_set[idx])
    return "".join(out)


def sparkline_text(
    values: Sequence[float],
    width: int | None = None,
    *,
    color: str = "bright_cyan",
    unicode: bool = True,
) -> Text:
    return Text(sparkline(values, width, unicode=unicode), style=color)


def progress_bar(
    fraction: float,
    width: int = 20,
    *,
    unicode: bool = True,
    clamp: bool = True,
) -> str:
    """Render a compact progress bar as plain text (no brackets)."""
    width = max(1, int(width))
    frac = float(fraction) if _finite(fraction) else 0.0
    if clamp:
        frac = max(0.0, min(1.0, frac))
    full_char, empty_char = PROGRESS_GLYPHS if unicode else PROGRESS_GLYPHS_ASCII
    filled = int(round(frac * width))
    filled = max(0, min(width, filled))
    return full_char * filled + empty_char * (width - filled)


def progress_bar_text(
    fraction: float,
    width: int = 20,
    *,
    color: str = "bright_cyan",
    empty_color: str = "grey30",
    unicode: bool = True,
) -> Text:
    width = max(1, int(width))
    frac = float(fraction) if _finite(fraction) else 0.0
    frac = max(0.0, min(1.0, frac))
    filled = max(0, min(width, int(round(frac * width))))
    full_char, empty_char = PROGRESS_GLYPHS if unicode else PROGRESS_GLYPHS_ASCII
    text = Text()
    if filled:
        text.append(full_char * filled, style=color)
    if filled < width:
        text.append(empty_char * (width - filled), style=empty_color)
    return text


def _fmt_axis(value: float) -> str:
    if not _finite(value):
        return "-"
    if value == 0:
        return "0"
    absolute = abs(value)
    if absolute >= 10000 or absolute < 0.001:
        return f"{value:.1e}"
    if absolute >= 100:
        return f"{value:.0f}"
    if absolute >= 10:
        return f"{value:.1f}"
    return f"{value:.3f}".rstrip("0").rstrip(".")


def _transform(value: float, scale: str) -> float | None:
    if not _finite(value):
        return None
    if scale == "log":
        if value <= 0:
            return None
        return math.log10(value)
    return float(value)


def _braille_canvas_set(canvas: list[list[int]], owners: list[list[int | None]], px: int, py: int, owner: int, width: int, height: int) -> None:
    if px < 0 or py < 0 or px >= width or py >= height:
        return
    cx = px // 2
    cy = py // 4
    bit = _BRAILLE_BITS[py % 4][px % 2]
    canvas[cy][cx] |= bit
    current = owners[cy][cx]
    if current is None:
        owners[cy][cx] = owner


def _line_pixels(x0: int, y0: int, x1: int, y1: int) -> Iterable[tuple[int, int]]:
    dx = abs(x1 - x0)
    dy = abs(y1 - y0)
    sx = 1 if x0 < x1 else -1
    sy = 1 if y0 < y1 else -1
    err = dx - dy
    x, y = x0, y0
    while True:
        yield x, y
        if x == x1 and y == y1:
            break
        e2 = 2 * err
        if e2 > -dy:
            err -= dy
            x += sx
        if e2 < dx:
            err += dx
            y += sy


def _compute_domains(
    series: list[ChartSeries],
    scale: str,
) -> tuple[float, float, float, float] | None:
    xs: list[float] = []
    ys: list[float] = []
    for item in series:
        for x, y in item.points:
            if not _finite(x) or not _finite(y):
                continue
            ty = _transform(float(y), scale)
            if ty is None:
                continue
            xs.append(float(x))
            ys.append(ty)
    if not ys or not xs:
        return None
    x_min, x_max = min(xs), max(xs)
    y_min, y_max = min(ys), max(ys)
    if x_max <= x_min:
        x_max = x_min + 1.0
    if y_max <= y_min:
        pad = max(abs(y_min) * 0.05, 0.001)
        y_min -= pad
        y_max += pad
    else:
        pad = (y_max - y_min) * 0.05
        y_min -= pad
        y_max += pad
    return x_min, x_max, y_min, y_max


def _unscale(value: float, scale: str) -> float:
    if scale == "log":
        return 10.0 ** value
    return value


def _legend_line(series: list[ChartSeries], unicode: bool = True) -> Text:
    text = Text()
    marker = "\u25a0" if unicode else "*"
    for index, item in enumerate(series):
        if index:
            text.append("  ")
        text.append(marker, style=item.color)
        text.append(f" {item.label}", style="grey62")
    return text


def block_plot(
    series: Sequence[ChartSeries],
    width: int = 80,
    height: int = 12,
    *,
    scale: str = "linear",
    unicode: bool = True,
    legend: bool = True,
    empty_message: str = "No metric data yet",
) -> list[Text]:
    """Render one or more line series as a Braille/ASCII block plot.

    Returns a list of Rich ``Text`` lines of at most ``width`` columns and at
    most ``height`` rows (including x-axis labels and optional legend row).
    """
    width = max(24, int(width))
    height = max(5, int(height))
    all_series = [s for s in series if s.points]
    if not all_series:
        return [Text(empty_message, style="grey62")]

    domains = _compute_domains(all_series, scale)
    if domains is None:
        return [Text(empty_message, style="grey62")]
    x_min, x_max, y_min, y_max = domains

    top_label = _unscale(y_max, scale)
    mid_label = _unscale((y_min + y_max) / 2.0, scale)
    bottom_label = _unscale(y_min, scale)
    y_labels = [_fmt_axis(top_label), _fmt_axis(mid_label), _fmt_axis(bottom_label)]
    gutter = max(len(label) for label in y_labels) + 1

    plot_height = height - 1  # reserve bottom row for x labels
    if legend:
        plot_height -= 1
    plot_height = max(3, plot_height)
    plot_cols = max(12, width - gutter)

    x_label_left = _fmt_axis(x_min).replace("e+", "e")
    x_label_right = _fmt_axis(x_max).replace("e+", "e")
    x_mid = (x_min + x_max) / 2.0
    x_label_mid = _fmt_axis(x_mid)

    def map_x(x: float) -> int:
        return int(round((x - x_min) / (x_max - x_min) * (plot_cols - 1)))

    def map_y(y: float) -> int:
        value = _transform(y, scale)
        assert value is not None
        frac = (value - y_min) / (y_max - y_min)
        return int(round(frac * (plot_height - 1)))

    lines: list[Text] = []
    if legend and len(all_series) > 0:
        lines.append(_legend_line(all_series, unicode=unicode))

    if unicode:
        pw = plot_cols * 2
        ph = plot_height * 4
        canvas = [[0] * plot_cols for _ in range(plot_height)]
        owners: list[list[int | None]] = [[None] * plot_cols for _ in range(plot_height)]
        for owner, item in enumerate(all_series):
            prev: tuple[int, int] | None = None
            for x, y in item.points:
                if not _finite(x) or not _finite(y):
                    prev = None
                    continue
                ty = _transform(float(y), scale)
                if ty is None:
                    prev = None
                    continue
                px = int(round((float(x) - x_min) / (x_max - x_min) * (pw - 1)))
                py = (ph - 1) - int(round((ty - y_min) / (y_max - y_min) * (ph - 1)))
                if prev is None:
                    _braille_canvas_set(canvas, owners, px, py, owner, pw, ph)
                else:
                    for lx, ly in _line_pixels(prev[0], prev[1], px, py):
                        _braille_canvas_set(canvas, owners, lx, ly, owner, pw, ph)
                prev = (px, py)
        for row in range(plot_height):
            text = Text()
            if row == 0:
                label = y_labels[0]
            elif row == plot_height // 2:
                label = y_labels[1]
            elif row == plot_height - 1:
                label = y_labels[2]
            else:
                label = ""
            text.append(label.rjust(gutter - 1) + " ", style="grey54")
            for col in range(plot_cols):
                bits = canvas[row][col]
                glyph = chr(_BRAILLE_BASE + bits) if bits else " "
                owner = owners[row][col]
                style = all_series[owner].color if owner is not None else ""
                text.append(glyph, style=style)
            lines.append(text)
    else:
        markers = [ASCII_MARKERS[i % len(ASCII_MARKERS)] for i in range(len(all_series))]
        grid = [[" "] * plot_cols for _ in range(plot_height)]
        for owner, item in enumerate(all_series):
            marker = markers[owner]
            prev: tuple[int, int] | None = None
            for x, y in item.points:
                if not _finite(x) or not _finite(y):
                    prev = None
                    continue
                ty = _transform(float(y), scale)
                if ty is None:
                    prev = None
                    continue
                gx = map_x(float(x))
                gy = (plot_height - 1) - map_y(float(y))
                gx = max(0, min(plot_cols - 1, gx))
                gy = max(0, min(plot_height - 1, gy))
                if prev is None:
                    grid[gy][gx] = marker
                else:
                    for lx, ly in _line_pixels(prev[0], prev[1], gx, gy):
                        if 0 <= lx < plot_cols and 0 <= ly < plot_height:
                            grid[ly][lx] = marker
                prev = (gx, gy)
        for row in range(plot_height):
            if row == 0:
                label = y_labels[0]
            elif row == plot_height // 2:
                label = y_labels[1]
            elif row == plot_height - 1:
                label = y_labels[2]
            else:
                label = ""
            text = Text()
            text.append(label.rjust(gutter - 1) + " ", style="grey54")
            line_chars = "".join(grid[row])
            # Colour cells by series marker for legibility.
            marker_to_series = {markers[i]: all_series[i] for i in range(len(all_series))}
            for char in line_chars:
                item = marker_to_series.get(char)
                text.append(char, style=item.color if item else "")
            lines.append(text)

    # X-axis label row.
    label_row = Text()
    label_row.append(" " * gutter, style="grey54")
    available = plot_cols
    left = x_label_left
    right = x_label_right
    middle = x_label_mid
    if len(left) + len(right) + len(middle) + 4 <= available:
        inner = available - len(left) - len(right)
        gap = max(1, (inner - len(middle)) // 2)
        label_row.append(left, style="grey54")
        label_row.append(" " * gap)
        label_row.append(middle, style="grey54")
        label_row.append(" " * max(1, inner - len(middle) - gap))
        label_row.append(right, style="grey54")
    else:
        remaining = max(0, available - len(left) - len(right))
        label_row.append(left)
        label_row.append(" " * remaining)
        label_row.append(right)
    lines.append(label_row)
    return lines


def line_plot(
    series: Sequence[ChartSeries],
    width: int = 80,
    height: int = 12,
    *,
    scale: str = "linear",
    unicode: bool = True,
    legend: bool = True,
) -> str:
    """Plain-string convenience wrapper around :func:`block_plot`."""
    from rich.console import Console

    console = Console(width=max(24, width), force_terminal=False, color_system=None)
    with console.capture() as capture:
        for line in block_plot(series, width, height, scale=scale, unicode=unicode, legend=legend):
            console.print(line, end="\n")
    return capture.get().rstrip("\n")


def bar_series(
    values: Sequence[float],
    width: int = 40,
    *,
    unicode: bool = True,
    color: str = "bright_cyan",
) -> Text:
    """Horizontal bar helper for compare tables / checkpoint sizes."""
    vals = [float(v) for v in values if _finite(v)]
    peak = max(vals) if vals and max(vals) > 0 else 1.0
    full, empty = PROGRESS_GLYPHS if unicode else PROGRESS_GLYPHS_ASCII
    text = Text()
    for value in values:
        frac = max(0.0, min(1.0, (float(value) if _finite(value) else 0.0) / peak))
        filled = int(round(frac * width))
        text.append(full * filled, style=color)
        text.append(empty * (width - filled), style="grey30")
        text.append("\n")
    return text
