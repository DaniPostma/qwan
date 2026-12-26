"""Help registry: commands, topics, plugin bundles, and lookup/suggestions.

The registry is the runtime index behind ``qwan help``.  It owns:

* command help entries (built-in catalog plus command-module overrides);
* topic help entries (built-in topics plus plugin topics);
* global option metadata shown in the overview;
* plugin bundles that register and unregister commands/topics together;
* case-insensitive lookup with aliases; and
* did-you-mean suggestions across commands, topics and flags.

All state is local and in-memory.  Registration is deterministic and reports
conflicts with :class:`~shell.help.model.HelpError`.
"""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass, replace
from typing import Any, Mapping, Optional, Sequence, Union

from .catalog import GLOBAL_FLAGS, builtin_commands
from .model import (
    CommandSpec,
    FlagSpec,
    HelpError,
    TopicSpec,
    normalize_command_key,
)
from .suggest import (
    Suggestion,
    suggest_flag as _suggest_flag,
    suggest_targets,
)
from .topics import builtin_topics

__all__ = [
    "DEFAULT_VERSION",
    "PluginRecord",
    "PluginHandle",
    "HelpRegistry",
    "get_default_registry",
    "reset_default_registry",
    "register_command",
    "register_topic",
    "register_plugin",
]

DEFAULT_VERSION = "2.0.0"
DEFAULT_TAGLINE = "One file. One native runtime. Your model — fully local."

_PLUGIN_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")


@dataclass(frozen=True)
class PluginRecord:
    """Metadata and ownership summary for one registered plugin bundle."""

    name: str
    version: str = ""
    description: str = ""
    commands: tuple[str, ...] = ()
    topics: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "version": self.version,
            "description": self.description,
            "commands": list(self.commands),
            "topics": list(self.topics),
        }


class PluginHandle:
    """Handle returned by :meth:`HelpRegistry.register_plugin`.

    Calling :meth:`unregister` (or using the handle as a context manager)
    removes every command and topic contributed by the plugin.
    """

    def __init__(self, registry: "HelpRegistry", name: str) -> None:
        self._registry = registry
        self.name = name

    @property
    def record(self) -> Optional[PluginRecord]:
        return self._registry.get_plugin(self.name)

    @property
    def commands(self) -> tuple[str, ...]:
        record = self.record
        return record.commands if record else ()

    @property
    def topics(self) -> tuple[str, ...]:
        record = self.record
        return record.topics if record else ()

    def unregister(self) -> bool:
        return self._registry.unregister_plugin(self.name)

    def __enter__(self) -> "PluginHandle":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.unregister()


class HelpRegistry:
    """Mutable registry of command and topic help specifications."""

    def __init__(
        self,
        *,
        prog: str = "qwan",
        version: str = DEFAULT_VERSION,
        tagline: str = DEFAULT_TAGLINE,
        register_builtins: bool = False,
    ) -> None:
        self.prog = str(prog or "qwan").strip() or "qwan"
        self.version = str(version or "").strip()
        self.tagline = str(tagline or "").strip()
        self._commands: dict[str, CommandSpec] = {}
        self._command_aliases: dict[str, str] = {}
        self._topics: dict[str, TopicSpec] = {}
        self._topic_aliases: dict[str, str] = {}
        self._plugin_meta: dict[str, dict[str, str]] = {}
        self._global_flags: tuple[FlagSpec, ...] = tuple(GLOBAL_FLAGS)
        if register_builtins:
            self._register_builtins()

    # ------------------------------------------------------------------
    # Construction helpers
    # ------------------------------------------------------------------
    def _register_builtins(self) -> None:
        for spec in builtin_commands():
            self.register_command(spec)
        for topic in builtin_topics():
            self.register_topic(topic)

    @classmethod
    def with_builtins(
        cls,
        *,
        prog: str = "qwan",
        version: str = DEFAULT_VERSION,
        tagline: str = DEFAULT_TAGLINE,
    ) -> "HelpRegistry":
        return cls(
            prog=prog,
            version=version,
            tagline=tagline,
            register_builtins=True,
        )

    # ------------------------------------------------------------------
    # Basic properties
    # ------------------------------------------------------------------
    @property
    def global_flags(self) -> tuple[FlagSpec, ...]:
        return self._global_flags

    def set_global_flags(self, flags: Sequence[FlagSpec]) -> None:
        self._global_flags = tuple(flags)

    def __len__(self) -> int:
        return len(self._commands) + len(self._topics)

    def __contains__(self, target: object) -> bool:
        if not isinstance(target, str):
            return False
        return self.resolve(target) is not None

    # ------------------------------------------------------------------
    # Query cleaning
    # ------------------------------------------------------------------
    def _clean_query(self, target: Any) -> str:
        text = re.sub(r"\s+", " ", str(target or "").strip())
        if not text:
            return ""
        prefix = f"{self.prog} "
        if text.casefold().startswith(prefix.casefold()):
            text = text[len(prefix):].strip()
        return text

    def _command_query_key(self, target: Any) -> str:
        text = self._clean_query(target)
        if not text:
            return ""
        try:
            return normalize_command_key(text)
        except HelpError:
            return text.casefold()

    def _topic_query_key(self, target: Any) -> str:
        return self._clean_query(target).casefold()

    # ------------------------------------------------------------------
    # Plugin metadata helpers
    # ------------------------------------------------------------------
    def _validate_plugin_name(self, name: Any) -> str:
        text = str(name or "").strip()
        if not text:
            raise HelpError("plugin name must not be empty")
        if not _PLUGIN_NAME_RE.match(text):
            raise HelpError(
                f"invalid plugin name {name!r}; use letters, digits, '.', '_' or '-'"
            )
        return text

    def _ensure_plugin_meta(
        self,
        name: str,
        *,
        version: str = "",
        description: str = "",
    ) -> None:
        entry = self._plugin_meta.setdefault(
            name, {"version": str(version or ""), "description": str(description or "")}
        )
        if version and not entry.get("version"):
            entry["version"] = str(version)
        if description and not entry.get("description"):
            entry["description"] = str(description)

    def _attach_plugin(self, spec: Any, plugin: Optional[str]) -> Any:
        if plugin is None:
            return spec
        name = self._validate_plugin_name(plugin)
        existing = getattr(spec, "plugin", None)
        if existing is not None and str(existing).strip() != name:
            raise HelpError(
                f"spec already belongs to plugin {existing!r}, not {name!r}"
            )
        if existing is None:
            spec = replace(spec, plugin=name)
        return spec

    # ------------------------------------------------------------------
    # Command registration
    # ------------------------------------------------------------------
    def register_command(
        self,
        spec: Union[CommandSpec, Mapping[str, Any]],
        *,
        plugin: Optional[str] = None,
        replace: bool = False,
    ) -> CommandSpec:
        """Register one command spec (or mapping) and return the stored spec."""
        if isinstance(spec, Mapping):
            spec = CommandSpec.from_mapping(spec)
        if not isinstance(spec, CommandSpec):
            raise HelpError("register_command expects a CommandSpec or mapping")
        spec = self._attach_plugin(spec, plugin)
        key = spec.key
        existing = self._commands.get(key)
        if existing is not None and not replace:
            raise HelpError(
                f"command {spec.name!r} is already registered"
                + (f" by plugin {existing.plugin!r}" if existing.plugin else "")
            )
        if key in self._command_aliases and self._command_aliases[key] != key:
            owner = self._command_aliases[key]
            raise HelpError(
                f"command name {spec.name!r} conflicts with alias of {owner!r}"
            )
        for alias in spec.aliases:
            alias_key = alias.casefold()
            if alias_key in self._commands and alias_key != key:
                raise HelpError(
                    f"alias {alias!r} of command {spec.name!r} conflicts with "
                    f"command {self._commands[alias_key].name!r}"
                )
            owner = self._command_aliases.get(alias_key)
            if owner is not None and owner != key:
                raise HelpError(
                    f"alias {alias!r} of command {spec.name!r} conflicts with "
                    f"alias of {owner!r}"
                )
        if existing is not None:
            for alias_key, owner in list(self._command_aliases.items()):
                if owner == key:
                    del self._command_aliases[alias_key]
        self._commands[key] = spec
        for alias in spec.aliases:
            self._command_aliases[alias.casefold()] = key
        if spec.plugin:
            self._ensure_plugin_meta(spec.plugin)
        return spec

    def unregister_command(
        self, name: str, *, plugin: Optional[str] = None
    ) -> Optional[CommandSpec]:
        key = self._command_key_for(name)
        if key is None:
            return None
        spec = self._commands.get(key)
        if spec is None:
            return None
        if plugin is not None and spec.plugin != plugin:
            raise HelpError(
                f"command {spec.name!r} belongs to plugin {spec.plugin!r}, "
                f"not {plugin!r}"
            )
        del self._commands[key]
        for alias_key, owner in list(self._command_aliases.items()):
            if owner == key:
                del self._command_aliases[alias_key]
        return spec

    def _command_key_for(self, target: Any) -> Optional[str]:
        query = self._command_query_key(target)
        if not query:
            return None
        if query in self._commands:
            return query
        owner = self._command_aliases.get(query)
        if owner is not None and owner in self._commands:
            return owner
        return None

    def get_command(self, name: Any) -> Optional[CommandSpec]:
        key = self._command_key_for(name)
        if key is None:
            return None
        return self._commands.get(key)

    # ------------------------------------------------------------------
    # Topic registration
    # ------------------------------------------------------------------
    def register_topic(
        self,
        topic: Union[TopicSpec, Mapping[str, Any]],
        *,
        plugin: Optional[str] = None,
        replace: bool = False,
    ) -> TopicSpec:
        if isinstance(topic, Mapping):
            topic = TopicSpec.from_mapping(topic)
        if not isinstance(topic, TopicSpec):
            raise HelpError("register_topic expects a TopicSpec or mapping")
        topic = self._attach_plugin(topic, plugin)
        key = topic.key
        existing = self._topics.get(key)
        if existing is not None and not replace:
            raise HelpError(
                f"topic {topic.name!r} is already registered"
                + (f" by plugin {existing.plugin!r}" if existing.plugin else "")
            )
        if key in self._topic_aliases and self._topic_aliases[key] != key:
            owner = self._topic_aliases[key]
            raise HelpError(
                f"topic name {topic.name!r} conflicts with alias of topic {owner!r}"
            )
        for alias in topic.aliases:
            alias_key = alias.casefold()
            if alias_key in self._topics and alias_key != key:
                raise HelpError(
                    f"alias {alias!r} of topic {topic.name!r} conflicts with "
                    f"topic {self._topics[alias_key].name!r}"
                )
            owner = self._topic_aliases.get(alias_key)
            if owner is not None and owner != key:
                raise HelpError(
                    f"alias {alias!r} of topic {topic.name!r} conflicts with "
                    f"alias of {owner!r}"
                )
        if existing is not None:
            for alias_key, owner in list(self._topic_aliases.items()):
                if owner == key:
                    del self._topic_aliases[alias_key]
        self._topics[key] = topic
        for alias in topic.aliases:
            self._topic_aliases[alias.casefold()] = key
        if topic.plugin:
            self._ensure_plugin_meta(topic.plugin)
        return topic

    def unregister_topic(
        self, name: str, *, plugin: Optional[str] = None
    ) -> Optional[TopicSpec]:
        key = self._topic_key_for(name)
        if key is None:
            return None
        topic = self._topics.get(key)
        if topic is None:
            return None
        if plugin is not None and topic.plugin != plugin:
            raise HelpError(
                f"topic {topic.name!r} belongs to plugin {topic.plugin!r}, "
                f"not {plugin!r}"
            )
        del self._topics[key]
        for alias_key, owner in list(self._topic_aliases.items()):
            if owner == key:
                del self._topic_aliases[alias_key]
        return topic

    def _topic_key_for(self, target: Any) -> Optional[str]:
        query = self._topic_query_key(target)
        if not query:
            return None
        if query in self._topics:
            return query
        owner = self._topic_aliases.get(query)
        if owner is not None and owner in self._topics:
            return owner
        return None

    def get_topic(self, name: Any) -> Optional[TopicSpec]:
        key = self._topic_key_for(name)
        if key is None:
            return None
        return self._topics.get(key)

    # ------------------------------------------------------------------
    # Plugin bundles
    # ------------------------------------------------------------------
    def register_plugin(
        self,
        name: str,
        *,
        commands: Sequence[Union[CommandSpec, Mapping[str, Any]]] = (),
        topics: Sequence[Union[TopicSpec, Mapping[str, Any]]] = (),
        version: str = "",
        description: str = "",
        replace: bool = False,
    ) -> PluginHandle:
        """Atomically register a plugin bundle of commands and topics."""
        plugin_name = self._validate_plugin_name(name)
        existing_record = self.get_plugin(plugin_name)
        if existing_record is not None and existing_record.commands == () and existing_record.topics == ():
            existed = False
        else:
            existed = existing_record is not None
        if existed and not replace:
            raise HelpError(f"plugin {plugin_name!r} is already registered")

        # Snapshot for rollback on any preparation or registration conflict.
        saved_commands = dict(self._commands)
        saved_command_aliases = dict(self._command_aliases)
        saved_topics = dict(self._topics)
        saved_topic_aliases = dict(self._topic_aliases)
        saved_meta = {key: dict(value) for key, value in self._plugin_meta.items()}
        try:
            command_specs: list[CommandSpec] = []
            for item in commands:
                spec = (
                    item
                    if isinstance(item, CommandSpec)
                    else CommandSpec.from_mapping(item)
                )
                command_specs.append(self._attach_plugin(spec, plugin_name))
            topic_specs: list[TopicSpec] = []
            for item in topics:
                topic = (
                    item
                    if isinstance(item, TopicSpec)
                    else TopicSpec.from_mapping(item)
                )
                topic_specs.append(self._attach_plugin(topic, plugin_name))

            # Internal duplicate checks inside the bundle.
            seen_commands: set[str] = set()
            for spec in command_specs:
                if spec.key in seen_commands:
                    raise HelpError(
                        f"plugin {plugin_name!r} registers command {spec.name!r} twice"
                    )
                seen_commands.add(spec.key)
            seen_topics: set[str] = set()
            for topic in topic_specs:
                if topic.key in seen_topics:
                    raise HelpError(
                        f"plugin {plugin_name!r} registers topic {topic.name!r} twice"
                    )
                seen_topics.add(topic.key)

            if existed:
                self.unregister_plugin(plugin_name)
            self._ensure_plugin_meta(
                plugin_name, version=version, description=description
            )
            for spec in command_specs:
                self.register_command(spec, plugin=plugin_name, replace=replace)
            for topic in topic_specs:
                self.register_topic(topic, plugin=plugin_name, replace=replace)
        except Exception:
            self._commands = saved_commands
            self._command_aliases = saved_command_aliases
            self._topics = saved_topics
            self._topic_aliases = saved_topic_aliases
            self._plugin_meta = saved_meta
            raise
        return PluginHandle(self, plugin_name)

    def unregister_plugin(self, name: str) -> bool:
        plugin_name = self._validate_plugin_name(name)
        removed = False
        for key, spec in list(self._commands.items()):
            if spec.plugin == plugin_name:
                self.unregister_command(spec.name, plugin=plugin_name)
                removed = True
        for key, topic in list(self._topics.items()):
            if topic.plugin == plugin_name:
                self.unregister_topic(topic.name, plugin=plugin_name)
                removed = True
        if plugin_name in self._plugin_meta:
            del self._plugin_meta[plugin_name]
            removed = True
        return removed

    def get_plugin(self, name: str) -> Optional[PluginRecord]:
        plugin_name = str(name or "").strip()
        commands = tuple(
            sorted(
                (spec.name for spec in self._commands.values() if spec.plugin == plugin_name),
                key=lambda value: value.casefold(),
            )
        )
        topics = tuple(
            sorted(
                (topic.name for topic in self._topics.values() if topic.plugin == plugin_name),
                key=lambda value: value.casefold(),
            )
        )
        meta = self._plugin_meta.get(plugin_name)
        if meta is None and not commands and not topics:
            return None
        meta = meta or {"version": "", "description": ""}
        return PluginRecord(
            name=plugin_name,
            version=meta.get("version", ""),
            description=meta.get("description", ""),
            commands=commands,
            topics=topics,
        )

    def plugins(self) -> tuple[PluginRecord, ...]:
        names = set(self._plugin_meta)
        names.update(
            spec.plugin for spec in self._commands.values() if spec.plugin is not None
        )
        names.update(
            topic.plugin for topic in self._topics.values() if topic.plugin is not None
        )
        records = [self.get_plugin(name) for name in sorted(names, key=str.casefold)]
        return tuple(record for record in records if record is not None)

    # ------------------------------------------------------------------
    # Listing and resolution
    # ------------------------------------------------------------------
    def commands(self, *, include_hidden: bool = False) -> tuple[CommandSpec, ...]:
        items = [
            spec
            for spec in self._commands.values()
            if include_hidden or not spec.hidden
        ]
        items.sort(key=lambda spec: (spec.order, spec.name.casefold(), spec.name))
        return tuple(items)

    def command_names(
        self, *, include_aliases: bool = False, include_hidden: bool = False
    ) -> tuple[str, ...]:
        names = [spec.name for spec in self.commands(include_hidden=include_hidden)]
        if include_aliases:
            for spec in self.commands(include_hidden=include_hidden):
                names.extend(spec.aliases)
        return tuple(names)

    def topics(self, *, include_hidden: bool = False) -> tuple[TopicSpec, ...]:
        items = [
            topic
            for topic in self._topics.values()
            if include_hidden or not topic.hidden
        ]
        items.sort(key=lambda topic: (topic.order, topic.name.casefold(), topic.name))
        return tuple(items)

    def topic_names(
        self, *, include_aliases: bool = False, include_hidden: bool = False
    ) -> tuple[str, ...]:
        names = [topic.name for topic in self.topics(include_hidden=include_hidden)]
        if include_aliases:
            for topic in self.topics(include_hidden=include_hidden):
                names.extend(topic.aliases)
        return tuple(names)

    def resolve(
        self, target: Optional[str]
    ) -> Optional[Union[CommandSpec, TopicSpec]]:
        """Resolve *target* as a command first, then as a topic.

        Returns ``None`` when *target* is empty (meaning the overview) or
        unknown.
        """
        if target is None:
            return None
        query = self._clean_query(target)
        if not query:
            return None
        command = self.get_command(query)
        if command is not None:
            return command
        return self.get_topic(query)

    def resolve_kind(
        self, target: Optional[str]
    ) -> tuple[Optional[str], Optional[Union[CommandSpec, TopicSpec]]]:
        entry = self.resolve(target)
        if entry is None:
            return None, None
        if isinstance(entry, CommandSpec):
            return "command", entry
        return "topic", entry

    # ------------------------------------------------------------------
    # Suggestions
    # ------------------------------------------------------------------
    def suggestions(
        self,
        query: str,
        *,
        limit: int = 3,
        include_aliases: bool = True,
    ) -> list[Suggestion]:
        command_candidates: list[str] = []
        for spec in self.commands(include_hidden=True):
            command_candidates.append(spec.name)
            if include_aliases:
                command_candidates.extend(spec.aliases)
        topic_candidates: list[str] = []
        for topic in self.topics(include_hidden=True):
            topic_candidates.append(topic.name)
            if include_aliases:
                topic_candidates.extend(topic.aliases)
        return suggest_targets(
            query,
            command_candidates,
            topic_candidates,
            limit=limit,
            cutoff=0.5,
        )

    def suggest(self, query: str, *, limit: int = 3) -> list[str]:
        return [item.text for item in self.suggestions(query, limit=limit)]

    def suggest_for_command(self, command: Any, option: str, *, limit: int = 3) -> list[str]:
        spec = self.get_command(command)
        if spec is None:
            return []
        names = [
            flag_name
            for flag_spec in spec.visible_flags
            for flag_name in flag_spec.names
        ]
        return _suggest_flag(option, names, limit=limit)

    # ------------------------------------------------------------------
    # Diagnostics
    # ------------------------------------------------------------------
    def snapshot(self) -> dict[str, Any]:
        """Return a JSON-serialisable snapshot of the registry contents."""
        return {
            "prog": self.prog,
            "version": self.version,
            "commands": [spec.to_dict() for spec in self.commands(include_hidden=True)],
            "topics": [topic.to_dict() for topic in self.topics(include_hidden=True)],
            "plugins": [record.to_dict() for record in self.plugins()],
        }


_DEFAULT_REGISTRY: Optional[HelpRegistry] = None
_DEFAULT_LOCK = threading.Lock()


def get_default_registry() -> HelpRegistry:
    """Return the process-wide registry preloaded with built-ins."""
    global _DEFAULT_REGISTRY
    if _DEFAULT_REGISTRY is None:
        with _DEFAULT_LOCK:
            if _DEFAULT_REGISTRY is None:
                _DEFAULT_REGISTRY = HelpRegistry.with_builtins()
    return _DEFAULT_REGISTRY


def reset_default_registry() -> None:
    """Drop the cached default registry (mainly for tests/integration)."""
    global _DEFAULT_REGISTRY
    with _DEFAULT_LOCK:
        _DEFAULT_REGISTRY = None


def register_command(
    spec: Union[CommandSpec, Mapping[str, Any]],
    *,
    plugin: Optional[str] = None,
    replace: bool = False,
    registry: Optional[HelpRegistry] = None,
) -> CommandSpec:
    """Register a command on the default registry (or *registry*)."""
    target = registry if registry is not None else get_default_registry()
    return target.register_command(spec, plugin=plugin, replace=replace)


def register_topic(
    topic: Union[TopicSpec, Mapping[str, Any]],
    *,
    plugin: Optional[str] = None,
    replace: bool = False,
    registry: Optional[HelpRegistry] = None,
) -> TopicSpec:
    """Register a topic on the default registry (or *registry*)."""
    target = registry if registry is not None else get_default_registry()
    return target.register_topic(topic, plugin=plugin, replace=replace)


def register_plugin(
    name: str,
    *,
    commands: Sequence[Union[CommandSpec, Mapping[str, Any]]] = (),
    topics: Sequence[Union[TopicSpec, Mapping[str, Any]]] = (),
    version: str = "",
    description: str = "",
    replace: bool = False,
    registry: Optional[HelpRegistry] = None,
) -> PluginHandle:
    """Register a plugin help bundle on the default registry (or *registry*)."""
    target = registry if registry is not None else get_default_registry()
    return target.register_plugin(
        name,
        commands=commands,
        topics=topics,
        version=version,
        description=description,
        replace=replace,
    )
