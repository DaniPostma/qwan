"""Text input with validation state (Rich renderable + Textual widget)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, List, Optional, Sequence, Tuple, Union

from rich.console import Console, ConsoleOptions, Group, RenderableType
from rich.text import Text
from textual import events, on
from textual.containers import Vertical
from textual.message import Message
from textual.widgets import Input as _TextualInput
from textual.widgets import Static

from .base import AnimatedWidget
from .theme import box_chars, glyph, severity_color, severity_icon, spinner_spec, token


@dataclass
class FieldValidation:
    """Result of validating a field value."""

    valid: bool = True
    message: str = ""
    severity: str = "error"

    def __bool__(self) -> bool:
        return self.valid

    @classmethod
    def ok(cls) -> "FieldValidation":
        return cls(True, "", "error")

    @classmethod
    def fail(cls, message: str, severity: str = "error") -> "FieldValidation":
        return cls(False, str(message), severity)


ValidatorResult = Union[FieldValidation, bool, str, None]
FieldValidator = Callable[[str], ValidatorResult]


def _coerce_validation(result: ValidatorResult, default_message: str = "Invalid value") -> FieldValidation:
    if isinstance(result, FieldValidation):
        return result
    if result is True or result is None:
        return FieldValidation.ok()
    if result is False:
        return FieldValidation.fail(default_message)
    if isinstance(result, str):
        return FieldValidation.fail(result) if result else FieldValidation.ok()
    return FieldValidation.ok()


def required(message: str = "This field is required") -> FieldValidator:
    """Reject empty / whitespace-only values."""

    def _validate(value: str) -> FieldValidation:
        if value is None or str(value).strip() == "":
            return FieldValidation.fail(message)
        return FieldValidation.ok()

    return _validate


def min_length(length: int, message: Optional[str] = None) -> FieldValidator:
    limit = max(0, int(length))
    text = message or f"Must be at least {limit} characters"

    def _validate(value: str) -> FieldValidation:
        if len(str(value)) < limit:
            return FieldValidation.fail(text)
        return FieldValidation.ok()

    return _validate


def max_length(length: int, message: Optional[str] = None) -> FieldValidator:
    limit = max(0, int(length))
    text = message or f"Must be at most {limit} characters"

    def _validate(value: str) -> FieldValidation:
        if len(str(value)) > limit:
            return FieldValidation.fail(text)
        return FieldValidation.ok()

    return _validate


def length_between(minimum: int, maximum: int, message: Optional[str] = None) -> FieldValidator:
    lo, hi = int(minimum), int(maximum)
    text = message or f"Must be {lo}–{hi} characters"

    def _validate(value: str) -> FieldValidation:
        size = len(str(value))
        if size < lo or size > hi:
            return FieldValidation.fail(text)
        return FieldValidation.ok()

    return _validate


def pattern(regex: str, message: str = "Invalid format", *, flags: int = 0) -> FieldValidator:
    compiled = re.compile(regex, flags) if isinstance(regex, str) else regex

    def _validate(value: str) -> FieldValidation:
        if compiled.fullmatch(str(value)) is None and compiled.search(str(value)) is None:
            return FieldValidation.fail(message)
        if not compiled.search(str(value)):
            return FieldValidation.fail(message)
        return FieldValidation.ok()

    return _validate


_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def email(message: str = "Enter a valid email address") -> FieldValidator:
    def _validate(value: str) -> FieldValidation:
        if not _EMAIL_RE.match(str(value).strip()):
            return FieldValidation.fail(message)
        return FieldValidation.ok()

    return _validate


def integer(message: str = "Enter a whole number") -> FieldValidator:
    def _validate(value: str) -> FieldValidation:
        try:
            int(str(value).strip())
        except (TypeError, ValueError):
            return FieldValidation.fail(message)
        return FieldValidation.ok()

    return _validate


def number(message: str = "Enter a number") -> FieldValidator:
    def _validate(value: str) -> FieldValidation:
        try:
            float(str(value).strip())
        except (TypeError, ValueError):
            return FieldValidation.fail(message)
        return FieldValidation.ok()

    return _validate


def one_of(choices: Iterable[Any], message: Optional[str] = None) -> FieldValidator:
    allowed = [str(choice) for choice in choices]
    text = message or f"Must be one of: {', '.join(allowed)}"

    def _validate(value: str) -> FieldValidation:
        if str(value) not in allowed:
            return FieldValidation.fail(text)
        return FieldValidation.ok()

    return _validate


def custom(
    fn: Callable[[str], ValidatorResult],
    message: str = "Invalid value",
) -> FieldValidator:
    """Wrap an arbitrary ``fn(value) -> bool | str | FieldValidation | None``."""

    def _validate(value: str) -> FieldValidation:
        try:
            result = fn(value)
        except Exception as exc:  # pragma: no cover - defensive
            return FieldValidation.fail(str(exc) or message)
        return _coerce_validation(result, message)

    return _validate


def validate_value(
    value: str,
    validators: Iterable[FieldValidator] = (),
    *,
    required: bool = False,
    required_message: str = "This field is required",
    valid_empty: bool = False,
) -> FieldValidation:
    """Run validators against ``value`` and return the first failure."""
    text = "" if value is None else str(value)
    if text.strip() == "":
        if required:
            return FieldValidation.fail(required_message)
        if valid_empty:
            return FieldValidation.ok()
        # Optional validators usually skip empty values; explicit required handles it.
    for validator in validators or ():
        if validator is None:
            continue
        try:
            result = validator(text)
        except Exception as exc:  # pragma: no cover - defensive
            return FieldValidation.fail(str(exc) or "Invalid value")
        outcome = _coerce_validation(result)
        if not outcome.valid:
            return outcome
    return FieldValidation.ok()


class InputView:
    """Pure Rich renderable for a labelled, validated field."""

    def __init__(
        self,
        value: str = "",
        *,
        label: Optional[str] = None,
        placeholder: str = "",
        password: bool = False,
        validation: Optional[FieldValidation] = None,
        show_validation: bool = True,
        required: bool = False,
        focused: bool = False,
        disabled: bool = False,
        loading: bool = False,
        empty: bool = False,
        loading_text: str = "Loading…",
        loading_frame: Optional[str] = None,
        width: Optional[int] = None,
        compact: bool = False,
    ) -> None:
        self.value = "" if value is None else str(value)
        self.label = label
        self.placeholder = placeholder or ""
        self.password = bool(password)
        self.validation = validation
        self.show_validation = bool(show_validation)
        self.required = bool(required)
        self.focused = bool(focused)
        self.disabled = bool(disabled)
        self.loading = bool(loading)
        self.empty = bool(empty)
        self.loading_text = loading_text
        self.loading_frame = loading_frame
        self.width = width
        self.compact = bool(compact)

    def _display_value(self) -> str:
        if self.password:
            return "•" * len(self.value)
        return self.value

    def _field_line(self, inner_width: int) -> Text:
        if self.loading:
            frame = self.loading_frame if self.loading_frame is not None else glyph("running")
            text = Text(f"{frame} {self.loading_text}", style=token("primary"))
            text.truncate(max(1, inner_width), overflow="ellipsis")
            return text
        if self.empty:
            return Text(self.placeholder or " ", style=token("muted"))
        display = self._display_value()
        if not display:
            return Text(self.placeholder or " ", style=token("muted"))
        style = token("muted") if self.disabled else token("text")
        text = Text(display, style=style)
        text.truncate(max(1, inner_width), overflow="ellipsis")
        return text

    def lines(self, width: int) -> List[Text]:
        width = max(1, int(self.width or width))
        lines: List[Text] = []
        if self.label:
            label_text = Text()
            if self.required:
                label_text.append("* ", style=token("error"))
            label_text.append(str(self.label), style=token("muted") if self.disabled else token("text"))
            label_text.truncate(width, overflow="ellipsis")
            lines.append(label_text)

        invalid = (
            self.validation is not None
            and not self.validation.valid
            and self.show_validation
        )
        if self.disabled:
            border_style = token("muted")
        elif invalid:
            border_style = severity_color(self.validation.severity) if self.validation else token("error")
        elif self.focused:
            border_style = token("focus")
        elif self.loading:
            border_style = token("primary")
        else:
            border_style = token("border")

        if self.compact:
            prefix = f"{glyph('triangle_right')} " if self.focused else "  "
            field = Text(prefix, style=border_style)
            field.append_text(self._field_line(max(1, width - 2)))
            field.truncate(width, overflow="ellipsis")
            lines.append(field)
        else:
            chars = box_chars("rounded")
            inner = max(1, width - 4)
            top = Text(
                f"{chars['tl']}{chars['h'] * max(0, width - 2)}{chars['tr']}",
                style=border_style,
            )
            top.truncate(width, overflow="ellipsis")
            mid = Text(f"{chars['v']} ", style=border_style)
            body = self._field_line(inner)
            mid.append_text(body)
            pad = max(0, inner - len(body.plain))
            mid.append(" " * pad)
            mid.append(f" {chars['v']}", style=border_style)
            bottom = Text(
                f"{chars['bl']}{chars['h'] * max(0, width - 2)}{chars['br']}",
                style=border_style,
            )
            bottom.truncate(width, overflow="ellipsis")
            lines.extend([top, mid, bottom])

        if self.show_validation and self.validation is not None and self.validation.message:
            color = token("muted") if self.disabled else severity_color(self.validation.severity)
            icon = severity_icon(self.validation.severity) if not self.validation.valid else ""
            message = self.validation.message
            line = Text()
            if icon:
                line.append(f"{icon} ", style=color)
            line.append(str(message), style=color)
            line.truncate(width, overflow="ellipsis")
            lines.append(line)
        return lines

    def __rich_console__(self, console: Console, options: ConsoleOptions):
        yield Group(*self.lines(options.max_width))

    def __rich_repr__(self):
        yield "label", self.label, None
        yield "value", self.value, ""
        yield "disabled", self.disabled, False


class InputWidget(AnimatedWidget):
    """Textual input with label, validation message and state handling."""

    DEFAULT_CSS = """
    InputWidget {
        width: 100%;
        height: auto;
    }
    InputWidget > Vertical {
        height: auto;
        width: 100%;
    }
    InputWidget .input-label {
        width: 100%;
        height: auto;
        color: $text-muted;
    }
    InputWidget .input-message {
        width: 100%;
        height: auto;
        color: $text-muted;
    }
    InputWidget.-invalid .input-message {
        color: $error;
    }
    InputWidget.-valid .input-message {
        color: $success;
    }
    InputWidget .input-field {
        width: 100%;
    }
    InputWidget.-disabled .input-field {
        opacity: 0.6;
    }
    InputWidget .input-status {
        width: 100%;
        height: auto;
        color: $text-muted;
    }
    """

    class Changed(Message):
        def __init__(self, input_widget: "InputWidget", value: str, validation: FieldValidation) -> None:
            super().__init__()
            self.input_widget = input_widget
            self.value = value
            self.validation = validation

        @property
        def control(self) -> "InputWidget":
            return self.input_widget

    class Submitted(Message):
        def __init__(self, input_widget: "InputWidget", value: str, validation: FieldValidation) -> None:
            super().__init__()
            self.input_widget = input_widget
            self.value = value
            self.validation = validation

        @property
        def control(self) -> "InputWidget":
            return self.input_widget

    class Blurred(Message):
        def __init__(self, input_widget: "InputWidget", value: str) -> None:
            super().__init__()
            self.input_widget = input_widget
            self.value = value

        @property
        def control(self) -> "InputWidget":
            return self.input_widget

    class ValidationChanged(Message):
        def __init__(self, input_widget: "InputWidget", validation: FieldValidation) -> None:
            super().__init__()
            self.input_widget = input_widget
            self.validation = validation

        @property
        def control(self) -> "InputWidget":
            return self.input_widget

    def __init__(
        self,
        value: str = "",
        *,
        label: Optional[str] = None,
        placeholder: str = "",
        password: bool = False,
        validators: Optional[Iterable[FieldValidator]] = None,
        required_field: bool = False,
        valid_empty: bool = False,
        validate_on_change: bool = True,
        validate_on_blur: bool = True,
        compact: bool = False,
        show_validation: bool = True,
        loading: bool = False,
        empty: bool = False,
        loading_text: str = "Loading…",
        name: Optional[str] = None,
        id: Optional[str] = None,
        classes: Optional[str] = None,
        disabled: bool = False,
    ) -> None:
        self._initial_loading = bool(loading)
        self._initial_empty = bool(empty)
        super().__init__(
            loading=False,
            empty=False,
            loading_text=loading_text,
            name=name,
            id=id,
            classes=classes,
            disabled=disabled,
        )
        self._pending_value = "" if value is None else str(value)
        self.label = label
        self.placeholder = placeholder
        self.password = bool(password)
        self.validators: List[FieldValidator] = list(validators or ())
        self.required_field = bool(required_field)
        self.valid_empty = bool(valid_empty)
        self.validate_on_change = bool(validate_on_change)
        self.validate_on_blur = bool(validate_on_blur)
        self.compact = bool(compact)
        self.show_validation = bool(show_validation)
        self._validation = FieldValidation.ok()
        self._touched = False
        self._syncing = False
        self._spinner_frames = spinner_spec("braille")[0] or (glyph("running"),)
        self._frame_index = 0
        self._status_text = ""
        if self._initial_loading:
            self.set_reactive(InputWidget.loading, True)
        if self._initial_empty:
            self.set_reactive(InputWidget.empty, True)

    # -- animation ---------------------------------------------------------
    def _should_animate(self) -> bool:
        return bool(self.loading)

    def _animation_tick(self) -> None:
        self._frame_index = (self._frame_index + 1) % max(1, len(self._spinner_frames))

    def _current_frame(self) -> str:
        return self._spinner_frames[self._frame_index % len(self._spinner_frames)]

    # -- compose -----------------------------------------------------------
    def _label_widget(self) -> Static:
        label = Static("", classes="input-label")
        label.display = bool(self.label) or self.required_field
        return label

    def compose(self):
        with Vertical():
            if self.label is not None or self.required_field:
                text = Text()
                if self.required_field:
                    text.append("* ", style=token("error"))
                if self.label:
                    text.append(str(self.label))
                yield Static(text, classes="input-label")
            else:
                yield Static("", classes="input-label")
            yield _TextualInput(
                value="",
                placeholder=self.placeholder,
                password=self.password,
                compact=self.compact,
                classes="input-field",
                id="field",
            )
            yield Static("", classes="input-status")
            yield Static("", classes="input-message")

    def on_mount(self) -> None:
        super().on_mount()
        self._syncing = True
        try:
            field = self.query_one("#field", _TextualInput)
            field.value = self._pending_value
        except Exception:
            pass
        finally:
            self._syncing = False
        self._sync_state()

    # We keep the initial value separately to avoid setting before mount.
    @property
    def value(self) -> str:
        try:
            return self.query_one("#field", _TextualInput).value
        except Exception:
            return getattr(self, "_pending_value", "")

    @value.setter
    def value(self, new_value: str) -> None:
        text = "" if new_value is None else str(new_value)
        try:
            field = self.query_one("#field", _TextualInput)
        except Exception:
            self._pending_value = text
            return
        if field.value != text:
            field.value = text
        self._validate(show=bool(self._touched))

    @property
    def validation(self) -> FieldValidation:
        return self._validation

    @property
    def is_valid(self) -> bool:
        return self._validation.valid

    @property
    def error_message(self) -> str:
        return "" if self._validation.valid else self._validation.message

    # -- validation --------------------------------------------------------
    def validate(self, value: Optional[str] = None) -> FieldValidation:
        target = self.value if value is None else value
        self._validation = validate_value(
            target,
            self.validators,
            required=self.required_field,
            valid_empty=self.valid_empty,
        )
        return self._validation

    def _apply_validation(self, validation: FieldValidation) -> None:
        changed = (
            validation.valid != self._validation.valid
            or validation.message != self._validation.message
            or validation.severity != self._validation.severity
        )
        self._validation = validation
        if changed:
            self.post_message(self.ValidationChanged(self, validation))

    def _validate(self, *, show: bool) -> FieldValidation:
        result = self.validate()
        self._apply_validation(result)
        self._sync_state(show_validation=show)
        return result

    # -- state -------------------------------------------------------------
    def set_loading(self, loading: bool = True, text: Optional[str] = None) -> None:
        if text is not None:
            self.loading_text = text
        self.loading = bool(loading)

    def set_empty(self, empty: bool = True, text: Optional[str] = None) -> None:
        self.empty = bool(empty)

    def _sync_state(self, *, show_validation: Optional[bool] = None) -> None:
        if not getattr(self, "is_mounted", False):
            return
        busy = bool(self.loading) or bool(self.empty)
        try:
            field = self.query_one("#field", _TextualInput)
            status = self.query_one(".input-status", Static)
            message = self.query_one(".input-message", Static)
            label = self.query_one(".input-label", Static)
        except Exception:
            return
        field.display = not busy
        if self.disabled or busy:
            field.disabled = True
        else:
            field.disabled = False
        status.display = busy
        if self.loading:
            frame = self._current_frame()
            status.update(Text(f"{frame} {self.loading_text}", style=token("primary")))
        elif self.empty:
            status.update(Text(self.placeholder or " ", style=token("muted")))
        else:
            status.update("")

        validation = self._validation
        reveal = bool(self.show_validation) and (show_validation if show_validation is not None else self._touched)
        if not reveal:
            message.display = False
            message.update("")
        elif validation.message and (not validation.valid or validation.severity != "error"):
            message.display = True
            icon = severity_icon(validation.severity) if not validation.valid else ""
            text = Text()
            if icon:
                text.append(f"{icon} ", style=severity_color(validation.severity))
            text.append(str(validation.message), style=severity_color(validation.severity))
            message.update(text)
        elif not validation.valid:
            message.display = True
            message.update(
                Text(
                    f"{severity_icon(validation.severity)} {validation.message}",
                    style=severity_color(validation.severity),
                )
            )
        else:
            message.display = False
            message.update("")

        self.set_class(not validation.valid and reveal, "-invalid")
        self.set_class(validation.valid and reveal and bool(self.value), "-valid")
        self.set_class(bool(self.loading), "-loading")
        self.set_class(bool(self.empty), "-empty")
        self.set_class(bool(self.disabled), "-disabled")
        if self.label is not None or self.required_field:
            text = Text()
            if self.required_field:
                text.append("* ", style=token("error"))
            if self.label:
                text.append(str(self.label))
            label.update(text)

    def watch_loading(self, loading: bool) -> None:
        super().watch_loading(loading)
        self._sync_state()

    def watch_empty(self, empty: bool) -> None:
        super().watch_empty(empty)
        self._sync_state()

    def watch_disabled(self, disabled: bool) -> None:
        super().watch_disabled(disabled)
        if not getattr(self, "is_mounted", False):
            return
        try:
            field = self.query_one("#field", _TextualInput)
            if not (self.loading or self.empty):
                field.disabled = bool(disabled)
        except Exception:
            pass
        self._sync_state()

    # -- child events ------------------------------------------------------
    @on(_TextualInput.Changed, "#field")
    def _on_field_changed(self, event: _TextualInput.Changed) -> None:
        event.stop()
        if self._syncing:
            return
        self._touched = self._touched or self.validate_on_change
        self._pending_value = event.value
        if self.validate_on_change:
            self._validate(show=True)
        else:
            self._sync_state()
        self.post_message(self.Changed(self, event.value, self._validation))

    @on(_TextualInput.Submitted, "#field")
    def _on_field_submitted(self, event: _TextualInput.Submitted) -> None:
        event.stop()
        if self.disabled or self.loading or self.empty:
            return
        self._touched = True
        self._validate(show=True)
        self.post_message(self.Submitted(self, event.value, self._validation))

    @on(_TextualInput.Blurred, "#field")
    def _on_field_blurred(self, event: _TextualInput.Blurred) -> None:
        event.stop()
        value = event.value
        if self.validate_on_blur:
            self._touched = True
            self._validate(show=True)
        else:
            self._sync_state()
        self.post_message(self.Blurred(self, value))

    # -- rendering ---------------------------------------------------------
    def renderable(self) -> RenderableType:
        # Textual uses compose(); the pure renderable is exposed for snapshot use.
        return InputView(
            self.value,
            label=self.label,
            placeholder=self.placeholder,
            password=self.password,
            validation=self._validation if self._touched else None,
            show_validation=self.show_validation,
            required=self.required_field,
            loading=bool(self.loading),
            empty=bool(self.empty),
            loading_text=self.loading_text,
            loading_frame=self._current_frame() if self.loading else None,
            disabled=bool(self.disabled),
            compact=self.compact,
        )


__all__ = [
    "FieldValidation",
    "FieldValidator",
    "required",
    "min_length",
    "max_length",
    "length_between",
    "pattern",
    "email",
    "integer",
    "number",
    "one_of",
    "custom",
    "validate_value",
    "InputView",
    "InputWidget",
]
