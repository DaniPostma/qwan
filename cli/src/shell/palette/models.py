"""Core data models for the QWAN command palette.

Everything in this module is pure Python (no Textual/Rich imports) so that the
search engine, registry, history, dispatcher and non-interactive renderer can
be used headlessly on machines without a terminal UI stack.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Callable, Mapping, Sequence

__all__ = [
    "ParamSpec",
    "Command",
    "PreviewContent",
    "CommandContext",
    "Highlight",
    "CommandMatch",
    "DidYouMean",
    "SearchResult",
    "CommandResult",
    "PaletteOutcome",
    "ConfirmationRequired",
    "ExecutionVeto",
    "ArgumentError",
    "ArgumentParseResult",
    "COMMAND_CONTEXT_NAMES",
]

COMMAND_CONTEXT_NAMES = frozenset({"context", "ctx", "palette_context"})


def _as_tuple_str(values: Sequence[str] | str | None) -> tuple[str, ...]:
    if values is None:
        return ()
    if isinstance(values, str):
        values = (values,)
    out: list[str] = []
    seen: set[str] = set()
    for raw in values:
        item = str(raw).strip()
        if item and item not in seen:
            seen.add(item)
            out.append(item)
    return tuple(out)


@dataclass(frozen=True)
class ParamSpec:
    """Declarative description of one command parameter.

    ``kind`` is one of:

    * ``"positional"`` - consumed in declaration order;
    * ``"option"`` - ``--name VALUE`` or ``--name=VALUE``;
    * ``"flag"`` - boolean switch, ``--name``.

    ``value_type`` controls coercion for supplied values and may be ``str``,
    ``int``, ``float``, ``bool`` or ``"str"``/``"int"``/``"float"``/``"bool"``.
    """

    name: str
    description: str = ""
    kind: str = "positional"
    required: bool = False
    default: Any = None
    choices: tuple[str, ...] = ()
    value_type: str = "str"
    value_name: str | None = None

    def __post_init__(self) -> None:
        name = str(self.name).strip().lstrip("-")
        if not name:
            raise ValueError("ParamSpec.name must not be empty")
        object.__setattr__(self, "name", name)
        kind = str(self.kind or "positional").lower()
        if kind not in {"positional", "option", "flag"}:
            raise ValueError(f"invalid ParamSpec kind: {self.kind!r}")
        object.__setattr__(self, "kind", kind)
        object.__setattr__(self, "choices", _as_tuple_str(self.choices))
        if kind == "flag":
            object.__setattr__(self, "value_type", "bool")
            if self.default is None:
                object.__setattr__(self, "default", False)
            if self.required:
                # Boolean flags are opt-in; "required" is a no-op for flags.
                object.__setattr__(self, "required", False)

    @property
    def display_name(self) -> str:
        if self.kind == "positional":
            label = self.value_name or self.name
            return f"<{label}>" if self.required else f"[{label}]"
        prefix = f"--{self.name}"
        if self.kind == "flag":
            return f"[{prefix}]" if not self.required else prefix
        label = self.value_name or self.name.upper()
        return f"[{prefix} {label}]" if not self.required else f"{prefix} {label}"

    def usage(self) -> str:
        return self.display_name

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "kind": self.kind,
            "required": self.required,
            "default": self.default,
            "choices": list(self.choices),
            "value_type": self.value_type,
            "value_name": self.value_name,
        }


@dataclass(frozen=True)
class Command:
    """A registerable palette command."""

    name: str
    title: str = ""
    description: str = ""
    category: str = "General"
    tags: tuple[str, ...] = ()
    aliases: tuple[str, ...] = ()
    keybinding: str | None = None
    usage: str | None = None
    examples: tuple[str, ...] = ()
    params: tuple[ParamSpec, ...] = ()
    handler: Callable[..., Any] | None = None
    preview: Any = None
    source: str = "core"
    plugin: str | None = None
    enabled: bool = True
    hidden: bool = False
    dangerous: bool = False
    requires_confirmation: bool = False
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        name = str(self.name).strip()
        if not name:
            raise ValueError("Command.name must not be empty")
        if any(ch.isspace() for ch in name):
            raise ValueError(f"Command.name must not contain whitespace: {name!r}")
        object.__setattr__(self, "name", name)
        title = str(self.title).strip() if self.title else name.replace(".", " ").replace("_", " ").title()
        object.__setattr__(self, "title", title or name)
        object.__setattr__(self, "description", str(self.description or "").strip())
        category = str(self.category or "General").strip() or "General"
        object.__setattr__(self, "category", category)
        object.__setattr__(self, "tags", tuple(t.lower() for t in _as_tuple_str(self.tags)))
        object.__setattr__(self, "aliases", _as_tuple_str(self.aliases))
        object.__setattr__(self, "examples", _as_tuple_str(self.examples))
        params = tuple(p if isinstance(p, ParamSpec) else ParamSpec(**p) for p in self.params)
        names = [p.name for p in params]
        if len(names) != len(set(names)):
            raise ValueError(f"duplicate parameter names on command {name!r}")
        object.__setattr__(self, "params", params)
        if self.usage is not None:
            object.__setattr__(self, "usage", str(self.usage).strip() or None)
        if self.keybinding is not None:
            object.__setattr__(self, "keybinding", str(self.keybinding).strip() or None)
        if self.source is None:
            object.__setattr__(self, "source", self.plugin or "core")
        if self.plugin is not None:
            object.__setattr__(self, "plugin", str(self.plugin))
            if self.source == "core":
                object.__setattr__(self, "source", self.plugin)
        object.__setattr__(self, "metadata", dict(self.metadata or {}))

    @property
    def canonical_name(self) -> str:
        return self.name

    @property
    def confirmation_required(self) -> bool:
        return bool(self.dangerous or self.requires_confirmation)

    def display_usage(self) -> str:
        if self.usage:
            return self.usage
        parts = [self.name]
        for spec in self.params:
            parts.append(spec.usage())
        return " ".join(parts)

    def with_updates(self, **changes: Any) -> "Command":
        return replace(self, **changes)

    def to_dict(self, *, include_handler: bool = False) -> dict[str, Any]:
        data: dict[str, Any] = {
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "category": self.category,
            "tags": list(self.tags),
            "aliases": list(self.aliases),
            "keybinding": self.keybinding,
            "usage": self.usage,
            "examples": list(self.examples),
            "params": [p.to_dict() for p in self.params],
            "preview": self.preview if isinstance(self.preview, str) else None,
            "source": self.source,
            "plugin": self.plugin,
            "enabled": self.enabled,
            "hidden": self.hidden,
            "dangerous": self.dangerous,
            "requires_confirmation": self.requires_confirmation,
            "metadata": dict(self.metadata),
        }
        if include_handler:
            data["handler"] = self.handler
        return data


@dataclass(frozen=True)
class PreviewContent:
    """Structured content rendered in the palette preview pane."""

    title: str = ""
    subtitle: str = ""
    body: str = ""
    metadata: tuple[tuple[str, str], ...] = ()
    tags: tuple[str, ...] = ()
    actions: tuple[str, ...] = ()
    danger: bool = False
    source: str = ""
    renderable: Any = None
    loading: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "metadata", tuple((str(k), str(v)) for k, v in self.metadata))
        object.__setattr__(self, "tags", _as_tuple_str(self.tags))
        object.__setattr__(self, "actions", _as_tuple_str(self.actions))

    def metadata_dict(self) -> dict[str, str]:
        return dict(self.metadata)


@dataclass(frozen=True)
class CommandContext:
    """Caller supplied execution context.

    ``extras`` holds arbitrary application state (selection, cwd, model path,
    callbacks, ...). ``get`` checks extras, then environment variables, then
    attributes on this object.
    """

    query: str = ""
    cwd: str = ""
    user: str = ""
    env: Mapping[str, str] = field(default_factory=dict)
    extras: Mapping[str, Any] = field(default_factory=dict)
    arguments: tuple[str, ...] = ()
    reduced_motion: bool | None = None
    theme: str | None = None

    def get(self, key: str, default: Any = None) -> Any:
        if key in self.extras:
            return self.extras[key]
        if key in self.env:
            return self.env[key]
        if hasattr(self, key):
            return getattr(self, key)
        return default

    def with_arguments(self, arguments: Sequence[str]) -> "CommandContext":
        return replace(self, arguments=tuple(str(a) for a in arguments))


@dataclass(frozen=True)
class Highlight:
    start: int
    end: int
    field: str = "name"

    def clamped(self, length: int) -> "Highlight | None":
        start = max(0, min(int(self.start), length))
        end = max(start, min(int(self.end), length))
        if end <= start:
            return None
        return Highlight(start, end, self.field)


@dataclass(frozen=True)
class CommandMatch:
    command: Command
    score: float
    highlights: tuple[Highlight, ...] = ()
    query: str = ""
    matched_fields: tuple[str, ...] = ()
    typo_distance: int | None = None
    frecency: float = 0.0
    reason: str = ""

    @property
    def name(self) -> str:
        return self.command.name

    def highlights_for(self, field: str) -> tuple[Highlight, ...]:
        return tuple(h for h in self.highlights if h.field == field)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.command.name,
            "title": self.command.title,
            "category": self.command.category,
            "tags": list(self.command.tags),
            "score": round(self.score, 3),
            "highlights": [
                {"start": h.start, "end": h.end, "field": h.field} for h in self.highlights
            ],
            "matched_fields": list(self.matched_fields),
            "typo_distance": self.typo_distance,
            "frecency": round(self.frecency, 4),
        }


@dataclass(frozen=True)
class DidYouMean:
    command: Command
    query_token: str = ""
    matched_word: str = ""
    distance: int = 0
    score: float = 0.0
    label: str = ""

    @property
    def name(self) -> str:
        return self.command.name

    def __post_init__(self) -> None:
        if not self.label:
            object.__setattr__(self, "label", self.command.name)


@dataclass(frozen=True)
class SearchResult:
    query: str = ""
    matches: tuple[CommandMatch, ...] = ()
    suggestions: tuple[DidYouMean, ...] = ()
    total_commands: int = 0
    filtered_out: int = 0
    category_filter: str | None = None
    used_typo: bool = False

    def __len__(self) -> int:
        return len(self.matches)

    def __iter__(self):
        return iter(self.matches)

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(m.command.name for m in self.matches)


@dataclass(frozen=True)
class ArgumentParseResult:
    positional: tuple[Any, ...] = ()
    options: Mapping[str, Any] = field(default_factory=dict)
    raw: str = ""
    tokens: tuple[str, ...] = ()

    def as_mapping(self) -> dict[str, Any]:
        return dict(self.options)

    def values_for(self, command: Command) -> dict[str, Any]:
        values: dict[str, Any] = {}
        pos_iter = iter(self.positional)
        for spec in command.params:
            if spec.kind == "positional":
                try:
                    values[spec.name] = next(pos_iter)
                except StopIteration:
                    if spec.required:
                        break
                    values[spec.name] = spec.default
            elif spec.kind == "flag":
                values[spec.name] = bool(self.options.get(spec.name, spec.default))
            else:
                if spec.name in self.options:
                    values[spec.name] = self.options[spec.name]
                elif not spec.required:
                    values[spec.name] = spec.default
        # Variadic/undeclared positional arguments remain available by index.
        leftover = list(pos_iter)
        if leftover:
            values.setdefault("_extra", tuple(leftover))
        return values


@dataclass(frozen=True)
class CommandResult:
    command_name: str
    ok: bool = True
    value: Any = None
    error: str | None = None
    error_type: str | None = None
    cancelled: bool = False
    duration_ms: float = 0.0
    phase: str = "execute"
    arguments: tuple[Any, ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=dict)

    @property
    def error_kind(self) -> str | None:
        if not self.error:
            return None
        return self.error_type or "error"

    def to_dict(self) -> dict[str, Any]:
        return {
            "command": self.command_name,
            "ok": self.ok,
            "value": self.value,
            "error": self.error,
            "error_type": self.error_type,
            "cancelled": self.cancelled,
            "duration_ms": round(self.duration_ms, 3),
            "phase": self.phase,
        }


@dataclass(frozen=True)
class PaletteOutcome:
    command: Command | None
    arguments: tuple[str, ...] = ()
    raw_query: str = ""
    result: CommandResult | None = None
    executed: bool = False


class ArgumentError(ValueError):
    """Raised when palette command arguments are invalid."""

    def __init__(self, message: str, *, command: str | None = None) -> None:
        super().__init__(message)
        self.command = command


class ConfirmationRequired(RuntimeError):
    """Raised when a command needs confirmation but no confirmer was given."""


class ExecutionVeto(RuntimeError):
    """Raised by a before-execute hook to abort command execution."""
