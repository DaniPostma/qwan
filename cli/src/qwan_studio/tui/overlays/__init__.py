"""Overlays: command palette, quick open, search, notifications, help, which-key,
command line. All are ModalScreen subclasses → focus trap + Esc pop for free."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Vertical, Horizontal
from textual.screen import ModalScreen
from textual.widgets import Input, Static, OptionList, Button, Label


class _BaseOverlay(ModalScreen):
    CSS = """
    OverlayPanel { width: 72; height: auto; border: round $studio-line-focus;
                   background: $studio-overlay; color: $foreground; }
    OverlayTitle { text-style: bold; color: $foreground; }
    OverlayBody { color: $foreground; height: auto; }
    OverlayFooter { height: 1; color: $studio-ink-muted; }
    """

    def compose(self) -> ComposeResult:
        yield Label("Overlay", id="title")


class CommandPaletteOverlay(_BaseOverlay):
    """Ctrl+P: registry-backed palette, grouped by category, detail strip with CLI twin."""

    def __init__(self, commands: list[dict] | None = None) -> None:
        super().__init__()
        self.commands = commands or []

    def compose(self) -> ComposeResult:
        with Vertical(id="palette"):
            yield Input(placeholder="> commands", id="palette-input")
            yield OptionList(id="palette-list")
            yield Static(id="palette-detail")
            yield Horizontal(
                Button("Cancel", id="palette-cancel"),
                Button("Run", id="palette-run", variant="primary"),
            )


class QuickOpenOverlay(_BaseOverlay):
    """Ctrl+O: fuzzy open with prefixes p:/r:/d:/b:/s:/:/f:."""

    def compose(self) -> ComposeResult:
        with Vertical(id="quick-open"):
            yield Input(placeholder="> b: compiled/qwan.qbin", id="quick-input")
            yield OptionList(id="quick-list")
            yield Static(id="quick-hint")


class SearchOverlay(_BaseOverlay):
    """Ctrl+Shift+F: workspace search grouped tree."""

    def compose(self) -> ComposeResult:
        with Vertical(id="search"):
            yield Input(placeholder="Search workspace", id="search-input")
            yield OptionList(id="search-list")
            yield Static(id="search-hint")


class NotificationCenterOverlay(_BaseOverlay):
    """Ctrl+N: slide-in panel grouped by day."""

    def compose(self) -> ComposeResult:
        with Vertical(id="notifications"):
            yield Static(id="notifications-list")
            yield Horizontal(
                Button("Clear read", id="notif-clear"),
                Button("Close", id="notif-close"),
            )


class HelpOverlay(_BaseOverlay):
    """?: generated from the command registry, searchable."""

    def compose(self) -> ComposeResult:
        with Vertical(id="help"):
            yield Input(placeholder="Search help", id="help-search")
            yield Static(id="help-body")
            yield Static(id="help-footer")


class WhichKey(_BaseOverlay):
    """Bottom-center popup for pending chords."""

    def __init__(self, options: list[tuple[str, str, str]] | None = None) -> None:
        super().__init__()
        self.options = options or []

    def compose(self) -> ComposeResult:
        with Vertical(id="which-key"):
            yield Static(id="which-key-prefix")
            yield OptionList(id="which-key-list")


class CommandLineOverlay(_BaseOverlay):
    """:` CLI grammar overlay with autocomplete from the registry."""

    def compose(self) -> ComposeResult:
        with Vertical(id="command-line"):
            yield Input(placeholder=": ", id="command-input")
            yield Static(id="command-hint")
