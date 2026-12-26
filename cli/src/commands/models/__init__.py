"""QWAN model registry commands.

Public API
----------
``main(argv)`` / ``run(argv)``
    Complete argparse-driven entry point for ``qwan ls``, ``qwan info``,
    ``qwan rm`` plus import/export/tag/trash/index/browse.
``ModelRegistry``
    Filesystem registry with index.json, metadata sidecars, tags and trash.
``ls`` / ``info`` / ``rm``
    Programmatic helpers returning records / detail dicts / results.
``run_browser``
    Launch the interactive Textual model browser.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable, Optional

from .cli import build_parser, main, register, run
from .operations import (
    ExportResult,
    ImportResult,
    OperationCancelled,
    RemoveResult,
    RestoreResult,
    export_model,
    import_model,
    list_trash,
    purge_trash,
    remove_model,
    restore_model,
)
from .output import (
    PlainConsole,
    make_console,
    parse_columns,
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
from .qbin_meta import inspect_qbin
from .registry import ModelRegistry
from .tui import ModelsBrowserApp, create_browser_app, run_browser
from .types import (
    CommandResult,
    ModelExistsError,
    ModelNotFoundError,
    ModelRecord,
    ModelValidationError,
    QBIN_MAGIC,
    QbinInfo,
    RegistryError,
    TrashError,
    default_models_root,
    human_size,
    sanitize_id,
)


def _coerce_registry(
    registry: Optional[ModelRegistry] = None,
    root: Optional[str | Path] = None,
) -> ModelRegistry:
    if registry is not None:
        return registry
    return ModelRegistry(root)


def ls(
    *,
    registry: Optional[ModelRegistry] = None,
    root: Optional[str | Path] = None,
    query: Optional[str] = None,
    tags: Optional[Iterable[str]] = None,
    exclude_tags: Optional[Iterable[str]] = None,
    sort: str = "name",
    reverse: bool = False,
    valid_only: bool = False,
    kind: Optional[str] = None,
    compute_hashes: bool = False,
) -> list[ModelRecord]:
    """List models using the same filters as ``qwan ls``."""

    reg = _coerce_registry(registry, root)
    records = reg.scan(compute_hashes=compute_hashes)
    return reg.filter_records(
        query=query,
        tags=tags,
        exclude_tags=exclude_tags,
        valid_only=valid_only,
        kind=kind,
        sort=sort,
        reverse=reverse,
        records=records,
    )


def info(
    ref: str,
    *,
    registry: Optional[ModelRegistry] = None,
    root: Optional[str | Path] = None,
) -> dict[str, Any]:
    """Return the full detail dictionary for one model."""

    reg = _coerce_registry(registry, root)
    return reg.find(ref).to_detail()


def rm(
    ref: str,
    *,
    registry: Optional[ModelRegistry] = None,
    root: Optional[str | Path] = None,
    yes: bool = False,
    permanent: bool = False,
    dry_run: bool = False,
) -> RemoveResult:
    """Safely remove a model (soft delete to trash by default)."""

    reg = _coerce_registry(registry, root)
    return remove_model(
        ref,
        registry=reg,
        assume_yes=yes,
        permanent=permanent,
        dry_run=dry_run,
    )


def tag_add(
    ref: str,
    tags: Iterable[str],
    *,
    registry: Optional[ModelRegistry] = None,
    root: Optional[str | Path] = None,
) -> ModelRecord:
    reg = _coerce_registry(registry, root)
    return reg.add_tags(ref, tags)


def tag_remove(
    ref: str,
    tags: Iterable[str],
    *,
    registry: Optional[ModelRegistry] = None,
    root: Optional[str | Path] = None,
) -> ModelRecord:
    reg = _coerce_registry(registry, root)
    return reg.remove_tags(ref, tags)


def browse(root: Optional[str | Path] = None) -> Any:
    """Launch the Textual model browser."""

    return run_browser(root)


__all__ = [
    # package metadata / entry points
    "main",
    "run",
    "register",
    "build_parser",
    # registry
    "ModelRegistry",
    "ModelRecord",
    "QbinInfo",
    "inspect_qbin",
    "default_models_root",
    # command helpers
    "ls",
    "info",
    "rm",
    "tag_add",
    "tag_remove",
    "import_model",
    "export_model",
    "remove_model",
    "list_trash",
    "restore_model",
    "purge_trash",
    "browse",
    "run_browser",
    "create_browser_app",
    "ModelsBrowserApp",
    # results / errors / types
    "CommandResult",
    "ImportResult",
    "ExportResult",
    "RemoveResult",
    "RestoreResult",
    "RegistryError",
    "ModelNotFoundError",
    "ModelExistsError",
    "ModelValidationError",
    "TrashError",
    "OperationCancelled",
    # output helpers
    "PlainConsole",
    "make_console",
    "parse_columns",
    "render_ls",
    "render_info",
    "render_import_result",
    "render_export_result",
    "render_remove_result",
    "render_restore_result",
    "render_tag_result",
    "render_trash_list",
    "render_index_info",
    "human_size",
    "sanitize_id",
    "QBIN_MAGIC",
]
