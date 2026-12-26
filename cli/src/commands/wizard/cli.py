"""Argparse command surface for the QWAN first-open project wizard.

Provides the ``qwan wizard`` command (alias ``qwan project``) with three
output modes (human/Rich, plain, JSON envelope), non-interactive flags,
Textual/line interactive flows, and standalone ``python -m commands.wizard``
execution. Integration hooks:

* :func:`register_parser` / :func:`add_parser` / :func:`register` attach the
  parser to a subparsers action and set ``func=run_from_namespace``.
* :func:`build_parser` builds a standalone parser.
* :func:`run` accepts an argv sequence or a parsed ``argparse.Namespace``.
* :func:`main` is the console/module entry point returning an exit code.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import replace
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, TextIO, Tuple

from project import (
    TEMPLATE_ALIASES,
    CURRENT_SCHEMA_VERSION,
    EXIT_CONFLICT,
    EXIT_FAILURE,
    EXIT_NOT_FOUND,
    EXIT_OK,
    EXIT_PROJECT,
    EXIT_TUI_UNAVAILABLE,
    EXIT_USAGE,
    PathNotFoundError,
    ProjectError,
    ProjectIOError,
    TEMPLATES,
    TuiUnavailableError,
    UsageError,
    find_project_root,
    get_template,
    has_project_marker,
    list_templates,
    normalize_template,
    tool_version,
)
from project.schema import SettingsSchema

from .flow import FirstOpenOptions, FirstOpenOutcome, first_open
from .prompts import PromptCancelled, collect_line_answers
from .render import (
    rich_available,
    render_cancelled,
    render_error,
    render_outcome,
    render_templates,
)
from .tui import run_tui, tui_available

PROG = "qwan wizard"
COMMAND_NAME = "wizard"
COMMAND_ALIASES = ("project",)
FORMATS = ("auto", "human", "rich", "plain", "json")
EXIT_CANCELLED = 9


def _cli_version() -> str:
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidate = parent / "VERSION"
        try:
            if candidate.is_file():
                value = candidate.read_text(encoding="utf-8").strip()
                if value:
                    return value
        except OSError:
            continue
    return "2.0.0"


def _knob_arg(value: str) -> Tuple[str, Any]:
    if "=" not in value:
        raise argparse.ArgumentTypeError(
            "knob override must use PATH=VALUE syntax, e.g. model.context.max_context_tokens=4096"
        )
    path, raw = value.split("=", 1)
    path = path.strip()
    if not path:
        raise argparse.ArgumentTypeError("knob path must not be empty")
    raw = raw.strip()
    try:
        parsed = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        parsed = raw
    return path, parsed


def _add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "path",
        nargs="?",
        metavar="PATH",
        help=(
            "project directory to create or open (default: current directory / "
            "nearest parent project)"
        ),
    )
    parser.add_argument(
        "-t",
        "--template",
        "--preset",
        dest="template",
        default="chat",
        metavar="NAME",
        help=(
            "template preset: chat, rag, train, agent or an alias "
            "(default: chat)"
        ),
    )
    parser.add_argument("--name", metavar="TEXT", help="project display name")
    parser.add_argument(
        "--description", metavar="TEXT", help="short project description (<=1024 chars)"
    )
    parser.add_argument("--author", metavar="TEXT", help="project author/maintainer")
    parser.add_argument("--license", metavar="SPDX", help="project license identifier")

    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--open",
        dest="mode",
        action="store_const",
        const="open",
        help="open/reopen an existing project instead of creating one",
    )
    mode_group.add_argument(
        "--create",
        dest="mode",
        action="store_const",
        const="create",
        help="create a new project (fails on an existing initialized project without --force)",
    )
    parser.set_defaults(mode="auto")

    behavior = parser.add_argument_group("creation and lifecycle")
    behavior.add_argument(
        "-f",
        "--force",
        action="store_true",
        help="overwrite generated files (qwan.json/README/metadata) in an existing directory",
    )
    behavior.add_argument(
        "-n",
        "--dry-run",
        action="store_true",
        help="plan and validate without writing any files",
    )
    behavior.add_argument(
        "--migrate",
        action="store_true",
        help="upgrade an older qwan.json schema version to the current version",
    )
    behavior.add_argument(
        "--repair-layout",
        action="store_true",
        help="create missing standard project folders when opening a project",
    )
    behavior.add_argument(
        "--check",
        "--validate-only",
        dest="check",
        action="store_true",
        help="validate an existing project without modifying it",
    )
    behavior.add_argument(
        "--readme",
        dest="include_readme",
        action="store_true",
        default=True,
        help="generate README.md (default)",
    )
    behavior.add_argument(
        "--no-readme",
        dest="include_readme",
        action="store_false",
        help="skip README.md generation",
    )
    behavior.add_argument(
        "--metadata",
        dest="include_metadata",
        action="store_true",
        default=True,
        help="generate .qwan/project.json metadata (default)",
    )
    behavior.add_argument(
        "--no-metadata",
        dest="include_metadata",
        action="store_false",
        help="skip .qwan/project.json metadata generation",
    )
    behavior.add_argument(
        "--knob",
        action="append",
        default=[],
        type=_knob_arg,
        metavar="PATH=VALUE",
        help="override a schema knob (repeatable, JSON literal or bare string)",
    )
    behavior.add_argument(
        "--schema",
        metavar="PATH",
        help="explicit qwan.schema.json path (default: repository schema)",
    )
    behavior.add_argument(
        "--cwd",
        metavar="DIR",
        help="base working directory for relative project paths",
    )

    discovery = parser.add_argument_group("listing")
    discovery.add_argument(
        "--list-templates",
        dest="list_templates",
        action="store_true",
        help="list available project templates and exit",
    )
    discovery.add_argument(
        "--list-presets",
        dest="list_presets",
        action="store_true",
        help="list available project presets (synonym for --list-templates)",
    )

    interaction = parser.add_argument_group("interaction")
    interaction.add_argument(
        "--no-input",
        dest="no_input",
        action="store_true",
        help="never prompt; use flags and defaults",
    )
    interaction.add_argument(
        "-y",
        "--yes",
        action="store_true",
        help="accept defaults and skip interactive prompts",
    )
    tui_group = interaction.add_mutually_exclusive_group()
    tui_group.add_argument(
        "--tui",
        dest="tui",
        action="store_true",
        default=None,
        help="force the full-screen Textual wizard (requires a TTY)",
    )
    tui_group.add_argument(
        "--no-tui",
        dest="tui",
        action="store_false",
        help="disable the Textual wizard and use line prompts/plain output",
    )

    output = parser.add_argument_group("output")
    output.add_argument("--json", action="store_true", help="emit a JSON envelope")
    output.add_argument("--plain", action="store_true", help="emit stable plain text")
    output.add_argument(
        "--format",
        dest="format",
        choices=FORMATS,
        default="auto",
        help="output format (default: auto)",
    )
    output.add_argument(
        "--no-color",
        dest="color",
        action="store_const",
        const="never",
        default="auto",
        help="disable ANSI color",
    )
    output.add_argument(
        "--color",
        dest="color",
        choices=("auto", "always", "never"),
        help="color policy (auto, always, never)",
    )
    output.add_argument(
        "-q", "--quiet", action="store_true", help="suppress warnings and next-step hints"
    )


def _configure_parser(parser: argparse.ArgumentParser, command: str) -> argparse.ArgumentParser:
    parser.set_defaults(
        func=run_from_namespace,
        wizard_handler=run_from_namespace,
        wizard_command=command,
    )
    return parser


def register_parser(
    subparsers: "argparse._SubParsersAction[argparse.ArgumentParser]",
    command: str = COMMAND_NAME,
    aliases: Sequence[str] = (),
) -> argparse.ArgumentParser:
    """Attach the ``wizard`` subcommand to an argparse subparsers action."""
    parser = subparsers.add_parser(
        command,
        aliases=list(aliases),
        help="first-open project wizard: create, open, validate, or migrate a project",
        description=(
            "Create or open a local QWAN project filetree (qwan.json, corpus/, "
            "models/, adapters/, traces/, indexes/, logs/). Uses schema defaults "
            "plus a template preset knob diff."
        ),
        epilog=(
            "examples:\n"
            "  qwan wizard ./my-agent --template agent\n"
            "  qwan wizard ./assistant --template rag --name \"Docs QA\"\n"
            "  qwan wizard --open\n"
            "  qwan wizard --check --json\n"
            "  qwan wizard --template train --dry-run --plain\n"
            "  qwan wizard --list-templates --json\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    _add_arguments(parser)
    return _configure_parser(parser, command)


def add_parser(
    subparsers: "argparse._SubParsersAction[argparse.ArgumentParser]",
    command: str = COMMAND_NAME,
    aliases: Sequence[str] = (),
) -> argparse.ArgumentParser:
    """Alias for :func:`register_parser` for dispatchers that expect add_parser."""
    return register_parser(subparsers, command=command, aliases=aliases)


def register(
    subparsers: "argparse._SubParsersAction[argparse.ArgumentParser]",
) -> Dict[str, argparse.ArgumentParser]:
    """Register wizard + project alias and return parsers by canonical name."""
    parser = register_parser(
        subparsers, command=COMMAND_NAME, aliases=COMMAND_ALIASES
    )
    return {COMMAND_NAME: parser}


def build_parser(prog: str = PROG) -> argparse.ArgumentParser:
    """Standalone parser for ``python -m commands.wizard`` and embedding."""
    parser = argparse.ArgumentParser(
        prog=prog,
        description=(
            "First-open QWAN project wizard. Creates a schema-valid qwan.json "
            "and project folders, or opens/validates/migrates an existing project."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "examples:\n"
            "  qwan wizard ./my-project --template chat\n"
            "  qwan wizard ./rag --preset rag --dry-run --plain\n"
            "  qwan wizard --open --migrate\n"
            "  qwan wizard --list-presets\n"
        ),
    )
    _add_arguments(parser)
    return _configure_parser(parser, COMMAND_NAME)


def _is_tty(stream: Optional[TextIO]) -> bool:
    if stream is None:
        return False
    try:
        return bool(stream.isatty())
    except Exception:
        return False


def _resolve_cwd(args: argparse.Namespace) -> Path:
    if args.cwd:
        path = Path(args.cwd).expanduser()
        try:
            resolved = path.resolve(strict=False)
        except OSError as exc:
            raise PathNotFoundError(f"invalid --cwd path '{args.cwd}': {exc}") from exc
        if not resolved.exists() or not resolved.is_dir():
            raise PathNotFoundError(
                f"--cwd directory does not exist: {resolved}",
                hint="pass an existing directory",
            )
        return resolved
    return Path.cwd().resolve()


def _knob_mapping(args: argparse.Namespace) -> Dict[str, Any]:
    mapping: Dict[str, Any] = {}
    for path, value in args.knob or []:
        mapping[path] = value
    return mapping


def _options_from_args(args: argparse.Namespace, cwd: Path) -> FirstOpenOptions:
    mode = args.mode if args.mode in ("auto", "open", "create") else "auto"
    check_only = bool(args.check)
    if check_only:
        mode = "open"
    return FirstOpenOptions(
        path=args.path,
        template=args.template,
        name=args.name,
        description=args.description,
        author=args.author,
        license=args.license,
        mode=mode,
        force=bool(args.force),
        dry_run=bool(args.dry_run),
        migrate=bool(args.migrate),
        repair_layout=bool(args.repair_layout),
        check_only=check_only,
        include_readme=bool(args.include_readme),
        include_metadata=bool(args.include_metadata),
        knob_overrides=_knob_mapping(args),
        schema_path=args.schema,
        cwd=str(cwd),
    )


def _json_requested(args: argparse.Namespace) -> bool:
    if args.json and args.plain:
        raise UsageError(
            "--json and --plain are mutually exclusive",
            code="E_FLAG_CONFLICT",
            hint="choose one output mode",
        )
    if args.format == "json" and args.plain:
        raise UsageError(
            "--format json conflicts with --plain",
            code="E_FLAG_CONFLICT",
        )
    if args.format == "plain" and args.json:
        raise UsageError(
            "--format plain conflicts with --json",
            code="E_FLAG_CONFLICT",
        )
    if args.tui is True and (
        args.json or args.plain or args.format in ("json", "plain")
    ):
        raise UsageError(
            "--tui conflicts with --json/--plain",
            code="E_FLAG_CONFLICT",
        )
    if args.tui is True and (args.no_input or args.yes):
        raise UsageError(
            "--tui conflicts with --no-input/--yes",
            code="E_FLAG_CONFLICT",
            hint="run in a TTY without --no-input/--yes, or omit --tui",
        )
    if args.tui is True and args.check:
        raise UsageError(
            "--tui conflicts with --check",
            code="E_FLAG_CONFLICT",
        )
    if args.mode == "create" and args.check:
        raise UsageError(
            "--create and --check are mutually exclusive",
            code="E_FLAG_CONFLICT",
        )
    if args.check and (args.migrate or args.repair_layout):
        raise UsageError(
            "--check is validate-only and conflicts with --migrate/--repair-layout",
            code="E_FLAG_CONFLICT",
            hint="run --check alone, or perform an explicit --migrate/--repair-layout",
        )
    return bool(args.json or args.format == "json")


def _has_existing_project(args: argparse.Namespace, cwd: Path) -> bool:
    if args.path:
        target = Path(args.path).expanduser()
        if not target.is_absolute():
            target = cwd / target
        target = target.resolve(strict=False)
        if target.is_file():
            return target.name == "qwan.json"
        if target.is_dir():
            if has_project_marker(target):
                return True
            if args.mode == "open" or args.check:
                return find_project_root(target) is not None
        return False
    return find_project_root(cwd) is not None


def _should_prompt(
    args: argparse.Namespace,
    cwd: Path,
    *,
    stdin: TextIO,
    stdout: TextIO,
    json_mode: bool,
) -> bool:
    if json_mode or args.no_input or args.yes or args.dry_run or args.check:
        return False
    if args.list_templates or args.list_presets:
        return False
    if args.mode == "open":
        return False
    if not (_is_tty(stdin) and _is_tty(stdout)):
        return False
    existing = _has_existing_project(args, cwd)
    if args.mode == "auto" and existing and not args.force:
        return False
    return True


def _diagnostic_from_warning(message: str) -> Dict[str, Any]:
    return {"severity": "warning", "code": "W_WIZARD", "message": str(message)}


def _diagnostics_from_error(error: ProjectError) -> List[Dict[str, Any]]:
    diagnostics: List[Dict[str, Any]] = []
    for issue in (error.issues or [])[:20]:
        diagnostics.append(
            {
                "severity": "error",
                "code": error.code,
                "message": str(issue),
                "source": "cli",
            }
        )
    return diagnostics


def emit_json_envelope(
    stream: TextIO,
    *,
    data: Any,
    ok: bool,
    elapsed_ms: int,
    warnings: Sequence[str] = (),
    error: Optional[ProjectError] = None,
) -> None:
    diagnostics: List[Dict[str, Any]] = [
        _diagnostic_from_warning(message) for message in warnings
    ]
    error_payload: Optional[Dict[str, Any]] = None
    if not ok:
        if error is not None:
            error_payload = {
                "code": error.code,
                "message": error.message,
                "exit_code": error.exit_code,
            }
            if error.detail:
                error_payload["detail"] = error.detail
            if error.hint:
                error_payload["hint"] = error.hint
            diagnostics.extend(_diagnostics_from_error(error))
        else:
            error_payload = {
                "code": "E_FAILED",
                "message": "wizard failed",
                "exit_code": EXIT_FAILURE,
            }
    envelope = {
        "schema_version": "1.0",
        "ok": bool(ok),
        "status": "ok" if ok else "error",
        "command": COMMAND_NAME,
        "data": data if ok else None,
        "diagnostics": diagnostics,
        "error": error_payload,
        "meta": {
            "qwan_version": _cli_version(),
            "elapsed_ms": max(0, int(elapsed_ms)),
            "mode": "json",
            "profile": None,
        },
    }
    stream.write(json.dumps(envelope, ensure_ascii=False) + "\n")
    try:
        stream.flush()
    except Exception:
        pass


def _use_rich(args: argparse.Namespace, stdout: TextIO, json_mode: bool) -> bool:
    if json_mode or args.plain or args.format == "plain":
        return False
    if args.format in ("human", "rich"):
        return rich_available()
    if args.format == "auto":
        return _is_tty(stdout) and rich_available()
    return False


def _display_outcome(
    outcome: FirstOpenOutcome,
    *,
    args: argparse.Namespace,
    stdout: TextIO,
    json_mode: bool,
    elapsed_ms: float,
    use_rich: bool,
) -> None:
    warnings = [] if args.quiet else list(outcome.warnings)
    if args.quiet:
        outcome = replace(outcome, warnings=[], next_steps=[])
    if json_mode:
        emit_json_envelope(
            stdout,
            data=outcome.to_dict(),
            ok=True,
            elapsed_ms=int((time.monotonic() - elapsed_ms) * 1000),
            warnings=warnings,
        )
        return
    render_outcome(stdout, outcome, use_rich=use_rich)


def _handle_templates_listing(
    args: argparse.Namespace,
    *,
    stdout: TextIO,
    json_mode: bool,
    use_rich: bool,
    elapsed_ms: float,
) -> int:
    templates = [template.to_dict() for template in list_templates()]
    if json_mode:
        emit_json_envelope(
            stdout,
            data={
                "templates": templates,
                "presets": templates,
                "aliases": dict(sorted(TEMPLATE_ALIASES.items())),
            },
            ok=True,
            elapsed_ms=int((time.monotonic() - elapsed_ms) * 1000),
        )
        return EXIT_OK
    heading = (
        "Project presets (templates)"
        if args.list_presets and not args.list_templates
        else "Project templates (presets)"
    )
    render_templates(stdout, use_rich=use_rich, heading=heading)
    return EXIT_OK


def run_from_namespace(
    args: argparse.Namespace,
    *,
    stdin: Optional[TextIO] = None,
    stdout: Optional[TextIO] = None,
    stderr: Optional[TextIO] = None,
) -> int:
    """Execute parsed CLI args and return a process exit code."""
    stdin = stdin if stdin is not None else sys.stdin
    stdout = stdout if stdout is not None else sys.stdout
    stderr = stderr if stderr is not None else sys.stderr
    started = time.monotonic()
    json_mode = bool(
        getattr(args, "json", False) or getattr(args, "format", None) == "json"
    )
    use_rich = False
    try:
        json_mode = _json_requested(args)
        cwd = _resolve_cwd(args)
        use_rich = _use_rich(args, stdout, json_mode)

        if args.list_templates or args.list_presets:
            return _handle_templates_listing(
                args,
                stdout=stdout,
                json_mode=json_mode,
                use_rich=use_rich,
                elapsed_ms=started,
            )

        # Fail fast on an invalid template before prompting.
        try:
            normalize_template(args.template)
        except ProjectError:
            raise

        options = _options_from_args(args, cwd)
        outcome: Optional[FirstOpenOutcome] = None

        if args.tui is True:
            if not (_is_tty(stdin) and _is_tty(stdout)):
                raise TuiUnavailableError(
                    "--tui requires an interactive terminal",
                    hint="run in a TTY or use --plain / --json / --no-tui",
                )
            if not tui_available():
                raise TuiUnavailableError(
                    "Textual is not installed; cannot launch --tui",
                    hint="run without --tui, or use --plain / --json",
                )
            outcome = run_tui(options)
            if outcome is None:
                render_cancelled(stderr)
                return EXIT_CANCELLED
        elif _should_prompt(args, cwd, stdin=stdin, stdout=stdout, json_mode=json_mode):
            if args.tui is None and tui_available():
                outcome = run_tui(options)
                if outcome is None:
                    render_cancelled(stderr)
                    return EXIT_CANCELLED
            else:
                try:
                    answers = collect_line_answers(
                        stdin,
                        stderr,
                        initial_path=args.path,
                        initial_template=args.template,
                        initial_name=args.name,
                        initial_description=args.description,
                        initial_readme=args.include_readme,
                        initial_metadata=args.include_metadata,
                    )
                except PromptCancelled:
                    render_cancelled(stderr)
                    return EXIT_CANCELLED
                if not answers.confirmed:
                    render_cancelled(stderr)
                    return EXIT_CANCELLED
                options = replace(
                    options,
                    path=answers.path,
                    template=answers.template,
                    name=answers.name,
                    description=answers.description,
                    include_readme=answers.include_readme,
                    include_metadata=answers.include_metadata,
                )
                outcome = first_open(options)

        if outcome is None:
            outcome = first_open(options)

        _display_outcome(
            outcome,
            args=args,
            stdout=stdout,
            json_mode=json_mode,
            elapsed_ms=started,
            use_rich=use_rich,
        )
        return EXIT_OK
    except KeyboardInterrupt:
        if json_mode:
            cancel = ProjectError(
                "project setup cancelled",
                code="E_CANCELLED",
                exit_code=EXIT_CANCELLED,
            )
            emit_json_envelope(
                stdout,
                data=None,
                ok=False,
                elapsed_ms=int((time.monotonic() - started) * 1000),
                error=cancel,
            )
        else:
            render_cancelled(stderr)
        return EXIT_CANCELLED
    except ProjectError as exc:
        if json_mode:
            emit_json_envelope(
                stdout,
                data=None,
                ok=False,
                elapsed_ms=int((time.monotonic() - started) * 1000),
                error=exc,
            )
        else:
            render_error(stderr, exc, use_rich=use_rich)
        return int(exc.exit_code)
    except OSError as exc:
        wrapped = ProjectIOError(
            f"filesystem error: {exc}",
            code="E_IO",
            exit_code=getattr(exc, "errno", None) in (13, 30) and 6 or 1,
        )
        if json_mode:
            emit_json_envelope(
                stdout,
                data=None,
                ok=False,
                elapsed_ms=int((time.monotonic() - started) * 1000),
                error=wrapped,
            )
        else:
            render_error(stderr, wrapped, use_rich=use_rich)
        return int(wrapped.exit_code)
    except Exception as exc:  # defensive: keep CLI output clean
        internal = ProjectError(
            f"internal wizard error: {type(exc).__name__}: {exc}",
            code="E_INTERNAL",
            exit_code=EXIT_FAILURE,
        )
        if json_mode:
            emit_json_envelope(
                stdout,
                data=None,
                ok=False,
                elapsed_ms=int((time.monotonic() - started) * 1000),
                error=internal,
            )
        else:
            render_error(stderr, internal, use_rich=use_rich)
        return EXIT_FAILURE


def run(
    argv: Optional[Sequence[str] | argparse.Namespace] = None,
    *,
    stdin: Optional[TextIO] = None,
    stdout: Optional[TextIO] = None,
    stderr: Optional[TextIO] = None,
) -> int:
    """Run the wizard from a Namespace or argv sequence (default: sys.argv)."""
    if isinstance(argv, argparse.Namespace):
        return run_from_namespace(argv, stdin=stdin, stdout=stdout, stderr=stderr)
    parser = build_parser()
    namespace = parser.parse_args(list(argv) if argv is not None else None)
    return run_from_namespace(namespace, stdin=stdin, stdout=stdout, stderr=stderr)


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Console-script/module entry point."""
    return run(argv)


def add_command_parser(
    subparsers: "argparse._SubParsersAction[argparse.ArgumentParser]",
    command: str = COMMAND_NAME,
) -> argparse.ArgumentParser:
    """Attach one wizard parser (compatibility helper)."""
    return register_parser(subparsers, command=command)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
