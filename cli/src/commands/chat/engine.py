"""Chat engine: turn lifecycle, slash command dispatch and session state."""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from typing import Any, Callable, Iterator, List, Optional, Sequence

from .backend import BackendAdapter, LocalEchoBackend, resolve_backend
from .render import Renderer, StreamResult
from .sessions import (
    Session,
    SessionStore,
    export_transcript,
    title_from_prompt,
)
from .slash import (
    SLASH_COMMANDS,
    SlashCommand,
    all_commands,
    parse_slash,
    resolve_command,
    split_args,
)
from .types import (
    CHAT_MODES,
    ChatConfig,
    GenerationStats,
    Message,
    ToolbarState,
    estimate_tokens,
)


@dataclass
class SlashOutcome:
    handled: bool = True
    quit: bool = False
    message: str = ""


class ChatEngine:
    """Drives one interactive or one-shot chat session."""

    def __init__(
        self,
        config: ChatConfig,
        backend: Optional[BackendAdapter] = None,
        store: Optional[SessionStore] = None,
        renderer: Optional[Renderer] = None,
        session: Optional[Session] = None,
        *,
        persist: bool = True,
    ) -> None:
        self.config = config
        self.store = store or SessionStore(config.store_dir)
        self.renderer = renderer or Renderer(
            plain=config.plain, no_color=config.no_color
        )
        self.persist = bool(persist)
        self.notice: Optional[str] = None
        if backend is None:
            resolved = resolve_backend(config)
            backend = resolved.backend
            self.notice = resolved.notice
            self.backend_kind = resolved.kind
        else:
            self.backend_kind = "custom"
        self.backend = backend
        self.model = config.normalized_model()
        self.system = config.system
        self.temperature = float(config.temperature)
        self.mode = config.mode if config.mode in CHAT_MODES else "chat"
        self.last_stats: Optional[GenerationStats] = None
        self._autosave_warned = False
        if session is None and config.session_id:
            try:
                session = self.store.load(config.session_id)
            except (OSError, ValueError):
                session = None
        if session is None and config.continue_latest:
            session = self.store.latest()
        if session is not None:
            self.session = session
            self._adopt_session(session)
        else:
            self.session = self._new_session()
            if config.session_id:
                try:
                    self.session.id = self.store.validate_id(config.session_id)
                except ValueError:
                    pass
        if hasattr(self.backend, "model"):
            try:
                self.backend.model = self.model
            except Exception:
                pass
        self.session.model = self.model
        self.session.system = self.system
        self.session.mode = self.mode
        self.session.temperature = self.temperature

    # --------------------------------------------------------------- properties
    @property
    def is_demo(self) -> bool:
        return bool(getattr(self.backend, "is_demo", False))

    @property
    def backend_label(self) -> str:
        return str(getattr(self.backend, "describe", lambda: self.backend.label)())

    def _new_session(self) -> Session:
        session = Session(
            model=self.model,
            system=self.system,
            mode=self.mode,
            temperature=self.temperature,
            backend=self.backend_label,
        )
        session.state = {"backend_kind": self.backend_kind, "demo": self.is_demo}
        return session

    def _adopt_session(self, session: Session) -> None:
        self.model = session.model or self.model
        self.system = session.system if session.system is not None else self.system
        self.mode = session.mode if session.mode in CHAT_MODES else self.mode
        try:
            self.temperature = float(session.temperature)
        except (TypeError, ValueError):
            pass
        if hasattr(self.backend, "model"):
            try:
                self.backend.model = self.model
            except Exception:
                pass

    def toolbar(self) -> ToolbarState:
        session = self.session
        context = estimate_tokens(self.system) + sum(
            (m.tokens or estimate_tokens(m.content)) for m in session.messages
        )
        turns = sum(1 for m in session.messages if m.role == "user")
        return ToolbarState(
            model=self.model,
            context_tokens=context,
            max_context=self.config.max_context,
            mode=self.mode,
            session_id=session.id,
            session_title=session.title,
            backend_label=self.backend_label,
            is_demo=self.is_demo,
            temperature=self.temperature,
            turns=turns,
        )

    # ---------------------------------------------------------------- persistence
    def save_session(self, title: Optional[str] = None) -> bool:
        if title:
            clean = " ".join(title.split())
            self.session.title = clean[:_MAX_TITLE_LEN] if clean else self.session.title
        self.session.model = self.model
        self.session.system = self.system
        self.session.mode = self.mode
        self.session.temperature = self.temperature
        self.session.backend = self.backend_label
        self.session.state = {
            "backend_kind": self.backend_kind,
            "demo": self.is_demo,
            "model": self.model,
            "mode": self.mode,
            "temperature": self.temperature,
        }
        try:
            self.store.save(self.session)
            self.store.set_current(self.session.id)
            return True
        except (OSError, ValueError) as exc:
            self.renderer.error(f"could not save session: {exc}")
            return False

    def _autosave(self) -> None:
        if not self.persist:
            return
        if not self.save_session() and not self._autosave_warned:
            self._autosave_warned = True
            self.renderer.notice("autosave disabled after error; use /save to retry.")

    def load_session(self, ref: str) -> bool:
        item = self.store.resolve(ref)
        if item is None:
            self.renderer.error(f"session not found: {ref}")
            return False
        try:
            session = self.store.load(str(item["id"]))
        except (OSError, ValueError) as exc:
            self.renderer.error(str(exc))
            return False
        # Autosave the session we are leaving.
        if self.persist and self.session.messages:
            self.save_session()
        self.session = session
        self._adopt_session(session)
        self.store.set_current(session.id)
        self.renderer.info(f"Loaded session {session.id} ({session.title})")
        self.renderer.print_toolbar(self.toolbar())
        return True

    def new_session(self) -> None:
        if self.persist and self.session.messages:
            self.save_session()
        self.session = self._new_session()
        self.last_stats = None
        if self.persist:
            self.save_session()
        self.renderer.info(f"Started session {self.session.id}")
        self.renderer.print_toolbar(self.toolbar())

    # ---------------------------------------------------------------- turn logic
    def begin_turn(self, prompt: str) -> List[Message]:
        """Record the user message and return the history to send."""
        text = prompt.strip()
        if not text:
            return []
        user_message = Message(role="user", content=text)
        self.session.append(user_message)
        if self.persist:
            self._autosave()
        return list(self.session.messages)

    def stream_chunks(self, messages: Sequence[Message]) -> Iterator[Any]:
        return self.backend.stream(
            messages,
            system=self.system,
            model=self.model,
            mode=self.mode,
            temperature=self.temperature,
            max_tokens=self.config.max_tokens,
        )

    def finish_turn(self, result: StreamResult, started: float) -> GenerationStats:
        stats = result.stats
        duration = max(0.0, time.perf_counter() - started)
        prompt_tokens = estimate_tokens(self.system) + sum(
            estimate_tokens(m.content) for m in self.session.messages
        )
        if stats is None:
            stats = GenerationStats(
                prompt_tokens=prompt_tokens,
                completion_tokens=estimate_tokens(result.text) if result.text else 0,
                duration_s=duration,
                backend=str(getattr(self.backend, "name", "backend")),
                model=self.model,
                demo=self.is_demo,
                cancelled=result.cancelled,
            )
        if not stats.model:
            stats.model = self.model
        if not stats.backend:
            stats.backend = str(getattr(self.backend, "name", "backend"))
        stats.demo = bool(stats.demo or self.is_demo)
        stats.cancelled = bool(stats.cancelled or result.cancelled)
        self.last_stats = stats
        if result.text or result.cancelled:
            metadata = {
                "prompt_tokens": stats.prompt_tokens,
                "completion_tokens": stats.completion_tokens,
                "duration_s": round(stats.duration_s, 6),
                "tokens_per_second": round(stats.tokens_per_second, 2),
                "backend": stats.backend,
                "model": stats.model,
                "demo": stats.demo,
                "cancelled": stats.cancelled,
            }
            if result.error:
                metadata["error"] = result.error
            assistant = Message(
                role="assistant",
                content=result.text,
                tokens=stats.completion_tokens,
                backend=stats.backend,
                metadata=metadata,
            )
            self.session.append(assistant)
        self.session.model = self.model
        if self.persist:
            self._autosave()
        return stats

    def generate(self, prompt: str) -> StreamResult:
        """Run one complete turn, rendering to the engine's renderer."""
        messages = self.begin_turn(prompt)
        if not messages:
            return StreamResult()
        started = time.perf_counter()
        chunks = self.stream_chunks(messages)
        result = self.renderer.stream_response(
            chunks, on_cancel=self.backend.cancel
        )
        stats = self.finish_turn(result, started)
        self.renderer.print_stats(stats)
        if result.error:
            self.renderer.error(result.error)
        return result

    # ----------------------------------------------------------- slash commands
    def execute_line(self, line: str) -> Optional[SlashOutcome]:
        """Execute a slash line; return ``None`` if it is a normal prompt."""
        stripped = line.strip()
        if not stripped.startswith("/"):
            return None
        cmd, raw_args, name = parse_slash(stripped)
        if cmd is None:
            if not stripped[1:].strip():
                return SlashOutcome(handled=True, message="")
            self.renderer.error(
                f"unknown command /{name}. Type /help for available commands."
            )
            return SlashOutcome(handled=True)
        return self._dispatch(cmd, raw_args)

    def _dispatch(self, cmd: SlashCommand, raw_args: str) -> SlashOutcome:
        name = cmd.name
        if name == "help":
            self._cmd_help(raw_args)
        elif name == "model":
            self._cmd_model(raw_args)
        elif name == "clear":
            removed = len(self.session.messages)
            self.session.clear_messages()
            self.last_stats = None
            if self.persist:
                self._autosave()
            self.renderer.notice(
                f"Cleared {removed} messages; system prompt and session kept.",
                style="green",
            )
        elif name == "save":
            title = raw_args.strip()
            if len(title) >= 2 and title[0] == title[-1] and title[0] in ("'", '"'):
                title = title[1:-1]
            if self.save_session(title or None):
                self.renderer.notice(
                    f"Saved session {self.session.id} — {self.session.title}", style="green"
                )
                self.renderer.print_toolbar(self.toolbar())
        elif name == "load":
            if not raw_args.strip():
                self.renderer.notice("usage: /load <session-id|title>  (see /sessions)")
            elif not self.load_session(raw_args.strip()):
                pass
        elif name == "sessions":
            rows = self.store.list_sessions()
            current = self.session.id
            self.renderer.print_sessions(rows, current_id=current)
        elif name == "system":
            if not raw_args.strip():
                self.renderer.info(f"system: {self.system or '(empty)'}")
            else:
                value = raw_args.strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
                    value = value[1:-1]
                self.system = value
                self.session.system = value
                if self.persist:
                    self._autosave()
                self.renderer.notice("System prompt updated.", style="green")
        elif name == "temp":
            self._cmd_temp(raw_args)
        elif name == "stats":
            self._cmd_stats()
        elif name == "export":
            self._cmd_export(raw_args)
        elif name == "quit":
            return SlashOutcome(handled=True, quit=True)
        return SlashOutcome(handled=True)

    def _cmd_help(self, raw_args: str) -> None:
        if raw_args.strip():
            target = resolve_command(raw_args.strip().split()[0])
            if target is None:
                self.renderer.error(f"unknown command: {raw_args.strip()}")
                return
            self.renderer.print_help([target])
            if target.aliases:
                self.renderer.info("aliases: " + ", ".join("/" + a for a in target.aliases))
            return
        self.renderer.print_help(all_commands())
        self.renderer.info(
            "Input: end a line with \\ or leave a ``` fence open for multiline. "
            "Tab completes slash commands; Ctrl-C cancels generation/input."
        )

    def _cmd_model(self, raw_args: str) -> None:
        if not raw_args.strip():
            self.renderer.info(f"model: {self.model}")
            return
        value = raw_args.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if not value:
            self.renderer.error("model name cannot be empty")
            return
        self.model = value
        self.session.model = value
        if hasattr(self.backend, "model"):
            try:
                self.backend.model = value
            except Exception:
                pass
        if self.persist:
            self._autosave()
        self.renderer.notice(f"Model set to {value}", style="green")
        self.renderer.print_toolbar(self.toolbar())

    def _cmd_temp(self, raw_args: str) -> None:
        arg = raw_args.strip()
        if not arg:
            self.renderer.info(f"temperature: {self.temperature:g}")
            return
        try:
            value = float(arg)
        except ValueError:
            self.renderer.error(f"invalid temperature: {arg!r} (expected a number 0.0-2.0)")
            return
        if value < 0.0 or value > 2.0:
            self.renderer.error("temperature must be between 0.0 and 2.0")
            return
        self.temperature = value
        self.session.temperature = value
        if self.persist:
            self._autosave()
        self.renderer.notice(f"Temperature set to {value:g}", style="green")

    def _cmd_stats(self) -> None:
        self.session.recompute_stats()
        info = self.session.stats
        ctx = self.toolbar().context_tokens
        self.renderer.info(
            f"session: {self.session.id}  turns: {info.get('turns', 0)}  "
            f"messages: {info.get('messages', 0)}  context: {ctx} tok"
        )
        self.renderer.info(
            f"tokens: {info.get('prompt_tokens', 0)} in / "
            f"{info.get('completion_tokens', 0)} out / {info.get('total_tokens', 0)} total  "
            f"generation time: {info.get('duration_s', 0)}s"
        )
        last = self.last_stats
        if last is not None:
            self.renderer.info(
                f"last turn: {last.prompt_tokens} in / {last.completion_tokens} out · "
                f"{last.duration_s:.2f}s · {last.tokens_per_second:.1f} tok/s · "
                f"model={last.model} · backend={last.backend}"
                + (" (demo)" if last.demo else "")
                + (" [cancelled]" if last.cancelled else "")
            )
        else:
            self.renderer.info("last turn: none")
        self.renderer.info(
            f"model: {self.model}  mode: {self.mode}  temperature: {self.temperature:g}  "
            f"backend: {self.backend_label}"
        )

    def _cmd_export(self, raw_args: str) -> None:
        parts = split_args(raw_args)
        if not parts:
            self.renderer.error("usage: /export <path.md|path.json> [md|json]")
            return
        path = os.path.expanduser(parts[0])
        fmt = parts[1] if len(parts) > 1 else None
        try:
            written = export_transcript(self.session, path, fmt)
        except (OSError, ValueError) as exc:
            self.renderer.error(f"export failed: {exc}")
            return
        self.renderer.notice(f"Exported transcript to {written}", style="green")

    def close(self) -> None:
        try:
            self.backend.close()
        except Exception:
            pass


_MAX_TITLE_LEN = 80
