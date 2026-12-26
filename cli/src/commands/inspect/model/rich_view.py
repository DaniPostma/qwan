"""Plain Rich console renderer for ``qwan inspect model --no-tui``."""

from __future__ import annotations

import sys
from typing import Callable, Iterable

from .activation import (
    ActivationCatalog,
    ActivationEntry,
    build_activation_catalog,
    load_activation_file,
)
from .demo import build_demo_document
from .errors import ActivationError, QBinError
from .formats import format_number
from .qbin import QBinDocument, load_qbin
from .views import (
    activation_detail_rows,
    ascii_graph_tree,
    edge_detail_rows,
    histogram_lines,
    histogram_summary_rows,
    meta_rows,
    node_detail_rows,
    overview_rows,
    search_hit_rows,
    section_detail_rows,
    tensor_detail_rows,
    tensor_list_subtitle,
    tensor_preview_with_stats,
)

try:  # Rich is optional at import time so --help works without it.
    from rich.console import Console, Group
    from rich.panel import Panel
    from rich.table import Table
    from rich.text import Text
    RICH_AVAILABLE = True
except Exception:  # pragma: no cover - fallback path
    Console = None  # type: ignore[assignment]
    Group = None  # type: ignore[assignment]
    Panel = None  # type: ignore[assignment]
    Table = None  # type: ignore[assignment]
    Text = None  # type: ignore[assignment]
    RICH_AVAILABLE = False


def _kv_table(title: str, rows: Iterable[tuple[str, str]]) -> "Table":
    table = Table(title=title, show_header=True, header_style="bold", expand=True)
    table.add_column("field", style="cyan", no_wrap=True)
    table.add_column("value", overflow="fold")
    for key, value in rows:
        table.add_row(str(key), str(value))
    return table


def _list_table(title: str, columns: list[str], rows: list[tuple[str, ...]]) -> "Table":
    table = Table(title=title, show_header=True, header_style="bold", expand=True)
    for i, column in enumerate(columns):
        table.add_column(column, no_wrap=(i == 0))
    for row in rows:
        table.add_row(*[str(c) for c in row])
    return table


def _text_panel(title: str, lines: list[str]) -> "Panel":
    body = "\n".join(lines) if lines else "(empty)"
    return Panel(Text(body), title=title, border_style="blue")


def _render_overview(doc: QBinDocument, console: "Console") -> None:
    console.print(_kv_table("Model overview", overview_rows(doc)))
    console.print(_list_table(
        "Metadata", ["key", "type", "value"], meta_rows(doc),
    ))


def _render_sections(doc: QBinDocument, console: "Console",
                     section_id: int | None = None) -> None:
    rows = [
        (str(s.id), s.name, s.kind_name, f"0x{s.offset:x}", str(s.size),
         str(s.count), str(s.alignment), f"0x{s.crc32c_val:08x}")
        for s in doc.sections
    ]
    console.print(_list_table(
        "Sections", ["id", "name", "kind", "offset", "size", "count", "align", "crc32c"], rows,
    ))
    targets = [s for s in doc.sections if section_id is None or s.id == section_id]
    if section_id is not None and not targets:
        console.print(f"[red]section {section_id} not found[/red]")
    for sec in targets:
        console.print(_kv_table(
            f"Section {sec.id} — {sec.name}",
            section_detail_rows(doc, sec) + list(sec.rows()),
        ))
        console.print(_text_panel(
            f"Hex preview — section {sec.id} @ 0x{sec.offset:x}",
            doc.hex_preview(sec, max_bytes=512, lines=32),
        ))


def _render_graph(doc: QBinDocument, console: "Console", node_name: str | None = None) -> None:
    console.print(_text_panel("Graph tree", ascii_graph_tree(doc)))
    graph = doc.graph
    if not graph:
        console.print("[yellow]No graph sections present.[/yellow]")
        return
    node_rows = [
        (str(n.id), n.name, n.op_name, str(n.in_edge_count), str(n.output_count),
         ", ".join(f"{a.key}={a.display_value()}" for a in n.attrs))
        for n in graph.nodes
    ]
    console.print(_list_table(
        "Layers / nodes", ["id", "name", "op", "inputs", "outputs", "attributes"], node_rows,
    ))
    selected: list = [n for n in graph.nodes if n.name == node_name] if node_name else graph.nodes[:1]
    if node_name is not None and not selected:
        console.print(f"[red]node '{node_name}' not found[/red]")
    elif node_name is None and len(graph.nodes) > 1:
        console.print("[dim]Showing first node detail; pass --node NAME to inspect another.[/dim]")
    for node in selected:
        console.print(_kv_table(f"Node #{node.id} — {node.name}",
                                node_detail_rows(doc, node)))
    console.print(_list_table(
        "Edges", ["edge", "source", "dst", "slots"],
        [
            (str(e.index), f"#{e.src_node} {graph.node(e.src_node).name if graph.node(e.src_node) else '?'}",
             f"#{e.dst_node} {graph.node(e.dst_node).name if graph.node(e.dst_node) else '?'}",
             f"{e.src_slot} -> {e.dst_slot}")
            for e in graph.edges
        ],
    ))


def _render_tensors(doc: QBinDocument, console: "Console",
                    tensor_name: str | None = None, hist_bins: int = 24) -> None:
    if not doc.tensors:
        console.print("[yellow]No tensor sections present.[/yellow]")
        return
    rows = [
        (str(t.id), t.name, t.dtype_name, t.shape_text, t.quant_name,
         str(t.data_size), f"0x{t.data_offset:x}")
        for t in doc.tensors
    ]
    console.print(_list_table(
        "Tensors", ["id", "name", "dtype", "shape", "quant", "bytes", "offset"], rows,
    ))
    targets = [t for t in doc.tensors if tensor_name in (None, t.name)]
    if tensor_name is not None and not targets:
        console.print(f"[red]tensor '{tensor_name}' not found[/red]")
        return
    if tensor_name is None:
        targets = targets[:1]
        if len(doc.tensors) > 1:
            console.print("[dim]Showing first tensor; pass --tensor NAME to inspect another.[/dim]")
    for tensor in targets:
        console.print(_kv_table(f"Tensor #{tensor.id} — {tensor.name}",
                                tensor_detail_rows(doc, tensor)))
        preview = tensor_preview_with_stats(doc, tensor, histogram_bins=hist_bins)
        if not preview.get("ok"):
            console.print(f"[red]{preview['error']}[/red]")
            continue
        console.print(_kv_table("Statistics", preview["rows"]))
        console.print(_text_panel(f"Weight histogram ({hist_bins} bins)",
                                  preview["hist_lines"]))
        console.print(_text_panel("Decoded value preview", preview["preview"]))


def _render_activations(doc: QBinDocument, console: "Console",
                        catalog: ActivationCatalog,
                        activation_name: str | None = None) -> None:
    rows = [
        (e.name, e.source, "[" + ", ".join(str(d) for d in e.shape) + "]",
         str(len(e.values)), e.subtitle)
        for e in catalog.entries
    ]
    console.print(_list_table(
        "Activation samples", ["name", "source", "shape", "values", "subtitle"], rows,
    ))
    if activation_name is not None:
        entry = catalog.get(activation_name)
        if entry is None:
            console.print(f"[red]activation '{activation_name}' not found[/red]")
            return
    else:
        if not catalog.entries:
            console.print("[yellow]No activation samples available.[/yellow]")
            return
        console.print("[dim]Showing first activation sample; pass --activation to select others.[/dim]")
        entry = catalog.entries[0]
    console.print(_kv_table(f"Activation — {entry.name}",
                            activation_detail_rows(entry)))
    console.print(_text_panel("Heatmap", entry.heatmap(max_cols=32, max_rows=12)))
    preview = ", ".join(format_number(v) for v in entry.values[:48])
    console.print(_text_panel("Sample values", [preview]))


def _render_search(doc: QBinDocument, console: "Console", query: str) -> None:
    hits = doc.search(query)
    if not hits:
        console.print(f"No matches for '{query}'.")
        return
    console.print(_list_table(
        f"Search results — {query}", ["kind", "title", "details"],
        [search_hit_rows(h) for h in hits],
    ))


def _plain_print(doc: QBinDocument, *, section_id: int | None, tensor_name: str | None,
                 node_name: str | None, activation_name: str | None,
                 activation_path: str | None, activation_tensor: str | None,
                 query: str | None, hist_bins: int,
                 out: Callable[[str], None]) -> None:
    def dump(title: str, rows: Iterable[tuple[str, str]]) -> None:
        out(title)
        for key, value in rows:
            out(f"  {key}: {value}")

    dump("Model overview", overview_rows(doc))
    dump("Metadata", [(k, f"[{t}] {v}") for k, t, v in meta_rows(doc)])
    out("Sections")
    for s in doc.sections:
        out(f"  {s.id:3d} {s.name:<18} kind={s.kind_name:<16} off=0x{s.offset:x} "
            f"size={s.size} count={s.count} align={s.alignment} crc32c=0x{s.crc32c_val:08x}")
        if section_id is None or section_id == s.id:
            for line in doc.hex_preview(s, max_bytes=128, lines=8):
                out("      " + line)
    if doc.graph:
        out("Graph tree")
        for line in ascii_graph_tree(doc):
            out("  " + line)
        out("Nodes")
        for n in doc.graph.nodes:
            out(f"  #{n.id} {n.name} [{n.op_name}] inputs={n.in_edge_count} outputs={n.output_count}")
        if node_name is not None:
            matching = [n for n in doc.graph.nodes if n.name == node_name]
            if not matching:
                out(f"  node '{node_name}' not found")
        else:
            matching = doc.graph.nodes[:1]
            if len(doc.graph.nodes) > 1:
                out("  (showing detail for first node; pass --node NAME for another)")
        for node in matching:
            dump(f"Node #{node.id} {node.name}", node_detail_rows(doc, node))
        out("Edges")
        for edge in doc.graph.edges:
            src = doc.graph.node(edge.src_node)
            dst = doc.graph.node(edge.dst_node)
            out(f"  #{edge.index}: #{edge.src_node} {src.name if src else '?'}:{edge.src_slot}"
                f" -> #{edge.dst_node} {dst.name if dst else '?'}:{edge.dst_slot}")
    out("Tensors")
    for t in doc.tensors:
        out(f"  #{t.id} {t.name} {tensor_list_subtitle(t)}")
        if tensor_name in (None, t.name):
            if tensor_name is None and t is not doc.tensors[0]:
                continue
            for key, value in tensor_detail_rows(doc, t):
                out(f"      {key}: {value}")
            preview = tensor_preview_with_stats(doc, t, histogram_bins=hist_bins)
            if preview.get("ok"):
                for key, value in preview["rows"]:
                    out(f"      {key}: {value}")
                for line in preview["hist_lines"]:
                    out("      " + line)
                for line in preview["preview"]:
                    out("      " + line)
            else:
                out(f"      decode error: {preview['error']}")
    try:
        catalog = build_activation_catalog(
            doc, activation_path=activation_path,
            activation_tensor=activation_tensor)
    except ActivationError as exc:
        out(f"Activation error: {exc}")
        catalog = ActivationCatalog()
    if catalog.entries:
        out("Activations")
        for entry in catalog.entries:
            if activation_name is not None and entry.name != activation_name:
                continue
            out(f"  {entry.name} source={entry.source} shape={entry.shape}")
            if activation_name is None and entry is not catalog.entries[0]:
                continue
            for key, value in activation_detail_rows(entry):
                out(f"      {key}: {value}")
            for line in entry.heatmap(max_cols=32, max_rows=8):
                out("      " + line)
    if query:
        out(f"Search: {query}")
        for hit in doc.search(query):
            out(f"  ({hit.kind}) {hit.title} — {hit.subtitle}")


def run_rich_inspect(
    doc: QBinDocument,
    *,
    section: int | None = None,
    tensor: str | None = None,
    node: str | None = None,
    activation: str | None = None,
    activation_file: str | None = None,
    activation_tensor: str | None = None,
    query: str | None = None,
    hist_bins: int = 24,
    plain: bool = False,
    width: int | None = None,
) -> int:
    """Render the non-TUI inspection report. Returns process exit code."""
    if not RICH_AVAILABLE:
        _plain_print(doc, section_id=section, tensor_name=tensor, node_name=node,
                     activation_name=activation, activation_path=activation_file,
                     activation_tensor=activation_tensor, query=query,
                     hist_bins=hist_bins, out=print)
        return 0
    console = Console(no_color=plain, width=width, highlight=False)
    if plain:
        _plain_print(doc, section_id=section, tensor_name=tensor, node_name=node,
                     activation_name=activation, activation_path=activation_file,
                     activation_tensor=activation_tensor, query=query,
                     hist_bins=hist_bins, out=console.print)
        return 0
    try:
        _render_overview(doc, console)
        _render_sections(doc, console, section)
        _render_graph(doc, console, node)
        _render_tensors(doc, console, tensor, hist_bins)
        try:
            catalog = build_activation_catalog(
                doc, activation_path=activation_file,
                activation_tensor=activation_tensor)
        except ActivationError as exc:
            console.print(Panel(str(exc), title="Activation data error", border_style="red"))
            catalog = ActivationCatalog()
        _render_activations(doc, console, catalog, activation)
        if query:
            _render_search(doc, console, query)
    except QBinError as exc:
        console.print(Panel(str(exc), title=f"Error: {exc.code}", border_style="red"))
        return 1
    return 0


def print_error(error: Exception, *, plain: bool = False) -> None:
    if RICH_AVAILABLE and not plain:
        console = Console()
        code = getattr(error, "code", "error")
        console.print(Panel(str(error), title=f"qwan inspect model — {code}",
                            border_style="red"))
    else:
        print(str(error), file=sys.stderr)


__all__ = ["run_rich_inspect", "print_error", "RICH_AVAILABLE"]
