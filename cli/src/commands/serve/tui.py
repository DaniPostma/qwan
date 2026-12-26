"""Live request-log TUI for ``qwan serve`` (Textual with Rich fallback helpers).

Textual is imported lazily/optionally so the serve package still works in
headless environments and in plain ``--no-tui`` mode.  If Textual is missing
the caller falls back to the structured plain/JSON request output.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, List, Optional

from .config import ServeConfig
from .logstore import RequestLogEntry, RequestLogStore
from .output import OutputWriter

try:  # pragma: no cover - exercised only when optional dependency is installed
    from textual.app import App, ComposeResult
    from textual.containers import Horizontal, Vertical
    from textual.widgets import DataTable, Footer, Header, Input, Static

    TEXTUAL_AVAILABLE = True
    _TEXTUAL_IMPORT_ERROR: Optional[BaseException] = None
except Exception as exc:  # pragma: no cover - optional dependency
    App = object  # type: ignore[assignment,misc]
    ComposeResult = Any  # type: ignore[assignment,misc]
    Horizontal = Vertical = object  # type: ignore[assignment,misc]
    DataTable = Footer = Header = Input = Static = object  # type: ignore[assignment,misc]
    TEXTUAL_AVAILABLE = False
    _TEXTUAL_IMPORT_ERROR = exc

try:  # Rich ships with Textual, but keep the fallback independent.
    from rich.console import Console as RichConsole
    from rich.table import Table as RichTable

    RICH_AVAILABLE = True
except Exception:  # pragma: no cover - optional dependency
    RichConsole = None  # type: ignore[assignment,misc]
    RichTable = None  # type: ignore[assignment,misc]
    RICH_AVAILABLE = False


def render_log_table_rich(
    store: RequestLogStore,
    *,
    limit: int = 25,
    search: Optional[str] = None,
) -> str:
    """Render a one-shot live-log snapshot as a Rich table or plain text."""
    entries = store.snapshot(limit=limit, search=search)
    if RICH_AVAILABLE and RichConsole is not None and RichTable is not None:
        table = RichTable(title="QWAN serve request log", expand=False)
        table.add_column("Seq", justify="right")
        table.add_column("Time")
        table.add_column("Method")
        table.add_column("Path")
        table.add_column("Status", justify="right")
        table.add_column("ms", justify="right")
        table.add_column("Outcome")
        for entry in entries:
            target = entry.path + (f"?{entry.query}" if entry.query else "")
            table.add_row(
                str(entry.seq),
                entry.timestamp,
                entry.method,
                target,
                str(entry.status),
                f"{entry.duration_ms:.2f}",
                entry.outcome or "-",
            )
        console = RichConsole(record=True, width=120, force_terminal=False)
        console.print(table)
        return console.export_text()
    lines = ["QWAN serve request log"]
    if not entries:
        lines.append("(no requests recorded)")
    for entry in entries:
        lines.append(entry.format_plain())
    return "\n".join(lines)


if TEXTUAL_AVAILABLE:

    class ServeLogApp(App):
        """Textual application showing a live, filterable request log table."""

        TITLE = "QWAN serve — request log"
        CSS = """
        Screen {
            layout: vertical;
        }
        #summary {
            height: auto;
            padding: 0 1;
        }
        #controls {
            height: auto;
            padding: 0 1;
        }
        #filter {
            width: 1fr;
        }
        #status {
            width: auto;
            padding: 0 1;
            content-align: right middle;
        }
        #log-table {
            height: 1fr;
        }
        """

        BINDINGS = [
            ("q", "request_quit", "Quit"),
            ("c", "clear_log", "Clear"),
            ("p", "toggle_pause", "Pause"),
            ("r", "refresh_now", "Refresh"),
            ("e", "export_log", "Export"),
            ("/", "focus_filter", "Filter"),
            ("escape", "blur_filter", "Unfocus"),
        ]

        def __init__(
            self,
            store: RequestLogStore,
            *,
            config: Optional[ServeConfig] = None,
            controller: Any = None,
            output: Optional[OutputWriter] = None,
            service_version: str = "2.0.0",
            url: Optional[str] = None,
            refresh_interval: float = 0.5,
            max_rows: int = 200,
        ) -> None:
            super().__init__()
            self.store = store
            self.config = config
            self.controller = controller
            self.output = output
            self.service_version = service_version
            self.url = url
            self.refresh_interval = max(0.1, float(refresh_interval))
            self.max_rows = max(10, int(max_rows))
            self._paused = False
            self._last_count = 0
            self._last_seq = 0
            self._started_at = time.time()

        def compose(self) -> ComposeResult:
            yield Header(show_clock=True)
            with Vertical():
                yield Static("Starting QWAN serve log view…", id="summary")
                with Horizontal(id="controls"):
                    yield Input(
                        placeholder="Filter by path, method, status, request id, client, outcome…",
                        id="filter",
                    )
                    yield Static("", id="status")
                yield DataTable(id="log-table", zebra_stripes=True)
            yield Footer()

        def on_mount(self) -> None:
            table = self.query_one("#log-table", DataTable)
            table.cursor_type = "row"
            table.add_columns(
                "Seq",
                "Time",
                "Method",
                "Path",
                "Status",
                "ms",
                "Client",
                "Outcome",
            )
            self.set_interval(self.refresh_interval, self.refresh_logs)
            self.refresh_logs()

        def _search_text(self) -> str:
            try:
                return self.query_one("#filter", Input).value.strip()
            except Exception:
                return ""

        def _update_summary(self, shown: int) -> None:
            stats = self.store.stats()
            config_bits: List[str] = []
            if self.config is not None:
                config_bits.append(f"model={self.config.model_id}")
                config_bits.append(f"workers={self.config.workers}")
                if self.config.auth_enabled:
                    config_bits.append("auth=on")
                if self.config.rate_limit.enabled:
                    config_bits.append(
                        f"rate={self.config.rate_limit.limit}/{self.config.rate_limit.window_seconds:g}s"
                    )
            endpoint = self.url or (
                f"http://{self.config.host}:{self.config.port}" if self.config else ""
            )
            summary = (
                f"QWAN serve {self.service_version}  {endpoint}  "
                + "  ".join(config_bits)
                + f"  |  stored={stats['stored']}/{stats['capacity']}  "
                f"shown={shown}  avg={stats['average_duration_ms']:.2f}ms"
            )
            try:
                self.query_one("#summary", Static).update(summary)
            except Exception:
                pass

        def _update_status(self, shown: int, total: int) -> None:
            state = "PAUSED" if self._paused else "LIVE"
            filter_note = f" filter={self._search_text()!r}" if self._search_text() else ""
            text = f"{state}  shown={shown}/{total}{filter_note}"
            try:
                self.query_one("#status", Static).update(text)
            except Exception:
                pass

        def refresh_logs(self) -> None:
            if self._paused:
                return
            try:
                table = self.query_one("#log-table", DataTable)
            except Exception:
                return
            search = self._search_text() or None
            entries = self.store.snapshot(limit=self.max_rows, search=search)
            total = len(self.store)
            try:
                table.clear(columns=False)
            except TypeError:
                table.clear()
            for entry in entries:
                target = entry.path + (f"?{entry.query}" if entry.query else "")
                table.add_row(
                    str(entry.seq),
                    entry.timestamp.split("T", 1)[-1].rstrip("Z"),
                    entry.method,
                    target,
                    str(entry.status),
                    f"{entry.duration_ms:.2f}",
                    entry.client,
                    entry.outcome or "-",
                    key=str(entry.seq),
                )
            if entries:
                self._last_seq = entries[-1].seq
                self._last_count = len(entries)
            try:
                table.scroll_end(animate=False)
            except Exception:
                pass
            self._update_summary(len(entries))
            self._update_status(len(entries), total)

        def on_input_changed(self, event: Any) -> None:
            try:
                if getattr(event, "input", None) is not None and event.input.id != "filter":
                    return
            except Exception:
                pass
            if not self._paused:
                self.refresh_logs()
            else:
                try:
                    self._update_status(
                        len(self.store.snapshot(limit=self.max_rows, search=self._search_text() or None)),
                        len(self.store),
                    )
                except Exception:
                    pass

        def on_input_submitted(self, event: Any) -> None:
            try:
                self.query_one("#log-table", DataTable).focus()
            except Exception:
                pass

        def action_request_quit(self) -> None:
            self.exit()

        def action_clear_log(self) -> None:
            self.store.clear()
            self._last_seq = 0
            self._last_count = 0
            self.refresh_logs()
            try:
                self.notify("Request log cleared.", timeout=2)
            except Exception:
                pass

        def action_toggle_pause(self) -> None:
            self._paused = not self._paused
            if not self._paused:
                self.refresh_logs()
            else:
                self._update_status(self._last_count, len(self.store))
            try:
                self.notify("Paused live refresh." if self._paused else "Resumed live refresh.", timeout=2)
            except Exception:
                pass

        def action_refresh_now(self) -> None:
            self.refresh_logs()

        def action_focus_filter(self) -> None:
            try:
                self.query_one("#filter", Input).focus()
            except Exception:
                pass

        def action_blur_filter(self) -> None:
            try:
                self.query_one("#log-table", DataTable).focus()
            except Exception:
                pass

        def action_export_log(self) -> None:
            target = Path(
                (self.config.log_file if self.config and self.config.log_file else None)
                or "qwan-serve-requests.jsonl"
            )
            try:
                written = self.store.export_jsonl(target)
                self.notify(f"Exported {len(self.store)} requests to {written}", timeout=3)
            except Exception as exc:
                self.notify(f"Export failed: {exc}", severity="error", timeout=4)

else:

    class ServeLogApp:  # type: ignore[no-redef]
        """Placeholder facade used when Textual is not installed."""

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            raise RuntimeError(
                "Textual is not available; install the CLI extras or run without --tui"
                + (f" ({_TEXTUAL_IMPORT_ERROR})" if _TEXTUAL_IMPORT_ERROR else "")
            )


def run_log_tui(
    store: RequestLogStore,
    *,
    config: Optional[ServeConfig] = None,
    controller: Any = None,
    output: Optional[OutputWriter] = None,
    service_version: str = "2.0.0",
    url: Optional[str] = None,
    refresh_interval: float = 0.5,
) -> None:
    """Launch the blocking Textual request-log UI."""
    if not TEXTUAL_AVAILABLE:
        raise RuntimeError(
            "Textual is not installed; the live TUI is unavailable"
            + (f" ({_TEXTUAL_IMPORT_ERROR})" if _TEXTUAL_IMPORT_ERROR else "")
        )
    app = ServeLogApp(
        store,
        config=config,
        controller=controller,
        output=output,
        service_version=service_version,
        url=url,
        refresh_interval=refresh_interval,
    )
    app.run()


__all__ = [
    "RICH_AVAILABLE",
    "ServeLogApp",
    "TEXTUAL_AVAILABLE",
    "render_log_table_rich",
    "run_log_tui",
]
