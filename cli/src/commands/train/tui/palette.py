"""In-app command palette and help overlays.

The dashboard ships a self-contained command palette (``Ctrl+P``) that works
with every Textual version and exposes :class:`PaletteCommand` entries so the
shell's command palette (A09) can enumerate the same actions.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, List, Optional, Sequence

from rich.console import Group, RenderableType
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from textual.binding import Binding
from textual.screen import ModalScreen
from textual.widget import Widget

from .models import truncate
from .theme import DEFAULT_THEME, Theme


@dataclass
class PaletteCommand:
    """One command exposed in the palette."""

    label: str
    callback: Callable[[], None]
    description: str = ""
    shortcut: str = ""
    keywords: Sequence[str] = field(default_factory=tuple)
    category: str = "Training"

    def matches(self, query: str) -> bool:
        if not query:
            return True
        haystack = " ".join(
            [self.label, self.description, self.shortcut, self.category, *self.keywords]
        ).lower()
        tokens = [token for token in query.lower().split() if token]
        return all(token in haystack for token in tokens)


def _theme_of(widget: Widget) -> Theme:
    theme = getattr(widget.app, "qwan_theme", None)
    return theme if isinstance(theme, Theme) else DEFAULT_THEME


class CommandPaletteBody(Widget):
    """Modal body rendering the query, filtered command list, and hints."""

    can_focus = True

    def __init__(
        self,
        commands: Sequence[PaletteCommand],
        on_execute: Callable[[PaletteCommand], None],
        *,
        id: Optional[str] = None,
    ) -> None:
        super().__init__(id=id)
        self.commands = list(commands)
        self.on_execute = on_execute
        self.query = ""
        self.selected = 0

    def on_mount(self) -> None:
        self.focus()

    def _filtered(self) -> List[PaletteCommand]:
        return [command for command in self.commands if command.matches(self.query)]

    def _clamp_selection(self, filtered: Sequence[PaletteCommand]) -> None:
        if not filtered:
            self.selected = 0
        else:
            self.selected = max(0, min(len(filtered) - 1, self.selected))

    def on_key(self, event: object) -> None:
        key = str(getattr(event, "key", ""))
        character = getattr(event, "character", None)

        if key == "escape":
            self._stop(event)
            dismiss = getattr(self.screen, "dismiss", None)
            if callable(dismiss):
                dismiss(None)
            else:
                self.app.pop_screen()
            return
        if key in ("up", "down"):
            filtered = self._filtered()
            if filtered:
                delta = -1 if key == "up" else 1
                self.selected = (self.selected + delta) % len(filtered)
            self._stop(event)
            self.refresh()
            return
        if key == "enter":
            filtered = self._filtered()
            self._clamp_selection(filtered)
            if filtered:
                self.on_execute(filtered[self.selected])
            self._stop(event)
            return
        if key in ("backspace", "ctrl+h"):
            if self.query:
                self.query = self.query[:-1]
                self.selected = 0
                self.refresh()
            self._stop(event)
            return
        if key == "ctrl+u":
            self.query = ""
            self.selected = 0
            self._stop(event)
            self.refresh()
            return
        if character and len(character) == 1 and character.isprintable() and not (character in (" ", "\t") and key in ("space", "tab")):
            self.query += character
            self.selected = 0
            self._stop(event)
            self.refresh()
            return
        if key == "space":
            self.query += " "
            self.selected = 0
            self._stop(event)
            self.refresh()
            return

    @staticmethod
    def _stop(event: object) -> None:
        stop = getattr(event, "stop", None)
        if callable(stop):
            stop()
        prevent = getattr(event, "prevent_default", None)
        if callable(prevent):
            prevent()

    def _inner_size(self, fallback_width: int = 70, fallback_height: int = 18) -> tuple[int, int]:
        try:
            width = int(self.size.width)
            height = int(self.size.height)
        except Exception:
            width, height = 0, 0
        if width <= 0:
            width = fallback_width
        if height <= 0:
            height = fallback_height
        return max(20, width - 4), max(4, height - 2)

    def render(self) -> RenderableType:
        theme = _theme_of(self)
        width, height = self._inner_size()
        filtered = self._filtered()
        self._clamp_selection(filtered)

        query_line = Text(no_wrap=True, overflow="ellipsis")
        query_line.append("› ", style=f"bold {theme.accent}")
        if self.query:
            query_line.append(self.query, style=f"bold {theme.text}")
            query_line.append("▌", style=theme.accent)
        else:
            query_line.append("type to filter commands…", style=theme.dim)
            query_line.append("▌", style=theme.accent)
        query_line.append("  ")
        query_line.append(f"{len(filtered)}/{len(self.commands)}", style=theme.dim)

        divider = Text("─" * max(4, width), style=theme.border)
        lines: List[RenderableType] = [query_line, divider]

        visible = max(1, height - 4)
        if not filtered:
            lines.append(Text("No matching commands. Press Esc to close.", style=theme.dim))
        else:
            start = max(0, min(self.selected - visible + 1, len(filtered) - visible))
            end = min(len(filtered), start + visible)
            for index in range(start, end):
                command = filtered[index]
                selected = index == self.selected
                row = Text(no_wrap=True, overflow="ellipsis")
                row.append(" ▶ " if selected else "   ", style=f"bold {theme.border_focus}")
                row.append(f"{command.category:<9}", style=theme.dim)
                row.append(" ")
                row.append(truncate(command.label, max(10, width - 32)), style=f"bold {theme.text}" if selected else theme.text)
                if command.shortcut:
                    row.append("  ")
                    row.append(command.shortcut, style=theme.accent_alt)
                if selected:
                    plain_len = len(row.plain)
                    if plain_len < width:
                        row.append(" " * (width - plain_len))
                    row.stylize(f"on {theme.selection_bg}")
                lines.append(row)
                if selected and command.description and width >= 44:
                    desc = Text("     " + truncate(command.description, max(8, width - 7)), style=theme.dim)
                    lines.append(desc)

        lines.append(Text(""))
        hint = Text(
            "↑↓ select · Enter run · Esc close · type to search",
            style=theme.dim,
            no_wrap=True,
            overflow="ellipsis",
        )
        lines.append(hint)

        if len(lines) > height + 2:
            lines = lines[: height + 2]
        return Panel(
            Group(*lines),
            title=Text("Command palette", style=f"bold {theme.accent}"),
            title_align="left",
            border_style=theme.color("border_focus", theme.accent),
            style=f"on {theme.panel}",
            padding=(0, 1),
        )


class CommandPaletteScreen(ModalScreen):
    """Modal command palette opened with Ctrl+P."""

    DEFAULT_CSS = """
    CommandPaletteScreen {
        align: center middle;
        background: #000000;
    }
    #command-palette-body {
        width: 82%;
        max-width: 112;
        height: 68%;
        min-height: 18;
    }
    """

    def __init__(
        self,
        commands: Sequence[PaletteCommand],
        theme: Optional[Theme] = None,
        *,
        id: Optional[str] = None,
    ) -> None:
        super().__init__(id=id)
        self.commands = list(commands)
        self.theme = theme

    def compose(self):
        yield CommandPaletteBody(
            self.commands,
            self._execute,
            id="command-palette-body",
        )

    def _execute(self, command: PaletteCommand) -> None:
        self.dismiss(None)
        try:
            self.app.call_after_refresh(command.callback)
        except Exception:
            command.callback()


class HelpBody(Widget):
    """Dismiss-on-any-key help overlay with keybinding reference."""

    can_focus = True

    def __init__(
        self,
        bindings: Sequence[tuple[str, str]],
        *,
        title: str = "QWAN training dashboard — help",
        notes: Sequence[str] = (),
        id: Optional[str] = None,
    ) -> None:
        super().__init__(id=id)
        self.binding_rows = list(bindings)
        self.title = title
        self.notes = list(notes)

    def on_mount(self) -> None:
        self.focus()

    def on_key(self, event: object) -> None:
        for name in ("stop", "prevent_default"):
            method = getattr(event, name, None)
            if callable(method):
                method()
        dismiss = getattr(self.screen, "dismiss", None)
        if callable(dismiss):
            dismiss(None)
        else:
            self.app.pop_screen()

    def _inner_size(self, fallback_width: int = 66, fallback_height: int = 20) -> tuple[int, int]:
        try:
            width = int(self.size.width)
            height = int(self.size.height)
        except Exception:
            width, height = 0, 0
        if width <= 0:
            width = fallback_width
        if height <= 0:
            height = fallback_height
        return max(24, width - 4), max(6, height - 2)

    def render(self) -> RenderableType:
        theme = _theme_of(self)
        width, height = self._inner_size()
        table = Table.grid(expand=True, padding=(0, 1))
        table.add_column(style=f"bold {theme.accent}", no_wrap=True, width=12)
        table.add_column(style=theme.text, overflow="ellipsis")
        for key, description in self.binding_rows:
            table.add_row(Text(key, style=f"bold {theme.accent}"), Text(description, style=theme.text))

        lines: List[RenderableType] = [table]
        if self.notes:
            lines.append(Text(""))
            for note in self.notes:
                lines.append(Text("• " + note, style=theme.muted, overflow="ellipsis"))
        lines.append(Text(""))
        lines.append(Text("Press any key to close.", style=theme.dim))
        if len(lines) > height + 2:
            lines = lines[: height + 2]
        return Panel(
            Group(*lines),
            title=Text(self.title, style=f"bold {theme.accent}"),
            title_align="left",
            border_style=theme.color("border_focus", theme.accent),
            style=f"on {theme.panel}",
            padding=(0, 1),
        )


class HelpScreen(ModalScreen):
    """Modal help screen opened with ``?``."""

    DEFAULT_CSS = """
    HelpScreen {
        align: center middle;
        background: #000000;
    }
    #help-body {
        width: 76%;
        max-width: 96;
        height: 72%;
        min-height: 16;
    }
    """

    def __init__(
        self,
        bindings: Sequence[tuple[str, str]],
        *,
        title: str = "QWAN training dashboard — help",
        notes: Sequence[str] = (),
        id: Optional[str] = None,
    ) -> None:
        super().__init__(id=id)
        self.binding_rows = list(bindings)
        self.help_title = title
        self.notes = list(notes)

    def compose(self):
        yield HelpBody(
            self.binding_rows,
            title=self.help_title,
            notes=self.notes,
            id="help-body",
        )


__all__ = [
    "PaletteCommand",
    "CommandPaletteBody",
    "CommandPaletteScreen",
    "HelpBody",
    "HelpScreen",
]
