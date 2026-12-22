"""Dialogs: base StudioDialog(ModalScreen) with shared chrome/focus trap/Esc,
plus ConfirmDialog, FilePicker, FolderPicker, ThemePicker, KeybindingEditor,
OnboardingWizard."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Vertical, Horizontal
from textual.screen import ModalScreen
from textual.widgets import Input, Static, Button, Label, Checkbox


class StudioDialog(ModalScreen):
    """Shared dialog chrome: title + close, body, footer actions (Cancel left,
    primary right), Esc cancels, focus trapped until closed."""

    def __init__(self, title: str = "Dialog", primary: str = "OK",
                 primary_id: str = "dialog-confirm") -> None:
        super().__init__()
        self.title_text = title
        self.primary_text = primary
        self.primary_id = primary_id

    def compose(self) -> ComposeResult:
        with Vertical(id="dialog-panel"):
            yield Horizontal(
                Label(self.title_text, id="dialog-title"),
                Button("✕", id="dialog-close", variant="error"),
            )
            yield Label(id="dialog-body")
            yield Horizontal(
                Button("Cancel", id="dialog-cancel"),
                Button(self.primary_text, id=self.primary_id, variant="primary"),
            )

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id in ("dialog-cancel", "dialog-close"):
            self.dismiss(None)
        elif event.button.id == self.primary_id:
            self.dismiss(self.primary_result())


class ConfirmDialog(StudioDialog):
    """Destructive/irreversible confirmation. Optional typed phrase."""

    def __init__(self, title: str = "Confirm?", body: str = "",
                 primary: str = "Confirm", require_phrase: str | None = None) -> None:
        super().__init__(title=title, primary=primary, primary_id="dialog-confirm")
        self.body_text = body
        self.require_phrase = require_phrase
        self._phrase_input: Input | None = None

    def compose(self) -> ComposeResult:
        with Vertical(id="dialog-panel"):
            yield Horizontal(
                Label(self.title_text, id="dialog-title"),
                Button("✕", id="dialog-close", variant="error"),
            )
            yield Label(self.body_text, id="dialog-body")
            if self.require_phrase:
                yield Input(placeholder=f"type {self.require_phrase} to confirm",
                            id="dialog-phrase")
                self._phrase_input = self.query_one("#dialog-phrase", Input)  # type: ignore[arg-type]
            yield Horizontal(
                Button("Cancel", id="dialog-cancel"),
                Button(self.primary_text, id="dialog-confirm", variant="primary"),
            )

    def primary_result(self) -> bool:
        if self.require_phrase and self._phrase_input is not None:
            return self._phrase_input.value == self.require_phrase
        return True


class FilePicker(StudioDialog):
    """Pick a file (bank/cert). Path crumbs, filter input, entries."""

    def __init__(self, title: str = "Select a file", kind: str = "file",
                 entries: list[dict] | None = None) -> None:
        super().__init__(title=title, primary="Open", primary_id="dialog-open")
        self.kind = kind
        self.entries = entries or []

    def compose(self) -> ComposeResult:
        with Vertical(id="dialog-panel"):
            yield Horizontal(
                Label(self.title_text, id="dialog-title"),
                Button("✕", id="dialog-close", variant="error"),
            )
            yield Input(placeholder="Filter…", id="file-filter")
            yield Static(id="file-list")
            yield Horizontal(
                Button("Cancel", id="dialog-cancel"),
                Button("Open", id="dialog-open", variant="primary"),
            )


class FolderPicker(FilePicker):
    """Folder picker; primary reads 'Use this folder'."""

    def __init__(self, title: str = "Select a folder", entries: list[dict] | None = None) -> None:
        super().__init__(title=title, kind="folder", entries=entries)
        self.primary_text = "Use this folder"
        self.primary_id = "dialog-open"


class ThemePicker(StudioDialog):
    """Live preview theme picker; Enter keeps, Esc reverts."""

    def __init__(self, themes: list[str] | None = None, active: str = "calm-dark") -> None:
        super().__init__(title="Theme", primary="Apply", primary_id="dialog-apply")
        self.themes = themes or ["calm-dark", "calm-light", "high-contrast", "colorblind-safe"]
        self.active = active

    def compose(self) -> ComposeResult:
        with Vertical(id="dialog-panel"):
            yield Horizontal(
                Label(self.title_text, id="dialog-title"),
                Button("✕", id="dialog-close", variant="error"),
            )
            yield OptionList(id="theme-list")
            yield Static(id="theme-preview")
            yield Horizontal(
                Button("Cancel", id="dialog-cancel"),
                Button("Apply", id="dialog-apply", variant="primary"),
            )


class KeybindingEditor(StudioDialog):
    """Searchable command list with current binding; record new chord."""

    def __init__(self, commands: list[dict] | None = None) -> None:
        super().__init__(title="Keybindings", primary="Done", primary_id="dialog-done")
        self.commands = commands or []

    def compose(self) -> ComposeResult:
        with Vertical(id="dialog-panel"):
            yield Horizontal(
                Label(self.title_text, id="dialog-title"),
                Button("✕", id="dialog-close", variant="error"),
            )
            yield Input(placeholder="Search…", id="kb-search")
            yield OptionList(id="kb-list")
            yield Static(id="kb-conflict")
            yield Horizontal(
                Button("Reset", id="kb-reset"),
                Button("Done", id="dialog-done", variant="primary"),
            )


class OnboardingWizard(StudioDialog):
    """5-step modal wizard with progress dots ● ● ● ○ ○."""

    def __init__(self, step: int = 1, total: int = 5) -> None:
        super().__init__(title="Welcome to QWAN Studio", primary="Next →", primary_id="dialog-next")
        self.step = step
        self.total = total

    def compose(self) -> ComposeResult:
        dots = "".join("●" if i < self.step else "○" for i in range(self.total))
        with Vertical(id="dialog-panel"):
            yield Horizontal(
                Label(f"{self.title_text}  {dots}  Step {self.step} of {self.total}", id="dialog-title"),
                Button("✕", id="dialog-close", variant="error"),
            )
            yield Label(id="dialog-body")
            yield Checkbox("Skip", id="onboard-skip")
            yield Horizontal(
                Button("Skip", id="onboard-skip-btn"),
                Button("Back", id="onboard-back"),
                Button("Next →", id="dialog-next", variant="primary"),
            )
