"""Reusable Textual screen for the QWAN model explorer.

Intended usage from the CLI studio (A30)::

    from studio.explorer import ExplorerScreen

    screen = ExplorerScreen(path, standalone=False, show_chrome=False)
    await app.push_screen(screen)

It can also be pushed directly as a standalone screen (see ``app.py``) or used
headlessly through :class:`~studio.explorer.qbin_reader.QbinReader` and
``report.py``.
"""

from __future__ import annotations

import contextlib
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from rich.panel import Panel
from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import Screen
from textual.widgets import Footer, Header, Input, Static, Tree

from .compare import BankComparison, compare_readers
from .qbin_reader import (
    QbinError,
    QbinReader,
    SearchHit,
    human_size,
    safe_text,
)
from .render import (
    hex_context_total,
    render_compare_graph,
    render_compare_item,
    render_compare_metadata,
    render_compare_sections,
    render_compare_summary,
    render_compare_tensors,
    render_error,
    render_graph_edge,
    render_graph_node,
    render_graph_overview,
    render_help,
    render_hex_preview,
    render_index,
    render_metadata_entry,
    render_metadata_summary,
    render_overview,
    render_section,
    render_status,
    render_string_detail,
    render_strings_summary,
    render_tensor,
    render_tensor_group,
    render_tensors_summary,
    render_tokenizer,
)
from .report import write_report


MAX_TREE_STRINGS = 1000
STRING_BUCKET = 128
MAX_TREE_NODES = 1000
MAX_TREE_EDGES = 500


class _ExplorerContent:
    """Shared explorer implementation for :class:`ExplorerScreen` and
    :class:`~studio.explorer.view.ExplorerView`.

    Parameters
    ----------
    path:
        Optional path to a ``.qbin`` file.  When ``None`` the screen starts in
        an empty state and ``load_path(...)`` can be called later.
    compare_path:
        Optional path to a second bank for side-by-side comparison.
    standalone:
        When true, ``q`` exits the application; otherwise ``q`` pops the screen.
    show_chrome:
        Include Header/Footer.  Set false when embedding inside another app
        shell that already provides them.
    verify_checksums:
        Passed to :class:`QbinReader`; defaults to full checksum validation.
    stats_samples:
        Maximum number of tensor elements sampled for statistics/histograms.
    close_mode:
        Explicit override: ``"exit"``, ``"pop"`` or ``"none"``.
    export_path:
        Optional target path for the ``e`` export action.
    """

    DEFAULT_CSS = """
    ExplorerScreen {
        layout: vertical;
    }
    #explorer-root {
        height: 1fr;
        layout: vertical;
    }
    #title-bar {
        height: auto;
        padding: 0 1;
        background: $panel;
        color: $text;
    }
    #input-bar {
        height: auto;
        padding: 0 1;
    }
    #search-input {
        width: 2fr;
    }
    #compare-input {
        width: 3fr;
    }
    #status-bar {
        height: auto;
        min-height: 1;
        padding: 0 1;
        background: $panel;
        color: $text;
    }
    #explorer-body {
        height: 1fr;
    }
    #nav-tree {
        width: 2fr;
        border: round $primary;
        padding: 0 1;
        background: $surface;
    }
    #right-pane {
        width: 3fr;
        border: round $primary;
        padding: 0 1;
        background: $surface;
    }
    #detail-panel {
        height: auto;
    }
    #hex-panel {
        height: auto;
        margin-top: 1;
    }
    """

    BINDINGS = [
        Binding("q", "close_explorer", "Close"),
        Binding("r", "reload", "Reload"),
        Binding("s", "focus_search", "Search"),
        Binding("slash", "focus_search", "Search", show=False),
        Binding("c", "focus_compare", "Compare"),
        Binding("t", "focus_tree", "Tree"),
        Binding("e", "export_report", "Export"),
        Binding("z", "hex_prev", "Hex -", show=False),
        Binding("x", "hex_next", "Hex +", show=False),
        Binding("question_mark", "show_help", "Help", show=False),
    ]

    def __init__(
        self,
        path: Optional[Path | str] = None,
        *,
        compare_path: Optional[Path | str] = None,
        standalone: bool = False,
        show_chrome: bool = True,
        verify_checksums: bool = True,
        stats_samples: int = 16384,
        close_mode: Optional[str] = None,
        export_path: Optional[Path | str] = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self.path: Optional[Path] = Path(path).expanduser() if path is not None else None
        self.compare_path: Optional[Path] = (
            Path(compare_path).expanduser() if compare_path else None
        )
        self.standalone = bool(standalone)
        self.show_chrome = bool(show_chrome)
        self.verify_checksums = bool(verify_checksums)
        self.stats_samples = max(1, int(stats_samples))
        self.close_mode = close_mode
        self.export_path: Optional[Path] = (
            Path(export_path).expanduser() if export_path else None
        )

        self.reader: Optional[QbinReader] = None
        self.compare_reader: Optional[QbinReader] = None
        self.comparison: Optional[BankComparison] = None
        self.load_error: Optional[BaseException] = None
        self.compare_error: Optional[BaseException] = None

        self._tree_index: Dict[Tuple[str, Any], Any] = {}
        self._current_data: Tuple[str, Any] = ("overview", None)
        self._hex_context: Optional[Tuple[str, Any]] = None
        self._hex_offset: int = 0
        self._hex_page: int = 512

        self._search_query: str = ""
        self._search_hits: List[SearchHit] = []
        self._search_pos: int = 0

    # -- composition -------------------------------------------------------

    def compose(self) -> ComposeResult:
        if self.show_chrome:
            yield Header(show_clock=True)
        with Vertical(id="explorer-root"):
            yield Static(Text("Model Explorer", style="bold"), id="title-bar")
            with Horizontal(id="input-bar"):
                yield Input(
                    placeholder="Search tensors, metadata, sections, strings, nodes…  (s)",
                    id="search-input",
                )
                yield Input(
                    placeholder="Compare bank path (optional, press c then Enter)…",
                    id="compare-input",
                )
            yield Static("", id="status-bar")
            with Horizontal(id="explorer-body"):
                yield Tree("(loading)", id="nav-tree")
                with VerticalScroll(id="right-pane"):
                    yield Static(id="detail-panel")
                    yield Static(id="hex-panel")
        if self.show_chrome:
            yield Footer()

    def on_mount(self) -> None:
        tree = self.query_one("#nav-tree", Tree)
        tree.show_root = True
        compare_input = self.query_one("#compare-input", Input)
        if self.compare_path is not None:
            compare_input.value = str(self.compare_path)
        if self.path is not None:
            self._load_current()
        else:
            self._build_tree()
            self._show_placeholder()

    def on_unmount(self) -> None:
        self._close_readers()

    # -- public API --------------------------------------------------------

    def load_path(
        self,
        path: Path | str,
        compare_path: Optional[Path | str] = None,
    ) -> None:
        """Load a new bank (and optional comparison bank) into the screen.

        Safe to call before or after the screen is mounted; loading is deferred
        to ``on_mount`` if the widgets do not exist yet.
        """
        self.path = Path(path).expanduser()
        if compare_path is not None:
            self.compare_path = Path(compare_path).expanduser() if compare_path else None
        if getattr(self, "is_mounted", False):
            search_input = self.query_one("#search-input", Input)
            search_input.value = ""
            compare_input = self.query_one("#compare-input", Input)
            compare_input.value = str(self.compare_path) if self.compare_path else ""
            self._load_current()
        # Otherwise on_mount will load using the stored path.

    set_path = load_path

    def set_compare_path(self, compare_path: Optional[Path | str]) -> None:
        self.compare_path = Path(compare_path).expanduser() if compare_path else None
        if getattr(self, "is_mounted", False):
            compare_input = self.query_one("#compare-input", Input)
            compare_input.value = str(self.compare_path) if self.compare_path else ""
            self._load_compare(self.compare_path)

    def reload(self) -> None:
        if self.path is None:
            self._set_status("No bank path configured.", level="warn")
            return
        if getattr(self, "is_mounted", False):
            self._load_current()

    # -- loading -----------------------------------------------------------

    def _close_readers(self) -> None:
        for attr in ("reader", "compare_reader"):
            reader = getattr(self, attr, None)
            setattr(self, attr, None)
            if reader is not None:
                with contextlib.suppress(Exception):
                    reader.close()

    def _load_current(self) -> None:
        self._close_readers()
        self.comparison = None
        self.load_error = None
        self.compare_error = None
        self._search_query = ""
        self._search_hits = []
        self._search_pos = 0
        if self.path is None:
            self._build_tree()
            self._show_placeholder()
            return

        try:
            self.reader = QbinReader(
                self.path,
                verify_checksums=self.verify_checksums,
            )
        except Exception as exc:
            self.reader = None
            self.load_error = exc
            self._build_tree()
            self._show_load_error()
            return

        if self.compare_path is not None and str(self.compare_path):
            try:
                self.compare_reader = QbinReader(
                    self.compare_path,
                    verify_checksums=self.verify_checksums,
                )
                self.comparison = compare_readers(
                    self.reader,
                    self.compare_reader,
                    include_stats=False,
                )
            except Exception as exc:
                if self.compare_reader is not None:
                    with contextlib.suppress(Exception):
                        self.compare_reader.close()
                self.compare_reader = None
                self.comparison = None
                self.compare_error = exc

        self._build_tree()
        self._select_data(("overview", None), update_tree=False)
        header = self.reader.header
        msg = (
            f"Loaded {self.path.name}: qbin v{header.version}, {human_size(header.file_size)}, "
            f"{len(self.reader.sections)} sections, {len(self.reader.tensors)} tensors"
        )
        if self.comparison is not None:
            msg += (
                " · compare: "
                + ("identical" if self.comparison.identical else f"{self.comparison.total_differences} differences")
            )
        elif self.compare_error is not None:
            msg += f" · compare failed ({self._error_code(self.compare_error)})"
        self._set_status(msg, level="ok" if not self.compare_error else "warn")

    def _load_compare(self, path: Optional[Path]) -> None:
        if self.compare_reader is not None:
            with contextlib.suppress(Exception):
                self.compare_reader.close()
        self.compare_reader = None
        self.comparison = None
        self.compare_error = None
        self.compare_path = path
        if not path or not str(path):
            self.compare_path = None
            if self.reader is not None:
                self._build_tree()
                self._select_data(("overview", None), update_tree=False)
                self._set_status("Comparison cleared.", level="info")
            return
        if self.reader is None:
            self._set_status("Load a primary bank before comparing.", level="warn")
            return
        try:
            self.compare_reader = QbinReader(path, verify_checksums=self.verify_checksums)
            self.comparison = compare_readers(
                self.reader,
                self.compare_reader,
                include_stats=False,
            )
        except Exception as exc:
            self.compare_error = exc
            self.comparison = None
            self._build_tree()
            self._select_data(("compare_error", None), update_tree=False)
            self._set_status(
                f"Compare failed: {self._error_code(exc)} — {exc}",
                level="error",
            )
            return
        self._build_tree()
        self._select_data(("compare_summary", None), update_tree=False)
        if self.comparison.identical:
            self._set_status(f"Compare loaded: {path.name} — identical to A.", level="ok")
        else:
            self._set_status(
                f"Compare loaded: {path.name} — {self.comparison.total_differences} difference(s).",
                level="ok",
            )

    # -- tree construction -------------------------------------------------

    def _add_node(
        self,
        parent: Any,
        label: Any,
        data: Tuple[str, Any],
        *,
        expand: bool = False,
        leaf: bool = True,
    ) -> Any:
        if leaf:
            node = parent.add_leaf(label, data=data)
        else:
            node = parent.add(label, data=data, expand=expand)
        self._tree_index[(data[0], data[1])] = node
        return node

    def _build_tree(self) -> None:
        tree = self.query_one("#nav-tree", Tree)
        tree.clear()
        tree.show_root = True
        self._tree_index = {}
        root = tree.root

        if self.reader is None:
            root.label = Text("No model loaded", style="bold red")
            root.expand()
            self._add_node(
                root,
                "Open a bank with ExplorerScreen(path) or load_path(path)",
                ("overview", None),
            )
            return

        reader = self.reader
        label = f"{reader.model_name}  ·  {reader.path.name}  ({human_size(reader.header.file_size)})"
        if self.comparison is not None:
            label += f"  ↔  {self.compare_reader.path.name if self.compare_reader else 'B'}"
        root.label = Text(label, style="bold")
        root.expand()

        self._add_node(root, "Overview", ("overview", None))

        # Sections
        sections_node = self._add_node(
            root,
            f"Sections ({len(reader.sections)})",
            ("group", "sections"),
            expand=False,
            leaf=False,
        )
        for sec in reader.sections:
            sec_label = f"#{sec.id} {sec.name}  [{human_size(sec.size)} · {sec.kind_name}]"
            sec_node = self._add_node(
                sections_node,
                sec_label,
                ("section", sec.id),
                expand=False,
                leaf=False,
            )
            self._add_node(sec_node, "Hex preview", ("section_hex", sec.id))

        # Metadata
        meta_node = self._add_node(
            root,
            f"Metadata ({len(reader.metadata)})",
            ("group", "metadata"),
            expand=False,
            leaf=False,
        )
        self._add_node(meta_node, "All metadata", ("metadata_summary", None))
        for entry in reader.metadata:
            display = entry.display
            if len(display) > 48:
                display = display[:45] + "…"
            self._add_node(
                meta_node,
                f"{entry.key} = {display}",
                ("meta", entry.key),
            )

        # Strings
        strings_node = self._add_node(
            root,
            f"Strings ({len(reader.strings)})",
            ("group", "strings"),
            expand=False,
            leaf=False,
        )
        self._add_node(strings_node, "Summary", ("strings_summary", None))
        shown_strings = min(len(reader.strings), MAX_TREE_STRINGS)
        for start in range(0, shown_strings, STRING_BUCKET):
            end = min(start + STRING_BUCKET, shown_strings)
            bucket = self._add_node(
                strings_node,
                f"#{start}–#{end - 1}",
                ("strings_summary", None),
                expand=False,
                leaf=False,
            )
            for idx in range(start, end):
                raw = reader.strings[idx]
                text = safe_text(raw)
                if len(text) > 36:
                    text = text[:33] + "…"
                self._add_node(bucket, f"#{idx}  {text!r}", ("string", idx))
        if len(reader.strings) > shown_strings:
            self._add_node(
                strings_node,
                f"… {len(reader.strings) - shown_strings} more (use search)",
                ("strings_summary", None),
            )

        # Tensors grouped by name prefix (layers)
        if reader.tensors:
            tensors_node = self._add_node(
                root,
                f"Tensors ({len(reader.tensors)})",
                ("group", "tensors"),
                expand=False,
                leaf=False,
            )
            self._add_node(tensors_node, "Summary", ("tensors_summary", None))
            for prefix, items in reader.tensor_name_groups().items():
                group_node = self._add_node(
                    tensors_node,
                    f"{prefix} ({len(items)})",
                    ("tensor_group", prefix),
                    expand=False,
                    leaf=False,
                )
                for tensor in items:
                    self._add_node(
                        group_node,
                        f"{tensor.name}  {tensor.shape_text} {tensor.dtype_name}",
                        ("tensor", tensor.name),
                    )
        else:
            self._add_node(
                root,
                "Tensors (0)",
                ("tensors_summary", None),
            )

        # Graph
        if reader.graph is not None:
            graph = reader.graph
            graph_node = self._add_node(
                root,
                f"Graph ({len(graph.nodes)} nodes, {len(graph.edges)} edges)",
                ("graph_summary", None),
                expand=False,
                leaf=False,
            )
            self._add_node(graph_node, "Summary", ("graph_summary", None))
            nodes_node = self._add_node(
                graph_node,
                f"Nodes ({len(graph.nodes)})",
                ("graph_nodes", None),
                expand=False,
                leaf=False,
            )
            shown_nodes = min(len(graph.nodes), MAX_TREE_NODES)
            for node in graph.nodes[:shown_nodes]:
                self._add_node(
                    nodes_node,
                    f"#{node.id} {node.name}  [{node.op_name}]",
                    ("node", node.id),
                )
            if len(graph.nodes) > shown_nodes:
                self._add_node(
                    nodes_node,
                    f"… {len(graph.nodes) - shown_nodes} more nodes (use search)",
                    ("graph_nodes", None),
                )
            edges_node = self._add_node(
                graph_node,
                f"Edges ({len(graph.edges)})",
                ("graph_edges", None),
                expand=False,
                leaf=False,
            )
            shown_edges = min(len(graph.edges), MAX_TREE_EDGES)
            for edge in graph.edges[:shown_edges]:
                self._add_node(
                    edges_node,
                    f"#{edge.index} {edge.src_name} -> {edge.dst_name}",
                    ("edge", edge.index),
                )
            if len(graph.edges) > shown_edges:
                self._add_node(
                    edges_node,
                    f"… {len(graph.edges) - shown_edges} more edges",
                    ("graph_edges", None),
                )

        # Tokenizer / index summaries
        if reader.tokenizer is not None:
            self._add_node(root, "Tokenizer", ("tokenizer", None))
        if reader.index is not None:
            self._add_node(root, "Retrieval Index", ("index", None))

        # Comparison branch
        if self.comparison is not None:
            comp = self.comparison
            comp_node = self._add_node(
                root,
                f"Compare A ↔ B ({'identical' if comp.identical else str(comp.total_differences) + ' diffs'})",
                ("compare_summary", None),
                expand=False,
                leaf=False,
            )
            self._add_node(comp_node, "Summary", ("compare_summary", None))
            if comp.header_changes:
                self._add_node(comp_node, f"Header changes ({len(comp.header_changes)})", ("compare_header", None))
            if comp.section_diffs:
                sec_group = self._add_node(
                    comp_node,
                    f"Sections ({len(comp.section_diffs)})",
                    ("compare_sections", None),
                    expand=False,
                    leaf=False,
                )
                self._add_node(sec_group, "All section diffs", ("compare_sections", None))
                for diff in comp.section_diffs:
                    self._add_node(
                        sec_group,
                        f"#{diff.section_id} {diff.name} [{diff.status}]",
                        ("compare_section", diff.section_id),
                    )
            if comp.metadata_diffs:
                meta_group = self._add_node(
                    comp_node,
                    f"Metadata ({len(comp.metadata_diffs)})",
                    ("compare_metadata", None),
                    expand=False,
                    leaf=False,
                )
                self._add_node(meta_group, "All metadata diffs", ("compare_metadata", None))
                for diff in comp.metadata_diffs:
                    self._add_node(
                        meta_group,
                        f"{diff.key} [{diff.status}]",
                        ("compare_meta", diff.key),
                    )
            if comp.tensor_diffs:
                tensor_group = self._add_node(
                    comp_node,
                    f"Tensors ({len(comp.tensor_diffs)})",
                    ("compare_tensors", None),
                    expand=False,
                    leaf=False,
                )
                self._add_node(tensor_group, "All tensor diffs", ("compare_tensors", None))
                for diff in comp.tensor_diffs:
                    self._add_node(
                        tensor_group,
                        f"{diff.name} [{diff.status}]",
                        ("compare_tensor", diff.name),
                    )
            if comp.graph_changes:
                graph_group = self._add_node(
                    comp_node,
                    f"Graph ({len(comp.graph_changes)})",
                    ("compare_graph", None),
                    expand=False,
                    leaf=False,
                )
                self._add_node(graph_group, "All graph changes", ("compare_graph", None))
                for change in comp.graph_changes:
                    if change.field == "graph.present":
                        key = "present"
                    else:
                        key = change.field
                    self._add_node(
                        graph_group,
                        f"{change.field}",
                        ("compare_graph", None),
                    )
            self._add_node(comp_node, "Comparison help", ("compare_summary", None))
        elif self.load_error is None and self.compare_error is not None:
            self._add_node(root, "Compare failed", ("compare_error", None))

    # -- rendering / selection --------------------------------------------

    def _show_placeholder(self) -> None:
        try:
            detail = self.query_one("#detail-panel", Static)
            hex_panel = self.query_one("#hex-panel", Static)
            status = self.query_one("#status-bar", Static)
            title = self.query_one("#title-bar", Static)
        except Exception:
            return
        title.update(Text("Model Explorer — no bank loaded", style="bold"))
        detail.update(render_help())
        hex_panel.update(render_hex_preview(None, None))
        status.update(render_status("No bank loaded — pass a .qbin path or call load_path(path).", level="warn"))

    def _show_load_error(self) -> None:
        try:
            detail = self.query_one("#detail-panel", Static)
            hex_panel = self.query_one("#hex-panel", Static)
            status = self.query_one("#status-bar", Static)
            title = self.query_one("#title-bar", Static)
        except Exception:
            return
        path = self.path
        title.update(Text(f"Model Explorer — load failed: {path}", style="bold red"))
        detail.update(render_error(path, self.load_error) if self.load_error else Panel("Load failed", border_style="red"))
        hex_panel.update(Panel(Text("No bytes to preview.", style="dim"), title="Hex Preview", border_style="blue"))
        code = self._error_code(self.load_error)
        msg = f"Failed to load {path}: {self.load_error}"
        status.update(render_status(msg, level="error"))
        self._set_status(msg, level="error")

    @staticmethod
    def _error_code(exc: Optional[BaseException]) -> str:
        if isinstance(exc, QbinError):
            return exc.code
        if exc is None:
            return "none"
        return type(exc).__name__

    def _set_status(self, message: str, *, level: str = "info") -> None:
        try:
            bar = self.query_one("#status-bar", Static)
        except Exception:
            return
        bar.update(render_status(message, level=level))

    def _hex_context_for(self, data: Tuple[str, Any]) -> Optional[Tuple[str, Any]]:
        if self.reader is None:
            return None
        kind, key = data
        if kind in ("section", "section_hex"):
            return ("section", int(key))
        if kind == "string":
            return ("string", int(key))
        if kind in ("strings_summary", "strings_bucket", "strings_more"):
            return ("section", 2)
        if kind == "tensor":
            return ("tensor", str(key))
        if kind == "tensors_summary":
            return ("section", 32)
        return None

    def _render_detail(self, data: Tuple[str, Any]) -> Any:
        if self.reader is None:
            if self.load_error is not None:
                return render_error(self.path, self.load_error)
            return Panel(
                Text("No model loaded.", style="yellow"),
                title="Model Explorer",
                border_style="yellow",
            )
        reader = self.reader
        kind, key = data
        if kind == "overview":
            return render_overview(reader)
        if kind == "section":
            sec = reader.section(int(key))
            if sec is None:
                return Panel(Text(f"Section #{key} is not present.", style="red"), border_style="red")
            return render_section(reader, sec)
        if kind == "section_hex":
            sec = reader.section(int(key))
            if sec is None:
                return Panel(Text(f"Section #{key} is not present.", style="red"), border_style="red")
            return render_section(reader, sec)
        if kind == "metadata_summary":
            return render_metadata_summary(reader)
        if kind == "meta":
            for entry in reader.metadata:
                if entry.key == key:
                    return render_metadata_entry(reader, entry)
            return Panel(Text(f"Metadata key {key!r} not found.", style="red"), border_style="red")
        if kind in ("strings_summary", "strings_bucket", "strings_more"):
            return render_strings_summary(reader)
        if kind == "string":
            return render_string_detail(reader, int(key))
        if kind == "tensors_summary":
            return render_tensors_summary(reader)
        if kind == "tensor_group":
            groups = reader.tensor_name_groups()
            prefix = str(key)
            return render_tensor_group(reader, prefix, groups.get(prefix, []))
        if kind == "tensor":
            tensor = reader.tensor(str(key))
            if tensor is None:
                return Panel(Text(f"Tensor {key!r} not found.", style="red"), border_style="red")
            stats = reader.tensor_stats(tensor, max_samples=self.stats_samples)
            return render_tensor(reader, tensor, stats)
        if kind in ("graph_summary", "graph_nodes", "graph_edges", "graph_op"):
            return render_graph_overview(reader)
        if kind == "node":
            if reader.graph is None:
                return Panel(Text("No graph in this bank.", style="dim"), border_style="blue")
            node = reader.graph.node_by_id(int(key))
            if node is None:
                return Panel(Text(f"Graph node #{key} not found.", style="red"), border_style="red")
            return render_graph_node(reader, node)
        if kind == "edge":
            if reader.graph is None:
                return Panel(Text("No graph in this bank.", style="dim"), border_style="blue")
            edge = reader.graph.edge_by_id(int(key))
            if edge is None:
                return Panel(Text(f"Graph edge #{key} not found.", style="red"), border_style="red")
            return render_graph_edge(reader, edge)
        if kind == "tokenizer":
            return render_tokenizer(reader)
        if kind == "index":
            return render_index(reader)
        if kind.startswith("compare_"):
            comp = self.comparison
            if kind == "compare_error":
                return render_error(self.compare_path, self.compare_error) if self.compare_error else Panel(
                    Text("Comparison failed.", style="red"), border_style="red"
                )
            if comp is None:
                return Panel(
                    Text("No comparison loaded. Type a bank path in the compare box and press Enter.", style="dim"),
                    title="Comparison",
                    border_style="magenta",
                )
            if kind in ("compare_summary", "compare_header"):
                return render_compare_summary(comp)
            if kind == "compare_sections":
                return render_compare_sections(comp)
            if kind == "compare_metadata":
                return render_compare_metadata(comp)
            if kind == "compare_tensors":
                return render_compare_tensors(comp)
            if kind == "compare_graph":
                return render_compare_graph(comp)
            if kind == "compare_section":
                return render_compare_item(comp, "compare_section", key)
            if kind == "compare_tensor":
                return render_compare_item(comp, "compare_tensor", key)
            if kind == "compare_meta":
                return render_compare_item(comp, "compare_meta", key)
            return render_compare_summary(comp)
        if kind == "group":
            return render_overview(reader)
        return Panel(Text(f"Unknown view: {kind}", style="dim"), border_style="blue")

    def _select_data(self, data: Tuple[str, Any], *, update_tree: bool = True) -> None:
        detail_panel = self.query_one("#detail-panel", Static)
        hex_panel = self.query_one("#hex-panel", Static)
        title = self.query_one("#title-bar", Static)
        try:
            detail = self._render_detail(data)
        except Exception as exc:
            detail = render_error(self.path, exc)
        detail_panel.update(detail)

        try:
            hex_ctx = self._hex_context_for(data)
        except Exception:
            hex_ctx = None
        if hex_ctx != self._hex_context:
            self._hex_context = hex_ctx
            self._hex_offset = 0
        self._current_data = data
        self._update_hex_panel()

        if self.reader is not None:
            title.update(
                Text(
                    f"Model Explorer — {self.reader.model_name}  ({self.reader.header.version} · {human_size(self.reader.header.file_size)})",
                    style="bold",
                )
            )
        if update_tree:
            pane = self.query_one("#right-pane", VerticalScroll)
            with contextlib.suppress(Exception):
                if data[0] == "section_hex":
                    pane.scroll_end(animate=False)
                else:
                    pane.scroll_home(animate=False)

    def _update_hex_panel(self) -> None:
        try:
            hex_panel = self.query_one("#hex-panel", Static)
        except Exception:
            return
        if self.reader is None:
            hex_panel.update(render_hex_preview(None, None))
            return
        hex_panel.update(
            render_hex_preview(
                self.reader,
                self._hex_context,
                self._hex_offset,
                page_size=self._hex_page,
            )
        )

    # -- event handlers ----------------------------------------------------

    def on_tree_node_selected(self, event: Tree.NodeSelected) -> None:
        tree = self.query_one("#nav-tree", Tree)
        if event.node is None or event.node.tree is not tree:
            return
        data = event.node.data
        if data is None:
            return
        if not (isinstance(data, tuple) and len(data) == 2):
            return
        self._select_data(data, update_tree=True)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "search-input":
            self._run_search(event.value)
        elif event.input.id == "compare-input":
            self._run_compare(event.value)

    def _run_compare(self, value: str) -> None:
        text = value.strip()
        if not text:
            self._load_compare(None)
            return
        path = Path(text).expanduser()
        self._load_compare(path)

    def _run_search(self, value: str) -> None:
        query = value.strip()
        if not query:
            self._set_status("Enter a search query (prefixes: tensor:, meta:, section:, string:, node:).", level="warn")
            return
        if self.reader is None:
            self._set_status("No bank loaded to search.", level="warn")
            return
        if query != self._search_query:
            self._search_query = query
            try:
                self._search_hits = self.reader.search(query, limit=200)
            except Exception as exc:
                self._search_hits = []
                self._set_status(f"Search failed: {exc}", level="error")
                return
            self._search_pos = 0
        else:
            if self._search_hits:
                self._search_pos = (self._search_pos + 1) % len(self._search_hits)
        if not self._search_hits:
            self._set_status(f"No matches for {query!r}.", level="warn")
            return
        hit = self._search_hits[self._search_pos]
        self._jump_to_hit(hit)
        count = len(self._search_hits)
        if count > 1:
            self._set_status(
                f"Match {self._search_pos + 1}/{count}: {hit.label}  ·  press Enter again to cycle",
                level="ok",
            )
        else:
            self._set_status(f"Match 1/1: {hit.label}", level="ok")

    def _jump_to_hit(self, hit: SearchHit) -> None:
        if self.reader is None:
            return
        data = (hit.kind, hit.key)
        tree = self.query_one("#nav-tree", Tree)
        node = None
        if hit.kind == "edge":
            node = self._tree_index.get(("edge", hit.key))
        elif hit.kind == "string":
            node = self._tree_index.get(("string", hit.key))
        elif hit.kind in ("section", "meta", "tensor", "node"):
            node = self._tree_index.get((hit.kind, hit.key))
        if node is None and hit.kind == "node":
            # Nodes are indexed by integer id; search returns integer id too.
            node = self._tree_index.get(("node", int(hit.key)))
        if node is not None:
            parent = node.parent
            while parent is not None:
                with contextlib.suppress(Exception):
                    parent.expand()
                parent = parent.parent
            with contextlib.suppress(Exception):
                tree.select_node(node)
            with contextlib.suppress(Exception):
                tree.scroll_to_node(node)
        try:
            self._select_data(data, update_tree=True)
        except Exception as exc:
            self._set_status(f"Could not display match: {exc}", level="error")

    # -- actions -----------------------------------------------------------

    def action_close_explorer(self) -> None:
        mode = self.close_mode
        if mode is None:
            mode = "exit" if self.standalone else "pop"
        if mode == "none":
            return
        if mode == "exit":
            self.app.exit()
            return
        try:
            self.app.pop_screen()
        except Exception:
            with contextlib.suppress(Exception):
                self.app.exit()

    def action_reload(self) -> None:
        if self.path is None:
            self._set_status("No bank path configured.", level="warn")
            return
        self._load_current()

    def action_focus_search(self) -> None:
        search_input = self.query_one("#search-input", Input)
        search_input.focus()
        with contextlib.suppress(Exception):
            search_input.cursor_position = len(search_input.value)

    def action_focus_compare(self) -> None:
        compare_input = self.query_one("#compare-input", Input)
        compare_input.focus()
        with contextlib.suppress(Exception):
            compare_input.cursor_position = len(compare_input.value)

    def action_focus_tree(self) -> None:
        tree = self.query_one("#nav-tree", Tree)
        tree.focus()

    def action_hex_prev(self) -> None:
        if self._hex_context is None or self.reader is None:
            return
        old = self._hex_offset
        self._hex_offset = max(0, old - self._hex_page)
        if self._hex_offset == old:
            self._set_status("Already at the first hex page.", level="info")
            return
        self._update_hex_panel()
        self._set_status(f"Hex page offset {self._hex_offset}.", level="info")

    def action_hex_next(self) -> None:
        if self._hex_context is None or self.reader is None:
            return
        total = hex_context_total(self.reader, self._hex_context)
        if total <= 0:
            return
        max_offset = ((total - 1) // self._hex_page) * self._hex_page
        new_offset = min(max_offset, self._hex_offset + self._hex_page)
        if new_offset == self._hex_offset:
            self._set_status("Already at the last hex page.", level="info")
            return
        self._hex_offset = new_offset
        self._update_hex_panel()
        self._set_status(f"Hex page offset {self._hex_offset} of {total} bytes.", level="info")

    def action_show_help(self) -> None:
        try:
            panel = self.query_one("#detail-panel", Static)
        except Exception:
            return
        panel.update(render_help())
        self._set_status("Explorer help shown; select a tree node to return.", level="info")

    def action_export_report(self) -> None:
        if self.reader is None:
            self._set_status("No bank loaded to export.", level="warn")
            return
        target = self.export_path
        if target is None:
            target = Path(str(self.path) + ".report.md")
        try:
            written = write_report(
                self.reader,
                target,
                include_stats=True,
                max_stats_samples=min(self.stats_samples, 8192),
                comparison=self.comparison,
            )
        except Exception as exc:
            self._set_status(f"Export failed: {exc}", level="error")
            return
        self._set_status(f"Report exported to {written}", level="ok")


class ExplorerScreen(_ExplorerContent, Screen):
    """Reusable Textual screen for browsing a ``.qbin`` bank.

    See :class:`_ExplorerContent` for constructor parameters.  ``q`` closes the
    screen (``pop_screen`` by default, or ``app.exit`` when ``standalone=True``)
    unless ``close_mode="none"``.
    """

    DEFAULT_CSS = _ExplorerContent.DEFAULT_CSS
    BINDINGS = _ExplorerContent.BINDINGS


__all__ = ["ExplorerScreen", "_ExplorerContent"]
