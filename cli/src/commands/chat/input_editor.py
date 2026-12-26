"""Line editing, multiline input, slash completion and persistent history."""

from __future__ import annotations

import sys
from typing import List, Optional

from .sessions import SessionStore
from .slash import SlashCompleter

try:  # readline is optional on some minimal platforms
    import readline  # type: ignore

    READLINE_AVAILABLE = True
except Exception:  # pragma: no cover
    readline = None  # type: ignore[assignment]
    READLINE_AVAILABLE = False


def _count_fences(text: str) -> int:
    return text.count("```")


class InputEditor:
    """Reads prompts with history, Tab completion and multiline support."""

    def __init__(
        self,
        store: SessionStore,
        completer: Optional[SlashCompleter] = None,
        *,
        prompt: str = "you> ",
        continuation_prompt: str = "...> ",
        multiline: bool = True,
    ) -> None:
        self.store = store
        self.completer = completer or SlashCompleter()
        self.prompt = prompt
        self.continuation_prompt = continuation_prompt
        self.multiline = multiline
        self.history: List[str] = []
        self._readline_ready = False
        self.stdin_tty = bool(getattr(sys.stdin, "isatty", lambda: False)())
        self.stdout_tty = bool(getattr(sys.stdout, "isatty", lambda: False)())

    # ------------------------------------------------------------- readline glue
    def configure(self) -> None:
        self.history = self.store.load_history()
        if not (READLINE_AVAILABLE and self.stdin_tty and self.stdout_tty):
            return
        try:
            readline.set_completer_delims("")
            readline.set_completer(self._complete)
            readline.parse_and_bind("tab: complete")
            readline.parse_and_bind("set show-all-if-ambiguous on")
            readline.parse_and_bind("set completion-ignore-case on")
            readline.clear_history()
            for entry in self.history[-500:]:
                readline.add_history(entry.replace("\n", "\\n"))
            self._readline_ready = True
        except Exception:
            self._readline_ready = False

    def _complete(self, text: str, state: int) -> Optional[str]:
        try:
            return self.completer.complete(text, state)
        except Exception:
            return None

    def refresh_sessions(self) -> None:
        try:
            self.completer.set_sessions(
                [str(item["id"]) for item in self.store.list_sessions()]
            )
        except Exception:
            pass

    # -------------------------------------------------------------------- input
    def read(self) -> str:
        """Read one logical prompt, joining continuation lines when needed."""
        lines: List[str] = []
        while True:
            active_prompt = self.prompt if not lines else self.continuation_prompt
            if self.stdin_tty:
                line = input(active_prompt)
            else:
                raw = sys.stdin.readline()
                if raw == "":
                    if lines:
                        break
                    raise EOFError
                line = raw.rstrip("\r\n")
            if not self.multiline:
                lines.append(line)
                return "\n".join(lines)
            escaped_continuation = line.endswith("\\") and not line.endswith("\\\\")
            if escaped_continuation:
                lines.append(line[:-1])
                continue
            lines.append(line)
            joined = "\n".join(lines)
            if _count_fences(joined) % 2 == 1:
                # Wait for the closing code fence.
                continue
            return joined

    def record(self, text: str) -> None:
        text = text.strip()
        if not text:
            return
        self.store.append_history(text)
        if self._readline_ready:
            try:
                readline.add_history(text.replace("\n", "\\n"))
            except Exception:
                pass
        self.history.append(text)

    def clear_history(self) -> None:
        self.history.clear()
        self.store.clear_history_file()
        if self._readline_ready:
            try:
                readline.clear_history()
            except Exception:
                pass
