"""Preferences / Settings screen with live theme picker and category pages."""

from __future__ import annotations

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Static, Button

from qwan_studio.client.protocol import StudioClient
from qwan_studio.tui.screens import BaseScreen
from qwan_studio.tui.viewmodels import SettingsVM


THEMES = [
    ("calm-dark", "Calm Dark", "default dark canvas"),
    ("high-contrast", "High Contrast", "maximum legibility"),
    ("colorblind-safe", "Colorblind Safe", "accessible palette"),
]

CATEGORIES = [
    ("appearance", "Appearance"),
    ("keys", "Keybindings"),
    ("workspace", "Workspace"),
    ("about", "About"),
]


def _line(label: str, value: str, label_w: int = 12) -> Text:
    return Text.assemble((f"{label:<{label_w}}", "#8A9795"), (value, "#B9C6C4"))


class PreferencesScreen(BaseScreen):
    SCREEN_ID = "preferences"
    TOOLBAR_COMMANDS = ["settings.search", "settings.origin", "settings.reset", "settings.reload"]
    HINTS = ["↑↓ Move", "⏎ Select", "Esc Back", "^Q Quit"]

    def __init__(self, client: StudioClient, state) -> None:
        super().__init__(client, state)
        self.active_category = "appearance"
        self._vm: SettingsVM | None = None

    def content(self) -> ComposeResult:
        with Horizontal(id="prefs-body"):
            with Vertical(id="prefs-categories", classes="panel"):
                yield Static("SETTINGS", classes="panel-title")
                for i, (cid, label) in enumerate(CATEGORIES):
                    classes = "-active" if i == 0 else ""
                    yield Button(label, id=f"pref-cat-{cid}", classes=classes)
            with VerticalScroll(id="prefs-settings", classes="panel-muted"):
                yield Static("")

    async def on_mount(self) -> None:
        settings = getattr(self.client, "settings", None)
        if settings is not None:
            try:
                self._vm = await settings()
            except Exception:  # noqa: BLE001
                self._vm = None
        await self._build(self._vm)
        self._focus_theme()

    def _focus_theme(self) -> None:
        try:
            self.query_one(f"#pref-theme-{getattr(self.app.state, 'theme', 'calm-dark')}",
                           Button).focus()
        except Exception:
            pass

    async def _select_category(self, category: str) -> None:
        self.active_category = category
        for cid, _label in CATEGORIES:
            try:
                self.query_one(f"#pref-cat-{cid}", Button).set_class(cid == category, "-active")
            except Exception:
                pass
        await self._build(self._vm)

    async def _build(self, vm: SettingsVM | None = None) -> None:
        settings = self.query_one("#prefs-settings", VerticalScroll)
        await settings.remove_children()
        for widget in self._category_widgets(vm):
            settings.mount(widget)

    def _category_widgets(self, vm: SettingsVM | None) -> list:
        out: list = []

        def add(widget) -> None:
            out.append(widget)

        cat = self.active_category

        if cat == "appearance":
            current = getattr(self.app.state, "theme", "calm-dark")
            add(Static("APPEARANCE", classes="section-label"))
            add(Static("Theme — select to apply immediately", classes="meta"))
            add(Static(""))
            for name, label, desc in THEMES:
                mark = "●" if name == current else "○"
                add(Button(f" {mark}  {label:<16} · {desc}",
                           id=f"pref-theme-{name}", classes="theme-item"))
            add(Static(""))
            add(Static("WORKSPACE", classes="section-label"))
            add(Static(_line("root", getattr(self.app.state, "workspace", "mylab"))))
            add(Static(_line("config", "~/.config/qwan/config.toml (defaults)")))
            if vm is not None and getattr(vm, "settings", None):
                add(Static(""))
                add(Static("CONFIG", classes="section-label"))
                for s in vm.settings:
                    add(Static(_line(s.key, f"{s.value}   ({s.origin})")))
        elif cat == "keys":
            from qwan_studio.tui.screens.help import SHORTCUTS
            add(Static("KEYBINDINGS", classes="section-label"))
            add(Static("Press ? anywhere for the full manual.", classes="meta"))
            add(Static(""))
            last = None
            for group, key, desc in SHORTCUTS:
                if group != last:
                    if last is not None:
                        add(Static(""))
                    add(Static(group.upper(), classes="section-label"))
                    last = group
                add(Static(Text.assemble((f"  {key:<24}", "bold #58D6C7"), (desc, "#E6ECEA"))))
        elif cat == "workspace":
            s = self.app.state
            add(Static("WORKSPACE", classes="section-label"))
            add(Static(""))
            add(Static(_line("root", getattr(s, "workspace", "mylab"))))
            add(Static(_line("bank", getattr(s, "active_bank", None) or "no bank loaded")))
            add(Static(_line("daemon", getattr(s, "daemon_status", "offline"))))
            add(Static(_line("theme", getattr(s, "theme", "calm-dark"))))
            add(Static(""))
            add(Static("CONFIG", classes="section-label"))
            add(Static(_line("config", "~/.config/qwan/config.toml (defaults)")))
            add(Static(_line("reset", "restore defaults from Preferences")))
        else:
            add(Static("ABOUT", classes="section-label"))
            add(Static(""))
            add(Static(Text.assemble(("◆  ", "bold #58D6C7"), ("QWAN Studio", "bold #E6ECEA"))))
            add(Static(""))
            add(Static("Compiled reasoning, with proofs you can inspect."))
            add(Static(""))
            add(Static(_line("version", getattr(self.app.state, "version", "1.0.0"))))
            add(Static(_line("mode", "engine-free verification preview")))
            add(Static(_line("license", "see project LICENSE")))
            add(Static(""))
            add(Static("Docs, shortcuts and command reference live in Help (F1).",
                       classes="meta"))
        return out

    def set_state(self, state: str, vm=None, error: str | None = None) -> None:
        if state == "populated" and isinstance(vm, SettingsVM):
            self._vm = vm
        self.run_worker(self._build(self._vm), exclusive=False)

    async def on_button_pressed(self, event: Button.Pressed) -> None:
        bid = event.button.id or ""
        if bid.startswith("pref-cat-"):
            await self._select_category(bid[len("pref-cat-"):])
            return
        if bid.startswith("pref-theme-"):
            name = bid[len("pref-theme-"):]
            try:
                self.app.theme = name
                self.state.theme = name
            except Exception:
                pass
            await self._build(self._vm)
            self._focus_theme()
            app = getattr(self, "app", None)
            if app is not None:
                try:
                    app._refresh_shell()
                except Exception:
                    pass
            self.notify(f"Theme: {name}", timeout=2)
