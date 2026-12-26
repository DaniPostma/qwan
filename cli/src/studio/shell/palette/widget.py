"""Optional Textual modal and plain interactive fallback for the palette."""

from __future__ import annotations

from typing import Any, Callable, Optional

from .controller import PaletteController
from .models import PaletteState
from .preview import format_preview_plain
from .render import PaletteRenderer, format_palette_plain

TEXTUAL_AVAILABLE = True
TEXTUAL_IMPORT_ERROR = ""

try:  # pragma: no cover - optional dependency
    from textual.binding import Binding  # type: ignore
    from textual.widget import Widget  # type: ignore
    from textual.widgets import Static  # type: ignore
except Exception as exc:  # pragma: no cover
    TEXTUAL_AVAILABLE = False
    TEXTUAL_IMPORT_ERROR = str(exc)
    Widget = object  # type: ignore
    Static = object  # type: ignore
    Binding = object  # type: ignore


PALETTE_BINDINGS = (
    ("ctrl+k", "toggle", "Toggle palette"),
    ("escape", "close", "Close palette"),
    ("enter", "run", "Run selected command"),
    ("tab", "scope", "Cycle scope"),
    ("shift+tab", "scope_prev", "Previous scope"),
    ("up", "up", "Move up"),
    ("down", "down", "Move down"),
    ("pageup", "page_up", "Page up"),
    ("pagedown", "page_down", "Page down"),
    ("ctrl+u", "clear", "Clear query"),
    ("ctrl+q", "quit", "Quit"),
)

KEY_TO_TEXTUAL_ACTION = {
    "Ctrl-K": "toggle",
    "Esc": "close",
    "Enter": "run",
    "Tab": "scope",
    "Shift-Tab": "scope_prev",
    "Up": "up",
    "Down": "down",
    "PageUp": "page_up",
    "PageDown": "page_down",
    "Ctrl-U": "clear",
}


class PaletteSession:
    """Headless keyboard/mouse driver around a controller (tests and TUI)."""

    def __init__(
        self,
        controller: PaletteController,
        *,
        width: int = 80,
        height: int = 24,
        ascii_only: bool = False,
    ) -> None:
        self.controller = controller
        self.width = width
        self.height = height
        self.ascii_only = ascii_only
        self.renderer = PaletteRenderer(ascii_only=ascii_only)

    @property
    def state(self) -> PaletteState:
        return self.controller.state

    def open(self, prefix: str = "") -> PaletteState:
        return self.controller.open(prefix=prefix)

    def key(self, key: str) -> bool:
        return self.controller.handle_key(key)

    def mouse(self, kind: str, value: Any = None) -> bool:
        return self.controller.handle_mouse(kind, value)

    def render(self) -> Any:
        return self.renderer.render(
            self.state,
            self.controller.preview(),
            width=self.width,
            height=self.height,
        )

    def render_plain(self) -> str:
        return format_palette_plain(
            self.state,
            self.controller.preview(),
            width=self.width,
            height=self.height,
            ascii_only=self.ascii_only,
        )


if TEXTUAL_AVAILABLE:

    class CommandPaletteModal(Static):
        """Canvas-backed Textual modal hosting the palette."""

        can_focus = True
        BINDINGS = [
            Binding("escape", "close", "Close palette", show=False),
            Binding("ctrl+k", "toggle", "Toggle palette", show=False),
        ]

        def __init__(
            self,
            controller: PaletteController,
            *,
            ascii_only: bool = False,
            renderer: Optional[PaletteRenderer] = None,
            **kwargs: Any,
        ) -> None:
            super().__init__(**kwargs)
            self.controller = controller
            self.ascii_only = ascii_only
            self.renderer = renderer or PaletteRenderer(ascii_only=ascii_only)
            self._last_size: tuple[int, int] = (80, 24)

        def on_mount(self) -> None:
            self.focus()

        def on_resize(self, event: Any) -> None:
            size = getattr(event, "size", None)
            if size is not None:
                self._last_size = (int(size.width), int(size.height))
            self.refresh()

        def render(self) -> Any:
            width, height = self._last_size
            return self.renderer.render(
                self.controller.state,
                self.controller.preview(),
                width=width,
                height=height,
            )

        def on_key(self, event: Any) -> None:
            key = _normalize_textual_key(str(getattr(event, "key", "")))
            if self.controller.state.argument_prompt is not None:
                handled = _handle_prompt_key(self.controller, event, key)
                if handled:
                    event.stop()
                    self.refresh()
                return
            if self.controller.handle_key(key):
                event.stop()
                self.refresh()

        def on_click(self, event: Any) -> None:
            # Row hit-testing is delegated through the controller using row ids
            # supplied by the host status/geometry when available.
            state = self.controller.state
            if state.confirm is not None:
                self.controller.confirm_pending(False)
                self.refresh()
                event.stop()
                return
            offset = int(getattr(event, "y", 0) or 0)
            page = max(1, int(state.page_size))
            if offset < 0:
                self.controller.close()
            elif 0 <= offset < len(state.matches):
                self.controller.handle_mouse("row_click", min(offset, page - 1))
            self.refresh()

        def action_close(self) -> None:
            self.controller.close()
            self.refresh()

        def action_toggle(self) -> None:
            self.controller.toggle()
            self.refresh()


else:

    class CommandPaletteModal:  # type: ignore[no-redef]
        """Placeholder raised when Textual is unavailable."""

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            raise RuntimeError(
                "Textual is not installed; use PaletteSession or the plain renderer. "
                f"Import error: {TEXTUAL_IMPORT_ERROR}"
            )


def _normalize_textual_key(key: str) -> str:
    aliases = {
        "escape": "Esc",
        "esc": "Esc",
        "enter": "Enter",
        "tab": "Tab",
        "shift+tab": "Shift-Tab",
        "shift-tab": "Shift-Tab",
        "up": "Up",
        "down": "Down",
        "pageup": "PageUp",
        "pagedown": "PageDown",
        "home": "Home",
        "end": "End",
        "backspace": "Backspace",
        "delete": "Delete",
        "ctrl+k": "Ctrl-K",
        "ctrl+u": "Ctrl-U",
        "ctrl+p": "Ctrl-P",
        "ctrl+n": "Ctrl-N",
        "ctrl+q": "Ctrl-Q",
        "ctrl+c": "Ctrl-C",
        "space": " ",
        "colon": ":",
        "question_mark": "?",
    }
    lowered = key.lower()
    if lowered in aliases:
        return aliases[lowered]
    if len(key) == 1:
        return key
    return key


def _handle_prompt_key(controller: PaletteController, event: Any, key: str) -> bool:
    prompt = controller.state.argument_prompt
    if prompt is None:
        return False
    if key == "Esc":
        controller.cancel_pending()
        return True
    if key == "Enter":
        controller.submit_arguments()
        return True
    if key == "Tab":
        names = [field.name for field in prompt.fields]
        if names and prompt.focus_field in names:
            index = (names.index(prompt.focus_field) + 1) % len(names)
            prompt.focus_field = names[index]
        return True
    if key == "Backspace":
        value = str(prompt.values.get(prompt.focus_field, ""))
        prompt.values[prompt.focus_field] = value[:-1]
        return True
    char = getattr(event, "character", None)
    if char is None and len(key) == 1 and key.isprintable():
        char = key
    if char and len(str(char)) == 1 and str(char).isprintable():
        current = str(prompt.values.get(prompt.focus_field, ""))
        prompt.values[prompt.focus_field] = current + str(char)
        return True
    return False


def build_palette_widget(controller: PaletteController, *, ascii_only: bool = False) -> Any:
    """Create a Textual modal when available, otherwise return a session."""

    if TEXTUAL_AVAILABLE:
        return CommandPaletteModal(controller, ascii_only=ascii_only)
    return PaletteSession(controller, ascii_only=ascii_only)


def launch_palette(
    controller: PaletteController,
    *,
    prefix: str = "",
    input_fn: Callable[[str], str] = input,
    print_fn: Callable[[str], Any] = print,
    ascii_only: bool = False,
    width: int = 80,
    height: int = 24,
) -> PaletteState:
    """Plain interactive fallback when Textual is unavailable.

    Reads one command line at a time: empty input runs the highlighted row,
    ``:`` prefix enters command mode, ``q`` closes.  The controller remains
    the single source of truth so a later TUI mount sees the same history.
    """

    controller.open(prefix=prefix)
    render = lambda: format_palette_plain(
        controller.state,
        controller.preview(),
        width=width,
        height=height,
        ascii_only=ascii_only,
    )
    while controller.state.open:
        print_fn(render())
        try:
            raw = input_fn("palette> ")
        except (EOFError, KeyboardInterrupt):
            controller.cancel()
            break
        line = str(raw)
        if line in ("q", "quit"):
            controller.cancel()
            break
        if line == "":
            controller.execute_selected()
            continue
        if line.startswith(":"):
            controller.set_query(line)
            continue
        controller.set_query(line)
    return controller.state


__all__ = [
    "CommandPaletteModal",
    "KEY_TO_TEXTUAL_ACTION",
    "PALETTE_BINDINGS",
    "PaletteSession",
    "TEXTUAL_AVAILABLE",
    "TEXTUAL_IMPORT_ERROR",
    "build_palette_widget",
    "launch_palette",
]
