"""Textual based interactive doctor view.

Textual is an optional dependency: importing this module never fails when it
is missing; :func:`run_tui` raises a clear ``RuntimeError`` instead so the CLI
can fall back to plain Rich/text output.
"""

from __future__ import annotations

import time
from typing import Optional, Sequence

from .fixer import apply_fixes
from .models import (
    CheckResult,
    CheckSpec,
    DoctorOptions,
    DoctorReport,
    Severity,
    base_context,
)
from .registry import CheckRegistry, DoctorEngine, get_registry
from .render import detect_glyph_mode

try:  # pragma: no cover - availability depends on environment
    from textual.app import App, ComposeResult
    from textual.binding import Binding
    from textual.containers import Vertical
    from textual.widgets import DataTable, Footer, Header, ProgressBar, RichLog, Static

    _TEXTUAL_AVAILABLE = True
    _TEXTUAL_ERROR: Optional[str] = None
except Exception as exc:  # noqa: BLE001
    _TEXTUAL_AVAILABLE = False
    _TEXTUAL_ERROR = f"{type(exc).__name__}: {exc}"


SPINNER_UNICODE = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")
SPINNER_ASCII = ("|", "/", "-", "\\")

SEV_STYLE = {
    "pass": "green",
    "warn": "yellow",
    "fail": "red",
    "skip": "cyan",
}


def textual_available() -> bool:
    return _TEXTUAL_AVAILABLE


def run_tui(
    *,
    options: Optional[DoctorOptions] = None,
    include: Optional[Sequence[str]] = None,
    exclude: Optional[Sequence[str]] = None,
    categories: Optional[Sequence[str]] = None,
    tags: Optional[Sequence[str]] = None,
    fix: bool = False,
    apply: bool = False,
    registry: Optional[CheckRegistry] = None,
) -> DoctorReport:
    """Launch the interactive doctor TUI and return the final report."""

    if not _TEXTUAL_AVAILABLE:
        raise RuntimeError(f"Textual is not available: {_TEXTUAL_ERROR}")
    app = DoctorTUI(
        options=options or DoctorOptions(),
        include=include,
        exclude=exclude,
        categories=categories,
        tags=tags,
        fix_mode=bool(fix or apply),
        apply_fixes=bool(apply),
        registry=registry or get_registry(),
    )
    app.run()
    if app.report is None:
        raise RuntimeError("Doctor TUI exited before any report was produced")
    return app.report


if _TEXTUAL_AVAILABLE:

    class DoctorTUI(App):  # type: ignore[misc]
        """Full-screen diagnostic dashboard with live progress and animations."""

        CSS = """
        Screen {
            layout: vertical;
        }
        #subtitle {
            height: 1;
            padding: 0 1;
            color: $text-muted;
        }
        #progress {
            height: 1;
            margin: 0 1;
        }
        #current {
            height: 1;
            padding: 0 1;
            text-style: bold;
        }
        #results {
            height: 1fr;
            margin: 0 1;
        }
        #log {
            height: 8;
            margin: 0 1;
            border: round $primary;
        }
        #log.pulse {
            border: round $accent;
        }
        """

        BINDINGS = [
            Binding("r", "rerun", "Rerun"),
            Binding("f", "apply_safe_fixes", "Apply safe fixes"),
            Binding("q", "quit", "Quit"),
            Binding("ctrl+c", "quit", "Quit"),
        ]

        def __init__(
            self,
            *,
            options: DoctorOptions,
            include: Optional[Sequence[str]],
            exclude: Optional[Sequence[str]],
            categories: Optional[Sequence[str]],
            tags: Optional[Sequence[str]],
            fix_mode: bool,
            apply_fixes: bool,
            registry: CheckRegistry,
        ) -> None:
            super().__init__()
            self.options = options
            self.include = list(include or [])
            self.exclude = list(exclude or [])
            self.categories = list(categories or [])
            self.tags = list(tags or [])
            self.fix_mode = fix_mode
            self.apply_safe = apply_fixes
            self.registry = registry
            self.report: Optional[DoctorReport] = None
            self._running = False
            self._current_text = "Ready"
            self._done = 0
            self._total = 0
            self._rows: list[tuple[str, str, str, str]] = []
            self._spinner_idx = 0
            self._frame_time = 0.0
            self._glyphs = SPINNER_UNICODE if detect_glyph_mode() == "unicode" else SPINNER_ASCII

        def compose(self) -> ComposeResult:
            yield Header(show_clock=True)
            yield Static(
                f"qwan doctor · {len(self.registry.specs())} registered checks · "
                f"network={'on' if self.options.network else 'off'} · "
                f"deep-qbin={'on' if self.options.deep_qbin else 'off'}",
                id="subtitle",
            )
            yield ProgressBar(total=1, show_eta=False, show_percentage=True, id="progress")
            yield Static("Starting diagnostics...", id="current")
            yield DataTable(id="results", zebra_stripes=True)
            yield RichLog(id="log", max_lines=400, markup=True)
            yield Footer()

        def on_mount(self) -> None:
            table = self.query_one("#results", DataTable)
            table.cursor_type = "row"
            self._reset_columns()
            self.set_interval(0.12, self._tick)
            self.action_rerun()

        def _reset_columns(self) -> None:
            table = self.query_one("#results", DataTable)
            table.clear(columns=True)
            table.add_column("Status", key="status", width=10)
            table.add_column("Check", key="check", width=26)
            table.add_column("Category", key="category", width=14)
            table.add_column("Summary", key="summary")

        def action_rerun(self) -> None:
            if self._running:
                self.notify("Checks are already running", severity="warning")
                return
            self.report = None
            self._running = True
            self._rows = []
            self._done = 0
            self._total = 0
            self._reset_columns()
            self.query_one("#log", RichLog).clear()
            self.query_one("#progress", ProgressBar).update(total=1, progress=0)
            self._current_text = "Discovering environment..."
            self._update_current()
            self.run_worker(self._worker, thread=True, exclusive=True, name="doctor-checks")

        def _worker(self) -> None:
            try:
                ctx = base_context(options=self.options)
                engine = DoctorEngine(registry=self.registry, context=ctx)
                report = engine.run(
                    include=self.include or None,
                    exclude=self.exclude or None,
                    categories=self.categories or None,
                    tags=self.tags or None,
                    options=self.options,
                    context=ctx,
                    registry=self.registry,
                    progress=self._on_progress_threadsafe,
                )
                if self.fix_mode:
                    report.fix_results = apply_fixes(
                        report.fixes_suggested, apply=self.apply_safe
                    )
                    report.metadata["fix_mode"] = "apply" if self.apply_safe else "dry-run"
                else:
                    report.metadata["fix_mode"] = "none"
                self.call_from_thread(self._on_done, report)
            except Exception as exc:  # noqa: BLE001 - surface in UI rather than crash
                self.call_from_thread(self._on_error, f"{type(exc).__name__}: {exc}")

        def _on_progress_threadsafe(
            self,
            done: int,
            total: int,
            spec: CheckSpec,
            result: Optional[CheckResult],
        ) -> None:
            self.call_from_thread(self._on_progress, done, total, spec, result)

        def _on_progress(
            self,
            done: int,
            total: int,
            spec: CheckSpec,
            result: Optional[CheckResult],
        ) -> None:
            self._done = done
            self._total = total
            progress = self.query_one("#progress", ProgressBar)
            progress.update(total=max(total, 1), progress=min(done, max(total, 1)))
            self._current_text = f"Checking {spec.id} — {spec.title}"
            self._update_current()
            if result is not None:
                self._rows.append(
                    (
                        result.severity.value,
                        result.check_id,
                        result.category,
                        result.summary,
                    )
                )
                self._render_rows()
                log = self.query_one("#log", RichLog)
                style = SEV_STYLE.get(result.severity.value, "white")
                log.write(
                    f"[{style}]{result.severity.value.upper():4s}[/] "
                    f"[bold]{result.check_id}[/] {result.summary}"
                )
                if self.options.verbose:
                    for detail in result.details:
                        log.write(f"  [dim]{detail}[/]")
                for fix in result.fixes:
                    tag = "auto-safe" if fix.auto_applicable else "manual"
                    log.write(f"  [cyan]fix[{tag}][/] {fix.id}: {fix.title}")

        def _render_rows(self) -> None:
            table = self.query_one("#results", DataTable)
            self._reset_columns()
            for index, (sev, check_id, category, summary) in enumerate(self._rows):
                table.add_row(
                    f"{sev.upper()}",
                    check_id,
                    category,
                    summary,
                    key=f"row-{index}",
                )

        def _update_current(self) -> None:
            widget = self.query_one("#current", Static)
            if self._running:
                frame = self._glyphs[self._spinner_idx % len(self._glyphs)]
                widget.update(f"{frame} {self._current_text}")
            else:
                widget.update(self._current_text)

        def _tick(self) -> None:
            if not self._running:
                return
            now = time.monotonic()
            if now - self._frame_time >= 0.1:
                self._frame_time = now
                self._spinner_idx += 1
                self._update_current()
                log = self.query_one("#log", RichLog)
                if self._spinner_idx % 8 == 0:
                    log.toggle_class("pulse")
                elif self._spinner_idx % 8 == 4:
                    log.remove_class("pulse")

        def _on_done(self, report: DoctorReport) -> None:
            self._running = False
            self.report = report
            total = max(len(report.results), 1)
            self.query_one("#progress", ProgressBar).update(total=total, progress=total)
            self._current_text = (
                f"Done — {report.overall_severity.value.upper()} ({report.overall_status}) · "
                f"{report.counts['pass']} pass, {report.counts['warn']} warn, "
                f"{report.counts['fail']} fail, {report.counts['skip']} skip · "
                f"exit {report.exit_code}"
            )
            self._update_current()
            log = self.query_one("#log", RichLog)
            log.remove_class("pulse")
            style = SEV_STYLE.get(report.overall_severity.value, "white")
            log.write(
                f"[bold {style}]Result: {report.overall_severity.value.upper()}[/] "
                f"exit={report.exit_code} checks={len(report.results)} "
                f"duration={report.duration_ms:.1f}ms"
            )
            if report.fix_results:
                for item in report.fix_results:
                    log.write(
                        f"[cyan]fix {item.status.value}[/] {item.fix_id}: {item.message}"
                    )
            elif report.fixes_suggested:
                log.write(
                    f"[yellow]{len(report.fixes_suggested)} fix suggestion(s) available[/] "
                    "— press [bold]f[/] to apply safe fixes, [bold]r[/] to rerun, [bold]q[/] to quit"
                )
            else:
                log.write("[green]No fixes suggested.[/] Press r to rerun, q to quit.")
            self.notify(
                f"Doctor finished: {report.overall_severity.value.upper()}",
                severity=(
                    "error"
                    if report.overall_severity is Severity.FAIL
                    else "warning"
                    if report.overall_severity is Severity.WARN
                    else "information"
                ),
            )

        def _on_error(self, message: str) -> None:
            self._running = False
            self._current_text = "Doctor run failed"
            self._update_current()
            self.query_one("#log", RichLog).write(f"[red]ERROR:[/] {message}")
            self.notify(message, severity="error")

        def action_apply_safe_fixes(self) -> None:
            if self._running:
                self.notify("Wait for checks to finish", severity="warning")
                return
            if self.report is None:
                self.notify("No report yet — press r to run checks", severity="warning")
                return
            results = apply_fixes(self.report.fixes_suggested, apply=True)
            self.report.fix_results = results
            self.report.metadata["fix_mode"] = "apply"
            log = self.query_one("#log", RichLog)
            for item in results:
                log.write(f"[cyan]fix {item.status.value}[/] {item.fix_id}: {item.message}")
            applied = sum(1 for r in results if r.status.value == "applied")
            self.notify(f"Applied {applied} safe fix(es); press r to re-verify", severity="information")

        def action_quit(self) -> None:
            self.exit()

else:

    class DoctorTUI:  # type: ignore[no-redef]
        """Placeholder used when Textual is not installed."""

        def __init__(self, *args: object, **kwargs: object) -> None:
            raise RuntimeError(f"Textual is not available: {_TEXTUAL_ERROR}")


__all__ = ["DoctorTUI", "run_tui", "textual_available"]
