"""Rich and plain-text renderers for model registry command results."""

from __future__ import annotations

import json
from typing import Any, Iterable, Optional

from .types import ModelRecord, RegistryError, human_size, iso_time

try:  # Rich is part of the product stack but the module stays importable without it.
    from rich import box
    from rich.console import Console, Group
    from rich.markup import escape as _rich_escape
    from rich.panel import Panel
    from rich.table import Table
    from rich.text import Text

    RICH_AVAILABLE = True
except ImportError:  # pragma: no cover - exercised only in minimal environments
    box = None  # type: ignore[assignment]
    Console = None  # type: ignore[assignment]
    Group = None  # type: ignore[assignment]
    Panel = None  # type: ignore[assignment]
    Table = None  # type: ignore[assignment]
    Text = None  # type: ignore[assignment]

    RICH_AVAILABLE = False

    def _rich_escape(value: Any) -> str:
        return str(value)


LS_COLUMNS = (
    "id", "name", "version", "format", "size", "modified", "created",
    "tags", "status", "path", "sha256", "description",
)
DEFAULT_LS_COLUMNS = (
    "id", "name", "version", "format", "size", "modified", "tags", "status",
)


class PlainConsole:
    """Tiny fallback console used when Rich is unavailable."""

    def __init__(self, no_color: bool = False, **_: Any) -> None:
        self.no_color = no_color

    def print(self, *objects: Any, **kwargs: Any) -> None:
        sep = kwargs.get("sep", " ")
        text = sep.join(str(obj) for obj in objects)
        print(text)

    def rule(self, title: str = "") -> None:
        if title:
            print(f"== {title} ==")


def make_console(*, no_color: bool = False, console: Any = None) -> Any:
    if console is not None:
        return console
    if RICH_AVAILABLE:
        return Console(no_color=no_color, highlight=False, soft_wrap=False)
    return PlainConsole(no_color=no_color)


def _json_block(value: Any) -> str:
    return json.dumps(value, indent=2, sort_keys=False, default=str)


def _meta_value_text(value: Any) -> str:
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(value, sort_keys=False, default=str)
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return "-"
    return str(value)


def parse_columns(columns: Optional[Iterable[str] | str]) -> list[str]:
    if columns is None:
        return list(DEFAULT_LS_COLUMNS)
    if isinstance(columns, str):
        raw_parts = [part.strip().lower() for part in columns.split(",")]
    else:
        raw_parts = [str(part).strip().lower() for part in columns]
    selected = [part for part in raw_parts if part]
    if not selected:
        return list(DEFAULT_LS_COLUMNS)
    if "all" in selected or "*" in selected:
        return list(LS_COLUMNS)
    unknown = [part for part in selected if part not in LS_COLUMNS]
    if unknown:
        raise RegistryError(
            "unknown column(s): " + ", ".join(unknown)
            + "; valid columns: " + ", ".join(LS_COLUMNS),
            code="QWAN_INVALID_COLUMN")
    # Preserve requested order but de-duplicate.
    result: list[str] = []
    for part in selected:
        if part not in result:
            result.append(part)
    return result


def _record_cell(record: ModelRecord, column: str) -> tuple[str, str]:
    """Return ``(text, rich_style)`` for one ls cell."""

    if column == "id":
        return record.id, "bold cyan"
    if column == "name":
        return record.name, ""
    if column == "version":
        return str(record.metadata.get("version", "") or "-"), ""
    if column == "format":
        version = record.format_version or "?"
        return (f"qbin {version}" if record.valid else f"qbin {version}"), ""
    if column == "size":
        return human_size(record.size_bytes), "green"
    if column == "modified":
        return iso_time(record.modified), ""
    if column == "created":
        return iso_time(record.created), ""
    if column == "tags":
        return (", ".join(record.tags) if record.tags else "-"), "magenta"
    if column == "status":
        if record.valid:
            return "ok", "green"
        return "invalid", "red"
    if column == "path":
        return record.relative_path, "dim"
    if column == "sha256":
        return (record.sha256[:12] + "..." if record.sha256 else "-"), "dim"
    if column == "description":
        text = str(record.metadata.get("description", "") or "")
        if len(text) > 60:
            text = text[:57] + "..."
        return (text or "-"), "dim"
    return "", ""


def render_ls(records: list[ModelRecord], console: Any, *,
              columns: Optional[Iterable[str] | str] = None,
              query: Optional[str] = None,
              tag_filter: Optional[list[str]] = None,
              footer: Optional[str] = None) -> None:
    selected = parse_columns(columns)
    if RICH_AVAILABLE and isinstance(console, Console):
        table = Table(box=box.SIMPLE_HEAD, header_style="bold",
                      show_edge=False, pad_edge=False)
        for column in selected:
            justify = "right" if column in ("size",) else "left"
            no_wrap = column in ("id", "version", "format", "size", "modified",
                                 "created", "status", "sha256", "path")
            table.add_column(column.upper(), justify=justify, no_wrap=no_wrap)
        for record in records:
            cells = []
            for column in selected:
                text, style = _record_cell(record, column)
                cells.append(Text(text, style=style or None))
            table.add_row(*cells)
        if records:
            console.print(table)
        else:
            console.print("[dim]No models found.[/dim]")
        detail_bits = []
        if query:
            detail_bits.append(f"search={query!r}")
        if tag_filter:
            detail_bits.append("tags=" + ",".join(tag_filter))
        summary = f"{len(records)} model(s)"
        if detail_bits:
            summary += " (" + "; ".join(detail_bits) + ")"
        if footer:
            summary += " - " + footer
        console.print("[dim]" + _rich_escape(summary) + "[/dim]")
        return

    # Plain fallback
    print("\t".join(col.upper() for col in selected))
    for record in records:
        print("\t".join(_record_cell(record, col)[0] for col in selected))
    if not records:
        print("No models found.")
    summary = f"{len(records)} model(s)"
    if query:
        summary += f" (search={query!r})"
    if tag_filter:
        summary += " (tags=" + ",".join(tag_filter) + ")"
    if footer:
        summary += " - " + footer
    print(summary)


def render_info(detail: dict[str, Any], console: Any, *,
                title: Optional[str] = None) -> None:
    record_id = detail.get("id", "model")
    if not (RICH_AVAILABLE and isinstance(console, Console)):
        print(f"Model: {detail.get('name', record_id)} [{record_id}]")
        for key in ("id", "name", "kind", "path", "relative_path", "qbin",
                    "metadata_path", "format_version", "size_bytes",
                    "qbin_size", "modified", "created", "sha256", "valid",
                    "tags"):
            value = detail.get(key)
            if key in ("size_bytes", "qbin_size"):
                print(f"  {key}: {value} ({human_size(int(value or 0))})")
            elif key in ("modified", "created"):
                print(f"  {key}: {value} ({iso_time(value)})")
            elif key == "tags":
                print(f"  tags: {', '.join(value or []) or '-'}")
            else:
                print(f"  {key}: {value}")
        meta = detail.get("metadata") or {}
        print("Metadata sidecar:")
        print(_json_block(meta) if meta else "  (none)")
        embedded = detail.get("embedded_metadata") or {}
        print("Embedded qbin metadata:")
        print(_json_block(embedded) if embedded else "  (none)")
        qbin_info = detail.get("qbin_info") or {}
        sections = qbin_info.get("sections") or []
        print(f"Sections ({len(sections)}):")
        for section in sections:
            print(
                f"  {section.get('id')}\t{section.get('name')}\t"
                f"{section.get('kind_name')}\toffset={section.get('offset')}\t"
                f"size={section.get('size')}\tcount={section.get('count')}"
            )
        errors = detail.get("validation_errors") or []
        warnings = detail.get("warnings") or []
        if errors:
            print("Errors:")
            for item in errors:
                print(f"  - {item}")
        if warnings:
            print("Warnings:")
            for item in warnings:
                print(f"  - {item}")
        return

    overview = Table.grid(padding=(0, 2))
    overview.add_column(style="bold cyan", no_wrap=True)
    overview.add_column()
    tags = detail.get("tags") or []
    valid = bool(detail.get("valid"))
    overview.add_row("ID", Text(str(detail.get("id", record_id)), style="bold"))
    overview.add_row("Name", Text(str(detail.get("name", ""))))
    overview.add_row("Kind", Text(str(detail.get("kind", ""))))
    overview.add_row("Status", Text("valid" if valid else "invalid",
                                    style="green" if valid else "red"))
    overview.add_row("Format", Text("qbin " + str(detail.get("format_version") or "?")))
    overview.add_row("Size", Text(
        f"{human_size(int(detail.get('size_bytes') or 0))} "
        f"({int(detail.get('size_bytes') or 0)} bytes)"))
    overview.add_row("Qbin size", Text(
        f"{human_size(int(detail.get('qbin_size') or 0))} "
        f"({int(detail.get('qbin_size') or 0)} bytes)"))
    overview.add_row("Modified", Text(iso_time(detail.get("modified")) or "-"))
    overview.add_row("Created", Text(iso_time(detail.get("created")) or "-"))
    overview.add_row("Path", Text(str(detail.get("path", ""))))
    overview.add_row("Qbin", Text(str(detail.get("qbin") or "-")))
    overview.add_row("Sidecar", Text(str(detail.get("metadata_path") or "-")))
    overview.add_row("SHA-256", Text(str(detail.get("sha256") or "-")))
    overview.add_row(
        "Tags",
        Text(", ".join(tags) if tags else "-", style="magenta" if tags else "dim"),
    )
    overview.add_row("Description", Text(
        str((detail.get("metadata") or {}).get("description", "") or "-")))

    blocks: list[Any] = [
        Panel(overview,
              title=title or f"Model {detail.get('name', record_id)} [{record_id}]",
              border_style="cyan" if valid else "red"),
    ]
    if tags:
        blocks.append(Panel(
            Text(", ".join(tags), style="magenta"),
            title="Tags", border_style="magenta", expand=False))

    meta = detail.get("metadata") or {}
    if meta:
        blocks.append(Panel(
            Text(_json_block(meta)),
            title="Sidecar metadata", border_style="blue"))
    embedded = detail.get("embedded_metadata") or {}
    if embedded:
        blocks.append(Panel(
            Text(_json_block(embedded)),
            title="Embedded qbin metadata", border_style="blue"))

    qbin_info = detail.get("qbin_info") or {}
    summary = qbin_info.get("groups") or []
    if qbin_info:
        capabilities = Table.grid(padding=(0, 2))
        capabilities.add_column(style="bold cyan", no_wrap=True)
        capabilities.add_column()
        capabilities.add_row("Groups", Text(", ".join(summary) if summary else "-"))
        capabilities.add_row("Tensor count", Text(str(qbin_info.get("tensor_count", 0))))
        capabilities.add_row(
            "Graph",
            Text(f"{qbin_info.get('graph_node_count', 0)} nodes / "
                 f"{qbin_info.get('graph_edge_count', 0)} edges"))
        capabilities.add_row("Tokenizer vocab", Text(str(qbin_info.get("vocab_size", 0))))
        capabilities.add_row("Index documents", Text(str(qbin_info.get("doc_count", 0))))
        capabilities.add_row("Header flags", Text(f"0x{int(qbin_info.get('flags') or 0):x}"))
        capabilities.add_row("Feature bits", Text(f"0x{int(qbin_info.get('feature_bits') or 0):x}"))
        blocks.append(Panel(capabilities, title="qbin facts", border_style="blue"))

        sections = qbin_info.get("sections") or []
        if sections:
            section_table = Table(box=box.SIMPLE_HEAD, header_style="bold")
            for label, justify in (
                ("ID", "right"), ("Name", "left"), ("Kind", "left"),
                ("Offset", "right"), ("Size", "right"), ("Count", "right"),
                ("Align", "right"), ("Payload v", "right"),
            ):
                section_table.add_column(label, justify=justify)
            for section in sections:
                section_table.add_row(
                    str(section.get("id", "")),
                    str(section.get("name", "")),
                    str(section.get("kind_name", "")),
                    str(section.get("offset", "")),
                    str(section.get("size", "")),
                    str(section.get("count", "")),
                    str(section.get("alignment", "")),
                    str(section.get("payload_version", "")),
                )
            blocks.append(Panel(section_table, title="Section directory",
                                border_style="blue"))

    errors = detail.get("validation_errors") or []
    warnings = detail.get("warnings") or []
    if errors or warnings:
        lines: list[Any] = []
        for item in errors:
            lines.append(Text("error: " + str(item), style="red"))
        for item in warnings:
            lines.append(Text("warning: " + str(item), style="yellow"))
        blocks.append(Panel(Group(*lines), title="Validation", border_style="red" if errors else "yellow"))
    console.print(Group(*blocks))


def render_import_result(result: Any, console: Any) -> None:
    data = result.to_dict() if hasattr(result, "to_dict") else result
    record = data.get("record", data)
    rid = record.get("id", "model")
    if RICH_AVAILABLE and isinstance(console, Console):
        console.print(
            f"[green]Imported[/green] [bold]{_rich_escape(record.get('name', rid))}[/bold] "
            f"as [cyan]{_rich_escape(rid)}[/cyan]"
        )
        if data.get("replaced"):
            console.print(
                "[yellow]Replaced[/yellow] "
                f"[cyan]{_rich_escape(data['replaced'])}[/cyan]"
                + (f" (moved to trash {_rich_escape(data['trash_id'])})"
                   if data.get("trash_id") else "")
            )
        console.print(f"  path: {_rich_escape(record.get('path', ''))}")
        tags = record.get("tags") or []
        console.print(f"  tags: {_rich_escape(', '.join(tags) if tags else '-')}")
        console.print(f"  size: {human_size(int(record.get('size_bytes') or 0))}")
        console.print(f"  sha256: {_rich_escape(record.get('sha256', '') or '-')}")
        return
    print(f"Imported {record.get('name', rid)} as {rid}")
    if data.get("replaced"):
        print(f"Replaced {data['replaced']}" +
              (f" (trash {data['trash_id']})" if data.get("trash_id") else ""))
    print(f"  path: {record.get('path', '')}")
    print(f"  tags: {', '.join(record.get('tags') or []) or '-'}")
    print(f"  size: {human_size(int(record.get('size_bytes') or 0))}")
    print(f"  sha256: {record.get('sha256', '') or '-'}")


def render_export_result(result: Any, console: Any) -> None:
    data = result.to_dict() if hasattr(result, "to_dict") else result
    if RICH_AVAILABLE and isinstance(console, Console):
        console.print(
            f"[green]Exported[/green] [bold]{_rich_escape(str(data.get('path', '')))}[/bold] "
            f"({_rich_escape(str(data.get('format', '')))})"
        )
        console.print(f"  manifest: {_rich_escape(str(data.get('manifest_path', '')))}")
        for item in data.get("files") or []:
            console.print(f"  file: {_rich_escape(str(item))}")
        return
    print(f"Exported {data.get('path', '')} ({data.get('format', '')})")
    print(f"  manifest: {data.get('manifest_path', '')}")
    for item in data.get("files") or []:
        print(f"  file: {item}")


def render_remove_result(result: Any, console: Any) -> None:
    data = result.to_dict() if hasattr(result, "to_dict") else result
    rid = data.get("model_id", "")
    if data.get("dry_run"):
        mode = "permanently delete" if not data.get("soft", True) else "move to trash"
        text = f"Would {mode} {rid} at {data.get('path', '')}"
        plain_text = text
    elif data.get("soft"):
        text = (f"[green]Removed[/green] [cyan]{_rich_escape(rid)}[/cyan] to trash "
                f"([bold]{_rich_escape(str(data.get('trash_id', '')))}[/bold])")
        plain_text = f"Removed {rid} to trash ({data.get('trash_id', '')})"
    else:
        text = f"[green]Permanently removed[/green] [cyan]{_rich_escape(rid)}[/cyan]"
        plain_text = f"Permanently removed {rid}"
    if RICH_AVAILABLE and isinstance(console, Console):
        console.print(text)
        if data.get("soft") and not data.get("dry_run") and data.get("trash_id"):
            console.print(
                f"[dim]Undo with: qwan trash restore {_rich_escape(str(data['trash_id']))}[/dim]")
    else:
        print(plain_text)
        if data.get("soft") and not data.get("dry_run") and data.get("trash_id"):
            print(f"Undo with: qwan trash restore {data['trash_id']}")


def render_restore_result(result: Any, console: Any) -> None:
    data = result.to_dict() if hasattr(result, "to_dict") else result
    rid = data.get("model_id", "")
    if RICH_AVAILABLE and isinstance(console, Console):
        console.print(
            f"[green]Restored[/green] [cyan]{_rich_escape(rid)}[/cyan] "
            f"to {_rich_escape(str(data.get('restored_path', '')))} "
            f"(from trash {_rich_escape(str(data.get('trash_id', '')))})")
        return
    print(f"Restored {rid} to {data.get('restored_path', '')} "
          f"(from trash {data.get('trash_id', '')})")


def render_tag_result(record: ModelRecord, action: str, tags: list[str],
                      console: Any) -> None:
    tag_text = ", ".join(tags) if tags else "-"
    if RICH_AVAILABLE and isinstance(console, Console):
        console.print(
            f"[green]{_rich_escape(action)}[/green] "
            f"[cyan]{_rich_escape(record.id)}[/cyan] -> "
            f"[magenta]{_rich_escape(tag_text)}[/magenta]")
        return
    print(f"{action} {record.id} -> {tag_text}")


def render_trash_list(entries: list[dict[str, Any]], console: Any) -> None:
    if RICH_AVAILABLE and isinstance(console, Console):
        if not entries:
            console.print("[dim]Trash is empty.[/dim]")
            return
        table = Table(box=box.SIMPLE_HEAD, header_style="bold")
        table.add_column("Trash ID", no_wrap=True)
        table.add_column("Model", no_wrap=True)
        table.add_column("Name")
        table.add_column("Deleted")
        table.add_column("Tags", style="magenta")
        table.add_column("Path", style="dim")
        for entry in entries:
            table.add_row(
                str(entry.get("trash_id", "")),
                str(entry.get("model_id", "")),
                str(entry.get("name", "")),
                iso_time(entry.get("deleted_at")),
                ", ".join(entry.get("tags") or []) or "-",
                str(entry.get("relative_path", "")),
            )
        console.print(table)
        console.print(f"[dim]{len(entries)} trash item(s)[/dim]")
        return
    if not entries:
        print("Trash is empty.")
        return
    print("TRASH ID\tMODEL\tNAME\tDELETED\tTAGS\tPATH")
    for entry in entries:
        print("\t".join([
            str(entry.get("trash_id", "")),
            str(entry.get("model_id", "")),
            str(entry.get("name", "")),
            iso_time(entry.get("deleted_at")),
            ", ".join(entry.get("tags") or []) or "-",
            str(entry.get("relative_path", "")),
        ]))
    print(f"{len(entries)} trash item(s)")


def render_index_info(info: dict[str, Any], console: Any) -> None:
    if RICH_AVAILABLE and isinstance(console, Console):
        text = Text(_json_block(info))
        console.print(Panel(text, title="Model registry index", border_style="cyan"))
        return
    print(_json_block(info))


def render_error(error: dict[str, Any], console: Any) -> None:
    code = error.get("code", "QWAN_MODELS_ERROR")
    message = error.get("message", "error")
    if RICH_AVAILABLE and isinstance(console, Console):
        console.print(f"[red]error[/red] [bold]{_rich_escape(code)}[/bold]: "
                      f"{_rich_escape(message)}")
        return
    print(f"error {code}: {message}")


__all__ = [
    "RICH_AVAILABLE",
    "PlainConsole",
    "make_console",
    "parse_columns",
    "render_ls",
    "render_info",
    "render_import_result",
    "render_export_result",
    "render_remove_result",
    "render_restore_result",
    "render_tag_result",
    "render_trash_list",
    "render_index_info",
    "render_error",
]
