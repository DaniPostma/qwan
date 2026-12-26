"""Rich renderables for the model explorer screen (no Textual dependency)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

from rich.console import Group
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from .compare import BankComparison
from .qbin_reader import (
    QbinError,
    QbinReader,
    GraphEdge,
    GraphNode,
    MetaEntry,
    SectionEntry,
    TensorInfo,
    TensorStats,
    format_flags,
    format_shape,
    human_size,
    safe_text,
)


def _t(value: Any, style: str = "") -> Text:
    return Text(str(value), style=style)


def _utc(ts: int) -> str:
    try:
        return datetime.fromtimestamp(int(ts), tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")
    except (OverflowError, OSError, ValueError):
        return f"unix:{ts}"


def _kv_table(rows: Sequence[Tuple[Any, Any]], key_header: str = "Field", value_header: str = "Value") -> Table:
    table = Table(show_header=False, box=None, padding=(0, 1))
    table.add_column(key_header, style="bold cyan", no_wrap=True)
    table.add_column(value_header)
    for key, value in rows:
        if isinstance(value, Text):
            table.add_row(_t(key), value)
        else:
            table.add_row(_t(key), _t(value))
    return table


def _fmt_float(value: Optional[float]) -> str:
    if value is None:
        return "—"
    if value == 0:
        return "0"
    if abs(value) >= 1e6 or abs(value) < 1e-4:
        return f"{value:.6e}"
    return f"{value:.6g}"


# ---------------------------------------------------------------------------
# Overview / sections
# ---------------------------------------------------------------------------


def render_overview(reader: QbinReader) -> Panel:
    h = reader.header
    rows: List[Tuple[Any, Any]] = [
        ("Model", reader.model_name),
        ("Path", str(reader.path)),
        ("Format", f"qbin v{h.version}"),
        ("File size", f"{human_size(h.file_size)} ({h.file_size} bytes)"),
        ("Created (UTC)", _utc(h.created_unix)),
        ("Checksums", "verified" if reader.verify_checksums else "not verified (structural only)"),
        ("Header flags", ", ".join(h.flag_names) or "—"),
        ("Features", ", ".join(h.feature_names) or "—"),
        ("Sections", str(len(reader.sections))),
        ("Strings", str(len(reader.strings))),
        ("Metadata", f"{len(reader.metadata)} keys"),
        (
            "Tensors",
            f"{len(reader.tensors)} tensors, {sum(t.num_elements for t in reader.tensors):,} elements, "
            f"{human_size(sum(t.data_size for t in reader.tensors))} payload",
        ),
    ]
    if reader.graph is not None:
        g = reader.graph
        rows.append(
            (
                "Graph",
                f"{len(g.nodes)} nodes, {len(g.edges)} edges, {g.meta.input_count} inputs, "
                f"{g.meta.output_count} outputs, {len(g.attrs)} attributes",
            )
        )
    else:
        rows.append(("Graph", "absent"))
    rows.append(("Tokenizer", "present" if reader.tokenizer else "absent"))
    rows.append(("Retrieval index", "present" if reader.index else "absent"))
    rows.append(("Header CRC32C", f"0x{h.header_crc32c:08x}"))
    rows.append(("File CRC32C", f"0x{reader.footer.file_crc32c:08x}"))
    return Panel(_kv_table(rows), title="Model Overview", border_style="cyan")


def render_section(reader: QbinReader, section: SectionEntry) -> Panel:
    rows: List[Tuple[Any, Any]] = [
        ("Section ID", section.id),
        ("Name", section.name),
        ("Kind", f"{section.kind_name} (kind {section.kind})"),
        ("Flags", format_flags(section.flags, {0: "REQUIRED", 1: "BLOB"})),
        ("File offset", f"0x{section.offset:x} ({section.offset})"),
        ("Size", f"{human_size(section.size)} ({section.size} bytes)"),
        ("Count", f"{section.count}"),
        ("Alignment", section.alignment),
        ("Payload version", section.payload_version),
        ("CRC32C", f"0x{section.crc32c:08x}"),
        ("CRC32", f"0x{section.crc32:08x}"),
        ("Known section", "yes" if section.known else "no (optional extension)"),
    ]
    extra: List[Any] = []
    sid = section.id
    if sid == 2:
        rows.append(("String count", len(reader.strings)))
        rows.append(("Data blob size", f"{human_size(reader._string_data_size)} ({reader._string_data_size} bytes)"))
        preview = Table(title="First strings", box=None, header_style="bold")
        preview.add_column("ID", justify="right", no_wrap=True)
        preview.add_column("Bytes", justify="right", no_wrap=True)
        preview.add_column("Text")
        for idx, raw in enumerate(reader.strings[:12]):
            text = safe_text(raw)
            if len(text) > 60:
                text = text[:57] + "…"
            preview.add_row(str(idx), str(len(raw)), text)
        if reader.strings:
            extra.append(preview)
    elif sid == 1:
        rows.append(("Metadata keys", len(reader.metadata)))
        table = Table(title="Metadata preview", box=None, header_style="bold")
        table.add_column("Key", style="bold")
        table.add_column("Type")
        table.add_column("Value")
        for entry in reader.metadata[:20]:
            table.add_row(entry.key, entry.type_name, entry.display[:80])
        if reader.metadata:
            extra.append(table)
            if len(reader.metadata) > 20:
                extra.append(_t(f"… {len(reader.metadata) - 20} more metadata records", "dim"))
    elif sid == 32:
        rows.append(("Tensors", len(reader.tensors)))
        total_bytes = sum(t.data_size for t in reader.tensors)
        rows.append(("Tensor payload bytes", f"{human_size(total_bytes)} ({total_bytes} bytes)"))
    elif sid == 33:
        rows.append(("TensorData payload", human_size(section.size)))
        rows.append(("Tensor count (directory)", len(reader.tensors)))
    elif sid in (48, 49, 50, 51, 52) and reader.graph is not None:
        g = reader.graph
        rows.append(("Graph nodes", len(g.nodes)))
        rows.append(("Graph edges", len(g.edges)))
        rows.append(("Graph attributes", len(g.attrs)))
    elif sid == 16 and reader.tokenizer:
        for k, v in reader.tokenizer.items():
            if k == "flag_names":
                v = ", ".join(v) or "—"
            rows.append((f"Tokenizer.{k}", v))
    elif sid == 64 and reader.index:
        for k, v in reader.index.items():
            rows.append((f"Index.{k}", v))
    elif sid == 65 and reader.index:
        rows.append(("Documents (config)", reader.index.get("doc_count")))
    elif sid == 67 and reader.index:
        rows.append(("Terms (config)", reader.index.get("term_count")))
    return Panel(Group(_kv_table(rows), *extra), title=f"Section #{section.id} — {section.name}", border_style="blue")


# ---------------------------------------------------------------------------
# Metadata / strings
# ---------------------------------------------------------------------------


def render_metadata_entry(reader: QbinReader, entry: MetaEntry) -> Panel:
    rows: List[Tuple[Any, Any]] = [
        ("Key", entry.key),
        ("Value type", f"{entry.type_name} ({entry.value_type})"),
        ("Raw value_a", f"{entry.raw_a} (0x{entry.raw_a:x})"),
        ("Raw value_b", entry.raw_b),
        ("Display", entry.display),
    ]
    if entry.value_type == 5 and isinstance(entry.value, (bytes, bytearray)):
        data = bytes(entry.value)
        rows.append(("Byte length", len(data)))
        if data:
            hex_preview = " ".join(f"{b:02x}" for b in data[:64])
            if len(data) > 64:
                hex_preview += " …"
            rows.append(("Bytes", hex_preview))
    return Panel(_kv_table(rows), title=f"Metadata — {entry.key}", border_style="blue")


def render_metadata_summary(reader: QbinReader) -> Panel:
    table = Table(box=None, header_style="bold")
    table.add_column("Key", style="bold cyan")
    table.add_column("Type")
    table.add_column("Value")
    for entry in reader.metadata:
        table.add_row(entry.key, entry.type_name, entry.display[:120])
    if not reader.metadata:
        table.add_row("—", "—", "no metadata records")
    return Panel(table, title=f"Metadata ({len(reader.metadata)})", border_style="blue")


def render_strings_summary(reader: QbinReader) -> Panel:
    rows: List[Tuple[Any, Any]] = [
        ("String count", len(reader.strings)),
        ("Data blob", f"{human_size(reader._string_data_size)} ({reader._string_data_size} bytes)"),
        ("Smallest non-empty", ""),
    ]
    non_empty = [s for s in reader.strings if s]
    if non_empty:
        rows[2] = ("First non-empty", safe_text(non_empty[0])[:80])
    table = Table(title="First 60 strings", box=None, header_style="bold")
    table.add_column("ID", justify="right", no_wrap=True)
    table.add_column("Bytes", justify="right", no_wrap=True)
    table.add_column("Text")
    for idx, raw in enumerate(reader.strings[:60]):
        text = safe_text(raw)
        if len(text) > 80:
            text = text[:77] + "…"
        table.add_row(str(idx), str(len(raw)), text)
    if len(reader.strings) > 60:
        note = _t(f"… {len(reader.strings) - 60} more strings (search or inspect the tree)", "dim")
        return Panel(Group(_kv_table(rows), note, table), title=f"Strings ({len(reader.strings)})", border_style="blue")
    return Panel(Group(_kv_table(rows), table), title=f"Strings ({len(reader.strings)})", border_style="blue")


def render_string_detail(reader: QbinReader, index: int) -> Panel:
    if index < 0 or index >= len(reader.strings):
        return Panel(_t(f"String #{index} is out of range (count {len(reader.strings)})", "red"), title="String", border_style="red")
    raw = reader.strings[index]
    try:
        decoded = raw.decode("utf-8")
        utf8 = "valid UTF-8"
    except UnicodeDecodeError:
        decoded = safe_text(raw)
        utf8 = "invalid UTF-8 (shown with replacement characters)"
    if len(decoded) > 4000:
        decoded = decoded[:4000] + "…"
    hex_preview = " ".join(f"{b:02x}" for b in raw[:128])
    if len(raw) > 128:
        hex_preview += " …"
    rows: List[Tuple[Any, Any]] = [
        ("String ID", index),
        ("Byte length", len(raw)),
        ("UTF-8", utf8),
        ("Text", decoded if decoded else "(empty string)"),
        ("Bytes (hex)", hex_preview if hex_preview else "(none)"),
    ]
    return Panel(_kv_table(rows), title=f"String #{index}", border_style="blue")


# ---------------------------------------------------------------------------
# Tensors
# ---------------------------------------------------------------------------


def _histogram_table(stats: TensorStats) -> Table:
    table = Table(title="Histogram", box=None, header_style="bold")
    table.add_column("Bin", justify="right", no_wrap=True)
    table.add_column("Range", no_wrap=True)
    table.add_column("Count", justify="right", no_wrap=True)
    table.add_column("Distribution")
    if not stats.histogram:
        table.add_row("—", "no finite values", "0", "")
        return table
    max_count = max((b.get("count", 0) for b in stats.histogram), default=0) or 1
    width = 32
    for i, bucket in enumerate(stats.histogram):
        count = bucket.get("count", 0)
        bar_len = int(round(count / max_count * width))
        bar = "█" * bar_len
        lo = _fmt_float(bucket.get("lo"))
        hi = _fmt_float(bucket.get("hi"))
        table.add_row(str(i), f"[{lo}, {hi})", str(count), bar)
    return table


def render_tensor(
    reader: QbinReader,
    tensor: TensorInfo,
    stats: Optional[TensorStats] = None,
) -> Panel:
    if stats is None:
        try:
            stats = reader.tensor_stats(tensor, max_samples=4096)
        except Exception:
            stats = None
    rows: List[Tuple[Any, Any]] = [
        ("Tensor", f"#{tensor.index} {tensor.name}"),
        ("Shape", tensor.shape_text),
        ("Dtype", tensor.dtype_name),
        ("Layout", tensor.layout),
        ("Elements", f"{tensor.num_elements:,}"),
        ("Data size", f"{human_size(tensor.data_size)} ({tensor.data_size} bytes)"),
        ("Quantization", tensor.quant_label),
        ("Quant axis / group", f"{tensor.quant_axis} / {tensor.quant_group_size}"),
        ("Scales", f"{tensor.scale_count} @ offset {tensor.scales_offset}" if tensor.scale_count else "none"),
        (
            "Zero points",
            f"{tensor.zero_point_count} @ offset {tensor.zero_points_offset}" if tensor.zero_point_count else "none",
        ),
        ("Flags", ", ".join(tensor.flag_names) or "—"),
        ("Data offset", f"0x{tensor.data_offset:x} (section-relative)"),
        ("Data CRC32C", f"0x{tensor.data_crc32c:08x}"),
    ]
    parts: List[Any] = [_kv_table(rows)]
    if stats is not None:
        sampled_note = ""
        if stats.sampled_elements != stats.total_elements:
            sampled_note = f" (sampled {stats.sampled_elements:,} / {stats.total_elements:,})"
        stat_rows: List[Tuple[Any, Any]] = [
            ("Min", _fmt_float(stats.minimum)),
            ("Max", _fmt_float(stats.maximum)),
            ("Mean", _fmt_float(stats.mean)),
            ("Std dev", _fmt_float(stats.std)),
            ("Abs max", _fmt_float(stats.abs_max)),
            ("Zeros", f"{stats.zero_count:,}{sampled_note}"),
            ("NaN / Inf", f"{stats.nan_count:,} / {stats.inf_count:,}"),
        ]
        if stats.scale_min is not None:
            stat_rows.append(("Scales min / max", f"{_fmt_float(stats.scale_min)} / {_fmt_float(stats.scale_max)}"))
        parts.append(_kv_table(stat_rows, key_header="Statistic"))
        parts.append(_histogram_table(stats))
    else:
        parts.append(_t("Statistics unavailable for this tensor.", "yellow"))
    if tensor.dtype_code == 4:
        parts.append(_t("i4 values are packed two per byte (low nibble = even index); displayed stats are dequantized.", "dim"))
    return Panel(Group(*parts), title=f"Tensor — {tensor.name}", border_style="green")


def render_tensor_group(reader: QbinReader, prefix: str, tensors: Sequence[TensorInfo]) -> Panel:
    table = Table(box=None, header_style="bold")
    table.add_column("Tensor", style="bold cyan")
    table.add_column("Shape")
    table.add_column("Dtype")
    table.add_column("Quantization")
    table.add_column("Data", justify="right")
    for t in tensors:
        table.add_row(t.name, t.shape_text, t.dtype_name, t.quant_label, human_size(t.data_size))
    return Panel(table, title=f"Tensor group — {prefix} ({len(tensors)})", border_style="green")


def render_tensors_summary(reader: QbinReader) -> Panel:
    table = Table(box=None, header_style="bold")
    table.add_column("#", justify="right")
    table.add_column("Tensor", style="bold cyan")
    table.add_column("Shape")
    table.add_column("Dtype")
    table.add_column("Quantization")
    table.add_column("Elements", justify="right")
    table.add_column("Data", justify="right")
    limit = 400
    for t in reader.tensors[:limit]:
        table.add_row(
            str(t.index),
            t.name,
            t.shape_text,
            t.dtype_name,
            t.quant_label,
            f"{t.num_elements:,}",
            human_size(t.data_size),
        )
    if not reader.tensors:
        table.add_row("—", "no tensors", "—", "—", "—", "—", "—")
    parts: List[Any] = [table]
    if len(reader.tensors) > limit:
        parts.append(_t(f"… {len(reader.tensors) - limit} more tensors; use search or expand tree groups.", "dim"))
    return Panel(Group(*parts), title=f"Tensors ({len(reader.tensors)})", border_style="green")


# ---------------------------------------------------------------------------
# Graph / tokenizer / index
# ---------------------------------------------------------------------------


def render_graph_overview(reader: QbinReader) -> Panel:
    g = reader.graph
    if g is None:
        return Panel(_t("This bank contains no graph.", "dim"), title="Graph", border_style="blue")
    meta = g.meta
    rows: List[Tuple[Any, Any]] = [
        ("Version", meta.version),
        ("Flags", f"0x{meta.flags:x} (topologically sorted: {meta.topologically_sorted}, dynamic shapes: {meta.has_dynamic_shapes})"),
        ("Nodes", f"{len(g.nodes)} (declared {meta.node_count})"),
        ("Edges", f"{len(g.edges)} (declared {meta.edge_count})"),
        ("Attributes", f"{len(g.attrs)} (declared {meta.attr_count})"),
        ("Attr data size", f"{human_size(meta.attr_data_size)} ({meta.attr_data_size} bytes)"),
        ("Inputs", meta.input_count),
        ("Outputs", meta.output_count),
    ]
    ops = Table(title="Ops", box=None, header_style="bold")
    ops.add_column("Op", style="bold")
    ops.add_column("Nodes", justify="right")
    op_counts: Dict[str, int] = {}
    for node in g.nodes:
        op_counts[node.op_name] = op_counts.get(node.op_name, 0) + 1
    for op_name in sorted(op_counts):
        ops.add_row(op_name, str(op_counts[op_name]))
    return Panel(Group(_kv_table(rows), ops), title="Graph", border_style="blue")


def render_graph_node(reader: QbinReader, node: GraphNode) -> Panel:
    rows: List[Tuple[Any, Any]] = [
        ("Node ID", node.id),
        ("Name", node.name),
        ("Op", f"{node.op_name} (code {node.op})"),
        ("Flags", node.flags),
        ("Incoming edges", f"{node.in_edge_count} @ offset {node.in_edge_off}"),
        ("Outputs", node.output_count),
        ("Attributes", node.attr_count),
    ]
    parts: List[Any] = [_kv_table(rows)]
    if node.attributes:
        at = Table(title="Attributes", box=None, header_style="bold")
        at.add_column("Key", style="bold")
        at.add_column("Type")
        at.add_column("Value")
        for attr in node.attributes:
            at.add_row(attr.key, attr.type_name, attr.display[:160])
        parts.append(at)
    if node.incoming:
        et = Table(title="Incoming edges", box=None, header_style="bold")
        et.add_column("#", justify="right")
        et.add_column("Source")
        et.add_column("Slot", justify="right")
        for edge in node.incoming:
            et.add_row(str(edge.index), f"#{edge.src_node} {edge.src_name}", str(edge.src_slot))
        parts.append(et)
    else:
        parts.append(_t("No incoming edges.", "dim"))
    return Panel(Group(*parts), title=f"Node #{node.id} — {node.name}", border_style="blue")


def render_graph_edge(reader: QbinReader, edge: GraphEdge) -> Panel:
    rows: List[Tuple[Any, Any]] = [
        ("Edge index", edge.index),
        ("Source node", f"#{edge.src_node} {edge.src_name} (slot {edge.src_slot})"),
        ("Destination node", f"#{edge.dst_node} {edge.dst_name} (slot {edge.dst_slot})"),
        ("Flags", edge.flags),
    ]
    return Panel(_kv_table(rows), title=f"Edge #{edge.index}", border_style="blue")


def render_tokenizer(reader: QbinReader) -> Panel:
    tk = reader.tokenizer
    if not tk:
        return Panel(_t("No tokenizer configuration in this bank.", "dim"), title="Tokenizer", border_style="blue")
    rows: List[Tuple[Any, Any]] = [
        ("Version", tk.get("version")),
        ("Vocab size", tk.get("vocab_size")),
        ("Merges", tk.get("merge_count")),
        ("Score records", tk.get("score_count")),
        ("Special tokens", tk.get("special_count")),
        ("unk / bos / eos / pad IDs", f"{tk.get('unk_id')} / {tk.get('bos_id')} / {tk.get('eos_id')} / {tk.get('pad_id')}"),
        ("Normalization version", tk.get("norm_version")),
        ("Pretokenizer version", tk.get("pretok_version")),
        ("Max token length", tk.get("max_token_len")),
        ("unk penalty (Q16)", tk.get("unk_penalty_q16")),
        ("Vocab CRC32C", f"0x{int(tk.get('vocab_crc32c', 0)):08x}"),
        ("Flags", ", ".join(tk.get("flag_names", [])) or "—"),
    ]
    return Panel(_kv_table(rows), title="Tokenizer", border_style="blue")


def render_index(reader: QbinReader) -> Panel:
    ix = reader.index
    if not ix:
        return Panel(_t("No retrieval index in this bank.", "dim"), title="Retrieval Index", border_style="blue")
    rows: List[Tuple[Any, Any]] = [
        ("Version", ix.get("version")),
        ("Documents", ix.get("doc_count")),
        ("Terms", ix.get("term_count")),
        ("Postings", ix.get("posting_count")),
        ("Block size", ix.get("block_size")),
        ("k1", _fmt_float(ix.get("k1"))),
        ("b", _fmt_float(ix.get("b"))),
        ("avgdl", _fmt_float(ix.get("avgdl"))),
        ("Tokenizer CRC32C", f"0x{int(ix.get('tokenizer_crc', 0)):08x}"),
        ("Postings size", human_size(ix.get("postings_size", 0))),
        ("Skip size", human_size(ix.get("skip_size", 0))),
        ("Doc map count", ix.get("doc_map_count")),
    ]
    return Panel(_kv_table(rows), title="Retrieval Index", border_style="blue")


# ---------------------------------------------------------------------------
# Comparison
# ---------------------------------------------------------------------------


def render_compare_summary(comparison: BankComparison) -> Panel:
    rows: List[Tuple[Any, Any]] = [
        ("Bank A", comparison.a_path),
        ("Bank B", comparison.b_path),
        ("Identical", "yes" if comparison.identical else "no"),
        ("Total differences", comparison.total_differences),
        ("Header changes", len(comparison.header_changes)),
        ("Section diffs", len(comparison.section_diffs)),
        ("Metadata diffs", len(comparison.metadata_diffs)),
        ("Tensor diffs", len(comparison.tensor_diffs)),
        ("Graph changes", len(comparison.graph_changes)),
        ("Strings changed", comparison.string_diff.get("changed", False)),
        ("Stats compared", comparison.stats_included),
    ]
    parts: List[Any] = [_kv_table(rows)]
    if comparison.header_changes:
        table = Table(title="Header changes", box=None, header_style="bold")
        table.add_column("Field", style="bold")
        table.add_column("A")
        table.add_column("B")
        for change in comparison.header_changes:
            table.add_row(change.field, str(change.old), str(change.new))
        parts.append(table)
    return Panel(Group(*parts), title="Comparison A ↔ B", border_style="magenta")


def render_compare_sections(comparison: BankComparison) -> Panel:
    if not comparison.section_diffs:
        return Panel(_t("No section differences.", "dim"), title="Section differences", border_style="magenta")
    table = Table(box=None, header_style="bold")
    table.add_column("ID", justify="right")
    table.add_column("Section", style="bold")
    table.add_column("Status")
    table.add_column("Changes")
    for diff in comparison.section_diffs:
        changes = "; ".join(f"{c.field}: {c.old} -> {c.new}" for c in diff.changes)
        table.add_row(str(diff.section_id), diff.name, diff.status, changes[:240] or "—")
    return Panel(table, title="Section differences", border_style="magenta")


def render_compare_metadata(comparison: BankComparison) -> Panel:
    if not comparison.metadata_diffs:
        return Panel(_t("No metadata differences.", "dim"), title="Metadata differences", border_style="magenta")
    table = Table(box=None, header_style="bold")
    table.add_column("Key", style="bold")
    table.add_column("Status")
    table.add_column("A")
    table.add_column("B")
    for diff in comparison.metadata_diffs:
        table.add_row(diff.key, diff.status, str(diff.old) if diff.old is not None else "—", str(diff.new) if diff.new is not None else "—")
    return Panel(table, title="Metadata differences", border_style="magenta")


def render_compare_tensors(comparison: BankComparison) -> Panel:
    if not comparison.tensor_diffs:
        return Panel(_t("No tensor differences.", "dim"), title="Tensor differences", border_style="magenta")
    table = Table(box=None, header_style="bold")
    table.add_column("Tensor", style="bold")
    table.add_column("Status")
    table.add_column("Changes")
    for diff in comparison.tensor_diffs:
        changes = "; ".join(f"{c.field}: {c.old} -> {c.new}" for c in diff.changes)
        table.add_row(diff.name, diff.status, changes[:260] or "—")
    return Panel(table, title="Tensor differences", border_style="magenta")


def render_compare_graph(comparison: BankComparison) -> Panel:
    if not comparison.graph_changes:
        return Panel(_t("No graph differences.", "dim"), title="Graph differences", border_style="magenta")
    table = Table(box=None, header_style="bold")
    table.add_column("Field", style="bold")
    table.add_column("A")
    table.add_column("B")
    for change in comparison.graph_changes:
        table.add_row(change.field, str(change.old)[:160], str(change.new)[:160])
    return Panel(table, title="Graph differences", border_style="magenta")


def render_compare_item(comparison: BankComparison, kind: str, key: Any) -> Panel:
    if kind == "compare_section":
        for diff in comparison.section_diffs:
            if diff.section_id == key:
                rows: List[Tuple[Any, Any]] = [("Section", f"#{diff.section_id} {diff.name}"), ("Status", diff.status)]
                for change in diff.changes:
                    rows.append((change.field, f"{change.old} -> {change.new}"))
                return Panel(_kv_table(rows), title="Section difference", border_style="magenta")
        return Panel(_t(f"No section difference for #{key}.", "dim"), title="Section difference", border_style="magenta")
    if kind == "compare_tensor":
        for diff in comparison.tensor_diffs:
            if diff.name == key:
                rows = [("Tensor", diff.name), ("Status", diff.status)]
                for change in diff.changes:
                    rows.append((change.field, f"{change.old} -> {change.new}"))
                return Panel(_kv_table(rows), title="Tensor difference", border_style="magenta")
        return Panel(_t(f"No tensor difference for {key}.", "dim"), title="Tensor difference", border_style="magenta")
    if kind == "compare_meta":
        for diff in comparison.metadata_diffs:
            if diff.key == key:
                rows = [("Key", diff.key), ("Status", diff.status), ("A", diff.old if diff.old is not None else "—"), ("B", diff.new if diff.new is not None else "—")]
                return Panel(_kv_table(rows), title="Metadata difference", border_style="magenta")
        return Panel(_t(f"No metadata difference for {key}.", "dim"), title="Metadata difference", border_style="magenta")
    return Panel(_t("Unknown comparison item.", "dim"), title="Comparison", border_style="magenta")


# ---------------------------------------------------------------------------
# Hex preview
# ---------------------------------------------------------------------------


def hex_context_total(reader: QbinReader, context: Optional[Tuple[str, Any]]) -> int:
    if context is None:
        return 0
    kind, key = context
    try:
        if kind == "section":
            sec = reader.section(int(key))
            return sec.size if sec else 0
        if kind == "tensor":
            tensor = reader.tensor(str(key))
            return tensor.data_size if tensor else 0
        if kind == "string":
            raw = reader.string_raw(int(key))
            return len(raw)
    except Exception:
        return 0
    return 0


def render_hex_preview(
    reader: QbinReader,
    context: Optional[Tuple[str, Any]],
    offset: int = 0,
    *,
    page_size: int = 512,
) -> Panel:
    if context is None:
        return Panel(_t("Select a section or tensor to preview its bytes.", "dim"), title="Hex Preview", border_style="blue")
    kind, key = context
    try:
        if kind == "section":
            info = reader.section_hex(int(key), offset=offset, length=page_size)
            title = f"Hex — section #{info['section_id']} {info['name']} [{offset}..{offset + info['length']}) of {info['total']} bytes"
        elif kind == "tensor":
            info = reader.tensor_hex(str(key), offset=offset, length=page_size)
            title = f"Hex — tensor {info['name']} data [{offset}..{offset + info['length']}) of {info['total']} bytes"
        elif kind == "string":
            raw = reader.string_raw(int(key))
            sub = raw[offset : offset + page_size]
            from .qbin_reader import hex_dump_lines

            info = {
                "offset": offset,
                "length": len(sub),
                "total": len(raw),
                "lines": hex_dump_lines(sub, base_offset=offset, width=16),
            }
            title = f"Hex — string #{key} [{offset}..{offset + len(sub)}) of {len(raw)} bytes"
        else:
            return Panel(_t("No hex preview for this item.", "dim"), title="Hex Preview", border_style="blue")
    except QbinError as exc:
        return Panel(_t(str(exc), "red"), title="Hex Preview", border_style="red")
    except Exception as exc:
        return Panel(_t(f"{type(exc).__name__}: {exc}", "red"), title="Hex Preview", border_style="red")
    start = offset
    end = offset + info["length"]
    total = info["total"]
    nav = f"showing bytes {start}–{max(start, end - 1) if info['length'] else start} of {total} (page {page_size}; z = prev, x = next)"
    body = Text("\n".join(info["lines"]), style="monospace", no_wrap=True)
    return Panel(Group(_t(nav, "dim"), body), title=title, border_style="blue")


# ---------------------------------------------------------------------------
# Error / help / status
# ---------------------------------------------------------------------------


_ERROR_HINTS = {
    "legacy_v1": "This is a legacy qbin v1/v1.1 file. Migrate it to v2 with the migration procedure in docs/spec/migration-v1-to-v2.md.",
    "bad_magic": "The file does not start with the qbin v2 magic. Check the path and file type.",
    "unsupported_version": "This qbin version or payload version is newer/incompatible with this reader.",
    "unsupported_feature": "The file uses header flags or features this reader does not understand.",
    "truncated": "The file is shorter than its header/footer claim. Re-copy or recompile the bank.",
    "io_error": "The file could not be opened or mapped. Check permissions and that it is a regular file.",
    "bad_header_crc": "Header checksum failed; the file is corrupt.",
    "bad_footer": "Footer validation failed; the file may be partially written or corrupt.",
    "bad_file_crc": "Whole-file checksum failed; the file is corrupt.",
    "bad_directory_crc": "Section directory checksum failed; the file is corrupt.",
    "bad_section_crc": "A section checksum failed; the section payload is corrupt.",
    "bad_section_bounds": "A section or payload region extends outside the file or overlaps another region.",
    "section_overlap": "Two section byte ranges overlap; the directory is malformed.",
    "misaligned_section": "A section offset does not satisfy the format's alignment rules.",
    "duplicate_section": "The section directory contains the same section ID more than once.",
    "unknown_required_section": "A required feature section is missing or has an unexpected kind.",
    "bad_directory": "The section directory fixture/table is malformed.",
    "bad_record_size": "A section's declared record size does not match the format.",
    "limit_exceeded": "A count or size exceeds the reader's defensive safety limit.",
    "bad_string_pool": "The string pool is malformed or its entries are not sorted/unique.",
    "bad_meta": "Metadata records are malformed.",
    "bad_tensor": "Tensor descriptors or data regions are malformed.",
    "bad_quant": "Tensor quantization parameters are malformed.",
    "bad_graph": "Graph topology records are malformed.",
    "bad_attr": "Graph attribute records are malformed.",
    "bad_tokenizer": "Tokenizer configuration is malformed.",
    "bad_index": "Retrieval index configuration is malformed.",
}


def render_error(path: Any, exc: BaseException) -> Panel:
    if isinstance(exc, QbinError):
        lines: List[Tuple[Any, Any]] = [
            ("Path", str(path)),
            ("Error code", exc.code),
            ("Message", exc.message),
        ]
        if exc.section_id is not None:
            lines.append(("Section", exc.section_id))
        if exc.offset is not None:
            lines.append(("Offset", f"0x{exc.offset:x} ({exc.offset})"))
        hint = _ERROR_HINTS.get(exc.code, "The file failed qbin v2 validation.")
        lines.append(("Hint", hint))
    else:
        lines = [
            ("Path", str(path)),
            ("Error", type(exc).__name__),
            ("Message", str(exc)),
            ("Hint", "Unexpected error while reading the bank."),
        ]
    return Panel(_kv_table(lines), title="Unable to load model", border_style="red", style="red")


def render_help() -> Panel:
    table = Table(box=None, header_style="bold")
    table.add_column("Key", style="bold cyan")
    table.add_column("Action")
    bindings = [
        ("↑/↓ / ←/→", "Navigate tree / expand / collapse"),
        ("Enter", "Select node / run search in search box"),
        ("s or /", "Focus search box (supports prefixes: tensor:, meta:, section:, string:, node:)"),
        ("c", "Focus compare-path box; Enter loads bank B"),
        ("t", "Focus navigation tree"),
        ("r", "Reload current bank from disk"),
        ("e", "Export a Markdown report next to the bank (<bank>.report.md)"),
        ("z / x", "Previous / next hex page for the selected section or tensor"),
        ("?", "Show this help"),
        ("q", "Close explorer screen (pop screen, or quit standalone app; unbound when embedded)"),
    ]
    for key, action in bindings:
        table.add_row(key, action)
    return Panel(table, title="Explorer Help", border_style="cyan")


def render_status(message: str, *, level: str = "info") -> Text:
    palette = {"info": "cyan", "ok": "green", "warn": "yellow", "error": "bold red"}
    return Text(message, style=palette.get(level, "cyan"))


__all__ = [
    "render_overview",
    "render_section",
    "render_metadata_entry",
    "render_metadata_summary",
    "render_strings_summary",
    "render_string_detail",
    "render_tensor",
    "render_tensor_group",
    "render_tensors_summary",
    "render_graph_overview",
    "render_graph_node",
    "render_graph_edge",
    "render_tokenizer",
    "render_index",
    "render_compare_summary",
    "render_compare_sections",
    "render_compare_metadata",
    "render_compare_tensors",
    "render_compare_graph",
    "render_compare_item",
    "render_hex_preview",
    "hex_context_total",
    "render_error",
    "render_help",
    "render_status",
]
