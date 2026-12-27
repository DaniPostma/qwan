"""Standalone command-line interface for ``qwan-studio`` lifecycle commands.

Supports ``doctor``, ``update``, ``uninstall``, ``version``, and ``rollback``.
All commands are importable as structured Python functions as well as
executable through the A03 entry bridge or ``python -m studio.lifecycle``.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import platform
import sys
from typing import Any, Mapping, Optional, Sequence, TextIO

from .doctor import build_registry, run_doctor
from .health import (
    DEFAULT_INTERVAL,
    apply_safe_fixes,
    build_health_data,
    expand_check_selectors,
    first_permission_failure,
    health_exit_code,
    render_watch_snapshot,
    run_watch,
    validate_interval,
)
from .installer import load_installed_manifest
from .integration import LifecycleInvocation, normalize_invocation
from .models import (
    EXIT_CANCELLED,
    EXIT_CONFLICT,
    EXIT_FAIL,
    EXIT_INTEGRITY,
    EXIT_NOT_FOUND,
    EXIT_OK,
    EXIT_PERMISSION,
    EXIT_USAGE,
    LifecycleError,
    Status,
    UninstallResult,
    UpdateOptions,
    UpdateResult,
)
from .report import (
    export_report,
    render_health_markdown,
    render_health_text,
    render_uninstall_result,
    render_update_result,
)
from .rollback import RollbackManager
from .tui import (
    TUI_UNAVAILABLE_EXIT,
    DoctorTuiOptions,
    render_rich_dashboard,
    rich_available,
    run_doctor_tui,
    textual_available,
    ui_capabilities,
)
from .uninstall import (
    UninstallOptions,
    build_uninstall_plan,
    compute_leftovers,
    confirm_uninstall,
    execute_uninstall_plan,
)
from .update import update_toolchain
from .version import detect_local_version, detect_platform


class _ParserExit(Exception):
    def __init__(self, status: int = 0) -> None:
        super().__init__(f"parser exit {status}")
        self.status = int(status)


class LifecycleArgumentParser(argparse.ArgumentParser):
    """ArgumentParser that writes to injected streams and raises exit codes."""

    def __init__(self, *args: Any, stdout: Optional[TextIO] = None, stderr: Optional[TextIO] = None, **kwargs: Any) -> None:
        self._stdout_stream = stdout or sys.stdout
        self._stderr_stream = stderr or sys.stderr
        super().__init__(*args, **kwargs)

    def _print_message(self, message: str, file: Optional[TextIO] = None) -> None:
        if not message:
            return
        if file is None or file is sys.stdout:
            target = self._stdout_stream
        elif file is sys.stderr:
            target = self._stderr_stream
        else:
            target = file
        try:
            target.write(message)
            target.flush()
        except OSError:
            pass

    def exit(self, status: int = 0, message: Optional[str] = None) -> None:
        if message:
            self._print_message(message, self._stdout_stream if status == 0 else self._stderr_stream)
        raise _ParserExit(status)

    def error(self, message: str) -> None:
        self.print_usage(self._stderr_stream)
        self._print_message(f"{self.prog}: error: {message}\n", self._stderr_stream)
        raise _ParserExit(EXIT_USAGE)


def _write(stream: TextIO, text: str) -> None:
    try:
        stream.write(text)
        stream.flush()
    except OSError:
        pass


def _emit_json(stream: TextIO, payload: Any, *, compact: bool = False) -> None:
    if compact:
        text = json.dumps(payload, sort_keys=True, ensure_ascii=False) + "\n"
    else:
        text = json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    _write(stream, text)


def _error_payload(inv_like: Any, exc: LifecycleError, action: str) -> dict[str, Any]:
    return {
        "schema": "qwan.studio.lifecycle.error.v1",
        "ok": False,
        "command": f"qwan-studio {action}",
        "error": exc.to_dict(),
    }


def _emit_error(
    stream_out: TextIO,
    stream_err: TextIO,
    exc: LifecycleError,
    *,
    action: str,
    json_mode: bool,
) -> int:
    if json_mode:
        _emit_json(stream_out, _error_payload(None, exc, action))
    else:
        _write(stream_err, f"qwan-studio {action}: error [{exc.code}]: {exc.message}\n")
        for hint in exc.hints:
            _write(stream_err, f"  hint: {hint}\n")
        if exc.code == "E_CONFIRMATION_REQUIRED":
            _write(stream_err, "  hint: re-run with --yes to confirm, or --dry-run to preview\n")
    return int(exc.exit_code)


def _parser(prog: str, description: str, inv: LifecycleInvocation) -> LifecycleArgumentParser:
    return LifecycleArgumentParser(
        prog=prog,
        description=description,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        stdout=inv.stdout,
        stderr=inv.stderr,
    )


def _add_output_flags(parser: argparse.ArgumentParser, *, report: bool = True) -> None:
    parser.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    parser.add_argument("--plain", action="store_true", help="disable rich/ANSI formatting")
    parser.add_argument("-q", "--quiet", action="store_true", help="suppress human-readable output")
    if report:
        parser.add_argument(
            "--report",
            "-o",
            metavar="PATH",
            default=None,
            help="export the structured report atomically to PATH",
        )


def _parse(parser: LifecycleArgumentParser, inv: LifecycleInvocation) -> argparse.Namespace:
    try:
        return parser.parse_args(list(inv.argv))
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else EXIT_USAGE
        raise _ParserExit(code) from exc


def _report_target_is_json(path: Optional[str], fmt: Optional[str]) -> bool:
    if not path:
        return False
    if fmt:
        return fmt == "json"
    return Path(path).suffix.lower() == ".json"


def _export(payload: Any, path: Optional[str], *, fmt: Optional[str] = None, rendered_text: Optional[str] = None) -> None:
    if not path:
        return
    try:
        export_report(payload, path, fmt=fmt, rendered_text=rendered_text)
    except (OSError, ValueError) as exc:
        raise LifecycleError(
            f"could not write report to {path}: {type(exc).__name__}: {exc}",
            code="E_REPORT_WRITE",
            exit_code=EXIT_PERMISSION,
        ) from exc


# ---------------------------------------------------------------------------
# doctor
# ---------------------------------------------------------------------------


def _cmd_doctor(inv: LifecycleInvocation) -> int:
    parser = _parser(
        "qwan-studio doctor",
        "Inspect the full QWAN installation stack: installer, runtime, studio, config, "
        "completions, PATH, models, and indexes.",
        inv,
    )
    parser.add_argument("checks", nargs="*", metavar="CHECK", help="optional check ids or groups")
    parser.add_argument("--check", "-c", action="append", default=[], metavar="ID", help="check id, group, or prefix (repeatable)")
    parser.add_argument("--exclude", action="append", default=[], metavar="ID", help="check id or group to exclude (repeatable)")
    parser.add_argument("--group", "-g", action="append", default=[], metavar="GROUP", help="only run checks in GROUP (repeatable)")
    parser.add_argument("--verbose", "-v", action="store_true", help="include details for passing checks")
    parser.add_argument("--strict", action="store_true", help="warnings count as failure")
    parser.add_argument("--fix", action="store_true", help="plan safe automatic fixes (dry-run unless --apply is also given)")
    parser.add_argument("--apply", action="store_true", help="apply safe automatic fixes (implies --fix); manual fixes are never applied")
    parser.add_argument("--dry-run", action="store_true", help="force dry-run fix planning (default for --fix without --apply)")
    parser.add_argument("--watch", action="store_true", help="re-check periodically")
    parser.add_argument("--interval", type=float, default=None, metavar="SECONDS", help="watch interval (0.5..60.0)")
    parser.add_argument("--tui", action="store_true", help="use the one-shot Textual diagnostic dashboard")
    parser.add_argument("--list-checks", action="store_true", help="list registered check ids and exit")
    parser.add_argument("--format", choices=("text", "json", "markdown"), default=None, help="output/report format")
    parser.add_argument("--project", "-p", default=None, metavar="PATH", help="project/workspace path to inspect")
    _add_output_flags(parser)
    args = _parse(parser, inv)

    if args.tui and (args.json or inv.json_mode or args.plain or args.format in {"json"}):
        raise LifecycleError(
            "--tui cannot be combined with --json or --plain",
            code="E_USAGE",
            exit_code=EXIT_USAGE,
        )

    if args.watch:
        interval = validate_interval(args.interval if args.interval is not None else DEFAULT_INTERVAL, watch=True)
    else:
        if args.interval is not None:
            raise LifecycleError(
                "--interval is only valid with --watch",
                code="E_USAGE",
                exit_code=EXIT_USAGE,
            )
        interval = DEFAULT_INTERVAL

    if args.list_checks:
        registry = build_registry()
        for item in registry.list():
            _write(inv.stdout, f"{item.id}\t{item.group}\t{item.title}\n")
        return EXIT_OK

    include = list(args.checks) + list(args.check)
    include = expand_check_selectors(include)
    exclude = expand_check_selectors(args.exclude)
    groups = list(args.group)
    workspace = args.project or inv.project or os.getcwd()

    fix_requested = bool(args.fix or args.apply)

    def apply_fixes() -> list[Any]:
        if not fix_requested:
            return []
        effective_dry_run = bool(args.dry_run or inv.dry_run or not args.apply)
        return apply_safe_fixes(
            env=inv.env,
            workspace=workspace,
            dry_run=effective_dry_run,
        )

    def produce_report():
        fixes = apply_fixes()
        report = run_doctor(
            env=inv.env,
            workspace=workspace,
            include=include,
            exclude=exclude,
            groups=groups,
            verbose=bool(args.verbose),
        )
        return report, fixes

    if args.watch:
        if args.tui or (
            inv.interactive
            and not (args.json or inv.json_mode)
            and not args.plain
            and args.format != "json"
            and textual_available()
        ):
            options = DoctorTuiOptions(
                interval=interval,
                watch=True,
                verbose=bool(args.verbose),
                require_textual=bool(args.tui),
            )
            return run_doctor_tui(
                lambda: produce_report()[0],
                options,
                stdout=inv.stdout,
                stderr=inv.stderr,
                interactive=inv.interactive,
            )

        json_output = bool(args.json or inv.json_mode or args.format == "json")

        # run_watch expects a HealthReport runner; wrap so fixes collected in
        # the same iteration are attached to the JSON snapshot when requested.
        last_fixes: dict[int, list[Any]] = {}

        def report_runner():
            report, fixes = produce_report()
            last_fixes[id(report)] = fixes
            return report

        def snapshot_emitter(report, seq, timestamp):
            fixes = last_fixes.pop(id(report), [])
            if json_output:
                snapshot = render_watch_snapshot(report, sequence=seq, fixes=fixes, timestamp=timestamp)
                _emit_json(inv.stdout, snapshot, compact=True)
            else:
                text = render_health_text(report, verbose=bool(args.verbose))
                if fixes:
                    lines = ["", "fixes:"]
                    for record in fixes:
                        lines.append(f"  {record.action}: {record.path} ({record.status}) {record.message}".rstrip())
                    text = text.rstrip() + "\n" + "\n".join(lines) + "\n"
                _write(inv.stdout, text)
                _write(inv.stdout, "\n---\n")

        return run_watch(
            report_runner,
            snapshot_emitter,
            interval=interval,
            should_stop=None,
        )

    if args.tui:
        options = DoctorTuiOptions(
            interval=None,
            watch=False,
            verbose=bool(args.verbose),
            require_textual=True,
        )
        return run_doctor_tui(
            lambda: produce_report()[0],
            options,
            stdout=inv.stdout,
            stderr=inv.stderr,
            interactive=inv.interactive,
        )

    report, fixes = produce_report()
    warnings = report.metadata.get("selector_warnings") if isinstance(report.metadata, Mapping) else None
    if warnings:
        for warning in warnings:
            _write(inv.stderr, f"doctor: {warning}\n")
        if any("unknown" in str(warning).lower() for warning in warnings):
            return EXIT_USAGE

    payload = build_health_data(report, fixes=fixes, verbose=bool(args.verbose))
    if args.report:
        json_fmt = _report_target_is_json(args.report, args.format)
        if json_fmt:
            _export(payload, args.report, fmt="json")
        else:
            _export(report, args.report, fmt=args.format)

    json_output = bool(args.json or inv.json_mode or args.format == "json")
    if json_output:
        _emit_json(inv.stdout, payload)
    elif args.format == "markdown":
        if not args.quiet:
            _write(inv.stdout, render_health_markdown(report))
    elif not args.quiet:
        use_rich = (
            not args.plain
            and rich_available()
            and inv.stdout is sys.stdout
            and bool(getattr(inv.stdout, "isatty", lambda: False)())
        )
        rendered = False
        if use_rich:
            try:
                rendered = render_rich_dashboard(report, verbose=bool(args.verbose))
            except Exception:
                rendered = False
        if not rendered:
            text = render_health_text(report, verbose=bool(args.verbose))
            if fixes:
                lines = ["", "fixes:"]
                for record in fixes:
                    lines.append(
                        f"  {record.action}: {record.path} ({record.status}) {record.message}".rstrip()
                    )
                text = text.rstrip() + "\n" + "\n".join(lines) + "\n"
            _write(inv.stdout, text)

    return health_exit_code(
        report,
        strict=bool(args.strict),
        permission_failure=first_permission_failure(report),
    )


# ---------------------------------------------------------------------------
# update
# ---------------------------------------------------------------------------


def _cmd_update(inv: LifecycleInvocation) -> int:
    parser = _parser(
        "qwan-studio update",
        "Verify, stage, and atomically activate a QWAN toolchain bundle; "
        "checks never modify installed files.",
        inv,
    )
    parser.add_argument("--from", dest="source", default=None, metavar="PATH", help="local directory, archive, release JSON, or URL")
    parser.add_argument("source_pos", nargs="?", default=None, metavar="SOURCE", help="optional bundle path (same as --from)")
    parser.add_argument("--check", action="store_true", help="report current vs available without writing")
    parser.add_argument("--channel", default=None, help="release channel (stable, beta, alpha, nightly)")
    parser.add_argument("--version", dest="target_version", default=None, metavar="VERSION", help="expected/target version")
    parser.add_argument("--dry-run", action="store_true", help="verify and plan without installing")
    parser.add_argument("--rollback", action="store_true", help="activate the previously installed version")
    parser.add_argument("--to", dest="to_id", default=None, metavar="ID", help="explicit install id for --rollback")
    parser.add_argument("--info", action="store_true", help="show artifact and install metadata")
    parser.add_argument("--changelog", action="store_true", help="include the release changelog")
    parser.add_argument("--force", action="store_true", help="reinstall identical version/digest")
    parser.add_argument("--allow-downgrade", action="store_true", help="permit installing an older version")
    parser.add_argument("--offline", action="store_true", help="never use the network")
    parser.add_argument("--root", default=None, metavar="DIR", help="override the managed toolchain root")
    parser.add_argument("--state-file", default=None, metavar="PATH", help="override the rollback state file")
    parser.add_argument("--expected-sha256", "--sha256", dest="expected_sha256", default=None, metavar="HEX", help="explicit SHA-256 digest for the artifact")
    parser.add_argument("--checksum-file", default=None, metavar="PATH", help="explicit SHA256SUMS file")
    parser.add_argument("--signature", default=None, metavar="SIG", help="detached Ed25519 signature (hex/base64 or path)")
    parser.add_argument("--signature-file", default=None, metavar="PATH", help="file containing the detached Ed25519 signature")
    parser.add_argument("--public-key", action="append", default=[], metavar="KEY", help="trusted Ed25519 public key (hex/base64, repeatable)")
    parser.add_argument("--require-signature", action="store_true", help="fail when the artifact has no verified Ed25519 signature")
    parser.add_argument("--tui", action="store_true", help="show update progress in the Textual TUI")
    parser.add_argument("--no-progress", action="store_true", help="disable progress reporting")
    parser.add_argument("--timeout", type=float, default=30.0, metavar="SECONDS", help="download timeout")
    parser.add_argument("--local-version", default=None, metavar="VERSION", help="override detected local version")
    parser.add_argument("--component", action="append", default=[], metavar="NAME", help="component selection (only 'all' is supported by the staged bundle engine)")
    _add_output_flags(parser)
    args = _parse(parser, inv)

    if args.tui and (args.json or inv.json_mode or args.plain or args.quiet):
        raise LifecycleError(
            "--tui cannot be combined with --json, --plain, or --quiet",
            code="E_USAGE",
            exit_code=EXIT_USAGE,
        )

    for component in args.component:
        if str(component).strip().lower() != "all":
            raise LifecycleError(
                f"component-scoped updates are not supported: {component!r}",
                code="E_USAGE",
                exit_code=EXIT_USAGE,
                hints=["use --component all or omit --component"],
            )

    source = args.source or args.source_pos
    opts = UpdateOptions(
        source=source,
        check=bool(args.check),
        channel=args.channel,
        version=args.target_version,
        dry_run=bool(args.dry_run or inv.dry_run),
        rollback=bool(args.rollback),
        to_id=args.to_id,
        info=bool(args.info),
        changelog=bool(args.changelog),
        force=bool(args.force),
        allow_downgrade=bool(args.allow_downgrade),
        offline=bool(args.offline),
        root=args.root,
        state_path=args.state_file,
        expected_sha256=args.expected_sha256,
        checksum_file=args.checksum_file,
        timeout=float(args.timeout),
        local_version=args.local_version,
        env=dict(inv.env),
        signature=args.signature,
        signature_file=args.signature_file,
        public_key=args.public_key[0] if args.public_key else None,
        public_keys=list(args.public_key[1:]),
        require_signature=bool(args.require_signature),
    )
    json_output = bool(args.json or inv.json_mode)
    reporter: Any = None
    if args.tui:
        try:
            from commands.update.progress import run_textual_operation, textual_available as _update_textual_available
        except Exception:
            _update_textual_available = lambda: False  # type: ignore[assignment]
        if not _update_textual_available():
            raise LifecycleError(
                "Textual is not installed; install textual or omit --tui",
                code="E_TUI_UNAVAILABLE",
                exit_code=TUI_UNAVAILABLE_EXIT,
            )

        def _operation(sink: Any) -> Any:
            opts.progress = sink
            return update_toolchain(opts)

        try:
            result = run_textual_operation("QWAN Studio update", _operation)
        except LifecycleError:
            raise
        except Exception as exc:
            raise LifecycleError(
                f"update failed: {type(exc).__name__}: {exc}",
                code="E_UPDATE",
                exit_code=EXIT_FAIL,
            ) from exc
    else:
        if not (json_output or args.quiet or args.no_progress):
            try:
                from commands.update.progress import make_reporter

                reporter = make_reporter(
                    prefer_rich=bool(not args.plain),
                    quiet=False,
                    stream=inv.stdout,
                )
                opts.progress = reporter
            except Exception:
                reporter = None
        try:
            result = update_toolchain(opts)
        except LifecycleError as exc:
            if reporter is not None:
                try:
                    reporter.error(str(exc))
                except Exception:
                    pass
            raise
        except Exception as exc:
            if reporter is not None:
                try:
                    reporter.error(f"update failed: {type(exc).__name__}: {exc}")
                except Exception:
                    pass
            raise LifecycleError(
                f"update failed: {type(exc).__name__}: {exc}",
                code="E_UPDATE",
                exit_code=EXIT_FAIL,
            ) from exc
        finally:
            if reporter is not None:
                try:
                    reporter.close()
                except Exception:
                    pass

    if args.report:
        _export(result, args.report)
    if json_output:
        _emit_json(inv.stdout, result.to_dict())
    elif not args.quiet:
        _write(inv.stdout, render_update_result(result))

    if result.status is Status.FAIL:
        if result.downgrade:
            return EXIT_CONFLICT
        if "integrity" in (result.error or "").lower() or "checksum" in (result.error or "").lower():
            return EXIT_INTEGRITY
        return EXIT_FAIL
    return EXIT_OK


# ---------------------------------------------------------------------------
# version
# ---------------------------------------------------------------------------


def _cmd_version(inv: LifecycleInvocation) -> int:
    parser = _parser(
        "qwan-studio version",
        "Print local lifecycle version, platform, UI availability, and toolchain state.",
        inv,
    )
    parser.add_argument("--short", action="store_true", help="print only the local version")
    parser.add_argument("--native", action="store_true", help="include managed toolchain/native availability without probing")
    _add_output_flags(parser)
    args = _parse(parser, inv)

    version = detect_local_version(inv.env)
    os_name, arch = detect_platform()
    manager = RollbackManager(env=inv.env)
    state = manager.load_state()
    path_info = manager.path_info()
    manifest = load_installed_manifest(inv.env)
    payload: dict[str, Any] = {
        "schema": "qwan.studio.lifecycle.version.v1",
        "ok": True,
        "version": version,
        "qwan_cli": version,
        "python": {
            "version": platform.python_version(),
            "implementation": platform.python_implementation(),
            "executable": sys.executable,
        },
        "os": {
            "system": platform.system(),
            "release": platform.release(),
            "machine": platform.machine(),
            "detected": {"os": os_name, "arch": arch},
        },
        "ui": ui_capabilities(),
        "toolchain": path_info,
        "rollback_state": state.to_dict(),
        "manifest": (
            {
                "path": manifest.path,
                "version": manifest.version,
                "installer_version": manifest.installer_version,
                "format": manifest.format,
                "files": len(manifest.files),
                "trees": len(manifest.trees),
            }
            if manifest is not None
            else None
        ),
    }
    if args.native:
        payload["native"] = {
            "toolchain_root": path_info["root"],
            "current_id": path_info.get("current_id", ""),
            "current_version": path_info.get("current_version", ""),
            "installed": path_info.get("versions", []),
            "probed": False,
        }

    if args.report:
        _export(payload, args.report)
    return _cmd_version_continue(payload, args, inv)


def _cmd_version_continue(payload: dict[str, Any], args: argparse.Namespace, inv: LifecycleInvocation) -> int:
    if args.json or inv.json_mode:
        _emit_json(inv.stdout, payload)
    elif not args.quiet:
        if args.short:
            _write(inv.stdout, str(payload["version"]) + "\n")
        else:
            lines = [
                f"qwan-studio {payload['version']}",
                f"qwan_cli:         {payload['qwan_cli']}",
                f"python:           {payload['python']['implementation']} {payload['python']['version']}",
                f"platform:         {payload['os']['detected']['os']}/{payload['os']['detected']['arch']} ({payload['os']['system']} {payload['os']['release']})",
                f"ui:               rich={'yes' if payload['ui']['rich'] else 'no'} textual={'yes' if payload['ui']['textual'] else 'no'}",
                f"toolchain root:   {payload['toolchain']['root']}",
                f"current install:  {payload['toolchain'].get('current_id') or '(none)'}"
                + (f" ({payload['toolchain'].get('current_version')})" if payload['toolchain'].get('current_version') else ""),
                f"previous install: {payload['toolchain'].get('previous_id') or '(none)'}",
            ]
            if payload.get("manifest"):
                m = payload["manifest"]
                lines.append(f"install manifest: {m['path']} (v{m['version'] or '?'})")
            if payload.get("native"):
                lines.append("native:           managed install metadata only (no toolchain execution)")
            _write(inv.stdout, "\n".join(lines) + "\n")
    return EXIT_OK


# ---------------------------------------------------------------------------
# uninstall
# ---------------------------------------------------------------------------


def _cmd_uninstall(inv: LifecycleInvocation) -> int:
    parser = _parser(
        "qwan-studio uninstall",
        "Remove QWAN global commands, completions, shell PATH blocks, and managed "
        "studio assets. The Python package and project/model files are never removed.",
        inv,
    )
    parser.add_argument("--dry-run", "-n", action="store_true", help="show removals and sizes without deleting")
    parser.add_argument("--yes", "-y", action="store_true", help="confirm uninstall without prompting")
    parser.add_argument("--force", "-f", action="store_true", help="skip confirmation and proceed")
    parser.add_argument("--no-input", action="store_true", help="never prompt; requires --yes/--force")
    parser.add_argument("--all-toolchain", action="store_true", help="remove all managed toolchain installs")
    parser.add_argument("--component", action="append", default=[], metavar="NAME", help="component selection (only 'all' is supported)")
    config_group = parser.add_mutually_exclusive_group()
    config_group.add_argument("--keep-config", dest="keep_config", action="store_true", default=True, help="preserve QWAN user config (default)")
    config_group.add_argument("--purge-config", dest="keep_config", action="store_false", default=True, help="also remove QWAN user config")
    data_group = parser.add_mutually_exclusive_group()
    data_group.add_argument("--keep-data", dest="keep_data", action="store_true", default=False, help="preserve all QWAN data, studio assets, toolchain, cache, and state")
    data_group.add_argument("--purge-data", dest="keep_data", action="store_false", default=False, help="remove QWAN data/studio/toolchain/cache/state (default)")
    parser.add_argument("--purge", action="store_true", help="remove config as well as data (same as --purge-config --purge-data)")
    parser.add_argument("--manifest", action="append", default=[], metavar="PATH", help="explicit install manifest path (repeatable)")
    parser.add_argument("--command", action="append", default=[], metavar="NAME", help="only target these global command names (repeatable)")
    _add_output_flags(parser)
    args = _parse(parser, inv)

    for component in args.component:
        if str(component).strip().lower() != "all":
            raise LifecycleError(
                f"component-scoped uninstall is not supported: {component!r}",
                code="E_USAGE",
                exit_code=EXIT_USAGE,
                hints=["omit --component to remove all managed lifecycle artifacts"],
            )

    keep_config = bool(args.keep_config)
    keep_data = bool(args.keep_data)
    if args.purge:
        keep_config = False
        keep_data = False

    dry_run = bool(args.dry_run or inv.dry_run)
    opts = UninstallOptions(
        dry_run=dry_run,
        yes=bool(args.yes),
        no_input=bool(args.no_input or not inv.interactive),
        force=bool(args.force),
        keep_config=keep_config,
        keep_data=keep_data,
        manifests=list(args.manifest),
        commands=list(args.command),
        env=dict(inv.env),
    )
    plan = build_uninstall_plan(opts, env=inv.env)
    if not plan.actions:
        result = UninstallResult(
            status=Status.OK,
            dry_run=dry_run,
            kept=[item.to_dict() for item in plan.preserved],
            warnings=list(plan.warnings),
            package_hint="Nothing to remove. The Python package is not removed by this command.",
        )
        result.leftovers = compute_leftovers(plan, dry_run=dry_run, env=inv.env, result=result)
        result.leftover_bytes = sum(item.size_bytes for item in result.leftovers)
    else:
        confirmed = confirm_uninstall(
            plan,
            yes=bool(args.yes or args.force),
            stdin=sys.stdin,
            stdout=inv.stdout,
            stderr=inv.stderr,
            interactive_ok=not opts.no_input,
        )
        if not confirmed:
            raise LifecycleError(
                "uninstall cancelled",
                code="E_CANCELLED",
                exit_code=EXIT_CANCELLED,
            )
        result = execute_uninstall_plan(
            plan,
            dry_run=dry_run,
            force=bool(args.force),
            env=inv.env,
        )

    if args.report:
        _export(result, args.report)
    if args.json or inv.json_mode:
        _emit_json(inv.stdout, result.to_dict())
    elif not args.quiet:
        _write(inv.stdout, render_uninstall_result(result))

    if result.status is Status.FAIL:
        joined = " ".join(result.errors).lower()
        if "permissionerror" in joined or "permission denied" in joined:
            return EXIT_PERMISSION
        if "in use" in joined or "locked" in joined:
            return EXIT_CONFLICT
        return EXIT_FAIL
    return EXIT_OK


# ---------------------------------------------------------------------------
# rollback
# ---------------------------------------------------------------------------


def _cmd_rollback(inv: LifecycleInvocation) -> int:
    parser = _parser(
        "qwan-studio rollback",
        "Atomically reactivate the previous successful toolchain install.",
        inv,
    )
    parser.add_argument("--to", dest="to_id", default=None, metavar="ID", help="explicit install id to activate")
    parser.add_argument("--root", default=None, metavar="DIR", help="override the managed toolchain root")
    parser.add_argument("--state-file", default=None, metavar="PATH", help="override the rollback state file")
    _add_output_flags(parser)
    args = _parse(parser, inv)

    manager = RollbackManager(args.root, env=inv.env, state_path=args.state_file)
    info = manager.rollback(to=args.to_id)
    result = UpdateResult(
        action="rolled_back",
        status=Status.OK,
        current=str(info.get("rollback_version", "") or ""),
        available=str(info.get("rollback_version", "") or ""),
        channel="stable",
        id=str(info.get("rollback_id", "") or ""),
        rollback_id=str(info.get("rollback_id", "") or ""),
        previous_id=str(info.get("previous_id", "") or ""),
        previous_current=str(info.get("previous_current", "") or ""),
        target=str(info.get("target", "") or ""),
        message=f"rolled back to {info.get('rollback_id')}",
        restart_hint="Restart running qwan serve/studio processes to use the rolled-back toolchain.",
    )
    if args.report:
        _export(result, args.report)
    if args.json or inv.json_mode:
        _emit_json(inv.stdout, result.to_dict())
    elif not args.quiet:
        _write(inv.stdout, render_update_result(result))
    return EXIT_OK


# ---------------------------------------------------------------------------
# entry point
# ---------------------------------------------------------------------------

_HANDLERS = {
    "doctor": _cmd_doctor,
    "update": _cmd_update,
    "uninstall": _cmd_uninstall,
    "version": _cmd_version,
    "rollback": _cmd_rollback,
}


def main(
    argv: Optional[Sequence[str]] = None,
    *,
    request: Any = None,
    action: Optional[str] = None,
    options: Any = None,
    args: Optional[Sequence[str]] = None,
    project: Optional[str] = None,
    project_path: Optional[str] = None,
    json_mode: Optional[bool] = None,
    interactive: Optional[bool] = None,
    dry_run: Optional[bool] = None,
    env: Optional[Mapping[str, str]] = None,
    stdout: Any = None,
    stream: Any = None,
    out: Any = None,
    stderr: Any = None,
    err: Any = None,
) -> int:
    """Run a lifecycle action and return a process exit code."""

    if argv is None and args is None and request is None and options is None and action is None:
        argv = sys.argv[1:]
    fallback_out = stdout or out or stream or sys.stdout
    fallback_err = stderr or err or sys.stderr
    first_token = ""
    if isinstance(argv, Sequence) and not isinstance(argv, str) and argv:
        first_token = str(argv[0])
    fallback_json = bool(json_mode) or (isinstance(argv, Sequence) and "--json" in argv)
    fallback_action = str(action or (first_token or "doctor"))
    inv: Optional[LifecycleInvocation] = None
    try:
        inv = normalize_invocation(
            action=action,
            request=request,
            options=options,
            argv=argv,
            args=args,
            project=project if project is not None else project_path,
            json_mode=json_mode,
            interactive=interactive,
            dry_run=dry_run,
            env=env,
            stdout=stdout,
            out=out,
            stream=stream,
            stderr=stderr,
            err=err,
        )
        handler = _HANDLERS.get(inv.action)
        if handler is None:
            raise LifecycleError(
                f"unknown lifecycle action: {inv.action}",
                code="E_USAGE",
                exit_code=EXIT_USAGE,
            )
        return int(handler(inv))
    except _ParserExit as exc:
        return int(exc.status)
    except LifecycleError as exc:
        out_stream = inv.stdout if inv is not None else (fallback_out if hasattr(fallback_out, "write") else sys.stdout)
        err_stream = inv.stderr if inv is not None else (fallback_err if hasattr(fallback_err, "write") else sys.stderr)
        action_name = inv.action if inv is not None else fallback_action
        json_out = inv.json_mode if inv is not None else fallback_json
        return _emit_error(out_stream, err_stream, exc, action=action_name, json_mode=json_out)
    except BrokenPipeError:
        return EXIT_OK
    except KeyboardInterrupt:
        return EXIT_CANCELLED
    except Exception as exc:
        out_stream = inv.stdout if inv is not None else fallback_out
        err_stream = inv.stderr if inv is not None else fallback_err
        action_name = inv.action if inv is not None else fallback_action
        json_out = inv.json_mode if inv is not None else fallback_json
        error = LifecycleError(
            f"unexpected failure: {type(exc).__name__}: {exc}",
            code="E_LIFECYCLE",
            exit_code=EXIT_FAIL,
            hints=["re-run with QWAN_DEBUG=1 for a traceback"],
            data={"type": type(exc).__name__},
        )
        return _emit_error(out_stream, err_stream, error, action=action_name, json_mode=json_out)


def run(argv: Optional[Sequence[str]] = None) -> int:
    """Alias for :func:`main`."""

    return main(argv)


__all__ = ["LifecycleArgumentParser", "main", "run"]
