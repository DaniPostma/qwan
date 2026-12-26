"""QWAN chat and one-shot run REPL.

Public surface
--------------

``run_main(argv)`` / ``run_once(prompt, config)``
    One-shot ``qwan run`` mode with streaming output and optional transcript
    export.
``chat_main(argv)`` / ``chat_command(argv)``
    Interactive ``qwan chat`` REPL (Textual app when available on a TTY,
    otherwise the plain terminal REPL).
``ChatEngine``, ``ChatConfig``, ``SessionStore``, ``Session``
    Programmatic API for embedding the REPL or driving it from tests.
``StdioJsonlBackend``, ``LocalEchoBackend``, ``BackendAdapter``
    Backend adapters.  The local echo backend is a deterministic demo used
    whenever no native local runtime is available, and is always labelled.
``add_run_parser`` / ``add_chat_parser``
    Helpers for the integrator's ``qwan_cli.main`` argparse dispatcher.
"""

from __future__ import annotations

__version__ = "1.0.0"

from .backend import (
    BackendAdapter,
    BackendChunk,
    BackendUnavailable,
    DEMO_BANNER,
    LocalEchoBackend,
    MODEL_SUGGESTIONS,
    ResolvedBackend,
    STDIO_PROTOCOL,
    StdioJsonlBackend,
    detect_runtime,
    parse_runtime_command,
    resolve_backend,
)
from .cli import (
    add_chat_parser,
    add_run_parser,
    build_parser,
    chat_command,
    chat_main,
    run_command,
    run_main,
    run_once,
)
from .engine import ChatEngine, SlashOutcome
from .plain_repl import run_plain_chat
from .render import RICH_AVAILABLE, Renderer, StreamResult
from .sessions import (
    Session,
    SessionStore,
    export_json,
    export_markdown,
    export_transcript,
)
from .slash import (
    SLASH_COMMANDS,
    SlashCommand,
    SlashCompleter,
    all_commands,
    command_names,
    is_slash_line,
    parse_slash,
    resolve_command,
)
from .types import (
    CHAT_MODES,
    ChatConfig,
    DEFAULT_MODEL,
    DEFAULT_SYSTEM,
    GenerationStats,
    Message,
    SESSION_VERSION,
    ToolbarState,
    estimate_tokens,
    utc_timestamp,
)
from .app import TEXTUAL_AVAILABLE, ChatTextualApp, launch_textual, textual_available

__all__ = [
    "BackendAdapter",
    "BackendChunk",
    "BackendUnavailable",
    "CHAT_MODES",
    "ChatConfig",
    "ChatEngine",
    "ChatTextualApp",
    "DEFAULT_MODEL",
    "DEFAULT_SYSTEM",
    "DEMO_BANNER",
    "GenerationStats",
    "LocalEchoBackend",
    "MODEL_SUGGESTIONS",
    "Message",
    "RICH_AVAILABLE",
    "Renderer",
    "ResolvedBackend",
    "SESSION_VERSION",
    "SLASH_COMMANDS",
    "STDIO_PROTOCOL",
    "Session",
    "SessionStore",
    "SlashCommand",
    "SlashCompleter",
    "SlashOutcome",
    "StdioJsonlBackend",
    "StreamResult",
    "TEXTUAL_AVAILABLE",
    "ToolbarState",
    "__version__",
    "add_chat_parser",
    "add_run_parser",
    "all_commands",
    "build_parser",
    "chat_command",
    "chat_main",
    "command_names",
    "detect_runtime",
    "estimate_tokens",
    "export_json",
    "export_markdown",
    "export_transcript",
    "is_slash_line",
    "launch_textual",
    "parse_runtime_command",
    "parse_slash",
    "resolve_backend",
    "resolve_command",
    "run_command",
    "run_main",
    "run_once",
    "run_plain_chat",
    "textual_available",
    "utc_timestamp",
]
