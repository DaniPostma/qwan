"""QwanStudio — thin typed Textual client.

Owns the StudioClient, command registry, keymap dispatch, theme registration,
shell mount, global bindings, resize classes and crash boundary. Screens never
import engine/daemon/store/sqlite3/subprocess; they receive view-models from the
client and every action flows through the command registry.
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
import traceback
from pathlib import Path
from typing import Any

from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import Screen
from textual.widgets import Static, Footer

from qwan_studio.client.protocol import StudioClient
from qwan_studio.tui.keymap import PRESETS, build_textual_bindings, detect_conflicts
from qwan_studio.tui.messages import ResizeClassChanged
from qwan_studio.tui.shell import (
    AppShell, TitleBar, Breadcrumb, TabStrip, Toolbar, OverflowMenu,
    Pane, InspectorRail, StatusBar, HintBar, Digest,
)
from qwan_studio.tui.themes.palette import build_theme, theme_names
from qwan_studio.tui.viewmodels import HomeVM

log = logging.getLogger("qwan.tui")


class AppState:
    """Reactive-ish state mirror bound to by shell widgets."""

    def __init__(self) -> None:
        self.daemon_status: str = "offline"
        self.theme: str = "calm-dark"
        self.version: str = "1.0.0"
        self.workspace: str = "mylab"
        self.screen_id: str = "home"
        self.active_bank: str | None = None
        self.active_job: str | None = None
        self.job_progress: float = 0.0
        self.unread_notifications: int = 0
        self.tabs: list[dict] = []
        self.focus_mode: bool = False
        self.resize_class: str = "medium"
        self.hints: list[str] = []


_TUI_DIR = Path(__file__).resolve().parent


class QwanStudio(App[None]):
    CSS_PATH = [_TUI_DIR / "themes" / "base.tcss", _TUI_DIR / "themes" / "components.tcss"]
    ENABLE_COMMAND_PALETTE = False
    TITLE = "QWAN Studio"

    def __init__(self, client: StudioClient, *, plain: bool = False,
                 restore: bool = True, screen: str | None = None) -> None:
        # Textual reads NO_COLOR in App.__init__ and flattens the whole UI to
        # greys. The studio owns its semantic palette, so opt out before super().
        os.environ.pop("NO_COLOR", None)
        super().__init__()
        # Register themes before CSS variable resolution so $studio-* tokens exist.
        from qwan_studio.tui.themes.palette import build_theme, theme_names
        for name in theme_names():
            self.register_theme(build_theme(name))
        self.theme = "calm-dark"
        self.client = client
        self.plain = plain
        self.restore = restore
        self.start_screen = screen or "home"
        self.state = AppState()
        self.registry: dict[str, Any] = {}
        self.keymap_preset: str = "default"
        self._closing = False

    # ------------------------------------------------------------------ shell
    def compose(self) -> ComposeResult:
        # Screens are pushed on top of this root screen; each screen mounts
        # its own app-shell chrome (BaseScreen.compose).
        yield Static("", id="root-placeholder")

    # ------------------------------------------------------------------ mount
    async def on_mount(self) -> None:
        for name in theme_names():
            self.register_theme(build_theme(name))
        self.theme = self.state.theme
        self._apply_resize_class(self.size.width, self.size.height)
        self._bind_global()
        await self._load_theme_settings()
        self.client.on_event = self._on_client_event
        try:
            await self.client.connect()
        except Exception:  # pragma: no cover - fake never raises
            self.state.daemon_status = "offline"
        await self._switch_screen(self.start_screen)

    # ------------------------------------------------------------------ resize
    def on_resize(self) -> None:
        width, height = self.size
        prev = self.state.resize_class
        self._apply_resize_class(width, height)
        if prev != self.state.resize_class:
            self.post_message(ResizeClassChanged(self.state.resize_class, width, height))
            self._refresh_shell()

    def _apply_resize_class(self, width: int, height: int) -> None:
        if width < 60 or height < 20:
            self.state.resize_class = "too-small"
        elif width < 70:
            self.state.resize_class = "narrow"
        elif width < 100:
            self.state.resize_class = "small"
        elif width < 140:
            self.state.resize_class = "medium"
        else:
            self.state.resize_class = "wide"
        cls = self.state.resize_class
        is_short = height < 46
        is_tiny = height < 32
        for screen in self.screen_stack:
            for shell in screen.query(AppShell):
                for name in ("too-small", "narrow", "small", "medium", "wide", "short", "tiny"):
                    shell.set_class((name == cls) or (name == "short" and is_short)
                                    or (name == "tiny" and is_tiny), name)
        self.refresh_css()

    # ------------------------------------------------------------------ binding
    def _bind_global(self) -> None:
        self.bind("ctrl+q", "app.quit", description="Quit studio")
        self.bind("escape", "app.back", description="Back")
        self.bind("?", "app.open_help", description="Help")
        self.bind("f1", "app.open_help", description="Help")

    def action_app_quit(self) -> None:
        self._closing = True
        self.exit()

    async def action_app_back(self) -> None:
        if len(self.screen_stack) > 1:
            await self.pop_screen()

    def action_open_help(self) -> None:
        self.run_worker(self._navigate("help"), exclusive=False)

    VALID_SCREENS = ("home", "train", "scrape", "compile", "ask", "proof", "diff", "bank",
                     "dataset", "runs", "eval", "verify", "preferences", "help")

    async def _navigate(self, screen_id: str) -> None:
        if screen_id not in self.VALID_SCREENS:
            return
        if self.state.screen_id == screen_id and len(self.screen_stack) > 1:
            return
        await self._switch_screen(screen_id)

    def on_button_pressed(self, event) -> None:
        """Button press. Screen-level screens with their own handlers consume
        their buttons first; this handles navigation buttons."""
        bid = event.button.id or ""
        if bid.startswith("nav-") or bid.startswith("menu-") or bid.startswith("goto-"):
            target = bid.split("-", 1)[1]
            if target == "quit":
                self.action_app_quit()
            else:
                self.run_worker(self._navigate(target), exclusive=False)

    # ------------------------------------------------------------------ screen switching
    async def _switch_screen(self, screen_id: str) -> None:
        from qwan_studio.tui.screens import screen_for
        self.state.screen_id = screen_id
        screen = screen_for(screen_id, self.client, self.state)
        self.state.tabs = [{"id": screen_id, "name": screen_id.title(), "dirty": False}]
        self.state.hints = list(getattr(screen, "HINTS", [
            "↑↓ Navigate", "⏎ Select", "Esc Back", "^Q Quit"]))
        await self.push_screen(screen)
        self._apply_resize_class(self.size.width, self.size.height)
        self._refresh_shell()
        if self.screen.focused is None:
            try:
                self.screen.query_one(f"#nav-{screen_id}").focus()
            except Exception:
                try:
                    self.screen.focus_next()
                except Exception:
                    pass

    def _refresh_shell(self) -> None:
        try:
            screen = self.screen
            shell = screen.query_one(AppShell)
        except Exception:
            return
        for widget in screen.query(TitleBar):
            widget.refresh()
        for widget in screen.query(Breadcrumb):
            widget.refresh()
        for widget in screen.query(TabStrip):
            widget.refresh()
        for widget in screen.query(StatusBar):
            widget.refresh()
        for widget in screen.query(HintBar):
            widget.refresh()

    # ------------------------------------------------------------------ client events
    async def _on_client_event(self, event: dict[str, Any]) -> None:
        kind = event.get("kind")
        if kind == "daemon.health":
            self.state.daemon_status = event.get("status", "offline")
            self._refresh_shell()

    # ------------------------------------------------------------------ settings / theme
    async def _load_theme_settings(self) -> None:
        try:
            settings = await self.client.settings()
            pass
        except Exception:
            pass

    # ------------------------------------------------------------------ crash boundary
    def _handle_exception(self, exc: BaseException) -> None:
        log.exception("uncaught: %s", exc)
        tb = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
        self.state.active_job = None
        self._refresh_shell()
        # Show as error state rather than dumping a traceback into the alt screen.
        try:
            self.notify("Error: " + str(exc), timeout=8, severity="error")
        except Exception:
            pass

    async def _run_action(self, coro) -> None:
        try:
            await coro
        except Exception as exc:  # noqa: BLE001
            self._handle_exception(exc)
