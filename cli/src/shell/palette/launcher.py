"""Convenience launcher: interactive Textual palette or non-interactive fallback."""

from __future__ import annotations

import os
import sys
from typing import Any

from .dispatch import CommandDispatcher
from .models import CommandContext, PaletteOutcome
from .render import PaletteRenderer, RICH_AVAILABLE
from .registry import CommandRegistry
from .theme import PaletteTheme, resolve_theme
from .widget import (
    TEXTUAL_AVAILABLE,
    CommandPaletteModal,
    palette_app_bindings,
)

__all__ = ["launch_palette", "interactive_available"]


def _env_disabled(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


def _is_tty(stream: Any) -> bool:
    try:
        return bool(stream.isatty())
    except Exception:
        return False


def interactive_available() -> bool:
    if not TEXTUAL_AVAILABLE:
        return False
    if _env_disabled("QWAN_NO_TUI") or _env_disabled("QWAN_CI") or _env_disabled("CI"):
        return False
    if os.environ.get("TERM", "").strip().lower() == "dumb":
        return False
    return _is_tty(sys.stdin) and _is_tty(sys.stdout)


def launch_palette(
    registry: CommandRegistry,
    *,
    query: str = "",
    interactive: bool | None = None,
    console: Any = None,
    width: int = 88,
    height: int = 26,
    selected: int = 0,
    preview: bool = True,
    execute_selected: bool = False,
    theme: PaletteTheme | None = None,
    context: CommandContext | None = None,
    trigger: str = "ctrl-k",
    dispatcher: CommandDispatcher | None = None,
    **modal_kwargs: Any,
) -> PaletteOutcome | None:
    """Open the palette interactively or render the non-interactive fallback.

    * Interactive mode (TTY + Textual installed, unless disabled) pushes the
      modal on a minimal host app and returns the selected/executed outcome.
    * Non-interactive mode renders a Rich/plain snapshot to *console* (stdout
      by default) and returns ``None`` unless ``execute_selected=True``, in
      which case the selected command is dispatched synchronously and the
      resulting :class:`PaletteOutcome` is returned.
    """
    if interactive is None:
        interactive = interactive_available()
    if dispatcher is None:
        dispatcher = CommandDispatcher(registry)
    if context is None:
        context = CommandContext()
    resolved_theme = theme or resolve_theme()

    if interactive and TEXTUAL_AVAILABLE:
        try:
            from textual.app import App  # type: ignore
        except Exception:
            interactive = False
        else:
            class PaletteHostApp(App):  # type: ignore[misc]
                BINDINGS = palette_app_bindings()

                def __init__(self) -> None:
                    super().__init__()
                    self.outcome: PaletteOutcome | None = None
                    self._modal_opened = False

                def on_mount(self) -> None:
                    self._open_modal()

                def action_open_command_palette(self) -> None:
                    self._open_modal()

                def _open_modal(self) -> None:
                    if self._modal_opened:
                        return
                    self._modal_opened = True
                    modal = CommandPaletteModal(
                        registry,
                        dispatcher=dispatcher,
                        context=context,
                        query=query,
                        trigger=trigger,
                        theme=resolved_theme,
                        **modal_kwargs,
                    )
                    try:
                        self.push_screen(modal, self._on_result)
                    except TypeError:
                        self.push_screen(modal)

                def _on_result(self, outcome: PaletteOutcome | None) -> None:
                    self.outcome = outcome
                    try:
                        self.exit(outcome)
                    except Exception:
                        pass

            try:
                PaletteHostApp.CSS = resolved_theme.textual_css()
            except Exception:
                pass
            app = PaletteHostApp()
            try:
                result = app.run()
            except Exception:
                if not _is_tty(sys.stdout):
                    interactive = False
                else:
                    raise
            else:
                if app.outcome is not None:
                    return app.outcome
                if isinstance(result, PaletteOutcome):
                    return result
                return None

    # Non-interactive fallback.
    renderer = PaletteRenderer(
        registry,
        theme=resolved_theme,
        console=console,
        width=width,
        height=height,
        context=context,
        preview=preview,
    )
    if dispatcher is not None:
        renderer.controller.dispatcher = dispatcher
    rendered = renderer.render(
        query,
        selected=selected,
        show_preview=preview,
    )
    if not execute_selected:
        return None
    controller = renderer.controller
    command = controller.selected_command
    if command is None:
        return None
    outcome = controller.dispatcher.execute_sync(
        command,
        controller.state.argument_text,
        context=context,
    )
    return PaletteOutcome(
        command=command,
        arguments=tuple(outcome.arguments),
        raw_query=controller.state.query,
        result=outcome,
        executed=True,
    )
