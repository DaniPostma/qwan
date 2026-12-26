"""Focus model, modal focus stack and keyboard/spatial focus traversal."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Callable, Iterable, Sequence

from .mouse import Rect

__all__ = [
    "Direction",
    "FocusNode",
    "FocusChange",
    "FocusLayer",
    "FocusManager",
]


class Direction(str, Enum):
    UP = "up"
    DOWN = "down"
    LEFT = "left"
    RIGHT = "right"

    @classmethod
    def coerce(cls, value: "Direction | str") -> "Direction":
        if isinstance(value, cls):
            return value
        text = str(value).strip().lower()
        aliases = {
            "up": cls.UP,
            "north": cls.UP,
            "down": cls.DOWN,
            "south": cls.DOWN,
            "left": cls.LEFT,
            "west": cls.LEFT,
            "right": cls.RIGHT,
            "east": cls.RIGHT,
        }
        try:
            return aliases[text]
        except KeyError as exc:
            raise ValueError(f"unknown focus direction: {value!r}") from exc


@dataclass(frozen=True)
class FocusNode:
    """A focusable participant in a focus layer."""

    id: str
    focusable: bool = True
    disabled: bool = False
    label: str = ""
    group: str | None = None
    rect: Rect | None = None
    metadata: dict = field(default_factory=dict, compare=False, hash=False)

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or not self.id:
            raise ValueError("FocusNode.id must be a non-empty string")
        if self.rect is not None:
            if isinstance(self.rect, tuple):
                object.__setattr__(self, "rect", Rect(*self.rect))
            elif not isinstance(self.rect, Rect):
                raise TypeError("FocusNode.rect must be a Rect or (x, y, w, h) tuple")

    @property
    def can_focus(self) -> bool:
        return self.focusable and not self.disabled


@dataclass(frozen=True)
class FocusChange:
    """Emitted whenever the active focus changes."""

    previous: str | None
    current: str | None
    reason: str
    layer_id: str


@dataclass
class FocusLayer:
    """A stackable focus scope (dialogs/menus are pushed as modal layers)."""

    id: str
    items: list[str] = field(default_factory=list)
    current: str | None = None
    modal: bool = False
    trap: bool = False
    return_focus: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or not self.id:
            raise ValueError("FocusLayer.id must be a non-empty string")
        if list(self.items) != self.items:
            self.items = list(self.items)
        # Preserve order while removing duplicates.
        seen: set[str] = set()
        unique: list[str] = []
        for item in self.items:
            if item not in seen:
                seen.add(item)
                unique.append(item)
        self.items = unique


class FocusManager:
    """Focus stack with wrap/clamp traversal, layers, events and spatial moves."""

    ROOT_LAYER = "root"

    def __init__(
        self,
        nodes: Iterable[FocusNode] = (),
        *,
        wrap: bool = True,
        autofocus: bool = True,
        on_change: Callable[[FocusChange], None] | None = None,
        rect_provider: Callable[[str], Rect | None] | None = None,
    ) -> None:
        self.wrap = bool(wrap)
        self._nodes: dict[str, FocusNode] = {}
        self._layers: list[FocusLayer] = [FocusLayer(id=self.ROOT_LAYER, modal=False, trap=False)]
        self._listeners: list[Callable[[FocusChange], None]] = []
        if on_change is not None:
            self._listeners.append(on_change)
        self._rect_provider = rect_provider
        for node in nodes:
            self._add_node(node, self.ROOT_LAYER, focus_if_first=False)
        if autofocus:
            first = self._first_focusable(self._layers[0])
            self._layers[0].current = first

    # Nodes --------------------------------------------------------------
    def _add_node(self, node: FocusNode, layer_id: str, *, focus_if_first: bool = False) -> None:
        layer = self._require_layer(layer_id)
        if not isinstance(node, FocusNode):
            raise TypeError("expected FocusNode")
        if node.id in self._nodes:
            self._nodes[node.id] = node
        else:
            self._nodes[node.id] = node
        if node.id not in layer.items:
            layer.items.append(node.id)
        if focus_if_first and layer.current is None and node.can_focus:
            layer.current = node.id

    def add(
        self,
        node: FocusNode,
        *,
        layer_id: str | None = None,
        focus: bool = False,
    ) -> FocusNode:
        """Add or update a node in a layer (default: active layer)."""

        layer = layer_id or self.active_layer.id
        old_current = self.current_id
        self._add_node(node, layer, focus_if_first=False)
        if focus and layer is self.active_layer and node.can_focus:
            self._set_current(node.id, "focus")
        elif layer is self.active_layer and old_current is None and node.can_focus:
            self._set_current(node.id, "focus")
        return node

    def add_many(self, nodes: Iterable[FocusNode], *, layer_id: str | None = None) -> None:
        layer = layer_id or self.active_layer.id
        old_current = self.current_id
        first_new: str | None = None
        for node in nodes:
            self._add_node(node, layer)
            if first_new is None and node.can_focus:
                first_new = node.id
        if layer == self.active_layer.id and old_current is None and first_new is not None:
            self._set_current(first_new, "focus")

    def remove(self, node_id: str, *, reason: str = "remove") -> bool:
        if node_id not in self._nodes:
            return False
        active = self.active_layer
        old = self.current_id
        # Remove from all layers and compute fallback for the active layer.
        fallback: str | None = None
        for layer in self._layers:
            if node_id in layer.items:
                index = layer.items.index(node_id)
                layer.items.remove(node_id)
                if layer is active and layer.current == node_id:
                    layer.current = None
                    fallback = self._candidate_from_index(layer, index, step=1)
                    if fallback is None:
                        fallback = self._candidate_from_index(layer, index - 1, step=-1)
            elif layer is active and layer.current == node_id:
                layer.current = None
                fallback = self._first_focusable(layer)
        still_used = any(node_id in layer.items for layer in self._layers)
        if not still_used:
            self._nodes.pop(node_id, None)
        if active.current is None and fallback is not None:
            active.current = fallback
        new = self.current_id
        if old != new:
            self._emit(FocusChange(old, new, reason, active.id))
        return True

    def update(self, node_id: str, **changes) -> FocusNode:
        existing = self._nodes.get(node_id)
        if existing is None:
            raise KeyError(f"unknown focus node: {node_id!r}")
        updated = replace(existing, **changes)
        self._nodes[node_id] = updated
        layer = self.active_layer
        if layer.current == node_id and not updated.can_focus:
            focusable = set(self._focusable_ids(layer))
            replacement: str | None = None
            if node_id in layer.items:
                start = layer.items.index(node_id)
                n = len(layer.items)
                for offset in range(1, n + 1):
                    candidate = layer.items[(start + offset) % n]
                    if candidate in focusable:
                        replacement = candidate
                        break
            if replacement is None and focusable:
                replacement = self._first_focusable(layer)
            self._set_current(replacement, "disabled")
        return updated

    def set_disabled(self, node_id: str, disabled: bool = True) -> FocusNode:
        return self.update(node_id, disabled=bool(disabled))

    def set_focusable(self, node_id: str, focusable: bool = True) -> FocusNode:
        return self.update(node_id, focusable=bool(focusable))

    def set_rect(self, node_id: str, rect: Rect | tuple[int, int, int, int] | None) -> FocusNode:
        return self.update(node_id, rect=rect)

    def get(self, node_id: str) -> FocusNode | None:
        return self._nodes.get(node_id)

    def __contains__(self, node_id: object) -> bool:
        return node_id in self._nodes

    def nodes(self, *, layer_id: str | None = None) -> tuple[FocusNode, ...]:
        if layer_id is None:
            return tuple(self._nodes.values())
        layer = self._require_layer(layer_id)
        return tuple(self._nodes[i] for i in layer.items if i in self._nodes)

    # Layers -------------------------------------------------------------
    @property
    def layers(self) -> tuple[FocusLayer, ...]:
        return tuple(self._layers)

    @property
    def active_layer(self) -> FocusLayer:
        return self._layers[-1]

    def layer(self, layer_id: str) -> FocusLayer | None:
        for layer in self._layers:
            if layer.id == layer_id:
                return layer
        return None

    def _require_layer(self, layer_id: str) -> FocusLayer:
        layer = self.layer(layer_id)
        if layer is None:
            raise KeyError(f"unknown focus layer: {layer_id!r}")
        return layer

    def push_layer(
        self,
        layer_id: str,
        nodes: Iterable[FocusNode] = (),
        *,
        modal: bool = True,
        trap: bool = True,
        focus: str | None = None,
        reason: str = "layer_push",
    ) -> FocusLayer:
        """Push a new active focus layer, remembering the previous focus."""

        if self.layer(layer_id) is not None:
            raise ValueError(f"focus layer already exists: {layer_id!r}")
        saved = self.current_id
        layer = FocusLayer(
            id=layer_id,
            modal=bool(modal),
            trap=bool(trap),
            return_focus=saved,
        )
        self._layers.append(layer)
        first: str | None = None
        for node in nodes:
            self._nodes[node.id] = node
            if node.id not in layer.items:
                layer.items.append(node.id)
            if first is None and node.can_focus:
                first = node.id
        chosen: str | None = None
        if focus is not None:
            node = self._nodes.get(focus)
            if node is not None and node.can_focus and focus in layer.items:
                chosen = focus
        if chosen is None:
            chosen = first
        layer.current = chosen
        if saved != chosen:
            self._emit(FocusChange(saved, chosen, reason, layer.id))
        return layer

    def pop_layer(self, layer_id: str | None = None, *, reason: str = "layer_pop") -> FocusLayer:
        """Pop a layer and restore the previous layer's focus."""

        if len(self._layers) <= 1:
            raise ValueError("cannot pop the root focus layer")
        if layer_id is None:
            index = len(self._layers) - 1
            layer = self._layers[index]
        else:
            layer = self._require_layer(layer_id)
            if layer.id == self.ROOT_LAYER:
                raise ValueError("cannot pop the root focus layer")
            index = self._layers.index(layer)
            if index != len(self._layers) - 1:
                raise ValueError("can only pop the topmost focus layer")
        old = self.current_id
        self._layers.pop(index)
        # Drop nodes only used by the popped layer.
        for node_id in layer.items:
            if not any(node_id in other.items for other in self._layers):
                self._nodes.pop(node_id, None)
        active = self.active_layer
        target: str | None = None
        candidates = [layer.return_focus, active.current]
        focusables = self._focusable_ids(active)
        for candidate in candidates:
            if candidate is not None and candidate in focusables:
                target = candidate
                break
        if target is None and focusables:
            target = focusables[0]
        active.current = target
        if old != target:
            self._emit(FocusChange(old, target, reason, active.id))
        return layer

    # Focus state --------------------------------------------------------
    @property
    def current_id(self) -> str | None:
        return self.active_layer.current

    @property
    def current(self) -> FocusNode | None:
        current_id = self.current_id
        return self._nodes.get(current_id) if current_id is not None else None

    @property
    def current_node(self) -> FocusNode | None:
        return self.current

    def _focusable_ids(self, layer: FocusLayer | None = None) -> list[str]:
        target = layer or self.active_layer
        return [
            node_id
            for node_id in target.items
            if node_id in self._nodes and self._nodes[node_id].can_focus
        ]

    def _first_focusable(self, layer: FocusLayer | None = None) -> str | None:
        ids = self._focusable_ids(layer)
        return ids[0] if ids else None

    def focusables(self, *, layer_id: str | None = None) -> tuple[FocusNode, ...]:
        layer = self._require_layer(layer_id) if layer_id else self.active_layer
        return tuple(self._nodes[i] for i in self._focusable_ids(layer))

    def focus(self, node_id: str, *, reason: str = "focus") -> bool:
        """Focus *node_id* if it is focusable and present in the active layer."""

        node = self._nodes.get(node_id)
        if node is None or not node.can_focus:
            return False
        if node_id not in self.active_layer.items:
            return False
        self._set_current(node_id, reason)
        return True

    def blur(self, *, reason: str = "blur") -> None:
        old = self.current_id
        if old is None:
            return
        self.active_layer.current = None
        self._emit(FocusChange(old, None, reason, self.active_layer.id))

    def _set_current(self, node_id: str | None, reason: str) -> None:
        layer = self.active_layer
        old = layer.current
        if old == node_id:
            return
        layer.current = node_id
        self._emit(FocusChange(old, node_id, reason, layer.id))

    def _candidate_from_index(self, layer: FocusLayer, index: int, *, step: int) -> str | None:
        focusable = set(self._focusable_ids(layer))
        n = len(layer.items)
        if n == 0:
            return None
        # Walk from the supplied index in the requested direction.
        for offset in range(n):
            idx = (index + step * offset) % n
            candidate = layer.items[idx]
            if candidate in focusable:
                return candidate
        return None

    def focus_next(self, *, reason: str = "next", wrap: bool | None = None) -> str | None:
        return self._traverse(1, reason=reason, wrap=wrap)

    def focus_previous(self, *, reason: str = "previous", wrap: bool | None = None) -> str | None:
        return self._traverse(-1, reason=reason, wrap=wrap)

    def focus_prev(self, *, reason: str = "previous", wrap: bool | None = None) -> str | None:
        return self.focus_previous(reason=reason, wrap=wrap)

    def _traverse(self, step: int, *, reason: str, wrap: bool | None = None) -> str | None:
        layer = self.active_layer
        focusable = self._focusable_ids(layer)
        if not focusable:
            if self.current_id is not None:
                self._set_current(None, reason)
            return None
        current = layer.current
        if current not in focusable:
            target = focusable[0] if step > 0 else focusable[-1]
            self._set_current(target, reason)
            return target
        index = focusable.index(current)
        next_index = index + step
        use_wrap = self.wrap if wrap is None else wrap
        if next_index < 0 or next_index >= len(focusable):
            if use_wrap:
                next_index %= len(focusable)
            else:
                clamped = 0 if next_index < 0 else len(focusable) - 1
                if clamped == index:
                    return current
                next_index = clamped
        target = focusable[next_index]
        self._set_current(target, reason)
        return target

    def _focus_next_in_active(self, which: str, *, reason: str) -> str | None:
        if which == "next":
            return self._traverse(1, reason=reason)
        return self._traverse(-1, reason=reason)

    def focus_first(self, *, reason: str = "first") -> str | None:
        focusable = self._focusable_ids()
        target = focusable[0] if focusable else None
        self._set_current(target, reason)
        return target

    def focus_last(self, *, reason: str = "last") -> str | None:
        focusable = self._focusable_ids()
        target = focusable[-1] if focusable else None
        self._set_current(target, reason)
        return target

    def handle_tab(self, *, shift: bool = False) -> str | None:
        """Handle Tab / Shift-Tab traversal."""

        return self.focus_previous() if shift else self.focus_next()

    # Group traversal ----------------------------------------------------
    def focus_next_group(self, *, reason: str = "group_next", wrap: bool | None = None) -> str | None:
        layer = self.active_layer
        focusable = self._focusable_ids(layer)
        if not focusable:
            return None
        groups: list[str | None] = []
        for node_id in focusable:
            group = self._nodes[node_id].group
            if group not in groups:
                groups.append(group)
        if len(groups) <= 1:
            return self._traverse(1, reason=reason, wrap=wrap)
        current = layer.current
        if current is None:
            return self._set_group(groups[0], focusable, reason)
        current_group = self._nodes[current].group
        next_index = (groups.index(current_group) + 1) % len(groups) if groups.index(current_group) + 1 < len(groups) else (0 if (self.wrap if wrap is None else wrap) else len(groups) - 1)
        return self._set_group(groups[next_index], focusable, reason)

    def _set_group(self, group: str | None, focusable: Sequence[str], reason: str) -> str | None:
        for node_id in focusable:
            if self._nodes[node_id].group == group:
                self._set_current(node_id, reason)
                return node_id
        return None

    # Spatial traversal --------------------------------------------------
    def _rect_for(self, node: FocusNode) -> Rect | None:
        if self._rect_provider is not None:
            provided = self._rect_provider(node.id)
            if provided is not None:
                return provided if isinstance(provided, Rect) else Rect(*provided)
        return node.rect

    def focus_direction(self, direction: Direction | str, *, reason: str = "direction") -> str | None:
        """Move focus geometrically in *direction*.

        Falls back to linear next/previous when no rectangles are available or
        no candidate exists in that direction.
        """

        d = Direction.coerce(direction)
        layer = self.active_layer
        current = self.current
        focusable_ids = self._focusable_ids(layer)
        if current is None:
            if d in (Direction.RIGHT, Direction.DOWN):
                return self.focus_next(reason=reason)
            return self.focus_previous(reason=reason)
        current_rect = self._rect_for(current)
        if current_rect is None:
            if d in (Direction.RIGHT, Direction.DOWN):
                return self.focus_next(reason=reason)
            return self.focus_previous(reason=reason)
        cx, cy = current_rect.center
        best: tuple[float, int, str] | None = None
        for index, node_id in enumerate(focusable_ids):
            if node_id == current.id:
                continue
            node = self._nodes[node_id]
            rect = self._rect_for(node)
            if rect is None:
                continue
            nx, ny = rect.center
            dx = nx - cx
            dy = ny - cy
            if d is Direction.RIGHT and dx <= 0:
                continue
            if d is Direction.LEFT and dx >= 0:
                continue
            if d is Direction.DOWN and dy <= 0:
                continue
            if d is Direction.UP and dy >= 0:
                continue
            primary = abs(dx) if d in (Direction.LEFT, Direction.RIGHT) else abs(dy)
            secondary = abs(dy) if d in (Direction.LEFT, Direction.RIGHT) else abs(dx)
            # Prefer alignment in the perpendicular axis before distance.
            score = primary + secondary * 2.0
            candidate = (score, index, node_id)
            if best is None or candidate < best:
                best = candidate
        if best is None:
            return None
        target = best[2]
        self._set_current(target, reason)
        return target

    # Action integration -------------------------------------------------
    def handle_action(self, action: str) -> bool:
        """Apply focus-related keymap actions; returns True if handled."""

        if action in ("focus.next", "nav.next"):
            self.focus_next()
            return True
        if action in ("focus.prev", "focus.previous", "nav.prev"):
            self.focus_previous()
            return True
        if action == "focus.first":
            self.focus_first()
            return True
        if action == "focus.last":
            self.focus_last()
            return True
        direction_map = {
            "focus.up": Direction.UP,
            "focus.down": Direction.DOWN,
            "focus.left": Direction.LEFT,
            "focus.right": Direction.RIGHT,
            "nav.up": Direction.UP,
            "nav.down": Direction.DOWN,
            "nav.left": Direction.LEFT,
            "nav.right": Direction.RIGHT,
        }
        if action in direction_map:
            self.focus_direction(direction_map[action])
            return True
        return False

    # Events -------------------------------------------------------------
    def add_listener(self, callback: Callable[[FocusChange], None]) -> Callable[[], None]:
        """Register a focus change listener; returns an unsubscribe function."""

        self._listeners.append(callback)

        def _unsubscribe() -> None:
            if callback in self._listeners:
                self._listeners.remove(callback)

        return _unsubscribe

    on_change = add_listener

    def _emit(self, change: FocusChange) -> None:
        for listener in tuple(self._listeners):
            listener(change)
