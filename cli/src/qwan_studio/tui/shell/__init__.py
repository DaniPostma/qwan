"""App shell widgets: TitleBar, Breadcrumb, TabStrip, Toolbar, OverflowMenu,
Pane, InspectorRail, StatusBar, HintBar, Digest. Reactive widgets bound to
AppState signals on the App.
"""

from __future__ import annotations

from rich.text import Text
from textual.app import ComposeResult
from textual.widget import Widget
from textual.widgets import Static, Button, OptionList
from textual.containers import Horizontal, Vertical
from textual.reactive import reactive

from qwan_studio.tui.viewmodels import CommandVM


def _color(widget: Widget, token: str, default: str = "#E6ECEA") -> str:
    """Resolve a theme token (built-in attr or studio-* variable) to a color."""
    try:
        theme = widget.app.current_theme
    except Exception:
        return default
    if hasattr(theme, token):
        val = getattr(theme, token)
        if val:
            return val
    try:
        val = theme.variables.get(token)  # type: ignore[union-attr]
        if val:
            return val
    except Exception:
        pass
    return default


class AppShell(Vertical):
    """The fixed row map shell: title, hairline, breadcrumb, toolbar, hairline,
    content, status, hints."""

    def __init__(self, state) -> None:
        super().__init__(id="shell")
        self.state = state


class TitleBar(Static):
    """Row 1: left brand + workspace, center screen, right conn/theme/version."""

    def render_state(self) -> str:
        s = self.app.state
        conn = getattr(s, "daemon_status", "offline")
        conn_glyph = {"running": "●", "offline": "○", "reconnecting": "◌", "crashed": "✕"}.get(conn, "○")
        return (f"QWAN Studio · {getattr(s,'workspace','')}"
                f"  {getattr(s,'screen_id','Home').title()}"
                f"  {conn_glyph} {conn}  {getattr(s,'theme','calm-dark')}  v{getattr(s,'version','1.0.0')}")

    def render(self) -> Text:
        s = getattr(self.app, "state", None)
        if s is None:
            return Text("")
        accent = _color(self, "accent", "#58D6C7")
        fg = _color(self, "foreground", "#E6ECEA")
        muted = _color(self, "studio-ink-muted", "#8A9795")
        secondary = _color(self, "studio-ink-secondary", "#B9C6C4")
        bg = _color(self, "background", "#0B0F12")
        conn = getattr(s, "daemon_status", "offline")
        conn_glyph = {"running": "●", "offline": "○", "reconnecting": "◌", "crashed": "✕"}.get(conn, "○")
        conn_color = {"running": "#78D69B", "offline": muted, "reconnecting": "#D9B36C",
                      "crashed": "#F0807B"}.get(conn, muted)

        left = Text()
        left.append(" ◆ ", style=f"bold {accent}")
        left.append("QWAN Studio", style=f"bold {fg}")
        left.append(f"  ·  {getattr(s, 'workspace', '')}", style=muted)

        center = Text()
        center.append(f" {getattr(s, 'screen_id', 'Home').title()} ", style=f"bold {bg} on {accent}")

        right = Text()
        right.append(f"{conn_glyph} {conn}", style=conn_color)
        right.append(f"   {getattr(s, 'theme', 'calm-dark')}   v{getattr(s, 'version', '1.0.0')} ", style=secondary)

        width = self.size.width or 0
        if width <= 0:
            try:
                width = self.app.size.width
            except Exception:
                width = 80
        ll, cl, rl = len(left.plain), len(center.plain), len(right.plain)
        if width < 70:
            # compact title bar
            line = Text()
            line.append(" ◆ ", style=f"bold {accent}")
            line.append("QWAN Studio", style=f"bold {fg}")
            line.append("  ·  ")
            line.append(center)
            line.append(f"  {conn_glyph}", style=conn_color)
            return line
        target = max(ll + 1, (width - cl) // 2)
        gap1 = max(1, target - ll)
        used = ll + gap1 + cl
        gap2 = max(1, width - used - rl)
        return left + Text(" " * gap1) + center + Text(" " * gap2) + right


class Breadcrumb(Static):
    """Row 3 left: breadcrumb trail."""

    def render_state(self, trail: list[str] | None = None) -> str:
        trail = trail or ["Home"]
        return " › ".join(trail)

    def render(self) -> Text:
        s = getattr(self.app, "state", None)
        current = (getattr(s, "screen_id", "home") or "home").title()
        fg = _color(self, "foreground", "#E6ECEA")
        accent = _color(self, "accent", "#58D6C7")
        muted = _color(self, "studio-ink-muted", "#8A9795")
        t = Text()
        if current != "Home":
            t.append("Home", style=muted)
            t.append("  ›  ", style=muted)
        t.append("▸ ", style=f"bold {accent}")
        t.append(current, style=f"bold {fg}")
        if s is not None and getattr(s, "active_bank", None):
            t.append(f"   ·   bank {s.active_bank}", style=muted)
        return t


class TabStrip(Static):
    """Row 3 right: tabs with dirty dots and close glyphs."""

    def render_state(self, tabs: list[dict] | None = None, active: str = "home") -> str:
        tabs = tabs or [{"id": "home", "name": "Home", "dirty": False}]
        parts = []
        for t in tabs:
            mark = "●" if t.get("dirty") else ""
            parts.append(f"{mark}{t['name']} ✕" if t["id"] != active else f"[{mark}{t['name']}]")
        return "  ".join(parts)

    def render(self) -> Text:
        s = getattr(self.app, "state", None)
        tabs = getattr(s, "tabs", None) if s is not None else None
        active = getattr(s, "screen_id", "home") if s is not None else "home"
        if not tabs:
            return Text("")
        accent = _color(self, "accent", "#58D6C7")
        muted = _color(self, "studio-ink-muted", "#8A9795")
        t = Text()
        for i, tab in enumerate(tabs):
            if i:
                t.append("   ")
            if tab.get("id") == active:
                t.append(f" {tab.get('name', '')} ", style=f"bold {accent}")
            else:
                t.append(f"{tab.get('name', '')}", style=muted)
        return t


class Toolbar(Horizontal):
    """Row 5: persistent clickable navigation bar + contextual commands."""

    NAV = [
        ("home", "Home"), ("ask", "Ask"), ("bank", "Bank"),
        ("proof", "Proof"), ("verify", "Verify"),
        ("preferences", "Settings"), ("help", "Help"),
    ]

    def __init__(self, commands: list[CommandVM] | None = None,
                 active: str = "home") -> None:
        super().__init__(id="toolbar")
        self.commands = commands or []
        self.active = active

    def compose(self) -> ComposeResult:
        for sid, label in self.NAV:
            classes = "nav -active" if sid == self.active else "nav"
            yield Button(label, id=f"nav-{sid}", classes=classes)
        yield Button("Quit", id="nav-quit", classes="nav nav-quit")

    def compose_buttons(self) -> str:
        parts = []
        for c in self.commands:
            parts.append(f"[{c.title}]")
        return "  ".join(parts)


class OverflowMenu(Widget):
    """⋮ popover: grouped commands with key hints and disabled reasons."""

    def __init__(self, groups: list[tuple[str, list[dict]]] | None = None) -> None:
        super().__init__()
        self.groups = groups or []


class Pane(Widget):
    """A content pane: title row (name, ⋮, ✕) + body; single-line border."""

    def __init__(self, name: str = "Pane") -> None:
        super().__init__()
        self.name = name
        self.focused = False

    def render_state(self) -> str:
        return f"{self.name}  ⋮  ✕"


class InspectorRail(Static):
    """Right rail: section stack of labeled key/value rows + action links."""

    def render_state(self, rows: list[tuple[str, str]] | None = None) -> str:
        rows = rows or []
        lines = [f"{k}: {v}" for k, v in rows]
        return "\n".join(lines) if lines else "Inspector empty"

    def render(self) -> Text:
        muted = _color(self, "studio-ink-muted", "#8A9795")
        return Text(self.render_state(), style=muted)


class StatusBar(Static):
    """Row −2: left bank state, center active job, right notifications + help."""

    def render_state(self) -> str:
        s = self.app.state
        job = getattr(s, "active_job", None)
        prog = getattr(s, "job_progress", 0.0)
        job_txt = f"{job} {prog:.0f}%" if job else "idle"
        return (f"{getattr(s,'active_bank','') or 'no bank'} · "
                f"{job_txt}   ◉ {getattr(s,'unread_notifications',0)}   ? Help")

    def render(self) -> Text:
        s = getattr(self.app, "state", None)
        if s is None:
            return Text("")
        muted = _color(self, "studio-ink-muted", "#8A9795")
        secondary = _color(self, "studio-ink-secondary", "#B9C6C4")
        accent = _color(self, "accent", "#58D6C7")
        success = _color(self, "success", "#78D69B")
        bank = getattr(s, "active_bank", None) or "no bank"
        job = getattr(s, "active_job", None)
        prog = getattr(s, "job_progress", 0.0)
        left = Text()
        left.append(" ▣ ", style=accent)
        left.append(bank, style=secondary)
        left.append("   ·   ")
        if job:
            left.append(f"◌ {job} {prog:.0f}%", style="#D9B36C")
        else:
            left.append("● idle", style=success)
        right = Text()
        right.append(f"◉ {getattr(s, 'unread_notifications', 0)}", style=secondary)
        right.append("   ·   ", style=muted)
        right.append("? Help", style=accent)
        right.append(" ")
        width = self.size.width or 0
        if width <= 0:
            try:
                width = self.app.size.width
            except Exception:
                width = 80
        gap = max(1, width - len(left.plain) - len(right.plain))
        return left + Text(" " * gap) + right


class HintBar(Static):
    """Row −1: contextual key hints generated from the command registry."""

    DEFAULT_HINTS = ["↑↓ Navigate", "⏎ Select", "Esc Back", "^Q Quit"]

    def render_state(self) -> str:
        hints = self.DEFAULT_HINTS
        try:
            hints = getattr(self.app.state, "hints", None) or self.DEFAULT_HINTS
        except Exception:
            pass
        return "   ".join(hints)

    def render(self) -> Text:
        try:
            hints = getattr(self.app.state, "hints", None) or self.DEFAULT_HINTS
        except Exception:
            hints = self.DEFAULT_HINTS
        accent = _color(self, "accent", "#58D6C7")
        muted = _color(self, "studio-ink-muted", "#8A9795")
        t = Text()
        for i, hint in enumerate(hints):
            if i:
                t.append("   ")
            parts = hint.split(" ", 1)
            t.append(parts[0], style=f"bold {accent}")
            if len(parts) > 1:
                t.append(" " + parts[1], style=muted)
        return t


class Digest(Static):
    """Single digest line under the titlebar (return digest)."""

    text: str = ""

    def render_state(self) -> str:
        return self.text
