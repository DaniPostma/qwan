"""Textual full-screen application for ``qwan studio``.

The shell provides the product front door: top bar and breadcrumbs, sidebar
navigation, a tab system, session restore, quick actions, model picker, recent
work, command palette, splash boot, theme toggle, toasts/status area and a view
host that loads optional studio view modules when they are installed.
"""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen, Screen
from textual.widgets import Button, ListItem, ListView, Static

from rich.markup import escape

from .constants import APP_NAME, FALLBACK_VERSION, SHORTCUTS, TABS, TAB_DESCRIPTIONS, TAB_LABELS, TAB_SHORTCUTS
from .discovery import ModelCandidate, discover_models as scan_models
from .overlays import CLEAR_MODEL, CommandPalette, HelpScreen, ModelPicker, PaletteCommand
from .state import RecentEntry, StudioStateStore
from .themes import get_theme, other_theme
from .views import StudioContext, ToastItem, ViewHost, _short_path


def _app_version() -> str:
    try:
        candidate = Path(__file__).resolve().parents[4] / "VERSION"
        if candidate.is_file():
            text = candidate.read_text(encoding="utf-8").strip()
            if text:
                return text
    except OSError:
        pass
    return FALLBACK_VERSION


STUDIO_CSS = """
Screen {
    layers: base overlay;
    layout: vertical;
}

#topbar {
    height: 3;
    padding: 0 1;
    background: $panel;
    border-bottom: solid $primary;
}

#brand {
    width: auto;
    height: 3;
    content-align: left middle;
    text-style: bold;
    color: $accent;
}

#topbar-crumbs {
    width: 1fr;
    height: 3;
    content-align: left middle;
    padding-left: 2;
}

#topbar-context {
    width: auto;
    max-width: 30;
    height: 3;
    content-align: right middle;
    color: $text-muted;
    padding-right: 1;
}

.topbtn {
    height: 3;
    min-width: 0;
    margin-left: 1;
    background: $surface;
    color: $text;
}

.topbtn:hover {
    background: $boost;
}

#body {
    height: 1fr;
    layout: horizontal;
}

#sidebar {
    width: 26;
    height: 1fr;
    background: $panel;
    border-right: solid $primary;
    padding: 1;
}

.sidebar-heading {
    height: 1;
    color: $text-muted;
    text-style: bold;
    margin-bottom: 1;
}

#sidebar-list {
    height: 1fr;
    background: transparent;
    border: none;
}

#sidebar-list ListItem {
    height: auto;
    padding: 0 1;
}

#sidebar-hint {
    height: auto;
    color: $text-muted;
    margin-top: 1;
}

#view-host {
    width: 1fr;
    height: 1fr;
    padding: 1 2;
    overflow: hidden;
}

#external-view-root {
    width: 1fr;
    height: 1fr;
    layout: vertical;
}

#home-view {
    width: 1fr;
    height: 1fr;
    padding: 0 1;
}

#settings-view {
    width: 1fr;
    height: 1fr;
    padding: 0 1;
}

#view-placeholder {
    width: 1fr;
    height: 1fr;
    padding: 0 1;
}

#view-error {
    width: 1fr;
    height: 1fr;
    padding: 0 1;
}

#home-hero {
    height: auto;
    padding: 1 0;
}

#home-quick-actions {
    layout: grid;
    grid-size: 4 2;
    grid-gutter: 0 1;
    height: auto;
    margin: 1 0;
}

#settings-view .card-actions {
    layout: grid;
    grid-size: 4 2;
    grid-gutter: 0 1;
    height: auto;
    margin: 1 0;
}

#home-quick-actions Button {
    width: 1fr;
    height: 3;
}

#settings-view .card-actions Button {
    width: 1fr;
    height: 3;
}

#home-summary {
    height: auto;
    padding: 1 0;
}

#home-modules {
    height: auto;
    padding: 1 0;
}

#home-recent-list {
    height: auto;
    max-height: 12;
    min-height: 3;
    border: round $primary;
    margin-bottom: 1;
    background: $surface;
}

#home-recent-list ListItem {
    height: auto;
    padding: 0 1;
}

.section-title {
    height: auto;
    text-style: bold;
    color: $accent;
    margin: 1 0 0 0;
}

.muted-text {
    color: $text-muted;
}

.placeholder-body {
    height: auto;
    padding: 1 0;
    border: round $warning;
    padding: 1 2;
}

.error-body {
    height: auto;
    padding: 1 0;
    border: round $error;
    padding: 1 2;
}

.card-actions {
    height: auto;
    layout: horizontal;
    margin-top: 1;
}

.action-btn {
    margin: 0 1 0 0;
    min-width: 14;
    height: 3;
}

#settings-summary {
    height: auto;
    margin-bottom: 1;
}

#settings-paths {
    height: auto;
    margin-bottom: 1;
}

#settings-module-notice {
    height: auto;
    margin-bottom: 1;
}

#settings-module-notice {
    margin-top: 1;
}

#status-bar {
    height: 1;
    background: $panel;
    padding: 0 1;
}

#status-message {
    width: 1fr;
    height: 1;
}

#status-right {
    width: auto;
    height: 1;
    color: $text-muted;
}

#toaster {
    layer: overlay;
    dock: bottom;
    height: auto;
    width: 62;
    max-width: 90%;
    align-horizontal: right;
    padding: 0 1 2 1;
    background: transparent;
}

.toast {
    height: auto;
    padding: 0 1;
    margin-top: 1;
    background: $panel;
    border: round $primary;
}

.toast-success {
    border: round $success;
}

.toast-warning {
    border: round $warning;
}

.toast-error {
    border: round $error;
}

ModalScreen {
    align: center middle;
    background: $background 60%;
}

.overlay-dialog {
    width: 80;
    max-width: 96%;
    height: auto;
    max-height: 86%;
    background: $surface;
    border: thick $primary;
    padding: 1 2;
}

#palette-dialog {
    height: 70%;
}

#model-picker-dialog {
    height: 70%;
}

#help-dialog {
    width: 90;
    max-width: 96%;
    height: auto;
    max-height: 90%;
}

.dialog-title {
    height: auto;
    margin-bottom: 1;
}

.dialog-hint {
    height: auto;
    color: $text-muted;
    margin-top: 1;
}

#palette-list {
    height: 1fr;
    border: round $primary;
    margin-top: 1;
    background: $panel;
}

#model-picker-list {
    height: 1fr;
    border: round $primary;
    margin-top: 1;
    background: $panel;
}

#palette-list ListItem {
    height: auto;
    padding: 0 1;
}

#model-picker-list ListItem {
    height: auto;
    padding: 0 1;
}

.help-body {
    height: auto;
    padding: 0 1;
}

SplashScreen {
    align: center middle;
    background: $background;
}

#splash {
    width: 58;
    max-width: 92%;
    height: auto;
    border: round $primary;
    background: $panel;
    padding: 2 4;
    text-align: center;
}

#splash-logo {
    height: auto;
    text-style: bold;
    color: $accent;
    text-align: center;
}

#splash-title {
    height: auto;
    text-style: bold;
    text-align: center;
    margin-bottom: 1;
}

#splash-status {
    height: auto;
    color: $text-muted;
    text-align: center;
    margin-top: 1;
}

#splash-skip {
    height: auto;
    color: $text-muted;
    text-align: center;
    margin-top: 1;
}
"""


class TopBar(Horizontal):
    """Top bar with brand, breadcrumbs, context badges and quick buttons."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(id="topbar", **kwargs)

    def compose(self) -> ComposeResult:
        yield Static(f"[bold]{escape(APP_NAME)}[/bold]", id="brand")
        yield Static("", id="topbar-crumbs")
        yield Static("", id="topbar-context")
        yield Button("Palette", id="topbar-palette", classes="topbtn")
        yield Button("Models", id="topbar-models", classes="topbtn")
        yield Button("Theme", id="topbar-theme", classes="topbtn")
        yield Button("Help", id="topbar-help", classes="topbtn")

    def refresh_data(self, tab: str, state: Any, load_error: str | None = None) -> None:
        label = TAB_LABELS.get(tab, tab)
        description = TAB_DESCRIPTIONS.get(tab, "")
        crumbs = f"[bold]{escape(label)}[/bold]  [dim]{escape(description)}[/dim]"
        self.query_one("#topbar-crumbs", Static).update(crumbs)

        workspace_name = Path(state.workspace).name if state.workspace else "workspace"
        if not workspace_name:
            workspace_name = str(state.workspace)
        model_name = Path(state.model).name if state.model else "no model"
        context = f"ws: {workspace_name} · model: {model_name}"
        if load_error:
            context += " · state!"
        self.query_one("#topbar-context", Static).update(escape(context))

        theme = get_theme(state.theme)
        self.query_one("#topbar-theme", Button).label = f"Theme: {theme.label}"


class Sidebar(Vertical):
    """Sidebar navigation with clickable and keyboard-selectable tabs."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(id="sidebar", **kwargs)

    def compose(self) -> ComposeResult:
        yield Static("NAVIGATION", classes="sidebar-heading")
        yield ListView(id="sidebar-list")
        yield Static("", id="sidebar-hint")

    def refresh_data(self, active_tab: str, recent_count: int, visible: bool) -> None:
        list_view = self.query_one("#sidebar-list", ListView)
        list_view.clear()
        active_index = 0
        for index, tab in enumerate(TABS):
            label = TAB_LABELS[tab]
            shortcut = TAB_SHORTCUTS[tab]
            if tab == active_tab:
                active_index = index
                text = f"> {shortcut}  [bold]{escape(label)}[/bold]"
            else:
                text = f"  {shortcut}  {escape(label)}"
            list_view.append(ListItem(Static(text), id=f"nav-{tab}"))
        try:
            list_view.index = active_index
        except Exception:
            pass
        hint = f"{recent_count} recent item(s)\nCtrl+B {'hide' if visible else 'show'} sidebar"
        self.query_one("#sidebar-hint", Static).update(escape(hint).replace("\n", "\n"))
        self.styles.display = "block" if visible else "none"

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        if event.list_view.id != "sidebar-list":
            return
        item_id = event.item.id or ""
        if item_id.startswith("nav-"):
            event.stop()
            tab = item_id[len("nav-"):]
            self.app.action_show_tab(tab)  # type: ignore[attr-defined]


class StatusBar(Horizontal):
    """Bottom status line with contextual message and hints."""

    _TONES = {
        "info": "",
        "success": "green",
        "warning": "yellow",
        "error": "red",
    }

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(id="status-bar", **kwargs)

    def compose(self) -> ComposeResult:
        yield Static("Ready", id="status-message")
        yield Static(
            "1-7 tabs · Ctrl+P palette · Ctrl+O models · ? help",
            id="status-right",
        )

    def set_message(self, message: str, tone: str = "info") -> None:
        color = self._TONES.get(tone, "")
        safe = escape(str(message))
        markup = f"[{color}]{safe}[/{color}]" if color else safe
        self.query_one("#status-message", Static).update(markup)


class ToastArea(Vertical):
    """Bottom-right transient notifications; capped and auto-dismissed."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(id="toaster", **kwargs)

    def toast(self, message: str, tone: str = "info", duration: float = 3.8) -> None:
        existing = [child for child in self.children if isinstance(child, ToastItem)]
        while len(existing) >= 4:
            oldest = existing.pop(0)
            self.run_worker(self._expire(oldest, 0.0), group="toast", exclusive=False)
        item = ToastItem(message, tone)
        self.mount(item)
        self.run_worker(self._expire(item, duration), group="toast", exclusive=False)

    async def _expire(self, item: ToastItem, delay: float) -> None:
        if delay > 0:
            await asyncio.sleep(delay)
        try:
            if item.parent is not None:
                await item.remove()
        except Exception:
            pass


class SplashScreen(Screen):
    """Brief boot splash with skip support."""

    BINDINGS = [
        Binding("escape", "skip_splash", "Skip", show=False),
        Binding("enter", "skip_splash", "Skip", show=False),
        Binding("space", "skip_splash", "Skip", show=False),
    ]

    _STEPS = (
        "Loading session state...",
        "Discovering studio modules...",
        "Preparing workspace view...",
    )

    def __init__(self, workspace: str, theme: str, version: str, boot_seconds: float = 0.9) -> None:
        super().__init__()
        self._workspace = workspace
        self._theme = theme
        self._version = version
        self._boot_seconds = max(0.05, boot_seconds)
        self._done = False
        self._step = 0

    def compose(self) -> ComposeResult:
        with Vertical(id="splash"):
            yield Static("[bold]Q W A N[/bold]", id="splash-logo")
            yield Static("Studio", id="splash-title")
            yield Static("Local model workbench", classes="muted-text")
            yield Static(f"version {escape(self._version)} · theme {escape(self._theme)}", classes="muted-text")
            yield Static(self._STEPS[0], id="splash-status")
            yield Static("Press Enter or Esc to skip", id="splash-skip")

    def on_mount(self) -> None:
        workspace_name = Path(self._workspace).name if self._workspace else ""
        if workspace_name:
            self.query_one("#splash-skip", Static).update(
                f"Workspace: {escape(workspace_name)} · press Enter or Esc to skip"
            )
        interval = self._boot_seconds / max(1, len(self._STEPS))
        self.set_interval(interval, self._advance_step)
        self.set_timer(self._boot_seconds, self._finish)

    def _advance_step(self) -> None:
        self._step = min(len(self._STEPS) - 1, self._step + 1)
        try:
            self.query_one("#splash-status", Static).update(self._STEPS[self._step])
        except Exception:
            pass

    def _finish(self) -> None:
        if self._done:
            return
        self._done = True
        try:
            if self.app.screen is self:
                self.app.pop_screen()
                app = self.app
                focus_main = getattr(app, "_focus_main", None)
                if callable(focus_main):
                    app.call_after_refresh(focus_main)
        except Exception:
            pass

    def action_skip_splash(self) -> None:
        self._finish()


class MainScreen(Screen):
    """Primary shell screen: top bar, sidebar, view host, status and toasts."""

    def __init__(self) -> None:
        super().__init__()
        self._view_host: ViewHost | None = None

    def compose(self) -> ComposeResult:
        yield TopBar()
        with Horizontal(id="body"):
            yield Sidebar()
            yield ViewHost(self.app.make_context)  # type: ignore[attr-defined]
        yield StatusBar()
        yield ToastArea()

    def on_mount(self) -> None:
        self.app.main_screen = self  # type: ignore[attr-defined]
        self.refresh_chrome()
        host = self.query_one(ViewHost)
        self._view_host = host
        host.load_tab(self.app.active_tab)  # type: ignore[attr-defined]
        self.set_status(
            "Session restored" if self.app.store.path.is_file() else "New studio session",
            "info",
        )

    def refresh_chrome(self) -> None:
        app = self.app
        state = app.store.state  # type: ignore[attr-defined]
        tab = app.active_tab  # type: ignore[attr-defined]
        try:
            self.query_one(TopBar).refresh_data(tab, state, app.store.load_error)  # type: ignore[attr-defined]
            self.query_one(Sidebar).refresh_data(
                tab, len(state.recent), bool(state.sidebar_visible)
            )
        except Exception:
            pass

    def refresh_data(self) -> None:
        self.refresh_chrome()
        host = self._view_host or self.query_one(ViewHost)
        host.refresh_current()

    def reload_view(self) -> None:
        host = self._view_host or self.query_one(ViewHost)
        host.load_tab(self.app.active_tab)  # type: ignore[attr-defined]

    def toast(self, message: str, tone: str = "info") -> None:
        try:
            self.query_one(ToastArea).toast(message, tone)
        except Exception:
            pass

    def set_status(self, message: str, tone: str = "info") -> None:
        try:
            self.query_one(StatusBar).set_message(message, tone)
        except Exception:
            pass

    def on_button_pressed(self, event: Button.Pressed) -> None:
        button_id = event.button.id or ""
        if not button_id.startswith("topbar-"):
            return
        event.stop()
        app = self.app
        if button_id == "topbar-palette":
            app.action_open_palette()  # type: ignore[attr-defined]
        elif button_id == "topbar-models":
            app.action_open_model_picker()  # type: ignore[attr-defined]
        elif button_id == "topbar-theme":
            app.action_toggle_theme()  # type: ignore[attr-defined]
        elif button_id == "topbar-help":
            app.action_show_help()  # type: ignore[attr-defined]


class StudioApp(App):
    """The ``qwan studio`` Textual application."""

    TITLE = APP_NAME
    ENABLE_COMMAND_PALETTE = False

    BINDINGS = [
        Binding("1", "show_tab('home')", "Home", show=False),
        Binding("2", "show_tab('models')", "Models", show=False),
        Binding("3", "show_tab('graph')", "Graph", show=False),
        Binding("4", "show_tab('train')", "Train", show=False),
        Binding("5", "show_tab('inspect')", "Inspect", show=False),
        Binding("6", "show_tab('compiler')", "Compiler/Jobs", show=False),
        Binding("7", "show_tab('settings')", "Settings", show=False),
        Binding("ctrl+p", "open_palette", "Command palette", show=False),
        Binding("ctrl+o", "open_model_picker", "Model picker", show=False),
        Binding("ctrl+t", "toggle_theme", "Toggle theme", show=False),
        Binding("ctrl+b", "toggle_sidebar", "Toggle sidebar", show=False),
        Binding("ctrl+r", "refresh", "Refresh", show=False),
        Binding("f1", "show_help", "Help", show=False),
        Binding("question_mark", "show_help", "Help", show=False),
        Binding("ctrl+q", "exit_app", "Quit", show=False),
    ]

    CSS = STUDIO_CSS

    def __init__(
        self,
        store: StudioStateStore | None = None,
        workspace_fallback: Path | str | None = None,
        active_tab: str | None = None,
        model: str | None = None,
        theme: str | None = None,
        splash: bool = True,
        boot_seconds: float = 0.9,
    ) -> None:
        super().__init__()
        self.store = store or StudioStateStore(fallback_workspace=workspace_fallback)
        state = self.store.state
        if active_tab in TABS:
            state.active_tab = active_tab
        if model is not None:
            state.model = str(Path(model).expanduser()) if model.strip() else None
        if theme in ("dark", "light"):
            state.theme = theme
        if not state.recent and not self.store.path.is_file() and Path(state.workspace).is_dir():
            workspace_path = Path(state.workspace)
            state.recent.append(
                RecentEntry(
                    path=state.workspace,
                    title=workspace_path.name or state.workspace,
                    kind="workspace",
                    tab="home",
                )
            )
        self.active_tab = state.active_tab
        self.splash_enabled = bool(splash)
        self.boot_seconds = boot_seconds
        self.main_screen: MainScreen | None = None
        try:
            self.dark = state.theme == "dark"
        except Exception:
            pass

    # -- lifecycle -------------------------------------------------------
    def compose(self) -> ComposeResult:
        yield MainScreen()

    def on_mount(self) -> None:
        if self.splash_enabled and not self._splash_disabled_by_env():
            self.call_after_refresh(self._show_splash)
        else:
            self.call_after_refresh(self._focus_main)

    def _splash_disabled_by_env(self) -> bool:
        import os

        return bool(os.environ.get("QWAN_STUDIO_NO_SPLASH") or os.environ.get("QWAN_NO_SPLASH"))

    def _show_splash(self) -> None:
        state = self.store.state
        splash = SplashScreen(
            workspace=state.workspace,
            theme=state.theme,
            version=_app_version(),
            boot_seconds=self.boot_seconds,
        )
        self.push_screen(splash)

    def _focus_main(self) -> None:
        if self.main_screen is not None:
            try:
                self.main_screen.query_one(Sidebar).query_one(ListView).focus()
            except Exception:
                pass

    def on_unmount(self) -> None:
        try:
            self.store.save()
        except Exception:
            pass

    # -- context ---------------------------------------------------------
    def make_context(self, tab: str) -> StudioContext:
        state = self.store.state
        workspace = Path(state.workspace) if state.workspace else Path.cwd()
        return StudioContext(app=self, store=self.store, tab=tab, workspace=workspace)

    def _main(self) -> MainScreen | None:
        screen = self.main_screen
        if screen is not None and getattr(screen, "is_attached", True):
            return screen
        return None

    # -- notifications / status -----------------------------------------
    def studio_toast(self, message: str, tone: str = "info") -> None:
        screen = self._main()
        if screen is not None:
            screen.toast(message, tone)

    def set_studio_status(self, message: str, tone: str = "info") -> None:
        screen = self._main()
        if screen is not None:
            screen.set_status(message, tone)

    def refresh_chrome(self) -> None:
        screen = self._main()
        if screen is not None:
            screen.refresh_chrome()

    def refresh_views(self) -> None:
        screen = self._main()
        if screen is not None:
            screen.refresh_data()

    def reload_view(self) -> None:
        screen = self._main()
        if screen is not None:
            screen.reload_view()

    def copy_text(self, text: str) -> None:
        if not text:
            return
        try:
            self.copy_to_clipboard(str(text))
            self.studio_toast("Copied to clipboard", "success")
        except Exception:
            self.studio_toast(f"Clipboard unavailable: {text}", "warning")

    # -- tabs ------------------------------------------------------------
    def action_show_tab(self, tab: str) -> None:
        if tab not in TABS:
            self.studio_toast(f"Unknown tab: {tab}", "warning")
            return
        previous = self.active_tab
        self.active_tab = tab
        self.store.set_tab(tab)
        screen = self._main()
        if screen is not None:
            screen.refresh_chrome()
            if tab == previous:
                screen.reload_view()
            else:
                screen.query_one(ViewHost).load_tab(tab)
            screen.set_status(f"View: {TAB_LABELS[tab]}", "info")
            try:
                screen.query_one(Sidebar).query_one(ListView).focus()
            except Exception:
                pass
        if tab != previous and tab == "home":
            self.refresh_views()

    def action_reload_view(self) -> None:
        self.reload_view()
        self.refresh_chrome()
        self.studio_toast("View reloaded", "info")

    def action_refresh(self) -> None:
        self.refresh_chrome()
        self.reload_view()
        screen = self._main()
        if screen is not None:
            screen.refresh_data()
            screen.set_status("Refreshed workspace overview and current view", "success")
        self.studio_toast("Refreshed", "success")

    # -- theme -----------------------------------------------------------
    def set_theme(self, theme: str) -> None:
        if theme not in ("dark", "light"):
            return
        state = self.store.state
        changed = state.theme != theme
        state.theme = theme
        try:
            self.dark = theme == "dark"
        except Exception:
            pass
        self.store.save()
        self.refresh_chrome()
        self.refresh_views()
        label = get_theme(theme).label
        self.set_studio_status(f"Theme: {label}", "info")
        if changed:
            self.studio_toast(f"Theme switched to {label}", "info")

    def action_toggle_theme(self) -> None:
        self.set_theme(other_theme(self.store.state.theme))

    # -- sidebar / overlays ---------------------------------------------
    def action_toggle_sidebar(self) -> None:
        visible = self.store.toggle_sidebar()
        self.refresh_chrome()
        self.studio_toast(f"Sidebar {'shown' if visible else 'hidden'}", "info")

    def action_open_palette(self) -> None:
        if not isinstance(self.screen, MainScreen):
            return
        self.push_screen(CommandPalette(self.palette_commands()), callback=self._palette_result)

    def _palette_result(self, command_id: str | None) -> None:
        if command_id:
            self.execute_command(command_id)

    def action_open_model_picker(self) -> None:
        if not isinstance(self.screen, MainScreen):
            return
        state = self.store.state
        workspace = Path(state.workspace) if state.workspace else Path.cwd()
        candidates = self.discover_models()
        picker = ModelPicker(candidates, workspace, state.model)
        self.push_screen(picker, callback=self._model_picked)

    def action_show_help(self) -> None:
        if not isinstance(self.screen, MainScreen):
            return
        self.push_screen(HelpScreen(self.shortcut_lines()))

    def action_exit_app(self) -> None:
        self.store.save()
        self.exit()

    def action_copy_workspace(self) -> None:
        self.copy_text(self.store.state.workspace)

    def action_clear_model(self) -> None:
        if self.store.state.model is None:
            self.studio_toast("No model is currently selected", "info")
            return
        self.store.state.model = None
        self.store.save()
        self.refresh_chrome()
        self.refresh_views()
        self.studio_toast("Model selection cleared", "info")

    def action_clear_recent(self) -> None:
        if not self.store.state.recent:
            self.studio_toast("Recent work is already empty", "info")
            return
        self.store.clear_recent()
        self.refresh_views()
        self.studio_toast("Recent work cleared", "success")

    # -- models ----------------------------------------------------------
    def discover_models(self) -> list[ModelCandidate]:
        state = self.store.state
        workspace = Path(state.workspace) if state.workspace else Path.cwd()
        return scan_models(workspace, self.store.recent_models())

    def _model_picked(self, path: str | None) -> None:
        if path is None:
            return
        if path == CLEAR_MODEL or path == "":
            self.action_clear_model()
            return
        self.select_model(path)

    def select_model(self, path: str) -> bool:
        candidate = Path(path).expanduser()
        if not candidate.is_file():
            self.studio_toast(f"Model file not found: {candidate}", "error")
            self.set_studio_status("Model selection failed", "error")
            return False
        try:
            resolved = str(candidate.resolve())
        except OSError:
            resolved = str(candidate)
        state = self.store.state
        state.model = resolved
        self.store.add_recent(resolved, title=candidate.name, kind="model", tab=self.active_tab)
        self.refresh_chrome()
        self.refresh_views()
        self.set_studio_status(f"Active model: {candidate.name}", "success")
        self.studio_toast(f"Model selected: {candidate.name}", "success")
        return True

    # -- recent ----------------------------------------------------------
    def open_recent(self, entry: RecentEntry) -> None:
        path = Path(entry.path).expanduser()
        if entry.kind == "workspace":
            if not path.is_dir():
                self.studio_toast(f"Workspace no longer exists: {entry.path}", "warning")
                return
            if str(path.resolve()) != self.store.state.workspace:
                self.store.set_workspace(path)
                self.refresh_chrome()
                self.refresh_views()
                self.studio_toast(f"Workspace: {path.name or path}", "info")
            if entry.tab in TABS:
                self.action_show_tab(entry.tab)
            return
        if not path.exists():
            self.studio_toast(f"Recent file no longer exists: {entry.path}", "warning")
            if entry.tab in TABS:
                self.action_show_tab(entry.tab)
            return
        if entry.kind == "model":
            if not self.select_model(str(path)):
                return
        elif entry.tab in TABS:
            self.action_show_tab(entry.tab)
        self.store.add_recent(
            path, title=entry.title, kind=entry.kind, tab=entry.tab if entry.tab in TABS else self.active_tab
        )
        self.refresh_views()

    # -- command palette -------------------------------------------------
    def shortcut_lines(self) -> list[tuple[str, str]]:
        return list(SHORTCUTS)

    def palette_commands(self) -> list[PaletteCommand]:
        state = self.store.state
        commands: list[PaletteCommand] = []
        for tab in TABS:
            commands.append(
                PaletteCommand(
                    id=f"tab:{tab}",
                    title=f"Go to {TAB_LABELS[tab]}",
                    category="Navigate",
                    subtitle=TAB_DESCRIPTIONS[tab],
                    shortcut=f"key {TAB_SHORTCUTS[tab]}",
                    keywords=f"tab view {tab}",
                )
            )
        commands.extend(
            [
                PaletteCommand(
                    id="action:model-picker",
                    title="Open model picker",
                    category="Actions",
                    subtitle="Choose a local model artifact",
                    shortcut="Ctrl+O",
                    keywords="model select file open",
                ),
                PaletteCommand(
                    id="action:toggle-theme",
                    title=f"Switch theme to {get_theme(other_theme(state.theme)).label}",
                    category="Actions",
                    subtitle=f"Current theme: {get_theme(state.theme).label}",
                    shortcut="Ctrl+T",
                    keywords="theme dark light appearance",
                ),
                PaletteCommand(
                    id="action:refresh",
                    title="Refresh current view and overview",
                    category="Actions",
                    subtitle="Reload modules and workspace summary",
                    shortcut="Ctrl+R",
                    keywords="reload refresh",
                ),
                PaletteCommand(
                    id="action:toggle-sidebar",
                    title="Toggle sidebar",
                    category="Actions",
                    subtitle="Show or hide navigation",
                    shortcut="Ctrl+B",
                    keywords="sidebar navigation",
                ),
                PaletteCommand(
                    id="action:copy-workspace",
                    title="Copy workspace path",
                    category="Actions",
                    subtitle=state.workspace,
                    keywords="copy clipboard workspace path",
                ),
                PaletteCommand(
                    id="action:clear-recent",
                    title="Clear recent work",
                    category="Actions",
                    subtitle=f"{len(state.recent)} item(s)",
                    keywords="clear recent history",
                ),
                PaletteCommand(
                    id="action:help",
                    title="Show keyboard shortcuts",
                    category="Help",
                    subtitle="Key reference and mouse tips",
                    shortcut="?",
                    keywords="help shortcuts keys",
                ),
                PaletteCommand(
                    id="action:quit",
                    title="Quit studio",
                    category="Session",
                    subtitle="Save session state and exit",
                    shortcut="Ctrl+Q",
                    keywords="quit exit close",
                ),
            ]
        )
        if state.model:
            commands.append(
                PaletteCommand(
                    id="action:clear-model",
                    title="Clear active model selection",
                    category="Actions",
                    subtitle=Path(state.model).name,
                    keywords="clear model unset",
                )
            )
        for index, entry in enumerate(state.recent[:6]):
            commands.append(
                PaletteCommand(
                    id=f"recent:{index}",
                    title=f"Open recent: {entry.title}",
                    category="Recent",
                    subtitle=_short_path(entry.path, Path(state.workspace) if state.workspace else None),
                    keywords=f"recent {entry.kind} {entry.path}",
                )
            )
        return commands

    def execute_command(self, command_id: str) -> None:
        if command_id.startswith("tab:"):
            self.action_show_tab(command_id[len("tab:"):])
            return
        if command_id.startswith("recent:"):
            try:
                index = int(command_id[len("recent:"):])
            except ValueError:
                return
            recent = self.store.state.recent
            if 0 <= index < len(recent):
                self.open_recent(recent[index])
            return
        actions = {
            "action:model-picker": self.action_open_model_picker,
            "action:toggle-theme": self.action_toggle_theme,
            "action:refresh": self.action_refresh,
            "action:toggle-sidebar": self.action_toggle_sidebar,
            "action:copy-workspace": self.action_copy_workspace,
            "action:clear-recent": self.action_clear_recent,
            "action:clear-model": self.action_clear_model,
            "action:help": self.action_show_help,
            "action:quit": self.action_exit_app,
        }
        handler = actions.get(command_id)
        if handler is not None:
            handler()
