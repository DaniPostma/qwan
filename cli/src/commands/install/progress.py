"""Progress reporting for the installer: Rich, Textual and plain fallback.

The executor only knows the :class:`ProgressReporter` protocol.  Interactive
terminals can display a Textual screen, Rich task bars or plain text; JSON/CI
runs use :class:`NullProgress` so stdout remains machine-readable.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import sys
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Protocol, TextIO

from .models import jsonable, utc_now


@dataclass
class ProgressEvent:
    kind: str
    message: str
    component: Optional[str] = None
    artifact: Optional[str] = None
    current: int = 0
    total: int = 0
    level: str = "info"
    data: Dict[str, Any] = field(default_factory=dict)
    timestamp: str = field(default_factory=utc_now)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "kind": self.kind,
            "message": self.message,
            "component": self.component,
            "artifact": self.artifact,
            "current": self.current,
            "total": self.total,
            "level": self.level,
            "data": jsonable(self.data),
            "timestamp": self.timestamp,
        }


class ProgressReporter(Protocol):
    def emit(self, event: ProgressEvent) -> None: ...

    def close(self) -> None: ...


class NullProgress:
    """No-op reporter used for JSON output and dry test runs."""

    def emit(self, event: ProgressEvent) -> None:
        return None

    def close(self) -> None:
        return None


class CallbackProgress:
    def __init__(self, callback: Callable[[ProgressEvent], None]) -> None:
        self.callback = callback

    def emit(self, event: ProgressEvent) -> None:
        self.callback(event)

    def close(self) -> None:
        return None


class CollectingProgress:
    """Collect events in memory (useful for tests and embedding)."""

    def __init__(self) -> None:
        self.events: List[ProgressEvent] = []

    def emit(self, event: ProgressEvent) -> None:
        self.events.append(event)

    def close(self) -> None:
        return None


class PlainProgress:
    """Line-oriented fallback that never requires Rich or a TTY."""

    def __init__(
        self,
        stream: Optional[TextIO] = None,
        *,
        verbose: bool = False,
        show_progress: bool = False,
    ) -> None:
        self.stream = stream if stream is not None else sys.stderr
        self.verbose = verbose
        self.show_progress = show_progress
        self._last_progress = 0.0
        self._closed = False

    def _write(self, line: str) -> None:
        if self._closed:
            return
        try:
            self.stream.write(line.rstrip("\n") + "\n")
            self.stream.flush()
        except (OSError, ValueError):
            pass

    def emit(self, event: ProgressEvent) -> None:
        if event.kind == "artifact-progress":
            if self.verbose:
                now = time.monotonic()
                if now - self._last_progress >= 0.5 or event.data.get("bytes") == event.data.get(
                    "total_bytes"
                ):
                    self._last_progress = now
                    bytes_done = event.data.get("bytes")
                    total = event.data.get("total_bytes")
                    if isinstance(bytes_done, int):
                        suffix = f"/{total}" if isinstance(total, int) and total else ""
                        self._write(f"  {event.message}: {bytes_done}{suffix} bytes")
            return
        if event.kind in {"artifact-start"} and not self.verbose:
            return
        if event.kind in {"component-done", "artifact-done"} and not self.verbose and event.kind == "artifact-done":
            return
        if event.kind in {"component-start", "component-planned", "component-skipped", "component-done"}:
            prefix = {
                "component-done": "ok",
                "component-skipped": "--",
                "component-planned": "plan",
                "component-start": "..",
            }[event.kind]
            self._write(f"[{prefix}] {event.message}")
            return
        if event.level == "error":
            self._write(f"[error] {event.message}")
        elif event.level == "warning":
            self._write(f"[warn] {event.message}")
        elif event.kind in {"done", "rollback", "transaction-start"}:
            self._write(f"[qwan] {event.message}")
        elif self.verbose:
            self._write(f"[qwan] {event.message}")

    def close(self) -> None:
        self._closed = True


class RichProgress:
    """Rich progress reporter; falls back to PlainProgress if Rich is absent."""

    def __init__(
        self,
        total_hint: int = 0,
        *,
        stream: Optional[TextIO] = None,
        verbose: bool = False,
        transient: bool = False,
    ) -> None:
        self.stream = stream if stream is not None else sys.stderr
        self.verbose = verbose
        self._progress = None
        self._task = None
        self._fallback: Optional[PlainProgress] = None
        self._console = None
        self._closed = False
        try:
            from rich.console import Console  # type: ignore
            from rich.progress import (  # type: ignore
                BarColumn,
                Progress,
                SpinnerColumn,
                TaskProgressColumn,
                TextColumn,
                TimeElapsedColumn,
            )
        except Exception:
            self._fallback = PlainProgress(self.stream, verbose=verbose)
            return
        try:
            self._console = Console(file=self.stream, stderr=True, no_color=False)
            self._progress = Progress(
                SpinnerColumn(),
                TextColumn("[progress.description]{task.description}"),
                BarColumn(),
                TaskProgressColumn(),
                TimeElapsedColumn(),
                console=self._console,
                transient=transient,
            )
            self._progress.start()
            self._task = self._progress.add_task(
                "qwan install",
                total=max(int(total_hint or 0), 1),
                completed=0,
            )
        except Exception:
            self._progress = None
            self._task = None
            self._fallback = PlainProgress(self.stream, verbose=verbose)

    def _log(self, message: str, style: str = "") -> None:
        if self._console is not None:
            try:
                if style:
                    self._console.print(message, style=style, markup=False)
                else:
                    self._console.print(message, markup=False)
                return
            except Exception:
                pass
        if self._fallback is not None:
            self._fallback._write(message)

    def emit(self, event: ProgressEvent) -> None:
        if self._closed:
            return
        if self._fallback is not None:
            self._fallback.emit(event)
            return
        if self._progress is None or self._task is None:
            return
        try:
            if event.kind == "artifact-progress":
                return
            total = max(int(event.total or 0), 1)
            completed = min(max(int(event.current or 0), 0), total)
            self._progress.update(
                self._task,
                total=total,
                completed=completed,
                description=event.message[:72],
            )
            if event.kind in {"component-done", "component-planned", "component-skipped"}:
                self._log(event.message, "bold green" if event.kind == "component-done" else "")
            elif event.kind == "component-start" and self.verbose:
                self._log(event.message)
            elif event.kind in {"done", "rollback", "rollback-failed", "transaction-start"}:
                style = "yellow" if event.level == "warning" else ("red" if event.level == "error" else "")
                self._log(f"[qwan] {event.message}", style)
            elif event.level in {"warning", "error"}:
                self._log(f"[{event.level}] {event.message}", "yellow" if event.level == "warning" else "red")
            elif self.verbose:
                self._log(event.message)
        except Exception:
            # Progress rendering must never fail an install.
            pass

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._progress is not None:
            try:
                self._progress.stop()
            except Exception:
                pass
        if self._fallback is not None:
            self._fallback.close()


def _textual_import() -> Any:
    try:
        import textual  # type: ignore

        return textual
    except Exception:
        return None


def textual_available() -> bool:
    return _textual_import() is not None


def rich_available() -> bool:
    try:
        import rich  # type: ignore

        return True
    except Exception:
        return False


class TextualProgressReporter:
    """Reporter that forwards events into a running Textual app."""

    def __init__(self, emit_callback: Callable[[ProgressEvent], None]) -> None:
        self._emit_callback = emit_callback

    def emit(self, event: ProgressEvent) -> None:
        try:
            self._emit_callback(event)
        except Exception:
            pass

    def close(self) -> None:
        return None


class TextualProgressApp:
    """Full-screen Textual progress app that runs an operation in a worker.

    The operation runs on a background thread and emits events through a
    :class:`TextualProgressReporter`; the UI thread updates labels, a progress
    bar and a log view.  Import errors and non-TTY environments fall back to
    :class:`RichProgress` before any mutation starts.
    """

    def __init__(
        self,
        operation: Callable[[ProgressReporter], Any],
        *,
        title: str = "QWAN installer",
        total: int = 0,
        fallback: Optional[ProgressReporter] = None,
    ) -> None:
        self.operation = operation
        self.title = title
        self.total = max(int(total or 0), 1)
        self.fallback = fallback
        self.result: Any = None
        self.error: Optional[BaseException] = None
        self.events: List[ProgressEvent] = []
        self._app: Any = None
        self._thread: Optional[threading.Thread] = None
        self._completed = False

    def _build_app(self):
        from textual.app import App, ComposeResult  # type: ignore
        from textual.containers import Vertical  # type: ignore
        from textual.widgets import Footer, Header, Label, ProgressBar, RichLog  # type: ignore

        outer = self

        class _App(App):
            TITLE = "QWAN Installer"
            CSS = """
            Screen {
                layout: vertical;
            }
            #title {
                text-style: bold;
                padding: 1 2 0 2;
            }
            #status {
                padding: 0 2;
            }
            #bar {
                margin: 0 2;
            }
            #log {
                height: 1fr;
                margin: 1 2;
            }
            """

            def __init__(self) -> None:
                super().__init__()
                self._last_completed = 0
                self._total = outer.total

            def compose(self) -> ComposeResult:
                yield Header()
                yield Vertical(
                    Label(outer.title, id="title"),
                    Label("Preparing...", id="status"),
                    ProgressBar(total=outer.total, show_eta=False, id="bar"),
                    RichLog(id="log", markup=False, wrap=True),
                )
                yield Footer()

            def on_mount(self) -> None:
                def worker() -> None:
                    reporter = TextualProgressReporter(self._post_event)
                    try:
                        result = outer.operation(reporter)
                        reporter.close()
                        self.call_from_thread(self._finish, result, None)
                    except BaseException as exc:  # propagate to main thread
                        reporter.close()
                        self.call_from_thread(self._finish, None, exc)

                self._worker_thread = threading.Thread(target=worker, daemon=True)
                self._worker_thread.start()

            def _post_event(self, event: ProgressEvent) -> None:
                try:
                    self.call_from_thread(self._apply_event, event)
                except Exception:
                    try:
                        self._apply_event(event)
                    except Exception:
                        pass

            def _apply_event(self, event: ProgressEvent) -> None:
                outer.events.append(event)
                try:
                    status = self.query_one("#status", Label)
                    status.update(event.message)
                except Exception:
                    pass
                try:
                    bar = self.query_one("#bar", ProgressBar)
                    if event.total:
                        self._total = max(event.total, 1)
                    completed = min(max(event.current or 0, 0), self._total)
                    bar.update(total=self._total, progress=completed)
                except Exception:
                    pass
                try:
                    if event.kind not in {"artifact-progress", "artifact-start", "artifact-done"} or outer.fallback is not None:
                        if event.kind in {
                            "component-start",
                            "component-done",
                            "component-skipped",
                            "component-planned",
                            "done",
                            "rollback",
                            "rollback-failed",
                            "transaction-start",
                        } or event.level in {"warning", "error"}:
                            log = self.query_one("#log", RichLog)
                            log.write(event.message)
                except Exception:
                    pass

            def _finish(self, result: Any, error: Optional[BaseException]) -> None:
                outer.result = result
                outer.error = error
                outer._completed = True
                try:
                    self.exit()
                except Exception:
                    pass

        return _App()

    def run(self) -> Any:
        if not sys.stdin.isatty() or not sys.stdout.isatty():
            reporter = self.fallback or RichProgress(total_hint=self.total)
            try:
                return self.operation(reporter)
            finally:
                reporter.close()
        if _textual_import() is None:
            reporter = self.fallback or RichProgress(total_hint=self.total)
            try:
                return self.operation(reporter)
            finally:
                reporter.close()
        app = self._build_app()
        self._app = app
        app.run()
        if self._thread is not None:
            self._thread.join(timeout=1.0)
        # Wait briefly for the worker completion callback if the app exited
        # before the thread delivered it.
        deadline = time.monotonic() + 5.0
        while not self._completed and time.monotonic() < deadline:
            time.sleep(0.02)
        if self.error is not None:
            raise self.error
        if not self._completed:
            raise RuntimeError("Textual progress app exited before the operation completed")
        return self.result


def run_with_textual_progress(
    operation: Callable[[ProgressReporter], Any],
    *,
    title: str = "QWAN installer",
    total: int = 0,
    fallback: Optional[ProgressReporter] = None,
) -> Any:
    """Run ``operation`` with the Textual UI when a TTY is available."""
    if not sys.stdin.isatty() or not sys.stdout.isatty() or _textual_import() is None:
        reporter = fallback or RichProgress(total_hint=total)
        try:
            return operation(reporter)
        finally:
            reporter.close()
    app = TextualProgressApp(operation, title=title, total=total, fallback=fallback)
    return app.run()


def choose_reporter(
    *,
    use_tui: bool = False,
    json_mode: bool = False,
    no_color: bool = False,
    verbose: bool = False,
    total_hint: int = 0,
    stream: Optional[TextIO] = None,
) -> ProgressReporter:
    """Select a non-blocking console reporter (Textual is opt-in via runner)."""
    if json_mode:
        return NullProgress()
    target = stream if stream is not None else sys.stderr
    if no_color or not rich_available():
        return PlainProgress(target, verbose=verbose)
    try:
        is_tty = bool(getattr(target, "isatty", lambda: False)())
    except Exception:
        is_tty = False
    if not is_tty:
        return PlainProgress(target, verbose=verbose)
    return RichProgress(total_hint=total_hint, stream=target, verbose=verbose)


def ensure_reporter(reporter: Optional[ProgressReporter]) -> ProgressReporter:
    if reporter is None:
        return NullProgress()
    if hasattr(reporter, "emit"):
        if not hasattr(reporter, "close"):
            return _CloseableProxy(reporter)  # type: ignore[arg-type]
        return reporter
    if callable(reporter):
        return CallbackProgress(reporter)  # type: ignore[arg-type]
    raise TypeError("progress reporter must provide emit() or be callable")


class _CloseableProxy:
    def __init__(self, inner: Any) -> None:
        self._inner = inner

    def emit(self, event: ProgressEvent) -> None:
        self._inner.emit(event)

    def close(self) -> None:
        close = getattr(self._inner, "close", None)
        if callable(close):
            close()
