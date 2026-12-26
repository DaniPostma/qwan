"""Input: single-line text field with validation, cursor and states."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Callable, List, Optional, Tuple

from .base import Line, Widget, normalize_key
from .theme import display_width, truncate_text


@dataclass
class FieldValidation:
    valid: bool = True
    message: str = ""


ValidatorResult = Any


def _run_validator(validator: Optional[Callable[[str], ValidatorResult]], value: str) -> FieldValidation:
    if validator is None:
        return FieldValidation(True, "")
    try:
        result = validator(value)
    except Exception as exc:  # validator exceptions become field errors
        return FieldValidation(False, str(exc) or "Invalid value")
    if isinstance(result, FieldValidation):
        return result
    if isinstance(result, bool):
        return FieldValidation(result, "" if result else "Invalid value")
    if isinstance(result, str):
        return FieldValidation(False, result) if result else FieldValidation(True, "")
    if isinstance(result, tuple) and result:
        valid = bool(result[0])
        message = str(result[1]) if len(result) > 1 and result[1] is not None else ("" if valid else "Invalid value")
        return FieldValidation(valid, message)
    if result is None:
        return FieldValidation(True, "")
    return FieldValidation(bool(result), "" if result else "Invalid value")


def required(message: str = "This field is required") -> Callable[[str], FieldValidation]:
    return lambda value: FieldValidation(bool(value.strip()), message)


def min_length(length: int, message: Optional[str] = None) -> Callable[[str], FieldValidation]:
    return lambda value: FieldValidation(len(value) >= length, message or f"Enter at least {length} characters")


def max_length(length: int, message: Optional[str] = None) -> Callable[[str], FieldValidation]:
    return lambda value: FieldValidation(len(value) <= length, message or f"Enter at most {length} characters")


def pattern(regex: str, message: str = "Invalid format") -> Callable[[str], FieldValidation]:
    compiled = re.compile(regex)
    return lambda value: FieldValidation(bool(compiled.fullmatch(value)), message)


def one_of(values: List[str], message: Optional[str] = None) -> Callable[[str], FieldValidation]:
    allowed = {str(v) for v in values}
    return lambda value: FieldValidation(value in allowed, message or f"Choose one of: {', '.join(sorted(allowed))}")


class Input(Widget):
    """Single-line text input.

    Keyboard: printable characters insert; Backspace/Delete remove; Left/Right
    move by character; Home/End jump; Ctrl-U clears; Enter validates/submits;
    Escape releases focus.  Mouse clicks place the cursor inside the field.
    Password fields mask the value without exposing it in ``describe()``.
    """

    widget_name = "Input"
    focusable = True

    def __init__(
        self,
        value: str = "",
        *,
        label: str = "",
        placeholder: str = "",
        hint: str = "",
        password: bool = False,
        max_length: Optional[int] = None,
        width: Optional[int] = None,
        validator: Optional[Callable[[str], ValidatorResult]] = None,
        validate_on_change: bool = True,
        read_only: bool = False,
        on_change: Optional[Callable[..., Any]] = None,
        on_submit: Optional[Callable[..., Any]] = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(on_change=on_change, on_submit=on_submit, **kwargs)
        self.value = "" if value is None else str(value)
        self.label = str(label)
        if self.label and self._accessible_label is None:
            self._accessible_label = self.label
        self.placeholder = str(placeholder)
        self.hint = str(hint)
        self.password = bool(password)
        self.max_length = int(max_length) if max_length is not None else None
        self.width = width
        self.validator = validator
        self.validate_on_change = bool(validate_on_change)
        self.read_only = bool(read_only)
        self.cursor = len(self.value)
        self._view_offset = 0
        self._field_row = 1
        self._content_col = 4
        self._validation = FieldValidation(True, "")
        self._touched = False

    # -- value API ---------------------------------------------------------
    @property
    def data(self) -> str:
        return self.value

    def get_value(self) -> str:
        return self.value

    def set_value(self, value: Any, *, validate: bool = False) -> "Input":
        new_value = "" if value is None else str(value)
        if self.max_length is not None:
            new_value = new_value[: self.max_length]
        changed = new_value != self.value
        self.value = new_value
        self.cursor = len(self.value)
        self._clamp_cursor()
        self._touched = True
        if validate or (self.validate_on_change and self.validator is not None):
            self.validate()
        if changed:
            self._emit_change(self.value)
        self.refresh()
        return self

    def set_data(self, value: Any) -> None:
        self.set_value(value, validate=False)

    def clear(self) -> "Input":
        return self.set_value("")

    def _clamp_cursor(self) -> None:
        self.cursor = max(0, min(len(self.value), int(self.cursor)))
        self._view_offset = max(0, min(self._view_offset, self.cursor))

    def validate(self) -> bool:
        result = _run_validator(self.validator, self.value)
        self._validation = result
        if not result.valid:
            self.error = result.message or self.error_text
        else:
            self.error = None
        self.refresh()
        return result.valid

    def _insert(self, text: str) -> None:
        if self.read_only or self.disabled:
            return
        if self.max_length is not None:
            remaining = self.max_length - len(self.value)
            if remaining <= 0:
                return
            text = text[:remaining]
        self.value = self.value[: self.cursor] + text + self.value[self.cursor :]
        self.cursor += len(text)
        self._after_edit()

    def _after_edit(self) -> None:
        self._touched = True
        self._clamp_cursor()
        if self.validate_on_change and self.validator is not None:
            result = _run_validator(self.validator, self.value)
            self._validation = result
            self.error = None if result.valid else (result.message or self.error_text)
        else:
            self.error = None
        self._emit_change(self.value)
        self.refresh()

    # -- rendering ---------------------------------------------------------
    def _display_value(self) -> str:
        if self.password:
            return ("•" if not self.resolver.ascii_glyphs else "*") * len(self.value)
        return self.value

    def _border_token(self) -> str:
        state = self.state
        if state == "error":
            return "error"
        if state == "focus":
            return "focus"
        if state == "disabled":
            return "text_subtle"
        if state == "loading":
            return "info"
        if state == "hover":
            return "border_strong"
        return "border"

    def _footer_lines(self, width: int) -> List[Line]:
        lines: List[Line] = []
        if self.error:
            lines.append(Line(f"{self.resolver.glyph('warning', '!')} {self.resolver.truncate(str(self.error), max(1, width - 2))}", self.style("error", bold=True)))
        elif self.hint and self.state != "loading":
            lines.append(Line(self.resolver.truncate(self.hint, width), self.style("text_muted")))
        elif self.read_only:
            lines.append(Line("read-only", self.style("text_subtle")))
        return lines

    def _render(self, width: int) -> List[Line]:
        outer = min(int(self.width), width) if self.width is not None else width
        outer = max(4, outer)
        inline = outer < 10
        lines: List[Line] = []
        shown_label = self.label
        if shown_label:
            label_text = shown_label
            if self.validator is not None and not self.loading:
                pass
            lines.append(Line(self.resolver.truncate(label_text, outer), self.style("text_muted", bold=True)))
        chars = self.resolver.box_chars("rounded")
        border_style = self.style(self._border_token(), bold=self.state in {"focus", "error"})
        if self.state == "disabled":
            border_style = self.style("text_subtle", dim=True)

        display = self._display_value()
        prompt = self.resolver.glyph("caret", ">") + " "
        prompt_width = display_width(prompt)
        if inline:
            shown = display if display else self.placeholder
            marker = "* " if self.password else prompt
            line = Line(marker, self.style("accent") if self.state == "focus" else self.style("text_muted"))
            line.add(self.resolver.truncate(shown, max(1, outer - display_width(marker))), self.style("text_muted") if not display else self.style("text"))
            self._field_row = len(lines)
            self._content_col = display_width(marker)
            lines.append(line)
            lines.extend(self._footer_lines(width))
            return lines

        inner_total = max(1, outer - 2)
        content_available = max(0, inner_total - 2)
        value_available = max(0, content_available - prompt_width)
        shown_value = display
        if self.placeholder and not shown_value:
            shown_value = self.placeholder
        # Horizontal scrolling keeps the cursor visible.
        if len(shown_value) > value_available and value_available > 0:
            if self.cursor > self._view_offset + value_available - 1:
                self._view_offset = max(0, self.cursor - value_available + 1)
            if self.cursor < self._view_offset:
                self._view_offset = self.cursor
            window = shown_value[self._view_offset : self._view_offset + value_available]
        else:
            self._view_offset = 0
            window = shown_value
        window = self.resolver.truncate(window, value_available)

        top = Line(chars["tl"] + chars["h"] * inner_total + chars["tr"], border_style)
        lines.append(top)
        field_row_index = len(lines)
        content = Line()
        content.add(chars["v"] + " ", border_style)
        content.add(prompt, self.style("accent") if self.state == "focus" else self.style("text_muted"))
        field_value_style = self.style("text") if self.value else self.style("text_muted")
        if self.state == "disabled":
            field_value_style = self.style("text_subtle", dim=True)
        if not self.value and self.placeholder:
            content.add(window.ljust(value_available), field_value_style)
        else:
            cursor_visible = self.focused and not self.disabled and not self.read_only and self.state != "loading"
            win_cursor = self.cursor - self._view_offset
            masked = self.password
            plain_window = display[self._view_offset : self._view_offset + len(window)] if masked else window
            # Build the visible segment with an explicit cursor cell.
            if cursor_visible and 0 <= win_cursor <= len(window):
                before = window[:win_cursor]
                at = window[win_cursor : win_cursor + 1]
                after = window[win_cursor + 1 :]
                cursor_char = at
                if not cursor_char:
                    cursor_char = "_" if self.resolver.ascii_glyphs else "▌"
                content.add(before, field_value_style)
                if at:
                    content.add(at, self.style("text", reverse=True))
                else:
                    content.add(cursor_char, self.style("focus", reverse=True))
                content.add(after, field_value_style)
                used = display_width(before) + display_width(at or cursor_char) + display_width(after)
            else:
                content.add(window, field_value_style)
                used = display_width(window)
            pad_count = max(0, value_available - used)
            content.add(" " * pad_count, self.style("text"))
        content.add(" " + chars["v"], border_style)
        if content.width > outer:
            content = content.truncate(outer)
        else:
            content = content.pad(outer)
        self._field_row = field_row_index
        self._content_col = 2 + prompt_width
        lines.append(content)
        lines.append(Line(chars["bl"] + chars["h"] * inner_total + chars["br"], border_style))
        lines.extend(self._footer_lines(width))
        return lines

    # -- interaction -------------------------------------------------------
    def handle_key(self, key: Any) -> bool:
        if self.disabled:
            return False
        normalized = normalize_key(key)
        if normalized == "space":
            normalized = " "
        if normalized in {"enter"}:
            self._touched = True
            valid = self.validate()
            if valid:
                self._emit_submit(self.value)
                if self.on_submit is not None:
                    return True
                return True
            return True
        if normalized in {"escape"}:
            self.blur()
            return True
        handled = self._handle_key(normalized)
        if handled:
            self.refresh()
        return bool(handled)

    def _handle_key(self, key: str) -> bool:
        if self.read_only:
            if key in {"left", "right", "home", "end"}:
                pass
            else:
                return False
        if key in {"left"}:
            self.cursor = max(0, self.cursor - 1)
            self._clamp_cursor()
            return True
        if key in {"right"}:
            self.cursor = min(len(self.value), self.cursor + 1)
            self._clamp_cursor()
            return True
        if key == "home":
            self.cursor = 0
            self._view_offset = 0
            return True
        if key == "end":
            self.cursor = len(self.value)
            return True
        if key in {"backspace"}:
            if self.cursor > 0:
                self.value = self.value[: self.cursor - 1] + self.value[self.cursor :]
                self.cursor -= 1
                self._after_edit()
            return True
        if key in {"delete"}:
            if self.cursor < len(self.value):
                self.value = self.value[: self.cursor] + self.value[self.cursor + 1 :]
                self._after_edit()
            return True
        if key in {"ctrl+u"}:
            self.value = ""
            self.cursor = 0
            self._after_edit()
            return True
        if key in {"ctrl+a"}:
            self.cursor = 0
            return True
        if key in {"ctrl+e"}:
            self.cursor = len(self.value)
            return True
        if len(key) == 1 and key.isprintable():
            self._insert(key)
            return True
        return False

    def _default_activate(self) -> bool:
        return self.validate()

    def _handle_click(self, row: int, col: int) -> bool:
        if row == self._field_row:
            offset = max(0, col - self._content_col)
            self.cursor = max(0, min(len(self.value), self._view_offset + offset))
            self._clamp_cursor()
            return True
        return False

    def describe(self) -> str:
        label = self.label or self.accessible_label
        shown = "<masked>" if self.password and self.value else (self.value if self.value else "empty")
        if self.error:
            return f"{label}: {self.state}, {shown}, error: {self.error}"
        return f"{label}: {self.state}, {shown}"


InputWidget = Input

__all__ = [
    "FieldValidation",
    "Input",
    "InputWidget",
    "ValidatorResult",
    "max_length",
    "min_length",
    "one_of",
    "pattern",
    "required",
]
