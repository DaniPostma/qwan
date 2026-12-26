"""Select and multi-select widgets (Rich renderables + Textual wrappers)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple, Union

from rich.console import Console, ConsoleOptions, Group, RenderableType
from rich.text import Text
from textual import events, on
from textual.containers import Vertical
from textual.message import Message
from textual.widgets import Input as _TextualInput
from textual.widgets import SelectionList
from textual.widgets import Select as _TextualSelect
from textual.widgets import Static
from textual.widgets.selection_list import Selection

from .base import AnimatedWidget
from .theme import fit, glyph, spinner_spec, text_width, token, truncate


@dataclass
class SelectOption:
    """One choice in a select / multi-select control."""

    label: str
    value: Any
    disabled: bool = False
    description: Optional[str] = None

    def __post_init__(self) -> None:
        self.label = str(self.label)
        if self.description is not None:
            self.description = str(self.description)
        try:
            hash(self.value)
        except TypeError:
            self.value = repr(self.value)

    def __rich_repr__(self):
        yield "label", self.label
        yield "value", self.value
        yield "disabled", self.disabled, False


def normalize_options(options: Optional[Iterable[Any]]) -> List[SelectOption]:
    """Normalize option specs (SelectOption / mapping / tuple / str)."""
    if options is None:
        return []
    if isinstance(options, Mapping):
        raw: Iterable[Any] = [SelectOption(str(k), v) for k, v in options.items()]
    elif isinstance(options, SelectOption):
        raw = [options]
    else:
        raw = options
    result: List[SelectOption] = []
    for spec in raw:
        if isinstance(spec, SelectOption):
            result.append(spec)
        elif isinstance(spec, str):
            result.append(SelectOption(spec, spec))
        elif isinstance(spec, Mapping):
            data = dict(spec)
            label = data.pop("label", data.pop("text", data.pop("prompt", "")))
            value = data.pop("value", label)
            result.append(SelectOption(str(label), value, **data))
        elif isinstance(spec, (tuple, list)):
            if len(spec) == 1:
                result.append(SelectOption(str(spec[0]), spec[0]))
            elif len(spec) == 2:
                label, value = spec
                result.append(SelectOption(str(label), value))
            elif len(spec) == 3:
                label, value, disabled = spec
                result.append(SelectOption(str(label), value, bool(disabled)))
            else:
                label, value, disabled, description = spec[:4]
                result.append(
                    SelectOption(str(label), value, bool(disabled), description)
                )
        else:
            result.append(SelectOption(str(spec), spec))
    return result


def _field_text(
    view_width: int,
    *,
    prompt: str,
    label: Optional[str],
    focused: bool,
    disabled: bool,
    loading: bool,
    empty: bool,
    loading_text: str,
    loading_frame: Optional[str],
    compact: bool,
) -> List[Text]:
    """Shared header + field-box rendering for select views."""
    width = max(1, int(view_width))
    lines: List[Text] = []
    if label:
        head = Text(str(label), style=token("muted") if disabled else token("text"))
        head.truncate(width, overflow="ellipsis")
        lines.append(head)
    if loading:
        frame = loading_frame if loading_frame is not None else glyph("running")
        body = Text(f"{frame} {loading_text}", style=token("primary"))
    elif empty:
        body = Text("No options", style=token("muted"))
    else:
        body = Text(prompt if prompt else "Select…", style=token("muted") if disabled else token("text"))
    border_style = (
        token("muted")
        if disabled
        else token("focus") if focused else token("primary") if loading else token("border")
    )
    if compact:
        arrow = glyph("triangle_down")
        prefix = f"{glyph('triangle_right')} " if focused else "  "
        body.truncate(max(1, width - 4), overflow="ellipsis")
        line = Text(prefix, style=border_style)
        line.append_text(body)
        gap = max(1, width - text_width(line.plain) - 2)
        line.append(" " * gap)
        line.append(f" {arrow}", style=border_style)
        line.truncate(width, overflow="ellipsis")
        lines.append(line)
    else:
        from .theme import box_chars

        chars = box_chars("rounded")
        inner = max(1, width - 4)
        top = Text(f"{chars['tl']}{chars['h'] * max(0, width - 2)}{chars['tr']}", style=border_style)
        middle = Text(f"{chars['v']} ", style=border_style)
        body.truncate(inner, overflow="ellipsis")
        middle.append_text(body)
        arrow = glyph("triangle_down")
        used = text_width(body.plain)
        gap = max(1, inner - used - 1)
        middle.append(" " * gap, style=border_style)
        middle.append(arrow, style=border_style)
        middle.append(f" {chars['v']}", style=border_style)
        bottom = Text(f"{chars['bl']}{chars['h'] * max(0, width - 2)}{chars['br']}", style=border_style)
        top.truncate(width, overflow="ellipsis")
        middle.truncate(width, overflow="ellipsis")
        bottom.truncate(width, overflow="ellipsis")
        lines.extend([top, middle, bottom])
    return lines


class SelectView:
    """Pure Rich renderable for a single select control."""

    def __init__(
        self,
        options: Optional[Iterable[Any]] = None,
        *,
        value: Any = None,
        prompt: str = "Select…",
        label: Optional[str] = None,
        focused: bool = False,
        expanded: bool = False,
        loading: bool = False,
        empty: bool = False,
        loading_text: str = "Loading…",
        loading_frame: Optional[str] = None,
        disabled: bool = False,
        compact: bool = False,
        width: Optional[int] = None,
    ) -> None:
        self.options = normalize_options(options)
        self.value = value
        self.prompt = prompt
        self.label = label
        self.focused = bool(focused)
        self.expanded = bool(expanded)
        self.loading = bool(loading)
        self.empty = bool(empty)
        self.loading_text = loading_text
        self.loading_frame = loading_frame
        self.disabled = bool(disabled)
        self.compact = bool(compact)
        self.width = width

    def _current_label(self) -> str:
        for option in self.options:
            try:
                if option.value == self.value:
                    return option.label
            except Exception:
                continue
        return self.prompt

    def lines(self, width: int) -> List[Text]:
        total = self.width or width
        prompt = self._current_label() if self.value is not None else self.prompt
        lines = _field_text(
            total,
            prompt=prompt,
            label=self.label,
            focused=self.focused,
            disabled=self.disabled,
            loading=self.loading,
            empty=self.empty or not self.options,
            loading_text=self.loading_text,
            loading_frame=self.loading_frame,
            compact=self.compact,
        )
        if self.expanded and not (self.loading or self.empty) and self.options:
            for i, option in enumerate(self.options):
                selected = False
                try:
                    selected = option.value == self.value
                except Exception:
                    pass
                active = self.focused and selected
                row_style = token("muted") if option.disabled else token("text")
                if active:
                    row_style = f"{token('text')} on {token('selection')}"
                if option.disabled:
                    row_style = f"{row_style} dim"
                marker = glyph("triangle_right") if (self.focused and selected) else " "
                line = Text(f" {marker} ", style=token("primary") if selected else token("muted"))
                line.append(" " + fit(option.label, max(1, total - 4)), style=row_style)
                line.truncate(max(1, total), overflow="ellipsis")
                lines.append(line)
        return lines

    def __rich_console__(self, console: Console, options: ConsoleOptions):
        yield Group(*self.lines(options.max_width))

    def __rich_repr__(self):
        yield "value", self.value, None
        yield "options", len(self.options), 0


class MultiSelectView:
    """Pure Rich renderable for a checkbox multi-select list."""

    def __init__(
        self,
        options: Optional[Iterable[Any]] = None,
        *,
        selected: Optional[Iterable[Any]] = None,
        label: Optional[str] = None,
        focused: bool = False,
        cursor_index: int = 0,
        loading: bool = False,
        empty: bool = False,
        loading_text: str = "Loading…",
        loading_frame: Optional[str] = None,
        disabled: bool = False,
        max_height: Optional[int] = None,
        scroll_offset: int = 0,
        width: Optional[int] = None,
    ) -> None:
        self.options = normalize_options(options)
        self.selected: Set[Any] = set()
        for value in selected or ():
            try:
                hash(value)
                self.selected.add(value)
            except TypeError:
                self.selected.add(repr(value))
        self.label = label
        self.focused = bool(focused)
        self.cursor_index = int(cursor_index)
        self.loading = bool(loading)
        self.empty = bool(empty)
        self.loading_text = loading_text
        self.loading_frame = loading_frame
        self.disabled = bool(disabled)
        self.max_height = max_height
        self.scroll_offset = max(0, int(scroll_offset))
        self.width = width

    def lines(self, width: int) -> List[Text]:
        total = max(1, int(self.width or width))
        lines: List[Text] = []
        if self.label:
            head = Text(str(self.label), style=token("muted") if self.disabled else token("text"))
            head.truncate(total, overflow="ellipsis")
            lines.append(head)
        if self.loading:
            frame = self.loading_frame if self.loading_frame is not None else glyph("running")
            line = Text(f"{frame} {self.loading_text}", style=token("primary"))
            line.truncate(total, overflow="ellipsis")
            return lines + [line]
        if self.empty or not self.options:
            line = Text("No options", style=token("muted"))
            line.truncate(total, overflow="ellipsis")
            return lines + [line]
        start = self.scroll_offset
        end = len(self.options)
        if self.max_height is not None and self.max_height > 0:
            end = min(end, start + self.max_height)
        for index in range(start, end):
            option = self.options[index]
            is_selected = option.value in self.selected
            cursor = index == self.cursor_index
            row_disabled = self.disabled or option.disabled
            style = token("muted") if row_disabled else token("text")
            if is_selected and not row_disabled:
                style = f"{token('text')} on {token('selection')}"
            if cursor and not row_disabled:
                style = f"bold {style}"
            if row_disabled:
                style = f"{style} dim"
            line = Text()
            cursor_mark = glyph("triangle_right") if cursor else " "
            line.append(cursor_mark + " ", style=f"bold {token('primary')}" if cursor and not row_disabled else style)
            box = glyph("check") if is_selected else " "
            line.append(f"{box} ", style=token("success") if is_selected and not row_disabled else style)
            line.append(str(option.label), style=style)
            if option.description:
                line.append(f"  {option.description}", style=token("muted"))
            line.truncate(total, overflow="ellipsis")
            lines.append(line)
        return lines

    def __rich_console__(self, console: Console, options: ConsoleOptions):
        yield Group(*self.lines(options.max_width))

    def __rich_repr__(self):
        yield "options", len(self.options), 0
        yield "selected", sorted((str(v) for v in self.selected))


class SelectWidget(AnimatedWidget):
    """Textual select wrapper with loading/empty/disabled state and messages."""

    DEFAULT_CSS = """
    SelectWidget {
        width: 100%;
        height: auto;
    }
    SelectWidget > Vertical {
        height: auto;
        width: 100%;
    }
    SelectWidget .select-label,
    SelectWidget .select-status {
        width: 100%;
        height: auto;
        color: $text-muted;
    }
    SelectWidget .select-field {
        width: 100%;
    }
    SelectWidget.-compact .select-field {
        border: none;
        height: 1;
        padding: 0;
    }
    """

    class Changed(Message):
        def __init__(self, select: "SelectWidget", value: Any) -> None:
            super().__init__()
            self.select = select
            self.value = value

        @property
        def control(self) -> "SelectWidget":
            return self.select

    def __init__(
        self,
        options: Optional[Iterable[Any]] = None,
        *,
        value: Any = None,
        prompt: str = "Select…",
        label: Optional[str] = None,
        allow_blank: bool = True,
        compact: bool = False,
        type_to_search: bool = True,
        loading: bool = False,
        empty: bool = False,
        loading_text: str = "Loading…",
        name: Optional[str] = None,
        id: Optional[str] = None,
        classes: Optional[str] = None,
        disabled: bool = False,
    ) -> None:
        super().__init__(
            loading=loading,
            empty=empty,
            loading_text=loading_text,
            name=name,
            id=id,
            classes=classes,
            disabled=disabled,
        )
        self._options = normalize_options(options)
        self._initial_value = value
        self.prompt = prompt
        self.label = label
        self.allow_blank = bool(allow_blank)
        self.compact = bool(compact)
        self.type_to_search = bool(type_to_search)
        self._syncing = False
        self._spinner_frames = spinner_spec("braille")[0] or (glyph("running"),)
        self._frame_index = 0

    def _should_animate(self) -> bool:
        return bool(self.loading)

    def _animation_tick(self) -> None:
        self._frame_index = (self._frame_index + 1) % max(1, len(self._spinner_frames))

    def _current_frame(self) -> str:
        return self._spinner_frames[self._frame_index % len(self._spinner_frames)]

    @property
    def options(self) -> List[SelectOption]:
        return list(self._options)

    def _enabled_pairs(self) -> List[Tuple[str, Any]]:
        return [(option.label, option.value) for option in self._options if not option.disabled]

    def compose(self):
        if self.label is not None:
            yield Static(str(self.label), classes="select-label")
        with Vertical():
            yield _TextualSelect(
                self._enabled_pairs(),
                prompt=self.prompt,
                allow_blank=self.allow_blank,
                value=self._initial_value if self._value_allowed(self._initial_value) else _TextualSelect.NULL,
                type_to_search=self.type_to_search,
                compact=self.compact,
                classes="select-field",
                id="select",
            )
            yield Static("", classes="select-status")

    @staticmethod
    def _value_allowed(value: Any) -> bool:
        return value is not None

    def on_mount(self) -> None:
        super().on_mount()
        self._sync_state()

    def _sync_state(self) -> None:
        if not getattr(self, "is_mounted", False):
            return
        try:
            inner = self.query_one("#select", _TextualSelect)
            status = self.query_one(".select-status", Static)
        except Exception:
            return
        busy = bool(self.loading) or bool(self.empty)
        inner.display = not busy
        status.display = busy
        if self.loading:
            status.update(
                Text(f"{self._current_frame()} {self.loading_text}", style=token("primary"))
            )
        elif self.empty:
            status.update(Text("No options", style=token("muted")))
        else:
            status.update("")
        if not busy:
            inner.disabled = bool(self.disabled)
        self.set_class(self.compact, "-compact")
        self.set_class(bool(self.loading), "-loading")
        self.set_class(bool(self.empty), "-empty")
        self.set_class(bool(self.disabled), "-disabled")

    # -- API ---------------------------------------------------------------
    @property
    def value(self) -> Any:
        try:
            inner = self.query_one("#select", _TextualSelect)
            return inner.value
        except Exception:
            return self._initial_value if self._initial_value is not None else None

    @value.setter
    def value(self, new_value: Any) -> None:
        self.set_value(new_value)

    @property
    def selection(self) -> Optional[Any]:
        current = self.value
        if current is _TextualSelect.NULL or current is None:
            return None
        return current

    @property
    def selected_option(self) -> Optional[SelectOption]:
        current = self.value
        for option in self._options:
            try:
                if option.value == current:
                    return option
            except Exception:
                continue
        return None

    def set_value(self, value: Any, *, post_message: bool = True) -> None:
        self._initial_value = value
        try:
            inner = self.query_one("#select", _TextualSelect)
        except Exception:
            return
        self._syncing = True
        try:
            inner.value = value if value is not None else _TextualSelect.NULL
        except Exception:
            pass
        finally:
            self._syncing = False
        self._sync_state()
        if post_message:
            self.post_message(self.Changed(self, self.value))

    def set_options(
        self,
        options: Optional[Iterable[Any]],
        *,
        value: Optional[Any] = None,
        keep_value: bool = True,
    ) -> None:
        previous = self._initial_value if keep_value else None
        self._options = normalize_options(options)
        try:
            inner = self.query_one("#select", _TextualSelect)
        except Exception:
            return
        self._syncing = True
        try:
            inner.set_options(self._enabled_pairs())
            target = value if value is not None else previous
            values = [option.value for option in self._options if not option.disabled]
            if target is not None and target in values:
                inner.value = target
                self._initial_value = target
            elif self.allow_blank:
                inner.clear()
                self._initial_value = None
        except Exception:
            pass
        finally:
            self._syncing = False
        self.refresh(layout=True)
        self._sync_state()

    def clear(self) -> None:
        self.set_value(None, post_message=True)

    # -- child events ------------------------------------------------------
    @on(_TextualSelect.Changed, "#select")
    def _on_inner_changed(self, event: _TextualSelect.Changed) -> None:
        event.stop()
        if self._syncing:
            return
        value = event.value
        if value is _TextualSelect.NULL:
            value = None
        self._initial_value = value
        self.post_message(self.Changed(self, value))

    # -- reactive ----------------------------------------------------------
    def watch_loading(self, loading: bool) -> None:
        super().watch_loading(loading)
        self._sync_state()

    def watch_empty(self, empty: bool) -> None:
        super().watch_empty(empty)
        self._sync_state()

    def watch_disabled(self, disabled: bool) -> None:
        super().watch_disabled(disabled)
        self._sync_state()

    def renderable(self) -> SelectView:
        return SelectView(
            self._options,
            value=self.selection,
            prompt=self.prompt,
            label=self.label,
            focused=bool(self.has_focus),
            expanded=False,
            loading=bool(self.loading),
            empty=bool(self.empty),
            loading_text=self.loading_text,
            loading_frame=self._current_frame() if self.loading else None,
            disabled=bool(self.disabled),
            compact=self.compact,
        )


class MultiSelectWidget(AnimatedWidget):
    """Textual multi-select built on SelectionList with optional filtering."""

    DEFAULT_CSS = """
    MultiSelectWidget {
        width: 100%;
        height: auto;
    }
    MultiSelectWidget > Vertical {
        height: auto;
        width: 100%;
    }
    MultiSelectWidget .multiselect-label,
    MultiSelectWidget .multiselect-status {
        width: 100%;
        height: auto;
        color: $text-muted;
    }
    MultiSelectWidget .multiselect-filter {
        width: 100%;
    }
    MultiSelectWidget .multiselect-list {
        width: 100%;
        height: auto;
        max-height: 12;
    }
    """

    class SelectedChanged(Message):
        def __init__(self, multiselect: "MultiSelectWidget", selected: Tuple[Any, ...]) -> None:
            super().__init__()
            self.multiselect = multiselect
            self.selected = selected

        @property
        def control(self) -> "MultiSelectWidget":
            return self.multiselect

    class FilterChanged(Message):
        def __init__(self, multiselect: "MultiSelectWidget", filter_text: str) -> None:
            super().__init__()
            self.multiselect = multiselect
            self.filter_text = filter_text

        @property
        def control(self) -> "MultiSelectWidget":
            return self.multiselect

    def __init__(
        self,
        options: Optional[Iterable[Any]] = None,
        *,
        selected: Optional[Iterable[Any]] = None,
        label: Optional[str] = None,
        filterable: bool = True,
        filter_text: str = "",
        show_filter_footer: bool = True,
        loading: bool = False,
        empty: bool = False,
        loading_text: str = "Loading…",
        name: Optional[str] = None,
        id: Optional[str] = None,
        classes: Optional[str] = None,
        disabled: bool = False,
    ) -> None:
        super().__init__(
            loading=loading,
            empty=empty,
            loading_text=loading_text,
            name=name,
            id=id,
            classes=classes,
            disabled=disabled,
        )
        self._options = normalize_options(options)
        self._selected: Set[Any] = set()
        for value in selected or ():
            try:
                hash(value)
                self._selected.add(value)
            except TypeError:
                self._selected.add(repr(value))
        self.label = label
        self.filterable = bool(filterable)
        self.filter_text = filter_text or ""
        self.show_filter_footer = bool(show_filter_footer)
        self._syncing = False
        self._spinner_frames = spinner_spec("braille")[0] or (glyph("running"),)
        self._frame_index = 0

    def _should_animate(self) -> bool:
        return bool(self.loading)

    def _animation_tick(self) -> None:
        self._frame_index = (self._frame_index + 1) % max(1, len(self._spinner_frames))

    def _current_frame(self) -> str:
        return self._spinner_frames[self._frame_index % len(self._spinner_frames)]

    def _visible_options(self) -> List[SelectOption]:
        query = self.filter_text.strip().casefold()
        if not query:
            return list(self._options)
        result = []
        for option in self._options:
            haystack = f"{option.label} {option.description or ''}".casefold()
            if query in haystack:
                result.append(option)
        return result

    def _make_selections(self, options: Sequence[SelectOption]) -> List[Selection]:
        return [
            Selection(
                option.label,
                option.value,
                initial_state=option.value in self._selected,
                disabled=option.disabled,
            )
            for option in options
        ]

    def compose(self):
        if self.label is not None:
            yield Static(str(self.label), classes="multiselect-label")
        with Vertical():
            if self.filterable:
                yield _TextualInput(
                    value=self.filter_text,
                    placeholder="Filter…",
                    compact=True,
                    classes="multiselect-filter",
                    id="ms-filter",
                )
            yield SelectionList(
                *self._make_selections(self._visible_options()),
                classes="multiselect-list",
                id="ms-list",
            )
            yield Static("", classes="multiselect-status")

    def on_mount(self) -> None:
        super().on_mount()
        self._sync_state()

    @property
    def options(self) -> List[SelectOption]:
        return list(self._options)

    @property
    def selected(self) -> List[Any]:
        return [option.value for option in self._options if option.value in self._selected]

    @property
    def selected_count(self) -> int:
        return len(self.selected)

    def is_selected(self, value: Any) -> bool:
        return value in self._selected

    def _read_selected(self) -> None:
        try:
            selection_list = self.query_one("#ms-list", SelectionList)
        except Exception:
            return
        try:
            values = set(selection_list.selected)
        except Exception:
            return
        # Update only visible values, preserving off-screen selected values.
        visible_values = {option.value for option in self._visible_options()}
        self._selected -= visible_values
        self._selected |= values

    def _rebuild_list(self) -> None:
        try:
            selection_list = self.query_one("#ms-list", SelectionList)
        except Exception:
            return
        self._syncing = True
        try:
            selection_list.clear_options()
            visible = self._visible_options()
            if visible:
                selection_list.add_options(self._make_selections(visible))
        except Exception:
            pass
        finally:
            self._syncing = False

    def set_options(
        self,
        options: Optional[Iterable[Any]],
        *,
        selected: Optional[Iterable[Any]] = None,
        keep_selection: bool = True,
    ) -> None:
        self._options = normalize_options(options)
        if selected is not None:
            self._selected = set()
            for value in selected:
                try:
                    hash(value)
                    self._selected.add(value)
                except TypeError:
                    self._selected.add(repr(value))
        elif not keep_selection:
            self._selected.clear()
        else:
            present = {option.value for option in self._options}
            self._selected &= present
        self._rebuild_list()
        self.refresh(layout=True)
        self._sync_state()

    def set_filter(self, text: str) -> None:
        new = "" if text is None else str(text)
        if new == self.filter_text:
            return
        self.filter_text = new
        self._rebuild_list()
        self.refresh(layout=True)
        self.post_message(self.FilterChanged(self, self.filter_text))

    def clear_filter(self) -> None:
        self.set_filter("")

    def select(self, value: Any) -> None:
        self._selected.add(value)
        self._apply_selected()

    def deselect(self, value: Any) -> None:
        self._selected.discard(value)
        self._apply_selected()

    def toggle(self, value: Any) -> None:
        if value in self._selected:
            self._selected.discard(value)
        else:
            self._selected.add(value)
        self._apply_selected()

    def select_all(self) -> None:
        for option in self._visible_options():
            if not option.disabled:
                self._selected.add(option.value)
        self._apply_selected()

    def deselect_all(self) -> None:
        self._selected.clear()
        self._apply_selected()

    def _apply_selected(self) -> None:
        self._rebuild_list()
        self.refresh()
        self.post_message(self.SelectedChanged(self, tuple(self.selected)))

    def _sync_state(self) -> None:
        if not getattr(self, "is_mounted", False):
            return
        try:
            selection_list = self.query_one("#ms-list", SelectionList)
            status = self.query_one(".multiselect-status", Static)
        except Exception:
            return
        busy = bool(self.loading) or bool(self.empty) or not self._visible_options()
        selection_list.display = not (bool(self.loading) or bool(self.empty)) and bool(self._visible_options())
        status.display = bool(self.loading) or bool(self.empty) or not self._visible_options()
        if self.loading:
            status.update(
                Text(f"{self._current_frame()} {self.loading_text}", style=token("primary"))
            )
        elif self.empty:
            status.update(Text("No options", style=token("muted")))
        elif not self._visible_options():
            message = f"No options match filter {self.filter_text!r}" if self.filter_text else "No options"
            status.update(Text(message, style=token("muted")))
        else:
            status.update("")
        try:
            selection_list.disabled = bool(self.disabled) or busy
        except Exception:
            pass
        if self.filterable:
            try:
                filter_input = self.query_one("#ms-filter", _TextualInput)
                filter_input.disabled = bool(self.disabled)
            except Exception:
                pass
        self.set_class(bool(self.loading), "-loading")
        self.set_class(bool(self.empty), "-empty")
        self.set_class(bool(self.disabled), "-disabled")

    # -- events ------------------------------------------------------------
    @on(SelectionList.SelectedChanged, "#ms-list")
    def _on_inner_selected_changed(self, event: SelectionList.SelectedChanged) -> None:
        event.stop()
        if self._syncing:
            return
        self._read_selected()
        self.post_message(self.SelectedChanged(self, tuple(self.selected)))

    @on(_TextualInput.Changed, "#ms-filter")
    def _on_filter_changed(self, event: _TextualInput.Changed) -> None:
        event.stop()
        self.set_filter(event.value)

    def watch_loading(self, loading: bool) -> None:
        super().watch_loading(loading)
        self._sync_state()

    def watch_empty(self, empty: bool) -> None:
        super().watch_empty(empty)
        self._sync_state()

    def watch_disabled(self, disabled: bool) -> None:
        super().watch_disabled(disabled)
        self._sync_state()

    def renderable(self) -> MultiSelectView:
        cursor = 0
        try:
            selection_list = self.query_one("#ms-list", SelectionList)
            cursor = int(getattr(selection_list, "highlighted", 0) or 0)
        except Exception:
            pass
        return MultiSelectView(
            self._visible_options(),
            selected=self._selected,
            label=self.label,
            focused=bool(self.has_focus),
            cursor_index=cursor,
            loading=bool(self.loading),
            empty=bool(self.empty) or not self._visible_options(),
            loading_text=self.loading_text,
            loading_frame=self._current_frame() if self.loading else None,
            disabled=bool(self.disabled),
        )


__all__ = [
    "SelectOption",
    "normalize_options",
    "SelectView",
    "MultiSelectView",
    "SelectWidget",
    "MultiSelectWidget",
]
