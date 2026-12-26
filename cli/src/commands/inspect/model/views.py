"""Pure text view-model helpers shared by the Rich and Textual front-ends."""

from __future__ import annotations

from typing import Any

from .formats import format_bytes, format_number
from .qbin import GraphEdge, GraphNode, QBinDocument, SearchHit, SectionInfo, TensorInfo


def graph_tree_entries(doc: QBinDocument) -> list[tuple[int, str, int]]:
    """Return ``(depth, label, node_id)`` rows for the graph hierarchy tree."""
    graph = doc.graph
    if not graph or not graph.nodes:
        return []
    entries: list[tuple[int, str, int]] = []
    expanded: set[int] = set()

    def walk(node_id: int, depth: int, via: str = "") -> None:
        node = graph.node(node_id)
        if node is None:
            return
        suffix = f"  ({via})" if via else ""
        repeat = node_id in expanded
        label = f"#{node.id} {node.name} [{node.op_name}]{suffix}"
        if repeat:
            label += "  (shared)"
        entries.append((depth, label, node_id))
        if repeat or depth > 64:
            return
        expanded.add(node_id)
        for child_id, edge in graph.children_of(node_id):
            walk(child_id, depth + 1, f"slot {edge.src_slot}->{edge.dst_slot}")

    for root in graph.roots():
        walk(root, 0)
    included = {node_id for _, _, node_id in entries}
    for node in graph.nodes:
        if node.id not in included:
            entries.append((0, f"#{node.id} {node.name} [{node.op_name}] (detached)", node.id))
    return entries


def ascii_graph_tree(doc: QBinDocument) -> list[str]:
    entries = graph_tree_entries(doc)
    if not entries:
        return ["(no graph)"]
    lines: list[str] = []
    stack: list[tuple[int, bool]] = []
    for idx, (depth, label, _node_id) in enumerate(entries):
        is_last = True
        for j in range(idx + 1, len(entries)):
            if entries[j][0] < depth:
                break
            if entries[j][0] == depth:
                is_last = False
                break
        prefix = "  " * depth
        if depth > 0:
            prefix = "  " * (depth - 1) + ("└─ " if is_last else "├─ ")
        lines.append(prefix + label)
    return lines


def node_detail_rows(doc: QBinDocument, node: GraphNode) -> list[tuple[str, str]]:
    rows: list[tuple[str, str]] = [
        ("node", f"#{node.id} {node.name}"),
        ("op", f"{node.op_name} ({node.op})"),
        ("output slots", str(node.output_count)),
        ("incoming edges", str(len(node.incoming))),
        ("outgoing edges", str(len(node.outgoing))),
    ]
    if node.flags:
        rows.append(("flags", f"0x{node.flags:x}"))
    graph = doc.graph
    for edge in node.incoming:
        src = graph.node(edge.src_node) if graph else None
        src_name = src.name if src else f"node#{edge.src_node}"
        rows.append((f"input slot {edge.dst_slot}",
                     f"edge #{edge.index}: {src_name}:{edge.src_slot} -> this"))
    for edge in node.outgoing:
        dst = graph.node(edge.dst_node) if graph else None
        dst_name = dst.name if dst else f"node#{edge.dst_node}"
        rows.append((f"output slot {edge.src_slot}",
                     f"edge #{edge.index}: this -> {dst_name}:{edge.dst_slot}"))
    for attr in node.attrs:
        value_text = attr.display_value()
        kind = attr.type_name
        if attr.type_name == "tensor":
            if isinstance(attr.value, int) and 0 <= attr.value < len(doc.tensors):
                t = doc.tensors[attr.value]
                value_text = f"#{t.id} {t.name} {t.dtype_name}{t.shape_text}"
            elif attr.value_type == 0 and isinstance(attr.value, int) and 0 <= attr.value < len(doc.tensors):
                t = doc.tensors[attr.value]
                value_text = f"#{t.id} {t.name} {t.dtype_name}{t.shape_text}"
        rows.append((f"attr.{attr.key} [{kind}]", value_text))
    return rows


def edge_detail_rows(doc: QBinDocument, edge: GraphEdge) -> list[tuple[str, str]]:
    graph = doc.graph
    src = graph.node(edge.src_node) if graph else None
    dst = graph.node(edge.dst_node) if graph else None
    return [
        ("edge", str(edge.index)),
        ("source", f"#{edge.src_node} {src.name if src else '?'} [{src.op_name if src else '?'}]"),
        ("source slot", str(edge.src_slot)),
        ("target", f"#{edge.dst_node} {dst.name if dst else '?'} [{dst.op_name if dst else '?'}]"),
        ("target slot", str(edge.dst_slot)),
        ("flags", f"0x{edge.flags:x}"),
    ]


def section_detail_rows(doc: QBinDocument, sec: SectionInfo) -> list[tuple[str, str]]:
    rows = list(sec.rows())
    rows.append(("hex preview bytes", format_bytes(min(sec.size, 512))))
    return rows


def tensor_detail_rows(doc: QBinDocument, tensor: TensorInfo) -> list[tuple[str, str]]:
    rows = list(tensor.rows())
    if tensor.layout == 0:
        rows.append(("layout note", "last dimension contiguous"))
    else:
        rows.append(("layout note", "first dimension contiguous"))
    return rows


def tensor_list_subtitle(tensor: TensorInfo) -> str:
    quant = f" {tensor.quant_name}" if tensor.quant_scheme else ""
    return f"{tensor.dtype_name}{quant} {tensor.shape_text} · {format_bytes(tensor.data_size)}"


def histogram_lines(hist, *, width: int = 32) -> list[str]:
    max_count = max(1, hist.max_count)
    lines: list[str] = []
    for i, count in enumerate(hist.counts):
        lo = hist.edges[i]
        hi = hist.edges[i + 1]
        bar_len = int(round(width * count / max_count)) if count else 0
        bar = "█" * bar_len
        lines.append(f"[{format_number(lo):>11}, {format_number(hi):>11}) │{bar:<{width}}│ {count}")
    return lines


def histogram_summary_rows(hist) -> list[tuple[str, str]]:
    rows = [
        ("bins", str(hist.bins)),
        ("sampled values", f"{hist.sampled} / {hist.total}"),
        ("max bin count", str(hist.max_count)),
    ]
    rows.extend(hist.stats.as_rows())
    return rows


def activation_detail_rows(entry) -> list[tuple[str, str]]:
    return list(entry.stats().as_rows())


def overview_rows(doc: QBinDocument) -> list[tuple[str, str]]:
    rows = list(doc.summary_rows())
    if doc.header and not doc.is_demo:
        rows.append(("qbin version", f"{doc.header.version_major}.{doc.header.version_minor}"))
        rows.append(("directory size", str(doc.header.directory_size)))
        rows.append(("footer offset", f"0x{doc.header.footer_offset:x}"))
    return rows


def meta_rows(doc: QBinDocument) -> list[tuple[str, str, str]]:
    return [(entry.key, entry.type_name, entry.display_value()) for entry in doc.meta]


def search_hit_rows(hit: SearchHit) -> tuple[str, str, str]:
    return (hit.kind, hit.title, hit.subtitle)


def tensor_preview_with_stats(doc: QBinDocument, tensor: TensorInfo, *,
                              histogram_bins: int = 24, limit: int = 250_000) -> dict[str, Any]:
    try:
        hist = doc.tensor_histogram(tensor, bins=histogram_bins, limit=limit)
        preview = doc.tensor_preview(tensor)
    except Exception as exc:  # QBinError and defensive catch for UI
        return {"ok": False, "error": str(exc), "lines": [f"decode error: {exc}"]}
    return {
        "ok": True,
        "histogram": hist,
        "preview": preview,
        "rows": histogram_summary_rows(hist),
        "hist_lines": histogram_lines(hist),
    }


__all__ = [
    "graph_tree_entries", "ascii_graph_tree", "node_detail_rows",
    "edge_detail_rows", "section_detail_rows", "tensor_detail_rows",
    "tensor_list_subtitle", "histogram_lines", "histogram_summary_rows",
    "activation_detail_rows", "overview_rows", "meta_rows", "search_hit_rows",
    "tensor_preview_with_stats",
]
