"""Report generation, leftover sweeping, and plain-text rendering."""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from typing import Any, TextIO

from . import shell_snippets
from .models import (
    KIND_DIRECTORY,
    Leftover,
    PreservedItem,
    UninstallPlan,
)
from .safety import human_size, is_within, lstat_size, norm, path_size

REPORT_SCHEMA = "qwan.uninstall-report/1"
UNINSTALLER_VERSION = "2.0.0"


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _action_status_reason(action_status: str, action_error: str | None) -> str:
    if action_status == "partial":
        return "remained after uninstall (protected/unowned entries or partial removal)"
    if action_status == "preserved":
        return "preserved (protected/unowned entries)"
    if action_status == "error":
        return f"removal failed: {action_error or 'unknown error'}"
    if action_status == "skipped":
        return f"skipped: {action_error or 'left untouched'}"
    return "present after uninstall"


def _covered_by_planned_removal(
    path: str,
    planned_files: set[str],
    planned_dirs: list[str],
) -> bool:
    p = norm(path)
    if p in planned_files:
        return True
    for directory in planned_dirs:
        if p == directory or is_within(p, directory):
            return True
    return False


def compute_leftovers(
    plan: UninstallPlan,
    *,
    dry_run: bool,
) -> list[Leftover]:
    """Scan recognised locations for QWAN-related paths that remain."""

    actions_by_path = {action.path: action for action in plan.actions}
    planned_files: set[str] = set()
    planned_dirs: list[str] = []
    if dry_run:
        for action in plan.actions:
            if not action.status.startswith("planned"):
                continue
            if action.kind == KIND_DIRECTORY:
                planned_dirs.append(action.path)
            elif action.kind == KIND_SHELL_RC:
                if action.details.get("blocks") and not action.details.get("unbalanced"):
                    planned_files.add(action.path)
            else:
                planned_files.add(action.path)

    leftovers: dict[str, Leftover] = {}
    preserved_by_path = {norm(item.path): item for item in plan.preserved}

    def add_leftover(item: Leftover) -> None:
        p = norm(item.path)
        if not p:
            return
        existing = leftovers.get(p)
        if existing is None:
            leftovers[p] = item
        elif item.size_bytes > existing.size_bytes:
            existing.size_bytes = item.size_bytes

    # 1. Known product locations / manifests.
    for target in plan.scan_targets:
        path = norm(target["path"])
        kind = target["kind"]
        category = target.get("category", "other")
        if not os.path.lexists(path):
            continue
        if dry_run and kind != "shell_rc":
            if _covered_by_planned_removal(path, planned_files, planned_dirs):
                continue
        if kind == "shell_rc":
            try:
                text = shell_snippets.read_text_for_edit(path)
            except OSError:
                continue
            action = actions_by_path.get(path)
            custom_pairs = (
                [tuple(pair) for pair in action.details.get("custom_markers", [])]
                if action
                else ()
            )
            if (
                dry_run
                and action is not None
                and action.status.startswith("planned")
                and action.details.get("blocks")
            ):
                if not action.details.get("unbalanced"):
                    continue
                # Simulate removal so only genuinely unbalanced lines remain.
                _stripped, _removed_blocks, unbalanced = shell_snippets.strip_qwan_blocks(
                    text, custom_pairs
                )
                blocks = []
            else:
                blocks, unbalanced = shell_snippets.find_qwan_blocks(text, custom_pairs)
            if not blocks and not unbalanced:
                continue
            reason_bits: list[str] = []
            if blocks:
                reason_bits.append(f"{len(blocks)} QWAN marker block(s) remain")
            if unbalanced:
                reason_bits.append(f"{len(unbalanced)} unbalanced marker line(s)")
            add_leftover(
                Leftover(
                    path=path,
                    kind="shell_rc",
                    category="shell",
                    size_bytes=0,
                    reason="; ".join(reason_bits),
                )
            )
            continue
        if kind == "manifest":
            add_leftover(
                Leftover(
                    path=path,
                    kind="file",
                    category="manifest",
                    size_bytes=lstat_size(path),
                    reason="install manifest remains" + (" (dry run)" if dry_run else ""),
                )
            )
            continue
        actual_kind = (
            "directory"
            if os.path.isdir(path) and not os.path.islink(path)
            else "file"
        )
        action = actions_by_path.get(path)
        if path == norm(plan.config_dir) and plan.keep_config:
            reason = "config kept by --keep-config (use --purge-config to remove)"
        elif action is not None:
            reason = _action_status_reason(action.status, action.error)
            if dry_run:
                reason = "remains after planned uninstall"
        elif path in preserved_by_path:
            reason = preserved_by_path[path].reason
        else:
            reason = "present after uninstall"
        add_leftover(
            Leftover(
                path=path,
                kind=actual_kind,
                category=category,
                size_bytes=path_size(path) if actual_kind == "directory" else lstat_size(path),
                reason=reason,
            )
        )

    # 2. Preserved items (config, protected artifacts, refused manifest paths).
    for item in plan.preserved:
        p = norm(item.path)
        if not os.path.lexists(p):
            continue
        # Avoid duplicating a preserved entry that is already covered by a
        # leftover directory (for example the kept config directory).
        if any(
            existing_path != p and is_within(p, existing_path)
            for existing_path in leftovers
        ):
            continue
        if p in leftovers:
            continue
        kind = "directory" if os.path.isdir(p) and not os.path.islink(p) else "file"
        size = path_size(p) if kind == "directory" else lstat_size(p)
        add_leftover(
            Leftover(
                path=p,
                kind=kind,
                category=item.category,
                size_bytes=size,
                reason=item.reason,
            )
        )

    # 3. Directories associated with failed/partial actions (e.g. manifest
    # directories not present in scan targets).
    for action in plan.actions:
        if action.status in {"partial", "error", "preserved", "skipped"}:
            p = norm(action.path)
            if p in leftovers or not os.path.lexists(p):
                continue
            if any(existing != p and is_within(p, existing) for existing in leftovers):
                continue
            actual_kind = (
                "directory"
                if os.path.isdir(p) and not os.path.islink(p)
                else "file"
            )
            add_leftover(
                Leftover(
                    path=p,
                    kind=actual_kind,
                    category=action.category,
                    size_bytes=path_size(p) if actual_kind == "directory" else lstat_size(p),
                    reason=_action_status_reason(action.status, action.error),
                )
            )

    return sorted(leftovers.values(), key=lambda item: (item.category, item.path))


def _dedupe_preserved(items: list[PreservedItem]) -> list[PreservedItem]:
    seen: dict[str, PreservedItem] = {}
    for item in items:
        key = norm(item.path)
        existing = seen.get(key)
        if existing is None:
            seen[key] = item
        else:
            if not existing.reason:
                existing.reason = item.reason
            if not existing.source:
                existing.source = item.source
            if item.size_bytes > existing.size_bytes:
                existing.size_bytes = item.size_bytes
    return sorted(seen.values(), key=lambda item: (item.category, item.path))


def build_report(
    plan: UninstallPlan,
    *,
    dry_run: bool,
    force: bool,
    started_at: str | None = None,
    finished_at: str | None = None,
    status: str | None = None,
    declined: bool = False,
) -> dict[str, Any]:
    """Build the JSON-serialisable uninstall report."""

    finished = finished_at or utc_now()
    leftovers = compute_leftovers(plan, dry_run=dry_run)
    preserved = _dedupe_preserved(plan.preserved)

    errors: list[str] = []
    for action in plan.actions:
        if action.status in {"error", "partial"} and action.error:
            errors.append(f"{action.path}: {action.error}")

    if status is None:
        if declined:
            status = "aborted"
        elif dry_run:
            status = "planned"
        elif any(action.status in {"error", "partial"} for action in plan.actions):
            status = "partial"
        else:
            status = "completed"

    actions_removed = [
        action for action in plan.actions if action.status in {"removed", "partial"}
    ]
    files_removed = [
        action for action in actions_removed if action.kind in {"file", "symlink"}
    ]
    dirs_removed = [
        action for action in actions_removed if action.kind == KIND_DIRECTORY
    ]
    shell_edited = [
        action for action in actions_removed if action.kind == KIND_SHELL_RC
    ]
    planned_actions = [
        action
        for action in plan.actions
        if action.status in {"planned", "planned_with_warnings"}
    ]
    bytes_removed = sum(action.bytes_freed for action in plan.actions)
    planned_bytes = (
        sum(action.size_bytes for action in planned_actions)
        if dry_run
        else sum(action.size_bytes for action in plan.actions)
    )

    shell_profiles = []
    for action in plan.actions:
        if action.kind != KIND_SHELL_RC:
            continue
        shell_profiles.append(
            {
                "path": action.path,
                "status": action.status,
                "blocks_removed": action.details.get("block_count", 0),
                "blocks": action.details.get("blocks", []),
                "unbalanced": action.details.get("unbalanced", []),
                "error": action.error,
            }
        )

    report: dict[str, Any] = {
        "schema": REPORT_SCHEMA,
        "tool": {"name": "qwan-uninstaller", "version": UNINSTALLER_VERSION},
        "generated_at": finished,
        "started_at": started_at,
        "finished_at": finished,
        "status": status,
        "dry_run": bool(dry_run),
        "confirmed": bool(not dry_run and not declined),
        "force": bool(force),
        "keep_config": bool(plan.keep_config),
        "purge_config": bool(not plan.keep_config),
        "home": plan.home,
        "cwd": plan.cwd,
        "repo_root": plan.repo_root,
        "prefixes": list(plan.prefixes),
        "config_dir": plan.config_dir,
        "state_dirs": list(plan.state_dirs),
        "cache_dirs": list(plan.cache_dirs),
        "data_dirs": list(plan.data_dirs),
        "manifests_found": plan.manifests_found,
        "manifests": [info.to_dict() for info in plan.manifest_sources],
        "summary": {
            "action_count": len(plan.actions),
            "planned_action_count": len(planned_actions),
            "files_removed": len(files_removed),
            "directories_removed": len(dirs_removed),
            "shell_profiles_edited": len(shell_edited),
            "entries_removed": sum(action.removed_entries for action in plan.actions),
            "planned_bytes": planned_bytes,
            "bytes_removed": bytes_removed,
            "bytes_freed": bytes_removed,
            "preserved_count": len(preserved),
            "leftover_count": len(leftovers),
            "leftover_bytes": sum(item.size_bytes for item in leftovers),
            "warning_count": len(plan.warnings),
            "error_count": len(errors),
        },
        "actions": [action.to_dict() for action in plan.actions],
        "preserved": [item.to_dict() for item in preserved],
        "leftovers": [item.to_dict() for item in leftovers],
        "warnings": list(plan.warnings),
        "errors": errors,
        "notes": list(plan.notes),
        "shell": {"profiles": shell_profiles},
    }
    return report


def report_to_json(report: dict[str, Any]) -> str:
    return json.dumps(report, indent=2, sort_keys=False) + "\n"


def write_report_json(report: dict[str, Any], path: str) -> None:
    """Atomically write the JSON report (creating parent directories)."""

    target = norm(path)
    directory = os.path.dirname(target) or "."
    os.makedirs(directory, exist_ok=True)
    fd, temp_path = tempfile.mkstemp(prefix=".qwan-report-", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(report_to_json(report))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, target)
    except BaseException:
        try:
            os.unlink(temp_path)
        except OSError:
            pass
        raise


def _status_label(action_status: str) -> str:
    return {
        "planned": "would remove",
        "planned_with_warnings": "would edit (warnings)",
        "removed": "removed",
        "partial": "partially removed",
        "preserved": "preserved",
        "skipped": "skipped",
        "missing": "already absent",
        "error": "error",
    }.get(action_status, action_status)


def render_plan(
    plan: UninstallPlan,
    *,
    dry_run: bool,
    out: TextIO,
) -> None:
    """Print a human-readable plan with sizes before confirmation."""

    header = "QWAN uninstall plan" + (" (dry run)" if dry_run else "")
    out.write(f"{header}\n")
    out.write("=" * len(header) + "\n")
    out.write(
        f"Config: {'keep' if plan.keep_config else 'purge'}"
        f"  ({plan.config_dir})\n"
    )
    out.write(f"Mode: {'forced' if plan.force else 'standard'}\n")
    if plan.manifests_found:
        for info in plan.manifest_sources:
            detail = f"version {info.version or 'unknown'}"
            if info.installed_at:
                detail += f", installed {info.installed_at}"
            out.write(f"Manifest: {info.path} ({detail}, prefix {info.prefix})\n")
    else:
        out.write("Manifest: none found (using known install locations)\n")
    out.write(f"Prefixes scanned: {', '.join(plan.prefixes)}\n")
    out.write(
        f"Total planned: {len(plan.actions)} item(s), {human_size(plan.planned_bytes)}\n\n"
    )

    if plan.actions:
        out.write("Planned removals / edits:\n")
        for action in plan.actions:
            if action.kind == KIND_SHELL_RC:
                blocks = action.details.get("blocks", [])
                out.write(
                    f"  [{'shell':<10}] edit {action.path} "
                    f"({len(blocks)} marker block(s))\n"
                )
            else:
                suffix = ""
                if action.kind == KIND_DIRECTORY:
                    suffix = " (directory tree)"
                out.write(
                    f"  [{action.category:<10}] {_status_label(action.status)} "
                    f"{action.path}  {human_size(action.size_bytes)}{suffix}\n"
                )
    else:
        out.write("Nothing to remove was found in QWAN locations.\n")

    if plan.preserved:
        out.write(f"\nPreserved ({len(plan.preserved)}):\n")
        for item in plan.preserved:
            out.write(
                f"  [{item.category:<10}] {item.path}  {human_size(item.size_bytes)}"
                f"  ({item.reason})\n"
            )

    if plan.warnings:
        out.write(f"\nWarnings ({len(plan.warnings)}):\n")
        for warning in plan.warnings:
            out.write(f"  ! {warning}\n")
    for note in plan.notes:
        out.write(f"  - {note}\n")


def render_result(report: dict[str, Any], out: TextIO) -> None:
    status = report["status"]
    summary = report["summary"]
    out.write("\nQWAN uninstall " + ("result" if not report["dry_run"] else "dry run") + "\n")
    out.write("=" * 28 + "\n")
    out.write(f"Status: {status}\n")
    if report["dry_run"]:
        out.write(
            f"Would remove: {summary['planned_action_count']} item(s), "
            f"{human_size(summary['planned_bytes'])}\n"
        )
    else:
        out.write(
            f"Removed: {summary['files_removed']} file(s), "
            f"{summary['directories_removed']} directory(ies), "
            f"{summary['shell_profiles_edited']} shell profile edit(s); "
            f"{human_size(summary['bytes_removed'])} freed\n"
        )
    out.write(
        f"Preserved: {summary['preserved_count']} item(s); "
        f"leftovers: {summary['leftover_count']} ({human_size(summary['leftover_bytes'])}); "
        f"warnings: {summary['warning_count']}; errors: {summary['error_count']}\n"
    )

    if report.get("leftovers"):
        out.write("\nLeftover report:\n")
        for item in report["leftovers"]:
            out.write(
                f"  [{item['category']:<10}] {item['path']}  "
                f"{human_size(item['size_bytes'])}  ({item['reason']})\n"
            )
    else:
        out.write("\nLeftover report: none found in QWAN locations.\n")

    if report["warnings"]:
        out.write("\nWarnings:\n")
        for warning in report["warnings"]:
            out.write(f"  ! {warning}\n")
    if report["errors"]:
        out.write("\nErrors:\n")
        for error in report["errors"]:
            out.write(f"  x {error}\n")
    if report["preserved"]:
        out.write("\nPreserved items:\n")
        for item in report["preserved"]:
            out.write(
                f"  [{item['category']:<10}] {item['path']}  "
                f"{human_size(item['size_bytes'])}  ({item['reason']})\n"
            )
    for note in report.get("notes", []):
        out.write(f"\nNote: {note}\n")
