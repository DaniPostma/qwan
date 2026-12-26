"""Preview content construction for the command palette."""

from __future__ import annotations

import inspect
import textwrap
from typing import Any, Mapping

from .history import CommandHistory
from .models import Command, CommandContext, PreviewContent

__all__ = [
    "build_preview",
    "preview_from_value",
    "format_preview_plain",
    "command_preview_is_async",
]


class _SafeDict(dict):
    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


def command_preview_is_async(command: Command) -> bool:
    provider = command.preview
    if provider is None or isinstance(provider, (str, Mapping, PreviewContent)):
        return False
    return inspect.iscoroutinefunction(provider)


def _format_mapping(command: Command, context: CommandContext, query: str) -> dict[str, Any]:
    mapping: dict[str, Any] = {
        "name": command.name,
        "title": command.title,
        "description": command.description,
        "category": command.category,
        "tags": ", ".join(command.tags),
        "aliases": ", ".join(command.aliases),
        "usage": command.display_usage(),
        "keybinding": command.keybinding or "",
        "source": command.source,
        "plugin": command.plugin or "",
        "query": query,
        "cwd": context.cwd,
        "user": context.user,
    }
    for key, value in context.extras.items():
        mapping.setdefault(str(key), value)
    for key, value in command.metadata.items():
        mapping.setdefault(str(key), value)
    return mapping


def _safe_format(template: str, mapping: Mapping[str, Any]) -> str:
    safe = _SafeDict({str(k): v for k, v in mapping.items()})
    try:
        return template.format_map(safe)
    except (ValueError, IndexError, AttributeError, KeyError):
        return template


def _describe_renderable(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    plain = getattr(value, "plain", None)
    if isinstance(plain, str):
        return plain
    return str(value)


def preview_from_value(
    value: Any,
    command: Command,
    context: CommandContext,
    query: str = "",
) -> PreviewContent:
    """Normalise a preview provider return value into PreviewContent."""
    default_title = command.title or command.name
    if isinstance(value, PreviewContent):
        preview = value
        if not preview.title:
            preview = PreviewContent(
                title=default_title,
                subtitle=preview.subtitle,
                body=preview.body,
                metadata=preview.metadata,
                tags=preview.tags,
                actions=preview.actions,
                danger=preview.danger or command.dangerous,
                source=preview.source or command.plugin or command.source,
                renderable=preview.renderable,
                loading=preview.loading,
            )
        return preview
    if isinstance(value, str):
        return PreviewContent(
            title=default_title,
            subtitle=command.category,
            body=_safe_format(value, _format_mapping(command, context, query)),
            tags=command.tags,
            danger=command.dangerous,
            source=command.plugin or command.source,
        )
    if isinstance(value, Mapping):
        metadata_raw = value.get("metadata", {})
        metadata: list[tuple[str, str]] = []
        if isinstance(metadata_raw, Mapping):
            metadata = [(str(k), str(v)) for k, v in metadata_raw.items()]
        elif isinstance(metadata_raw, (list, tuple)):
            for item in metadata_raw:
                if isinstance(item, (list, tuple)) and len(item) == 2:
                    metadata.append((str(item[0]), str(item[1])))
        actions_raw = value.get("actions", ())
        tags_raw = value.get("tags", command.tags)
        return PreviewContent(
            title=str(value.get("title", default_title)),
            subtitle=str(value.get("subtitle", command.category)),
            body=str(value.get("body", value.get("content", ""))),
            metadata=tuple(metadata),
            tags=tuple(tags_raw) if isinstance(tags_raw, (list, tuple)) else command.tags,
            actions=tuple(actions_raw) if isinstance(actions_raw, (list, tuple)) else (),
            danger=bool(value.get("danger", command.dangerous)),
            source=str(value.get("source", command.plugin or command.source)),
            renderable=value.get("renderable"),
        )
    return PreviewContent(
        title=default_title,
        subtitle=command.category,
        body=_describe_renderable(value),
        tags=command.tags,
        danger=command.dangerous,
        source=command.plugin or command.source,
        renderable=value,
    )


def _invoke_preview_provider(
    provider: Any,
    command: Command,
    context: CommandContext,
) -> Any:
    if isinstance(provider, PreviewContent):
        return provider
    if isinstance(provider, Mapping):
        return provider
    if not callable(provider):
        return str(provider)
    call_with_context = True
    try:
        signature = inspect.signature(provider)
        params = list(signature.parameters.values())
        positional = [
            p
            for p in params
            if p.kind
            in (
                inspect.Parameter.POSITIONAL_ONLY,
                inspect.Parameter.POSITIONAL_OR_KEYWORD,
            )
        ]
        has_varargs = any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in params)
        if not positional and not has_varargs:
            call_with_context = False
        elif positional and positional[0].default is not inspect.Parameter.empty:
            call_with_context = True
    except (TypeError, ValueError):
        call_with_context = True
    if call_with_context:
        return provider(context)
    return provider()


def _default_preview(
    command: Command,
    context: CommandContext,
    query: str,
    argument_text: str,
    history: CommandHistory | None,
    now: float | None,
) -> PreviewContent:
    metadata: list[tuple[str, str]] = [("Category", command.category)]
    if command.tags:
        metadata.append(("Tags", "  ".join(f"#{tag}" for tag in command.tags)))
    if command.aliases:
        metadata.append(("Aliases", ", ".join(command.aliases)))
    if command.keybinding:
        metadata.append(("Keybinding", command.keybinding))
    metadata.append(("Usage", command.display_usage()))
    if command.params:
        param_lines = []
        for spec in command.params:
            label = spec.display_name
            if spec.choices:
                label += f"  [{', '.join(spec.choices)}]"
            desc = spec.description or ""
            if spec.default is not None and spec.default is not False and spec.default != "":
                desc = f"{desc} (default: {spec.default})".strip()
            param_lines.append(f"{label}  {desc}".strip())
        metadata.append(("Parameters", "\n".join(param_lines)))
    if command.examples:
        metadata.append(("Examples", "\n".join(command.examples)))
    if command.plugin:
        metadata.append(("Plugin", command.plugin))
    elif command.source and command.source != "core":
        metadata.append(("Source", command.source))
    if history is not None:
        entry = history.get(command.name)
        if entry is not None and entry.count > 0:
            import datetime

            try:
                when = datetime.datetime.fromtimestamp(entry.last_used).strftime("%Y-%m-%d %H:%M")
            except (OverflowError, OSError, ValueError):
                when = "unknown time"
            fail_note = f", {entry.failures} failed" if entry.failures else ""
            metadata.append(("Recent", f"used {entry.count}x, last {when}{fail_note}"))
    if command.confirmation_required:
        metadata.append(("Confirm", "required before running"))

    body_parts: list[str] = []
    if argument_text:
        body_parts.append(f"Arguments: {argument_text}")
    description = command.description or "No description provided."
    if context.cwd and "{cwd}" in description:
        description = _safe_format(description, _format_mapping(command, context, query))
    body_parts.append(description)
    if command.dangerous:
        body_parts.append("Warning: this command can modify or remove data.")
    actions = ("Enter run", "Tab preview") if command.handler is not None else ("Enter select", "Tab preview")
    return PreviewContent(
        title=command.title or command.name,
        subtitle=command.name,
        body="\n\n".join(body_parts),
        metadata=tuple(metadata),
        tags=command.tags,
        actions=actions,
        danger=command.dangerous or command.requires_confirmation,
        source=command.plugin or command.source,
    )


def build_preview(
    command: Command,
    *,
    context: CommandContext | None = None,
    query: str = "",
    argument_text: str = "",
    history: CommandHistory | None = None,
    now: float | None = None,
    allow_async: bool = False,
) -> PreviewContent:
    """Build preview content for *command*.

    String/mapping/callable providers are supported. Exceptions from a user
    provider are converted into a preview body instead of crashing the palette.
    Async providers return a ``loading=True`` placeholder unless already awaited
    by the caller (widget handles async providers separately).
    """
    ctx = context if context is not None else CommandContext()
    provider = command.preview
    if provider is not None:
        if callable(provider) and inspect.iscoroutinefunction(provider):
            if not allow_async:
                return PreviewContent(
                    title=command.title or command.name,
                    subtitle=command.name,
                    body="Loading preview…",
                    metadata=(("Category", command.category),),
                    tags=command.tags,
                    danger=command.dangerous,
                    source=command.plugin or command.source,
                    loading=True,
                )
        try:
            if isinstance(provider, str):
                template = _safe_format(provider, _format_mapping(command, ctx, query))
                rendered_body = template
                result = PreviewContent(
                    title=command.title or command.name,
                    subtitle=command.category,
                    body=rendered_body,
                    tags=command.tags,
                    danger=command.dangerous,
                    source=command.plugin or command.source,
                )
            else:
                value = _invoke_preview_provider(provider, command, ctx)
                if inspect.isawaitable(value):
                    # Caller did not await (sync path); discard coroutine cleanly.
                    close = getattr(value, "close", None)
                    if callable(close):
                        try:
                            close()
                        except Exception:
                            pass
                    return PreviewContent(
                        title=command.title or command.name,
                        subtitle=command.name,
                        body="Loading preview…",
                        metadata=(("Category", command.category),),
                        tags=command.tags,
                        danger=command.dangerous,
                        source=command.plugin or command.source,
                        loading=True,
                    )
                result = preview_from_value(value, command, ctx, query)
        except Exception as exc:  # noqa: BLE001 - preview must never crash UI
            result = PreviewContent(
                title=command.title or command.name,
                subtitle=command.category,
                body=f"Preview unavailable: {type(exc).__name__}: {exc}",
                metadata=(("Category", command.category),),
                tags=command.tags,
                danger=command.dangerous,
                source=command.plugin or command.source,
            )
        if argument_text:
            result = PreviewContent(
                title=result.title,
                subtitle=result.subtitle,
                body=f"Arguments: {argument_text}\n\n{result.body}".strip(),
                metadata=result.metadata,
                tags=result.tags,
                actions=result.actions,
                danger=result.danger,
                source=result.source,
                renderable=result.renderable,
                loading=result.loading,
            )
        return result
    return _default_preview(command, ctx, query, argument_text, history, now)


async def build_preview_async(
    command: Command,
    *,
    context: CommandContext | None = None,
    query: str = "",
    argument_text: str = "",
    history: CommandHistory | None = None,
    now: float | None = None,
) -> PreviewContent:
    """Async variant that awaits coroutine preview providers."""
    ctx = context if context is not None else CommandContext()
    provider = command.preview
    if provider is not None and inspect.iscoroutinefunction(provider):
        try:
            value = _invoke_preview_provider(provider, command, ctx)
            if inspect.isawaitable(value):
                value = await value
            result = preview_from_value(value, command, ctx, query)
        except Exception as exc:  # noqa: BLE001
            result = PreviewContent(
                title=command.title or command.name,
                subtitle=command.category,
                body=f"Preview unavailable: {type(exc).__name__}: {exc}",
                metadata=(("Category", command.category),),
                tags=command.tags,
                danger=command.dangerous,
                source=command.plugin or command.source,
            )
        if argument_text:
            result = PreviewContent(
                title=result.title,
                subtitle=result.subtitle,
                body=f"Arguments: {argument_text}\n\n{result.body}".strip(),
                metadata=result.metadata,
                tags=result.tags,
                actions=result.actions,
                danger=result.danger,
                source=result.source,
                renderable=result.renderable,
                loading=result.loading,
            )
        return result
    return build_preview(
        command,
        context=ctx,
        query=query,
        argument_text=argument_text,
        history=history,
        now=now,
    )


def format_preview_plain(
    preview: PreviewContent,
    *,
    width: int = 40,
    unicode: bool = True,
) -> str:
    """Plain-text preview rendering (used by the non-interactive fallback)."""
    width = max(16, int(width))
    sep = " · " if unicode else " | "
    lines: list[str] = []
    if preview.title:
        lines.append(preview.title[:width])
    if preview.subtitle:
        lines.append(preview.subtitle[:width])
    if preview.title or preview.subtitle:
        lines.append("-" * min(width, 40))
    for label, value in preview.metadata:
        value_lines = str(value).splitlines() or [""]
        prefix = f"{label}: "
        first = True
        for value_line in value_lines:
            wrapped = textwrap.wrap(
                value_line,
                width=max(8, width - (len(prefix) if first else 2)),
            ) or [""]
            for idx, piece in enumerate(wrapped):
                if first and idx == 0:
                    lines.append(f"{prefix}{piece}")
                else:
                    lines.append(" " * len(prefix) + piece)
            first = False
    if preview.metadata and (preview.body or preview.tags):
        lines.append("")
    if preview.body:
        for paragraph in preview.body.split("\n"):
            if paragraph.strip():
                lines.extend(textwrap.wrap(paragraph, width=width) or [""])
            else:
                lines.append("")
    if preview.tags:
        tag_line = " ".join(f"#{tag}" for tag in preview.tags)
        for chunk in textwrap.wrap(tag_line, width=width) or [tag_line]:
            lines.append(chunk)
    if preview.actions:
        lines.append("")
        lines.append(sep.join(preview.actions)[:width])
    return "\n".join(lines).rstrip()
