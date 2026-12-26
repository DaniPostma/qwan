"""Command-line surface for ``qwan ls / info / rm`` and model registry tools.

The module exposes both an argparse integration point (:func:`build_parser`,
:func:`register`) and direct high-level helpers used by tests or the CLI
dispatcher.  ``main(argv)`` is fully self-contained and returns an exit code.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Optional, Sequence

from .operations import (
    OperationCancelled,
    export_model,
    import_model,
    list_trash,
    purge_trash,
    remove_model,
    restore_model,
)
from .output import (
    make_console,
    parse_columns,
    render_error,
    render_export_result,
    render_import_result,
    render_index_info,
    render_info,
    render_ls,
    render_remove_result,
    render_restore_result,
    render_tag_result,
    render_trash_list,
)
from .registry import ModelRegistry
from .types import (
    CommandResult,
    ModelNotFoundError,
    RegistryError,
    iso_time,
    sha256_file,
)


def _emit_json(data: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(data, indent=2, default=str) + "\n")
    sys.stdout.flush()


def _common_parent() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--root", default=argparse.SUPPRESS,
                        help="model registry root directory "
                             "(default: $QWAN_MODELS_DIR, $QWAN_HOME/models, "
                             "~/.qwan/models)")
    common.add_argument("--json", "-j", action="store_true",
                        default=argparse.SUPPRESS,
                        help="emit machine-readable JSON")
    common.add_argument("--no-color", action="store_true",
                        default=argparse.SUPPRESS,
                        help="disable ANSI color in Rich output")
    return common


def build_parser(prog: str = "qwan") -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=prog,
        description="Manage local QWAN model artifacts (.qbin registry).",
    )
    parser.add_argument("--root", default=None,
                        help="model registry root directory")
    parser.add_argument("--json", "-j", action="store_true",
                        help="emit machine-readable JSON")
    parser.add_argument("--no-color", action="store_true",
                        help="disable ANSI color in Rich output")
    common = _common_parent()
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")

    # ---------------------------------------------------------------- ls
    p_ls = sub.add_parser("ls", parents=[common],
                          help="list models with search/filter/sort")
    p_ls.add_argument("query", nargs="?", default=None,
                      help="search id, name, metadata, tags")
    p_ls.add_argument("--tag", action="append", default=[],
                      help="require tag (repeatable)")
    p_ls.add_argument("--exclude-tag", action="append", default=[],
                      help="exclude tag (repeatable)")
    p_ls.add_argument("--sort", default="name",
                      choices=["name", "id", "size", "modified", "created",
                               "tags", "format", "status"],
                      help="sort column (default: name)")
    p_ls.add_argument("--reverse", "-r", action="store_true",
                      help="reverse sort order")
    p_ls.add_argument("--columns", default=None,
                      help="comma-separated columns: id,name,version,format,"
                           "size,modified,created,tags,status,path,sha256,"
                           "description (or all)")
    p_ls.add_argument("--valid-only", action="store_true",
                      help="only show valid qbin files")
    p_ls.add_argument("--kind", choices=["directory", "file"], default=None,
                      help="filter by model storage kind")
    p_ls.add_argument("--hash", action="store_true",
                      help="compute sha256 while scanning")
    p_ls.add_argument("--refresh", action="store_true",
                      help="rebuild and write the registry index")
    p_ls.add_argument("--all-tags", action="store_true",
                      help="list all known tags instead of models")
    p_ls.set_defaults(handler=_handle_ls)

    # -------------------------------------------------------------- info
    p_info = sub.add_parser("info", parents=[common],
                            help="show detailed metadata for one model")
    p_info.add_argument("ref", help="model id, name or path")
    p_info.set_defaults(handler=_handle_info)

    # ---------------------------------------------------------------- rm
    p_rm = sub.add_parser("rm", parents=[common],
                          help="safely remove a model (soft-delete to trash)")
    p_rm.add_argument("ref", help="model id, name or path")
    p_rm.add_argument("--yes", "-y", action="store_true",
                      help="confirm without prompting")
    p_rm.add_argument("--dry-run", action="store_true",
                      help="show what would be removed")
    p_rm.add_argument("--permanent", action="store_true",
                      help="delete permanently instead of moving to trash")
    p_rm.set_defaults(handler=_handle_rm)

    # ------------------------------------------------------------ import
    p_import = sub.add_parser("import", parents=[common],
                              help="import a .qbin, manifest, zip bundle or "
                                   "model directory")
    p_import.add_argument("source", help="source .qbin/.json/.zip or directory")
    p_import.add_argument("--name", default=None,
                          help="override model id / directory name")
    p_import.add_argument("--tag", action="append", default=[],
                          help="tag to attach (repeatable)")
    p_import.add_argument("--replace", action="store_true",
                          help="replace an existing model (old copy to trash)")
    p_import.add_argument("--force", action="store_true",
                          help="alias for --replace")
    p_import.add_argument("--no-strict", action="store_true",
                          help="allow importing a qbin with validation errors")
    p_import.set_defaults(handler=_handle_import)

    # ------------------------------------------------------------ export
    p_export = sub.add_parser("export", parents=[common],
                              help="export a model as qbin + manifest")
    p_export.add_argument("ref", help="model id, name or path")
    p_export.add_argument("dest", help="destination directory, .zip, or .qbin "
                                       "when --format qbin")
    p_export.add_argument("--format", choices=["auto", "dir", "zip", "qbin"],
                          default="auto", help="export format")
    p_export.add_argument("--force", action="store_true",
                          help="overwrite existing destination")
    p_export.add_argument("--no-metadata", action="store_true",
                          help="omit metadata.json from the bundle")
    p_export.set_defaults(handler=_handle_export)

    # --------------------------------------------------------------- tag
    p_tag = sub.add_parser("tag", parents=[common],
                           help="manage model tags")
    tag_sub = p_tag.add_subparsers(dest="tag_action", metavar="ACTION")
    for action, help_text in (
        ("add", "add tags to a model"),
        ("remove", "remove tags from a model"),
        ("set", "replace all tags on a model"),
    ):
        sp = tag_sub.add_parser(action, parents=[common], help=help_text)
        sp.add_argument("ref", help="model id, name or path")
        sp.add_argument("tags", nargs="+", help="tag name(s)")
        sp.set_defaults(handler=_handle_tag, tag_action=action)
    sp_list = tag_sub.add_parser("list", parents=[common],
                                 help="list tags (all, or for one model)")
    sp_list.add_argument("ref", nargs="?", default=None)
    sp_list.set_defaults(handler=_handle_tag, tag_action="list")

    # ------------------------------------------------------------- trash
    p_trash = sub.add_parser("trash", parents=[common],
                             help="inspect trash, restore or purge entries")
    trash_sub = p_trash.add_subparsers(dest="trash_action", metavar="ACTION")
    sp_tl = trash_sub.add_parser("list", parents=[common],
                                 help="list trashed models")
    sp_tl.set_defaults(handler=_handle_trash, trash_action="list")
    sp_tr = trash_sub.add_parser("restore", parents=[common],
                                 help="restore a trashed model (default: latest)")
    sp_tr.add_argument("trash_id", nargs="?", default=None,
                       help="trash id or model id")
    sp_tr.set_defaults(handler=_handle_trash, trash_action="restore")
    sp_tp = trash_sub.add_parser("purge", parents=[common],
                                 help="permanently delete a trash entry (or all)")
    sp_tp.add_argument("trash_id", nargs="?", default=None)
    sp_tp.add_argument("--yes", "-y", action="store_true")
    sp_tp.set_defaults(handler=_handle_trash, trash_action="purge")
    sp_te = trash_sub.add_parser("empty", parents=[common],
                                 help="permanently empty the trash")
    sp_te.add_argument("--yes", "-y", action="store_true")
    sp_te.set_defaults(handler=_handle_trash, trash_action="empty")

    # ------------------------------------------------------------- index
    p_index = sub.add_parser("index", parents=[common],
                             help="inspect or rebuild the registry index file")
    index_sub = p_index.add_subparsers(dest="index_action", metavar="ACTION")
    sp_is = index_sub.add_parser("show", parents=[common],
                                 help="show index metadata")
    sp_is.set_defaults(handler=_handle_index, index_action="show")
    sp_ir = index_sub.add_parser("rebuild", parents=[common],
                                 help="rescan and rewrite index.json")
    sp_ir.set_defaults(handler=_handle_index, index_action="rebuild")

    # ------------------------------------------------------------ browse
    p_browse = sub.add_parser("browse", parents=[common],
                              aliases=["tui"],
                              help="open the interactive Textual model browser")
    p_browse.set_defaults(handler=_handle_browse)

    return parser


def register(subparsers: Any, *, prog: str = "qwan") -> argparse.ArgumentParser:
    """Register the ``models`` command group on an existing subparsers object."""

    parser = subparsers.add_parser(
        "models", prog=f"{prog} models",
        help="manage local model artifacts",
        description="Manage local QWAN model artifacts (.qbin registry).")
    parser.add_argument("--root", default=None)
    parser.add_argument("--json", "-j", action="store_true")
    parser.add_argument("--no-color", action="store_true")
    common = _common_parent()
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")

    # Reuse build_parser() and transplant its subparser definitions by name.
    reference = build_parser(prog=prog)
    ref_sub = next(
        action for action in reference._actions
        if isinstance(action, argparse._SubParsersAction)
    )
    for name, choice in ref_sub.choices.items():
        if name in ("browse", "tui"):
            continue
        sub._name_parser_map[name] = choice
        # choices dict is shared with _choices_actions; add help entry.
    # Add browse/tui pointing at the same parser objects for a consistent UI.
    sub._name_parser_map["browse"] = ref_sub.choices["browse"]
    sub._name_parser_map["tui"] = ref_sub.choices["tui"]
    parser.set_defaults(handler=_handle_missing_command)
    return parser


def _registry(args: argparse.Namespace, root_override: Optional[str | Path] = None) -> ModelRegistry:
    root = root_override if root_override is not None else getattr(args, "root", None)
    return ModelRegistry(root)


def _handle_missing_command(args: argparse.Namespace) -> int:
    print("usage: qwan models COMMAND [options]; "
          "commands: ls, info, rm, import, export, tag, trash, index, browse",
          file=sys.stderr)
    return 2


def _handle_ls(args: argparse.Namespace, registry: ModelRegistry, console: Any) -> int:
    json_mode = bool(getattr(args, "json", False))
    if args.all_tags:
        records = registry.scan(compute_hashes=False)
        tags = registry.all_tags(records=records)
        if json_mode:
            _emit_json({
                "ok": True, "command": "ls", "mode": "tags",
                "root": str(registry.root), "count": len(tags), "tags": tags,
            })
        else:
            console.print("\n".join(tags) if tags else "No tags yet.")
        return 0

    if args.columns:
        parse_columns(args.columns)
    wants_sha = "sha256" in str(args.columns or "").lower()
    if args.refresh:
        all_records = registry.refresh(write=True, compute_hashes=True)
    else:
        all_records = registry.scan(compute_hashes=bool(args.hash or wants_sha))
    records = registry.filter_records(
        query=args.query,
        tags=args.tag,
        exclude_tags=args.exclude_tag,
        valid_only=args.valid_only,
        kind=args.kind,
        sort=args.sort,
        reverse=args.reverse,
        records=all_records,
    )
    if json_mode:
        models = [record.to_summary() for record in records]
        _emit_json({
            "ok": True,
            "command": "ls",
            "root": str(registry.root),
            "count": len(models),
            "filters": {
                "query": args.query,
                "tags": list(args.tag or []),
                "exclude_tags": list(args.exclude_tag or []),
                "sort": args.sort,
                "reverse": bool(args.reverse),
                "valid_only": bool(args.valid_only),
                "kind": args.kind,
            },
            "models": models,
        })
        return 0
    render_ls(records, console, columns=args.columns, query=args.query,
              tag_filter=list(args.tag or []),
              footer=f"root: {registry.root}")
    return 0


def _handle_info(args: argparse.Namespace, registry: ModelRegistry, console: Any) -> int:
    json_mode = bool(getattr(args, "json", False))
    records = registry.scan(compute_hashes=False)
    record = registry.find(args.ref, records=records)
    if not record.sha256 and record.primary_qbin:
        try:
            record.sha256 = sha256_file(Path(record.primary_qbin))
        except OSError:
            pass
    detail = record.to_detail()
    if json_mode:
        _emit_json({
            "ok": True, "command": "info", "root": str(registry.root),
            "model": detail,
        })
        return 0
    render_info(detail, console)
    return 0


def _handle_rm(args: argparse.Namespace, registry: ModelRegistry, console: Any) -> int:
    json_mode = bool(getattr(args, "json", False))
    result = remove_model(
        args.ref,
        registry=registry,
        assume_yes=bool(args.yes),
        permanent=bool(args.permanent),
        dry_run=bool(args.dry_run),
    )
    if json_mode:
        _emit_json({"ok": True, "command": "rm", "root": str(registry.root),
                    **result.to_dict()})
        return 0
    render_remove_result(result, console)
    return 0


def _handle_import(args: argparse.Namespace, registry: ModelRegistry, console: Any) -> int:
    json_mode = bool(getattr(args, "json", False))
    result = import_model(
        args.source,
        registry=registry,
        name=args.name,
        force=bool(args.force or args.replace),
        replace=bool(args.replace or args.force),
        tags=list(args.tag or []),
        strict=not bool(args.no_strict),
    )
    if json_mode:
        _emit_json({"ok": True, "command": "import", "root": str(registry.root),
                    **result.to_dict()})
        return 0
    render_import_result(result, console)
    return 0


def _handle_export(args: argparse.Namespace, registry: ModelRegistry, console: Any) -> int:
    json_mode = bool(getattr(args, "json", False))
    result = export_model(
        args.ref,
        args.dest,
        registry=registry,
        fmt=args.format,
        force=bool(args.force),
        include_metadata=not bool(args.no_metadata),
    )
    if json_mode:
        _emit_json({"ok": True, "command": "export", "root": str(registry.root),
                    **result.to_dict()})
        return 0
    render_export_result(result, console)
    return 0


def _handle_tag(args: argparse.Namespace, registry: ModelRegistry, console: Any) -> int:
    json_mode = bool(getattr(args, "json", False))
    action = getattr(args, "tag_action", None)
    if action == "list":
        if args.ref:
            record = registry.find(args.ref)
            tags = list(record.tags)
            model_id: Optional[str] = record.id
        else:
            tags = registry.all_tags()
            model_id = None
        if json_mode:
            data: dict[str, Any] = {
                "ok": True, "command": "tag list", "root": str(registry.root),
                "count": len(tags), "tags": tags,
            }
            if model_id:
                data["model_id"] = model_id
            _emit_json(data)
            return 0
        if model_id:
            render_tag_result(registry.find(model_id), "Tags", tags, console)
        else:
            console.print("\n".join(tags) if tags else "No tags yet.")
        return 0
    if action == "add":
        record = registry.add_tags(args.ref, args.tags)
        verb = "Added tags"
    elif action == "remove":
        record = registry.remove_tags(args.ref, args.tags)
        verb = "Removed tags"
    elif action == "set":
        record = registry.set_tags(args.ref, args.tags)
        verb = "Set tags"
    else:
        raise RegistryError("tag action required: add, remove, set or list",
                            code="QWAN_USAGE")
    if json_mode:
        _emit_json({
            "ok": True, "command": f"tag {action}",
            "root": str(registry.root),
            "model": record.to_summary(),
            "tags": list(record.tags),
        })
        return 0
    render_tag_result(record, verb, record.tags, console)
    return 0


def _handle_trash(args: argparse.Namespace, registry: ModelRegistry, console: Any) -> int:
    json_mode = bool(getattr(args, "json", False))
    action = getattr(args, "trash_action", None)
    if action == "restore":
        result = restore_model(getattr(args, "trash_id", None), registry=registry)
        if json_mode:
            _emit_json({"ok": True, "command": "trash restore",
                        "root": str(registry.root), **result.to_dict()})
            return 0
        render_restore_result(result, console)
        return 0
    if action in ("purge", "empty"):
        target = None if action == "empty" else getattr(args, "trash_id", None)
        removed = purge_trash(target, registry=registry,
                              assume_yes=bool(getattr(args, "yes", False)))
        if json_mode:
            _emit_json({"ok": True, "command": f"trash {action}",
                        "root": str(registry.root),
                        "purged": removed, "count": len(removed)})
            return 0
        if removed:
            console.print(f"Purged {len(removed)} trash item(s)")
        else:
            console.print("Trash is empty.")
        return 0
    if action in (None, "list"):
        entries = list_trash(registry)
        if json_mode:
            _emit_json({"ok": True, "command": "trash list",
                        "root": str(registry.root),
                        "count": len(entries), "items": entries})
            return 0
        render_trash_list(entries, console)
        return 0
    raise RegistryError(f"unknown trash action: {action}", code="QWAN_USAGE")


def _handle_index(args: argparse.Namespace, registry: ModelRegistry, console: Any) -> int:
    json_mode = bool(getattr(args, "json", False))
    action = getattr(args, "index_action", None) or "show"
    if action == "rebuild":
        records = registry.refresh(write=True, compute_hashes=True)
        index = registry.load_index()
        info = _index_summary(registry, index, exists=True)
        info["rebuilt"] = True
        info["count"] = len(records)
        if json_mode:
            _emit_json({"ok": True, "command": "index rebuild",
                        "root": str(registry.root), "index": info})
            return 0
        render_index_info(info, console)
        return 0
    if action == "show":
        exists = registry.index_path.is_file()
        if exists:
            index = registry.load_index()
        else:
            index = registry.index_snapshot()
        info = _index_summary(registry, index, exists=exists)
        if json_mode:
            _emit_json({"ok": True, "command": "index show",
                        "root": str(registry.root), "index": info})
            return 0
        render_index_info(info, console)
        return 0
    raise RegistryError(f"unknown index action: {action}", code="QWAN_USAGE")


def _index_summary(registry: ModelRegistry, index: dict[str, Any], *,
                   exists: bool) -> dict[str, Any]:
    models = index.get("models") if isinstance(index.get("models"), dict) else {}
    compact = {
        model_id: {
            "name": entry.get("name", ""),
            "tags": entry.get("tags", []),
            "size_bytes": entry.get("size_bytes", 0),
            "qbin": entry.get("qbin"),
            "format_version": entry.get("format_version", ""),
            "valid": entry.get("valid", False),
        }
        for model_id, entry in sorted(models.items())
        if isinstance(entry, dict)
    }
    return {
        "path": str(registry.index_path),
        "exists": exists,
        "schema": index.get("schema", 1),
        "generator": index.get("generator", "qwan-models"),
        "updated_at": index.get("updated_at"),
        "count": len(compact),
        "models": compact,
    }


def _handle_browse(args: argparse.Namespace, registry: ModelRegistry, console: Any) -> int:
    if bool(getattr(args, "json", False)):
        _emit_json({
            "ok": False, "command": "browse",
            "error": {"code": "QWAN_USAGE",
                      "message": "--json is not supported for the interactive browser"},
        })
        return 2
    from .tui import run_browser
    run_browser(registry.root)
    return 0


def main(
    argv: Optional[Sequence[str]] = None,
    *,
    root: Optional[str | Path] = None,
    console: Any = None,
    prog: str = "qwan models",
) -> int:
    parser = build_parser(prog=prog)
    try:
        args = parser.parse_args(list(argv) if argv is not None else None)
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 2
        return code
    if not getattr(args, "command", None):
        parser.print_help()
        return 2
    handler = getattr(args, "handler", None)
    if handler is None:
        return _handle_missing_command(args)
    json_mode = bool(getattr(args, "json", False))
    if console is None:
        console = make_console(no_color=bool(getattr(args, "no_color", False)))
    registry = _registry(args, root)
    command_label = getattr(args, "command", "") or ""
    try:
        return int(handler(args, registry, console))
    except RegistryError as exc:
        if json_mode:
            _emit_json({
                "ok": False,
                "command": command_label,
                "exit_code": 1,
                "error": exc.to_dict(),
            })
        else:
            render_error(exc.to_dict(), console)
        return 1
    except KeyboardInterrupt:
        if json_mode:
            _emit_json({"ok": False, "command": command_label,
                        "exit_code": 130,
                        "error": {"code": "QWAN_INTERRUPTED",
                                  "message": "interrupted"}})
        else:
            render_error({"code": "QWAN_INTERRUPTED", "message": "interrupted"},
                         console)
        return 130


run = main

__all__ = [
    "build_parser",
    "register",
    "main",
    "run",
]
