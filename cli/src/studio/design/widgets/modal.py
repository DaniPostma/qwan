"""Modal: framed dialog with focus-trapped buttons and close handling.

:class:`ModalButton` describes one dialog action.  :class:`Modal` renders a
responsive framed dialog over its own canvas (hosts may place it inside an
overlay layer), traps keyboard focus on its button row(s), cycles with Tab /
Shift+Tab or arrow keys, activates with Enter/Space or mouse click, and closes
with Escape or a designated button.  All state rendering, labels and colour
fallbacks come from the shared widget foundation; the close control is
available through keyboard and mouse alike.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .base import Line, Widget, lines_from_text
from .theme import display_width, wrap_text


@dataclass
class ModalButton:
    """One action button inside a :class:`Modal`."""

    label: str
    value: Any = ""
    tone: str = "default"  # default | accent | danger | success | warning
    disabled: bool = False
    close: bool = True
    on_action: Optional[Callable[..., Any]] = None
    data: Any = None


def normalize_modal_buttons(buttons: Any) -> List[ModalButton]:
    """Coerce strings, mappings, pairs and records into :class:`ModalButton`."""
    if buttons is None:
        return []
    if isinstance(buttons, ModalButton):
        return [buttons]
    if isinstance(buttons, Mapping):
        # A mapping of action id -> label/metadata.
        result: List[ModalButton] = []
        for key, item in buttons.items():
            if isinstance(item, ModalButton):
                if item.value in ("", None):
                    item.value = key
                result.append(item)
            elif isinstance(item, Mapping):
                result.append(
                    ModalButton(
                        label=str(item.get("label", item.get("text", key))),
                        value=item.get("value", item.get("id", key)),
                        tone=str(item.get("tone", item.get("style", "default")) or "default"),
                        disabled=bool(item.get("disabled", False)),
                        close=bool(item.get("close", True)),
                        on_action=item.get("on_action", item.get("on_click")),
                        data=item.get("data", item),
                    )
                )
            else:
                result.append(ModalButton(label=str(item), value=key, data=item))
        return result
    if isinstance(buttons, str):
        return [ModalButton(label=buttons, value=buttons, data=buttons)]
    if not isinstance(buttons, Sequence):
        try:
            buttons = list(buttons)
        except Exception:
            return []
    result = []
    for index, item in enumerate(buttons):
        if isinstance(item, ModalButton):
            result.append(item)
        elif isinstance(item, Mapping):
            label = item.get("label", item.get("text", item.get("name", f"Button {index + 1}")))
            result.append(
                ModalButton(
                    label=str(label),
                    value=item.get("value", item.get("id", item.get("action", label))),
                    tone=str(item.get("tone", item.get("style", "default")) or "default"),
                    disabled=bool(item.get("disabled", False)),
                    close=bool(item.get("close", True)),
                    on_action=item.get("on_action", item.get("on_click")),
                    data=item.get("data", item),
                )
            )
        elif isinstance(item, (tuple, list)) and item:
            label = str(item[0])
            value = item[1] if len(item) > 1 else label
            tone = str(item[2]) if len(item) > 2 and item[2] else "default"
            disabled = bool(item[3]) if len(item) > 3 else False
            close = bool(item[4]) if len(item) > 4 else True
            result.append(ModalButton(label=label, value=value, tone=tone, disabled=disabled, close=close, data=item))
        elif isinstance(item, str):
            result.append(ModalButton(label=item, value=item, data=item))
        else:
            label = getattr(item, "label", getattr(item, "text", f"Button {index + 1}"))
            result.append(
                ModalButton(
                    label=str(label),
                    value=getattr(item, "value", getattr(item, "id", label)),
                    tone=str(getattr(item, "tone", "default") or "default"),
                    disabled=bool(getattr(item, "disabled", False)),
                    close=bool(getattr(item, "close", True)),
                    on_action=getattr(item, "on_action", None),
                    data=getattr(item, "data", item),
                )
            )
    return result


class Modal(Widget):
    """Framed dialog widget with a trapped button focus cycle.

    ``open`` defaults to ``True`` so the modal can be used directly; hosts that
    manage overlays can start it closed and call :meth:`open`.  ``closable``
    controls Escape handling, while individual buttons decide whether
    activating them closes the dialog.
    """

    widget_name = "Modal"
    focusable = True

    def __init__(
        self,
        body: Any = "",
        *,
        content: Any = None,
        title: str = "Dialog",
        buttons: Any = None,
        width: Optional[int] = None,
        open: bool = True,
        closable: bool = True,
        close_on_action: bool = True,
        show_close: bool = True,
        tone: str = "neutral",
        border: str = "rounded",
        selected: int = 0,
        max_body_lines: Optional[int] = None,
        on_action: Optional[Callable[..., Any]] = None,
        on_close: Optional[Callable[..., Any]] = None,
        on_change: Optional[Callable[..., Any]] = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(on_change=on_change, **kwargs)
        self.title = str(title)
        self.body = body if body not in (None, "") or content is None else content
        if content is not None:
            self.body = content
        self.width = int(width) if width is not None else None
        self.is_open = bool(open)
        self.closable = bool(closable)
        self.close_on_action = bool(close_on_action)
        self.show_close = bool(show_close)
        self.tone = str(tone or "neutral").lower()
        self.border = str(border or "rounded")
        self.max_body_lines = max(1, int(max_body_lines)) if max_body_lines is not None else None
        self.buttons: List[ModalButton] = normalize_modal_buttons(buttons)
        self.selected = max(0, int(selected))
        self.hover_button: Optional[int] = None
        self.on_action = on_action
        self.on_close = on_close
        self.close_reason = ""
        self._button_spans: Dict[int, List[Tuple[int, int, int]]] = {}
        self._close_span: Optional[Tuple[int, int, int]] = None  # (row, start, end)
        self._clamp_selected()

    # -- lifecycle ---------------------------------------------------------
    @property
    def opened(self) -> bool:
        return self.is_open

    def open(self) -> "Modal":
        self.is_open = True
        self._clamp_selected()
        self.focus()
        return self

    def close(self, reason: str = "close", value: Any = None) -> bool:
        """Close the dialog and notify ``on_close`` exactly once."""
        if not self.is_open:
            return False
        self.is_open = False
        self.close_reason = str(reason)
        self.hover_button = None
        self.pressed = False
        if self.on_close is not None:
            try:
                self.on_close(self, reason, value)
            except TypeError:
                try:
                    self.on_close(reason, value)
                except TypeError:
                    try:
                        self.on_close(self)
                    except TypeError:
                        self.on_close()
        self.refresh()
        return True

    def set_body(self, body: Any) -> "Modal":
        self.body = body
        self.refresh()
        return self

    def set_title(self, title: str) -> "Modal":
        self.title = str(title)
        self.refresh()
        return self

    def set_buttons(self, buttons: Any, *, selected: Optional[int] = None) -> "Modal":
        self.buttons = normalize_modal_buttons(buttons)
        if selected is not None:
            self.selected = int(selected)
        self.hover_button = None
        self._clamp_selected()
        self.refresh()
        return self

    def set_data(self, value: Any) -> None:
        if isinstance(value, Mapping):
            if "title" in value:
                self.title = str(value.get("title") or "")
            if "body" in value or "content" in value or "message" in value:
                self.body = value.get("body", value.get("content", value.get("message")))
            if "buttons" in value or "actions" in value:
                self.buttons = normalize_modal_buttons(value.get("buttons", value.get("actions")))
                self._clamp_selected()
            if "tone" in value:
                self.tone = str(value.get("tone") or "neutral").lower()
            if "closable" in value:
                self.closable = bool(value.get("closable"))
            if "open" in value:
                self.is_open = bool(value.get("open"))
            if "max_body_lines" in value:
                limit = value.get("max_body_lines")
                self.max_body_lines = max(1, int(limit)) if limit is not None else None
            self._clamp_selected()
            self.refresh()
            return
        if isinstance(value, (list, tuple)):
            # A sequence payload supplies the dialog's buttons.
            self.set_buttons(value)
            return
        self.set_body(value)

    # -- selection / button helpers ---------------------------------------
    def _first_enabled(self, start: int, step: int = 1) -> int:
        if not self.buttons:
            return 0
        index = max(0, min(int(start), len(self.buttons) - 1))
        if not any(not button.disabled for button in self.buttons):
            return index
        limit = len(self.buttons)
        for _ in range(limit):
            if not self.buttons[index].disabled:
                return index
            index += step
            if index < 0:
                index = limit - 1
            elif index >= limit:
                index = 0
        return 0

    def _clamp_selected(self) -> None:
        if not self.buttons:
            self.selected = 0
            return
        self.selected = max(0, min(int(self.selected), len(self.buttons) - 1))
        if self.buttons[self.selected].disabled:
            self.selected = self._first_enabled(self.selected, 1)

    def _cycle(self, step: int) -> bool:
        if not self.buttons:
            return False
        if len(self.buttons) == 1:
            self.refresh()
            return True
        target = self._first_enabled(self.selected + step, step)
        changed = target != self.selected
        self.selected = target
        self.hover_button = None
        if changed:
            self._emit_change(self.buttons[target], target)
        self.refresh()
        return True

    def activate_button(self, index: Optional[int] = None) -> bool:
        """Activate a button (default: the selected one)."""
        if not self.buttons or self.disabled:
            return False
        target = self.selected if index is None else int(index)
        if target < 0 or target >= len(self.buttons):
            return False
        button = self.buttons[target]
        if button.disabled:
            return False
        self.selected = target
        if button.on_action is not None:
            try:
                button.on_action(button, self)
            except TypeError:
                try:
                    button.on_action(button)
                except TypeError:
                    try:
                        button.on_action(self)
                    except TypeError:
                        button.on_action()
        if self.on_action is not None:
            try:
                self.on_action(button, self)
            except TypeError:
                try:
                    self.on_action(button)
                except TypeError:
                    try:
                        self.on_action(button.value, button)
                    except TypeError:
                        self.on_action(button.value)
        self._emit_change(button, button.value)
        self._emit_submit(button, button.value)
        should_close = button.close and self.close_on_action
        if should_close:
            self.close("action", button.value)
        else:
            self.refresh()
        return True

    # -- styling -----------------------------------------------------------
    def _tone_tokens(self) -> Tuple[str, str]:
        mapping = {
            "neutral": ("border", "surface_raised"),
            "default": ("border", "surface_raised"),
            "accent": ("accent", "accent_soft"),
            "info": ("info", "info_soft"),
            "success": ("success", "success_soft"),
            "warning": ("warning", "warning_soft"),
            "error": ("error", "error_soft"),
            "danger": ("error", "error_soft"),
        }
        return mapping.get(self.tone, mapping["neutral"])

    def _border_style(self) -> str:
        state = self.state
        if state == "disabled":
            return self.style("text_subtle", dim=True)
        if state == "error":
            return self.style("error", bold=True)
        if state == "loading":
            return self.style("info", bold=True)
        if state == "focus":
            return self.style("focus", bold=True)
        if state == "active":
            return self.style("accent", bold=True)
        if state == "hover":
            return self.style("border_strong", bold=True)
        return self.style(self._tone_tokens()[0])

    def _title_style(self) -> str:
        if self.state == "disabled":
            return self.style("text_subtle", dim=True)
        if self.state == "error":
            return self.style("error", bold=True)
        if self.state in {"focus", "active"}:
            return self.style("focus" if self.state == "focus" else "accent", bold=True)
        return self.style("text", bold=True)

    def _surface_style(self) -> str:
        if self.state == "disabled":
            return self.style("text_subtle", dim=True)
        if self.state == "error":
            return self.style("text", bg="error_soft")
        return self.style("text", bg=self._tone_tokens()[1] if self.state in {"focus", "active"} else None)

    def _button_style(self, index: int, button: ModalButton) -> str:
        state = self.state
        if button.disabled or state == "disabled":
            return self.style("text_subtle", dim=True)
        selected = index == self.selected
        hovered = index == self.hover_button
        tone_map = {
            "default": "text",
            "accent": "accent",
            "danger": "error",
            "error": "error",
            "success": "success",
            "warning": "warning",
            "info": "info",
        }
        token = tone_map.get(button.tone.lower(), "text")
        if selected:
            if state == "focus":
                return self.style("focus", bg="selection", bold=True)
            if state == "active":
                return self.style("accent", bg="accent_soft", bold=True, reverse=True)
            if state == "error":
                return self.style("error", bg="error_soft", bold=True)
            return self.style("accent", bg="accent_soft", bold=True)
        if hovered or state == "hover":
            return self.style(token, bg="hover", bold=True)
        return self.style(token)

    # -- rendering ---------------------------------------------------------
    def _body_lines(self, content_width: int) -> List[Line]:
        content_width = max(1, int(content_width))
        rendered = lines_from_text(self.body, width=content_width) if self.body is not None else []
        result: List[Line] = []
        ellipsis = self.resolver.glyph("ellipsis", "...")
        for line in rendered:
            if line.width <= content_width:
                result.append(line.copy())
                continue
            wrapped = line.wrap(content_width, ellipsis=ellipsis)
            result.extend(wrapped or [Line("", self.style("text"))])
        if self.max_body_lines is not None and len(result) > self.max_body_lines:
            kept = result[: self.max_body_lines]
            last = kept[-1].copy()
            kept[-1] = last.truncate(content_width, ellipsis=ellipsis)
            result = kept
        return result

    def _format_button(self, index: int, button: ModalButton, content_width: int) -> str:
        selected = index == self.selected
        marker = self.resolver.glyph("focus", ">") if selected and self.state == "focus" else (
            self.resolver.glyph("selected", ">") if selected else " "
        )
        label = self.resolver.truncate(button.label, max(1, content_width - 4))
        text = f"{marker} [{label}]"
        if display_width(text) > content_width:
            text = self.resolver.truncate(text, content_width, ellipsis=self.resolver.glyph("ellipsis", "..."))
        return text

    def _compact_lines(self, outer: int) -> List[Line]:
        lines: List[Line] = []
        title_style = self._title_style()
        body_style = self.style("text", dim=self.state == "disabled")
        marker = self.resolver.glyph("modal_close", "x") if self.closable and self.show_close else ""
        title = self.title + (f" [{marker}]" if marker else "")
        lines.append(Line(self.resolver.truncate(title, outer), title_style))
        self._close_span = None
        body = self._body_lines(max(1, outer - 2))
        for line in body:
            wrapped = line.wrap(max(1, outer - 2), ellipsis=self.resolver.glyph("ellipsis", "...")) if line.width > outer - 2 else [line]
            for piece in wrapped:
                row = Line(" ")
                for chunk, style in piece.parts:
                    if self.state == "disabled":
                        piece_style = body_style
                    elif not style:
                        piece_style = self.style("text")
                    else:
                        piece_style = style
                    row.add(chunk, piece_style)
                row.add(" ", body_style)
                lines.append(row.truncate(outer))
        self._button_spans = {}
        for index, button in enumerate(self.buttons):
            text = self._format_button(index, button, max(1, outer))
            row = Line()
            row.add(text, self._button_style(index, button))
            line_index = len(lines)
            lines.append(row.truncate(outer))
            self._button_spans.setdefault(line_index, []).append((index, 0, display_width(text)))
        return lines

    def _frame_row(self, content: Line, outer: int, border: str, border_style: str, body_style: str) -> Line:
        content_width = max(1, outer - 4)
        inner = content.copy()
        if inner.width > content_width:
            inner = inner.truncate(content_width, ellipsis=self.resolver.glyph("ellipsis", "..."))
        row = Line()
        row.add(border, border_style)
        row.add(" ", body_style)
        for chunk, style in inner.parts:
            if self.state == "disabled":
                piece_style = self.style("text_subtle", dim=True)
            elif not style:
                piece_style = body_style
            else:
                piece_style = style
            row.add(chunk, piece_style)
        gap = max(0, content_width - inner.width)
        row.add(" " * gap, body_style)
        row.add(" ", body_style)
        row.add(border, border_style)
        return row.truncate(outer)

    def _render(self, width: int) -> List[Line]:
        outer = min(self.width, width) if self.width is not None else width
        outer = max(1, int(outer))
        if not self.is_open:
            if self.state == "empty":
                return self.empty_lines(width)
            return self.empty_lines(width, "Modal closed")
        if self.state == "loading":
            return self.loading_lines(width)
        if self.state == "error":
            return self.error_lines(width)
        if self.state == "empty":
            return self.empty_lines(width)

        self._clamp_selected()
        if outer < 10 or self.border in {"none"}:
            return self._compact_lines(outer)

        chars = self.resolver.box_chars(self.border)
        border_style = self._border_style()
        title_style = self._title_style()
        body_style = self._surface_style()
        self._button_spans = {}
        self._close_span = None

        lines: List[Line] = []
        inner = max(0, outer - 2)
        close_text = f" {self.resolver.glyph('modal_close', 'x')} " if (self.closable and self.show_close and inner >= 6) else ""
        close_width = display_width(close_text)
        left_avail = max(0, inner - close_width)

        top = Line()
        top.add(chars["tl"], border_style)
        if self.title and left_avail >= 6:
            available = max(1, left_avail - 2)
            title_text = self.resolver.truncate(f" {self.title} ", available)
            inside = Line()
            inside.add(chars["h"], border_style)
            inside.add(title_text, title_style)
            inside.add(chars["h"] * max(0, left_avail - inside.width), border_style)
            for chunk, style in inside.parts:
                top.add(chunk, style)
        else:
            top.add(chars["h"] * left_avail, border_style)
        if close_text:
            close_start = top.width
            close_style = self.style(
                "error" if self.state == "hover" else "text_muted",
                bg="error_soft" if self.state == "hover" else None,
                bold=self.state == "hover",
                dim=self.state == "disabled",
            )
            top.add(close_text, close_style)
            self._close_span = (0, close_start, close_start + close_width)
        top.add(chars["tr"], border_style)
        lines.append(top.truncate(outer))

        content_width = max(1, outer - 4)
        body = self._body_lines(content_width)
        if body:
            for line in body:
                lines.append(self._frame_row(line, outer, chars["v"], border_style, body_style))
        elif self.buttons:
            blank = Line(" " * content_width, body_style)
            lines.append(self._frame_row(blank, outer, chars["v"], border_style, body_style))

        if self.buttons:
            # Greedy wrap of buttons across rows within the content width.
            button_rows: List[List[Tuple[int, str, int]]] = []
            current: List[Tuple[int, str, int]] = []
            current_width = 0
            for index, button in enumerate(self.buttons):
                text = self._format_button(index, button, content_width)
                text_width = display_width(text)
                gap = 1 if current else 0
                if current and current_width + gap + text_width > content_width:
                    button_rows.append(current)
                    current = []
                    current_width = 0
                    gap = 0
                current.append((index, text, text_width))
                current_width += gap + text_width
            if current:
                button_rows.append(current)

            for entries in button_rows:
                row = Line()
                row.add(chars["v"], border_style)
                row.add(" ", body_style)
                offset = 0
                spans: List[Tuple[int, int, int]] = []
                for position, (index, text, text_width) in enumerate(entries):
                    if position:
                        row.add(" ", body_style)
                        offset += 1
                    abs_start = 2 + offset
                    row.add(text, self._button_style(index, self.buttons[index]))
                    spans.append((index, abs_start, abs_start + text_width))
                    offset += text_width
                gap = max(0, content_width - offset)
                row.add(" " * gap, body_style)
                row.add(" ", body_style)
                row.add(chars["v"], border_style)
                row_index = len(lines)
                lines.append(row.truncate(outer))
                self._button_spans[row_index] = spans

        bottom = Line()
        bottom.add(chars["bl"] + chars["h"] * inner + chars["br"], border_style)
        lines.append(bottom.truncate(outer))
        return lines

    # -- interaction -------------------------------------------------------
    def _select_button(self, index: int, *, activate: bool = False) -> bool:
        if not self.buttons:
            return False
        target = max(0, min(int(index), len(self.buttons) - 1))
        changed = target != self.selected
        self.selected = target
        self.hover_button = None
        if changed:
            self._emit_change(self.buttons[target], target)
            self.refresh()
        if activate:
            return self.activate_button(target)
        return changed

    def _handle_key(self, key: str) -> bool:
        if not self.is_open:
            return False
        if key == "escape":
            if self.closable:
                return self.close("escape")
            return False
        if key in {"tab", "shift+tab", "backtab"}:
            if not self.buttons:
                # Trap focus even when there are no buttons: consume Tab so the
                # host does not move focus behind the modal.
                return True
            step = -1 if key in {"shift+tab", "backtab"} else 1
            return self._cycle(step)
        if key in {"left", "up", "k"}:
            return self._cycle(-1)
        if key in {"right", "down", "j"}:
            return self._cycle(1)
        if key == "home":
            return self._select_button(self._first_enabled(0, 1))
        if key == "end":
            return self._select_button(self._first_enabled(len(self.buttons) - 1, -1))
        if key in {"enter", "space"}:
            if self.buttons:
                return self.activate_button(self.selected)
            if self.on_submit is not None:
                return False
            return False
        return super()._handle_key(key)

    def _default_activate(self) -> bool:
        if self.buttons:
            return self.activate_button(self.selected)
        return False

    def _button_at(self, row: int, col: int) -> Optional[int]:
        for index, start, end in self._button_spans.get(row, []):
            if start <= col < end:
                return index
        return None

    def _handle_click(self, row: int, col: int) -> bool:
        if not self.is_open or self.disabled:
            return False
        if self._close_span is not None:
            span_row, start, end = self._close_span
            if row == span_row and start <= col < end:
                if self.closable:
                    return self.close("close-button")
                return False
        index = self._button_at(row, col)
        if index is None:
            return False
        if self.buttons[index].disabled:
            return False
        self.selected = index
        return self.activate_button(index)

    def _handle_hover(self, row: int, col: int) -> bool:
        index = self._button_at(row, col)
        if index != self.hover_button:
            self.hover_button = index
            return True
        return False

    # -- accessibility -----------------------------------------------------
    def aria(self) -> dict:
        info = super().aria()
        info["role"] = "dialog"
        info["modal"] = True
        info["title"] = self.title
        info["open"] = self.is_open
        info["closable"] = self.closable
        info["buttons"] = [button.label for button in self.buttons]
        if self.buttons:
            selected = self.buttons[self.selected]
            info["selected_index"] = self.selected
            info["valuetext"] = selected.label
            info["selected_disabled"] = selected.disabled
        return info

    def describe(self) -> str:
        label = self.title or self.accessible_label
        if not self.is_open:
            return f"{label}: {self.state}, dialog closed"
        parts = [f"{label}: {self.state}, dialog"]
        if self.buttons:
            button = self.buttons[self.selected]
            parts.append(f"button {self.selected + 1} of {len(self.buttons)}: {button.label}")
            if button.disabled:
                parts.append("disabled")
        else:
            parts.append("no buttons")
        if self.closable:
            parts.append("escape closes")
        return ", ".join(parts)


ModalWidget = Modal
ModalScreen = Modal

__all__ = [
    "Modal",
    "ModalButton",
    "ModalScreen",
    "ModalWidget",
    "normalize_modal_buttons",
]
