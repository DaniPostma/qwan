"""Textual model explorer TUI for ``qwan inspect model``.

Layout: global search bar + tabbed split panes.
  Graph     — graph hierarchy Tree | node & edge inspector
  Layers    — node table + edge table | node/edge detail
  Tensors   — tensor table | details, stats, histogram, decoded preview
  Sections  — section directory | kind/offset/size/alignment/CRC + hex preview
  Activations — activation catalog | shape/stats/colored heatmap/sample values
  Search    — hits table; Enter or row click jumps to the owning view
"""

from __future__ import annotations

import math
from typing import Any

from .activation import (
    ActivationCatalog,
    ActivationEntry,
    activation_metadata_rows,
    build_activation_catalog,
)
from .errors import ActivationError, QBinError
from .formats import format_bytes, format_number, heatmap_ramp_char, heatmap_rows
from .qbin import QBinDocument, SearchHit
from .views import (
    edge_detail_rows,
    graph_tree_entries,
    histogram_lines,
    histogram_summary_rows,
    meta_rows,
    node_detail_rows,
    overview_rows,
    section_detail_rows,
    tensor_detail_rows,
    tensor_list_subtitle,
    tensor_preview_with_stats,
)

try:
    from textual.app import App, ComposeResult
    from textual.containers import Horizontal, Vertical
    from textual.widgets import (
        DataTable,
        Footer,
        Header,
        Input,
        RichLog,
        Static,
        TabbedContent,
        TabPane,
        Tree,
    )
    from rich.table import Table
    from rich.text import Text
    TUI_AVAILABLE = True
except Exception:  # pragma: no cover - import failure handled by CLI fallback
    TUI_AVAILABLE = False

    class ModelExplorerApp:  # type: ignore[no-redef]
        """Placeholder raised when Textual is not installed."""

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            raise RuntimeError(
                "Textual is not available; install textual or use --no-tui")


def _as_plain_strings(rows: list[tuple[str, str]]) -> str:
    if not rows:
        return "(none)"
    width = max(len(str(k)) for k, _ in rows)
    return "\n".join(f"{str(k):<{width}}  {v}" for k, v in rows)


if TUI_AVAILABLE:

    class ModelExplorerApp(App):
        """Interactive QWAN model explorer."""

        TITLE = "QWAN Model Explorer"
        SUB_TITLE = "qbin v2 inspector"
        CSS = """
        Screen { layout: vertical; }
        #search-bar { height: auto; padding: 0 1; }
        #search-input { width: 1fr; }
        #search-status { height: 1; padding: 0 1; color: $text-muted; }
        #tabs { height: 1fr; }
        TabbedContent { height: 1fr; }
        TabPane { height: 1fr; padding: 0 1; }
        .split { height: 1fr; }
        .left-pane { width: 44%; height: 1fr; }
        .right-pane { width: 56%; height: 1fr; }
        #graph-tree { width: 44%; height: 1fr; }
        #graph-detail { width: 56%; height: 1fr; }
        #nodes-table { height: 3fr; }
        #edges-table { height: 2fr; }
        #node-detail { width: 1fr; height: 1fr; }
        #tensors-table { width: 44%; height: 1fr; }
        #tensor-detail { width: 56%; height: 1fr; }
        #sections-table { width: 40%; height: 1fr; }
        #section-detail { width: 60%; height: 1fr; }
        #activations-table { width: 38%; height: 1fr; }
        #activation-detail { width: 62%; height: 1fr; }
        #search-table { height: 1fr; }
        DataTable { height: 1fr; }
        RichLog { height: 1fr; }
        """
        BINDINGS = [
            ("q", "quit", "Quit"),
            ("slash", "focus_search", "Search"),
            ("r", "refresh_data", "Refresh"),
            ("1", "tab_graph", "Graph"),
            ("2", "tab_layers", "Layers"),
            ("3", "tab_tensors", "Tensors"),
            ("4", "tab_sections", "Sections"),
            ("5", "tab_activations", "Activations"),
            ("6", "tab_search", "Search"),
        ]

        def __init__(
            self,
            doc: QBinDocument,
            catalog: ActivationCatalog | None = None,
            *,
            initial_tab: str = "graph",
            initial_tensor: str | None = None,
            initial_node: str | None = None,
            initial_section: int | None = None,
            initial_activation: str | None = None,
            initial_query: str | None = None,
            hist_bins: int = 24,
        ) -> None:
            super().__init__()
            self.doc = doc
            self.catalog = catalog or ActivationCatalog()
            self.hist_bins = hist_bins
            self.initial_tab = initial_tab
            self.initial_tensor = initial_tensor
            self.initial_node = initial_node
            self.initial_section = initial_section
            self.initial_activation = initial_activation
            self.initial_query = initial_query
            self.nodes = list(doc.graph.nodes) if doc.graph else []
            self.tensors = list(doc.tensors)
            self.sections = list(doc.sections)
            self.activations = list(self.catalog.entries)
            self.hits: list[SearchHit] = []
            self._graph_tree_nodes: dict[int, Any] = {}
            self._pending_tab = initial_tab

        # -- composition -------------------------------------------------
        def compose(self) -> ComposeResult:
            yield Header()
            with Vertical(id="search-bar"):
                yield Input(
                    placeholder="Search tensors, nodes, ops, attributes, sections, strings, metadata…",
                    id="search-input",
                )
                yield Static("type to search · Enter runs search · Esc clears", id="search-status")
            with TabbedContent(id="tabs"):
                with TabPane("Graph", id="tab-graph"):
                    with Horizontal(classes="split"):
                        yield Tree(f"Graph — {self.doc.path or 'demo model'}",
                                   id="graph-tree")
                        yield RichLog(id="graph-detail", wrap=True, highlight=False,
                                      markup=False)
                with TabPane("Layers", id="tab-layers"):
                    with Horizontal(classes="split"):
                        with Vertical(classes="left-pane"):
                            yield DataTable(id="nodes-table", cursor_type="row",
                                            zebra_stripes=True)
                            yield DataTable(id="edges-table", cursor_type="row",
                                            zebra_stripes=True)
                        yield RichLog(id="node-detail", wrap=True, highlight=False,
                                      markup=False)
                with TabPane("Tensors", id="tab-tensors"):
                    with Horizontal(classes="split"):
                        yield DataTable(id="tensors-table", cursor_type="row",
                                        zebra_stripes=True)
                        yield RichLog(id="tensor-detail", wrap=True,
                                      highlight=False, markup=False)
                with TabPane("Sections", id="tab-sections"):
                    with Horizontal(classes="split"):
                        yield DataTable(id="sections-table", cursor_type="row",
                                        zebra_stripes=True)
                        yield RichLog(id="section-detail", wrap=True,
                                      highlight=False, markup=False)
                with TabPane("Activations", id="tab-activations"):
                    with Horizontal(classes="split"):
                        yield DataTable(id="activations-table", cursor_type="row",
                                        zebra_stripes=True)
                        yield RichLog(id="activation-detail", wrap=True,
                                      highlight=False, markup=False)
                with TabPane("Search", id="tab-search"):
                    yield DataTable(id="search-table", cursor_type="row",
                                    zebra_stripes=True)
            yield Footer()

        # -- mount / population -----------------------------------------
        def on_mount(self) -> None:
            if self.doc.is_demo:
                self.sub_title = "deterministic demo model"
            self._populate_graph_tree()
            self._populate_nodes_table()
            self._populate_edges_table()
            self._populate_tensors_table()
            self._populate_sections_table()
            self._populate_activations_table()
            self._populate_search_table()
            try:
                tabs = self.query_one("#tabs", TabbedContent)
                target = self._resolve_initial_tab()
                tabs.active = target
            except Exception:
                pass
            # Initial selections.
            try:
                if self.initial_node:
                    node = self.doc.node_by_name(self.initial_node)
                    if node is not None:
                        self._show_node(node)
                else:
                    self._show_overview_detail()
            except Exception:
                pass
            try:
                if self.initial_tensor:
                    tensor = self.doc.tensor_by_name(self.initial_tensor)
                    if tensor is not None:
                        self._select_table_row("#tensors-table",
                                               self.tensors.index(tensor))
                        self._show_tensor(tensor)
                elif self.tensors:
                    self._show_tensor(self.tensors[0])
                else:
                    self._write_kv("#tensor-detail", "Tensors",
                                   [("status", "no tensor sections present")])
            except Exception:
                pass
            try:
                if self.initial_section is not None:
                    sec = self.doc.section(self.initial_section)
                    if sec is not None:
                        self._select_table_row("#sections-table",
                                               self.sections.index(sec))
                        self._show_section(sec)
                elif self.sections:
                    self._show_section(self.sections[0])
            except Exception:
                pass
            try:
                if self.initial_activation:
                    entry = self.catalog.get(self.initial_activation)
                    if entry is not None:
                        self._select_table_row("#activations-table",
                                               self.activations.index(entry))
                        self._show_activation(entry)
                elif self.activations:
                    self._show_activation(self.activations[0])
                else:
                    self._write_kv("#activation-detail", "Activations",
                                   [("status", "no activation samples")])
            except Exception:
                pass
            try:
                if self.initial_query:
                    search = self.query_one("#search-input", Input)
                    search.value = self.initial_query
                    self._run_search(self.initial_query, jump=False)
            except Exception:
                pass
            try:
                self.query_one("#graph-tree", Tree).focus()
            except Exception:
                pass

        def _resolve_initial_tab(self) -> str:
            mapping = {
                "graph": "tab-graph", "layers": "tab-layers",
                "tensors": "tab-tensors", "sections": "tab-sections",
                "activations": "tab-activations", "search": "tab-search",
            }
            tab = mapping.get(self.initial_tab, "tab-graph")
            if self.initial_tensor:
                tab = "tab-tensors"
            elif self.initial_section is not None:
                tab = "tab-sections"
            elif self.initial_activation:
                tab = "tab-activations"
            elif self.initial_node:
                tab = "tab-layers"
            elif self.initial_query:
                tab = "tab-search"
            return tab

        def _populate_graph_tree(self) -> None:
            tree = self.query_one("#graph-tree", Tree)
            tree.root.expand()
            entries = graph_tree_entries(self.doc)
            if not entries:
                tree.root.add_leaf("(no graph sections present)", data=None)
                self._write_kv("#graph-detail", "Model overview",
                               overview_rows(self.doc))
                return
            stack: list[tuple[int, Any]] = [(-1, tree.root)]
            for depth, label, node_id in entries:
                while stack and stack[-1][0] >= depth:
                    stack.pop()
                parent = stack[-1][1] if stack else tree.root
                tree_node = parent.add(label, data=("node", node_id),
                                       expand=True)
                stack.append((depth, tree_node))
                self._graph_tree_nodes.setdefault(node_id, tree_node)
            self._show_overview_detail()

        def _populate_nodes_table(self) -> None:
            table = self.query_one("#nodes-table", DataTable)
            table.clear(columns=True)
            table.add_columns("id", "name", "op", "in", "out")
            for node in self.nodes:
                table.add_row(str(node.id), node.name, node.op_name,
                              str(node.in_edge_count), str(node.output_count),
                              key=str(node.id))
            if self.nodes:
                self._select_table_row("#nodes-table", 0)

        def _populate_edges_table(self) -> None:
            table = self.query_one("#edges-table", DataTable)
            table.clear(columns=True)
            table.add_columns("edge", "source", "dst", "slots")
            graph = self.doc.graph
            if not graph:
                return
            for edge in graph.edges:
                src = graph.node(edge.src_node)
                dst = graph.node(edge.dst_node)
                table.add_row(
                    str(edge.index),
                    f"#{edge.src_node} {src.name if src else '?'}",
                    f"#{edge.dst_node} {dst.name if dst else '?'}",
                    f"{edge.src_slot} -> {edge.dst_slot}",
                    key=str(edge.index),
                )

        def _populate_tensors_table(self) -> None:
            table = self.query_one("#tensors-table", DataTable)
            table.clear(columns=True)
            table.add_columns("id", "name", "dtype", "shape", "quant", "bytes")
            for tensor in self.tensors:
                table.add_row(
                    str(tensor.id), tensor.name, tensor.dtype_name,
                    tensor.shape_text, tensor.quant_name,
                    format_bytes(tensor.data_size), key=str(tensor.id),
                )
            if self.tensors:
                self._select_table_row("#tensors-table", 0)

        def _populate_sections_table(self) -> None:
            table = self.query_one("#sections-table", DataTable)
            table.clear(columns=True)
            table.add_columns("id", "name", "kind", "offset", "size", "count", "align")
            for sec in self.sections:
                table.add_row(
                    str(sec.id), sec.name, sec.kind_name, f"0x{sec.offset:x}",
                    str(sec.size), str(sec.count), str(sec.alignment),
                    key=str(sec.id),
                )
            if self.sections:
                self._select_table_row("#sections-table", 0)

        def _populate_activations_table(self) -> None:
            table = self.query_one("#activations-table", DataTable)
            table.clear(columns=True)
            table.add_columns("name", "source", "shape", "values")
            for i, entry in enumerate(self.activations):
                table.add_row(
                    entry.name, entry.source,
                    "[" + ", ".join(str(d) for d in entry.shape) + "]",
                    str(len(entry.values)), key=str(i),
                )

        def _populate_search_table(self) -> None:
            table = self.query_one("#search-table", DataTable)
            table.clear(columns=True)
            table.add_columns("kind", "title", "details")

        def _refresh_after_reload(self) -> None:
            """Rebuild tables after an external data refresh (r key)."""
            self.nodes = list(self.doc.graph.nodes) if self.doc.graph else []
            self.tensors = list(self.doc.tensors)
            self.sections = list(self.doc.sections)
            try:
                tree = self.query_one("#graph-tree", Tree)
                tree.clear()
                tree.root.expand()
                for depth, label, node_id in graph_tree_entries(self.doc):
                    tree.root.add_leaf(label, data=("node", node_id))
            except Exception:
                pass
            self._populate_nodes_table()
            self._populate_edges_table()
            self._populate_tensors_table()
            self._populate_sections_table()
            self._populate_activations_table()

        # -- selection helpers ------------------------------------------
        def _select_table_row(self, selector: str, index: int) -> None:
            try:
                table = self.query_one(selector, DataTable)
                if 0 <= index < max(1, table.row_count):
                    table.move_cursor(row=index)
            except Exception:
                pass

        def _write_kv(self, selector: str, title: str, rows: list[tuple[str, str]],
                      extra_lines: list[str] | None = None) -> None:
            try:
                log = self.query_one(selector, RichLog)
            except Exception:
                return
            log.clear()
            log.write(Text(title, style="bold cyan"))
            table = Table(show_header=True, header_style="bold", expand=True)
            table.add_column("field", style="green", no_wrap=True)
            table.add_column("value", overflow="fold")
            for key, value in rows:
                table.add_row(str(key), str(value))
            log.write(table)
            if extra_lines:
                log.write(Text(""))
                for line in extra_lines:
                    log.write(Text(line))

        def _show_overview_detail(self) -> None:
            rows = overview_rows(self.doc)
            if self.doc.graph:
                rows = rows + [("graph nodes", str(len(self.doc.graph.nodes))),
                               ("graph edges", str(len(self.doc.graph.edges)))]
            extra = []
            for key, vtype, value in meta_rows(self.doc):
                extra.append(f"meta  {key} [{vtype}] = {value}")
            self._write_kv("#graph-detail", "Model overview", rows, extra)

        def _show_node(self, node, selector: str = "#node-detail") -> None:
            rows = node_detail_rows(self.doc, node)
            extra = ["", "Attributes"]
            if node.attrs:
                for attr in node.attrs:
                    extra.append(f"  {attr.key} ({attr.type_name}) = {attr.display_value()}")
            else:
                extra.append("  (none)")
            self._write_kv(selector, f"Node #{node.id} — {node.name}", rows, extra)

        def _show_edge(self, edge) -> None:
            rows = edge_detail_rows(self.doc, edge)
            self._write_kv("#node-detail", f"Edge #{edge.index}", rows)

        def _show_tensor(self, tensor) -> None:
            rows = tensor_detail_rows(self.doc, tensor)
            preview = tensor_preview_with_stats(self.doc, tensor,
                                                histogram_bins=self.hist_bins)
            try:
                log = self.query_one("#tensor-detail", RichLog)
            except Exception:
                return
            log.clear()
            log.write(Text(f"Tensor #{tensor.id} — {tensor.name}", style="bold cyan"))
            log.write(Text(tensor_list_subtitle(tensor), style="italic"))
            table = Table(show_header=True, header_style="bold", expand=True)
            table.add_column("field", style="green", no_wrap=True)
            table.add_column("value", overflow="fold")
            for key, value in rows:
                table.add_row(str(key), str(value))
            log.write(table)
            if not preview.get("ok"):
                log.write(Text(f"Decode error: {preview['error']}", style="bold red"))
                return
            log.write(Text("Statistics & histogram", style="bold cyan"))
            stat_table = Table(show_header=True, header_style="bold", expand=True)
            stat_table.add_column("stat", style="green", no_wrap=True)
            stat_table.add_column("value", overflow="fold")
            for key, value in preview["rows"]:
                stat_table.add_row(str(key), str(value))
            log.write(stat_table)
            log.write(Text("Histogram (range | bar | count)", style="bold"))
            for line in preview["hist_lines"]:
                log.write(Text(line, style="magenta"))
            log.write(Text("Decoded value preview", style="bold cyan"))
            for line in preview["preview"]:
                log.write(Text(line))

        def _show_section(self, sec) -> None:
            rows = section_detail_rows(self.doc, sec)
            hex_lines = self.doc.hex_preview(sec, max_bytes=512, lines=32)
            self._write_kv("#section-detail", f"Section {sec.id} — {sec.name}",
                           rows, [""] + hex_lines)

        def _show_activation(self, entry: ActivationEntry) -> None:
            try:
                log = self.query_one("#activation-detail", RichLog)
            except Exception:
                return
            log.clear()
            log.write(Text(f"Activation — {entry.name}", style="bold cyan"))
            log.write(Text(entry.subtitle, style="italic"))
            rows = activation_metadata_rows(entry)
            table = Table(show_header=True, header_style="bold", expand=True)
            table.add_column("field", style="green", no_wrap=True)
            table.add_column("value", overflow="fold")
            for key, value in rows:
                table.add_row(str(key), str(value))
            log.write(table)
            stats = entry.stats()
            grid = heatmap_rows(entry.values, entry.shape, max_cols=32, max_rows=12)
            lines, lo, hi = heatmap_ramp_char(grid)
            log.write(Text(f"Heatmap  min={format_number(lo)}  max={format_number(hi)}",
                           style="bold cyan"))
            span = (hi - lo) or 1.0
            finite_vals = [v for row in grid for v in row
                           if not math.isnan(v) and not math.isinf(v)]
            for row_vals, line in zip(grid, lines):
                colored = Text()
                for ch, value in zip(line, row_vals):
                    if math.isnan(value) or math.isinf(value):
                        colored.append(ch, style="bold red")
                    else:
                        t = (value - lo) / span
                        # Cool (blue) lows to hot (red/yellow) highs.
                        r = int(255 * min(1.0, max(0.0, t * 1.4)))
                        g = int(180 * min(1.0, max(0.0, 1.0 - abs(t - 0.5) * 2)))
                        b = int(255 * min(1.0, max(0.0, (1.0 - t) * 1.4)))
                        colored.append(ch, style=f"#{r:02x}{g:02x}{b:02x}")
                log.write(colored)
            log.write(Text("Sample values", style="bold cyan"))
            line = " ".join(format_number(v) for v in entry.values[:64])
            log.write(Text(line))
            if stats.count > len(entry.values):
                log.write(Text(f"... preview limited to {len(entry.values)} values",
                               style="dim"))

        def _show_search_hit(self, hit: SearchHit) -> None:
            self._write_search_detail(hit)

        def _write_search_detail(self, hit: SearchHit | None) -> None:
            # Search tab has no detail pane; status shows the selected hit.
            status = self.query_one("#search-status", Static)
            if hit is None:
                status.update("No search hit selected")
            else:
                status.update(f"{hit.kind}: {hit.title} — {hit.subtitle}  (Enter to jump)")

        # -- search ------------------------------------------------------
        def _run_search(self, query: str, *, jump: bool = False) -> None:
            self.hits = self.doc.search(query) if query.strip() else []
            table = self.query_one("#search-table", DataTable)
            table.clear(columns=True)
            table.add_columns("kind", "title", "details")
            for i, hit in enumerate(self.hits):
                table.add_row(hit.kind, hit.title, hit.subtitle, key=str(i))
            status = self.query_one("#search-status", Static)
            if query.strip():
                status.update(f"{len(self.hits)} match(es) for '{query}' — Enter on a row to jump")
            else:
                status.update("type to search · Enter runs search · Esc clears")
            if jump:
                if self.hits:
                    self._select_table_row("#search-table", 0)
                    self.query_one("#tabs", TabbedContent).active = "tab-search"
                    table.focus()
                else:
                    status.update(f"no matches for '{query}'")

        def _jump(self, hit: SearchHit) -> None:
            tabs = self.query_one("#tabs", TabbedContent)
            if hit.kind == "tensor":
                tabs.active = "tab-tensors"
                idx = int(hit.target) if isinstance(hit.target, int) else 0
                self._select_table_row("#tensors-table", idx)
                if 0 <= idx < len(self.tensors):
                    self._show_tensor(self.tensors[idx])
            elif hit.kind == "node":
                tabs.active = "tab-layers"
                idx = int(hit.target) if isinstance(hit.target, int) else 0
                self._select_table_row("#nodes-table", idx)
                if 0 <= idx < len(self.nodes):
                    self._show_node(self.nodes[idx])
                try:
                    tree_node = self._graph_tree_nodes.get(idx)
                    if tree_node is not None:
                        self.query_one("#graph-tree", Tree).select_node(tree_node)
                except Exception:
                    pass
            elif hit.kind == "edge":
                tabs.active = "tab-layers"
                idx = int(hit.target) if isinstance(hit.target, int) else 0
                self._select_table_row("#edges-table", idx)
                if self.doc.graph and 0 <= idx < len(self.doc.graph.edges):
                    self._show_edge(self.doc.graph.edges[idx])
            elif hit.kind in ("section", "meta", "string"):
                tabs.active = "tab-sections"
                idx = 0
                if hit.kind == "section" and isinstance(hit.target, int):
                    for i, sec in enumerate(self.sections):
                        if sec.id == hit.target:
                            idx = i
                            break
                    self._select_table_row("#sections-table", idx)
                    if 0 <= idx < len(self.sections):
                        self._show_section(self.sections[idx])
                else:
                    status = self.query_one("#search-status", Static)
                    status.update(f"{hit.kind}: {hit.title} — {hit.subtitle}")
            else:
                self._write_search_detail(hit)

        # -- events ------------------------------------------------------
        def on_tree_node_selected(self, event: "Tree.NodeSelected") -> None:
            data = event.node.data
            if isinstance(data, tuple) and len(data) == 2 and data[0] == "node":
                node = self.doc.graph.node(data[1]) if self.doc.graph else None
                if node is not None:
                    self._show_node(node, selector="#graph-detail")

        def on_data_table_row_highlighted(self, event: "DataTable.RowHighlighted") -> None:
            table = event.data_table
            tid = table.id
            key = event.row_key.value if event.row_key is not None else None
            if key is None:
                return
            try:
                idx = int(key)
            except (TypeError, ValueError):
                return
            if tid == "nodes-table":
                if 0 <= idx < len(self.nodes):
                    self._show_node(self.nodes[idx])
            elif tid == "edges-table":
                if self.doc.graph and 0 <= idx < len(self.doc.graph.edges):
                    self._show_edge(self.doc.graph.edges[idx])
            elif tid == "tensors-table":
                if 0 <= idx < len(self.tensors):
                    self._show_tensor(self.tensors[idx])
            elif tid == "sections-table":
                if 0 <= idx < len(self.sections):
                    self._show_section(self.sections[idx])
            elif tid == "activations-table":
                if 0 <= idx < len(self.activations):
                    self._show_activation(self.activations[idx])
            elif tid == "search-table":
                if 0 <= idx < len(self.hits):
                    self._write_search_detail(self.hits[idx])

        def on_data_table_row_selected(self, event: "DataTable.RowSelected") -> None:
            if event.data_table.id == "search-table":
                key = event.row_key.value if event.row_key is not None else None
                try:
                    idx = int(key) if key is not None else event.cursor_row
                except (TypeError, ValueError):
                    idx = event.cursor_row
                if 0 <= idx < len(self.hits):
                    self._jump(self.hits[idx])

        def on_input_changed(self, event: "Input.Changed") -> None:
            self._run_search(event.value, jump=False)

        def on_input_submitted(self, event: "Input.Submitted") -> None:
            self._run_search(event.value, jump=True)

        async def action_focus_search(self) -> None:
            try:
                search = self.query_one("#search-input", Input)
                search.focus()
                search.cursor_position = len(search.value)
            except Exception:
                pass

        def action_refresh_data(self) -> None:
            self._refresh_after_reload()
            status = self.query_one("#search-status", Static)
            status.update("refreshed tables from in-memory model")

        def _activate_tab(self, tab_id: str) -> None:
            try:
                self.query_one("#tabs", TabbedContent).active = tab_id
            except Exception:
                pass

        def action_tab_graph(self) -> None:
            self._activate_tab("tab-graph")

        def action_tab_layers(self) -> None:
            self._activate_tab("tab-layers")

        def action_tab_tensors(self) -> None:
            self._activate_tab("tab-tensors")

        def action_tab_sections(self) -> None:
            self._activate_tab("tab-sections")

        def action_tab_activations(self) -> None:
            self._activate_tab("tab-activations")

        def action_tab_search(self) -> None:
            self._activate_tab("tab-search")


def run_textual(
    doc: QBinDocument,
    *,
    catalog: ActivationCatalog | None = None,
    initial_tab: str = "graph",
    initial_tensor: str | None = None,
    initial_node: str | None = None,
    initial_section: int | None = None,
    initial_activation: str | None = None,
    initial_query: str | None = None,
    hist_bins: int = 24,
) -> int:
    if not TUI_AVAILABLE:
        raise RuntimeError("Textual is not available; use --no-tui (Rich mode)")
    if catalog is None:
        try:
            catalog = build_activation_catalog(doc)
        except ActivationError:
            catalog = ActivationCatalog()
    app = ModelExplorerApp(
        doc, catalog, initial_tab=initial_tab, initial_tensor=initial_tensor,
        initial_node=initial_node, initial_section=initial_section,
        initial_activation=initial_activation, initial_query=initial_query,
        hist_bins=hist_bins,
    )
    app.run()
    return 0


__all__ = ["ModelExplorerApp", "run_textual", "TUI_AVAILABLE"]
