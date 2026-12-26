"""EmptyState: responsive presentation for empty collections and searches.

Wide layouts centre an icon, title, explanatory message and optional action
buttons; narrow terminals switch to a left-aligned stacked layout.  Actions
are keyboard selectable (arrows/Tab, Enter/Space) and mouse clickable.  The
widget defaults to the ``empty`` semantic state, while still honouring every
other base state (disabled, focus, loading, error, etc.) and all theme/ASCII/
plain fallbacks.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from ._state_support import (
    StateAction,
    _focus_highlight,
    build_actions,
    first_enabled,
    invoke_callback,
    normalize_actions,
    render_action_rows,
    wrap_state_text,
)
from .base import Line, Widget
from .theme import display_width


class EmptyState(Widget):
    """Friendly empty-state panel with optional actions."""

    widget_name = "EmptyState"
    focusable = True

    def __init__(
        self,
        title: str = "Nothing here",
        message: Any = "",
        *,
        description: Optional[str] = None,
        icon: str = "",
        show_icon: bool = True,
        actions: Any = None,
        action_label: str = "",
        on_action: Optional[Callable[..., Any]] = None,
        secondary_label: str = "",
        on_secondary: Optional[Callable[..., Any]] = None,
        label: str = "",
        width: Optional[int] = None,
        max_width: int = 56,
        compact_below: int = 28,
        align: str = "center",
        selected: int = 0,
        **kwargs: Any,
    ) -> None:
        kwargs.setdefault("empty", True)
        super().__init__(**kwargs)
        self.title = str(title)
        self.message = str(description if description is not None and not message else message)
        self.icon = str(icon or "")
        self.show_icon = bool(show_icon)
        self.label = str(label)
        if self.label and self._accessible_label is None:
            self._accessible_label = self.label
        self.width = int(width) if width is not None else None
        self.max_width = max(8, int(max_width))
        self.compact_below = max(1, int(compact_below))
        self.align = str(align or "center").lower()
        self.selected = max(0, int(selected))
        self.hover_action: Optional[int] = None
        self.on_action = on_action
        self.actions: List[StateAction] = build_actions(
            actions,
            action_label=action_label,
            on_action=None,
            secondary_label=secondary_label,
            on_secondary=on_secondary,
        )
        self._action_spans: Dict[int, List[Tuple[int, int, int]]] = {}
        self._clamp_selected()

    # -- data API ----------------------------------------------------------
    def set_actions(self, actions: Any, *, selected: Optional[int] = None) -> "EmptyState":
        self.actions = normalize_actions(actions)
        if selected is not None:
            self.selected = int(selected)
        self.hover_action = None
        self._clamp_selected()
        self.refresh()
        return self

    def set_message(self, message: Any, *, title: Optional[str] = None) -> "EmptyState":
        self.message = str(message if message is not None else "")
        if title is not None:
            self.title = str(title)
        self.refresh()
        return self

    def set_data(self, value: Any) -> None:
        if isinstance(value, Mapping):
            if "title" in value:
                self.title = str(value.get("title") or "")
            if "message" in value or "description" in value or "text" in value:
                self.message = str(value.get("message", value.get("description", value.get("text", ""))) or "")
            if "icon" in value:
                self.icon = str(value.get("icon") or "")
            if "actions" in value:
                self.actions = normalize_actions(value.get("actions"))
                self._clamp_selected()
            elif "action_label" in value:
                self.actions = build_actions(action_label=str(value.get("action_label") or ""))
                self._clamp_selected()
            if "selected" in value:
                self.selected = max(0, int(value.get("selected") or 0))
                self._clamp_selected()
            self.refresh()
            return
        if isinstance(value, (list, tuple)):
            self.set_actions(value)
            return
        self.set_message(value)

    # -- selection / actions ----------------------------------------------
    def _clamp_selected(self) -> None:
        if not self.actions:
            self.selected = 0
            return
        self.selected = max(0, min(int(self.selected), len(self.actions) - 1))
        if self.actions[self.selected].disabled:
            self.selected = first_enabled(self.actions, self.selected, 1)

    def _move(self, step: int) -> bool:
        if not self.actions:
            return False
        target = first_enabled(self.actions, self.selected + step, step)
        changed = target != self.selected
        self.selected = target
        self.hover_action = None
        if changed:
            self._emit_change(self.actions[target], target)
        self.refresh()
        return True

    def activate_action(self, index: Optional[int] = None) -> bool:
        if not self.actions or self.disabled:
            return False
        target = self.selected if index is None else int(index)
        if target < 0 or target >= len(self.actions):
            return False
        action = self.actions[target]
        if action.disabled:
            return False
        self.selected = target
        invoke_callback(action.on_action, action, target, self)
        if action.on_action is not self.on_action:
            invoke_callback(self.on_action, action, target, self)
        self._emit_change(action, target)
        self._emit_submit(action, target)
        self.refresh()
        return True

    # -- styling / layout --------------------------------------------------
    def _icon_text(self) -> str:
        if self.icon:
            return self.icon
        return self.resolver.glyph("empty", "o")

    def _icon_style(self) -> str:
        state = self.state
        if state == "disabled":
            return self.style("text_subtle", dim=True)
        if state in {"focus", "active"}:
            return self.style("focus" if state == "focus" else "accent", bold=True)
        if state == "error":
            return self.style("error", bold=True)
        if state == "loading":
            return self.style("info", bold=True)
        return self.style("accent" if self.show_icon and self.icon else "text_muted")

    def _title_style(self) -> str:
        state = self.state
        if state == "disabled":
            return self.style("text_subtle", dim=True)
        if _focus_highlight(self):
            return self.style("focus", bold=True)
        if state == "active":
            return self.style("accent", bold=True)
        if state == "error":
            return self.style("error", bold=True)
        return self.style("text", bold=True)

    def _message_style(self) -> str:
        if self.state == "disabled":
            return self.style("text_subtle", dim=True)
        if self.state == "error":
            return self.style("error")
        return self.style("text_muted")

    def _render(self, width: int) -> List[Line]:
        outer = min(self.width, width) if self.width is not None else width
        outer = max(1, int(outer))
        self._action_spans = {}
        if self.state == "loading":
            return self.loading_lines(width)
        if self.state == "error":
            return self.error_lines(width)

        compact = outer < self.compact_below
        centered = self.align == "center" and not compact
        if centered:
            content_width = max(1, min(outer, self.max_width))
            margin = max(0, (outer - content_width) // 2)
        else:
            margin = 1 if outer >= 3 else 0
            content_width = max(1, outer - margin)

        lines: List[Line] = []

        def add_text(text: str, style: str, *, wrap: bool = False) -> None:
            if wrap:
                pieces = wrap_state_text(self, text, content_width, style)
            else:
                pieces = [Line(self.resolver.truncate(text, content_width), style)]
            for piece in pieces:
                if centered:
                    pad = max(0, (content_width - piece.width) // 2)
                    row = Line(" " * (margin + pad))
                    for chunk, chunk_style in piece.parts:
                        row.add(chunk, chunk_style)
                else:
                    row = Line(" " * margin)
                    for chunk, chunk_style in piece.parts:
                        row.add(chunk, chunk_style)
                lines.append(row.truncate(outer))

        if self.show_icon:
            add_text(self._icon_text(), self._icon_style())

        title_text = self.title
        if _focus_highlight(self) and title_text:
            title_text = self.resolver.glyph("focus", ">") + " " + title_text
        if title_text:
            add_text(title_text, self._title_style(), wrap=True)
        if self.message:
            add_text(self.message, self._message_style(), wrap=True)

        if self.actions:
            action_lines = render_action_rows(
                self,
                self.actions,
                selected=self.selected,
                hovered=self.hover_action,
                content_width=content_width,
                align="center" if centered else "left",
            )
            for line, spans in action_lines:
                row = Line(" " * margin)
                for chunk, style in line.parts:
                    row.add(chunk, style)
                row_index = len(lines)
                lines.append(row.truncate(outer))
                self._action_spans[row_index] = [
                    (index, margin + start, margin + end) for index, start, end in spans
                ]

        if not lines:
            style = self._message_style()
            add_text("(empty)", style)
        return lines

    # -- interaction -------------------------------------------------------
    def _action_at(self, row: int, col: int) -> Optional[int]:
        for index, start, end in self._action_spans.get(row, []):
            if start <= col < end:
                return index
        return None

    def _handle_key(self, key: str) -> bool:
        if not self.actions:
            return super()._handle_key(key)
        if key in {"left", "up", "shift+tab", "backtab"}:
            return self._move(-1)
        if key in {"right", "down", "tab"}:
            return self._move(1)
        if key == "home":
            target = first_enabled(self.actions, 0, 1)
            changed = target != self.selected
            self.selected = target
            self.refresh()
            return changed or bool(self.actions)
        if key == "end":
            target = first_enabled(self.actions, len(self.actions) - 1, -1)
            changed = target != self.selected
            self.selected = target
            self.refresh()
            return changed or bool(self.actions)
        if key in {"enter", "space"}:
            return self.activate_action(self.selected)
        return super()._handle_key(key)

    def _default_activate(self) -> bool:
        return self.activate_action(self.selected)

    def _handle_click(self, row: int, col: int) -> bool:
        index = self._action_at(row, col)
        if index is None:
            return False
        if self.actions[index].disabled:
            return False
        return self.activate_action(index)

    def _handle_hover(self, row: int, col: int) -> bool:
        index = self._action_at(row, col)
        if index != self.hover_action:
            self.hover_action = index
            return True
        return False

    # -- accessibility -----------------------------------------------------
    def aria(self) -> dict:
        info = super().aria()
        info["role"] = "status"
        info["title"] = self.title
        info["message"] = self.message
        info["actions"] = [action.label for action in self.actions]
        if self.actions:
            action = self.actions[self.selected]
            info["selected_index"] = self.selected
            info["valuetext"] = action.label
            info["selected_disabled"] = action.disabled
        return info

    def describe(self) -> str:
        label = self.title or self.label or self.accessible_label
        parts = [f"{label}: {self.state}"]
        if self.message:
            text = self.message.replace("\n", " ")
            if len(text) > 80:
                text = text[:77] + "..."
            parts.append(text)
        if self.actions:
            action = self.actions[self.selected]
            parts.append(f"action {self.selected + 1} of {len(self.actions)}: {action.label}")
            if action.disabled:
                parts.append("disabled")
        return ", ".join(parts)


EmptyStateWidget = EmptyState

__all__ = ["EmptyState", "EmptyStateWidget", "StateAction"]
