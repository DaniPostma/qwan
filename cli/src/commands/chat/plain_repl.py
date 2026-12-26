"""Plain-terminal interactive REPL (no Textual required)."""

from __future__ import annotations

import sys
from typing import Optional, TextIO

from .engine import ChatEngine
from .input_editor import InputEditor
from .slash import SlashCompleter


def make_editor(engine: ChatEngine) -> InputEditor:
    completer = SlashCompleter()
    editor = InputEditor(engine.store, completer)
    editor.configure()
    editor.refresh_sessions()
    return editor


def run_plain_chat(
    engine: ChatEngine,
    *,
    show_banner: bool = True,
    out: Optional[TextIO] = None,
) -> int:
    """Run the blocking plain-text chat loop.

    Returns process exit code: 0 for normal EOF/quit, 130 for a double
    Ctrl-C exit at the prompt.
    """
    renderer = engine.renderer
    editor = make_editor(engine)
    interactive = editor.stdin_tty and editor.stdout_tty
    if show_banner:
        renderer.banner(
            engine.config,
            engine.backend_label,
            is_demo=engine.is_demo,
            notice=engine.notice,
            headline="QWAN chat (plain mode)",
        )
        renderer.print_toolbar(engine.toolbar())

    consecutive_interrupts = 0
    exit_code = 0
    while True:
        try:
            line = editor.read()
        except EOFError:
            if interactive:
                renderer.notice("")
            break
        except KeyboardInterrupt:
            consecutive_interrupts += 1
            if consecutive_interrupts >= 2:
                renderer.notice("")
                break
            renderer.notice(
                "Input cancelled. Press Ctrl-C again to quit, or type /quit."
            )
            continue
        consecutive_interrupts = 0
        if not line.strip():
            continue
        outcome = engine.execute_line(line)
        if outcome is not None:
            if outcome.quit:
                break
            editor.record(line)
            editor.refresh_sessions()
            continue
        editor.record(line)
        try:
            engine.generate(line)
        except KeyboardInterrupt:
            try:
                engine.backend.cancel()
            except Exception:
                pass
            renderer.notice("generation cancelled.", style="yellow")
        except Exception as exc:  # keep the REPL alive on backend failures
            renderer.error(f"generation failed: {exc}")
        editor.refresh_sessions()
        if interactive:
            renderer.print_toolbar(engine.toolbar())
    try:
        engine.close()
    except Exception:
        pass
    return exit_code
