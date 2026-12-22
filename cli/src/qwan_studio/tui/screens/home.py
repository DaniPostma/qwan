"""Home screen: a centered, colorful Minecraft-style main menu.

The menu is data-driven from :mod:`qwan_studio.tui.menu`. A block-letter logo
with a drop shadow sits above one centered column of beveled buttons. Future
features only need a new ``MenuEntry`` in the registry.
"""

from __future__ import annotations

import datetime as _dt

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.widgets import Button, Static

from qwan_studio.client.protocol import StudioClient
from qwan_studio.tui.menu import MENU_ITEMS, SPLASHES, entry_for
from qwan_studio.tui.screens import BaseScreen
from qwan_studio.tui.viewmodels import HomeVM


# --------------------------------------------------------------------------- logo
# 5-row block font. Each glyph is 5 columns wide (I is 5 wide for alignment).
_FONT: dict[str, list[str]] = {
    "Q": [" ███ ", "█   █", "█   █", "█  ██", " ████"],
    "W": ["█   █", "█   █", "█ █ █", "█ █ █", " █ █ "],
    "A": [" ███ ", "█   █", "█████", "█   █", "█   █"],
    "N": ["█   █", "██  █", "█ █ █", "█  ██", "█   █"],
    "S": [" ████", "█    ", " ███ ", "    █", "████ "],
    "T": ["█████", "  █  ", "  █  ", "  █  ", "  █  "],
    "U": ["█   █", "█   █", "█   █", "█   █", " ███ "],
    "D": ["████ ", "█   █", "█   █", "█   █", "████ "],
    "I": ["█████", "  █  ", "  █  ", "  █  ", "█████"],
    "O": [" ███ ", "█   █", "█   █", "█   █", " ███ "],
    " ": ["     "] * 5,
}

_LOGO_TEXT = "QWAN STUDIO"
_LOGO_COLORS = ["#5DC23B", "#A6E22E", "#3FC7C1", "#4A90E2", "#9B59D0",
                "#E066B0", "#F2C94C"]

_ROWS = 5


def _logo_cells() -> list[list[str]]:
    """Return the plain character grid for the logo (rows x columns)."""
    rows: list[list[str]] = [[] for _ in range(_ROWS)]
    for index, char in enumerate(_LOGO_TEXT):
        glyph = _FONT.get(char, _FONT[" "])
        for r in range(_ROWS):
            rows[r].extend(list(glyph[r]))
        if index != len(_LOGO_TEXT) - 1:
            for r in range(_ROWS):
                rows[r].append(" ")
    return rows


def build_logo() -> Text:
    """Render the logo with a one-cell diagonal drop shadow and a color sweep."""
    grid = _logo_cells()
    width = max(len(row) for row in grid)
    shadow = "#232B33"
    text = Text(justify="center")
    for r in range(_ROWS + 1):
        main_row = grid[r] if r < _ROWS else [" "] * width
        prev_row = grid[r - 1] if 0 < r <= _ROWS else [" "] * width
        line = Text()
        for c in range(width + 1):
            ch = main_row[c] if c < width else " "
            if ch != " ":
                color = _LOGO_COLORS[(c // 6) % len(_LOGO_COLORS)]
                line.append(ch, style=f"bold {color}")
                continue
            # Shadow casts down-right from the row above.
            shadow_ch = prev_row[c - 1] if 0 < c <= width else " "
            if shadow_ch != " ":
                line.append("█", style=shadow)
            else:
                line.append(" ")
        if r < _ROWS:
            text.append_text(line)
            text.append("\n")
        else:
            text.append_text(line)
    return text


def _splash() -> str:
    day = _dt.date.today().toordinal()
    return SPLASHES[day % len(SPLASHES)]


class HomeScreen(BaseScreen):
    SCREEN_ID = "home"
    TOOLBAR_COMMANDS = ["nav.ask", "nav.continue", "view.refresh", "preferences.open"]
    HINTS = ["↑↓ Move", "⏎ Select", "Esc Back", "^Q Quit"]
    BINDINGS = [
        Binding("left", "menu_prev", "Previous", show=False),
        Binding("right", "menu_next", "Next", show=False),
        Binding("up", "menu_prev_row", "Up", show=False),
        Binding("down", "menu_next_row", "Down", show=False),
    ]

    def content(self) -> ComposeResult:
        with Vertical(id="home"):
            with Vertical(id="home-center"):
                yield Static(build_logo(), id="home-logo", classes="home-logo")
                splash = Text(justify="center")
                splash.append("» ", style="bold #F2C94C")
                splash.append(_splash(), style="bold #F2C94C")
                splash.append(" «", style="bold #F2C94C")
                yield Static(splash, id="home-splash", classes="home-splash")
                with Vertical(id="home-menu"):
                    for entry in MENU_ITEMS:
                        yield Button(
                            f"{entry.glyph}  {entry.label}",
                            id=f"menu-{entry.id}",
                            classes=f"big-btn mc-btn -{entry.color}",
                        )
                yield Static("", id="home-status", classes="home-status")

    async def on_mount(self) -> None:
        self._render_status(None)
        self._update_focus_hint()
        if MENU_ITEMS:
            try:
                self.query_one(f"#menu-{MENU_ITEMS[0].id}", Button).focus()
            except Exception:
                pass
        await self._load(self.client.home())

    # ------------------------------------------------------------------ focus
    def _buttons(self) -> list[Button]:
        return list(self.query("#home-menu Button"))

    def on_descendant_focus(self, event) -> None:
        self._update_focus_hint()

    def _update_focus_hint(self) -> None:
        focused = getattr(self, "focused", None)
        hint = ""
        if isinstance(focused, Button) and focused.id and focused.id.startswith("menu-"):
            entry = entry_for(focused.id[len("menu-"):])
            if entry is not None:
                hint = entry.hint
        try:
            self.query_one("#home-status", Static).update(self._status_text(focused, hint))
        except Exception:
            pass

    def action_menu_prev(self) -> None:
        self._move_menu(-1)

    def action_menu_next(self) -> None:
        self._move_menu(1)

    def action_menu_prev_row(self) -> None:
        self._move_menu(-1)

    def action_menu_next_row(self) -> None:
        self._move_menu(1)

    def _move_menu(self, delta: int) -> None:
        buttons = self._buttons()
        if not buttons:
            return
        try:
            idx = buttons.index(self.focused)
        except ValueError:
            idx = 0
        buttons[(idx + delta) % len(buttons)].focus()

    # ------------------------------------------------------------------ status
    def _status_text(self, focused, hint: str) -> Text:
        app_state = getattr(self.app, "state", None)
        daemon = getattr(app_state, "daemon_status", "offline")
        version = getattr(app_state, "version", "1.0.0")
        t = Text(justify="center")
        dot = "●" if daemon == "running" else "○"
        color = "#78D69B" if daemon == "running" else "#8A9795"
        t.append(f"{dot} {daemon}", style=f"bold {color}")
        t.append("   ·   ", style="#4E5A58")
        t.append(f"v{version}", style="#8A9795")
        if hint:
            t.append("\n")
            t.append(hint, style="#B9C6C4")
        return t

    def _render_status(self, vm: HomeVM | None, error: str | None = None) -> None:
        focused = getattr(self, "focused", None)
        hint = ""
        if isinstance(focused, Button) and focused.id and focused.id.startswith("menu-"):
            entry = entry_for(focused.id[len("menu-"):])
            if entry is not None:
                hint = entry.hint
        if error:
            hint = f"Could not load recent activity: {error}"
        try:
            self.query_one("#home-status", Static).update(self._status_text(focused, hint))
        except Exception:
            return

    def set_state(self, state: str, vm=None, error: str | None = None) -> None:
        # The launcher is always visible; workspace signals go to the footer.
        if state == "error":
            self._render_status(None, error=error)
        elif state == "populated" and isinstance(vm, HomeVM):
            self._render_status(vm)
        elif state in ("empty", "loading"):
            self._render_status(None)
