"""Plain-text and Rich fallback renderers for the settings browser.

Every renderer here is optional-dependency safe: the plain functions only use
the standard library, while the Rich variants emit Rich markup strings and use
``rich.markup.escape`` when Rich is installed.  Nothing imports Textual.
"""

from __future__ import annotations

import json
from typing import Any, Iterable, Optional, Sequence

from .controller import (
    ChangeRecord,
    KnobView,
    PreviewState,
    SettingsBrowserController,
)
from .knobs import KnobCatalog, KnobField, KnobKind

try:  # optional pretty-printing dependency
    from rich.markup import escape as _rich_escape
except Exception:  # pragma: no cover - Rich absent
    _rich_escape = None


def esc(value: Any) -> str:
    """Escape *value* for Rich markup when Rich is available."""

    text = str(value)
    if _rich_escape is None:
        return text
    try:
        return _rich_escape(text)
    except Exception:
        return text


def _plain_value(knob: KnobField, value: Any) -> str:
    try:
        return knob.format_value(value)
    except Exception:
        try:
            return json.dumps(value, sort_keys=True)
        except (TypeError, ValueError):
            return str(value)


def _preview(controller: SettingsBrowserController) -> PreviewState:
    return controller.preview()


# ---------------------------------------------------------------------------
# Knob help/detail
# ---------------------------------------------------------------------------
def render_knob_help_plain(
    knob: KnobField,
    view: Optional[KnobView] = None,
) -> list[str]:
    """Description, help, example, constraints and tags for one knob."""

    lines: list[str] = []
    lines.append(f"{knob.label}  [{knob.key}]")
    lines.append(
        f"Type: {knob.kind.value}"
        + (f" ({knob.schema_type})" if knob.schema_type and knob.schema_type != knob.kind.value else "")
        + f"  ·  Section: {knob.section}.{knob.group}"
    )
    description = knob.description.strip() if knob.description else ""
    if description:
        lines.append("")
        lines.append(description)
    example = knob.example
    if example is not None:
        lines.append("Example: " + _plain_value(knob, example))
    constraints = knob.hint_text()
    if constraints:
        lines.append("Constraints: " + constraints)
    if knob.tags:
        lines.append("Tags: " + ", ".join(knob.tags))
    lines.append(f"Default: {_plain_value(knob, knob.default)}")
    if view is not None:
        lines.append(f"Pending: {view.formatted}  (saved: {_plain_value(knob, view.saved)})")
        if view.error:
            lines.append("Error: " + view.error)
        if view.restart_required:
            lines.append("Restart required after changing this setting.")
    return lines


def render_knob_help_rich(
    knob: KnobField,
    view: Optional[KnobView] = None,
) -> str:
    lines: list[str] = []
    lines.append(f"[bold]{esc(knob.label)}[/bold] [dim]\\[{esc(knob.key)}][/dim]")
    meta = f"[cyan]{esc(knob.kind.value)}[/cyan] · [dim]{esc(knob.section)}.{esc(knob.group)}[/dim]"
    lines.append(meta)
    if knob.description:
        lines.append("")
        lines.append(esc(knob.description.strip()))
    if knob.example is not None:
        lines.append(f"[dim]Example:[/dim] [green]{esc(_plain_value(knob, knob.example))}[/green]")
    hints = knob.hint_text()
    if hints:
        lines.append(f"[dim]Constraints:[/dim] {esc(hints)}")
    if knob.tags:
        lines.append("[dim]Tags:[/dim] " + ", ".join(esc(tag) for tag in knob.tags))
    lines.append(f"[dim]Default:[/dim] {esc(_plain_value(knob, knob.default))}")
    if view is not None:
        lines.append(
            f"[dim]Pending:[/dim] [cyan]{esc(view.formatted)}[/cyan] "
            f"[dim](saved: {esc(_plain_value(knob, view.saved))})[/dim]"
        )
        if view.error:
            lines.append(f"[red]Error: {esc(view.error)}[/red]")
        if view.restart_required:
            lines.append("[yellow]Restart required[/yellow]")
    return "\n".join(lines)


def render_knob_plain(
    controller: SettingsBrowserController, key: Optional[str] = None
) -> str:
    selected = key or controller.selected_key
    if not selected:
        return "No knob selected."
    knob = controller.catalog.find(selected)
    if knob is None:
        return f"Unknown knob {selected!r}."
    return "\n".join(render_knob_help_plain(knob, controller.view(selected)))


def render_knob_rich(
    controller: SettingsBrowserController, key: Optional[str] = None
) -> str:
    selected = key or controller.selected_key
    if not selected:
        return "[dim]No knob selected.[/dim]"
    knob = controller.catalog.find(selected)
    if knob is None:
        return f"[red]Unknown knob {esc(selected)!r}.[/red]"
    return render_knob_help_rich(knob, controller.view(selected))


# ---------------------------------------------------------------------------
# Results, filters and status
# ---------------------------------------------------------------------------
def render_filters_plain(controller: SettingsBrowserController) -> str:
    parts: list[str] = []
    if controller.query or controller.applied_query:
        query = controller.query if controller.query != controller.applied_query else controller.applied_query
        suffix = " (pending)" if controller.search_pending else ""
        parts.append(f"query={query!r}{suffix}")
    if controller.section:
        parts.append(f"section={controller.section}")
    if controller.group:
        parts.append(f"group={controller.group}")
    if controller.tag_filters:
        parts.append("tags=" + ",".join(controller.tag_filters))
    if controller.only_favorites:
        parts.append("favorites")
    if controller.only_recent:
        parts.append("recent")
    if controller.only_dirty:
        parts.append("dirty")
    if controller.only_invalid:
        parts.append("invalid")
    if controller.active_profile:
        parts.append(f"profile={controller.active_profile}")
    if controller.active_preset:
        parts.append(f"preset={controller.active_preset}")
    return "Filters: " + ("; ".join(parts) if parts else "(none)")


def render_status_plain(controller: SettingsBrowserController) -> str:
    errors = controller.validation_error_count()
    dirty = controller.dirty_count
    changed = controller.changed_count
    bits = [
        f"{len(controller.catalog.fields)} knobs",
        f"{controller.result_count} shown",
        f"{changed} changed from defaults",
        f"{dirty} unsaved",
        f"{errors} invalid",
    ]
    if controller.active_profile:
        bits.append(f"profile {controller.active_profile}")
    if controller.active_preset:
        bits.append(f"preset {controller.active_preset}")
    return " · ".join(bits)


def render_results_plain(
    controller: SettingsBrowserController,
    *,
    limit: Optional[int] = None,
) -> list[str]:
    lines: list[str] = []
    results = controller.results()
    if not results:
        lines.append("No settings match the current search/filter.")
        return lines
    shown = results if limit is None else results[: max(0, int(limit))]
    for index, knob in enumerate(shown, 1):
        invalid = controller.is_invalid(knob.key)
        dirty = controller.is_dirty(knob.key)
        changed = controller.is_changed_from_default(knob.key)
        marker = "!" if invalid else ("*" if dirty else ("~" if changed else " "))
        favorite = "★" if knob.key in controller.favorites else " "
        value = controller.pending_text(knob.key)
        lines.append(
            f"{index:>4}. {marker}{favorite} {knob.key}  = {value}  · {knob.label}"
        )
    if limit is not None and len(results) > len(shown):
        lines.append(f"... {len(results) - len(shown)} more result(s)")
    return lines


def render_results_rich(
    controller: SettingsBrowserController,
    *,
    limit: Optional[int] = None,
) -> str:
    results = controller.results()
    if not results:
        return "[dim]No settings match the current search/filter.[/dim]"
    shown = results if limit is None else results[: max(0, int(limit))]
    lines: list[str] = []
    for index, knob in enumerate(shown, 1):
        invalid = controller.is_invalid(knob.key)
        dirty = controller.is_dirty(knob.key)
        changed = controller.is_changed_from_default(knob.key)
        color = "red" if invalid else ("yellow" if dirty else ("green" if changed else "white"))
        marker = "!" if invalid else ("*" if dirty else ("~" if changed else " "))
        favorite = "★" if knob.key in controller.favorites else " "
        value = controller.pending_text(knob.key)
        lines.append(
            f"[dim]{index:>4}.[/dim] [{color}]{esc(marker)}{esc(favorite)} "
            f"{esc(knob.key)} = {esc(value)}[/{color}] [dim]{esc(knob.label)}[/dim]"
        )
    if limit is not None and len(results) > len(shown):
        lines.append(f"[dim]... {len(results) - len(shown)} more result(s)[/dim]")
    return "\n".join(lines)


def render_filters_rich(controller: SettingsBrowserController) -> str:
    return f"[dim]{esc(render_filters_plain(controller))}[/dim]"


def render_status_rich(controller: SettingsBrowserController) -> str:
    errors = controller.validation_error_count()
    dirty = controller.dirty_count
    changed = controller.changed_count
    invalid_part = (
        f"[red]{errors} invalid[/red]" if errors else "[green]0 invalid[/green]"
    )
    dirty_part = f"[yellow]{dirty} unsaved[/yellow]" if dirty else "[dim]0 unsaved[/dim]"
    return (
        f"{len(controller.catalog.fields)} knobs · {controller.result_count} shown · "
        f"{changed} changed from defaults · {dirty_part} · {invalid_part}"
    )


# ---------------------------------------------------------------------------
# Diff / validation / subsystem preview
# ---------------------------------------------------------------------------
def render_diff_plain(
    controller: SettingsBrowserController,
    *,
    from_saved: bool = False,
) -> list[str]:
    records: Sequence[ChangeRecord] = (
        controller.diff_from_saved() if from_saved else controller.diff_from_defaults()
    )
    if not records:
        return ["No pending changes from saved values." if from_saved else "No pending differences from defaults."]
    lines: list[str] = []
    title = "Pending changes from saved" if from_saved else "Diff from defaults"
    lines.append(f"{title} ({len(records)}):")
    for record in records:
        if not record.valid:
            lines.append(
                f"  ! {record.key}: {record.error}  (default {record.default_text})"
            )
        elif from_saved:
            lines.append(
                f"  {record.key}: {_plain_value(controller.catalog.field(record.key), record.saved)} "
                f"-> {record.formatted}  [{record.section_title}]"
            )
        else:
            lines.append(
                f"  {record.key}: {record.default_text} -> {record.formatted}  "
                f"[{record.section_title} › {record.group_title}]"
            )
    return lines


def render_diff_rich(
    controller: SettingsBrowserController,
    *,
    from_saved: bool = False,
) -> str:
    records: Sequence[ChangeRecord] = (
        controller.diff_from_saved() if from_saved else controller.diff_from_defaults()
    )
    if not records:
        message = (
            "No pending changes from saved values."
            if from_saved
            else "No pending differences from defaults."
        )
        return f"[dim]{message}[/dim]"
    lines: list[str] = []
    title = "Pending changes from saved" if from_saved else "Diff from defaults"
    lines.append(f"[bold]{esc(title)} ({len(records)})[/bold]")
    for record in records:
        if not record.valid:
            lines.append(
                f"  [red]! {esc(record.key)}: {esc(record.error)}[/red] "
                f"[dim](default {esc(record.default_text)})[/dim]"
            )
        elif from_saved:
            saved_text = _plain_value(controller.catalog.field(record.key), record.saved)
            lines.append(
                f"  [yellow]{esc(record.key)}[/yellow]: {esc(saved_text)} -> "
                f"[cyan]{esc(record.formatted)}[/cyan] [dim]\\[{esc(record.section_title)}][/dim]"
            )
        else:
            lines.append(
                f"  [yellow]{esc(record.key)}[/yellow]: {esc(record.default_text)} -> "
                f"[cyan]{esc(record.formatted)}[/cyan] "
                f"[dim]\\[{esc(record.section_title)} › {esc(record.group_title)}][/dim]"
            )
    return "\n".join(lines)


def render_errors_plain(controller: SettingsBrowserController) -> list[str]:
    errors = controller.validation_errors()
    if not errors:
        return ["No validation errors."]
    lines = [f"Validation errors ({len(errors)}):"]
    for key in sorted(errors):
        lines.append(f"  ! {key}: {errors[key]}")
    return lines


def render_errors_rich(controller: SettingsBrowserController) -> str:
    errors = controller.validation_errors()
    if not errors:
        return "[green]No validation errors.[/green]"
    lines = [f"[bold red]Validation errors ({len(errors)})[/bold red]"]
    for key in sorted(errors):
        lines.append(f"  [red]! {esc(key)}: {esc(errors[key])}[/red]")
    return "\n".join(lines)


def render_preview_plain(controller: SettingsBrowserController) -> list[str]:
    preview = _preview(controller)
    lines = list(preview.summary)
    if preview.diffs:
        lines.append("")
        lines.extend(render_diff_plain(controller))
    return lines


def render_preview_rich(controller: SettingsBrowserController) -> str:
    preview = _preview(controller)
    lines: list[str] = []
    for line in preview.summary:
        stripped = line.strip()
        if stripped.startswith("✗") or ": " in line and stripped.startswith("Selected:") and "invalid" in line:
            lines.append(f"[red]{esc(line)}[/red]")
        elif stripped.startswith("Selected:"):
            lines.append(f"[bold]{esc(line)}[/bold]")
        elif line.startswith("  "):
            lines.append(f"[dim]{esc(line)}[/dim]")
        else:
            lines.append(esc(line))
    if preview.subsystems:
        lines.append("")
        lines.append("[bold]Affected subsystems[/bold]")
        for impact in preview.subsystems:
            lines.append(
                f"  [magenta]{esc(impact.title)}[/magenta] "
                f"[dim]({impact.count} change(s))[/dim]"
            )
            for change in impact.changes[:5]:
                if change.valid:
                    lines.append(
                        f"    {esc(change.key)}: {esc(change.default_text)} -> "
                        f"[cyan]{esc(change.formatted)}[/cyan]"
                    )
                else:
                    lines.append(
                        f"    [red]{esc(change.key)}: {esc(change.error)}[/red]"
                    )
            if impact.count > 5:
                lines.append(f"    [dim]+{impact.count - 5} more[/dim]")
    if preview.diffs:
        lines.append("")
        lines.append(render_diff_rich(controller))
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Complete browser render
# ---------------------------------------------------------------------------
def render_browser_plain(
    controller: SettingsBrowserController,
    *,
    limit: int = 40,
    show_help: bool = True,
) -> str:
    lines: list[str] = []
    lines.append(f"{controller.catalog.title} ({controller.catalog.version or 'unversioned'})")
    lines.append(render_status_plain(controller))
    lines.append(render_filters_plain(controller))
    if controller.load_error:
        lines.append("Load error: " + controller.load_error)
    for warning in controller.load_warnings[:5]:
        lines.append("Warning: " + warning)
    lines.append("")
    lines.extend(render_results_plain(controller, limit=limit))
    selected = controller.selected_view()
    if selected is not None:
        lines.append("")
        lines.append("Selected setting")
        lines.append("-" * 20)
        knob = controller.catalog.field(selected.key)
        lines.extend(render_knob_help_plain(knob, selected))
        if selected.error:
            lines.append("Validation: " + selected.error)
    if show_help:
        lines.append("")
        lines.append("Diff from defaults:")
        lines.extend("  " + line for line in render_diff_plain(controller))
    if controller.validation_error_count():
        lines.append("")
        lines.extend(render_errors_plain(controller))
    if controller.last_message:
        lines.append("")
        lines.append("Message: " + controller.last_message)
    return "\n".join(lines)


def render_browser_rich(
    controller: SettingsBrowserController,
    *,
    limit: int = 40,
    show_help: bool = True,
) -> str:
    lines: list[str] = []
    lines.append(
        f"[bold]{esc(controller.catalog.title)}[/bold] "
        f"[dim]({esc(controller.catalog.version or 'unversioned')})[/dim]"
    )
    lines.append(render_status_rich(controller))
    lines.append(render_filters_rich(controller))
    if controller.load_error:
        lines.append(f"[red]Load error: {esc(controller.load_error)}[/red]")
    for warning in controller.load_warnings[:5]:
        lines.append(f"[yellow]Warning: {esc(warning)}[/yellow]")
    lines.append("")
    lines.append(render_results_rich(controller, limit=limit))
    selected = controller.selected_view()
    if selected is not None:
        lines.append("")
        lines.append("[bold]Selected setting[/bold]")
        knob = controller.catalog.field(selected.key)
        lines.append(render_knob_help_rich(knob, selected))
        if selected.error:
            lines.append(f"[red]Validation: {esc(selected.error)}[/red]")
    if show_help:
        lines.append("")
        lines.append(render_diff_rich(controller))
    if controller.validation_error_count():
        lines.append("")
        lines.append(render_errors_rich(controller))
    if controller.last_message:
        lines.append("")
        lines.append(f"[dim]Message: {esc(controller.last_message)}[/dim]")
    return "\n".join(lines)


def print_browser_plain(
    controller: SettingsBrowserController,
    *,
    limit: int = 40,
    show_help: bool = True,
) -> str:
    """Return the complete plain browser view (alias used by callers)."""

    return render_browser_plain(controller, limit=limit, show_help=show_help)


def print_browser_rich(
    controller: SettingsBrowserController,
    *,
    limit: int = 40,
    show_help: bool = True,
) -> None:
    """Print the Rich browser view using :mod:`rich.console` if available."""

    markup = render_browser_rich(controller, limit=limit, show_help=show_help)
    try:
        from rich.console import Console

        Console().print(markup)
    except Exception:
        print(render_browser_plain(controller, limit=limit, show_help=show_help))


class SettingsBrowserRenderer:
    """Small facade wrapping the module-level renderers."""

    def __init__(self, controller: SettingsBrowserController, *, rich: bool = False) -> None:
        self.controller = controller
        self.rich = rich

    def browser(self, *, limit: int = 40, show_help: bool = True) -> str:
        if self.rich:
            return render_browser_rich(self.controller, limit=limit, show_help=show_help)
        return render_browser_plain(self.controller, limit=limit, show_help=show_help)

    def knob(self, key: Optional[str] = None) -> str:
        return (
            render_knob_rich(self.controller, key)
            if self.rich
            else render_knob_plain(self.controller, key)
        )

    def results(self, *, limit: Optional[int] = None) -> str | list[str]:
        if self.rich:
            return render_results_rich(self.controller, limit=limit)
        return render_results_plain(self.controller, limit=limit)

    def diff(self, *, from_saved: bool = False) -> str | list[str]:
        if self.rich:
            return render_diff_rich(self.controller, from_saved=from_saved)
        return render_diff_plain(self.controller, from_saved=from_saved)

    def preview(self) -> str | list[str]:
        if self.rich:
            return render_preview_rich(self.controller)
        return render_preview_plain(self.controller)

    def errors(self) -> str | list[str]:
        if self.rich:
            return render_errors_rich(self.controller)
        return render_errors_plain(self.controller)

    def status(self) -> str:
        if self.rich:
            return render_status_rich(self.controller)
        return render_status_plain(self.controller)


__all__ = [
    "SettingsBrowserRenderer",
    "esc",
    "print_browser_plain",
    "print_browser_rich",
    "render_browser_plain",
    "render_browser_rich",
    "render_diff_plain",
    "render_diff_rich",
    "render_errors_plain",
    "render_errors_rich",
    "render_filters_plain",
    "render_filters_rich",
    "render_knob_help_plain",
    "render_knob_help_rich",
    "render_knob_plain",
    "render_knob_rich",
    "render_preview_plain",
    "render_preview_rich",
    "render_results_plain",
    "render_results_rich",
    "render_status_plain",
    "render_status_rich",
]
