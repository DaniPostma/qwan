"""Execution engine for a planned QWAN uninstall.

Every filesystem mutation is defensive: missing paths are reported as
``missing``, protected user/model artifacts and unowned files are preserved,
symlinks are unlinked rather than followed, and per-action errors never abort
the rest of the uninstall.
"""

from __future__ import annotations

import errno
import os
import stat
from typing import Callable

from . import shell_snippets
from .models import (
    KIND_DIRECTORY,
    KIND_FILE,
    KIND_SHELL_RC,
    KIND_SYMLINK,
    Action,
    PreservedItem,
    UninstallPlan,
)
from .safety import (
    is_protected_artifact,
    is_protected_dir_name,
    is_protected_file,
    lstat_size,
    norm,
)


def _preserve(
    action: Action,
    path: str,
    reason: str,
    size: int | None = None,
) -> None:
    p = norm(path)
    if any(item.get("path") == p and item.get("reason") == reason for item in action.preserved):
        return
    action.preserved.append(
        {
            "path": p,
            "reason": reason,
            "size_bytes": lstat_size(p) if size is None else size,
        }
    )


def _remove_tree(
    path: str,
    action: Action,
    *,
    force: bool,
    dry_run: bool,
) -> tuple[int, int, list[str]]:
    """Remove using manifest ownership rules. Returns (bytes, entries, errors)."""

    owned = action.owned_paths
    bytes_freed = 0
    entries_removed = 0
    errors: list[str] = []

    def allowed(p: str) -> bool:
        if owned is None:
            return True
        if force and action.details.get("dedicated"):
            return True
        return norm(p) in owned

    def process(current: str) -> None:
        nonlocal bytes_freed, entries_removed
        try:
            st = os.lstat(current)
        except FileNotFoundError:
            return
        except OSError as exc:
            errors.append(f"{current}: {exc}")
            return

        if stat.S_ISLNK(st.st_mode):
            if is_protected_artifact(current):
                _preserve(action, current, "protected user/model artifact (never deleted)", st.st_size)
                return
            if not allowed(current):
                _preserve(action, current, "not listed in install manifest (preserved)", st.st_size)
                return
            if dry_run:
                return
            try:
                os.unlink(current)
                bytes_freed += int(st.st_size)
                entries_removed += 1
            except OSError as exc:
                errors.append(f"{current}: {exc}")
            return

        if stat.S_ISDIR(st.st_mode):
            base = os.path.basename(current)
            if is_protected_dir_name(base):
                _preserve(action, current, "protected user/model directory (never deleted)")
                return
            # A user-created/unknown directory that is not owned as a whole is
            # left untouched unless it is an explicitly owned manifest path or
            # contains owned manifest paths.
            if owned is not None and not allowed(current):
                contains_owned = any(
                    norm(path).startswith(norm(current).rstrip(os.sep) + os.sep)
                    for path in owned
                )
                if not contains_owned:
                    _preserve(action, current, "not listed in install manifest (preserved)")
                    return
            try:
                children = sorted(os.listdir(current))
            except OSError as exc:
                errors.append(f"{current}: {exc}")
                return
            for child in children:
                process(os.path.join(current, child))
            if dry_run:
                return
            try:
                os.rmdir(current)
                bytes_freed += 0
                entries_removed += 1
            except OSError as exc:
                if exc.errno in (errno.ENOTEMPTY, errno.EEXIST):
                    # Preserved children remain; this is expected, not an error.
                    return
                errors.append(f"{current}: {exc}")
            return

        if is_protected_file(current):
            _preserve(action, current, "protected user/model artifact (never deleted)", st.st_size)
            return
        if not allowed(current):
            _preserve(action, current, "not listed in install manifest (preserved)", st.st_size)
            return
        if dry_run:
            return
        try:
            os.unlink(current)
            bytes_freed += int(st.st_size)
            entries_removed += 1
        except OSError as exc:
            errors.append(f"{current}: {exc}")

    process(path)
    return bytes_freed, entries_removed, errors


def _execute_file_action(action: Action, *, force: bool, dry_run: bool) -> None:
    path = action.path
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        action.status = "missing"
        return
    except OSError as exc:
        action.status = "error"
        action.error = f"{type(exc).__name__}: {exc}"
        return

    if is_protected_artifact(path):
        action.status = "preserved"
        _preserve(action, path, "protected user/model artifact (never deleted)", st.st_size)
        return

    if dry_run:
        action.status = "planned"
        action.bytes_freed = 0
        return

    try:
        if stat.S_ISDIR(st.st_mode):
            # A file action that now points at a directory (e.g. a relocated
            # product dir): only remove it through tree rules when dedicated.
            action.status = "preserved"
            _preserve(action, path, "path is a directory, not a file (preserved)")
            return
        os.unlink(path)
        action.status = "removed"
        action.bytes_freed = int(st.st_size)
        action.removed_entries = 1
    except OSError as exc:
        action.status = "error"
        action.error = f"{type(exc).__name__}: {exc}"


def _execute_directory_action(action: Action, *, force: bool, dry_run: bool) -> None:
    path = action.path
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        action.status = "missing"
        return
    except OSError as exc:
        action.status = "error"
        action.error = f"{type(exc).__name__}: {exc}"
        return

    if stat.S_ISLNK(st.st_mode):
        # Never follow a symlink for a directory action.
        if is_protected_artifact(path):
            action.status = "preserved"
            _preserve(action, path, "protected symlink (never deleted)", st.st_size)
            return
        if dry_run:
            action.status = "planned"
            return
        try:
            os.unlink(path)
            action.status = "removed"
            action.bytes_freed = int(st.st_size)
            action.removed_entries = 1
        except OSError as exc:
            action.status = "error"
            action.error = f"{type(exc).__name__}: {exc}"
        return

    if not stat.S_ISDIR(st.st_mode):
        if is_protected_file(path):
            action.status = "preserved"
            _preserve(action, path, "protected user/model artifact (never deleted)", st.st_size)
            return
        if action.owned_paths is not None and not force and norm(path) not in action.owned_paths:
            action.status = "preserved"
            _preserve(action, path, "not listed in install manifest (preserved)", st.st_size)
            return
        if dry_run:
            action.status = "planned"
            return
        try:
            os.unlink(path)
            action.status = "removed"
            action.bytes_freed = int(st.st_size)
            action.removed_entries = 1
        except OSError as exc:
            action.status = "error"
            action.error = f"{type(exc).__name__}: {exc}"
        return

    bytes_freed, entries, errors = _remove_tree(path, action, force=force, dry_run=dry_run)
    action.bytes_freed = bytes_freed
    action.removed_entries = entries
    if dry_run:
        action.status = "planned"
        return
    exists = os.path.lexists(path)
    if errors:
        action.status = "partial" if entries > 0 else "error"
        action.error = "; ".join(errors[:5])
        if len(errors) > 5:
            action.error += f" (+{len(errors) - 5} more)"
        return
    if not exists:
        action.status = "removed"
        return
    if entries > 0:
        action.status = "partial"
    else:
        action.status = "preserved"


def _execute_shell_action(action: Action, *, dry_run: bool) -> None:
    path = action.path
    if not os.path.isfile(path):
        action.status = "missing"
        return
    custom_pairs = action.details.get("custom_markers") or []
    pairs = [tuple(pair) for pair in custom_pairs if len(pair) == 2]
    result = shell_snippets.remove_qwan_blocks_from_file(path, pairs, dry_run=dry_run)
    blocks = result.get("blocks") or []
    unbalanced = result.get("unbalanced") or []
    action.details["blocks"] = blocks
    action.details["block_count"] = len(blocks)
    action.details["unbalanced"] = unbalanced
    action.details["changed"] = bool(result.get("changed"))
    if result.get("missing"):
        action.status = "missing"
        return
    error = result.get("error")
    if dry_run:
        if blocks:
            action.status = "planned_with_warnings" if unbalanced else "planned"
        elif error:
            action.status = "skipped" if not blocks else "error"
            action.error = str(error)
        else:
            action.status = "missing"
        return
    if error and not blocks:
        action.status = "skipped"
        action.error = str(error)
        return
    if blocks and result.get("changed"):
        action.status = "partial" if unbalanced else "removed"
        action.removed_entries = len(blocks)
    elif blocks:
        action.status = "error"
        action.error = str(error) if error else "shell profile was not updated"
    elif unbalanced:
        action.status = "skipped"
        action.error = str(error) if error else "unbalanced QWAN markers left untouched"
    else:
        action.status = "missing"


def execute_plan(
    plan: UninstallPlan,
    *,
    dry_run: bool = False,
    force: bool | None = None,
    progress: Callable[[Action], None] | None = None,
) -> None:
    """Execute (or simulate) every action in *plan*, mutating status fields."""

    use_force = plan.force if force is None else force
    for action in plan.actions:
        try:
            if action.kind == KIND_SHELL_RC:
                _execute_shell_action(action, dry_run=dry_run)
            elif action.kind == KIND_DIRECTORY:
                _execute_directory_action(action, force=use_force, dry_run=dry_run)
            elif action.kind in {KIND_FILE, KIND_SYMLINK}:
                _execute_file_action(action, force=use_force, dry_run=dry_run)
            else:
                action.status = "error"
                action.error = f"unknown action kind: {action.kind}"
        except OSError as exc:
            action.status = "error"
            action.error = f"{type(exc).__name__}: {exc}"
        # Mirror per-action preserved items into the plan-level list so the
        # report has one canonical preserved collection.
        for item in action.preserved:
            plan.preserved.append(
                PreservedItem(
                    path=str(item["path"]),
                    category="protected",
                    reason=str(item["reason"]),
                    size_bytes=int(item.get("size_bytes", 0)),
                    source="safety",
                )
            )
        if progress is not None:
            progress(action)
