"""Command palette state, fuzzy filtering, completion, and shell hook.

This module is UI-agnostic.  Textual and Rich renderers consume the grouped
rows exposed by :class:`PaletteModel`; headless callers can drive the same
controller directly.  It also adapts the existing ``shell.palette`` package
when present (see :func:`palette_commands_from_legacy`).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence

from .models import ActionSpec, Tone
from .registry import CommandRegistry, GROUP_ORDER, ShellViewContext


EMPTY_QUERY_RECENTS = 3
MAX_VISIBLE_ROWS = 200

_GROUP_RANK = {name: index for index, name in enumerate(GROUP_ORDER)}


@dataclass(frozen=True)
class PaletteEntry:
    """One selectable palette row."""

    id: str
    title: str
    subtitle: str = ""
    group: str = "Action"
    icon: str = ""
    keys: tuple[str, ...] = ()
    keywords: tuple[str, ...] = ()
    enabled: bool = True
    dangerous: bool = False
    action: Optional[ActionSpec] = None
    source: str = "shell"

    @property
    def hint(self) -> str:
        return self.keys[0] if self.keys else ""

    @property
    def search_text(self) -> str:
        parts = [self.title, self.id, self.group, self.subtitle, " ".join(self.keywords)]
        return " ".join(part for part in parts if part).lower()


@dataclass(frozen=True)
class PaletteMatch:
    """A filtered entry with score and title highlight indices."""

    entry: PaletteEntry
    score: float = 0.0
    positions: tuple[int, ...] = ()


@dataclass
class PaletteGroup:
    """Grouped palette rows for rendering."""

    name: str
    matches: list[PaletteMatch] = field(default_factory=list)

    @property
    def rows(self) -> list[PaletteMatch]:
        return self.matches


@dataclass
class PaletteState:
    """Observable palette state."""

    open: bool = False
    mode: str = "search"  # "search" or "command"
    query: str = ""
    scope: str = "All"
    selected_index: int = 0
    matches: list[PaletteMatch] = field(default_factory=list)
    groups: list[PaletteGroup] = field(default_factory=list)
    total_matches: int = 0
    error: str = ""
    status: str = ""

    @property
    def prompt(self) -> str:
        return ": " if self.mode == "command" else "› "

    @property
    def selected(self) -> Optional[PaletteMatch]:
        if not self.matches:
            return None
        index = max(0, min(self.selected_index, len(self.matches) - 1))
        return self.matches[index]

    @property
    def overflow_count(self) -> int:
        return max(0, self.total_matches - len(self.matches))


# ---------------------------------------------------------------------------
# Fuzzy matching
# ---------------------------------------------------------------------------

def _is_boundary(text: str, index: int) -> bool:
    if index <= 0:
        return True
    prev = text[index - 1]
    cur = text[index]
    return not prev.isalnum() or (prev.islower() and cur.isupper()) or prev in " _-./:\\|"


def fuzzy_match(query: str, text: str) -> Optional[tuple[float, tuple[int, ...]]]:
    """Case-insensitive ordered subsequence match with simple bonuses."""

    q = str(query).strip().lower()
    haystack = str(text)
    if not q:
        return (0.0, ())
    lower = haystack.lower()
    # Exact substring fast path.
    direct = lower.find(q)
    if direct >= 0:
        score = 100.0 + len(q) * 2
        if direct == 0:
            score += 40.0
        if direct == 0 or _is_boundary(haystack, direct):
            score += 25.0
        score -= min(20.0, direct * 0.5)
        positions = tuple(range(direct, direct + len(q)))
        return (score, positions)

    score = 0.0
    positions: list[int] = []
    cursor = 0
    last = -2
    for ch in q:
        if ch.isspace():
            continue
        found = lower.find(ch, cursor)
        if found < 0:
            return None
        positions.append(found)
        score += 8.0
        if found == last + 1:
            score += 14.0
        if _is_boundary(haystack, found):
            score += 16.0
        score -= min(10.0, (found - cursor) * 0.6)
        if found == 0:
            score += 12.0
        last = found
        cursor = found + 1
    # Prefer tighter matches.
    span = positions[-1] - positions[0] + 1 if positions else 0
    score -= max(0.0, span - len(positions)) * 0.4
    return (score, tuple(positions))


def match_entry(query: str, entry: PaletteEntry) -> Optional[PaletteMatch]:
    tokens = [tok for tok in str(query).strip().lower().split() if tok]
    if not tokens:
        return PaletteMatch(entry, 0.0, ())
    title = entry.title
    title_lower = title.lower()
    combined_score = 0.0
    positions: tuple[int, ...] = ()
    for token in tokens:
        title_match = fuzzy_match(token, title)
        if title_match is not None:
            combined_score += title_match[0] + 15.0
            if not positions:
                positions = title_match[1]
            continue
        hay = " ".join((entry.subtitle, entry.group, entry.id, *entry.keywords))
        other = fuzzy_match(token, hay)
        if other is None:
            return None
        combined_score += other[0] * 0.55
    # Command-mode aliases (":q", ":help") keep their short titles discoverable.
    if query.strip().startswith(":"):
        combined_score += 5.0
    if entry.enabled:
        combined_score += 2.0
    return PaletteMatch(entry, combined_score, positions)


# ---------------------------------------------------------------------------
# Model
# ---------------------------------------------------------------------------

class PaletteModel:
    """Owns entries, recents, filtering, selection, and completion."""

    def __init__(
        self,
        entries: Optional[Iterable[PaletteEntry]] = None,
        *,
        recent_ids: Optional[Iterable[str]] = None,
    ) -> None:
        self._entries: dict[str, PaletteEntry] = {}
        self._order: list[str] = []
        self.recent_ids: list[str] = list(recent_ids or ())
        self.state = PaletteState()
        if entries:
            for entry in entries:
                self.add(entry)

    # -- registry ----------------------------------------------------------

    def add(self, entry: PaletteEntry) -> None:
        if entry.id not in self._entries:
            self._order.append(entry.id)
        self._entries[entry.id] = entry

    def remove(self, entry_id: str) -> bool:
        if entry_id not in self._entries:
            return False
        del self._entries[entry_id]
        self._order = [eid for eid in self._order if eid != entry_id]
        return True

    def entries(self) -> list[PaletteEntry]:
        return [self._entries[eid] for eid in self._order if eid in self._entries]

    def entry(self, entry_id: str) -> Optional[PaletteEntry]:
        return self._entries.get(entry_id)

    def mark_recent(self, entry_id: str, *, limit: int = 8) -> None:
        if entry_id not in self._entries:
            return
        self.recent_ids = [entry_id] + [eid for eid in self.recent_ids if eid != entry_id]
        del self.recent_ids[limit:]

    # -- open / close ------------------------------------------------------

    def open(self, *, prefix: str = "") -> PaletteState:
        mode = "command" if prefix.startswith(":") else "search"
        query = ""
        if prefix.startswith(":"):
            query = prefix[1:]
        self.state = PaletteState(open=True, mode=mode, query=query)
        self._refresh()
        return self.state

    def close(self) -> PaletteState:
        self.state.open = False
        self.state.error = ""
        self.state.status = ""
        return self.state

    # -- query / selection -------------------------------------------------

    def set_query(self, query: str) -> PaletteState:
        self.state.query = str(query)
        self.state.selected_index = 0
        self._refresh()
        return self.state

    def set_scope(self, scope: str) -> PaletteState:
        self.state.scope = "Commands" if str(scope).lower().startswith("command") else "All"
        self._refresh()
        return self.state

    def _all_matches(self) -> list[PaletteMatch]:
        query = self.state.query.strip()
        entries = self.entries()
        if query.startswith(":"):
            query = query[1:].strip()
        if not query:
            recent: list[PaletteMatch] = []
            seen: set[str] = set()
            for entry_id in self.recent_ids[:EMPTY_QUERY_RECENTS]:
                entry = self._entries.get(entry_id)
                if entry is not None and entry.enabled:
                    recent.append(PaletteMatch(entry, 0.0, ()))
                    seen.add(entry_id)
            rest = [
                PaletteMatch(entry, 0.0, ())
                for entry in entries
                if entry.enabled and entry.id not in seen and entry.group != "Recent"
            ]
            rest.sort(key=lambda m: (_GROUP_RANK.get(m.entry.group, 99), m.entry.title.lower()))
            return recent + rest
        matches: list[PaletteMatch] = []
        for entry in entries:
            if self.state.scope == "Commands" and entry.group not in ("Action", "Help", "Recent"):
                continue
            match = match_entry(query, entry)
            if match is not None:
                matches.append(match)
        matches.sort(
            key=lambda m: (
                -m.score,
                _GROUP_RANK.get(m.entry.group, 99),
                m.entry.title.lower(),
                m.entry.id,
            )
        )
        return matches

    def _refresh(self) -> None:
        all_matches = self._all_matches()
        self.state.total_matches = len(all_matches)
        visible = all_matches[:MAX_VISIBLE_ROWS]
        self.state.matches = visible
        groups: list[PaletteGroup] = []
        by_name: dict[str, PaletteGroup] = {}
        for match in visible:
            name = match.entry.group or "Action"
            group = by_name.get(name)
            if group is None:
                group = PaletteGroup(name=name)
                by_name[name] = group
                groups.append(group)
            group.matches.append(match)
        # Recent group is always first; remaining groups follow GROUP_ORDER.
        groups.sort(key=lambda g: (0 if g.name == "Recent" else 1, _GROUP_RANK.get(g.name, 99), g.name))
        self.state.groups = groups
        # Flatten in rendered order so selected_index addresses the visible row.
        self.state.matches = [match for group in groups for match in group.matches]
        if self.state.matches:
            self.state.selected_index = max(
                0, min(self.state.selected_index, len(self.state.matches) - 1)
            )
        else:
            self.state.selected_index = 0

    def move(self, delta: int) -> int:
        matches = self.state.matches
        if not matches:
            return 0
        index = (self.state.selected_index + int(delta)) % len(matches)
        self.state.selected_index = index
        return index

    def move_group(self, direction: int) -> int:
        """Jump to the first row of the next/previous group."""

        matches = self.state.matches
        if not matches:
            return 0
        current = self.state.selected_index
        group_name = matches[current].entry.group
        group_start = current
        while group_start > 0 and matches[group_start - 1].entry.group == group_name:
            group_start -= 1
        target = group_start
        if direction > 0:
            i = current
            while i + 1 < len(matches) and matches[i].entry.group == group_name:
                i += 1
            if i + 1 < len(matches):
                target = i + 1
        else:
            if group_start > 0:
                i = group_start - 1
                prev_group = matches[i].entry.group
                while i > 0 and matches[i - 1].entry.group == prev_group:
                    i -= 1
                target = i
        self.state.selected_index = target
        return target

    def select_index(self, index: int) -> int:
        if self.state.matches:
            self.state.selected_index = max(0, min(int(index), len(self.state.matches) - 1))
        return self.state.selected_index

    def complete(self) -> str:
        """Tab completion: fill the input with the highlighted command title."""

        selected = self.state.selected
        if selected is None:
            return self.state.query
        title = selected.entry.title
        if self.state.mode == "command":
            title = title.split(": ", 1)[-1]
        self.state.query = title
        self.state.selected_index = 0
        self._refresh()
        return title

    def selected_entry(self) -> Optional[PaletteEntry]:
        selected = self.state.selected
        return selected.entry if selected is not None else None


class PaletteController:
    """Connects a :class:`PaletteModel` to a :class:`ShellViewContext`."""

    def __init__(
        self,
        context: ShellViewContext,
        model: Optional[PaletteModel] = None,
    ) -> None:
        self.context = context
        self.model = model or PaletteModel()
        self.sync_registry()
        self._apply_persisted_recents()

    def _apply_persisted_recents(self) -> None:
        recent = getattr(self.context.store.state, "recent_commands", None)
        if recent:
            for entry_id in recent:
                if self.model.entry(entry_id) is not None and entry_id not in self.model.recent_ids:
                    self.model.recent_ids.append(entry_id)
            self.model.recent_ids = self.model.recent_ids[:8]

    def sync_registry(self) -> None:
        registry = self.context.commands or CommandRegistry(self.context.views)
        entries = palette_entries_from_registry(registry, self.context.views)
        for entry in entries:
            self.model.add(entry)

    @property
    def state(self) -> PaletteState:
        return self.model.state

    def open(self, *, prefix: str = "") -> PaletteState:
        self.sync_registry()
        return self.model.open(prefix=prefix)

    def close(self) -> PaletteState:
        return self.model.close()

    def set_query(self, query: str) -> PaletteState:
        return self.model.set_query(query)

    def move(self, delta: int) -> int:
        return self.model.move(delta)

    def move_group(self, direction: int) -> int:
        return self.model.move_group(direction)

    def complete(self) -> str:
        return self.model.complete()

    def _resolve_alias(self, entry: PaletteEntry) -> Optional[str]:
        query = self.state.query.strip().lower()
        if self.state.mode != "command" and not query.startswith(":"):
            return None
        raw = query[1:].strip() if query.startswith(":") else query
        aliases = {
            "q": "app.quit",
            "quit": "app.quit",
            "help": "help.open",
            "theme": "theme.cycle",
            "palette": "palette.open",
            "sidebar": "sidebar.toggle",
            "context": "context.toggle",
            "refresh": "screen.refresh",
            "redraw": "screen.redraw",
        }
        if raw in aliases:
            return aliases[raw]
        if raw.startswith("go "):
            target = raw[3:].strip()
            view = self.context.views.resolve(target)
            if view is not None:
                return f"view.{view.qualified_id}"
        return None

    def execute_selected(self) -> bool:
        """Run the highlighted entry and close the palette."""

        entry = self.model.selected_entry()
        if entry is None:
            self.state.status = "No matching commands"
            return False
        if not entry.enabled:
            self.state.error = f"{entry.title} is unavailable"
            return False
        self.model.mark_recent(entry.id)
        self.close()
        alias = self._resolve_alias(entry)
        target_id = alias or entry.id
        action = self.context.commands.get(target_id) if self.context.commands else None
        try:
            if action is not None:
                self.context.invoke(target_id)
            elif entry.action is not None and callable(entry.action.callback):
                callback = entry.action.callback
                try:
                    callback(self.context)
                except TypeError:
                    callback()
            elif target_id.startswith("view."):
                self.context.navigate(target_id.split(".", 1)[1])
            else:
                self.context.invoke(target_id)
        except Exception as exc:  # contain action failures in the shell
            self.state.error = f"Command failed: {exc}"
            self.context.notify("Command failed", str(exc), tone=Tone.ERROR)
            return False
        return True

    def cancel(self) -> None:
        self.close()


# ---------------------------------------------------------------------------
# Registry adapters / legacy hook
# ---------------------------------------------------------------------------

def palette_entries_from_registry(
    registry: CommandRegistry,
    views: Any = None,
) -> list[PaletteEntry]:
    entries: list[PaletteEntry] = []
    for action in registry.palette_actions(include_disabled=True):
        icon = ""
        if action.id.startswith("view."):
            view_id = action.id.split(".", 1)[1]
            view = views.resolve(view_id) if views is not None else None
            icon = view.icon if view is not None else ""
        entries.append(
            PaletteEntry(
                id=action.id,
                title=action.title,
                subtitle=action.subtitle or action.description,
                group=action.group,
                icon=icon,
                keys=action.keys,
                keywords=action.keywords,
                enabled=action.enabled,
                dangerous=action.dangerous,
                action=action,
                source="shell",
            )
        )
    return entries


def palette_commands_from_legacy() -> list[PaletteEntry]:
    """Adapt commands from the existing ``shell.palette`` package if present.

    Returns an empty list when the legacy package is not importable so the
    studio shell has no hard dependency on it.
    """

    try:
        from shell.palette import CommandRegistry as LegacyRegistry  # type: ignore

        registry = LegacyRegistry()
    except Exception:
        return []
    entries: list[PaletteEntry] = []
    try:
        commands = list(registry.all()) if hasattr(registry, "all") else []
    except Exception:
        return []
    for command in commands:
        try:
            command_id = str(getattr(command, "id", getattr(command, "name", "")))
            if not command_id:
                continue
            title = str(getattr(command, "title", None) or getattr(command, "name", command_id))
            description = str(getattr(command, "description", "") or "")
            category = str(getattr(command, "category", "") or "Action")
            aliases = tuple(getattr(command, "aliases", ()) or ())
            entries.append(
                PaletteEntry(
                    id=f"legacy.{command_id}",
                    title=title,
                    subtitle=description,
                    group=category,
                    keywords=aliases,
                    source="legacy",
                )
            )
        except Exception:
            continue
    return entries


@dataclass
class PaletteHook:
    """Lightweight adapter used by screens and the Textual app.

    It keeps a single controller per shell context and exposes open/close and
    command-mode helpers without requiring widgets to know the model internals.
    """

    context: ShellViewContext
    controller: Optional[PaletteController] = None

    def __post_init__(self) -> None:
        if self.controller is None:
            self.controller = PaletteController(self.context)

    @property
    def model(self) -> PaletteModel:
        assert self.controller is not None
        return self.controller.model

    @property
    def is_open(self) -> bool:
        return bool(self.controller and self.controller.state.open)

    def open_search(self) -> PaletteState:
        assert self.controller is not None
        return self.controller.open(prefix="")

    def open_command(self, prefix: str = ":") -> PaletteState:
        assert self.controller is not None
        return self.controller.open(prefix=prefix or ":")

    def close(self) -> PaletteState:
        assert self.controller is not None
        return self.controller.close()

    def toggle(self) -> PaletteState:
        if self.is_open:
            return self.close()
        return self.open_search()


__all__ = [
    "EMPTY_QUERY_RECENTS",
    "PaletteController",
    "PaletteEntry",
    "PaletteGroup",
    "PaletteHook",
    "PaletteMatch",
    "PaletteModel",
    "PaletteState",
    "fuzzy_match",
    "match_entry",
    "palette_commands_from_legacy",
    "palette_entries_from_registry",
]
