"""Interactive Textual model browser: list, detail, search and tags.

The module is import-safe even when Textual is not installed; in that case
``run_browser`` raises a clear :class:`RuntimeError` and the non-interactive
commands continue to work through Rich/plain output.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from .output import RICH_AVAILABLE
from .registry import ModelRegistry
from .types import (
    ModelRecord,
    RegistryError,
    as_tags,
    human_size,
    iso_time,
    normalize_tags,
)

try:
    from textual.app import App, ComposeResult
    from textual.binding import Binding
    from textual.containers import Horizontal, VerticalScroll
    from textual.widgets import Button, DataTable, Footer, Header, Input, Static

    _HAS_TEXTUAL = True
except ImportError:  # pragma: no cover - only hit in minimal environments
    App = object  # type: ignore[assignment,misc]
    ComposeResult = Any  # type: ignore[assignment,misc]
    Binding = None  # type: ignore[assignment,misc]
    Horizontal = object  # type: ignore[assignment,misc]
    VerticalScroll = object  # type: ignore[assignment,misc]
    Button = DataTable = Footer = Header = Input = Static = object  # type: ignore[assignment,misc]
    _HAS_TEXTUAL = False

if RICH_AVAILABLE:
    from rich.console import Group as RichGroup
    from rich.panel import Panel as RichPanel
    from rich.table import Table as RichTable
    from rich.text import Text as RichText
else:  # pragma: no cover
    RichGroup = RichPanel = RichTable = RichText = None  # type: ignore[assignment]


def _matches_query(record: ModelRecord, needle: str) -> bool:
    if not needle:
        return True
    values: list[str] = [
        record.id, record.name, record.kind, record.format_version,
        str(record.metadata.get("description", "")),
        str(record.metadata.get("version", "")),
        str(record.metadata.get("author", "")),
        str(record.metadata.get("architecture", "")),
        str(record.metadata.get("quantization", "")),
        " ".join(record.tags),
    ]
    for key, value in record.embedded_metadata.items():
        values.append(f"{key}={value}")
    for key, value in record.metadata.items():
        if not isinstance(value, (dict, list)):
            values.append(f"{key}={value}")
    return needle in " ".join(values).lower()


def _detail_renderable(record: ModelRecord) -> Any:
    detail = record.to_detail()
    if not RICH_AVAILABLE:
        lines = [
            f"{detail.get('name', '')} [{detail.get('id', '')}]",
            f"status: {'valid' if detail.get('valid') else 'invalid'}",
            f"kind: {detail.get('kind', '')}",
            f"format: qbin {detail.get('format_version', '')}",
            f"size: {human_size(int(detail.get('size_bytes') or 0))}",
            f"modified: {iso_time(detail.get('modified'))}",
            f"path: {detail.get('path', '')}",
            f"qbin: {detail.get('qbin', '')}",
            f"tags: {', '.join(detail.get('tags') or []) or '-'}",
        ]
        meta = detail.get("metadata") or {}
        if meta.get("description"):
            lines.append(f"description: {meta.get('description')}")
        embedded = detail.get("embedded_metadata") or {}
        if embedded:
            lines.append("embedded metadata:")
            for key, value in embedded.items():
                lines.append(f"  {key}: {value}")
        qbin_info = detail.get("qbin_info") or {}
        sections = qbin_info.get("sections") or []
        if sections:
            lines.append("sections:")
            for section in sections:
                lines.append(
                    f"  {section.get('id')} {section.get('name')} "
                    f"size={section.get('size')} count={section.get('count')}"
                )
        for item in detail.get("validation_errors") or []:
            lines.append(f"error: {item}")
        for item in detail.get("warnings") or []:
            lines.append(f"warning: {item}")
        return "\n".join(lines)

    tags = detail.get("tags") or []
    valid = bool(detail.get("valid"))
    grid = RichTable.grid(padding=(0, 1))
    grid.add_column(style="bold cyan", no_wrap=True)
    grid.add_column()
    grid.add_row("ID", RichText(str(detail.get("id", "")), style="bold"))
    grid.add_row("Name", RichText(str(detail.get("name", ""))))
    grid.add_row("Kind", RichText(str(detail.get("kind", ""))))
    grid.add_row("Status", RichText("valid" if valid else "invalid",
                                    style="green" if valid else "red"))
    grid.add_row("Format", RichText("qbin " + str(detail.get("format_version") or "?")))
    grid.add_row("Size", RichText(
        f"{human_size(int(detail.get('size_bytes') or 0))} "
        f"({int(detail.get('size_bytes') or 0)} bytes)"))
    grid.add_row("Modified", RichText(iso_time(detail.get("modified")) or "-"))
    grid.add_row("Created", RichText(iso_time(detail.get("created")) or "-"))
    grid.add_row("Path", RichText(str(detail.get("path", ""))))
    grid.add_row("Qbin", RichText(str(detail.get("qbin") or "-")))
    grid.add_row("Sidecar", RichText(str(detail.get("metadata_path") or "-")))
    grid.add_row("SHA-256", RichText(str(detail.get("sha256") or "-")))
    grid.add_row("Tags", RichText(", ".join(tags) if tags else "-",
                                 style="magenta" if tags else "dim"))
    description = str((detail.get("metadata") or {}).get("description", "") or "-")
    grid.add_row("Description", RichText(description))

    blocks: list[Any] = [
        RichPanel(grid,
                  title=f"Model {detail.get('name', '')} [{detail.get('id', '')}]",
                  border_style="cyan" if valid else "red"),
    ]

    meta = detail.get("metadata") or {}
    if meta:
        rows = RichTable.grid(padding=(0, 1))
        rows.add_column(style="bold cyan", no_wrap=True)
        rows.add_column()
        for key in sorted(meta):
            value = meta[key]
            if isinstance(value, (dict, list)):
                continue
            rows.add_row(str(key), RichText(str(value)))
        if rows.row_count:
            blocks.append(RichPanel(rows, title="Metadata sidecar",
                                    border_style="blue"))

    embedded = detail.get("embedded_metadata") or {}
    if embedded:
        rows = RichTable.grid(padding=(0, 1))
        rows.add_column(style="bold cyan", no_wrap=True)
        rows.add_column()
        for key in sorted(embedded):
            rows.add_row(str(key), RichText(str(embedded[key])))
        blocks.append(RichPanel(rows, title="Embedded qbin metadata",
                                border_style="blue"))

    qbin_info = detail.get("qbin_info") or {}
    if qbin_info:
        facts = RichTable.grid(padding=(0, 1))
        facts.add_column(style="bold cyan", no_wrap=True)
        facts.add_column()
        groups = qbin_info.get("groups") or []
        facts.add_row("Groups", RichText(", ".join(groups) if groups else "-"))
        facts.add_row("Tensors", RichText(str(qbin_info.get("tensor_count", 0))))
        facts.add_row("Graph", RichText(
            f"{qbin_info.get('graph_node_count', 0)} nodes / "
            f"{qbin_info.get('graph_edge_count', 0)} edges"))
        facts.add_row("Vocab", RichText(str(qbin_info.get("vocab_size", 0))))
        facts.add_row("Documents", RichText(str(qbin_info.get("doc_count", 0))))
        blocks.append(RichPanel(facts, title="qbin facts", border_style="blue"))

        sections = qbin_info.get("sections") or []
        if sections:
            table = RichTable(box=None, header_style="bold", show_edge=False,
                              pad_edge=False)
            table.add_column("ID", justify="right")
            table.add_column("Name")
            table.add_column("Kind")
            table.add_column("Size", justify="right")
            table.add_column("Count", justify="right")
            for section in sections:
                table.add_row(
                    str(section.get("id", "")),
                    str(section.get("name", "")),
                    str(section.get("kind_name", "")),
                    str(section.get("size", "")),
                    str(section.get("count", "")),
                )
            blocks.append(RichPanel(table, title="Sections", border_style="blue"))

    problems: list[Any] = []
    for item in detail.get("validation_errors") or []:
        problems.append(RichText("error: " + str(item), style="red"))
    for item in detail.get("warnings") or []:
        problems.append(RichText("warning: " + str(item), style="yellow"))
    if problems:
        blocks.append(RichPanel(
            RichGroup(*problems), title="Validation",
            border_style="red" if detail.get("validation_errors") else "yellow"))

    return RichGroup(*blocks)


if _HAS_TEXTUAL:

    class ModelsBrowserApp(App[None]):
        """Full-screen Textual browser for the local model registry."""

        TITLE = "QWAN Models"
        SUB_TITLE = "Local .qbin registry"
        CSS = """
        Screen {
            layout: vertical;
        }
        #toolbar {
            height: auto;
            padding: 0 1;
        }
        #toolbar Input {
            width: 1fr;
            margin: 0 1 0 0;
        }
        #toolbar Button {
            margin: 0 0 0 1;
            min-width: 10;
        }
        #body {
            height: 1fr;
        }
        #list-pane {
            width: 55%;
            border: solid $primary;
        }
        #detail-pane {
            width: 45%;
            border: solid $primary;
            padding: 0 1;
        }
        #model-table {
            height: 1fr;
        }
        #status {
            height: 1;
            padding: 0 1;
            color: $text-muted;
        }
        """
        BINDINGS = [
            Binding("q", "quit", "Quit"),
            Binding("r", "reload", "Reload"),
            Binding("slash", "focus_search", "Search"),
            Binding("t", "focus_tag_filter", "Filter tag"),
            Binding("a", "focus_tag_input", "Tag input"),
        ]

        def __init__(self, root: Optional[str | Path] = None) -> None:
            super().__init__()
            self.registry = ModelRegistry(root)
            self._records: list[ModelRecord] = []
            self._filtered: list[ModelRecord] = []
            self._selected_id: Optional[str] = None

        def compose(self) -> ComposeResult:
            yield Header()
            with Horizontal(id="toolbar"):
                yield Input(placeholder="Search models...", id="search")
                yield Input(placeholder="Filter tag", id="tag-filter")
                yield Input(placeholder="Tag to add/remove", id="tag-input")
                yield Button("Add tag", id="tag-add", variant="primary")
                yield Button("Remove tag", id="tag-remove", variant="warning")
                yield Button("Reload", id="reload")
            with Horizontal(id="body"):
                with VerticalScroll(id="list-pane"):
                    yield DataTable(id="model-table", cursor_type="row")
                with VerticalScroll(id="detail-pane"):
                    yield Static(id="detail")
            yield Static("Ready", id="status")
            yield Footer()

        def on_mount(self) -> None:
            table = self.query_one("#model-table", DataTable)
            table.focus()
            self.refresh_models()

        # ------------------------------------------------------------ data
        def refresh_models(self, message: Optional[str] = None) -> None:
            try:
                self._records = self.registry.scan(compute_hashes=False)
            except RegistryError as exc:
                self._records = []
                self._set_status(f"error: {exc.message}")
                return
            tags = sorted({tag for record in self._records for tag in record.tags})
            self._all_tags = tags
            self._populate()
            if message:
                self._set_status(message)

        def _filtered_records(self) -> list[ModelRecord]:
            search = str(self.query_one("#search", Input).value or "").strip().lower()
            tag_filter = str(self.query_one("#tag-filter", Input).value or "").strip().lower()
            items: list[ModelRecord] = []
            for record in self._records:
                if not _matches_query(record, search):
                    continue
                if tag_filter and not any(tag_filter in tag for tag in record.tags):
                    continue
                items.append(record)
            items.sort(key=lambda rec: (rec.name.lower(), rec.id))
            return items

        def _populate(self) -> None:
            table = self.query_one("#model-table", DataTable)
            table.clear()
            for label in ("ID", "Name", "Size", "Modified", "Tags", "Status"):
                table.add_column(label)
            filtered = self._filtered_records()
            self._filtered = filtered
            for record in filtered:
                table.add_row(
                    record.id,
                    record.name,
                    human_size(record.size_bytes),
                    iso_time(record.modified),
                    ", ".join(record.tags) if record.tags else "-",
                    "ok" if record.valid else "invalid",
                )
            total_tags = ", ".join(self._all_tags) if self._all_tags else "-"
            self._set_status(
                f"{len(filtered)}/{len(self._records)} model(s) | tags: {total_tags}")
            detail = self.query_one("#detail", Static)
            if not filtered:
                self._selected_id = None
                detail.update("No models match the current filters.")
                return
            index = 0
            if self._selected_id:
                for position, record in enumerate(filtered):
                    if record.id == self._selected_id:
                        index = position
                        break
            self._select_index(index)

        def _select_index(self, index: int) -> None:
            if not self._filtered:
                return
            index = max(0, min(index, len(self._filtered) - 1))
            record = self._filtered[index]
            self._selected_id = record.id
            table = self.query_one("#model-table", DataTable)
            try:
                table.move_cursor(row=index)
            except Exception:
                pass
            self._show_detail(record)

        def _show_detail(self, record: ModelRecord) -> None:
            detail = self.query_one("#detail", Static)
            detail.update(_detail_renderable(record))

        def _set_status(self, text: str) -> None:
            try:
                self.query_one("#status", Static).update(text)
            except Exception:
                pass

        # ---------------------------------------------------------- events
        def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
            row_index = getattr(event, "cursor_row", None)
            if row_index is None:
                coordinate = getattr(event, "coordinate", None)
                row_index = getattr(coordinate, "row", None)
            if row_index is None or row_index < 0 or row_index >= len(self._filtered):
                return
            record = self._filtered[row_index]
            self._selected_id = record.id
            self._show_detail(record)

        def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
            row_index = getattr(event, "cursor_row", None)
            if row_index is None:
                coordinate = getattr(event, "coordinate", None)
                row_index = getattr(coordinate, "row", None)
            if row_index is not None and 0 <= row_index < len(self._filtered):
                self._select_index(row_index)

        def on_input_changed(self, event: Input.Changed) -> None:
            if event.input.id in ("search", "tag-filter"):
                self._populate()

        def on_input_submitted(self, event: Input.Submitted) -> None:
            if event.input.id == "tag-input":
                self._apply_tag(add=True)
            elif event.input.id == "search":
                self.query_one("#model-table", DataTable).focus()

        def on_button_pressed(self, event: Button.Pressed) -> None:
            button_id = event.button.id or ""
            if button_id == "reload":
                self._selected_id = None
                self.refresh_models("Registry reloaded")
            elif button_id == "tag-add":
                self._apply_tag(add=True)
            elif button_id == "tag-remove":
                self._apply_tag(add=False)

        def _apply_tag(self, *, add: bool) -> None:
            if not self._selected_id:
                self._set_status("Select a model before editing tags")
                return
            raw = str(self.query_one("#tag-input", Input).value or "").strip()
            if not raw:
                self._set_status("Enter a tag in the tag input box")
                return
            parts = [part for chunk in raw.split(",") for part in chunk.split()]
            try:
                if add:
                    record = self.registry.add_tags(self._selected_id, parts)
                    message = f"Added {', '.join(normalize_tags(parts))} to {record.id}"
                else:
                    record = self.registry.remove_tags(self._selected_id, parts)
                    message = f"Removed {', '.join(normalize_tags(parts))} from {record.id}"
            except RegistryError as exc:
                self._set_status(f"error: {exc.message}")
                return
            self._selected_id = record.id
            self.query_one("#tag-input", Input).value = ""
            self.refresh_models(message)

        # --------------------------------------------------------- actions
        def action_reload(self) -> None:
            self._selected_id = None
            self.refresh_models("Registry reloaded")

        def action_focus_search(self) -> None:
            self.query_one("#search", Input).focus()

        def action_focus_tag_filter(self) -> None:
            self.query_one("#tag-filter", Input).focus()

        def action_focus_tag_input(self) -> None:
            self.query_one("#tag-input", Input).focus()

else:

    class ModelsBrowserApp:  # type: ignore[no-redef]
        """Placeholder used when Textual is unavailable."""

        def __init__(self, root: Optional[str | Path] = None) -> None:
            raise RuntimeError(
                "The interactive model browser requires the 'textual' package. "
                "Install it or use the non-interactive ls/info commands."
            )


def create_browser_app(root: Optional[str | Path] = None) -> Any:
    if not _HAS_TEXTUAL:
        raise RuntimeError(
            "The interactive model browser requires the 'textual' package.")
    return ModelsBrowserApp(root)


def run_browser(root: Optional[str | Path] = None) -> Any:
    app = create_browser_app(root)
    return app.run()


__all__ = [
    "ModelsBrowserApp",
    "create_browser_app",
    "run_browser",
]
