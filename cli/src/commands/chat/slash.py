"""Slash command metadata, parsing and completion."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, List, Optional, Sequence, Tuple

from .backend import MODEL_SUGGESTIONS
from .types import CHAT_MODES


@dataclass(frozen=True)
class SlashCommand:
    name: str
    args_hint: str
    summary: str
    aliases: Tuple[str, ...] = ()

    @property
    def usage(self) -> str:
        return f"/{self.name}"


SLASH_COMMANDS: Tuple[SlashCommand, ...] = (
    SlashCommand("help", "[command]", "Show slash command help", ("?",)),
    SlashCommand("model", "[name]", "Show or change the active model"),
    SlashCommand("clear", "", "Clear the current conversation (keeps system prompt)"),
    SlashCommand("save", "[title]", "Save the current session and optionally retitle it"),
    SlashCommand("load", "<id|title>", "Load a saved session", ("open",)),
    SlashCommand("sessions", "", "List saved sessions (alias: /list)", ("list",)),
    SlashCommand("system", "[text]", "Show or set the system prompt"),
    SlashCommand("temp", "[0.0-2.0]", "Show or set sampling temperature"),
    SlashCommand("stats", "", "Show token, speed and context statistics"),
    SlashCommand("export", "<path.md|path.json> [md|json]", "Export transcript as Markdown or JSON"),
    SlashCommand("quit", "", "Exit the REPL", ("exit",)),
)

_COMMAND_INDEX = {cmd.name: cmd for cmd in SLASH_COMMANDS}
for _cmd in SLASH_COMMANDS:
    for _alias in _cmd.aliases:
        _COMMAND_INDEX.setdefault(_alias, _cmd)


def all_commands() -> Tuple[SlashCommand, ...]:
    return SLASH_COMMANDS


def command_names() -> List[str]:
    return [f"/{cmd.name}" for cmd in SLASH_COMMANDS]


def resolve_command(token: str) -> Optional[SlashCommand]:
    name = token.lstrip("/").strip().lower()
    return _COMMAND_INDEX.get(name)


def is_slash_line(line: str) -> bool:
    return line.lstrip().startswith("/")


def parse_slash(line: str) -> Tuple[Optional[SlashCommand], str, str]:
    """Return ``(command, raw_args, normalized_name)`` for a slash line.

    Unknown commands yield ``(None, raw_args, name)``.  Arguments are kept as
    a single string so free-text commands like ``/system`` preserve spacing.
    """
    stripped = line.strip()
    if not stripped.startswith("/"):
        return None, "", ""
    body = stripped[1:]
    if not body:
        return None, "", ""
    parts = body.split(None, 1)
    name = parts[0].lower()
    raw_args = parts[1].strip() if len(parts) > 1 else ""
    cmd = _COMMAND_INDEX.get(name)
    return cmd, raw_args, name


def _unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        return value[1:-1]
    return value


def split_args(raw: str) -> List[str]:
    """Split arguments on whitespace, respecting simple single/double quotes."""
    tokens: List[str] = []
    current: List[str] = []
    quote: Optional[str] = None
    escaped = False
    for ch in raw:
        if escaped:
            current.append(ch)
            escaped = False
            continue
        if ch == "\\" and quote != "'":
            escaped = True
            continue
        if quote:
            if ch == quote:
                quote = None
            else:
                current.append(ch)
            continue
        if ch in ("'", '"'):
            quote = ch
            continue
        if ch.isspace():
            if current:
                tokens.append("".join(current))
                current = []
            continue
        current.append(ch)
    if current:
        tokens.append("".join(current))
    return tokens


def _common_prefix(values: Sequence[str]) -> str:
    if not values:
        return ""
    prefix = values[0]
    for value in values[1:]:
        while not value.startswith(prefix):
            prefix = prefix[:-1]
            if not prefix:
                return ""
    return prefix


class SlashCompleter:
    """Produce completion candidates for slash commands and their arguments."""

    def __init__(self, session_ids: Optional[Iterable[str]] = None) -> None:
        self.session_ids: List[str] = list(session_ids or [])
        self.models: List[str] = list(MODEL_SUGGESTIONS)

    def set_sessions(self, session_ids: Iterable[str]) -> None:
        self.session_ids = list(session_ids)

    def candidates(self, text: str) -> List[str]:
        if not text.startswith("/"):
            return []
        if " " not in text:
            prefix = text.lower()
            matches = [name for name in command_names() if name.startswith(prefix)]
            # Allow alias completion to canonical commands.
            for cmd in SLASH_COMMANDS:
                for alias in cmd.aliases:
                    alias_name = "/" + alias
                    if alias_name.startswith(prefix) and f"/{cmd.name}" not in matches:
                        matches.append(f"/{cmd.name}")
            return sorted(set(matches))
        head, _, tail = text.partition(" ")
        cmd = resolve_command(head)
        if cmd is None:
            return []
        arg_prefix = tail.lstrip()
        if cmd.name == "model":
            options = list(dict.fromkeys(self.models + list(MODEL_SUGGESTIONS)))
            return [f"/model {opt}" for opt in options if opt.startswith(arg_prefix)]
        if cmd.name == "load":
            return [
                f"/load {sid}" for sid in self.session_ids if sid.startswith(arg_prefix)
            ]
        if cmd.name == "temp":
            options = ["0.0", "0.2", "0.5", "0.7", "1.0", "1.2"]
            return [f"/temp {opt}" for opt in options if opt.startswith(arg_prefix)]
        if cmd.name == "export":
            if arg_prefix.endswith(" "):
                return [f"/export {arg_prefix}{fmt}" for fmt in ("md", "json")]
            return ["/export transcript.md", "/export transcript.json"]
        if cmd.name == "help":
            return [f"/help {c.name}" for c in SLASH_COMMANDS if c.name.startswith(arg_prefix)]
        return []

    def complete(self, text: str, state: int) -> Optional[str]:
        matches = self.candidates(text)
        if state < len(matches):
            return matches[state]
        return None

    def common_prefix(self, text: str) -> str:
        return _common_prefix(self.candidates(text))
