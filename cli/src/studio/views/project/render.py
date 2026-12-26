"""Plain, Rich and Textual-markup renderers for the project home view.

Every surface renders from the same :class:`ProjectSnapshot` and quick-action
list.  :func:`render_project_plain` and :func:`render_project_json` never
import Textual or Rich; :func:`render_project_rich` degrades to plain text
when Rich is unavailable, and the ``markup_*`` helpers return escaped Textual
markup strings used by the widget panels.
"""

from __future__ import annotations

import json
from typing import Any, Iterable, Mapping, Optional, Sequence

from .actions import QuickAction, build_quick_actions
from .config import format_value
from .models import (
    ActivityEntry,
    AdapterEntry,
    ConfigSummary,
    CorpusStats,
    FileNode,
    IndexStatus,
    JobStatus,
    ModelEntry,
    ProjectSnapshot,
    ProjectStatus,
    TraceEntry,
    human_size,
    human_timestamp,
)

try:  # optional Rich dependency for markup escaping
    from rich.markup import escape as _rich_escape  # type: ignore
except Exception:  # pragma: no cover - Rich optional
    _rich_escape = None


def _esc(value: Any) -> str:
    text = str(value)
    if _rich_escape is not None:
        try:
            return _rich_escape(text)
        except Exception:
            pass
    return text.replace("[", "\\[")


def _clip(value: Any, width: int) -> str:
    text = str(value)
    if width <= 0 or len(text) <= width:
        return text
    if width <= 3:
        return text[:width]
    return text[: width - 3] + "..."


def _yes_no(value: bool) -> str:
    return "yes" if value else "no"


# ---------------------------------------------------------------------------
# Plain sections
# ---------------------------------------------------------------------------


def render_header_plain(snapshot: ProjectSnapshot) -> str:
    title = snapshot.name or "(unnamed project)"
    status = snapshot.status.upper()
    lines = [
        f"QWAN Studio - Project Home: {title}",
        f"Root: {snapshot.root}",
        f"Status: {status}  initialized={_yes_no(snapshot.initialized)}  "
        f"marker={snapshot.marker or '-'}  config={snapshot.config_path or '-'} "
        f"({snapshot.config_format or 'none'})",
        f"Files: {snapshot.file_count}  Dirs: {snapshot.dir_count}  "
        f"Snapshot: {human_timestamp(snapshot.snapshot_time)}",
    ]
    if snapshot.status == ProjectStatus.MISSING.value:
        lines.append("")
        lines.append("Project root was not found. Check the path or create the directory.")
    elif snapshot.status == ProjectStatus.ERROR.value:
        lines.append("")
        lines.append("Project has configuration/discovery errors; review the messages below.")
    elif snapshot.status == ProjectStatus.UNINITIALIZED.value:
        lines.append("")
        lines.append(
            "No qwan.json or qwan.toml was found here yet; panels show what exists "
            "on disk. Create qwan.json to configure the project."
        )
    if snapshot.errors:
        lines.append("")
        lines.append("Errors:")
        for item in snapshot.errors:
            lines.append(f"  ! {item}")
    if snapshot.warnings:
        lines.append("")
        lines.append("Warnings:")
        for item in snapshot.warnings[:20]:
            lines.append(f"  - {item}")
        if len(snapshot.warnings) > 20:
            lines.append(f"  ... {len(snapshot.warnings) - 20} more warning(s)")
    return "\n".join(lines)


def render_config_plain(
    summary: ConfigSummary,
    *,
    include_fields: bool = True,
    max_fields: int = 120,
) -> str:
    lines: list[str] = []
    lines.append("Configuration")
    if not summary.exists:
        lines.append(f"  file: {summary.path or '(none)'} (missing)")
        lines.append("  No project settings file loaded.")
        if summary.error:
            lines.append(f"  error: {summary.error}")
        return "\n".join(lines)
    lines.append(f"  file: {summary.path}  format: {summary.format}")
    lines.append(
        f"  valid: {_yes_no(summary.valid)}  schema_checked: {_yes_no(summary.schema_checked)}  "
        f"editable: {_yes_no(summary.editable)}  dirty: {_yes_no(summary.dirty)}"
    )
    identity = [summary.name, summary.slug, summary.project_version, summary.profile]
    if any(identity):
        lines.append(
            "  identity: "
            + "  ".join(
                part
                for part in (
                    f"name={summary.name}" if summary.name else "",
                    f"slug={summary.slug}" if summary.slug else "",
                    f"version={summary.project_version}" if summary.project_version else "",
                    f"profile={summary.profile}" if summary.profile else "",
                )
                if part
            )
        )
    if summary.schema_version:
        lines.append(f"  schema: {summary.schema_version}")
    if summary.description:
        lines.append(f"  description: {_clip(summary.description, 100)}")
    if summary.sections:
        counts = ", ".join(
            f"{name}({summary.section_counts.get(name, 0)})" for name in summary.sections
        )
        lines.append(f"  sections: {counts}")
    lines.append(f"  populated fields: {summary.populated_count}")
    for item in summary.errors:
        lines.append(f"  error: {item}")
    for item in summary.warnings:
        lines.append(f"  warning: {item}")
    if include_fields and summary.fields:
        lines.append("  fields:")
        shown = summary.fields[:max_fields]
        for field in shown:
            marker = "*" if field.is_modified else " "
            lines.append(f"    {marker} {field.key} = {format_value(field.value)}  [{field.kind}]")
            if field.error:
                lines.append(f"        error: {field.error}")
        if len(summary.fields) > len(shown):
            lines.append(f"    ... {len(summary.fields) - len(shown)} more field(s)")
    return "\n".join(lines)


def render_tree_plain(
    snapshot: ProjectSnapshot,
    *,
    ascii_only: bool = False,
    max_nodes: int = 600,
    max_depth: int = 8,
) -> str:
    lines = ["Filetree"]
    nodes = snapshot.filetree
    if not nodes:
        lines.append("  (empty)")
        return "\n".join(lines)
    count = 0
    truncated = False
    tee = "+-- " if ascii_only else "├── "
    elbow = "`-- " if ascii_only else "└── "
    pipe = "|   " if ascii_only else "│   "
    space = "    "

    def walk(children: Sequence[FileNode], prefix: str, depth: int) -> None:
        nonlocal count, truncated
        for index, node in enumerate(children):
            if count >= max_nodes:
                truncated = True
                return
            is_last = index == len(children) - 1
            branch = elbow if is_last else tee
            label = node.name + ("/" if node.is_dir else "")
            extra = ""
            if not node.is_dir:
                extra = f"  ({human_size(node.size)})"
            if node.error:
                extra += f"  [error: {_clip(node.error, 40)}]"
            if node.truncated:
                extra += "  [truncated]"
            lines.append(prefix + branch + label + extra)
            count += 1
            if node.is_dir and node.children and depth < max_depth:
                walk(node.children, prefix + (space if is_last else pipe), depth + 1)
            elif node.is_dir and node.children and depth >= max_depth:
                lines.append(prefix + (space if is_last else pipe) + "...")
            if truncated:
                return

    walk(nodes, "", 0)
    if snapshot.filetree_truncated or truncated or count >= max_nodes:
        lines.append(f"  ... filetree truncated at {count} node(s)")
    return "\n".join(lines)


def render_corpus_plain(snapshot: ProjectSnapshot) -> str:
    corpus: CorpusStats = snapshot.corpus
    lines = ["Corpus", f"  roots: {', '.join(corpus.roots) if corpus.roots else '(none)'}"]
    lines.append(
        f"  files: {corpus.files}  bytes: {human_size(corpus.total_bytes)}  "
        f"text files: {corpus.text_files}  lines: {corpus.lines}"
    )
    lines.append(
        f"  words: {corpus.words}  estimated tokens: {corpus.estimated_tokens}  "
        f"truncated: {_yes_no(corpus.truncated)}"
    )
    if corpus.by_extension:
        ext_summary = ", ".join(
            f"{ext or '(none)'}={count}"
            for ext, count in sorted(corpus.by_extension.items())[:12]
        )
        lines.append(f"  extensions: {ext_summary}")
    if corpus.datasets:
        lines.append("  datasets:")
        for item in corpus.datasets:
            lines.append(
                f"    - {item.name} ({item.rel_path or item.path}): "
                f"{item.files} files, {human_size(item.bytes)}, {item.lines} lines, "
                f"~{item.estimated_tokens} tokens"
            )
    else:
        lines.append("  datasets: (none discovered)")
    for error in corpus.errors[:8]:
        lines.append(f"  error: {error}")
    return "\n".join(lines)


def render_models_plain(snapshot: ProjectSnapshot) -> str:
    lines = [f"Models ({len(snapshot.models)})"]
    if not snapshot.models:
        lines.append("  (no model artifacts or specs discovered)")
        return "\n".join(lines)
    for model in snapshot.models:
        flags = []
        if not model.valid:
            flags.append("invalid")
        if model.status and model.status not in ("ready", "ok"):
            flags.append(model.status)
        suffix = f" [{', '.join(flags)}]" if flags else ""
        lines.append(
            f"  - {model.name}  {model.kind}  {model.rel_path}  "
            f"{human_size(model.size)}  {human_timestamp(model.modified)}{suffix}"
        )
        if model.error:
            lines.append(f"      error: {model.error}")
    return "\n".join(lines)


def render_adapters_plain(snapshot: ProjectSnapshot) -> str:
    lines = [f"Adapters ({len(snapshot.adapters)})"]
    if not snapshot.adapters:
        lines.append("  (no adapters discovered)")
        return "\n".join(lines)
    for adapter in snapshot.adapters:
        base = f"  base={adapter.base_model}" if adapter.base_model else ""
        tags = f"  tags={','.join(adapter.tags)}" if adapter.tags else ""
        lines.append(
            f"  - {adapter.name or adapter.id}  {adapter.format or 'adapter'}  "
            f"{adapter.rel_path}  {human_size(adapter.size)}  status={adapter.status}{base}{tags}"
        )
        if adapter.error:
            lines.append(f"      error: {adapter.error}")
    return "\n".join(lines)


def render_traces_plain(snapshot: ProjectSnapshot) -> str:
    lines = [f"Traces ({len(snapshot.traces)})"]
    if not snapshot.traces:
        lines.append("  (no traces discovered)")
        return "\n".join(lines)
    for trace in snapshot.traces:
        summary = f"  {_clip(trace.summary, 48)}" if trace.summary else ""
        lines.append(
            f"  - {trace.name}  {trace.rel_path}  kind={trace.kind}  "
            f"status={trace.status}  steps={trace.steps}  {human_size(trace.size)}{summary}"
        )
        if trace.error:
            lines.append(f"      error: {trace.error}")
    return "\n".join(lines)


def render_index_plain(index: IndexStatus) -> str:
    lines = [
        "Index status",
        f"  status: {index.status}  message: {index.message or '-'}  stale: {_yes_no(index.is_stale)}",
    ]
    lines.append(
        f"  model index: {'present' if index.model_index_exists else 'missing'}  "
        f"models={index.model_count}  stale={_yes_no(index.model_index_stale)}"
        f" ({index.stale_models} stale)"
    )
    if index.model_index_path:
        lines.append(f"    path: {index.model_index_path}")
    if index.model_index_updated:
        lines.append(f"    updated: {human_timestamp(index.model_index_updated)}")
    if index.artifact_registry_path or index.artifact_registry_exists:
        lines.append(
            f"  artifact registry: {'present' if index.artifact_registry_exists else 'missing'}  "
            f"artifacts={index.artifact_count}  path={index.artifact_registry_path or '-'}"
        )
    if index.corpus_index_path or index.corpus_index_exists:
        lines.append(
            f"  corpus index: {'present' if index.corpus_index_exists else 'missing'}  "
            f"docs={index.corpus_docs}  stale={_yes_no(index.corpus_index_stale)}  "
            f"path={index.corpus_index_path or '-'}"
        )
        if index.corpus_index_updated:
            lines.append(f"    updated: {human_timestamp(index.corpus_index_updated)}")
    return "\n".join(lines)


def render_jobs_plain(snapshot: ProjectSnapshot, live_jobs: Optional[Sequence[JobStatus]] = None) -> str:
    seen: dict[str, JobStatus] = {job.id: job for job in snapshot.jobs}
    for job in live_jobs or ():
        seen[job.id] = job
    jobs = list(seen.values())
    active = [job for job in jobs if job.is_active]
    lines = [f"Jobs ({len(jobs)}, active {len(active)})"]
    if not jobs:
        lines.append("  (no jobs recorded)")
        return "\n".join(lines)
    jobs.sort(key=lambda item: item.updated_at or item.started_at or 0.0, reverse=True)
    for job in jobs[:30]:
        pid = f"  pid={job.pid}" if job.pid else ""
        code = f"  exit={job.exit_code}" if job.exit_code is not None else ""
        lines.append(
            f"  - [{job.status}] {job.label or job.id}  kind={job.kind}{pid}{code}  "
            f"started={human_timestamp(job.started_at)}"
        )
        if job.message:
            lines.append(f"      {_clip(job.message, 96)}")
        if job.command:
            lines.append(f"      cmd: {' '.join(job.command)}")
    return "\n".join(lines)


def render_activity_plain(activity: Sequence[ActivityEntry]) -> str:
    lines = [f"Recent activity ({len(activity)})"]
    if not activity:
        lines.append("  (no activity yet)")
        return "\n".join(lines)
    for entry in activity[:30]:
        when = human_timestamp(entry.timestamp)
        detail = f" - {_clip(entry.detail, 72)}" if entry.detail else ""
        lines.append(f"  - {when}  [{entry.kind}] {entry.title or entry.path}{detail}")
    return "\n".join(lines)


def render_actions_plain(
    actions: Sequence[QuickAction],
    *,
    width: int = 120,
) -> str:
    lines = ["Quick actions"]
    if not actions:
        lines.append("  (none)")
        return "\n".join(lines)
    current_category = ""
    for action in actions:
        if action.category != current_category:
            current_category = action.category
            lines.append(f"  [{current_category}]")
        state = "enabled" if action.enabled else "disabled"
        shortcut = f" ({action.shortcut})" if action.shortcut else ""
        if action.kind == "command":
            hint = action.command_display or action.cli_hint
        elif action.kind == "navigate":
            hint = f"open {action.target or action.path}"
        elif action.kind == "view":
            hint = f"view {action.target or action.id}"
        else:
            hint = action.target or action.id
        reason = f"  -- {action.reason}" if reason_text(action) else ""
        lines.append(
            f"  - {action.id:<14} {action.label}{shortcut} [{action.kind}/{state}]"
            f"  {_clip(hint, max(20, width - 52))}{reason}"
        )
    return "\n".join(lines)


def reason_text(action: QuickAction) -> str:
    return action.reason if not action.enabled and action.reason else ""


def render_project_plain(
    snapshot: ProjectSnapshot,
    actions: Optional[Sequence[QuickAction]] = None,
    *,
    width: int = 120,
    ascii_only: bool = False,
    include_tree: bool = True,
    include_config_fields: bool = True,
    activity: Optional[Sequence[ActivityEntry]] = None,
    live_jobs: Optional[Sequence[JobStatus]] = None,
) -> str:
    """Render the complete project home view as plain text."""

    action_list = tuple(actions) if actions is not None else build_quick_actions(snapshot)
    activity_list = tuple(activity) if activity is not None else snapshot.activity
    sections: list[str] = [
        render_header_plain(snapshot),
        render_config_plain(snapshot.config, include_fields=include_config_fields),
    ]
    if include_tree:
        sections.append(render_tree_plain(snapshot, ascii_only=ascii_only))
    sections.extend(
        [
            render_corpus_plain(snapshot),
            render_models_plain(snapshot),
            render_adapters_plain(snapshot),
            render_traces_plain(snapshot),
            render_index_plain(snapshot.index),
            render_jobs_plain(snapshot, live_jobs),
            render_activity_plain(activity_list),
            render_actions_plain(action_list, width=width),
        ]
    )
    return "\n".join(sections).replace("\n\n", "\n") + "\n"


# ---------------------------------------------------------------------------
# Textual / Rich markup panels
# ---------------------------------------------------------------------------


def markup_header(snapshot: ProjectSnapshot) -> str:
    title = _esc(snapshot.name or "(unnamed project)")
    status_style = {
        ProjectStatus.READY.value: "green",
        ProjectStatus.UNINITIALIZED.value: "yellow",
        ProjectStatus.MISSING.value: "red",
        ProjectStatus.ERROR.value: "red",
    }.get(snapshot.status, "white")
    lines = [
        f"[bold]{title}[/bold]  [dim]{_esc(snapshot.root)}[/dim]",
        f"[{status_style}]{_esc(snapshot.status.upper())}[/{status_style}]  "
        f"files {snapshot.file_count}  dirs {snapshot.dir_count}  "
        f"models {len(snapshot.models)}  adapters {len(snapshot.adapters)}  "
        f"traces {len(snapshot.traces)}  active jobs {len(snapshot.active_jobs)}",
    ]
    if snapshot.status == ProjectStatus.MISSING.value:
        lines.append("[red]Project root not found.[/red]")
    elif snapshot.status == ProjectStatus.ERROR.value:
        lines.append("[red]Project configuration has errors; see the config panel.[/red]")
    elif snapshot.status == ProjectStatus.UNINITIALIZED.value:
        lines.append("[yellow]No qwan.json found yet; showing discovered project files.[/yellow]")
    return "\n".join(lines)


def markup_config_panel(snapshot: ProjectSnapshot, *, max_fields: int = 16) -> str:
    summary = snapshot.config
    lines = ["[bold]qwan.json[/bold]"]
    if not summary.exists:
        lines.append(f"[dim]{_esc(summary.path or '(missing)')}[/dim]")
        lines.append("[yellow]No project configuration file loaded.[/yellow]")
        if summary.error:
            lines.append(f"[red]{_esc(summary.error)}[/red]")
        return "\n".join(lines)
    validity = "[green]valid[/green]" if summary.valid else "[red]invalid[/red]"
    fmt = _esc(summary.format)
    lines.append(f"[dim]{_esc(summary.path)}[/dim]  {validity}  [dim]{fmt}[/dim]")
    identity_bits = []
    for key, value in (
        ("name", summary.name),
        ("slug", summary.slug),
        ("version", summary.project_version),
        ("profile", summary.profile),
    ):
        if value:
            identity_bits.append(f"{key}={_esc(value)}")
    if identity_bits:
        lines.append("  ".join(identity_bits))
    if summary.description:
        lines.append(f"[dim]{_esc(_clip(summary.description, 90))}[/dim]")
    if summary.errors:
        for error in summary.errors[:6]:
            lines.append(f"[red]! {_esc(error)}[/red]")
    if summary.warnings:
        for warning in summary.warnings[:4]:
            lines.append(f"[yellow]- {_esc(warning)}[/yellow]")
    shown = summary.fields[:max_fields]
    if shown:
        lines.append("")
        for field in shown:
            marker = "[yellow]*[/yellow]" if field.is_modified else " "
            lines.append(
                f"{marker} [cyan]{_esc(field.key)}[/cyan] = "
                f"{_esc(format_value(field.value, max_length=48))}"
            )
        if len(summary.fields) > len(shown):
            lines.append(f"[dim]... {len(summary.fields) - len(shown)} more field(s)[/dim]")
    lines.append(f"[dim]editable: {_yes_no(summary.editable)}  fields: {summary.populated_count}[/dim]")
    return "\n".join(lines)


def markup_tree_panel(snapshot: ProjectSnapshot, *, max_nodes: int = 120) -> str:
    if not snapshot.filetree:
        return "[dim](empty project)[/dim]"
    lines: list[str] = []
    count = 0

    def walk(children: Sequence[FileNode], depth: int) -> None:
        nonlocal count
        for node in children:
            if count >= max_nodes:
                return
            indent = "  " * depth
            name = _esc(node.name) + ("/" if node.is_dir else "")
            if node.is_dir:
                lines.append(f"{indent}[bold cyan]{name}[/bold cyan]")
            else:
                size = human_size(node.size)
                lines.append(f"{indent}{name} [dim]{_esc(size)}[/dim]")
            count += 1
            if node.is_dir and node.children:
                walk(node.children, depth + 1)

    walk(snapshot.filetree, 0)
    if snapshot.filetree_truncated or count >= max_nodes:
        lines.append(f"[dim]... filetree truncated ({count} nodes shown)[/dim]")
    return "\n".join(lines)


def markup_corpus_panel(snapshot: ProjectSnapshot) -> str:
    corpus = snapshot.corpus
    lines = [
        "[bold]Corpus[/bold]",
        f"files {corpus.files}  size {_esc(human_size(corpus.total_bytes))}  "
        f"text {corpus.text_files}  lines {corpus.lines}  words {corpus.words}  "
        f"tokens ~{corpus.estimated_tokens}",
    ]
    if corpus.roots:
        lines.append(f"[dim]roots: {_esc(', '.join(corpus.roots))}[/dim]")
    if corpus.datasets:
        for item in corpus.datasets[:8]:
            lines.append(
                f"  [cyan]{_esc(item.name)}[/cyan] [dim]{_esc(item.rel_path or item.path)}[/dim]  "
                f"{item.files} files  {_esc(human_size(item.bytes))}  {item.lines} lines"
            )
    else:
        lines.append("[dim]No corpus datasets discovered.[/dim]")
    for error in corpus.errors[:4]:
        lines.append(f"[red]! {_esc(error)}[/red]")
    return "\n".join(lines)


def markup_models_panel(snapshot: ProjectSnapshot, *, max_items: int = 12) -> str:
    lines = [f"[bold]Models[/bold] ({len(snapshot.models)})"]
    if not snapshot.models:
        lines.append("[dim]No model artifacts or specs discovered.[/dim]")
        return "\n".join(lines)
    for model in snapshot.models[:max_items]:
        status_style = "green" if model.valid else "red"
        status = "ok" if model.valid else "invalid"
        lines.append(
            f"  [{status_style}]{status}[/{status_style}] [bold]{_esc(model.name)}[/bold] "
            f"[dim]{_esc(model.kind)}[/dim] {_esc(model.rel_path)} "
            f"[dim]{_esc(human_size(model.size))}[/dim]"
        )
        if model.error:
            lines.append(f"      [red]{_esc(_clip(model.error, 80))}[/red]")
    if len(snapshot.models) > max_items:
        lines.append(f"[dim]... {len(snapshot.models) - max_items} more model(s)[/dim]")
    return "\n".join(lines)


def markup_adapters_panel(snapshot: ProjectSnapshot, *, max_items: int = 10) -> str:
    lines = [f"[bold]Adapters[/bold] ({len(snapshot.adapters)})"]
    if not snapshot.adapters:
        lines.append("[dim]No adapters discovered.[/dim]")
        return "\n".join(lines)
    for adapter in snapshot.adapters[:max_items]:
        base = f" base={_esc(adapter.base_model)}" if adapter.base_model else ""
        lines.append(
            f"  [cyan]{_esc(adapter.name or adapter.id)}[/cyan] "
            f"[dim]{_esc(adapter.format or 'adapter')} {_esc(adapter.rel_path)} "
            f"{_esc(human_size(adapter.size))}[/dim] status={_esc(adapter.status)}{base}"
        )
    if len(snapshot.adapters) > max_items:
        lines.append(f"[dim]... {len(snapshot.adapters) - max_items} more adapter(s)[/dim]")
    return "\n".join(lines)


def markup_traces_panel(snapshot: ProjectSnapshot, *, max_items: int = 10) -> str:
    lines = [f"[bold]Traces[/bold] ({len(snapshot.traces)})"]
    if not snapshot.traces:
        lines.append("[dim]No traces discovered.[/dim]")
        return "\n".join(lines)
    for trace in snapshot.traces[:max_items]:
        lines.append(
            f"  [cyan]{_esc(trace.name)}[/cyan] [dim]{_esc(trace.rel_path)}[/dim] "
            f"status={_esc(trace.status)} steps={trace.steps} "
            f"{_esc(human_size(trace.size))}"
        )
        if trace.summary:
            lines.append(f"      [dim]{_esc(_clip(trace.summary, 84))}[/dim]")
    if len(snapshot.traces) > max_items:
        lines.append(f"[dim]... {len(snapshot.traces) - max_items} more trace(s)[/dim]")
    return "\n".join(lines)


def markup_index_panel(index: IndexStatus) -> str:
    style = {
        "ready": "green",
        "partial": "yellow",
        "stale": "yellow",
        "missing": "dim",
        "error": "red",
    }.get(index.status, "white")
    lines = [
        f"[bold]Indexes[/bold] [{style}]{_esc(index.status)}[/{style}]"
        + (f"  [dim]{_esc(index.message)}[/dim]" if index.message else ""),
        f"models: {'present' if index.model_index_exists else 'missing'} "
        f"({index.model_count}, stale {index.stale_models})",
    ]
    if index.corpus_index_path or index.corpus_index_exists:
        lines.append(
            f"corpus: {'present' if index.corpus_index_exists else 'missing'} "
            f"({index.corpus_docs} docs, stale={_yes_no(index.corpus_index_stale)})"
        )
    else:
        lines.append("corpus: [dim]no corpus index[/dim]")
    if index.model_index_stale or index.corpus_index_stale:
        lines.append("[yellow]Index is stale; use the Reindex action.[/yellow]")
    return "\n".join(lines)


def markup_jobs_panel(
    snapshot: ProjectSnapshot,
    *,
    live_jobs: Optional[Sequence[JobStatus]] = None,
    max_items: int = 10,
) -> str:
    seen: dict[str, JobStatus] = {job.id: job for job in snapshot.jobs}
    for job in live_jobs or ():
        seen[job.id] = job
    jobs = sorted(
        seen.values(),
        key=lambda item: item.updated_at or item.started_at or 0.0,
        reverse=True,
    )
    active = sum(1 for job in jobs if job.is_active)
    lines = [f"[bold]Jobs[/bold] ({len(jobs)}, active {active})"]
    if not jobs:
        lines.append("[dim]No jobs recorded.[/dim]")
        return "\n".join(lines)
    style_map = {
        "running": "cyan",
        "queued": "yellow",
        "completed": "green",
        "failed": "red",
        "cancelled": "yellow",
        "stale": "yellow",
    }
    for job in jobs[:max_items]:
        style = style_map.get(job.status, "white")
        lines.append(
            f"  [{style}]{_esc(job.status)}[/{style}] [bold]{_esc(job.label or job.id)}[/bold] "
            f"[dim]{_esc(job.kind)}[/dim]"
        )
        if job.message:
            lines.append(f"      [dim]{_esc(_clip(job.message, 88))}[/dim]")
    if len(jobs) > max_items:
        lines.append(f"[dim]... {len(jobs) - max_items} more job(s)[/dim]")
    return "\n".join(lines)


def markup_activity_panel(
    activity: Sequence[ActivityEntry],
    *,
    max_items: int = 16,
) -> str:
    lines = [f"[bold]Recent activity[/bold] ({len(activity)})"]
    if not activity:
        lines.append("[dim]No activity yet.[/dim]")
        return "\n".join(lines)
    for entry in activity[:max_items]:
        when = human_timestamp(entry.timestamp)
        lines.append(
            f"  [dim]{_esc(when)}[/dim] [cyan]{_esc(entry.kind)}[/cyan] "
            f"{_esc(entry.title or entry.path)}"
        )
        if entry.detail and entry.detail != entry.title:
            lines.append(f"      [dim]{_esc(_clip(entry.detail, 84))}[/dim]")
    return "\n".join(lines)


def markup_actions_panel(actions: Sequence[QuickAction]) -> str:
    lines: list[str] = []
    current = ""
    for action in actions:
        if action.category != current:
            current = action.category
            if lines:
                lines.append("")
            lines.append(f"[bold dim]{_esc(current)}[/bold dim]")
        state = "" if action.enabled else " [dim](disabled)[/dim]"
        shortcut = f" [dim]{_esc(action.shortcut)}[/dim]" if action.shortcut else ""
        hint = (
            action.command_display
            if action.kind == "command"
            else (action.target or action.id)
        )
        lines.append(
            f"  [bold]{_esc(action.label)}[/bold]{shortcut}{state}\n"
            f"    [dim]{_esc(hint)}[/dim]"
        )
        if not action.enabled and action.reason:
            lines.append(f"    [yellow]{_esc(action.reason)}[/yellow]")
    return "\n".join(lines)


def markup_preview_panel(preview: Any, *, rel_path: str = "") -> str:
    if preview is None:
        return "[dim]Select a file in the tree to preview it.[/dim]"
    if isinstance(preview, str):
        body = _esc(preview)
        title = _esc(rel_path) if rel_path else "Preview"
        return f"[bold]{title}[/bold]\n{body}" if body else f"[dim]Empty file: {title}[/dim]"
    ok = getattr(preview, "ok", True)
    rel = getattr(preview, "rel_path", rel_path) or rel_path
    if not ok:
        return f"[bold]{_esc(rel)}[/bold]\n[red]{_esc(getattr(preview, 'error', 'preview failed'))}[/red]"
    header = (
        f"[bold]{_esc(rel)}[/bold]  [dim]{_esc(human_size(getattr(preview, 'size', 0)))}  "
        f"{getattr(preview, 'lines', 0)} line(s)"
        + ("  truncated" if getattr(preview, "truncated", False) else "")
        + "[/dim]"
    )
    body = _esc(getattr(preview, "text", ""))
    return f"{header}\n{body}" if body else f"{header}\n[dim](empty)[/dim]"


def markup_logs_panel(text: str, *, path: str = "") -> str:
    lines = [f"[bold]Logs[/bold] [dim]{_esc(path or '(no log path)')}[/dim]"]
    if not text:
        lines.append("[dim]No log output available yet.[/dim]")
    else:
        lines.append(_esc(text))
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Rich renderable
# ---------------------------------------------------------------------------


def render_project_rich(
    snapshot: ProjectSnapshot,
    actions: Optional[Sequence[QuickAction]] = None,
    *,
    width: int = 120,
    ascii_only: bool = False,
    activity: Optional[Sequence[ActivityEntry]] = None,
) -> Any:
    """Return a Rich renderable, or the plain string if Rich is unavailable."""

    action_list = tuple(actions) if actions is not None else build_quick_actions(snapshot)
    activity_list = tuple(activity) if activity is not None else snapshot.activity
    try:
        from rich.console import Group  # type: ignore
        from rich.panel import Panel  # type: ignore
        from rich.table import Table  # type: ignore
        from rich.text import Text  # type: ignore
    except Exception:  # pragma: no cover - Rich optional
        return render_project_plain(
            snapshot,
            action_list,
            width=width,
            ascii_only=ascii_only,
            activity=activity_list,
        )

    summary = Table.grid(padding=(0, 2))
    summary.add_column(style="bold cyan", no_wrap=True)
    summary.add_column()
    summary.add_row("Root", snapshot.root)
    summary.add_row("Status", f"{snapshot.status} (marker {snapshot.marker or '-'})")
    summary.add_row("Config", f"{snapshot.config_path or '-'} ({snapshot.config_format or 'none'})")
    summary.add_row(
        "Workspace",
        f"{snapshot.file_count} files, {snapshot.dir_count} dirs, "
        f"{len(snapshot.models)} models, {len(snapshot.adapters)} adapters, "
        f"{len(snapshot.traces)} traces",
    )
    if snapshot.errors:
        summary.add_row("Errors", "\n".join(snapshot.errors[:8]))
    if snapshot.warnings:
        summary.add_row("Warnings", "\n".join(snapshot.warnings[:8]))

    def _markup_text(value: str) -> Any:
        try:
            return Text.from_markup(value)
        except Exception:
            return Text(value)

    parts: list[Any] = [
        Text(f"QWAN Studio - Project Home: {snapshot.name or '(unnamed project)'}", style="bold"),
        Panel(summary, border_style="cyan"),
    ]

    corpus_table = Table(title="Corpus", expand=True, show_header=True)
    corpus_table.add_column("Metric", style="bold")
    corpus_table.add_column("Value")
    corpus_table.add_row("Files", str(snapshot.corpus.files))
    corpus_table.add_row("Bytes", human_size(snapshot.corpus.total_bytes))
    corpus_table.add_row("Text files", str(snapshot.corpus.text_files))
    corpus_table.add_row("Lines", str(snapshot.corpus.lines))
    corpus_table.add_row("Estimated tokens", str(snapshot.corpus.estimated_tokens))
    parts.append(corpus_table)

    config_body = markup_config_panel(snapshot, max_fields=10)
    parts.append(Panel(_markup_text(config_body), title="Configuration", border_style="blue"))

    if snapshot.models or snapshot.adapters or snapshot.traces:
        asset_table = Table(title="Assets", expand=True, show_header=True)
        asset_table.add_column("Kind", style="magenta", no_wrap=True)
        asset_table.add_column("Name", style="bold")
        asset_table.add_column("Path")
        asset_table.add_column("Size", justify="right")
        asset_table.add_column("Status")
        for model in snapshot.models[:12]:
            asset_table.add_row("model", model.name, model.rel_path, human_size(model.size), model.status)
        for adapter in snapshot.adapters[:8]:
            asset_table.add_row(
                "adapter",
                adapter.name or adapter.id,
                adapter.rel_path,
                human_size(adapter.size),
                adapter.status,
            )
        for trace in snapshot.traces[:8]:
            asset_table.add_row("trace", trace.name, trace.rel_path, human_size(trace.size), trace.status)
        parts.append(asset_table)

    parts.append(Panel(_markup_text(markup_index_panel(snapshot.index)), title="Indexes", border_style="cyan"))
    parts.append(Panel(_markup_text(markup_jobs_panel(snapshot)), title="Jobs", border_style="yellow"))
    parts.append(Panel(_markup_text(markup_activity_panel(activity_list)), title="Activity", border_style="green"))
    parts.append(Panel(_markup_text(markup_actions_panel(action_list)), title="Quick actions", border_style="blue"))
    return Group(*parts)


# ---------------------------------------------------------------------------
# Payload / JSON
# ---------------------------------------------------------------------------


def build_project_payload(
    snapshot: ProjectSnapshot,
    actions: Optional[Sequence[QuickAction]] = None,
    *,
    activity: Optional[Sequence[ActivityEntry]] = None,
) -> dict[str, Any]:
    action_list = tuple(actions) if actions is not None else build_quick_actions(snapshot)
    payload = snapshot.to_dict()
    payload["actions"] = [action.to_dict() for action in action_list]
    if activity is not None:
        payload["recent_activity"] = [entry.to_dict() for entry in activity]
    return payload


def render_project_json(
    snapshot: ProjectSnapshot,
    actions: Optional[Sequence[QuickAction]] = None,
    *,
    activity: Optional[Sequence[ActivityEntry]] = None,
    indent: int = 2,
) -> str:
    return json.dumps(
        build_project_payload(snapshot, actions, activity=activity),
        indent=indent,
        ensure_ascii=False,
        sort_keys=True,
        default=str,
    )


__all__ = [
    "build_project_payload",
    "markup_actions_panel",
    "markup_activity_panel",
    "markup_adapters_panel",
    "markup_config_panel",
    "markup_corpus_panel",
    "markup_header",
    "markup_index_panel",
    "markup_jobs_panel",
    "markup_logs_panel",
    "markup_models_panel",
    "markup_preview_panel",
    "markup_traces_panel",
    "markup_tree_panel",
    "render_actions_plain",
    "render_activity_plain",
    "render_adapters_plain",
    "render_config_plain",
    "render_corpus_plain",
    "render_header_plain",
    "render_index_plain",
    "render_jobs_plain",
    "render_models_plain",
    "render_project_json",
    "render_project_plain",
    "render_project_rich",
    "render_traces_plain",
    "render_tree_plain",
]
