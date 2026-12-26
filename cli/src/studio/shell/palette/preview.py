"""Preview pane model and plain formatting for the command palette."""

from __future__ import annotations

import asyncio
from dataclasses import replace
import inspect
from typing import Any, Mapping, Optional

from .models import PaletteCommand, PaletteEntry, PreviewContent


def _command_from_entry(entry: PaletteEntry) -> Optional[PaletteCommand]:
    return entry.command


def build_preview(
    entry: Optional[PaletteEntry],
    *,
    context: Any = None,
    history: Any = None,
    command: Optional[PaletteCommand] = None,
) -> PreviewContent:
    """Build deterministic preview content for the selected palette row."""

    if entry is None and command is None:
        return PreviewContent(
            id="",
            title="No command selected",
            description="Type to filter commands, or press Esc to close.",
        )
    if command is None and entry is not None:
        command = _command_from_entry(entry)
    if entry is not None:
        command_id = entry.id
        title = entry.title
        group = entry.group_name
        description = (
            command.description
            if command is not None and command.description
            else entry.subtitle
        )
        keys = command.keys if command is not None else entry.keys
        route = command.route if command is not None else entry.route
        aliases = command.aliases if command is not None else entry.aliases
        keywords = command.keywords if command is not None else entry.keywords
        enabled = entry.enabled
        disabled_reason = entry.disabled_reason
        destructive = command.destructive if command is not None else entry.destructive
        confirm = command.confirm if command is not None else None
        arguments = command.arguments if command is not None else entry.arguments
        source = entry.source
        plugin = command.plugin if command is not None else entry.plugin
        cli_hint = command.cli_hint if command is not None else entry.cli_hint
        help_topic = command.help_topic if command is not None else ""
        custom = command.preview if command is not None else None
    else:
        assert command is not None
        command_id = command.id
        title = command.title
        group = command.group
        description = command.description
        keys = command.keys
        route = command.route
        aliases = command.aliases
        keywords = command.keywords
        enabled = command.enabled
        disabled_reason = command.disabled_reason
        destructive = command.destructive
        confirm = command.confirm
        arguments = command.arguments
        source = command.source
        plugin = command.plugin
        cli_hint = command.cli_hint
        help_topic = command.help_topic
        custom = command.preview

    metadata: dict[str, Any] = {}
    status = "Ready"
    if not enabled:
        status = f"Disabled: {disabled_reason or 'unavailable'}"
    elif destructive:
        status = "Requires confirmation"
    elif arguments:
        required = [a.name for a in arguments if a.required]
        status = (
            f"Prompts for {', '.join(required) or 'options'}"
            if required
            else "Optional arguments"
        )
    if history is not None:
        try:
            runs = history.frequency(command_id)
            if runs:
                metadata["runs"] = runs
        except Exception:
            pass
    if context is not None:
        route_active = getattr(context, "active_view", "")
        if route and route_active and route.split("/", 1)[0] == str(route_active):
            metadata["active_route"] = True
            status = "Current screen" if enabled else status

    if callable(custom):
        try:
            extra = _invoke_preview(custom, entry, command, context)
            if isinstance(extra, PreviewContent):
                return extra
            if isinstance(extra, Mapping):
                metadata.update(dict(extra))
            elif isinstance(extra, str) and extra.strip():
                description = extra.strip()
        except Exception as exc:
            metadata["preview_error"] = str(exc)

    return PreviewContent(
        id=command_id,
        title=title,
        group=group,
        description=description,
        keys=tuple(keys),
        route=route,
        aliases=tuple(aliases),
        keywords=tuple(keywords),
        enabled=enabled,
        disabled_reason=disabled_reason,
        destructive=destructive,
        confirm=confirm,
        arguments=tuple(arguments),
        source=source,
        plugin=plugin,
        cli_hint=cli_hint,
        help_topic=help_topic,
        status=status,
        metadata=metadata,
    )


def _invoke_preview(
    callback: Any,
    entry: Optional[PaletteEntry],
    command: Optional[PaletteCommand],
    context: Any,
) -> Any:
    try:
        params = inspect.signature(callback).parameters
    except (TypeError, ValueError):
        params = {}
    args: list[Any] = []
    if len(params) >= 1:
        args.append(context)
    if len(params) >= 2:
        args.append(command or entry)
    return callback(*args)


def command_preview_is_async(command: PaletteCommand) -> bool:
    return bool(command.preview is not None and inspect.iscoroutinefunction(command.preview))


async def build_preview_async(
    entry: Optional[PaletteEntry],
    *,
    context: Any = None,
    history: Any = None,
) -> PreviewContent:
    """Async preview builder for plugin commands with coroutine previews."""

    command = entry.command if entry is not None else None
    if entry is None or command is None or command.preview is None:
        return build_preview(entry, context=context, history=history)
    if inspect.iscoroutinefunction(command.preview):
        try:
            params = inspect.signature(command.preview).parameters
            args: list[Any] = []
            if len(params) >= 1:
                args.append(context)
            if len(params) >= 2:
                args.append(command)
            result = await command.preview(*args)
            if isinstance(result, PreviewContent):
                return result
            base = build_preview(entry, context=context, history=history)
            if isinstance(result, Mapping):
                merged = dict(base.metadata)
                merged.update(dict(result))
                return replace(base, metadata=merged)
            if isinstance(result, str) and result.strip():
                return replace(base, description=result.strip())
            return base
        except Exception as exc:
            base = build_preview(entry, context=context, history=history)
            return replace(
                base,
                status="Preview unavailable",
                metadata={**dict(base.metadata), "preview_error": str(exc)},
            )
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(
        None, lambda: build_preview(entry, context=context, history=history)
    )


def format_preview_plain(
    preview: PreviewContent,
    *,
    width: int = 40,
    ascii_only: bool = False,
) -> list[str]:
    """Format preview content as plain lines bounded by *width*."""

    width = max(16, int(width))
    lines: list[str] = []
    lead = "!" if ascii_only else "◇"
    lines.append(_fit(f"{lead} {preview.title}", width))
    if preview.group:
        lines.append(_fit(f"  {preview.group}", width))
    lines.append("")
    description = preview.description or "No description provided."
    for chunk in _wrap(description, max(10, width - 2)):
        lines.append(_fit(f"  {chunk}", width))
    if preview.status:
        lines.append("")
        lines.append(_fit(f"  Status: {preview.status}", width))
    if preview.disabled_reason and not preview.enabled:
        lines.append(_fit(f"  Disabled: {preview.disabled_reason}", width))
    if preview.keys:
        lines.append("")
        lines.append(_fit("  Keys", width))
        for key in preview.keys:
            lines.append(_fit(f"    {_keycap(key, ascii_only)}", width))
    if preview.route:
        lines.append("")
        lines.append(_fit(f"  Route: {preview.route}", width))
    if preview.arguments:
        lines.append("")
        lines.append(_fit("  Arguments", width))
        for arg in preview.arguments:
            marker = "*" if arg.required else " "
            label = f"    {marker} {arg.name}: {arg.description or arg.kind}"
            lines.append(_fit(label, width))
            if arg.choices:
                lines.append(_fit(f"      choices: {', '.join(arg.choices)}", width))
    if preview.destructive:
        lines.append("")
        lines.append(_fit("  ! Destructive action", width))
        if preview.confirm:
            lines.append(_fit(f"    {preview.confirm}", width))
    if preview.plugin:
        lines.append("")
        lines.append(_fit(f"  Plugin: {preview.plugin}", width))
    if preview.cli_hint:
        lines.append("")
        lines.append(_fit("  CLI equivalent", width))
        for chunk in _wrap(preview.cli_hint, max(10, width - 4)):
            lines.append(_fit(f"    {chunk}", width))
    if preview.help_topic:
        lines.append(_fit(f"  Help: {preview.help_topic}", width))
    if preview.metadata.get("runs"):
        lines.append(_fit(f"  Runs: {preview.metadata['runs']}", width))
    if preview.metadata.get("preview_error"):
        lines.append(_fit(f"  Preview note: {preview.metadata['preview_error']}", width))
    return lines


def _keycap(key: str, ascii_only: bool) -> str:
    return f"[{key}]" if ascii_only else f" {key} "


def _fit(text: str, width: int) -> str:
    if width <= 1:
        return text[:width]
    if len(text) <= width:
        return text
    return text[: max(0, width - 1)] + "…"


def _wrap(text: str, width: int) -> list[str]:
    words = str(text).split()
    if not words:
        return [""]
    lines: list[str] = []
    current = words[0]
    for word in words[1:]:
        if len(current) + 1 + len(word) <= width:
            current = f"{current} {word}"
        else:
            lines.append(current)
            current = word
    lines.append(current)
    return lines


__all__ = [
    "build_preview",
    "build_preview_async",
    "command_preview_is_async",
    "format_preview_plain",
]
