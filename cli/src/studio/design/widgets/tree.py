"""Tree: expandable hierarchy with keyboard, mouse, guides and live data."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, List, Mapping, Optional, Sequence, Tuple

from .base import Line, Widget
from .theme import display_width


@dataclass
class TreeNode:
    """One node in a :class:`Tree`."""

    label: str
    children: List["TreeNode"] = field(default_factory=list)
    expanded: bool = False
    id: Optional[str] = None
    meta: str = ""
    badge: str = ""
    badge_tone: str = "neutral"
    disabled: bool = False
    icon: str = ""
    data: Any = None

    @property
    def has_children(self) -> bool:
        return bool(self.children)


def coerce_tree_node(value: Any) -> TreeNode:
    if isinstance(value, TreeNode):
        return value
    if isinstance(value, str):
        return TreeNode(label=value)
    if isinstance(value, Mapping):
        children = [coerce_tree_node(child) for child in value.get("children", []) or []]
        return TreeNode(
            label=str(value.get("label", value.get("title", value.get("name", "")))),
            children=children,
            expanded=bool(value.get("expanded", False)),
            id=str(value["id"]) if value.get("id") is not None else None,
            meta=str(value.get("meta", value.get("caption", "")) or ""),
            badge=str(value.get("badge", "") or ""),
            badge_tone=str(value.get("badge_tone", value.get("tone", "neutral"))),
            disabled=bool(value.get("disabled", False)),
            icon=str(value.get("icon", "") or ""),
            data=value.get("data"),
        )
    if isinstance(value, (tuple, list)) and value:
        label = str(value[0])
        children = [coerce_tree_node(child) for child in (value[1] if len(value) > 1 and isinstance(value[1], (list, tuple)) else [])]
        return TreeNode(label=label, children=children)
    label = getattr(value, "label", getattr(value, "name", str(value)))
    raw_children = getattr(value, "children", []) or []
    return TreeNode(
        label=str(label),
        children=[coerce_tree_node(child) for child in raw_children],
        expanded=bool(getattr(value, "expanded", False)),
        id=getattr(value, "id", None),
        meta=str(getattr(value, "meta", "") or ""),
        badge=str(getattr(value, "badge", "") or ""),
        badge_tone=str(getattr(value, "badge_tone", "neutral")),
        disabled=bool(getattr(value, "disabled", False)),
        icon=str(getattr(value, "icon", "") or ""),
        data=getattr(value, "data", value),
    )


@dataclass
class _FlatNode:
    node: TreeNode
    depth: int
    path: Tuple[int, ...]
    is_last: bool
    ancestor_last: Tuple[bool, ...]


def flatten_tree(roots: Sequence[TreeNode]) -> List[_FlatNode]:
    result: List[_FlatNode] = []

    def visit(node: TreeNode, depth: int, path: Tuple[int, ...], is_last: bool, ancestor_last: Tuple[bool, ...]) -> None:
        result.append(_FlatNode(node=node, depth=depth, path=path, is_last=is_last, ancestor_last=ancestor_last))
        if node.expanded and node.children:
            for index, child in enumerate(node.children):
                visit(child, depth + 1, path + (index,), index == len(node.children) - 1, ancestor_last + (is_last,))

    for index, root in enumerate(roots):
        visit(root, 0, (index,), index == len(roots) - 1, ())
    return result


class Tree(Widget):
    """Hierarchical tree widget.

    Supports expand/collapse, parent navigation, type-independent node data,
    mouse marker toggling, selection callbacks, badges/meta, disabled nodes,
    scrolling with ``max_rows``, and live root updates through ``set_data``.
    """

    widget_name = "Tree"
    focusable = True

    def __init__(
        self,
        roots: Optional[Iterable[Any]] = None,
        *,
        selected_path: Optional[Tuple[int, ...]] = None,
        max_rows: Optional[int] = None,
        show_guides: bool = True,
        indent: int = 2,
        on_select: Optional[Callable[..., Any]] = None,
        on_activate: Optional[Callable[..., Any]] = None,
        on_toggle: Optional[Callable[..., Any]] = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(on_submit=on_activate, **kwargs)
        self.roots: List[TreeNode] = [coerce_tree_node(root) for root in (roots or [])]
        self.selected_path: Optional[Tuple[int, ...]] = tuple(selected_path) if selected_path else None
        self.max_rows = max_rows
        self.show_guides = bool(show_guides)
        self.indent = max(1, int(indent))
        self.on_select = on_select
        self.on_activate = on_activate
        self.on_toggle = on_toggle
        self.hover_path: Optional[Tuple[int, ...]] = None
        self.scroll_offset = 0
        self._flat: List[_FlatNode] = []
        self._row_paths: List[Tuple[int, ...]] = []
        self._marker_cols: List[int] = []
        self._ensure_selection()

    # -- data API ----------------------------------------------------------
    def set_roots(self, roots: Iterable[Any]) -> "Tree":
        self.roots = [coerce_tree_node(root) for root in roots]
        self._ensure_selection()
        self.scroll_offset = 0
        self.refresh()
        return self

    def set_data(self, value: Any) -> None:
        if isinstance(value, Mapping) and "roots" in value:
            value = value["roots"]
        if isinstance(value, (TreeNode, str, Mapping)) or not isinstance(value, (list, tuple)):
            value = [value]
        self.set_roots(value)

    def set_expanded(self, path: Tuple[int, ...], expanded: bool) -> "Tree":
        node = self.node_at(path)
        if node is None or not node.has_children:
            return self
        node.expanded = bool(expanded)
        self._ensure_selection()
        self.refresh()
        return self

    def toggle(self, path: Optional[Tuple[int, ...]] = None) -> bool:
        target = path if path is not None else self.selected_path
        if target is None:
            return False
        node = self.node_at(target)
        if node is None or not node.has_children:
            return False
        node.expanded = not node.expanded
        self._ensure_selection()
        if self.on_toggle is not None:
            try:
                self.on_toggle(node, target)
            except TypeError:
                try:
                    self.on_toggle(node)
                except TypeError:
                    self.on_toggle()
        self.refresh()
        return True

    def node_at(self, path: Optional[Tuple[int, ...]]) -> Optional[TreeNode]:
        if path is None:
            return None
        node: Optional[TreeNode] = None
        children = self.roots
        for index in path:
            if index < 0 or index >= len(children):
                return None
            node = children[index]
            children = node.children
        return node

    def _ensure_selection(self) -> None:
        self._flat = flatten_tree(self.roots)
        if not self._flat:
            self.selected_path = None
            return
        paths = [item.path for item in self._flat]
        if self.selected_path not in paths:
            self.selected_path = paths[0]
        self._clamp_scroll()

    def _selected_index(self) -> int:
        if self.selected_path is None:
            return -1
        for index, item in enumerate(self._flat):
            if item.path == self.selected_path:
                return index
        return -1

    def _clamp_scroll(self) -> None:
        if self.max_rows is None or self.max_rows <= 0:
            self.scroll_offset = 0
            return
        idx = self._selected_index()
        if idx < 0:
            self.scroll_offset = 0
            return
        if idx < self.scroll_offset:
            self.scroll_offset = idx
        elif idx >= self.scroll_offset + self.max_rows:
            self.scroll_offset = idx - self.max_rows + 1
        self.scroll_offset = max(0, min(self.scroll_offset, max(0, len(self._flat) - self.max_rows)))

    # -- rendering helpers -------------------------------------------------
    def _guide_prefix(self, item: _FlatNode) -> Tuple[str, str, int]:
        """Return (ancestor_guides, connector, marker_offset)."""
        if not self.show_guides or item.depth == 0:
            return "", "", 0
        parts = []
        for is_last in item.ancestor_last:
            parts.append("   " if is_last else (self.resolver.glyph("vertical", "|") + "  "))
        connector = self.resolver.glyph("last_branch", "\\-") if item.is_last else self.resolver.glyph("branch", "|-")
        guides = "".join(parts)
        marker_col = display_width(guides) + display_width(connector)
        return guides, connector, marker_col

    def _node_style(self, item: _FlatNode, selected: bool, hovered: bool) -> str:
        if item.node.disabled:
            return self.style("text_subtle", dim=True)
        if selected:
            bg = "selection" if self.state == "focus" else "accent_soft"
            return self.style("text", bg=bg, bold=self.state == "focus")
        if hovered or item.path == self.hover_path:
            return self.style("text", bg="hover")
        return self.style("text")

    def _render_row(self, item: _FlatNode, selected: bool) -> Tuple[Line, int]:
        guides, connector, _ = self._guide_prefix(item)
        prefix_parts: List[Tuple[str, str]] = []
        if guides:
            prefix_parts.append((guides, self.style("text_subtle")))
        if connector:
            prefix_parts.append((connector + " ", self.style("border")))
        if item.node.icon:
            prefix_parts.append((item.node.icon + " ", self.style("text_muted")))
        marker_offset = sum(display_width(text) for text, _ in prefix_parts)
        if item.node.has_children:
            expand_glyph = self.resolver.glyph("expand", "v") if item.node.expanded else self.resolver.glyph("collapse", ">")
        else:
            expand_glyph = self.resolver.glyph("bullet", "-") if item.path == self.selected_path else " "
        prefix_parts.append((expand_glyph + " ", self.style("accent") if item.node.has_children else self.style("text_subtle")))
        marker_offset = sum(display_width(text) for text, _ in prefix_parts)

        style = self._node_style(item, selected, item.path == self.hover_path)
        line = Line()
        selection_marker = self.resolver.glyph("selected", ">") if selected else " "
        line.add(f"{selection_marker} ", self.style("accent", bold=True) if selected else style)
        for text, span_style in prefix_parts:
            line.add(text, style if span_style == style else span_style)
        line.add(item.node.label, self.style("text", bold=True) if selected and not item.node.disabled else style)
        if item.node.badge:
            line.add(f" [{item.node.badge}]", self.style("text_muted", bold=True))
        if item.node.meta:
            line.add("  " + item.node.meta, self.style("text_muted"))
        return line, marker_offset + 2  # account for leading selection marker cell

    def _render(self, width: int) -> List[Line]:
        self._ensure_selection()
        if self.state in {"loading", "error"}:
            return self.loading_lines(width) if self.state == "loading" else self.error_lines(width)
        if not self._flat:
            return self.empty_lines(width)
        start = self.scroll_offset if (self.max_rows and len(self._flat) > self.max_rows) else 0
        end = len(self._flat) if not self.max_rows or self.max_rows <= 0 else min(len(self._flat), start + self.max_rows)
        visible = self._flat[start:end]
        lines: List[Line] = []
        self._row_paths = []
        self._marker_cols = []
        for item in visible:
            is_selected = item.path == self.selected_path
            line, marker_col = self._render_row(item, is_selected)
            lines.append(line)
            self._row_paths.append(item.path)
            self._marker_cols.append(marker_col)
        if self.max_rows is not None and len(self._flat) > self.max_rows:
            footer = Line()
            footer.add(f"{start + 1}-{end} of {len(self._flat)}", self.style("text_muted"))
            if self.state == "focus":
                footer.add("  " + self.resolver.glyph("arrow_up", "^") + self.resolver.glyph("arrow_down", "v") + " move  " + self.resolver.glyph("arrow_left", "<") + self.resolver.glyph("arrow_right", ">") + " fold", self.style("text_subtle"))
            lines.append(footer)
        return lines

    # -- interaction -------------------------------------------------------
    def _visible_enabled_index(self, start: int, step: int) -> int:
        index = start
        n = len(self._flat)
        while 0 <= index < n:
            node = self._flat[index].node
            if not node.disabled:
                return index
            index += step
        return max(0, min(n - 1, start))

    def _move_to(self, index: int) -> bool:
        if not self._flat:
            return False
        index = max(0, min(index, len(self._flat) - 1))
        index = self._visible_enabled_index(index, 1 if index >= self._selected_index() else -1)
        new_path = self._flat[index].path
        changed = new_path != self.selected_path
        self.selected_path = new_path
        self._clamp_scroll()
        if changed:
            node = self._flat[index].node
            if self.on_select is not None:
                try:
                    self.on_select(node, new_path)
                except TypeError:
                    try:
                        self.on_select(node)
                    except TypeError:
                        self.on_select()
        self.refresh()
        return changed

    def _handle_key(self, key: str) -> bool:
        self._ensure_selection()
        if not self._flat:
            return False
        idx = self._selected_index()
        if idx < 0:
            return False
        item = self._flat[idx]
        node = item.node
        if key in {"down", "j"}:
            return self._move_to(idx + 1)
        if key in {"up", "k"}:
            return self._move_to(idx - 1)
        if key == "home":
            return self._move_to(0)
        if key == "end":
            return self._move_to(len(self._flat) - 1)
        if key == "pageup":
            return self._move_to(max(0, idx - max(1, self.max_rows or 10)))
        if key == "pagedown":
            return self._move_to(min(len(self._flat) - 1, idx + max(1, self.max_rows or 10)))
        if key == "right":
            if node.has_children and not node.expanded:
                self.toggle(item.path)
                return True
            if node.has_children and node.expanded and idx + 1 < len(self._flat):
                return self._move_to(idx + 1)
            return False
        if key == "left":
            if node.has_children and node.expanded:
                self.toggle(item.path)
                return True
            if len(item.path) > 1:
                parent_path = item.path[:-1]
                return self._move_to_parent(parent_path)
            return False
        if key == "space":
            if node.has_children:
                self.toggle(item.path)
                return True
            return self._activate(node, item.path)
        if key in {"enter"}:
            if node.has_children:
                self.toggle(item.path)
            return self._activate(node, item.path)
        return super()._handle_key(key)

    def _move_to_parent(self, parent_path: Tuple[int, ...]) -> bool:
        for index, item in enumerate(self._flat):
            if item.path == parent_path:
                return self._move_to(index)
        return False

    def _activate(self, node: TreeNode, path: Tuple[int, ...]) -> bool:
        if node.disabled:
            return False
        activated = False
        if self.on_activate is not None:
            try:
                self.on_activate(node, path)
            except TypeError:
                try:
                    self.on_activate(node)
                except TypeError:
                    self.on_activate()
            activated = True
        self._emit_submit(node, path)
        return activated or node.has_children

    def _handle_click(self, row: int, col: int) -> bool:
        if row < 0 or row >= len(self._row_paths):
            return False
        path = self._row_paths[row]
        node = self.node_at(path)
        if node is None or node.disabled:
            return False
        was_selected = path == self.selected_path
        self.selected_path = path
        self._clamp_scroll()
        changed = not was_selected
        if changed:
            if self.on_select is not None:
                try:
                    self.on_select(node, path)
                except TypeError:
                    try:
                        self.on_select(node)
                    except TypeError:
                        self.on_select()
            self.refresh()
        marker_col = self._marker_cols[row] if row < len(self._marker_cols) else -1
        if node.has_children and (col <= marker_col + 1):
            self.toggle(path)
            return True
        if node.has_children and was_selected:
            self.toggle(path)
            return True
        if not node.has_children:
            self._activate(node, path)
        return True

    def _handle_hover(self, row: int, col: int) -> bool:
        if 0 <= row < len(self._row_paths):
            self.hover_path = self._row_paths[row]
        else:
            self.hover_path = None
        return True

    def selected_node(self) -> Optional[TreeNode]:
        self._ensure_selection()
        return self.node_at(self.selected_path)

    def describe(self) -> str:
        node = self.selected_node()
        if node is None:
            return f"{self.accessible_label}: {self.state}, empty tree"
        idx = self._selected_index()
        summary = f"{node.label}"
        if node.has_children:
            summary += ", expanded" if node.expanded else ", collapsed"
        if node.badge:
            summary += f", badge {node.badge}"
        return f"{self.accessible_label}: {self.state}, {summary}, {idx + 1} of {len(self._flat)}"


TreeWidget = Tree

__all__ = ["Tree", "TreeNode", "TreeWidget", "coerce_tree_node", "flatten_tree"]
