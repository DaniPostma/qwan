"""Command-line entry point for ``qwan install``.

The installer is dry-run by default.  Passing ``--apply`` performs the planned
changes transactionally.  The same module exposes ``build_parser`` /
``add_install_parser`` / ``run`` / ``main`` so the root ``qwan`` CLI can wire
the command into its argparse dispatch.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
from typing import Any, Dict, Iterable, List, Optional, Sequence, TextIO, Tuple

from .artifacts import LocalArtifactSource
from .executor import execute_plan
from .models import (
    EXIT_FAILURE,
    EXIT_OK,
    EXIT_USAGE,
    ActionKind,
    ChecksumError,
    ChecksumPolicy,
    InstallError,
    InstallManifest,
    InstallPlan,
    jsonable,
)
from .paths import PlatformPaths, default_source_root
from .planner import build_install_plan, build_uninstall_plan
from .progress import (
    NullProgress,
    ProgressReporter,
    choose_reporter,
    run_with_textual_progress,
    textual_available,
)
from .registry import DEFAULT_REGISTRY_VERSION, ComponentRegistry, build_registry
from .state import ManifestStore
from .verify import verify_installation

__all__ = [
    "build_parser",
    "add_install_parser",
    "register",
    "run",
    "main",
    "execute",
    "run_install",
    "format_text_result",
]


def build_parser(prog: str = "qwan install") -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=prog,
        description=(
            "Install, verify or uninstall QWAN components. Dry-run is the "
            "default; use --apply to change files."
        ),
        epilog=(
            "Components: runtime, cli, studio, completions, docs, "
            "sample-models, native-tools. "
            "Examples: `qwan install` (plan defaults), "
            "`qwan install cli docs --apply`, "
            "`qwan install --all --json`, "
            "`qwan install --verify`, "
            "`qwan install --uninstall studio --apply`."
        ),
    )
    parser.add_argument(
        "components",
        nargs="*",
        metavar="COMPONENT",
        help="component names; defaults to the default component set",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--apply",
        action="store_true",
        help="apply the plan (default is dry-run)",
    )
    mode.add_argument(
        "--dry-run",
        action="store_true",
        help="print the plan without changing files (default)",
    )
    operation = parser.add_mutually_exclusive_group()
    operation.add_argument(
        "--uninstall",
        action="store_true",
        help="remove selected installed components (dry-run unless --apply)",
    )
    operation.add_argument(
        "--verify",
        action="store_true",
        help="verify installed files against the manifest checksums",
    )
    operation.add_argument(
        "--list",
        dest="list_available",
        action="store_true",
        help="list registry components and exit",
    )
    operation.add_argument(
        "--installed",
        action="store_true",
        help="list components recorded in the install manifest",
    )

    parser.add_argument(
        "--all",
        dest="all_components",
        action="store_true",
        help="select every compatible component (or all installed for uninstall)",
    )
    parser.add_argument(
        "--include-optional",
        action="store_true",
        help="also install optional dependencies",
    )
    parser.add_argument(
        "--no-deps",
        action="store_true",
        help="do not resolve or include dependencies",
    )
    parser.add_argument(
        "--cascade",
        action="store_true",
        help="uninstall dependents of selected components too",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="reinstall, overwrite/remove modified files, or bypass softer checks",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="emit one machine-readable JSON document on stdout",
    )
    parser.add_argument(
        "--source",
        default=None,
        metavar="PATH",
        help="local source root or artifact directory (default: repository root)",
    )
    parser.add_argument(
        "--url-base",
        default=None,
        metavar="URL",
        help="optional URL base used to fetch missing artifacts",
    )
    parser.add_argument(
        "--prefix",
        default=None,
        metavar="PATH",
        help="install prefix (default: platform user prefix or QWAN_PREFIX)",
    )
    parser.add_argument(
        "--state-dir",
        default=None,
        metavar="PATH",
        help="directory for install manifest/state (default: platform state dir)",
    )
    parser.add_argument(
        "--checksum",
        default=ChecksumPolicy.VERIFY_IF_PRESENT.value,
        choices=[policy.value for policy in ChecksumPolicy],
        help="checksum verification policy (default: verify-if-present)",
    )
    parser.add_argument(
        "--checksum-sha256",
        action="append",
        default=[],
        metavar="COMPONENT:ARTIFACT=HEX",
        help="override expected sha256 for an artifact (repeatable)",
    )
    parser.add_argument(
        "--keep-backups",
        action="store_true",
        help="keep transaction backups under the state directory after success",
    )
    parser.add_argument(
        "--tui",
        action="store_true",
        help="use the Textual progress UI when a TTY and Textual are available",
    )
    parser.add_argument(
        "--no-color",
        action="store_true",
        help="disable colored/progress UI output",
    )
    parser.add_argument(
        "--verbose",
        "-v",
        action="store_true",
        help="show extra progress detail",
    )
    parser.add_argument(
        "--yes",
        "-y",
        action="store_true",
        help="assume yes (accepted for script compatibility; --apply is explicit)",
    )
    return parser


def add_install_parser(
    subparsers: Any,
    *,
    name: str = "install",
    prog: Optional[str] = None,
) -> argparse.ArgumentParser:
    """Attach the installer subcommand to an existing argparse subparsers."""
    parent = build_parser(prog or f"qwan {name}")
    return subparsers.add_parser(
        name,
        help="install, verify or uninstall QWAN components",
        description=(
            "Install, verify or uninstall QWAN components. Dry-run is the "
            "default; use --apply to change files."
        ),
        parents=[parent],
        add_help=False,
    )


def register(subparsers: Any, *, name: str = "install") -> argparse.ArgumentParser:
    return add_install_parser(subparsers, name=name)


def _parse_checksum_overrides(entries: Iterable[str]) -> Dict[str, str]:
    overrides: Dict[str, str] = {}
    for entry in entries or []:
        text = str(entry).strip()
        if not text:
            continue
        if "=" not in text:
            raise ChecksumError(
                f"invalid --checksum-sha256 value {entry!r}; expected COMPONENT:ARTIFACT=HEX",
                code="install.checksum-format",
            )
        key, _, value = text.partition("=")
        key = key.strip()
        value = value.strip()
        if not key or not value:
            raise ChecksumError(
                f"invalid --checksum-sha256 value {entry!r}; expected COMPONENT:ARTIFACT=HEX",
                code="install.checksum-format",
            )
        overrides[key] = value
    return overrides


def _base_payload(command: str, paths: PlatformPaths, mode: Optional[str] = None) -> Dict[str, Any]:
    payload: Dict[str, Any] = {
        "ok": False,
        "command": command,
        "mode": mode,
        "platform": paths.platform.to_dict(),
        "prefix": str(paths.prefix),
        "state_dir": str(paths.state_dir),
        "manifest_path": str(paths.manifest_path),
        "errors": [],
        "warnings": [],
    }
    return payload


def _add_error(payload: Dict[str, Any], exc: InstallError) -> None:
    payload.setdefault("errors", []).append(exc.to_dict())


def _total_units(plan: InstallPlan) -> int:
    if plan.operation.value == "uninstall":
        return max(len(plan.components), 1)
    return max(
        sum(len(c.artifacts) for c in plan.components if c.action is not ActionKind.SKIP),
        1,
    )


def _plan_warnings(plan: InstallPlan) -> List[str]:
    warnings = list(plan.warnings)
    for issue in plan.issues:
        if issue.severity == "warning":
            warnings.append(issue.message)
    return warnings


def _command_plan_payload(payload: Dict[str, Any], plan: InstallPlan) -> None:
    payload["plan"] = plan.to_dict()
    payload["ok"] = plan.ok
    payload["warnings"] = _plan_warnings(plan)
    if not plan.ok:
        payload["errors"] = [issue.to_dict() for issue in plan.errors]


def _registry_listing(registry: ComponentRegistry) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    for comp in registry.all():
        items.append(
            {
                "name": comp.name,
                "title": comp.title,
                "version": comp.version,
                "description": comp.description,
                "category": comp.category,
                "default_selected": comp.default_selected,
                "depends_on": [d.to_dict() for d in comp.depends_on],
                "conflicts": list(comp.conflicts),
                "platforms": list(comp.platforms),
                "tags": list(comp.tags),
                "post_install_hint": comp.post_install_hint,
                "artifacts": [
                    {
                        "name": a.name,
                        "kind": a.kind,
                        "destination": a.destination,
                        "optional": a.optional,
                        "platforms": list(a.platforms),
                        "description": a.description,
                    }
                    for a in comp.artifacts
                ],
            }
        )
    return items


def _make_reporter(args: argparse.Namespace, total: int, stderr: TextIO) -> ProgressReporter:
    return choose_reporter(
        use_tui=args.tui,
        json_mode=args.json,
        no_color=args.no_color,
        verbose=args.verbose,
        total_hint=total,
        stream=stderr,
    )


def _execute_with_progress(
    plan: InstallPlan,
    registry: ComponentRegistry,
    paths: PlatformPaths,
    source: LocalArtifactSource,
    manifest: InstallManifest,
    args: argparse.Namespace,
    stderr: TextIO,
) -> Tuple[int, Dict[str, Any]]:
    command = plan.operation.value
    mode = "apply" if args.apply else "dry-run"
    payload = _base_payload(command, paths, mode)
    _command_plan_payload(payload, plan)
    if not plan.ok:
        payload["execution"] = None
        return EXIT_USAGE, payload

    total = _total_units(plan)

    def operation(reporter: ProgressReporter) -> Any:
        return execute_plan(
            plan,
            registry,
            paths,
            source,
            manifest,
            progress=reporter,
            keep_backups=args.keep_backups,
        )

    try:
        use_textual = bool(
            args.tui and not args.json and textual_available() and sys.stdin.isatty() and sys.stdout.isatty()
        )
        if use_textual:
            fallback = _make_reporter(args, total, stderr)
            result = run_with_textual_progress(
                operation,
                title=f"QWAN {command}",
                total=total,
                fallback=fallback,
            )
        else:
            reporter = _make_reporter(args, total, stderr)
            try:
                result = operation(reporter)
            finally:
                reporter.close()
    except InstallError as exc:
        _add_error(payload, exc)
        payload["ok"] = False
        payload["execution"] = {
            "ok": False,
            "error": exc.to_dict(),
            "rolled_back": bool(exc.details.get("rolled_back", False)),
        }
        return exc.exit_code, payload

    payload["execution"] = result.to_dict()
    payload["ok"] = bool(result.ok)
    if command == "install" and result.applied:
        hints = []
        for name in result.installed:
            comp = registry.lookup(name)
            if comp is not None and comp.post_install_hint:
                hints.append({"component": name, "hint": comp.post_install_hint})
        payload["hints"] = hints
    return (EXIT_OK if result.ok else EXIT_FAILURE), payload


def _dispatch(
    args: argparse.Namespace,
    *,
    paths: PlatformPaths,
    registry: ComponentRegistry,
    source: LocalArtifactSource,
    manifest: InstallManifest,
) -> Tuple[int, Dict[str, Any]]:
    if args.list_available:
        payload = _base_payload("list", paths, "dry-run")
        payload["ok"] = True
        payload["components"] = _registry_listing(registry)
        installed = {
            name: {"version": rec.version, "installed_at": rec.installed_at}
            for name, rec in manifest.components.items()
        }
        payload["installed"] = installed
        return EXIT_OK, payload

    if args.installed:
        payload = _base_payload("list", paths, "dry-run")
        payload["ok"] = True
        payload["components"] = []
        payload["installed"] = {
            name: {
                "name": name,
                "version": rec.version,
                "installed_at": rec.installed_at,
                "updated_at": rec.updated_at,
                "source": rec.source,
                "files": len(rec.files),
                "dependencies": list(rec.dependencies),
            }
            for name, rec in manifest.components.items()
        }
        return EXIT_OK, payload

    if args.verify:
        payload = _base_payload("verify", paths, "verify")
        try:
            report = verify_installation(
                paths,
                manifest,
                registry=registry,
                components=args.components or None,
            )
        except InstallError as exc:
            _add_error(payload, exc)
            return exc.exit_code, payload
        payload["ok"] = report.ok
        payload["verification"] = report.to_dict()
        payload["errors"] = [issue.to_dict() for issue in report.issues]
        return (EXIT_OK if report.ok else EXIT_FAILURE), payload

    dry_run = not args.apply
    try:
        policy = ChecksumPolicy.parse(args.checksum)
    except ValueError as exc:
        payload = _base_payload("uninstall" if args.uninstall else "install", paths, "dry-run")
        _add_error(
            payload,
            InstallError(str(exc), code="install.checksum-policy", exit_code=EXIT_USAGE),
        )
        return EXIT_USAGE, payload

    try:
        if args.uninstall:
            plan = build_uninstall_plan(
                registry,
                paths,
                manifest,
                args.components,
                all_components=args.all_components,
                cascade=args.cascade,
                force=args.force,
                dry_run=dry_run,
            )
        else:
            plan = build_install_plan(
                registry,
                paths,
                source,
                manifest,
                args.components,
                all_components=args.all_components,
                include_optional=args.include_optional,
                no_deps=args.no_deps,
                force=args.force,
                dry_run=dry_run,
                checksum_policy=policy,
            )
    except InstallError as exc:
        payload = _base_payload(
            "uninstall" if args.uninstall else "install",
            paths,
            "apply" if args.apply else "dry-run",
        )
        _add_error(payload, exc)
        return exc.exit_code, payload

    return _execute_with_progress(plan, registry, paths, source, manifest, args, sys.stderr)


def _format_json(payload: Dict[str, Any]) -> str:
    return json.dumps(jsonable(payload), indent=2, sort_keys=True, ensure_ascii=False)


def format_text_result(payload: Dict[str, Any]) -> str:
    lines: List[str] = []
    command = payload.get("command", "install")
    mode = payload.get("mode")
    lines.append(f"QWAN {command}" + (f" ({mode})" if mode else ""))
    platform = payload.get("platform") or {}
    if platform:
        lines.append(
            f"Platform: {platform.get('key', '?')}   Prefix: {payload.get('prefix', '?')}"
        )
        lines.append(f"State:    {payload.get('state_dir', '?')}")
    if command == "list":
        components = payload.get("components") or []
        if components:
            lines.append("")
            lines.append("Available components:")
            for comp in components:
                default = "*" if comp.get("default_selected") else " "
                deps = ", ".join(d["target"] for d in comp.get("depends_on", [])) or "-"
                optional = ", ".join(
                    f"{d['target']}?" for d in comp.get("depends_on", []) if d.get("optional")
                )
                dep_text = deps
                if optional and deps == "-":
                    dep_text = optional
                elif optional and deps != "-":
                    dep_text = deps + (", " + optional if optional not in deps else "")
                lines.append(
                    f"  {default} {comp['name']:<14} {comp['version']:<8} "
                    f"{comp.get('title', '')}  [deps: {dep_text}]"
                )
            lines.append("  (* = selected by default)")
        installed = payload.get("installed") or {}
        if installed:
            lines.append("")
            lines.append("Installed components:")
            for name, info in installed.items():
                lines.append(
                    f"  {name:<14} {info.get('version', '?'):<8} "
                    f"{info.get('installed_at', '')}  files={info.get('files', '?')}"
                )
        elif payload.get("components"):
            lines.append("")
            lines.append("No components installed at this prefix.")
        return "\n".join(lines)

    if command == "verify":
        verification = payload.get("verification") or {}
        lines.append("")
        lines.append(
            f"Verification: {'OK' if payload.get('ok') else 'FAILED'} "
            f"({verification.get('checked_files', 0)} files checked)"
        )
        for name, info in (verification.get("components") or {}).items():
            state = "OK" if info.get("ok") else "FAILED"
            if not info.get("installed", True):
                state = "NOT INSTALLED"
            lines.append(
                f"  [{state}] {name} {info.get('version', '')} "
                f"files={info.get('files_checked', 0)}"
            )
        for issue in verification.get("issues") or []:
            lines.append(f"  ! {issue.get('component')}: {issue.get('message')}")
        return "\n".join(lines)

    plan = payload.get("plan")
    if plan:
        lines.append("")
        lines.append("Plan:")
        if not plan.get("components"):
            lines.append("  (nothing to do)")
        for comp in plan.get("components"):
            action = comp.get("action", "install")
            marker = {
                "install": "+",
                "upgrade": "^",
                "replace": "~",
                "skip": "=",
                "remove": "-",
                "keep": "=",
            }.get(action, "?")
            lines.append(
                f"  [{marker}] {comp['name']} {comp['version']} ({action}) - {comp.get('reason', '')}"
            )
            for artifact in comp.get("artifacts", []):
                size = artifact.get("size_bytes")
                size_text = f" ({size} bytes)" if isinstance(size, int) else ""
                src = artifact.get("source") or artifact.get("url") or artifact.get("source_kind")
                lines.append(
                    f"      {artifact['relative_destination']} <- {src}{size_text}"
                )
        warnings = payload.get("warnings") or []
        if warnings:
            lines.append("")
            lines.append("Warnings:")
            for warning in warnings:
                lines.append(f"  ! {warning}")
    execution = payload.get("execution")
    if execution:
        lines.append("")
        if execution.get("dry_run"):
            lines.append("Result: dry-run only; no files were changed. Use --apply to install.")
        elif execution.get("ok"):
            parts = []
            if execution.get("installed"):
                parts.append("installed " + ", ".join(execution["installed"]))
            if execution.get("removed"):
                parts.append("removed " + ", ".join(execution["removed"]))
            if execution.get("skipped"):
                parts.append("skipped " + ", ".join(execution["skipped"]))
            if not parts:
                parts.append("no changes")
            lines.append(
                f"Result: OK - {'; '.join(parts)} "
                f"(files written={execution.get('files_written', 0)}, "
                f"removed={execution.get('files_removed', 0)})"
            )
            lines.append(f"Manifest: {execution.get('manifest_path', '')}")
        else:
            error = execution.get("error") or {}
            lines.append(
                f"Result: FAILED - {error.get('message', 'operation failed')}"
            )
            if execution.get("rolled_back"):
                lines.append("Rollback: completed; prefix and manifest were restored.")
    errors = payload.get("errors") or []
    if errors and not (execution and execution.get("ok")):
        lines.append("")
        lines.append("Errors:")
        for err in errors:
            if isinstance(err, dict) and "message" in err:
                code = err.get("code", "")
                lines.append(f"  x {code}: {err['message']}")
            elif isinstance(err, dict) and "kind" in err:
                lines.append(f"  x {err.get('component')}: {err.get('message')}")
            else:
                lines.append(f"  x {err}")
    hints = payload.get("hints") or []
    if hints:
        lines.append("")
        lines.append("Next steps:")
        for item in hints:
            lines.append(f"  {item['component']}: {item['hint']}")
    return "\n".join(lines)


def run(
    argv: Optional[Sequence[str]] = None,
    *,
    stdout: Optional[TextIO] = None,
    stderr: Optional[TextIO] = None,
    prog: str = "qwan install",
) -> Tuple[int, Dict[str, Any]]:
    """Parse ``argv``, execute the installer command and print its output.

    Returns ``(exit_code, payload)``.  Exceptions are converted into stable
    JSON/text error output rather than tracebacks.
    """
    out = stdout if stdout is not None else sys.stdout
    err = stderr if stderr is not None else sys.stderr
    raw_argv = list(argv) if argv is not None else sys.argv[1:]
    parser = build_parser(prog)
    try:
        args = parser.parse_args(raw_argv)
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else EXIT_FAILURE
        payload = {
            "ok": code == 0,
            "command": "usage",
            "errors": []
            if code == 0
            else [{"code": "install.usage", "message": "invalid command-line arguments"}],
        }
        if code != 0 and "--json" in raw_argv:
            out.write(_format_json(payload) + "\n")
        return code, payload

    try:
        paths = PlatformPaths.from_environment(
            prefix=Path(args.prefix).expanduser() if args.prefix else None,
            state_dir=Path(args.state_dir).expanduser() if args.state_dir else None,
        )
        registry = build_registry(os.environ.get("QWAN_VERSION", DEFAULT_REGISTRY_VERSION))
        source_root = (
            Path(args.source).expanduser() if args.source else default_source_root()
        )
        overrides = _parse_checksum_overrides(args.checksum_sha256)
        url_base = args.url_base or os.environ.get("QWAN_URL_BASE") or None
        source = LocalArtifactSource(source_root, url_base=url_base, checksum_overrides=overrides)
        store = ManifestStore(
            paths.manifest_path,
            prefix=str(paths.prefix),
            platform_key=paths.platform.key,
        )
        manifest = store.load(missing_ok=True)
        exit_code, payload = _dispatch(
            args,
            paths=paths,
            registry=registry,
            source=source,
            manifest=manifest,
        )
    except InstallError as exc:
        payload = {
            "ok": False,
            "command": "uninstall" if getattr(args, "uninstall", False) else "install",
            "errors": [exc.to_dict()],
        }
        exit_code = exc.exit_code
    except Exception as exc:  # last-resort guard for clean CLI errors
        payload = {
            "ok": False,
            "command": "install",
            "errors": [
                {
                    "code": "install.unexpected-error",
                    "message": str(exc),
                    "details": {"type": type(exc).__name__},
                }
            ],
        }
        exit_code = EXIT_FAILURE

    if args.json:
        out.write(_format_json(payload) + "\n")
    else:
        out.write(format_text_result(payload) + "\n")
    try:
        out.flush()
    except (OSError, ValueError):
        pass
    return exit_code, payload


def execute(
    argv: Optional[Sequence[str]] = None,
    *,
    stdout: Optional[TextIO] = None,
    stderr: Optional[TextIO] = None,
) -> Tuple[int, Dict[str, Any]]:
    return run(argv, stdout=stdout, stderr=stderr)


def main(argv: Optional[Sequence[str]] = None) -> int:
    exit_code, _ = run(argv)
    return exit_code


def run_install(argv: Optional[Sequence[str]] = None) -> int:
    return main(argv)
