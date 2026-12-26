"""Progress reporting sinks: plain text, Rich, JSON-quiet, and Textual TUI.

All update operations emit :class:`ProgressEvent` values through a small
``handle_event`` interface. The default CLI path uses Rich when installed and
falls back to plain text, while ``--tui`` can present the same event stream in
a Textual application.
"""

from __future__ import annotations

import sys
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Optional, Protocol, TextIO, TypeVar

T = TypeVar("T")


@dataclass
class ProgressEvent:
    stage: str
    message: str = ""
    completed: int = 0
    total: Optional[int] = None
    level: str = "info"
    detail: str = ""
    timestamp: float = field(default_factory=time.time)

    @property
    def fraction(self) -> Optional[float]:
        if not self.total or self.total <= 0:
            return None
        return max(0.0, min(1.0, self.completed / self.total))


class ProgressSink(Protocol):
    def handle_event(self, event: ProgressEvent) -> None: ...


class BaseProgress:
    """Convenience emitters shared by concrete sinks."""

    def handle_event(self, event: ProgressEvent) -> None:  # pragma: no cover - abstract
        raise NotImplementedError

    def log(self, message: str, *, level: str = "info") -> None:
        self.handle_event(ProgressEvent(stage="log", message=message, level=level))

    def info(self, message: str) -> None:
        self.log(message, level="info")

    def warning(self, message: str) -> None:
        self.log(message, level="warning")

    def error(self, message: str) -> None:
        self.log(message, level="error")

    def stage(
        self, name: str, message: str, *, total: Optional[int] = None
    ) -> None:
        self.handle_event(
            ProgressEvent(stage=name, message=message, completed=0, total=total)
        )

    def advance(self, amount: int, message: str = "") -> None:
        self.handle_event(
            ProgressEvent(stage="advance", message=message, completed=amount)
        )

    def close(self) -> None:
        return None


class PlainProgress(BaseProgress):
    """Line-oriented progress for CI, pipes, and terminals without Rich."""

    def __init__(
        self,
        stream: Optional[TextIO] = None,
        *,
        quiet: bool = False,
        show_progress: bool = True,
        use_color: Optional[bool] = None,
    ) -> None:
        self.stream = stream or sys.stdout
        self.quiet = quiet
        self.show_progress = show_progress
        self.use_color = (
            bool(getattr(self.stream, "isatty", lambda: False)())
            if use_color is None
            else use_color
        )
        self._last_print = 0.0
        self._last_percent = -1
        self._stage = ""
        self._total: Optional[int] = None
        self._completed = 0
        self._finish_message = ""

    def _write(self, text: str) -> None:
        try:
            self.stream.write(text + "\n")
            self.stream.flush()
        except OSError:
            pass

    def _prefix(self, level: str) -> str:
        if not self.use_color:
            return {
                "warning": "warning: ",
                "error": "error: ",
                "success": "",
            }.get(level, "")
        colors = {
            "warning": "\033[33m",
            "error": "\033[31m",
            "success": "\033[32m",
            "info": "",
        }
        reset = "\033[0m" if colors.get(level) else ""
        labels = {"warning": "warning: ", "error": "error: "}
        return f"{colors.get(level, '')}{labels.get(level, '')}{reset}"

    def handle_event(self, event: ProgressEvent) -> None:
        if event.stage == "log":
            if self.quiet and event.level != "error":
                return
            self._write(self._prefix(event.level) + event.message)
            return
        if event.stage == "advance":
            self._completed += event.completed
            self._emit_progress(force=False)
            return
        if event.stage in {"done", "error", "rollback"}:
            if event.total is not None and event.stage == "rollback":
                self._stage = event.stage
                self._completed = 0
                self._total = event.total
            if event.message:
                self._write(self._prefix(event.level) + event.message)
            return
        # A new stage.
        self._stage = event.stage
        self._completed = event.completed
        self._total = event.total
        self._last_percent = -1
        self._last_print = time.monotonic()
        if not self.quiet and event.message:
            prefix = self._prefix(event.level)
            self._write(f"{prefix}[{event.stage}] {event.message}")

    def _emit_progress(self, *, force: bool) -> None:
        if not self.show_progress or self.quiet or self._total is None:
            return
        percent = int(100 * self._completed / self._total) if self._total else 100
        now = time.monotonic()
        if not force and percent == self._last_percent:
            return
        if not force and percent < 100 and now - self._last_print < 0.15 and percent - self._last_percent < 5:
            return
        self._last_print = now
        self._last_percent = percent
        filled = max(0, min(20, int(percent / 5)))
        bar = "#" * filled + "-" * (20 - filled)
        self._write(f"  {self._stage}: [{bar}] {percent:3d}%")

    def close(self) -> None:
        return None


class QuietProgress(BaseProgress):
    """Suppress progress output (used for ``--check``/``--json`` modes)."""

    def __init__(self, stream: Optional[TextIO] = None) -> None:
        self.stream = stream or sys.stderr

    def handle_event(self, event: ProgressEvent) -> None:
        if event.stage == "log" and event.level in {"warning", "error"} and not self.quiet_stdout:
            try:
                self.stream.write(f"{event.level}: {event.message}\n")
                self.stream.flush()
            except OSError:
                pass

    quiet_stdout = False


class RichProgress(BaseProgress):
    """Rich progress bar with spinner, bytes, speed, and ETA columns."""

    def __init__(
        self,
        *,
        console: Any = None,
        quiet: bool = False,
        show_progress: bool = True,
    ) -> None:
        from rich.console import Console
        from rich.progress import (
            BarColumn,
            DownloadColumn,
            Progress,
            SpinnerColumn,
            TaskProgressColumn,
            TextColumn,
            TimeRemainingColumn,
            TransferSpeedColumn,
        )

        self.console = console or Console()
        self.quiet = quiet
        self.show_progress = show_progress
        self._progress = Progress(
            SpinnerColumn(),
            TextColumn("[bold blue]{task.description}"),
            BarColumn(bar_width=32),
            TaskProgressColumn(),
            DownloadColumn(),
            TransferSpeedColumn(),
            TimeRemainingColumn(),
            console=self.console,
            transient=False,
            disable=quiet or not show_progress,
        )
        self._task_id: Optional[Any] = None
        self._stage = ""
        self._total: Optional[int] = None
        self._completed = 0
        self._finished = False

    def _ensure_task(self) -> Any:
        if self._task_id is None:
            self._progress.start()
            self._task_id = self._progress.add_task(
                "Starting update", total=None, start=True
            )
        return self._task_id

    def handle_event(self, event: ProgressEvent) -> None:
        if event.stage == "log":
            if self.quiet:
                if event.level in {"warning", "error"}:
                    style = "red" if event.level == "error" else "yellow"
                    self.console.print(f"[{style}]{event.message}[/{style}]")
                return
            style = {
                "warning": "yellow",
                "error": "red",
                "success": "green",
            }.get(event.level, "")
            if style:
                self.console.print(f"[{style}]{event.message}[/{style}]")
            else:
                self.console.print(event.message)
            return
        if self.quiet or not self.show_progress:
            if event.stage in {"done", "error"} and event.message:
                self.console.print(event.message)
            return
        task = self._ensure_task()
        if event.stage == "advance":
            self._completed += event.completed
            self._progress.update(
                task,
                advance=event.completed,
                description=self._stage or None,
            )
            return
        if event.stage in {"done", "error", "rollback"}:
            if event.stage == "error":
                self._progress.update(
                    task,
                    description=f"[red]{event.message or 'update failed'}[/red]",
                )
            elif event.stage == "done":
                self._progress.update(
                    task,
                    description=f"[green]{event.message or 'complete'}[/green]",
                )
            self._finished = True
            if event.message and event.stage != "done":
                self.console.print(event.message)
            return
        message = event.message or event.stage
        if event.total is not None:
            self._progress.update(
                task,
                description=f"{event.stage}: {message}",
                total=event.total,
                completed=event.completed,
            )
        else:
            self._progress.update(
                task,
                description=f"{event.stage}: {message}",
                total=None,
            )
        self._stage = f"{event.stage}: {message}"
        self._total = event.total
        self._completed = event.completed

    def close(self) -> None:
        if self._task_id is not None:
            if not self._finished:
                self._progress.update(
                    self._task_id, description="Finished", total=1, completed=1
                )
            self._progress.stop()


class TextualProgressSink(BaseProgress):
    """Bridge emitting events into a running Textual application."""

    def __init__(self, app: "TextualUpdateApp") -> None:
        self._app = app

    def handle_event(self, event: ProgressEvent) -> None:
        self._app.post_event(event)


class TextualUpdateApp:
    """Textual app displaying animated stage/progress and a rolling log.

    Constructed lazily by :func:`run_textual_operation` so importing the update
    package never requires Textual to be installed.
    """

    CSS = """
    Screen { layout: vertical; }
    #update-title { text-style: bold; padding: 0 1; }
    #update-stage { padding: 0 1; height: 1; }
    #update-bar { margin: 0 1; }
    #update-log { height: 1fr; margin: 0 1; border: round $primary; }
    """

    def __init__(self, title: str, operation: Callable[[TextualProgressSink], T]) -> None:
        self._title = title
        self._operation = operation
        self._result: Optional[T] = None
        self._error: Optional[BaseException] = None
        self._completed = False
        self._indeterminate = False
        self._spinner_index = 0
        self._spinner_frames = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
        self._stage_text = "Starting…"
        self._bar_total = 100
        self._bar_progress = 0
        self._timer: Any = None
        self._app: Optional[Any] = None

    def _build(self) -> Any:
        from textual.app import App, ComposeResult
        from textual.widgets import Footer, Header, ProgressBar, RichLog, Static

        outer = self

        class _App(App):
            TITLE = outer._title
            CSS = outer.CSS

            def compose(self) -> ComposeResult:
                yield Header(show_clock=False)
                yield Static(outer._title, id="update-title")
                yield Static("Starting…", id="update-stage")
                yield ProgressBar(total=100, show_eta=False, id="update-bar")
                yield RichLog(id="update-log", markup=False, wrap=True)
                yield Footer()

            def on_mount(self) -> None:
                outer._app = self
                outer._timer = self.set_interval(0.12, outer._tick)
                self.run_worker(outer._worker, thread=True, exclusive=True)

        return _App()

    def _tick(self) -> None:
        if self._completed or self._app is None:
            return
        if self._indeterminate:
            self._spinner_index = (self._spinner_index + 1) % len(self._spinner_frames)
            frame = self._spinner_frames[self._spinner_index]
            try:
                self._app.query_one("#update-stage").update(
                    f"{frame} {self._stage_text}"
                )
            except Exception:
                pass
            # Subtle animated pulse on the bar while a stage has no total.
            try:
                self._app.query_one("#update-bar").update(
                    progress=(self._spinner_index * 10) % 100
                )
            except Exception:
                pass

    def _worker(self) -> None:
        sink = TextualProgressSink(self)
        try:
            self._result = self._operation(sink)
        except BaseException as exc:  # noqa: BLE001 - forwarded to caller
            self._error = exc
        finally:
            if self._app is not None:
                try:
                    self._app.call_from_thread(self._finish)
                except Exception:
                    pass

    def _finish(self) -> None:
        self._completed = True
        if self._app is not None:
            try:
                self._app.exit()
            except Exception:
                pass

    def post_event(self, event: ProgressEvent) -> None:
        app = self._app
        if app is None:
            return
        try:
            app.call_from_thread(self._apply_event, event)
        except Exception:
            pass

    def _apply_event(self, event: ProgressEvent) -> None:
        if self._app is None:
            return
        try:
            stage_widget = self._app.query_one("#update-stage")
            bar = self._app.query_one("#update-bar")
            log = self._app.query_one("#update-log")
        except Exception:
            return
        if event.stage == "log":
            style = {
                "warning": "yellow",
                "error": "red",
                "success": "green",
            }.get(event.level)
            if style:
                try:
                    log.write(f"[{style}]{event.message}[/{style}]")
                except Exception:
                    log.write(event.message)
            else:
                log.write(event.message)
            return
        if event.stage in {"done", "error"}:
            self._completed = True
            self._indeterminate = False
            self._stage_text = event.message or event.stage
            stage_widget.update(self._stage_text)
            try:
                bar.update(progress=100 if event.stage == "done" else self._bar_progress)
            except Exception:
                pass
            if event.message:
                log.write(event.message)
            if self._timer is not None:
                try:
                    self._timer.stop()
                except Exception:
                    pass
            return
        self._stage_text = (
            f"{event.stage}: {event.message}" if event.message else event.stage
        )
        stage_widget.update(self._stage_text)
        if event.total is not None and event.total > 0:
            self._indeterminate = False
            self._bar_total = event.total
            self._bar_progress = max(0, min(event.total, event.completed))
            try:
                bar.update(total=event.total, progress=self._bar_progress)
            except Exception:
                pass
        elif event.stage == "advance":
            self._bar_progress = min(self._bar_total, self._bar_progress + event.completed)
            try:
                bar.update(progress=self._bar_progress)
            except Exception:
                pass
        else:
            self._indeterminate = True
            self._bar_progress = 0
            try:
                bar.update(total=100, progress=0)
            except Exception:
                pass

    def run(self) -> T:
        app = self._build()
        app.run()
        if self._error is not None:
            raise self._error
        return self._result  # type: ignore[return-value]


def run_textual_operation(
    title: str, operation: Callable[[ProgressSink], T]
) -> T:
    """Run *operation* inside a Textual progress app and return its result."""

    app = TextualUpdateApp(title, operation)
    return app.run()


def rich_available() -> bool:
    try:
        import rich  # noqa: F401
    except Exception:
        return False
    return True


def textual_available() -> bool:
    try:
        import textual  # noqa: F401
    except Exception:
        return False
    return True


def make_reporter(
    *,
    prefer_rich: bool = True,
    quiet: bool = False,
    stream: Optional[TextIO] = None,
) -> BaseProgress:
    """Choose Rich when available, otherwise plain text."""

    if prefer_rich and rich_available():
        try:
            return RichProgress(quiet=quiet)
        except Exception:
            pass
    return PlainProgress(stream=stream, quiet=quiet)
