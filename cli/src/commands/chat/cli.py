"""CLI entry points for ``qwan run`` (one-shot) and ``qwan chat`` (REPL)."""

from __future__ import annotations

import argparse
import os
import sys
from typing import List, Optional, Sequence

from .app import launch_textual, textual_available
from .backend import (
    DEMO_BANNER,
    LocalEchoBackend,
    parse_runtime_command,
    resolve_backend,
)
from .engine import ChatEngine
from .input_editor import READLINE_AVAILABLE
from .plain_repl import run_plain_chat
from .render import RICH_AVAILABLE, Renderer
from .sessions import SessionStore, export_transcript
from .types import (
    CHAT_MODES,
    ChatConfig,
    DEFAULT_MODEL,
    DEFAULT_SYSTEM,
)


def _env_model() -> str:
    return os.environ.get("QWAN_CHAT_MODEL") or os.environ.get("QWAN_MODEL") or DEFAULT_MODEL


def _add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--model",
        "-m",
        default=_env_model(),
        help=f"model name shown to the backend and toolbar (default: {_env_model()})",
    )
    parser.add_argument(
        "--system",
        "-s",
        default=DEFAULT_SYSTEM,
        help="system prompt",
    )
    parser.add_argument(
        "--temp",
        "--temperature",
        dest="temp",
        type=float,
        default=0.7,
        help="sampling temperature 0.0-2.0 (default: 0.7)",
    )
    parser.add_argument(
        "--mode",
        choices=CHAT_MODES,
        default="chat",
        help="conversation mode (default: chat)",
    )
    parser.add_argument(
        "--backend",
        choices=("auto", "echo", "stdio"),
        default="auto",
        help="backend adapter: auto (native if found, else demo), echo (labelled demo), stdio (JSONL runtime)",
    )
    parser.add_argument(
        "--runtime",
        default=None,
        help="local runtime command for the stdio JSONL adapter (or set QWAN_CHAT_RUNTIME)",
    )
    parser.add_argument(
        "--store",
        default=None,
        help="session store directory (default: $QWAN_HOME/chat or ~/.qwan/chat)",
    )
    parser.add_argument(
        "--session",
        default=None,
        help="session id to create/load",
    )
    parser.add_argument(
        "--plain",
        "--no-tui",
        dest="plain",
        action="store_true",
        help="disable Textual/Rich formatting and ANSI output",
    )
    parser.add_argument(
        "--no-color",
        action="store_true",
        help="keep Rich layout but disable colour",
    )
    parser.add_argument(
        "--no-stream",
        action="store_true",
        help="ask the demo backend to yield whole responses instead of token chunks",
    )
    parser.add_argument(
        "--max-tokens",
        type=int,
        default=1024,
        help="maximum tokens requested from the backend (default: 1024)",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=120.0,
        help="stdio runtime timeout in seconds (default: 120)",
    )
    parser.add_argument(
        "--no-banner",
        action="store_true",
        help="suppress the startup banner",
    )


def add_run_parser(subparsers: argparse._SubParsersAction) -> argparse.ArgumentParser:
    parser = subparsers.add_parser(
        "run",
        help="run one prompt through a local backend and stream the response",
    )
    _add_common(parser)
    parser.add_argument(
        "prompt",
        nargs="*",
        help="prompt text (reads stdin when omitted)",
    )
    parser.add_argument(
        "--save",
        action="store_true",
        help="save the one-shot conversation as a session",
    )
    parser.add_argument(
        "--no-save",
        action="store_true",
        help="do not persist even when --session is given",
    )
    parser.add_argument(
        "--export",
        default=None,
        metavar="PATH",
        help="write the one-shot transcript (.md or .json)",
    )
    parser.add_argument(
        "--quiet-stats",
        action="store_true",
        help="hide the token/tok-s statistics line",
    )
    parser.set_defaults(_chat_handler="run")
    return parser


def add_chat_parser(subparsers: argparse._SubParsersAction) -> argparse.ArgumentParser:
    parser = subparsers.add_parser(
        "chat",
        help="start an interactive streaming chat REPL",
    )
    _add_common(parser)
    parser.add_argument(
        "--continue",
        dest="continue_latest",
        action="store_true",
        help="resume the most recently updated saved session",
    )
    parser.add_argument(
        "--no-save",
        action="store_true",
        help="do not persist sessions or history",
    )
    parser.add_argument(
        "--export",
        default=None,
        metavar="PATH",
        help="export the session transcript on exit (.md or .json)",
    )
    parser.add_argument(
        "--textual",
        action="store_true",
        help="prefer the Textual app even if auto-detection would pick plain mode",
    )
    parser.add_argument(
        "--demo-delay",
        type=float,
        default=0.0,
        help=argparse.SUPPRESS,
    )
    parser.set_defaults(_chat_handler="chat")
    return parser


def build_parser(prog: str = "qwan") -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=prog,
        description="QWAN local chat/run REPL (no network, no external services)",
    )
    sub = parser.add_subparsers(dest="command")
    add_run_parser(sub)
    add_chat_parser(sub)
    return parser


def _config_from_args(args: argparse.Namespace, *, is_run: bool) -> ChatConfig:
    runtime = parse_runtime_command(args.runtime) if getattr(args, "runtime", None) else None
    temperature = float(getattr(args, "temp", 0.7))
    temperature = max(0.0, min(2.0, temperature))
    demo_delay = float(getattr(args, "demo_delay", 0.0) or 0.0)
    return ChatConfig(
        model=(getattr(args, "model", None) or _env_model()).strip() or DEFAULT_MODEL,
        system=getattr(args, "system", DEFAULT_SYSTEM) or "",
        temperature=temperature,
        mode=getattr(args, "mode", "chat"),
        max_context=4096,
        backend_kind=getattr(args, "backend", "auto"),
        runtime_command=runtime,
        store_dir=getattr(args, "store", None),
        plain=bool(getattr(args, "plain", False)),
        no_color=bool(getattr(args, "no_color", False)),
        use_tui=not bool(getattr(args, "plain", False)),
        save_session=bool(getattr(args, "save", False)),
        session_id=getattr(args, "session", None),
        continue_latest=bool(getattr(args, "continue_latest", False)),
        export_path=getattr(args, "export", None),
        max_tokens=max(1, int(getattr(args, "max_tokens", 1024) or 1024)),
        timeout_s=max(1.0, float(getattr(args, "timeout", 120.0) or 120.0)),
        demo_delay_s=max(0.0, demo_delay),
        token_stream=not bool(getattr(args, "no_stream", False)),
    )


def _read_prompt_text(args: argparse.Namespace) -> Optional[str]:
    parts = list(getattr(args, "prompt", None) or [])
    if parts:
        return " ".join(parts).strip()
    if sys.stdin is None:
        return None
    if getattr(sys.stdin, "isatty", lambda: False)():
        return None
    return sys.stdin.read().strip()


def _print_engine_banner(engine: ChatEngine, renderer: Renderer, *, show_banner: bool) -> None:
    if show_banner:
        renderer.banner(
            engine.config,
            engine.backend_label,
            is_demo=engine.is_demo,
            notice=engine.notice,
            headline="QWAN chat",
        )
    else:
        renderer.print_toolbar(engine.toolbar())
        if engine.notice:
            renderer.notice(engine.notice)
        elif engine.is_demo:
            renderer.notice(DEMO_BANNER)


def run_once(
    prompt: str,
    config: Optional[ChatConfig] = None,
    *,
    show_banner: bool = True,
    quiet_stats: bool = False,
) -> int:
    """Run one prompt, stream the reply and return an exit code."""
    cfg = config or ChatConfig()
    renderer = Renderer(plain=cfg.plain, no_color=cfg.no_color)
    if quiet_stats:
        renderer.print_stats = lambda stats: None  # type: ignore[assignment]
    # One-shot sessions persist only when explicitly requested.
    persist = bool(cfg.save_session)
    store = SessionStore(cfg.store_dir)
    engine = ChatEngine(cfg, store=store, renderer=renderer, persist=persist)
    try:
        _print_engine_banner(engine, renderer, show_banner=show_banner)
        result = engine.generate(prompt)
        if cfg.export_path:
            try:
                written = export_transcript(engine.session, cfg.export_path)
                renderer.notice(f"Exported transcript to {written}", style="green")
            except (OSError, ValueError) as exc:
                renderer.error(f"export failed: {exc}")
                return 1
        if result.error:
            return 1
        if result.cancelled:
            return 130
        return 0
    except KeyboardInterrupt:
        try:
            engine.backend.cancel()
        except Exception:
            pass
        renderer.notice("cancelled.", style="yellow")
        return 130
    except Exception as exc:
        renderer.error(str(exc))
        return 1
    finally:
        try:
            engine.close()
        except Exception:
            pass


def run_main(argv: Optional[Sequence[str]] = None, prog: str = "qwan run") -> int:
    parser = argparse.ArgumentParser(prog=prog, description="Run one local chat prompt")
    _add_common(parser)
    parser.add_argument("prompt", nargs="*", help="prompt text (reads stdin when omitted)")
    parser.add_argument("--save", action="store_true", help="save the one-shot session")
    parser.add_argument(
        "--no-save", action="store_true", help="accepted for symmetry; one-shot is ephemeral by default"
    )
    parser.add_argument("--export", default=None, metavar="PATH", help="export transcript (.md or .json)")
    parser.add_argument("--quiet-stats", action="store_true", help="hide the stats line")
    try:
        args = parser.parse_args(list(argv) if argv is not None else None)
    except SystemExit as exc:
        return int(exc.code or 0)
    prompt = _read_prompt_text(args)
    if not prompt:
        print("error: no prompt given (pass text or pipe stdin)", file=sys.stderr)
        return 2
    config = _config_from_args(args, is_run=True)
    return run_once(
        prompt,
        config,
        show_banner=False,
        quiet_stats=bool(args.quiet_stats),
    )


def chat_main(argv: Optional[Sequence[str]] = None, prog: str = "qwan chat") -> int:
    parser = argparse.ArgumentParser(prog=prog, description="Interactive local chat REPL")
    _add_common(parser)
    parser.add_argument(
        "--continue",
        dest="continue_latest",
        action="store_true",
        help="resume the most recently updated saved session",
    )
    parser.add_argument("--no-save", action="store_true", help="do not persist sessions/history")
    parser.add_argument("--export", default=None, metavar="PATH", help="export transcript on exit")
    parser.add_argument("--textual", action="store_true", help="prefer the Textual UI when available")
    parser.add_argument("--demo-delay", type=float, default=0.0, help=argparse.SUPPRESS)
    try:
        args = parser.parse_args(list(argv) if argv is not None else None)
    except SystemExit as exc:
        return int(exc.code or 0)

    config = _config_from_args(args, is_run=False)
    store = SessionStore(config.store_dir)
    persist = not bool(args.no_save)
    renderer = Renderer(plain=config.plain, no_color=config.no_color)
    engine = ChatEngine(config, store=store, renderer=renderer, persist=persist)
    show_banner = not bool(args.no_banner)
    stdin_tty = bool(getattr(sys.stdin, "isatty", lambda: False)())
    stdout_tty = bool(getattr(sys.stdout, "isatty", lambda: False)())

    used_textual = False
    exit_code = 0
    want_tui = (
        not config.plain
        and stdin_tty
        and stdout_tty
        and (args.textual or textual_available())
        and textual_available()
    )
    if want_tui:
        try:
            code = launch_textual(engine, show_banner=show_banner)
            if code is not None:
                used_textual = True
                exit_code = code
        except Exception as exc:
            # Fall back to the plain REPL, preserving the session state.
            engine.renderer = renderer
            renderer.notice(f"Textual UI unavailable ({exc}); using plain REPL.")
    if not used_textual:
        exit_code = run_plain_chat(engine, show_banner=show_banner)

    if config.export_path:
        # Persist first so exported metadata is current.
        try:
            if persist and engine.session.messages:
                engine.save_session()
            written = export_transcript(engine.session, config.export_path)
            renderer.notice(f"Exported transcript to {written}", style="green")
        except (OSError, ValueError) as exc:
            renderer.error(f"export failed: {exc}")
            if exit_code == 0:
                exit_code = 1
    return exit_code


# Convenient aliases for integrators wiring qwan_cli.main.
def run_command(argv: Optional[Sequence[str]] = None) -> int:
    return run_main(argv)


def chat_command(argv: Optional[Sequence[str]] = None) -> int:
    return chat_main(argv)


__all__ = [
    "add_chat_parser",
    "add_run_parser",
    "build_parser",
    "chat_command",
    "chat_main",
    "run_command",
    "run_main",
    "run_once",
]
