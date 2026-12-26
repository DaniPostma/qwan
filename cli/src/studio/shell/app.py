"""Textual front-end for the Studio shell.

Textual is optional: when the package is not installed the module still
imports, exposing ``TEXTUAL_AVAILABLE = False`` and a placeholder
:class:`ShellApp` that raises a clear error when instantiated.  The CLI selects
the plain or Rich renderer in that case.
"""

from __future__ import annotations

from typing import Any, Optional

from .models import ScreenKind
from .screens import ShellEngine

TEXTUAL_AVAILABLE = True
TEXTUAL_IMPORT_ERROR = ""

try:
    from textual.app import App, ComposeResult
    from textual.binding import Binding
    from textual.events import Key, Resize
    from textual.screen import Screen
    from textual.widget import Widget
except Exception as exc:  # pragma: no cover - exercised only without Textual
    TEXTUAL_AVAILABLE = False
    TEXTUAL_IMPORT_ERROR = str(exc)


def rich_available() -> bool:
    try:
        import rich  # noqa: F401

        return True
    except Exception:
        return False


def normalize_key(key: str) -> str:
    """Map Textual key names to the shell's canonical key notation."""

    raw = str(key)
    aliases = {
        "escape": "Esc",
        "esc": "Esc",
        "enter": "Enter",
        "tab": "Tab",
        "shift+tab": "Shift-Tab",
        "backspace": "Backspace",
        "delete": "Delete",
        "up": "Up",
        "down": "Down",
        "left": "Left",
        "right": "Right",
        "home": "Home",
        "end": "End",
        "pageup": "PageUp",
        "pagedown": "PageDown",
        "space": " ",
        "ctrl+k": "Ctrl-K",
        "ctrl+q": "Ctrl-Q",
        "ctrl+c": "Ctrl-C",
        "ctrl+b": "Ctrl-B",
        "ctrl+r": "Ctrl-R",
        "ctrl+l": "Ctrl-L",
        "ctrl+a": "Ctrl-A",
        "ctrl+e": "Ctrl-E",
        "ctrl+u": "Ctrl-U",
        "ctrl+w": "Ctrl-W",
        "ctrl+backslash": "Ctrl-\\",
        "ctrl+p": "Ctrl-P",
        "ctrl+n": "Ctrl-N",
        "f1": "F1",
        "f2": "F2",
        "f8": "F8",
    }
    lowered = raw.lower()
    if lowered in aliases:
        return aliases[lowered]
    if lowered.startswith("alt+") and len(lowered) == 5:
        return "Alt-" + lowered[4:]
    if len(raw) == 1:
        return raw
    if lowered in ("question_mark", "question"):
        return "?"
    if lowered == "colon":
        return ":"
    if lowered == "slash":
        return "/"
    return raw


if TEXTUAL_AVAILABLE:

    class ShellFrame(Widget):
        """Single canvas-backed widget rendering the full shell frame."""

        can_focus = True

        def __init__(self, engine: ShellEngine, **kwargs: Any) -> None:
            super().__init__(**kwargs)
            self.engine = engine
            self._last_size: tuple[int, int] = (0, 0)

        def on_mount(self) -> None:
            self.focus()

        def render(self) -> Any:
            size = self.size
            width = size.width or self.engine.width
            height = size.height or self.engine.height
            self._last_size = (width, height)
            return self.engine.render_canvas(width, height).to_rich()

        def on_resize(self, event: Resize) -> None:
            self.refresh()

        def refresh_shell(self) -> None:
            self.refresh()

    class ShellScreen(Screen):
        """Screen hosting the shell frame (overlays are drawn in-canvas)."""

        def __init__(self, engine: ShellEngine, **kwargs: Any) -> None:
            super().__init__(**kwargs)
            self.engine = engine
            self.frame: Optional[ShellFrame] = None

        def compose(self) -> ComposeResult:
            self.frame = ShellFrame(self.engine, id="shell-frame")
            yield self.frame

        def on_mount(self) -> None:
            if self.frame is not None:
                self.frame.focus()

    class ShellApp(App):
        """Standalone Textual application for QWAN Studio shell."""

        TITLE = "QWAN Studio"
        SUB_TITLE = "Terminal workspace"
        ENABLE_COMMAND_PALETTE = False
        CSS = """
        Screen {
            layout: vertical;
            margin: 0;
            padding: 0;
            background: $background;
            color: $foreground;
        }
        ShellFrame {
            width: 100%;
            height: 100%;
            background: $background;
            color: $foreground;
        }
        """

        def __init__(
            self,
            engine: Optional[ShellEngine] = None,
            *,
            engine_kwargs: Optional[dict[str, Any]] = None,
            **kwargs: Any,
        ) -> None:
            super().__init__(**kwargs)
            self.engine = engine or ShellEngine(**(engine_kwargs or {}))
            self._tick_timer: Any = None

        def compose(self) -> ComposeResult:
            yield ShellScreen(self.engine)

        def on_mount(self) -> None:
            self._apply_theme_variables()
            if not self.engine.motion.reduced:
                self._tick_timer = self.set_interval(0.25, self._tick)
            self.refresh_shell()

        def _apply_theme_variables(self) -> None:
            try:
                for key, value in self.engine.themes.current.textual_variables().items():
                    try:
                        self.styles.set_variable(key, value)
                    except Exception:
                        continue
            except Exception:
                return

        def _tick(self) -> None:
            dismissed = self.engine.tick()
            if dismissed:
                self.refresh_shell()

        def refresh_shell(self) -> None:
            try:
                frame = self.query_one(ShellFrame)
                frame.refresh_shell()
            except Exception:
                try:
                    self.refresh()
                except Exception:
                    return

        async def on_key(self, event: Key) -> None:
            key = normalize_key(event.key)
            handled = self.engine.handle_key(key)
            if self.engine.quit_requested:
                self.exit()
                return
            if handled:
                event.stop()
                self.refresh_shell()

        def action_quit(self) -> None:
            self.engine.request_quit()
            if self.engine.quit_requested:
                self.exit()

else:

    class ShellFrame:  # type: ignore[no-redef]
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            raise RuntimeError(
                "Textual is not installed; install textual to use ShellApp "
                f"({TEXTUAL_IMPORT_ERROR})"
            )

    class ShellScreen:  # type: ignore[no-redef]
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            raise RuntimeError("Textual is not installed")

    class ShellApp:  # type: ignore[no-redef]
        """Placeholder when Textual is unavailable."""

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            raise RuntimeError(
                "Textual is not installed; use the plain or Rich renderer "
                f"({TEXTUAL_IMPORT_ERROR})"
            )


def create_app(engine: Optional[ShellEngine] = None, **engine_kwargs: Any) -> Any:
    """Construct a :class:`ShellApp`, raising if Textual is unavailable."""

    if not TEXTUAL_AVAILABLE:
        raise RuntimeError(f"Textual is not available: {TEXTUAL_IMPORT_ERROR}")
    return ShellApp(engine, engine_kwargs=engine_kwargs)


def run_textual(engine: Optional[ShellEngine] = None, **engine_kwargs: Any) -> bool:
    """Run the Textual app; returns True when it ran, False if unavailable."""

    if not TEXTUAL_AVAILABLE:
        return False
    app = ShellApp(engine, engine_kwargs=engine_kwargs)
    app.run()
    return True


__all__ = [
    "ShellApp",
    "ShellFrame",
    "ShellScreen",
    "TEXTUAL_AVAILABLE",
    "create_app",
    "normalize_key",
    "rich_available",
    "run_textual",
]
