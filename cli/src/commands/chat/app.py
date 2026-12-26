"""Optional Textual interactive app for ``qwan chat``.

Textual is imported lazily/optionally.  When it (or Rich) is not installed,
``launch_textual`` returns ``None`` and the caller falls back to
:mod:`commands.chat.plain_repl`.
"""

from __future__ import annotations

import os
import threading
import time
from typing import Any, List, Optional, Sequence

from .engine import ChatEngine
from .render import StreamResult
from .slash import SlashCompleter, all_commands
from .types import GenerationStats, Message, estimate_tokens, utc_timestamp

try:  # optional dependencies (Textual depends on Rich)
    from rich.markdown import Markdown as RichMarkdown
    from rich.panel import Panel as RichPanel
    from rich.table import Table as RichTable
    from rich.text import Text as RichText
    from textual.app import App, ComposeResult
    from textual.binding import Binding
    from textual.containers import Vertical
    from textual.widgets import Footer, Header, Input, RichLog, Static

    TEXTUAL_AVAILABLE = True
except Exception:  # pragma: no cover - optional dependency
    TEXTUAL_AVAILABLE = False
    App = object  # type: ignore[assignment,misc]
    Binding = None  # type: ignore[assignment]
    ComposeResult = Any  # type: ignore[assignment,misc]
    RichMarkdown = Any  # type: ignore[assignment,misc]
    RichPanel = Any  # type: ignore[assignment,misc]
    RichTable = Any  # type: ignore[assignment,misc]
    RichText = Any  # type: ignore[assignment,misc]
    ChatTextualApp = None  # type: ignore[assignment,misc]


def textual_available() -> bool:
    return bool(TEXTUAL_AVAILABLE)


class _TextualRenderer:
    """Renderer-compatible adapter that writes into a Textual RichLog."""

    def __init__(self, app: "ChatTextualApp") -> None:
        self.app = app
        self.plain = False
        self.no_color = False
        self.use_rich = True
        self.is_tty = True

    def _write(self, renderable: Any) -> None:
        self.app._write_log(renderable)

    def notice(self, message: str, *, style: str = "yellow") -> None:
        self._write(RichText(message, style=style))

    def error(self, message: str) -> None:
        self._write(RichText(f"error: {message}", style="bold red"))

    def info(self, message: str) -> None:
        self._write(RichText(message, style="dim"))

    def print_toolbar(self, toolbar: Any) -> None:
        self.app._refresh_toolbar()

    def print_stats(self, stats: GenerationStats) -> None:
        line = (
            f"tokens {stats.prompt_tokens} in / {stats.completion_tokens} out · "
            f"{stats.duration_s:.2f}s · {stats.tokens_per_second:.1f} tok/s · "
            f"model={stats.model} · backend={stats.backend}"
            + (" (demo)" if stats.demo else "")
            + (" [cancelled]" if stats.cancelled else "")
        )
        self._write(RichText(line, style="dim"))

    def print_help(self, rows: Sequence[Any]) -> None:
        table = RichTable(title="Slash commands", header_style="bold cyan")
        table.add_column("Command", style="bold green", no_wrap=True)
        table.add_column("Arguments", style="cyan")
        table.add_column("Description")
        for cmd in rows:
            table.add_row(cmd.usage, cmd.args_hint or "", cmd.summary)
        self._write(table)

    def print_sessions(self, rows: Sequence[dict], current_id: Optional[str] = None) -> None:
        if not rows:
            self.info("No saved sessions yet.")
            return
        table = RichTable(title="Saved sessions", header_style="bold cyan")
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
        self._write(table)

    def print_session_info(self, session: Any) -> None:
        session.recompute_stats()
        self.info(
            f"session {session.id} · {session.title} · model={session.model} · "
            f"mode={session.mode} · temp={session.temperature:g} · "
            f"turns={session.stats.get('turns', 0)} · context={session.context_tokens()} tok"
        )

    def banner(
        self,
        config: Any,
        backend_label: str,
        *,
        is_demo: bool,
        notice: Optional[str] = None,
        headline: str = "QWAN chat",
    ) -> None:
        lines = [
            f"[bold]{headline}[/bold]  model=[cyan]{config.normalized_model()}[/cyan]  "
            f"mode=[green]{config.mode}[/green]",
            f"backend: [bold]{backend_label}[/bold]"
            + ("  [bold yellow]DEMO — no native runtime[/bold yellow]" if is_demo else "  [green]native local runtime[/green]"),
            "Type [bold]/help[/bold] for commands, [bold]Ctrl-C[/bold] cancels generation.",
        ]
        if notice:
            lines.append(f"[yellow]{notice}[/yellow]")
        self._write(RichPanel("\n".join(lines), border_style="cyan", padding=(0, 1)))

    def stream_response(self, chunks: Any, **kwargs: Any) -> StreamResult:
        # Streaming for the TUI is driven by ChatTextualApp._stream_worker.
        raise RuntimeError("textual renderer does not support blocking stream_response")


if TEXTUAL_AVAILABLE:

    class ChatTextualApp(App):
        """Textual front-end with toolbar, transcript log and slash completion."""

        TITLE = "QWAN chat"
        SUB_TITLE = "local · self-based"
        CSS = """
        Screen {
            layout: vertical;
        }
        #toolbar {
            height: 1;
            padding: 0 1;
            background: $boost;
            color: $text;
            text-style: bold;
        }
        #suggest {
            height: 1;
            padding: 0 1;
            color: $text-muted;
        }
        #log {
            height: 1fr;
            padding: 0 1;
            border: round $primary;
        }
        #stream {
            height: auto;
            max-height: 14;
            padding: 0 1;
            display: none;
        }
        #stream.active {
            display: block;
        }
        #prompt {
            dock: bottom;
        }
        """

        if Binding is not None:
            BINDINGS = [
                Binding("ctrl+c", "cancel_or_quit", "Cancel/Quit", priority=True),
                Binding("ctrl+q", "quit", "Quit"),
                Binding("tab", "complete_slash", "Complete", show=False),
                Binding("ctrl+l", "clear_log", "Clear log", show=False),
            ]
        else:  # pragma: no cover
            BINDINGS = [
                ("ctrl+c", "cancel_or_quit", "Cancel/Quit"),
                ("ctrl+q", "quit", "Quit"),
                ("tab", "complete_slash", "Complete"),
            ]

        def __init__(self, engine: ChatEngine, show_banner: bool = True) -> None:
            super().__init__()
            self.engine = engine
            self.show_banner = show_banner
            self._renderer = _TextualRenderer(self)
            self.engine.renderer = self._renderer
            self._completer = SlashCompleter()
            self._streaming = False
            self._cancel_event = threading.Event()
            self._stream_acc = ""
            self._thread: Optional[threading.Thread] = None
            self._last_refresh = 0.0
            self._toolbar_text = ""

        # ------------------------------------------------------------- lifecycle
        def compose(self) -> ComposeResult:
            yield Header(show_clock=True)
            with Vertical():
                yield Static("", id="toolbar")
                yield RichLog(id="log", markup=False, wrap=True, highlight=True)
                yield Static("", id="stream")
                yield Static("", id="suggest")
                yield Input(
                    placeholder="Message or /command (Tab completes, /help lists commands)",
                    id="prompt",
                )
            yield Footer()

        def on_mount(self) -> None:
            self.sub_title = f"model={self.engine.model} · mode={self.engine.mode}"
            if self.show_banner:
                self._renderer.banner(
                    self.engine.config,
                    self.engine.backend_label,
                    is_demo=self.engine.is_demo,
                    notice=self.engine.notice,
                    headline="QWAN chat (Textual)",
                )
            self._refresh_toolbar()
            self._refresh_suggest("")
            self.query_one("#prompt", Input).focus()

        def on_unmount(self) -> None:
            self._cancel_event.set()
            try:
                self.engine.backend.cancel()
            except Exception:
                pass
            try:
                self.engine.close()
            except Exception:
                pass

        # ---------------------------------------------------------------- helpers
        def _write_log(self, renderable: Any) -> None:
            try:
                log = self.query_one("#log", RichLog)
                log.write(renderable)
            except Exception:
                pass

        def _refresh_toolbar(self) -> None:
            toolbar = self.engine.toolbar()
            text = toolbar.render_plain()
            self._toolbar_text = ("DEMO · " if toolbar.is_demo else "") + text
            try:
                self.query_one("#toolbar", Static).update(
                    RichText(" " + self._toolbar_text, style="bold")
                )
            except Exception:
                pass
            try:
                self.sub_title = f"model={self.engine.model} · mode={self.engine.mode}"
            except Exception:
                pass

        def _refresh_suggest(self, value: str) -> None:
            try:
                widget = self.query_one("#suggest", Static)
            except Exception:
                return
            if value.startswith("/"):
                candidates = self._completer.candidates(value)
                if candidates:
                    shown = "  ".join(candidates[:8])
                    more = f" (+{len(candidates) - 8})" if len(candidates) > 8 else ""
                    widget.update(RichText(f"completion: {shown}{more}", style="dim"))
                else:
                    widget.update(RichText("no matching slash command", style="dim"))
            else:
                widget.update(
                    RichText(
                        "Tab completes slash commands · /help · /model · /sessions · /export · /quit",
                        style="dim",
                    )
                )

        def _refresh_completer(self) -> None:
            try:
                self._completer.set_sessions(
                    [str(item["id"]) for item in self.engine.store.list_sessions()]
                )
            except Exception:
                pass

        # --------------------------------------------------------------- events
        def on_input_changed(self, event: Any) -> None:
            self._refresh_suggest(event.value)

        def on_input_submitted(self, event: Any) -> None:
            try:
                raw = event.value
            except AttributeError:
                raw = event.input.value
            text = (raw or "").strip()
            widget = self.query_one("#prompt", Input)
            widget.value = ""
            self._refresh_suggest("")
            if not text:
                return
            if self._streaming:
                self._renderer.notice("A response is still streaming — press Ctrl-C to cancel.")
                return
            if text.startswith("/"):
                outcome = self.engine.execute_line(text)
                if outcome is not None and outcome.quit:
                    self.exit(0)
                    return
                self._refresh_completer()
                self._refresh_toolbar()
                return
            self._start_turn(text)

        # ------------------------------------------------------------- streaming
        def _start_turn(self, text: str) -> None:
            messages = self.engine.begin_turn(text)
            if not messages:
                return
            self._refresh_toolbar()
            self._write_log(RichText(f"you> {text}", style="bold cyan"))
            self._streaming = True
            self._cancel_event = threading.Event()
            self._stream_acc = ""
            widget = self.query_one("#prompt", Input)
            widget.disabled = True
            stream_widget = self.query_one("#stream", Static)
            stream_widget.add_class("active")
            stream_widget.update(RichText("thinking… ▌", style="cyan"))
            started = time.perf_counter()
            self._last_refresh = started
            self._thread = threading.Thread(
                target=self._stream_worker,
                args=(list(messages), started),
                daemon=True,
            )
            self._thread.start()

        def _stream_worker(self, messages: List[Message], started: float) -> None:
            result = StreamResult()
            iterator = None
            try:
                iterator = iter(self.engine.stream_chunks(messages))
                for chunk in iterator:
                    if self._cancel_event.is_set():
                        result.cancelled = True
                        break
                    if getattr(chunk, "error", None):
                        result.error = str(chunk.error)
                    if getattr(chunk, "stats", None) is not None:
                        result.stats = chunk.stats
                    text = getattr(chunk, "text", "") or ""
                    if text:
                        result.text += text
                        try:
                            self.call_from_thread(self._on_stream_chunk, result.text)
                        except Exception:
                            pass
                    if getattr(chunk, "done", False):
                        break
                if self._cancel_event.is_set():
                    result.cancelled = True
            except Exception as exc:
                result.error = f"generation failed: {exc}"
            finally:
                if iterator is not None:
                    close = getattr(iterator, "close", None)
                    if close:
                        try:
                            close()
                        except Exception:
                            pass
                try:
                    self.call_from_thread(self._finish_stream, result, started)
                except Exception:
                    pass

        def _on_stream_chunk(self, accumulated: str) -> None:
            self._stream_acc = accumulated
            now = time.perf_counter()
            if now - self._last_refresh < 0.04 and len(accumulated) > 0:
                # Always update on the final chunk via _finish_stream; throttle mid-stream.
                if now - self._last_refresh < 0.03:
                    return
            self._last_refresh = now
            try:
                widget = self.query_one("#stream", Static)
                widget.update(
                    RichMarkdown(accumulated, code_theme="monokai")
                )
            except Exception:
                pass

        def _finish_stream(self, result: StreamResult, started: float) -> None:
            self._streaming = False
            stats = self.engine.finish_turn(result, started)
            try:
                stream_widget = self.query_one("#stream", Static)
                stream_widget.remove_class("active")
                stream_widget.update("")
            except Exception:
                pass
            if result.text:
                try:
                    self._write_log(RichMarkdown(result.text, code_theme="monokai"))
                except Exception:
                    self._write_log(RichText(result.text))
            if result.error:
                self._renderer.error(result.error)
            self._renderer.print_stats(stats)
            self._refresh_completer()
            self._refresh_toolbar()
            try:
                widget = self.query_one("#prompt", Input)
                widget.disabled = False
                widget.focus()
            except Exception:
                pass

        # -------------------------------------------------------------- actions
        def action_cancel_or_quit(self) -> None:
            if self._streaming:
                self._cancel_event.set()
                try:
                    self.engine.backend.cancel()
                except Exception:
                    pass
                self._renderer.notice("cancelling generation…")
                return
            try:
                widget = self.query_one("#prompt", Input)
                if widget.value:
                    widget.value = ""
                    self._refresh_suggest("")
                    return
            except Exception:
                pass
            self.exit(0)

        def action_quit(self) -> None:
            if self._streaming:
                self._cancel_event.set()
                try:
                    self.engine.backend.cancel()
                except Exception:
                    pass
            self.exit(0)

        def action_complete_slash(self) -> None:
            try:
                widget = self.query_one("#prompt", Input)
            except Exception:
                return
            value = widget.value
            candidates = self._completer.candidates(value)
            if not candidates:
                return
            if len(candidates) == 1:
                completion = candidates[0]
                if not completion.endswith(" "):
                    completion += " "
                widget.value = completion
                widget.cursor_position = len(completion)
            else:
                common = os.path.commonprefix(candidates)
                if common and common != value:
                    widget.value = common
                    widget.cursor_position = len(common)
            self._refresh_suggest(widget.value)

        def action_clear_log(self) -> None:
            try:
                self.query_one("#log", RichLog).clear()
            except Exception:
                pass
            self._renderer.notice("Transcript cleared on screen (session kept).")


def launch_textual(engine: ChatEngine, *, show_banner: bool = True) -> Optional[int]:
    """Launch the Textual app; return None if Textual is unavailable."""
    if not TEXTUAL_AVAILABLE:
        return None
    app = ChatTextualApp(engine, show_banner=show_banner)
    result = app.run()
    if isinstance(result, int):
        return result
    return 0
