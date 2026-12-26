"""Completion specification model for the QWAN CLI.

This module is deliberately dependency-free (Python standard library only) so
that completion specs can be built both by the command registry and by
lightweight stand-alone tests.  The model is also JSON-serialisable, which is
what the registry cache uses to detect changes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Sequence


def _as_tuple(values: Any) -> tuple[str, ...]:
    if values is None:
        return ()
    if isinstance(values, str):
        return (values,)
    return tuple(str(v) for v in values if v is not None and str(v) != "")


@dataclass(frozen=True)
class CompletionCandidate:
    """A single suggested completion value.

    ``value`` is the raw (unquoted) replacement for the current shell word.
    Shell generators and the quoting helpers are responsible for escaping.
    """

    value: str
    description: str = ""
    kind: str = "value"
    display: str = ""
    nospace: bool = False
    priority: int = 0

    def __post_init__(self) -> None:
        object.__setattr__(self, "value", str(self.value))
        object.__setattr__(self, "description", str(self.description or ""))
        object.__setattr__(self, "kind", str(self.kind or "value"))
        if not self.display:
            object.__setattr__(self, "display", self.value)
        else:
            object.__setattr__(self, "display", str(self.display))

    @property
    def sort_key(self) -> tuple[int, str, str]:
        return (self.priority, self.value.casefold(), self.value)

    def to_dict(self) -> dict[str, Any]:
        return {
            "value": self.value,
            "description": self.description,
            "kind": self.kind,
            "display": self.display,
            "nospace": self.nospace,
            "priority": self.priority,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "CompletionCandidate":
        return cls(
            value=str(data.get("value", "")),
            description=str(data.get("description", "")),
            kind=str(data.get("kind", "value")),
            display=str(data.get("display", "")),
            nospace=bool(data.get("nospace", False)),
            priority=int(data.get("priority", 0)),
        )

    @classmethod
    def coerce(cls, item: Any, *, kind: str = "value") -> "CompletionCandidate":
        if isinstance(item, cls):
            return item
        if isinstance(item, str):
            return cls(item, kind=kind)
        if isinstance(item, tuple):
            if len(item) == 1:
                return cls(str(item[0]), kind=kind)
            if len(item) == 2:
                return cls(str(item[0]), description=str(item[1]), kind=kind)
            if len(item) >= 3:
                return cls(
                    str(item[0]),
                    description=str(item[1]),
                    kind=str(item[2] or kind),
                )
        if isinstance(item, Mapping):
            return cls.from_dict(item)
        value = getattr(item, "value", None)
        if value is not None:
            return cls(
                value=str(value),
                description=str(getattr(item, "description", "") or ""),
                kind=str(getattr(item, "kind", kind) or kind),
                display=str(getattr(item, "display", "") or ""),
                nospace=bool(getattr(item, "nospace", False)),
                priority=int(getattr(item, "priority", 0) or 0),
            )
        return cls(str(item), kind=kind)


def coerce_candidates(
    items: Iterable[Any], *, kind: str = "value"
) -> list[CompletionCandidate]:
    result: list[CompletionCandidate] = []
    for item in items:
        if item is None:
            continue
        result.append(CompletionCandidate.coerce(item, kind=kind))
    return result


@dataclass
class OptionSpec:
    """Description of a CLI flag or option."""

    name: str
    description: str = ""
    aliases: tuple[str, ...] = ()
    takes_value: bool = False
    value_kind: str = ""
    value_name: str = ""
    choices: tuple[str, ...] = ()
    repeatable: bool = False
    hidden: bool = False
    provider: Any = None
    kind: str = "option"

    def __post_init__(self) -> None:
        self.name = str(self.name)
        if not self.name:
            raise ValueError("option name must not be empty")
        self.description = str(self.description or "")
        self.aliases = _as_tuple(self.aliases)
        self.value_kind = str(self.value_kind or "")
        self.value_name = str(self.value_name or "")
        self.choices = _as_tuple(self.choices)
        if self.choices or self.value_kind or self.value_name or self.provider is not None:
            self.takes_value = True

    @property
    def names(self) -> tuple[str, ...]:
        seen: list[str] = []
        for name in (self.name, *self.aliases):
            if name not in seen:
                seen.append(name)
        return tuple(seen)

    @property
    def long_names(self) -> tuple[str, ...]:
        return tuple(name for name in self.names if name.startswith("--"))

    @property
    def short_names(self) -> tuple[str, ...]:
        return tuple(name for name in self.names if name.startswith("-") and not name.startswith("--"))

    def matches(self, token: str) -> bool:
        return token in self.names

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "aliases": list(self.aliases),
            "takes_value": self.takes_value,
            "value_kind": self.value_kind,
            "value_name": self.value_name,
            "choices": list(self.choices),
            "repeatable": self.repeatable,
            "hidden": self.hidden,
            "kind": self.kind,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "OptionSpec":
        return cls(
            name=str(data["name"]),
            description=str(data.get("description", "")),
            aliases=_as_tuple(data.get("aliases", ())),
            takes_value=bool(data.get("takes_value", False)),
            value_kind=str(data.get("value_kind", "")),
            value_name=str(data.get("value_name", "")),
            choices=_as_tuple(data.get("choices", ())),
            repeatable=bool(data.get("repeatable", False)),
            hidden=bool(data.get("hidden", False)),
            kind=str(data.get("kind", "option")),
        )


@dataclass
class ArgumentSpec:
    """Description of a positional command argument."""

    name: str
    description: str = ""
    kind: str = "value"
    value_name: str = ""
    choices: tuple[str, ...] = ()
    required: bool = False
    repeatable: bool = False
    hidden: bool = False
    provider: Any = None

    def __post_init__(self) -> None:
        self.name = str(self.name)
        if not self.name:
            raise ValueError("argument name must not be empty")
        self.description = str(self.description or "")
        self.kind = str(self.kind or "value")
        self.value_name = str(self.value_name or "")
        self.choices = _as_tuple(self.choices)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "kind": self.kind,
            "value_name": self.value_name,
            "choices": list(self.choices),
            "required": self.required,
            "repeatable": self.repeatable,
            "hidden": self.hidden,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "ArgumentSpec":
        return cls(
            name=str(data["name"]),
            description=str(data.get("description", "")),
            kind=str(data.get("kind", "value")),
            value_name=str(data.get("value_name", "")),
            choices=_as_tuple(data.get("choices", ())),
            required=bool(data.get("required", False)),
            repeatable=bool(data.get("repeatable", False)),
            hidden=bool(data.get("hidden", False)),
        )


@dataclass
class CommandSpec:
    """A command or subcommand in the completion tree."""

    name: str
    description: str = ""
    aliases: tuple[str, ...] = ()
    options: list[OptionSpec] = field(default_factory=list)
    arguments: list[ArgumentSpec] = field(default_factory=list)
    subcommands: dict[str, "CommandSpec"] = field(default_factory=dict)
    hidden: bool = False

    def __post_init__(self) -> None:
        self.name = str(self.name)
        if not self.name:
            raise ValueError("command name must not be empty")
        self.description = str(self.description or "")
        self.aliases = _as_tuple(self.aliases)
        if not isinstance(self.options, list):
            self.options = list(self.options)
        if not isinstance(self.arguments, list):
            self.arguments = list(self.arguments)
        if not isinstance(self.subcommands, dict):
            self.subcommands = {child.name: child for child in self.subcommands}

    def add_option(self, option: OptionSpec) -> OptionSpec:
        self.options.append(option)
        return option

    def add_argument(self, argument: ArgumentSpec) -> ArgumentSpec:
        self.arguments.append(argument)
        return argument

    def add_subcommand(self, command: "CommandSpec") -> "CommandSpec":
        self.subcommands[command.name] = command
        return command

    def find_subcommand(self, token: str) -> "CommandSpec | None":
        if token in self.subcommands:
            return self.subcommands[token]
        for child in self.subcommands.values():
            if token in child.aliases:
                return child
        return None

    def get_option(self, token: str) -> OptionSpec | None:
        for option in self.options:
            if option.matches(token):
                return option
        return None

    def iter_options(self, *, include_hidden: bool = False) -> Iterable[OptionSpec]:
        for option in self.options:
            if include_hidden or not option.hidden:
                yield option

    @property
    def has_subcommands(self) -> bool:
        return bool(self.subcommands)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "aliases": list(self.aliases),
            "options": [o.to_dict() for o in self.options],
            "arguments": [a.to_dict() for a in self.arguments],
            "subcommands": {
                name: child.to_dict() for name, child in self.subcommands.items()
            },
            "hidden": self.hidden,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "CommandSpec":
        command = cls(
            name=str(data["name"]),
            description=str(data.get("description", "")),
            aliases=_as_tuple(data.get("aliases", ())),
            options=[OptionSpec.from_dict(item) for item in data.get("options", ())],
            arguments=[
                ArgumentSpec.from_dict(item) for item in data.get("arguments", ())
            ],
            subcommands={
                name: cls.from_dict(value)
                for name, value in (data.get("subcommands") or {}).items()
            },
            hidden=bool(data.get("hidden", False)),
        )
        return command


@dataclass
class CompletionSpec:
    """Root completion specification for a CLI program."""

    prog: str = "qwan"
    description: str = ""
    version: str = ""
    commands: dict[str, CommandSpec] = field(default_factory=dict)
    global_options: list[OptionSpec] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.prog = str(self.prog or "qwan")
        self.description = str(self.description or "")
        self.version = str(self.version or "")
        if not isinstance(self.commands, dict):
            self.commands = {command.name: command for command in self.commands}
        if not isinstance(self.global_options, list):
            self.global_options = list(self.global_options)

    def add_command(self, command: CommandSpec) -> CommandSpec:
        self.commands[command.name] = command
        return command

    def add_global_option(self, option: OptionSpec) -> OptionSpec:
        self.global_options.append(option)
        return option

    def find_command(self, token: str) -> CommandSpec | None:
        if token in self.commands:
            return self.commands[token]
        for command in self.commands.values():
            if token in command.aliases:
                return command
        return None

    def resolve_path(self, path: Sequence[str]) -> tuple[CommandSpec | None, list[int]]:
        """Resolve command path tokens.

        Returns ``(command, consumed)`` where ``consumed`` contains the token
        indices successfully matched.  Unknown paths return the deepest known
        command plus matched indices.
        """
        current: CommandSpec | None = None
        consumed: list[int] = []
        for index, token in enumerate(path):
            child = self.find_command(token) if current is None else current.find_subcommand(token)
            if child is None:
                if current is not None:
                    return current, consumed
                return None, consumed
            current = child
            consumed.append(index)
        return current, consumed

    def get_command(self, path: Sequence[str]) -> CommandSpec | None:
        current: CommandSpec | None = None
        for token in path:
            child = self.find_command(token) if current is None else current.find_subcommand(token)
            if child is None:
                return None
            current = child
        return current

    def get_global_option(self, token: str) -> OptionSpec | None:
        for option in self.global_options:
            if option.matches(token):
                return option
        return None

    def iter_commands(self, *, include_hidden: bool = False) -> Iterable[CommandSpec]:
        for command in self.commands.values():
            if include_hidden or not command.hidden:
                yield command

    def to_dict(self) -> dict[str, Any]:
        return {
            "prog": self.prog,
            "description": self.description,
            "version": self.version,
            "commands": {
                name: command.to_dict() for name, command in self.commands.items()
            },
            "global_options": [option.to_dict() for option in self.global_options],
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "CompletionSpec":
        return cls(
            prog=str(data.get("prog", "qwan")),
            description=str(data.get("description", "")),
            version=str(data.get("version", "")),
            commands={
                name: CommandSpec.from_dict(value)
                for name, value in (data.get("commands") or {}).items()
            },
            global_options=[
                OptionSpec.from_dict(item)
                for item in (data.get("global_options") or ())
            ],
        )


@dataclass(frozen=True)
class CompletionContext:
    """Parsed state of a partially typed command line.

    ``words`` are command-line words *after* the program name, including the
    word currently being completed.  ``current`` is that current word (possibly
    ``""`` when the cursor follows whitespace).
    """

    words: tuple[str, ...]
    current: str
    cwd: str
    command_path: tuple[str, ...] = ()
    positional_index: int = 0
    pending_option: OptionSpec | None = None
    expecting_value: bool = False
    end_of_options: bool = False

    @property
    def before(self) -> tuple[str, ...]:
        return self.words[:-1]

    @property
    def previous(self) -> str:
        return self.before[-1] if self.before else ""


@dataclass(frozen=True)
class CompletionRequest:
    """Request passed to dynamic completion providers."""

    context: CompletionContext
    kind: str = "value"
    prefix: str = ""
    command_path: tuple[str, ...] = ()
    command: CommandSpec | None = None
    option: OptionSpec | None = None
    argument: ArgumentSpec | None = None
    spec: CompletionSpec | None = None
    shell: str = ""

    @property
    def cwd(self) -> str:
        return self.context.cwd

    @property
    def words(self) -> tuple[str, ...]:
        return self.context.words

    @property
    def previous(self) -> str:
        return self.context.previous


@dataclass
class CompletionResult:
    """Result of completing a command line."""

    candidates: list[CompletionCandidate]
    context: CompletionContext
    replace_from: int = 0

    def values(self) -> list[str]:
        return [candidate.value for candidate in self.candidates]

    def lines(self, *, include_empty: bool = False) -> list[str]:
        lines: list[str] = []
        for candidate in self.candidates:
            if not include_empty and candidate.value == "":
                continue
            lines.append(
                "\t".join(
                    (
                        candidate.value,
                        candidate.description.replace("\t", " ").replace("\r", " ").replace("\n", " "),
                        candidate.kind,
                    )
                )
            )
        return lines
