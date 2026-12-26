"""Viewer state: focus navigation, pan/zoom, search, filters and previews.

The state object is UI-framework independent.  Both the Textual screen and
plain/export helpers drive it, which makes interactions easy to test without
starting an app.
"""

from __future__ import annotations

import json
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from .layout import (
    LayoutOptions,
    LayoutResult,
    RANK_DIRS,
    layout_graph,
)
from .model import (
    GraphDocument,
    GraphValidationResult,
    ModelEdge,
    ModelNode,
    ValidationIssue,
    describe_edge,
    format_number,
    get_node_ports,
    get_op_category,
    get_op_label,
    is_known_op,
    node_title,
    summarize_document,
)
from .parser import load_document, print_spec
from .render import (
    Canvas,
    export_all,
    export_json,
    export_layers,
    export_mermaid,
    export_topology,
    render_canvas,
    render_minimap,
)
from .validation import format_issue, summarize_validation, validate_graph

MODES: Tuple[str, ...] = ("graph", "layers", "topology", "validation", "wiring")
EXPORT_FORMATS: Tuple[str, ...] = (
    "unicode",
    "ascii",
    "spec",
    "json",
    "mermaid",
    "layers",
    "topology",
)
EXPORT_EXTENSIONS: Dict[str, str] = {
    "unicode": ".txt",
    "ascii": ".txt",
    "spec": ".qms",
    "json": ".json",
    "mermaid": ".mmd",
    "layers": ".txt",
    "topology": ".txt",
}


class GraphViewerState:
    def __init__(
        self,
        document: Optional[Any] = None,
        *,
        layout_options: Optional[LayoutOptions] = None,
        viewport_width: int = 100,
        viewport_height: int = 30,
        export_path: str = "qwan-graph-export",
    ) -> None:
        if document is None:
            from .model import create_demo_document

            doc = create_demo_document()
            self.revision = 0
        else:
            doc = load_document(document)
            self.revision = 0
        self.doc: GraphDocument = doc
        self.layout_options: LayoutOptions = layout_options or LayoutOptions()
        self.layout: LayoutResult = layout_graph(self.doc, self.layout_options)
        self.issues: List[ValidationIssue] = validate_graph(self.doc)
        self.validation: GraphValidationResult = summarize_validation(self.issues)

        self.mode: str = "graph"
        self.viewport_width: int = max(20, int(viewport_width))
        self.viewport_height: int = max(6, int(viewport_height))
        self.zoom: float = 1.0
        self.pan_x: int = 0
        self.pan_y: int = 0

        self.focus_node_id: Optional[str] = None
        self.focus_edge_id: Optional[str] = None
        self.selected_nodes: List[str] = []
        self.focus_issue_index: int = 0

        self.search_query: str = ""
        self.filter_categories: Set[str] = set()
        self.filter_ops: Set[str] = set()

        self.export_path: str = export_path
        self.export_format_index: int = 0
        self.status_message: str = ""

        self._cycle_focus_to_first()

    # ------------------------------------------------------------------
    # Document / layout lifecycle
    # ------------------------------------------------------------------
    def _cycle_focus_to_first(self) -> None:
        order = self.topological_nodes()
        self.focus_node_id = order[0] if order else (self.doc.nodes[0].id if self.doc.nodes else None)

    def set_document(self, document: Any, *, preserve_view: bool = False) -> None:
        """Load a new document and reset transient selection/filter state."""
        new_doc = load_document(document)
        self.doc = new_doc
        self.layout = layout_graph(self.doc, self.layout_options)
        self.issues = validate_graph(self.doc)
        self.validation = summarize_validation(self.issues)
        self.focus_edge_id = None
        self.selected_nodes = []
        self.search_query = ""
        self.filter_categories = set()
        self.filter_ops = set()
        self.focus_issue_index = 0
        if not preserve_view:
            self.zoom = 1.0
            self.pan_x = 0
            self.pan_y = 0
        self.revision += 1
        self._cycle_focus_to_first()
        self.clamp_pan()

    def load_spec(self, text: str) -> GraphDocument:
        parsed = load_document(text)
        self.set_document(parsed)
        return parsed

    def relayout(self) -> None:
        self.layout = layout_graph(self.doc, self.layout_options)
        self.clamp_pan()

    def set_rankdir(self, rankdir: str) -> None:
        direction = (rankdir or "LR").upper()
        if direction not in RANK_DIRS:
            direction = "LR"
        self.layout_options.rankdir = direction
        self.relayout()
        self.status_message = f"layout: {direction}"

    def cycle_rankdir(self) -> str:
        idx = RANK_DIRS.index(self.layout_options.rankdir)
        self.set_rankdir(RANK_DIRS[(idx + 1) % len(RANK_DIRS)])
        return self.layout_options.rankdir

    def validate(self) -> GraphValidationResult:
        self.issues = validate_graph(self.doc)
        self.validation = summarize_validation(self.issues)
        if self.focus_issue_index >= len(self.issues):
            self.focus_issue_index = 0
        return self.validation

    # ------------------------------------------------------------------
    # Visibility / search / filter
    # ------------------------------------------------------------------
    def node_matches(self, node: ModelNode) -> bool:
        if self.filter_categories and get_op_category(node.op) not in self.filter_categories:
            return False
        if self.filter_ops and node.op not in self.filter_ops:
            return False
        query = self.search_query.strip().lower()
        if not query:
            return True
        attrs = " ".join(f"{k}={v}" for k, v in sorted(node.attrs.items()))
        haystack = " ".join(
            [node.id, node.name, node.op, get_op_label(node.op), get_op_category(node.op), attrs]
        ).lower()
        return all(token in haystack for token in query.split())

    def visible_node_ids(self) -> List[str]:
        return [n.id for n in self.doc.nodes if self.node_matches(n)]

    def visible_nodes(self) -> List[ModelNode]:
        return [n for n in self.doc.nodes if self.node_matches(n)]

    def visible_edge_ids(self) -> List[str]:
        visible = set(self.visible_node_ids())
        return [e.id for e in self.doc.edges if e.from_node in visible and e.to_node in visible]

    def is_filtered(self) -> bool:
        return bool(self.search_query.strip() or self.filter_categories or self.filter_ops)

    def set_search(self, query: str) -> None:
        self.search_query = query or ""
        self.clamp_focus()
        matches = self.search_matches()
        if matches and self.focus_node_id not in matches:
            self.focus_node_id = matches[0]
            self.focus_edge_id = None
        self.clamp_pan()

    def set_filter(self, *, categories: Optional[Iterable[str]] = None, ops: Optional[Iterable[str]] = None) -> None:
        if categories is not None:
            self.filter_categories = set(categories)
        if ops is not None:
            self.filter_ops = set(ops)
        self.clamp_focus()
        self.clamp_pan()

    def clear_filters(self) -> None:
        self.search_query = ""
        self.filter_categories = set()
        self.filter_ops = set()
        self.status_message = "filters cleared"
        self.clamp_pan()

    def clamp_focus(self) -> None:
        visible = self.visible_node_ids()
        if self.focus_node_id not in visible:
            self.focus_node_id = visible[0] if visible else None
            self.focus_edge_id = None

    def search_matches(self) -> List[str]:
        query = self.search_query.strip().lower()
        if not query:
            return self.visible_node_ids()
        return self.visible_node_ids()

    def next_match(self, delta: int = 1) -> Optional[str]:
        matches = self.search_matches()
        if not matches:
            self.status_message = "no matches"
            return None
        if self.focus_node_id in matches:
            idx = matches.index(self.focus_node_id)
        else:
            idx = -1 if delta > 0 else 0
        nxt = matches[(idx + delta) % len(matches)]
        self.focus_node(nxt, center=True)
        return nxt

    # ------------------------------------------------------------------
    # Focus / selection / navigation
    # ------------------------------------------------------------------
    def topological_nodes(self) -> List[str]:
        order = list(self.layout.topological_order)
        if self.is_filtered():
            visible = set(self.visible_node_ids())
            order = [nid for nid in order if nid in visible]
        return order

    def focused_node(self) -> Optional[ModelNode]:
        if not self.focus_node_id:
            return None
        return self.doc.node(self.focus_node_id)

    def focused_edge(self) -> Optional[ModelEdge]:
        if not self.focus_edge_id:
            return None
        return self.doc.edge(self.focus_edge_id)

    def focus_node(self, node_id: Optional[str], *, center: bool = False) -> bool:
        if node_id is None:
            self.focus_node_id = None
            self.focus_edge_id = None
            return True
        if self.doc.node(node_id) is None:
            return False
        self.focus_node_id = node_id
        self.focus_edge_id = None
        if center:
            self.center_on_focus()
        else:
            self.ensure_focus_visible()
        return True

    def focus_edge(self, edge_id: Optional[str]) -> bool:
        if edge_id is None:
            self.focus_edge_id = None
            return True
        edge = self.doc.edge(edge_id)
        if edge is None:
            return False
        self.focus_edge_id = edge_id
        return True

    def cycle_edge(self, delta: int = 1) -> Optional[str]:
        edge_ids = self.visible_edge_ids()
        if not edge_ids:
            self.status_message = "no edges"
            return None
        if self.focus_edge_id in edge_ids:
            idx = edge_ids.index(self.focus_edge_id)
        else:
            idx = -1 if delta > 0 else 0
        eid = edge_ids[(idx + delta) % len(edge_ids)]
        self.focus_edge_id = eid
        edge = self.doc.edge(eid)
        if edge is not None:
            self.focus_node_id = edge.from_node
            self.ensure_focus_visible()
            self.center_on_focus()
        return eid

    def next_node(self, delta: int = 1) -> Optional[str]:
        if self.mode == "validation":
            return self.next_issue(delta)
        order = self.topological_nodes()
        if not order:
            self.status_message = "no visible nodes"
            return None
        if self.focus_node_id in order:
            idx = order.index(self.focus_node_id)
        else:
            idx = -1 if delta > 0 else 0
        nid = order[(idx + delta) % len(order)]
        self.focus_node_id = nid
        self.focus_edge_id = None
        self.center_on_focus()
        return nid

    def move_focus(self, direction: str) -> Optional[str]:
        """Move focus to the nearest visible node in a spatial direction."""
        if self.focus_node_id is None:
            return self.next_node(1)
        cur = self.layout.center(self.focus_node_id)
        if cur is None:
            return self.next_node(1)
        cx, cy = cur
        visible = set(self.visible_node_ids())
        best: Optional[Tuple[float, str]] = None
        for nid in self.topological_nodes():
            if nid == self.focus_node_id or nid not in visible:
                continue
            c = self.layout.center(nid)
            if c is None:
                continue
            dx = c[0] - cx
            dy = c[1] - cy
            if direction == "left":
                primary, ortho = -dx, abs(dy)
                if dx >= -0.01:
                    continue
            elif direction == "right":
                primary, ortho = dx, abs(dy)
                if dx <= 0.01:
                    continue
            elif direction == "up":
                primary, ortho = -dy, abs(dx)
                if dy >= -0.01:
                    continue
            elif direction == "down":
                primary, ortho = dy, abs(dx)
                if dy <= 0.01:
                    continue
            else:
                continue
            score = primary + ortho * 0.5
            key = (score, nid)
            if best is None or key < best:
                best = key
        if best is None:
            return None
        nid = best[1]
        self.focus_node_id = nid
        self.focus_edge_id = None
        self.ensure_focus_visible()
        return nid

    def select_toggle(self, node_id: Optional[str] = None) -> None:
        nid = node_id or self.focus_node_id
        if nid is None:
            return
        if nid in self.selected_nodes:
            self.selected_nodes.remove(nid)
        else:
            self.selected_nodes.append(nid)

    def clear_selection(self) -> None:
        self.selected_nodes = []

    def begin_node_at(self, x: int, y: int) -> Optional[str]:
        """Hit-test full-canvas character coordinates."""
        for node in reversed(self.doc.nodes):
            if not self.node_matches(node):
                continue
            rect = self.layout.rect(node.id)
            if rect is None:
                continue
            rx, ry, rw, rh = rect
            if rx <= x < rx + rw and ry <= y < ry + rh:
                return node.id
        return None

    # ------------------------------------------------------------------
    # Breakdown / pan / zoom
    # ------------------------------------------------------------------
    def visible_span(self) -> Tuple[int, int]:
        sw = max(8, int(round(self.viewport_width / max(0.05, self.zoom))))
        sh = max(4, int(round(self.viewport_height / max(0.05, self.zoom))))
        return sw, sh

    def set_viewport(self, width: int, height: int) -> None:
        self.viewport_width = max(20, int(width))
        self.viewport_height = max(6, int(height))
        self.clamp_pan()

    def set_pan(self, x: float, y: float) -> None:
        self.pan_x = int(round(x))
        self.pan_y = int(round(y))
        self.clamp_pan()

    def clamp_pan(self) -> None:
        sw, sh = self.visible_span()
        max_x = max(0, self.layout.width - sw)
        max_y = max(0, self.layout.height - sh)
        self.pan_x = max(0, min(max_x, int(self.pan_x)))
        self.pan_y = max(0, min(max_y, int(self.pan_y)))

    def pan_by(self, dx: int, dy: int) -> None:
        self.pan_x += int(dx)
        self.pan_y += int(dy)
        self.clamp_pan()

    def zoom_by(self, factor: float) -> float:
        if factor <= 0:
            return self.zoom
        self.zoom = max(0.25, min(8.0, self.zoom * factor))
        self.clamp_pan()
        return self.zoom

    def zoom_in(self) -> float:
        return self.zoom_by(1.25)

    def zoom_out(self) -> float:
        return self.zoom_by(0.8)

    def reset_zoom(self) -> None:
        self.zoom = 1.0
        self.pan_x = 0
        self.pan_y = 0
        self.clamp_pan()

    def fit(self) -> None:
        """Fit the whole drawing in the viewport (zoom never above 1)."""
        cw = max(1, self.layout.width)
        ch = max(1, self.layout.height)
        z = 1.0
        if cw > self.viewport_width:
            z = min(z, self.viewport_width / cw)
        if ch > self.viewport_height:
            z = min(z, self.viewport_height / ch)
        self.zoom = max(0.25, min(1.0, z))
        self.pan_x = 0
        self.pan_y = 0
        self.clamp_pan()

    def center_on_focus(self) -> None:
        if not self.focus_node_id:
            return
        c = self.layout.center(self.focus_node_id)
        if c is None:
            return
        sw, sh = self.visible_span()
        self.pan_x = int(round(c[0] - sw / 2))
        self.pan_y = int(round(c[1] - sh / 2))
        self.clamp_pan()

    def ensure_focus_visible(self) -> None:
        if not self.focus_node_id:
            return
        rect = self.layout.rect(self.focus_node_id)
        if rect is None:
            return
        rx, ry, rw, rh = rect
        sw, sh = self.visible_span()
        if rx < self.pan_x:
            self.pan_x = rx
        elif rx + rw > self.pan_x + sw:
            self.pan_x = rx + rw - sw
        if ry < self.pan_y:
            self.pan_y = ry
        elif ry + rh > self.pan_y + sh:
            self.pan_y = ry + rh - sh
        self.clamp_pan()

    # ------------------------------------------------------------------
    # Views
    # ------------------------------------------------------------------
    def set_mode(self, mode: str) -> str:
        if mode not in MODES:
            mode = "graph"
        self.mode = mode
        self.status_message = f"view: {mode}"
        if mode == "validation":
            self.validate()
        return self.mode

    def cycle_mode(self, delta: int = 1) -> str:
        idx = MODES.index(self.mode) if self.mode in MODES else 0
        return self.set_mode(MODES[(idx + delta) % len(MODES)])

    def next_issue(self, delta: int = 1) -> Optional[str]:
        self.validate()
        if not self.issues:
            self.status_message = "no validation issues"
            return None
        self.focus_issue_index = (self.focus_issue_index + delta) % len(self.issues)
        issue = self.issues[self.focus_issue_index]
        if issue.node_id and self.doc.node(issue.node_id):
            self.focus_node(issue.node_id, center=True)
        if issue.edge_id and self.doc.edge(issue.edge_id):
            self.focus_edge_id = issue.edge_id
        return issue.code

    def show_validation(self) -> None:
        self.set_mode("validation")

    def build_canvas(self) -> Canvas:
        visible = self.visible_node_ids()
        return render_canvas(
            self.doc,
            self.layout,
            unicode=True,
            visible_ids=visible if self.is_filtered() else None,
            focus_node=self.focus_node_id if self.mode == "graph" else self.focus_node_id,
            focus_edge=self.focus_edge_id,
            selected_nodes=self.selected_nodes,
            search_matches=self.search_matches() if self.search_query.strip() else (),
            show_attrs=self.layout_options.show_attrs,
        )

    def viewport_canvas(self) -> Canvas:
        full = self.build_canvas()
        sw, sh = self.visible_span()
        if self.mode != "graph":
            return full.crop(self.pan_x, self.pan_y, sw, sh)
        return full.crop(self.pan_x, self.pan_y, sw, sh)

    def render_plain(self, *, unicode: bool = True, mode: Optional[str] = None) -> str:
        active = mode or self.mode
        if active == "graph":
            if unicode:
                return self.viewport_canvas().to_plain(rstrip=True)
            # Re-render with ASCII box characters.
            canvas = render_canvas(
                self.doc,
                self.layout,
                unicode=False,
                visible_ids=self.visible_node_ids() if self.is_filtered() else None,
                focus_node=self.focus_node_id,
                focus_edge=self.focus_edge_id,
                selected_nodes=self.selected_nodes,
                search_matches=self.search_matches() if self.search_query.strip() else (),
                show_attrs=self.layout_options.show_attrs,
            )
            sw, sh = self.visible_span()
            return canvas.crop(self.pan_x, self.pan_y, sw, sh).to_plain(rstrip=True)
        return "\n".join(self.view_lines(active))

    def render_rich(self) -> Any:
        from rich.text import Text

        if self.mode == "graph":
            return self.viewport_canvas().to_rich(rstrip=True)
        lines = self.view_lines(self.mode)
        text = Text()
        for i, line in enumerate(lines):
            style = "bold #ffffff" if i == 0 else None
            if self.mode == "validation" and self._validation_line_index() == i:
                style = "bold #ffffff"
                line = "› " + line
            elif self.mode in ("topology", "layers") and self.focus_node_id and self.focus_node_id in line:
                style = "bold #ffffff"
            text.append(line, style=style)
            if i < len(lines) - 1:
                text.append("\n")
        return text

    def _validation_line_index(self) -> int:
        if self.mode != "validation":
            return -1
        return 1 + self.focus_issue_index

    def view_lines(self, mode: Optional[str] = None) -> List[str]:
        active = mode or self.mode
        if active == "layers":
            return export_layers(self.doc, self.layout).split("\n")
        if active == "topology":
            return export_topology(self.doc, self.layout).split("\n")
        if active == "validation":
            lines = [
                f"Validation · {self.validation.error_count} errors, "
                f"{self.validation.warning_count} warnings · "
                f"{'valid' if self.validation.valid else 'has errors'}"
            ]
            if not self.issues:
                lines.append("No validation issues.")
            else:
                for i, issue in enumerate(self.issues):
                    marker = "  " if i != self.focus_issue_index else "> "
                    lines.append(marker + format_issue(issue, i))
            return lines
        if active == "wiring":
            return self.wiring_preview().split("\n")
        return self.render_plain(unicode=True, mode="graph").split("\n")

    # ------------------------------------------------------------------
    # Inspector text
    # ------------------------------------------------------------------
    def header_text(self) -> str:
        counts = f"{len(self.doc.nodes)} nodes · {len(self.doc.edges)} edges"
        if self.is_filtered():
            counts += f" · {len(self.visible_node_ids())} shown"
        status = "ok" if self.validation.valid else f"{self.validation.error_count} errors"
        return (
            f" QWAN Studio · Graph · {self.doc.name}  [{counts}] · "
            f"{self.mode} · {self.layout_options.rankdir} · zoom {self.zoom:.2f} · {status} "
        )

    def status_text(self) -> str:
        sw, sh = self.visible_span()
        pan = f"{self.pan_x},{self.pan_y} {sw}x{sh}"
        if self.focus_edge_id:
            focus = f"edge {self.focus_edge_id}"
        elif self.focus_node_id:
            focus = f"node {self.focus_node_id}"
        else:
            focus = "none"
        base = f" focus: {focus} · pan {pan} · {len(self.selected_nodes)} selected"
        if self.status_message:
            base += f" · {self.status_message}"
        return base

    def node_inspector_text(self, node: ModelNode) -> str:
        from .model import OP_DEFS

        ports = get_node_ports(node)
        lines = [
            "NODE INSPECTOR",
            f"  id        {node.id}",
            f"  name      {node_title(node)}",
            f"  op        {node.op} ({get_op_label(node.op)})",
            f"  category  {get_op_category(node.op)}",
            f"  rank      {self.layout.ranks.get(node.id, '?')}",
            f"  pos       {format_number(node.x)}, {format_number(node.y)}",
        ]
        defn = OP_DEFS.get(node.op)
        if defn and defn.description:
            lines.append(f"  desc      {defn.description}")
        lines.append("  inputs")
        incoming: Dict[Tuple[str, str], List[ModelEdge]] = {}
        for edge in self.doc.edges:
            if edge.to_node == node.id:
                incoming.setdefault((edge.to_node, edge.to_port), []).append(edge)
        if not ports.inputs:
            lines.append("    (none)")
        for p in ports.inputs:
            feeds = incoming.get((node.id, p.name), [])
            suffix = " optional" if p.optional else ""
            desc = f"{p.name}: {p.type}{suffix}"
            if not feeds:
                lines.append(f"    {desc}  ← (unconnected)")
            else:
                for edge in feeds:
                    lines.append(f"    {desc}  ← {edge.from_node}.{edge.from_port} [{edge.id}]")
        lines.append("  outputs")
        outgoing: Dict[str, List[ModelEdge]] = {}
        for edge in self.doc.edges:
            if edge.from_node == node.id:
                outgoing.setdefault(edge.from_port, []).append(edge)
        if not ports.outputs:
            lines.append("    (none)")
        for p in ports.outputs:
            uses = outgoing.get(p.name, [])
            desc = f"{p.name}: {p.type}" + (" optional" if p.optional else "")
            if not uses:
                lines.append(f"    {desc}  → (unconnected)")
            else:
                for edge in uses:
                    lines.append(f"    {desc}  → {edge.to_node}.{edge.to_port} [{edge.id}]")
        lines.append("  attrs")
        if not node.attrs:
            lines.append("    (none)")
        else:
            for key in sorted(node.attrs):
                lines.append(f"    {key} = {json.dumps(node.attrs[key], ensure_ascii=False)}")
        if node.id in self.selected_nodes:
            lines.append("  selected  yes")
        return "\n".join(lines)

    def edge_inspector_text(self, edge: ModelEdge) -> str:
        from .model import get_node_ports, find_port

        src = self.doc.node(edge.from_node)
        dst = self.doc.node(edge.to_node)
        from_port = None
        to_port = None
        if src is not None:
            from_port = find_port(get_node_ports(src).outputs, edge.from_port)
        if dst is not None:
            to_port = find_port(get_node_ports(dst).inputs, edge.to_port)
        lines = [
            "EDGE INSPECTOR",
            f"  id        {edge.id}",
            f"  from      {edge.from_node}.{edge.from_port}"
            + (f" ({from_port.type})" if from_port else " (unknown port)"),
            f"  to        {edge.to_node}.{edge.to_port}"
            + (f" ({to_port.type})" if to_port else " (unknown port)"),
            f"  wiring    {describe_edge(edge)}",
        ]
        if edge.id in self.layout.reversed_edge_ids:
            lines.append("  cycle     back edge (layout reverses direction)")
        if edge.id in self.layout.ignored_edge_ids:
            lines.append("  layout    self-loop / dangling / parallel (ignored for ranking)")
        return "\n".join(lines)

    def inspector_text(self) -> str:
        edge = self.focused_edge()
        if edge is not None:
            return self.edge_inspector_text(edge)
        node = self.focused_node()
        if node is not None:
            return self.node_inspector_text(node)
        lines = [
            "INSPECTOR",
            f"  model     {self.doc.name}",
            f"  nodes     {len(self.doc.nodes)}",
            f"  edges     {len(self.doc.edges)}",
            f"  valid     {'yes' if self.validation.valid else 'no'}",
        ]
        return "\n".join(lines)

    def sidebar_text(self) -> str:
        lines = [self.inspector_text(), "", "MINIMAP"]
        lines.extend(render_minimap(self.layout, cols=32, rows=7, focus=self.focus_node_id))
        lines.append("")
        lines.append("KEYS  arrows/hjkl move node · tab/shift+tab order")
        lines.append("      space select · e/E cycle edges · g center")
        lines.append("      Shift+arrows / HJKL pan · mouse drag pans")
        lines.append("      wheel or +/- zoom · 0 reset · f fit")
        lines.append("      / or s search · n/N matches · c clear")
        lines.append("      m mode · y layers · t topology · v validate")
        lines.append("      w wiring · r layout dir · x export fmt")
        lines.append("      ctrl+s save export · q quit")
        return "\n".join(lines)

    # ------------------------------------------------------------------
    # Wiring preview
    # ------------------------------------------------------------------
    def wiring_preview(self, node_id: Optional[str] = None) -> str:
        nid = node_id or self.focus_node_id
        if nid is None:
            return "Wiring preview\n(no node focused)"
        node = self.doc.node(nid)
        if node is None:
            return f"Wiring preview\nnode {nid} not found"
        ports = get_node_ports(node)
        lines = [f"Wiring preview · {node.id} ({node.op})"]
        lines.append("Inputs:")
        incoming = [e for e in self.doc.edges if e.to_node == node.id]
        if not ports.inputs:
            lines.append("  (no declared inputs)")
        for p in ports.inputs:
            feeds = [e for e in incoming if e.to_port == p.name]
            if not feeds:
                flag = "optional" if p.optional else "REQUIRED"
                lines.append(f"  {p.name}:{p.type} ← (unconnected · {flag})")
            for e in feeds:
                lines.append(f"  {p.name}:{p.type} ← {e.from_node}.{e.from_port} · {e.id}")
        extra_in = sorted({e.to_port for e in incoming if all(e.to_port != p.name for p in ports.inputs)})
        for port_name in extra_in:
            for e in incoming:
                if e.to_port == port_name:
                    lines.append(f"  {port_name}:? ← {e.from_node}.{e.from_port} · {e.id}  [unknown port]")
        lines.append("Outputs:")
        outgoing = [e for e in self.doc.edges if e.from_node == node.id]
        if not ports.outputs:
            lines.append("  (no declared outputs)")
        for p in ports.outputs:
            uses = [e for e in outgoing if e.from_port == p.name]
            if not uses:
                lines.append(f"  {p.name}:{p.type} → (unconnected)")
            for e in uses:
                lines.append(f"  {p.name}:{p.type} → {e.to_node}.{e.to_port} · {e.id}")
        extra_out = sorted({e.from_port for e in outgoing if all(e.from_port != p.name for p in ports.outputs)})
        for port_name in extra_out:
            for e in outgoing:
                if e.from_port == port_name:
                    lines.append(f"  {port_name}:? → {e.to_node}.{e.to_port} · {e.id}  [unknown port]")
        up = sorted({e.from_node for e in incoming})
        down = sorted({e.to_node for e in outgoing})
        lines.append("Upstream:   " + (", ".join(up) if up else "(none)"))
        lines.append("Downstream: " + (", ".join(down) if down else "(none)"))
        if node.attrs:
            attrs = ", ".join(f"{k}={node.attrs[k]}" for k in sorted(node.attrs))
            lines.append("Attrs: " + attrs)
        return "\n".join(lines)

    # ------------------------------------------------------------------
    # Exports
    # ------------------------------------------------------------------
    def current_export_format(self) -> str:
        return EXPORT_FORMATS[self.export_format_index % len(EXPORT_FORMATS)]

    def cycle_export_format(self, delta: int = 1) -> str:
        self.export_format_index = (self.export_format_index + delta) % len(EXPORT_FORMATS)
        fmt = self.current_export_format()
        self.status_message = f"export format: {fmt}"
        return fmt

    def export(self, fmt: Optional[str] = None, *, color: bool = False) -> str:
        name = (fmt or self.current_export_format()).lower()
        if name in ("text", "plain"):
            name = "unicode"
        if name == "unicode":
            canvas = render_canvas(self.doc, self.layout, unicode=True)
            return canvas.to_ansi(trim=True) if color else canvas.to_plain(trim=True)
        if name == "ascii":
            canvas = render_canvas(self.doc, self.layout, unicode=False)
            return canvas.to_ansi(trim=True) if color else canvas.to_plain(trim=True)
        if name == "spec":
            return print_spec(self.doc)
        if name == "json":
            return export_json(self.doc)
        if name == "mermaid":
            return export_mermaid(self.doc, self.layout)
        if name == "layers":
            return export_layers(self.doc, self.layout)
        if name == "topology":
            return export_topology(self.doc, self.layout)
        if name == "all":
            data = export_all(self.doc, self.layout, color=color)
            return json.dumps(data, indent=2, ensure_ascii=False)
        raise ValueError(f"Unknown export format: {fmt}")

    def export_all(self) -> Dict[str, str]:
        return export_all(self.doc, self.layout)

    def export_filename(self, fmt: Optional[str] = None) -> str:
        name = (fmt or self.current_export_format()).lower()
        ext = EXPORT_EXTENSIONS.get(name, ".txt")
        return self.export_path + ext

    def export_current(self, fmt: Optional[str] = None) -> Tuple[str, str]:
        """Return (suggested_filename, content) without touching the filesystem."""
        name = fmt or self.current_export_format()
        return self.export_filename(name), self.export(name)

    def document_json(self) -> str:
        return json.dumps(self.doc.to_dict(), indent=2, sort_keys=True, ensure_ascii=False)


__all__ = [
    "MODES",
    "EXPORT_FORMATS",
    "EXPORT_EXTENSIONS",
    "GraphViewerState",
]
