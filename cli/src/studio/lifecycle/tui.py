"""Optional Rich/Textual presentation for lifecycle diagnostics.

The lifecycle package is standard-library only at import time.  Rich and
Textual are imported lazily inside the functions below; when either is absent
the caller receives a clear fallback signal and can render plain text instead.
"""

from __future__ import annotations

from dataclasses import dataclass
import importlib.util
import io
import sys
from typing import Any, Callable, Optional, Sequence, TextIO

from .models import HealthReport, Status
from .report import render_health_text


TUI_UNAVAILABLE_EXIT = 12


def rich_available() -> bool:
    try:
        return importlib.util.find_spec("rich") is not None
    except (ImportError, ValueError):
        return False


def textual_available() -> bool:
    try:
        return importlib.util.find_spec("textual") is not None
    except (ImportError, ValueError):
        return False


def ui_capabilities() -> dict[str, bool]:
    return {"rich": rich_available(), "textual": textual_available()}


@dataclass
class DoctorTuiOptions:
    interval: Optional[float] = None
    title: str = "QWAN Studio doctor"
    watch: bool = False
    verbose: bool = False
    require_textual: bool = False


def _report_lines(report: HealthReport, *, verbose: bool = False) -> str:
    return render_health_text(report, verbose=verbose).rstrip()


def render_rich_dashboard(report: HealthReport, *, verbose: bool = False) -> bool:
    """Print a Rich grouped dashboard.  Returns False when Rich is unavailable."""

    try:
        from rich.console import Console
        from rich.panel import Panel
        from rich.table import Table
        from rich.text import Text
    except Exception:
        return False
    console = Console(highlight=False)
    summary = report.summary()
    header = (
        f"overall: {report.overall.value}  "
        f"[green]{summary.get('ok', 0)} ok[/]  "
        f"[yellow]{summary.get('warn', 0)} warn[/]  "
        f"[red]{summary.get('fail', 0)} fail[/]  "
        f"[dim]{summary.get('skip', 0)} skip[/]"
    )
    console.print(Panel(Text.from_markup(header), title="QWAN Studio doctor", subtitle=report.checked_at))
    styles = {"ok": "green", "warn": "yellow", "fail": "red", "skip": "dim"}
    groups = report.grouped()
    for group in sorted(groups):
        table = Table(title=group, show_lines=False)
        table.add_column("Status", no_wrap=True)
        table.add_column("Check", no_wrap=True)
        table.add_column("Summary")
        table.add_column("Hint")
        for check in groups[group]:
            table.add_row(
                f"[{styles.get(check.status.value, 'white')}]{check.status.value}[/]",
                check.id,
                check.summary,
                check.hints[0] if check.hints else "",
            )
            if verbose or check.status in {Status.WARN, Status.FAIL}:
                for detail in check.details:
                    table.add_row("", "", f"  {detail}", "")
        console.print(table)
    return True


def _build_textual_app(report_provider: Callable[[], HealthReport], options: DoctorTuiOptions) -> Any:
    from textual.app import App, ComposeResult
    from textual.widgets import Footer, Header, Static

    class DoctorDashboard(App[None]):
        TITLE = options.title
        SUB_TITLE = "diagnostics"
        BINDINGS = [
            ("q", "quit", "Quit"),
            ("escape", "quit", "Quit"),
            ("r", "refresh_report", "Refresh"),
            ("?", "help", "Help"),
        ]

        def __init__(self) -> None:
            super().__init__()
            self._report: Optional[HealthReport] = None
            self._timer = None

        def compose(self) -> ComposeResult:
            yield Header(show_clock=True)
            yield Static("running diagnostics...", id="doctor-body")
            yield Footer()

        def on_mount(self) -> None:
            self.action_refresh_report()
            if options.watch and options.interval:
                self._timer = self.set_interval(float(options.interval), self.action_refresh_report)

        def _update_body(self) -> None:
            body = self.query_one("#doctor-body", Static)
            if self._report is None:
                body.update("running diagnostics...")
                return
            body.update(_report_lines(self._report, verbose=options.verbose))

        def action_refresh_report(self) -> None:
            try:
                self._report = report_provider()
            except Exception as exc:
                self.notify(f"diagnostics failed: {type(exc).__name__}: {exc}", severity="error")
                return
            self._update_body()

        def action_help(self) -> None:
            self.notify("q quit  r refresh  ? help", title="Doctor keys")

        def on_unmount(self) -> None:
            if self._timer is not None:
                try:
                    self._timer.stop()
                except Exception:
                    pass

    return DoctorDashboard()


def run_doctor_tui(
    report_provider: Callable[[], HealthReport],
    options: Optional[DoctorTuiOptions] = None,
    *,
    stdout: Optional[TextIO] = None,
    stderr: Optional[TextIO] = None,
    interactive: bool = True,
) -> int:
    """Launch a Textual dashboard, or fall back to Rich/plain rendering.

    For a one-shot invocation the report is rendered immediately.  When
    ``options.require_textual`` is set and Textual is unavailable, returns
    :data:`TUI_UNAVAILABLE_EXIT` (12) without raising.
    """

    opts = options or DoctorTuiOptions()
    out = stdout or sys.stdout
    err = stderr or sys.stderr
    text_mode = not interactive or not bool(getattr(out, "isatty", lambda: False)())

    if not opts.watch and not opts.require_textual:
        try:
            report = report_provider()
        except Exception as exc:
            err.write(f"doctor failed: {type(exc).__name__}: {exc}\n")
            return 1
        if render_rich_dashboard(report, verbose=opts.verbose):
            return 0
        try:
            out.write(_report_lines(report, verbose=opts.verbose) + "\n")
        except OSError:
            pass
        return 0

    if not textual_available() or text_mode:
        if opts.require_textual and not textual_available():
            err.write(
                "Textual is required for --tui (install the optional UI dependencies)\n"
            )
            return TUI_UNAVAILABLE_EXIT
        # Graceful fallback: emit a one-shot snapshot (or a plain watch frame
        # when called from a non-interactive watch loop).
        try:
            report = report_provider()
        except Exception as exc:
            err.write(f"doctor failed: {type(exc).__name__}: {exc}\n")
            return 1
        if render_rich_dashboard(report, verbose=opts.verbose) if not text_mode else False:
            return 0
        try:
            out.write(_report_lines(report, verbose=opts.verbose) + "\n")
        except OSError:
            pass
        return 0

    try:
        app = _build_textual_app(report_provider, opts)
        app.run()
    except Exception as exc:
        err.write(f"Textual dashboard unavailable ({type(exc).__name__}: {exc}); using plain output\n")
        try:
            report = report_provider()
            out.write(_report_lines(report, verbose=opts.verbose) + "\n")
        except Exception:
            return TUI_UNAVAILABLE_EXIT
    return 0


def render_ascii_dashboard(report: HealthReport) -> str:
    """Plain ASCII dashboard used in terminals without Unicode/Rich support."""

    lines = [
        "QWAN STUDIO DOCTOR",
        f"checked: {report.checked_at}",
        f"overall: {report.overall.value}  "
        f"({report.summary().get('ok', 0)} ok, {report.summary().get('warn', 0)} warn, "
        f"{report.summary().get('fail', 0)} fail, {report.summary().get('skip', 0)} skip)",
    ]
    for group in sorted(report.grouped()):
        lines.append("")
        lines.append(f"[{group}]")
        for check in report.grouped()[group]:
            marker = check.status.value.upper()
            lines.append(f"  {marker:4s} {check.id}: {check.summary}")
    return "\n".join(lines) + "\n"


__all__ = [
    "DoctorTuiOptions",
    "TUI_UNAVAILABLE_EXIT",
    "render_ascii_dashboard",
    "render_rich_dashboard",
    "rich_available",
    "run_doctor_tui",
    "textual_available",
    "ui_capabilities",
]
