"""Box: framed container with state-aware borders and responsive sizing."""

from __future__ import annotations

from typing import Any, Callable, List, Optional, Sequence, Tuple

from .base import Line, Widget, lines_from_text
from .theme import display_width, wrap_text


def _normalize_padding(padding: Any) -> Tuple[int, int, int, int]:
    """Return (top, right, bottom, left) padding cells."""
    if padding is None:
        return (0, 0, 0, 0)
    if isinstance(padding, (int, float)):
        value = max(0, int(padding))
        return (value, value, value, value)
    if isinstance(padding, (tuple, list)):
        vals = [max(0, int(v)) for v in padding if isinstance(v, (int, float))]
        if len(vals) == 1:
            return (vals[0], vals[0], vals[0], vals[0])
        if len(vals) == 2:
            return (vals[0], vals[1], vals[0], vals[1])
        if len(vals) >= 4:
            return (vals[0], vals[1], vals[2], vals[3])
        if len(vals) == 3:
            return (vals[0], vals[1], vals[2], vals[1])
    return (0, 0, 0, 0)


class Box(Widget):
    """A bounded container drawn with a single-line rounded border.

    Supports title/footer inset in the border, responsive width (collapsing to
    content-only below 4 columns), padding, collapsible mode, all eight
    semantic states, keyboard activation and mouse click handling.
    """

    widget_name = "Box"
    focusable = True

    def __init__(
        self,
        content: Any = "",
        *,
        title: str = "",
        subtitle: str = "",
        footer: str = "",
        width: Optional[int] = None,
        height: Optional[int] = None,
        padding: Any = 1,
        border: str = "rounded",
        tone: str = "default",
        align: str = "left",
        collapsible: bool = False,
        collapsed: bool = False,
        on_activate: Optional[Callable[..., Any]] = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self.content = content
        self.title = str(title)
        self.subtitle = str(subtitle)
        self.footer = str(footer)
        self.width = width
        self.height = height
        self.padding = padding
        self.border_style = str(border)
        self.tone = str(tone).lower()
        self.align = str(align).lower()
        self.collapsible = bool(collapsible)
        self.collapsed = bool(collapsed)
        self.on_activate = on_activate

    # -- convenience -------------------------------------------------------
    def set_content(self, content: Any) -> "Box":
        self.content = content
        self.refresh()
        return self

    def toggle(self) -> "Box":
        if self.collapsible:
            self.collapsed = not self.collapsed
            self.refresh()
        return self

    def expand(self) -> "Box":
        if self.collapsed:
            self.collapsed = False
            self.refresh()
        return self

    def collapse(self) -> "Box":
        if self.collapsible and not self.collapsed:
            self.collapsed = True
            self.refresh()
        return self

    # -- state → colour ----------------------------------------------------
    def _border_token(self) -> str:
        state = self.state
        if state == "disabled":
            return "text_subtle"
        if state == "error":
            return "error"
        if state == "focus":
            return "focus"
        if state == "loading":
            return "info"
        if state == "empty":
            return "text_muted"
        if state == "active":
            return "accent"
        if state == "hover":
            return "border_strong"
        return {
            "info": "info",
            "success": "success",
            "warning": "warning",
            "danger": "error",
            "error": "error",
            "accent": "accent",
        }.get(self.tone, "border")

    def _content_style(self) -> str:
        state = self.state
        if state == "disabled":
            return self.style("text_subtle", dim=True)
        if state == "hover":
            return self.style("text", bg="hover")
        if state == "focus":
            return self.style("text", bg="surface")
        return self.style("text")

    def outer_width(self, available: int) -> int:
        available = max(0, int(available))
        if self.width is not None:
            return max(0, min(int(self.width), available))
        return available

    def _inner_width(self, outer: int) -> int:
        top, right, bottom, left = _normalize_padding(self.padding)
        return max(0, outer - 2 - left - right)

    # -- content resolution ------------------------------------------------
    def _resolve_content(self, inner_width: int) -> List[Line]:
        content = self.content
        if callable(content) and not isinstance(content, (str, bytes)):
            try:
                content = content(inner_width)
            except TypeError:
                content = content()
        if isinstance(content, Widget):
            return content.render_lines(inner_width)
        if isinstance(content, str):
            if not content:
                return []
            result: List[Line] = []
            for raw in content.splitlines() or [""]:
                wrapped = wrap_text(raw, inner_width) if inner_width > 0 else []
                for chunk in wrapped or [""]:
                    result.append(Line(chunk))
            return result
        if content is None:
            return []
        return lines_from_text(content, width=inner_width)

    # -- border drawing ----------------------------------------------------
    def _top_border(self, outer: int, chars: dict, style: str) -> Line:
        inner = max(0, outer - 2)
        title = self.title
        focus_marker = ""
        if self.state == "focus":
            focus_marker = self.resolver.glyph("focus", ">") + " "
        if self.collapsed and self.collapsible:
            indicator = self.resolver.glyph("collapse", ">")
        elif self.collapsible:
            indicator = self.resolver.glyph("expand", "v")
        else:
            indicator = ""
        label_parts: List[str] = []
        if indicator:
            label_parts.append(indicator)
        if title:
            label_parts.append(title)
        if self.subtitle:
            label_parts.append(self.subtitle)
        label = " ".join(label_parts)
        if focus_marker:
            label = f"{focus_marker}{label}".strip()
        if not label:
            return Line(chars["tl"] + chars["h"] * inner + chars["tr"], style)
        label = " " + label + " "
        if display_width(label) > inner:
            label = self.resolver.truncate(label, inner)
        fill = max(0, inner - display_width(label))
        line = Line(chars["tl"] + chars["h"], style)
        line.add(label, self.style("text", bold=True) if self.state not in {"disabled"} else self.style("text_subtle", dim=True))
        line.add(chars["h"] * fill + chars["tr"], style)
        return line

    def _bottom_border(self, outer: int, chars: dict, style: str) -> Line:
        inner = max(0, outer - 2)
        if self.footer:
            label = " " + self.footer + " "
            if display_width(label) > inner:
                label = self.resolver.truncate(label, inner)
            fill = max(0, inner - display_width(label))
            line = Line(chars["bl"] + chars["h"], style)
            line.add(label, self.style("text_muted"))
            line.add(chars["h"] * fill + chars["br"], style)
            return line
        return Line(chars["bl"] + chars["h"] * inner + chars["br"], style)

    def _body_lines(self, inner_width: int) -> List[Line]:
        return self._resolve_content(inner_width)

    def _render(self, width: int) -> List[Line]:
        outer = self.outer_width(width)
        if outer < 4:
            # Too narrow for a readable frame: fall back to plain content.
            body = self.compose_state(max(1, outer), self._resolve_content(max(1, outer)))
            return body
        chars = self.resolver.box_chars(self.border_style)
        border_token = self._border_token()
        border_style = self.style(border_token, bold=self.state in {"focus", "error"})
        if self.state == "disabled":
            border_style = self.style("text_subtle", dim=True)
        inner = self._inner_width(outer)
        content_style = self._content_style()

        top = self._top_border(outer, chars, border_style)
        bottom = self._bottom_border(outer, chars, border_style)
        if not inner:
            return [top.truncate(outer), bottom.truncate(outer)]

        if self.collapsed and self.collapsible:
            summary = self.accessible_label or self.title or "collapsed"
            body = [Line(self.resolver.truncate(summary, inner), self.style("text_muted"))]
            body = self.compose_state(inner, body)
        else:
            raw_body = self._body_lines(inner)
            body = self.compose_state(inner, raw_body)

        # Align content in the inner box.
        left_pad, right_pad, top_pad, bottom_pad = 0, 0, 0, 0
        _, p_right, _, p_left = _normalize_padding(self.padding)
        p_top, _, p_bottom, _ = _normalize_padding(self.padding)
        left_pad, right_pad = p_left, p_right
        top_pad, bottom_pad = p_top, p_bottom

        framed: List[Line] = []
        v = chars["v"]
        v_style = border_style

        def wrap_row(line: Line, blank: bool = False) -> Line:
            row = Line(v, v_style)
            if left_pad:
                row.add(" " * left_pad, content_style)
            if blank:
                row.add(" " * inner, content_style)
            else:
                fitted = line.truncate(inner).pad(inner, align=self.align)
                if content_style:
                    # Preserve per-span styles, apply base content style by
                    # appending unstyled padding with the base style.
                    row.parts.extend(fitted.parts)
                else:
                    row.parts.extend(fitted.parts)
            if right_pad:
                row.add(" " * right_pad, content_style)
            row.add(v, v_style)
            return row.truncate(outer)

        for _ in range(top_pad):
            framed.append(wrap_row(Line(), blank=True))
        for line in body:
            framed.append(wrap_row(line))
        for _ in range(bottom_pad):
            framed.append(wrap_row(Line(), blank=True))

        lines = [top, *framed, bottom]
        if self.height is not None and self.height > 0:
            target = int(self.height)
            if len(lines) > target:
                if target <= 1:
                    lines = lines[:target]
                else:
                    lines = lines[: target - 1] + [bottom]
            elif len(lines) < target:
                pad_row = wrap_row(Line(), blank=True)
                while len(lines) < target:
                    lines.insert(len(lines) - 1, pad_row)
        return lines

    # -- interaction -------------------------------------------------------
    def _default_activate(self) -> bool:
        if self.collapsible:
            self.toggle()
        if self.on_activate is not None:
            try:
                self.on_activate(self)
            except TypeError:
                self.on_activate()
        return True

    def _handle_key(self, key: str) -> bool:
        if self.collapsible and key in {"enter", "space"}:
            self.toggle()
            return True
        if self.collapsible and key in {"left", "right"}:
            if key == "left":
                self.collapse()
            else:
                self.expand()
            return True
        return super()._handle_key(key)

    def _handle_click(self, row: int, col: int) -> bool:
        if self.collapsible:
            self.toggle()
            return True
        if self.on_activate is not None:
            try:
                self.on_activate(self)
            except TypeError:
                self.on_activate()
            return True
        return False

    def describe(self) -> str:
        label = self.title or self.accessible_label
        extra = " collapsed" if self.collapsed and self.collapsible else ""
        return f"{label}: {self.state}{extra}"


BoxWidget = Box

__all__ = ["Box", "BoxWidget"]
