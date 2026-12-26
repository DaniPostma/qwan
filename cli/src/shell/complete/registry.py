"""Command registry integration for shell completion."""

from __future__ import annotations

import argparse
import threading
from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Sequence

from .cache import DEFAULT_CACHE, CompletionCache, digest_spec
from .model import (
    ArgumentSpec,
    CommandSpec,
    CompletionSpec,
    OptionSpec,
    _as_tuple,
)

_RESERVED_COMMAND_KEYS = {
    "name",
    "description",
    "aliases",
    "options",
    "flags",
    "arguments",
    "args",
    "positionals",
    "subcommands",
    "commands",
    "children",
    "hidden",
    "version",
    "prog",
    "global_options",
}


def _get(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, Mapping):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _option_from_any(item: Any) -> OptionSpec | None:
    if isinstance(item, OptionSpec):
        return item
    if isinstance(item, argparse.Action):
        return _option_from_argparse_action(item)
    if isinstance(item, str):
        return OptionSpec(name=item)
    if isinstance(item, Mapping):
        if "name" in item:
            raw_kind = str(item.get("kind", "") or "")
            if raw_kind in ("option", "flag"):
                raw_kind = ""
            return OptionSpec(
                name=str(item["name"]),
                description=str(item.get("description", item.get("help", "")) or ""),
                aliases=_as_tuple(item.get("aliases", ())),
                takes_value=bool(item.get("takes_value", False)),
                value_kind=str(item.get("value_kind", raw_kind) or ""),
                value_name=str(item.get("value_name", item.get("metavar", "")) or ""),
                choices=_as_tuple(item.get("choices", ())),
                repeatable=bool(item.get("repeatable", False)),
                hidden=bool(item.get("hidden", False)),
                provider=item.get("provider"),
            )
        names = item.get("names") or item.get("option_strings")
        if names:
            normalized = _as_tuple(names)
            raw_kind = str(item.get("kind", "") or "")
            if raw_kind in ("option", "flag"):
                raw_kind = ""
            return OptionSpec(
                name=normalized[0],
                aliases=normalized[1:],
                description=str(item.get("description", item.get("help", "")) or ""),
                takes_value=bool(item.get("takes_value", False)),
                value_kind=str(item.get("value_kind", raw_kind) or ""),
                value_name=str(item.get("value_name", item.get("metavar", "")) or ""),
                choices=_as_tuple(item.get("choices", ())),
                repeatable=bool(item.get("repeatable", False)),
                hidden=bool(item.get("hidden", False)),
                provider=item.get("provider"),
            )
        return None

    names = getattr(item, "names", None) or getattr(item, "option_strings", None)
    name = getattr(item, "name", None)
    if names:
        normalized = _as_tuple(names)
        name = normalized[0]
        aliases = normalized[1:]
    else:
        aliases = _as_tuple(getattr(item, "aliases", ()))
    if not name:
        return None
    description = getattr(item, "description", None) or getattr(item, "help", "") or ""
    value_kind = getattr(item, "value_kind", None) or getattr(item, "value_type", "") or ""
    if not value_kind:
        kind_attr = getattr(item, "kind", "")
        if isinstance(kind_attr, str) and kind_attr not in ("option", "flag"):
            value_kind = kind_attr
    value_name = getattr(item, "value_name", None) or getattr(item, "metavar", "") or ""
    choices = _as_tuple(getattr(item, "choices", ()))
    takes_value = getattr(item, "takes_value", None)
    if takes_value is None:
        sugar = getattr(item, "action", None) or getattr(item, "type", None)
        takes_value = action_takes_value(sugar, value_kind, choices, value_name)
    provider = getattr(item, "provider", None) or getattr(item, "completer", None)
    return OptionSpec(
        name=str(name),
        description=str(description),
        aliases=aliases,
        takes_value=bool(takes_value),
        value_kind=str(value_kind or ""),
        value_name=str(value_name or ""),
        choices=choices,
        repeatable=bool(getattr(item, "repeatable", False)),
        hidden=bool(getattr(item, "hidden", False)),
        provider=provider,
    )


def action_takes_value(action: Any, value_kind: Any = "", choices: Any = (), value_name: Any = "") -> bool:
    if action in (None, "", "store_true", "store_false", "store_const", "count", "help", "version"):
        return bool(value_kind or choices or value_name)
    if action in ("store", "append", "extend", "store", "choice", "path", "file", "directory", "model", "theme"):
        return True
    if isinstance(action, type):
        return True
    return bool(value_kind or choices or value_name)


def _option_from_argparse_action(action: argparse.Action) -> OptionSpec | None:
    option_strings = tuple(getattr(action, "option_strings", ()) or ())
    if not option_strings:
        return None
    long_options = [name for name in option_strings if name.startswith("--")]
    short_options = [name for name in option_strings if not name.startswith("--")]
    canonical = long_options[0] if long_options else option_strings[0]
    aliases = tuple(name for name in option_strings if name != canonical)
    nargs = getattr(action, "nargs", None)
    if isinstance(action, (argparse._StoreTrueAction, argparse._StoreFalseAction, argparse._CountAction, argparse._HelpAction, argparse._VersionAction, argparse._StoreConstAction)):
        takes_value = False
    elif nargs == 0:
        takes_value = False
    else:
        takes_value = True
    choices = _as_tuple(getattr(action, "choices", ()))
    value_kind = ""
    if choices:
        value_kind = "choice"
    elif isinstance(action, argparse._StoreTrueAction) or not takes_value:
        value_kind = ""
    return OptionSpec(
        name=canonical,
        description=str(getattr(action, "help", "") or ""),
        aliases=aliases,
        takes_value=takes_value,
        value_kind=value_kind,
        value_name=str(getattr(action, "metavar", "") or ""),
        choices=choices,
        repeatable=isinstance(action, (argparse._AppendAction, argparse._AppendConstAction)),
        hidden=getattr(action, "help", None) is argparse.SUPPRESS,
    )


def _argument_from_any(item: Any) -> ArgumentSpec | None:
    if isinstance(item, ArgumentSpec):
        return item
    if isinstance(item, str):
        return ArgumentSpec(name=item)
    if isinstance(item, Mapping):
        if "name" in item:
            return ArgumentSpec(
                name=str(item["name"]),
                description=str(item.get("description", item.get("help", "")) or ""),
                kind=str(item.get("kind", item.get("value_kind", "value")) or "value"),
                value_name=str(item.get("value_name", item.get("metavar", "")) or ""),
                choices=_as_tuple(item.get("choices", ())),
                required=bool(item.get("required", False)),
                repeatable=bool(item.get("repeatable", False)),
                hidden=bool(item.get("hidden", False)),
                provider=item.get("provider"),
            )
        return None
    name = getattr(item, "name", None) or getattr(item, "dest", None)
    if not name or str(name).startswith("-"):
        return None
    kind = getattr(item, "value_kind", None) or getattr(item, "kind", None) or "value"
    if kind in ("option", "flag"):
        kind = "value"
    choices = _as_tuple(getattr(item, "choices", ()))
    if choices and kind == "value":
        kind = "choice"
    return ArgumentSpec(
        name=str(name),
        description=str(getattr(item, "description", None) or getattr(item, "help", "") or ""),
        kind=str(kind),
        value_name=str(getattr(item, "value_name", None) or getattr(item, "metavar", "") or ""),
        choices=choices,
        required=bool(getattr(item, "required", False)),
        repeatable=bool(getattr(item, "repeatable", False) or getattr(item, "nargs", None) in ("*", "+")),
        hidden=bool(getattr(item, "hidden", False)),
        provider=getattr(item, "provider", None) or getattr(item, "completer", None),
    )


def _collect_child_commands(obj: Any) -> list[Any]:
    children: list[Any] = []
    for attr in ("subcommands", "commands", "children", "subparsers"):
        value = _get(obj, attr)
        if value is None:
            continue
        if isinstance(value, argparse._SubParsersAction):
            children.extend(value.choices.values())
            continue
        if isinstance(value, Mapping):
            for key, child in value.items():
                if isinstance(child, str):
                    continue
                if child is not None and not hasattr(child, "name") and not isinstance(child, Mapping):
                    continue
                if isinstance(child, Mapping) and "name" not in child:
                    child = dict(child)
                    child["name"] = key
                children.append(child)
            continue
        if callable(value):
            try:
                value = value()
            except TypeError:
                continue
            except Exception:
                continue
        if isinstance(value, (list, tuple, set)):
            children.extend(value)
            continue
        children.extend(iter(value))
    if isinstance(obj, argparse.ArgumentParser):
        for action in getattr(obj, "_actions", ()):
            if isinstance(action, argparse._SubParsersAction):
                children.extend(action.choices.values())
    return children


def _is_argparse_parser(obj: Any) -> bool:
    return isinstance(obj, argparse.ArgumentParser) or hasattr(obj, "_actions")


def command_spec_from_object(obj: Any, *, fallback_name: str = "") -> CommandSpec | None:
    """Build a :class:`CommandSpec` from a registry command or argparse parser."""
    if isinstance(obj, CommandSpec):
        return obj
    if isinstance(obj, str):
        return CommandSpec(name=obj, description="") if obj else None
    if obj is None:
        return None
    if _is_argparse_parser(obj):
        name = _get(obj, "prog") or fallback_name
        if not name:
            return None
        # argparse prog may include "qwan sub"; use the last token as command name.
        name = str(name).split()[-1] if str(name).split() else str(name)
        description = str(_get(obj, "description") or "")
        options: list[OptionSpec] = []
        arguments: list[ArgumentSpec] = []
        for action in getattr(obj, "_actions", ()):
            if isinstance(action, argparse._HelpAction):
                continue
            if isinstance(action, argparse._SubParsersAction):
                continue
            if isinstance(action, argparse._VersionAction):
                continue
            if getattr(action, "option_strings", None):
                option = _option_from_argparse_action(action)
                if option is not None:
                    options.append(option)
            else:
                argument = _argument_from_any(action)
                if argument is not None:
                    arguments.append(argument)
        subcommands: dict[str, CommandSpec] = {}
        for child in _collect_child_commands(obj):
            child_spec = command_spec_from_object(child)
            if child_spec is not None:
                subcommands[child_spec.name] = child_spec
        return CommandSpec(
            name=name,
            description=description,
            options=options,
            arguments=arguments,
            subcommands=subcommands,
        )

    name = _get(obj, "name") or fallback_name
    if not name:
        return None
    description = str(_get(obj, "description") or _get(obj, "help", "") or "")
    aliases = _as_tuple(_get(obj, "aliases", ()))
    hidden = bool(_get(obj, "hidden", False))

    options: list[OptionSpec] = []
    raw_options = _get(obj, "options")
    if raw_options is None:
        raw_options = _get(obj, "flags", ())
    if callable(raw_options) and not isinstance(raw_options, (list, tuple, dict)):
        try:
            raw_options = raw_options()
        except TypeError:
            raw_options = ()
    if isinstance(raw_options, Mapping):
        raw_iter: Iterable[Any] = raw_options.values()
    elif raw_options is None:
        raw_iter = ()
    else:
        raw_iter = raw_options
    for item in raw_iter:
        option = _option_from_any(item)
        if option is not None:
            options.append(option)

    arguments: list[ArgumentSpec] = []
    raw_arguments = _get(obj, "arguments")
    if raw_arguments is None:
        raw_arguments = _get(obj, "args")
    if raw_arguments is None:
        raw_arguments = _get(obj, "positionals", ())
    if callable(raw_arguments) and not isinstance(raw_arguments, (list, tuple, dict)):
        try:
            raw_arguments = raw_arguments()
        except TypeError:
            raw_arguments = ()
    if raw_arguments is None:
        raw_arguments = ()
    for item in raw_arguments:
        argument = _argument_from_any(item)
        if argument is not None:
            arguments.append(argument)

    subcommands: dict[str, CommandSpec] = {}
    for child in _collect_child_commands(obj):
        child_spec = command_spec_from_object(child)
        if child_spec is not None:
            subcommands[child_spec.name] = child_spec
    if not options and not arguments and not subcommands and isinstance(obj, Mapping):
        # A mapping keyed by subcommand name with nested specs.
        if any(key not in _RESERVED_COMMAND_KEYS for key in obj):
            return None
    return CommandSpec(
        name=str(name),
        description=description,
        aliases=aliases,
        options=options,
        arguments=arguments,
        subcommands=subcommands,
        hidden=hidden,
    )


def _commands_from_registry(registry: Any) -> list[Any]:
    if registry is None:
        return []
    if isinstance(registry, CompletionSpec):
        return list(registry.commands.values())
    if isinstance(registry, Mapping):
        # Could be a full spec dict or a name->command mapping.
        if "commands" in registry and isinstance(registry.get("commands"), Mapping):
            if set(registry.keys()).issubset({"prog", "description", "version", "commands", "global_options"}):
                return [command_spec_from_object(v, fallback_name=str(k)) for k, v in registry["commands"].items()]
        return [command_spec_from_object(v, fallback_name=str(k)) for k, v in registry.items()]
    if isinstance(registry, (list, tuple, set)):
        return list(registry)
    for attr in ("commands", "list_commands", "get_commands", "iter_commands"):
        if not hasattr(registry, attr):
            continue
        value = getattr(registry, attr)
        if callable(value):
            try:
                value = value()
            except TypeError:
                continue
            except Exception:
                continue
        if isinstance(value, Mapping):
            return list(value.values())
        if isinstance(value, (list, tuple, set)):
            return list(value)
        try:
            return list(value)
        except TypeError:
            continue
    if _get(registry, "name") and (
        _get(registry, "options") is not None
        or _get(registry, "arguments") is not None
        or _get(registry, "subcommands") is not None
        or _get(registry, "commands") is not None
    ):
        return [registry]
    return []


def _options_from_registry(registry: Any) -> list[OptionSpec]:
    if registry is None or isinstance(registry, (list, tuple, Mapping)):
        if isinstance(registry, Mapping):
            raw = registry.get("global_options") or registry.get("options")
            if isinstance(raw, Mapping):
                raw = list(raw.values())
            return [option for option in (_option_from_any(item) for item in (raw or ())) if option is not None]
        return []
    raw = getattr(registry, "global_options", None)
    if raw is None:
        raw = getattr(registry, "options", None)
    if raw is None:
        return []
    if callable(raw) and not isinstance(raw, (list, tuple, dict)):
        try:
            raw = raw()
        except TypeError:
            raw = ()
    if isinstance(raw, Mapping):
        raw = list(raw.values())
    return [option for option in (_option_from_any(item) for item in raw) if option is not None]


def spec_from_registry(
    registry: Any,
    *,
    prog: str = "qwan",
    description: str = "",
    version: str = "",
    cache: CompletionCache | None = None,
    use_cache: bool = True,
) -> CompletionSpec:
    """Convert an arbitrary command registry into a :class:`CompletionSpec`.

    Supported inputs include :class:`CompletionSpec`, mappings of name to
    :class:`CommandSpec` or command objects, command objects with
    ``subcommands``/``commands`` and ``options``/``arguments`` attributes, and
    ``argparse.ArgumentParser`` instances.
    """
    if isinstance(registry, CompletionSpec):
        return CompletionSpec.from_dict(registry.to_dict())

    registry_version = getattr(registry, "version_counter", None)
    if registry_version is None:
        registry_version = getattr(registry, "version", None)
    current_cache = cache if cache is not None else DEFAULT_CACHE
    cache_key: tuple[Any, ...] | None = None
    if use_cache and registry_version is not None:
        cache_key = ("registry_spec", id(registry), registry_version, prog)
        cached = current_cache.specs.get(cache_key)
        if isinstance(cached, CompletionSpec):
            return CompletionSpec.from_dict(cached.to_dict())

    if isinstance(registry, Mapping) and "commands" in registry and isinstance(registry["commands"], Mapping):
        if set(registry.keys()).issubset({"prog", "description", "version", "commands", "global_options"}):
            raw_commands = registry.get("commands") or {}
            if all(isinstance(value, Mapping) and "name" in value for value in raw_commands.values()):
                spec_dict = dict(registry)
                spec_dict.setdefault("prog", prog)
                spec = CompletionSpec.from_dict(spec_dict)
                if cache_key is not None:
                    current_cache.specs.set(cache_key, CompletionSpec.from_dict(spec.to_dict()))
                return spec

    if callable(getattr(registry, "to_spec", None)) and not isinstance(registry, type):
        try:
            maybe = registry.to_spec()
        except TypeError:
            maybe = None
        if isinstance(maybe, CompletionSpec):
            spec = CompletionSpec.from_dict(maybe.to_dict())
            if cache_key is not None:
                current_cache.specs.set(cache_key, CompletionSpec.from_dict(spec.to_dict()))
            return spec

    spec = CompletionSpec(
        prog=prog,
        description=description or str(
            _get(registry, "description", "") if not isinstance(registry, (list, tuple)) else ""
        ),
        version=version or str(
            _get(registry, "version", "") if not isinstance(registry, (list, tuple)) else ""
        ),
        global_options=_options_from_registry(registry),
    )
    for item in _commands_from_registry(registry):
        command = command_spec_from_object(item)
        if command is not None:
            spec.commands[command.name] = command
    if cache_key is not None:
        current_cache.specs.set(cache_key, CompletionSpec.from_dict(spec.to_dict()))
    return spec


def merge_specs(base: CompletionSpec, extra: CompletionSpec) -> CompletionSpec:
    """Merge ``extra`` into a copy of ``base`` (extra commands/options win)."""
    merged = CompletionSpec.from_dict(base.to_dict())
    for command in extra.commands.values():
        existing = merged.commands.get(command.name)
        if existing is None:
            merged.commands[command.name] = CommandSpec.from_dict(command.to_dict())
        else:
            _merge_command(existing, command)
    existing_globals = {option.name for option in merged.global_options}
    for option in extra.global_options:
        if option.name not in existing_globals:
            merged.global_options.append(OptionSpec.from_dict(option.to_dict()))
    if extra.prog:
        merged.prog = extra.prog
    if extra.description:
        merged.description = extra.description
    if extra.version:
        merged.version = extra.version
    return merged


def _merge_command(target: CommandSpec, source: CommandSpec) -> None:
    if source.description:
        target.description = source.description
    if source.aliases:
        target.aliases = tuple(dict.fromkeys((*target.aliases, *source.aliases)))
    existing_options = {option.name for option in target.options}
    for option in source.options:
        if option.name not in existing_options:
            target.options.append(OptionSpec.from_dict(option.to_dict()))
    existing_args = {argument.name for argument in target.arguments}
    for argument in source.arguments:
        if argument.name not in existing_args:
            target.arguments.append(ArgumentSpec.from_dict(argument.to_dict()))
    for name, child in source.subcommands.items():
        existing_child = target.subcommands.get(name)
        if existing_child is None:
            target.subcommands[name] = CommandSpec.from_dict(child.to_dict())
        else:
            _merge_command(existing_child, child)


@dataclass
class _RegistrySnapshot:
    spec: CompletionSpec
    version: int
    digest: str


class CommandRegistry:
    """Mutable completion command registry with versioned spec caching."""

    def __init__(
        self,
        *,
        prog: str = "qwan",
        description: str = "",
        version: str = "",
        cache: CompletionCache | None = None,
    ) -> None:
        self.prog = prog
        self.description = description
        self.version = version
        self.cache = cache if cache is not None else DEFAULT_CACHE
        self._spec = CompletionSpec(prog=prog, description=description, version=version)
        self._counter = 0
        self._digest = ""
        self._lock = threading.RLock()
        self._snapshot: _RegistrySnapshot | None = None

    @property
    def version_counter(self) -> int:
        with self._lock:
            return self._counter

    @property
    def commands(self) -> Mapping[str, CommandSpec]:
        return self._spec.commands

    @property
    def global_options(self) -> list[OptionSpec]:
        return self._spec.global_options

    def _touch(self) -> None:
        self._counter += 1
        self._snapshot = None
        self._digest = ""

    def register(
        self,
        command: CommandSpec | Any,
        *,
        parent: Sequence[str] | str = (),
        replace: bool = True,
    ) -> CommandSpec:
        spec = command_spec_from_object(command)
        if spec is None:
            raise ValueError("unable to build a CommandSpec from the supplied command")
        if isinstance(parent, str):
            path: tuple[str, ...] = tuple(parent.split()) if parent.strip() else ()
        else:
            path = tuple(parent)
        with self._lock:
            target = self._resolve_parent(path)
            if not replace and spec.name in target.subcommands:
                raise ValueError(f"command already registered: {' '.join((*path, spec.name))}")
            target.subcommands[spec.name] = spec
            self._touch()
        return spec

    def unregister(self, name: str, *, parent: Sequence[str] | str = ()) -> bool:
        if isinstance(parent, str):
            path: tuple[str, ...] = tuple(parent.split()) if parent.strip() else ()
        else:
            path = tuple(parent)
        with self._lock:
            try:
                target = self._resolve_parent(path)
            except KeyError:
                return False
            removed = target.subcommands.pop(name, None)
            if removed is not None:
                self._touch()
                return True
            return False

    def _resolve_parent(self, path: Sequence[str]) -> CommandSpec:
        current = CommandSpec(name="__root__", subcommands=self._spec.commands)
        # Root commands live directly on the spec; use a proxy parent for root.
        if not path:
            return _RootCommandProxy(self._spec)
        node = self._spec.get_command(path)
        if node is None:
            raise KeyError("unknown command path: " + " ".join(path))
        return node

    def add_global_option(self, option: OptionSpec | Any) -> OptionSpec:
        normalized = _option_from_any(option)
        if normalized is None:
            raise ValueError("invalid global option")
        with self._lock:
            self._spec.global_options.append(normalized)
            self._touch()
        return normalized

    def set_global_options(self, options: Iterable[OptionSpec | Any]) -> None:
        normalized = [item for item in (_option_from_any(option) for option in options) if item is not None]
        with self._lock:
            self._spec.global_options = normalized
            self._touch()

    def merge_spec(self, spec: CompletionSpec | Any, *, replace: bool = True) -> CompletionSpec:
        incoming = spec if isinstance(spec, CompletionSpec) else spec_from_registry(spec, use_cache=False)
        with self._lock:
            for command in incoming.commands.values():
                if not replace and command.name in self._spec.commands:
                    continue
                self._spec.commands[command.name] = CommandSpec.from_dict(command.to_dict())
            names = {option.name for option in self._spec.global_options}
            for option in incoming.global_options:
                if option.name not in names:
                    self._spec.global_options.append(OptionSpec.from_dict(option.to_dict()))
                    names.add(option.name)
            self._touch()
        return self.to_spec()

    def get_command(self, path: Sequence[str] | str) -> CommandSpec | None:
        if isinstance(path, str):
            tokens = tuple(path.split())
        else:
            tokens = tuple(path)
        with self._lock:
            return self._spec.get_command(tokens)

    def list_commands(self, *, parent: Sequence[str] | str = (), include_hidden: bool = False) -> list[CommandSpec]:
        if isinstance(parent, str):
            path: tuple[str, ...] = tuple(parent.split()) if parent.strip() else ()
        else:
            path = tuple(parent)
        with self._lock:
            if not path:
                commands = list(self._spec.commands.values())
            else:
                node = self._spec.get_command(path)
                if node is None:
                    return []
                commands = list(node.subcommands.values())
        return [
            command
            for command in sorted(commands, key=lambda item: item.name.casefold())
            if include_hidden or not command.hidden
        ]

    def to_spec(self) -> CompletionSpec:
        with self._lock:
            spec = CompletionSpec.from_dict(self._spec.to_dict())
            spec.prog = self.prog
            spec.description = self.description
            spec.version = self.version
            return spec

    def spec(self, *, use_cache: bool = True) -> CompletionSpec:
        """Return the current completion spec, using a versioned cached copy."""
        with self._lock:
            if use_cache and self._snapshot is not None:
                return CompletionSpec.from_dict(self._snapshot.spec.to_dict())
            spec = self.to_spec()
            digest = digest_spec(spec)
            snapshot = _RegistrySnapshot(spec=CompletionSpec.from_dict(spec.to_dict()), version=self._counter, digest=digest)
            self._snapshot = snapshot
            self._digest = digest
            cache_key = ("command_registry", id(self), self._counter)
            self.cache.specs.set(cache_key, CompletionSpec.from_dict(snapshot.spec.to_dict()))
            return spec

    def digest(self) -> str:
        with self._lock:
            if not self._digest:
                spec = self.to_spec()
                self._digest = digest_spec(spec)
            return self._digest

    def clear_cache(self) -> None:
        self.cache.clear()

    @classmethod
    def from_registry(cls, registry: Any, **kwargs: Any) -> "CommandRegistry":
        spec = spec_from_registry(registry, **kwargs)
        instance = cls(prog=spec.prog, description=spec.description, version=spec.version)
        instance.merge_spec(spec)
        return instance


class _RootCommandProxy:
    """Adapter exposing spec root commands via the CommandSpec interface."""

    def __init__(self, spec: CompletionSpec) -> None:
        self._spec = spec
        self.subcommands = spec.commands
        self.name = ""


# Patch register to use spec.commands directly for root path.  The proxy above
# already exposes the same dict object, so mutations are reflected in the spec.
