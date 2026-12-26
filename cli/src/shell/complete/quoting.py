"""Shell-safe quoting helpers for generated completions.

Completion values are stored unquoted in the completion model.  Exactly one
layer (the shell generator, the completion callback protocol, or the caller)
must quote them.  These helpers implement conservative quoting for POSIX
shells, bash/zsh, fish, and PowerShell so that values containing spaces,
quotes, command substitutions, globs, or newlines cannot be interpreted as
shell syntax.
"""

from __future__ import annotations

import re

SAFE_POSIX_RE = re.compile(r"^[A-Za-z0-9_@%+=:,./-]+$")
SAFE_POWERSHELL_RE = re.compile(r"^[A-Za-z0-9_@%+=:,./\\-]+$")


class QuotingError(ValueError):
    """Raised when a value cannot be safely represented for a shell."""


def normalize_shell(shell: str) -> str:
    name = (shell or "").strip().lower()
    aliases = {
        "sh": "bash",
        "bourn": "bash",
        "bash": "bash",
        "zsh": "zsh",
        "fish": "fish",
        "powershell": "powershell",
        "pwsh": "powershell",
        "ps": "powershell",
        "ps1": "powershell",
    }
    if name in aliases:
        return aliases[name]
    raise ValueError(f"unsupported shell: {shell!r}")


def _contains_newline(value: str) -> bool:
    return "\n" in value or "\r" in value or "\x00" in value


def quote_posix(value: str) -> str:
    """Quote a value for bash/zsh/POSIX shells using single quotes."""
    value = str(value)
    if "\x00" in value:
        raise QuotingError("NUL byte cannot be passed to a shell")
    if value == "":
        return "''"
    if SAFE_POSIX_RE.match(value):
        return value
    return "'" + value.replace("'", "'\"'\"'") + "'"


def quote_bash(value: str) -> str:
    return quote_posix(value)


def quote_zsh(value: str) -> str:
    return quote_posix(value)


def quote_fish(value: str) -> str:
    """Quote a value for fish.

    Fish single-quoted strings use backslash escapes for ``'`` and ``\\``;
    unlike POSIX shells, a backslash inside single quotes is meaningful.
    """
    value = str(value)
    if "\x00" in value:
        raise QuotingError("NUL byte cannot be passed to a shell")
    if value == "":
        return "''"
    if SAFE_POSIX_RE.match(value):
        return value
    escaped = value.replace("\\", "\\\\").replace("'", "\\'")
    return "'" + escaped + "'"


def quote_powershell(value: str) -> str:
    """Quote a value for PowerShell using a single-quoted literal string."""
    value = str(value)
    if "\x00" in value:
        raise QuotingError("NUL byte cannot be passed to a shell")
    if value == "":
        return "''"
    if SAFE_POWERSHELL_RE.match(value) and "'" not in value:
        return value
    return "'" + value.replace("'", "''") + "'"


def quote_for_shell(shell: str, value: str) -> str:
    normalized = normalize_shell(shell)
    if normalized in ("bash", "zsh"):
        return quote_posix(value)
    if normalized == "fish":
        return quote_fish(value)
    return quote_powershell(value)


def quote_wordlist(shell: str, values: list[str] | tuple[str, ...]) -> str:
    return " ".join(quote_for_shell(shell, value) for value in values)


def sanitize_description(text: str) -> str:
    """Make a description safe for a single-line tab-separated protocol."""
    return (
        str(text or "")
        .replace("\t", " ")
        .replace("\r", " ")
        .replace("\n", " ")
        .replace("\x00", "")
    )


def format_candidate_line(value: str, description: str = "", kind: str = "value") -> str:
    """Encode one candidate for the ``__complete`` callback protocol.

    The protocol is one line per candidate with three tab-separated fields:
    raw value, sanitised description, kind.  Values containing newlines are
    skipped because no supported shell completion protocol can carry them
    reliably.
    """
    value = str(value)
    if _contains_newline(value) or "\t" in value:
        return ""
    return "\t".join((value, sanitize_description(description), sanitize_description(kind)))


def parse_candidate_line(line: str) -> tuple[str, str, str] | None:
    line = line.rstrip("\r\n")
    if not line:
        return None
    parts = line.split("\t")
    value = parts[0]
    if value == "":
        return None
    description = parts[1] if len(parts) > 1 else ""
    kind = parts[2] if len(parts) > 2 else "value"
    return value, description, kind


# Shell script snippet helpers.  Generators embed these snippets instead of
# interpolating arbitrary values into scripts.
BASH_QUOTE_SNIPPET = r'''__qwan_quote() {
    printf '%q' "$1"
}'''

ZSH_ESCAPE_SNIPPET = r'''__qwan_escape_colon() {
    local s="$1"
    print -r -- "${s//:/\\:}"
}'''

FISH_QUOTE_SNIPPET = r'''function __qwan_quote
    string escape -- $argv[1]
end'''

POWERSHELL_QUOTE_SNIPPET = r'''function __QwanQuote {
    param([string]$Value)
    if ($Value -match "^[A-Za-z0-9_@%+=:,./\\-]+$") { return $Value }
    return "'" + ($Value -replace "'", "''") + "'"
}'''
