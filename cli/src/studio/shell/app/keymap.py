"""Key notation, live key hints, and command palette catalog for the shell.

Key labels live in this keymap definition module; renderers consume the
resulting hint rows and palette entries from here so the hints, help overlay,
and palette never drift from the effective bindings.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Optional, Sequence, Tuple

from .models import SCREEN_SPECS, ActionSpec, Breakpoint, KeyHint, ScreenSpec

KEY_HELP = "?"
KEY_COMMANDS = "Ctrl-K"
KEY_INTERRUPT = "Ctrl-C"
KEY_QUIT = "Ctrl-Q"
KEY_ESCAPE = "Esc"
KEY_ENTER = "Enter"
KEY_TAB = "Tab"
KEY_SHIFT_TAB = "Shift-Tab"
KEY_F1 = "F1"
KEY_F2 = "F2"
KEY_F6 = "F6"
KEY_F8 = "F8"
KEY_CTRL_B = "Ctrl-B"
KEY_CTRL_Y = "Ctrl-Y"
KEY_CTRL_R = "Ctrl-R"
KEY_CTRL_L = "Ctrl-L"
KEY_CTRL_SLASH = "Ctrl-\\"
KEY_SHIFT_F6 = "Shift-F6"
KEY_CTRL_PAGEUP = "Ctrl-PageUp"
KEY_CTRL_PAGEDOWN = "Ctrl-PageDown"
KEY_CTRL_ENTER = "Ctrl-Enter"

ROUTE_KEY_ORDER: Tuple[str, ...] = (
    "home",
    "compiler",
    "train",
    "inspect",
    "run",
    "chat",
    "plugins",
    "retrieval",
    "settings",
    "doctor",
    "ingest",
    "index",
    "onboarding",
)

SCREEN_GLYPHS: Mapping[str, str] = {
    "home": "ui_home",
    "retrieval": "retrieval_search",
    "ingest": "ui_download",
    "index": "retrieval_index",
    "compiler": "ui_play",
    "train": "ui_play",
    "inspect": "ui_file",
    "run": "ui_terminal",
    "chat": "ui_file",
    "plugins": "ui_folder",
    "doctor": "success",
    "settings": "ui_settings",
    "onboarding": "ui_home",
}

SCREEN_LABELS: Mapping[str, str] = {
    "home": "Home",
    "retrieval": "Retrieval",
    "ingest": "Ingest",
    "index": "Index",
    "compiler": "Compiler",
    "train": "Train",
    "inspect": "Inspect",
    "run": "Run",
    "chat": "Chat",
    "plugins": "Plugins",
    "doctor": "Doctor",
    "settings": "Settings",
    "onboarding": "Onboarding",
}

MOUSE_HELP_ROWS: Tuple[Tuple[str, str], ...] = (
    ("Left click", "Focus and activate the control or select its row"),
    ("Double-click", "Activate a row like Enter"),
    ("Drag divider", "Resize adjacent panes live; release commits"),
    ("Double-click divider", "Reset the pane split to the default ratio"),
    ("Wheel", "Scroll the pane under the pointer by three rows"),
    ("Hover", "Preview only; never moves focus or changes data"),
    ("Right/middle click", "Unbound and ignored"),
)

HELP_TABS: Tuple[str, ...] = (
    "Overview",
    "Navigation",
    "Screen",
    "Commands",
    "Mouse & Keys",
)

GLOBAL_BINDINGS: Tuple[Tuple[str, str], ...] = (
    (KEY_COMMANDS, "Open or close the command palette"),
    (":", "Open the command palette in command mode"),
    (f"{KEY_HELP} / {KEY_F1}", "Open help and restore focus on close"),
    (f"{KEY_TAB} / {KEY_SHIFT_TAB}", "Move widget focus forward or back"),
    (f"{KEY_F6} / {KEY_SHIFT_F6}", "Jump between regions with focus memory"),
    (KEY_CTRL_B, "Toggle the sidebar or its overlay"),
    (f"{KEY_CTRL_SLASH}", "Show or hide the context panel"),
    (KEY_F2, "Cycle the session theme and name it in the status bar"),
    (KEY_CTRL_Y, "Cycle comfortable, compact, and dense density"),
    (KEY_F8, "Open notification history"),
    (KEY_CTRL_R, "Refresh the current screen without moving focus"),
    (KEY_CTRL_L, "Redraw the shell"),
    (KEY_CTRL_C, "Cancel an active job, close an overlay, or arm quit"),
    (f"{KEY_CTRL_PAGEUP} / {KEY_CTRL_PAGEDOWN}", "Switch the active tab in a tabbed pane"),
    ("[ / ]", "Switch the active tab in a tabbed pane"),
    (KEY_ESCAPE, "Close an overlay or pending chord and return focus"),
    (f"{KEY_QUIT} / q", "Quit outside text entry; confirm while a job runs"),
)

SCREEN_SHORTCUTS: Mapping[str, Tuple[Tuple[str, str], ...]] = {
    "home": (
        ("Arrows / Tab", "Walk retrieval stations in pipeline order"),
        ("Enter / o", "Open the focused station or its primary action"),
        ("L", "Toggle the station list fallback"),
        ("r", "Refresh the retrieval snapshot"),
    ),
    "retrieval": (
        ("/", "Focus the query composer"),
        (f"{KEY_CTRL_ENTER} / Enter", "Run the query"),
        ("e", "Toggle explain and score breakdown"),
        ("c", "Toggle citations"),
        ("d", "Toggle raw score detail"),
        ("o", "Open the selected candidate source"),
        ("r", "Rerun the current query"),
    ),
    "ingest": (
        ("a", "Add a local source path"),
        ("p", "Pause or resume the ingest queue"),
        ("Enter", "Inspect the selected queue item"),
        ("x", "Cancel the selected queued item with confirmation"),
        ("r", "Retry failed ingest items"),
    ),
    "index": (
        ("b", "Rebuild the index with confirmation"),
        ("v", "Verify index integrity"),
        ("s", "Toggle the stale-only filter"),
        ("/", "Filter index rows"),
    ),
    "train": (
        (KEY_INTERRUPT, "Checkpoint and stop the active training run"),
        ("l", "Focus logs"),
        ("c", "Focus checkpoints"),
    ),
    "doctor": (
        ("r", "Recheck local health"),
        ("p", "Toggle watch mode"),
        ("f", "Apply a safe fix with confirmation"),
        ("/", "Filter checks"),
    ),
    "settings": (
        ("/", "Search settings"),
        ("Enter", "Edit or select a setting"),
        ("s", "Save changes"),
        ("d", "Show the pending diff"),
        ("u", "Revert pending changes"),
    ),
    "plugins": (
        ("Enter", "Open plugin detail"),
        ("e", "Enable or disable with confirmation"),
        ("d", "Recheck plugin trust and digest"),
        ("/", "Filter plugins"),
    ),
    "run": (
        ("/", "Focus the prompt composer"),
        (KEY_CTRL_ENTER, "Run with current retrieval context"),
        ("c", "Toggle citations"),
    ),
    "chat": (
        ("/", "Focus the composer"),
        (KEY_CTRL_ENTER, "Send with grounded retrieval"),
        ("c", "Toggle citations"),
        ("e", "Open the latest trace"),
    ),
    "inspect": (
        ("[ / ]", "Switch inspect area tabs"),
        ("Enter", "Open the selected item detail"),
    ),
    "compiler": (
        ("Enter", "Open the selected diagnostic"),
        ("r", "Rerun compile diagnostics"),
    ),
    "onboarding": (
        ("Enter", "Continue to the next step"),
        ("b", "Go back to the previous step"),
        ("s", "Skip optional setup"),
    ),
}

_KEY_ALIASES: Mapping[str, str] = {
    "escape": KEY_ESCAPE,
    "esc": KEY_ESCAPE,
    "enter": KEY_ENTER,
    "return": KEY_ENTER,
    "tab": KEY_TAB,
    "shift+tab": KEY_SHIFT_TAB,
    "backtab": KEY_SHIFT_TAB,
    "backspace": "Backspace",
    "delete": "Delete",
    "up": "Up",
    "down": "Down",
    "left": "Left",
    "right": "Right",
    "home": "Home",
    "end": "End",
    "pageup": "PageUp",
    "pagedown": "PageDown",
    "space": "Space",
    "question_mark": KEY_HELP,
    "question": KEY_HELP,
    "colon": ":",
    "slash": "/",
    "ctrl+k": KEY_COMMANDS,
    "ctrl+q": KEY_QUIT,
    "ctrl+c": KEY_INTERRUPT,
    "ctrl+b": KEY_CTRL_B,
    "ctrl+y": KEY_CTRL_Y,
    "ctrl+r": KEY_CTRL_R,
    "ctrl+l": KEY_CTRL_L,
    "ctrl+\\": KEY_CTRL_SLASH,
    "ctrl+backslash": KEY_CTRL_SLASH,
    "ctrl+enter": KEY_CTRL_ENTER,
    "ctrl+a": "Ctrl-A",
    "ctrl+e": "Ctrl-E",
    "ctrl+u": "Ctrl-U",
    "ctrl+w": "Ctrl-W",
    "ctrl+p": "Ctrl-P",
    "ctrl+n": "Ctrl-N",
    "ctrl+d": "Ctrl-D",
    "ctrl+f": "Ctrl-F",
    "ctrl+pageup": KEY_CTRL_PAGEUP,
    "ctrl+pagedown": KEY_CTRL_PAGEDOWN,
    "shift+f6": KEY_SHIFT_F6,
    "f1": KEY_F1,
    "f2": KEY_F2,
    "f6": KEY_F6,
    "f8": KEY_F8,
    "alt+1": "Alt-1",
    "alt+2": "Alt-2",
    "alt+3": "Alt-3",
    "alt+4": "Alt-4",
    "alt+5": "Alt-5",
    "alt+6": "Alt-6",
    "alt+7": "Alt-7",
    "alt+8": "Alt-8",
    "alt+9": "Alt-9",
}

ALT_ROUTES: Mapping[str, str] = {
    "Alt-1": "home",
    "Alt-2": "compiler",
    "Alt-3": "train",
    "Alt-4": "inspect",
    "Alt-5": "run",
    "Alt-6": "chat",
    "Alt-7": "plugins",
    "Alt-8": "retrieval",
    "Alt-9": "settings",
}

CHORDS: Mapping[str, Mapping[str, str]] = {
    "g": {
        "g": "go.home",
        "d": "go.doctor",
        "i": "go.ingest",
        "q": "go.retrieval",
        "x": "go.index",
        "c": "go.compiler",
        "t": "go.train",
        "s": "go.settings",
        "p": "go.plugins",
        "r": "go.retrieval",
        "e": "retrieval.trace",
    }
}


def normalize_key(key: str) -> str:
    """Map Textual or CLI key names to the shell canonical notation."""

    raw = str(key)
    lowered = raw.strip().lower()
    if lowered in _KEY_ALIASES:
        return _KEY_ALIASES[lowered]
    if lowered.startswith("alt+") and len(lowered) == 5 and lowered[4].isdigit():
        return "Alt-" + lowered[4]
    if raw == " ":
        return "Space"
    if len(raw) == 1:
        return raw
    return raw


def route_key_for_index(index: int) -> Optional[str]:
    key = f"Alt-{index}"
    return ALT_ROUTES.get(key)


def default_key_hints(
    screen: str,
    breakpoint: Breakpoint,
    *,
    overlay: Optional[str] = None,
    modal_label: str = "",
    keymap_mode: str = "default",
) -> Tuple[KeyHint, ...]:
    """Return live key hints for the hint row.

    At widths below 72 columns only help and commands remain (or the current
    modal's cancel/confirm labels).
    """

    if overlay and overlay not in ("none", ""):
        if overlay == "confirm":
            return (
                KeyHint(KEY_ENTER, "confirm"),
                KeyHint(KEY_TAB, "focus"),
                KeyHint(KEY_ESCAPE, "cancel"),
            )
        if overlay == "input":
            return (
                KeyHint(KEY_ENTER, "submit"),
                KeyHint(KEY_ESCAPE, "cancel"),
            )
        return (
            KeyHint(KEY_TAB, "focus"),
            KeyHint(KEY_ENTER, "select"),
            KeyHint(KEY_ESCAPE, "close"),
        )
    if breakpoint in (Breakpoint.COMPACT, Breakpoint.NARROW):
        return (
            KeyHint(KEY_HELP, "help"),
            KeyHint(KEY_COMMANDS, "commands"),
        )
    spec = SCREEN_SPECS.get(screen) or SCREEN_SPECS["home"]
    screen_hints = SCREEN_SHORTCUTS.get(spec.id, ())
    if spec.id == "retrieval":
        hints = (
            KeyHint("/", "query"),
            KeyHint(KEY_CTRL_ENTER, "run"),
            KeyHint("e", "explain"),
            KeyHint(KEY_HELP, "help"),
            KeyHint(KEY_COMMANDS, "commands"),
        )
    elif spec.id == "home":
        hints = (
            KeyHint(KEY_TAB, "stations"),
            KeyHint(KEY_ENTER, "open"),
            KeyHint("L", "list"),
            KeyHint(KEY_HELP, "help"),
            KeyHint(KEY_COMMANDS, "commands"),
        )
    elif spec.id == "ingest":
        hints = (
            KeyHint("a", "add source"),
            KeyHint("p", "pause"),
            KeyHint("r", "retry"),
            KeyHint(KEY_HELP, "help"),
            KeyHint(KEY_COMMANDS, "commands"),
        )
    elif spec.id == "index":
        hints = (
            KeyHint("b", "rebuild"),
            KeyHint("v", "verify"),
            KeyHint("s", "stale"),
            KeyHint(KEY_HELP, "help"),
            KeyHint(KEY_COMMANDS, "commands"),
        )
    elif screen_hints:
        picked = [KeyHint(k, desc) for k, desc in screen_hints[:3]]
        hints = tuple(picked) + (
            KeyHint(KEY_HELP, "help"),
            KeyHint(KEY_COMMANDS, "commands"),
        )
    else:
        hints = (
            KeyHint(KEY_TAB, "focus"),
            KeyHint(KEY_ENTER, "open"),
            KeyHint(KEY_HELP, "help"),
            KeyHint(KEY_COMMANDS, "commands"),
        )
    del keymap_mode  # hints derive from the effective screen keymap above
    return hints


def help_lines_for_screen(screen: str) -> Tuple[str, ...]:
    spec = SCREEN_SPECS.get(screen) or SCREEN_SPECS["home"]
    lines = [spec.summary]
    for keys, desc in SCREEN_SHORTCUTS.get(spec.id, ()):
        lines.append(f"{keys}: {desc}")
    return tuple(lines)


def _station_actions(station_ids: Sequence[str], labels: Mapping[str, str]) -> list[ActionSpec]:
    actions: list[ActionSpec] = []
    for station_id in station_ids:
        label = labels.get(station_id, station_id)
        actions.append(
            ActionSpec(
                id=f"retrieval.goto.{station_id}",
                label=f"Retrieval: Go to {label}",
                description=f"Open the {label} station and its controls.",
                group="Retrieval",
            )
        )
    return actions


STATION_LABELS: Mapping[str, str] = {
    "source": "Source",
    "ingest": "Ingest",
    "chunk": "Chunk",
    "index": "Index",
    "query": "Query",
    "candidates": "Candidates",
    "score": "Score",
    "rag": "RAG",
    "explain": "Explain",
}


def base_palette_actions(screen: str = "home") -> list[ActionSpec]:
    """Every stable palette action available on a screen.

    Entries are deterministic and ordered by group.  Screen-specific
    destructive actions carry their confirmation copy so selecting them opens
    a Cancel-default confirm modal before anything runs.
    """

    actions: list[ActionSpec] = []
    for route in ROUTE_KEY_ORDER:
        label = SCREEN_LABELS.get(route, route.title())
        key = ""
        for alt, mapped in ALT_ROUTES.items():
            if mapped == route:
                key = alt
                break
        actions.append(
            ActionSpec(
                id=f"go.{route}",
                label=f"Go: {label}",
                description=(
                    "Open the " + label + " screen."
                    if route != "onboarding"
                    else "Open the local setup flow."
                ),
                group="Go",
                key=key,
            )
        )
    actions.extend(
        _station_actions(
            ("source", "ingest", "chunk", "index", "query", "candidates", "score", "rag", "explain"),
            STATION_LABELS,
        )
    )
    actions.extend(
        [
            ActionSpec(
                id="retrieval.toggle_list",
                label="Retrieval: Toggle list view",
                description="Switch the retrieval hero between the network graph and station list.",
                group="Retrieval",
                key="L",
            ),
            ActionSpec(
                id="retrieval.explain",
                label="Retrieval: Toggle explain detail",
                description="Show or hide the selected candidate score breakdown and trace.",
                group="Retrieval",
                key="e",
            ),
            ActionSpec(
                id="retrieval.citations",
                label="Retrieval: Toggle citations",
                description="Show or hide numbered citations for the current answer.",
                group="Retrieval",
                key="c",
            ),
            ActionSpec(
                id="retrieval.debug_scores",
                label="Retrieval: Toggle raw scores",
                description="Show raw score components alongside normalized values.",
                group="Retrieval",
                key="d",
            ),
            ActionSpec(
                id="retrieval.trace",
                label="Retrieval: Open trace",
                description="Open the pipeline trace and explainability panel.",
                group="Retrieval",
                key="g e",
            ),
        ]
    )
    actions.extend(
        [
            ActionSpec(
                id="pane.focus_divider",
                label="Pane: Focus divider",
                description="Focus a split divider; arrows resize, Enter collapses, Esc returns.",
                group="Pane",
            ),
            ActionSpec(
                id="pane.toggle_sidebar",
                label="Pane: Toggle sidebar",
                description="Expand, collapse, or show the sidebar overlay.",
                group="Pane",
                key=KEY_CTRL_B,
            ),
            ActionSpec(
                id="pane.toggle_context",
                label="Pane: Toggle context panel",
                description="Show or hide the context panel or its drawer.",
                group="Pane",
                key=KEY_CTRL_SLASH,
            ),
            ActionSpec(
                id="pane.focus_next",
                label="Pane: Focus next region",
                description="Jump to the next focus region while remembering per-region focus.",
                group="Pane",
                key=KEY_F6,
            ),
            ActionSpec(
                id="pane.tabs_prev",
                label="Pane: Previous tab",
                description="Switch the active tabbed pane to the previous tab.",
                group="Pane",
                key="[",
            ),
            ActionSpec(
                id="pane.tabs_next",
                label="Pane: Next tab",
                description="Switch the active tabbed pane to the next tab.",
                group="Pane",
                key="]",
            ),
        ]
    )
    actions.extend(
        [
            ActionSpec(
                id="view.density",
                label="View: Density",
                description="Cycle comfortable, compact, and dense spacing.",
                group="View",
                key=KEY_CTRL_Y,
            ),
            ActionSpec(
                id="view.theme",
                label="View: Theme",
                description="Cycle the built-in theme for this session only.",
                group="View",
                key=KEY_F2,
            ),
            ActionSpec(
                id="view.help",
                label="Help: Open help",
                description="Open searchable help for this screen and the live keymap.",
                group="Help",
                key=f"{KEY_HELP} / {KEY_F1}",
            ),
            ActionSpec(
                id="view.notifications",
                label="Notifications: Show history",
                description="Open notification history with errors and warnings.",
                group="Help",
                key=KEY_F8,
            ),
            ActionSpec(
                id="command.palette",
                label="Commands: Open palette",
                description="Search and run any shell command.",
                group="General",
                key=KEY_COMMANDS,
            ),
            ActionSpec(
                id="shell.refresh",
                label="Shell: Refresh screen",
                description="Re-query the current screen service while preserving focus and selection.",
                group="General",
                key=KEY_CTRL_R,
            ),
            ActionSpec(
                id="shell.redraw",
                label="Shell: Redraw",
                description="Repaint the shell without changing data.",
                group="General",
                key=KEY_CTRL_L,
            ),
            ActionSpec(
                id="shell.quit",
                label="Shell: Quit",
                description="Quit Studio; active jobs require confirmation first.",
                group="General",
                key=KEY_QUIT,
            ),
        ]
    )
    if screen == "retrieval":
        actions.extend(
            [
                ActionSpec(
                    id="query.run",
                    label="Query: Run query",
                    description="Run the query in the composer.",
                    group="Query",
                    key=KEY_CTRL_ENTER,
                ),
                ActionSpec(
                    id="query.rerun",
                    label="Query: Rerun",
                    description="Rerun the current query without changing scope.",
                    group="Query",
                    key="r",
                ),
                ActionSpec(
                    id="query.clear",
                    label="Query: Clear",
                    description="Clear the query composer and restore prior results labels.",
                    group="Query",
                ),
                ActionSpec(
                    id="query.cancel",
                    label="Query: Cancel running query",
                    description="Cancel the active query gracefully and keep prior results.",
                    group="Query",
                    key=KEY_INTERRUPT,
                ),
                ActionSpec(
                    id="query.open_source",
                    label="Query: Open selected source",
                    description="Open the source passage for the selected candidate.",
                    group="Query",
                    key="o",
                ),
            ]
        )
    if screen in ("ingest", "home"):
        actions.append(
            ActionSpec(
                id="ingest.add_source",
                label="Ingest: Add source",
                description="Add a local folder or file path to the corpus.",
                group="Ingest",
                key="a",
            )
        )
    if screen in ("ingest", "home"):
        actions.append(
            ActionSpec(
                id="ingest.pause",
                label="Ingest: Pause or resume queue",
                description="Pause or resume local ingest processing.",
                group="Ingest",
                key="p",
            )
        )
    if screen == "ingest":
        actions.extend(
            [
                ActionSpec(
                    id="ingest.retry",
                    label="Ingest: Retry failed items",
                    description="Retry failed ingest items only.",
                    group="Ingest",
                    key="r",
                ),
                ActionSpec(
                    id="ingest.cancel_item",
                    label="Ingest: Cancel queued item",
                    description="Cancel the selected queued ingest item.",
                    group="Ingest",
                    key="x",
                    destructive=True,
                    confirm_title="Cancel queued ingest item?",
                    confirm_message=(
                        "Cancel 1 queued ingest item? Already indexed chunks stay in "
                        "the index until the next rebuild. This cannot be undone."
                    ),
                    confirm_label="Cancel queued item",
                ),
            ]
        )
    if screen in ("index", "home"):
        actions.append(
            ActionSpec(
                id="index.rebuild",
                label="Index: Rebuild index",
                description="Rebuild the local index from configured sources.",
                group="Index",
                key="b",
                destructive=True,
                confirm_title="Rebuild index?",
                confirm_message=(
                    "Rebuild index atlas-v3 from 12 sources and 1,240 chunks? "
                    "The current index stays active until the new build completes."
                ),
                confirm_label="Rebuild index",
            )
        )
    if screen == "index":
        actions.extend(
            [
                ActionSpec(
                    id="index.verify",
                    label="Index: Verify integrity",
                    description="Verify index checksums and sections.",
                    group="Index",
                    key="v",
                ),
                ActionSpec(
                    id="index.stale_filter",
                    label="Index: Toggle stale filter",
                    description="Show only stale chunks and changed sources.",
                    group="Index",
                    key="s",
                ),
            ]
        )
    if screen == "settings":
        actions.extend(
            [
                ActionSpec(
                    id="settings.save",
                    label="Settings: Save changes",
                    description="Persist pending settings changes atomically.",
                    group="Settings",
                    key="s",
                ),
                ActionSpec(
                    id="settings.revert",
                    label="Settings: Revert changes",
                    description="Discard pending settings edits.",
                    group="Settings",
                    key="u",
                ),
            ]
        )
    if screen == "plugins":
        actions.append(
            ActionSpec(
                id="plugins.toggle_enabled",
                label="Plugins: Enable or disable plugin",
                description="Toggle trust-gated plugin activation after confirmation.",
                group="Plugins",
                key="e",
                destructive=True,
                confirm_title="Disable plugin?",
                confirm_message=(
                    "Disable 1 local plugin? Its commands stop loading on the next "
                    "refresh. The plugin files remain on disk."
                ),
                confirm_label="Disable plugin",
            )
        )
    actions.append(
        ActionSpec(
            id="copy.details",
            label="Copy: Details",
            description="Copy the selected error or item details to the internal clipboard.",
            group="General",
        )
    )
    return actions


def filter_palette_actions(
    actions: Iterable[ActionSpec], query: str
) -> list[ActionSpec]:
    """Deterministic subsequence match over label, id, description, and group."""

    needle = "".join(str(query or "").lower().split())
    if not needle:
        return list(actions)
    matched: list[ActionSpec] = []
    for action in actions:
        haystack = f"{action.label} {action.id} {action.description} {action.group}".lower()
        pos = 0
        ok = True
        for char in needle:
            found = haystack.find(char, pos)
            if found < 0:
                ok = False
                break
            pos = found + 1
        if ok:
            matched.append(action)
    return matched


__all__ = [
    "ALT_ROUTES",
    "CHORDS",
    "GLOBAL_BINDINGS",
    "HELP_TABS",
    "KEY_COMMANDS",
    "MOUSE_HELP_ROWS",
    "ROUTE_KEY_ORDER",
    "SCREEN_GLYPHS",
    "SCREEN_LABELS",
    "SCREEN_SHORTCUTS",
    "STATION_LABELS",
    "base_palette_actions",
    "default_key_hints",
    "filter_palette_actions",
    "help_lines_for_screen",
    "normalize_key",
]
