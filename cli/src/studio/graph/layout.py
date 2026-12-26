"""Deterministic layered DAG layout in character-cell coordinates.

Pipeline (no external layout dependency):
  1. ignore self-loops / dangling edges / duplicate parallel edges, and break
     cycles deterministically with a sorted DFS;
  2. assign ranks via longest path over the resulting DAG;
  3. reduce crossings with alternating barycentre sweeps, keeping the best
     ordering (ties resolved by node id and previous position);
  4. pack nodes into character cells according to rank direction.

Every tie-break is by node id, so identical documents produce identical
layouts.
"""

from __future__ import annotations

import heapq
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

from .model import (
    GraphDocument,
    ModelEdge,
    ModelNode,
    node_box_size,
)

RANK_DIRS: Tuple[str, ...] = ("LR", "TB", "RL", "BT")


@dataclass
class LayoutOptions:
    rankdir: str = "LR"
    nodesep: int = 2       # gap between nodes within one rank (rows for LR, cols for TB)
    ranksep: int = 5       # gap between ranks (cols for LR, rows for TB)
    margin: int = 3        # outer canvas padding in cells
    sweeps: int = 8
    passes: int = 6
    show_attrs: bool = True


@dataclass
class Point:
    x: int
    y: int


@dataclass
class LayoutResult:
    positions: Dict[str, Point]
    node_sizes: Dict[str, Tuple[int, int]]
    ranks: Dict[str, int]
    layers: List[List[str]]
    width: int
    height: int
    reversed_edge_ids: List[str]
    ignored_edge_ids: List[str]
    total_edge_length: int
    rankdir: str
    topological_order: List[str]
    rank_edges: List[Tuple[str, str]] = field(default_factory=list)

    def rect(self, node_id: str) -> Optional[Tuple[int, int, int, int]]:
        p = self.positions.get(node_id)
        s = self.node_sizes.get(node_id)
        if p is None or s is None:
            return None
        return (p.x, p.y, s[0], s[1])

    def center(self, node_id: str) -> Optional[Tuple[float, float]]:
        r = self.rect(node_id)
        if r is None:
            return None
        return (r[0] + r[2] / 2.0, r[1] + r[3] / 2.0)

    def rank_summary(self) -> List[Dict[str, object]]:
        return [
            {"rank": i, "nodeIds": list(layer), "nodeCount": len(layer)}
            for i, layer in enumerate(self.layers)
        ]

    def as_dict(self) -> Dict[str, object]:
        return {
            "rankdir": self.rankdir,
            "width": self.width,
            "height": self.height,
            "layers": [list(layer) for layer in self.layers],
            "ranks": dict(self.ranks),
            "positions": {k: {"x": p.x, "y": p.y} for k, p in self.positions.items()},
            "nodeSizes": {k: {"width": s[0], "height": s[1]} for k, s in self.node_sizes.items()},
            "reversedEdgeIds": list(self.reversed_edge_ids),
            "ignoredEdgeIds": list(self.ignored_edge_ids),
            "totalEdgeLength": self.total_edge_length,
            "topologicalOrder": list(self.topological_order),
        }


def _resolve(options: Optional[LayoutOptions], rankdir: Optional[str] = None) -> LayoutOptions:
    opt = options or LayoutOptions()
    direction = (rankdir or opt.rankdir or "LR").upper()
    if direction not in RANK_DIRS:
        direction = "LR"
    return LayoutOptions(
        rankdir=direction,
        nodesep=max(0, int(opt.nodesep)),
        ranksep=max(0, int(opt.ranksep)),
        margin=max(0, int(opt.margin)),
        sweeps=max(0, int(opt.sweeps)),
        passes=max(0, int(opt.passes)),
        show_attrs=bool(opt.show_attrs),
    )


def _build_dag(
    node_ids: Sequence[str],
    edges: Sequence[ModelEdge],
) -> Tuple[List[Tuple[str, str, str]], Set[str], Set[str]]:
    """Return (dag_edges (id, from, to), reversed_ids, ignored_ids)."""
    valid = set(node_ids)
    ignored: Set[str] = set()
    candidates: List[Tuple[str, str, str]] = []
    for edge in edges:
        if edge.from_node not in valid or edge.to_node not in valid:
            ignored.add(edge.id)
            continue
        if edge.from_node == edge.to_node:
            ignored.add(edge.id)
            continue
        candidates.append((edge.id, edge.from_node, edge.to_node))

    # De-duplicate parallel edges for layout, preserving first id.
    seen: Set[Tuple[str, str]] = set()
    unique: List[Tuple[str, str, str]] = []
    for eid, src, dst in candidates:
        key = (src, dst)
        if key in seen:
            ignored.add(eid)
            continue
        seen.add(key)
        unique.append((eid, src, dst))

    out: Dict[str, List[Tuple[str, str, str]]] = {nid: [] for nid in node_ids}
    for item in unique:
        out[item[1]].append(item)
    for lst in out.values():
        lst.sort(key=lambda item: (item[2], item[0]))

    color: Dict[str, int] = {}
    reversed_ids: Set[str] = set()
    dag: List[Tuple[str, str, str]] = []

    def visit(nid: str) -> None:
        color[nid] = 1
        for eid, _src, dst in out[nid]:
            c = color.get(dst, 0)
            if c == 1:
                reversed_ids.add(eid)
            else:
                dag.append((eid, nid, dst))
                if c == 0:
                    visit(dst)
        color[nid] = 2

    for nid in sorted(node_ids):
        if color.get(nid, 0) == 0:
            visit(nid)

    dag.sort(key=lambda item: (item[1], item[2], item[0]))
    return dag, reversed_ids, ignored


def _topological_and_ranks(
    node_ids: Sequence[str],
    dag: Sequence[Tuple[str, str, str]],
) -> Tuple[List[str], Dict[str, int]]:
    indeg: Dict[str, int] = {nid: 0 for nid in node_ids}
    adj: Dict[str, List[str]] = {nid: [] for nid in node_ids}
    for _eid, src, dst in dag:
        adj[src].append(dst)
        indeg[dst] += 1
    for lst in adj.values():
        lst.sort()
    heap: List[str] = [nid for nid in node_ids if indeg[nid] == 0]
    heapq.heapify(heap)
    order: List[str] = []
    rank: Dict[str, int] = {nid: 0 for nid in node_ids}
    while heap:
        nid = heapq.heappop(heap)
        order.append(nid)
        for dst in adj[nid]:
            if rank[dst] < rank[nid] + 1:
                rank[dst] = rank[nid] + 1
            indeg[dst] -= 1
            if indeg[dst] == 0:
                heapq.heappush(heap, dst)
    # Any leftover nodes (should not happen after cycle breaking) are sorted.
    if len(order) < len(node_ids):
        remaining = sorted(nid for nid in node_ids if nid not in set(order))
        order.extend(remaining)
    return order, rank


def _count_crossings(
    layers: Sequence[Sequence[str]],
    edges: Sequence[Tuple[str, str]],
    rank: Dict[str, int],
) -> int:
    # Only adjacent-rank edges affect adjacent layer crossings.
    pos = {nid: i for layer in layers for i, nid in enumerate(layer)}
    pairs: List[Tuple[int, int]] = []
    for src, dst in edges:
        rs, rd = rank.get(src, 0), rank.get(dst, 0)
        if rd == rs + 1:
            pairs.append((pos.get(src, 0), pos.get(dst, 0)))
    crossings = 0
    for i in range(len(pairs)):
        a, b = pairs[i]
        for j in range(i + 1, len(pairs)):
            c, d = pairs[j]
            if (a < c and b > d) or (a > c and b < d):
                crossings += 1
    return crossings


def _order_layers(
    layers: List[List[str]],
    dag: Sequence[Tuple[str, str, str]],
    sweeps: int,
) -> List[List[str]]:
    incoming: Dict[str, List[str]] = {}
    outgoing: Dict[str, List[str]] = {}
    for _eid, src, dst in dag:
        incoming.setdefault(dst, []).append(src)
        outgoing.setdefault(src, []).append(dst)

    def sort_layer(layer_idx: int, use_incoming: bool) -> None:
        layer = layers[layer_idx]
        nbr_layer = layers[layer_idx - 1] if use_incoming else layers[layer_idx + 1]
        nbr_pos = {nid: i for i, nid in enumerate(nbr_layer)}
        old_pos = {nid: i for i, nid in enumerate(layer)}
        keys: Dict[str, Tuple[float, int, str]] = {}
        for nid in layer:
            nbrs = (incoming.get(nid, []) if use_incoming else outgoing.get(nid, []))
            vals = [nbr_pos[n] for n in nbrs if n in nbr_pos]
            bary = (sum(vals) / len(vals)) if vals else float(old_pos[nid])
            keys[nid] = (bary, old_pos[nid], nid)
        layer.sort(key=lambda nid: keys[nid])

    best = [list(layer) for layer in layers]
    edges_simple = [(src, dst) for _eid, src, dst in dag]
    rank: Dict[str, int] = {}
    for ri, layer in enumerate(best):
        for nid in layer:
            rank[nid] = ri
    best_cross = _count_crossings(best, edges_simple, rank)

    for sweep in range(max(0, sweeps)):
        if sweep % 2 == 0:
            for i in range(1, len(layers)):
                sort_layer(i, True)
        else:
            for i in range(len(layers) - 2, -1, -1):
                sort_layer(i, False)
        cross = _count_crossings(layers, edges_simple, rank)
        if cross < best_cross:
            best_cross = cross
            best = [list(layer) for layer in layers]

    return best


def layout_graph(
    doc: GraphDocument,
    options: Optional[LayoutOptions] = None,
    *,
    rankdir: Optional[str] = None,
) -> LayoutResult:
    """Compute a deterministic layered layout for ``doc``."""
    opt = _resolve(options, rankdir)
    node_ids: List[str] = []
    seen_ids: Set[str] = set()
    for node in doc.nodes:
        if node.id not in seen_ids:
            seen_ids.add(node.id)
            node_ids.append(node.id)

    node_by_id: Dict[str, ModelNode] = {n.id: n for n in doc.nodes}
    sizes: Dict[str, Tuple[int, int]] = {
        nid: node_box_size(node_by_id[nid], show_attrs=opt.show_attrs) for nid in node_ids
    }

    dag, reversed_ids, ignored_ids = _build_dag(node_ids, doc.edges)
    order, rank = _topological_and_ranks(node_ids, dag)
    max_rank = max(rank.values(), default=-1)
    layers: List[List[str]] = [[] for _ in range(max_rank + 1)]
    for nid in node_ids:
        layers[rank[nid]].append(nid)
    for layer in layers:
        layer.sort()
    layers = _order_layers(layers, dag, opt.sweeps)

    horizontal = opt.rankdir in ("LR", "RL")
    width = opt.margin * 2
    height = opt.margin * 2
    positions: Dict[str, Point] = {}

    if horizontal:
        layer_widths = [max((sizes[n][0] for n in layer), default=0) for layer in layers]
        layer_heights = [
            sum(sizes[n][1] for n in layer) + opt.nodesep * max(0, len(layer) - 1)
            for layer in layers
        ]
        content_h = max(layer_heights, default=0)
        width = opt.margin * 2 + sum(layer_widths) + opt.ranksep * max(0, len(layers) - 1)
        height = opt.margin * 2 + content_h
        x = opt.margin
        for li, layer in enumerate(layers):
            y = opt.margin + max(0, (content_h - layer_heights[li]) // 2)
            for nid in layer:
                w, h = sizes[nid]
                # Center nodes of unequal width inside the layer column.
                xoff = (layer_widths[li] - w) // 2
                positions[nid] = Point(x + xoff, y)
                y += h + opt.nodesep
            x += layer_widths[li] + opt.ranksep
    else:
        layer_widths = [
            sum(sizes[n][0] for n in layer) + opt.nodesep * max(0, len(layer) - 1)
            for layer in layers
        ]
        layer_heights = [max((sizes[n][1] for n in layer), default=0) for layer in layers]
        content_w = max(layer_widths, default=0)
        width = opt.margin * 2 + content_w
        height = opt.margin * 2 + sum(layer_heights) + opt.ranksep * max(0, len(layers) - 1)
        y = opt.margin
        for li, layer in enumerate(layers):
            x = opt.margin + max(0, (content_w - layer_widths[li]) // 2)
            for nid in layer:
                w, h = sizes[nid]
                yoff = (layer_heights[li] - h) // 2
                positions[nid] = Point(x, y + yoff)
                x += w + opt.nodesep
            y += layer_heights[li] + opt.ranksep

    if opt.rankdir == "RL":
        for nid, p in positions.items():
            p.x = width - p.x - sizes[nid][0]
    elif opt.rankdir == "BT":
        for nid, p in positions.items():
            p.y = height - p.y - sizes[nid][1]

    # Edge length objective (Manhattan centre distance, forward + reversed).
    total_len = 0
    placed = {
        nid: (positions[nid].x + sizes[nid][0] / 2.0, positions[nid].y + sizes[nid][1] / 2.0)
        for nid in positions
    }
    valid_ids = set(positions)
    for edge in doc.edges:
        if edge.id in ignored_ids or edge.from_node not in valid_ids or edge.to_node not in valid_ids:
            continue
        a = placed[edge.from_node]
        b = placed[edge.to_node]
        total_len += int(round(abs(a[0] - b[0]) + abs(a[1] - b[1])))

    rank_edges = [(src, dst) for _eid, src, dst in dag]
    return LayoutResult(
        positions=positions,
        node_sizes=sizes,
        ranks=dict(rank),
        layers=[list(layer) for layer in layers],
        width=max(1, int(width)),
        height=max(1, int(height)),
        reversed_edge_ids=sorted(reversed_ids),
        ignored_edge_ids=sorted(ignored_ids),
        total_edge_length=total_len,
        rankdir=opt.rankdir,
        topological_order=list(order),
        rank_edges=rank_edges,
    )


def layout_document(
    doc: GraphDocument,
    options: Optional[LayoutOptions] = None,
    *,
    rankdir: Optional[str] = None,
) -> GraphDocument:
    """Return a copy of ``doc`` with node x/y set from the layered layout."""
    result = layout_graph(doc, options, rankdir=rankdir)
    out = GraphDocument(
        version=doc.version,
        name=doc.name,
        nodes=[n.clone() for n in doc.nodes],
        edges=[e.clone() for e in doc.edges],
        meta=dict(doc.meta),
        source_lines=doc.source_lines,
    )
    for node in out.nodes:
        pos = result.positions.get(node.id)
        if pos is not None:
            node.x = float(pos.x)
            node.y = float(pos.y)
    return out


def rank_summary(doc: GraphDocument, options: Optional[LayoutOptions] = None, *, rankdir: Optional[str] = None) -> List[Dict[str, object]]:
    return layout_graph(doc, options, rankdir=rankdir).rank_summary()


__all__ = [
    "RANK_DIRS",
    "LayoutOptions",
    "Point",
    "LayoutResult",
    "layout_graph",
    "layout_document",
    "rank_summary",
]
