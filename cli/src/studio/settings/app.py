"""Standalone entry point for the QWAN Studio settings / preferences TUI.

Run with ``python -m studio.settings`` or use the reusable widgets from
:mod:`studio.settings` inside ``qwan studio`` (A30).

Interactive TTY runs launch :class:`SettingsApp`; ``--plain`` and non-TTY
environments fall back to the Rich/plain renderer so settings can still be
inspected without Textual.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Optional, Sequence

from .config import (
    SOURCE_LABELS,
    WRITE_SCOPES,
    SettingsManager,
    SettingsPaths,
)
from .keymap import KEYMAP_ACTIONS
from .render import render_settings_plain
from .theme import resolve_theme, studio_theme_name

__version__ = "1.0.0"

PROG = "python -m studio.settings"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=PROG,
        description=(
            "QWAN Studio settings and preferences. Launches the interactive "
            "Textual settings app on a TTY, or renders a plain summary when "
            "stdout/stdin is not interactive or --plain/--json is used."
        ),
    )
    parser.add_argument(
        "-w",
        "--workspace",
        default=None,
        metavar="PATH",
        help="Workspace directory used for project settings discovery.",
    )
    parser.add_argument(
        "--scope",
        choices=WRITE_SCOPES,
        default="user",
        help="Layer targeted when saving changes (default: user).",
    )
    parser.add_argument(
        "--plain",
        action="store_true",
        help="Do not launch the TUI; print a plain-text settings summary.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Print a machine-readable JSON snapshot and exit.",
    )
    parser.add_argument(
        "--category",
        default=None,
        metavar="NAME",
        help="Limit plain/JSON output to one category "
        "(appearance, terminal, editor, paths, models, runtime, advanced).",
    )
    parser.add_argument(
        "--search",
        default="",
        metavar="QUERY",
        help="Filter plain/JSON settings by whitespace-separated search terms.",
    )
    parser.add_argument(
        "--layers",
        action="store_true",
        help="Include per-layer provenance details in plain output.",
    )
    parser.add_argument(
        "--paths",
        action="store_true",
        help="Show discovered config file paths in plain output.",
    )
    parser.add_argument(
        "--keymap",
        action="store_true",
        help="Include the keymap bindings in plain output.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"QWAN Studio settings {__version__}",
    )
    return parser


def _json_value(value: Any) -> Any:
    if isinstance(value, (bool, int, float, str)) or value is None:
        return value
    if hasattr(value, "value"):
        return _json_value(value.value)
    return str(value)


def build_snapshot(
    manager: SettingsManager,
    *,
    category: Optional[str] = None,
    query: str = "",
) -> dict[str, Any]:
    """Build the JSON snapshot emitted by ``--json``."""

    schema = manager.schema
    fields = schema.search(query, category) if query else schema.fields_for(category)
    settings: list[dict[str, Any]] = []
    for field in fields:
        res = manager.resolution(field.key)
        settings.append(
            {
                "key": field.key,
                "label": field.label,
                "category": field.category,
                "kind": field.kind.value,
                "description": field.description,
                "effective": _json_value(res.value),
                "pending": _json_value(manager.pending_value(field.key)),
                "formatted": field.format_value(res.value),
                "source": res.source,
                "source_label": res.source_label,
                "locked": res.locked,
                "dirty": manager.is_dirty(field.key),
                "invalid": manager.is_invalid(field.key),
                "error": manager.field_error(field.key),
                "default": _json_value(field.default),
                "restart_required": field.restart_required,
                "env": list(field.env_names),
                "layers": [
                    {
                        "layer": layer.layer,
                        "label": SOURCE_LABELS.get(layer.layer, layer.layer.upper()),
                        "value": _json_value(layer.value) if layer.valid else None,
                        "raw": _json_value(layer.raw) if layer.raw is not None else None,
                        "origin": layer.origin,
                        "valid": layer.valid,
                        "error": layer.error,
                    }
                    for layer in res.layers
                ],
                "errors": list(res.errors),
            }
        )

    keymap: list[dict[str, Any]] = []
    for action in KEYMAP_ACTIONS:
        res = manager.keymap_resolution(action.action)
        keymap.append(
            {
                "action": action.action,
                "label": action.label,
                "group": action.group,
                "description": action.description,
                "default": action.default,
                "effective": _json_value(res.value),
                "pending": manager.pending_keybinding(action.action),
                "source": res.source,
                "source_label": res.source_label,
                "locked": res.locked,
                "dirty": manager.is_keymap_dirty(action.action),
                "error": manager.keymap_error_for(action.action),
                "env": list(res.env_names),
                "layers": [
                    {
                        "layer": layer.layer,
                        "label": SOURCE_LABELS.get(layer.layer, layer.layer.upper()),
                        "value": _json_value(layer.value) if layer.valid else None,
                        "origin": layer.origin,
                        "valid": layer.valid,
                        "error": layer.error,
                    }
                    for layer in res.layers
                ],
            }
        )

    theme_name = str(manager.pending_value("appearance.theme"))
    accent = str(manager.pending_value("appearance.accent"))
    reduced = bool(manager.pending_value("terminal.reduced_motion"))
    palette = resolve_theme(theme_name, accent=accent)
    errors = manager.validation_errors()
    return {
        "schema": schema.name,
        "version": schema.version,
        "workspace": str(manager.paths.workspace),
        "target_scope": manager.target_scope,
        "paths": manager.paths.describe(),
        "category": category,
        "query": query,
        "dirty": manager.dirty_keys(),
        "errors": errors,
        "valid": not errors,
        "layer_errors": dict(manager.layer_errors),
        "categories": [item.as_dict() for item in schema.category_list()],
        "settings": settings,
        "keymap": keymap,
        "theme": {
            "selected": theme_name,
            "resolved": palette.name,
            "studio_theme": studio_theme_name(theme_name),
            "accent": palette.accent,
            "reduced_motion": reduced,
            "palette": palette.as_dict(),
        },
    }


def _validate_category(manager: SettingsManager, category: Optional[str]) -> Optional[str]:
    if not category:
        return None
    names = {item.name for item in manager.schema.categories}
    if category not in names:
        available = ", ".join(sorted(names))
        return f"unknown category {category!r}; choose from: {available}"
    return None


def _plain_output(manager: SettingsManager, args: argparse.Namespace) -> str:
    category = args.category or None
    include_keymap = bool(
        args.keymap
        or category == "editor"
        or "keymap" in (args.search or "").casefold()
    )
    return render_settings_plain(
        manager,
        category=category,
        query=args.search or "",
        show_layers=args.layers,
        include_keymap=include_keymap,
        show_paths=args.paths,
    )


def _can_use_textual() -> bool:
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return False
    try:
        from . import ui as ui_module
    except Exception:
        return False
    return bool(getattr(ui_module, "TEXTUAL_AVAILABLE", False))


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Run the standalone settings application or plain/JSON renderer."""

    parser = build_parser()
    args = parser.parse_args(argv)

    workspace = args.workspace
    if workspace:
        workspace_path = Path(workspace).expanduser()
        if workspace_path.exists() and not workspace_path.is_dir():
            print(f"error: workspace is not a directory: {workspace_path}", file=sys.stderr)
            return 2

    try:
        paths = SettingsPaths.discover(workspace=workspace)
        manager = SettingsManager(paths=paths, target_scope=args.scope)
    except Exception as exc:  # noqa: BLE001 - CLI boundary
        print(f"error: could not load settings: {exc}", file=sys.stderr)
        return 1

    category_error = _validate_category(manager, args.category)
    if category_error:
        print(f"error: {category_error}", file=sys.stderr)
        return 2

    if args.as_json:
        snapshot = build_snapshot(manager, category=args.category, query=args.search or "")
        try:
            sys.stdout.write(json.dumps(snapshot, indent=2, sort_keys=True, default=str) + "\n")
        except BrokenPipeError:
            return 0
        return 0

    if not args.plain and _can_use_textual():
        try:
            from . import ui as ui_module
        except Exception as exc:  # noqa: BLE001 - fall back to plain
            print(f"warning: Textual unavailable ({exc}); showing plain output", file=sys.stderr)
        else:
            try:
                app = ui_module.SettingsApp(manager=manager)
                app.run()
                return 0
            except KeyboardInterrupt:
                return 130
            except Exception as exc:  # noqa: BLE001 - degrade to plain output
                print(
                    f"warning: interactive settings failed ({type(exc).__name__}: {exc}); "
                    "showing plain output",
                    file=sys.stderr,
                )

    text = _plain_output(manager, args)
    try:
        sys.stdout.write(text.rstrip("\n") + "\n")
    except BrokenPipeError:
        return 0
    return 0


__all__ = [
    "__version__",
    "build_parser",
    "build_snapshot",
    "main",
]


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
