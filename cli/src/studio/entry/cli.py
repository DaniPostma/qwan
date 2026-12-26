"""Top-level command dispatch for the global ``qwan-studio`` entry point."""

from __future__ import annotations

import json
import os
import sys
from typing import Optional, Sequence

from .completions import run_complete_command
from .doctor import run_doctor
from .errors import (
    EXIT_FAILED,
    EXIT_OK,
    EXIT_SIGNAL,
    StudioError,
    debug_traceback,
    emit_error,
)
from .lifecycle_bridge import delegate, fallback_action
from .parser import PROG, EntryOptions, parse_args
from .projects import ProjectRef, resolve_project
from .tui import launch_studio
from .version import __version__


def _json_requested(raw: Sequence[str]) -> bool:
    for token in raw:
        if token == "--":
            break
        if token == "--json":
            return True
    return False


def _print_help() -> int:
    from .parser import build_parser

    text = build_parser().format_help()
    try:
        sys.stdout.write(text)
        if not text.endswith("\n"):
            sys.stdout.write("\n")
        sys.stdout.flush()
    except BrokenPipeError:
        return EXIT_OK
    except OSError:
        return EXIT_FAILED
    return EXIT_OK


def _print_version(json_mode: bool = False) -> int:
    try:
        if json_mode:
            payload = {
                "schema_version": "1.0",
                "ok": True,
                "status": "ok",
                "command": "qwan-studio version",
                "data": {"version": __version__, "python": sys.version.split()[0]},
                "diagnostics": [],
                "error": None,
            }
            sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
        else:
            sys.stdout.write(f"{PROG} {__version__}\n")
        sys.stdout.flush()
    except BrokenPipeError:
        return EXIT_OK
    except OSError:
        return EXIT_FAILED
    return EXIT_OK


def _resolve_if_needed(
    value: Optional[str],
    *,
    env: dict[str, str],
) -> Optional[ProjectRef]:
    if value is None:
        return None
    return resolve_project(value, env=env)


def _run_doctor(options: EntryOptions, project: Optional[ProjectRef], env: dict[str, str]) -> int:
    project_value = project.path_str if project is not None else None
    delegated = delegate(
        "doctor",
        project=project_value,
        argv=options.extra,
        json_mode=options.json_mode,
        interactive=bool(sys.stdin.isatty() and sys.stdout.isatty()),
        stream=sys.stdout,
        env=env,
    )
    if delegated is not None:
        return int(delegated)
    return run_doctor(project, json_mode=options.json_mode, env=env)


def _run_lifecycle(options: EntryOptions, env: dict[str, str]) -> int:
    project_value = options.project
    delegated = delegate(
        options.route,
        project=project_value,
        argv=options.extra,
        json_mode=bool(options.json_mode or "--json" in options.extra),
        interactive=bool(sys.stdin.isatty() and sys.stdout.isatty()),
        stream=sys.stdout,
        env=env,
    )
    if delegated is not None:
        return int(delegated)
    return int(fallback_action(options.route, options.extra, env=env))


def _run_studio(options: EntryOptions, env: dict[str, str]) -> int:
    project = _resolve_if_needed(options.project, env=env)
    return launch_studio(options, project, env=env)


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Run ``qwan-studio`` and return a process exit code."""

    raw = list(sys.argv[1:] if argv is None else argv)
    if raw and raw[0] in ("__complete", "--complete"):
        return run_complete_command(raw[1:])

    env = dict(os.environ)
    json_hint = _json_requested(raw)

    try:
        options = parse_args(raw)
        json_hint = json_hint or options.json_mode

        if options.route == "help":
            return _print_help()
        if options.route == "version":
            return _print_version(options.json_mode)
        if options.route == "doctor":
            project = _resolve_if_needed(options.project, env=env)
            return _run_doctor(options, project, env)
        if options.route in ("update", "uninstall"):
            return _run_lifecycle(options, env)
        return _run_studio(options, env)

    except StudioError as exc:
        return emit_error(exc, prog=PROG, json_mode=json_hint)
    except KeyboardInterrupt:
        error = StudioError(
            "E_INTERRUPTED",
            "interrupted",
            EXIT_SIGNAL,
            hints=("Re-run the command if the interruption was accidental",),
        )
        return emit_error(error, prog=PROG, json_mode=json_hint)
    except BrokenPipeError:
        return EXIT_OK
    except SystemExit as exc:
        code = exc.code
        if code is None:
            return EXIT_OK
        if isinstance(code, int):
            return code
        try:
            sys.stderr.write(f"{code}\n")
        except OSError:
            pass
        return EXIT_FAILED
    except Exception as exc:
        debug_traceback(exc)
        error = StudioError(
            "E_INTERNAL",
            f"unexpected error: {exc}",
            EXIT_FAILED,
            hints=("Re-run with QWAN_DEBUG=1 for a traceback",),
            detail={"type": type(exc).__name__},
        )
        return emit_error(error, prog=PROG, json_mode=json_hint)


def run(argv: Optional[Sequence[str]] = None) -> int:
    """Alias for :func:`main`."""

    return main(argv)


__all__ = ["main", "run"]
