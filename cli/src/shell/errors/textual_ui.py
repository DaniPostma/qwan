"""Textual error and crash screens for the QWAN TUI.

The module imports Textual at module load time; :mod:`shell.errors` exposes
the screen classes lazily so non-TUI commands keep working when Textual is
not installed.
"""

from __future__ import annotations

from typing import Any, Optional, Union

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Static

from .box import DEFAULT_THEME, ErrorTheme, build_error_box
from .diagnostics import DiagnosticBundle
from .models import QwanError
from .renderers import PlainRenderer
from .source import SnippetView
from .stack import StackTraceData, stacktrace_from_exception


class ErrorScreen(ModalScreen[Optional[str]]):
    """Modal screen showing a pretty structured error inside a Textual app."""

    DEFAULT_CSS = """
    ErrorScreen {
        align: center middle;
    }
    ErrorScreen > VerticalScroll {
        width: 92%;
        height: 78%;
        border: round $error;
        background: $surface;
        padding: 1 2;
    }
    ErrorScreen #error-title {
        text-style: bold;
        margin-bottom: 1;
    }
    ErrorScreen #error-body {
        height: auto;
    }
    ErrorScreen > Horizontal {
        width: 92%;
        height: auto;
        align-horizontal: right;
        margin-top: 1;
    }
    ErrorScreen Button {
        margin-left: 1;
    }
    """

    BINDINGS = [
        Binding("c", "copy_details", "Copy details", show=True),
        Binding("d", "toggle_details", "Details", show=True),
        Binding("escape", "dismiss_screen", "Dismiss", show=True),
        Binding("q", "quit_app", "Quit", show=False),
    ]

    def __init__(
        self,
        error: Union[QwanError, BaseException],
        *,
        stack: Any = None,
        source_text: Optional[str] = None,
        snippet: Optional[SnippetView] = None,
        show_details: bool = False,
        title: Optional[str] = None,
        theme: Optional[ErrorTheme] = None,
        max_frames: int = 10,
        hide_library: bool = True,
        allow_quit: bool = True,
        allow_dismiss: bool = True,
        allow_copy: bool = True,
        diagnostics: Optional[DiagnosticBundle] = None,
    ) -> None:
        super().__init__()
        if isinstance(error, QwanError):
            self.error = error
        else:
            self.error = QwanError.from_exception(error)
            if stack is None:
                stack = stacktrace_from_exception(error)
        self._stack = stack
        self._source_text = source_text
        self._snippet = snippet
        self._details_visible = bool(show_details)
        self._theme = theme or DEFAULT_THEME
        self._max_frames = max_frames
        self._hide_library = hide_library
        self._allow_quit = allow_quit
        self._allow_dismiss = allow_dismiss
        self._allow_copy = allow_copy
        self._diagnostics = diagnostics
        self._screen_title = title or self._default_title()

    def _default_title(self) -> str:
        severity = (self.error.severity.value if self.error.severity else "error").upper()
        return f"QWAN {severity} [{self.error.code}]"

    def _build_renderable(self) -> Any:
        stack = self._stack if self._details_visible else None
        return build_error_box(
            self.error,
            theme=self._theme,
            snippet=self._snippet,
            source_text=self._source_text,
            stack=stack,
            max_frames=self._max_frames,
            hide_library=self._hide_library,
            load_source=True,
        )

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="error-scroll"):
            yield Static(self._screen_title, id="error-title")
            yield Static(self._build_renderable(), id="error-body")
        with Horizontal(id="error-actions"):
            if self._allow_copy:
                yield Button("Copy details", id="error-copy", variant="primary")
            if self._allow_quit:
                yield Button("Quit", id="error-quit", variant="error")
            if self._allow_dismiss:
                yield Button("Dismiss", id="error-dismiss")

    def on_mount(self) -> None:
        selector = "#error-copy" if self._allow_copy else (
            "#error-dismiss" if self._allow_dismiss else "#error-quit"
        )
        try:
            self.query_one(selector, Button).focus()
        except Exception:
            pass

    def on_button_pressed(self, event: Button.Pressed) -> None:
        button_id = getattr(event.button, "id", None)
        if button_id == "error-copy":
            self.action_copy_details()
        elif button_id == "error-quit":
            self.action_quit_app()
        elif button_id == "error-dismiss":
            self.action_dismiss_screen()
        event.stop()

    # ----------------------------------------------------------------- actions
    def copy_text(self) -> str:
        stack = self._stack if self._details_visible else self._stack
        renderer = PlainRenderer(
            show_source=True,
            show_stack=True,
            show_docs=True,
            show_hints=True,
            show_context=True,
            max_frames=self._max_frames,
            hide_library=self._hide_library,
            load_source=False,
        )
        parts = [
            renderer.render(
                self.error,
                source_text=self._source_text,
                snippet=self._snippet,
                stack=stack,
            )
        ]
        if self._diagnostics is not None:
            parts.append("")
            parts.append(self._diagnostics.to_text())
        return "\n".join(parts).rstrip() + "\n"

    def action_copy_details(self) -> None:
        text = self.copy_text()
        copied = False
        try:
            copy_method = getattr(self.app, "copy_to_clipboard", None)
            if callable(copy_method):
                copy_method(text)
                copied = True
        except Exception:
            copied = False
        try:
            notify = getattr(self.app, "notify", None)
            if callable(notify):
                if copied:
                    notify("Error details copied to the clipboard.", severity="information")
                else:
                    self._detail_message = text
                    notify("Clipboard unavailable; details were not copied.", severity="warning")
        except Exception:
            pass

    def action_toggle_details(self) -> None:
        self._details_visible = not self._details_visible
        try:
            body = self.query_one("#error-body", Static)
            body.update(self._build_renderable())
        except Exception:
            pass

    def action_dismiss_screen(self) -> None:
        try:
            self.dismiss(None)
        except Exception:
            pass

    def action_quit_app(self) -> None:
        try:
            self.app.exit(1)
        except Exception:
            try:
                self.app.exit()
            except Exception:
                pass


class CrashScreen(ErrorScreen):
    """Full crash screen for uncaught exceptions, with stack shown upfront."""

    def __init__(
        self,
        exception: BaseException,
        *,
        title: Optional[str] = None,
        diagnostics: Optional[DiagnosticBundle] = None,
        stack: Any = None,
        **kwargs: Any,
    ) -> None:
        if isinstance(exception, QwanError):
            error = exception
        else:
            error = QwanError.from_exception(exception)
        if stack is None:
            try:
                stack = stacktrace_from_exception(exception)
            except Exception:
                stack = None
        kwargs.setdefault("show_details", True)
        super().__init__(
            error,
            stack=stack,
            title=title or f"QWAN crashed: {type(exception).__name__}",
            diagnostics=diagnostics,
            **kwargs,
        )

    @classmethod
    def from_exception(
        cls,
        exception: BaseException,
        **kwargs: Any,
    ) -> "CrashScreen":
        return cls(exception, **kwargs)


def push_crash_screen(
    app: Any,
    exception: BaseException,
    *,
    diagnostics: Optional[DiagnosticBundle] = None,
    **kwargs: Any,
) -> CrashScreen:
    """Push a :class:`CrashScreen` onto a running Textual app."""
    screen = CrashScreen(exception, diagnostics=diagnostics, **kwargs)
    app.push_screen(screen)
    return screen


def push_error_screen(
    app: Any,
    error: Union[QwanError, BaseException],
    *,
    diagnostics: Optional[DiagnosticBundle] = None,
    **kwargs: Any,
) -> ErrorScreen:
    """Push an :class:`ErrorScreen` onto a running Textual app."""
    screen = ErrorScreen(error, diagnostics=diagnostics, **kwargs)
    app.push_screen(screen)
    return screen


__all__ = [
    "ErrorScreen",
    "CrashScreen",
    "push_error_screen",
    "push_crash_screen",
]
