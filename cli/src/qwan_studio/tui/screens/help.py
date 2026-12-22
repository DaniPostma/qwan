"""Help / Manual screen: searchable keyboard shortcuts."""

from __future__ import annotations

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal, VerticalScroll
from textual.widgets import Static, Input

from qwan_studio.client.protocol import StudioClient
from qwan_studio.tui.screens import BaseScreen


SHORTCUTS: list[tuple[str, str, str]] = [
    ("Navigation", "Tab / Shift+Tab", "Move focus between controls and the top bar"),
    ("Navigation", "Esc", "Back to the previous screen"),
    ("Navigation", "? / F1", "Open this help page from anywhere"),
    ("Navigation", "Ctrl+Q", "Quit QWAN Studio"),
    ("Home", "← ↑ ↓ →", "Move between launcher buttons"),
    ("Home", "Enter", "Open the selected action"),
    ("Ask", "Enter", "Send the question"),
    ("Ask", "Click / Enter", "Pick a suggested question chip"),
    ("Bank · Proof · Diff", "Enter", "Activate the focused button"),
    ("Verify", "Enter", "Verify the pasted certificate"),
]


class HelpScreen(BaseScreen):
    SCREEN_ID = "help"
    TOOLBAR_COMMANDS = ["help.search", "help.manual", "help.close"]
    HINTS = ["/ Search", "Esc Back", "^Q Quit"]

    def content(self) -> ComposeResult:
        with Horizontal(id="help-search-row"):
            yield Input(placeholder="Search shortcuts…", id="help-search")
        with VerticalScroll(id="help-body", classes="panel"):
            yield Static("KEYBOARD SHORTCUTS", classes="panel-title")

    async def on_mount(self) -> None:
        self.query_one("#help-search", Input).focus()
        self.set_state("populated")

    def on_input_changed(self, event: Input.Changed) -> None:
        self._show(event.value)

    def set_state(self, state: str, vm=None, error: str | None = None) -> None:
        query = ""
        try:
            query = self.query_one("#help-search", Input).value
        except Exception:
            pass
        self._show(query)

    def _show(self, query: str) -> None:
        body = self.query_one("#help-body", VerticalScroll)
        body.remove_children()
        body.mount(Static("KEYBOARD SHORTCUTS", classes="panel-title"))
        q = query.strip().lower()
        rows = [r for r in SHORTCUTS
                if not q or q in r[0].lower() or q in r[1].lower() or q in r[2].lower()]
        if not rows:
            body.mount(Static(""))
            body.mount(Static("No bindings match — try another term.", classes="meta"))
            return
        last_group = None
        for group, key, desc in rows:
            if group != last_group:
                if last_group is not None:
                    body.mount(Static(""))
                body.mount(Static(group.upper(), classes="section-label"))
                last_group = group
            t = Text()
            t.append("  ")
            t.append(f"{key:<26}", style="bold #58D6C7")
            t.append(desc, style="#E6ECEA")
            body.mount(Static(t))
