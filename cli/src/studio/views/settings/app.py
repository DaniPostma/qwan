"""Standalone CLI and app entry point for the Studio settings view.

Usage examples::

    python -m studio.views.settings
    python -m studio.views.settings --plain --section inference
    python -m studio.views.settings --json --search batch --limit 20
    python -m studio.views.settings --set inference.runtime.batch_size=8 --save
    python -m studio.views.settings --preset cpu-fast --apply-preset cpu-fast --save
    python -m studio.views.settings --export out.json --export-mode overrides

The module has no Textual dependency at import time; the interactive Textual
app is imported only when a TTY is available and no headless action was
requested.  Non-TTY environments and ``--plain`` always use the plain renderer.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Optional, Sequence

from .a36 import detect_a36_adapter
from .impact import ImpactAnalyzer
from .knobs import KnobError, KnobValidationError, load_knob_schema
from .navigation import SettingsViewModel
from .render import render_settings_plain
from .store import (
    SettingsError,
    SettingsPaths,
    SettingsStore,
    WRITE_SCOPES,
)


def _parse_set(expression: str) -> tuple[str, str]:
    if "=" not in expression:
        raise ValueError(f"expected KEY=VALUE, got {expression!r}")
    key, value = expression.split("=", 1)
    key = key.strip()
    if not key:
        raise ValueError(f"missing knob key in {expression!r}")
    return key, value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m studio.views.settings",
        description=(
            "QWAN Studio settings view: schema-driven 1000+ knob browser, "
            "profiles, presets, validation, import/export and impact previews."
        ),
    )
    parser.add_argument("--version", action="store_true", help="print version and exit")
    parser.add_argument(
        "-w", "--workspace", default=None, help="workspace root (default: cwd)"
    )
    parser.add_argument(
        "--scope",
        choices=WRITE_SCOPES,
        default="user",
        help="scope written by --save (default: user)",
    )
    parser.add_argument("--schema", default=None, help="path to qwan.schema.json")
    parser.add_argument(
        "--no-default-profile",
        action="store_true",
        help="ignore default profile / QWAN_PROFILE on launch",
    )

    output = parser.add_argument_group("output")
    output.add_argument("--plain", action="store_true", help="render plain text")
    output.add_argument("--json", action="store_true", help="emit JSON snapshot")
    output.add_argument(
        "--tui",
        action="store_true",
        help="force the interactive Textual app (requires a TTY and Textual)",
    )
    output.add_argument(
        "--impact",
        dest="show_impact",
        action="store_true",
        default=True,
        help="show impact preview (default)",
    )
    output.add_argument(
        "--no-impact", dest="show_impact", action="store_false", help="hide impact preview"
    )
    output.add_argument("--layers", action="store_true", help="show full layer stack")
    output.add_argument("--hints", action="store_true", help="show dependency hints in lists")
    output.add_argument("--profiles", action="store_true", help="include profiles summary")
    output.add_argument("--presets", action="store_true", help="include presets summary")
    output.add_argument("--paths", action="store_true", help="include config paths")
    output.add_argument(
        "--list-sections", action="store_true", help="list schema sections and exit"
    )

    view = parser.add_argument_group("navigation / filtering")
    view.add_argument("--section", default=None, help="select a section")
    view.add_argument("--group", default=None, help="select a group within a section")
    view.add_argument("--knob", default=None, help="select a knob by dotted key")
    view.add_argument("--search", default="", help="search knobs")
    view.add_argument("--tag", default=None, help="filter knobs by tag")
    view.add_argument(
        "--limit",
        type=int,
        default=None,
        help="limit displayed/search result knobs",
    )

    overlays = parser.add_argument_group("profiles and presets")
    overlays.add_argument("--profile", default=None, help="activate profile layer")
    overlays.add_argument("--preset", default=None, help="activate preset layer")
    overlays.add_argument(
        "--apply-profile",
        default=None,
        metavar="NAME",
        help="stage a profile's values as pending edits",
    )
    overlays.add_argument(
        "--apply-preset",
        default=None,
        metavar="NAME",
        help="stage a preset's values as pending edits",
    )
    overlays.add_argument(
        "--export-profile",
        default=None,
        metavar="NAME",
        help="export a profile to a file",
    )
    overlays.add_argument(
        "--export-preset",
        default=None,
        metavar="NAME",
        help="export a preset to a file",
    )
    overlays.add_argument(
        "--import-profile",
        default=None,
        metavar="PATH",
        help="import a profile JSON/TOML file",
    )
    overlays.add_argument(
        "--import-preset",
        default=None,
        metavar="PATH",
        help="import a preset JSON/TOML file",
    )

    actions = parser.add_argument_group("actions")
    actions.add_argument(
        "--set",
        dest="sets",
        action="append",
        default=[],
        metavar="KEY=VALUE",
        help="stage a knob value (repeatable)",
    )
    actions.add_argument(
        "--reset-section",
        default=None,
        metavar="SECTION",
        help="stage defaults for all knobs in a section",
    )
    actions.add_argument(
        "--reset-all",
        action="store_true",
        help="stage defaults for every knob",
    )
    actions.add_argument("--save", action="store_true", help="save pending edits to --scope")
    actions.add_argument("--import", dest="import_path", default=None, metavar="PATH", help="import settings file")
    actions.add_argument(
        "--replace",
        action="store_true",
        help="with --import, replace pending values with defaults first",
    )
    actions.add_argument("--export", dest="export_path", default=None, metavar="PATH", help="export settings file")
    actions.add_argument(
        "--export-format",
        choices=("json", "toml"),
        default=None,
        help="export format (default: infer from path)",
    )
    actions.add_argument(
        "--export-mode",
        choices=("pending", "effective", "overrides"),
        default="pending",
        help="which settings to export",
    )
    return parser


def build_snapshot(
    store: SettingsStore,
    vm: SettingsViewModel,
    *,
    limit: Optional[int] = None,
    show_impact: bool = True,
    show_layers: bool = False,
    show_hints: bool = False,
    show_profiles: bool = False,
    show_presets: bool = False,
    show_paths: bool = False,
) -> dict[str, Any]:
    """Build a JSON-serialisable snapshot of the current view state."""

    analyzer = ImpactAnalyzer(store.schema)
    knobs_out: list[dict[str, Any]] = []
    visible = vm.visible_knobs(limit=limit)
    for knob in visible:
        res = store.resolution(knob.key)
        item: dict[str, Any] = {
            "key": knob.key,
            "label": knob.label,
            "section": knob.section,
            "group": knob.group,
            "type": knob.type,
            "description": knob.description,
            "tags": list(knob.tags),
            "default": knob.default,
            "pending": store.pending_value(knob.key),
            "pending_text": store.pending_text(knob.key),
            "effective": res.value,
            "source": res.source,
            "source_label": res.source_label,
            "locked": res.locked,
            "dirty": store.is_dirty(knob.key),
            "invalid": store.is_invalid(knob.key),
            "error": store.field_error(knob.key),
        }
        if show_layers:
            item["layers"] = [entry.to_dict() for entry in res.layers]
        if show_hints:
            item["hints"] = [
                hint.as_dict()
                for hint in analyzer.dependency_hints(knob.key, store)
            ]
        knobs_out.append(item)
    snapshot: dict[str, Any] = {
        "schema": {
            "name": store.schema.name,
            "version": store.schema.version,
            "path": str(store.schema.path) if store.schema.path else "",
            "knob_count": store.schema.knob_count,
            "section_count": len(store.schema.sections),
            "declared_knob_count": store.schema.declared_knob_count,
            "declared_section_count": store.schema.declared_section_count,
            "warnings": list(store.schema.warnings),
        },
        "paths": store.paths.describe(),
        "target_scope": store.target_scope,
        "active_profile": store.active_profile,
        "active_preset": store.active_preset,
        "view": vm.snapshot(),
        "visible_total": vm.visible_total(),
        "knobs": knobs_out,
        "dirty": store.dirty_field_keys(),
        "errors": store.validation_errors(),
        "layer_warnings": store.layer_warnings(),
        "a36": detect_a36_adapter().describe(),
    }
    if show_impact:
        snapshot["impact"] = analyzer.preview(store).as_dict()
    if show_profiles:
        snapshot["profiles"] = [
            store.profile_overlay(name).as_dict() for name in store.profile_names()
        ]
    if show_presets:
        snapshot["presets"] = [
            store.preset_overlay(name).as_dict() for name in store.preset_names()
        ]
    if show_paths:
        snapshot["overlay_load_errors"] = dict(store.overlays.load_errors)
    return snapshot


def _emit_error(message: str, *, as_json: bool = False, code: str = "error") -> None:
    if as_json:
        print(json.dumps({"ok": False, "error": message, "code": code}, indent=2))
    else:
        print(f"error: {message}", file=sys.stderr)


def _apply_actions(
    store: SettingsStore,
    args: argparse.Namespace,
    *,
    as_json: bool,
) -> tuple[int, list[dict[str, Any]]]:
    """Run mutating actions in a deterministic order; return (exit_code, results)."""

    results: list[dict[str, Any]] = []
    exit_code = 0

    def record(kind: str, ok: bool, message: str, payload: Optional[dict[str, Any]] = None) -> None:
        nonlocal exit_code
        entry: dict[str, Any] = {"kind": kind, "ok": ok, "message": message}
        if payload:
            entry.update(payload)
        results.append(entry)
        if not ok:
            exit_code = 1
            if not as_json:
                print(f"{kind}: {message}", file=sys.stderr)

    if args.import_path:
        result = store.import_file(args.import_path, replace=args.replace)
        record(
            "import",
            result.ok,
            result.message,
            {"warnings": list(result.warnings), "applied": list(result.applied), "errors": dict(result.errors)},
        )

    if args.import_profile:
        result = store.overlays.import_overlay_file(args.import_profile, "profile")
        record(
            "import_profile",
            result.ok,
            result.message,
            {"applied": list(result.applied), "errors": dict(result.errors)},
        )

    if args.import_preset:
        result = store.overlays.import_overlay_file(args.import_preset, "preset")
        record(
            "import_preset",
            result.ok,
            result.message,
            {"applied": list(result.applied), "errors": dict(result.errors)},
        )

    if args.profile is not None:
        try:
            store.set_active_profile(args.profile)
            record("profile", True, f"Active profile: {args.profile}")
        except SettingsError as exc:
            record("profile", False, str(exc))

    if args.preset is not None:
        try:
            store.set_active_preset(args.preset)
            record("preset", True, f"Active preset: {args.preset}")
        except SettingsError as exc:
            record("preset", False, str(exc))

    if args.apply_profile:
        result = store.apply_profile_to_pending(args.apply_profile)
        record(
            "apply_profile",
            result.ok,
            result.message,
            {
                "warnings": list(result.warnings),
                "applied": list(result.applied),
                "skipped": list(result.skipped),
                "errors": dict(result.errors),
            },
        )

    if args.apply_preset:
        result = store.apply_preset(args.apply_preset)
        record(
            "apply_preset",
            result.ok,
            result.message,
            {
                "warnings": list(result.warnings),
                "applied": list(result.applied),
                "skipped": list(result.skipped),
                "errors": dict(result.errors),
            },
        )

    for expression in args.sets or []:
        try:
            key, raw_value = _parse_set(expression)
        except ValueError as exc:
            record("set", False, str(exc))
            continue
        knob = store.schema.find(key)
        if knob is None:
            record("set", False, f"unknown knob {key!r}")
            continue
        try:
            value = knob.coerce(raw_value)
        except KnobValidationError as exc:
            record("set", False, f"{key}: {exc.message}")
            continue
        ok, _pending, error = store.set_pending(key, value)
        if ok:
            record("set", True, f"{key} = {knob.format_value(value)}")
        else:
            record("set", False, f"{key}: {error}")

    if args.reset_section:
        try:
            count = store.reset_section(args.reset_section)
            record("reset_section", True, f"Reset {count} knob(s) in {args.reset_section}")
        except Exception as exc:
            record("reset_section", False, str(exc))

    if args.reset_all:
        count = store.reset_all()
        record("reset_all", True, f"Reset {count} knob(s) to defaults")

    if args.save:
        result = store.save(args.scope)
        record(
            "save",
            result.ok,
            result.message,
            {"path": result.path, "saved": list(result.saved), "errors": dict(result.errors)},
        )

    if args.export_path or args.export_profile or args.export_preset:
        if args.export_profile:
            result = store.overlays.export_overlay(
                args.export_profile, "profile", args.export_path, args.export_format
            )
            record("export_profile", result.ok, result.message, {"path": result.path, "errors": dict(result.errors)})
        elif args.export_preset:
            result = store.overlays.export_overlay(
                args.export_preset, "preset", args.export_path, args.export_format
            )
            record("export_preset", result.ok, result.message, {"path": result.path, "errors": dict(result.errors)})
        else:
            result = store.export_to_file(
                args.export_path,
                fmt=args.export_format,
                mode=args.export_mode,
            )
            record(
                "export",
                result.ok,
                result.message,
                {"path": result.path, "errors": dict(result.errors), "bytes": result.bytes_written},
            )

    return exit_code, results


def _has_headless_action(args: argparse.Namespace) -> bool:
    return bool(
        args.plain
        or args.json
        or args.list_sections
        or args.set
        or args.reset_section
        or args.reset_all
        or args.save
        or args.import_path
        or args.export_path
        or args.export_profile
        or args.export_preset
        or args.import_profile
        or args.import_preset
        or args.apply_profile
        or args.apply_preset
        or args.section
        or args.group
        or args.knob
        or args.search
        or args.tag
        or args.limit is not None
        or args.layers
        or args.hints
        or args.profiles
        or args.presets
        or args.paths
        or args.no_default_profile
    )


def _maybe_launch_tui(store: SettingsStore, args: argparse.Namespace) -> Optional[int]:
    if args.tui:
        if not (sys.stdin.isatty() and sys.stdout.isatty()):
            print("error: --tui requires an interactive terminal", file=sys.stderr)
            return 2
    elif not (sys.stdin.isatty() and sys.stdout.isatty()) or _has_headless_action(args):
        return None
    try:
        from .view import SettingsStudioApp, TEXTUAL_AVAILABLE
    except Exception as exc:
        print(f"error: could not load Textual view: {exc}", file=sys.stderr)
        return None if not args.tui else 1
    if not TEXTUAL_AVAILABLE:
        if args.tui:
            print(
                "error: Textual is not installed; use --plain or --json",
                file=sys.stderr,
            )
            return 1
        return None
    app = SettingsStudioApp(
        store=store,
        workspace=store.paths.workspace,
        target_scope=store.target_scope,
        active_profile=store.active_profile,
        active_preset=store.active_preset,
    )
    try:
        app.run()
    except Exception as exc:
        print(f"error: Textual app failed: {exc}", file=sys.stderr)
        return 1
    return 0


def run(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.version:
        from . import __version__

        print(f"qwan-studio-settings {__version__}")
        return 0

    as_json = bool(args.json)
    try:
        schema = load_knob_schema(args.schema)
    except KnobError as exc:
        _emit_error(str(exc), as_json=as_json, code="schema")
        return 1

    try:
        paths = SettingsPaths.discover(workspace=args.workspace)
        store = SettingsStore(
            schema=schema,
            paths=paths,
            target_scope=args.scope,
            use_default_profile=not args.no_default_profile,
        )
    except (SettingsError, KnobError) as exc:
        _emit_error(str(exc), as_json=as_json, code="config")
        return 1

    action_code, action_results = _apply_actions(store, args, as_json=as_json)

    if args.list_sections:
        sections = [section.as_dict() for section in schema.sections]
        if as_json:
            print(
                json.dumps(
                    {
                        "schema": {
                            "name": schema.name,
                            "version": schema.version,
                            "knob_count": schema.knob_count,
                            "section_count": len(schema.sections),
                            "declared_knob_count": schema.declared_knob_count,
                            "declared_section_count": schema.declared_section_count,
                            "warnings": list(schema.warnings),
                        },
                        "sections": sections,
                        "actions": action_results,
                    },
                    indent=2,
                    default=str,
                )
            )
        else:
            print(f"{schema.name} v{schema.version} — {schema.knob_count} knobs, {len(schema.sections)} sections")
            for section in schema.sections:
                print(
                    f"  {section.name:<22} {section.knob_count:>4} knobs  "
                    f"{len(section.groups):>2} groups  {section.description}"
                )
            for warning in schema.warnings:
                print(f"  warning: {warning}")
            for entry in action_results:
                print(("ok: " if entry["ok"] else "FAILED: ") + str(entry["message"]))
        return action_code

    # Build view model for rendering / JSON.
    try:
        vm = SettingsViewModel(store)
        if args.section:
            vm.select_section(args.section, group=args.group)
        elif args.group:
            if vm.section:
                vm.select_group(vm.section, args.group)
        if args.search:
            vm.set_query(args.search)
        if args.tag:
            vm.set_tag(args.tag)
        if args.knob:
            vm.select_knob(args.knob)
    except Exception as exc:
        _emit_error(str(exc), as_json=as_json, code="navigation")
        return 1

    tui_code = _maybe_launch_tui(store, args)
    if tui_code is not None:
        return tui_code

    if as_json:
        snapshot = build_snapshot(
            store,
            vm,
            limit=args.limit,
            show_impact=args.show_impact,
            show_layers=args.layers,
            show_hints=args.hints,
            show_profiles=args.profiles,
            show_presets=args.presets,
            show_paths=args.paths,
        )
        snapshot["actions"] = action_results
        snapshot["ok"] = action_code == 0
        print(json.dumps(snapshot, indent=2, default=str, sort_keys=False))
        return action_code

    text = render_settings_plain(
        store,
        vm,
        limit=args.limit,
        show_layers=args.layers,
        show_hints=args.hints,
        show_impact=args.show_impact,
        show_profiles=args.profiles,
        show_presets=args.presets,
        show_paths=args.paths,
    )
    print(text)
    if action_results:
        print("")
        print("Actions:")
        for entry in action_results:
            prefix = "ok" if entry["ok"] else "FAILED"
            print(f"  {prefix}: {entry['message']}")
            for warning in entry.get("warnings", []) or []:
                print(f"      warning: {warning}")
    return action_code


def main(argv: Optional[Sequence[str]] = None) -> int:
    return run(argv)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())


__all__ = ["build_parser", "build_snapshot", "main", "run"]
