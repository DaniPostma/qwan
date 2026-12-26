"""Launch path for the full-screen Studio TUI.

The entry point delegates to the landed ``studio.shell`` terminal shell, which
owns the Textual front-end, Rich snapshots and plain fallback.  Neither
Textual nor Rich is imported here or at module import time: the shell CLI
imports them lazily.  If ``studio.shell`` itself is unavailable, a plain
stdlib overview is printed so ``qwan-studio`` never crashes with a bare
traceback.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from typing import Any, Mapping, Optional, Sequence

from .errors import EXIT_TUI_UNAVAILABLE
from .parser import EntryOptions
from .projects import ProjectRef
from .version import __version__


def _module_available(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except Exception:
        return False


def _shell_tokens(options: EntryOptions, project: Optional[ProjectRef]) -> list[str]:
    tokens: list[str] = []
    if project is not None:
        tokens.extend(["--project", project.path_str])
    if options.model:
        tokens.extend(["--model", options.model])
    if options.theme:
        tokens.extend(["--theme", options.theme])
    if options.plain:
        tokens.append("--plain")
    if options.rich:
        tokens.append("--rich")
    if options.no_tui:
        # The shell CLI has no --no-tui flag; --plain selects its one-shot
        # plain renderer, while --rich selects the Rich one-shot renderer.
        if not options.plain and not options.rich:
            tokens.append("--plain")
    if options.no_color:
        tokens.append("--no-color")
    if options.ascii_mode:
        tokens.append("--ascii")
    if options.screen:
        tokens.extend(["--screen", options.screen])
    if options.keys:
        tokens.extend(["--keys", options.keys])
    if options.no_onboarding:
        tokens.append("--no-onboarding")
    return tokens


def overview_payload(
    options: EntryOptions,
    project: Optional[ProjectRef],
    *,
    env: Optional[Mapping[str, str]] = None,
) -> dict[str, Any]:
    """Build the JSON overview for ``qwan-studio --json``."""

    del env
    shell_available = _module_available("studio.shell")
    textual_available = _module_available("textual")
    rich_available = _module_available("rich")
    return {
        "schema_version": "1.0",
        "ok": True,
        "status": "ok",
        "command": "qwan-studio",
        "data": {
            "version": __version__,
            "project": project.to_dict() if project is not None else None,
            "path": project.path_str if project is not None else None,
            "model": options.model or (project.model if project is not None else ""),
            "theme": options.theme,
            "screen": options.screen,
            "tui": {
                "shell_available": shell_available,
                "textual_available": textual_available,
                "rich_available": rich_available,
                "interactive": bool(
                    shell_available
                    and textual_available
                    and not options.no_tui
                    and not options.plain
                    and not options.json_mode
                    and sys.stdin.isatty()
                    and sys.stdout.isatty()
                ),
            },
        },
        "diagnostics": [],
        "error": None,
    }


def _print_json_overview(options: EntryOptions, project: Optional[ProjectRef]) -> int:
    payload = overview_payload(options, project)
    try:
        sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
        sys.stdout.flush()
    except BrokenPipeError:
        return 0
    except OSError:
        return 1
    return 0


def _fallback_plain(options: EntryOptions, project: Optional[ProjectRef], reason: str) -> int:
    lines: list[str] = [f"qwan-studio {__version__}"]
    if project is not None:
        lines.append(f"Project: {project.name}")
        lines.append(f"Path:    {project.path_str}")
        if project.model:
            lines.append(f"Model:   {options.model or project.model}")
    elif options.model:
        lines.append(f"Model:   {options.model}")
    lines.append("")
    lines.append(f"Studio TUI unavailable: {reason}")
    if _module_available("textual"):
        lines.append("Textual is installed but studio.shell could not be loaded.")
    else:
        lines.append("Install optional UI dependencies (textual, rich) to enable the full-screen Studio.")
    lines.append("Plain fallback active; pass --help for command-line options.")
    try:
        sys.stdout.write("\n".join(lines) + "\n")
        sys.stdout.flush()
    except BrokenPipeError:
        return 0
    except OSError:
        return EXIT_TUI_UNAVAILABLE
    return 0


def launch_studio(
    options: EntryOptions,
    project: Optional[ProjectRef],
    *,
    env: Optional[Mapping[str, str]] = None,
) -> int:
    """Open the Studio TUI/project and return a process exit code."""

    del env
    if options.json_mode:
        return _print_json_overview(options, project)

    tokens = _shell_tokens(options, project)
    try:
        from studio.shell.cli import main as shell_main  # lazy optional UI import
    except Exception as exc:
        return _fallback_plain(options, project, f"{type(exc).__name__}: {exc}")

    try:
        result = shell_main(tokens)
    except KeyboardInterrupt:
        raise
    except SystemExit as exc:
        code = exc.code
        if code is None:
            return 0
        if isinstance(code, int):
            return code
        try:
            sys.stderr.write(f"{code}\n")
        except OSError:
            pass
        return 1
    except BrokenPipeError:
        return 0
    except Exception as exc:
        return _fallback_plain(options, project, f"{type(exc).__name__}: {exc}")
    try:
        return int(result) if result is not None else 0
    except (TypeError, ValueError):
        return 0


__all__ = ["launch_studio", "overview_payload"]
