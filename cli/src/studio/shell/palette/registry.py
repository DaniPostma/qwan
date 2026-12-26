"""Command registry and built-in Studio palette catalog.

Every Studio action appears here with a stable kebab id, group, effective
keys, route, safety metadata, arguments, and optional CLI parity hint.  Plugin
commands register under their plugin namespace and can be removed wholesale.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence

from .models import (
    GROUP_ORDER,
    RETRIEVAL_STATIONS,
    STUDIO_ROUTES,
    ArgumentSpec,
    PaletteCommand,
    PaletteEntry,
)


_ACTION_HANDLER_KEY = "palette_action_handler"


def _notify(ctx: Any, title: str, message: str, tone: str = "info") -> None:
    notify = getattr(ctx, "notify", None)
    if callable(notify):
        try:
            notify(title, message, tone=tone)
        except Exception:
            pass
    status = getattr(ctx, "set_status", None)
    if callable(status):
        try:
            status(message=message)
        except Exception:
            pass


def request_action(ctx: Any, action_id: str, values: Optional[Mapping[str, Any]] = None) -> Any:
    """Dispatch a host action through the context or its palette hook.

    The palette is UI-agnostic: hosts bind ``context.extra["palette_action_handler"]``
    to execute retrieval/query/job operations.  Without a handler the request
    is recorded in ``context.extra["pending_palette_action"]`` (so screens can
    consume it) and surfaced through a status message instead of failing.
    """

    payload = dict(values or {})
    extra = getattr(ctx, "extra", None)
    handler = None
    if isinstance(extra, Mapping):
        handler = extra.get(_ACTION_HANDLER_KEY) or extra.get("palette_action")
    if callable(handler):
        return handler(action_id, payload)
    invoke = getattr(ctx, "invoke", None)
    commands = getattr(ctx, "commands", None)
    if callable(invoke) and commands is not None:
        try:
            registered = commands.get(action_id)
        except Exception:
            registered = None
        if registered is not None:
            return invoke(action_id)
    if isinstance(extra, dict):
        extra["pending_palette_action"] = {"id": action_id, "arguments": payload}
    _notify(ctx, "Command queued", f"Requested {action_id}")
    return None


def _nav(route: str) -> Callable[..., Any]:
    def _execute(ctx: Any, values: Optional[Mapping[str, Any]] = None) -> Any:
        navigate = getattr(ctx, "navigate", None)
        if callable(navigate):
            return navigate(route)
        return request_action(ctx, f"route.{route}", values)

    return _execute


def _station(station: str) -> Callable[..., Any]:
    def _execute(ctx: Any, values: Optional[Mapping[str, Any]] = None) -> Any:
        extra = getattr(ctx, "extra", None)
        if isinstance(extra, dict):
            extra["pending_station"] = station
        navigate = getattr(ctx, "navigate", None)
        result = None
        if callable(navigate):
            result = navigate("retrieval")
        request_action(ctx, f"retrieval.station.{station}", {"station": station})
        return result

    return _execute


def _ctx_call(name: str, fallback_action: str) -> Callable[..., Any]:
    def _execute(ctx: Any, values: Optional[Mapping[str, Any]] = None) -> Any:
        method = getattr(ctx, name, None)
        if callable(method):
            return method()
        return request_action(ctx, fallback_action, values)

    return _execute


def _action(action_id: str) -> Callable[..., Any]:
    def _execute(ctx: Any, values: Optional[Mapping[str, Any]] = None) -> Any:
        invoke = getattr(ctx, "invoke", None)
        commands = getattr(ctx, "commands", None)
        if callable(invoke) and commands is not None:
            try:
                if commands.get(action_id) is not None:
                    return invoke(action_id)
            except Exception:
                pass
        return request_action(ctx, action_id, values)

    return _execute


def _route_with_station(route_tpl: str) -> Callable[..., Any]:
    def _execute(ctx: Any, values: Optional[Mapping[str, Any]] = None) -> Any:
        route = route_tpl
        for key, value in (values or {}).items():
            if value is not None:
                route = route.replace("{" + str(key) + "}", str(value))
        navigate = getattr(ctx, "navigate", None)
        if callable(navigate):
            return navigate(route)
        return request_action(ctx, route, values)

    return _execute


class StudioPaletteRegistry:
    """Registry of Run 4 palette commands with plugin namespacing."""

    def __init__(self, *, include_defaults: bool = True, routes: Optional[Sequence[tuple[str, str, tuple[str, ...]]]] = None) -> None:
        self._commands: dict[str, PaletteCommand] = {}
        self._order: list[str] = []
        self._plugin_ids: dict[str, set[str]] = {}
        self._routes = tuple(routes) if routes is not None else STUDIO_ROUTES
        if include_defaults:
            for command in build_builtin_commands(self._routes):
                self.register(command)

    # -- storage -----------------------------------------------------------

    def register(self, command: PaletteCommand, *, plugin: str = "") -> PaletteCommand:
        if not isinstance(command, PaletteCommand):
            raise TypeError("register expects a PaletteCommand")
        stored = command
        if plugin and not command.plugin:
            stored = replace(command, plugin=plugin)
        elif plugin and command.plugin != plugin:
            raise ValueError(
                f"command {command.id!r} declares plugin {command.plugin!r}, not {plugin!r}"
            )
        key = stored.id
        if key in self._commands:
            existing = self._commands[key]
            if existing.plugin and plugin and existing.plugin == plugin:
                self._commands[key] = stored
                return stored
            raise ValueError(f"palette command id {key!r} is already registered")
        if not key.isascii() or " " in key:
            raise ValueError(f"palette command id must be a stable kebab id: {key!r}")
        self._commands[key] = stored
        self._order.append(key)
        if stored.plugin:
            self._plugin_ids.setdefault(stored.plugin, set()).add(key)
        return stored

    def register_command(
        self,
        command_id: str,
        title: str,
        *,
        group: str = "View",
        description: str = "",
        keys: Sequence[str] = (),
        keywords: Sequence[str] = (),
        aliases: Sequence[str] = (),
        route: str = "",
        destructive: bool = False,
        confirm: Optional[str] = None,
        arguments: Sequence[ArgumentSpec] = (),
        execute: Optional[Callable[..., Any]] = None,
        enabled: bool = True,
        disabled_reason: str = "",
        cli_hint: str = "",
        plugin: str = "",
    ) -> PaletteCommand:
        command = PaletteCommand(
            id=command_id,
            title=title,
            group=group,
            description=description,
            keys=tuple(keys),
            keywords=tuple(keywords),
            aliases=tuple(aliases),
            route=route,
            destructive=destructive,
            confirm=confirm,
            arguments=tuple(arguments),
            execute=execute,
            enabled=enabled,
            disabled_reason=disabled_reason,
            cli_hint=cli_hint,
            plugin=plugin,
            source="plugin" if plugin else "studio",
        )
        return self.register(command, plugin=plugin)

    def unregister(self, command_id: str) -> bool:
        if command_id not in self._commands:
            return False
        del self._commands[command_id]
        self._order = [cid for cid in self._order if cid != command_id]
        for ids in self._plugin_ids.values():
            ids.discard(command_id)
        return True

    def unregister_plugin(self, plugin: str) -> int:
        ids = sorted(self._plugin_ids.pop(plugin, set()))
        for command_id in ids:
            self._commands.pop(command_id, None)
        if ids:
            removed = set(ids)
            self._order = [cid for cid in self._order if cid not in removed]
        return len(ids)

    def update_enabled(self, command_id: str, enabled: bool, reason: str = "") -> bool:
        command = self._commands.get(command_id)
        if command is None:
            return False
        self._commands[command_id] = command.with_enabled(enabled, reason)
        return True

    def get(self, command_id: str) -> Optional[PaletteCommand]:
        return self._commands.get(command_id)

    def all(self, *, include_disabled: bool = True) -> list[PaletteCommand]:
        values = [
            self._commands[cid]
            for cid in self._order
            if include_disabled or self._commands[cid].enabled
        ]
        rank = {name: index for index, name in enumerate(GROUP_ORDER)}
        return sorted(
            values,
            key=lambda c: (rank.get(c.group, len(rank)), c.title.lower(), c.id),
        )

    def __len__(self) -> int:
        return len(self._commands)

    def __iter__(self):
        return iter(self.all())

    # -- plugin API --------------------------------------------------------

    def register_plugin_commands(
        self,
        plugin: str,
        commands: Iterable[PaletteCommand | Mapping[str, Any]],
    ) -> list[PaletteCommand]:
        """Register all commands contributed by one trusted plugin.

        Plugin ids must be namespaced ``<plugin>:<command>``.  If any command
        fails validation the whole contribution is rolled back so a broken
        plugin cannot leave half its entries in the palette.
        """

        plugin_id = str(plugin).strip()
        if not plugin_id:
            raise ValueError("plugin id must not be empty")
        staged: list[PaletteCommand] = []
        for raw in commands:
            command = normalize_plugin_command(plugin_id, raw)
            if command.id in self._commands or any(c.id == command.id for c in staged):
                raise ValueError(
                    f"plugin {plugin_id!r} command {command.id!r} is already registered"
                )
            staged.append(command)
        registered: list[PaletteCommand] = []
        try:
            for command in staged:
                registered.append(self.register(command, plugin=plugin_id))
        except Exception:
            for command in registered:
                self.unregister(command.id)
            self._plugin_ids.pop(plugin_id, None)
            raise
        return registered

    def unregister_plugin_commands(self, plugin: str) -> int:
        return self.unregister_plugin(plugin)

    def plugin_commands(self, plugin: str) -> list[PaletteCommand]:
        ids = self._plugin_ids.get(plugin, set())
        return [self._commands[cid] for cid in self._order if cid in ids]

    # -- adapters ----------------------------------------------------------

    def entries(self, *, include_disabled: bool = True) -> list[PaletteEntry]:
        return [
            PaletteEntry.from_command(command)
            for command in self.all(include_disabled=include_disabled)
        ]


def normalize_plugin_command(
    plugin_id: str,
    raw: PaletteCommand | Mapping[str, Any],
) -> PaletteCommand:
    if isinstance(raw, PaletteCommand):
        command = raw
    elif isinstance(raw, Mapping):
        data = dict(raw)
        data.setdefault("source", "plugin")
        data.setdefault("plugin", plugin_id)
        if "id" not in data:
            raise ValueError("plugin command is missing id")
        if "arguments" in data:
            args = []
            for item in data.get("arguments") or ():
                if isinstance(item, ArgumentSpec):
                    args.append(item)
                elif isinstance(item, Mapping):
                    args.append(ArgumentSpec(**dict(item)))
                else:
                    raise ValueError("plugin argument must be an ArgumentSpec or mapping")
            data["arguments"] = tuple(args)
        for key in ("keys", "keywords", "aliases"):
            if key in data and isinstance(data[key], str):
                data[key] = (data[key],)
        allowed = {
            "id", "title", "group", "description", "keys", "keywords", "aliases",
            "enabled", "disabled_reason", "route", "destructive", "confirm",
            "arguments", "execute", "preview", "source", "plugin", "icon",
            "cli_hint", "help_topic",
        }
        unknown = set(data) - allowed
        if unknown:
            raise ValueError(f"unknown plugin command fields: {sorted(unknown)}")
        command = PaletteCommand(**data)
    else:
        raise TypeError("plugin command must be PaletteCommand or mapping")
    expected_prefix = f"{plugin_id}."
    if not command.id.startswith(expected_prefix) and not command.id.startswith(f"{plugin_id}:"):
        raise ValueError(
            f"plugin command id {command.id!r} must start with {expected_prefix!r} or {plugin_id + ':'!r}"
        )
    if command.group not in GROUP_ORDER and command.group != "Plugins":
        command = replace(command, group="Plugins")
    if not command.plugin:
        command = replace(command, plugin=plugin_id)
    if command.source == "studio":
        command = replace(command, source="plugin")
    return command


def build_builtin_commands(
    routes: Optional[Sequence[tuple[str, str, tuple[str, ...]]]] = None,
) -> list[PaletteCommand]:
    route_table = tuple(routes) if routes is not None else STUDIO_ROUTES
    commands: list[PaletteCommand] = []

    def add(
        command_id: str,
        title: str,
        group: str,
        description: str,
        *,
        keys: Sequence[str] = (),
        keywords: Sequence[str] = (),
        aliases: Sequence[str] = (),
        route: str = "",
        destructive: bool = False,
        confirm: Optional[str] = None,
        arguments: Sequence[ArgumentSpec] = (),
        execute: Optional[Callable[..., Any]] = None,
        enabled: bool = True,
        disabled_reason: str = "",
        icon: str = "",
        cli_hint: str = "",
        help_topic: str = "",
    ) -> None:
        commands.append(
            PaletteCommand(
                id=command_id,
                title=title,
                group=group,
                description=description,
                keys=tuple(keys),
                keywords=tuple(keywords),
                aliases=tuple(aliases),
                route=route,
                destructive=destructive,
                confirm=confirm,
                arguments=tuple(arguments),
                execute=execute,
                enabled=enabled,
                disabled_reason=disabled_reason,
                icon=icon,
                cli_hint=cli_hint,
                help_topic=help_topic,
            )
        )

    # -- Go (route schema) ------------------------------------------------
    route_keys = {
        "home": ("Alt-1", "g g"),
        "compiler": ("Alt-2",),
        "train": ("Alt-3",),
        "inspect": ("Alt-4",),
        "run": ("Alt-5",),
        "chat": ("Alt-6",),
        "plugins": ("Alt-7",),
        "retrieval": ("Alt-8", "g r"),
        "settings": ("Alt-9",),
        "doctor": ("g d",),
        "ingest": ("g i",),
        "index": ("g x",),
        "onboarding": (),
    }
    route_keywords = {
        "home": ("workspace", "start", "network"),
        "retrieval": ("search", "query", "hero"),
        "ingest": ("corpus", "sources", "queue"),
        "index": ("chunks", "health", "build"),
        "compiler": ("compile", "build", "spec"),
        "train": ("training", "runs", "checkpoints", "adapters"),
        "inspect": ("explorer", "model", "tensors", "graph"),
        "run": ("inference", "playground", "generate"),
        "chat": ("grounded", "citations", "conversation"),
        "doctor": ("health", "diagnostics", "checks"),
        "settings": ("knobs", "preferences", "configure"),
        "plugins": ("extensions", "packages", "trust"),
        "onboarding": ("setup", "first-run", "wizard"),
    }
    for route_id, route_title, aliases in route_table:
        add(
            f"go.{route_id}",
            f"Go: {route_title}",
            "Go",
            f"Open the {route_title} screen.",
            keys=route_keys.get(route_id, ()),
            keywords=(route_id, "go", "open", "screen") + tuple(route_keywords.get(route_id, ())),
            aliases=tuple(aliases) + (f"view.{route_id}",),
            route=route_id,
            execute=_nav(route_id),
            icon="palette" if route_id == "home" else "",
            cli_hint=f"qwan studio --route {route_id}",
            help_topic=f"screens/{route_id}",
        )

    # -- Retrieval: stations ----------------------------------------------
    station_titles = {
        "source": "Source",
        "ingest": "Ingest",
        "chunk": "Chunk",
        "index": "Index",
        "query": "Query",
        "candidates": "Candidates",
        "score": "Score",
        "rag": "RAG",
        "explain": "Explain",
    }
    station_keys = {
        "source": ("g s",),
        "ingest": ("g i",),
        "chunk": ("g c",),
        "index": ("g x",),
        "query": ("g q", "/"),
        "candidates": ("g a",),
        "score": ("g =",),
        "rag": ("g R",),
        "explain": ("g e",),
    }
    for station in RETRIEVAL_STATIONS:
        label = station_titles[station]
        add(
            f"retrieval.station.{station}",
            f"Retrieval: Go to {label}",
            "Retrieval",
            f"Focus the {label} station of the neural retrieval network.",
            keys=station_keys.get(station, ()),
            keywords=(station, "station", "network", "spine", "pipeline"),
            route="retrieval",
            execute=_station(station),
            cli_hint=f"qwan studio --route retrieval --station {station}",
            help_topic="retrieval/stations",
        )

    add("query.run", "Retrieval: Run query", "Retrieval",
        "Run a local retrieval query over the active index.",
        keys=("Enter",), keywords=("search", "ask", "run", "query"),
        route="retrieval",
        arguments=(ArgumentSpec("query", "Query text", kind="text", required=True, placeholder="alpha beta", prompt_screen="retrieval"),),
        execute=lambda ctx, values: request_action(ctx, "query.run", values),
        cli_hint="qwan query \"<text>\"", help_topic="retrieval/query")
    add("query.cancel", "Retrieval: Cancel query", "Retrieval",
        "Cancel the running local query and keep prior results.",
        keywords=("stop", "abort"), execute=lambda ctx, values: request_action(ctx, "query.cancel", values))
    add("query.rerun", "Retrieval: Rerun last query", "Retrieval",
        "Run the previous query again with current settings.",
        keywords=("repeat", "again"), execute=lambda ctx, values: request_action(ctx, "query.rerun", values))
    add("query.clear-history", "Retrieval: Clear query history", "Retrieval",
        "Remove saved local query history entries.",
        destructive=True, confirm="Clear local query history? This cannot be undone.",
        execute=lambda ctx, values: request_action(ctx, "query.clear-history", values))
    add("retrieval.add-source", "Retrieval: Add source", "Retrieval",
        "Add a local folder or file to the corpus sources.",
        keywords=("corpus", "folder", "file", "ingest"),
        route="ingest",
        arguments=(ArgumentSpec("path", "Local source path", kind="path", required=True, placeholder="/path/to/docs"),),
        execute=lambda ctx, values: request_action(ctx, "retrieval.add-source", values),
        cli_hint="qwan ingest add <path>", help_topic="retrieval/sources")
    add("retrieval.remove-source", "Retrieval: Remove source", "Retrieval",
        "Remove a source from the corpus; existing chunks stay until reindex.",
        destructive=True,
        confirm="Remove source {source}? Existing chunks remain and the index becomes stale until rebuilt.",
        arguments=(ArgumentSpec("source", "Source name or path", kind="text", required=True),),
        execute=lambda ctx, values: request_action(ctx, "retrieval.remove-source", values))
    add("retrieval.rescan-source", "Retrieval: Rescan source", "Retrieval",
        "Rescan a source for changed files.",
        arguments=(ArgumentSpec("source", "Source name or path", kind="text", required=False),),
        execute=lambda ctx, values: request_action(ctx, "retrieval.rescan-source", values))
    add("retrieval.inspect-changed", "Retrieval: Inspect changed files", "Retrieval",
        "List files changed since the last index build.",
        route="index", execute=lambda ctx, values: request_action(ctx, "retrieval.inspect-changed", values))

    # -- Retrieval: ingest queue -----------------------------------------
    for cid, title, desc, action in (
        ("ingest.start", "Retrieval: Start ingest", "Start processing queued corpus sources.", "ingest.start"),
        ("ingest.pause", "Retrieval: Pause ingest", "Pause the active ingest queue after the current item.", "ingest.pause"),
        ("ingest.resume", "Retrieval: Resume ingest", "Resume a paused ingest queue.", "ingest.resume"),
        ("ingest.retry-failed", "Retrieval: Retry failed ingest", "Retry failed ingest items only.", "ingest.retry-failed"),
        ("ingest.cancel-item", "Retrieval: Cancel queued item", "Cancel one queued ingest item gracefully.", "ingest.cancel-item"),
        ("ingest.clear-completed", "Retrieval: Clear completed ingest", "Remove completed items from the ingest queue.", "ingest.clear-completed"),
    ):
        args = (ArgumentSpec("item", "Queue item id", kind="text", required=True),) if cid == "ingest.cancel-item" else ()
        add(cid, title, "Retrieval", desc, keywords=("corpus", "queue", "sources"), route="ingest",
            arguments=args, execute=lambda ctx, values, a=action: request_action(ctx, a, values),
            cli_hint="qwan ingest status")

    # -- Retrieval: chunk ------------------------------------------------
    add("chunk.browse", "Retrieval: Browse chunks", "Retrieval",
        "Open the Index screen on the Chunks tab.", route="index",
        execute=lambda ctx, values: request_action(ctx, "chunk.browse", values))
    add("chunk.preview-span", "Retrieval: Preview chunk span", "Retrieval",
        "Preview the selected chunk span in the source document.",
        arguments=(ArgumentSpec("chunk", "Chunk id", kind="text", required=False),),
        execute=lambda ctx, values: request_action(ctx, "chunk.preview-span", values))
    add("chunk.filter-outliers", "Retrieval: Filter outlier chunks", "Retrieval",
        "Filter unusually short or long chunks for review.",
        execute=lambda ctx, values: request_action(ctx, "chunk.filter-outliers", values))
    add("chunk.edit-chunking", "Retrieval: Change chunking preset", "Retrieval",
        "Change chunking parameters; existing chunks require a rebuild.",
        destructive=True, confirm="Change chunking settings? Existing chunks stay unchanged until you rebuild the index.",
        arguments=(ArgumentSpec("preset", "Chunking preset", kind="choice", choices=("small", "balanced", "large", "custom"), required=True),),
        route="index", execute=lambda ctx, values: request_action(ctx, "chunk.edit-chunking", values))

    # -- Retrieval: index ------------------------------------------------
    add("index.build", "Retrieval: Build index", "Retrieval",
        "Build the local hybrid index from the current corpus.",
        keywords=("create", "embed", "local"), route="index",
        execute=lambda ctx, values: request_action(ctx, "index.build", values),
        cli_hint="qwan index build", help_topic="retrieval/index")
    add("index.verify", "Retrieval: Verify index integrity", "Retrieval",
        "Check index checksums and section structure.",
        keywords=("checksum", "integrity"), route="index",
        execute=lambda ctx, values: request_action(ctx, "index.verify", values))
    add("retrieval.rebuild-index", "Retrieval: Rebuild index", "Retrieval",
        "Rebuild the active local index from scratch.",
        keywords=("refresh", "reindex", "stale"), route="index", destructive=True,
        confirm="Rebuild index \"{index}\"? Existing results become stale while the rebuild runs.",
        arguments=(ArgumentSpec("index", "Index name", kind="text", required=False, default="default"),),
        execute=lambda ctx, values: request_action(ctx, "retrieval.rebuild-index", values),
        cli_hint="qwan index rebuild")
    add("index.delete", "Retrieval: Delete index", "Retrieval",
        "Permanently delete a local index and its chunks index.",
        keywords=("remove", "destroy"), route="index", destructive=True,
        confirm="Delete index \"{index}\"? This removes its chunks and cannot be undone.",
        arguments=(ArgumentSpec("index", "Index name", kind="text", required=True),),
        execute=lambda ctx, values: request_action(ctx, "index.delete", values))
    add("index.rename", "Retrieval: Rename index", "Retrieval",
        "Rename the active local index.",
        arguments=(
            ArgumentSpec("index", "Current index name", kind="text", required=True),
            ArgumentSpec("name", "New index name", kind="text", required=True),
        ), route="index", execute=lambda ctx, values: request_action(ctx, "index.rename", values))
    add("index.export-metadata", "Retrieval: Export index metadata", "Retrieval",
        "Write index metadata to a local JSON file.",
        arguments=(ArgumentSpec("path", "Output path", kind="path", required=False),),
        route="index", execute=lambda ctx, values: request_action(ctx, "index.export-metadata", values))

    # -- Retrieval: score -------------------------------------------------
    add("score.inspect", "Retrieval: Inspect score breakdown", "Retrieval",
        "Open the selected candidate's lexical, semantic, fusion, and rerank scores.",
        route="retrieval", execute=lambda ctx, values: request_action(ctx, "score.inspect", values))
    add("score.toggle-debug", "Retrieval: Toggle raw scores", "Retrieval",
        "Show or hide raw score components for the selected candidate.",
        execute=lambda ctx, values: request_action(ctx, "score.toggle-debug", values))
    add("score.copy-breakdown", "Retrieval: Copy score breakdown", "Retrieval",
        "Copy the selected candidate's score breakdown to the internal clipboard.",
        execute=lambda ctx, values: request_action(ctx, "score.copy-breakdown", values))
    add("score.view-weights", "Retrieval: Show retrieval weights", "Retrieval",
        "Show active lexical, semantic, fusion, and rerank weights and their source.",
        route="settings", execute=lambda ctx, values: request_action(ctx, "score.view-weights", values))

    # -- Retrieval: RAG ---------------------------------------------------
    add("rag.toggle", "Retrieval: Toggle RAG", "Retrieval",
        "Turn grounded answer generation on or off for the next query.",
        keywords=("grounding", "answer"), route="retrieval",
        execute=lambda ctx, values: request_action(ctx, "rag.toggle", values))
    add("rag.choose-model", "Retrieval: Choose generator model", "Retrieval",
        "Select a local generator model for grounded answers.",
        route="settings", arguments=(ArgumentSpec("model", "Local model artifact", kind="text", required=True),),
        execute=lambda ctx, values: request_action(ctx, "rag.choose-model", values))
    add("rag.regenerate", "Retrieval: Regenerate answer", "Retrieval",
        "Generate a new grounded answer from the same candidates.",
        execute=lambda ctx, values: request_action(ctx, "rag.regenerate", values))
    add("rag.stop", "Retrieval: Stop generation", "Retrieval",
        "Stop answer generation and keep the partial answer labeled as partial.",
        execute=lambda ctx, values: request_action(ctx, "rag.stop", values))
    add("rag.copy-answer", "Retrieval: Copy answer", "Retrieval",
        "Copy the grounded answer with citations to the internal clipboard.",
        execute=lambda ctx, values: request_action(ctx, "rag.copy-answer", values))
    add("rag.open-citations", "Retrieval: Open citations", "Retrieval",
        "Open the document preview for cited passages.",
        execute=lambda ctx, values: request_action(ctx, "rag.open-citations", values))

    # -- Retrieval: explain ----------------------------------------------
    add("explain.open-trace", "Retrieval: Open pipeline trace", "Retrieval",
        "Show stage timings, versions, and evidence for the latest query.",
        route="retrieval", execute=lambda ctx, values: request_action(ctx, "explain.open-trace", values))
    add("explain.copy-record", "Retrieval: Copy retrieval record", "Retrieval",
        "Copy the latest retrieval record as JSON.",
        execute=lambda ctx, values: request_action(ctx, "explain.copy-record", values))
    add("explain.export-trace", "Retrieval: Export trace", "Retrieval",
        "Export the latest trace to a local file.",
        arguments=(ArgumentSpec("path", "Output path", kind="path", required=False),),
        execute=lambda ctx, values: request_action(ctx, "explain.export-trace", values))
    add("explain.feedback", "Retrieval: Send answer feedback", "Retrieval",
        "Record local-only feedback for a candidate or answer.",
        arguments=(
            ArgumentSpec("rating", "Relevance", kind="choice", choices=("helpful", "useful", "irrelevant"), required=True),
            ArgumentSpec("reason", "Optional reason", kind="text", required=False),
        ),
        execute=lambda ctx, values: request_action(ctx, "explain.feedback", values))

    # -- Project ----------------------------------------------------------
    add("project.open", "Project: Open project", "Project",
        "Open an existing QWAN project folder.",
        arguments=(ArgumentSpec("path", "Project folder", kind="path", required=True),),
        route="home", execute=lambda ctx, values: request_action(ctx, "project.open", values),
        cli_hint="qwan studio --project <path>")
    add("project.new", "Project: New project", "Project",
        "Create a new project with qwan.json.",
        arguments=(ArgumentSpec("name", "Project name", kind="text", required=True),),
        route="onboarding", execute=lambda ctx, values: request_action(ctx, "project.new", values),
        cli_hint="qwan init")
    add("project.info", "Project: Show project info", "Project",
        "Show resolved project root, config, and active model.",
        route="home", execute=lambda ctx, values: request_action(ctx, "project.info", values),
        cli_hint="qwan info")
    add("project.recent", "Project: Recent projects", "Project",
        "Browse recently opened projects.", route="home",
        execute=lambda ctx, values: request_action(ctx, "project.recent", values))

    # -- Compile ----------------------------------------------------------
    add("compile.start", "Compile: Compile model spec", "Compile",
        "Compile the project model spec into a qbin artifact.",
        keywords=("build", "qbin", "spec"), route="compiler",
        execute=lambda ctx, values: request_action(ctx, "compile.start", values),
        cli_hint="qwan compile")
    add("compile.validate", "Compile: Validate spec", "Compile",
        "Validate the model spec without writing artifacts.",
        route="compiler", execute=lambda ctx, values: request_action(ctx, "compile.validate", values))
    add("compile.cancel", "Compile: Cancel compile", "Compile",
        "Cancel the running compile job.", route="compiler",
        execute=lambda ctx, values: request_action(ctx, "compile.cancel", values))
    add("compile.open", "Compile: Open compiler", "Compile",
        "Open pipeline stages and diagnostics.", route="compiler",
        execute=_nav("compiler"))

    # -- Train ------------------------------------------------------------
    add("train.start", "Train: Start training", "Train",
        "Start a training run from the active project config.",
        keywords=("fit", "adapter", "instant"), route="train",
        execute=lambda ctx, values: request_action(ctx, "train.start", values),
        cli_hint="qwan train")
    add("train.pause", "Train: Pause training", "Train",
        "Pause the active training run at the next safe step.", route="train",
        execute=lambda ctx, values: request_action(ctx, "train.pause", values))
    add("train.resume", "Train: Resume training", "Train",
        "Resume a paused training run.", route="train",
        execute=lambda ctx, values: request_action(ctx, "train.resume", values))
    add("train.cancel", "Train: Cancel training", "Train",
        "Cancel the active training run and keep the latest checkpoint.",
        destructive=True, confirm="Cancel the active training run? The latest checkpoint is kept.", route="train",
        execute=lambda ctx, values: request_action(ctx, "train.cancel", values))
    add("train.save-adapter", "Train: Save adapter", "Train",
        "Save the active adapter to adapters/.",
        arguments=(ArgumentSpec("name", "Adapter name", kind="text", required=True),),
        route="train", execute=lambda ctx, values: request_action(ctx, "train.save-adapter", values))
    add("train.open-runs", "Train: Open training runs", "Train",
        "Open the Train screen.", route="train", execute=_nav("train"))

    # -- Inspect ----------------------------------------------------------
    for cid, title, desc, tab in (
        ("inspect.model", "Inspect: Model overview", "Inspect model metadata and sections.", "overview"),
        ("inspect.tensors", "Inspect: Tensors", "Browse tensor sections and shapes.", "tensors"),
        ("inspect.graph", "Inspect: Graph", "Inspect the model graph.", "graph"),
        ("inspect.tokenizer", "Inspect: Tokenizer", "Inspect tokenizer vocabulary and merges.", "tokenizer"),
        ("inspect.index", "Inspect: Index", "Inspect index layers and chunks.", "index"),
    ):
        add(cid, title, "Inspect", desc, route="inspect",
            aliases=(f"explorer.{tab}",),
            execute=lambda ctx, values, t=tab: request_action(ctx, f"inspect.open.{t}", values),
            cli_hint="qwan inspect")
    add("inspect.compare", "Inspect: Compare models", "Inspect",
        "Compare two local model artifacts.",
        route="inspect", execute=lambda ctx, values: request_action(ctx, "inspect.compare", values))

    # -- Run --------------------------------------------------------------
    add("run.prompt", "Run: Run prompt", "Run",
        "Run an inference prompt against a local model.",
        arguments=(ArgumentSpec("prompt", "Prompt text", kind="text", required=True),),
        route="run", execute=lambda ctx, values: request_action(ctx, "run.prompt", values),
        cli_hint="qwan run")
    add("run.cancel", "Run: Cancel generation", "Run",
        "Stop the active generation.", route="run",
        execute=lambda ctx, values: request_action(ctx, "run.cancel", values))
    add("run.open", "Run: Open playground", "Run",
        "Open the prompt and generation playground.", route="run", execute=_nav("run"))

    # -- Chat -------------------------------------------------------------
    add("chat.new", "Chat: New conversation", "Chat",
        "Start a fresh grounded chat session.", route="chat",
        execute=lambda ctx, values: request_action(ctx, "chat.new", values))
    add("chat.clear", "Chat: Clear conversation", "Chat",
        "Clear the current conversation transcript locally.",
        destructive=True, confirm="Clear the current conversation? Transcript history will be removed.", route="chat",
        execute=lambda ctx, values: request_action(ctx, "chat.clear", values))
    add("chat.citations", "Chat: Show citations", "Chat",
        "Show citation sources for the latest answer.", route="chat",
        execute=lambda ctx, values: request_action(ctx, "chat.citations", values))
    add("chat.export", "Chat: Export transcript", "Chat",
        "Export the conversation to a local file.",
        arguments=(ArgumentSpec("path", "Output path", kind="path", required=False),),
        route="chat", execute=lambda ctx, values: request_action(ctx, "chat.export", values))

    # -- Plugins ----------------------------------------------------------
    add("plugins.open", "Plugins: Open plugins", "Plugins",
        "Open the plugin trust and capability manager.", route="plugins", execute=_nav("plugins"))
    add("plugins.enable", "Plugins: Enable plugin", "Plugins",
        "Enable a trusted local plugin by id.",
        arguments=(ArgumentSpec("plugin", "Plugin id", kind="text", required=True),),
        route="plugins", execute=lambda ctx, values: request_action(ctx, "plugins.enable", values),
        cli_hint="qwan plugins enable <id>")
    add("plugins.disable", "Plugins: Disable plugin", "Plugins",
        "Disable an enabled plugin by id.",
        arguments=(ArgumentSpec("plugin", "Plugin id", kind="text", required=True),),
        route="plugins", execute=lambda ctx, values: request_action(ctx, "plugins.disable", values),
        cli_hint="qwan plugins disable <id>")
    add("plugins.validate", "Plugins: Validate plugin", "Plugins",
        "Validate a local plugin manifest and package.",
        arguments=(ArgumentSpec("plugin", "Plugin id or path", kind="text", required=True),),
        route="plugins", execute=lambda ctx, values: request_action(ctx, "plugins.validate", values),
        cli_hint="qwan plugins validate <id>")
    add("plugins.doctor", "Plugins: Diagnose plugins", "Plugins",
        "Run plugin diagnostics.", route="plugins",
        execute=lambda ctx, values: request_action(ctx, "plugins.doctor", values),
        cli_hint="qwan plugins doctor")

    # -- Settings ---------------------------------------------------------
    add("settings.open", "Settings: Open settings", "Settings",
        "Browse and search all settings knobs.", route="settings", execute=_nav("settings"))
    add("settings.search", "Settings: Search knobs", "Settings",
        "Open Settings filtered to a knob query.",
        arguments=(ArgumentSpec("query", "Knob search", kind="text", required=True),),
        route="settings", execute=lambda ctx, values: request_action(ctx, "settings.search", values))
    add("settings.theme", "Settings: Choose theme", "Settings",
        "Switch the Studio theme.",
        arguments=(ArgumentSpec("theme", "Theme name", kind="choice", choices=("qwan-dark", "qwan-light", "qwan-high-contrast", "qwan-mono"), required=True),),
        route="settings", execute=lambda ctx, values: request_action(ctx, "settings.theme", values))
    add("settings.density", "Settings: Choose density", "Settings",
        "Set the Studio density mode.",
        arguments=(ArgumentSpec("density", "Density", kind="choice", choices=("comfortable", "compact", "dense", "auto"), required=True),),
        route="settings", execute=lambda ctx, values: request_action(ctx, "settings.density", values))
    add("settings.reset", "Settings: Reset settings", "Settings",
        "Reset project settings to defaults.",
        destructive=True, confirm="Reset project settings to defaults? Custom overrides in qwan.json will be removed.",
        execute=lambda ctx, values: request_action(ctx, "settings.reset", values))
    add("settings.export", "Settings: Export settings", "Settings",
        "Export the effective settings to a local JSON file.",
        arguments=(ArgumentSpec("path", "Output path", kind="path", required=False),),
        execute=lambda ctx, values: request_action(ctx, "settings.export", values))

    # -- View / global controls ------------------------------------------
    add("view.theme-cycle", "View: Cycle theme", "View",
        "Cycle through built-in and trusted themes (session only).",
        keys=("F2",), keywords=("appearance", "dark", "light"), aliases=("theme.cycle",),
        execute=_ctx_call("cycle_theme", "view.theme-cycle"))
    add("view.density", "View: Density", "View",
        "Cycle density between comfortable, compact, and dense.",
        keys=("Ctrl-Y",), keywords=("spacing", "compact", "dense"),
        execute=lambda ctx, values: request_action(ctx, "view.density", values))
    add("view.sidebar", "View: Toggle sidebar", "View",
        "Expand, collapse, or hide the sidebar.",
        keys=("Ctrl-B",), keywords=("nav", "sidebar"), aliases=("sidebar.toggle",),
        execute=_ctx_call("toggle_sidebar", "sidebar.toggle"))
    add("view.context", "View: Toggle context panel", "View",
        "Show or hide the right context panel.",
        keys=("Ctrl-\\",), keywords=("inspector", "panel"), aliases=("context.toggle",),
        execute=_ctx_call("toggle_context", "context.toggle"))
    add("view.refresh", "View: Refresh screen", "View",
        "Re-query the current screen service, preserving selection and focus.",
        keys=("Ctrl-R",), keywords=("reload", "refresh"), aliases=("screen.refresh",),
        execute=_ctx_call("refresh_screen", "screen.refresh"))
    add("view.redraw", "View: Redraw screen", "View",
        "Force a full repaint of the terminal UI.",
        keys=("Ctrl-L",), keywords=("repaint", "corrupt"), aliases=("screen.redraw",),
        execute=_ctx_call("redraw_screen", "screen.redraw"))
    add("view.notifications", "View: Notifications", "View",
        "Open notification history with errors, warnings, and toasts.",
        keys=("F8",), keywords=("toasts", "errors", "history"), aliases=("notifications.toggle",),
        execute=lambda ctx, values: request_action(ctx, "notifications.toggle", values))
    add("view.command-mode", "View: Command mode", "View",
        "Open the palette in command mode prefixed with ':'.",
        keys=(":",), keywords=("colon", "palette"), aliases=("palette.command",),
        execute=lambda ctx, values: request_action(ctx, "palette.command", values))
    add("view.palette", "View: Command palette", "View",
        "Open or toggle the command palette.",
        keys=("Ctrl-K",), keywords=("search", "commands"), aliases=("palette.open",),
        execute=lambda ctx, values: request_action(ctx, "palette.open", values))
    add("view.quit", "View: Quit Studio", "View",
        "Leave the Studio shell; active jobs ask for confirmation.",
        keys=("Ctrl-Q",), keywords=("exit", "close"), aliases=("app.quit",),
        destructive=True, confirm="Leave Studio? Running jobs may be cancelled.",
        execute=_ctx_call("quit", "app.quit"))
    add("view.onboarding", "View: Replay onboarding", "View",
        "Run the six-step setup flow again.",
        keywords=("setup", "tour", "welcome"), aliases=("onboarding.restart",),
        route="onboarding", execute=_nav("onboarding"))

    # -- Help -------------------------------------------------------------
    add("help.open", "Help: Open help", "Help",
        "Open the searchable help and keybinding overlay.",
        keys=("?", "F1"), keywords=("docs", "keys", "shortcuts"),
        execute=lambda ctx, values: request_action(ctx, "help.open", values))
    add("help.keybindings", "Help: Keybindings", "Help",
        "Show effective keys after remaps for the active keymap.",
        keywords=("keys", "shortcuts", "keymap"), execute=lambda ctx, values: request_action(ctx, "help.keybindings", values))
    add("help.commands", "Help: Command reference", "Help",
        "List every palette command with description and effective keys.",
        keywords=("reference", "catalog"), execute=lambda ctx, values: request_action(ctx, "help.commands", values))
    add("help.cli", "Help: CLI equivalent", "Help",
        "Show the qwan CLI commands that mirror Studio actions.",
        keywords=("qwan", "terminal", "parity"), execute=lambda ctx, values: request_action(ctx, "help.cli", values))
    add("help.about", "Help: About Studio", "Help",
        "Show version, local-only guarantee, and environment details.",
        keywords=("version", "info", "local"), execute=lambda ctx, values: request_action(ctx, "help.about", values))
    add("help.palette-hints", "Help: Palette shortcuts", "Help",
        "Show palette navigation, mouse, and scope shortcuts.",
        keywords=("discoverability", "hints", "mouse"), execute=lambda ctx, values: request_action(ctx, "help.palette-hints", values))

    return commands


def palette_entries_from_registry(
    registry: Any,
    views: Any = None,
) -> list[PaletteEntry]:
    """Adapt the Run 3 studio shell ``CommandRegistry`` into palette entries."""

    entries: list[PaletteEntry] = []
    group_map = {
        "Screen": "Go",
        "Action": "View",
        "Build": "Compile",
    }
    for action in registry.palette_actions(include_disabled=True):
        icon = ""
        if action.id.startswith("view."):
            view_id = action.id.split(".", 1)[1]
            view = views.resolve(view_id) if views is not None else None
            icon = view.icon if view is not None else ""
        group = group_map.get(action.group, action.group)
        title = action.title
        if action.id.startswith("view.") and not title.startswith("Go: "):
            title = title if title.startswith("Go:") else f"Go: {title}"
        entries.append(
            PaletteEntry(
                id=action.id,
                title=title,
                subtitle=action.subtitle or action.description,
                group=group,
                icon=icon,
                keys=action.keys,
                keywords=action.keywords,
                enabled=action.enabled,
                dangerous=action.dangerous,
                action=action,
                source="shell",
                destructive=bool(action.dangerous),
                disabled_reason="" if action.enabled else "unavailable",
            )
        )
    return entries


def palette_commands_from_legacy() -> list[PaletteEntry]:
    """Adapt commands from the older ``shell.palette`` package if importable."""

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
            category = str(getattr(command, "category", "") or "View")
            aliases = tuple(getattr(command, "aliases", ()) or ())
            entries.append(
                PaletteEntry(
                    id=f"legacy.{command_id}",
                    title=title,
                    subtitle=description,
                    group=category if category in GROUP_ORDER else "Plugins",
                    keywords=aliases,
                    source="legacy",
                    aliases=aliases,
                )
            )
        except Exception:
            continue
    return entries


__all__ = [
    "StudioPaletteRegistry",
    "build_builtin_commands",
    "normalize_plugin_command",
    "palette_commands_from_legacy",
    "palette_entries_from_registry",
    "request_action",
]
