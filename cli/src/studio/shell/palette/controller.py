"""Stateful palette model, controller, keyboard/mouse routing, and hook."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Optional

from .dispatch import HookRegistry, PaletteDispatcher, report_error
from .fuzzy import did_you_mean, match_entry
from .history import CommandHistory
from .models import (
    EMPTY_QUERY_RECENT,
    GROUP_RANK,
    MAX_VISIBLE_ROWS,
    SCOPES,
    ArgumentPrompt,
    ConfirmationRequest,
    ExecutionResult,
    PaletteCommand,
    PaletteEntry,
    PaletteGroup,
    PaletteMatch,
    PaletteState,
)
from .preview import build_preview
from .registry import (
    StudioPaletteRegistry,
    palette_commands_from_legacy,
    palette_entries_from_registry,
)

_SHELL_ACTION_MAP = {
    "palette.open": "view.palette",
    "palette.command": "view.command-mode",
    "help.open": "help.open",
    "theme.cycle": "view.theme-cycle",
    "sidebar.toggle": "view.sidebar",
    "context.toggle": "view.context",
    "notifications.toggle": "view.notifications",
    "screen.refresh": "view.refresh",
    "screen.redraw": "view.redraw",
    "app.quit": "view.quit",
    "onboarding.restart": "view.onboarding",
}

INLINE_HELP = (
    "Type to filter · Up/Down move · PgUp/PgDn page · Enter run · "
    "Tab scope · Ctrl-U clear · Esc close · Ctrl-K toggle"
)
ASCII_INLINE_HINTS = (
    "Type filter | Up/Down move | PgUp/PgDn page | Enter run | "
    "Tab scope | Ctrl-U clear | Esc close | Ctrl-K toggle"
)


class PaletteModel:
    """Owns entries, recents, filtering, selection, and completion."""

    def __init__(
        self,
        entries: Optional[Iterable[PaletteEntry]] = None,
        *,
        recent_ids: Optional[Iterable[str]] = None,
        history: Optional[CommandHistory] = None,
    ) -> None:
        self._entries: dict[str, PaletteEntry] = {}
        self._order: list[str] = []
        self.recent_ids: list[str] = list(recent_ids or ())
        self.history = history
        self.state = PaletteState()
        if entries:
            for entry in entries:
                self.add(entry)

    # -- registry ----------------------------------------------------------

    def add(self, entry: PaletteEntry) -> None:
        if entry.id not in self._entries:
            self._order.append(entry.id)
        self._entries[entry.id] = entry

    def upsert(self, entry: PaletteEntry) -> None:
        self.add(entry)

    def remove(self, entry_id: str) -> bool:
        if entry_id not in self._entries:
            return False
        del self._entries[entry_id]
        self._order = [eid for eid in self._order if eid != entry_id]
        return True

    def entries(self, *, include_disabled: bool = False) -> list[PaletteEntry]:
        values = [self._entries[eid] for eid in self._order if eid in self._entries]
        if not include_disabled:
            values = [entry for entry in values if entry.enabled]
        return values

    def all_entries(self) -> list[PaletteEntry]:
        return [self._entries[eid] for eid in self._order if eid in self._entries]

    def entry(self, entry_id: str) -> Optional[PaletteEntry]:
        return self._entries.get(entry_id)

    def command(self, entry_id: str) -> Optional[PaletteCommand]:
        entry = self._entries.get(entry_id)
        return entry.command if entry is not None else None

    def mark_recent(self, entry_id: str, *, limit: int = EMPTY_QUERY_RECENT) -> None:
        if entry_id not in self._entries:
            return
        self.recent_ids = [entry_id] + [eid for eid in self.recent_ids if eid != entry_id]
        del self.recent_ids[limit:]

    def set_entries(self, entries: Iterable[PaletteEntry]) -> None:
        selected_id = self.state.selected.entry.id if self.state.selected else ""
        self._entries = {}
        self._order = []
        for entry in entries:
            self.add(entry)
        if selected_id and selected_id in self._entries:
            self._refresh()
            for index, match in enumerate(self.state.matches):
                if match.entry.id == selected_id:
                    self.state.selected_index = index
                    break
        elif self.state.query:
            self._refresh()

    # -- open / close ------------------------------------------------------

    def open(self, *, prefix: str = "") -> PaletteState:
        mode = "command" if str(prefix).startswith(":") else "search"
        query = ""
        if str(prefix).startswith(":"):
            query = str(prefix)[1:]
        previous_scope = self.state.scope if self.state.scope in SCOPES else "All"
        self.state = PaletteState(open=True, mode=mode, query=query, scope=previous_scope)
        self._refresh()
        return self.state

    def close(self) -> PaletteState:
        self.state.open = False
        self.state.error = ""
        self.state.error_code = ""
        self.state.status = ""
        self.state.confirm = None
        self.state.argument_prompt = None
        return self.state

    # -- query / selection -------------------------------------------------

    def set_query(self, query: str) -> PaletteState:
        self.state.query = str(query)
        self.state.selected_index = 0
        self.state.scroll_offset = 0
        self._refresh()
        return self.state

    def set_scope(self, scope: str) -> PaletteState:
        wanted = str(scope).strip()
        for candidate in SCOPES:
            if candidate.lower() == wanted.lower():
                self.state.scope = candidate
                break
        else:
            if wanted.lower().startswith("command"):
                self.state.scope = "Commands"
        self.state.selected_index = 0
        self.state.scroll_offset = 0
        self._refresh()
        return self.state

    def cycle_scope(self, direction: int = 1) -> str:
        try:
            index = SCOPES.index(self.state.scope)
        except ValueError:
            index = 0
        new_scope = SCOPES[(index + int(direction)) % len(SCOPES)]
        self.set_scope(new_scope)
        return new_scope

    def set_loading(self, loading: bool, label: str = "") -> PaletteState:
        self.state.loading = bool(loading)
        self.state.loading_label = str(label or "")
        if not loading:
            self._refresh()
        return self.state

    def set_error(self, message: str, *, code: str = "") -> PaletteState:
        self.state.error = str(message)
        self.state.error_code = str(code)
        return self.state

    def clear_error(self) -> None:
        self.state.error = ""
        self.state.error_code = ""

    def _refresh_enabled_flags(self) -> None:
        entries = self._entries
        for entry_id in list(self._order):
            entry = entries.get(entry_id)
            if entry is None:
                continue
            command = entry.command
            if command is not None:
                updated = PaletteEntry.from_command(command)
                # Preserve adapter metadata while reflecting live enablement.
                entries[entry_id] = PaletteEntry(
                    id=updated.id,
                    title=updated.title,
                    subtitle=updated.subtitle or entry.subtitle,
                    group=updated.group,
                    icon=entry.icon or updated.icon,
                    keys=updated.keys or entry.keys,
                    keywords=updated.keywords or entry.keywords,
                    enabled=updated.enabled,
                    dangerous=updated.dangerous,
                    action=entry.action,
                    source=entry.source,
                    command=command,
                    disabled_reason=updated.disabled_reason,
                    route=updated.route,
                    destructive=updated.destructive,
                    aliases=updated.aliases,
                    arguments=updated.arguments,
                    plugin=updated.plugin,
                    cli_hint=updated.cli_hint,
                )
            elif entry.action is not None and hasattr(entry.action, "enabled"):
                enabled = bool(getattr(entry.action, "enabled"))
                if enabled != entry.enabled:
                    from dataclasses import replace

                    entries[entry_id] = replace(
                        entry,
                        enabled=enabled,
                        disabled_reason="" if enabled else (entry.disabled_reason or "unavailable"),
                    )

    def refresh_enablement(self) -> None:
        """Refresh command enablement without closing or moving selection."""

        selected_id = self.state.selected.entry.id if self.state.selected else ""
        self._refresh_enabled_flags()
        if self.state.open:
            # Preserve selection by id when state changes arrive in background.
            self._refresh()
            if selected_id:
                for index, match in enumerate(self.state.matches):
                    if match.entry.id == selected_id:
                        self.state.selected_index = index
                        break

    def _all_matches(self) -> list[PaletteMatch]:
        query = self.state.query.strip()
        if query.startswith(":"):
            query = query[1:].strip()
        scope = self.state.scope or "All"
        all_entries = self.all_entries()
        if not query:
            if scope == "All":
                recent: list[PaletteMatch] = []
                seen: set[str] = set()
                candidate_ids: list[str] = []
                if self.history is not None:
                    try:
                        candidate_ids.extend(self.history.recent_ids(EMPTY_QUERY_RECENT))
                    except Exception:
                        pass
                for eid in self.recent_ids:
                    if eid not in candidate_ids:
                        candidate_ids.append(eid)
                for entry_id in candidate_ids:
                    if len(recent) >= EMPTY_QUERY_RECENT:
                        break
                    entry = self._entries.get(entry_id)
                    if entry is not None and entry.enabled and entry_id not in seen:
                        recent.append(PaletteMatch(entry, 0.0, ()))
                        seen.add(entry_id)
                rest = [
                    PaletteMatch(entry, 0.0, ())
                    for entry in all_entries
                    if entry.enabled
                    and entry.id not in seen
                    and entry.group_name in ("Go", "Help")
                ]
                rest.sort(
                    key=lambda m: (
                        GROUP_RANK.get(m.entry.group_name, 99),
                        m.entry.title.lower(),
                        m.entry.id,
                    )
                )
                return recent + rest
            filtered = [
                PaletteMatch(entry, 0.0, ())
                for entry in all_entries
                if entry.enabled
                and (
                    (scope == "Commands" and entry.group_name not in ("Go",))
                    or entry.group_name == scope
                )
            ]
            filtered.sort(
                key=lambda m: (
                    GROUP_RANK.get(m.entry.group_name, 99),
                    m.entry.title.lower(),
                    m.entry.id,
                )
            )
            return filtered

        matches: list[PaletteMatch] = []
        for entry in all_entries:
            # Disabled commands appear only when a non-empty query matches them.
            match = match_entry(query, entry, scope=scope)
            if match is not None:
                matches.append(match)
        if self.history is not None:
            for match in matches:
                try:
                    freq = self.history.frequency(match.entry.id)
                except Exception:
                    freq = 0
                if freq:
                    match.score += min(12.0, float(freq) * 1.5)
        matches.sort(
            key=lambda m: (
                -m.score,
                GROUP_RANK.get(m.entry.group_name, 99),
                m.entry.title.lower(),
                m.entry.id,
            )
        )
        return matches

    def _inline_help(self, total: int) -> str:
        selected = self.state.selected
        if self.state.loading:
            return self.state.loading_label or "Loading commands…"
        if self.state.error:
            return self.state.error
        if selected is None:
            if self.state.query.strip():
                suggestions = did_you_mean(
                    self.state.query,
                    self.all_entries(),
                    limit=3,
                )
                base = f'No matches for "{self.state.query.strip()}"'
                if suggestions:
                    return base + " · Did you mean: " + ", ".join(suggestions)
                return base + " · Try a shorter query or press Tab to change scope"
            return "No commands available · Check plugins or run qwan doctor"
        entry = selected.entry
        if not entry.enabled:
            return f"Disabled: {entry.disabled_reason or 'unavailable'}"
        if entry.destructive:
            return "Destructive action · Enter opens confirmation, nothing runs yet"
        if entry.arguments:
            names = ", ".join(arg.name for arg in entry.arguments if arg.required)
            if names:
                return f"Needs arguments: {names} · Enter opens the prompt prefilled"
            return "Optional arguments · Enter opens the prompt"
        if entry.route:
            return f"Opens {entry.route} · Enter runs"
        return "Enter runs · preview pane shows keys, route, and CLI parity"

    def _refresh(self) -> None:
        all_matches = self._all_matches()
        self.state.total_matches = len(all_matches)
        visible = all_matches[:MAX_VISIBLE_ROWS]
        groups: list[PaletteGroup] = []
        by_name: dict[str, PaletteGroup] = {}
        for match in visible:
            name = match.entry.group_name or "View"
            group = by_name.get(name)
            if group is None:
                group = PaletteGroup(name=name)
                by_name[name] = group
                groups.append(group)
            group.matches.append(match)
        groups.sort(
            key=lambda g: (
                0 if g.name == "Recent" else 1,
                GROUP_RANK.get(g.name, 99),
                g.name,
            )
        )
        self.state.groups = groups
        self.state.matches = [match for group in groups for match in group.matches]
        if self.state.matches:
            self.state.selected_index = max(
                0, min(self.state.selected_index, len(self.state.matches) - 1)
            )
        else:
            self.state.selected_index = 0
        self.state.scroll_offset = self._scroll_for_selection()
        self.state.inline_help = self._inline_help(len(all_matches))
        if not self.state.query.strip() and not self.state.matches and not self.state.loading:
            self.state.empty_title = "No commands available"
            self.state.empty_guidance = "Check that plugins loaded, or run qwan doctor."
        elif self.state.query.strip() and not self.state.matches and not self.state.loading:
            self.state.empty_title = f'No commands match "{self.state.query.strip()}"'
            suggestions = did_you_mean(
                self.state.query, self.all_entries(), limit=3
            )
            self.state.empty_guidance = (
                "Did you mean: " + ", ".join(suggestions)
                if suggestions
                else "Try a shorter query, a route name, or press Tab to change scope."
            )
        else:
            self.state.empty_title = ""
            self.state.empty_guidance = ""

    def _scroll_for_selection(self) -> int:
        size = max(1, int(self.state.page_size))
        index = self.state.selected_index
        offset = max(0, min(self.state.scroll_offset, max(0, len(self.state.matches) - 1)))
        if index < offset:
            offset = index
        elif index >= offset + size:
            offset = index - size + 1
        max_offset = max(0, len(self.state.matches) - size)
        return max(0, min(offset, max_offset))

    def set_page_size(self, size: int) -> None:
        self.state.page_size = max(1, int(size))
        self.state.scroll_offset = self._scroll_for_selection()

    def move(self, delta: int) -> int:
        matches = self.state.matches
        if not matches:
            return 0
        index = (self.state.selected_index + int(delta)) % len(matches)
        self.state.selected_index = index
        self.state.scroll_offset = self._scroll_for_selection()
        self.state.inline_help = self._inline_help(len(matches))
        return index

    def move_page(self, direction: int) -> int:
        step = max(1, int(self.state.page_size) - 1)
        return self.move(direction * step)

    def move_first(self) -> int:
        if self.state.matches:
            self.state.selected_index = 0
            self.state.scroll_offset = self._scroll_for_selection()
        return self.state.selected_index

    def move_last(self) -> int:
        if self.state.matches:
            self.state.selected_index = len(self.state.matches) - 1
            self.state.scroll_offset = self._scroll_for_selection()
        return self.state.selected_index

    def move_group(self, direction: int) -> int:
        """Jump to the first row of the next/previous group."""

        matches = self.state.matches
        if not matches:
            return 0
        current = self.state.selected_index
        group_name = matches[current].entry.group_name
        group_start = current
        while group_start > 0 and matches[group_start - 1].entry.group_name == group_name:
            group_start -= 1
        target = group_start
        if direction > 0:
            i = current
            while i + 1 < len(matches) and matches[i].entry.group_name == group_name:
                i += 1
            if i + 1 < len(matches):
                target = i + 1
        else:
            if group_start > 0:
                i = group_start - 1
                prev_group = matches[i].entry.group_name
                while i > 0 and matches[i - 1].entry.group_name == prev_group:
                    i -= 1
                target = i
        self.state.selected_index = target
        self.state.scroll_offset = self._scroll_for_selection()
        return target

    def select_index(self, index: int) -> int:
        if self.state.matches:
            self.state.selected_index = max(0, min(int(index), len(self.state.matches) - 1))
            self.state.scroll_offset = self._scroll_for_selection()
            self.state.inline_help = self._inline_help(len(self.state.matches))
        return self.state.selected_index

    def complete(self) -> str:
        """Fill the query with the highlighted command title (legacy helper)."""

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
    """Connects palette entries to a Studio shell context."""

    def __init__(
        self,
        context: Any,
        model: Optional[PaletteModel] = None,
        *,
        registry: Optional[StudioPaletteRegistry] = None,
        history: Optional[CommandHistory] = None,
        hooks: Optional[HookRegistry] = None,
    ) -> None:
        self.context = context
        self.registry = registry or StudioPaletteRegistry()
        self.history = history if history is not None else CommandHistory(enabled=_history_enabled(context))
        self.hooks = hooks or HookRegistry()
        self.model = model or PaletteModel(history=self.history)
        self.model.history = self.history
        self.dispatcher = PaletteDispatcher(
            context, history=self.history, hooks=self.hooks
        )
        self.plugin_loading = False
        self.sync_registry()
        self._apply_persisted_recents()

    # -- registry sync -----------------------------------------------------

    def _apply_persisted_recents(self) -> None:
        store = getattr(self.context, "store", None)
        state = getattr(store, "state", None) if store is not None else None
        recent = getattr(state, "recent_commands", None) if state is not None else None
        if recent:
            for entry_id in list(recent)[:EMPTY_QUERY_RECENT]:
                if self.model.entry(entry_id) is not None and entry_id not in self.model.recent_ids:
                    self.model.recent_ids.append(entry_id)
            self.model.recent_ids = self.model.recent_ids[:EMPTY_QUERY_RECENT]

    def sync_registry(self) -> None:
        entries: list[PaletteEntry] = []
        for command in self.registry.all(include_disabled=True):
            entries.append(PaletteEntry.from_command(command))
        known_ids = {entry.id for entry in entries}
        shell_entries: list[PaletteEntry] = []
        shell_registry = getattr(self.context, "commands", None)
        views = getattr(self.context, "views", None)
        if shell_registry is not None:
            try:
                shell_entries = palette_entries_from_registry(shell_registry, views)
            except Exception:
                shell_entries = []
        for entry in shell_entries:
            mapped = _SHELL_ACTION_MAP.get(entry.id, "")
            if mapped:
                if mapped in known_ids:
                    continue
                entry = PaletteEntry(
                    id=mapped,
                    title=entry.title,
                    subtitle=entry.subtitle,
                    group=entry.group,
                    icon=entry.icon,
                    keys=entry.keys,
                    keywords=entry.keywords,
                    enabled=entry.enabled,
                    dangerous=entry.dangerous,
                    action=entry.action,
                    source=entry.source,
                    destructive=entry.destructive,
                )
            if entry.id.startswith("view."):
                target = "go." + entry.id.split(".", 1)[1]
                if target in known_ids:
                    continue
            if entry.id in known_ids:
                continue
            entries.append(entry)
            known_ids.add(entry.id)
        for legacy in palette_commands_from_legacy():
            if legacy.id not in known_ids:
                entries.append(legacy)
                known_ids.add(legacy.id)
        self.model.recent_ids = [eid for eid in self.model.recent_ids if eid in known_ids]
        self.model.set_entries(entries)
        self.model.state.plugin_entries = sum(
            1 for entry in entries if entry.source == "plugin"
        )

    def refresh(self) -> PaletteState:
        self.sync_registry()
        self.model.refresh_enablement()
        return self.model.state

    def set_plugin_loading(self, loading: bool, label: str = "Loading plugin commands…") -> PaletteState:
        self.plugin_loading = bool(loading)
        self.model.set_loading(loading, label)
        if self.model.state.open:
            self.model.refresh_enablement()
        return self.model.state

    def fail(self, message: str, *, code: str = "") -> PaletteState:
        self.model.set_error(message, code=code)
        return self.model.state

    # -- plugin commands ---------------------------------------------------

    def register_plugin_commands(
        self,
        plugin: str,
        commands: Iterable[PaletteCommand | Mapping[str, Any]],
    ) -> list[PaletteCommand]:
        registered = self.registry.register_plugin_commands(plugin, commands)
        for command in registered:
            self.model.upsert(PaletteEntry.from_command(command))
        self.model.state.plugin_entries = sum(
            1 for entry in self.model.all_entries() if entry.source == "plugin"
        )
        if self.model.state.open:
            self.model.refresh_enablement()
        return registered

    def unregister_plugin_commands(self, plugin: str) -> int:
        commands = self.registry.plugin_commands(plugin)
        removed = self.registry.unregister_plugin_commands(plugin)
        for command in commands:
            self.model.remove(command.id)
        self.model.state.plugin_entries = sum(
            1 for entry in self.model.all_entries() if entry.source == "plugin"
        )
        if self.model.state.open:
            self.model.refresh_enablement()
        return removed

    def set_command_enabled(self, command_id: str, enabled: bool, reason: str = "") -> bool:
        changed = self.registry.update_enabled(command_id, enabled, reason)
        if changed and self.model.state.open:
            self.model.refresh_enablement()
        return changed

    def apply_state(self, snapshot: Any = None) -> list[dict[str, Any]]:
        """Apply enablement rules from a host state snapshot."""

        from .enablement import apply_enablement

        return apply_enablement(self, snapshot)

    # -- state accessors ---------------------------------------------------

    @property
    def state(self) -> PaletteState:
        return self.model.state

    @property
    def is_open(self) -> bool:
        return bool(self.model.state.open)

    def entries(self) -> list[PaletteEntry]:
        return self.model.entries(include_disabled=False)

    def preview(self):
        return build_preview(
            self.model.selected_entry(),
            context=self.context,
            history=self.history,
        )

    def inline_help(self, *, ascii_only: bool = False) -> str:
        if self.state.inline_help:
            return self.state.inline_help
        return ASCII_INLINE_HINTS if ascii_only else INLINE_HELP

    # -- open / close ------------------------------------------------------

    def open(self, *, prefix: str = "") -> PaletteState:
        self.refresh()
        self.dispatcher.cancel()
        return self.model.open(prefix=prefix)

    def close(self) -> PaletteState:
        self.dispatcher.cancel()
        return self.model.close()

    def toggle(self, *, prefix: str = "") -> PaletteState:
        if self.state.open:
            return self.close()
        return self.open(prefix=prefix)

    def cancel(self) -> None:
        self.close()

    # -- query / selection -------------------------------------------------

    def set_query(self, query: str) -> PaletteState:
        self.model.clear_error()
        self.dispatcher.cancel()
        self.state.confirm = None
        self.state.argument_prompt = None
        state = self.model.set_query(query)
        self._sync_modal_state()
        return state

    def set_scope(self, scope: str) -> PaletteState:
        return self.model.set_scope(scope)

    def cycle_scope(self, direction: int = 1) -> str:
        return self.model.cycle_scope(direction)

    def move(self, delta: int) -> int:
        return self.model.move(delta)

    def move_page(self, direction: int) -> int:
        return self.model.move_page(direction)

    def move_group(self, direction: int) -> int:
        return self.model.move_group(direction)

    def move_first(self) -> int:
        return self.model.move_first()

    def move_last(self) -> int:
        return self.model.move_last()

    def select_index(self, index: int) -> int:
        return self.model.select_index(index)

    def complete(self) -> str:
        return self.model.complete()

    def _sync_modal_state(self) -> None:
        self.state.confirm = self.dispatcher.pending_confirmation
        self.state.argument_prompt = self.dispatcher.pending_prompt
        if self.dispatcher.pending_confirmation is None and self.state.confirm is not None:
            self.state.confirm = None
        if self.dispatcher.pending_prompt is None and self.state.argument_prompt is not None:
            self.state.argument_prompt = None

    # -- execution ---------------------------------------------------------

    def _command_mode_entry(self) -> tuple[Optional[PaletteEntry], str]:
        """Resolve ``:id arg=value`` style command-mode input."""

        raw = self.state.query.strip()
        if raw.startswith(":"):
            raw = raw[1:].strip()
        if not raw:
            return None, ""
        parts = raw.split(None, 1)
        token = parts[0].lower()
        tail = parts[1] if len(parts) > 1 else ""
        aliases = {
            "q": "view.quit",
            "quit": "view.quit",
            "help": "help.open",
            "theme": "view.theme-cycle",
            "palette": "view.palette",
            "sidebar": "view.sidebar",
            "context": "view.context",
            "refresh": "view.refresh",
            "redraw": "view.redraw",
            "go": "go.",
        }
        target = aliases.get(token, token)
        if target == "go.":
            return None, ""
        for entry in self.model.all_entries():
            if entry.id.lower() == target:
                return entry, tail
            aliases_list = [alias.lower() for alias in entry.aliases]
            if token in aliases_list:
                return entry, tail
            if entry.title.lower() == raw.lower() or entry.title.lower().replace("go: ", "").replace("retrieval: ", "") == token:
                return entry, tail
        return None, ""

    def execute_selected(self) -> bool:
        """Run the highlighted entry or advance a pending prompt/confirm."""

        # Pending destructive confirmation: Enter confirms only via explicit API.
        if self.dispatcher.pending_confirmation is not None:
            self.state.confirm = self.dispatcher.pending_confirmation
            self.state.status = "Confirmation required"
            return False
        if self.dispatcher.pending_prompt is not None:
            self.state.argument_prompt = self.dispatcher.pending_prompt
            self.state.status = "Arguments required"
            return False

        inline_tail = ""
        entry = self.model.selected_entry()
        if self.state.mode == "command":
            override, tail = self._command_mode_entry()
            if override is not None:
                entry = override
                inline_tail = tail
        if entry is None:
            self.state.status = "No matching commands"
            self.state.error = "No matching commands"
            return False
        values: Optional[dict[str, Any]] = None
        if self.state.mode == "command" and entry.id in ("view.quit", "app.quit"):
            values = {}
        result = self.dispatcher.request(
            entry,
            inline_tail=inline_tail,
            values=values,
            command=entry.command,
        )
        return self._apply_result(result, entry=entry)

    def _apply_result(self, result: ExecutionResult, *, entry: Optional[PaletteEntry] = None) -> bool:
        self.state.error = ""
        self.state.error_code = ""
        if result.needs_confirmation is not None:
            self.state.confirm = result.needs_confirmation
            self.state.status = "Confirmation required"
            self.state.inline_help = (
                "Destructive action · Enter/y confirms, Esc/n cancels · default is Cancel"
            )
            return False
        if result.needs_arguments is not None:
            self.state.argument_prompt = result.needs_arguments
            self.state.status = result.status or "Arguments required"
            if result.error:
                self.state.error = result.error
                self.state.error_code = result.error_code
            self.state.inline_help = (
                "Fill argument fields and submit · Esc cancels · values are remembered"
            )
            return False
        if result.ok:
            command_id = result.command_id
            self.model.mark_recent(command_id)
            self.close()
            self._emit_persisted_recent(command_id)
            self.state.status = result.status
            if entry is not None and not self.state.open:
                self.state.status = f"Ran {entry.title}"
            return True
        if result.error:
            self.state.error = result.error
            self.state.error_code = result.error_code
            self.state.status = result.status or "Command failed"
            report_error(
                self.context,
                result.error_code or "E_COMMAND",
                entry.title if entry is not None else result.command_id,
                result.error,
            )
        self._sync_modal_state()
        return False

    def _emit_persisted_recent(self, command_id: str) -> None:
        store = getattr(self.context, "store", None)
        state = getattr(store, "state", None) if store is not None else None
        if state is None:
            return
        recent = getattr(state, "recent_commands", None)
        if isinstance(recent, list):
            recent[:] = [command_id] + [cid for cid in recent if cid != command_id][:4]
        save = getattr(store, "save", None)
        if callable(save):
            try:
                save()
            except Exception:
                pass

    def confirm_pending(self, accepted: bool) -> bool:
        """Accept or cancel a pending destructive confirmation."""

        self.state.confirm = None
        result = self.dispatcher.confirm(accepted)
        if not accepted:
            self.state.status = "Cancelled"
            self.state.confirm = None
            self.state.inline_help = self.model._inline_help(len(self.state.matches))
            return False
        pending_entry = None
        if result.command_id:
            pending_entry = self.model.entry(result.command_id)
        return self._apply_result(result, entry=pending_entry)

    def submit_arguments(self, values: Optional[Mapping[str, Any]] = None) -> bool:
        """Submit the pending argument prompt and continue."""

        result = self.dispatcher.submit_arguments(values)
        self.state.argument_prompt = None
        entry = self.model.entry(result.command_id) if result.command_id else None
        return self._apply_result(result, entry=entry)

    def cancel_pending(self) -> None:
        self.dispatcher.cancel()
        self.state.confirm = None
        self.state.argument_prompt = None
        self.state.status = "Cancelled"
        self.state.inline_help = self.model._inline_help(len(self.state.matches))

    def fail_execution(self, message: str, *, code: str = "E_COMMAND_FAILED") -> None:
        self.model.set_error(message, code=code)

    # -- history -----------------------------------------------------------

    def history_entries(self, limit: int = 10) -> list[Any]:
        if self.history is None:
            return []
        return self.history.recent_entries(limit)

    def clear_history(self) -> None:
        if self.history is not None:
            self.history.clear()
        self.model.recent_ids = []
        if self.model.state.open:
            self.model.refresh_enablement()

    def replay_last(self) -> bool:
        """Re-run the most recent successful command with its saved arguments."""

        if self.dispatcher.pending_confirmation is not None or self.dispatcher.pending_prompt is not None:
            return False
        entries = self.history_entries(1) if self.history is not None else []
        if not entries:
            self.state.status = "No recent commands"
            return False
        last = entries[0]
        entry = self.model.entry(last.command_id)
        if entry is None:
            self.state.status = f"{last.title or last.command_id} is no longer available"
            return False
        if not entry.enabled:
            self.state.status = entry.disabled_reason or "unavailable"
            return False
        values = dict(last.arguments) if last.arguments else None
        result = self.dispatcher.request(
            entry,
            command=entry.command,
            values=values,
        )
        return self._apply_result(result, entry=entry)

    # -- keyboard / mouse routing ------------------------------------------

    def handle_key(self, key: str) -> bool:
        """Handle one canonical key while the palette is open."""

        if not self.state.open:
            if key in ("Ctrl-K", "ctrl+k"):
                self.open()
                return True
            if key == ":":
                self.open(prefix=":")
                return True
            return False
        if self.state.confirm is not None:
            if key in ("Esc", "n", "N", "Ctrl-C"):
                self.confirm_pending(False)
                return True
            if key in ("Enter", "y", "Y"):
                self.confirm_pending(True)
                return True
            return True
        if self.state.argument_prompt is not None:
            if key == "Esc":
                self.cancel_pending()
                return True
            return False
        if key in ("Ctrl-K", "ctrl+k"):
            self.close()
            return True
        if key == "Esc":
            self.close()
            return True
        if key == "Enter":
            self.execute_selected()
            return True
        if key == "Tab":
            self.cycle_scope(1)
            return True
        if key in ("Shift-Tab", "BTab"):
            self.cycle_scope(-1)
            return True
        if key in ("Up", "Ctrl-P"):
            self.move(-1)
            return True
        if key in ("Down", "Ctrl-N"):
            self.move(1)
            return True
        if key == "PageUp":
            self.move_page(-1)
            return True
        if key == "PageDown":
            self.move_page(1)
            return True
        if key == "Home":
            self.move_first()
            return True
        if key == "End":
            self.move_last()
            return True
        if key == "Backspace":
            query = self.state.query[:-1]
            self.set_query(query)
            return True
        if key == "Ctrl-U":
            self.set_query("")
            return True
        if key == "Delete":
            return True
        if key == " ":
            self.set_query(self.state.query + " ")
            return True
        if len(key) == 1 and key.isprintable():
            self.set_query(self.state.query + key)
            return True
        return False

    def handle_mouse(self, kind: str, value: Any = None) -> bool:
        """Handle palette pointer events with keyboard parity.

        ``row_hover`` selects a row without running it; ``row_click`` selects
        and runs it; ``scrim_click`` cancels; ``scroll`` moves selection by
        the supplied delta.
        """

        if not self.state.open:
            return False
        if kind == "scrim_click":
            self.close()
            return True
        if kind == "scroll":
            try:
                delta = int(value)
            except (TypeError, ValueError):
                delta = 0
            self.move(delta)
            return True
        if kind == "row_hover":
            index = self._row_index(value)
            if index is not None:
                self.select_index(index)
                return True
            return False
        if kind in ("row_click", "row_select"):
            index = self._row_index(value)
            if index is None:
                return False
            self.select_index(index)
            if kind == "row_click":
                self.execute_selected()
            return True
        if kind == "confirm_click":
            self.confirm_pending(bool(value))
            return True
        if kind == "help_click":
            self.state.status = self.inline_help()
            return True
        return False

    def _row_index(self, value: Any) -> Optional[int]:
        if isinstance(value, int):
            if 0 <= value < len(self.state.matches):
                return value
            return None
        if isinstance(value, str):
            for index, match in enumerate(self.state.matches):
                if match.entry.id == value:
                    return index
            return None
        return None


def _history_enabled(context: Any) -> bool:
    extra = getattr(context, "extra", None)
    if isinstance(extra, Mapping):
        if extra.get("no_history") or extra.get("no_state"):
            return False
    return True


@dataclass
class PaletteHook:
    """Lightweight adapter used by screens and the Textual app."""

    context: Any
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

    def handle_key(self, key: str) -> bool:
        assert self.controller is not None
        return self.controller.handle_key(key)


__all__ = [
    "ASCII_INLINE_HINTS",
    "INLINE_HELP",
    "PaletteController",
    "PaletteHook",
    "PaletteModel",
]
