"""Command registry with aliases, plugins, categories/tags and usage search."""

from __future__ import annotations

import importlib.metadata
import inspect
import threading
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Iterable, Iterator, Mapping, Sequence

from . import fuzzy
from .history import CommandHistory
from .models import COMMAND_CONTEXT_NAMES, Command, CommandContext, ParamSpec, SearchResult

__all__ = [
    "CommandRegistry",
    "PluginHandle",
    "PluginInfo",
    "command_from_callable",
    "ENTRY_POINT_GROUP",
]

ENTRY_POINT_GROUP = "qwan.palette_plugins"


@dataclass(frozen=True)
class PluginInfo:
    plugin_id: str
    name: str = ""
    version: str = ""
    command_names: tuple[str, ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=dict)
    loaded_from: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "command_names", tuple(self.command_names))
        object.__setattr__(self, "metadata", dict(self.metadata or {}))
        if not self.name:
            object.__setattr__(self, "name", self.plugin_id)


@dataclass
class PluginHandle:
    """Handle returned by ``CommandRegistry.register_plugin``."""

    registry: "CommandRegistry"
    plugin_id: str

    @property
    def info(self) -> PluginInfo | None:
        return self.registry.get_plugin(self.plugin_id)

    @property
    def commands(self) -> tuple[Command, ...]:
        info = self.info
        if info is None:
            return ()
        out: list[Command] = []
        for name in info.command_names:
            cmd = self.registry.get(name)
            if cmd is not None:
                out.append(cmd)
        return tuple(out)

    def unregister(self) -> bool:
        return self.registry.unregister_plugin(self.plugin_id)


def _annotation_value_type(annotation: Any, default: Any) -> str:
    if annotation is bool or isinstance(default, bool):
        return "bool"
    if annotation is int or isinstance(default, int):
        return "int"
    if annotation is float or isinstance(default, float):
        return "float"
    name = getattr(annotation, "__name__", "")
    if isinstance(annotation, str):
        name = annotation.split(".")[-1]
    if name == "bool":
        return "bool"
    if name == "int":
        return "int"
    if name == "float":
        return "float"
    return "str"


def _is_context_param(param: inspect.Parameter) -> bool:
    if param.name in COMMAND_CONTEXT_NAMES:
        return True
    annotation = param.annotation
    if annotation is CommandContext:
        return True
    if isinstance(annotation, str) and "CommandContext" in annotation:
        return True
    try:
        if annotation is not inspect.Parameter.empty and annotation.__name__ == "CommandContext":
            return True
    except Exception:
        pass
    return False


def command_from_callable(
    fn: Callable[..., Any],
    *,
    name: str | None = None,
    title: str | None = None,
    description: str | None = None,
    category: str = "General",
    tags: Sequence[str] = (),
    aliases: Sequence[str] = (),
    params: Sequence[ParamSpec] | None = None,
    **attrs: Any,
) -> Command:
    """Build a :class:`Command` from a Python callable.

    Context parameters named ``context``/``ctx``/``palette_context`` (or
    annotated as ``CommandContext``) are skipped when inferring parameters.
    Boolean parameters become flag options; other parameters become positional
    specs unless explicit ``params`` are supplied.
    """
    doc = inspect.getdoc(fn) or ""
    doc_lines = [line.strip() for line in doc.splitlines()]
    derived_title = doc_lines[0] if doc_lines and doc_lines[0] else None
    description_lines = doc_lines[1:] if len(doc_lines) > 1 else []
    derived_description = "\n".join(description_lines).strip()
    if title is None:
        title = derived_title or ""
    if description is None:
        description = derived_description or (doc if not derived_title else "")
    inferred: list[ParamSpec] = []
    if params is None:
        try:
            signature = inspect.signature(fn)
        except (TypeError, ValueError):
            signature = None
        if signature is not None:
            for p in signature.parameters.values():
                if p.kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD):
                    continue
                if _is_context_param(p):
                    continue
                if p.name.startswith("_") and p.default is not inspect.Parameter.empty:
                    continue
                default = p.default if p.default is not inspect.Parameter.empty else None
                required = p.default is inspect.Parameter.empty
                value_type = _annotation_value_type(p.annotation, default)
                if value_type == "bool":
                    inferred.append(
                        ParamSpec(
                            name=p.name,
                            kind="flag",
                            default=bool(default) if default is not None else False,
                            value_type="bool",
                        )
                    )
                else:
                    inferred.append(
                        ParamSpec(
                            name=p.name,
                            kind="positional",
                            required=required,
                            default=default,
                            value_type=value_type,
                        )
                    )
    command_name = name or getattr(fn, "__name__", "").strip()
    if not command_name:
        raise ValueError("callable has no usable __name__; pass name=")
    return Command(
        name=command_name,
        title=title or "",
        description=description or "",
        category=category,
        tags=tuple(tags),
        aliases=tuple(aliases),
        params=tuple(params) if params is not None else tuple(inferred),
        handler=fn,
        **attrs,
    )


class CommandRegistry:
    """Thread-safe registry of palette commands, aliases and plugins."""

    def __init__(self, *, history: CommandHistory | None = None) -> None:
        self._lock = threading.RLock()
        self._commands: dict[str, Command] = {}
        self._aliases: dict[str, str] = {}
        self._plugins: dict[str, PluginInfo] = {}
        self.history = history if history is not None else CommandHistory()
        self._listeners: list[Callable[[str, str], Any]] = []

    # ----------------------------------------------------------- registration
    def register(self, command: Command, *, replace: bool = False) -> Command:
        if not isinstance(command, Command):
            raise TypeError("register() expects a Command instance")
        with self._lock:
            existing = self._commands.get(command.name)
            if existing is not None and not replace:
                raise ValueError(f"command already registered: {command.name!r}")
            self._validate_aliases(command, replacing=existing)
            if existing is not None:
                for alias in existing.aliases:
                    if self._aliases.get(alias) == existing.name:
                        self._aliases.pop(alias, None)
            self._commands[command.name] = command
            for alias in command.aliases:
                if alias != command.name:
                    self._aliases[alias] = command.name
            event = "replaced" if existing is not None else "registered"
        self._notify(event, command.name)
        return command

    def register_many(
        self,
        commands: Iterable[Command],
        *,
        replace: bool = False,
    ) -> tuple[Command, ...]:
        items = list(commands)
        for item in items:
            if not isinstance(item, Command):
                raise TypeError("register_many() expects Command instances")
        with self._lock:
            snapshot_commands = dict(self._commands)
            snapshot_aliases = dict(self._aliases)
            added: list[Command] = []
            try:
                for command in items:
                    self.register(command, replace=replace)
                    added.append(command)
            except Exception:
                self._commands = snapshot_commands
                self._aliases = snapshot_aliases
                raise
        return tuple(added)

    def _validate_aliases(self, command: Command, *, replacing: Command | None) -> None:
        for alias in command.aliases:
            if alias == command.name:
                raise ValueError(f"alias {alias!r} duplicates command name")
            if alias in self._commands and alias != command.name:
                raise ValueError(f"alias {alias!r} collides with command {alias!r}")
            owner = self._aliases.get(alias)
            if owner is not None and owner != command.name:
                if replacing is not None and replacing.name == owner:
                    continue
                raise ValueError(f"alias {alias!r} already belongs to {owner!r}")

    def unregister(self, name: str, *, missing_ok: bool = False) -> bool:
        with self._lock:
            command = self._commands.pop(name, None)
            if command is None:
                if missing_ok:
                    return False
                raise KeyError(f"unknown command: {name!r}")
            for alias in command.aliases:
                if self._aliases.get(alias) == command.name:
                    self._aliases.pop(alias, None)
            removed_plugins: list[str] = []
            for plugin_id, info in list(self._plugins.items()):
                if command.name in info.command_names:
                    remaining = tuple(n for n in info.command_names if n != command.name)
                    if remaining:
                        self._plugins[plugin_id] = replace(info, command_names=remaining)
                    else:
                        self._plugins.pop(plugin_id, None)
                        removed_plugins.append(plugin_id)
        self._notify("unregistered", name)
        return True

    def command(
        self,
        name: str | Callable[..., Any] | None = None,
        **attrs: Any,
    ) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        """Decorator registering a callable as a command.

        Usage::

            @registry.command("model.inspect", category="Model", tags=("inspect",))
            async def inspect_model(model: str, context: CommandContext): ...
        """

        def decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
            replace_flag = bool(attrs.get("replace", False))
            command_attrs = {k: v for k, v in attrs.items() if k != "replace"}
            command = command_from_callable(
                fn,
                name=name if isinstance(name, str) else None,
                **command_attrs,
            )
            self.register(command, replace=replace_flag)
            return fn

        if callable(name):
            fn = name
            name = None
            return decorator(fn)  # type: ignore[return-value]
        return decorator

    # --------------------------------------------------------------- plugins
    def register_plugin(
        self,
        plugin_id: str,
        commands: Iterable[Command] | Callable[["CommandRegistry"], Any] | None = None,
        *,
        setup: Callable[["CommandRegistry"], Any] | None = None,
        name: str | None = None,
        version: str = "",
        metadata: Mapping[str, Any] | None = None,
        loaded_from: str = "",
        replace: bool = False,
    ) -> PluginHandle:
        """Atomically register a plugin's commands.

        Either pass ``commands`` (an iterable of :class:`Command`), or a
        ``setup(registry)`` callable (also accepted as ``commands`` when it is
        callable) that registers commands itself. Everything is rolled back if
        any registration fails.
        """
        plugin_id = str(plugin_id).strip()
        if not plugin_id:
            raise ValueError("plugin_id must not be empty")
        with self._lock:
            if plugin_id in self._plugins and not replace:
                raise ValueError(f"plugin already registered: {plugin_id!r}")
            snapshot_commands = dict(self._commands)
            snapshot_aliases = dict(self._aliases)
            snapshot_plugins = dict(self._plugins)
            try:
                if plugin_id in self._plugins:
                    self._unregister_plugin_locked(plugin_id)
                setup_fn: Callable[[CommandRegistry], Any] | None = setup
                command_items: list[Command] = []
                if commands is not None:
                    if callable(commands) and setup is None:
                        setup_fn = commands  # type: ignore[assignment]
                    else:
                        command_items = list(commands)  # type: ignore[arg-type]
                registered_names: list[str] = []
                if setup_fn is not None:
                    before_names = set(self._commands)
                    setup_fn(self)
                    for cmd_name in sorted(set(self._commands) - before_names):
                        cmd = self._commands[cmd_name]
                        if cmd.plugin is None:
                            cmd = cmd.with_updates(
                                plugin=plugin_id,
                                source=cmd.source if cmd.source != "core" else plugin_id,
                            )
                        else:
                            cmd = cmd.with_updates(
                                source=cmd.source if cmd.source != "core" else plugin_id,
                            )
                        self._commands[cmd_name] = cmd
                        if cmd_name not in registered_names:
                            registered_names.append(cmd_name)
                for raw in command_items:
                    if not isinstance(raw, Command):
                        raise TypeError("plugin commands must be Command instances")
                    cmd = raw
                    if cmd.name in registered_names and cmd.name in self._commands:
                        # Already registered by the setup callback.
                        continue
                    if cmd.plugin is None:
                        cmd = cmd.with_updates(
                            plugin=plugin_id,
                            source=cmd.source if cmd.source != "core" else plugin_id,
                        )
                    else:
                        cmd = cmd.with_updates(
                            plugin=cmd.plugin,
                            source=cmd.source if cmd.source != "core" else cmd.plugin,
                        )
                    if cmd.name in self._commands:
                        old = self._commands[cmd.name]
                        if replace and old.plugin in {None, plugin_id}:
                            for alias in old.aliases:
                                if self._aliases.get(alias) == cmd.name:
                                    self._aliases.pop(alias, None)
                            self._commands.pop(cmd.name, None)
                        else:
                            raise ValueError(f"command already registered: {cmd.name!r}")
                    self._validate_aliases(cmd, replacing=self._commands.get(cmd.name))
                    self._commands[cmd.name] = cmd
                    for alias in cmd.aliases:
                        if alias != cmd.name:
                            self._aliases[alias] = cmd.name
                    if cmd.name not in registered_names:
                        registered_names.append(cmd.name)
                self._plugins[plugin_id] = PluginInfo(
                    plugin_id=plugin_id,
                    name=name or plugin_id,
                    version=version,
                    command_names=tuple(registered_names),
                    metadata=dict(metadata or {}),
                    loaded_from=loaded_from,
                )
            except Exception:
                self._commands = snapshot_commands
                self._aliases = snapshot_aliases
                self._plugins = snapshot_plugins
                raise
        for cmd_name in registered_names:
            self._notify("plugin-registered", cmd_name)
        return PluginHandle(self, plugin_id)

    def plugin_command(
        self,
        plugin_id: str,
        name: str | Callable[..., Any] | None = None,
        *,
        plugin_name: str | None = None,
        plugin_version: str = "",
        **attrs: Any,
    ) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        """Decorator registering individual commands under a plugin id."""
        plugin_id = str(plugin_id).strip()
        if not plugin_id:
            raise ValueError("plugin_id must not be empty")

        def decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
            replace_flag = bool(attrs.get("replace", False))
            command_attrs = {k: v for k, v in attrs.items() if k != "replace"}
            command = command_from_callable(
                fn,
                name=name if isinstance(name, str) else None,
                plugin=plugin_id,
                **command_attrs,
            )
            with self._lock:
                self.register(command, replace=replace_flag)
                info = self._plugins.get(plugin_id)
                names = list(info.command_names) if info is not None else []
                if command.name not in names:
                    names.append(command.name)
                self._plugins[plugin_id] = PluginInfo(
                    plugin_id=plugin_id,
                    name=(info.name if info is not None else None) or plugin_name or plugin_id,
                    version=(info.version if info is not None and info.version else plugin_version),
                    command_names=tuple(names),
                    metadata=info.metadata if info is not None else {},
                    loaded_from=info.loaded_from if info is not None else "",
                )
            return fn

        if callable(name):
            fn = name
            name = None
            return decorator(fn)  # type: ignore[return-value]
        return decorator

    def _unregister_plugin_locked(self, plugin_id: str) -> bool:
        info = self._plugins.pop(plugin_id, None)
        if info is None:
            return False
        for cmd_name in info.command_names:
            command = self._commands.get(cmd_name)
            if command is None:
                continue
            if command.plugin not in {None, plugin_id}:
                continue
            self._commands.pop(cmd_name, None)
            for alias in command.aliases:
                if self._aliases.get(alias) == cmd_name:
                    self._aliases.pop(alias, None)
        return True

    def unregister_plugin(self, plugin_id: str) -> bool:
        with self._lock:
            info = self._plugins.get(plugin_id)
            removed_names = info.command_names if info is not None else ()
            removed = self._unregister_plugin_locked(plugin_id)
        if removed:
            for cmd_name in removed_names:
                self._notify("plugin-unregistered", cmd_name)
        return removed

    def get_plugin(self, plugin_id: str) -> PluginInfo | None:
        with self._lock:
            return self._plugins.get(plugin_id)

    def plugins(self) -> tuple[PluginInfo, ...]:
        with self._lock:
            return tuple(sorted(self._plugins.values(), key=lambda p: p.plugin_id))

    def load_entrypoint_plugins(
        self,
        group: str = ENTRY_POINT_GROUP,
        *,
        replace: bool = False,
    ) -> tuple[PluginInfo, ...]:
        """Load locally installed plugin entry points (no network access).

        Each entry point should resolve to a callable taking this registry, an
        object with a ``register(registry)`` method, or an iterable of
        ``Command`` objects. Failures are collected and skipped.
        """
        loaded: list[PluginInfo] = []
        try:
            entry_points = importlib.metadata.entry_points()
            if hasattr(entry_points, "select"):
                selected = entry_points.select(group=group)
            else:  # pragma: no cover - Python 3.10 compatibility
                selected = entry_points.get(group, ())
        except Exception:
            return ()
        for entry_point in selected:
            plugin_id = str(getattr(entry_point, "name", "plugin"))
            try:
                obj = entry_point.load()
                if callable(obj) and not isinstance(obj, type):
                    try:
                        handle = self.register_plugin(
                            plugin_id,
                            setup=obj,
                            loaded_from=f"entrypoint:{entry_point.value if hasattr(entry_point, 'value') else plugin_id}",
                            replace=replace,
                        )
                    except TypeError:
                        result = obj(self)
                        if isinstance(result, PluginHandle):
                            handle = result
                        else:
                            handle = self.register_plugin(
                                plugin_id,
                                commands=result,
                                loaded_from="entrypoint",
                                replace=replace,
                            )
                elif hasattr(obj, "register") and callable(obj.register):
                    handle = self.register_plugin(
                        plugin_id,
                        setup=obj.register,
                        loaded_from="entrypoint",
                        replace=replace,
                    )
                else:
                    handle = self.register_plugin(
                        plugin_id,
                        commands=obj,
                        loaded_from="entrypoint",
                        replace=replace,
                    )
                info = handle.info
                if info is not None:
                    loaded.append(info)
            except Exception:
                continue
        return tuple(loaded)

    # ---------------------------------------------------------------- lookup
    def resolve(self, name_or_alias: str) -> str | None:
        key = str(name_or_alias).strip()
        with self._lock:
            if key in self._commands:
                return key
            return self._aliases.get(key)

    def get(self, name_or_alias: str) -> Command | None:
        canonical = self.resolve(name_or_alias)
        if canonical is None:
            return None
        with self._lock:
            return self._commands.get(canonical)

    def __contains__(self, name: object) -> bool:
        return isinstance(name, str) and self.resolve(name) is not None

    def __getitem__(self, name: str) -> Command:
        command = self.get(name)
        if command is None:
            raise KeyError(name)
        return command

    def __len__(self) -> int:
        with self._lock:
            return len(self._commands)

    def __iter__(self) -> Iterator[Command]:
        return iter(self.list_commands())

    def list_commands(
        self,
        *,
        category: str | None = None,
        tag: str | None = None,
        include_hidden: bool = True,
        include_disabled: bool = False,
    ) -> tuple[Command, ...]:
        with self._lock:
            commands = sorted(self._commands.values(), key=lambda c: c.name.lower())
        out: list[Command] = []
        cat = category.strip().lower() if category else None
        tg = tag.strip().lower() if tag else None
        for command in commands:
            if command.hidden and not include_hidden:
                continue
            if not command.enabled and not include_disabled:
                continue
            if cat is not None and command.category.lower() != cat:
                continue
            if tg is not None and tg not in command.tags:
                continue
            out.append(command)
        return tuple(out)

    def all_aliases(self) -> Mapping[str, str]:
        with self._lock:
            return dict(self._aliases)

    def categories(self, *, include_hidden: bool = False) -> tuple[tuple[str, int], ...]:
        counts: dict[str, int] = {}
        for command in self.list_commands(include_hidden=include_hidden):
            counts[command.category] = counts.get(command.category, 0) + 1
        return tuple(sorted(counts.items(), key=lambda item: (item[0].lower(), item[0])))

    def tags(self, *, include_hidden: bool = False) -> tuple[tuple[str, int], ...]:
        counts: dict[str, int] = {}
        for command in self.list_commands(include_hidden=include_hidden):
            for tag in command.tags:
                counts[tag] = counts.get(tag, 0) + 1
        return tuple(sorted(counts.items(), key=lambda item: (item[0],)))

    # ---------------------------------------------------------------- search
    def search(
        self,
        query: str = "",
        *,
        limit: int = 50,
        category: str | None = None,
        tag: str | None = None,
        include_hidden: bool = False,
        context: CommandContext | None = None,
        now: float | None = None,
        extra_predicate: Callable[[Command], bool] | None = None,
        include_usage: bool = True,
        suggestion_limit: int = 5,
    ) -> SearchResult:
        with self._lock:
            commands = tuple(self._commands.values())
            history = self.history
        boost_fn: Callable[[Command], float] | None = None
        if include_usage and history is not None:
            current = history.now() if now is None else float(now)
            boost_fn = lambda cmd: history.boost(cmd.name, now=current)  # noqa: E731
        return fuzzy.search_commands(
            commands,
            query,
            limit=limit,
            score_boost=boost_fn,
            category=category,
            tag=tag,
            include_hidden=include_hidden,
            extra_predicate=extra_predicate,
            suggestion_limit=suggestion_limit,
        )

    def recent(self, limit: int = 8) -> tuple[Command, ...]:
        out: list[Command] = []
        if self.history is None:
            return ()
        for name in self.history.recent_names(limit):
            command = self.get(name)
            if command is not None and command.enabled and not command.hidden:
                out.append(command)
        return tuple(out)

    def mark_used(self, name: str, *, success: bool = True, timestamp: float | None = None) -> None:
        command = self.get(name)
        canonical = command.name if command is not None else str(name).strip()
        if canonical and self.history is not None:
            self.history.record(canonical, timestamp=timestamp, success=success)

    def stats(self) -> dict[str, Any]:
        with self._lock:
            return {
                "commands": len(self._commands),
                "aliases": len(self._aliases),
                "plugins": len(self._plugins),
                "categories": len(self.categories(include_hidden=True)),
                "history_entries": len(self.history) if self.history is not None else 0,
            }

    # ------------------------------------------------------------ subscribers
    def subscribe(self, callback: Callable[[str, str], Any]) -> Callable[[], None]:
        with self._lock:
            self._listeners.append(callback)

        def unsubscribe() -> None:
            with self._lock:
                try:
                    self._listeners.remove(callback)
                except ValueError:
                    pass

        return unsubscribe

    def _notify(self, event: str, name: str) -> None:
        with self._lock:
            listeners = list(self._listeners)
        for callback in listeners:
            try:
                callback(event, name)
            except Exception:
                continue
