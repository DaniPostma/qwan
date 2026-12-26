"""Value models for the Run 4 Studio command palette.

Pure standard-library dataclasses.  Rendering, interaction routing, plugin
registration and dispatch all operate on these models without importing Rich
or Textual.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence


# Canonical group order from docs/spec/studio-design.md §10.2.
GROUP_ORDER: tuple[str, ...] = (
    "Recent",
    "Go",
    "Retrieval",
    "Project",
    "Compile",
    "Train",
    "Inspect",
    "Run",
    "Chat",
    "Plugins",
    "Settings",
    "View",
    "Help",
)

GROUP_RANK: dict[str, int] = {name: index for index, name in enumerate(GROUP_ORDER)}

SCOPES: tuple[str, ...] = ("All", "Commands", "Go", "Retrieval", "Plugins")

EMPTY_QUERY_RECENT = 5
MAX_VISIBLE_ROWS = 200

# Stable Studio routes from §10.1 (canonical screen ids).
STUDIO_ROUTES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("home", "Home", ()),
    ("retrieval", "Retrieval", ("query",)),
    ("ingest", "Ingest", ("corpus",)),
    ("index", "Index", ()),
    ("compiler", "Compiler", ()),
    ("train", "Train", ()),
    ("inspect", "Inspect", ("explorer",)),
    ("run", "Run", ()),
    ("chat", "Chat", ()),
    ("doctor", "Doctor", ()),
    ("settings", "Settings", ()),
    ("plugins", "Plugins", ()),
    ("onboarding", "Onboarding", ()),
)

RETRIEVAL_STATIONS: tuple[str, ...] = (
    "source",
    "ingest",
    "chunk",
    "index",
    "query",
    "candidates",
    "score",
    "rag",
    "explain",
)


def _str_tuple(values: Sequence[str] | str | None) -> tuple[str, ...]:
    if values is None:
        return ()
    if isinstance(values, str):
        values = (values,)
    out: list[str] = []
    seen: set[str] = set()
    for value in values:
        text = str(value).strip()
        if text and text not in seen:
            seen.add(text)
            out.append(text)
    return tuple(out)


@dataclass(frozen=True)
class ArgumentSpec:
    """Declarative description of one palette argument prompt field."""

    name: str
    description: str = ""
    kind: str = "text"  # text | choice | path | int | bool
    required: bool = False
    default: Any = None
    choices: tuple[str, ...] = ()
    placeholder: str = ""
    value_name: str = ""
    # Optional screen to open prefilled when the command cannot prompt inline.
    prompt_screen: str = ""

    def __post_init__(self) -> None:
        name = str(self.name).strip().lstrip("-")
        if not name:
            raise ValueError("ArgumentSpec.name must not be empty")
        object.__setattr__(self, "name", name)
        kind = str(self.kind or "text").lower()
        if kind not in {"text", "choice", "path", "int", "bool"}:
            raise ValueError(f"invalid ArgumentSpec kind: {kind!r}")
        object.__setattr__(self, "kind", kind)
        object.__setattr__(self, "choices", _str_tuple(self.choices))
        if kind == "bool":
            object.__setattr__(self, "required", False)
            if self.default is None:
                object.__setattr__(self, "default", False)
        if kind == "choice" and not self.choices:
            raise ValueError(f"choice argument {name!r} requires choices")

    @property
    def label(self) -> str:
        return self.value_name or self.name.replace("_", " ")

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "kind": self.kind,
            "required": self.required,
            "default": self.default,
            "choices": list(self.choices),
            "placeholder": self.placeholder,
            "value_name": self.value_name,
            "prompt_screen": self.prompt_screen,
        }


@dataclass(frozen=True)
class PreviewContent:
    """Content shown in the palette preview pane for the selected entry."""

    id: str
    title: str
    group: str = ""
    description: str = ""
    keys: tuple[str, ...] = ()
    route: str = ""
    aliases: tuple[str, ...] = ()
    keywords: tuple[str, ...] = ()
    enabled: bool = True
    disabled_reason: str = ""
    destructive: bool = False
    confirm: Optional[str] = None
    arguments: tuple[ArgumentSpec, ...] = ()
    source: str = "studio"
    plugin: str = ""
    cli_hint: str = ""
    help_topic: str = ""
    status: str = ""
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "group": self.group,
            "description": self.description,
            "keys": list(self.keys),
            "route": self.route,
            "aliases": list(self.aliases),
            "keywords": list(self.keywords),
            "enabled": self.enabled,
            "disabled_reason": self.disabled_reason,
            "destructive": self.destructive,
            "confirm": self.confirm,
            "arguments": [a.to_dict() for a in self.arguments],
            "source": self.source,
            "plugin": self.plugin,
            "cli_hint": self.cli_hint,
            "help_topic": self.help_topic,
            "status": self.status,
            "metadata": dict(self.metadata),
        }


@dataclass(frozen=True)
class PaletteCommand:
    """Run 4 palette entry schema (§10.2).

    ``execute`` is an optional callable.  It is invoked by the dispatcher
    after safety checks (enabled state, destructive confirmation, argument
    prompts) with ``(context, values)`` when it accepts two parameters, or
    ``(context,)`` / ``()`` depending on signature.
    """

    id: str
    title: str
    group: str = "View"
    description: str = ""
    keys: tuple[str, ...] = ()
    keywords: tuple[str, ...] = ()
    aliases: tuple[str, ...] = ()
    enabled: bool = True
    disabled_reason: str = ""
    route: str = ""
    destructive: bool = False
    confirm: Optional[str] = None
    arguments: tuple[ArgumentSpec, ...] = ()
    execute: Optional[Callable[..., Any]] = None
    preview: Optional[Callable[..., Any]] = None
    source: str = "studio"
    plugin: str = ""
    icon: str = ""
    cli_hint: str = ""
    help_topic: str = ""

    def __post_init__(self) -> None:
        if not str(self.id).strip():
            raise ValueError("PaletteCommand.id must not be empty")
        if not str(self.title).strip():
            raise ValueError("PaletteCommand.title must not be empty")
        object.__setattr__(self, "keys", _str_tuple(self.keys))
        object.__setattr__(self, "keywords", _str_tuple(self.keywords))
        object.__setattr__(self, "aliases", _str_tuple(self.aliases))
        normalized_args: list[ArgumentSpec] = []
        for arg in self.arguments:
            if isinstance(arg, ArgumentSpec):
                normalized_args.append(arg)
            elif isinstance(arg, Mapping):
                normalized_args.append(ArgumentSpec(**dict(arg)))
            else:
                raise TypeError("PaletteCommand.arguments must contain ArgumentSpec values")
        object.__setattr__(self, "arguments", tuple(normalized_args))
        if self.destructive and not self.confirm:
            object.__setattr__(
                self,
                "confirm",
                f"Run {self.title}? This action changes local project state.",
            )
        if not self.enabled and not self.disabled_reason:
            object.__setattr__(self, "disabled_reason", "unavailable")

    @property
    def hint(self) -> str:
        return self.keys[0] if self.keys else ""

    @property
    def search_text(self) -> str:
        parts: list[str] = [
            self.title,
            self.id,
            self.group,
            self.description,
            self.route,
            " ".join(self.keywords),
            " ".join(self.aliases),
        ]
        return " ".join(part for part in parts if part).lower()

    def with_enabled(self, enabled: bool, reason: str = "") -> "PaletteCommand":
        if enabled:
            return replace(self, enabled=True, disabled_reason="")
        return replace(
            self,
            enabled=False,
            disabled_reason=reason or self.disabled_reason or "unavailable",
        )

    def to_schema(self) -> dict[str, Any]:
        """Serializable entry schema shared with keymap/help fixtures."""

        return {
            "id": self.id,
            "title": self.title,
            "group": self.group,
            "description": self.description,
            "keys": list(self.keys),
            "keywords": list(self.keywords),
            "aliases": list(self.aliases),
            "enabled": self.enabled,
            "disabled_reason": self.disabled_reason,
            "route": self.route,
            "destructive": self.destructive,
            "confirm": self.confirm,
            "arguments": [a.to_dict() for a in self.arguments],
            "source": self.source,
            "plugin": self.plugin,
            "cli_hint": self.cli_hint,
        }


@dataclass(frozen=True)
class PaletteEntry:
    """One selectable palette row.

    Kept compatible with the Run 3 studio shell expectations
    (``title``, ``subtitle``, ``group``, ``icon``, ``keys``, ``keywords``,
    ``enabled``, ``dangerous``, ``action``, ``source``) while carrying an
    optional Run 4 :class:`PaletteCommand`.
    """

    id: str
    title: str
    subtitle: str = ""
    group: str = "Action"
    icon: str = ""
    keys: tuple[str, ...] = ()
    keywords: tuple[str, ...] = ()
    enabled: bool = True
    dangerous: bool = False
    action: Any = None
    source: str = "shell"
    command: Optional[PaletteCommand] = None
    disabled_reason: str = ""
    route: str = ""
    destructive: bool = False
    aliases: tuple[str, ...] = ()
    arguments: tuple[ArgumentSpec, ...] = ()
    plugin: str = ""
    cli_hint: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "keys", _str_tuple(self.keys))
        object.__setattr__(self, "keywords", _str_tuple(self.keywords))
        object.__setattr__(self, "aliases", _str_tuple(self.aliases))
        normalized_args: list[ArgumentSpec] = []
        for arg in self.arguments:
            if isinstance(arg, ArgumentSpec):
                normalized_args.append(arg)
            elif isinstance(arg, Mapping):
                normalized_args.append(ArgumentSpec(**dict(arg)))
            else:
                raise TypeError("PaletteEntry.arguments must contain ArgumentSpec values")
        object.__setattr__(self, "arguments", tuple(normalized_args))
        if self.command is not None:
            cmd = self.command
            if self.disabled_reason == "" and cmd.disabled_reason:
                object.__setattr__(self, "disabled_reason", cmd.disabled_reason)
            if not self.route and cmd.route:
                object.__setattr__(self, "route", cmd.route)
            if not self.arguments and cmd.arguments:
                object.__setattr__(self, "arguments", cmd.arguments)
            if not self.plugin and cmd.plugin:
                object.__setattr__(self, "plugin", cmd.plugin)
            if not self.cli_hint and cmd.cli_hint:
                object.__setattr__(self, "cli_hint", cmd.cli_hint)

    @property
    def hint(self) -> str:
        return self.keys[0] if self.keys else ""

    @property
    def group_name(self) -> str:
        if self.command is not None:
            return self.command.group
        return self.group

    @property
    def search_text(self) -> str:
        parts = [
            self.title,
            self.id,
            self.group,
            self.subtitle,
            self.route,
            " ".join(self.keywords),
            " ".join(self.aliases),
        ]
        if self.command is not None:
            parts.append(self.command.description)
            parts.append(self.command.title)
        return " ".join(part for part in parts if part).lower()

    @classmethod
    def from_command(cls, command: PaletteCommand) -> "PaletteEntry":
        return cls(
            id=command.id,
            title=command.title,
            subtitle=command.description,
            group=command.group,
            icon=command.icon,
            keys=command.keys,
            keywords=command.keywords + command.aliases,
            enabled=command.enabled,
            dangerous=command.destructive,
            action=None,
            source=command.source,
            command=command,
            disabled_reason=command.disabled_reason,
            route=command.route,
            destructive=command.destructive,
            aliases=command.aliases,
            arguments=command.arguments,
            plugin=command.plugin,
            cli_hint=command.cli_hint,
        )


@dataclass(frozen=True)
class PaletteMatch:
    """A filtered entry with score and title highlight indices."""

    entry: PaletteEntry
    score: float = 0.0
    positions: tuple[int, ...] = ()
    field_positions: Mapping[str, tuple[int, ...]] = field(default_factory=dict)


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
    loading: bool = False
    loading_label: str = ""
    empty_title: str = ""
    empty_guidance: str = ""
    error: str = ""
    error_code: str = ""
    status: str = ""
    inline_help: str = ""
    scroll_offset: int = 0
    page_size: int = 10
    confirm: Optional["ConfirmationRequest"] = None
    argument_prompt: Optional["ArgumentPrompt"] = None
    plugin_entries: int = 0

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

    @property
    def visible_matches(self) -> list[PaletteMatch]:
        size = max(1, int(self.page_size))
        start = max(0, min(self.scroll_offset, max(0, len(self.matches) - 1)))
        return self.matches[start : start + size]


@dataclass(frozen=True)
class HistoryEntry:
    """One successfully executed palette command."""

    command_id: str
    title: str = ""
    timestamp: str = ""
    arguments: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "command_id": self.command_id,
            "title": self.title,
            "timestamp": self.timestamp,
            "arguments": dict(self.arguments),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "HistoryEntry":
        return cls(
            command_id=str(data.get("command_id", "")),
            title=str(data.get("title", "")),
            timestamp=str(data.get("timestamp", "")),
            arguments=dict(data.get("arguments") or {}),
        )


@dataclass
class ConfirmationRequest:
    """Pending destructive confirmation raised by the dispatcher."""

    command_id: str
    title: str
    template: str
    arguments: dict[str, Any] = field(default_factory=dict)
    default_focus: str = "cancel"
    confirm_label: str = "Run"
    cancel_label: str = "Cancel"

    def resolved_message(self) -> str:
        text = self.template
        for key, value in self.arguments.items():
            text = text.replace("{" + str(key) + "}", str(value))
        return text


@dataclass
class ArgumentPrompt:
    """Pending inline argument prompt raised by the dispatcher."""

    command_id: str
    title: str
    fields: list[ArgumentSpec] = field(default_factory=list)
    values: dict[str, Any] = field(default_factory=dict)
    focus_field: str = ""
    error: str = ""

    @property
    def required_fields(self) -> list[ArgumentSpec]:
        return [f for f in self.fields if f.required]


@dataclass
class ExecutionResult:
    """Outcome of a palette execution attempt."""

    ok: bool
    command_id: str = ""
    status: str = ""
    error: str = ""
    error_code: str = ""
    needs_confirmation: Optional[ConfirmationRequest] = None
    needs_arguments: Optional[ArgumentPrompt] = None
    value: Any = None

    def __bool__(self) -> bool:
        return self.ok


@dataclass
class PaletteEvent:
    """Normalized pointer/keyboard event for mouse parity."""

    kind: str  # key | row_click | row_hover | scrim_click
    value: Any = None


__all__ = [
    "ARGUMENT_ERROR",
    "ArgumentPrompt",
    "ArgumentSpec",
    "ConfirmationRequest",
    "EMPTY_QUERY_RECENT",
    "ExecutionResult",
    "GROUP_ORDER",
    "GROUP_RANK",
    "HistoryEntry",
    "MAX_VISIBLE_ROWS",
    "PaletteCommand",
    "PaletteEntry",
    "PaletteEvent",
    "PaletteGroup",
    "PaletteMatch",
    "PaletteState",
    "PreviewContent",
    "RETRIEVAL_STATIONS",
    "SCOPES",
    "STUDIO_ROUTES",
]

ARGUMENT_ERROR = "E_ARGUMENT"
