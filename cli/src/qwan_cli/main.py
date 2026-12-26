"""Composition root and command dispatcher for the QWAN CLI.

This module is intentionally stdlib-only at import time.  Rich, Textual and
the landed feature packages (``commands``, ``shell``, ``studio``, ``project``,
``platform``) are imported lazily by the individual command adapters so that
``qwan --help``, ``qwan version`` and error paths work even in a minimal
environment.  A missing Rich/Textual dependency is reported as
``E_TUI_UNAVAILABLE`` (exit 12) with an actionable install hint instead of a
raw traceback.
"""

from __future__ import annotations

import contextlib
import difflib
import importlib.metadata
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import textwrap
import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Sequence, TextIO

from .version import (
    CLI_NAME,
    PACKAGE_NAME,
    PLUGIN_API_VERSION,
    SCHEMA_VERSION,
    __version__,
)


# ---------------------------------------------------------------------------
# Diagnostics / error model
# ---------------------------------------------------------------------------


@dataclass
class CliError(Exception):
    """A normalized CLI error with a stable code and exit class."""

    code: str
    message: str
    exit_code: int = 1
    retryable: bool = False
    hints: tuple[str, ...] = ()
    hint: str | None = None
    detail: Any = None
    command: str | None = None

    def __str__(self) -> str:  # pragma: no cover - convenience only
        return f"{self.code}: {self.message}"


@dataclass
class Invocation:
    canonical: str
    invoked: str
    rest: list[str]
    mode: str
    no_color: bool
    raw: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Command catalog
# ---------------------------------------------------------------------------

COMMAND_ORDER: tuple[str, ...] = (
    "init",
    "new",
    "compile",
    "train",
    "run",
    "chat",
    "inspect",
    "doctor",
    "install",
    "update",
    "serve",
    "bench",
    "config",
    "ls",
    "info",
    "rm",
    "models",
    "pack",
    "unpack",
    "studio",
    "help",
    "completions",
    "uninstall",
    "version",
    "plugins",
)

ALIASES: dict[str, str] = {
    "build": "compile",
    "c": "compile",
    "fit": "train",
    "infer": "run",
    "predict": "run",
    "repl": "chat",
    "i": "inspect",
    "diag": "doctor",
    "add": "install",
    "upgrade": "update",
    "server": "serve",
    "benchmark": "bench",
    "cfg": "config",
    "list": "ls",
    "remove": "rm",
    "del": "rm",
    "bundle": "pack",
    "extract": "unpack",
    "ui": "studio",
    "tui": "studio",
    "plugin": "plugins",
    "?": "help",
    "completion": "completions",
}

EXIT_CODES: tuple[tuple[int, str, str], ...] = (
    (0, "OK", "Command completed successfully."),
    (1, "FAILED", "Command ran but the operation failed."),
    (2, "USAGE", "Invalid command, flag, argument, value, or flag conflict."),
    (3, "CONFIG", "Missing or invalid configuration or project state."),
    (4, "NOT_FOUND", "Target, path, dataset, session or artifact not found."),
    (5, "CONFLICT", "Already exists, busy/locked, or duplicate name."),
    (6, "PERMISSION", "Filesystem or OS permission denied."),
    (7, "BACKEND", "Native tool/backend missing, incompatible or unsupported."),
    (8, "INTEGRITY", "Checksum, signature, manifest or format mismatch."),
    (9, "CANCELLED", "User cancellation or honored timeout."),
    (10, "TRANSPORT", "Local bind, network or transport failure."),
    (11, "PARTIAL", "Batch operation finished with failed/skipped items."),
    (12, "TUI_UNAVAILABLE", "Textual/Rich or an interactive terminal is unavailable."),
    (14, "PLATFORM", "Unsupported platform/architecture or terminal setup."),
    (130, "SIGNAL", "Interrupted by SIGINT (Ctrl-C)."),
)

PACK_COMMANDS = frozenset(
    {"create", "list", "ls", "inspect", "verify", "check", "view", "show", "extract", "sign"}
)
PACK_PLAIN_SUBCOMMANDS = frozenset({"create", "view", "show"})
BENCH_SUBCOMMANDS = frozenset({"run", "compare", "history", "export", "suites"})
BENCH_PLAIN_SUBCOMMANDS = frozenset({"run", "compare", "history", "suites"})
STUDIO_SUBVIEWS = frozenset({"settings", "explorer", "train", "graph"})
DIRECT_SHELLS: dict[str, str] = {
    "bash": "bash",
    "sh": "bash",
    "bourn": "bash",
    "bourne": "bash",
    "zsh": "zsh",
    "fish": "fish",
    "powershell": "powershell",
    "pwsh": "powershell",
    "ps": "powershell",
    "ps1": "powershell",
}
COMPLETION_COMMANDS = frozenset({"init", "script", "generate", "refresh", "__complete"})
HELP_FORMATS = frozenset(
    {"rich", "ansi", "plain", "text", "markdown", "md", "html", "roff", "man", "manpage"}
)

INSPECT_USAGE = """Usage: qwan inspect <target> [options]

Inspect local QWAN artifacts.

Targets:
  model [PATH]       Inspect a .qbin model in the TUI or print a report.
  tensors PATH       Inspect tensor directory, statistics and payloads.

Options:
  -h, --help         Show this help.

Run `qwan inspect model --help` or `qwan inspect tensors --help` for target options.
"""

VERSION_USAGE = """Usage: qwan version [--json] [--native]

Print QWAN CLI version, schema, Python runtime, terminal and optional native
tool information.

Options:
  --json       Emit machine-readable version data.
  --native     Probe local QWAN native binaries.
  -h, --help   Show this help.
"""


# ---------------------------------------------------------------------------
# Low-level helpers
# ---------------------------------------------------------------------------


def _is_tty(stream: Any) -> bool:
    isatty = getattr(stream, "isatty", None)
    if not callable(isatty):
        return False
    try:
        return bool(isatty())
    except Exception:
        return False


def _clean_message(message: Any) -> str:
    text = " ".join(str(message or "").split())
    if text.endswith("."):
        text = text[:-1].rstrip()
    return text or "unexpected error"


def _json_dumps(payload: Any) -> str:
    return json.dumps(payload, sort_keys=True, ensure_ascii=False, indent=2)


def _meta(start: float) -> dict[str, Any]:
    elapsed_ms = max(0, int(round((time.perf_counter() - start) * 1000)))
    return {
        "qwan_version": __version__,
        "elapsed_ms": elapsed_ms,
        "mode": "json",
        "profile": None,
    }


def _emit_success(command: str, data: Any, start: float, *, status: str = "ok") -> int:
    envelope = {
        "schema_version": SCHEMA_VERSION,
        "ok": status == "ok",
        "status": status,
        "command": command,
        "data": data,
        "diagnostics": [],
        "error": None,
        "meta": _meta(start),
    }
    sys.stdout.write(_json_dumps(envelope) + "\n")
    return 0


def _error_payload(exc: CliError) -> dict[str, Any]:
    hints = [str(item) for item in exc.hints if str(item)]
    hint = exc.hint or (hints[0] if hints else None)
    payload: dict[str, Any] = {
        "code": exc.code,
        "message": _clean_message(exc.message),
        "exit_code": int(exc.exit_code),
        "retryable": bool(exc.retryable),
        "hints": hints,
    }
    if hint:
        payload["hint"] = str(hint)
    if exc.detail is not None:
        payload["detail"] = exc.detail
    return payload


def _emit_error(
    exc: CliError,
    *,
    mode: str,
    command: str,
    start: float,
) -> int:
    error_payload = _error_payload(exc)
    if mode == "json":
        envelope = {
            "schema_version": SCHEMA_VERSION,
            "ok": False,
            "status": "error",
            "command": command or "qwan",
            "data": None,
            "diagnostics": [],
            "error": error_payload,
            "meta": _meta(start),
        }
        sys.stdout.write(_json_dumps(envelope) + "\n")
        return int(exc.exit_code)

    message = error_payload["message"]
    hints = error_payload["hints"]
    detail_raw = error_payload.get("detail")
    detail_text = ""
    if detail_raw is not None:
        if isinstance(detail_raw, (dict, list)):
            detail_text = json.dumps(detail_raw, sort_keys=True, ensure_ascii=False)
        else:
            detail_text = str(detail_raw)

    if mode == "plain" or not _is_tty(sys.stderr):
        lines = [f"error: {exc.code}: {message}"]
        for hint in hints:
            lines.append(f"hint: {hint}")
        if detail_text:
            lines.append(f"detail: {' '.join(detail_text.split())}")
        sys.stderr.write("\n".join(lines) + "\n")
        return int(exc.exit_code)

    title = f"qwan error: {exc.code} (exit {exc.exit_code})"
    body = [message]
    body.extend(f"hint: {hint}" for hint in hints)
    if detail_text:
        body.extend(f"detail: {line}" for line in detail_text.splitlines() or [""])
    sys.stderr.write(_ascii_box(title, body) + "\n")
    return int(exc.exit_code)


def _ascii_box(title: str, lines: Sequence[str], width: int = 78) -> str:
    width = max(40, width)
    inner = width - 4
    out = ["+" + "-" * (width - 2) + "+"]
    entries = [title, *lines]
    for entry in entries:
        chunks = textwrap.wrap(str(entry), width=inner) or [""]
        for chunk in chunks:
            out.append("| " + chunk.ljust(inner) + " |")
    out.append("+" + "-" * (width - 2) + "+")
    return "\n".join(out)


def _command_hint(raw: Sequence[str]) -> str:
    index = 0
    if index < len(raw):
        token = raw[index]
        if token in ("-h", "--help"):
            return "help"
        if token in ("-V", "--version"):
            return "version"
    while index < len(raw):
        token = raw[index]
        if token == "--":
            index += 1
            break
        if token in ("--json", "--plain", "--no-color", "-h", "--help", "-V", "--version"):
            index += 1
            continue
        if token.startswith("-") and token != "-":
            return "qwan"
        return ALIASES.get(token, token)
    if index < len(raw):
        token = raw[index]
        if not token.startswith("-"):
            return ALIASES.get(token, token)
    return "qwan"


def _mode_hint(raw: Sequence[str]) -> str:
    json_seen = False
    plain_seen = False
    for token in raw:
        if token == "--":
            break
        if token == "--json":
            json_seen = True
        elif token == "--plain":
            plain_seen = True
    if json_seen:
        return "json"
    if plain_seen:
        return "plain"
    return "human"


def _wants_help(tokens: Sequence[str]) -> bool:
    for token in tokens:
        if token == "--":
            break
        if token in ("-h", "--help"):
            return True
    return False


def _has_option(tokens: Sequence[str], option: str) -> bool:
    for token in tokens:
        if token == "--":
            break
        if token == option or token.startswith(option + "="):
            return True
    return False


def _insert_before_double_dash(tokens: Sequence[str], extra: Sequence[str]) -> list[str]:
    items = list(tokens)
    if not extra:
        return items
    try:
        index = items.index("--")
    except ValueError:
        return [*items, *extra]
    return [*items[:index], *extra, *items[index:]]


def _add_missing_flags(tokens: Sequence[str], flags: Sequence[str]) -> list[str]:
    missing = [item for item in flags if not _has_option(tokens, item)]
    return _insert_before_double_dash(tokens, missing)


def _suggest(token: str, candidates: Iterable[str], limit: int = 3) -> list[str]:
    pool = [item for item in candidates if item]
    matches = difflib.get_close_matches(token, pool, n=limit, cutoff=0.5)
    if not matches and token:
        prefix = [item for item in pool if item.startswith(token)]
        matches = sorted(dict.fromkeys(prefix))[:limit]
    return matches


def _classify_import_error(exc: BaseException, command: str) -> CliError:
    text = str(exc)
    missing = (getattr(exc, "name", "") or "").split(".")[0]
    if missing in ("textual", "rich") or "textual" in text.lower() or "rich" in text.lower():
        dependency = missing or "textual/rich"
        hints = (
            "Install the QWAN CLI with its runtime dependencies: python -m pip install -e cli",
            "Or install them directly: python -m pip install rich textual",
            "Use --plain or --no-tui where the command supports it to avoid the interactive UI",
        )
        return CliError(
            "E_TUI_UNAVAILABLE",
            f"'{command}' requires the optional dependency {dependency} ({text})",
            12,
            retryable=True,
            hints=hints,
            hint=hints[0],
        )
    return CliError(
        "E_RUNTIME",
        f"failed to import supporting modules for '{command}': {text}",
        1,
        retryable=False,
        hints=("Verify the QWAN CLI installation with: python -m pip install -e cli",),
    )


def _normalize_system_exit(exc: SystemExit) -> int:
    code = exc.code
    if code is None:
        return 0
    if isinstance(code, int):
        return int(code)
    text = str(code)
    if text:
        sys.stderr.write(text + ("\n" if not text.endswith("\n") else ""))
    return 1


# ---------------------------------------------------------------------------
# Global parsing and dispatch shell
# ---------------------------------------------------------------------------


def _extract_command_globals(
    tokens: Sequence[str],
) -> tuple[list[str], bool, bool, bool]:
    cleaned: list[str] = []
    json_seen = False
    plain_seen = False
    no_color_seen = False
    after_double_dash = False
    for token in tokens:
        if not after_double_dash and token == "--":
            after_double_dash = True
            cleaned.append(token)
            continue
        if not after_double_dash:
            if token == "--json":
                json_seen = True
                continue
            if token == "--plain":
                plain_seen = True
                continue
            if token == "--no-color":
                no_color_seen = True
                continue
        cleaned.append(token)
    return cleaned, json_seen, plain_seen, no_color_seen


def _run(raw: Sequence[str], start: float) -> int:
    tokens = list(raw)
    index = 0
    mode_json = False
    mode_plain = False
    no_color = False
    root_help = False
    root_version = False

    while index < len(tokens):
        token = tokens[index]
        if token == "--":
            index += 1
            break
        if token in ("-h", "--help"):
            root_help = True
            index += 1
            break
        if token in ("-V", "--version"):
            root_version = True
            index += 1
            break
        if token == "--json":
            mode_json = True
            index += 1
            continue
        if token == "--plain":
            mode_plain = True
            index += 1
            continue
        if token == "--no-color":
            no_color = True
            index += 1
            continue
        if token.startswith("-") and token != "-":
            raise CliError(
                "E_USAGE",
                f"unknown global option: {token}",
                2,
                hints=(f"Run '{CLI_NAME} --help' to see available commands and global options",),
            )
        break

    if mode_json and mode_plain:
        raise CliError(
            "E_FLAG_CONFLICT",
            "--json and --plain are mutually exclusive",
            2,
            hints=("Choose either --json for machine output or --plain for stable text output",),
        )

    mode = "json" if mode_json else "plain" if mode_plain else "human"

    if root_help:
        return _do_help([], mode, no_color, start)
    if root_version:
        return _do_version([], mode, no_color, start)

    remaining = tokens[index:]
    if not remaining:
        if mode == "json":
            raise CliError(
                "E_USAGE",
                "a command is required when --json is used",
                2,
                hints=(f"Run '{CLI_NAME} --json help' for the command overview",),
            )
        if mode == "plain" or no_color:
            return _do_help([], mode, no_color, start)
        if _is_tty(sys.stdin) and _is_tty(sys.stdout):
            invocation = Invocation(
                canonical="studio",
                invoked="studio",
                rest=[],
                mode="human",
                no_color=False,
                raw=list(raw),
            )
            return _dispatch(invocation, start)
        return _do_help([], mode, no_color, start)

    invoked = remaining[0]
    if invoked.startswith("-") and invoked != "-":
        raise CliError(
            "E_USAGE",
            f"unknown command or option: {invoked}",
            2,
            hints=(f"Run '{CLI_NAME} --help' to list available commands",),
        )

    clean_rest, extra_json, extra_plain, extra_no_color = _extract_command_globals(
        remaining[1:]
    )
    mode_json = mode_json or extra_json
    mode_plain = mode_plain or extra_plain
    no_color = no_color or extra_no_color
    if mode_json and mode_plain:
        raise CliError(
            "E_FLAG_CONFLICT",
            "--json and --plain are mutually exclusive",
            2,
            hints=("Choose either --json for machine output or --plain for stable text output",),
        )
    mode = "json" if mode_json else "plain" if mode_plain else "human"

    canonical = ALIASES.get(invoked, invoked)
    if canonical not in COMMAND_ORDER:
        suggestions = _suggest(invoked, [*COMMAND_ORDER, *ALIASES.keys()])
        hints: list[str] = []
        if suggestions:
            hints.append("Did you mean: " + ", ".join(f"qwan {item}" for item in suggestions) + "?")
        hints.append(f"Run '{CLI_NAME} --help' to list available commands")
        raise CliError(
            "E_USAGE",
            f"unknown command '{invoked}'",
            2,
            hints=tuple(hints),
        )

    invocation = Invocation(
        canonical=canonical,
        invoked=invoked,
        rest=clean_rest,
        mode=mode,
        no_color=no_color,
        raw=list(raw),
    )
    return _dispatch(invocation, start)


@contextlib.contextmanager
def _no_color_environment(invocation: Invocation) -> Iterator[None]:
    if invocation.mode != "plain" and not invocation.no_color:
        yield
        return
    previous = os.environ.get("NO_COLOR")
    os.environ["NO_COLOR"] = "1"
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop("NO_COLOR", None)
        else:
            os.environ["NO_COLOR"] = previous


def _dispatch(invocation: Invocation, start: float) -> int:
    handler = _HANDLERS.get(invocation.canonical)
    if handler is None:  # pragma: no cover - catalog/dispatch stay in sync
        raise CliError(
            "E_USAGE",
            f"command '{invocation.canonical}' has no integration handler",
            2,
        )
    try:
        with _no_color_environment(invocation):
            result = handler(invocation, start)
        return int(result or 0)
    except CliError as exc:
        if exc.command is None:
            exc.command = invocation.canonical
        raise
    except BrokenPipeError:
        return 0
    except KeyboardInterrupt:
        raise
    except SystemExit as exc:
        return _normalize_system_exit(exc)
    except ImportError as exc:
        error = _classify_import_error(exc, invocation.canonical)
        error.command = invocation.canonical
        raise error from exc
    except Exception as exc:
        if os.environ.get("QWAN_DEBUG"):
            traceback.print_exc(file=sys.stderr)
        error = CliError(
            "E_INTERNAL",
            f"unexpected error in 'qwan {invocation.canonical}': {exc}",
            1,
            retryable=False,
            hints=("Re-run with QWAN_DEBUG=1 for a traceback and report the issue with diagnostics",),
            detail={"type": type(exc).__name__},
            command=invocation.canonical,
        )
        raise error from exc


# ---------------------------------------------------------------------------
# Command adapters
# ---------------------------------------------------------------------------


def _h_init(invocation: Invocation, start: float) -> int:
    help_requested = _wants_help(invocation.rest)
    if not help_requested and invocation.mode == "json":
        raise CliError(
            "E_USAGE",
            f"'{invocation.invoked}' does not support --json output",
            2,
            hints=(
                f"Re-run without --json, or use 'qwan {invocation.invoked} --help' for options",
            ),
        )
    argv = [invocation.invoked, *invocation.rest]
    if not help_requested and invocation.mode == "plain":
        argv = _add_missing_flags(argv, ["--non-interactive"])
    from commands.init import cli as init_cli

    return init_cli.main(argv)


def _h_compile(invocation: Invocation, start: float) -> int:
    tokens = list(invocation.rest)
    if not _wants_help(tokens):
        if invocation.mode == "json":
            tokens = _add_missing_flags(tokens, ["--json"])
        if invocation.mode == "plain":
            tokens = _add_missing_flags(tokens, ["--no-tui"])
    from commands.compile import cli as compile_cli

    return compile_cli.main(tokens)


def _h_train(invocation: Invocation, start: float) -> int:
    tokens = list(invocation.rest)
    if not _wants_help(tokens):
        if invocation.mode == "json":
            tokens = _add_missing_flags(tokens, ["--json"])
        if invocation.mode == "plain":
            tokens = _add_missing_flags(tokens, ["--no-tui"])
            if not _has_option(tokens, "--log-format"):
                tokens = _insert_before_double_dash(tokens, ["--log-format", "plain"])
    from commands.train import cli as train_cli

    return train_cli.main(tokens)


def _h_chat_like(invocation: Invocation, start: float, runner_name: str) -> int:
    help_requested = _wants_help(invocation.rest)
    if not help_requested and invocation.mode == "json":
        raise CliError(
            "E_USAGE",
            f"'{invocation.canonical}' does not support --json output",
            2,
            hints=(f"Re-run without --json, or use 'qwan {invocation.canonical} --help'",),
        )
    tokens = list(invocation.rest)
    if not help_requested:
        if invocation.mode == "plain":
            tokens = _add_missing_flags(tokens, ["--plain"])
            tokens = _add_missing_flags(tokens, ["--no-color"])
        elif invocation.no_color:
            tokens = _add_missing_flags(tokens, ["--no-color"])
    from commands.chat import cli as chat_cli

    runner = getattr(chat_cli, runner_name)
    return runner(tokens, prog=f"qwan {invocation.canonical}")


def _h_run(invocation: Invocation, start: float) -> int:
    return _h_chat_like(invocation, start, "run_main")


def _h_chat(invocation: Invocation, start: float) -> int:
    return _h_chat_like(invocation, start, "chat_main")


def _h_inspect(invocation: Invocation, start: float) -> int:
    rest = list(invocation.rest)
    if not rest:
        if invocation.mode == "json":
            raise CliError(
                "E_USAGE",
                "'inspect' requires a target ('model' or 'tensors')",
                2,
                hints=("Example: qwan inspect tensors PATH --json",),
            )
        sys.stderr.write(INSPECT_USAGE)
        return 2
    first = rest[0]
    if first in ("-h", "--help"):
        if invocation.mode == "json":
            return _do_help(["inspect"], invocation.mode, invocation.no_color, start)
        sys.stdout.write(INSPECT_USAGE)
        return 0

    if first == "tensors":
        tail = rest[1:]
        if _wants_help(tail):
            return _do_help(["inspect", "tensors"], invocation.mode, invocation.no_color, start)
        if invocation.mode == "json":
            tail = _add_missing_flags(tail, ["--json"])
        from commands.inspect.tensors import cli as tensors_cli

        return tensors_cli.main(tail)

    if first == "model":
        tail = rest[1:]
        if _wants_help(tail):
            return _do_help(["inspect", "model"], invocation.mode, invocation.no_color, start)
    else:
        tail = rest

    help_requested = _wants_help(tail)
    if not help_requested and invocation.mode == "json":
        raise CliError(
            "E_USAGE",
            "'inspect model' does not support --json output",
            2,
            hints=("Use 'qwan inspect tensors PATH --json' for machine-readable tensor data",),
        )
    if not help_requested and invocation.mode == "plain":
        tail = _add_missing_flags(tail, ["--plain"])
    from commands.inspect.model import main as model_main

    return model_main(tail)


def _models_tokens(invocation: Invocation) -> list[str]:
    tokens = list(invocation.rest)
    if _wants_help(tokens):
        return tokens
    if invocation.mode == "json":
        tokens = _add_missing_flags(tokens, ["--json"])
    if invocation.mode == "plain" or invocation.no_color:
        tokens = _add_missing_flags(tokens, ["--no-color"])
    return tokens


def _h_models(invocation: Invocation, start: float) -> int:
    from commands.models import cli as models_cli

    tokens = _models_tokens(invocation)
    return models_cli.main(tokens, prog=f"qwan {invocation.canonical}")


def _h_models_alias(invocation: Invocation, start: float) -> int:
    from commands.models import cli as models_cli

    tokens = [invocation.canonical, *_models_tokens(invocation)]
    return models_cli.main(tokens, prog=f"qwan {invocation.canonical}")


def _h_pack(invocation: Invocation, start: float) -> int:
    tokens = list(invocation.rest)
    from commands.pack import cli as pack_cli

    if _wants_help(tokens):
        return pack_cli.pack_main(tokens)

    if tokens and tokens[0] in PACK_COMMANDS:
        subcommand = tokens[0]
        tail = tokens[1:]
    else:
        subcommand = "create"
        tail = tokens

    if invocation.mode == "json":
        tail = _add_missing_flags(tail, ["--json"])
    elif invocation.mode == "plain" and subcommand in PACK_PLAIN_SUBCOMMANDS:
        tail = _add_missing_flags(tail, ["--plain"])

    return pack_cli.pack_main([subcommand, *tail])


def _h_unpack(invocation: Invocation, start: float) -> int:
    tokens = list(invocation.rest)
    if not _wants_help(tokens) and invocation.mode == "json":
        tokens = _add_missing_flags(tokens, ["--json"])
    from commands.pack import cli as pack_cli

    return pack_cli.unpack_main(tokens)


def _h_doctor(invocation: Invocation, start: float) -> int:
    tokens = list(invocation.rest)
    if not _wants_help(tokens):
        if invocation.mode == "json":
            tokens = _add_missing_flags(tokens, ["--json"])
        elif invocation.mode == "plain":
            tokens = _add_missing_flags(tokens, ["--plain", "--no-color"])
        elif invocation.no_color:
            tokens = _add_missing_flags(tokens, ["--no-color"])
    from commands.doctor import cli as doctor_cli

    return doctor_cli.main(tokens)


def _h_install(invocation: Invocation, start: float) -> int:
    tokens = list(invocation.rest)
    if not _wants_help(tokens):
        if invocation.mode == "json":
            tokens = _add_missing_flags(tokens, ["--json"])
        if invocation.mode == "plain" or invocation.no_color:
            tokens = _add_missing_flags(tokens, ["--no-color"])
    from commands.install import cli as install_cli

    return install_cli.main(tokens)


def _h_update(invocation: Invocation, start: float) -> int:
    tokens = list(invocation.rest)
    if not _wants_help(tokens):
        if invocation.mode == "json":
            tokens = _add_missing_flags(tokens, ["--json"])
        elif invocation.mode == "plain":
            tokens = _add_missing_flags(tokens, ["--plain"])
    from commands.update import cli as update_cli

    return update_cli.main(tokens)


def _h_serve(invocation: Invocation, start: float) -> int:
    tokens = list(invocation.rest)
    if not _wants_help(tokens):
        if invocation.mode == "json":
            tokens = _add_missing_flags(tokens, ["--json"])
        elif invocation.mode == "plain":
            tokens = _add_missing_flags(tokens, ["--plain"])
    from commands.serve import cli as serve_cli

    return serve_cli.main(tokens)


def _h_config(invocation: Invocation, start: float) -> int:
    tokens = list(invocation.rest)
    if not _wants_help(tokens):
        if invocation.mode == "json":
            tokens = _add_missing_flags(tokens, ["--json"])
        elif invocation.mode == "plain":
            tokens = _add_missing_flags(tokens, ["--plain", "--no-color"])
        elif invocation.no_color:
            tokens = _add_missing_flags(tokens, ["--no-color"])
    from commands.config import cli as config_cli

    return config_cli.main(tokens)


def _h_bench(invocation: Invocation, start: float) -> int:
    from commands.bench import cli as bench_cli

    rest = list(invocation.rest)
    if _wants_help(rest):
        return bench_cli.main(rest)

    subcommand = rest[0] if rest else None
    if subcommand not in BENCH_SUBCOMMANDS:
        if invocation.mode == "json":
            raise CliError(
                "E_USAGE",
                "bench requires a subcommand when --json is used (run, compare, history, export, suites)",
                2,
                hints=("Example: qwan bench --json suites",),
            )
        return bench_cli.main(rest)

    tail = rest[1:]
    if invocation.mode == "json":
        if not _has_option(tail, "--format"):
            tail = _insert_before_double_dash(tail, ["--format", "json"])
    elif invocation.mode == "plain":
        if subcommand in BENCH_PLAIN_SUBCOMMANDS and not _has_option(tail, "--format"):
            tail = _insert_before_double_dash(tail, ["--format", "plain"])

    return bench_cli.main([subcommand, *tail])


def _h_studio(invocation: Invocation, start: float) -> int:
    rest = list(invocation.rest)
    if rest and rest[0] in STUDIO_SUBVIEWS:
        subview = rest[0]
        tail = rest[1:]
        help_requested = _wants_help(tail)
        if help_requested:
            return _do_help([f"studio {subview}"], invocation.mode, invocation.no_color, start)

        if subview == "settings":
            if not help_requested:
                if invocation.mode == "json":
                    tail = _add_missing_flags(tail, ["--json"])
                elif invocation.mode == "plain":
                    tail = _add_missing_flags(tail, ["--plain"])
            from studio.settings.app import main as settings_main

            return settings_main(tail)

        if invocation.mode == "json" and not help_requested:
            raise CliError(
                "E_USAGE",
                f"'studio {subview}' does not support --json output",
                2,
                hints=(f"Re-run 'qwan studio {subview}' in human or --plain mode",),
            )

        if subview == "explorer":
            if not help_requested and invocation.mode == "plain":
                tail = _add_missing_flags(tail, ["--plain"])
            from studio.explorer.cli import main as explorer_main

            return explorer_main(tail)

        if subview == "train":
            if not help_requested and invocation.mode == "plain":
                tail = _add_missing_flags(tail, ["--plain"])
            from studio.train.app import main as train_view_main

            return train_view_main(tail)

        # graph
        if not help_requested and invocation.mode == "plain":
            tail = _add_missing_flags(tail, ["--ascii"])
        from studio.graph.__main__ import main as graph_main

        return graph_main(tail)

    tokens = rest
    if not _wants_help(tokens):
        if invocation.mode == "json":
            tokens = _add_missing_flags(tokens, ["--json"])
        elif invocation.mode == "plain":
            tokens = _add_missing_flags(tokens, ["--plain", "--no-tui"])
    from commands.studio import cli as studio_cli

    return studio_cli.main(tokens)


def _h_uninstall(invocation: Invocation, start: float) -> int:
    tokens = list(invocation.rest)
    if not _wants_help(tokens) and invocation.mode == "json":
        tokens = _add_missing_flags(tokens, ["--json"])
    from commands.uninstall import cli as uninstall_cli

    return uninstall_cli.main(tokens)


def _h_plugins(invocation: Invocation, start: float) -> int:
    if _wants_help(invocation.rest) or (
        invocation.rest and invocation.rest[0] in ("help", "-h", "--help")
    ):
        return _do_help(["plugins"], invocation.mode, invocation.no_color, start)
    hints = (
        "Install or enable a QWAN build that ships the plugin command backend.",
        "See docs/spec/cli-plugins.md for the planned plugin command surface.",
    )
    raise CliError(
        "E_BACKEND_UNAVAILABLE",
        "the 'plugins' command is unavailable in this build: no plugin package landed under cli/src/commands/plugins",
        7,
        retryable=False,
        hints=hints,
        hint="No plugin backend package is present in this checkout.",
    )


def _normalize_completion_shell_tokens(tokens: Sequence[str]) -> list[str]:
    result = list(tokens)
    for index in range(1, len(result)):
        token = result[index]
        if token in DIRECT_SHELLS:
            result[index] = DIRECT_SHELLS[token]
        elif token.startswith("--shell="):
            value = token.split("=", 1)[1].strip().lower()
            if value in DIRECT_SHELLS:
                result[index] = "--shell=" + DIRECT_SHELLS[value]
    return result


def _h_completions(invocation: Invocation, start: float) -> int:
    from shell.complete.installer import run_completions_command

    rest = list(invocation.rest)
    if _wants_help(rest) or (rest and rest[0] in ("help", "-h", "--help")):
        return run_completions_command(rest)

    if invocation.mode == "json":
        raise CliError(
            "E_USAGE",
            "'completions' does not support --json output",
            2,
            hints=("Re-run 'qwan completions --help' or omit --json",),
        )

    install = False
    args: list[str] = []
    for token in rest:
        if token == "--install":
            install = True
        else:
            args.append(token)

    if not args:
        if install:
            raise CliError(
                "E_USAGE",
                "--install requires a shell name",
                2,
                hints=("Example: qwan completions --install bash",),
            )
        return run_completions_command([])

    first = args[0]
    if first in DIRECT_SHELLS:
        normalized = DIRECT_SHELLS[first]
        if install:
            call_args = ["init", normalized, *args[1:]]
        else:
            call_args = ["script", normalized, *args[1:]]
    elif first in COMPLETION_COMMANDS:
        if install and first in ("script", "generate"):
            call_args = ["init", *args[1:]]
        else:
            call_args = list(args)
        if call_args and call_args[0] in ("init", "script", "generate"):
            call_args = _normalize_completion_shell_tokens(call_args)
    else:
        if install:
            if first.upper() == first and first.lower() in DIRECT_SHELLS:
                call_args = ["init", DIRECT_SHELLS[first.lower()], *args[1:]]
            else:
                raise CliError(
                    "E_USAGE",
                    f"--install does not recognize shell or subcommand '{first}'",
                    2,
                    hints=("Supported shells: bash, sh, zsh, fish, powershell, pwsh",),
                )
        else:
            call_args = list(args)

    return run_completions_command(call_args)


# ---------------------------------------------------------------------------
# version
# ---------------------------------------------------------------------------


def _distribution_version(name: str) -> str | None:
    try:
        return importlib.metadata.version(name)
    except Exception:
        return None


def _module_available(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except Exception:
        return False


def _os_details() -> dict[str, str]:
    uname = getattr(os, "uname", None)
    if callable(uname):
        try:
            info = uname()
            return {
                "system": str(info.sysname),
                "release": str(info.release),
                "machine": str(info.machine),
            }
        except Exception:
            pass
    if sys.platform.startswith("win"):
        system = "Windows"
    elif sys.platform == "darwin":
        system = "Darwin"
    elif sys.platform.startswith("linux"):
        system = "Linux"
    else:
        system = sys.platform
    return {
        "system": system,
        "release": "",
        "machine": os.environ.get("PROCESSOR", ""),
    }


def _terminal_details(invocation_mode: str, no_color: bool) -> dict[str, Any]:
    term = os.environ.get("TERM", "")
    colorterm = os.environ.get("COLORTERM", "").strip().lower()
    if colorterm in ("truecolor", "24bit"):
        tier = "truecolor"
    elif "256color" in term:
        tier = "256"
    elif term and term.lower() != "dumb":
        tier = "ansi"
    else:
        tier = "none"
    no_color_env = os.environ.get("NO_COLOR") is not None
    encoding = (getattr(sys.stdout, "encoding", "") or "").lower()
    return {
        "tier": tier,
        "color": tier != "none" and not no_color and not no_color_env,
        "unicode": "utf" in encoding,
        "tty": _is_tty(sys.stdout),
        "mode": invocation_mode,
    }


def _ui_details() -> dict[str, Any]:
    textual_version = _distribution_version("textual")
    rich_version = _distribution_version("rich")
    textual_available = textual_version is not None or _module_available("textual")
    rich_available = rich_version is not None or _module_available("rich")
    return {
        "textual": textual_version,
        "rich": rich_version,
        "available": bool(textual_available and rich_available),
    }


def _native_details(probe: bool) -> dict[str, Any]:
    names = ("qwan-compile", "qwan-run", "qwan-train")
    binaries: dict[str, str | None] = {}
    for name in names:
        binaries[name] = shutil.which(name)
    info: dict[str, Any] = {
        "available": any(binaries.values()),
        "binaries": binaries,
    }
    if probe:
        probe_info: dict[str, Any] | None = None
        for name in names:
            path = binaries.get(name)
            if not path:
                continue
            try:
                completed = subprocess.run(
                    [path, "--version"],
                    capture_output=True,
                    text=True,
                    timeout=1.5,
                    check=False,
                )
                output = (completed.stdout or completed.stderr or "").strip()
                first_line = output.splitlines()[0] if output else ""
                probe_info = {
                    "binary": name,
                    "path": path,
                    "returncode": completed.returncode,
                    "version": first_line,
                }
            except Exception as exc:
                probe_info = {
                    "binary": name,
                    "path": path,
                    "error": f"{type(exc).__name__}: {exc}",
                }
            break
        info["probe"] = probe_info
    return info


def _collect_version_data(
    invocation_mode: str,
    no_color: bool,
    *,
    native: bool = False,
) -> dict[str, Any]:
    textual_version = _distribution_version("textual")
    rich_version = _distribution_version("rich")
    data: dict[str, Any] = {
        "qwan_cli": __version__,
        "package": PACKAGE_NAME,
        "schema_version": SCHEMA_VERSION,
        "plugin_api": PLUGIN_API_VERSION,
        "python": {
            "version": ".".join(str(part) for part in sys.version_info[:3]),
            "implementation": getattr(sys.implementation, "name", "python"),
        },
        "os": _os_details(),
        "terminal": _terminal_details(invocation_mode, no_color),
        "ui": _ui_details(),
    }
    # Keep UI keys concise while preserving the probe result above.
    data["ui"]["textual"] = textual_version
    data["ui"]["rich"] = rich_version
    if native:
        data["native"] = _native_details(True)
    return data


def _format_version_text(data: dict[str, Any]) -> str:
    python_info = data["python"]
    os_info = data["os"]
    terminal = data["terminal"]
    ui = data["ui"]
    lines = [
        f"{CLI_NAME} {data['qwan_cli']}",
        f"{PACKAGE_NAME} {data['qwan_cli']} (schema {data['schema_version']}, plugin API {data['plugin_api']})",
        f"Python {python_info['version']} ({python_info['implementation']})",
        f"OS: {os_info['system']} {os_info['release']} {os_info['machine']}".rstrip(),
        (
            f"Terminal: tier={terminal['tier']} color={str(terminal['color']).lower()} "
            f"unicode={str(terminal['unicode']).lower()} tty={str(terminal['tty']).lower()} "
            f"mode={terminal['mode']}"
        ),
        (
            f"UI: textual={ui['textual'] or 'not installed'} "
            f"rich={ui['rich'] or 'not installed'} "
            f"available={str(ui['available']).lower()}"
        ),
    ]
    native = data.get("native")
    if native is not None:
        binaries = native.get("binaries", {})
        found = [f"{name}={'yes' if path else 'no'}" for name, path in binaries.items()]
        lines.append("Native: " + " ".join(found))
        probe_info = native.get("probe")
        if probe_info:
            if probe_info.get("error"):
                lines.append(f"Native probe: {probe_info.get('binary')} error={probe_info.get('error')}")
            else:
                lines.append(
                    "Native probe: "
                    f"{probe_info.get('binary')} rc={probe_info.get('returncode')} "
                    f"{probe_info.get('version', '')}".rstrip()
                )
        else:
            lines.append("Native probe: no native binary found")
    return "\n".join(lines) + "\n"


def _do_version(
    rest: Sequence[str],
    mode: str,
    no_color: bool,
    start: float,
) -> int:
    native = False
    for token in rest:
        if token in ("-h", "--help"):
            sys.stdout.write(VERSION_USAGE)
            return 0
        if token == "--native":
            native = True
            continue
        if token in ("-V", "--version"):
            continue
        raise CliError(
            "E_USAGE",
            f"unknown version option: {token}",
            2,
            hints=("Run 'qwan version --help' for supported options",),
        )
    data = _collect_version_data(mode, no_color, native=native)
    if mode == "json":
        return _emit_success("version", data, start)
    sys.stdout.write(_format_version_text(data))
    return 0


# ---------------------------------------------------------------------------
# help
# ---------------------------------------------------------------------------


def _load_help_api() -> Any | None:
    try:
        from shell import help as help_api

        return help_api
    except Exception:
        return None


def _build_missing_help_specs(help_api: Any) -> list[Any]:
    CommandSpec = help_api.CommandSpec
    flag = help_api.flag
    argument = help_api.argument
    example = help_api.example

    return [
        CommandSpec(
            name="run",
            group="Inspect & Query",
            aliases=("infer", "predict"),
            summary="Run a single local prompt against a compiled model.",
            description=(
                "Execute one local prompt (or read stdin) against a compiled qbin "
                "model and print the generated response."
            ),
            arguments=(
                argument(
                    "prompt",
                    required=False,
                    nargs="*",
                    value_name="PROMPT",
                    description="Prompt text; reads stdin when omitted.",
                ),
            ),
            flags=(
                flag(
                    "-m",
                    "--model",
                    value_type="path",
                    value_name="PATH",
                    env="QWAN_MODEL",
                    description="Compiled qbin model bank to query.",
                ),
                flag("--plain", value_type="bool", description="Emit stable plain text output."),
                flag("--no-color", value_type="bool", description="Disable ANSI color output."),
            ),
            examples=(example('qwan run -m model.qbin "hello"', "Run one local prompt."),),
            related=("chat", "inspect model"),
            see_also=("qbin", "runtime"),
            order=41,
        ),
        CommandSpec(
            name="ls",
            group="Models & Packages",
            aliases=("list",),
            summary="List locally registered model artifacts.",
            description="List models in the local QWAN registry with filtering and sorting.",
            arguments=(
                argument(
                    "query",
                    required=False,
                    nargs="?",
                    value_name="QUERY",
                    description="Optional substring filter over id, name, metadata and tags.",
                ),
            ),
            flags=(
                flag("--json", "-j", value_type="bool", description="Emit machine-readable JSON."),
                flag("--no-color", value_type="bool", description="Disable ANSI color output."),
                flag("--tag", value_type="str", value_name="TAG", repeatable=True, description="Require tag."),
                flag("--sort", value_type="str", value_name="COLUMN", description="Sort column (default: name)."),
            ),
            examples=(example("qwan ls --json", "List models as JSON."),),
            related=("models", "info", "rm"),
            see_also=("qbin",),
            order=55,
        ),
        CommandSpec(
            name="info",
            group="Models & Packages",
            summary="Show detailed metadata for one model.",
            description="Display metadata, manifest fields, size and validation state for one model artifact.",
            arguments=(
                argument(
                    "ref",
                    required=True,
                    value_name="REF",
                    description="Model id, name or path.",
                ),
            ),
            flags=(
                flag("--json", "-j", value_type="bool", description="Emit machine-readable JSON."),
                flag("--no-color", value_type="bool", description="Disable ANSI color output."),
            ),
            examples=(example("qwan info demo", "Show metadata for the model named demo."),),
            related=("ls", "models", "inspect model"),
            see_also=("qbin",),
            order=56,
        ),
        CommandSpec(
            name="rm",
            group="Models & Packages",
            aliases=("remove", "del"),
            summary="Safely remove a model from the local registry.",
            description="Soft-delete a model to the registry trash, or permanently remove it on request.",
            arguments=(
                argument(
                    "ref",
                    required=True,
                    value_name="REF",
                    description="Model id, name or path.",
                ),
            ),
            flags=(
                flag("--json", "-j", value_type="bool", description="Emit machine-readable JSON."),
                flag("--no-color", value_type="bool", description="Disable ANSI color output."),
                flag("--yes", "-y", value_type="bool", description="Confirm without prompting."),
                flag("--dry-run", value_type="bool", description="Show what would be removed."),
                flag("--permanent", value_type="bool", description="Delete instead of moving to trash."),
            ),
            examples=(example("qwan rm demo --yes", "Move model demo to the trash."),),
            related=("ls", "models"),
            see_also=("qbin",),
            order=57,
        ),
        CommandSpec(
            name="unpack",
            group="Models & Packages",
            aliases=("extract",),
            summary="Verify and safely unpack a QWPACK bundle.",
            description="Verify container checksums and unpack a QWPACK bundle into a destination directory.",
            arguments=(
                argument(
                    "bundle",
                    required=True,
                    value_type="path",
                    value_name="BUNDLE",
                    description="QWPACK bundle file.",
                ),
            ),
            flags=(
                flag("-d", "--dest", "--output", value_type="path", value_name="DIR", description="Destination directory."),
                flag("--json", value_type="bool", description="Emit machine-readable JSON."),
                flag("--force", value_type="bool", description="Overwrite existing files."),
                flag("--no-verify", value_type="bool", description="Skip the pre-extraction verification pass."),
            ),
            examples=(example("qwan unpack demo.qwpack", "Verify and unpack a bundle."),),
            related=("pack", "models"),
            see_also=("qbin",),
            order=65,
        ),
        CommandSpec(
            name="plugins",
            group="Plugins",
            aliases=("plugin",),
            summary="Manage optional QWAN plugins (unavailable in this build).",
            description=(
                "The plugin command family is planned but no plugin backend package "
                "landed in this checkout. Invoking it reports E_BACKEND_UNAVAILABLE "
                "with exit code 7."
            ),
            flags=(
                flag("--json", value_type="bool", description="Emit machine-readable JSON errors."),
                flag("--plain", value_type="bool", description="Emit plain text output."),
            ),
            tips=("See docs/spec/cli-plugins.md for the planned plugin lifecycle and trust model.",),
            see_also=("configuration",),
            order=95,
        ),
    ]


def _ensure_help_catalog(help_api: Any, registry: Any) -> None:
    HelpError = getattr(help_api, "HelpError", Exception)
    for spec in _build_missing_help_specs(help_api):
        if registry.get_command(spec.name) is not None:
            continue
        try:
            registry.register_command(spec)
        except HelpError:
            # Another entry already owns the name/alias; keep the existing page.
            continue


def _aliases_data(registry: Any) -> dict[str, str]:
    aliases: dict[str, str] = {}
    for spec in registry.commands():
        for alias in getattr(spec, "aliases", ()) or ():
            aliases.setdefault(str(alias), str(spec.name))
    for alias, canonical in ALIASES.items():
        aliases.setdefault(alias, canonical)
    return dict(sorted(aliases.items(), key=lambda item: item[0].casefold()))


def _exit_codes_data() -> list[dict[str, Any]]:
    return [
        {"code": code, "name": name, "meaning": meaning}
        for code, name, meaning in EXIT_CODES
    ]


def _global_flags_data(registry: Any) -> list[dict[str, Any]]:
    flags = getattr(registry, "global_flags", ()) or ()
    items: list[dict[str, Any]] = []
    for spec in flags:
        to_dict = getattr(spec, "to_dict", None)
        if callable(to_dict):
            items.append(to_dict())
    return items


def _all_extras(registry: Any) -> dict[str, Any]:
    snapshot = registry.snapshot()
    return {
        **snapshot,
        "aliases": _aliases_data(registry),
        "global_flags": _global_flags_data(registry),
        "exit_codes": _exit_codes_data(),
    }


def _all_text(registry: Any) -> str:
    lines = ["", "Aliases:"]
    aliases = _aliases_data(registry)
    if aliases:
        for alias, canonical in aliases.items():
            lines.append(f"  {alias:<16} -> {canonical}")
    else:
        lines.append("  (none)")
    lines.extend(["", "Exit codes:"])
    for code, name, meaning in EXIT_CODES:
        lines.append(f"  {code:>3}  {name:<16} {meaning}")
    lines.extend(["", "Global flags:"])
    for flag_spec in getattr(registry, "global_flags", ()) or ():
        names = ", ".join(getattr(flag_spec, "names", ()) or ())
        description = getattr(flag_spec, "description", "") or ""
        lines.append(f"  {names:<26} {description}".rstrip())
    return "\n".join(lines) + "\n"


def _topics_text(registry: Any) -> str:
    lines = ["QWAN help topics:"]
    for topic in registry.topics():
        lines.append(f"  {topic.name:<16} {topic.title} - {topic.summary}")
    lines.append("")
    lines.append("Run 'qwan help <topic>' for a topic page.")
    return "\n".join(lines) + "\n"


def _parse_help_args(rest: Sequence[str]) -> dict[str, Any]:
    show_all = False
    topics_only = False
    width: int | None = None
    fmt: str | None = None
    target_tokens: list[str] = []
    tokens = list(rest)
    index = 0
    saw_help_flag = False
    while index < len(tokens):
        token = tokens[index]
        if token == "--all":
            show_all = True
        elif token == "--topics":
            topics_only = True
        elif token == "--width":
            index += 1
            if index >= len(tokens):
                raise CliError("E_USAGE", "--width requires a value", 2)
            try:
                width = int(tokens[index])
            except ValueError as exc:
                raise CliError(
                    "E_USAGE",
                    f"invalid --width value: {tokens[index]!r}",
                    2,
                ) from exc
            if width <= 0:
                raise CliError("E_USAGE", "--width must be a positive integer", 2)
        elif token.startswith("--width="):
            raw = token.split("=", 1)[1]
            try:
                width = int(raw)
            except ValueError as exc:
                raise CliError("E_USAGE", f"invalid --width value: {raw!r}", 2) from exc
            if width <= 0:
                raise CliError("E_USAGE", "--width must be a positive integer", 2)
        elif token in ("--format", "-f"):
            index += 1
            if index >= len(tokens):
                raise CliError("E_USAGE", f"{token} requires a value", 2)
            fmt = tokens[index].strip().lower()
        elif token.startswith("--format="):
            fmt = token.split("=", 1)[1].strip().lower()
        elif token in ("-h", "--help"):
            saw_help_flag = True
        elif token == "--":
            target_tokens.extend(tokens[index + 1 :])
            break
        elif token.startswith("-") and token != "-":
            raise CliError(
                "E_USAGE",
                f"unknown help option: {token}",
                2,
                hints=("Run 'qwan help --help' for supported help options",),
            )
        else:
            target_tokens.append(token)
        index += 1
    if fmt is not None and fmt not in HELP_FORMATS:
        raise CliError(
            "E_USAGE",
            f"unknown help format: {fmt!r}",
            2,
            hints=("Use one of: rich, plain, markdown, html, roff",),
        )
    target: str | None = " ".join(target_tokens).strip() or None
    if target is None and saw_help_flag:
        target = "help"
    if target is not None and target.casefold() == "topics":
        topics_only = True
        target = None
    return {
        "show_all": show_all,
        "topics_only": topics_only,
        "width": width,
        "format": fmt,
        "target": target,
    }


def _normalize_help_target(target: str | None) -> str | None:
    if target is None:
        return None
    text = target.strip()
    if not text:
        return None
    parts = text.split()
    if parts and parts[0] in ALIASES:
        parts[0] = ALIASES[parts[0]]
    return " ".join(parts)


def _fallback_help_text(target: str | None, show_all: bool, topics_only: bool, fmt: str | None) -> str:
    if topics_only:
        return "QWAN help topics are unavailable because the shell help package could not be imported.\n"
    lines = [
        f"qwan {__version__}",
        "",
        "Usage: qwan [GLOBAL OPTIONS] <command> [ARGS...]",
        "",
    ]
    if target:
        canonical = ALIASES.get(target, target)
        lines.append(f"Help page for '{target}' is unavailable because the shell help package could not be imported.")
        if canonical not in COMMAND_ORDER:
            lines.append(f"Unknown or unrecognized target: {target}")
        lines.append("")
    lines.append("Commands:")
    for name in COMMAND_ORDER:
        lines.append(f"  {name}")
    if show_all:
        lines.extend(["", "Aliases:"])
        for alias, canonical in sorted(ALIASES.items()):
            lines.append(f"  {alias:<16} -> {canonical}")
        lines.extend(["", "Exit codes:"])
        for code, name, meaning in EXIT_CODES:
            lines.append(f"  {code:>3}  {name:<16} {meaning}")
    lines.extend(
        [
            "",
            "Global options: -h/--help, -V/--version, --json, --plain, --no-color",
        ]
    )
    return "\n".join(lines) + "\n"


def _do_help(
    rest: Sequence[str],
    mode: str,
    no_color: bool,
    start: float,
) -> int:
    parsed = _parse_help_args(rest)
    show_all: bool = parsed["show_all"]
    topics_only: bool = parsed["topics_only"]
    width: int | None = parsed["width"]
    fmt: str | None = parsed["format"]
    target = _normalize_help_target(parsed["target"])

    help_api = _load_help_api()
    if help_api is None:
        if mode == "json":
            data = {
                "kind": "fallback",
                "target": target,
                "commands": list(COMMAND_ORDER),
                "aliases": dict(sorted(ALIASES.items())),
                "exit_codes": _exit_codes_data(),
            }
            if show_all:
                data["all"] = data.copy()
            return _emit_success("help", data, start)
        text = _fallback_help_text(target, show_all, topics_only, fmt)
        sys.stdout.write(text)
        return 0

    registry = help_api.get_default_registry()
    _ensure_help_catalog(help_api, registry)

    entry = None
    if target is not None and not topics_only:
        entry = registry.resolve(target)
        if entry is None:
            suggestions = list(registry.suggest(target, limit=3) or [])
            if not suggestions:
                pool = [
                    *[spec.name for spec in registry.commands(include_hidden=True)],
                    *[topic.name for topic in registry.topics(include_hidden=True)],
                    *ALIASES.keys(),
                ]
                suggestions = _suggest(target.replace(" ", "-"), pool)
            hints: list[str] = []
            if suggestions:
                hints.append("Did you mean: " + ", ".join(suggestions) + "?")
            hints.append("Run 'qwan help' for the command overview")
            raise CliError(
                "E_USAGE",
                f"unknown help target '{target}'",
                2,
                hints=tuple(hints),
            )

    if mode == "json":
        if topics_only:
            data: dict[str, Any] = {
                "kind": "topics",
                "topics": [
                    {"name": topic.name, "title": topic.title, "summary": topic.summary}
                    for topic in registry.topics()
                ],
            }
        elif target is None:
            overview = help_api.build_overview(registry)
            data = {
                "kind": "overview",
                "prog": overview.prog,
                "version": overview.version,
                "tagline": overview.tagline,
                "summary": overview.summary,
                "usage": list(overview.usage_lines),
                "groups": [
                    {
                        "name": group.name,
                        "commands": [spec.to_dict() for spec in group.commands],
                    }
                    for group in overview.groups
                ],
                "commands": [spec.to_dict() for spec in registry.commands()],
                "topics": [topic.to_dict() for topic in registry.topics()],
                "global_flags": _global_flags_data(registry),
                "aliases": _aliases_data(registry),
                "exit_codes": _exit_codes_data(),
            }
        elif isinstance(entry, help_api.CommandSpec):
            data = {
                "kind": "command",
                "command": entry.to_dict(),
            }
        else:
            data = {
                "kind": "topic",
                "topic": entry.to_dict(),
            }
        if show_all:
            data["all"] = _all_extras(registry)
        return _emit_success("help", data, start)

    if topics_only:
        sys.stdout.write(_topics_text(registry))
        return 0

    if fmt is None:
        if mode == "plain" or not _is_tty(sys.stdout):
            render_format = "plain"
        else:
            render_format = "rich"
    else:
        render_format = fmt
    color = (
        render_format in ("rich", "ansi")
        and not no_color
        and os.environ.get("NO_COLOR") is None
        and mode != "plain"
    )
    try:
        text = help_api.export_help(
            entry if entry is not None else None,
            fmt=render_format,
            registry=registry,
            width=width,
            color=color,
        )
    except help_api.HelpError as exc:
        raise CliError(
            "E_USAGE",
            str(exc),
            2,
            hints=("Use one of: rich, plain, markdown, html, roff",),
        ) from exc
    sys.stdout.write(text)
    if not text.endswith("\n"):
        sys.stdout.write("\n")
    if show_all:
        sys.stdout.write(_all_text(registry))
    return 0


def _h_help(invocation: Invocation, start: float) -> int:
    return _do_help(invocation.rest, invocation.mode, invocation.no_color, start)


def _h_version(invocation: Invocation, start: float) -> int:
    return _do_version(invocation.rest, invocation.mode, invocation.no_color, start)


# ---------------------------------------------------------------------------
# Entry points
# ---------------------------------------------------------------------------

_HANDLERS: dict[str, Callable[[Invocation, float], int]] = {
    "init": _h_init,
    "new": _h_init,
    "compile": _h_compile,
    "train": _h_train,
    "run": _h_run,
    "chat": _h_chat,
    "inspect": _h_inspect,
    "doctor": _h_doctor,
    "install": _h_install,
    "update": _h_update,
    "serve": _h_serve,
    "bench": _h_bench,
    "config": _h_config,
    "ls": _h_models_alias,
    "info": _h_models_alias,
    "rm": _h_models_alias,
    "models": _h_models,
    "pack": _h_pack,
    "unpack": _h_unpack,
    "studio": _h_studio,
    "help": _h_help,
    "completions": _h_completions,
    "uninstall": _h_uninstall,
    "version": _h_version,
    "plugins": _h_plugins,
}


def main(argv: Sequence[str] | None = None) -> int:
    """Console-script entry point. Returns a process exit code."""

    start = time.perf_counter()
    raw = list(sys.argv[1:] if argv is None else argv)
    try:
        return _run(raw, start)
    except CliError as exc:
        return _emit_error(
            exc,
            mode=_mode_hint(raw),
            command=exc.command or _command_hint(raw),
            start=start,
        )
    except KeyboardInterrupt:
        error = CliError(
            "E_INTERRUPTED",
            "interrupted",
            130,
            retryable=True,
            hints=("Re-run the command if the interruption was accidental",),
        )
        return _emit_error(
            error,
            mode=_mode_hint(raw),
            command=_command_hint(raw),
            start=start,
        )
    except BrokenPipeError:
        return 0
    except SystemExit as exc:
        return _normalize_system_exit(exc)
    except Exception as exc:
        if os.environ.get("QWAN_DEBUG"):
            traceback.print_exc(file=sys.stderr)
        error = CliError(
            "E_INTERNAL",
            f"unexpected error: {exc}",
            1,
            retryable=False,
            hints=("Re-run with QWAN_DEBUG=1 for a traceback and report the issue",),
            detail={"type": type(exc).__name__},
        )
        return _emit_error(
            error,
            mode=_mode_hint(raw),
            command=_command_hint(raw),
            start=start,
        )


def tui_main(argv: Sequence[str] | None = None) -> int:
    """Entry point for ``qwan-tui``: shorthand for ``qwan studio``."""

    args = list(sys.argv[1:] if argv is None else argv)
    return main(["studio", *args])


__all__ = [
    "main",
    "tui_main",
    "CliError",
    "__version__",
]
