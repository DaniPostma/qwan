"""UI-agnostic palette controller shared by the Textual widget and renderer."""

from __future__ import annotations

import shlex
from dataclasses import dataclass, field
from typing import Any, Callable, Sequence

from .dispatch import CommandDispatcher
from .models import (
    Command,
    CommandContext,
    CommandMatch,
    CommandResult,
    PaletteOutcome,
    PreviewContent,
    SearchResult,
)
from .preview import build_preview
from .registry import CommandRegistry

__all__ = ["PaletteState", "PaletteController"]

ALL_CATEGORIES_LABEL = "All"


@dataclass
class PaletteState:
    query: str = ""
    argument_text: str = ""
    category: str | None = None
    selected_index: int = 0
    search: SearchResult = field(default_factory=SearchResult)
    preview: PreviewContent = field(default_factory=PreviewContent)
    status: str = ""
    error: str = ""
    confirm_pending: str | None = None
    running: bool = False
    preview_visible: bool = True


class PaletteController:
    """Owns palette query state, selection, preview and execution handoff."""

    def __init__(
        self,
        registry: CommandRegistry | None = None,
        *,
        dispatcher: CommandDispatcher | None = None,
        context: CommandContext | None = None,
        limit: int = 50,
        page_size: int = 7,
        preview_visible: bool = True,
    ) -> None:
        if registry is None and dispatcher is not None:
            registry = dispatcher.registry
        if registry is None:
            registry = CommandRegistry()
        if dispatcher is None:
            dispatcher = CommandDispatcher(registry)
        elif dispatcher.registry is not registry:
            # Prefer the dispatcher's registry to keep history/commands in sync.
            registry = dispatcher.registry
        self.registry = registry
        self.dispatcher = dispatcher
        self.context = context if context is not None else CommandContext()
        self.limit = max(1, int(limit))
        self.page_size = max(1, int(page_size))
        self.state = PaletteState(preview_visible=bool(preview_visible))
        self._initialized = False

    # --------------------------------------------------------------- queries
    def _exact_command_with_args(self, text: str) -> tuple[Command, str] | None:
        stripped = text.strip()
        if not stripped or not any(ch.isspace() for ch in stripped):
            return None
        primary, rest = stripped.split(None, 1)
        command = self.registry.get(primary)
        if command is not None and command.enabled:
            return command, rest.strip()
        return None

    def set_query(self, query: str, *, now: float | None = None) -> SearchResult:
        text = str(query if query is not None else "")
        state = self.state
        state.query = text
        state.error = ""
        state.status = ""
        state.confirm_pending = None
        exact = self._exact_command_with_args(text)
        if exact is not None:
            command, args = exact
            state.argument_text = args
            boost = 0.0
            if self.registry.history is not None:
                try:
                    boost = self.registry.history.boost(command.name, now=now)
                except Exception:
                    boost = 0.0
            match = CommandMatch(
                command=command,
                score=1000.0 + boost,
                query=text,
                frecency=boost,
                reason="exact",
            )
            state.search = SearchResult(
                query=text,
                matches=(match,),
                suggestions=(),
                total_commands=len(self.registry),
                filtered_out=0,
                category_filter=state.category,
            )
            state.selected_index = 0
        else:
            state.argument_text = ""
            state.search = self.registry.search(
                text,
                limit=self.limit,
                category=state.category,
                context=self.context,
                now=now,
            )
            if state.search.matches:
                state.selected_index = 0
            else:
                state.selected_index = 0
        self._refresh_preview(now=now)
        self._initialized = True
        return state.search

    def refresh(self, *, now: float | None = None) -> SearchResult:
        return self.set_query(self.state.query, now=now)

    def set_category(self, category: str | None, *, now: float | None = None) -> SearchResult:
        if category is not None:
            category = str(category).strip()
            if not category or category.lower() == ALL_CATEGORIES_LABEL.lower():
                category = None
        self.state.category = category
        return self.set_query(self.state.query, now=now)

    def clear_category(self, *, now: float | None = None) -> SearchResult:
        return self.set_category(None, now=now)

    def cycle_category(self, direction: int = 1, *, now: float | None = None) -> str | None:
        categories = [ALL_CATEGORIES_LABEL] + [name for name, _count in self.registry.categories()]
        current = self.state.category
        try:
            index = categories.index(current) if current is not None else 0
        except ValueError:
            index = 0
        index = (index + (1 if direction >= 0 else -1)) % len(categories)
        chosen = categories[index]
        self.set_category(None if chosen == ALL_CATEGORIES_LABEL else chosen, now=now)
        return self.state.category

    # ------------------------------------------------------------- selection
    @property
    def matches(self) -> tuple[CommandMatch, ...]:
        return self.state.search.matches

    @property
    def selected_match(self) -> CommandMatch | None:
        matches = self.state.search.matches
        if not matches:
            self.state.selected_index = 0
            return None
        index = max(0, min(self.state.selected_index, len(matches) - 1))
        self.state.selected_index = index
        return matches[index]

    @property
    def selected_command(self) -> Command | None:
        match = self.selected_match
        return match.command if match is not None else None

    def select(self, index: int, *, refresh_preview: bool = True) -> CommandMatch | None:
        matches = self.state.search.matches
        if not matches:
            self.state.selected_index = 0
            if refresh_preview:
                self._refresh_preview()
            return None
        clamped = max(0, min(int(index), len(matches) - 1))
        changed = clamped != self.state.selected_index
        self.state.selected_index = clamped
        self.state.confirm_pending = None
        if refresh_preview and changed:
            self._refresh_preview()
        return matches[clamped]

    def move_selection(self, delta: int, *, wrap: bool = True, now: float | None = None) -> CommandMatch | None:
        matches = self.state.search.matches
        if not matches:
            return None
        count = len(matches)
        index = self.state.selected_index + int(delta)
        if wrap:
            index %= count
        else:
            index = max(0, min(index, count - 1))
        self.state.selected_index = index
        self.state.confirm_pending = None
        self._refresh_preview(now=now)
        return matches[index]

    def page(self, direction: int, *, now: float | None = None) -> CommandMatch | None:
        matches = self.state.search.matches
        if not matches:
            return None
        step = max(1, self.page_size)
        index = self.state.selected_index + (step if direction >= 0 else -step)
        index = max(0, min(index, len(matches) - 1))
        self.state.selected_index = index
        self.state.confirm_pending = None
        self._refresh_preview(now=now)
        return matches[index]

    def home(self, *, now: float | None = None) -> CommandMatch | None:
        if not self.state.search.matches:
            return None
        return self._select_and_preview(0, now=now)

    def end(self, *, now: float | None = None) -> CommandMatch | None:
        matches = self.state.search.matches
        if not matches:
            return None
        return self._select_and_preview(len(matches) - 1, now=now)

    def _select_and_preview(self, index: int, *, now: float | None = None) -> CommandMatch | None:
        self.state.selected_index = max(0, min(index, max(0, len(self.state.search.matches) - 1)))
        self.state.confirm_pending = None
        self._refresh_preview(now=now)
        return self.selected_match

    @property
    def needs_confirmation(self) -> bool:
        command = self.selected_command
        return bool(command is not None and command.confirmation_required)

    @property
    def preview_visible(self) -> bool:
        return self.state.preview_visible

    def toggle_preview(self) -> bool:
        self.state.preview_visible = not self.state.preview_visible
        return self.state.preview_visible

    # --------------------------------------------------------------- preview
    def _refresh_preview(self, *, now: float | None = None) -> PreviewContent:
        match = self.selected_match
        if match is None:
            preview = self._empty_preview()
        else:
            preview = build_preview(
                match.command,
                context=self.context,
                query=self.state.query,
                argument_text=self.state.argument_text,
                history=self.registry.history,
                now=now,
            )
        self.state.preview = preview
        return preview

    def build_preview(self, *, now: float | None = None) -> PreviewContent:
        return self._refresh_preview(now=now)

    def _empty_preview(self) -> PreviewContent:
        suggestion = self.state.search.suggestions
        lines: list[str] = []
        if self.state.search.query.strip():
            lines.append("No matching commands.")
            if suggestion:
                lines.append("")
                lines.append("Did you mean:")
                for item in suggestion:
                    lines.append(f"  {item.command.name}  ({item.command.title})")
            else:
                lines.append("Try a shorter query or clear filters with Esc.")
        else:
            lines.append("Start typing to search commands.")
            lines.append("Use @category or #tag to filter, e.g. @Model train.")
        category = self.state.category
        metadata: list[tuple[str, str]] = []
        if category:
            metadata.append(("Category filter", category))
        return PreviewContent(
            title="Command palette",
            subtitle=f"{len(self.registry)} commands",
            body="\n".join(lines),
            metadata=tuple(metadata),
            actions=("Type to search", "Enter run", "Esc close"),
        )

    # ------------------------------------------------------------- execution
    def _raw_arguments(self) -> str:
        if self.state.argument_text:
            return self.state.argument_text
        return ""

    @staticmethod
    def _split_argument_tokens(raw: str) -> tuple[str, ...]:
        if not raw:
            return ()
        try:
            return tuple(shlex.split(raw))
        except ValueError:
            return tuple(raw.split())

    async def accept(
        self,
        *,
        confirmed: bool = False,
        confirm: Callable[[Command, CommandContext], Any] | None = None,
        timeout: float | None = None,
        record_history: bool = True,
    ) -> PaletteOutcome:
        command = self.selected_command
        if command is None:
            result = CommandResult(
                command_name="",
                ok=False,
                error="no command selected",
                error_type="NoSelection",
                phase="resolve",
            )
            return PaletteOutcome(
                command=None,
                arguments=(),
                raw_query=self.state.query,
                result=result,
                executed=False,
            )
        raw_args = self._raw_arguments()
        self.state.running = True
        try:
            result = await self.dispatcher.execute(
                command,
                raw_args,
                context=self.context,
                confirm=confirm,
                assume_confirmed=confirmed,
                timeout=timeout,
                record_history=record_history,
            )
        finally:
            self.state.running = False
        arguments = tuple(str(a) for a in result.arguments) if result.arguments else self._split_argument_tokens(raw_args)
        return PaletteOutcome(
            command=command,
            arguments=arguments,
            raw_query=self.state.query,
            result=result,
            executed=True,
        )

    def passive_outcome(self) -> PaletteOutcome:
        command = self.selected_command
        raw_args = self._raw_arguments()
        return PaletteOutcome(
            command=command,
            arguments=self._split_argument_tokens(raw_args),
            raw_query=self.state.query,
            result=None,
            executed=False,
        )

    def select_index_or_none(self, index: int) -> Command | None:
        match = self.select(index)
        return match.command if match is not None else None
