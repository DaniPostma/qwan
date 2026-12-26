"""Live Textual compile view.

Pipeline stages (parse/lower/fold/fuse/layout/emit) each have a progress bar;
the right pane shows diagnostics, the output manifest, section directory, raw
manifest JSON, and logs. Compilation always runs in a worker thread so the TUI
stays responsive while the native command or HTTP bridge streams events.
"""

from __future__ import annotations

import threading
from typing import Optional

from textual import work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import DataTable, Footer, Header, ProgressBar, RichLog, Static, TabbedContent, TabPane

from .diagnostics import format_diagnostic
from .manifest import format_bytes, manifest_to_json, summary_rows
from .models import (
    STAGE_ORDER,
    CancelToken,
    CompileOptions,
    CompileResult,
    Diagnostic,
    LogEntry,
    Stage,
    StageState,
    StageUpdate,
)
from .runner import RunnerCallbacks, error_result, run_once
from .watch import WatchSession, collect_watch_paths


class CompileTuiApp(App[int]):
    """Interactive live compile view."""

    TITLE = "qwan compile"
    SUB_TITLE = "live compilation pipeline"
    CSS = """
    Screen {
        layout: vertical;
    }
    #compile-body {
        height: 1fr;
    }
    #pipeline-pane {
        width: 40%;
        min-width: 34;
        border-right: solid $primary;
        padding: 1 2;
    }
    #detail-pane {
        width: 60%;
        padding: 0 1;
    }
    .pane-title {
        text-style: bold;
        margin-bottom: 1;
    }
    .stage-row {
        height: auto;
        margin-bottom: 1;
    }
    .stage-label {
        text-style: bold;
        height: auto;
    }
    .stage-message {
        color: $text-muted;
        height: auto;
    }
    #overall-status {
        margin-top: 1;
        text-style: bold;
        height: auto;
    }
    #detail-tabs {
        height: 1fr;
    }
    DataTable {
        height: 1fr;
    }
    RichLog {
        height: 1fr;
    }
    #manifest-scroll {
        height: 1fr;
        padding: 1;
    }
    """

    BINDINGS = [
        Binding("q", "quit", "Quit"),
        Binding("c", "cancel", "Cancel"),
        Binding("r", "rerun", "Rerun"),
    ]

    def __init__(
        self,
        options: CompileOptions,
        source_text: str,
        watch_session: Optional[WatchSession] = None,
        iteration: int = 0,
        changed_files: Optional[list[str]] = None,
    ) -> None:
        super().__init__()
        self.options = options
        self._initial_source = source_text
        self.watch_session = watch_session
        self._iteration = iteration
        self._changed_files = list(changed_files or [])
        self._cancel_token: Optional[CancelToken] = None
        self._stop_watch = threading.Event()
        self._running = False
        self._exit_code = 0
        self._last_result: Optional[CompileResult] = None
        self._seen_diagnostics: set[tuple[object, ...]] = set()
        if self.watch_session is not None:
            # Capture the baseline before the first compile so edits made while
            # compiling are noticed on the next watch poll.
            self.watch_session.baseline()

    # -- layout -------------------------------------------------------------

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        with Horizontal(id="compile-body"):
            with VerticalScroll(id="pipeline-pane"):
                yield Static("PIPELINE", classes="pane-title")
                for stage in STAGE_ORDER:
                    with Vertical(classes="stage-row"):
                        yield Static(
                            f"{stage.value:<7} pending",
                            id=f"stage-label-{stage.value}",
                            classes="stage-label",
                            markup=False,
                        )
                        yield ProgressBar(
                            total=100,
                            show_percentage=True,
                            show_eta=False,
                            id=f"stage-bar-{stage.value}",
                        )
                        yield Static("", id=f"stage-msg-{stage.value}", classes="stage-message", markup=False)
                yield Static("Ready", id="overall-status", markup=False)
            with Vertical(id="detail-pane"):
                with TabbedContent(id="detail-tabs"):
                    with TabPane("Diagnostics", id="tab-diagnostics"):
                        yield DataTable(id="diag-table", cursor_type="row", zebra_stripes=True)
                    with TabPane("Manifest", id="tab-manifest"):
                        with VerticalScroll(id="manifest-scroll"):
                            yield Static("No manifest yet", id="manifest-summary", markup=False)
                    with TabPane("Sections", id="tab-sections"):
                        yield DataTable(id="sections-table", cursor_type="row", zebra_stripes=True)
                    with TabPane("JSON", id="tab-json"):
                        yield RichLog(id="manifest-json", markup=False, wrap=True)
                    with TabPane("Logs", id="tab-logs"):
                        yield RichLog(id="log-view", markup=False, wrap=True)
        yield Footer()

    def on_mount(self) -> None:
        diag_table = self.query_one("#diag-table", DataTable)
        diag_table.add_columns("Severity", "Code", "Location", "Message")
        sections_table = self.query_one("#sections-table", DataTable)
        sections_table.add_columns("ID", "Kind", "Name", "Offset", "Size", "Count", "Align", "CRC32C")
        self._set_overall(f"Compiling {self.options.input_spec} → {self.options.output_path}")
        self._start_compile(self._initial_source, self._changed_files, self._iteration)

    def on_unmount(self) -> None:
        self._stop_watch.set()
        token = self._cancel_token
        if token is not None:
            token.cancel("view closed")

    # -- actions ------------------------------------------------------------

    def action_quit(self) -> None:
        self._stop_watch.set()
        token = self._cancel_token
        if token is not None:
            token.cancel("quit")
        self.exit(self._exit_code)

    def action_cancel(self) -> None:
        token = self._cancel_token
        if not self._running:
            if self.watch_session is not None:
                self._set_overall("Watching for changes… (press q to quit)")
            else:
                self._set_overall("Nothing to cancel")
            return
        if token is not None and not token.is_cancelled():
            token.cancel("cancelled by user")
            self._set_overall("Cancelling compile…")

    def action_rerun(self) -> None:
        if self._running:
            self._set_overall("Compile already in progress (press c to cancel)")
            return
        if self.watch_session is not None:
            self._set_overall("Watching for changes… (press r not needed)")
            return
        source = self._read_source()
        if source is None:
            self._show_failure(
                error_result(
                    self.options,
                    "INPUT_READ_ERROR",
                    f"cannot read input spec: {self.options.input_spec}",
                    self._iteration,
                    [],
                )
            )
            return
        self._iteration += 1
        self._reset_run("Rerunning compile…")
        self._start_compile(source, [], self._iteration)

    # -- worker -------------------------------------------------------------

    def _start_compile(self, source_text: str, changed: list[str], iteration: int) -> None:
        self._reset_run("Compiling…", changed, iteration)
        self._compile_worker(source_text, list(changed), iteration)

    @work(thread=True, exclusive=True, group="compile")
    def _compile_worker(self, source_text: str, changed: list[str], iteration: int) -> None:
        self._running = True
        try:
            while True:
                token = CancelToken()
                self._cancel_token = token
                callbacks = RunnerCallbacks(
                    on_stage=lambda update: self._call_ui(self._on_stage, update),
                    on_diagnostic=lambda diag: self._call_ui(self._on_diagnostic, diag),
                    on_log=lambda entry: self._call_ui(self._on_log, entry),
                )
                result = run_once(
                    self.options,
                    source_text,
                    callbacks,
                    token,
                    iteration=iteration,
                    changed_files=changed,
                )
                self._call_ui(self._on_result, result)
                if self.watch_session is None:
                    return
                self._call_ui(self._on_watch_wait)
                while not self._stop_watch.is_set():
                    changes = self.watch_session.wait_for_change(self._stop_watch)
                    if changes is None:
                        return
                    new_source = self._read_source()
                    iteration += 1
                    changed = changes
                    if new_source is None:
                        failure = error_result(
                            self.options,
                            "INPUT_READ_ERROR",
                            f"cannot read input spec: {self.options.input_spec}",
                            iteration,
                            changed,
                        )
                        self._call_ui(self._on_recompile_start, changed, iteration)
                        self._call_ui(self._on_result, failure)
                        continue
                    source_text = new_source
                    if self.watch_session is not None:
                        self.watch_session.extend_paths(
                            collect_watch_paths(self.options, source_text)
                        )
                    self._call_ui(self._on_recompile_start, changed, iteration)
                    break
                else:
                    return
                if self._stop_watch.is_set():
                    return
        finally:
            self._running = False

    def _call_ui(self, fn, *args) -> None:
        try:
            self.call_from_thread(fn, *args)
        except Exception:
            # App may be shutting down while the worker unwinds.
            pass

    def _read_source(self) -> Optional[str]:
        path = self.options.source_path
        if path is None:
            return self._initial_source
        try:
            return path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return None

    # -- UI updates (always on the app thread) ------------------------------

    def _reset_run(self, status: str, changed: Optional[list[str]] = None, iteration: int = 0) -> None:
        self._seen_diagnostics = set()
        for stage in STAGE_ORDER:
            label = self.query_one(f"#stage-label-{stage.value}", Static)
            label.update(f"{stage.value:<7} pending")
            bar = self.query_one(f"#stage-bar-{stage.value}", ProgressBar)
            try:
                bar.update(progress=0, total=100)
            except Exception:
                pass
            msg = self.query_one(f"#stage-msg-{stage.value}", Static)
            msg.update("")
        try:
            self.query_one("#diag-table", DataTable).clear()
        except Exception:
            pass
        try:
            self.query_one("#sections-table", DataTable).clear()
        except Exception:
            pass
        try:
            self.query_one("#manifest-summary", Static).update("No manifest yet")
            self.query_one("#manifest-json", RichLog).clear()
        except Exception:
            pass
        if changed:
            names = ", ".join(changed[:4])
            if len(changed) > 4:
                names += f" (+{len(changed) - 4} more)"
            self._set_overall(f"[watch #{iteration}] Change detected: {names} — {status}")
        elif iteration:
            self._set_overall(f"[watch #{iteration}] {status}")
        else:
            self._set_overall(status)

    def _set_overall(self, text: str) -> None:
        try:
            self.query_one("#overall-status", Static).update(text)
        except Exception:
            pass

    def _on_stage(self, update: StageUpdate) -> None:
        state_text = update.state.value
        try:
            self.query_one(f"#stage-label-{update.stage.value}", Static).update(
                f"{update.stage.value:<7} {state_text}"
            )
            bar = self.query_one(f"#stage-bar-{update.stage.value}", ProgressBar)
            pct = int(round(max(0.0, min(1.0, update.fraction)) * 100))
            bar.update(progress=pct, total=100)
            self.query_one(f"#stage-msg-{update.stage.value}", Static).update(update.message or "")
        except Exception:
            pass
        self._set_overall(
            f"{update.stage.value}: {state_text} — {int(round(update.fraction * 100))}% "
            f"(overall {int(round(update.overall * 100))}%)"
            + (f" — {update.message}" if update.message else "")
        )

    def _on_diagnostic(self, diag: Diagnostic) -> None:
        key = diag.key()
        if key in self._seen_diagnostics:
            return
        self._seen_diagnostics.add(key)
        try:
            table = self.query_one("#diag-table", DataTable)
            table.add_row(
                diag.severity.upper(),
                diag.code or "—",
                diag.location(),
                diag.message,
            )
        except Exception:
            pass

    def _on_log(self, entry: LogEntry) -> None:
        if entry.level == "debug" and self.options.verbose < 2:
            return
        try:
            self.query_one("#log-view", RichLog).write(f"[{entry.level}] {entry.message}")
        except Exception:
            pass

    def _on_watch_wait(self) -> None:
        self._running = False
        self._set_overall("Watching for changes… (q quit, c cancel, r rerun)")

    def _on_recompile_start(self, changed: list[str], iteration: int) -> None:
        self._running = True
        self._reset_run("Recompiling…", changed, iteration)

    def _on_result(self, result: CompileResult) -> None:
        self._last_result = result
        self._exit_code = int(result.exit_code)
        self._running = False
        self._cancel_token = None
        if result.ok:
            self._populate_manifest(result)
            self._set_overall(
                f"Compile OK — {format_bytes(result.size)} in {result.duration_ms:.0f} ms "
                f"(q quit, r rerun)"
            )
            try:
                self.query_one("#log-view", RichLog).write(
                    f"compile ok: {result.output_path} ({format_bytes(result.size)})"
                )
            except Exception:
                pass
        else:
            self._show_failure(result)
        # Ensure the diagnostics pane reflects anything delivered on the result.
        for diag in result.diagnostics:
            self._on_diagnostic(diag)

    def _show_failure(self, result: CompileResult) -> None:
        self._last_result = result
        self._exit_code = int(result.exit_code)
        self._cancel_token = None
        for diag in result.diagnostics:
            self._on_diagnostic(diag)
        code = result.error.get("code", "COMPILE_ERROR") if result.error else "COMPILE_ERROR"
        message = result.error.get("message", "") if result.error else ""
        if result.exit_code == 4:
            self._set_overall(f"Compile cancelled [{code}]{': ' + message if message else ''}")
        else:
            self._set_overall(
                f"Compile failed [{code}, exit {result.exit_code}]{': ' + message if message else ''} "
                f"(diagnostics tab has details)"
            )
        try:
            log = self.query_one("#log-view", RichLog)
            for diag in result.diagnostics:
                log.write(format_diagnostic(diag))
            log.write(f"compile failed: {code} {message}".rstrip())
        except Exception:
            pass

    def _populate_manifest(self, result: CompileResult) -> None:
        try:
            rows = summary_rows(
                result.manifest,
                result.sections,
                result.checksums,
                output_path=result.output_path,
                size=result.size,
            )
            width = max((len(label) for label, _ in rows), default=0)
            text = "\n".join(f"{label:<{width}}  {value}" for label, value in rows)
            self.query_one("#manifest-summary", Static).update(text or "No manifest metadata")
            sections = self.query_one("#sections-table", DataTable)
            sections.clear()
            for section in result.sections:
                sections.add_row(
                    str(section.id),
                    str(section.kind),
                    section.name,
                    str(section.offset),
                    str(section.size),
                    str(section.count),
                    str(section.alignment),
                    section.crc32c or "—",
                )
            json_log = self.query_one("#manifest-json", RichLog)
            json_log.clear()
            json_log.write(manifest_to_json(result.manifest, result.sections, result.checksums))
        except Exception:
            pass


def tui_available() -> bool:
    try:
        import textual  # noqa: F401
    except Exception:
        return False
    return True


def run_tui(
    options: CompileOptions,
    source_text: str,
    watch_session: Optional[WatchSession] = None,
    *,
    iteration: int = 0,
    changed_files: Optional[list[str]] = None,
) -> int:
    app = CompileTuiApp(
        options,
        source_text,
        watch_session=watch_session,
        iteration=iteration,
        changed_files=changed_files,
    )
    result = app.run()
    if isinstance(result, int):
        return result
    return int(app._exit_code)
