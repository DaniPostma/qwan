"""Non-TUI output renderers: JSON, plain text, and Rich."""

from __future__ import annotations

import json
import sys
from typing import Any, Optional, TextIO

from .diagnostics import diagnostic_counts, format_diagnostic
from .manifest import (
    format_bytes,
    format_manifest_plain,
    manifest_to_json,
    summary_rows,
)
from .models import (
    STAGE_LABELS,
    STAGE_ORDER,
    CompileOptions,
    CompileResult,
    Diagnostic,
    LogEntry,
    Stage,
    StageState,
    StageUpdate,
)

try:  # Rich is optional at import time so JSON/plain paths never depend on it.
    from rich.console import Console as _RichConsole
    from rich.panel import Panel as _RichPanel
    from rich.progress import (
        BarColumn as _RichBarColumn,
        Progress as _RichProgress,
        SpinnerColumn as _RichSpinnerColumn,
        TaskProgressColumn as _RichTaskProgressColumn,
        TextColumn as _RichTextColumn,
        TimeElapsedColumn as _RichTimeElapsedColumn,
    )
    from rich.markup import escape as _rich_escape
    from rich.table import Table as _RichTable
    from rich.text import Text as _RichText

    _RICH_AVAILABLE = True
except Exception:  # pragma: no cover - exercised only without Rich installed
    _RichConsole = None  # type: ignore[assignment]
    _RichPanel = None  # type: ignore[assignment]
    _RichProgress = None  # type: ignore[assignment]
    _RichBarColumn = None  # type: ignore[assignment]
    _RichSpinnerColumn = None  # type: ignore[assignment]
    _RichTaskProgressColumn = None  # type: ignore[assignment]
    _RichTextColumn = None  # type: ignore[assignment]
    _RichTimeElapsedColumn = None  # type: ignore[assignment]
    _RichTable = None  # type: ignore[assignment]
    _RichText = None  # type: ignore[assignment]

    def _rich_escape(value: str) -> str:  # type: ignore[misc]
        return value

    _RICH_AVAILABLE = False


class Renderer:
    """Base renderer interface driven by the compile runner."""

    def start(self, options: CompileOptions, *, iteration: int = 0, changed: Optional[list[str]] = None) -> None:
        pass

    def stage(self, update: StageUpdate) -> None:
        pass

    def diagnostic(self, diag: Diagnostic) -> None:
        pass

    def log(self, entry: LogEntry) -> None:
        pass

    def finish(self, result: CompileResult) -> None:
        pass

    def watching(self) -> None:
        pass

    def close(self) -> None:
        pass


class JsonRenderer(Renderer):
    """Suppress progress output; emit one result object per compile."""

    def __init__(self, stdout: TextIO, *, compact: bool = False) -> None:
        self.stdout = stdout
        self.compact = compact

    def finish(self, result: CompileResult) -> None:
        payload = result.to_dict()
        if self.compact:
            text = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
        else:
            text = json.dumps(payload, indent=2, ensure_ascii=False)
        self.stdout.write(text + "\n")
        self.stdout.flush()


def _stage_bar(fraction: float, width: int = 18) -> str:
    filled = int(max(0.0, min(1.0, fraction)) * width)
    if filled >= width:
        return "[" + "#" * width + "]"
    return "[" + "#" * filled + "-" * (width - filled) + "]"


def _should_show_log(entry: LogEntry, verbose: int) -> bool:
    if entry.level in ("error", "warning"):
        return verbose >= 1
    if entry.level == "info":
        return verbose >= 1
    return verbose >= 2


class PlainRenderer(Renderer):
    """Line-oriented output suitable for pipes, CI, and ``NO_COLOR``."""

    def __init__(self, stdout: TextIO, stderr: TextIO, *, verbose: int = 0) -> None:
        self.stdout = stdout
        self.stderr = stderr
        self.verbose = verbose
        self._last_stage_line: dict[Stage, tuple[StageState, int, str]] = {}
        self._printed_diags: set[tuple[Any, ...]] = set()

    def start(self, options: CompileOptions, *, iteration: int = 0, changed: Optional[list[str]] = None) -> None:
        self._last_stage_line = {}
        self._printed_diags = set()
        prefix = f"[watch #{iteration}] " if iteration else ""
        if changed:
            names = ", ".join(changed[:4])
            if len(changed) > 4:
                names += f" (+{len(changed) - 4} more)"
            self.stdout.write(f"{prefix}Change detected: {names}\n")
        self.stdout.write(
            f"{prefix}Compiling {options.input_spec} -> {options.output_path} "
            f"({options.quantization}, align {options.alignment}, jobs {options.threads})\n"
        )
        self.stdout.flush()

    def stage(self, update: StageUpdate) -> None:
        pct = int(round(update.fraction * 100))
        key = (update.state, pct, update.message)
        if self._last_stage_line.get(update.stage) == key:
            return
        self._last_stage_line[update.stage] = key
        message = f"  {update.message}" if update.message else ""
        self.stdout.write(
            f"  {update.stage.value:<6} {_stage_bar(update.fraction)} {pct:>3}% "
            f"{update.state.value:<9} overall {int(round(update.overall * 100)):>3}%{message}\n"
        )
        self.stdout.flush()

    def diagnostic(self, diag: Diagnostic) -> None:
        key = diag.key()
        if key in self._printed_diags:
            return
        self._printed_diags.add(key)
        stream = self.stderr if diag.severity == "error" else self.stdout
        stream.write(format_diagnostic(diag) + "\n")
        stream.flush()

    def log(self, entry: LogEntry) -> None:
        if not _should_show_log(entry, self.verbose):
            return
        self.stderr.write(f"[{entry.level}] {entry.message}\n")
        self.stderr.flush()

    def watching(self) -> None:
        self.stdout.write("Watching for changes… (Ctrl-C to stop)\n")
        self.stdout.flush()

    def finish(self, result: CompileResult) -> None:
        # Emit any diagnostics that were not streamed live.
        for diag in result.diagnostics:
            self.diagnostic(diag)
        if result.ok:
            status = "preview " if result.preview else ""
            self.stdout.write(
                f"Compile OK ({status}backend {result.backend or 'unknown'}): "
                f"{result.output_path} ({format_bytes(result.size)}) in {result.duration_ms:.1f} ms\n"
            )
            errors, warnings, infos = diagnostic_counts(result.diagnostics)
            if errors or warnings or infos:
                self.stdout.write(
                    f"Diagnostics: {errors} error(s), {warnings} warning(s), {infos} info\n"
                )
            if result.sections or result.manifest:
                self.stdout.write("\n")
                self.stdout.write(
                    format_manifest_plain(
                        result.manifest,
                        result.sections,
                        result.checksums,
                        output_path=result.output_path,
                        size=result.size,
                    )
                    + "\n"
                )
            if self.verbose:
                self.stdout.write("\nManifest JSON:\n")
                self.stdout.write(
                    manifest_to_json(result.manifest, result.sections, result.checksums) + "\n"
                )
        else:
            code = result.error.get("code", "COMPILE_ERROR") if result.error else "COMPILE_ERROR"
            message = result.error.get("message", "") if result.error else ""
            if result.exit_code == 4:
                self.stderr.write(f"Compile cancelled ({code}){': ' + message if message else ''}\n")
            else:
                self.stderr.write(
                    f"Compile failed ({code}, exit {result.exit_code}){': ' + message if message else ''}\n"
                )
        self.stdout.flush()
        self.stderr.flush()


class RichRenderer(Renderer):
    """Rich progress display with a manifest panel/table on completion."""

    def __init__(self, stdout: TextIO, stderr: TextIO, *, verbose: int = 0) -> None:
        self.console = _RichConsole(file=stdout, highlight=False, soft_wrap=False)
        self.err_console = _RichConsole(file=stderr, highlight=False, soft_wrap=True)
        self.verbose = verbose
        self._progress: Any = None
        self._task_ids: dict[Stage, Any] = {}
        self._last_stage: dict[Stage, StageState] = {}

    def start(self, options: CompileOptions, *, iteration: int = 0, changed: Optional[list[str]] = None) -> None:
        prefix = f"[watch #{iteration}] " if iteration else ""
        if changed:
            names = ", ".join(changed[:4])
            if len(changed) > 4:
                names += f" (+{len(changed) - 4} more)"
            self.console.print(_RichText(f"{prefix}Change detected: {names}", style="dim"))
        header = _RichText()
        if prefix:
            header.append(prefix, style="bold")
        header.append("Compiling ")
        header.append(options.input_spec, style="cyan")
        header.append(" -> ", style="dim")
        header.append(str(options.output_path), style="cyan")
        header.append(
            f"  [{options.quantization}, align {options.alignment}, jobs {options.threads}]",
            style="dim",
        )
        self.console.print(header)
        progress = _RichProgress(
            _RichSpinnerColumn(),
            _RichTextColumn("[bold]{task.description}"),
            _RichBarColumn(),
            _RichTaskProgressColumn(),
            _RichTextColumn("{task.fields[status]}", justify="left"),
            _RichTimeElapsedColumn(),
            console=self.console,
            transient=False,
        )
        self._progress = progress
        self._task_ids = {}
        self._last_stage = {}
        progress.__enter__()
        for stage in STAGE_ORDER:
            task_id = progress.add_task(STAGE_LABELS[stage], total=100, completed=0, stage=stage.value, status="pending")
            self._task_ids[stage] = task_id

    def stage(self, update: StageUpdate) -> None:
        if self._progress is None:
            return
        task_id = self._task_ids.get(update.stage)
        if task_id is None:
            return
        completed = int(round(max(0.0, min(1.0, update.fraction)) * 100))
        status = update.state.value
        if update.message:
            status = f"{status}: {update.message}"
        try:
            self._progress.update(
                task_id,
                completed=completed,
                status=_rich_escape(status),
                description=STAGE_LABELS[update.stage],
            )
        except Exception:
            pass
        self._last_stage[update.stage] = update.state

    def diagnostic(self, diag: Diagnostic) -> None:
        # Printed after the progress context closes so it stays readable.
        pass

    def log(self, entry: LogEntry) -> None:
        if not _should_show_log(entry, self.verbose):
            return
        if self._progress is not None:
            try:
                self._progress.console.print(
                    _RichText(f"[{entry.level}] {entry.message}", style="dim")
                )
            except Exception:
                pass

    def _stop_progress(self) -> None:
        if self._progress is not None:
            try:
                self._progress.__exit__(None, None, None)
            except Exception:
                pass
            self._progress = None

    def finish(self, result: CompileResult) -> None:
        if self._progress is not None:
            for stage in STAGE_ORDER:
                task_id = self._task_ids.get(stage)
                if task_id is None:
                    continue
                state = self._last_stage.get(stage)
                if state in (StageState.DONE, StageState.SKIPPED):
                    completed = 100
                elif state in (StageState.ERROR, StageState.CANCELLED, StageState.ACTIVE):
                    completed = None
                else:
                    completed = 0
                if completed is not None:
                    try:
                        self._progress.update(task_id, completed=completed)
                    except Exception:
                        pass
        self._stop_progress()

        if result.diagnostics:
            for diag in result.diagnostics:
                style = {"error": "bold red", "warning": "yellow", "info": "cyan"}.get(diag.severity, "white")
                self.console.print(_RichText(format_diagnostic(diag), style=style))

        if not result.ok:
            code = result.error.get("code", "COMPILE_ERROR") if result.error else "COMPILE_ERROR"
            message = result.error.get("message", "") if result.error else ""
            label = "Compile cancelled" if result.exit_code == 4 else "Compile failed"
            body = _RichText()
            body.append(f"{label}  ", style="bold yellow" if result.exit_code == 4 else "bold red")
            body.append(f"[{code}]", style="bold")
            if message:
                body.append(f" {message}")
            body.append(f"  (exit {result.exit_code})", style="dim")
            self.err_console.print(_RichPanel(body, border_style="yellow" if result.exit_code == 4 else "red"))
            return

        title = "Compile OK"
        details = _RichText()
        details.append("preview " if result.preview else "", style="yellow")
        details.append(f"backend {result.backend or 'unknown'}  ", style="dim")
        details.append(f"{format_bytes(result.size)}", style="bold")
        details.append(f"  in {result.duration_ms:.1f} ms", style="dim")
        self.console.print(
            _RichPanel(
                details,
                title=f"[bold green]{title}[/bold green]",
                subtitle=_rich_escape(result.output_path),
                border_style="green",
            )
        )

        if result.manifest or result.sections:
            summary = _RichTable.grid(padding=(0, 2))
            summary.add_column(style="bold")
            summary.add_column()
            for label, value in summary_rows(
                result.manifest,
                result.sections,
                result.checksums,
                output_path=result.output_path,
                size=result.size,
            ):
                summary.add_row(_RichText(label), _RichText(str(value)))
            self.console.print(_RichPanel(summary, title="Output manifest", border_style="cyan"))

        if result.sections:
            table = _RichTable(title="Sections", header_style="bold cyan", show_lines=False)
            table.add_column("ID", justify="right")
            table.add_column("Kind", justify="right")
            table.add_column("Name")
            table.add_column("Offset", justify="right")
            table.add_column("Size", justify="right")
            table.add_column("Count", justify="right")
            table.add_column("Align", justify="right")
            table.add_column("CRC32C")
            for section in result.sections:
                table.add_row(
                    str(section.id),
                    str(section.kind),
                    _RichText(section.name),
                    str(section.offset),
                    str(section.size),
                    str(section.count),
                    str(section.alignment),
                    section.crc32c or "—",
                )
            self.console.print(table)

        if self.verbose:
            self.console.print(_RichText("Manifest JSON:", style="bold"))
            self.console.print_json(manifest_to_json(result.manifest, result.sections, result.checksums))

    def watching(self) -> None:
        try:
            self.console.print(_RichText("Watching for changes… (Ctrl-C to stop)", style="dim"))
        except Exception:
            pass

    def close(self) -> None:
        self._stop_progress()


def make_renderer(
    *,
    json_mode: bool,
    verbose: int = 0,
    stdout: Optional[TextIO] = None,
    stderr: Optional[TextIO] = None,
    watch: bool = False,
    rich: Optional[bool] = None,
) -> Renderer:
    out = stdout or sys.stdout
    err = stderr or sys.stderr
    if json_mode:
        return JsonRenderer(out, compact=watch)
    use_rich = rich
    if use_rich is None:
        use_rich = _RICH_AVAILABLE and _stream_is_tty(out)
    if use_rich and _RICH_AVAILABLE:
        return RichRenderer(out, err, verbose=verbose)
    return PlainRenderer(out, err, verbose=verbose)


def _stream_is_tty(stream: TextIO) -> bool:
    try:
        return bool(stream.isatty())
    except Exception:
        return False
