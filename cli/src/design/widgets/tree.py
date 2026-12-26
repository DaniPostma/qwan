"""Tree view: nested data model, Rich renderer and Textual widget."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, Iterator, List, Mapping, Optional, Sequence, Tuple

from rich.console import Console, ConsoleOptions, Group
from rich.text import Text
from textual import events
from textual.message import Message

from .base import AnimatedWidget
from .theme import fit, glyph, spinner_spec, text_width, token, truncate


@dataclass
class TreeItem:
    """A node in a tree view."""

    label: str
    id: Optional[str] = None
    children: List["TreeItem"] = field(default_factory=list)
    icon: Optional[str] = None
    expanded: bool = True
    selectable: bool = True
    disabled: bool = False
    badge: Optional[str] = None
    data: Any = None

    def add(self, child: Any) -> "TreeItem":
        """Append a child (coerced from str/mapping/TreeItem) and return it."""
        item = coerce_tree_item(child)
        self.children.append(item)
        return item

    def walk(self) -> Iterator["TreeItem"]:
        """Depth-first iterate this node and all descendants."""
        yield self
        for child in self.children:
            yield from child.walk()

    def __rich_repr__(self):
        yield "label", self.label
        yield "children", len(self.children), 0


def coerce_tree_item(value: Any) -> TreeItem:
    """Coerce strings/mappings/TreeItem into a :class:`TreeItem`."""
    if isinstance(value, TreeItem):
        return value
    if isinstance(value, str):
        return TreeItem(label=value)
    if isinstance(value, Mapping):
        data = dict(value)
        children = data.pop("children", [])
        item = TreeItem(**{k: v for k, v in data.items() if k != "children"})
        item.children = [coerce_tree_item(child) for child in children]
        return item
    if isinstance(value, (tuple, list)) and value:
        label = str(value[0])
        children = value[1] if len(value) > 1 else []
        return TreeItem(label=label, children=[coerce_tree_item(c) for c in children])
    raise TypeError(f"Unsupported tree item: {value!r}")


def normalize_roots(roots: Optional[Iterable[Any]]) -> List[TreeItem]:
    if roots is None:
        return []
    if isinstance(roots, TreeItem):
        return [roots]
    if isinstance(roots, (str, Mapping)):
        return [coerce_tree_item(roots)]
    return [coerce_tree_item(root) for root in roots]


@dataclass(frozen=True)
class TreeRow:
    """Flattened visible row snapshot produced by :class:`TreeModel`."""

    path: Tuple[int, ...]
    item: TreeItem
    depth: int
    is_last: bool
    has_children: bool
    expanded: bool


class TreeModel:
    """Headless tree state: expansion, filter, cursor and selection."""

    def __init__(
        self,
        roots: Optional[Iterable[Any]] = None,
        *,
        filter_text: str = "",
        selected_path: Optional[Tuple[int, ...]] = None,
    ) -> None:
        self._roots: List[TreeItem] = normalize_roots(roots)
        self.filter_text: str = filter_text or ""
        self.selected_path: Optional[Tuple[int, ...]] = selected_path
        self.cursor_index: int = 0
        self._rows: List[TreeRow] = []
        self.rebuild()

    # -- tree structure ----------------------------------------------------
    @property
    def roots(self) -> List[TreeItem]:
        return self._roots

    def set_roots(self, roots: Optional[Iterable[Any]], *, keep_state: bool = False) -> None:
        self._roots = normalize_roots(roots)
        if not keep_state:
            self.cursor_index = 0
            self.selected_path = None
        self.rebuild()

    def node_at(self, path: Tuple[int, ...]) -> Optional[TreeItem]:
        if not path:
            return None
        nodes = self._roots
        node: Optional[TreeItem] = None
        for index in path:
            if index < 0 or index >= len(nodes):
                return None
            node = nodes[index]
            nodes = node.children
        return node

    def parent_path(self, path: Tuple[int, ...]) -> Optional[Tuple[int, ...]]:
        if len(path) <= 1:
            return None
        return path[:-1]

    def _subtree_matches(self, item: TreeItem, query: str) -> bool:
        if not query:
            return True
        haystack = " ".join(
            part
            for part in (str(item.label), str(item.badge or ""), str(item.id or ""))
            if part
        ).casefold()
        if query in haystack:
            return True
        return any(self._subtree_matches(child, query) for child in item.children)

    def _flatten(self, nodes: List[TreeItem], prefix: Tuple[int, ...], depth: int, query: str, out: List[TreeRow]) -> None:
        for index, item in enumerate(nodes):
            path = prefix + (index,)
            is_last = index == len(nodes) - 1
            has_children = bool(item.children)
            if query:
                if not self._subtree_matches(item, query):
                    continue
                # Filtered view auto-expands matching branches so matches show.
                expanded = has_children
                out.append(
                    TreeRow(
                        path=path,
                        item=item,
                        depth=depth,
                        is_last=is_last,
                        has_children=has_children,
                        expanded=expanded,
                    )
                )
                if has_children:
                    self._flatten(item.children, path, depth + 1, query, out)
            else:
                expanded = has_children and bool(item.expanded)
                out.append(
                    TreeRow(
                        path=path,
                        item=item,
                        depth=depth,
                        is_last=is_last,
                        has_children=has_children,
                        expanded=expanded,
                    )
                )
                if expanded:
                    self._flatten(item.children, path, depth + 1, query, out)

    def rebuild(self, *, preferred_path: Optional[Tuple[int, ...]] = None) -> None:
        query = self.filter_text.strip().casefold()
        rows: List[TreeRow] = []
        self._flatten(self._roots, (), 0, query, rows)
        self._rows = rows
        if not rows:
            self.cursor_index = -1
            return
        if preferred_path is not None:
            for i, row in enumerate(rows):
                if row.path == preferred_path:
                    self.cursor_index = i
                    return
        # Prefer first selectable/enabled row; otherwise clamp.
        first_enabled = next(
            (i for i, row in enumerate(rows) if not row.item.disabled),
            0,
        )
        if self.cursor_index < 0 or self.cursor_index >= len(rows):
            self.cursor_index = first_enabled
        elif rows[self.cursor_index].item.disabled:
            self.cursor_index = first_enabled

    # -- queries -----------------------------------------------------------
    @property
    def rows(self) -> List[TreeRow]:
        return self._rows

    @property
    def visible_count(self) -> int:
        return len(self._rows)

    def cursor_row(self) -> Optional[TreeRow]:
        if 0 <= self.cursor_index < len(self._rows):
            return self._rows[self.cursor_index]
        return None

    def selected_item(self) -> Optional[TreeItem]:
        if self.selected_path is None:
            return None
        return self.node_at(self.selected_path)

    def is_selected(self, path: Tuple[int, ...]) -> bool:
        return self.selected_path == path

    # -- mutations ---------------------------------------------------------
    def set_filter(self, text: str) -> None:
        self.filter_text = "" if text is None else str(text)
        current = self.cursor_row()
        self.rebuild(preferred_path=current.path if current is not None else None)

    def set_cursor_index(self, index: int, *, allow_disabled: bool = False) -> bool:
        if not self._rows:
            self.cursor_index = -1
            return False
        index = max(0, min(len(self._rows) - 1, int(index)))
        if not allow_disabled and self._rows[index].item.disabled:
            return False
        changed = index != self.cursor_index
        self.cursor_index = index
        return changed

    def move_cursor(self, delta: int) -> bool:
        if not self._rows:
            self.cursor_index = -1
            return False
        step = 1 if delta > 0 else -1
        remaining = abs(int(delta))
        index = self.cursor_index
        if index < 0:
            index = 0 if step > 0 else len(self._rows) - 1
        else:
            index += step
            remaining -= 1
        while remaining > 0:
            candidate = index + step
            if candidate < 0 or candidate >= len(self._rows):
                break
            index = candidate
            if not self._rows[index].item.disabled:
                remaining -= 1
        if index < 0 or index >= len(self._rows):
            return False
        # Skip disabled candidates at the destination.
        if self._rows[index].item.disabled:
            probe = index + step
            while 0 <= probe < len(self._rows) and self._rows[probe].item.disabled:
                probe += step
            if 0 <= probe < len(self._rows):
                index = probe
            else:
                return False
        changed = index != self.cursor_index
        self.cursor_index = index
        return changed

    def move_to_edge(self, *, end: bool) -> bool:
        if not self._rows:
            return False
        indices = range(len(self._rows) - 1, -1, -1) if end else range(len(self._rows))
        for i in indices:
            if not self._rows[i].item.disabled:
                changed = i != self.cursor_index
                self.cursor_index = i
                return changed
        return False

    def toggle(self, path: Optional[Tuple[int, ...]] = None) -> Optional[bool]:
        if path is None:
            row = self.cursor_row()
            if row is None:
                return None
            path = row.path
        item = self.node_at(path)
        if item is None or not item.children:
            return None
        item.expanded = not item.expanded
        self.rebuild(preferred_path=path)
        return item.expanded

    def expand(self, path: Tuple[int, ...]) -> None:
        item = self.node_at(path)
        if item is not None and item.children and not item.expanded:
            item.expanded = True
            self.rebuild(preferred_path=path)

    def collapse(self, path: Tuple[int, ...]) -> None:
        item = self.node_at(path)
        if item is not None and item.children and item.expanded:
            item.expanded = False
            self.rebuild(preferred_path=path)

    def expand_all(self) -> None:
        for root in self._roots:
            for item in root.walk():
                if item.children:
                    item.expanded = True
        current = self.cursor_row()
        self.rebuild(preferred_path=current.path if current is not None else None)

    def collapse_all(self) -> None:
        for root in self._roots:
            for item in root.walk():
                if item.children:
                    item.expanded = False
        self.rebuild(preferred_path=())

    def select_path(self, path: Optional[Tuple[int, ...]]) -> None:
        item = self.node_at(path) if path is not None else None
        if item is not None and (item.disabled or not item.selectable):
            return
        self.selected_path = path

    def activate_cursor(self) -> Tuple[Optional[str], Optional[TreeRow], Optional[bool]]:
        """Toggle a branch or select a leaf at the cursor.

        Returns ``(action, row, expanded_state)`` where action is ``"toggle"``,
        ``"select"`` or ``None``.
        """
        row = self.cursor_row()
        if row is None or row.item.disabled or not row.item.selectable:
            return None, row, None
        if row.has_children:
            new_state = self.toggle(row.path)
            return "toggle", row, new_state
        self.selected_path = row.path
        return "select", row, None

    def path_for_item(self, target: TreeItem) -> Optional[Tuple[int, ...]]:
        def search(nodes: List[TreeItem], prefix: Tuple[int, ...]) -> Optional[Tuple[int, ...]]:
            for i, node in enumerate(nodes):
                path = prefix + (i,)
                if node is target:
                    return path
                found = search(node.children, path)
                if found is not None:
                    return found
            return None

        return search(self._roots, ())


def render_tree_lines(
    model: TreeModel,
    width: int,
    *,
    selected_path: Optional[Tuple[int, ...]] = None,
    cursor_index: Optional[int] = None,
    show_filter_footer: bool = True,
    loading: bool = False,
    empty: bool = False,
    loading_text: str = "Loading…",
    empty_text: str = "No items",
    loading_frame: Optional[str] = None,
    disabled: bool = False,
) -> List[Text]:
    """Render a :class:`TreeModel` into styled Rich lines."""
    width = max(1, int(width))
    if selected_path is None:
        selected_path = model.selected_path
    if cursor_index is None:
        cursor_index = model.cursor_index
    lines: List[Text] = []
    rows = model.rows

    if loading:
        frame = loading_frame if loading_frame is not None else glyph("running")
        line = Text(f"{frame} {loading_text}".strip(), style=token("muted") if disabled else token("primary"))
        line.truncate(width, overflow="ellipsis")
        return [line]
    if empty or not rows:
        if not rows and model.filter_text and not empty:
            message = f"No nodes match filter {model.filter_text!r}"
        else:
            message = empty_text
        line = Text(message, style=token("muted"))
        line.truncate(width, overflow="ellipsis")
        return [line]

    for index, row in enumerate(rows):
        item = row.item
        cursor = index == cursor_index
        selected = selected_path is not None and row.path == selected_path
        row_disabled = disabled or item.disabled
        base_style = token("muted") if row_disabled else token("text")
        if selected and not row_disabled:
            base_style = f"{token('text')} on {token('selection')}"
        if cursor and not row_disabled:
            base_style = f"bold {base_style}"
        if row_disabled:
            base_style = f"{base_style} dim"

        indent = "  " * max(0, row.depth)
        if row.has_children:
            expander = glyph("triangle_down") if row.expanded else glyph("triangle_right")
        else:
            expander = " "
        expander_style = token("muted") if row_disabled else (token("primary") if row.has_children else token("muted"))
        if cursor and not row_disabled:
            expander_style = f"bold {token('primary')}"
        line = Text()
        line.append(indent, style=base_style)
        line.append(expander, style=expander_style)
        line.append(" ", style=base_style)

        icon = item.icon
        if icon:
            line.append(f"{icon} ", style=token("info") if not row_disabled else token("muted"))
        label_style = base_style
        line.append(str(item.label), style=label_style)
        if item.badge is not None:
            badge_style = token("muted") if row_disabled else token("info")
            if selected and not row_disabled:
                badge_style = f"{token('info')} on {token('selection')}"
            line.append(f"  {item.badge}", style=badge_style)
        if text_width(line.plain) < width:
            line.append(" " * (width - text_width(line.plain)), style=base_style)
        else:
            line.truncate(width, overflow="ellipsis")
        lines.append(line)

    if show_filter_footer and model.filter_text:
        footer = Text(
            truncate(f"Filter: {model.filter_text}  ·  {len(rows)} shown", width),
            style=token("muted"),
        )
        lines.append(footer)
    return lines


class _TreeBody:
    def __init__(self, tree: "Tree") -> None:
        self.tree = tree

    def __rich_console__(self, console: Console, options: ConsoleOptions):
        tree = self.tree
        lines = render_tree_lines(
            tree.model,
            options.max_width,
            selected_path=tree.selected_path,
            cursor_index=tree.cursor_index,
            show_filter_footer=tree.show_filter_footer,
            loading=tree.loading,
            empty=tree.empty,
            loading_text=tree.loading_text,
            empty_text=tree.empty_text,
            loading_frame=tree.loading_frame,
            disabled=tree.disabled,
        )
        yield Group(*lines)


class Tree:
    """Pure Rich tree renderable."""

    def __init__(
        self,
        roots: Optional[Iterable[Any]] = None,
        *,
        model: Optional[TreeModel] = None,
        filter_text: str = "",
        selected_path: Optional[Tuple[int, ...]] = None,
        cursor_index: Optional[int] = None,
        show_filter_footer: bool = True,
        loading: bool = False,
        empty: bool = False,
        loading_text: str = "Loading…",
        empty_text: str = "No items",
        loading_frame: Optional[str] = None,
        disabled: bool = False,
    ) -> None:
        self.model = model if model is not None else TreeModel(roots, filter_text=filter_text, selected_path=selected_path)
        if model is not None:
            if filter_text:
                self.model.set_filter(filter_text)
            if selected_path is not None:
                self.model.selected_path = selected_path
        if cursor_index is not None:
            self.model.set_cursor_index(cursor_index, allow_disabled=True)
        self.selected_path = selected_path if selected_path is not None else self.model.selected_path
        self.cursor_index = cursor_index if cursor_index is not None else self.model.cursor_index
        self.show_filter_footer = show_filter_footer
        self.loading = loading
        self.empty = empty
        self.loading_text = loading_text
        self.empty_text = empty_text
        self.loading_frame = loading_frame
        self.disabled = disabled

    def __rich_console__(self, console: Console, options: ConsoleOptions):
        yield _TreeBody(self)

    def __rich_repr__(self):
        yield "roots", len(self.model.roots)
        yield "visible", self.model.visible_count


class TreeWidget(AnimatedWidget):
    """Interactive Textual tree with keyboard, mouse and filter support."""

    can_focus = True
    filterable: bool = True

    DEFAULT_CSS = """
    TreeWidget {
        width: 100%;
        height: auto;
        color: $text;
        background: transparent;
    }
    TreeWidget:focus {
        background: transparent;
    }
    """

    class NodeSelected(Message):
        def __init__(self, tree: "TreeWidget", node: TreeItem, path: Tuple[int, ...]) -> None:
            super().__init__()
            self.tree = tree
            self.node = node
            self.path = path

        @property
        def control(self) -> "TreeWidget":
            return self.tree

    class NodeActivated(Message):
        def __init__(self, tree: "TreeWidget", node: TreeItem, path: Tuple[int, ...]) -> None:
            super().__init__()
            self.tree = tree
            self.node = node
            self.path = path

        @property
        def control(self) -> "TreeWidget":
            return self.tree

    class NodeToggled(Message):
        def __init__(self, tree: "TreeWidget", node: TreeItem, path: Tuple[int, ...], expanded: bool) -> None:
            super().__init__()
            self.tree = tree
            self.node = node
            self.path = path
            self.expanded = expanded

        @property
        def control(self) -> "TreeWidget":
            return self.tree

    class FilterChanged(Message):
        def __init__(self, tree: "TreeWidget", filter_text: str, visible_count: int) -> None:
            super().__init__()
            self.tree = tree
            self.filter_text = filter_text
            self.visible_count = visible_count

        @property
        def control(self) -> "TreeWidget":
            return self.tree

    def __init__(
        self,
        roots: Optional[Iterable[Any]] = None,
        *,
        filter_text: str = "",
        filterable: bool = True,
        selected_path: Optional[Tuple[int, ...]] = None,
        show_filter_footer: bool = True,
        loading: bool = False,
        empty: bool = False,
        loading_text: str = "Loading…",
        empty_text: str = "No items",
        name: Optional[str] = None,
        id: Optional[str] = None,
        classes: Optional[str] = None,
        disabled: bool = False,
    ) -> None:
        super().__init__(
            loading=loading,
            empty=empty,
            loading_text=loading_text,
            empty_text=empty_text,
            name=name,
            id=id,
            classes=classes,
            disabled=disabled,
        )
        self.model = TreeModel(roots, filter_text=filter_text, selected_path=selected_path)
        self.filterable = bool(filterable) and bool(type(self).filterable)
        self.show_filter_footer = show_filter_footer
        self._spinner_frames = spinner_spec("braille")[0] or (glyph("running"),)
        self._frame_index = 0

    # -- animation ---------------------------------------------------------
    def _should_animate(self) -> bool:
        return bool(self.loading)

    def _animation_tick(self) -> None:
        self._frame_index = (self._frame_index + 1) % max(1, len(self._spinner_frames))

    def _current_frame(self) -> str:
        return self._spinner_frames[self._frame_index % len(self._spinner_frames)]

    # -- data API ----------------------------------------------------------
    @property
    def roots(self) -> List[TreeItem]:
        return self.model.roots

    @property
    def selected_path(self) -> Optional[Tuple[int, ...]]:
        return self.model.selected_path

    @property
    def selected_node(self) -> Optional[TreeItem]:
        return self.model.selected_item()

    @property
    def filter_text(self) -> str:
        return self.model.filter_text

    @filter_text.setter
    def filter_text(self, text: str) -> None:
        self.set_filter(text)

    @property
    def cursor_row(self) -> Optional[TreeRow]:
        return self.model.cursor_row()

    def set_roots(self, roots: Optional[Iterable[Any]], *, keep_state: bool = False) -> None:
        self.model.set_roots(roots, keep_state=keep_state)
        self.refresh(layout=True)

    def set_filter(self, text: str) -> None:
        new = "" if text is None else str(text)
        if new == self.model.filter_text:
            return
        self.model.set_filter(new)
        self.refresh(layout=True)
        self.post_message(self.FilterChanged(self, self.model.filter_text, self.model.visible_count))

    def clear_filter(self) -> None:
        self.set_filter("")

    def expand_all(self) -> None:
        self.model.expand_all()
        self.refresh(layout=True)

    def collapse_all(self) -> None:
        self.model.collapse_all()
        self.refresh(layout=True)

    def toggle_path(self, path: Tuple[int, ...]) -> None:
        node = self.model.node_at(path)
        state = self.model.toggle(path)
        if state is not None and node is not None:
            self.refresh(layout=True)
            self.post_message(self.NodeToggled(self, node, path, state))

    def select_path(self, path: Optional[Tuple[int, ...]]) -> None:
        self.model.select_path(path)
        self.refresh()

    def find_path(self, node: TreeItem) -> Optional[Tuple[int, ...]]:
        return self.model.path_for_item(node)

    # -- geometry / events -------------------------------------------------
    @staticmethod
    def _row_prefix_width(row: TreeRow) -> int:
        return row.depth * 2 + 2

    def on_click(self, event: events.Click) -> None:
        if self.disabled or self.loading or self.empty:
            return
        rows = self.model.rows
        y = int(event.y)
        if y < 0 or y >= len(rows):
            return
        self.focus()
        row = rows[y]
        if row.item.disabled:
            self.model.set_cursor_index(y, allow_disabled=True)
            self.refresh()
            event.stop()
            return
        self.model.set_cursor_index(y, allow_disabled=True)
        expand_start = row.depth * 2
        expand_end = expand_start + 2
        x = int(event.x)
        if row.has_children and (expand_start <= x < expand_end or event.chain >= 2):
            state = self.model.toggle(row.path)
            if state is not None:
                self.post_message(self.NodeToggled(self, row.item, row.path, state))
            if event.chain >= 2 and not row.has_children:
                self.post_message(self.NodeActivated(self, row.item, row.path))
        elif not row.has_children:
            if row.item.selectable:
                self.model.select_path(row.path)
                self.post_message(self.NodeSelected(self, row.item, row.path))
            if event.chain >= 2:
                self.post_message(self.NodeActivated(self, row.item, row.path))
        else:
            # Single click on a branch label selects it when selectable.
            if row.item.selectable:
                self.model.select_path(row.path)
                self.post_message(self.NodeSelected(self, row.item, row.path))
        self.refresh()
        event.stop()

    def _activate_cursor(self) -> None:
        row = self.model.cursor_row()
        if row is None or row.item.disabled:
            return
        action, row, state = self.model.activate_cursor()
        if action is None or row is None:
            return
        if action == "toggle" and state is not None:
            self.post_message(self.NodeToggled(self, row.item, row.path, state))
        elif action == "select":
            self.post_message(self.NodeSelected(self, row.item, row.path))
        self.post_message(self.NodeActivated(self, row.item, row.path))
        self.refresh(layout=True)

    def on_key(self, event: events.Key) -> None:
        if self.disabled:
            return
        key = event.key
        if key in ("up", "down", "home", "end", "pageup", "pagedown"):
            if self.loading or self.empty or not self.model.rows:
                event.stop()
                event.prevent_default()
                return
            if key == "up":
                self.model.move_cursor(-1)
            elif key == "down":
                self.model.move_cursor(1)
            elif key == "home":
                self.model.move_to_edge(end=False)
            elif key == "end":
                self.model.move_to_edge(end=True)
            elif key == "pageup":
                self.model.move_cursor(-max(1, int(self.size.height or 10) - 2))
            else:
                self.model.move_cursor(max(1, int(self.size.height or 10) - 2))
            self.refresh()
            event.stop()
            event.prevent_default()
            return
        if key == "right":
            row = self.model.cursor_row()
            if row is not None and row.has_children and not row.expanded:
                self.toggle_path(row.path)
            elif row is not None and row.has_children and row.expanded:
                self.model.move_cursor(1)
                self.refresh()
            event.stop()
            event.prevent_default()
            return
        if key == "left":
            row = self.model.cursor_row()
            if row is not None:
                if row.has_children and row.expanded:
                    self.toggle_path(row.path)
                else:
                    parent = self.model.parent_path(row.path)
                    if parent is not None:
                        self.model.rebuild(preferred_path=parent)
                        self.refresh()
            event.stop()
            event.prevent_default()
            return
        if key == "enter":
            self._activate_cursor()
            event.stop()
            event.prevent_default()
            return
        if key == "space" and not self.filterable:
            self._activate_cursor()
            event.stop()
            event.prevent_default()
            return
        if key in ("backspace", "delete"):
            if self.filterable and self.model.filter_text:
                self.set_filter(self.model.filter_text[:-1])
                event.stop()
                event.prevent_default()
            return
        if key == "escape":
            if self.filterable and self.model.filter_text:
                self.clear_filter()
                event.stop()
                event.prevent_default()
            return
        if self.filterable and event.is_printable and event.character is not None:
            char = event.character
            if char in ("\n", "\r", "\t"):
                return
            self.set_filter(self.model.filter_text + char)
            event.stop()
            event.prevent_default()

    # -- render ------------------------------------------------------------
    def renderable(self) -> Tree:
        return Tree(
            model=self.model,
            selected_path=self.model.selected_path,
            cursor_index=self.model.cursor_index,
            show_filter_footer=self.show_filter_footer,
            loading=bool(self.loading),
            empty=bool(self.empty),
            loading_text=self.loading_text,
            empty_text=self.empty_text,
            loading_frame=self._current_frame() if self.loading else None,
            disabled=bool(self.disabled),
        )


__all__ = [
    "TreeItem",
    "TreeRow",
    "TreeModel",
    "Tree",
    "TreeWidget",
    "coerce_tree_item",
    "normalize_roots",
    "render_tree_lines",
]
