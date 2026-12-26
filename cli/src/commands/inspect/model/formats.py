"""Low-level helpers: CRC32C/CRC32, numeric decoding, stats, histogram, heatmap."""

from __future__ import annotations

import math
import struct
from dataclasses import dataclass, field
from typing import Iterable, Sequence

# ---------------------------------------------------------------------------
# CRC tables (docs/spec/qbin-v2.md section 5)
# ---------------------------------------------------------------------------


def _make_table(poly: int) -> tuple[int, ...]:
    table = []
    for i in range(256):
        crc = i
        for _ in range(8):
            crc = (crc >> 1) ^ (poly & -(crc & 1))
        table.append(crc & 0xFFFFFFFF)
    return tuple(table)


_CRC32C_TABLE = _make_table(0x82F63B78)
_CRC32_TABLE = _make_table(0xEDB88320)


def _crc(data: bytes | bytearray | memoryview, table: tuple[int, ...],
         init: int = 0xFFFFFFFF) -> int:
    crc = init
    for byte in data:
        crc = table[(crc ^ byte) & 0xFF] ^ (crc >> 8)
    return crc ^ 0xFFFFFFFF


def crc32c(data: bytes | bytearray | memoryview) -> int:
    return _crc(data, _CRC32C_TABLE) & 0xFFFFFFFF


def crc32(data: bytes | bytearray | memoryview) -> int:
    return _crc(data, _CRC32_TABLE) & 0xFFFFFFFF


def align_up(value: int, alignment: int) -> int:
    if alignment <= 1:
        return value
    return ((value + alignment - 1) // alignment) * alignment


def align64(value: int) -> int:
    return (value + 63) & ~63


# ---------------------------------------------------------------------------
# Dtype helpers
# ---------------------------------------------------------------------------

DTYPE_NAMES = {1: "f32", 2: "f16", 3: "i8", 4: "i4", 5: "i32", 6: "u8"}
DTYPE_CODES = {v: k for k, v in DTYPE_NAMES.items()}
LAYOUT_NAMES = {0: "row-major", 1: "column-major"}
QUANT_NAMES = {0: "none", 1: "per-tensor", 2: "per-channel", 3: "per-group"}


def dtype_name(code: int) -> str:
    return DTYPE_NAMES.get(code, f"dtype{code}")


def layout_name(code: int) -> str:
    return LAYOUT_NAMES.get(code, f"layout{code}")


def quant_name(code: int) -> str:
    return QUANT_NAMES.get(code, f"quant{code}")


def decode_f16(raw: bytes) -> float:
    try:
        return struct.unpack("<e", raw)[0]
    except (struct.error, ValueError):  # pragma: no cover - ancient Python
        half = struct.unpack("<H", raw)[0]
        sign = -1.0 if half & 0x8000 else 1.0
        exp = (half >> 10) & 0x1F
        mant = half & 0x03FF
        if exp == 0:
            return sign * (mant / 1024.0) * (2.0 ** -14)
        if exp == 31:
            return sign * math.inf if mant == 0 else math.nan
        return sign * (1.0 + mant / 1024.0) * (2.0 ** (exp - 15))


def shape_size(shape: Sequence[int]) -> int:
    total = 1
    for dim in shape:
        total *= int(dim)
    return total


def format_number(value: float) -> str:
    if math.isnan(value):
        return "nan"
    if math.isinf(value):
        return "inf" if value > 0 else "-inf"
    av = abs(value)
    if av != 0 and (av >= 1e6 or av < 1e-4):
        return f"{value:.4e}"
    return f"{value:.6g}"


def parse_shape_text(text: str) -> list[int]:
    """Parse a shape like ``[2, 3]`` or ``2x3`` into a list of positive ints."""
    cleaned = text.strip().replace("x", ",").replace("X", ",").replace("×", ",")
    cleaned = cleaned.strip("[]() ")
    if not cleaned:
        return []
    dims: list[int] = []
    for piece in cleaned.split(","):
        piece = piece.strip()
        if not piece:
            continue
        dim = int(piece)
        if dim <= 0:
            raise ValueError("shape dimensions must be positive")
        dims.append(dim)
    return dims


# ---------------------------------------------------------------------------
# Statistics / histogram / heatmap
# ---------------------------------------------------------------------------


@dataclass
class ValueStats:
    count: int = 0
    finite_count: int = 0
    nan_count: int = 0
    inf_count: int = 0
    minimum: float = math.nan
    maximum: float = math.nan
    mean: float = math.nan
    stddev: float = math.nan
    abs_max: float = math.nan
    sum: float = 0.0
    sum_sq: float = 0.0
    zeros: int = 0
    positives: int = 0
    negatives: int = 0

    def as_rows(self) -> list[tuple[str, str]]:
        return [
            ("count", str(self.count)),
            ("min", format_number(self.minimum)),
            ("max", format_number(self.maximum)),
            ("mean", format_number(self.mean)),
            ("std", format_number(self.stddev)),
            ("abs max", format_number(self.abs_max)),
            ("zeros", str(self.zeros)),
            ("positive / negative", f"{self.positives} / {self.negatives}"),
            ("nan / inf", f"{self.nan_count} / {self.inf_count}"),
        ]


def compute_stats(values: Sequence[float]) -> ValueStats:
    stats = ValueStats(count=len(values))
    finite: list[float] = []
    for value in values:
        try:
            fv = float(value)
        except (TypeError, ValueError):
            fv = math.nan
        if math.isnan(fv):
            stats.nan_count += 1
            continue
        if math.isinf(fv):
            stats.inf_count += 1
            continue
        finite.append(fv)
        stats.sum += fv
        stats.sum_sq += fv * fv
        if fv == 0.0:
            stats.zeros += 1
        elif fv > 0:
            stats.positives += 1
        else:
            stats.negatives += 1
    stats.finite_count = len(finite)
    if finite:
        stats.minimum = min(finite)
        stats.maximum = max(finite)
        stats.abs_max = max(abs(stats.minimum), abs(stats.maximum))
        stats.mean = stats.sum / len(finite)
        variance = stats.sum_sq / len(finite) - stats.mean * stats.mean
        stats.stddev = math.sqrt(max(0.0, variance))
    return stats


@dataclass
class Histogram:
    bins: int
    counts: list[int]
    edges: list[float]
    stats: ValueStats
    sampled: int
    total: int
    overflow: int = 0

    @property
    def max_count(self) -> int:
        return max(self.counts) if self.counts else 0

    def as_rows(self) -> list[tuple[str, str, int]]:
        rows = []
        m = max(1, self.max_count)
        for i, count in enumerate(self.counts):
            lo = self.edges[i]
            hi = self.edges[i + 1]
            bar = "#" * int(round(32 * count / m)) if count else ""
            rows.append((f"[{format_number(lo)}, {format_number(hi)})", bar, count))
        return rows


def compute_histogram(values: Sequence[float], bins: int = 24,
                      *, total: int | None = None) -> Histogram:
    bins = max(1, int(bins))
    stats = compute_stats(values)
    finite = [float(v) for v in values if not math.isnan(float(v)) and not math.isinf(float(v))]
    if not finite:
        edges = [0.0] * (bins + 1)
        return Histogram(bins, [0] * bins, edges, stats, len(values),
                         total if total is not None else len(values))
    lo = stats.minimum
    hi = stats.maximum
    counts = [0] * bins
    if lo == hi:
        edges = [lo + (i - bins / 2.0) * 0.5 for i in range(bins + 1)]
        counts[bins // 2] = len(finite)
    else:
        span = hi - lo
        edges = [lo + span * i / bins for i in range(bins + 1)]
        for v in finite:
            idx = int((v - lo) / span * bins)
            if idx >= bins:
                idx = bins - 1
            elif idx < 0:
                idx = 0
            counts[idx] += 1
    return Histogram(bins, counts, edges, stats, len(values),
                     total if total is not None else len(values))


def downsample_stride(total: int, limit: int) -> int:
    if limit <= 0 or total <= limit:
        return 1
    return max(1, (total + limit - 1) // limit)


HEATMAP_RAMP = " .:-=+*#%@"


def heatmap_rows(values: Sequence[float], shape: Sequence[int], *,
                 max_cols: int = 32, max_rows: int = 16) -> list[list[float]]:
    """Arrange values into a 2D grid suitable for a text heatmap.

    Multi-dimensional shapes beyond 2D flatten their trailing dimensions into
    columns. Large grids are downsampled deterministically.
    """
    if not values:
        return []
    dims = [int(d) for d in shape if int(d) > 0]
    if not dims:
        dims = [len(values)]
    if len(dims) == 1:
        rows, cols = 1, dims[0]
    elif len(dims) == 2:
        rows, cols = dims[0], dims[1]
    else:
        rows = dims[0]
        cols = shape_size(dims[1:])
    usable = min(len(values), rows * cols)
    rows = max(1, min(rows, (usable + cols - 1) // max(1, cols)))
    # Guard against malformed shape metadata.
    if rows * cols > usable and rows > 1:
        rows = max(1, usable // max(1, cols))
    col_stride = max(1, (cols + max_cols - 1) // max_cols)
    row_stride = max(1, (rows + max_rows - 1) // max_rows)
    grid: list[list[float]] = []
    for r in range(0, rows, row_stride):
        row_vals: list[float] = []
        base = r * cols
        for c in range(0, cols, col_stride):
            idx = base + c
            if idx < len(values):
                row_vals.append(float(values[idx]))
            else:
                row_vals.append(math.nan)
        if row_vals:
            grid.append(row_vals)
    return grid


def heatmap_ramp_char(grid: Sequence[Sequence[float]]) -> tuple[list[str], float, float]:
    finite = [v for row in grid for v in row if not math.isnan(v) and not math.isinf(v)]
    if not finite:
        return [" " * len(row) for row in grid], 0.0, 0.0
    lo = min(finite)
    hi = max(finite)
    span = (hi - lo) or 1.0
    lines: list[str] = []
    for row in grid:
        chars = []
        for v in row:
            if math.isnan(v):
                chars.append("?")
            elif math.isinf(v):
                chars.append("!" if v > 0 else "-")
            else:
                pos = int((v - lo) / span * (len(HEATMAP_RAMP) - 1))
                pos = max(0, min(len(HEATMAP_RAMP) - 1, pos))
                chars.append(HEATMAP_RAMP[pos])
        lines.append("".join(chars))
    return lines, lo, hi


def heatmap_color_rows(grid: Sequence[Sequence[float]]):
    """Yield rich (char, value) tuples rows for colored rendering."""
    return [[(v, v) for v in row] for row in grid]


def hexdump(data: bytes, *, width: int = 16, max_bytes: int = 1024,
            base_offset: int = 0) -> list[str]:
    """Return a classic hex + ASCII preview of ``data``."""
    lines: list[str] = []
    view = data[:max_bytes]
    for pos in range(0, len(view), width):
        chunk = view[pos:pos + width]
        hex_part = " ".join(f"{b:02x}" for b in chunk)
        ascii_part = "".join(chr(b) if 32 <= b < 127 else "." for b in chunk)
        hex_part = hex_part.ljust(width * 3 - 1)
        lines.append(f"{base_offset + pos:08x}  {hex_part}  |{ascii_part}|")
    if len(data) > max_bytes:
        lines.append(f"... ({len(data) - max_bytes} more bytes; showing first {max_bytes})")
    return lines


def format_bytes(n: int) -> str:
    units = ["B", "KiB", "MiB", "GiB", "TiB"]
    value = float(n)
    for unit in units:
        if value < 1024.0 or unit == units[-1]:
            if unit == "B":
                return f"{int(value)} B"
            return f"{value:.2f} {unit}"
        value /= 1024.0
    return f"{n} B"


def signed_nibble(value: int) -> int:
    value &= 0xF
    return value - 16 if value >= 8 else value


__all__ = [
    "crc32c", "crc32", "align_up", "align64", "DTYPE_NAMES", "DTYPE_CODES",
    "LAYOUT_NAMES", "QUANT_NAMES", "dtype_name", "layout_name", "quant_name",
    "decode_f16", "shape_size", "format_number", "parse_shape_text",
    "ValueStats", "compute_stats", "Histogram", "compute_histogram",
    "downsample_stride", "HEATMAP_RAMP", "heatmap_rows", "heatmap_ramp_char",
    "hexdump", "format_bytes", "signed_nibble",
]
