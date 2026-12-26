"""Small formatting helpers shared by renderers, exports and the CLI."""

from __future__ import annotations

from typing import Optional


def format_ms(value_ms: float, digits: int = 3) -> str:
    value = float(value_ms)
    if value >= 1000.0:
        return f"{value / 1000.0:.{digits}f} s"
    if value >= 1.0:
        return f"{value:.{digits}f} ms"
    if value >= 0.001:
        return f"{value:.{digits + 2}f} ms"
    return f"{value * 1000.0:.{digits}f} us"


def format_bytes(value_bytes: Optional[int]) -> str:
    if value_bytes is None:
        return "n/a"
    value = abs(float(value_bytes))
    suffix = "B"
    for unit in ("KiB", "MiB", "GiB", "TiB"):
        if value < 1024.0:
            break
        value /= 1024.0
        suffix = unit
    sign = "-" if value_bytes < 0 else ""
    if suffix == "B":
        return f"{sign}{int(value)} B"
    return f"{sign}{value:.2f} {suffix}"


def format_rate(value: float, digits: int = 2) -> str:
    value = float(value)
    if not (value == value):  # NaN check without importing math
        return "n/a"
    magnitude = abs(value)
    if magnitude >= 1e9:
        return f"{value / 1e9:.{digits}f} G/s"
    if magnitude >= 1e6:
        return f"{value / 1e6:.{digits}f} M/s"
    if magnitude >= 1e3:
        return f"{value / 1e3:.{digits}f} k/s"
    return f"{value:.{digits}f}/s"


def format_percent(value: Optional[float], digits: int = 1) -> str:
    if value is None:
        return "n/a"
    return f"{value:+.{digits}f}%"


def truncate(text: str, width: int) -> str:
    if width <= 0:
        return ""
    if len(text) <= width:
        return text
    if width <= 3:
        return text[:width]
    return text[: width - 3] + "..."


def table_plain(headers: list[str], rows: list[list[str]]) -> str:
    """Render a simple aligned plain-text table without external deps."""

    widths = [len(str(h)) for h in headers]
    for row in rows:
        for index, cell in enumerate(row):
            if index < len(widths):
                widths[index] = max(widths[index], len(str(cell)))
    lines = ["  ".join(str(h).ljust(widths[i]) for i, h in enumerate(headers))]
    lines.append("  ".join("-" * widths[i] for i in range(len(headers))))
    for row in rows:
        padded = []
        for index in range(len(headers)):
            cell = str(row[index]) if index < len(row) else ""
            padded.append(cell.ljust(widths[index]))
        lines.append("  ".join(padded))
    return "\n".join(lines)
