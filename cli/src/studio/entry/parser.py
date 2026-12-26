"""Argument parser for the global ``qwan-studio`` command.

Parsing is deliberately stdlib-only and tolerant of plugin/lifecycle flags:
the route flags ``--doctor``, ``--update`` and ``--uninstall`` split the
argument vector at the route token and forward everything after it unchanged
to the lifecycle handler, so options such as ``--update --channel beta
--dry-run`` are never misparsed as positional project names.

Exit/error policy:
* argparse syntax errors become :class:`StudioError` with code ``E_USAGE`` and
  exit code 2;
* conflicting routes or flags become ``E_FLAG_CONFLICT`` / exit 2;
* unknown arguments for the Studio TUI route become ``E_USAGE`` / exit 2.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from typing import Optional, Sequence

from .errors import EXIT_USAGE, StudioError

PROG = "qwan-studio"
SCREENS = (
    "workspace",
    "home",
    "recent",
    "help",
    "palette",
    "notifications",
    "onboarding",
    "compiler",
    "train",
    "inspect",
    "run",
    "chat",
    "plugins",
    "doctor",
)
COLOR_CHOICES = ("auto", "truecolor", "256", "16", "none")

ROUTE_ALIASES = {
    "help": "--help",
    "version": "--version",
    "doctor": "--doctor",
    "update": "--update",
    "uninstall": "--uninstall",
}
LIFECYCLE_ROUTE_FLAGS = {"--doctor": "doctor", "--update": "update", "--uninstall": "uninstall"}
ROUTE_FLAGS = {
    "--help": "help",
    "-h": "help",
    "--version": "version",
    "-V": "version",
    "--doctor": "doctor",
    "--update": "update",
    "--uninstall": "uninstall",
}

# Options that consume the following argument; used while locating a route.
_VALUE_FLAGS = {
    "--project",
    "-p",
    "--theme",
    "--model",
    "--screen",
    "--keys",
}


class StudioArgumentParser(argparse.ArgumentParser):
    """ArgumentParser that raises :class:`StudioError` instead of exiting."""

    def error(self, message: str) -> None:  # type: ignore[override]
        raise StudioError(
            "E_USAGE",
            message,
            EXIT_USAGE,
            hints=(f"Re-run '{PROG} --help' for usage",),
        )


@dataclass
class EntryOptions:
    """Normalized entry-point options."""

    route: str = "studio"
    project: Optional[str] = None
    project_from_option: bool = False
    plain: bool = False
    rich: bool = False
    no_tui: bool = False
    json_mode: bool = False
    no_color: bool = False
    ascii_mode: bool = False
    theme: Optional[str] = None
    model: Optional[str] = None
    screen: Optional[str] = None
    keys: str = ""
    no_onboarding: bool = False
    extra: list[str] = field(default_factory=list)


def build_parser() -> StudioArgumentParser:
    parser = StudioArgumentParser(
        prog=PROG,
        add_help=False,
        description=(
            "Open the QWAN Studio terminal workbench, or manage the local "
            "QWAN Studio installation."
        ),
        usage=f"{PROG} [PROJECT | --project PATH] [Studio options]\n"
        f"       {PROG} --doctor [--json] [--project PATH]\n"
        f"       {PROG} --update [OPTIONS...]\n"
        f"       {PROG} --uninstall [OPTIONS...]\n"
        f"       {PROG} --version | --help",
        epilog=(
            "Routes:\n"
            "  (no arguments)          open the full-screen Studio TUI\n"
            "  PROJECT                 open PROJECT (path or known project name)\n"
            "  --project, -p PATH      open the given project directory\n"
            "  --doctor                diagnose the Studio/PATH/project environment\n"
            "  --update                update the local QWAN Studio installation\n"
            "  --uninstall             uninstall the local QWAN Studio installation\n"
            "  --version, -V           print the Studio version and exit\n"
            "  --help, -h              print this help and exit\n"
            "\n"
            "The bare words 'doctor', 'update', 'uninstall', 'version' and 'help'\n"
            "are accepted as aliases when they are the first argument. Use a path\n"
            "such as './doctor' to open a project directory that has that name.\n"
            "\n"
            "Environment:\n"
            "  QWAN_STUDIO_TIMEOUT     optional lifecycle/tool timeout in seconds\n"
            "  QWAN_STUDIO_STATE_DIR   override the shell state directory\n"
            "  QWAN_STUDIO_PYTHON      Python interpreter used by the sh launcher\n"
            "  QWAN_CLI_SRC            cli/src directory used by the sh launcher\n"
            "  QWAN_PROJECT_DIRS       path-list of extra directories to search\n"
            "                          when resolving a bare project name\n"
            "  QWAN_DEBUG=1            print tracebacks/detail diagnostics to stderr\n"
            "\n"
            "Exit codes: 0 ok, 1 failed, 2 usage, 3 config, 4 not found,\n"
            "5 conflict, 6 permission, 7 backend, 8 integrity, 9 cancelled,\n"
            "12 TUI unavailable, 14 platform, 130 interrupted."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("project", nargs="?", default=None, metavar="PROJECT")
    parser.add_argument(
        "-p",
        "--project",
        dest="project_opt",
        default=None,
        metavar="PATH",
        help="project directory or known project name to open",
    )
    parser.add_argument("-V", "--version", action="store_true", help="print version and exit")
    parser.add_argument("-h", "--help", dest="show_help", action="store_true", help="show help and exit")
    parser.add_argument("--doctor", action="store_true", help="run Studio environment diagnostics")
    parser.add_argument("--update", action="store_true", help="delegate to lifecycle update")
    parser.add_argument("--uninstall", action="store_true", help="delegate to lifecycle uninstall")

    tui = parser.add_argument_group("Studio launch options")
    tui.add_argument("--plain", action="store_true", help="render a plain one-shot Studio frame (no TUI)")
    tui.add_argument("--rich", action="store_true", help="render a Rich one-shot Studio frame")
    tui.add_argument(
        "--no-tui",
        "--overview",
        dest="no_tui",
        action="store_true",
        help="print a non-interactive overview instead of opening the TUI",
    )
    tui.add_argument("--json", dest="json_mode", action="store_true", help="emit a JSON overview/diagnostic")
    tui.add_argument("--no-color", action="store_true", help="disable colour output")
    tui.add_argument("--ascii", action="store_true", help="force ASCII glyphs")
    tui.add_argument("--theme", metavar="NAME", default=None, help="Studio theme name")
    tui.add_argument("--model", metavar="SPEC", default=None, help="model spec/artifact to select")
    tui.add_argument("--screen", choices=SCREENS, default=None, help="open a specific Studio screen")
    tui.add_argument("--keys", default="", metavar="KEYS", help="comma-separated keys to apply headlessly")
    tui.add_argument("--no-onboarding", action="store_true", help="do not show onboarding on start")
    return parser


def _normalize_alias(argv: list[str]) -> list[str]:
    if argv and argv[0] in ROUTE_ALIASES:
        return [ROUTE_ALIASES[argv[0]], *argv[1:]]
    return argv


def _split_lifecycle_route(argv: list[str]) -> tuple[list[str], Optional[str], list[str]]:
    """Split *argv* at the first lifecycle route flag.

    Returns ``(prefix, route, passthrough)``.  The passthrough list starts
    immediately after the route token and is intentionally left unparsed.
    """

    i = 0
    n = len(argv)
    while i < n:
        token = argv[i]
        if token == "--":
            break
        if token in LIFECYCLE_ROUTE_FLAGS:
            return argv[:i], LIFECYCLE_ROUTE_FLAGS[token], argv[i + 1 :]
        if token in _VALUE_FLAGS:
            i += 2
            continue
        # --flag=value for value-taking options does not consume the next token.
        if token.startswith("-") and "=" in token:
            i += 1
            continue
        i += 1
    return argv, None, []


def parse_args(argv: Optional[Sequence[str]] = None) -> EntryOptions:
    """Parse *argv* into :class:`EntryOptions` or raise :class:`StudioError`."""

    raw = list(argv) if argv is not None else []
    raw = _normalize_alias(raw)

    parser = build_parser()
    prefix, lifecycle_route, passthrough = _split_lifecycle_route(raw)

    # Other route flags after a lifecycle route are conflicts, not passthrough.
    for token in passthrough:
        if token == "--":
            break
        if token in ROUTE_FLAGS and ROUTE_FLAGS[token] in ("doctor", "update", "uninstall"):
            raise StudioError(
                "E_FLAG_CONFLICT",
                f"--{lifecycle_route} conflicts with --{ROUTE_FLAGS[token]}",
                EXIT_USAGE,
                hints=("Choose exactly one of --doctor, --update, --uninstall, or a Studio launch",),
            )

    args, unknown = parser.parse_known_args(prefix)

    options = EntryOptions(
        project=args.project,
        project_from_option=bool(args.project_opt),
        plain=bool(args.plain),
        rich=bool(args.rich),
        no_tui=bool(args.no_tui),
        json_mode=bool(args.json_mode),
        no_color=bool(args.no_color),
        ascii_mode=bool(args.ascii),
        theme=args.theme,
        model=args.model,
        screen=args.screen,
        keys=str(args.keys or ""),
        no_onboarding=bool(args.no_onboarding),
        extra=list(passthrough),
    )

    if args.project_opt is not None:
        if not str(args.project_opt).strip():
            raise StudioError(
                "E_USAGE",
                "--project requires a non-empty path or project name",
                EXIT_USAGE,
            )
        if options.project is not None:
            raise StudioError(
                "E_FLAG_CONFLICT",
                "a positional project and --project cannot be combined",
                EXIT_USAGE,
                hints=("Pass the project either positionally or with --project, not both",),
            )
        options.project = str(args.project_opt)
        options.project_from_option = True

    if options.project is not None and not str(options.project).strip():
        raise StudioError("E_USAGE", "project must not be empty", EXIT_USAGE)

    route_flags: list[str] = []
    if args.show_help:
        route_flags.append("help")
    if args.version:
        route_flags.append("version")
    if lifecycle_route:
        route_flags.append(lifecycle_route)
    if len(route_flags) > 1:
        raise StudioError(
            "E_FLAG_CONFLICT",
            "conflicting routes: " + ", ".join(f"--{flag}" for flag in route_flags),
            EXIT_USAGE,
            hints=(f"Run '{PROG} --help' for supported route combinations",),
        )

    if unknown:
        raise StudioError(
            "E_USAGE",
            f"unrecognized argument: {unknown[0]}",
            EXIT_USAGE,
            hints=(f"Re-run '{PROG} --help' for usage",),
            detail={"unknown": list(unknown)},
        )

    if lifecycle_route:
        options.route = lifecycle_route
    elif args.show_help:
        options.route = "help"
    elif args.version:
        options.route = "version"
    else:
        options.route = "studio"

    # Flag conflicts.
    if options.plain and options.rich:
        raise StudioError(
            "E_FLAG_CONFLICT",
            "--plain and --rich are mutually exclusive",
            EXIT_USAGE,
        )
    if options.json_mode and options.plain:
        raise StudioError(
            "E_FLAG_CONFLICT",
            "--json and --plain are mutually exclusive",
            EXIT_USAGE,
        )
    if options.json_mode and options.rich:
        raise StudioError(
            "E_FLAG_CONFLICT",
            "--json and --rich are mutually exclusive",
            EXIT_USAGE,
        )

    if options.route == "doctor":
        # Accept --project/-p and --json after the route token as well.
        filtered: list[str] = []
        extra = list(options.extra)
        i = 0
        while i < len(extra):
            token = extra[i]
            if token == "--json":
                options.json_mode = True
                i += 1
                continue
            if token in ("--project", "-p") and i + 1 < len(extra):
                if options.project is not None:
                    raise StudioError(
                        "E_FLAG_CONFLICT",
                        "a positional project and --project cannot be combined",
                        EXIT_USAGE,
                        hints=("Pass the project either positionally or with --project, not both",),
                    )
                options.project = extra[i + 1]
                options.project_from_option = True
                i += 2
                continue
            if token.startswith("--project="):
                if options.project is not None:
                    raise StudioError(
                        "E_FLAG_CONFLICT",
                        "a positional project and --project cannot be combined",
                        EXIT_USAGE,
                        hints=("Pass the project either positionally or with --project, not both",),
                    )
                options.project = token.split("=", 1)[1]
                options.project_from_option = True
                i += 1
                continue
            filtered.append(token)
            i += 1
        options.extra = filtered

    if options.route in ("update", "uninstall") and options.project is not None:
        raise StudioError(
            "E_USAGE",
            f"a project argument is not accepted with --{options.route}",
            EXIT_USAGE,
            hints=(f"Run '{PROG} --{options.route} --help' for lifecycle options",),
        )

    if options.route == "studio" and options.json_mode:
        # JSON overview is a non-interactive surface.
        options.no_tui = True

    return options


__all__ = [
    "COLOR_CHOICES",
    "EntryOptions",
    "LIFECYCLE_ROUTE_FLAGS",
    "PROG",
    "ROUTE_ALIASES",
    "SCREENS",
    "StudioArgumentParser",
    "build_parser",
    "parse_args",
]
