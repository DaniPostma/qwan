"""Live keyboard and help overlay model.

Entries are derived from the shell action registry plus the canonical global
bindings from ``docs/spec/cli-keybinds.md``.  Filtering is incremental and
UI-agnostic; the Textual overlay and the canvas renderer both consume
:class:`HelpModel`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Optional, Sequence

from .models import ActionSpec
from .palette import fuzzy_match
from .registry import CommandRegistry, ShellViewContext


@dataclass(frozen=True)
class HelpEntry:
    """One keyboard binding or action reference."""

    action_id: str
    title: str
    keys: tuple[str, ...] = ()
    description: str = ""
    group: str = "Global"
    scope: str = "global"
    when: str = ""
    vim_only: bool = False

    @property
    def keys_label(self) -> str:
        return " / ".join(self.keys)

    @property
    def search_text(self) -> str:
        return " ".join((self.title, self.action_id, self.keys_label, self.description, self.group)).lower()


@dataclass
class HelpSection:
    """A titled group of help entries."""

    title: str
    entries: list[HelpEntry] = field(default_factory=list)
    description: str = ""

    @property
    def rows(self) -> list[HelpEntry]:
        return self.entries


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


class HelpModel:
    """Searchable help index built from canonical bindings + registry actions."""

    def __init__(
        self,
        *,
        context: Optional[ShellViewContext] = None,
        registry: Optional[CommandRegistry] = None,
        keymap: str = "default",
        extra: Sequence[HelpEntry] = (),
    ) -> None:
        self.context = context
        self.registry = registry or (context.commands if context is not None else None)
        self.keymap = keymap
        self._extra = list(extra)
        self._entries: list[HelpEntry] = []
        self._build()

    def _build(self) -> None:
        entries: dict[str, HelpEntry] = {}
        for entry in CANONICAL_HELP:
            entries[entry.action_id] = entry
        if self.registry is not None:
            for action in self.registry.palette_actions():
                if action.id in entries:
                    existing = entries[action.id]
                    merged_keys = existing.keys + tuple(k for k in action.keys if k not in existing.keys)
                    entries[action.id] = HelpEntry(
                        action_id=existing.action_id,
                        title=existing.title,
                        keys=merged_keys,
                        description=existing.description or action.description,
                        group=existing.group,
                        scope=existing.scope,
                    )
                else:
                    entries[action.id] = HelpEntry(
                        action_id=action.id,
                        title=action.title,
                        keys=action.keys,
                        description=action.description or action.subtitle,
                        group=action.group,
                        scope="screen",
                    )
        for entry in self._extra:
            entries[entry.action_id] = entry
        self._entries = list(entries.values())

    def entries(self) -> list[HelpEntry]:
        return list(self._entries)

    def sections(self, query: str = "") -> list[HelpSection]:
        q = str(query).strip()
        grouped: dict[str, list[HelpEntry]] = {}
        for entry in self._entries:
            if q:
                match = fuzzy_match(q, entry.search_text)
                if match is None:
                    continue
            grouped.setdefault(entry.group, []).append(entry)
        order = ("Global", "Focus", "Layout", "Navigation", "Screen", "Lists & Tables", "Panes", "Palette", "Action", "Help", "Plugins")
        rank = {name: i for i, name in enumerate(order)}
        sections: list[HelpSection] = []
        for name in sorted(grouped, key=lambda n: (rank.get(n, 99), n)):
            rows = sorted(grouped[name], key=lambda e: (e.title.lower(), e.action_id))
            sections.append(HelpSection(title=name, entries=rows))
        return sections

    def flat(self, query: str = "") -> list[HelpEntry]:
        out: list[HelpEntry] = []
        for section in self.sections(query):
            out.extend(section.entries)
        return out

    def find(self, action_id: str) -> Optional[HelpEntry]:
        for entry in self._entries:
            if entry.action_id == action_id:
                return entry
        return None

    def footer_hints(self) -> tuple[tuple[str, str], ...]:
        return (
            ("↑↓", "scroll"),
            ("/", "filter"),
            ("Esc", "close"),
        )


@dataclass
class HelpState:
    open: bool = False
    query: str = ""
    selected_index: int = 0
    scroll: int = 0


class HelpController:
    """Stateful open/filter/navigate controller for the help overlay."""

    def __init__(self, model: Optional[HelpModel] = None) -> None:
        self.model = model or HelpModel()
        self.state = HelpState()

    def open(self, *, query: str = "") -> HelpState:
        self.state = HelpState(open=True, query=query)
        return self.state

    def close(self) -> HelpState:
        self.state.open = False
        return self.state

    def set_query(self, query: str) -> HelpState:
        self.state.query = str(query)
        self.state.selected_index = 0
        self.state.scroll = 0
        return self.state

    def entries(self) -> list[HelpEntry]:
        return self.model.flat(self.state.query)

    def sections(self) -> list[HelpSection]:
        return self.model.sections(self.state.query)

    def move(self, delta: int) -> int:
        entries = self.entries()
        if not entries:
            self.state.selected_index = 0
            return 0
        self.state.selected_index = (self.state.selected_index + int(delta)) % len(entries)
        return self.state.selected_index

    def selected(self) -> Optional[HelpEntry]:
        entries = self.entries()
        if not entries:
            return None
        return entries[max(0, min(self.state.selected_index, len(entries) - 1))]

    def detail_lines(self, width: int = 40) -> list[str]:
        entry = self.selected()
        if entry is None:
            return ["No matching bindings"]
        lines = [entry.title]
        if entry.keys_label:
            lines.append(f"Keys: {entry.keys_label}")
        if entry.description:
            lines.append(entry.description)
        if entry.when:
            lines.append(f"When: {entry.when}")
        lines.append(f"Scope: {entry.scope} · Group: {entry.group}")
        return lines


__all__ = [
    "CANONICAL_HELP",
    "HelpController",
    "HelpEntry",
    "HelpModel",
    "HelpSection",
    "HelpState",
]
