"""ErrorState: responsive error presentation with details and retry.

An error icon, title, message, optional code/details block and action buttons
(most commonly Retry) are laid out centred when wide and stacked on narrow
terminals.  The widget defaults to the ``error`` semantic state.  ``on_retry``
wires a retry callback while arbitrary extra actions use the same selectable
keyboard/mouse button model as the other state widgets.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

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
from .base import Line, Widget, lines_from_text
from .theme import display_width


class ErrorState(Widget):
    """Error panel with message, details, code and retry/other actions."""

    widget_name = "ErrorState"
    focusable = True

    def __init__(
        self,
        message: Any = "",
        *,
        error: Any = None,
        title: str = "Something went wrong",
        details: Any = "",
        code: Any = "",
        icon: str = "",
        show_icon: bool = True,
        actions: Any = None,
        action_label: str = "",
        on_action: Optional[Callable[..., Any]] = None,
        retry_label: str = "Retry",
        on_retry: Optional[Callable[..., Any]] = None,
        show_retry: Optional[bool] = None,
        secondary_label: str = "",
        on_secondary: Optional[Callable[..., Any]] = None,
        label: str = "",
        width: Optional[int] = None,
        max_width: int = 60,
        compact_below: int = 28,
        align: str = "center",
        selected: int = 0,
        **kwargs: Any,
    ) -> None:
        error_text = ""
        if isinstance(error, Exception):
            error_text = str(error) or error.__class__.__name__
        elif error is not None and error is not True and error is not False:
            error_text = str(error)
        effective_message = str(message) if message not in (None, "") else error_text
        kwargs.setdefault("error", True)
        super().__init__(**kwargs)
        self.title = str(title)
        self.message = str(effective_message if effective_message is not None else "")
        self.details = details
        self.code = str(code or "")
        self.icon = str(icon or "")
        self.show_icon = bool(show_icon)
        self.label = str(label)
        if self.label and self._accessible_label is None:
            self._accessible_label = self.label
        self.width = int(width) if width is not None else None
        self.max_width = max(8, int(max_width))
        self.compact_below = max(1, int(compact_below))
        self.align = str(align or "center").lower()
        self.retry_label = str(retry_label or "Retry")
        self.on_retry = on_retry
        self.on_action = on_action
        self.selected = max(0, int(selected))
        self.hover_action: Optional[int] = None
        self._action_spans: Dict[int, List[Tuple[int, int, int]]] = {}

        base_actions = normalize_actions(actions)
        should_retry = bool(on_retry is not None) if show_retry is None else bool(show_retry)
        if should_retry and self.retry_label:
            if all(action.label != self.retry_label for action in base_actions):
                base_actions.insert(
                    0,
                    StateAction(
                        label=self.retry_label,
                        value="retry",
                        tone="accent",
                        on_action=on_retry,
                        data=self.retry_label,
                    ),
                )
        self.actions: List[StateAction] = build_actions(
            base_actions,
            action_label=action_label,
            on_action=None,
            secondary_label=secondary_label,
            on_secondary=on_secondary,
        )
        self._clamp_selected()

    # -- data API ----------------------------------------------------------
    def set_message(self, message: Any, *, title: Optional[str] = None, details: Optional[Any] = None, code: Optional[Any] = None) -> "ErrorState":
        self.message = str(message if message is not None else "")
        if title is not None:
            self.title = str(title)
        if details is not None:
            self.details = details
        if code is not None:
            self.code = str(code or "")
        self.refresh()
        return self

    def set_details(self, details: Any) -> "ErrorState":
        self.details = details
        self.refresh()
        return self

    def set_error(self, error: Any = True, text: Optional[str] = None) -> None:
        if text is not None:
            self.message = str(text)
        elif isinstance(error, str) and error:
            self.message = error
        super().set_error(error, text)

    def set_actions(self, actions: Any, *, selected: Optional[int] = None) -> "ErrorState":
        self.actions = normalize_actions(actions)
        if selected is not None:
            self.selected = int(selected)
        self.hover_action = None
        self._clamp_selected()
        self.refresh()
        return self

    def set_data(self, value: Any) -> None:
        if isinstance(value, Mapping):
            if "title" in value:
                self.title = str(value.get("title") or "")
            if "message" in value or "text" in value:
                self.message = str(value.get("message", value.get("text", "")) or "")
            elif "error" in value and value.get("error") not in (None, True, False):
                self.message = str(value.get("error"))
            if "details" in value:
                self.details = value.get("details")
            if "code" in value:
                self.code = str(value.get("code") or "")
            if "actions" in value:
                self.actions = normalize_actions(value.get("actions"))
                self._clamp_selected()
            elif "retry_label" in value:
                self.retry_label = str(value.get("retry_label") or "Retry")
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
        is_retry = action.value == "retry" or action.label == self.retry_label
        if action.on_action is not None:
            invoke_callback(action.on_action, action, target, self)
        elif is_retry and self.on_retry is not None:
            invoke_callback(self.on_retry, action, target, self)
        if self.on_action is not None and action.on_action is not self.on_action:
            invoke_callback(self.on_action, action, target, self)
        self._emit_change(action, target)
        self._emit_submit(action, target)
        self.refresh()
        return True

    def retry(self) -> bool:
        """Activate the retry action if one is present."""
        for index, action in enumerate(self.actions):
            if action.value == "retry" or action.label == self.retry_label:
                return self.activate_action(index)
        if self.disabled:
            return False
        invoke_callback(self.on_retry, None, -1, self)
        self.refresh()
        return self.on_retry is not None

    # -- styling / rendering ----------------------------------------------
    def _icon_text(self) -> str:
        if self.icon:
            return self.icon
        return self.resolver.glyph("error", "x")

    def _icon_style(self) -> str:
        state = self.state
        if state == "disabled":
            return self.style("text_subtle", dim=True)
        if state == "focus":
            return self.style("focus", bg="selection", bold=True)
        if state == "active":
            return self.style("accent", bg="accent_soft", bold=True, reverse=True)
        if state == "loading":
            return self.style("info", bold=True)
        return self.style("error", bold=True)

    def _title_style(self) -> str:
        state = self.state
        if state == "disabled":
            return self.style("text_subtle", dim=True)
        if _focus_highlight(self):
            return self.style("focus", bold=True)
        if state == "active":
            return self.style("accent", bold=True)
        if state == "loading":
            return self.style("info", bold=True)
        return self.style("error", bold=True)

    def _message_style(self) -> str:
        if self.state == "disabled":
            return self.style("text_subtle", dim=True)
        if self.state == "loading":
            return self.style("info")
        return self.style("text")

    def _details_style(self) -> str:
        if self.state == "disabled":
            return self.style("text_subtle", dim=True)
        return self.style("text_subtle")

    def _render(self, width: int) -> List[Line]:
        outer = min(self.width, width) if self.width is not None else width
        outer = max(1, int(outer))
        self._action_spans = {}
        if self.state == "loading":
            return self.loading_lines(width)
        if self.state == "empty":
            return self.empty_lines(width)

        compact = outer < self.compact_below
        centered = self.align == "center" and not compact
        if centered:
            content_width = max(1, min(outer, self.max_width))
            margin = max(0, (outer - content_width) // 2)
        else:
            margin = 1 if outer >= 3 else 0
            content_width = max(1, outer - margin)

        lines: List[Line] = []

        def add_line(line: Line, *, center: bool = True) -> None:
            row = Line(" " * margin)
            if centered and center and line.width < content_width:
                row.add(" " * ((content_width - line.width) // 2))
            for chunk, style in line.parts:
                row.add(chunk, style)
            lines.append(row.truncate(outer))

        def add_text(text: Any, style: str, *, wrap: bool = False, center: bool = True) -> None:
            if wrap:
                pieces = wrap_state_text(self, text, content_width, style)
            else:
                pieces = [Line(self.resolver.truncate(str(text), content_width), style)]
            for piece in pieces:
                add_line(piece, center=center)

        if self.show_icon:
            add_text(self._icon_text(), self._icon_style())

        title_text = self.title
        if _focus_highlight(self) and title_text:
            title_text = self.resolver.glyph("focus", ">") + " " + title_text
        if title_text:
            add_text(title_text, self._title_style(), wrap=True)
        if self.message:
            add_text(self.message, self._message_style(), wrap=True)
        if self.code:
            add_text(f"code: {self.code}", self._details_style(), wrap=True)

        if self.details not in (None, ""):
            details_style = self._details_style()
            if isinstance(self.details, str):
                add_text(self.details, details_style, wrap=True)
            else:
                rendered = lines_from_text(self.details, width=content_width)
                ellipsis = self.resolver.glyph("ellipsis", "...")
                for line in rendered:
                    pieces: List[Line] = []
                    if line.width > content_width:
                        pieces = line.wrap(content_width, ellipsis=ellipsis)
                    else:
                        pieces = [line]
                    for piece in pieces:
                        styled = Line()
                        for chunk, style in piece.parts:
                            styled.add(chunk, style if style else details_style)
                        if self.state == "disabled":
                            dimmed = Line()
                            for chunk, _style in styled.parts:
                                dimmed.add(chunk, self.style("text_subtle", dim=True))
                            styled = dimmed
                        add_line(styled)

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
            add_text(self.title or "Error", self._title_style())
        return lines

    # -- interaction -------------------------------------------------------
    def _action_at(self, row: int, col: int) -> Optional[int]:
        for index, start, end in self._action_spans.get(row, []):
            if start <= col < end:
                return index
        return None

    def _handle_key(self, key: str) -> bool:
        if key == "r":
            retry_index = None
            for index, action in enumerate(self.actions):
                if action.value == "retry" or action.label == self.retry_label:
                    retry_index = index
                    break
            if retry_index is not None:
                return self.activate_action(retry_index)
            if self.on_retry is not None:
                return self.retry()
        if not self.actions:
            return super()._handle_key(key)
        if key in {"left", "up", "shift+tab", "backtab"}:
            return self._move(-1)
        if key in {"right", "down", "tab"}:
            return self._move(1)
        if key == "home":
            self.selected = first_enabled(self.actions, 0, 1)
            self.refresh()
            return True
        if key == "end":
            self.selected = first_enabled(self.actions, len(self.actions) - 1, -1)
            self.refresh()
            return True
        if key in {"enter", "space"}:
            return self.activate_action(self.selected)
        return super()._handle_key(key)

    def _default_activate(self) -> bool:
        return self.activate_action(self.selected)

    def _handle_click(self, row: int, col: int) -> bool:
        index = self._action_at(row, col)
        if index is None or self.actions[index].disabled:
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
        info["role"] = "alert"
        info["title"] = self.title
        info["message"] = self.message
        info["details"] = str(self.details) if not isinstance(self.details, str) else self.details
        if self.code:
            info["code"] = self.code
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
        if self.code:
            parts.append(f"code {self.code}")
        if self.details not in (None, ""):
            text = str(self.details).replace("\n", " ")
            if len(text) > 60:
                text = text[:57] + "..."
            parts.append(f"details: {text}")
        if self.actions:
            action = self.actions[self.selected]
            parts.append(f"action {self.selected + 1} of {len(self.actions)}: {action.label}")
            if action.disabled:
                parts.append("disabled")
        return ", ".join(parts)


ErrorStateWidget = ErrorState

__all__ = ["ErrorState", "ErrorStateWidget"]
