"""Modal overlays for ``qwan studio``: command palette, model picker, help."""
from __future__ import annotations

import inspect
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Input, ListView, ListItem, Static
from rich.markup import escape

from .constants import TAB_DESCRIPTIONS, TAB_LABELS, TAB_SHORTCUTS, TABS
from .discovery import ModelCandidate
from .views import _human_size, _short_path, _time_ago

CLEAR_MODEL = "__qwan_clear_model__"


@dataclass(frozen=True)
class PaletteCommand:
    id: str
    title: str
    category: str = "Command"
    subtitle: str = ""
    shortcut: str = ""
    keywords: str = ""

    def haystack(self) -> str:
        return " ".join((self.id, self.title, self.category, self.subtitle, self.keywords)).lower()


def _command_label(cmd: PaletteCommand) -> str:
    parts = [f"[bold]{escape(cmd.title)}[/bold]"]
    if cmd.subtitle:
        parts.append(f"[dim]{escape(cmd.subtitle)}[/dim]")
    parts.append(f"[dim]· {escape(cmd.category)}[/dim]")
    if cmd.shortcut:
        parts.append(f"  [dim]{escape(cmd.shortcut)}[/dim]")
    return "  ".join(parts)


class CommandPalette(ModalScreen):
    """Keyboard-first command palette overlay (Ctrl+P)."""

    BINDINGS = [Binding("escape", "close_palette", "Close", show=False)]

    def __init__(self, commands: list[PaletteCommand], **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._commands = list(commands)
        self._filtered: list[PaletteCommand] = list(commands)

    def compose(self) -> ComposeResult:
        with Vertical(id="palette-dialog", classes="overlay-dialog"):
            yield Static("[bold]Command palette[/bold]  [dim]type to filter[/dim]", classes="dialog-title")
            yield Input(placeholder="Type a command, tab or action...", id="palette-input")
            yield ListView(id="palette-list")
            yield Static(
                "Up/Down move · Enter run · Esc close", classes="dialog-hint"
            )

    async def on_mount(self) -> None:
        await self._refresh_list("")
        try:
            self.query_one("#palette-input", Input).focus()
        except Exception:
            pass

    async def _refresh_list(self, query: str) -> None:
        tokens = [token for token in query.lower().split() if token]
        if not tokens:
            filtered = list(self._commands)
        else:
            scored: list[tuple[int, int, PaletteCommand]] = []
            for order, cmd in enumerate(self._commands):
                haystack = cmd.haystack()
                if not all(token in haystack for token in tokens):
                    continue
                title = cmd.title.lower()
                score = 0
                if title.startswith(tokens[0]):
                    score -= 2
                elif tokens[0] in title:
                    score -= 1
                scored.append((score, order, cmd))
            scored.sort(key=lambda entry: (entry[0], entry[1]))
            filtered = [entry[2] for entry in scored]
        self._filtered = filtered
        list_view = self.query_one("#palette-list", ListView)
        cleared = list_view.clear()
        if inspect.isawaitable(cleared):
            await cleared
        if not filtered:
            await list_view.mount(
                ListItem(Static("[dim]No matching commands[/dim]"), id="palette-empty")
            )
            return
        for index, cmd in enumerate(filtered):
            await list_view.mount(
                ListItem(Static(_command_label(cmd)), id=f"palette-item-{index}")
            )
        try:
            list_view.index = 0
        except Exception:
            pass

    async def on_input_changed(self, event: Input.Changed) -> None:
        await self._refresh_list(event.value)

    def _run_index(self, index: int) -> None:
        if 0 <= index < len(self._filtered):
            self.dismiss(self._filtered[index].id)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        event.stop()
        try:
            list_view = self.query_one("#palette-list", ListView)
            index = list_view.index if list_view.index is not None else 0
        except Exception:
            index = 0
        self._run_index(index if index >= 0 else 0)

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        item_id = event.item.id or ""
        if item_id.startswith("palette-item-"):
            event.stop()
            try:
                self._run_index(int(item_id.rsplit("-", 1)[1]))
            except ValueError:
                return

    async def on_key(self, event: Any) -> None:
        if event.key in ("up", "down", "pageup", "pagedown"):
            try:
                list_view = self.query_one("#palette-list", ListView)
            except Exception:
                return
            if not self._filtered:
                return
            current = list_view.index if list_view.index is not None else 0
            step = {"up": -1, "down": 1, "pageup": -5, "pagedown": 5}[event.key]
            target = max(0, min(len(self._filtered) - 1, current + step))
            try:
                list_view.index = target
            except Exception:
                pass
            event.prevent_default()
            event.stop()

    def action_close_palette(self) -> None:
        self.dismiss(None)


class ModelPicker(ModalScreen):
    """Searchable model artifact picker overlay (Ctrl+O)."""

    BINDINGS = [Binding("escape", "close_picker", "Close", show=False)]

    def __init__(
        self,
        candidates: list[ModelCandidate],
        workspace: Path,
        current_model: str | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self._all = list(candidates)
        self._workspace = workspace
        self._current = current_model
        self._filtered: list[ModelCandidate] = []

    def compose(self) -> ComposeResult:
        with Vertical(id="model-picker-dialog", classes="overlay-dialog"):
            yield Static(
                "[bold]Model picker[/bold]  [dim]select a local model artifact or type a path[/dim]",
                classes="dialog-title",
            )
            yield Input(
                placeholder="Filter models or type a path (Enter selects, Esc closes)",
                id="model-picker-input",
            )
            yield ListView(id="model-picker-list")
            yield Static(
                f"Workspace: {escape(str(self._workspace))}  ·  "
                "Up/Down move · Enter select · Esc close",
                classes="dialog-hint",
            )

    async def on_mount(self) -> None:
        await self._refresh_list("")
        try:
            self.query_one("#model-picker-input", Input).focus()
        except Exception:
            pass

    def _typed_path(self, query: str) -> ModelCandidate | None:
        raw = query.strip()
        if not raw:
            return None
        path = Path(raw).expanduser()
        if not path.is_absolute():
            path = self._workspace / path
        try:
            if not path.exists():
                return None
            resolved = str(path.resolve())
        except OSError:
            return None
        if not path.is_file():
            return None
        return ModelCandidate(
            path=resolved,
            title=f"Use path: {resolved}",
            kind="path entry",
            source="typed",
        )

    async def _refresh_list(self, query: str) -> None:
        tokens = [token for token in query.lower().split() if token]
        if not tokens:
            filtered = list(self._all)
        else:
            filtered = []
            for candidate in self._all:
                haystack = f"{candidate.title} {candidate.path} {candidate.kind} {candidate.source}".lower()
                if all(token in haystack for token in tokens):
                    filtered.append(candidate)
        typed = self._typed_path(query)
        if typed is not None and all(c.path != typed.path for c in filtered):
            filtered.insert(0, typed)
        if self._current and not tokens and all(c.path != CLEAR_MODEL for c in filtered):
            filtered.append(
                ModelCandidate(
                    path=CLEAR_MODEL,
                    title="Clear current model selection",
                    kind="action",
                    source="action",
                )
            )
        self._filtered = filtered

        list_view = self.query_one("#model-picker-list", ListView)
        cleared = list_view.clear()
        if inspect.isawaitable(cleared):
            await cleared
        if not filtered:
            if self._all:
                message = "[dim]No models match the filter. Type a full path to use a file.[/dim]"
            else:
                message = (
                    "[dim]No local model artifacts found in the workspace or QWAN home. "
                    "Compile a model first (qwan compile --help) or type an existing file path.[/dim]"
                )
            await list_view.mount(ListItem(Static(message), id="model-empty"))
            return
        index = 0
        if self._current and not query:
            for candidate in filtered:
                if candidate.path == self._current:
                    break
                index += 1
            if index >= len(filtered):
                index = 0
        for position, candidate in enumerate(filtered):
            if candidate.path == CLEAR_MODEL:
                label = f"[bold]{escape(candidate.title)}[/bold]  [dim]unset active model[/dim]"
            elif candidate.source == "typed":
                label = f"[bold]{escape(candidate.title)}[/bold]"
            else:
                exists = Path(candidate.path).exists()
                marker = "" if exists else " [red](missing)[/red]"
                current = " [green]current[/green]" if candidate.path == self._current else ""
                size = _human_size(candidate.size) if candidate.size else "unknown size"
                modified = _time_ago(candidate.modified) if candidate.modified else "unknown time"
                label = (
                    f"[bold]{escape(candidate.title)}[/bold]{current}  "
                    f"[dim]{escape(candidate.kind)} · {size} · {modified} · "
                    f"{escape(_short_path(candidate.path, self._workspace))}[/dim]{marker}"
                )
            await list_view.mount(
                ListItem(Static(label), id=f"model-item-{position}")
            )
        try:
            list_view.index = index
        except Exception:
            pass

    async def on_input_changed(self, event: Input.Changed) -> None:
        await self._refresh_list(event.value)

    def _choose_index(self, index: int) -> None:
        if 0 <= index < len(self._filtered):
            self.dismiss(self._filtered[index].path)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        event.stop()
        if self._filtered:
            try:
                list_view = self.query_one("#model-picker-list", ListView)
                index = list_view.index if list_view.index is not None else 0
            except Exception:
                index = 0
            self._choose_index(index if index >= 0 else 0)
            return
        typed = self._typed_path(event.value)
        if typed is not None:
            self.dismiss(typed.path)

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        item_id = event.item.id or ""
        if item_id.startswith("model-item-"):
            event.stop()
            try:
                self._choose_index(int(item_id.rsplit("-", 1)[1]))
            except ValueError:
                return

    async def on_key(self, event: Any) -> None:
        if event.key in ("up", "down", "pageup", "pagedown"):
            try:
                list_view = self.query_one("#model-picker-list", ListView)
            except Exception:
                return
            if not self._filtered:
                return
            current = list_view.index if list_view.index is not None else 0
            step = {"up": -1, "down": 1, "pageup": -5, "pagedown": 5}[event.key]
            target = max(0, min(len(self._filtered) - 1, current + step))
            try:
                list_view.index = target
            except Exception:
                pass
            event.prevent_default()
            event.stop()

    def action_close_picker(self) -> None:
        self.dismiss(None)


class HelpScreen(ModalScreen):
    """Keyboard shortcut and command reference."""

    BINDINGS = [
        Binding("escape", "close_help", "Close", show=False),
        Binding("question_mark", "close_help", "Close", show=False),
    ]

    def __init__(self, shortcut_lines: list[tuple[str, str]], **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._lines = list(shortcut_lines)

    def compose(self) -> ComposeResult:
        rows = []
        for key, description in self._lines:
            rows.append(f"  [bold]{escape(key):<14}[/bold] {escape(description)}")
        rows.extend(
            [
                "",
                "[bold]Navigation[/bold]",
                "  Tabs can also be clicked in the sidebar; list items and buttons support mouse clicks.",
                "  Command palette lists all tabs, actions and recent work entries.",
            ]
        )
        with Vertical(id="help-dialog", classes="overlay-dialog"):
            yield Static("[bold]QWAN Studio shortcuts[/bold]\n\n" + "\n".join(rows), classes="help-body")
            yield Horizontal(
                Button("Close", id="help-close", classes="action-btn"),
                classes="card-actions",
            )

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "help-close":
            event.stop()
            self.dismiss(None)

    def action_close_help(self) -> None:
        self.dismiss(None)
