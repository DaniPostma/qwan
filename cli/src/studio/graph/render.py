"""Character-cell renderer and text exports for QWAN graphs.

Rendering uses a small deterministic canvas with optional Rich / ANSI color
styling.  Plain text output never imports Rich.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from .layout import LayoutOptions, LayoutResult, layout_graph
from .model import (
    CATEGORY_COLORS,
    DEFAULT_COLOR,
    DIM_COLOR,
    EDGE_COLOR,
    ERROR_COLOR,
    FOCUS_COLOR,
    GraphDocument,
    REVERSED_EDGE_COLOR,
    SEARCH_COLOR,
    WARNING_COLOR,
    ModelEdge,
    ModelNode,
    get_category_color,
    get_op_category,
    node_content_lines,
    node_title,
    describe_edge,
)
from .parser import print_spec

# Edge mask bits.
UP = 1
RIGHT = 2
DOWN = 4
LEFT = 8

_UNICODE_BITS = {
    0: " ",
    1: "│",
    2: "─",
    3: "└",
    4: "│",
    5: "│",
    6: "┌",
    7: "├",
    8: "─",
    9: "┘",
    10: "─",
    11: "┴",
    12: "┐",
    13: "┤",
    14: "┬",
    15: "┼",
}

_ASCII_BITS = {
    0: " ",
    1: "|",
    2: "-",
    3: "+",
    4: "|",
    5: "|",
    6: "+",
    7: "+",
    8: "-",
    9: "+",
    10: "-",
    11: "+",
    12: "+",
    13: "+",
    14: "+",
    15: "+",
}

BOX_CHARS_UNICODE = {
    "tl": "┌", "tr": "┐", "bl": "└", "br": "┘", "h": "─", "v": "│",
}
BOX_CHARS_ASCII = {
    "tl": "+", "tr": "+", "bl": "+", "br": "+", "h": "-", "v": "|",
}

ARROWS_UNICODE = {"right": "▶", "left": "◀", "down": "▼", "up": "▲"}
ARROWS_ASCII = {"right": ">", "left": "<", "down": "v", "up": "^"}

_SGR_CACHE: Dict[str, str] = {}


def _hex_to_rgb(hex_color: str) -> Tuple[int, int, int]:
    h = hex_color.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    try:
        return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    except (ValueError, IndexError):
        return 201, 209, 217


def style_to_ansi(style: Optional[str]) -> str:
    """Convert our small style vocabulary ('bold #rrggbb') into SGR codes."""
    if not style:
        return ""
    cached = _SGR_CACHE.get(style)
    if cached is not None:
        return cached
    codes: List[str] = []
    color: Optional[str] = None
    for part in style.split():
        if part == "bold":
            codes.append("1")
        elif part == "dim":
            codes.append("2")
        elif part == "italic":
            codes.append("3")
        elif part == "underline":
            codes.append("4")
        elif part == "reverse":
            codes.append("7")
        elif part.startswith("#"):
            color = part
        elif part in ("red", "green", "yellow", "blue", "magenta", "cyan", "white"):
            codes.append(
                {"red": "31", "green": "32", "yellow": "33", "blue": "34", "magenta": "35", "cyan": "36", "white": "37"}[part]
            )
    if color:
        r, g, b = _hex_to_rgb(color)
        codes.append(f"38;2;{r};{g};{b}")
    out = ("\x1b[" + ";".join(codes) + "m") if codes else ""
    _SGR_CACHE[style] = out
    return out


class Canvas:
    """A dense grid of single-cell characters with optional styles."""

    def __init__(self, width: int, height: int) -> None:
        self.width = max(1, int(width))
        self.height = max(1, int(height))
        self.cells: List[List[str]] = [[" "] * self.width for _ in range(self.height)]
        self.styles: List[List[Optional[str]]] = [[None] * self.width for _ in range(self.height)]
        self.masks: List[List[int]] = [[0] * self.width for _ in range(self.height)]
        self.mask_styles: List[List[Optional[str]]] = [[None] * self.width for _ in range(self.height)]
        self.arrows: Dict[Tuple[int, int], Tuple[str, Optional[str]]] = {}

    # -- primitives -----------------------------------------------------
    def in_bounds(self, x: int, y: int) -> bool:
        return 0 <= x < self.width and 0 <= y < self.height

    def put(self, x: int, y: int, text: str, style: Optional[str] = None) -> None:
        if y < 0 or y >= self.height:
            return
        cx = int(x)
        for ch in text:
            if cx >= self.width:
                break
            if cx >= 0 and ch not in ("\n", "\r"):
                self.cells[y][cx] = ch
                self.styles[y][cx] = style
                self.masks[y][cx] = 0
            cx += 1

    def put_clipped(self, x: int, y: int, text: str, max_chars: int, style: Optional[str] = None) -> None:
        if max_chars <= 0:
            return
        clipped = text[:max_chars]
        self.put(x, y, clipped, style)

    def set_cell(self, x: int, y: int, ch: str, style: Optional[str] = None) -> None:
        if self.in_bounds(x, y):
            self.cells[y][x] = ch
            self.styles[y][x] = style
            self.masks[y][x] = 0

    def clear_rect(self, x: int, y: int, w: int, h: int) -> None:
        for yy in range(max(0, y), min(self.height, y + h)):
            for xx in range(max(0, x), min(self.width, x + w)):
                self.cells[yy][xx] = " "
                self.styles[yy][xx] = None
                self.masks[yy][xx] = 0

    def _mask_h(self, x1: int, x2: int, y: int, style: Optional[str]) -> None:
        if y < 0 or y >= self.height:
            return
        lo, hi = (x1, x2) if x1 <= x2 else (x2, x1)
        for x in range(max(0, lo), min(self.width - 1, hi) + 1):
            mask = self.masks[y][x]
            if x > lo:
                mask |= LEFT
            if x < hi:
                mask |= RIGHT
            self.masks[y][x] = mask
            if self.mask_styles[y][x] is None or style == FOCUS_COLOR:
                self.mask_styles[y][x] = style

    def _mask_v(self, x: int, y1: int, y2: int, style: Optional[str]) -> None:
        if x < 0 or x >= self.width:
            return
        lo, hi = (y1, y2) if y1 <= y2 else (y2, y1)
        for y in range(max(0, lo), min(self.height - 1, hi) + 1):
            mask = self.masks[y][x]
            if y > lo:
                mask |= UP
            if y < hi:
                mask |= DOWN
            self.masks[y][x] = mask
            if self.mask_styles[y][x] is None or style == FOCUS_COLOR:
                self.mask_styles[y][x] = style

    def set_arrow(self, x: int, y: int, ch: str, style: Optional[str]) -> None:
        if self.in_bounds(x, y):
            self.arrows[(x, y)] = (ch, style)

    def draw_box(
        self,
        x: int,
        y: int,
        w: int,
        h: int,
        *,
        unicode: bool = True,
        border_style: Optional[str] = None,
        title: str = "",
        title_style: Optional[str] = None,
    ) -> None:
        if w < 2 or h < 2:
            return
        chars = BOX_CHARS_UNICODE if unicode else BOX_CHARS_ASCII
        # Clear and paint borders.
        for xx in range(max(0, x), min(self.width, x + w)):
            self.set_cell(xx, y, chars["h"], border_style)
            self.set_cell(xx, y + h - 1, chars["h"], border_style)
        for yy in range(max(0, y + 1), min(self.height, y + h - 1)):
            self.set_cell(x, yy, chars["v"], border_style)
            self.set_cell(x + w - 1, yy, chars["v"], border_style)
        self.set_cell(x, y, chars["tl"], border_style)
        self.set_cell(x + w - 1, y, chars["tr"], border_style)
        self.set_cell(x, y + h - 1, chars["bl"], border_style)
        self.set_cell(x + w - 1, y + h - 1, chars["br"], border_style)
        # Interior fill (keeps edge masks out of the box).
        for yy in range(max(0, y + 1), min(self.height, y + h - 1)):
            for xx in range(max(0, x + 1), min(self.width, x + w - 1)):
                self.cells[yy][xx] = " "
                self.styles[yy][xx] = None
                self.masks[yy][xx] = 0
        if title and w > 4:
            avail = w - 4
            clipped = title[:avail]
            label = f" {clipped} "
            if len(label) > w - 2:
                label = clipped[: w - 4]
            self.put_clipped(x + 1, y, label, w - 2, title_style or border_style)

    def finalize(self, *, unicode: bool = True, edge_default_style: Optional[str] = None) -> None:
        """Resolve edge masks into box-drawing characters, then arrows."""
        table = _UNICODE_BITS if unicode else _ASCII_BITS
        for y in range(self.height):
            for x in range(self.width):
                mask = self.masks[y][x]
                if mask and self.cells[y][x] == " ":
                    self.cells[y][x] = table.get(mask, "+" if not unicode else "┼")
                    self.styles[y][x] = self.mask_styles[y][x] or edge_default_style
        for (x, y), (ch, style) in self.arrows.items():
            if not self.in_bounds(x, y):
                continue
            current = self.cells[y][x]
            if current == " " or current in "─│┌┐└┘├┤┬┴┼-|+":
                self.cells[y][x] = ch
                self.styles[y][x] = style

    # -- output ---------------------------------------------------------
    def crop(self, x: int, y: int, width: int, height: int, *, pad: bool = True) -> "Canvas":
        width = max(1, int(width))
        height = max(1, int(height))
        out = Canvas(width, height)
        for yy in range(height):
            sy = y + yy
            if sy < 0 or sy >= self.height:
                continue
            for xx in range(width):
                sx = x + xx
                if sx < 0 or sx >= self.width:
                    continue
                out.cells[yy][xx] = self.cells[sy][sx]
                out.styles[yy][xx] = self.styles[sy][sx]
        return out

    def trimmed(self) -> "Canvas":
        """Crop blank outer rows/columns (keeps at least 1x1)."""
        min_x, min_y = self.width, self.height
        max_x, max_y = -1, -1
        for y in range(self.height):
            row = self.cells[y]
            for x in range(self.width):
                if row[x] != " ":
                    if x < min_x:
                        min_x = x
                    if x > max_x:
                        max_x = x
                    if y < min_y:
                        min_y = y
                    if y > max_y:
                        max_y = y
        if max_x < 0:
            return Canvas(1, 1)
        return self.crop(min_x, min_y, max_x - min_x + 1, max_y - min_y + 1)

    def plain_lines(self, *, rstrip: bool = True, trim: bool = False) -> List[str]:
        source = self.trimmed() if trim else self
        lines: List[str] = []
        for y in range(source.height):
            line = "".join(source.cells[y])
            if rstrip:
                line = line.rstrip()
            lines.append(line)
        return lines

    def to_plain(self, *, rstrip: bool = True, trim: bool = True) -> str:
        return "\n".join(self.plain_lines(rstrip=rstrip, trim=trim))

    def to_ansi(self, *, rstrip: bool = True, trim: bool = False) -> str:
        source = self.trimmed() if trim else self
        lines: List[str] = []
        for y in range(source.height):
            parts: List[str] = []
            current: Optional[str] = None
            for x in range(source.width):
                style = source.styles[y][x]
                ch = source.cells[y][x]
                if style != current:
                    if style:
                        parts.append(style_to_ansi(style))
                    else:
                        parts.append("\x1b[0m")
                    current = style
                parts.append(ch)
            if current:
                parts.append("\x1b[0m")
            line = "".join(parts)
            if rstrip:
                line = line.rstrip()
            lines.append(line)
        return "\n".join(lines)

    def to_rich(self, *, rstrip: bool = True, trim: bool = False) -> Any:
        from rich.text import Text  # optional dependency, imported lazily

        source = self.trimmed() if trim else self
        text = Text()
        for y in range(source.height):
            end = source.width
            if rstrip:
                while end > 0 and source.cells[y][end - 1] == " ":
                    end -= 1
            x = 0
            while x < end:
                style = source.styles[y][x]
                start = x
                while x < end and source.styles[y][x] == style:
                    x += 1
                chunk = "".join(source.cells[y][start:x])
                text.append(chunk, style=style or None)
            if y < source.height - 1:
                text.append("\n")
        return text


# ---------------------------------------------------------------------------
# Graph -> Canvas
# ---------------------------------------------------------------------------


def _route_edge(
    canvas: Canvas,
    src_rect: Tuple[int, int, int, int],
    dst_rect: Tuple[int, int, int, int],
    rankdir: str,
    style: str,
    *,
    unicode: bool,
) -> None:
    sx0, sy0, sw, sh = src_rect
    dx0, dy0, dw, dh = dst_rect
    arrows = ARROWS_UNICODE if unicode else ARROWS_ASCII
    w = canvas.width
    h = canvas.height

    def clamp_x(v: int) -> int:
        return max(0, min(w - 1, v))

    def clamp_y(v: int) -> int:
        return max(0, min(h - 1, v))

    if rankdir in ("LR", "RL"):
        forward = rankdir == "LR"
        sy = clamp_y(sy0 + sh // 2)
        dy = clamp_y(dy0 + dh // 2)
        if forward:
            sx = clamp_x(sx0 + sw)
            dx = clamp_x(dx0 - 1)
            direction = "right"
        else:
            sx = clamp_x(sx0 - 1)
            dx = clamp_x(dx0 + dw)
            direction = "left"
        if (forward and dx - sx >= 2) or ((not forward) and sx - dx >= 2):
            mid = (sx + dx) // 2
        else:
            # Back edge: route on a side channel.
            mid = clamp_x(min(sx, dx) - 2 if min(sx, dx) >= 3 else max(sx, dx) + 2)
        mid = clamp_x(mid)
        canvas._mask_h(sx, mid, sy, style)
        canvas._mask_v(mid, sy, dy, style)
        canvas._mask_h(mid, dx, dy, style)
        canvas.set_arrow(dx, dy, arrows[direction], style)
        return

    # TB / BT
    forward = rankdir == "TB"
    sx = clamp_x(sx0 + sw // 2)
    dx = clamp_x(dx0 + dw // 2)
    if forward:
        sy = clamp_y(sy0 + sh)
        dy = clamp_y(dy0 - 1)
        direction = "down"
    else:
        sy = clamp_y(sy0 - 1)
        dy = clamp_y(dy0 + dh)
        direction = "up"
    if (forward and dy - sy >= 2) or ((not forward) and sy - dy >= 2):
        mid = (sy + dy) // 2
    else:
        mid = clamp_y(min(sy, dy) - 2 if min(sy, dy) >= 3 else max(sy, dy) + 2)
    mid = clamp_y(mid)
    canvas._mask_v(sx, sy, mid, style)
    canvas._mask_h(sx, dx, mid, style)
    canvas._mask_v(dx, mid, dy, style)
    canvas.set_arrow(dx, dy, arrows[direction], style)


def _draw_node(
    canvas: Canvas,
    node: ModelNode,
    x: int,
    y: int,
    w: int,
    h: int,
    *,
    unicode: bool,
    focused: bool = False,
    selected: bool = False,
    search_hit: bool = False,
    show_attrs: bool = True,
) -> None:
    color = get_category_color(node.op)
    if focused:
        border_style = f"bold {FOCUS_COLOR}"
    elif selected:
        border_style = f"bold {SEARCH_COLOR}"
    elif search_hit:
        border_style = f"bold {SEARCH_COLOR}"
    else:
        border_style = color
    title_style = f"bold {color}"
    canvas.draw_box(
        x, y, w, h,
        unicode=unicode,
        border_style=border_style,
        title=node_title(node),
        title_style=title_style,
    )
    content = node_content_lines(node, show_attrs=show_attrs)
    inner_w = max(0, w - 4)
    for i, line in enumerate(content):
        if y + 1 + i >= y + h - 1:
            break
        style = "#d6deeb" if i == 0 else DIM_COLOR
        if focused and i == 0:
            style = f"bold {FOCUS_COLOR}"
        canvas.put_clipped(x + 2, y + 1 + i, line, inner_w, style)


def render_canvas(
    doc: GraphDocument,
    layout: Optional[LayoutResult] = None,
    *,
    options: Optional[LayoutOptions] = None,
    rankdir: Optional[str] = None,
    unicode: bool = True,
    visible_ids: Optional[Iterable[str]] = None,
    focus_node: Optional[str] = None,
    focus_edge: Optional[str] = None,
    selected_nodes: Iterable[str] = (),
    selected_edges: Iterable[str] = (),
    search_matches: Iterable[str] = (),
    show_attrs: bool = True,
) -> Canvas:
    """Render a full graph into a :class:`Canvas` (caller may crop it)."""
    if layout is None:
        layout = layout_graph(doc, options, rankdir=rankdir)
    direction = layout.rankdir
    canvas = Canvas(layout.width, layout.height)
    node_by_id = {n.id: n for n in doc.nodes}
    visible: Optional[Set[str]] = set(visible_ids) if visible_ids is not None else None
    focus_set = {focus_node} if focus_node else set()
    selected_set = set(selected_nodes) | focus_set
    search_set = set(search_matches)
    selected_edge_set = set(selected_edges)
    if focus_edge:
        selected_edge_set.add(focus_edge)

    # Edges first (boxes paint over them).
    for edge in doc.edges:
        if visible is not None and (edge.from_node not in visible or edge.to_node not in visible):
            continue
        src = layout.rect(edge.from_node)
        dst = layout.rect(edge.to_node)
        if src is None or dst is None:
            continue
        if edge.id in layout.reversed_edge_ids:
            style = REVERSED_EDGE_COLOR
        else:
            style = EDGE_COLOR
        if edge.id in selected_edge_set:
            style = f"bold {FOCUS_COLOR}"
        _route_edge(canvas, src, dst, direction, style, unicode=unicode)

    for node in doc.nodes:
        if visible is not None and node.id not in visible:
            continue
        rect = layout.rect(node.id)
        if rect is None:
            continue
        x, y, w, h = rect
        _draw_node(
            canvas, node, x, y, w, h,
            unicode=unicode,
            focused=(node.id == focus_node),
            selected=(node.id in selected_set),
            search_hit=(node.id in search_set),
            show_attrs=show_attrs,
        )

    canvas.finalize(unicode=unicode)
    return canvas


def render_lines(
    doc: GraphDocument,
    layout: Optional[LayoutResult] = None,
    *,
    options: Optional[LayoutOptions] = None,
    rankdir: Optional[str] = None,
    unicode: bool = True,
    color: bool = False,
    **kwargs: Any,
) -> List[str]:
    canvas = render_canvas(doc, layout, options=options, rankdir=rankdir, unicode=unicode, **kwargs)
    if color:
        return canvas.to_ansi(trim=True).split("\n")
    return canvas.plain_lines(trim=True)


def render_ascii(
    doc: GraphDocument,
    layout: Optional[LayoutResult] = None,
    *,
    options: Optional[LayoutOptions] = None,
    rankdir: Optional[str] = None,
    unicode: bool = True,
    color: bool = False,
    **kwargs: Any,
) -> str:
    """Render the graph as text.  Set ``unicode=False`` for pure ASCII."""
    return "\n".join(
        render_lines(doc, layout, options=options, rankdir=rankdir, unicode=unicode, color=color, **kwargs)
    )


def render_unicode(
    doc: GraphDocument,
    layout: Optional[LayoutResult] = None,
    *,
    color: bool = False,
    **kwargs: Any,
) -> str:
    return render_ascii(doc, layout, unicode=True, color=color, **kwargs)


def render_text(doc: GraphDocument, layout: Optional[LayoutResult] = None, **kwargs: Any) -> str:
    return render_ascii(doc, layout, **kwargs)


def render_rich(
    doc: GraphDocument,
    layout: Optional[LayoutResult] = None,
    *,
    unicode: bool = True,
    options: Optional[LayoutOptions] = None,
    rankdir: Optional[str] = None,
    **kwargs: Any,
) -> Any:
    canvas = render_canvas(doc, layout, options=options, rankdir=rankdir, unicode=unicode, **kwargs)
    return canvas.to_rich(trim=True)


# ---------------------------------------------------------------------------
# Other text views / exports
# ---------------------------------------------------------------------------


def export_layers(
    doc: GraphDocument,
    layout: Optional[LayoutResult] = None,
    *,
    rankdir: Optional[str] = None,
) -> str:
    layout = layout or layout_graph(doc, rankdir=rankdir)
    node_by_id = {n.id: n for n in doc.nodes}
    lines = [f"Layers ({layout.rankdir}) · {len(layout.layers)} ranks"]
    for i, layer in enumerate(layout.layers):
        labels = []
        for nid in layer:
            node = node_by_id.get(nid)
            if node:
                labels.append(f"{nid} ({node.op})")
            else:
                labels.append(nid)
        lines.append(f"L{i:>2}: " + "  ".join(labels))
    if layout.reversed_edge_ids:
        lines.append("Back edges: " + ", ".join(layout.reversed_edge_ids))
    return "\n".join(lines)


def export_topology(
    doc: GraphDocument,
    layout: Optional[LayoutResult] = None,
    *,
    rankdir: Optional[str] = None,
) -> str:
    layout = layout or layout_graph(doc, rankdir=rankdir)
    node_by_id = {n.id: n for n in doc.nodes}
    lines = [f"Topological order · {len(layout.topological_order)} nodes"]
    for i, nid in enumerate(layout.topological_order):
        node = node_by_id.get(nid)
        rank = layout.ranks.get(nid, 0)
        if node:
            lines.append(f"{i:>2}. {nid:<20} {node.op:<16} rank {rank}  {node_title(node)}")
        else:
            lines.append(f"{i:>2}. {nid}  rank {rank}")
    cycles = [e for e in doc.edges if e.id in layout.reversed_edge_ids]
    if cycles:
        lines.append("")
        lines.append("Cycles broken for layout:")
        for edge in cycles:
            lines.append(f"  {edge.id}: {describe_edge(edge)}")
    return "\n".join(lines)


def export_mermaid(
    doc: GraphDocument,
    layout: Optional[LayoutResult] = None,
    *,
    rankdir: Optional[str] = None,
) -> str:
    layout = layout or layout_graph(doc, rankdir=rankdir)
    direction = layout.rankdir if layout.rankdir in ("LR", "RL", "TB", "BT") else "LR"

    def mid(node_id: str) -> str:
        cleaned = re.sub(r"[^A-Za-z0-9_]", "_", node_id)
        if not cleaned or cleaned[0].isdigit():
            cleaned = "n_" + cleaned
        return cleaned

    def escape(text: str) -> str:
        return text.replace('"', "'").replace("\n", " ")

    lines = [f"flowchart {direction}"]
    for node in doc.nodes:
        label = f"{node_title(node)}<br/>{node.id} · {node.op}".replace('"', "'")
        lines.append(f'    {mid(node.id)}["{label}"]')
    for edge in doc.edges:
        if edge.id in layout.ignored_edge_ids:
            continue
        port_label = f"{edge.from_port}→{edge.to_port}"
        lines.append(f"    {mid(edge.from_node)} -->|{escape(port_label)}| {mid(edge.to_node)}")
    return "\n".join(lines)


def export_json(doc: GraphDocument, *, indent: int = 2) -> str:
    return json.dumps(doc.to_dict(), indent=indent, ensure_ascii=False, sort_keys=True)


def export_all(
    doc: GraphDocument,
    layout: Optional[LayoutResult] = None,
    *,
    rankdir: Optional[str] = None,
    unicode: bool = True,
    color: bool = False,
) -> Dict[str, str]:
    layout = layout or layout_graph(doc, rankdir=rankdir)
    return {
        "unicode": render_ascii(doc, layout, unicode=True, color=color),
        "ascii": render_ascii(doc, layout, unicode=False, color=color),
        "spec": print_spec(doc),
        "json": export_json(doc),
        "mermaid": export_mermaid(doc, layout),
        "layers": export_layers(doc, layout),
        "topology": export_topology(doc, layout),
    }


def render_minimap(
    layout: LayoutResult,
    cols: int = 32,
    rows: int = 8,
    *,
    focus: Optional[str] = None,
) -> List[str]:
    """Small deterministic overview grid; focused node marked with ``@``."""
    cols = max(4, int(cols))
    rows = max(2, int(rows))
    grid = [[" "] * cols for _ in range(rows)]
    for nid, p in layout.positions.items():
        size = layout.node_sizes.get(nid, (1, 1))
        cx = int((p.x + size[0] / 2) / max(1, layout.width) * (cols - 1))
        cy = int((p.y + size[1] / 2) / max(1, layout.height) * (rows - 1))
        cx = max(0, min(cols - 1, cx))
        cy = max(0, min(rows - 1, cy))
        ch = "@" if nid == focus else "#"
        if grid[cy][cx] == " " or nid == focus:
            grid[cy][cx] = ch
    return ["".join(row) for row in grid]


__all__ = [
    "Canvas",
    "style_to_ansi",
    "render_canvas",
    "render_lines",
    "render_ascii",
    "render_unicode",
    "render_text",
    "render_rich",
    "render_minimap",
    "export_layers",
    "export_topology",
    "export_mermaid",
    "export_json",
    "export_all",
]
