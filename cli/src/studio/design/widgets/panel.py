"""Panel: framed section with eyebrow, caption, actions and footer hints."""

from __future__ import annotations

from typing import Any, Callable, List, Optional, Sequence, Tuple

from .base import Line
from .box import Box
from .theme import display_width


class Panel(Box):
    """A titled content region with optional actions and contextual metadata.

    Panel follows the QWAN visual grammar: one rounded frame, title inset in
    the top border, eyebrow/caption as quiet typographic hierarchy inside, and
    text actions ``[ Label ]`` aligned right on their own row.  Actions are
    focusable with Left/Right and activatable with Enter/Space or click.
    """

    widget_name = "Panel"
    focusable = True

    def __init__(
        self,
        content: Any = "",
        *,
        title: str = "",
        eyebrow: str = "",
        caption: str = "",
        actions: Optional[Sequence[Any]] = None,
        action_index: int = 0,
        footer: str = "",
        tone: str = "default",
        padding: Any = 1,
        border: str = "rounded",
        **kwargs: Any,
    ) -> None:
        super().__init__(
            content,
            title=title,
            footer=footer,
            tone=tone,
            padding=padding,
            border=border,
            **kwargs,
        )
        self.eyebrow = str(eyebrow)
        self.caption = str(caption)
        self.actions: List[Tuple[str, Optional[Callable[..., Any]]]] = self._normalize_actions(actions)
        self.action_index = min(max(0, int(action_index)), max(0, len(self.actions) - 1))
        self._action_body_index: Optional[int] = None
        self._action_spans: List[Tuple[int, int]] = []

    @staticmethod
    def _normalize_actions(actions: Optional[Sequence[Any]]) -> List[Tuple[str, Optional[Callable[..., Any]]]]:
        result: List[Tuple[str, Optional[Callable[..., Any]]]] = []
        if not actions:
            return result
        for action in actions:
            if isinstance(action, str):
                result.append((action, None))
            elif isinstance(action, dict):
                result.append((str(action.get("label", action.get("title", ""))), action.get("callback") or action.get("on_click")))
            elif isinstance(action, (tuple, list)) and action:
                label = str(action[0])
                callback = action[1] if len(action) > 1 and callable(action[1]) else None
                result.append((label, callback))
            else:
                label = getattr(action, "label", None) or getattr(action, "title", None) or str(action)
                callback = getattr(action, "callback", None) or getattr(action, "on_click", None)
                result.append((str(label), callback if callable(callback) else None))
        return result

    def set_actions(self, actions: Sequence[Any]) -> "Panel":
        self.actions = self._normalize_actions(actions)
        self.action_index = min(self.action_index, max(0, len(self.actions) - 1))
        self.refresh()
        return self

    def _action_chip(self, label: str, selected: bool) -> Line:
        bracket_open, bracket_close = "[", "]"
        text = f"{bracket_open} {label} {bracket_close}"
        chip = Line()
        if selected:
            if self.focused:
                chip.add(text, self.style("accent", bg="accent_soft", bold=True))
            else:
                chip.add(text, self.style("text", bold=True))
        else:
            chip.add(text, self.style("text_muted"))
        return chip

    def _action_lines(self, inner_width: int) -> List[Line]:
        if not self.actions:
            self._action_spans = []
            return []
        marker_style = self.style("accent", bold=True)
        line = Line()
        spans: List[Tuple[int, int]] = []
        used = 0
        for index, (label, _callback) in enumerate(self.actions):
            selected = index == self.action_index
            chip = self._action_chip(label, selected)
            marker = ""
            if selected:
                marker = self.resolver.glyph("selected", ">") if self.focused else " "
            chunk = (marker + " " if selected else "") + chip.plain
            chunk_w = display_width(chunk)
            gap = 2 if index else 0
            if used + gap + chunk_w > inner_width and index > 0:
                # Overflow collapses into a compact count hint.
                remaining = len(self.actions) - index
                hint = f"{self.resolver.glyph('ellipsis', '...')} +{remaining}"
                if used + 1 + display_width(hint) <= inner_width:
                    line.add(" " + hint, self.style("text_muted"))
                break
            if gap:
                line.add(" " * gap)
                used += gap
            start = used
            if selected:
                if marker:
                    line.add(marker, marker_style)
                    used += display_width(marker)
                else:
                    line.add(" ")
                    used += 1
                line.add(" ", "")
                used += 1
            chip_line = chip.pad(display_width(chip.plain))
            line.parts.extend(chip_line.parts)
            used += display_width(chip.plain)
            spans.append((start, used))
        self._action_spans = spans
        return [Line().pad(0), line] if False else [line]

    def _body_lines(self, inner_width: int) -> List[Line]:
        lines: List[Line] = []
        header_rows = 0
        if self.eyebrow:
            lines.append(Line(self.resolver.truncate(self.eyebrow.upper(), inner_width), self.style("text_muted", bold=True)))
            header_rows += 1
        if self.caption:
            lines.append(Line(self.resolver.truncate(self.caption, inner_width), self.style("text_muted")))
            header_rows += 1
        if self.title and (self.eyebrow or self.caption):
            pass
        if lines and self._resolve_content(inner_width):
            lines.append(Line())
            header_rows += 1
        body = self._resolve_content(inner_width)
        lines.extend(body)
        if self.actions:
            lines.append(Line())
            action_lines = self._action_lines(inner_width)
            self._action_body_index = len(lines)
            lines.extend(action_lines)
        else:
            self._action_body_index = None
        return lines

    def _handle_key(self, key: str) -> bool:
        if self.actions:
            if key == "left":
                self.action_index = (self.action_index - 1) % len(self.actions)
                return True
            if key == "right":
                self.action_index = (self.action_index + 1) % len(self.actions)
                return True
            if key in {"enter", "space"}:
                self._activate_action(self.action_index)
                return True
        return super()._handle_key(key)

    def _activate_action(self, index: int) -> bool:
        if not self.actions or index < 0 or index >= len(self.actions):
            return False
        _label, callback = self.actions[index]
        if callback is not None:
            try:
                callback(self)
            except TypeError:
                try:
                    callback()
                except TypeError:
                    callback(_label)
            return True
        if self.on_activate is not None:
            try:
                self.on_activate(self, _label)
            except TypeError:
                try:
                    self.on_activate(self)
                except TypeError:
                    self.on_activate()
            return True
        return True

    def _default_activate(self) -> bool:
        if self.actions:
            self._activate_action(self.action_index)
            return True
        return super()._default_activate()

    def _handle_click(self, row: int, col: int) -> bool:
        if self.actions and self._action_body_index is not None:
            top_pad = self._normalize_vertical_top()
            body_row = row - 1 - top_pad
            if body_row == self._action_body_index:
                for index, (start, end) in enumerate(self._action_spans):
                    if start <= col - 1 <= end:
                        self.action_index = index
                        self._activate_action(index)
                        return True
        return super()._handle_click(row, col)

    def _normalize_vertical_top(self) -> int:
        from .box import _normalize_padding

        return _normalize_padding(self.padding)[0]

    def describe(self) -> str:
        base = super().describe()
        if self.actions:
            label = self.actions[self.action_index][0]
            return f"{base}, action {self.action_index + 1} of {len(self.actions)}: {label}"
        return base


PanelWidget = Panel

__all__ = ["Panel", "PanelWidget"]
