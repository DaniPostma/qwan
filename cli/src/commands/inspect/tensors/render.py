"""Plain Rich rendering for the qbin v2 tensor inspector.

Everything here works with a normal terminal (no Textual required), degrades
to plain strings when Rich is unavailable, and escapes user-controlled text
(tensor names, metadata keys/values) before passing it to Rich markup.
"""

from __future__ import annotations

import math
from typing import Any, List, Optional, Sequence

try:  # pragma: no cover - the CLI stack ships Rich, fallback is defensive
    from rich.console import Console, Group
    from rich.markup import escape
    from rich.panel import Panel
    from rich.table import Table
    from rich.text import Text
    from rich import box

    HAVE_RICH = True
except Exception:  # pragma: no cover
    Console = None  # type: ignore
    Group = None  # type: ignore
    Panel = None  # type: ignore
    Table = None  # type: ignore
    Text = None  # type: ignore
    box = None  # type: ignore
    HAVE_RICH = False

    def escape(value: Any) -> str:  # type: ignore
        return str(value)


from .dtype import format_sample_value
from .errors import QbinError, render_error_plain
from .qbin import QbinFile, TensorView
from .stats import (
    CompareResult,
    HeatmapPreview,
    HexRow,
    SampleRow,
    build_histogram_lines,
    format_bytes,
    format_int,
    gradient_char,
    heatmap_color,
    sparkline,
    tensor_histogram,
    tensor_stats,
)

__all__ = [
    "HAVE_RICH",
    "print_error",
    "print_overview",
    "print_sections",
    "print_header_footer",
    "print_metadata",
    "print_tensor_list",
    "print_tensor",
    "print_compare",
    "build_error_renderable",
    "build_compare_renderable",
    "build_histogram_text",
    "build_heatmap_text",
    "build_stats_table",
    "build_tensor_info_table",
    "build_samples_table",
    "build_hex_table",
    "build_bits_table",
]


def _console(console: Optional["Console"] = None) -> "Console":
    if not HAVE_RICH:
        raise RuntimeError("Rich is not available")
    return console if console is not None else Console()


def _safe(value: Any) -> str:
    return escape(str(value))


def _fallback_print(title: str, lines: Sequence[str]) -> None:
    print("== %s ==" % title)
    for line in lines:
        print(line)


# ---------------------------------------------------------------------------
# Error rendering
# ---------------------------------------------------------------------------


def build_error_renderable(exc: BaseException):
    """Return a Rich renderable (or plain string) describing an error."""
    if not HAVE_RICH:
        return render_error_plain(exc)
    if isinstance(exc, QbinError):
        where = exc.location_label()
        title = "[bold red]qbin error[/bold red] [dim]%s[/dim]" % escape(exc.code)
        body = Text()
        body.append("Code:    ", style="bold")
        body.append(exc.code + "\n")
        body.append("Where:   ", style="bold")
        body.append(where + "\n")
        body.append("Message: ", style="bold")
        body.append(exc.message)
        return Panel(body, title=title, border_style="red", box=box.ROUNDED)
    return Panel(
        escape(render_error_plain(exc)),
        title="[bold red]error[/bold red]",
        border_style="red",
        box=box.ROUNDED,
    )


def print_error(exc: BaseException, console: Optional["Console"] = None) -> None:
    if not HAVE_RICH:
        print(render_error_plain(exc))
        return
    _console(console).print(build_error_renderable(exc))


# ---------------------------------------------------------------------------
# Overview / sections / header / metadata
# ---------------------------------------------------------------------------


def print_overview(qbin: QbinFile, console: Optional["Console"] = None) -> None:
    summary = qbin.summary()
    if not HAVE_RICH:
        _fallback_print(
            "qbin overview",
            [
                "source: %s" % summary["source"],
                "format: qbin v%s" % summary["version"],
                "file size: %s" % format_bytes(summary["file_size"]),
                "sections: %d" % summary["section_count"],
                "tensors: %d (%d quantized)" % (
                    summary["tensor_count"], summary["quantized_tensors"]
                ),
                "strings: %d" % summary["string_count"],
                "checksums verified: %s" % summary["checksums_verified"],
            ],
        )
        return
    cons = _console(console)
    grid = Table.grid(padding=(0, 2))
    grid.add_column(style="bold cyan", no_wrap=True)
    grid.add_column()
    grid.add_row("Source", _safe(summary["source"]))
    grid.add_row(
        "Format",
        "qbin v%s  (header %d B, footer %d B)" % (
            summary["version"], qbin.header.header_size, qbin.footer.footer_size
        ),
    )
    grid.add_row("File size", "%s (%s bytes)" % (
        format_bytes(summary["file_size"]), format_int(summary["file_size"])
    ))
    grid.add_row("Sections", str(summary["section_count"]))
    grid.add_row(
        "Tensors",
        "%d total, %d quantized, %s elements, %s payload" % (
            summary["tensor_count"], summary["quantized_tensors"],
            format_int(summary["total_elements"]),
            format_bytes(summary["tensor_payload_bytes"]),
        ),
    )
    dtype_bits = ", ".join(
        "%s: %d" % (name, count) for name, count in sorted(summary["dtype_counts"].items())
    ) or "none"
    grid.add_row("Dtypes", dtype_bits)
    grid.add_row("Strings", str(summary["string_count"]))
    grid.add_row("Metadata", "%d records" % summary["meta_count"])
    grid.add_row(
        "Checksums",
        "verified (CRC32C + CRC32)" if summary["checksums_verified"]
        else "not fully verified (--no-crc)",
    )
    cons.print(
        Panel(
            grid,
            title="[bold]QWAN qbin v2 — tensor inspector[/bold]",
            border_style="cyan",
            box=box.ROUNDED,
        )
    )
    if summary["warnings"]:
        for warning in summary["warnings"]:
            cons.print("[yellow]warning:[/yellow] %s" % escape(warning))


def print_header_footer(qbin: QbinFile, console: Optional["Console"] = None) -> None:
    header = qbin.header
    footer = qbin.footer
    rows = [
        ("version", "%d.%d" % (header.version_major, header.version_minor)),
        ("header_size", str(header.header_size)),
        ("section_count", str(header.section_count)),
        ("flags", "0x%X (%s)" % (header.flags, ", ".join(header.flag_labels))),
        ("checksum_alg", str(header.checksum_alg)),
        ("header_crc32c", "0x%08X" % header.header_crc32c),
        ("directory_offset", "%d (0x%X)" % (header.directory_offset, header.directory_offset)),
        ("directory_size", str(header.directory_size)),
        ("directory_crc32c", "0x%08X" % header.directory_crc32c),
        ("file_size", "%d (%s)" % (header.file_size, format_bytes(header.file_size))),
        ("footer_offset", "%d (0x%X)" % (header.footer_offset, header.footer_offset)),
        ("created_unix", str(header.created_unix)),
        ("feature_bits", "0x%X (%s)" % (
            header.feature_bits, ", ".join(header.feature_labels) or "none"
        )),
        ("first_section_offset", str(header.first_section_offset)),
        ("footer_size", str(footer.footer_size)),
        ("footer_crc32c", "0x%08X" % footer.footer_crc32c),
        ("file_crc32c", "0x%08X" % footer.file_crc32c),
        ("footer_reserved", str(footer.reserved)),
    ]
    if not HAVE_RICH:
        _fallback_print("header / footer", ["%s: %s" % row for row in rows])
        return
    cons = _console(console)
    table = Table(title="Header & Footer", box=box.SIMPLE_HEAVY, show_edge=False)
    table.add_column("Field", style="bold cyan", no_wrap=True)
    table.add_column("Value")
    for key, value in rows:
        table.add_row(_safe(key), _safe(value))
    cons.print(table)


def print_sections(qbin: QbinFile, console: Optional["Console"] = None) -> None:
    if not HAVE_RICH:
        lines = []
        for entry in qbin.sections:
            lines.append(
                "%3d %-20s kind=%d off=0x%X size=%d count=%d align=%d"
                % (entry.id, entry.name, entry.kind, entry.offset, entry.size,
                   entry.count, entry.alignment)
            )
        _fallback_print("sections", lines)
        return
    cons = _console(console)
    table = Table(title="Section Directory", box=box.SIMPLE_HEAVY)
    table.add_column("ID", justify="right", style="bold")
    table.add_column("Kind", justify="right")
    table.add_column("Name", style="cyan")
    table.add_column("Offset", justify="right")
    table.add_column("Size", justify="right")
    table.add_column("Count", justify="right")
    table.add_column("Align", justify="right")
    table.add_column("Flags")
    table.add_column("CRC32C")
    table.add_column("CRC")
    for entry in qbin.sections:
        flags = []
        if entry.required:
            flags.append("REQ")
        if entry.is_blob:
            flags.append("BLOB")
        flags_text = ",".join(flags) if flags else "-"
        table.add_row(
            str(entry.id),
            str(entry.kind),
            _safe(entry.name),
            "0x%X" % entry.offset,
            format_int(entry.size),
            format_int(entry.count),
            str(entry.alignment),
            flags_text,
            "0x%08X" % entry.crc32c,
            "0x%08X" % entry.crc32,
        )
    cons.print(table)


def print_metadata(qbin: QbinFile, console: Optional["Console"] = None) -> None:
    rows = []
    for item in qbin.meta:
        value: Any = item.value
        if item.value_type == 5 and isinstance(value, (bytes, bytearray)):
            preview = bytes(value[:48]).hex()
            if len(value) > 48:
                preview += "…"
            value_text = "%d bytes: %s" % (len(value), preview)
        elif isinstance(value, float):
            value_text = repr(value)
        else:
            value_text = str(value)
        rows.append((item.key, item.type_name, value_text))
    if not HAVE_RICH:
        _fallback_print(
            "metadata",
            ["%s [%s] = %s" % row for row in rows] or ["(no metadata records)"],
        )
        return
    cons = _console(console)
    if not rows:
        cons.print("[dim]No metadata records.[/dim]")
        return
    table = Table(title="Metadata", box=box.SIMPLE_HEAVY)
    table.add_column("Key", style="bold cyan")
    table.add_column("Type")
    table.add_column("Value")
    for key, type_name, value_text in rows:
        table.add_row(_safe(key), _safe(type_name), _safe(value_text))
    cons.print(table)


# ---------------------------------------------------------------------------
# Tensor list
# ---------------------------------------------------------------------------


def print_tensor_list(qbin: QbinFile, console: Optional["Console"] = None,
                      query: str = "", dtype: Optional[str] = None,
                      quant: Optional[str] = None,
                      min_rank: Optional[int] = None,
                      max_rank: Optional[int] = None) -> None:
    try:
        views = qbin.search_tensors(
            query=query, dtype=dtype, quant=quant,
            min_rank=min_rank, max_rank=max_rank,
        )
    except Exception as exc:
        print_error(exc, console)
        return
    if not HAVE_RICH:
        lines = []
        for view in views:
            desc = view.descriptor
            lines.append(
                "%4d %-28s %-4s %-18s %10d %-9s %s"
                % (desc.index, desc.name, desc.dtype_name, desc.shape_text,
                   desc.numel, desc.quant_name, ",".join(desc.flag_labels) or "-")
            )
        _fallback_print("tensors", lines or ["(no tensors matched)"])
        return
    cons = _console(console)
    if not views:
        cons.print("[yellow]No tensors matched the current filters.[/yellow]")
        return
    table = Table(
        title="Tensors (%d shown of %d)" % (len(views), len(qbin.tensors)),
        box=box.SIMPLE_HEAVY,
    )
    table.add_column("#", justify="right", style="dim")
    table.add_column("Name", style="bold cyan")
    table.add_column("Dtype")
    table.add_column("Shape", justify="right")
    table.add_column("Elems", justify="right")
    table.add_column("Layout")
    table.add_column("Quant")
    table.add_column("Flags")
    table.add_column("Bytes", justify="right")
    for view in views:
        desc = view.descriptor
        table.add_row(
            str(desc.index),
            _safe(desc.name),
            desc.dtype_name,
            _safe(desc.shape_text),
            format_int(desc.numel),
            desc.layout_name,
            desc.quant_name,
            _safe(",".join(desc.flag_labels) or "-"),
            format_bytes(desc.data_size),
        )
    cons.print(table)


# ---------------------------------------------------------------------------
# Tensor detail pieces
# ---------------------------------------------------------------------------


def build_tensor_info_table(view: TensorView) -> "Table":
    desc = view.descriptor
    flags_text = ", ".join(desc.flag_labels) or "none"
    rows = [
        ("Index", str(desc.index)),
        ("Name", desc.name),
        ("Name string ID", str(desc.name_str)),
        ("Dtype", "%s (code %d, %s)" % (desc.dtype_name, desc.dtype, desc.bytes_per_element_label)),
        ("Layout", "%s (code %d)" % (desc.layout_name, desc.layout)),
        ("Rank / Shape", "%d  %s" % (desc.rank, desc.shape_text)),
        ("Elements", format_int(desc.numel)),
        ("Quantization", desc.quant_description),
        ("Flags", flags_text),
        ("Data offset", "%d (0x%X), size %s (%s bytes)" % (
            desc.data_offset, desc.data_offset, format_bytes(desc.data_size), format_int(desc.data_size)
        )),
        ("Data file offset", "0x%X" % view.data_file_offset),
        ("Data CRC32C", "0x%08X" % desc.data_crc32c),
    ]
    if desc.is_quantized:
        rows.extend(
            [
                ("Scales offset", "%d (0x%X), file 0x%X" % (
                    desc.scales_offset, desc.scales_offset, view.scales_file_offset
                )),
                ("Zero points offset", "%d (0x%X), file 0x%X" % (
                    desc.zero_points_offset, desc.zero_points_offset,
                    view.zero_points_file_offset
                )),
                ("Scale count", str(desc.scale_count)),
                ("Zero point count", str(desc.zero_point_count)),
                ("Scale range", _scale_range_text(view.scales)),
                ("Zero point range", _zero_point_range_text(view.zero_points)),
            ]
        )
    table = Table(title="Tensor Descriptor", box=box.SIMPLE_HEAVY, show_edge=False)
    table.add_column("Field", style="bold cyan", no_wrap=True)
    table.add_column("Value")
    for key, value in rows:
        table.add_row(_safe(key), _safe(value))
    return table


def _scale_range_text(scales: Sequence[float]) -> str:
    if not scales:
        return "none"
    lo = min(scales)
    hi = max(scales)
    return "%d value(s), min %.6g, max %.6g" % (len(scales), lo, hi)


def _zero_point_range_text(points: Sequence[int]) -> str:
    if not points:
        return "none"
    return "%d value(s), min %d, max %d" % (len(points), min(points), max(points))


def build_stats_table(stats) -> "Table":
    table = Table(title="Statistics", box=box.SIMPLE_HEAVY)
    table.add_column("Metric", style="bold cyan")
    table.add_column("Value", justify="right")

    def fmt(value: Any) -> str:
        if value is None:
            return "—"
        if isinstance(value, float):
            if math.isnan(value):
                return "nan"
            if math.isinf(value):
                return "inf" if value > 0 else "-inf"
            return "%.8g" % value
        return format_int(int(value))

    rows = [
        ("Samples", stats.total),
        ("Finite", stats.finite_count),
        ("Min", stats.minimum),
        ("Max", stats.maximum),
        ("Mean", stats.mean),
        ("Std (population)", stats.std),
        ("Variance", stats.variance),
        ("Abs max", stats.abs_max),
        ("Zeros", stats.zero_count),
        ("NaN", stats.nan_count),
        ("+Inf", stats.pos_inf_count),
        ("-Inf", stats.neg_inf_count),
        ("Sum (finite)", stats.sum_finite),
    ]
    for key, value in rows:
        table.add_row(key, fmt(value))
    if stats.sampled:
        table.add_row("Sampling", "sampled %s elements" % format_int(stats.sampled_count))
    return table


def build_histogram_text(hist, width: int = 32, max_rows: int = 16) -> "Text":
    """Render a compact horizontal histogram as a Rich Text block."""
    if not HAVE_RICH:
        lines = build_histogram_lines(hist, width=width, max_rows=max_rows)
        return "\n".join(lines)  # type: ignore
    text = Text()
    bins = hist.bins
    edges = hist.edges
    if not bins:
        text.append("No histogram data.", style="dim")
        return text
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
    label_width = 12
    for index, count in enumerate(bins):
        lo = edges[index]
        hi = edges[index + 1] if index + 1 < len(edges) else edges[-1]
        filled = int(round(count * bar_width / peak))
        bar = "█" * filled + " " * (bar_width - filled)
        text.append("%*s " % (label_width * 2, "%.4g" % lo), style="dim")
        text.append(bar, style="bold cyan")
        text.append(" %s  [%.4g, %.4g)" % (format_int(count), lo, hi), style="dim")
        if index + 1 < len(bins):
            text.append("\n")
    text.append(
        "\nrange [%.6g, %.6g]  finite=%s  NaN=%d  Inf=%d  outside=%d"
        % (
            hist.minimum if hist.minimum is not None else 0.0,
            hist.maximum if hist.maximum is not None else 0.0,
            format_int(hist.finite_count),
            hist.nan_count,
            hist.inf_count,
            hist.out_of_range,
        ),
        style="dim",
    )
    return text


def build_heatmap_text(preview: HeatmapPreview, ascii_only: bool = False) -> "Text":
    """Render a 2D matrix preview with a cool-to-warm color gradient."""
    if not HAVE_RICH:
        lines = []
        for row in preview.cells:
            lines.append("".join(gradient_char(v, preview.minimum or 0.0,
                                               preview.maximum or 1.0) for v in row))
        return "\n".join(lines)  # type: ignore
    text = Text()
    slice_info = "slice %d/%d" % (preview.slice_index + 1, preview.slice_count)
    if preview.slice_coords:
        slice_info += " coords=%s" % (list(preview.slice_coords),)
    text.append(
        "matrix %dx%d  %s  shown %dx%d%s\n"
        % (
            preview.matrix_rows, preview.matrix_cols, slice_info,
            preview.display_rows, preview.display_cols,
            " (downsampled)" if preview.sampled else "",
        ),
        style="bold",
    )
    lo = preview.minimum if preview.minimum is not None else 0.0
    hi = preview.maximum if preview.maximum is not None else 1.0
    for row in preview.cells:
        if ascii_only:
            line = "".join(gradient_char(v, lo, hi) for v in row)
            text.append(line + "\n")
        else:
            for value in row:
                color = heatmap_color(value, lo, hi)
                text.append("  ", style="on %s" % color)
            text.append("\n")
    if preview.minimum is not None and preview.maximum is not None:
        text.append(
            "gradient: %.6g " % preview.minimum, style="dim"
        )
        if not ascii_only:
            for step in range(12):
                rgb = _gradient_rgb(step / 11.0)
                text.append("  ", style="on #%02x%02x%02x" % rgb)
        else:
            text.append("".join(
                gradient_char(lo + (hi - lo) * step / 11.0, lo, hi)
                for step in range(12)
            ))
        text.append(" %.6g" % preview.maximum, style="dim")
    else:
        text.append("no finite values", style="dim")
    return text


def _gradient_rgb(t: float):
    from .stats import gradient_rgb

    return gradient_rgb(t)


def build_samples_table(view: TensorView, start: int = 0,
                        count: int = 16) -> "Table":
    from .stats import element_bit_rows

    desc = view.descriptor
    rows = element_bit_rows(view, start, count)
    table = Table(
        title="Samples (dequantized) [%d..%d)" % (start, start + count),
        box=box.SIMPLE_HEAVY,
    )
    table.add_column("Index", justify="right", style="dim")
    table.add_column("Coords")
    table.add_column("Value", justify="right", style="bold")
    table.add_column("Raw bytes", style="cyan")
    for row in rows:
        table.add_row(
            format_int(row.index),
            _safe(row.coords),
            _safe(row.value_text),
            row.raw_hex,
        )
    return table


def build_bits_table(view: TensorView, start: int = 0,
                     count: int = 16) -> "Table":
    from .stats import element_bit_rows

    rows = element_bit_rows(view, start, count)
    table = Table(
        title="Raw bits & hex [%d..%d)" % (start, start + count),
        box=box.SIMPLE_HEAVY,
    )
    table.add_column("Index", justify="right", style="dim")
    table.add_column("Coords")
    table.add_column("Raw hex", style="cyan")
    table.add_column("Bits", style="magenta")
    table.add_column("Value", justify="right")
    for row in rows:
        table.add_row(
            format_int(row.index),
            _safe(row.coords),
            row.raw_hex,
            row.bits,
            _safe(row.value_text),
        )
    return table


def build_hex_table(view: TensorView, byte_offset: int = 0,
                    length: int = 128, width: int = 16) -> "Table":
    from .stats import raw_hexdump

    rows = raw_hexdump(view, byte_offset, length, width)
    table = Table(
        title="Raw payload hexdump [%d..%d)" % (byte_offset, byte_offset + length),
        box=box.SIMPLE_HEAVY,
    )
    table.add_column("Offset", justify="right", style="dim")
    table.add_column("Hex", style="cyan")
    table.add_column("ASCII", style="green")
    for row in rows:
        table.add_row("0x%04X" % row.offset, row.hex_text, _safe(row.ascii_text))
    if not rows:
        table.add_row("", "(empty range)", "")
    return table


# ---------------------------------------------------------------------------
# Tensor detail
# ---------------------------------------------------------------------------


def print_tensor(qbin: QbinFile, selector: Any,
                 console: Optional["Console"] = None,
                 sample_start: int = 0, sample_count: int = 16,
                 show_heatmap: bool = True, show_histogram: bool = True,
                 show_samples: bool = True, show_bits: bool = False,
                 hex_offset: Optional[int] = None, hex_length: int = 128,
                 slice_index: int = 0,
                 max_rows: int = 20, max_cols: int = 64,
                 stats_max_elements: int = 50_000,
                 histogram_bins: int = 32) -> Optional[TensorView]:
    try:
        view = qbin.resolve_tensor(selector)
    except Exception as exc:
        print_error(exc, console)
        return None
    desc = view.descriptor
    if 0 <= sample_start <= desc.numel:
        available_samples = desc.numel - sample_start
        sample_count = min(sample_count, available_samples)
    else:
        sample_count = 0
    if hex_offset is not None and 0 <= hex_offset <= desc.data_size:
        hex_length = min(hex_length, desc.data_size - hex_offset)
    if not HAVE_RICH:
        print("Tensor %d: %s" % (desc.index, desc.name))
        print("  dtype=%s layout=%s shape=%s elems=%d" % (
            desc.dtype_name, desc.layout_name, desc.shape_text, desc.numel
        ))
        print("  quant=%s" % desc.quant_description)
        try:
            stats = tensor_stats(view, max_elements=stats_max_elements)
            print("  stats: min=%s max=%s mean=%s std=%s zeros=%s nan=%d" % (
                stats.minimum, stats.maximum, stats.mean, stats.std,
                stats.zero_count, stats.nan_count
            ))
            values = view.samples(sample_start, sample_count)
            print("  sparkline: %s" % sparkline(values, width=48))
            for row in values:
                print("   ", format_sample_value(row, desc.dtype))
        except Exception as exc:
            print_error(exc)
        return view
    cons = _console(console)
    cons.print(build_tensor_info_table(view))
    try:
        stats = tensor_stats(view, max_elements=stats_max_elements)
    except Exception as exc:
        print_error(exc, cons)
        return view
    cons.print(build_stats_table(stats))

    spark_values = []
    if desc.numel > 0:
        sample_limit = min(desc.numel, 512)
        try:
            if desc.numel <= sample_limit:
                spark_values = view.samples(0, desc.numel)
            else:
                step = desc.numel / float(sample_limit)
                spark_values = [
                    view.samples(int(i * step), 1)[0] for i in range(sample_limit)
                ]
        except Exception as exc:
            cons.print("[yellow]sparkline unavailable:[/yellow] %s" % escape(str(exc)))
    if spark_values:
        cons.print(
            Panel(
                "%s\n[dim]min %.5g  max %.5g[/dim]" % (
                    escape(sparkline(spark_values, width=72)),
                    min(float(v) for v in spark_values if _is_finite(v)) if any(_is_finite(v) for v in spark_values) else 0.0,
                    max(float(v) for v in spark_values if _is_finite(v)) if any(_is_finite(v) for v in spark_values) else 0.0,
                ),
                title="Sparkline",
                border_style="magenta",
                box=box.ROUNDED,
            )
        )

    if show_histogram:
        try:
            hist = tensor_histogram(
                view, bins=histogram_bins, max_elements=stats_max_elements
            )
            cons.print(
                Panel(
                    build_histogram_text(hist, width=36, max_rows=16),
                    title="Histogram",
                    border_style="cyan",
                    box=box.ROUNDED,
                )
            )
        except Exception as exc:
            print_error(exc, cons)

    if show_heatmap:
        try:
            preview = _heatmap_preview(view, max_rows=max_rows, max_cols=max_cols,
                                       slice_index=slice_index)
            cons.print(
                Panel(
                    build_heatmap_text(preview),
                    title="2D matrix preview",
                    border_style="green",
                    box=box.ROUNDED,
                )
            )
        except Exception as exc:
            print_error(exc, cons)

    if show_bits:
        try:
            cons.print(build_bits_table(view, sample_start, sample_count))
        except Exception as exc:
            print_error(exc, cons)
    if hex_offset is not None:
        try:
            cons.print(build_hex_table(view, hex_offset, hex_length))
        except Exception as exc:
            print_error(exc, cons)
    if show_samples:
        try:
            cons.print(build_samples_table(view, sample_start, sample_count))
        except Exception as exc:
            print_error(exc, cons)
    return view


def _is_finite(value: Any) -> bool:
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def _heatmap_preview(view: TensorView, max_rows: int, max_cols: int,
                     slice_index: int) -> HeatmapPreview:
    from .stats import heatmap_preview

    return heatmap_preview(view, max_rows=max_rows, max_cols=max_cols,
                           slice_index=slice_index)


# ---------------------------------------------------------------------------
# Compare
# ---------------------------------------------------------------------------


def build_compare_renderable(result: CompareResult):
    """Return a Rich Group (or plain string) for a comparison result."""
    if not HAVE_RICH:
        return "\n".join(
            [
                "A: %s shape=%s dtype=%s quant=%s" % (
                    result.a_name, list(result.a_shape), result.a_dtype, result.a_quant
                ),
                "B: %s shape=%s dtype=%s quant=%s" % (
                    result.b_name, list(result.b_shape), result.b_dtype, result.b_quant
                ),
                "same_shape=%s same_dtype=%s same_quant=%s allclose=%s" % (
                    result.same_shape, result.same_dtype, result.same_quant, result.allclose
                ),
                "compared=%d/%d mismatches=%d nan_mismatches=%d max_abs=%s mean_abs=%s" % (
                    result.compared_count, result.total_elements, result.mismatches,
                    result.nan_mismatches, result.max_abs_diff, result.mean_abs_diff
                ),
            ]
        )
    table = Table(title="Tensor Compare", box=box.SIMPLE_HEAVY)
    table.add_column("Field", style="bold cyan")
    table.add_column("A")
    table.add_column("B")
    table.add_row("Name", _safe(result.a_name), _safe(result.b_name))
    table.add_row("Shape", _safe(list(result.a_shape)), _safe(list(result.b_shape)))
    table.add_row("Dtype", result.a_dtype, result.b_dtype)
    table.add_row("Quantization", result.a_quant, result.b_quant)
    summary = Table(title="Comparison Result", box=box.SIMPLE_HEAVY)
    summary.add_column("Metric", style="bold cyan")
    summary.add_column("Value", justify="right")
    summary.add_row("Same shape", "yes" if result.same_shape else "no")
    summary.add_row("Same dtype", "yes" if result.same_dtype else "no")
    summary.add_row("Same quantization", "yes" if result.same_quant else "no")
    summary.add_row("Compared elements", format_int(result.compared_count))
    summary.add_row("Total elements (min)", format_int(result.total_elements))
    summary.add_row("Sampled", "yes" if result.sampled else "no")
    summary.add_row("Mismatches", format_int(result.mismatches))
    summary.add_row("NaN mismatches", format_int(result.nan_mismatches))
    summary.add_row(
        "Max abs diff",
        "—" if result.max_abs_diff is None else "%.8g" % result.max_abs_diff,
    )
    summary.add_row(
        "Mean abs diff",
        "—" if result.mean_abs_diff is None else "%.8g" % result.mean_abs_diff,
    )
    summary.add_row(
        "Max rel diff",
        "—" if result.max_rel_diff is None else "%.8g" % result.max_rel_diff,
    )
    summary.add_row("All close", "yes" if result.allclose else "no")
    summary.add_row("Tolerance", "%.3g (rel %.3g)" % (result.tolerance, result.rel_tolerance))
    parts = [table, summary]
    if result.first_diffs:
        diffs = Table(title="First Differences", box=box.SIMPLE_HEAVY)
        diffs.add_column("Index", justify="right")
        diffs.add_column("A", justify="right")
        diffs.add_column("B", justify="right")
        diffs.add_column("|A-B|", justify="right")
        for item in result.first_diffs:
            diffs.add_row(
                format_int(item["index"]),
                "%.8g" % item["a"] if isinstance(item["a"], float) else str(item["a"]),
                "%.8g" % item["b"] if isinstance(item["b"], float) else str(item["b"]),
                "—" if item.get("abs_diff") is None else "%.8g" % item["abs_diff"],
            )
        parts.append(diffs)
    return Group(*parts)


def print_compare(result: CompareResult,
                  console: Optional["Console"] = None) -> None:
    if not HAVE_RICH:
        _fallback_print(
            "compare",
            [
                "A: %s shape=%s dtype=%s quant=%s" % (
                    result.a_name, list(result.a_shape), result.a_dtype, result.a_quant
                ),
                "B: %s shape=%s dtype=%s quant=%s" % (
                    result.b_name, list(result.b_shape), result.b_dtype, result.b_quant
                ),
                "same_shape=%s same_dtype=%s same_quant=%s allclose=%s" % (
                    result.same_shape, result.same_dtype, result.same_quant, result.allclose
                ),
                "compared=%d/%d mismatches=%d nan_mismatches=%d max_abs=%s mean_abs=%s" % (
                    result.compared_count, result.total_elements, result.mismatches,
                    result.nan_mismatches, result.max_abs_diff, result.mean_abs_diff
                ),
            ],
        )
        return
    cons = _console(console)
    cons.print(build_compare_renderable(result))
