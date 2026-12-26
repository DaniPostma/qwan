"""Machine-readable completion callback used by generated shell scripts."""

from __future__ import annotations

import os
import sys
from typing import Any, Sequence, TextIO

from .builtins import build_default_spec
from .cache import DEFAULT_CACHE
from .engine import CompletionEngine
from .quoting import format_candidate_line
from .registry import spec_from_registry


def _parse_callback_args(argv: Sequence[str]) -> tuple[str, str | None, bool, list[str]]:
    shell = "bash"
    cwd: str | None = None
    use_cache = True
    words: list[str] = []
    args = list(argv)
    index = 0
    while index < len(args):
        token = args[index]
        if token == "--":
            words = args[index + 1 :]
            break
        if token == "--shell":
            index += 1
            if index < len(args):
                shell = args[index]
        elif token.startswith("--shell="):
            shell = token.split("=", 1)[1]
        elif token == "--cwd":
            index += 1
            if index < len(args):
                cwd = args[index]
        elif token.startswith("--cwd="):
            cwd = token.split("=", 1)[1]
        elif token == "--no-cache":
            use_cache = False
        elif token in ("-h", "--help"):
            continue
        else:
            words.append(token)
        index += 1
    if not words:
        words = [""]
    return shell, cwd, use_cache, words


def run_completion_callback(
    argv: Sequence[str],
    *,
    spec: Any = None,
    registry: Any = None,
    engine: CompletionEngine | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
) -> int:
    """Emit completion candidates for generated shell integrations.

    Protocol: one candidate per line as ``value<TAB>description<TAB>kind``.
    Shell scripts parse this protocol and perform shell-specific quoting.
    """
    out = stdout if stdout is not None else sys.stdout
    err = stderr if stderr is not None else sys.stderr
    shell, cwd, use_cache, words = _parse_callback_args(argv)
    working_dir = cwd or os.getcwd()
    if not os.path.isdir(working_dir):
        err.write(f"qwan completions: working directory not found: {working_dir}\n")
        return 1
    try:
        active_engine = engine
        if active_engine is None:
            if registry is not None:
                active_spec = spec_from_registry(
                    registry,
                    cache=DEFAULT_CACHE if use_cache else None,
                    use_cache=use_cache,
                )
            else:
                active_spec = spec if spec is not None else build_default_spec()
            active_engine = CompletionEngine(
                active_spec,
                cache=DEFAULT_CACHE,
                shell=shell,
                use_cache=use_cache,
            )
        result = active_engine.complete(words, cwd=working_dir, shell=shell)
    except Exception as exc:
        err.write(f"qwan completions: {exc}\n")
        return 1
    for candidate in result.candidates:
        line = format_candidate_line(candidate.value, candidate.description, candidate.kind)
        if line:
            out.write(line + "\n")
    return 0


complete_callback = run_completion_callback
