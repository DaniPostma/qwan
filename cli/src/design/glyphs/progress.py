"""Progress blocks, sparkline helpers and block-character ramps."""

from __future__ import annotations

from typing import List, Optional, Sequence, Tuple, Union

BLOCKS_EIGHTHS: Tuple[str, ...] = (" ", "▏", "▎", "▍", "▌", "▋", "▊", "▉", "█")
BLOCKS_EIGHTHS_ASCII: Tuple[str, ...] = (" ", ":", ":", ":", "=", "=", "#", "#", "#")
BLOCKS_FULL: Tuple[str, ...] = (" ", "░", "▒", "▓", "█")
SHADES: Tuple[str, ...] = (" ", "░", "▒", "▓", "█")
SPARK_CHARS: Tuple[str, ...] = ("▁", "▂", "▃", "▄", "▅", "▆", "▇", "█")
SPARK_CHARS_ASCII: Tuple[str, ...] = ("_", "_", ".", ".", "-", "-", "+", "#")
VERTICAL_BLOCKS: Tuple[str, ...] = ("▁", "▂", "▃", "▄", "▅", "▆", "▇", "█")
QUADRANTS: Tuple[str, ...] = (" ", "▘", "▝", "▀", "▖", "▌", "▞", "▛", "▗", "▚", "▐", "▜", "▄", "▙", "▟", "█")

UNICODE_RAMP_BLOCKS = " ░▒▓█"
ASCII_RAMP_BLOCKS = " .:-=+*#%@"
UNICODE_DENSITY_RAMP = " ▁▂▃▄▅▆▇█"
ASCII_DENSITY_RAMP = " .:-=+*#%"

PROGRESS_STYLES = ("block", "shade", "solid", "line", "ascii")


def _mode(mode: str, glyphset=None) -> str:
    if glyphset is not None:
        return glyphset.mode
    return "ascii" if str(mode).lower() in ("ascii", "plain") else "unicode"


def _clamp01(ratio: float) -> float:
    try:
        value = float(ratio)
    except (TypeError, ValueError):
        return 0.0
    if value != value:  # NaN
        return 0.0
    return max(0.0, min(1.0, value))


def progress_parts(ratio: float, style: str = "block", mode: str = "unicode") -> Tuple[str, str, str]:
    """Return ``(filled, partial, empty)`` glyphs for a progress style."""
    if _mode(mode) == "ascii" or style == "ascii":
        return ("#", ":", ".")
    if style == "shade":
        return ("█", "▒", "░")
    if style == "solid":
        return ("█", "", "░")
    if style == "line":
        return ("━", "─", "─")
    return ("█", "▏▎▍▌▋▊▉", " ")


def progress_bar(
    ratio: float,
    width: int = 24,
    mode: str = "unicode",
    style: str = "block",
    show_percent: bool = False,
    glyphset=None,
) -> str:
    """Render a horizontal progress bar using block characters.

    See :meth:`GlyphSet.progress_bar` for the glyphset-bound variant (which
    also supports gradient palettes).
    """
    if glyphset is not None:
        return glyphset.progress_bar(ratio, width, style, show_percent)
    ratio = _clamp01(ratio)
    width = max(1, int(width))
    if _mode(mode) == "ascii" or style == "ascii":
        filled = int(round(ratio * width))
        if style == "line":
            bar = "=" * filled + "-" * (width - filled)
        else:
            bar = "#" * filled + "." * (width - filled)
    elif style == "shade":
        scaled = ratio * width
        full = int(scaled)
        frac = scaled - full
        idx = min(4, int(round(frac * 4))) if full < width else 0
        if idx == 4:
            full += 1
            idx = 0
        bar = "█" * full + (SHADES[idx] if idx else "") + "░" * max(0, width - full - (1 if idx else 0))
        bar = bar[:width]
    elif style == "solid":
        filled = int(round(ratio * width))
        bar = "█" * filled + "░" * (width - filled)
    elif style == "line":
        scaled = ratio * width
        full = int(scaled)
        frac = scaled - full
        bar = "━" * full
        if full < width:
            bar += "━" if frac >= 0.5 else "─"
            bar += "─" * max(0, width - full - 1)
        bar = bar[:width]
    else:
        scaled = ratio * width
        full = int(scaled)
        eighths = int((scaled - full) * 8 + 1e-9)
        if full >= width:
            bar = "█" * width
        else:
            bar = "█" * full + (BLOCKS_EIGHTHS[eighths] if eighths else "") + " " * max(0, width - full - (1 if eighths else 0))
            bar = bar[:width]
    if show_percent:
        return f"{bar} {int(round(ratio * 100)):3d}%"
    return bar


def sparkline(
    values: Sequence[float],
    width: Optional[int] = None,
    mode: str = "unicode",
    min_value: Optional[float] = None,
    max_value: Optional[float] = None,
    glyphset=None,
) -> str:
    """Render a sequence of numbers as a sparkline."""
    if glyphset is not None:
        return glyphset.sparkline(values, width, min_value, max_value)
    data: List[float] = []
    for value in values:
        try:
            f = float(value)
        except (TypeError, ValueError):
            continue
        if f != f or f in (float("inf"), float("-inf")):
            continue
        data.append(f)
    if not data:
        return ""
    if width is not None and width > 0 and len(data) != width:
        data = _resample(data, int(width))
    lo = min(data) if min_value is None else float(min_value)
    hi = max(data) if max_value is None else float(max_value)
    span = hi - lo
    levels = SPARK_CHARS_ASCII if _mode(mode) == "ascii" else SPARK_CHARS
    out: List[str] = []
    for value in data:
        if span <= 0:
            idx = len(levels) // 2 if value > 0 else 0
        else:
            norm = (value - lo) / span
            idx = int(round(max(0.0, min(1.0, norm)) * (len(levels) - 1)))
        out.append(levels[idx])
    return "".join(out)


def sparkline_samples(values: Sequence[float], buckets: int) -> List[Tuple[float, float]]:
    """Aggregate ``values`` into ``buckets`` of ``(min, max)`` pairs."""
    buckets = max(1, int(buckets))
    vals = [float(v) for v in values if v is not None]
    if not vals:
        return [(0.0, 0.0)] * buckets
    out: List[Tuple[float, float]] = []
    n = len(vals)
    for i in range(buckets):
        start = int(i * n / buckets)
        end = max(start + 1, int((i + 1) * n / buckets))
        chunk = vals[start:min(n, end)] or [vals[-1]]
        out.append((min(chunk), max(chunk)))
    return out


def _resample(data: Sequence[float], width: int) -> List[float]:
    if not data:
        return [0.0] * width
    if len(data) == 1:
        return [float(data[0])] * width
    if width <= 1:
        return [sum(data) / len(data)]
    out: List[float] = []
    step = (len(data) - 1) / (width - 1)
    for i in range(width):
        pos = i * step
        lo = int(pos)
        hi = min(len(data) - 1, lo + 1)
        frac = pos - lo
        out.append(float(data[lo]) * (1.0 - frac) + float(data[hi]) * frac)
    return out


def density_ramp(text: str, mode: str = "unicode", palette=None) -> str:
    """Convert non-space characters to density-ramp blocks, optionally gradient colored."""
    ramp = ASCII_RAMP_BLOCKS if _mode(mode) == "ascii" else UNICODE_RAMP_BLOCKS
    n = len(text)
    if n == 0:
        return ""
    out: List[str] = []
    for i, ch in enumerate(text):
        if ch.isspace():
            out.append(ch)
        else:
            idx = int(round(i / max(1, n - 1) * (len(ramp) - 1)))
            out.append(ramp[idx])
    plain = "".join(out)
    if palette:
        from .gradient import gradient_text

        color_mode = "truecolor" if _mode(mode) != "ascii" else "none"
        return gradient_text(plain, palette, color_mode, skip_spaces=True)
    return plain


__all__ = [
    "ASCII_DENSITY_RAMP",
    "ASCII_RAMP_BLOCKS",
    "BLOCKS_EIGHTHS",
    "BLOCKS_EIGHTHS_ASCII",
    "BLOCKS_FULL",
    "PROGRESS_STYLES",
    "QUADRANTS",
    "SHADES",
    "SPARK_CHARS",
    "SPARK_CHARS_ASCII",
    "UNICODE_DENSITY_RAMP",
    "UNICODE_RAMP_BLOCKS",
    "VERTICAL_BLOCKS",
    "density_ramp",
    "progress_bar",
    "progress_parts",
    "sparkline",
    "sparkline_samples",
]
