"""Command-line entry point for ``qwan doctor``."""

from __future__ import annotations

import argparse
import importlib.metadata
import os
import sys
from typing import Any, Optional, Sequence

from .config import parse_bool
from .models import (
    EXIT_FAIL,
    EXIT_INTERNAL,
    EXIT_OK,
    EXIT_STRICT_WARN,
    EXIT_USAGE,
    CheckResult,
    CheckSpec,
    DoctorOptions,
    DoctorReport,
    Severity,
    base_context,
)
from .paths import find_repo_root, read_repo_version
from .registry import get_registry
from .render import (
    detect_glyph_mode,
    print_report,
    render_report_rich,
    render_report_text,
)
from .runner import export_report, run_doctor
from .tui import run_tui, textual_available


PROG = "qwan doctor"
FORMATS = ("text", "json", "markdown")


class DoctorUsageError(Exception):
    """Raised for invalid command line combinations."""


class DoctorArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # type: ignore[override]
        self.print_usage(sys.stderr)
        raise DoctorUsageError(message)


def _add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "checks",
        nargs="*",
        metavar="CHECK",
        help="Optional check ids to run (same as --check)",
    )
    parser.add_argument(
        "-c",
        "--check",
        action="append",
        default=[],
        metavar="ID",
        help="Run only this check id (repeatable; supports category prefix via --category)",
    )
    parser.add_argument(
        "--exclude",
        action="append",
        default=[],
        metavar="ID",
        help="Exclude a check id (repeatable)",
    )
    parser.add_argument(
        "--category",
        action="append",
        default=[],
        metavar="CAT",
        help="Run only checks in this category (repeatable)",
    )
    parser.add_argument(
        "--tag",
        action="append",
        default=[],
        metavar="TAG",
        help="Run only checks carrying this tag (repeatable)",
    )
    parser.add_argument(
        "--list-checks",
        action="store_true",
        help="List registered checks and exit",
    )
    parser.add_argument(
        "--format",
        "-f",
        choices=FORMATS,
        default=None,
        help="Output/report format (default: text; json with --json)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Shorthand for --format json (machine-readable output)",
    )
    parser.add_argument(
        "-o",
        "--output",
        metavar="PATH",
        default=None,
        help="Export report to PATH (format inferred from extension, or '-')",
    )
    parser.add_argument(
        "--fix",
        action="store_true",
        help="Include fix planning (dry-run by default; nothing is changed)",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Apply safe fixes (implies --fix); manual fixes are never applied",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Force dry-run fix planning (default when --fix is used without --apply)",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Exit code 2 when warnings are present",
    )
    parser.add_argument(
        "--tui",
        action="store_true",
        default=None,
        help="Force the interactive Textual TUI",
    )
    parser.add_argument(
        "--no-tui",
        action="store_true",
        default=False,
        help="Disable the TUI and use plain output (overrides auto-detection)",
    )
    parser.add_argument(
        "--plain",
        action="store_true",
        help="Plain text output without Rich styling/animations",
    )
    parser.add_argument(
        "--no-color",
        action="store_true",
        help="Disable colored output",
    )
    parser.add_argument(
        "--network",
        dest="network",
        action="store_const",
        const=True,
        default=None,
        help="Enable optional loopback-only network checks",
    )
    parser.add_argument(
        "--no-network",
        dest="network",
        action="store_const",
        const=False,
        help="Disable optional network checks",
    )
    parser.add_argument(
        "--deep-qbin",
        action="store_true",
        help="Verify full-file and per-section CRC32C on detected qbin files (slow)",
    )
    parser.add_argument(
        "--qbin",
        action="append",
        default=[],
        metavar="PATH",
        help="Explicit qbin file or directory to validate (repeatable)",
    )
    parser.add_argument(
        "--model-dir",
        action="append",
        default=[],
        metavar="DIR",
        help="Additional model directory to inspect (repeatable)",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=None,
        metavar="SECONDS",
        help="Timeout for version probes and loopback checks (default: 3.0)",
    )
    parser.add_argument(
        "--config",
        metavar="PATH",
        default=None,
        help="Explicit config file (highest precedence, like QWAN_CONFIG)",
    )
    parser.add_argument(
        "--quiet",
        "-q",
        action="store_true",
        help="Suppress report output (exit code only)",
    )
    parser.add_argument(
        "--verbose",
        "-v",
        action="store_true",
        help="Show per-check progress details",
    )
    parser.add_argument(
        "--version",
        action="store_true",
        help="Show doctor version and exit",
    )


def build_parser(prog: str = PROG) -> argparse.ArgumentParser:
    parser = DoctorArgumentParser(
        prog=prog,
        description=(
            "Diagnose the local QWAN CLI stack: Python/deps, terminal, config, "
            "environment, binaries, models, qbin integrity, install, PATH, disk, "
            "and optional loopback networking."
        ),
        epilog=(
            "Exit codes: 0 ok (warnings allowed unless --strict), 1 failures, "
            "2 warnings in strict mode, 3 internal error, 64 usage error."
        ),
    )
    _add_arguments(parser)
    return parser


def add_parser(subparsers: Any, name: str = "doctor", **kwargs: Any) -> argparse.ArgumentParser:
    """Register the doctor subcommand on a parent subparsers object."""

    parser = subparsers.add_parser(
        name,
        help="Run full-stack diagnostics",
        description="Full-stack diagnostics for the QWAN CLI.",
        **kwargs,
    )
    _add_arguments(parser)
    parser.set_defaults(_qwan_command="doctor")
    return parser


def _doctor_version() -> str:
    try:
        return importlib.metadata.version("qwan-cli")
    except Exception:
        return read_repo_version(find_repo_root())


def _bool_config(effective: dict[str, Any], *path: str) -> Optional[bool]:
    node: Any = effective
    for key in path:
        if not isinstance(node, dict) or key not in node:
            return None
        node = node[key]
    if isinstance(node, bool):
        return node
    if isinstance(node, str):
        return parse_bool(node)
    return None


def _value_config(effective: dict[str, Any], *path: str) -> Any:
    node: Any = effective
    for key in path:
        if not isinstance(node, dict) or key not in node:
            return None
        node = node[key]
    return node


def _resolve_options(args: argparse.Namespace) -> DoctorOptions:
    env = os.environ
    cwd = os.getcwd()
    repo_root = find_repo_root(cwd)
    # Discover config once just to resolve defaults for options.
    from .config import discover_config

    cfg = discover_config(cwd, env, repo_root, override=getattr(args, "config", None))
    effective = cfg.effective

    network = args.network
    if network is None:
        env_net = env.get("QWAN_DOCTOR_NETWORK")
        if env_net is not None and env_net != "":
            network = bool(parse_bool(env_net))
        else:
            cfg_net = _bool_config(effective, "doctor", "network")
            network = bool(cfg_net) if cfg_net is not None else False

    strict = bool(args.strict)
    if not strict:
        env_strict = env.get("QWAN_STRICT")
        if env_strict is not None and env_strict != "":
            strict = bool(parse_bool(env_strict))
        elif _bool_config(effective, "doctor", "strict"):
            strict = True

    timeout = args.timeout
    if timeout is None:
        env_timeout = env.get("QWAN_DOCTOR_TIMEOUT")
        if env_timeout:
            try:
                timeout = float(env_timeout)
            except ValueError:
                timeout = None
        if timeout is None:
            cfg_timeout = _value_config(effective, "doctor", "timeout")
            if isinstance(cfg_timeout, (int, float)):
                timeout = float(cfg_timeout)
    if timeout is None or not (timeout > 0):
        timeout = 3.0
    if timeout > 120:
        timeout = 120.0

    deep_qbin = bool(args.deep_qbin) or bool(_bool_config(effective, "doctor", "deep_qbin"))
    apply = bool(args.apply)
    fix_requested = bool(args.fix or apply)
    dry_run = not apply

    return DoctorOptions(
        network=bool(network),
        deep_qbin=deep_qbin,
        qbin_paths=list(args.qbin or []),
        model_dirs=list(args.model_dir or []),
        timeout=float(timeout),
        strict=strict,
        verbose=bool(args.verbose),
        config_override=args.config,
        fix_dry_run=dry_run,
    )


def _list_checks(fmt: str, quiet: bool) -> int:
    registry = get_registry()
    summary = registry.summary()
    if quiet:
        return EXIT_OK
    if fmt == "json":
        import json

        print(json.dumps(summary, indent=2))
        return EXIT_OK
    specs = registry.specs()
    header = f"{'ID':26s} {'CATEGORY':14s} {'ORDER':>6s}  TITLE"
    lines = [header, "-" * 72]
    for spec in specs:
        lines.append(
            f"{spec.id:26s} {spec.category:14s} {spec.order:6.0f}  {spec.title}"
        )
    lines.append("")
    lines.append(f"{len(specs)} checks in {len(registry.categories())} categories: "
                 + ", ".join(registry.categories()))
    print("\n".join(lines))
    return EXIT_OK


def _print_selector_warnings(report: DoctorReport) -> None:
    warnings = report.metadata.get("selector_warnings") or []
    for warning in warnings:
        print(f"warning: {warning}", file=sys.stderr)


def _run_with_rich_progress(
    options: DoctorOptions,
    include: list[str],
    exclude: list[str],
    categories: list[str],
    tags: list[str],
    fix: bool,
    apply: bool,
    verbose: bool,
) -> DoctorReport:
    try:
        from rich.console import Console
    except Exception:
        return run_doctor(
            options=options,
            include=include or None,
            exclude=exclude or None,
            categories=categories or None,
            tags=tags or None,
            fix=fix,
            apply=apply,
        )
    console = Console(stderr=True)
    state = {"text": "Starting diagnostics..."}

    def progress(done: int, total: int, spec: CheckSpec, result: Optional[CheckResult]) -> None:
        if result is None:
            state["text"] = f"[{done + 1}/{max(total, 1)}] {spec.id}: {spec.title}"
        elif verbose:
            console.print(
                f"[{done}/{max(total, 1)}] {result.severity.value.upper():4s} "
                f"{spec.id}: {result.summary}"
            )

    with console.status(state["text"], spinner="dots") as status:
        def status_progress(done: int, total: int, spec: CheckSpec, result: Optional[CheckResult]) -> None:
            progress(done, total, spec, result)
            status.update(state["text"])

        report = run_doctor(
            options=options,
            include=include or None,
            exclude=exclude or None,
            categories=categories or None,
            tags=tags or None,
            fix=fix,
            apply=apply,
            progress=status_progress,
        )
    return report


def _print_progress_plain(
    options: DoctorOptions,
    include: list[str],
    exclude: list[str],
    categories: list[str],
    tags: list[str],
    fix: bool,
    apply: bool,
    verbose: bool,
) -> DoctorReport:
    def progress(done: int, total: int, spec: CheckSpec, result: Optional[CheckResult]) -> None:
        if verbose and result is not None:
            print(
                f"[{done}/{max(total, 1)}] {result.severity.value.upper():4s} "
                f"{spec.id}: {result.summary}",
                file=sys.stderr,
            )

    return run_doctor(
        options=options,
        include=include or None,
        exclude=exclude or None,
        categories=categories or None,
        tags=tags or None,
        fix=fix,
        apply=apply,
        progress=progress if verbose else None,
    )


def dispatch(args: argparse.Namespace) -> int:
    """Execute parsed doctor arguments and return an exit code."""

    fmt_explicit = args.format is not None
    if args.json and args.format not in (None, "json"):
        raise DoctorUsageError("--json conflicts with --format " + str(args.format))
    fmt = "json" if args.json else (args.format or "text")
    if args.apply and args.dry_run:
        raise DoctorUsageError("--apply conflicts with --dry-run")
    if args.list_checks and (args.fix or args.apply):
        raise DoctorUsageError("--list-checks cannot be combined with --fix/--apply")
    if args.tui and args.no_tui:
        raise DoctorUsageError("--tui conflicts with --no-tui")
    if args.tui and (args.json or args.format is not None or args.plain or args.quiet):
        raise DoctorUsageError(
            "--tui cannot be combined with --json/--format/--plain/--quiet"
        )

    if args.version:
        print(f"{PROG} {_doctor_version()}")
        return EXIT_OK

    if args.list_checks:
        return _list_checks(fmt, args.quiet)

    options = _resolve_options(args)
    include = list(args.check or []) + list(args.checks or [])
    exclude = list(args.exclude or [])
    categories = list(args.category or [])
    tags = list(args.tag or [])
    fix_requested = bool(args.fix or args.apply)
    apply_requested = bool(args.apply)

    if args.output == "-" and not args.quiet:
        # Export to stdout in requested/export format without a second copy.
        fmt = "json" if args.json else (args.format or fmt)
        quiet_output = True
    else:
        quiet_output = bool(args.quiet)

    is_tty = bool(getattr(sys.stdout, "isatty", lambda: False)())
    tui_requested = args.tui is True
    tui_disabled = bool(args.no_tui) or bool(args.plain) or args.quiet
    tui_auto = (
        args.tui is None
        and not args.no_tui
        and not args.plain
        and not args.quiet
        and is_tty
        and fmt == "text"
        and args.output is None
        and not args.verbose
    )

    if tui_requested or tui_auto:
        if textual_available():
            try:
                report = run_tui(
                    options=options,
                    include=include or None,
                    exclude=exclude or None,
                    categories=categories or None,
                    tags=tags or None,
                    fix=fix_requested,
                    apply=apply_requested,
                )
            except Exception as exc:  # noqa: BLE001
                print(f"error: doctor TUI failed: {exc}", file=sys.stderr)
                if tui_requested:
                    return EXIT_INTERNAL
                report = None
            if report is not None:
                _print_selector_warnings(report)
                if args.output:
                    _export_or_print(report, args, fmt, fmt_explicit)
                return report.exit_code
        elif tui_requested:
            print(
                "warning: Textual is not installed; falling back to plain output",
                file=sys.stderr,
            )

    console_progress = (
        not quiet_output
        and fmt == "text"
        and is_tty
        and not args.plain
        and not args.no_color
    )
    try:
        if console_progress:
            report = _run_with_rich_progress(
                options,
                include,
                exclude,
                categories,
                tags,
                fix_requested,
                apply_requested,
                args.verbose,
            )
        else:
            report = _print_progress_plain(
                options,
                include,
                exclude,
                categories,
                tags,
                fix_requested,
                apply_requested,
                args.verbose,
            )
    except DoctorUsageError:
        raise
    except Exception as exc:  # noqa: BLE001 - unexpected engine failure
        print(f"error: internal doctor failure: {type(exc).__name__}: {exc}", file=sys.stderr)
        return EXIT_INTERNAL

    _print_selector_warnings(report)
    if args.verbose:
        for result in report.results:
            print(
                f"{result.severity.value.upper():4s} {result.check_id} "
                f"({result.duration_ms:.1f}ms): {result.summary}",
                file=sys.stderr,
            )

    if not quiet_output:
        if args.output == "-" or args.output is None:
            _print_report_stdout(report, args, fmt)
        else:
            target = export_report(
                report,
                args.output,
                fmt=(fmt if fmt_explicit or args.json else None),
            )
            if not args.quiet:
                print(f"report exported to {target}", file=sys.stderr)
    elif args.output and args.output != "-":
        export_report(
            report,
            args.output,
            fmt=(fmt if fmt_explicit or args.json else None),
        )
    return report.exit_code


def _print_report_stdout(report: DoctorReport, args: argparse.Namespace, fmt: str) -> None:
    if fmt == "json":
        print(report.to_json())
        return
    if fmt == "markdown":
        print(report.to_markdown())
        return
    if args.plain or args.no_color or "NO_COLOR" in os.environ:
        print(render_report_text(report))
        return
    try:
        from rich.console import Console

        console = Console(no_color=bool(args.no_color))
    except Exception:
        print(render_report_text(report))
        return
    if not render_report_rich(report, console=console, include_details=True):
        print(render_report_text(report))


def _export_or_print(
    report: DoctorReport,
    args: argparse.Namespace,
    fmt: str,
    fmt_explicit: bool,
) -> None:
    if not args.output:
        return
    if args.output == "-":
        _print_report_stdout(report, args, "json" if args.json else (args.format or fmt))
        return
    target = export_report(
        report,
        args.output,
        fmt=(fmt if fmt_explicit or args.json else None),
    )
    if not args.quiet:
        print(f"report exported to {target}", file=sys.stderr)


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Standalone ``qwan doctor`` entry point returning a process exit code."""

    parser = build_parser()
    try:
        args = parser.parse_args(list(argv) if argv is not None else None)
        return dispatch(args)
    except DoctorUsageError as exc:
        print(f"{PROG}: error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 0
        return code

__all__ = [
    "main",
    "dispatch",
    "build_parser",
    "add_parser",
    "run",
    "DoctorUsageError",
]


def run(argv: Optional[Sequence[str]] = None) -> int:
    return main(argv)
