"""Plugin command registration helpers for ``qwan-plugin/1`` contributions.

Manifests declare ``[contributes]`` commands and actions.  Registration is
local and synchronous; no plugin code is imported or executed here.  Execution
is delegated to the host through :func:`request_action` so the palette remains
inspectable and safe to render headlessly.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence

from .models import GROUP_ORDER, ArgumentSpec, PaletteCommand
from .registry import StudioPaletteRegistry, normalize_plugin_command, request_action


def _stable_slug(text: str) -> str:
    cleaned = "".join(ch if (ch.isalnum() or ch in "-_") else "-" for ch in str(text).strip().lower())
    return "-".join(part for part in cleaned.split("-") if part)


def command_from_manifest_command(
    plugin_id: str,
    item: Mapping[str, Any],
    *,
    route: str = "",
) -> PaletteCommand:
    """Convert a manifest ``[contributes].commands`` entry to a palette command."""

    name = str(item.get("name", "")).strip()
    if not name:
        raise ValueError("plugin manifest command is missing a name")
    summary = str(item.get("summary", "") or item.get("description", "")).strip()
    aliases_raw = item.get("aliases") or ()
    aliases = tuple(str(alias).strip() for alias in aliases_raw if str(alias).strip())
    command_id = f"{plugin_id}:{_stable_slug(name)}"
    keywords = tuple(
        part for part in (plugin_id, name, summary) if part
    )
    execute = item.get("execute")
    if not callable(execute):
        execute = lambda ctx, values, cid=command_id: request_action(ctx, cid, values)
    return PaletteCommand(
        id=command_id,
        title=str(item.get("title") or name).strip(),
        group=str(item.get("group") or "Plugins"),
        description=summary or f"Plugin command from {plugin_id}.",
        keys=tuple(item.get("keys") or ()),
        keywords=keywords,
        aliases=aliases + (f"{plugin_id}.{_stable_slug(name)}",),
        route=str(item.get("route") or route or ""),
        enabled=bool(item.get("enabled", True)),
        disabled_reason=str(item.get("disabled_reason") or ("disabled" if not item.get("enabled", True) else "")),
        destructive=bool(item.get("destructive", False)),
        confirm=item.get("confirm"),
        arguments=tuple(item.get("arguments") or ()),
        execute=execute,
        source="plugin",
        plugin=plugin_id,
        cli_hint=str(item.get("cli_hint") or f"qwan {plugin_id} {name}"),
    )


def command_from_manifest_action(
    plugin_id: str,
    item: Mapping[str, Any],
) -> PaletteCommand:
    """Convert a manifest ``[contributes].actions`` entry to a palette command."""

    raw_id = str(item.get("id", "")).strip()
    if not raw_id:
        raise ValueError("plugin manifest action is missing an id")
    slug = _stable_slug(raw_id.replace(".", "-"))
    command_id = f"{plugin_id}:{slug}"
    title = str(item.get("title") or raw_id).strip()
    screen = str(item.get("screen") or "").strip()
    description = str(item.get("description") or f"Open {title}.")
    aliases = [raw_id]
    if raw_id.startswith("view."):
        aliases.append(f"go.{slug}")

    def _execute(ctx: Any, values: Optional[Mapping[str, Any]] = None) -> Any:
        if screen:
            navigate = getattr(ctx, "navigate", None)
            if callable(navigate):
                try:
                    if navigate(screen):
                        return True
                except Exception:
                    pass
        return request_action(ctx, command_id, values)

    return PaletteCommand(
        id=command_id,
        title=title,
        group="Plugins",
        description=description,
        keys=tuple(item.get("keys") or ()),
        keywords=(plugin_id, raw_id, screen or "action"),
        aliases=tuple(aliases),
        route=screen,
        enabled=bool(item.get("enabled", True)),
        disabled_reason=str(item.get("disabled_reason") or ""),
        destructive=bool(item.get("destructive", False)),
        confirm=item.get("confirm"),
        arguments=tuple(item.get("arguments") or ()),
        execute=_execute,
        source="plugin",
        plugin=plugin_id,
    )


def commands_from_manifest(
    plugin_id: str,
    contributions: Mapping[str, Any],
) -> list[PaletteCommand]:
    """Build palette commands from a manifest ``[contributes]`` mapping."""

    plugin = str(plugin_id).strip()
    if not plugin:
        raise ValueError("plugin id must not be empty")
    out: list[PaletteCommand] = []
    for item in contributions.get("commands") or ():
        if not isinstance(item, Mapping):
            raise ValueError("manifest command entries must be tables")
        out.append(command_from_manifest_command(plugin, item))
    for item in contributions.get("actions") or ():
        if not isinstance(item, Mapping):
            raise ValueError("manifest action entries must be tables")
        out.append(command_from_manifest_action(plugin, item))
    return out


def register_manifest_contributions(
    target: Any,
    plugin_id: str,
    contributions: Mapping[str, Any],
) -> list[PaletteCommand]:
    """Register manifest commands/actions on a registry or palette controller.

    ``target`` may be a :class:`StudioPaletteRegistry` or a
    ``PaletteController`` (which owns a registry).  Registration is atomic.
    """

    commands = commands_from_manifest(plugin_id, contributions)
    if hasattr(target, "register_plugin_commands") and not isinstance(
        target, StudioPaletteRegistry
    ):
        return target.register_plugin_commands(plugin_id, commands)
    if isinstance(target, StudioPaletteRegistry):
        return target.register_plugin_commands(plugin_id, commands)
    raise TypeError("target must be StudioPaletteRegistry or PaletteController")


def register_callable_commands(
    registry: StudioPaletteRegistry,
    plugin_id: str,
    commands: Mapping[str, Callable[..., Any]],
    *,
    group: str = "Plugins",
) -> list[PaletteCommand]:
    """Register ``{name: callable}`` contributions under ``plugin:name`` ids.

    A callable may accept ``(context, values)``, ``(context,)`` or no args.
    The title is derived from the name when no metadata is provided.
    """

    plugin = str(plugin_id).strip()
    if not plugin:
        raise ValueError("plugin id must not be empty")
    group_name = group if group in GROUP_ORDER else "Plugins"
    normalized: list[PaletteCommand] = []
    for name, callback in commands.items():
        if not callable(callback):
            raise TypeError(f"plugin command {name!r} is not callable")
        slug = _stable_slug(name)
        if not slug:
            raise ValueError(f"plugin command name {name!r} is invalid")
        title = " ".join(part.capitalize() for part in slug.split("-"))
        normalized.append(
            PaletteCommand(
                id=f"{plugin}:{slug}",
                title=title,
                group=group_name,
                description=f"Plugin command {slug} from {plugin}.",
                keywords=(plugin, slug),
                aliases=(f"{plugin}.{slug}",),
                execute=callback,
                source="plugin",
                plugin=plugin,
            )
        )
    if not normalized:
        return []
    return registry.register_plugin_commands(plugin, normalized)


@dataclass
class PluginLoadState:
    """Observable plugin-command loading status for palette loading state."""

    loading: bool = False
    plugin: str = ""
    error: str = ""
    loaded: int = 0

    def label(self) -> str:
        if self.loading:
            return f"Loading commands from plugin {self.plugin}…"
        if self.error:
            return f"Plugin {self.plugin} commands unavailable: {self.error}"
        return ""


def load_plugin_commands(
    controller: Any,
    plugin_id: str,
    provider: Callable[[], Iterable[Any]],
) -> PluginLoadState:
    """Load a trusted plugin contribution with loading/error state handling.

    The palette remains usable if the provider raises; the error is captured
    in the returned state and surfaced as a status message rather than
    crashing or wedging the list.
    """

    plugin = str(plugin_id).strip()
    state = PluginLoadState(loading=True, plugin=plugin)
    controller.set_plugin_loading(True, state.label())
    try:
        raw = list(provider())
        commands = []
        for item in raw:
            if isinstance(item, PaletteCommand):
                commands.append(item)
            elif isinstance(item, Mapping):
                commands.append(normalize_plugin_command(plugin, item))
            elif callable(item):
                title = getattr(item, "__name__", "command")
                commands.append(
                    {
                        "id": f"{plugin}:{_stable_slug(title)}",
                        "title": " ".join(p.capitalize() for p in _stable_slug(title).split("-")),
                        "group": "Plugins",
                        "execute": item,
                    }
                )
            else:
                raise TypeError("plugin command provider returned an unsupported item")
        registered = controller.register_plugin_commands(plugin, commands)
        state.loaded = len(registered)
    except Exception as exc:
        state.error = str(exc)
        controller.cancel_pending()
        try:
            controller.context.notify(
                f"Plugin {plugin} commands unavailable", str(exc)
            )
        except Exception:
            pass
    finally:
        state.loading = False
        controller.set_plugin_loading(False)
    return state


__all__ = [
    "PluginLoadState",
    "command_from_manifest_action",
    "command_from_manifest_command",
    "commands_from_manifest",
    "load_plugin_commands",
    "register_callable_commands",
    "register_manifest_contributions",
]
