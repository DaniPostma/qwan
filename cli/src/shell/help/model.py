"""Command and topic help model for the QWAN CLI.

The model is dependency-free (standard library only) and immutable.  It is the
single source of truth consumed by the Rich renderer, the Markdown/HTML/roff
exporters, the registry and plugin help registration.

Sections represented by a :class:`CommandSpec`:

* description and summary;
* computed or explicit usage;
* positional arguments (type, required, default, choices);
* flags/options (names, type, default, environment variable, choices);
* examples;
* related commands;
* tips;
* see-also references;
* optional extra sections for plugin/domain-specific prose.

A :class:`TopicSpec` is the prose counterpart (``qwan help <topic>``); it has
the same examples/tips/see-also fields plus a lightweight body.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Optional, Union

__all__ = [
    "HelpError",
    "Example",
    "FlagSpec",
    "PositionalSpec",
    "HelpSection",
    "CommandSpec",
    "TopicSpec",
    "flag",
    "argument",
    "example",
    "format_default",
    "normalize_command_name",
    "normalize_command_key",
]

_FLAG_NAME_RE = re.compile(r"^--?[A-Za-z0-9][A-Za-z0-9_-]*$")
_ENV_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_COMMAND_SEGMENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
_TOPIC_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
_POSITIONAL_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]*$")

_VALUE_TYPE_ALIASES = {
    "boolean": "bool",
    "flag": "bool",
    "switch": "bool",
    "string": "str",
    "text": "str",
    "integer": "int",
    "number": "float",
    "double": "float",
    "filename": "path",
    "file": "path",
    "directory": "path",
    "dir": "path",
    "enum": "choice",
    "count": "int",
}

_METAVAR_BY_TYPE = {
    "str": "TEXT",
    "int": "INT",
    "float": "NUMBER",
    "path": "PATH",
    "duration": "DURATION",
    "choice": "VALUE",
    "model": "MODEL",
    "format": "FORMAT",
    "level": "LEVEL",
    "theme": "THEME",
    "shell": "SHELL",
    "dtype": "DTYPE",
    "device": "DEVICE",
    "url": "URL",
    "list": "LIST",
    "json": "JSON",
}

_BOOL_TYPES = frozenset({"bool", "flag", "switch"})


class HelpError(ValueError):
    """Raised for invalid help metadata or registry conflicts."""


def _clean_str(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _dedupe(values: Iterable[str]) -> tuple[str, ...]:
    seen: set[str] = set()
    out: list[str] = []
    for raw in values:
        item = _clean_str(raw)
        if item and item not in seen:
            seen.add(item)
            out.append(item)
    return tuple(out)


def _as_tuple_str(values: Any) -> tuple[str, ...]:
    if values is None:
        return ()
    if isinstance(values, str):
        values = (values,)
    if isinstance(values, Mapping):
        raise HelpError("expected a list of strings, not a mapping")
    try:
        items = list(values)
    except TypeError as exc:
        raise HelpError(f"expected a list of strings, got {type(values).__name__}") from exc
    return tuple(_clean_str(item) for item in items if _clean_str(item))


def _as_sequence(value: Any, label: str) -> tuple[Any, ...]:
    """Normalize a single item, mapping, or iterable into a tuple."""
    if value is None:
        return ()
    if isinstance(value, (str, bytes, Mapping)):
        return (value,)
    try:
        return tuple(value)
    except TypeError as exc:
        raise HelpError(f"{label} must be a sequence") from exc


def normalize_command_name(name: Any) -> str:
    """Collapse whitespace and strip an optional leading ``qwan`` token."""
    text = re.sub(r"\s+", " ", _clean_str(name))
    if text.lower().startswith("qwan "):
        text = text[5:].strip()
    if not text:
        raise HelpError("command name must not be empty")
    return text


def normalize_command_key(name: Any) -> str:
    """Case-insensitive lookup key for command names and aliases."""
    return normalize_command_name(name).casefold()


def _normalize_optional_dashes(name: Any) -> str:
    text = _clean_str(name)
    if not text:
        raise HelpError("flag name must not be empty")
    if not text.startswith("-"):
        text = f"-{text}" if len(text) == 1 else f"--{text}"
    return text


def format_default(value: Any) -> str:
    """Render a default value for tables (unset values use an em dash)."""
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return value if value != "" else '""'
    if isinstance(value, (list, tuple, set, frozenset)):
        parts = [format_default(item) for item in value]
        parts = [part for part in parts if part != "—"]
        return ", ".join(parts) if parts else "—"
    return str(value)


@dataclass(frozen=True)
class Example:
    """One runnable command example with an optional explanation."""

    command: str
    description: str = ""

    def __post_init__(self) -> None:
        command = _clean_str(self.command)
        if command.startswith("$ "):
            command = command[2:].strip()
        if not command:
            raise HelpError("example command must not be empty")
        object.__setattr__(self, "command", command)
        object.__setattr__(self, "description", _clean_str(self.description))

    @property
    def shell_line(self) -> str:
        return f"$ {self.command}"

    def to_dict(self) -> dict[str, str]:
        return {"command": self.command, "description": self.description}

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> "Example":
        command = data.get("command", data.get("cmd", data.get("line", "")))
        description = data.get("description", data.get("comment", data.get("note", "")))
        return cls(command=str(command or ""), description=str(description or ""))


def _coerce_example(item: Any) -> Example:
    if isinstance(item, Example):
        return item
    if isinstance(item, str):
        return Example(command=item)
    if isinstance(item, Mapping):
        return Example.from_mapping(item)
    if isinstance(item, (tuple, list)):
        if len(item) == 1:
            return Example(command=str(item[0]))
        if len(item) >= 2:
            return Example(command=str(item[0]), description=str(item[1] or ""))
    raise HelpError(f"cannot interpret example {item!r}")


def _coerce_examples(value: Any) -> tuple[Example, ...]:
    """Coerce one example, a string, or an iterable of examples."""
    return tuple(
        _coerce_example(item)
        for item in _as_sequence(value, "examples")
    )


def example(command: str, description: str = "") -> Example:
    """Convenience constructor for :class:`Example`."""
    return Example(command=command, description=description)


@dataclass(frozen=True)
class FlagSpec:
    """Description of one CLI option/flag.

    ``names`` holds all spellings (for example ``("-o", "--out", "--output")``).
    ``value_type`` is a short type label such as ``"str"``, ``"int"``,
    ``"path"``, ``"bool"`` or ``"choice"``.  Boolean flags take no value.
    """

    names: tuple[str, ...] = ()
    description: str = ""
    value_type: str = ""
    value_name: Optional[str] = None
    default: Any = None
    env: Optional[str] = None
    choices: tuple[str, ...] = ()
    required: bool = False
    repeatable: bool = False
    hidden: bool = False
    takes_value: Optional[bool] = None
    group: str = "Options"
    deprecated: Optional[str] = None

    def __post_init__(self) -> None:
        raw_names = self.names
        if isinstance(raw_names, str):
            raw_names = (raw_names,)
        if raw_names is None:
            raw_names = ()
        try:
            name_list = list(raw_names)
        except TypeError as exc:
            raise HelpError("FlagSpec.names must be a string or sequence of strings") from exc
        normalized: list[str] = []
        for raw in name_list:
            candidate = _normalize_optional_dashes(raw)
            if not _FLAG_NAME_RE.match(candidate):
                raise HelpError(f"invalid flag name: {raw!r}")
            if candidate not in normalized:
                normalized.append(candidate)
        if not normalized:
            raise HelpError("FlagSpec requires at least one flag name")
        object.__setattr__(self, "names", tuple(normalized))
        object.__setattr__(self, "description", _clean_str(self.description))

        raw_type = _clean_str(self.value_type).lower()
        raw_type = _VALUE_TYPE_ALIASES.get(raw_type, raw_type)
        value_name = _clean_str(self.value_name) or None
        choices = _dedupe(_as_tuple_str(self.choices))

        takes_value = self.takes_value
        if takes_value is None:
            if raw_type in _BOOL_TYPES:
                takes_value = False
            elif raw_type:
                takes_value = True
            elif value_name or choices:
                takes_value = True
            elif isinstance(self.default, bool):
                takes_value = False
            elif self.default is not None:
                takes_value = True
            else:
                takes_value = False
        takes_value = bool(takes_value)
        if not raw_type:
            raw_type = "str" if takes_value else "bool"
        if not takes_value:
            if raw_type not in _BOOL_TYPES:
                if value_name or choices:
                    raise HelpError(
                        f"flag {normalized[0]} is marked as not taking a value "
                        f"but declares a value name or choices"
                    )
                raw_type = "bool"
            if choices:
                raise HelpError(
                    f"boolean flag {normalized[0]} cannot declare choices"
                )
        elif raw_type in _BOOL_TYPES:
            raise HelpError(
                f"flag {normalized[0]} has boolean type but takes_value=True"
            )
        if choices and raw_type != "choice":
            raw_type = "choice"
        object.__setattr__(self, "value_type", raw_type)
        object.__setattr__(self, "choices", choices)
        object.__setattr__(self, "value_name", value_name)
        object.__setattr__(self, "takes_value", takes_value)

        env = _clean_str(self.env) or None
        if env is not None and not _ENV_NAME_RE.match(env):
            raise HelpError(f"invalid environment variable name: {env!r}")
        object.__setattr__(self, "env", env)
        object.__setattr__(self, "group", _clean_str(self.group) or "Options")
        deprecated = _clean_str(self.deprecated) or None
        object.__setattr__(self, "deprecated", deprecated)

    @property
    def primary_name(self) -> str:
        """Prefer the first long option, otherwise the first spelling."""
        for name in self.names:
            if name.startswith("--"):
                return name
        return self.names[0]

    @property
    def metavar(self) -> str:
        if not self.takes_value:
            return ""
        if self.value_name:
            return self.value_name
        if self.value_type == "choice" and len(self.choices) == 1:
            return self.choices[0]
        return _METAVAR_BY_TYPE.get(self.value_type, self.value_type.upper())

    @property
    def display_name(self) -> str:
        names = ", ".join(self.names)
        return f"{names} {self.metavar}".strip() if self.takes_value else names

    @property
    def names_display(self) -> str:
        return ", ".join(self.names)

    @property
    def type_label(self) -> str:
        return self.value_type

    @property
    def default_text(self) -> str:
        return format_default(self.default)

    @property
    def env_display(self) -> str:
        return f"${self.env}" if self.env else "—"

    @property
    def choices_text(self) -> str:
        return ", ".join(self.choices)

    @property
    def canonical_dest(self) -> str:
        return self.primary_name.lstrip("-").replace("-", "_")

    def usage_token(self) -> str:
        """Synopsis fragment for usage lines."""
        base = self.primary_name
        if self.takes_value:
            base = f"{base} {self.metavar}"
        if self.required:
            return base
        return f"[{base}]"

    def description_with_choices(self) -> str:
        desc = self.description
        extras: list[str] = []
        if self.choices:
            extras.append(f"Choices: {self.choices_text}.")
        if self.repeatable:
            extras.append("May be repeated.")
        if self.deprecated:
            extras.append(f"Deprecated: {self.deprecated}")
        if not extras:
            return desc
        suffix = " ".join(extras)
        return f"{desc} {suffix}".strip() if desc else suffix

    def to_dict(self) -> dict[str, Any]:
        return {
            "names": list(self.names),
            "description": self.description,
            "value_type": self.value_type,
            "value_name": self.value_name,
            "default": self.default,
            "env": self.env,
            "choices": list(self.choices),
            "required": self.required,
            "repeatable": self.repeatable,
            "hidden": self.hidden,
            "takes_value": self.takes_value,
            "group": self.group,
            "deprecated": self.deprecated,
        }

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> "FlagSpec":
        names_value = data.get("names")
        if names_value is None:
            single = data.get("name")
            aliases = data.get("aliases") or data.get("flags") or ()
            names_list: list[str] = []
            if single:
                names_list.append(str(single))
            names_list.extend(str(item) for item in _as_sequence(aliases, "aliases"))
            names_value = tuple(names_list)
        if isinstance(names_value, str):
            names_value = (names_value,)
        try:
            names_tuple = tuple(str(item) for item in names_value)
        except TypeError as exc:
            raise HelpError(
                "FlagSpec.names must be a string or sequence of strings"
            ) from exc
        return cls(
            names=names_tuple,
            description=str(
                data.get("description", data.get("help", data.get("summary", ""))) or ""
            ),
            value_type=str(
                data.get("value_type", data.get("type", data.get("kind", ""))) or ""
            ),
            value_name=(
                str(data["value_name"])
                if data.get("value_name") is not None
                else (str(data["metavar"]) if data.get("metavar") is not None else None)
            ),
            default=data.get("default"),
            env=(str(data["env"]) if data.get("env") is not None else None),
            choices=data.get("choices") or (),
            required=bool(data.get("required", False)),
            repeatable=bool(data.get("repeatable", False)),
            hidden=bool(data.get("hidden", False)),
            takes_value=data.get("takes_value"),
            group=str(data.get("group", "Options") or "Options"),
            deprecated=(
                str(data["deprecated"]) if data.get("deprecated") is not None else None
            ),
        )


def flag(*names: str, **kwargs: Any) -> FlagSpec:
    """Ergonomic :class:`FlagSpec` constructor: ``flag("-o", "--out", value_type="path")``."""
    return FlagSpec(names=tuple(names), **kwargs)


def _coerce_flag(item: Any) -> FlagSpec:
    if isinstance(item, FlagSpec):
        return item
    if isinstance(item, str):
        return FlagSpec(names=(item,))
    if isinstance(item, Mapping):
        return FlagSpec.from_mapping(item)
    # Duck-typed plugin objects exposing ``names``/``option_strings``.
    names = getattr(item, "names", None) or getattr(item, "option_strings", None)
    if names:
        data: dict[str, Any] = {
            "names": list(names),
            "description": getattr(item, "description", "")
            or getattr(item, "help", ""),
            "value_type": getattr(item, "value_type", "")
            or getattr(item, "type", ""),
            "value_name": getattr(item, "value_name", None)
            or getattr(item, "metavar", None),
            "default": getattr(item, "default", None),
            "env": getattr(item, "env", None),
            "choices": getattr(item, "choices", ()) or (),
            "required": getattr(item, "required", False),
            "repeatable": getattr(item, "repeatable", False),
            "hidden": getattr(item, "hidden", False),
            "takes_value": getattr(item, "takes_value", None),
        }
        return FlagSpec.from_mapping(data)
    raise HelpError(f"cannot interpret flag {item!r}")


@dataclass(frozen=True)
class PositionalSpec:
    """Description of one positional command argument."""

    name: str
    description: str = ""
    required: bool = True
    value_type: str = "str"
    value_name: Optional[str] = None
    default: Any = None
    choices: tuple[str, ...] = ()
    nargs: str = "1"
    repeatable: bool = False
    hidden: bool = False

    def __post_init__(self) -> None:
        name = _clean_str(self.name).strip("<>[]")
        name = re.sub(r"\s+", "_", name)
        if not name or not _POSITIONAL_NAME_RE.match(name):
            raise HelpError(f"invalid positional argument name: {self.name!r}")
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "description", _clean_str(self.description))
        raw_type = _clean_str(self.value_type).lower()
        raw_type = _VALUE_TYPE_ALIASES.get(raw_type, raw_type)
        object.__setattr__(self, "value_type", raw_type or "str")
        value_name = _clean_str(self.value_name) or None
        object.__setattr__(self, "value_name", value_name)
        choices = _dedupe(_as_tuple_str(self.choices))
        object.__setattr__(self, "choices", choices)
        nargs = _clean_str(self.nargs) or "1"
        if nargs not in {"1", "?", "*", "+"}:
            raise HelpError(f"invalid nargs {self.nargs!r}; use 1, ?, * or +")
        object.__setattr__(self, "nargs", nargs)
        required = bool(self.required)
        if nargs == "*" or nargs == "?":
            required = False
        elif nargs == "+":
            required = True
        object.__setattr__(self, "required", required)

    @property
    def metavar(self) -> str:
        if self.value_name:
            return self.value_name
        return self.name.upper().replace("-", "_")

    @property
    def display_name(self) -> str:
        return self.metavar

    @property
    def syntax(self) -> str:
        """Usage synopsis fragment such as ``<SPEC>`` or ``[PATH]...``."""
        ellipsis = self.nargs in {"*", "+"} or self.repeatable
        if self.required:
            token = f"<{self.metavar}>"
        else:
            token = f"[{self.metavar}]"
        return f"{token}..." if ellipsis else token

    @property
    def usage_token(self) -> str:
        return self.syntax

    @property
    def type_label(self) -> str:
        return self.value_type

    @property
    def default_text(self) -> str:
        return format_default(self.default)

    @property
    def choices_text(self) -> str:
        return ", ".join(self.choices)

    @property
    def required_label(self) -> str:
        return "yes" if self.required else "no"

    def description_with_choices(self) -> str:
        desc = self.description
        if not self.choices:
            return desc
        suffix = f"Choices: {self.choices_text}."
        return f"{desc} {suffix}".strip() if desc else suffix

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "required": self.required,
            "value_type": self.value_type,
            "value_name": self.value_name,
            "default": self.default,
            "choices": list(self.choices),
            "nargs": self.nargs,
            "repeatable": self.repeatable,
            "hidden": self.hidden,
        }

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> "PositionalSpec":
        return cls(
            name=str(data.get("name", "")),
            description=str(
                data.get("description", data.get("help", data.get("summary", ""))) or ""
            ),
            required=bool(data.get("required", True)),
            value_type=str(
                data.get("value_type", data.get("type", "str")) or "str"
            ),
            value_name=(
                str(data["value_name"])
                if data.get("value_name") is not None
                else (str(data["metavar"]) if data.get("metavar") is not None else None)
            ),
            default=data.get("default"),
            choices=data.get("choices") or (),
            nargs=str(data.get("nargs", "1") or "1"),
            repeatable=bool(data.get("repeatable", False)),
            hidden=bool(data.get("hidden", False)),
        )


def argument(*args: Any, **kwargs: Any) -> PositionalSpec:
    """Ergonomic :class:`PositionalSpec` constructor."""
    if args:
        kwargs.setdefault("name", args[0])
    return PositionalSpec(**kwargs)


def _coerce_positional(item: Any) -> PositionalSpec:
    if isinstance(item, PositionalSpec):
        return item
    if isinstance(item, str):
        return PositionalSpec(name=item)
    if isinstance(item, Mapping):
        return PositionalSpec.from_mapping(item)
    name = getattr(item, "name", None)
    if name:
        return PositionalSpec.from_mapping(
            {
                "name": name,
                "description": getattr(item, "description", "")
                or getattr(item, "help", ""),
                "required": getattr(item, "required", True),
                "value_type": getattr(item, "value_type", "str") or "str",
                "default": getattr(item, "default", None),
                "choices": getattr(item, "choices", ()) or (),
                "nargs": getattr(item, "nargs", "1") or "1",
                "repeatable": getattr(item, "repeatable", False),
                "hidden": getattr(item, "hidden", False),
            }
        )
    raise HelpError(f"cannot interpret positional argument {item!r}")


@dataclass(frozen=True)
class HelpSection:
    """An extra titled prose section (paragraphs plus optional bullets)."""

    key: str
    title: str
    body: str = ""
    items: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        key = _clean_str(self.key)
        title = _clean_str(self.title) or key
        if not key and title:
            key = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-") or "section"
        if not key:
            raise HelpError("HelpSection requires a key or title")
        object.__setattr__(self, "key", key)
        object.__setattr__(self, "title", title)
        object.__setattr__(self, "body", str(self.body or "").strip("\n"))
        object.__setattr__(self, "items", _dedupe(_as_tuple_str(self.items)))

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> "HelpSection":
        return cls(
            key=str(data.get("key", "")),
            title=str(data.get("title", "")),
            body=str(data.get("body", data.get("text", "")) or ""),
            items=data.get("items") or data.get("bullets") or (),
        )


def _coerce_section(item: Any) -> HelpSection:
    if isinstance(item, HelpSection):
        return item
    if isinstance(item, Mapping):
        return HelpSection.from_mapping(item)
    raise HelpError(f"cannot interpret help section {item!r}")


@dataclass(frozen=True)
class CommandSpec:
    """Complete help specification for one CLI command.

    ``name`` may contain spaces for grouped commands (for example
    ``"inspect tensors"``).  ``usage`` is an optional synopsis override after
    the program name; when omitted it is computed from flags and arguments.
    """

    name: str
    summary: str = ""
    description: str = ""
    usage: Optional[str] = None
    aliases: tuple[str, ...] = ()
    group: str = "Commands"
    arguments: tuple[PositionalSpec, ...] = ()
    flags: tuple[FlagSpec, ...] = ()
    examples: tuple[Example, ...] = ()
    related: tuple[str, ...] = ()
    tips: tuple[str, ...] = ()
    see_also: tuple[str, ...] = ()
    hidden: bool = False
    deprecated: Optional[str] = None
    plugin: Optional[str] = None
    extra_sections: tuple[HelpSection, ...] = ()
    order: int = 100

    def __post_init__(self) -> None:
        name = normalize_command_name(self.name)
        for segment in name.split(" "):
            if not _COMMAND_SEGMENT_RE.match(segment):
                raise HelpError(f"invalid command name segment: {segment!r}")
        object.__setattr__(self, "name", name)
        description = str(self.description or "").strip()
        summary = _clean_str(self.summary)
        if not summary:
            first = description.splitlines()[0].strip() if description else ""
            summary = first or f"Run the {name} command."
        object.__setattr__(self, "summary", summary)
        object.__setattr__(self, "description", description)
        usage = _clean_str(self.usage) or None
        if usage and usage.lower().startswith("qwan "):
            usage = usage[5:].strip()
        object.__setattr__(self, "usage", usage)

        aliases: list[str] = []
        for raw_alias in _as_tuple_str(self.aliases):
            try:
                alias = normalize_command_name(raw_alias)
            except HelpError:
                continue
            if alias.casefold() != name.casefold() and alias not in aliases:
                aliases.append(alias)
        object.__setattr__(self, "aliases", tuple(aliases))

        object.__setattr__(self, "group", _clean_str(self.group) or "Commands")

        arg_items = _as_sequence(self.arguments, "CommandSpec.arguments")
        args = tuple(_coerce_positional(item) for item in arg_items)
        arg_names: set[str] = set()
        for arg_spec in args:
            key = arg_spec.name.casefold()
            if key in arg_names:
                raise HelpError(f"duplicate positional argument in {name!r}: {arg_spec.name}")
            arg_names.add(key)
        object.__setattr__(self, "arguments", args)

        flag_items = _as_sequence(self.flags, "CommandSpec.flags")
        flags = tuple(_coerce_flag(item) for item in flag_items)
        seen_flag_names: set[str] = set()
        for flag_spec in flags:
            for flag_name in flag_spec.names:
                if flag_name in seen_flag_names:
                    raise HelpError(
                        f"duplicate flag {flag_name!r} in command {name!r}"
                    )
                seen_flag_names.add(flag_name)
        object.__setattr__(self, "flags", flags)

        object.__setattr__(self, "examples", _coerce_examples(self.examples))
        object.__setattr__(self, "related", _dedupe(_as_tuple_str(self.related)))
        object.__setattr__(self, "tips", _dedupe(_as_tuple_str(self.tips)))
        object.__setattr__(self, "see_also", _dedupe(_as_tuple_str(self.see_also)))
        deprecated = _clean_str(self.deprecated) or None
        object.__setattr__(self, "deprecated", deprecated)
        plugin = _clean_str(self.plugin) or None
        object.__setattr__(self, "plugin", plugin)
        object.__setattr__(
            self,
            "extra_sections",
            tuple(
                _coerce_section(item)
                for item in _as_sequence(
                    self.extra_sections, "CommandSpec.extra_sections"
                )
            ),
        )
        try:
            object.__setattr__(self, "order", int(self.order))
        except (TypeError, ValueError):
            object.__setattr__(self, "order", 100)

    @property
    def key(self) -> str:
        return self.name.casefold()

    @property
    def segments(self) -> tuple[str, ...]:
        return tuple(self.name.split(" "))

    @property
    def parent(self) -> Optional[str]:
        if " " not in self.name:
            return None
        return self.name.rsplit(" ", 1)[0]

    @property
    def display_name(self) -> str:
        return self.name

    @property
    def visible_flags(self) -> tuple[FlagSpec, ...]:
        return tuple(item for item in self.flags if not item.hidden)

    @property
    def visible_arguments(self) -> tuple[PositionalSpec, ...]:
        return tuple(item for item in self.arguments if not item.hidden)

    @property
    def is_plugin(self) -> bool:
        return bool(self.plugin)

    def usage_tokens(self, prog: str = "qwan") -> tuple[str, ...]:
        if self.usage:
            return tuple(self.usage.split(" "))
        tokens: list[str] = [prog, self.name]
        for flag_spec in self.visible_flags:
            if flag_spec.required:
                tokens.append(flag_spec.usage_token())
        for arg_spec in self.visible_arguments:
            tokens.append(arg_spec.usage_token)
        if any(not flag_spec.required for flag_spec in self.visible_flags):
            tokens.append("[OPTIONS]")
        return tuple(tokens)

    def usage_line(self, prog: str = "qwan") -> str:
        """Return the one-line synopsis for this command."""
        if self.usage:
            if self.usage.lower().startswith(f"{prog.lower()} "):
                return self.usage
            return f"{prog} {self.usage}"
        return " ".join(self.usage_tokens(prog))

    def related_summary_targets(self) -> tuple[str, ...]:
        return self.related

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "summary": self.summary,
            "description": self.description,
            "usage": self.usage,
            "aliases": list(self.aliases),
            "group": self.group,
            "arguments": [arg.to_dict() for arg in self.arguments],
            "flags": [flag.to_dict() for flag in self.flags],
            "examples": [ex.to_dict() for ex in self.examples],
            "related": list(self.related),
            "tips": list(self.tips),
            "see_also": list(self.see_also),
            "hidden": self.hidden,
            "deprecated": self.deprecated,
            "plugin": self.plugin,
            "extra_sections": [
                {
                    "key": sec.key,
                    "title": sec.title,
                    "body": sec.body,
                    "items": list(sec.items),
                }
                for sec in self.extra_sections
            ],
            "order": self.order,
        }

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> "CommandSpec":
        """Build a command specification from a plain mapping (plugins/config)."""
        return cls(
            name=str(data.get("name", "")),
            summary=str(data.get("summary", "") or ""),
            description=str(data.get("description", "") or ""),
            usage=(str(data["usage"]) if data.get("usage") is not None else None),
            aliases=_as_sequence(data.get("aliases"), "aliases"),
            group=str(data.get("group", "Commands") or "Commands"),
            arguments=_as_sequence(
                data.get("arguments") or data.get("args"), "arguments"
            ),
            flags=_as_sequence(data.get("flags") or data.get("options"), "flags"),
            examples=_as_sequence(data.get("examples"), "examples"),
            related=_as_sequence(data.get("related"), "related"),
            tips=_as_sequence(data.get("tips"), "tips"),
            see_also=_as_sequence(
                data.get("see_also") or data.get("see-also"), "see_also"
            ),
            hidden=bool(data.get("hidden", False)),
            deprecated=(
                str(data["deprecated"]) if data.get("deprecated") is not None else None
            ),
            plugin=(
                str(data["plugin"]) if data.get("plugin") is not None else None
            ),
            extra_sections=_as_sequence(
                data.get("extra_sections") or data.get("sections"),
                "extra_sections",
            ),
            order=int(data.get("order", 100) or 100),
        )


@dataclass(frozen=True)
class TopicSpec:
    """Prose help topic shown by ``qwan help <topic>``."""

    name: str
    title: str = ""
    summary: str = ""
    body: str = ""
    sections: tuple[HelpSection, ...] = ()
    aliases: tuple[str, ...] = ()
    related_commands: tuple[str, ...] = ()
    related_topics: tuple[str, ...] = ()
    examples: tuple[Example, ...] = ()
    tips: tuple[str, ...] = ()
    see_also: tuple[str, ...] = ()
    group: str = "Topics"
    hidden: bool = False
    plugin: Optional[str] = None
    order: int = 100

    def __post_init__(self) -> None:
        name = _clean_str(self.name).casefold()
        if not name or not _TOPIC_NAME_RE.match(name):
            raise HelpError(f"invalid topic name: {self.name!r}")
        object.__setattr__(self, "name", name)
        title = _clean_str(self.title) or name.replace("-", " ").title()
        object.__setattr__(self, "title", title)
        summary = _clean_str(self.summary)
        if not summary:
            first = str(self.body or "").strip().splitlines()[0].strip() if self.body else ""
            summary = first or f"Help topic: {title}."
        object.__setattr__(self, "summary", summary)
        object.__setattr__(self, "body", str(self.body or "").strip("\n"))
        object.__setattr__(
            self,
            "sections",
            tuple(
                _coerce_section(item)
                for item in _as_sequence(self.sections, "TopicSpec.sections")
            ),
        )
        aliases = tuple(
            alias.casefold()
            for alias in _as_tuple_str(self.aliases)
            if alias.casefold() != name
        )
        object.__setattr__(self, "aliases", tuple(dict.fromkeys(aliases)))
        object.__setattr__(
            self, "related_commands", _dedupe(_as_tuple_str(self.related_commands))
        )
        object.__setattr__(
            self, "related_topics", _dedupe(_as_tuple_str(self.related_topics))
        )
        object.__setattr__(self, "examples", _coerce_examples(self.examples))
        object.__setattr__(self, "tips", _dedupe(_as_tuple_str(self.tips)))
        object.__setattr__(self, "see_also", _dedupe(_as_tuple_str(self.see_also)))
        object.__setattr__(self, "group", _clean_str(self.group) or "Topics")
        plugin = _clean_str(self.plugin) or None
        object.__setattr__(self, "plugin", plugin)
        try:
            object.__setattr__(self, "order", int(self.order))
        except (TypeError, ValueError):
            object.__setattr__(self, "order", 100)

    @property
    def key(self) -> str:
        return self.name

    @property
    def display_name(self) -> str:
        return self.name

    @property
    def is_plugin(self) -> bool:
        return bool(self.plugin)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "title": self.title,
            "summary": self.summary,
            "body": self.body,
            "sections": [
                {
                    "key": sec.key,
                    "title": sec.title,
                    "body": sec.body,
                    "items": list(sec.items),
                }
                for sec in self.sections
            ],
            "aliases": list(self.aliases),
            "related_commands": list(self.related_commands),
            "related_topics": list(self.related_topics),
            "examples": [ex.to_dict() for ex in self.examples],
            "tips": list(self.tips),
            "see_also": list(self.see_also),
            "group": self.group,
            "hidden": self.hidden,
            "plugin": self.plugin,
            "order": self.order,
        }

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> "TopicSpec":
        return cls(
            name=str(data.get("name", data.get("key", ""))),
            title=str(data.get("title", "") or ""),
            summary=str(data.get("summary", "") or ""),
            body=str(data.get("body", data.get("content", "")) or ""),
            sections=_as_sequence(data.get("sections"), "sections"),
            aliases=_as_sequence(data.get("aliases"), "aliases"),
            related_commands=_as_sequence(
                data.get("related_commands") or data.get("commands"),
                "related_commands",
            ),
            related_topics=_as_sequence(
                data.get("related_topics") or data.get("topics"),
                "related_topics",
            ),
            examples=_as_sequence(data.get("examples"), "examples"),
            tips=_as_sequence(data.get("tips"), "tips"),
            see_also=_as_sequence(
                data.get("see_also") or data.get("see-also"), "see_also"
            ),
            group=str(data.get("group", "Topics") or "Topics"),
            hidden=bool(data.get("hidden", False)),
            plugin=(
                str(data["plugin"]) if data.get("plugin") is not None else None
            ),
            order=int(data.get("order", 100) or 100),
        )


HelpEntry = Union[CommandSpec, TopicSpec, Example, FlagSpec, PositionalSpec]
