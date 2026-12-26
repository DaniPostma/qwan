"""Plain-text and Rich renderers for the Studio settings view.

All renderers work without Textual or Rich; Rich is imported lazily inside
:func:`render_rich` and degrades to the plain renderer when unavailable.
"""

from __future__ import annotations

from typing import Any, Iterable, Optional, Sequence

from .impact import ImpactAnalyzer, ImpactReport
from .knobs import Knob, KnobSchema
from .navigation import SettingsViewModel
from .store import SOURCE_LABELS, SettingsStore


def source_badge(source: str) -> str:
    return SOURCE_LABELS.get(str(source), str(source).upper())


def knob_value_text(store: SettingsStore, knob: Knob, *, pending: bool = True) -> str:
    if pending:
        if store.is_invalid(knob.key):
            return f"! {store.pending_text(knob.key)}"
        value = store.pending_value(knob.key)
    else:
        value = store.effective_value(knob.key)
    return knob.format_value(value)


def _dirty_marker(store: SettingsStore, knob: Knob) -> str:
    if store.is_invalid(knob.key):
        return "!"
    if store.is_dirty(knob.key):
        return "*"
    return " "


def render_header_plain(store: SettingsStore, vm: Optional[SettingsViewModel] = None) -> str:
    schema = store.schema
    errors = store.validation_error_count()
    lines = [
        f"QWAN Studio Settings — {schema.name} v{schema.version}",
        (
            f"Workspace: {store.paths.workspace}  scope: {store.target_scope}  "
            f"knobs: {schema.knob_count}  sections: {len(schema.sections)}  "
            f"dirty: {store.dirty_count}  errors: {errors}"
        ),
        (
            f"Active profile: {store.active_profile or '(none)'}  "
            f"active preset: {store.active_preset or '(none)'}"
        ),
    ]
    if schema.declared_knob_count != schema.knob_count:
        lines.append(
            f"Schema note: file declares {schema.declared_knob_count} knobs / "
            f"{schema.declared_section_count} sections; loaded {schema.knob_count} / "
            f"{len(schema.sections)}"
        )
    if vm is not None:
        lines.append(f"Breadcrumbs: {vm.breadcrumb_text()}")
    return "\n".join(lines)


def render_tree_plain(
    store: SettingsStore,
    vm: Optional[SettingsViewModel] = None,
    *,
    show_knobs: bool = False,
) -> str:
    dirty_sections = store.dirty_sections()
    errors = store.validation_errors()
    error_sections: dict[str, int] = {}
    for key in errors:
        knob = store.schema.find(key)
        if knob is not None:
            error_sections[knob.section] = error_sections.get(knob.section, 0) + 1
    lines: list[str] = ["Sections"]
    for section in store.schema.sections:
        selected = vm is not None and vm.section == section.name
        mark = ">" if selected else " "
        flags: list[str] = []
        if dirty_sections.get(section.name):
            flags.append(f"*{dirty_sections[section.name]}")
        if error_sections.get(section.name):
            flags.append(f"!{error_sections[section.name]}")
        flag_text = ("  [" + " ".join(flags) + "]") if flags else ""
        lines.append(
            f"{mark} {section.label} ({section.name})  {section.knob_count} knobs{flag_text}"
        )
        for group in section.groups:
            group_selected = (
                vm is not None
                and vm.section == section.name
                and vm.group == group.name
            )
            gmark = ">" if group_selected else " "
            gdirty = sum(1 for knob in group.knobs if store.is_dirty(knob.key))
            gflag = f"  *{gdirty}" if gdirty else ""
            lines.append(
                f"  {gmark} {group.label} ({group.name})  {len(group.knobs)} knobs{gflag}"
            )
            if show_knobs and (selected or vm is None):
                for knob in group.knobs:
                    kselected = (
                        vm is not None and vm.knob_key == knob.key
                    )
                    kmark = ">" if kselected else " "
                    lines.append(
                        f"      {kmark} {_dirty_marker(store, knob)} {knob.key} = "
                        f"{knob_value_text(store, knob)}"
                    )
    return "\n".join(lines)


def render_knob_line(
    store: SettingsStore,
    knob: Knob,
    *,
    active: bool = False,
    show_hints: bool = False,
) -> str:
    res = store.resolution(knob.key)
    badge = source_badge(res.source)
    dirty = _dirty_marker(store, knob)
    locked = " (locked)" if res.locked else ""
    mark = ">" if active else " "
    value = knob_value_text(store, knob)
    line = (
        f"{mark} {dirty} {knob.key} = {value}  [{badge}]{locked}\n"
        f"      {knob.label}"
    )
    if knob.description:
        line += f" — {knob.description}"
    error = store.field_error(knob.key)
    if error:
        line += f"\n      ERROR: {error}"
    if show_hints:
        hints = ImpactAnalyzer(store.schema).dependency_hints(knob.key, store)
        for hint in hints:
            line += f"\n      hint ({hint.severity}): {hint.message}"
    return line


def render_section_plain(
    store: SettingsStore,
    vm: SettingsViewModel,
    *,
    limit: Optional[int] = None,
    show_hints: bool = False,
) -> str:
    schema = store.schema
    lines: list[str] = []
    if vm.has_filters:
        total = vm.visible_total()
        knobs = vm.visible_knobs(limit=limit)
        lines.append(
            f"Search results: {len(knobs)} shown of {total}"
            + (f" (query={vm.query!r})" if vm.query else "")
            + (f" (tag={vm.tag!r})" if vm.tag else "")
        )
    else:
        section = vm.section_object()
        if section is None:
            lines.append("(no section selected)")
            return "\n".join(lines)
        lines.append(f"== {section.label} ({section.name}) ==")
        if section.description:
            lines.append(section.description)
        group = vm.group_object()
        if group is not None:
            lines.append(f"-- {group.label} ({group.name}) --")
            if group.description:
                lines.append(group.description)
        knobs = vm.visible_knobs(limit=limit)
    if not knobs:
        lines.append("(no matching knobs)")
        return "\n".join(lines)
    lines.append("")
    for knob in knobs:
        lines.append(
            render_knob_line(
                store,
                knob,
                active=knob.key == vm.knob_key,
                show_hints=show_hints,
            )
        )
    if vm.has_filters and len(knobs) < vm.visible_total():
        lines.append(
            f"\n… {vm.visible_total() - len(knobs)} more result(s); narrow the search or raise --limit"
        )
    return "\n".join(lines)


def render_knob_detail_plain(
    store: SettingsStore,
    key: Optional[str],
    *,
    show_layers: bool = True,
    show_hints: bool = True,
) -> str:
    if key is None:
        return "Select a knob to inspect its constraints, layers and impact."
    knob = store.schema.find(key)
    if knob is None:
        return f"Unknown knob {key!r}"
    res = store.resolution(knob)
    section = store.schema.find_section(knob.section)
    group = None
    if section is not None:
        try:
            group = section.group(knob.group)
        except Exception:
            group = None
    lines: list[str] = [
        f"{knob.label}",
        f"{knob.key}",
        f"Section: {section.label if section else knob.section}  Group: {group.label if group else knob.group}",
    ]
    if knob.description:
        lines.append(knob.description)
    lines.append(
        f"Type: {knob.type}"
        + (f"  Default: {knob.format_value(knob.default)}" if knob.default is not None else "")
    )
    hint = knob.value_hint()
    if hint:
        lines.append(f"Constraints: {hint}")
    if knob.example is not None:
        lines.append(f"Example: {knob.format_value(knob.example)}")
    if knob.tags:
        lines.append("Tags: " + ", ".join(knob.tags))
    lines.append(f"Environment: {', '.join(res.env_names)}")
    pending = knob_value_text(store, knob)
    lines.append(
        f"Pending: {pending}  [{source_badge(res.source)}]"
        + (" (locked)" if res.locked else "")
        + ("  * dirty" if store.is_dirty(knob.key) else "")
    )
    error = store.field_error(knob.key)
    if error:
        lines.append(f"Validation error: {error}")
    if res.errors:
        lines.append("Layer warnings: " + "; ".join(res.errors))
    if show_layers:
        lines.append("Layer stack (highest first):")
        for entry in res.layers:
            if entry.valid:
                value_text = knob.format_value(entry.value)
            else:
                value_text = f"invalid: {entry.error}"
            lines.append(
                f"  {source_badge(entry.layer):<8} {value_text}  ({entry.origin})"
            )
    if show_hints:
        analyzer = ImpactAnalyzer(store.schema)
        hints = analyzer.dependency_hints(knob.key, store)
        if hints:
            lines.append("Dependency hints:")
            for item in hints:
                lines.append(f"  [{item.severity}] {item.message}")
        related = analyzer.related_knobs(knob.key, limit=8)
        if related:
            lines.append(
                "Related knobs: " + ", ".join(item.key for item in related)
            )
        report = analyzer.impact_for_changes([knob.key], store)
        if report.subsystems:
            lines.append("Affected subsystems:")
            for impact in report.subsystems:
                restart = " (restart)" if impact.restart_required else ""
                lines.append(
                    f"  {impact.title} [{impact.severity}]{restart}: {impact.reason}"
                )
    return "\n".join(lines)


def render_impact_plain(store: SettingsStore, keys: Optional[Iterable[str]] = None) -> str:
    analyzer = ImpactAnalyzer(store.schema)
    report = analyzer.preview(store, keys)
    lines: list[str] = ["Impact preview"]
    lines.append(
        f"Changed knobs: {len(report.changed_keys)}  dirty: {report.dirty_count}  "
        f"errors: {report.error_count}  restart required: {'yes' if report.restart_required else 'no'}"
    )
    if not report.changed_keys:
        lines.append("No pending changes.")
        return "\n".join(lines)
    if report.subsystems:
        lines.append("Affected subsystems:")
        for item in report.subsystems:
            restart = " · restart" if item.restart_required else ""
            lines.append(
                f"  - {item.title} [{item.severity}]{restart}: {item.reason}"
            )
            if item.knobs:
                lines.append(f"      knobs: {', '.join(item.knobs)}")
    else:
        lines.append("No subsystem impact rules matched the changed knobs.")
    if report.hints:
        lines.append("Dependency hints:")
        for hint in report.hints:
            lines.append(f"  - [{hint.severity}] {hint.key}: {hint.message}")
    return "\n".join(lines)


def render_profiles_plain(store: SettingsStore) -> str:
    lines = ["Profiles"]
    for name in store.profile_names():
        overlay = store.profile_overlay(name)
        active = " *active*" if store.active_profile == name else ""
        origin = "built-in" if overlay.builtin else "custom"
        lines.append(
            f"- {name} ({origin}){active}: {overlay.description or '(no description)'}"
        )
        if overlay.extends:
            lines.append(f"    extends: {', '.join(overlay.extends)}")
        lines.append(f"    values: {len(overlay.values)}")
        warnings = store.overlays.overlay_warnings(name, "profile")
        for warning in warnings[:5]:
            lines.append(f"    warning: {warning}")
        if len(warnings) > 5:
            lines.append(f"    … {len(warnings) - 5} more warning(s)")
    return "\n".join(lines)


def render_presets_plain(store: SettingsStore) -> str:
    lines = ["Presets"]
    for name in store.preset_names():
        overlay = store.preset_overlay(name)
        active = " *active*" if store.active_preset == name else ""
        origin = "built-in" if overlay.builtin else "custom"
        lines.append(
            f"- {name} ({origin}){active}: {overlay.description or '(no description)'}"
        )
        lines.append(f"    values: {len(overlay.values)}")
        warnings = store.overlays.overlay_warnings(name, "preset")
        for warning in warnings[:5]:
            lines.append(f"    warning: {warning}")
    return "\n".join(lines)


def render_settings_plain(
    store: SettingsStore,
    vm: Optional[SettingsViewModel] = None,
    *,
    section: Optional[str] = None,
    group: Optional[str] = None,
    knob_key: Optional[str] = None,
    query: str = "",
    tag: Optional[str] = None,
    limit: Optional[int] = None,
    show_tree: bool = True,
    show_detail: bool = True,
    show_layers: bool = False,
    show_hints: bool = False,
    show_impact: bool = True,
    show_profiles: bool = False,
    show_presets: bool = False,
    show_paths: bool = False,
) -> str:
    """Render a complete plain-text settings view."""

    model = vm or SettingsViewModel(store)
    if section:
        model.select_section(section, group=group)
    elif group and model.section:
        model.select_group(model.section, group)
    if query:
        model.set_query(query)
    if tag:
        model.set_tag(tag)
    if knob_key:
        model.select_knob(knob_key)
    lines: list[str] = [render_header_plain(store, model)]
    if show_paths:
        lines.append("Paths:")
        for name, value in store.paths.describe().items():
            lines.append(f"  {name}: {value}")
        if store.overlays.load_errors:
            lines.append(f"  overlay load errors: {store.overlays.load_errors}")
    layer_warnings = store.layer_warnings()
    if layer_warnings:
        lines.append("Layer warnings:")
        for key, message in sorted(layer_warnings.items()):
            lines.append(f"  - {key}: {message}")
    lines.append("")
    if show_tree and not model.has_filters:
        lines.append(render_tree_plain(store, model))
        lines.append("")
    lines.append(
        render_section_plain(
            store, model, limit=limit, show_hints=show_hints
        )
    )
    if show_detail:
        lines.append("")
        lines.append("-- Selected knob --")
        lines.append(
            render_knob_detail_plain(
                store,
                model.knob_key,
                show_layers=show_layers,
                show_hints=True,
            )
        )
    if show_impact:
        lines.append("")
        lines.append(render_impact_plain(store))
    if show_profiles:
        lines.append("")
        lines.append(render_profiles_plain(store))
    if show_presets:
        lines.append("")
        lines.append(render_presets_plain(store))
    errors = store.validation_errors()
    if errors:
        lines.append("")
        lines.append("Validation errors:")
        for key, message in sorted(errors.items()):
            lines.append(f"  - {key}: {message}")
    lines.append("")
    lines.append(
        "Shortcuts: Ctrl+S save · Ctrl+Z discard · Ctrl+R reset section · "
        "Ctrl+F search · Ctrl+P profiles · Ctrl+I import · Ctrl+E export"
    )
    return "\n".join(lines)


def render_rich(
    store: SettingsStore,
    vm: Optional[SettingsViewModel] = None,
    *,
    show_detail: bool = True,
    show_layers: bool = False,
    show_impact: bool = True,
    show_profiles: bool = False,
    show_presets: bool = False,
    show_paths: bool = False,
    limit: Optional[int] = None,
) -> Any:
    """Return a Rich renderable, or plain text when Rich is unavailable."""

    model = vm or SettingsViewModel(store)
    try:
        from rich.console import Group  # type: ignore
        from rich.panel import Panel  # type: ignore
        from rich.table import Table  # type: ignore
        from rich.text import Text  # type: ignore
        from rich.tree import Tree  # type: ignore
    except Exception:
        return render_settings_plain(
            store,
            model,
            show_detail=show_detail,
            show_layers=show_layers,
            show_impact=show_impact,
            show_profiles=show_profiles,
            show_presets=show_presets,
            show_paths=show_paths,
            limit=limit,
        )

    schema = store.schema
    errors = store.validation_errors()
    header = Text()
    header.append(f"{schema.name} v{schema.version}\n", style="bold")
    header.append(
        f"Workspace {store.paths.workspace} · scope {store.target_scope} · "
        f"{schema.knob_count} knobs · {len(schema.sections)} sections\n",
        style="dim",
    )
    header.append(
        f"Profile: {store.active_profile or '(none)'} · Preset: "
        f"{store.active_preset or '(none)'} · dirty: {store.dirty_count} · "
        f"errors: {len(errors)}",
        style="yellow" if store.dirty_count or errors else "green",
    )
    renderables: list[Any] = [Panel(header, title="QWAN Studio Settings", border_style="cyan")]

    tree = Tree("Sections")
    dirty_sections = store.dirty_sections()
    for section in schema.sections:
        label = f"{section.label} ({section.name}) · {section.knob_count} knobs"
        if dirty_sections.get(section.name):
            label += f" · *{dirty_sections[section.name]}"
        if model.section == section.name:
            label = f"[bold]{label}[/bold]"
        section_node = tree.add(label)
        for group in section.groups:
            gdirty = sum(1 for knob in group.knobs if store.is_dirty(knob.key))
            glabel = f"{group.label} ({group.name}) · {len(group.knobs)}"
            if gdirty:
                glabel += f" · *{gdirty}"
            if model.section == section.name and model.group == group.name:
                glabel = f"[bold]{glabel}[/bold]"
            section_node.add(glabel)
    renderables.append(Panel(tree, title="Section tree", border_style="blue"))

    knobs = model.visible_knobs(limit=limit if limit is not None else model.search_limit)
    table = Table(title=model.breadcrumb_text(), expand=True, show_lines=False)
    table.add_column("", width=1)
    table.add_column("Knob", style="bold", no_wrap=False)
    table.add_column("Value")
    table.add_column("Source", no_wrap=True)
    table.add_column("Status", no_wrap=True)
    for knob in knobs:
        res = store.resolution(knob.key)
        active = ">" if knob.key == model.knob_key else ""
        status = []
        if store.is_dirty(knob.key):
            status.append("[yellow]dirty[/yellow]")
        if store.is_invalid(knob.key):
            status.append("[red]error[/red]")
        if res.locked:
            status.append("[dim]locked[/dim]")
        value = knob_value_text(store, knob)
        if store.is_invalid(knob.key):
            value = f"[red]{value}[/red]"
        table.add_row(
            active,
            knob.key,
            value,
            source_badge(res.source),
            " ".join(status) or "[green]ok[/green]",
        )
    renderables.append(table)

    if show_detail:
        detail_text = Text(render_knob_detail_plain(
            store,
            model.knob_key,
            show_layers=show_layers,
            show_hints=True,
        ))
        renderables.append(Panel(detail_text, title="Knob detail", border_style="magenta"))
    if show_impact:
        impact_text = Text(render_impact_plain(store))
        renderables.append(Panel(impact_text, title="Impact preview", border_style="yellow"))
    if show_profiles:
        renderables.append(Panel(Text(render_profiles_plain(store)), title="Profiles", border_style="cyan"))
    if show_presets:
        renderables.append(Panel(Text(render_presets_plain(store)), title="Presets", border_style="cyan"))
    if show_paths:
        paths_text = Text()
        for name, value in store.paths.describe().items():
            paths_text.append(f"{name}: ", style="bold")
            paths_text.append(f"{value}\n")
        renderables.append(Panel(paths_text, title="Paths", border_style="blue"))
    return Group(*renderables)


__all__ = [
    "knob_value_text",
    "render_header_plain",
    "render_impact_plain",
    "render_knob_detail_plain",
    "render_knob_line",
    "render_presets_plain",
    "render_profiles_plain",
    "render_rich",
    "render_section_plain",
    "render_settings_plain",
    "render_tree_plain",
    "source_badge",
]
