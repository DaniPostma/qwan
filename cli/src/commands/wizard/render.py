"""Plain and lazy-Rich renderers for ``qwan wizard`` outcomes."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, TextIO

from project import (
    CURRENT_SCHEMA_VERSION,
    TEMPLATE_ALIASES,
    TEMPLATES,
    KnobDiff,
    ProjectError,
    TemplateInfo,
    list_templates,
)


def rich_available() -> bool:
    try:
        import rich  # noqa: F401
    except Exception:
        return False
    return True


def _rich_console(stream: TextIO) -> Optional[Any]:
    try:
        from rich.console import Console
    except Exception:
        return None
    return Console(file=stream, highlight=False, soft_wrap=True)


def _rich_escape(value: Any) -> str:
    try:
        from rich.markup import escape
    except Exception:
        return str(value)
    return escape(str(value))


def _write_lines(stream: TextIO, lines: Iterable[str]) -> None:
    for line in lines:
        stream.write(line + "\n")
    try:
        stream.flush()
    except Exception:
        pass


def _value_repr(value: Any) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError):
        return str(value)


def _diff_lines(diffs: Sequence[KnobDiff], *, heading: str) -> List[str]:
    lines = [f"{heading} ({len(diffs)}):"]
    if not diffs:
        lines.append("  (none — all knobs match schema defaults)")
        return lines
    for diff in diffs:
        value = _value_repr(diff.value)
        default = _value_repr(diff.default)
        suffix = ""
        if diff.description:
            suffix = f"  # {diff.description}"
        lines.append(f"  {diff.path} = {value} (default: {default}){suffix}")
    return lines


def _alias_text(template_id: str) -> str:
    aliases = sorted(
        alias
        for alias, canonical in TEMPLATE_ALIASES.items()
        if canonical == template_id and alias != template_id
    )
    return ", ".join(aliases)


def render_templates(
    stream: TextIO,
    *,
    use_rich: bool = True,
    heading: str = "Project templates (presets)",
) -> None:
    templates = list_templates()
    console = _rich_console(stream) if use_rich else None
    if console is not None:
        try:
            from rich.table import Table

            table = Table(title=heading, box=None, show_lines=False)
            table.add_column("Preset", style="bold cyan", no_wrap=True)
            table.add_column("Title", style="bold")
            table.add_column("Knobs", justify="right", no_wrap=True)
            table.add_column("Description")
            for template in templates:
                table.add_row(
                    _rich_escape(template.id),
                    _rich_escape(template.title),
                    str(len(template.knobs)),
                    _rich_escape(template.description),
                )
            console.print(table)
            console.print(
                "[dim]Aliases: "
                + _rich_escape(
                    ", ".join(
                        f"{alias} -> {canonical}"
                        for alias, canonical in sorted(TEMPLATE_ALIASES.items())
                        if alias != canonical
                    )
                )
                + "[/dim]"
            )
            return
        except Exception:
            pass
    lines: List[str] = [heading + ":"]
    for template in templates:
        aliases = _alias_text(template.id)
        alias_suffix = f" (aliases: {aliases})" if aliases else ""
        lines.append(f"  {template.id:<6} {template.title}{alias_suffix}")
        lines.append(
            f"         {template.description} [{len(template.knobs)} knob overrides]"
        )
    _write_lines(stream, lines)


def _outcome_header(outcome: Any) -> str:
    action = outcome.action
    if action in ("created", "planned"):
        if outcome.creation is not None:
            return (
                f"{'Planned' if action == 'planned' else 'Created'} project: "
                f"{outcome.creation.name} ({outcome.creation.template}) in {outcome.root.as_posix()}"
            )
        return f"{action.title()} project in {outcome.root.as_posix()}"
    if outcome.project is not None:
        labels = {
            "opened": "Project opened",
            "reopened": "Project reopened",
            "migrated": "Project migrated and opened",
            "validated": "Project validated",
        }
        return (
            f"{labels.get(action, 'Project')}: {outcome.project.name} "
            f"in {outcome.root.as_posix()}"
        )
    return f"{action.title()}: {outcome.root.as_posix()}"


def render_outcome(stream: TextIO, outcome: Any, *, use_rich: bool = True) -> None:
    console = _rich_console(stream) if use_rich else None
    if console is not None:
        try:
            _render_outcome_rich(console, outcome)
            return
        except Exception:
            pass
    _render_outcome_plain(stream, outcome)


def _render_outcome_plain(stream: TextIO, outcome: Any) -> None:
    lines: List[str] = [_outcome_header(outcome)]
    creation = outcome.creation
    plan = outcome.plan
    project = outcome.project

    if creation is not None:
        if creation.dry_run:
            lines.append("Dry run: no files were written.")
        if plan is not None:
            lines.append("Files:")
            for item in plan.files:
                lines.append(
                    f"  {item.action:<9} {item.path} ({item.size_bytes} bytes)"
                )
            lines.append("Directories:")
            for directory in plan.directories:
                lines.append(f"  {directory.action:<9} {directory.path}")
        else:
            lines.append("Files:")
            for item in creation.files:
                action = "overwrite" if item.path in creation.overwritten_files else "create"
                lines.append(f"  {action:<9} {item.path} ({item.size_bytes} bytes)")
            if creation.created_dirs:
                lines.append("Directories created: " + ", ".join(creation.created_dirs))
            if creation.skipped:
                lines.append("Directories already present: " + ", ".join(creation.skipped))
        lines.extend(
            _diff_lines(
                creation.template_diffs,
                heading="Template knob diffs from schema defaults",
            )
        )
        lines.append(
            f"Total effective knob diffs from schema defaults: {len(creation.diffs)}"
        )
    elif project is not None:
        lines.append(f"  slug: {project.slug}")
        lines.append(f"  template: {project.template or '(unknown)'}")
        migrated = (
            f" (migrated from {project.migrated_from})" if project.migrated_from else ""
        )
        lines.append(
            f"  schema version: {project.schema_version} (current {CURRENT_SCHEMA_VERSION}){migrated}"
        )
        lines.append(f"  config: {project.config_path.as_posix()}")
        lines.append(f"  validation: ok")
        lines.append(f"  eligibility: {'migration available' if project.needs_migration else 'current'}")
        lines.append(f"  missing directories: {', '.join(project.missing_dirs) or 'none'}")
        if outcome.repaired_dirs:
            lines.append("  repaired directories: " + ", ".join(outcome.repaired_dirs))
        if outcome.would_repair_dirs:
            lines.append(
                "  would create directories (dry run): "
                + ", ".join(outcome.would_repair_dirs)
            )
        lines.append("  paths:")
        for key in ("corpus", "models", "adapters", "traces", "indexes", "logs"):
            lines.append(f"    {key}: {getattr(project.paths, key + '_dir').as_posix()}")
        lines.extend(
            _diff_lines(
                project.diffs,
                heading="Knob diffs from schema defaults",
            )
        )

    if outcome.warnings:
        lines.append("Warnings:")
        for warning in outcome.warnings:
            lines.append(f"  warning: {warning}")
    if outcome.next_steps:
        lines.append("Next steps:")
        for index, step in enumerate(outcome.next_steps, 1):
            lines.append(f"  {index}. {step}")
    _write_lines(stream, lines)


def _render_outcome_rich(console: Any, outcome: Any) -> None:
    from rich.console import Group
    from rich.panel import Panel
    from rich.table import Table
    from rich.text import Text

    creation = outcome.creation
    plan = outcome.plan
    project = outcome.project
    header = _outcome_header(outcome)
    style = "green" if outcome.action in ("created", "opened", "reopened", "migrated", "validated") or outcome.dry_run else "cyan"
    console.print(Panel(_rich_escape(header), border_style=style))

    if creation is not None:
        if creation.dry_run:
            console.print("[yellow]Dry run: no files were written.[/yellow]")
        table = Table(title="Files", box=None)
        table.add_column("Action", style="bold yellow", no_wrap=True)
        table.add_column("Path", style="cyan")
        table.add_column("Bytes", justify="right")
        if plan is not None:
            for item in plan.files:
                table.add_row(_rich_escape(item.action), _rich_escape(item.path), str(item.size_bytes))
        else:
            for item in creation.files:
                action = "overwrite" if item.path in creation.overwritten_files else "create"
                table.add_row(_rich_escape(action), _rich_escape(item.path), str(item.size_bytes))
        console.print(table)
        if plan is not None:
            dir_text = ", ".join(f"{d.action} {d.path}" for d in plan.directories) or "(none)"
            console.print("[bold]Directories:[/bold] " + _rich_escape(dir_text))
        else:
            if creation.created_dirs:
                console.print(
                    "[bold]Directories created:[/bold] "
                    + _rich_escape(", ".join(creation.created_dirs))
                )
            if creation.skipped:
                console.print(
                    "[dim]Already present: "
                    + _rich_escape(", ".join(creation.skipped))
                    + "[/dim]"
                )
        _print_diffs_rich(console, creation.template_diffs, "Template knob diffs from schema defaults")
        console.print(
            f"[dim]Total effective knob diffs from schema defaults: {len(creation.diffs)}[/dim]"
        )
    elif project is not None:
        latest = CURRENT_SCHEMA_VERSION
        info = Table(show_header=False, box=None)
        info.add_column("Field", style="bold cyan", no_wrap=True)
        info.add_column("Value")
        info.add_row("Name", _rich_escape(project.name))
        info.add_row("Slug", _rich_escape(project.slug))
        info.add_row("Template", _rich_escape(project.template or "(unknown)"))
        version_text = f"{project.schema_version} (current {latest})"
        if project.migrated_from:
            version_text += f" — migrated from {project.migrated_from}"
        info.add_row("Schema version", _rich_escape(version_text))
        info.add_row("Config", _rich_escape(project.config_path.as_posix()))
        info.add_row("Validation", "ok")
        info.add_row(
            "Migration", "available (--migrate)" if project.needs_migration else "not needed"
        )
        info.add_row(
            "Missing dirs", _rich_escape(", ".join(project.missing_dirs) or "none")
        )
        if outcome.repaired_dirs:
            info.add_row(
                "Repaired dirs", _rich_escape(", ".join(outcome.repaired_dirs))
            )
        if outcome.would_repair_dirs:
            info.add_row(
                "Would repair (dry run)",
                _rich_escape(", ".join(outcome.would_repair_dirs)),
            )
        console.print(info)
        paths_table = Table(title="Project folders", box=None)
        paths_table.add_column("Folder", style="cyan", no_wrap=True)
        paths_table.add_column("Path")
        for key in ("corpus", "models", "adapters", "traces", "indexes", "logs"):
            paths_table.add_row(
                key,
                _rich_escape(getattr(project.paths, key + "_dir").as_posix()),
            )
        console.print(paths_table)
        _print_diffs_rich(console, project.diffs, "Knob diffs from schema defaults")

    if outcome.warnings:
        console.print("[yellow]Warnings[/yellow]")
        for warning in outcome.warnings:
            console.print("  [yellow]warning:[/yellow] " + _rich_escape(warning))
    if outcome.next_steps:
        body = "\n".join(
            f"{index}. {_rich_escape(step)}"
            for index, step in enumerate(outcome.next_steps, 1)
        )
        console.print(Panel(body, title="Next steps", border_style="cyan"))


def _print_diffs_rich(console: Any, diffs: Sequence[KnobDiff], heading: str) -> None:
    from rich.table import Table

    table = Table(title=f"{heading} ({len(diffs)})", box=None)
    table.add_column("Knob", style="cyan")
    table.add_column("Value", style="bold")
    table.add_column("Default", style="dim")
    if not diffs:
        table.add_row("(none)", "matches schema defaults", "")
    else:
        for diff in diffs:
            table.add_row(
                _rich_escape(diff.path),
                _rich_escape(_value_repr(diff.value)),
                _rich_escape(_value_repr(diff.default)),
            )
    console.print(table)


def render_error(
    stream: TextIO,
    error: Exception | ProjectError,
    *,
    use_rich: bool = True,
) -> None:
    code = getattr(error, "code", "E_ERROR")
    message = getattr(error, "message", str(error))
    hint = getattr(error, "hint", None)
    issues = list(getattr(error, "issues", []) or [])
    console = _rich_console(stream) if use_rich else None
    if console is not None:
        try:
            from rich.panel import Panel
            from rich.text import Text

            body = Text()
            body.append(f"[{code}] ", style="bold red")
            body.append(str(message))
            for issue in issues[:20]:
                body.append("\n  - ", style="red")
                body.append(str(issue))
            if hint:
                body.append("\nHint: ", style="bold yellow")
                body.append(str(hint))
            console.print(Panel(body, title="qwan wizard error", border_style="red"))
            return
        except Exception:
            pass
    lines = [f"Error [{code}]: {message}"]
    lines.extend(f"  - {issue}" for issue in issues[:20])
    if hint:
        lines.append(f"Hint: {hint}")
    _write_lines(stream, lines)


def render_cancelled(stream: TextIO) -> None:
    _write_lines(stream, ["Project setup cancelled."])
