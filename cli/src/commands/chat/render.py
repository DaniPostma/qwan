"""Streaming terminal renderer with Rich markdown/syntax highlighting.

The renderer degrades cleanly:

* Rich + TTY: live spinner while waiting, live markdown as tokens stream with
  a blinking cursor, then a final syntax-highlighted markdown render.
* No Rich (or ``--plain``): plain streaming text with an ASCII spinner/cursor
  when stdout is a TTY, and no ANSI escapes when piped.
"""

from __future__ import annotations

import sys
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Iterable, List, Optional, Sequence

from .types import (
    ChatConfig,
    GenerationStats,
    Session,
    ToolbarState,
)

try:  # optional dependency
    import rich  # noqa: F401
    from rich.console import Console, Group
    from rich.live import Live
    from rich.markdown import Markdown
    from rich.panel import Panel
    from rich.spinner import Spinner
    from rich.table import Table
    from rich.text import Text

    RICH_AVAILABLE = True
except Exception:  # pragma: no cover - depends on environment
    RICH_AVAILABLE = False
    Console = Any  # type: ignore[assignment,misc]
    Group = Any  # type: ignore[assignment,misc]
    Live = Any  # type: ignore[assignment,misc]
    Markdown = Any  # type: ignore[assignment,misc]
    Panel = Any  # type: ignore[assignment,misc]
    Spinner = Any  # type: ignore[assignment,misc]
    Table = Any  # type: ignore[assignment,misc]
    Text = Any  # type: ignore[assignment,misc]


PLAIN_SPINNER = ("|", "/", "-", "\\")
CURSOR = "▌"
CODE_THEME = "monokai"


@dataclass
class StreamResult:
    text: str = ""
    stats: Optional[GenerationStats] = None
    error: Optional[str] = None
    cancelled: bool = False


class _SpinnerThread:
    """Tiny plain-terminal spinner used only when Rich is unavailable."""

    def __init__(self, stream: Any) -> None:
        self.stream = stream
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._active = False

    def start(self) -> None:
        self._active = True
        self._thread.start()

    def _run(self) -> None:
        index = 0
        while not self._stop.is_set():
            frame = PLAIN_SPINNER[index % len(PLAIN_SPINNER)]
            try:
                self.stream.write(f"\r{frame} thinking...")
                self.stream.flush()
            except (OSError, ValueError):
                return
            index += 1
            self._stop.wait(0.09)

    def stop(self) -> None:
        if not self._active:
            return
        self._stop.set()
        self._thread.join(timeout=0.4)
        try:
            self.stream.write("\r" + " " * 16 + "\r")
            self.stream.flush()
        except (OSError, ValueError):
            pass
        self._active = False


class Renderer:
    """All terminal output for the run/chat REPL goes through this class."""

    def __init__(
        self,
        *,
        plain: bool = False,
        no_color: bool = False,
        stream: Any = None,
        width: Optional[int] = None,
    ) -> None:
        self.stream = stream if stream is not None else sys.stdout
        self.plain = bool(plain)
        self.no_color = bool(no_color)
        self._width = width
        self.is_tty = bool(getattr(self.stream, "isatty", lambda: False)())
        self.use_rich = bool(RICH_AVAILABLE and not self.plain)
        self._console: Optional[Console] = None

    # ------------------------------------------------------------------ console
    @property
    def console(self) -> "Console":
        if self._console is None:
            kwargs: dict = {
                "file": self.stream,
                "force_terminal": self.is_tty and not self.no_color,
                "no_color": self.no_color,
                "highlight": False,
                "soft_wrap": True,
                "markup": True,
                "emoji": False,
            }
            if self._width:
                kwargs["width"] = self._width
            elif not self.is_tty:
                kwargs["width"] = 100
            try:
                self._console = Console(**kwargs)
            except TypeError:  # very old Rich
                self._console = Console(file=self.stream, force_terminal=False)
        return self._console

    def _write(self, text: str) -> None:
        try:
            self.stream.write(text)
            self.stream.flush()
        except (OSError, ValueError):
            pass

    # --------------------------------------------------------------- primitives
    def notice(self, message: str, *, style: str = "yellow") -> None:
        if self.use_rich:
            if self.no_color:
                self._write(f"! {message}\n")
            else:
                self.console.print(Text(message, style=style))
        else:
            self._write(f"{message}\n")

    def error(self, message: str) -> None:
        if self.use_rich:
            if self.no_color:
                self._write(f"error: {message}\n")
            else:
                self.console.print(Text(f"error: {message}", style="bold red"))
        else:
            self._write(f"error: {message}\n")

    def info(self, message: str) -> None:
        if self.use_rich and not self.no_color:
            self.console.print(Text(message, style="dim"))
        else:
            self._write(f"{message}\n")

    def print_toolbar(self, toolbar: ToolbarState) -> None:
        text = toolbar.render_plain()
        if self.use_rich and not self.no_color:
            style = "bold white on dark_cyan" if not toolbar.is_demo else "bold black on yellow"
            self.console.print(Text(" " + text + " ", style=style))
        else:
            self._write(f"[{text}]\n")

    def banner(
        self,
        config: ChatConfig,
        backend_label: str,
        *,
        is_demo: bool,
        notice: Optional[str] = None,
        headline: str = "QWAN chat",
    ) -> None:
        model = config.normalized_model()
        if self.use_rich and not self.no_color:
            lines = [
                f"[bold]{headline}[/bold]  model=[cyan]{model}[/cyan]  mode=[green]{config.mode}[/green]",
                f"backend: [bold]{backend_label}[/bold]"
                + ("  [bold yellow]DEMO — no native runtime[/bold yellow]" if is_demo else "  [green]native local runtime[/green]"),
                "Type [bold]/help[/bold] for commands, [bold]Ctrl-C[/bold] to cancel generation, [bold]Ctrl-D[/bold] to exit.",
            ]
            if notice:
                lines.append(f"[yellow]{notice}[/yellow]")
            else:
                lines.append("[dim]All processing is local; no network or external service is used.[/dim]")
            self.console.print(Panel("\n".join(lines), border_style="cyan", padding=(0, 1)))
        else:
            self._write(f"{headline} | model={model} | mode={config.mode} | backend={backend_label}\n")
            if is_demo:
                self._write("DEMO BACKEND — no native QWAN runtime in use\n")
            if notice:
                self._write(f"! {notice}\n")
            self._write("Type /help for commands. Ctrl-C cancels, Ctrl-D exits.\n")

    def print_stats(self, stats: GenerationStats) -> None:
        if stats.cancelled:
            prefix = "cancelled"
        else:
            prefix = "stats"
        tps = stats.tokens_per_second
        demo = " (demo)" if stats.demo else ""
        line = (
            f"{prefix}: tokens {stats.prompt_tokens} in / {stats.completion_tokens} out"
            f" · {stats.duration_s:.2f}s · {tps:.1f} tok/s"
            + (f" · model={stats.model}" if stats.model else "")
            + f" · backend={stats.backend}{demo}"
        )
        self.info(line)

    def print_help(self, rows: Sequence[Any]) -> None:
        if self.use_rich and not self.no_color:
            table = Table(title="Slash commands", show_header=True, header_style="bold cyan")
            table.add_column("Command", style="bold green", no_wrap=True)
            table.add_column("Arguments", style="cyan")
            table.add_column("Description")
            for cmd in rows:
                table.add_row(cmd.usage, cmd.args_hint or "", cmd.summary)
            self.console.print(table)
        else:
            for cmd in rows:
                args = f" {cmd.args_hint}" if cmd.args_hint else ""
                self._write(f"  {cmd.usage}{args}  {cmd.summary}\n")

    def print_sessions(self, rows: Sequence[dict], current_id: Optional[str] = None) -> None:
        if not rows:
            self.info("No saved sessions yet.")
            return
        if self.use_rich and not self.no_color:
            table = Table(title="Saved sessions", header_style="bold cyan")
            table.add_column("", width=1)
            table.add_column("Id", style="bold")
            table.add_column("Title")
            table.add_column("Model")
            table.add_column("Turns", justify="right")
            table.add_column("Updated")
            for item in rows:
                marker = "*" if item.get("id") == current_id else ""
                table.add_row(
                    marker,
                    str(item.get("id", "")),
                    str(item.get("title", "")),
                    str(item.get("model", "")),
                    str(item.get("turns", 0)),
                    str(item.get("updated_at", "")),
                )
            self.console.print(table)
        else:
            self._write("Saved sessions:\n")
            for item in rows:
                marker = "*" if item.get("id") == current_id else " "
                self._write(
                    f" {marker} {item.get('id', '')}  {item.get('title', '')}  "
                    f"[{item.get('model', '')}, {item.get('turns', 0)} turns, "
                    f"{item.get('updated_at', '')}]\n"
                )

    def print_session_info(self, session: Session) -> None:
        session.recompute_stats()
        lines = [
            f"session: {session.id}",
            f"title: {session.title}",
            f"model: {session.model}  mode: {session.mode}  temperature: {session.temperature}",
            f"backend: {session.backend or 'n/a'}",
            f"created: {session.created_at}  updated: {session.updated_at}",
            f"turns: {session.stats.get('turns', 0)}  messages: {len(session.messages)}  "
            f"context: {session.context_tokens()} tok",
            f"tokens: {session.stats.get('prompt_tokens', 0)} in / "
            f"{session.stats.get('completion_tokens', 0)} out  "
            f"time: {session.stats.get('duration_s', 0)}s",
        ]
        if session.system:
            lines.append(f"system: {session.system}")
        for line in lines:
            self.info(line)

    # ---------------------------------------------------------------- streaming
    def stream_response(
        self,
        chunks: Iterable[Any],
        *,
        on_cancel: Optional[Callable[[], None]] = None,
        on_first_token: Optional[Callable[[], None]] = None,
        title: str = "assistant",
    ) -> StreamResult:
        """Consume backend chunks and render them progressively."""
        if self.use_rich and self.is_tty and not self.no_color:
            return self._stream_rich_tty(chunks, on_cancel=on_cancel, on_first_token=on_first_token)
        if self.is_tty and not self.no_color:
            return self._stream_plain_tty(chunks, on_cancel=on_cancel, on_first_token=on_first_token)
        return self._stream_dumb(chunks, on_cancel=on_cancel, on_first_token=on_first_token)

    def _consume(self, result: StreamResult, chunk: Any) -> bool:
        if getattr(chunk, "error", None):
            result.error = str(chunk.error)
        if getattr(chunk, "stats", None) is not None:
            result.stats = chunk.stats
        text = getattr(chunk, "text", "") or ""
        if text:
            result.text += text
            return True
        return False

    def _stream_dumb(
        self,
        chunks: Iterable[Any],
        *,
        on_cancel: Optional[Callable[[], None]],
        on_first_token: Optional[Callable[[], None]],
    ) -> StreamResult:
        result = StreamResult()
        iterator = iter(chunks)
        started_any = False
        try:
            for chunk in iterator:
                if self._consume(result, chunk):
                    if not started_any:
                        started_any = True
                        if on_first_token:
                            on_first_token()
                    text = getattr(chunk, "text", "") or ""
                    if text:
                        self._write(text)
                if getattr(chunk, "done", False):
                    break
        except KeyboardInterrupt:
            result.cancelled = True
            if on_cancel:
                on_cancel()
        finally:
            close = getattr(iterator, "close", None)
            if close:
                try:
                    close()
                except Exception:
                    pass
        if result.text and not result.text.endswith("\n"):
            self._write("\n")
        if result.cancelled:
            self.notice("generation cancelled.", style="yellow")
        return result

    def _stream_plain_tty(
        self,
        chunks: Iterable[Any],
        *,
        on_cancel: Optional[Callable[[], None]],
        on_first_token: Optional[Callable[[], None]],
    ) -> StreamResult:
        result = StreamResult()
        spinner = _SpinnerThread(self.stream)
        spinner.start()
        spinning = True
        cursor_on = False
        iterator = iter(chunks)
        try:
            for chunk in iterator:
                has_text = self._consume(result, chunk)
                if has_text:
                    if spinning:
                        spinner.stop()
                        spinning = False
                    if on_first_token:
                        on_first_token()
                        on_first_token = None
                    if cursor_on:
                        self._write("\b \b")
                    self._write(chunk.text)
                    self._write(CURSOR)
                    cursor_on = True
                if getattr(chunk, "done", False):
                    break
        except KeyboardInterrupt:
            result.cancelled = True
            if on_cancel:
                on_cancel()
        finally:
            if spinning:
                spinner.stop()
            if cursor_on:
                self._write("\b \b")
            if result.text:
                self._write("\n")
            close = getattr(iterator, "close", None)
            if close:
                try:
                    close()
                except Exception:
                    pass
        if result.cancelled:
            self.notice("generation cancelled.", style="yellow")
        return result

    def _stream_rich_tty(
        self,
        chunks: Iterable[Any],
        *,
        on_cancel: Optional[Callable[[], None]],
        on_first_token: Optional[Callable[[], None]],
    ) -> StreamResult:
        result = StreamResult()
        console = self.console
        iterator = iter(chunks)
        accumulated = ""
        started = False
        last_refresh = 0.0
        live = Live(
            Spinner("dots", text=Text(" waiting for tokens...", style="cyan")),
            console=console,
            refresh_per_second=12,
            transient=True,
            redirect_stdout=False,
            redirect_stderr=False,
        )
        live.start()
        try:
            for chunk in iterator:
                has_text = self._consume(result, chunk)
                if has_text:
                    if not started:
                        started = True
                        if on_first_token:
                            on_first_token()
                    accumulated = result.text
                    now = time.perf_counter()
                    if now - last_refresh >= 0.045:
                        live.update(
                            Group(Markdown(accumulated, code_theme=CODE_THEME), Text(CURSOR + " ", style="blink bold cyan"))
                        )
                        last_refresh = now
                if getattr(chunk, "done", False):
                    break
        except KeyboardInterrupt:
            result.cancelled = True
            if on_cancel:
                on_cancel()
        finally:
            try:
                live.stop()
            except Exception:
                pass
            close = getattr(iterator, "close", None)
            if close:
                try:
                    close()
                except Exception:
                    pass
        if accumulated:
            try:
                console.print(Markdown(accumulated, code_theme=CODE_THEME))
            except Exception:
                console.print(Text(accumulated))
            console.print()
        if result.cancelled:
            self.notice("generation cancelled — partial response kept.", style="yellow")
        return result
