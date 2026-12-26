"""Pack viewer: Rich table fallback and interactive Textual TUI."""

from __future__ import annotations

import sys
from typing import Any

from .errors import PackError
from .format import read_bundle_info
from .models import BundleEntry, BundleInfo


def human_size(value: int) -> str:
    """Format a byte count using binary units."""
    size = float(value)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if abs(size) < 1024.0 or unit == "TiB":
            if unit == "B":
                return f"{int(size)} B"
            return f"{size:.1f} {unit}"
        size /= 1024.0
    return f"{value} B"


def _short_sha(value: str, length: int = 16) -> str:
    return value if len(value) <= length else value[:length] + "\u2026"


def _compression_summary(info: BundleInfo) -> str:
    counts = info.compression_summary
    return ", ".join(f"{name}: {counts[name]}" for name in sorted(counts))


def bundle_summary_lines(info: BundleInfo) -> list[tuple[str, str]]:
    manifest = info.manifest
    bundle = manifest.get("bundle", {})
    ratios = []
    total = int(bundle.get("total_size", 0))
    payload = int(bundle.get("payload_size", 0))
    if total:
        ratios.append(f"{(payload / total) * 100:.1f}% of original")
    lines = [
        ("Bundle", info.name or "(unnamed)"),
        ("File", info.path),
        ("Format", f"{bundle.get('format', 'qwpack')} v{bundle.get('format_version', '?')}"),
        ("Bundle ID", info.bundle_id),
        ("Created", str(manifest.get("created_at", ""))),
        ("Entries", str(len(info.entries))),
        ("Original size", human_size(total)),
        ("Payload size", human_size(payload) + (f" ({', '.join(ratios)})" if ratios else "")),
        ("Bundle size", human_size(info.file_size)),
        ("Compression", _compression_summary(info) or "-"),
        ("Qbin model", str(manifest.get("model", {}).get("primary") or "-")),
    ]
    if manifest.get("deterministic"):
        lines.append(("Deterministic", "yes"))
    if bundle.get("description"):
        lines.append(("Description", str(bundle["description"])))
    return lines


def print_bundle_summary(info: BundleInfo, console: Any | None = None) -> None:
    from rich.console import Console
    from rich.panel import Panel
    from rich.table import Table

    active = console or Console()
    grid = Table.grid(padding=(0, 2))
    grid.add_column(style="bold cyan", no_wrap=True)
    grid.add_column()
    for label, value in bundle_summary_lines(info):
        grid.add_row(label, value)
    active.print(Panel(grid, title="QWPACK bundle", border_style="cyan"))


def entries_table(info: BundleInfo) -> Any:
    from rich.table import Table

    table = Table(
        title=f"Entries ({len(info.entries)})",
        show_lines=False,
        header_style="bold cyan",
        expand=False,
    )
    table.add_column("#", justify="right", style="dim", no_wrap=True)
    table.add_column("Path", style="bold", overflow="fold")
    table.add_column("Kind", no_wrap=True)
    table.add_column("Compression", no_wrap=True)
    table.add_column("Size", justify="right", no_wrap=True)
    table.add_column("Packed", justify="right", no_wrap=True)
    table.add_column("CRC32", no_wrap=True)
    table.add_column("SHA-256", overflow="fold")
    table.add_column("Mode", no_wrap=True)
    for index, entry in enumerate(info.entries, start=1):
        ratio = (
            f"{(entry.compressed_size / entry.size) * 100:.0f}%"
            if entry.size
            else "n/a"
        )
        table.add_row(
            str(index),
            entry.path,
            entry.kind,
            entry.compression,
            human_size(entry.size),
            f"{human_size(entry.compressed_size)} ({ratio})",
            f"{entry.crc32:08x}",
            entry.sha256,
            f"{entry.mode & 0o777:04o}",
        )
    return table


def render_bundle_table(info: BundleInfo, console: Any | None = None) -> None:
    from rich.console import Console

    active = console or Console()
    print_bundle_summary(info, active)
    active.print(entries_table(info))


def _print_plain_table(info: BundleInfo) -> None:
    print(f"Bundle: {info.name or '(unnamed)'}  ({info.path})")
    print(f"Bundle ID: {info.bundle_id}")
    print(f"Entries: {len(info.entries)}  Compression: {_compression_summary(info)}")
    header = (
        f"{'PATH':<40} {'KIND':<8} {'COMPRESSION':<11} "
        f"{'SIZE':>10} {'PACKED':>10} {'CRC32':<8} {'SHA256'}"
    )
    print(header)
    print("-" * len(header))
    for entry in info.entries:
        print(
            f"{entry.path:<40} {entry.kind:<8} {entry.compression:<11} "
            f"{entry.size:>10} {entry.compressed_size:>10} "
            f"{entry.crc32:08x} {entry.sha256}"
        )


def _create_textual_app(info: BundleInfo) -> Any:
    from textual.app import App, ComposeResult
    from textual.containers import Vertical
    from textual.widgets import DataTable, Footer, Header, Static

    class PackViewerApp(App[None]):
        """Read-only TUI viewer for a QWPACK bundle."""

        TITLE = "QWAN Pack Viewer"
        SUB_TITLE = info.name or info.path
        CSS = """
        Screen {
            layout: vertical;
        }
        #summary {
            height: auto;
            padding: 1 2;
            border: round $accent;
        }
        #entries {
            height: 1fr;
        }
        #detail {
            height: auto;
            min-height: 5;
            padding: 1 2;
            border: round $panel;
        }
        """
        BINDINGS = [
            ("q", "quit", "Quit"),
            ("d", "toggle_detail", "Details"),
        ]

        def __init__(self, bundle_info: BundleInfo) -> None:
            super().__init__()
            self.bundle_info = bundle_info
            self._entries_by_path = {
                entry.path: entry for entry in bundle_info.entries
            }
            self._detail_visible = True

        def compose(self) -> ComposeResult:
            yield Header(show_clock=False)
            summary = "\n".join(
                f"[bold cyan]{label}:[/] {value}"
                for label, value in bundle_summary_lines(self.bundle_info)
            )
            yield Static(summary, id="summary")
            table: DataTable[str] = DataTable(
                id="entries", zebra_stripes=True, cursor_type="row"
            )
            yield table
            yield Static(
                "Select an entry to inspect its full checksum and metadata.",
                id="detail",
            )
            yield Footer()

        def on_mount(self) -> None:
            table = self.query_one("#entries", DataTable)
            table.add_columns(
                "Path",
                "Kind",
                "Compression",
                "Size",
                "Packed",
                "CRC32",
                "SHA-256",
                "Mode",
            )
            for entry in self.bundle_info.entries:
                table.add_row(
                    entry.path,
                    entry.kind,
                    entry.compression,
                    human_size(entry.size),
                    human_size(entry.compressed_size),
                    f"{entry.crc32:08x}",
                    entry.sha256,
                    f"{entry.mode & 0o777:04o}",
                    key=entry.path,
                )
            if self.bundle_info.entries:
                table.focus()
                self._show_detail(self.bundle_info.entries[0])

        def _show_detail(self, entry: BundleEntry) -> None:
            detail = self.query_one("#detail", Static)
            ratio = (
                f"{(entry.compressed_size / entry.size) * 100:.1f}%"
                if entry.size
                else "n/a"
            )
            lines = [
                f"[bold]{entry.path}[/]",
                f"kind={entry.kind}  compression={entry.compression}  "
                f"mode={entry.mode & 0o777:04o}",
                f"size={entry.size}  packed={entry.compressed_size} ({ratio})  "
                f"offset={entry.offset}",
                f"crc32={entry.crc32:08x}  blob_crc32={entry.blob_crc32:08x}",
                f"sha256={entry.sha256}",
            ]
            if entry.mime:
                lines.append(f"mime={entry.mime}")
            if entry.role:
                lines.append(f"role={entry.role}")
            detail.update("\n".join(lines))

        def on_data_table_row_highlighted(
            self, event: DataTable.RowHighlighted
        ) -> None:
            value = getattr(getattr(event, "row_key", None), "value", None)
            if value is None and event.cursor_row is not None:
                try:
                    value = self.bundle_info.entries[event.cursor_row].path
                except IndexError:
                    value = None
            if value is not None and value in self._entries_by_path:
                self._show_detail(self._entries_by_path[value])

        def action_toggle_detail(self) -> None:
            detail = self.query_one("#detail", Static)
            self._detail_visible = not self._detail_visible
            detail.display = self._detail_visible

    return PackViewerApp(info)


def create_viewer_app(info: BundleInfo) -> Any:
    """Create the interactive Textual app for ``info`` (lazy imports)."""
    return _create_textual_app(info)


def run_viewer(
    bundle_path: str,
    *,
    plain: bool = False,
    console: Any | None = None,
    info: BundleInfo | None = None,
    interactive: bool | None = None,
) -> int:
    """Show the pack viewer. Falls back to a Rich/plain table when non-TTY."""
    bundle_info = info or read_bundle_info(bundle_path)
    use_tui = (not plain) and (interactive if interactive is not None else sys.stdout.isatty())
    if use_tui:
        try:
            app = create_viewer_app(bundle_info)
        except ImportError:
            app = None
        if app is not None:
            app.run()
            return 0
    try:
        render_bundle_table(bundle_info, console=console)
    except ImportError:
        _print_plain_table(bundle_info)
    return 0


def viewer_main(bundle_path: str, *, plain: bool = False, json_mode: bool = False) -> int:
    """Small helper used by CLI entry points; returns process exit code."""
    if json_mode:
        info = read_bundle_info(bundle_path)
        print(_json_dumps(info.to_dict()))
        return 0
    return run_viewer(bundle_path, plain=plain)


def _json_dumps(payload: Any) -> str:
    import json

    return json.dumps(payload, indent=2, sort_keys=True)


__all__ = [
    "bundle_summary_lines",
    "create_viewer_app",
    "entries_table",
    "human_size",
    "print_bundle_summary",
    "render_bundle_table",
    "run_viewer",
    "viewer_main",
]

# Keep PackError imported for callers catching viewer-related errors via module.
_ = PackError
