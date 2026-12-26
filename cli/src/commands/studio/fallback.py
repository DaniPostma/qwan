"""Non-TTY / no-Textual fallback overview for ``qwan studio``."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any, TextIO

from .constants import (
    APP_NAME,
    FALLBACK_VERSION,
    SHORTCUTS,
    TABS,
    TAB_DESCRIPTIONS,
    TAB_LABELS,
    TAB_SHORTCUTS,
)
from .discovery import discover_modules
from .state import StudioStateStore


def _time_ago(timestamp: float) -> str:
    if timestamp <= 0:
        return "unknown time"
    delta = max(0.0, time.time() - timestamp)
    if delta < 60:
        return "just now"
    if delta < 3600:
        return f"{int(delta // 60)}m ago"
    if delta < 86400:
        return f"{int(delta // 3600)}h ago"
    return f"{int(delta // 86400)}d ago"


def build_overview(
    store: StudioStateStore,
    active_tab: str | None = None,
    model: str | None = None,
    theme: str | None = None,
    workspace: str | Path | None = None,
    reason: str | None = None,
) -> dict[str, Any]:
    """Build a JSON-serialisable overview of the studio session.

    Overrides are applied to the returned snapshot only; the state file is not
    written by the fallback path.
    """
    state = store.state
    tab = active_tab if active_tab in TABS else state.active_tab
    selected_theme = theme if theme in ("dark", "light") else state.theme
    selected_model = state.model if model is None else (str(Path(model).expanduser()) if model.strip() else None)
    ws_raw = str(Path(workspace).expanduser()) if workspace is not None else state.workspace
    ws_path = Path(ws_raw) if ws_raw else Path.cwd()

    module_statuses = discover_modules()
    tabs = []
    for status in module_statuses:
        tabs.append(
            {
                "id": status.tab,
                "label": status.label,
                "shortcut": TAB_SHORTCUTS[status.tab],
                "active": status.tab == tab,
                "status": status.status,
                "module": status.module,
                "expected_path": status.path,
                "description": status.description,
                "cli_hint": status.cli_hint,
            }
        )

    recent = []
    for entry in state.recent:
        path = Path(entry.path).expanduser()
        recent.append(
            {
                "path": entry.path,
                "title": entry.title,
                "kind": entry.kind,
                "tab": entry.tab,
                "exists": path.exists(),
                "timestamp": float(entry.timestamp),
                "time_ago": _time_ago(entry.timestamp),
            }
        )

    model_exists = bool(selected_model and Path(selected_model).expanduser().exists())
    overview: dict[str, Any] = {
        "app": APP_NAME,
        "version": _read_version(),
        "mode": "overview",
        "reason": reason or "",
        "workspace": str(ws_path),
        "workspace_exists": ws_path.is_dir(),
        "model": selected_model,
        "model_exists": model_exists,
        "theme": selected_theme,
        "active_tab": tab,
        "active_tab_label": TAB_LABELS.get(tab, tab),
        "state_file": str(store.path),
        "state_loaded": store.path.is_file(),
        "load_error": store.load_error,
        "save_error": store.save_error,
        "tabs": tabs,
        "recent": recent,
        "shortcuts": [{"key": key, "description": description} for key, description in SHORTCUTS],
        "module_root": str(_module_root()),
        "hint": (
            "Run `qwan studio` in an interactive terminal with Textual installed for the full "
            "UI, or pass --tui to force it. Use --json for machine-readable output."
        ),
    }
    return overview


def _read_version() -> str:
    try:
        candidate = Path(__file__).resolve().parents[4] / "VERSION"
        if candidate.is_file():
            text = candidate.read_text(encoding="utf-8").strip()
            if text:
                return text
    except OSError:
        pass
    return FALLBACK_VERSION


def _module_root() -> Path:
    from .discovery import src_root

    return src_root()


def format_plain(overview: dict[str, Any]) -> str:
    lines: list[str] = []
    title = f"{overview['app']} {overview['version']} - session overview"
    lines.append(title)
    lines.append("=" * len(title))
    if overview.get("reason"):
        lines.append(f"Interactive TUI unavailable: {overview['reason']}")
        lines.append("")
    lines.append(f"Workspace  : {overview['workspace']}" + ("" if overview.get("workspace_exists") else " (missing)"))
    model = overview.get("model")
    if model:
        lines.append(f"Model      : {model}" + ("" if overview.get("model_exists") else " (missing)"))
    else:
        lines.append("Model      : (none selected)")
    lines.append(f"Theme      : {overview['theme']}")
    lines.append(f"Active tab : {overview['active_tab']} ({overview['active_tab_label']})")
    lines.append(f"State file : {overview['state_file']}" + ("" if overview.get("state_loaded") else " (new session)"))
    if overview.get("load_error"):
        lines.append(f"State warn : {overview['load_error']}")
    if overview.get("save_error"):
        lines.append(f"State warn : {overview['save_error']}")
    lines.append("")

    lines.append("Tabs:")
    for tab in overview["tabs"]:
        if tab["status"] == "builtin":
            detail = "built-in"
        elif tab["status"] == "installed":
            detail = f"installed ({tab['module']})"
        else:
            if tab["expected_path"]:
                detail = f"module not yet installed - {tab['expected_path']}"
            elif tab["module"]:
                detail = f"module not yet installed - {tab['module']}"
            else:
                detail = "module not yet installed"
        marker = "*" if tab["active"] else " "
        lines.append(f" {marker} [{tab['shortcut']}] {tab['label']:<14} {detail}")
    lines.append("")

    lines.append("Recent work:")
    if not overview["recent"]:
        lines.append("  (no recent items yet - select a model or open the Models tab in the TUI)")
    else:
        for entry in overview["recent"][:10]:
            missing = "" if entry["exists"] else " (missing)"
            lines.append(
                f"  - {entry['title']} [{entry['kind']}] {entry['path']} "
                f"({entry['time_ago']}){missing}"
            )
        if len(overview["recent"]) > 10:
            lines.append(f"  ... and {len(overview['recent']) - 10} more")
    lines.append("")

    lines.append("Studio modules:")
    for tab in overview["tabs"]:
        if tab["status"] == "builtin":
            continue
        state_label = "installed" if tab["status"] == "installed" else "not yet installed"
        expected = tab["expected_path"] or "(no path)"
        lines.append(f"  - {tab['label']:<14} {state_label:<17} {expected}")
    lines.append("")

    lines.append("Shortcuts (interactive TUI):")
    for item in overview["shortcuts"]:
        lines.append(f"  {item['key']:<10} {item['description']}")
    lines.append("")
    lines.append(f"Hint: {overview['hint']}")
    return "\n".join(lines)


def _render_rich(overview: dict[str, Any], stream: TextIO) -> bool:
    try:
        from rich.console import Console
        from rich.panel import Panel
        from rich.table import Table
        from rich.text import Text
    except Exception:
        return False

    console = Console(file=stream, highlight=False, soft_wrap=False)
    console.print(
        Panel(
            Text(
                f"{overview['app']} {overview['version']}\n"
                "Keyboard-first local model workbench: compile, inspect, train and manage jobs.",
                style="bold",
            ),
            border_style="cyan",
            title="Session overview",
        )
    )
    if overview.get("reason"):
        console.print(
            Panel(
                Text(f"Interactive TUI unavailable: {overview['reason']}", style="yellow"),
                border_style="yellow",
            )
        )

    summary = Table.grid(padding=(0, 2))
    summary.add_column(style="bold", no_wrap=True)
    summary.add_column()
    workspace_text = Text(overview["workspace"])
    if not overview.get("workspace_exists"):
        workspace_text.append(" (missing)", style="yellow")
    summary.add_row("Workspace", workspace_text)
    if overview.get("model"):
        model_text = Text(overview["model"])
        if not overview.get("model_exists"):
            model_text.append(" (missing)", style="yellow")
        summary.add_row("Model", model_text)
    else:
        summary.add_row("Model", Text("(none selected)", style="dim"))
    summary.add_row("Theme", Text(overview["theme"]))
    summary.add_row("Active tab", Text(f"{overview['active_tab']} ({overview['active_tab_label']})"))
    state_text = Text(overview["state_file"])
    if not overview.get("state_loaded"):
        state_text.append(" (new session)", style="dim")
    summary.add_row("State file", state_text)
    for key in ("load_error", "save_error"):
        if overview.get(key):
            summary.add_row("State warning", Text(overview[key], style="yellow"))
    console.print(summary)

    tabs_table = Table(title="Tabs", title_style="bold", show_edge=False, pad_edge=False)
    tabs_table.add_column("", width=2)
    tabs_table.add_column("Key", justify="right", style="dim")
    tabs_table.add_column("Tab", style="bold")
    tabs_table.add_column("State")
    tabs_table.add_column("Module / path", style="dim")
    for tab in overview["tabs"]:
        if tab["status"] == "builtin":
            state_text = Text("built-in", style="green")
            detail = Text("native view")
        elif tab["status"] == "installed":
            state_text = Text("installed", style="green")
            detail = Text(tab["module"] or "")
        else:
            state_text = Text("not yet installed", style="yellow")
            location = tab["expected_path"] or ""
            detail = Text(location)
            if location:
                try:
                    uri = (Path(overview["module_root"]) / location).as_uri()
                    detail.stylize(f"link {uri}")
                except Exception:
                    pass
        tabs_table.add_row(
            Text("*" if tab["active"] else " ", style="cyan"),
            tab["shortcut"],
            tab["label"],
            state_text,
            detail,
        )
    console.print(tabs_table)

    if overview["recent"]:
        recent_table = Table(title="Recent work", title_style="bold", show_edge=False, pad_edge=False)
        recent_table.add_column("Title", style="bold")
        recent_table.add_column("Kind", style="dim")
        recent_table.add_column("Path", style="dim")
        recent_table.add_column("When", style="dim")
        for entry in overview["recent"][:10]:
            path_text = Text(entry["path"])
            if not entry["exists"]:
                path_text.append(" (missing)", style="yellow")
            recent_table.add_row(
                Text(entry["title"]),
                Text(entry["kind"]),
                path_text,
                Text(entry["time_ago"]),
            )
        console.print(recent_table)
    else:
        console.print(
            Panel(
                Text("No recent work yet. Select a model from the TUI model picker (Ctrl+O).", style="dim"),
                title="Recent work",
                title_align="left",
                border_style="dim",
            )
        )

    keys_table = Table(title="Shortcuts (interactive TUI)", title_style="bold", show_edge=False, pad_edge=False)
    keys_table.add_column("Key", style="bold", no_wrap=True)
    keys_table.add_column("Action")
    for item in overview["shortcuts"]:
        keys_table.add_row(item["key"], item["description"])
    console.print(keys_table)
    console.print(Text(f"Hint: {overview['hint']}", style="dim"))
    return True


def print_overview(
    overview: dict[str, Any],
    *,
    plain: bool = False,
    as_json: bool = False,
    use_rich: bool = False,
    stream: TextIO | None = None,
) -> int:
    out = stream or sys.stdout
    if as_json:
        out.write(json.dumps(overview, indent=2, sort_keys=False) + "\n")
        out.flush()
        return 0
    if use_rich and not plain:
        if _render_rich(overview, out):
            out.flush()
            return 0
    out.write(format_plain(overview) + "\n")
    out.flush()
    return 0


def render_overview(overview: dict[str, Any]) -> str:
    return format_plain(overview)
