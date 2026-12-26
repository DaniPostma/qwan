"""Command-line entry point for ``qwan uninstall`` / the standalone uninstaller.

Defaults are deliberately safe:
  * user config is kept unless ``--purge-config`` is given;
  * nothing is deleted without an explicit ``--yes`` / ``--force`` or an
    interactive ``y`` confirmation;
  * ``--dry-run`` prints the full plan and sizes without touching disk;
  * model/user artifacts are never deleted.
"""

from __future__ import annotations

import argparse
import sys
from typing import Any, Mapping, Sequence, TextIO

from .discovery import UninstallError, build_plan
from .execute import execute_plan
from .report import (
    UNINSTALLER_VERSION,
    REPORT_SCHEMA,
    build_report,
    render_plan,
    render_result,
    report_to_json,
    utc_now,
    write_report_json,
)

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE_OR_ABORTED = 2


def _add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--dry-run",
        "-n",
        action="store_true",
        help="show planned removals with sizes and leftover report without changing anything",
    )
    parser.add_argument(
        "--yes",
        "-y",
        action="store_true",
        help="confirm uninstall without prompting",
    )
    parser.add_argument(
        "--force",
        "-f",
        action="store_true",
        help=(
            "skip confirmation; also allow removing extra non-protected files inside "
            "QWAN-named manifest directories and proceed without a manifest"
        ),
    )
    config_group = parser.add_mutually_exclusive_group()
    config_group.add_argument(
        "--keep-config",
        dest="keep_config",
        action="store_true",
        default=True,
        help="preserve user config (default)",
    )
    config_group.add_argument(
        "--purge-config",
        dest="keep_config",
        action="store_false",
        help="also remove the QWAN config directory and config files",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="emit the uninstall report JSON to stdout (prompts go to stderr)",
    )
    parser.add_argument(
        "--report",
        metavar="PATH",
        help="write the JSON report to PATH (atomically)",
    )
    parser.add_argument(
        "--manifest",
        action="append",
        default=[],
        metavar="PATH",
        help="use an explicit install manifest file (repeatable)",
    )
    parser.add_argument(
        "--prefix",
        action="append",
        default=[],
        metavar="DIR",
        help="additional installation prefix to inspect (repeatable)",
    )
    parser.add_argument(
        "--rc-file",
        action="append",
        default=[],
        metavar="PATH",
        help="additional shell rc/profile file to scan for QWAN marker blocks (repeatable)",
    )
    parser.add_argument(
        "--quiet",
        "-q",
        action="store_true",
        help="suppress human-readable plan/result output",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"qwan-uninstall {UNINSTALLER_VERSION}",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="qwan uninstall",
        description=(
            "Remove a QWAN installation discovered from its install manifest and "
            "known install/config/state/cache/completion locations."
        ),
        epilog=(
            "Config is kept by default; pass --purge-config to remove it. "
            "Model and user project files are never deleted. "
            "Use --dry-run to preview removals and sizes. "
            "In non-interactive sessions, --yes is required."
        ),
    )
    _add_arguments(parser)
    return parser


def _emit_json_error(errors: Sequence[str], stdout: TextIO, report_path: str | None) -> None:
    payload = {
        "schema": REPORT_SCHEMA,
        "tool": {"name": "qwan-uninstaller", "version": UNINSTALLER_VERSION},
        "generated_at": utc_now(),
        "status": "error",
        "dry_run": False,
        "errors": list(errors),
    }
    text = report_to_json(payload)
    stdout.write(text)
    if report_path:
        try:
            write_report_json(payload, report_path)
        except OSError:
            pass


def _confirm(args: argparse.Namespace, stdin: TextIO, stdout: TextIO, stderr: TextIO) -> bool | None:
    """Return True to proceed, False to abort, None when non-interactive."""

    if args.yes or args.force or args.dry_run:
        return True
    if not getattr(stdin, "isatty", lambda: False)():
        stderr.write(
            "Refusing to uninstall without confirmation in a non-interactive session. "
            "Re-run with --yes (or preview with --dry-run).\n"
        )
        return None
    stdout.flush()
    stderr.write("Proceed with uninstall? [y/N] ")
    stderr.flush()
    try:
        answer = stdin.readline()
    except KeyboardInterrupt:
        stderr.write("\nAborted.\n")
        return False
    if not answer:
        stderr.write("\nAborted.\n")
        return False
    return answer.strip().lower() in {"y", "yes"}


def run_uninstall(
    argv: Sequence[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    stdin: TextIO | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
    parser: argparse.ArgumentParser | None = None,
) -> int:
    """Run the uninstaller and return a process exit code."""

    in_stream = stdin if stdin is not None else sys.stdin
    out_stream = stdout if stdout is not None else sys.stdout
    err_stream = stderr if stderr is not None else sys.stderr
    arg_parser = parser or build_parser()
    args = arg_parser.parse_args(list(argv) if argv is not None else None)

    try:
        plan, errors = build_plan(
            env=env,
            extra_prefixes=list(args.prefix or []),
            extra_manifests=list(args.manifest or []),
            extra_rc_files=list(args.rc_file or []),
            keep_config=bool(args.keep_config),
            force=bool(args.force),
        )
    except UninstallError as exc:
        err_stream.write(f"error: {exc}\n")
        if args.json:
            _emit_json_error([str(exc)], out_stream, args.report)
        return EXIT_USAGE_OR_ABORTED
    except OSError as exc:
        message = f"{type(exc).__name__}: {exc}"
        err_stream.write(f"error: {message}\n")
        if args.json:
            _emit_json_error([message], out_stream, args.report)
        return EXIT_ERROR

    if errors:
        for message in errors:
            err_stream.write(f"error: {message}\n")
        if args.json:
            _emit_json_error(errors, out_stream, args.report)
        return EXIT_USAGE_OR_ABORTED

    started_at = utc_now()

    if args.dry_run:
        # Resolve statuses and shell block details without writing anything.
        execute_plan(plan, dry_run=True, force=bool(args.force))

    if not args.json and not args.quiet:
        render_plan(plan, dry_run=bool(args.dry_run), out=out_stream)
        out_stream.flush()

    declined = False
    if not args.dry_run:
        decision = _confirm(args, in_stream, out_stream, err_stream)
        if decision is not True:
            declined = True
        if declined:
            report = build_report(
                plan,
                dry_run=False,
                force=bool(args.force),
                started_at=started_at,
                status="aborted",
                declined=True,
            )
            if args.json:
                out_stream.write(report_to_json(report))
            elif not args.quiet:
                err_stream.write("Uninstall aborted; nothing was removed.\n")
            if args.report:
                try:
                    write_report_json(report, args.report)
                except OSError as exc:
                    err_stream.write(f"error: could not write report: {exc}\n")
                    return EXIT_ERROR
            return EXIT_USAGE_OR_ABORTED

    if not args.dry_run:
        execute_plan(plan, dry_run=False, force=bool(args.force))

    report = build_report(
        plan,
        dry_run=bool(args.dry_run),
        force=bool(args.force),
        started_at=started_at,
    )

    if args.json:
        out_stream.write(report_to_json(report))
        out_stream.flush()
    elif not args.quiet:
        render_result(report, out_stream)
        out_stream.flush()

    if args.report:
        try:
            write_report_json(report, args.report)
        except OSError as exc:
            err_stream.write(f"error: could not write report to {args.report}: {exc}\n")
            return EXIT_ERROR
        if not args.json and not args.quiet:
            out_stream.write(f"\nReport written: {args.report}\n")

    if report["status"] == "completed":
        return EXIT_OK
    if report["status"] == "planned":
        return EXIT_OK if not report["errors"] else EXIT_ERROR
    return EXIT_ERROR


def _namespace_to_argv(namespace: argparse.Namespace) -> list[str]:
    """Convert a parent CLI namespace into uninstaller arguments."""

    argv: list[str] = []
    if getattr(namespace, "dry_run", False):
        argv.append("--dry-run")
    if getattr(namespace, "yes", False):
        argv.append("--yes")
    if getattr(namespace, "force", False):
        argv.append("--force")
    if getattr(namespace, "purge_config", False):
        argv.append("--purge-config")
    elif getattr(namespace, "keep_config", False):
        argv.append("--keep-config")
    if getattr(namespace, "json", False):
        argv.append("--json")
    if getattr(namespace, "quiet", False):
        argv.append("--quiet")
    report = getattr(namespace, "report", None)
    if isinstance(report, str) and report:
        argv.extend(["--report", report])
    for attr, flag in (
        ("manifest", "--manifest"),
        ("prefix", "--prefix"),
        ("rc_file", "--rc-file"),
    ):
        value = getattr(namespace, attr, None)
        if isinstance(value, str) and value:
            argv.extend([flag, value])
        elif isinstance(value, (list, tuple)):
            for item in value:
                if isinstance(item, str) and item:
                    argv.extend([flag, item])
    return argv


def register_parser(subparsers: Any, **kwargs: Any) -> argparse.ArgumentParser:
    """Attach an ``uninstall`` subcommand to an existing argparse subparsers object."""

    parser = subparsers.add_parser("uninstall", **kwargs)
    parser.description = (
        "Uninstall QWAN. Config is kept by default; use --purge-config to remove it. "
        "Model and user project files are never deleted."
    )
    _add_arguments(parser)

    def _handler(ns: argparse.Namespace) -> int:
        return run_uninstall(_namespace_to_argv(ns))

    parser.set_defaults(func=_handler)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    try:
        return run_uninstall(argv)
    except KeyboardInterrupt:
        sys.stderr.write("\nInterrupted.\n")
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
