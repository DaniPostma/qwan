"""Plain-text and Rich fallback renderers for the settings model.

These renderers never require Textual, so non-TTY environments, CI output and
the ``--plain`` standalone mode can still inspect and export settings.
"""

from __future__ import annotations

from typing import Any, Iterable, Optional

from .config import (
    SOURCE_LABELS,
    SettingsManager,
    ValueResolution,
)
from .keymap import KEYMAP_ACTIONS
from .schema import SettingField, SettingKind
from .theme import preview_lines, resolve_theme


def source_badge(source: str) -> str:
    return SOURCE_LABELS.get(source, source.upper())


def value_text(manager: SettingsManager, field: SettingField, *, use_pending: bool = True) -> str:
    if use_pending:
        if manager.is_invalid(field.key):
            return f"! {manager.pending_text(field.key)}"
        value = manager.pending_value(field.key)
    else:
        value = manager.effective_value(field.key)
    return field.format_value(value)


def render_field_plain(manager: SettingsManager, field: SettingField, *, show_layers: bool = True) -> str:
    res = manager.resolution(field.key)
    badge = source_badge(res.source)
    dirty = "*" if manager.is_dirty(field.key) else " "
    locked = " (locked)" if res.locked else ""
    lines = [f"{dirty} {field.label:<28} {value_text(manager, field):<24} [{badge}]{locked}"]
    error = manager.field_error(field.key)
    if error:
        lines.append(f"    ERROR: {error}")
    if show_layers and len(res.layers) > 1:
        for layer in res.layers:
            if not layer.valid:
                lines.append(f"    {layer.layer:<7} invalid: {layer.error}")
            else:
                lines.append(
                    f"    {layer.layer:<7} {field.format_value(layer.value)}  ({layer.origin})"
                )
    return "\n".join(lines)


def render_settings_plain(
    manager: SettingsManager,
    *,
    category: Optional[str] = None,
    query: str = "",
    show_layers: bool = False,
    include_keymap: bool = False,
    show_paths: bool = False,
) -> str:
    """Render settings as readable plain text (no Rich/Textual required)."""

    schema = manager.schema
    fields = schema.search(query) if query else schema.fields_for(category)
    lines: list[str] = []
    dirty = manager.dirty_count
    errors = manager.validation_errors()
    lines.append("QWAN Studio Settings")
    lines.append(
        f"Workspace: {manager.paths.workspace}  scope: {manager.target_scope}  "
        f"dirty: {dirty}  errors: {len(errors)}"
    )
    if show_paths:
        lines.append(f"User config: {manager.paths.user_path}")
        lines.append(f"Project config: {manager.paths.project_path}")
        lines.append(f"System config: {manager.paths.system_path}")
    lines.append("")
    if not fields:
        lines.append("(no matching settings)")
    for item in fields:
        if query:
            cat = schema.category(item.category)
            lines.append(f"-- {cat.title} --")
        lines.append(render_field_plain(manager, item, show_layers=show_layers))
    if include_keymap:
        lines.append("")
        lines.append("-- Keymap --")
        for action in KEYMAP_ACTIONS:
            chord = manager.pending_keybinding(action.action)
            res = manager.keymap_resolution(action.action)
            dirty_mark = "*" if manager.is_keymap_dirty(action.action) else " "
            error = manager.keymap_error_for(action.action)
            lines.append(
                f"{dirty_mark} {action.label:<26} {chord:<16} [{source_badge(res.source)}] {action.action}"
            )
            if error:
                lines.append(f"    ERROR: {error}")
    if errors:
        lines.append("")
        lines.append("Validation errors:")
        for key, message in sorted(errors.items()):
            lines.append(f"  - {key}: {message}")
    layer_errors = manager.layer_errors
    if layer_errors:
        lines.append("")
        lines.append("Config file warnings:")
        for layer, message in sorted(layer_errors.items()):
            lines.append(f"  - {layer}: {message}")
    lines.append("")
    theme_name = manager.pending_value("appearance.theme")
    accent = manager.pending_value("appearance.accent")
    reduced = bool(manager.pending_value("terminal.reduced_motion"))
    palette = resolve_theme(str(theme_name), accent=str(accent))
    lines.append("Live theme preview:")
    for preview_line in preview_lines(palette, reduced_motion=reduced):
        lines.append("  " + preview_line)
    return "\n".join(lines)


def render_layers_plain(res: ValueResolution) -> list[str]:
    """Return formatted layer stack lines for a resolution."""

    rows: list[str] = []
    for entry in res.layers:
        label = source_badge(entry.layer)
        if entry.valid:
            rows.append(f"{label:<8} {entry.value!s:<28} {entry.origin}")
        else:
            rows.append(f"{label:<8} invalid: {entry.error:<20} {entry.origin}")
    return rows


def render_settings_rich(
    manager: SettingsManager,
    *,
    category: Optional[str] = None,
    query: str = "",
) -> Any:
    """Return a Rich renderable, falling back to plain text if Rich is absent."""

    try:
        from rich.console import Group  # type: ignore
        from rich.panel import Panel  # type: ignore
        from rich.table import Table  # type: ignore
        from rich.text import Text  # type: ignore
    except Exception:  # pragma: no cover - Rich optional
        return render_settings_plain(manager, category=category, query=query)

    schema = manager.schema
    fields = schema.search(query) if query else schema.fields_for(category)
    table = Table(expand=True, show_lines=False)
    table.add_column("", width=1)
    table.add_column("Setting", style="bold", no_wrap=False)
    table.add_column("Value")
    table.add_column("Source", no_wrap=True)
    table.add_column("Status", no_wrap=True)
    for field in fields:
        res = manager.resolution(field.key)
        dirty = "*" if manager.is_dirty(field.key) else ""
        mark = Text(dirty, style="bold yellow")
        error = manager.field_error(field.key)
        status = Text(error or ("locked" if res.locked else ""), style="red" if error else "dim")
        table.add_row(
            mark,
            Text(f"{field.label}\n{field.key}", style="bold"),
            Text(value_text(manager, field)),
            Text(source_badge(res.source), style="cyan"),
            status,
        )
    header = Text(
        f"QWAN Studio Settings · dirty {manager.dirty_count} · errors {manager.validation_error_count()}",
        style="bold",
    )
    preview_palette = resolve_theme(
        str(manager.pending_value("appearance.theme")),
        accent=str(manager.pending_value("appearance.accent")),
    )
    preview = "\n".join(
        preview_lines(
            preview_palette,
            reduced_motion=bool(manager.pending_value("terminal.reduced_motion")),
        )
    )
    errors = manager.validation_errors()
    parts: list[Any] = [header, table]
    if errors:
        error_lines = "\n".join(f"{k}: {v}" for k, v in sorted(errors.items()))
        parts.append(Panel(error_lines, title="Validation", border_style="red"))
    parts.append(Panel(preview, title="Live theme preview", border_style="cyan"))
    return Group(*parts)


__all__ = [
    "render_field_plain",
    "render_layers_plain",
    "render_settings_plain",
    "render_settings_rich",
    "source_badge",
    "value_text",
]
