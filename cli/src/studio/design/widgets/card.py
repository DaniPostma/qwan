"""Card: compact selectable summary tile for studio dashboards."""

from __future__ import annotations

from typing import Any, Callable, List, Optional

from .base import Line
from .box import Box
from .theme import display_width, wrap_text


class Card(Box):
    """A compact card with title, meta, badge and an optional primary action.

    Cards are intentionally lighter than panels: the title is the anchor, the
    badge is a short textual status (never colour-only), and metadata is
    truncated with an ellipsis.  When ``selected`` is true the frame receives a
    selected marker and accent border.  Widths below 28 cells switch to a
    compact one-column layout without decorative chrome.
    """

    widget_name = "Card"
    focusable = True

    def __init__(
        self,
        title: str = "",
        body: Any = "",
        *,
        meta: str = "",
        badge: str = "",
        badge_tone: str = "neutral",
        action: str = "",
        selected: bool = False,
        compact: bool = False,
        on_action: Optional[Callable[..., Any]] = None,
        on_select: Optional[Callable[..., Any]] = None,
        **kwargs: Any,
    ) -> None:
        kwargs.setdefault("title", title)
        kwargs.setdefault("padding", 1)
        kwargs.setdefault("border", "rounded")
        super().__init__(body, **kwargs)
        self.card_title = str(title)
        self.body = body
        self.meta = str(meta)
        self.badge = str(badge)
        self.badge_tone = str(badge_tone).lower()
        self.action = str(action)
        self.selected = bool(selected)
        self.compact = bool(compact)
        self.on_action = on_action
        self.on_select = on_select
        self._action_row: Optional[int] = None

    # -- state styling -----------------------------------------------------
    def _border_token(self) -> str:
        if self.selected and self.state in {"default", "hover", "focus", "active"}:
            return "border_accent" if self.state != "focus" else "focus"
        return super()._border_token()

    def _top_border(self, outer: int, chars: dict, style: str) -> Line:
        if not self.selected:
            return super()._top_border(outer, chars, style)
        original = self.title
        marker = self.resolver.glyph("selected", ">")
        if self.state == "focus":
            marker = self.resolver.glyph("focus", ">")
        try:
            self.title = f"{marker} {original}".strip()
            return super()._top_border(outer, chars, style)
        finally:
            self.title = original

    def _badge_style(self) -> str:
        tone = self.badge_tone
        if tone in {"danger", "error"}:
            return self.style("error", bold=True)
        if tone == "success":
            return self.style("success", bold=True)
        if tone == "warning":
            return self.style("warning", bold=True)
        if tone == "info":
            return self.style("info", bold=True)
        if tone == "accent":
            return self.style("accent", bold=True)
        return self.style("text_muted", bold=True)

    def _body_lines(self, inner_width: int) -> List[Line]:
        lines: List[Line] = []
        compact = self.compact or inner_width < 28
        if self.meta or self.badge:
            header = Line()
            if self.meta:
                meta_width = inner_width
                if self.badge:
                    badge_text = f"[ {self.badge} ]"
                    meta_width = max(4, inner_width - display_width(badge_text) - 1)
                header.add(self.resolver.truncate(self.meta, meta_width), self.style("text_muted"))
            if self.badge:
                badge_text = f"[ {self.badge} ]"
                pad = max(0, inner_width - header.width - display_width(badge_text))
                header.add(" " * pad)
                header.add(badge_text, self._badge_style())
            lines.append(header)
        body = self._resolve_content(inner_width)
        if body:
            if lines and not compact:
                lines.append(Line())
            lines.extend(body)
        if self.action:
            action_text = f"[ {self.action} ]"
            if self.state == "focus":
                action_text = f"{self.resolver.glyph('selected', '>')} {action_text}"
            row = Line()
            if compact:
                row.add(self.resolver.truncate(action_text, inner_width), self.style("accent", bold=True))
            else:
                row.add(" " * max(0, inner_width - display_width(action_text)))
                row.add(action_text, self.style("accent", bold=self.state == "focus"))
            self._action_row = len(lines) + (1 if lines and not compact else 0)
            if lines and not compact:
                lines.append(Line())
            lines.append(row)
        else:
            self._action_row = None
        return lines

    def _handle_key(self, key: str) -> bool:
        if key in {"enter", "space"}:
            return self.activate()
        return super()._handle_key(key)

    def activate(self) -> bool:
        self.selected = True
        if self.on_action is not None:
            try:
                self.on_action(self)
            except TypeError:
                try:
                    self.on_action(self.card_title)
                except TypeError:
                    self.on_action()
        if self.on_select is not None:
            try:
                self.on_select(self)
            except TypeError:
                self.on_select(self.card_title)
        self.refresh()
        return True

    def _handle_click(self, row: int, col: int) -> bool:
        return self.activate()

    def describe(self) -> str:
        parts = [self.card_title or self.accessible_label, self.state]
        if self.badge:
            parts.append(f"badge {self.badge}")
        if self.selected:
            parts.append("selected")
        if self.action:
            parts.append(f"action {self.action}")
        return ": ".join(parts[:2]) + (", " + ", ".join(parts[2:]) if len(parts) > 2 else "")


CardWidget = Card

__all__ = ["Card", "CardWidget"]
