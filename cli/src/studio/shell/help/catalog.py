"""Canonical bindings, screen summaries, and palette parity for help idle.

Every Studio action has a description, an effective key (or a palette route
when unbound), and an entry in the live overlay.  Default bindings mirror the
Run 3 ``CANONICAL_HELP`` tuple exactly so existing callers keep their data;
Run 4 additions live beside it and are filtered by keymap.
"""

from __future__ import annotations

from typing import Iterable, Mapping, Optional, Sequence

from .models import (
    CommandRoute,
    HelpEntry,
    KeyHintSpec,
    ScreenHelp,
)

# The Run 3 canonical tuple is kept byte-for-byte compatible in ordering and
# field values.  Run 4 additions are merged through EXTRA_HELP.
CANONICAL_HELP: tuple[HelpEntry, ...] = (
    HelpEntry("palette.open", "Open command palette", ("Ctrl-K",), "Search commands, screens, and actions", "Global"),
    HelpEntry("palette.command", "Open command mode", (":",), "Palette prefixed with ':'", "Global"),
    HelpEntry("help.open", "Show help and keymap", ("?", "F1"), "This overlay", "Global"),
    HelpEntry("app.quit", "Quit Studio", ("Ctrl-Q",), "Confirms when a job is running", "Global"),
    HelpEntry("app.quit_or_close", "Close overlay or quit", ("q",), "Closes the active overlay first", "Global"),
    HelpEntry("app.interrupt", "Cancel or interrupt", ("Ctrl-C",), "Cancels a modal or active operation; double-press to quit at idle", "Global"),
    HelpEntry("overlay.cancel", "Close or go back", ("Esc",), "Closes overlays and returns focus to the pane", "Global"),
    HelpEntry("focus.next", "Next focusable widget", ("Tab",), "Cycles within the active region", "Focus"),
    HelpEntry("focus.prev", "Previous focusable widget", ("Shift-Tab",), "Reverse focus order", "Focus"),
    HelpEntry("focus.region.next", "Next region", ("F6",), "Sidebar → Main → Context → Topbar", "Focus"),
    HelpEntry("focus.region.prev", "Previous region", ("Shift-F6",), "Reverse region order (palette fallback always available)", "Focus"),
    HelpEntry("sidebar.toggle", "Toggle sidebar", ("Ctrl-B",), "Expands, collapses, or shows the rail", "Layout"),
    HelpEntry("context.toggle", "Toggle context panel", ("Ctrl-\\",), "Show or hide the right context panel", "Layout"),
    HelpEntry("theme.cycle", "Cycle theme", ("F2",), "Session-only theme switch", "Layout"),
    HelpEntry("notifications.toggle", "Notification history", ("F8",), "Open the notification overlay", "Layout"),
    HelpEntry("screen.refresh", "Refresh screen data", ("Ctrl-R",), "Preserves focus and selection where possible", "Screen"),
    HelpEntry("screen.redraw", "Redraw screen", ("Ctrl-L",), "Repaint without reloading data", "Screen"),
    HelpEntry("tabs.prev", "Previous tab", ("[", "Ctrl-PageUp"), "Switch tabs in the active pane", "Screen"),
    HelpEntry("tabs.next", "Next tab", ("]", "Ctrl-PageDown"), "Switch tabs in the active pane", "Screen"),
    HelpEntry("nav.home", "Go: Home", ("Alt-1", "g h"), "Workspace overview", "Navigation"),
    HelpEntry("nav.compiler", "Go: Compiler", ("Alt-2", "g c"), "Compile a model spec", "Navigation"),
    HelpEntry("nav.train", "Go: Train", ("Alt-3", "g t"), "Training dashboard", "Navigation"),
    HelpEntry("nav.inspect", "Go: Inspect", ("Alt-4", "g i"), "Inspect models and graphs", "Navigation"),
    HelpEntry("nav.run", "Go: Run", ("Alt-5", "g r"), "Run inference jobs", "Navigation"),
    HelpEntry("nav.chat", "Go: Chat", ("Alt-6", "g m"), "Chat with a model", "Navigation"),
    HelpEntry("nav.plugins", "Go: Plugins", ("Alt-7", "g p"), "Installed plugins", "Navigation"),
    HelpEntry("nav.doctor", "Go: Doctor", ("g d",), "Health checks", "Navigation"),
    HelpEntry("list.up", "Move selection up", ("↑", "k"), "k is vim Normal mode only", "Lists & Tables"),
    HelpEntry("list.down", "Move selection down", ("↓", "j"), "j is vim Normal mode only", "Lists & Tables"),
    HelpEntry("list.page_up", "Page up", ("PageUp", "Ctrl-U"), "Half page in vim mode", "Lists & Tables"),
    HelpEntry("list.page_down", "Page down", ("PageDown", "Ctrl-F"), "Ctrl-F in vim mode", "Lists & Tables"),
    HelpEntry("list.top", "First row", ("Home", "Ctrl-Home", "gg"), "gg in vim Normal mode", "Lists & Tables"),
    HelpEntry("list.bottom", "Last row", ("End", "Ctrl-End", "G"), "G in vim Normal mode", "Lists & Tables"),
    HelpEntry("list.open", "Open selected item", ("Enter",), "Activates the focused row", "Lists & Tables"),
    HelpEntry("search.open", "Search or filter", ("/",), "Opens the pane filter field", "Lists & Tables"),
    HelpEntry("search.next", "Next match", ("n",), "After closing the search field", "Lists & Tables"),
    HelpEntry("search.prev", "Previous match", ("N",), "After closing the search field", "Lists & Tables"),
    HelpEntry("selection.toggle", "Toggle row selection", ("Space",), "Screens with multi-select", "Lists & Tables"),
    HelpEntry("selection.copy", "Copy selected rows", ("y",), "Internal clipboard; palette route always available", "Lists & Tables"),
    HelpEntry("visual.toggle", "Visual range select", ("v",), "Vim Normal mode", "Lists & Tables"),
    HelpEntry("edit.enter_insert", "Edit nearest field", ("i", "a"), "Vim Normal mode", "Lists & Tables"),
    HelpEntry("pane.resize", "Resize split pane", ("←", "→", "↑", "↓"), "Focus the divider; Shift+arrow steps 8 cells", "Panes"),
    HelpEntry("pane.collapse", "Toggle pane collapse", ("Enter",), "On a focused collapsible divider", "Panes"),
    HelpEntry("palette.complete", "Complete highlighted command", ("Tab",), "Palette input", "Palette"),
    HelpEntry("palette.move", "Move selection", ("↑", "↓"), "Palette list", "Palette"),
    HelpEntry("palette.run", "Run highlighted command", ("Enter",), "Palette list", "Palette"),
)

EXTRA_HELP: tuple[HelpEntry, ...] = (
    HelpEntry("density.cycle", "Cycle density", ("Ctrl-Y",), "Comfortable, compact, then dense; config-locked setting is reported", "Layout"),
    HelpEntry("help.whats_this", "What is this? Inspect a target", (), "Select a widget or row to see its help card; keyboard route F1 on the focused item", "Help", "global", "palette route"),
    HelpEntry("help.topic", "Help: search topics", (), "Open the searchable deep-help index (domain terms, retrieval network)", "Help", "global", "palette route"),
    HelpEntry("help.commands", "Help: command reference", (), "Browse CLI command help and Studio equivalents", "Help", "global", "palette route"),
    HelpEntry("help.about", "Help: About", (), "Version, active theme, density, color tier, ASCII, and config paths", "Help", "global", "palette route"),
    HelpEntry("help.docs", "Help: local documentation", (), "Open a local docs path or show its exact location", "Help", "global", "palette route"),
    HelpEntry("help.tooltip.dismiss", "Dismiss tooltip", ("Esc",), "Closes the popover without moving focus", "Help", "global", "tooltip visible"),
    HelpEntry("help.back", "Back to previous help card", ("Backspace",), "Return from a topic or card detail", "Help", "global", "detail open"),
)

VIM_HELP: tuple[HelpEntry, ...] = (
    HelpEntry("vim.normal", "Enter Normal mode", ("Esc",), "Leave Insert or Visual mode", "Vim", "global", "keymap=vim", True),
    HelpEntry("vim.insert", "Enter Insert mode", ("i",), "Edit the focused field", "Vim", "global", "keymap=vim", True),
    HelpEntry("vim.visual", "Enter Visual mode", ("v",), "Range-select rows", "Vim", "global", "keymap=vim", True),
    HelpEntry("vim.search.next", "Next vim search match", ("n",), "Repeat active search forward", "Vim", "global", "keymap=vim", True),
    HelpEntry("vim.yank", "Yank selection", ("y",), "Copy selected rows to internal clipboard", "Vim", "global", "keymap=vim", True),
)

KEYMAP_ALIASES = {
    "": "default",
    "default": "default",
    "normal": "default",
    "studio": "default",
    "vim": "vim",
    "vim.normal": "vim",
    "vim-normal": "vim",
}


def normalize_keymap(keymap: str) -> str:
    return KEYMAP_ALIASES.get(str(keymap or "default").strip().lower(), "default")


def keymap_label(keymap: str) -> str:
    return "Vim" if normalize_keymap(keymap) == "vim" else "Default"


def _normalize_overrides(overrides: Optional[Mapping[str, Sequence[str]]]) -> dict[str, tuple[str, ...]]:
    if not overrides:
        return {}
    out: dict[str, tuple[str, ...]] = {}
    for action_id, keys in overrides.items():
        if isinstance(keys, str):
            out[str(action_id)] = (keys,) if keys.strip() else ()
        else:
            out[str(action_id)] = tuple(str(k) for k in keys if str(k).strip())
    return out


def apply_keymap(
    entries: Iterable[HelpEntry],
    *,
    keymap: str = "default",
    overrides: Optional[Mapping[str, Sequence[str]]] = None,
    unbound: Sequence[str] = (),
) -> list[HelpEntry]:
    """Return entries with remapped, unbound, and vim-only keys resolved."""

    mode = normalize_keymap(keymap)
    remap = _normalize_overrides(overrides)
    removed = {str(a) for a in unbound}
    out: list[HelpEntry] = []
    for entry in entries:
        if entry.vim_only and mode != "vim":
            continue
        if entry.action_id in removed:
            keys: tuple[str, ...] = ()
        elif entry.action_id in remap:
            keys = remap[entry.action_id]
        elif mode == "vim" and entry.action_id == "list.up":
            keys = tuple(k for k in entry.keys if k != "k") or entry.keys
        elif mode == "vim" and entry.action_id == "list.down":
            keys = tuple(k for k in entry.keys if k != "j") or entry.keys
        else:
            keys = tuple(entry.keys)
        if keys == entry.keys:
            out.append(entry)
        else:
            out.append(
                HelpEntry(
                    action_id=entry.action_id,
                    title=entry.title,
                    keys=keys,
                    description=entry.description,
                    group=entry.group,
                    scope=entry.scope,
                    when=entry.when,
                    vim_only=entry.vim_only,
                )
            )
    return out


def effective_key(entry: HelpEntry) -> str:
    """Primary effective key label for a hint or palette row."""

    return entry.keys[0] if entry.keys else ""


def palette_fallback_hint(entry: HelpEntry) -> str:
    if entry.keys:
        return entry.keys_label
    return "Palette: " + entry.title


SCREEN_DEFS: tuple[dict[str, object], ...] = (
    {
        "screen_id": "home",
        "title": "Home",
        "summary": "Workspace overview with retrieval network truth, recents, and next actions.",
        "station": "ingest",
        "hints": (
            ("palette.open", "commands", 10),
            ("nav.home", "home", 20),
            ("help.open", "help", 30),
            ("search.open", "filter", 40),
        ),
        "empty": "No project loaded yet. Press Ctrl-K and run 'Project: Open' or see docs/guides/projects.md.",
        "topics": ("retrieval_network", "hybrid_retrieval", "corpus"),
    },
    {
        "screen_id": "query",
        "title": "Query",
        "summary": "Ask a question against the local corpus and inspect candidates, scores, grounding, and trace.",
        "station": "query",
        "hints": (
            ("search.open", "query", 10),
            ("list.open", "run query", 20),
            ("context.toggle", "explain", 30),
            ("help.open", "help", 40),
        ),
        "empty": "No index yet. Ingest and index a corpus first, or run 'qwan studio' after 'qwan pack'.",
        "topics": ("query", "score", "rag", "explain", "trace"),
    },
    {
        "screen_id": "compiler",
        "title": "Compiler",
        "summary": "Compile a model specification into a verified qbin artifact.",
        "station": "index",
        "hints": (
            ("list.open", "compile", 10),
            ("screen.refresh", "refresh", 20),
            ("palette.open", "commands", 30),
            ("help.open", "help", 40),
        ),
        "empty": "No model spec yet. Open a file with Ctrl-K or create one from docs/getting-started.md.",
        "topics": ("qbin", "adapter", "corpus"),
    },
    {
        "screen_id": "train",
        "title": "Train",
        "summary": "Training runs, checkpoints, and progress with safe cancel and resume.",
        "station": "ingest",
        "hints": (
            ("list.open", "open run", 10),
            ("app.interrupt", "checkpoint and stop", 20),
            ("screen.refresh", "refresh", 30),
            ("help.open", "help", 40),
        ),
        "empty": "No training runs yet. Prepare a dataset and run 'qwan train'.",
        "topics": ("embedding", "adapter"),
    },
    {
        "screen_id": "inspect",
        "title": "Inspect",
        "summary": "Inspect models, tensors, graphs, artifacts, and integrity hashes.",
        "station": "index",
        "hints": (
            ("search.open", "filter", 10),
            ("list.open", "detail", 20),
            ("context.toggle", "metadata", 30),
            ("help.open", "help", 40),
        ),
        "empty": "No model selected. Pick a .qbin artifact or run 'qwan inspect'.",
        "topics": ("qbin", "chunk", "embedding"),
    },
    {
        "screen_id": "run",
        "title": "Run",
        "summary": "Run local inference jobs and generation with visible progress.",
        "station": "rag",
        "hints": (
            ("list.open", "start", 10),
            ("app.interrupt", "cancel", 20),
            ("screen.refresh", "refresh", 30),
            ("help.open", "help", 40),
        ),
        "empty": "No runnable model. Compile one first with 'qwan compile'.",
        "topics": ("rag", "grounding", "citations"),
    },
    {
        "screen_id": "chat",
        "title": "Chat",
        "summary": "Conversational interface over local models with retrieval grounding.",
        "station": "rag",
        "hints": (
            ("search.open", "compose", 10),
            ("list.open", "send", 20),
            ("context.toggle", "citations", 30),
            ("help.open", "help", 40),
        ),
        "empty": "Start a message or load a project; answers cite retrieved context when RAG is enabled.",
        "topics": ("rag", "grounding", "citations", "explain"),
    },
    {
        "screen_id": "plugins",
        "title": "Plugins",
        "summary": "Installed plugins and their contributed screens, actions, and retrieval adapters.",
        "station": "ingest",
        "hints": (
            ("list.open", "toggle", 10),
            ("screen.refresh", "reload", 20),
            ("palette.open", "commands", 30),
            ("help.open", "help", 40),
        ),
        "empty": "No plugins installed. Place trusted plugins in the local plugins directory; see docs/guides/plugins.md.",
        "topics": ("adapter", "local_privacy"),
    },
    {
        "screen_id": "doctor",
        "title": "Doctor",
        "summary": "Environment, permission, artifact, and retrieval health checks with safe fixes.",
        "station": "ingest",
        "hints": (
            ("list.open", "run check", 10),
            ("screen.refresh", "rerun", 20),
            ("palette.open", "copy report", 30),
            ("help.open", "help", 40),
        ),
        "empty": "No checks have run yet. Press Enter to run local diagnostics.",
        "topics": ("local_privacy", "stale_index", "rebuild"),
    },
    {
        "screen_id": "settings",
        "title": "Settings",
        "summary": "Theme, density, mouse, keymap, retrieval defaults, and local paths.",
        "station": "ingest",
        "hints": (
            ("list.open", "edit", 10),
            ("theme.cycle", "theme", 20),
            ("density.cycle", "density", 30),
            ("help.open", "help", 40),
        ),
        "empty": "No overrides set. Defaults come from config and environment.",
        "topics": ("local_privacy", "feedback"),
    },
    {
        "screen_id": "help",
        "title": "Help",
        "summary": "Searchable help, topics, commands, widgets, and local docs links.",
        "station": "explain",
        "hints": (
            ("search.open", "filter", 10),
            ("overlay.cancel", "close", 20),
            ("palette.open", "commands", 30),
            ("help.open", "help", 40),
        ),
        "empty": "No help matches this filter. Press Esc to clear or '/' to search topics.",
        "topics": ("retrieval_network", "qbin", "chunk", "embedding"),
    },
    {
        "screen_id": "onboarding",
        "title": "Onboarding",
        "summary": "Local-first setup for project, retrieval defaults, and the 'Why so many knobs?' explainer.",
        "station": "ingest",
        "hints": (
            ("focus.next", "next", 10),
            ("focus.prev", "back", 20),
            ("help.open", "why", 30),
            ("overlay.cancel", "exit", 40),
        ),
        "empty": "No project selected yet. Choose a folder to initialise local Studio state.",
        "topics": ("local_privacy", "retrieval_network", "hybrid_retrieval"),
    },
)


def _build_screen_help() -> tuple[ScreenHelp, ...]:
    out: list[ScreenHelp] = []
    for raw in SCREEN_DEFS:
        hints: list[KeyHintSpec] = []
        for action_id, label, priority in raw["hints"]:  # type: ignore[misc]
            entry = _lookup(action_id)
            keys = entry.keys if entry is not None else ()
            hints.append(KeyHintSpec(keys=tuple(keys), label=str(label), action_id=str(action_id), priority=int(priority)))
        out.append(
            ScreenHelp(
                screen_id=str(raw["screen_id"]),
                title=str(raw["title"]),
                summary=str(raw["summary"]),
                station=str(raw["station"]),
                key_hints=tuple(hints),
                actions=tuple(
                    e for e in _merged_default() if e.scope in ("global", "screen") and not e.vim_only
                ),
                empty_guidance=str(raw["empty"]),
                related_topics=tuple(str(t) for t in raw["topics"]),  # type: ignore[union-attr]
            )
        )
    return tuple(out)


_ALL_HELP_CACHE: tuple[HelpEntry, ...] = CANONICAL_HELP + EXTRA_HELP


def _merged_default() -> tuple[HelpEntry, ...]:
    return _ALL_HELP_CACHE


def _lookup(action_id: str) -> Optional[HelpEntry]:
    for entry in _ALL_HELP_CACHE:
        if entry.action_id == action_id:
            return entry
    return None


SCREEN_HELP: tuple[ScreenHelp, ...] = _build_screen_help()


def screen_help(screen_id: str) -> Optional[ScreenHelp]:
    wanted = str(screen_id or "").strip().lower()
    for screen in SCREEN_HELP:
        if screen.screen_id == wanted:
            return screen
    return None


def screen_ids() -> tuple[str, ...]:
    return tuple(screen.screen_id for screen in SCREEN_HELP)


def all_bindings(*, keymap: str = "default") -> list[HelpEntry]:
    entries = list(CANONICAL_HELP) + list(EXTRA_HELP)
    if normalize_keymap(keymap) == "vim":
        entries.extend(VIM_HELP)
    return apply_keymap(entries, keymap=keymap)


def binding_for(action_id: str, *, keymap: str = "default", overrides: Optional[Mapping[str, Sequence[str]]] = None) -> HelpEntry:
    """Look up one action with remaps applied; falls back to an unbound stub."""

    for entry in list(CANONICAL_HELP) + list(EXTRA_HELP) + list(VIM_HELP):
        if entry.action_id == action_id:
            resolved = apply_keymap([entry], keymap=keymap, overrides=overrides)
            if resolved:
                return resolved[0]
            return entry
    return HelpEntry(action_id, action_id.replace(".", " ").title(), (), "No description registered", "Action")


def derive_key_hints(
    screen_id: str,
    *,
    keymap: str = "default",
    overrides: Optional[Mapping[str, Sequence[str]]] = None,
    unbound: Sequence[str] = (),
    limit: int = 5,
) -> list[KeyHintSpec]:
    """Derive 3-5 live key hints for a screen from its action ids."""

    screen = screen_help(screen_id)
    if screen is None:
        screen = SCREEN_HELP[0]
    removed = {str(a) for a in unbound}
    resolved = apply_keymap(
        list(CANONICAL_HELP) + list(EXTRA_HELP) + list(VIM_HELP),
        keymap=keymap,
        overrides=overrides,
        unbound=unbound,
    )
    by_id = {entry.action_id: entry for entry in resolved}
    hints: list[KeyHintSpec] = []
    for spec in sorted(screen.key_hints, key=lambda h: h.priority):
        if spec.action_id in removed:
            continue
        entry = by_id.get(spec.action_id)
        if entry is None:
            continue
        hints.append(
            KeyHintSpec(
                keys=entry.keys,
                label=spec.label,
                action_id=spec.action_id,
                priority=spec.priority,
            )
        )
        if len(hints) >= limit:
            break
    if len(hints) < 3:
        seen = {h.action_id for h in hints}
        for fallback_id, label in (
            ("palette.open", "commands"),
            ("help.open", "help"),
            ("overlay.cancel", "close"),
        ):
            if len(hints) >= 3:
                break
            if fallback_id in seen:
                continue
            entry = by_id.get(fallback_id)
            if entry is None:
                continue
            hints.append(
                KeyHintSpec(
                    keys=entry.keys,
                    label=label,
                    action_id=fallback_id,
                    priority=90,
                )
            )
    return hints


def default_help_routes() -> tuple[CommandRoute, ...]:
    """Palette routes that must exist in Help even when unbound to keys."""

    return (
        CommandRoute(
            "help.overview",
            "Help: Overview",
            "Open help tabs with search, screen summary, and live key hints",
            ("?", "F1"),
            "Help",
            "qwan help",
        ),
        CommandRoute(
            "help.topics",
            "Help: Search topics",
            "Search deep help topics: retrieval network, qbin, chunks, embeddings, RAG",
            (),
            "Help",
            "qwan help topics",
        ),
        CommandRoute(
            "help.whats_this",
            "Help: What is this?",
            "Inspect a widget or row and open its help card",
            (),
            "Help",
            "qwan help widgets",
        ),
        CommandRoute(
            "help.commands",
            "Help: Commands",
            "Browse CLI command reference and Studio equivalents",
            (),
            "Help",
            "qwan help commands",
        ),
        CommandRoute(
            "help.docs",
            "Help: Local docs",
            "Open or reveal local documentation paths; no external URLs",
            (),
            "Help",
            "qwan help docs",
        ),
        CommandRoute(
            "help.about",
            "Help: About",
            "Read-only version, theme, tier, density, and config path summary",
            (),
            "Help",
            "qwan version",
        ),
        CommandRoute(
            "view.density",
            "View: Density",
            "Cycle comfortable, compact, and dense density",
            ("Ctrl-Y",),
            "View",
            "qwan config set ui.density compact",
        ),
    )


def command_route_for_action(action_id: str) -> Optional[CommandRoute]:
    """Synthesize a palette route for an unbound action (Help X state)."""

    entry = _lookup(action_id)
    if entry is None:
        return None
    return CommandRoute(
        route_id=f"action.{entry.action_id}",
        title=entry.title,
        description=entry.description,
        keys=(),
        category=entry.group,
        cli_equivalent="",
    )


__all__ = [
    "CANONICAL_HELP",
    "EXTRA_HELP",
    "KEYMAP_ALIASES",
    "SCREEN_DEFS",
    "SCREEN_HELP",
    "VIM_HELP",
    "all_bindings",
    "apply_keymap",
    "binding_for",
    "command_route_for_action",
    "default_help_routes",
    "derive_key_hints",
    "effective_key",
    "keymap_label",
    "normalize_keymap",
    "palette_fallback_hint",
    "screen_help",
    "screen_ids",
]
