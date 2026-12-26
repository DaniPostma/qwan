"""Statistics, histograms, sparklines, heatmaps, previews, export, compare.

All tensor reads go through :mod:`dtype` and are bounds-checked. Large tensors
are deterministically sampled when a maximum sample budget is supplied; full
scans are available by passing ``max_elements=0``.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, Iterator, List, Optional, Sequence, Tuple

from .dtype import (
    DTYPE_I4,
    DTYPE_I8,
    dequantize_samples,
    expected_data_size,
    format_sample_value,
    linear_from_coords,
)
from .errors import TensorSelectionError

SPARK_BLOCKS = "▁▂▃▄▅▆▇█"
GRADIENT_STOPS = (
    (0.0, (30, 58, 138)),
    (0.25, (8, 145, 178)),
    (0.5, (34, 197, 94)),
    (0.75, (234, 179, 8)),
    (1.0, (220, 38, 38)),
)
NAN_COLOR = "#6b7280"
POS_INF_COLOR = "#f43f5e"
NEG_INF_COLOR = "#3b82f6"


def format_bytes(value: int) -> str:
    if value < 1024:
        return "%d B" % value
    units = ["KiB", "MiB", "GiB", "TiB", "PiB"]
    amount = float(value)
    for unit in units:
        amount /= 1024.0
        if amount < 1024.0 or unit == units[-1]:
            return "%.2f %s" % (amount, unit)
    return "%d B" % value


def format_int(value: int) -> str:
    return "{:,}".format(value)


def _clamp(value: float, lo: float, hi: float) -> float:
    if value < lo:
        return lo
    if value > hi:
        return hi
    return value


# ---------------------------------------------------------------------------
# Statistics
# ---------------------------------------------------------------------------


@dataclass
class TensorStats:
    total: int = 0
    finite_count: int = 0
    zero_count: int = 0
    nan_count: int = 0
    pos_inf_count: int = 0
    neg_inf_count: int = 0
    minimum: Optional[float] = None
    maximum: Optional[float] = None
    mean: Optional[float] = None
    variance: Optional[float] = None
    std: Optional[float] = None
    abs_max: Optional[float] = None
    sum_finite: Optional[float] = None
    sampled: bool = False
    sampled_count: int = 0

    def to_dict(self) -> dict:
        return {
            "total": self.total,
            "finite_count": self.finite_count,
            "zero_count": self.zero_count,
            "nan_count": self.nan_count,
            "pos_inf_count": self.pos_inf_count,
            "neg_inf_count": self.neg_inf_count,
            "min": self.minimum,
            "max": self.maximum,
            "mean": self.mean,
            "variance": self.variance,
            "std": self.std,
            "abs_max": self.abs_max,
            "sum": self.sum_finite,
            "sampled": self.sampled,
            "sampled_count": self.sampled_count,
        }


class StatsAccumulator:
    """Streaming statistics accumulator with NaN/Inf separation."""

    def __init__(self) -> None:
        self.total = 0
        self.finite_count = 0
        self.zero_count = 0
        self.nan_count = 0
        self.pos_inf_count = 0
        self.neg_inf_count = 0
        self.minimum: Optional[float] = None
        self.maximum: Optional[float] = None
        self.abs_max: Optional[float] = None
        self.mean: float = 0.0
        self.m2: float = 0.0
        self.sum_finite: float = 0.0

    def add(self, raw_value: Any) -> None:
        self.total += 1
        try:
            value = float(raw_value)
        except (TypeError, ValueError):
            self.nan_count += 1
            return
        if math.isnan(value):
            self.nan_count += 1
            return
        if math.isinf(value):
            if value > 0:
                self.pos_inf_count += 1
            else:
                self.neg_inf_count += 1
            return
        if value == 0.0:
            self.zero_count += 1
        self.finite_count += 1
        self.sum_finite += value
        absolute = abs(value)
        if self.minimum is None or value < self.minimum:
            self.minimum = value
        if self.maximum is None or value > self.maximum:
            self.maximum = value
        if self.abs_max is None or absolute > self.abs_max:
            self.abs_max = absolute
        delta = value - self.mean
        self.mean += delta / self.finite_count
        self.m2 += delta * (value - self.mean)

    def add_many(self, values: Iterable[Any]) -> None:
        for value in values:
            self.add(value)

    def snapshot(self, sampled: bool = False) -> TensorStats:
        if self.finite_count > 0:
            variance = max(0.0, self.m2 / self.finite_count)
            std = math.sqrt(variance)
            mean = self.mean
            sum_finite: Optional[float] = self.sum_finite
        else:
            variance = None
            std = None
            mean = None
            sum_finite = None
        return TensorStats(
            total=self.total,
            finite_count=self.finite_count,
            zero_count=self.zero_count,
            nan_count=self.nan_count,
            pos_inf_count=self.pos_inf_count,
            neg_inf_count=self.neg_inf_count,
            minimum=self.minimum,
            maximum=self.maximum,
            mean=mean,
            variance=variance,
            std=std,
            abs_max=self.abs_max,
            sum_finite=sum_finite,
            sampled=sampled,
            sampled_count=self.total,
        )


def compute_stats(values: Sequence[Any], sampled: bool = False,
                  sampled_count: Optional[int] = None) -> TensorStats:
    acc = StatsAccumulator()
    acc.add_many(values)
    stats = acc.snapshot(sampled=sampled)
    if sampled_count is not None:
        stats.sampled_count = sampled_count
    return stats


def _validate_range(view, start: int, count: Optional[int]) -> Tuple[int, int]:
    total = view.descriptor.numel
    if start < 0:
        raise TensorSelectionError("start index must be >= 0")
    if count is None:
        count = total - start
    if count < 0:
        raise TensorSelectionError("count must be >= 0")
    if start > total or count > total - start:
        raise TensorSelectionError(
            "range [%d, %d) exceeds element count %d" % (start, start + count, total)
        )
    return start, count


def _iter_sample_indices(total: int, max_elements: int) -> List[int]:
    return [(i * total) // max_elements for i in range(max_elements)]


def sample_values(view, start: int = 0, count: Optional[int] = None,
                  max_elements: int = 100_000) -> List[Any]:
    """Decode values for a range, deterministically sampling if needed."""
    start, count = _validate_range(view, start, count)
    if count == 0:
        return []
    if max_elements <= 0 or count <= max_elements:
        return view.samples(start, count)
    out: List[Any] = []
    for offset in _iter_sample_indices(count, max_elements):
        out.append(view.samples(start + offset, 1)[0])
    return out


def tensor_stats(view, start: int = 0, count: Optional[int] = None,
                 max_elements: int = 50_000) -> TensorStats:
    """Compute stats over a range; deterministic sampling above the budget."""
    start, count = _validate_range(view, start, count)
    acc = StatsAccumulator()
    if count == 0:
        return acc.snapshot()
    if max_elements <= 0 or count <= max_elements:
        chunk = 65_536
        position = start
        end = start + count
        while position < end:
            n = min(chunk, end - position)
            acc.add_many(view.samples(position, n))
            position += n
        return acc.snapshot(sampled=False)
    for offset in _iter_sample_indices(count, max_elements):
        acc.add(view.samples(start + offset, 1)[0])
    return acc.snapshot(sampled=True)


# ---------------------------------------------------------------------------
# Histogram and sparkline
# ---------------------------------------------------------------------------


@dataclass
class Histogram:
    bins: List[int]
    edges: List[float]
    minimum: Optional[float]
    maximum: Optional[float]
    finite_count: int
    nan_count: int
    inf_count: int
    out_of_range: int
    explicit_range: bool = False

    @property
    def peak(self) -> int:
        return max(self.bins) if self.bins else 0

    def to_dict(self) -> dict:
        return {
            "bins": list(self.bins),
            "edges": list(self.edges),
            "min": self.minimum,
            "max": self.maximum,
            "finite_count": self.finite_count,
            "nan_count": self.nan_count,
            "inf_count": self.inf_count,
            "out_of_range": self.out_of_range,
        }


def compute_histogram(values: Iterable[Any], bins: int = 32,
                      lo: Optional[float] = None,
                      hi: Optional[float] = None) -> Histogram:
    if bins < 1:
        raise TensorSelectionError("histogram bins must be >= 1")
    finite: List[float] = []
    nan_count = 0
    inf_count = 0
    for raw_value in values:
        try:
            value = float(raw_value)
        except (TypeError, ValueError):
            nan_count += 1
            continue
        if math.isnan(value):
            nan_count += 1
        elif math.isinf(value):
            inf_count += 1
        else:
            finite.append(value)
    explicit = lo is not None or hi is not None
    if finite:
        data_lo = min(finite)
        data_hi = max(finite)
    else:
        data_lo = 0.0
        data_hi = 1.0
    range_lo = data_lo if lo is None else float(lo)
    range_hi = data_hi if hi is None else float(hi)
    if range_hi <= range_lo:
        if range_lo == range_hi:
            pad = abs(range_lo) * 0.05 if range_lo != 0.0 else 1.0
            range_lo -= pad
            range_hi += pad
        else:
            range_lo, range_hi = min(range_lo, range_hi), max(range_lo, range_hi)
    width = (range_hi - range_lo) / bins
    counts = [0] * bins
    out_of_range = 0
    for value in finite:
        if value < range_lo or value > range_hi:
            if explicit:
                out_of_range += 1
                continue
        if value == range_hi:
            index = bins - 1
        else:
            index = int((value - range_lo) / width)
            if index < 0:
                index = 0
            elif index >= bins:
                index = bins - 1
        counts[index] += 1
    edges = [range_lo + i * width for i in range(bins + 1)]
    return Histogram(
        bins=counts,
        edges=edges,
        minimum=range_lo,
        maximum=range_hi,
        finite_count=len(finite) - out_of_range,
        nan_count=nan_count,
        inf_count=inf_count,
        out_of_range=out_of_range,
        explicit_range=explicit,
    )


def tensor_histogram(view, bins: int = 32, start: int = 0,
                     count: Optional[int] = None,
                     max_elements: int = 50_000) -> Histogram:
    values = sample_values(view, start, count, max_elements=max_elements)
    return compute_histogram(values, bins=bins)


def build_histogram_lines(hist: Histogram, width: int = 32,
                          max_rows: int = 16) -> List[str]:
    """Build plain-text horizontal histogram lines (no Rich dependency)."""
    lines: List[str] = []
    bins = list(hist.bins)
    edges = list(hist.edges)
    if not bins:
        return ["No histogram data."]
    max_rows = max(1, max_rows)
    if len(bins) > max_rows:
        group_size = int(math.ceil(len(bins) / float(max_rows)))
        grouped_counts = []
        grouped_edges = [edges[0]]
        for start in range(0, len(bins), group_size):
            grouped_counts.append(sum(bins[start:start + group_size]))
            end_index = min(start + group_size, len(bins))
            grouped_edges.append(edges[end_index])
        bins = grouped_counts
        edges = grouped_edges
    peak = max(bins) if bins else 0
    if peak <= 0:
        peak = 1
    bar_width = max(8, min(width, 60))
    for index, count in enumerate(bins):
        lo = edges[index]
        hi = edges[index + 1] if index + 1 < len(edges) else edges[-1]
        filled = int(round(count * bar_width / peak))
        bar = "█" * filled + " " * (bar_width - filled)
        lines.append(
            "%12.4g %s %s [%.4g, %.4g)" % (lo, bar, format_int(count), lo, hi)
        )
    lines.append(
        "range [%.6g, %.6g]  finite=%s  NaN=%d  Inf=%d  outside=%d"
        % (
            hist.minimum if hist.minimum is not None else 0.0,
            hist.maximum if hist.maximum is not None else 0.0,
            format_int(hist.finite_count),
            hist.nan_count,
            hist.inf_count,
            hist.out_of_range,
        )
    )
    return lines


def sparkline(values: Iterable[Any], width: int = 40) -> str:
    """Map numeric values to an eight-level Unicode sparkline."""
    if width <= 0:
        return ""
    finite = []
    for raw_value in values:
        try:
            value = float(raw_value)
        except (TypeError, ValueError):
            continue
        if math.isfinite(value):
            finite.append(value)
    if not finite:
        return "·" * width
    lo = min(finite)
    hi = max(finite)
    span = hi - lo
    if len(finite) > width:
        reduced = []
        for index in range(width):
            begin = (index * len(finite)) // width
            end = ((index + 1) * len(finite)) // width
            bucket = finite[begin:max(begin + 1, end)]
            reduced.append(sum(bucket) / len(bucket))
        samples = reduced
    else:
        samples = finite
    chars = []
    for value in samples:
        if span <= 0.0:
            level = 3
        else:
            level = int((value - lo) / span * (len(SPARK_BLOCKS) - 1))
            level = max(0, min(len(SPARK_BLOCKS) - 1, level))
        chars.append(SPARK_BLOCKS[level])
    return "".join(chars)


def sparkline_bar(value: float, lo: float, hi: float, width: int = 12) -> str:
    if width <= 0:
        return ""
    if hi <= lo:
        return "█" * width
    fraction = _clamp((value - lo) / (hi - lo), 0.0, 1.0)
    filled = int(round(fraction * width))
    return "█" * filled + "·" * (width - filled)


# ---------------------------------------------------------------------------
# Heatmap / color gradient
# ---------------------------------------------------------------------------


def _hex_to_rgb(color: str) -> Tuple[int, int, int]:
    text = color.lstrip("#")
    return (int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16))


def gradient_rgb(t: float) -> Tuple[int, int, int]:
    t = _clamp(t, 0.0, 1.0)
    for index in range(1, len(GRADIENT_STOPS)):
        left_t, left_rgb = GRADIENT_STOPS[index - 1]
        right_t, right_rgb = GRADIENT_STOPS[index]
        if t <= right_t:
            span = right_t - left_t
            local = 0.0 if span <= 0 else (t - left_t) / span
            return tuple(
                int(round(left_rgb[c] + (right_rgb[c] - left_rgb[c]) * local))
                for c in range(3)
            )
    return GRADIENT_STOPS[-1][1]


def rgb_hex(rgb: Sequence[int]) -> str:
    return "#%02x%02x%02x" % (rgb[0], rgb[1], rgb[2])


def normalized_value(value: Any, lo: float, hi: float) -> Optional[float]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    if hi <= lo:
        return 0.5
    return _clamp((number - lo) / (hi - lo), 0.0, 1.0)


def heatmap_color(value: Any, lo: float, hi: float) -> str:
    """Return a hex color on a cool-to-warm gradient for a value."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return NAN_COLOR
    if math.isnan(number):
        return NAN_COLOR
    if math.isinf(number):
        return POS_INF_COLOR if number > 0 else NEG_INF_COLOR
    t = normalized_value(number, lo, hi)
    return rgb_hex(gradient_rgb(0.5 if t is None else t))


def gradient_char(value: Any, lo: float, hi: float) -> str:
    """Return a 5-level ASCII/Unicode fallback block for text-only output."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "?"
    if math.isnan(number):
        return "N"
    if math.isinf(number):
        return "+" if number > 0 else "-"
    t = normalized_value(number, lo, hi)
    levels = " ░▒▓█"
    index = int(round((0.5 if t is None else t) * (len(levels) - 1)))
    return levels[max(0, min(len(levels) - 1, index))]


@dataclass
class HeatmapPreview:
    slice_index: int
    slice_count: int
    slice_coords: Tuple[int, ...]
    matrix_rows: int
    matrix_cols: int
    row_indices: List[int]
    col_indices: List[int]
    cells: List[List[Any]]
    minimum: Optional[float]
    maximum: Optional[float]
    sampled: bool

    @property
    def display_rows(self) -> int:
        return len(self.cells)

    @property
    def display_cols(self) -> int:
        return len(self.cells[0]) if self.cells else 0


def matrix_dimensions(desc) -> Tuple[int, int]:
    if desc.rank == 1:
        return (1, desc.dims[0])
    return (desc.dims[-2], desc.dims[-1])


def slice_count(desc) -> int:
    if desc.rank <= 2:
        return 1
    total = 1
    for dim in desc.dims[:-2]:
        total *= dim
    return total


def _leading_coords(desc, slice_index: int) -> Tuple[int, ...]:
    lead_dims = desc.dims[:-2]
    if not lead_dims:
        return ()
    rem = slice_index
    coords = [0] * len(lead_dims)
    for axis in range(len(lead_dims) - 1, -1, -1):
        coords[axis] = rem % lead_dims[axis]
        rem //= lead_dims[axis]
    return tuple(coords)


def _value_at_coords(view, coords: Sequence[int]) -> Any:
    desc = view.descriptor
    linear = linear_from_coords(desc.dims, desc.layout, coords)
    return view.samples(linear, 1)[0]


def heatmap_preview(view, max_rows: int = 24, max_cols: int = 64,
                    slice_index: int = 0) -> HeatmapPreview:
    desc = view.descriptor
    if max_rows < 1 or max_cols < 1:
        raise TensorSelectionError("heatmap dimensions must be >= 1")
    total_slices = slice_count(desc)
    if slice_index < 0 or slice_index >= total_slices:
        raise TensorSelectionError(
            "slice index %d is outside [0, %d)" % (slice_index, total_slices)
        )
    rows, cols = matrix_dimensions(desc)
    lead = _leading_coords(desc, slice_index)
    if rows <= max_rows:
        row_indices = list(range(rows))
    else:
        row_indices = sorted({(i * rows) // max_rows for i in range(max_rows)})
    if cols <= max_cols:
        col_indices = list(range(cols))
    else:
        col_indices = sorted({(i * cols) // max_cols for i in range(max_cols)})
    cells: List[List[Any]] = []
    finite_values: List[float] = []
    for row in row_indices:
        cell_row = []
        for col in col_indices:
            if desc.rank == 1:
                coords = (col,)
            else:
                coords = lead + (row, col)
            value = _value_at_coords(view, coords)
            cell_row.append(value)
            try:
                number = float(value)
                if math.isfinite(number):
                    finite_values.append(number)
            except (TypeError, ValueError):
                pass
        cells.append(cell_row)
    lo = min(finite_values) if finite_values else None
    hi = max(finite_values) if finite_values else None
    sampled = len(row_indices) < rows or len(col_indices) < cols
    return HeatmapPreview(
        slice_index=slice_index,
        slice_count=total_slices,
        slice_coords=lead,
        matrix_rows=rows,
        matrix_cols=cols,
        row_indices=row_indices,
        col_indices=col_indices,
        cells=cells,
        minimum=lo,
        maximum=hi,
        sampled=sampled,
    )


# ---------------------------------------------------------------------------
# Samples, raw hex, bit view
# ---------------------------------------------------------------------------


@dataclass
class SampleRow:
    index: int
    coords: Tuple[int, ...]
    raw_hex: str
    bits: str
    value_text: str


def coords_for_index(desc, index: int) -> Tuple[int, ...]:
    from .dtype import coords_from_linear

    return tuple(coords_from_linear(desc.dims, desc.layout, index))


def element_bit_rows(view, start: int = 0, count: int = 16) -> List[SampleRow]:
    desc = view.descriptor
    if start < 0 or count < 0 or start + count > desc.numel:
        raise TensorSelectionError(
            "sample range [%d, %d) exceeds element count %d"
            % (start, start + count, desc.numel)
        )
    values = view.samples(start, count)
    rows = []
    for offset, value in enumerate(values):
        index = start + offset
        raw_hex, bits = view.raw_bits(index)
        rows.append(
            SampleRow(
                index=index,
                coords=coords_for_index(desc, index),
                raw_hex=raw_hex,
                bits=bits,
                value_text=format_sample_value(value, desc.dtype),
            )
        )
    return rows


def sample_rows(view, start: int = 0, count: int = 16) -> List[SampleRow]:
    return element_bit_rows(view, start, count)


@dataclass
class HexRow:
    offset: int
    data: bytes
    hex_text: str
    ascii_text: str


def raw_hexdump(view, byte_offset: int = 0, length: int = 128,
                width: int = 16) -> List[HexRow]:
    desc = view.descriptor
    if width < 1 or width > 64:
        raise TensorSelectionError("hexdump width must be in 1..64")
    if byte_offset < 0 or length < 0 or byte_offset + length > desc.data_size:
        raise TensorSelectionError(
            "hexdump range [%d, %d) exceeds payload size %d"
            % (byte_offset, byte_offset + length, desc.data_size)
        )
    raw = view.raw_bytes(byte_offset, length)
    rows = []
    for position in range(0, len(raw), width):
        chunk = raw[position:position + width]
        hex_text = " ".join("%02x" % byte for byte in chunk)
        ascii_text = "".join(chr(byte) if 32 <= byte < 127 else "." for byte in chunk)
        rows.append(
            HexRow(
                offset=byte_offset + position,
                data=chunk,
                hex_text=hex_text,
                ascii_text=ascii_text,
            )
        )
    return rows


def element_byte_offset(dtype: int, element_index: int) -> int:
    if dtype == DTYPE_I4:
        return element_index // 2
    if dtype in (DTYPE_I8,):
        # i8 is 1 byte; u8 too; guard covered by expected size below.
        return element_index
    from .dtype import dtype_info

    info = dtype_info(dtype)
    return element_index * (info.bits // 8)


# ---------------------------------------------------------------------------
# Export and compare
# ---------------------------------------------------------------------------


def descriptor_to_dict(desc) -> dict:
    return {
        "index": desc.index,
        "name": desc.name,
        "name_str": desc.name_str,
        "dtype": desc.dtype,
        "dtype_name": desc.dtype_name,
        "layout": desc.layout,
        "layout_name": desc.layout_name,
        "rank": desc.rank,
        "shape": list(desc.dims),
        "numel": desc.numel,
        "quant_scheme": desc.quant_scheme,
        "quant_scheme_name": desc.quant_name,
        "quant_axis": desc.quant_axis,
        "quant_group_size": desc.quant_group_size,
        "scale_count": desc.scale_count,
        "zero_point_count": desc.zero_point_count,
        "flags": desc.flags,
        "flag_labels": desc.flag_labels,
        "data_offset": desc.data_offset,
        "data_size": desc.data_size,
        "scales_offset": desc.scales_offset,
        "zero_points_offset": desc.zero_points_offset,
        "data_crc32c": "0x%08X" % desc.data_crc32c,
    }


def export_tensor(view, start: int = 0, count: Optional[int] = None,
                  sample_limit: int = 10_000,
                  include_scales: bool = True,
                  stats_max_elements: int = 50_000) -> dict:
    desc = view.descriptor
    start, count = _validate_range(view, start, count)
    payload = {
        "tensor": descriptor_to_dict(desc),
        "range": {"start": start, "count": count},
        "stats": tensor_stats(
            view, start, count, max_elements=stats_max_elements
        ).to_dict(),
        "scales": list(view.scales) if include_scales else None,
        "zero_points": list(view.zero_points) if include_scales else None,
        "samples": [],
        "sampled": False,
    }
    if count > 0:
        if sample_limit > 0 and count > sample_limit:
            payload["sampled"] = True
            indices = [start + (i * count) // sample_limit for i in range(sample_limit)]
            values = [view.samples(index, 1)[0] for index in indices]
        else:
            indices = list(range(start, start + count))
            values = view.samples(start, count)
        rows = []
        for index, value in zip(indices, values):
            rows.append(
                {
                    "index": index,
                    "coords": list(coords_for_index(desc, index)),
                    "value": value,
                }
            )
        payload["samples"] = rows
    return payload


def export_tensor_json(view, start: int = 0, count: Optional[int] = None,
                       sample_limit: int = 10_000,
                       include_scales: bool = True,
                       stats_max_elements: int = 50_000,
                       indent: Optional[int] = 2) -> str:
    payload = export_tensor(
        view,
        start=start,
        count=count,
        sample_limit=sample_limit,
        include_scales=include_scales,
        stats_max_elements=stats_max_elements,
    )
    return json.dumps(payload, indent=indent, allow_nan=True)


def export_tensor_csv(view, start: int = 0, count: Optional[int] = None,
                      sample_limit: int = 10_000) -> str:
    start, count = _validate_range(view, start, count)
    lines = ["index,coords,value"]
    if count == 0:
        return "\n".join(lines) + "\n"
    if sample_limit > 0 and count > sample_limit:
        indices = [start + (i * count) // sample_limit for i in range(sample_limit)]
        values = [view.samples(index, 1)[0] for index in indices]
    else:
        indices = list(range(start, start + count))
        values = view.samples(start, count)
    desc = view.descriptor
    for index, value in zip(indices, values):
        coords = ";".join(str(c) for c in coords_for_index(desc, index))
        lines.append('%d,"%s",%r' % (index, coords, value))
    return "\n".join(lines) + "\n"


@dataclass
class CompareResult:
    a_name: str
    b_name: str
    a_shape: Tuple[int, ...]
    b_shape: Tuple[int, ...]
    a_dtype: str
    b_dtype: str
    a_quant: str
    b_quant: str
    same_shape: bool
    same_dtype: bool
    same_quant: bool
    same_numel: bool
    compared_count: int
    total_elements: int
    sampled: bool
    mismatches: int
    nan_mismatches: int
    max_abs_diff: Optional[float]
    mean_abs_diff: Optional[float]
    max_rel_diff: Optional[float]
    allclose: bool
    tolerance: float
    rel_tolerance: float
    first_diffs: List[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "a": {
                "name": self.a_name,
                "shape": list(self.a_shape),
                "dtype": self.a_dtype,
                "quant": self.a_quant,
            },
            "b": {
                "name": self.b_name,
                "shape": list(self.b_shape),
                "dtype": self.b_dtype,
                "quant": self.b_quant,
            },
            "same_shape": self.same_shape,
            "same_dtype": self.same_dtype,
            "same_quant": self.same_quant,
            "same_numel": self.same_numel,
            "compared_count": self.compared_count,
            "total_elements": self.total_elements,
            "sampled": self.sampled,
            "mismatches": self.mismatches,
            "nan_mismatches": self.nan_mismatches,
            "max_abs_diff": self.max_abs_diff,
            "mean_abs_diff": self.mean_abs_diff,
            "max_rel_diff": self.max_rel_diff,
            "allclose": self.allclose,
            "tolerance": self.tolerance,
            "rel_tolerance": self.rel_tolerance,
            "first_diffs": list(self.first_diffs),
        }


def compare_tensors(view_a, view_b, max_elements: int = 50_000,
                    tolerance: float = 1e-6,
                    rel_tolerance: float = 1e-5,
                    max_diff_rows: int = 16) -> CompareResult:
    if tolerance < 0 or rel_tolerance < 0:
        raise TensorSelectionError("comparison tolerances must be >= 0")
    if max_diff_rows < 0:
        raise TensorSelectionError("max_diff_rows must be >= 0")
    desc_a = view_a.descriptor
    desc_b = view_b.descriptor
    total = min(desc_a.numel, desc_b.numel)
    if max_elements > 0 and total > max_elements:
        if total == desc_a.numel and total == desc_b.numel:
            indices = _iter_sample_indices(total, max_elements)
        else:
            indices = _iter_sample_indices(total, max_elements)
        sampled = True
    else:
        indices = list(range(total))
        sampled = False
    mismatch_count = 0
    nan_mismatches = 0
    compared = 0
    max_abs: Optional[float] = None
    max_rel: Optional[float] = None
    sum_abs = 0.0
    first_diffs: List[dict] = []
    for index in indices:
        compared += 1
        a = float(view_a.samples(index, 1)[0])
        b = float(view_b.samples(index, 1)[0])
        a_nan = math.isnan(a)
        b_nan = math.isnan(b)
        if a_nan or b_nan:
            if a_nan and b_nan:
                continue
            nan_mismatches += 1
            mismatch_count += 1
            if len(first_diffs) < max_diff_rows:
                first_diffs.append(
                    {"index": index, "a": a, "b": b, "abs_diff": None, "rel_diff": None}
                )
            continue
        if math.isinf(a) or math.isinf(b):
            if a == b:
                continue
            diff = math.inf
            mismatch_count += 1
            if len(first_diffs) < max_diff_rows:
                first_diffs.append(
                    {"index": index, "a": a, "b": b, "abs_diff": diff, "rel_diff": diff}
                )
            if max_abs is None or diff > max_abs:
                max_abs = diff
            if max_rel is None or diff > max_rel:
                max_rel = diff
            continue
        abs_diff = abs(a - b)
        scale = max(abs(a), abs(b))
        rel_diff = abs_diff / scale if scale > 0 else abs_diff
        sum_abs += abs_diff
        if max_abs is None or abs_diff > max_abs:
            max_abs = abs_diff
        if max_rel is None or rel_diff > max_rel:
            max_rel = rel_diff
        limit = tolerance + rel_tolerance * max(abs(a), abs(b))
        if abs_diff > limit:
            mismatch_count += 1
            if len(first_diffs) < max_diff_rows:
                first_diffs.append(
                    {
                        "index": index,
                        "a": a,
                        "b": b,
                        "abs_diff": abs_diff,
                        "rel_diff": rel_diff,
                    }
                )
    same_shape = desc_a.dims == desc_b.dims
    same_dtype = desc_a.dtype == desc_b.dtype
    same_quant = (
        desc_a.quant_scheme == desc_b.quant_scheme
        and desc_a.quant_axis == desc_b.quant_axis
        and desc_a.quant_group_size == desc_b.quant_group_size
    )
    same_numel = desc_a.numel == desc_b.numel
    allclose = (
        same_shape
        and mismatch_count == 0
        and nan_mismatches == 0
        and desc_a.numel == desc_b.numel
        and not sampled
    )
    return CompareResult(
        a_name=desc_a.name,
        b_name=desc_b.name,
        a_shape=desc_a.dims,
        b_shape=desc_b.dims,
        a_dtype=desc_a.dtype_name,
        b_dtype=desc_b.dtype_name,
        a_quant=desc_a.quant_name,
        b_quant=desc_b.quant_name,
        same_shape=same_shape,
        same_dtype=same_dtype,
        same_quant=same_quant,
        same_numel=same_numel,
        compared_count=compared,
        total_elements=total,
        sampled=sampled,
        mismatches=mismatch_count,
        nan_mismatches=nan_mismatches,
        max_abs_diff=max_abs,
        mean_abs_diff=(sum_abs / compared) if compared else None,
        max_rel_diff=max_rel,
        allclose=allclose,
        tolerance=tolerance,
        rel_tolerance=rel_tolerance,
        first_diffs=first_diffs,
    )
