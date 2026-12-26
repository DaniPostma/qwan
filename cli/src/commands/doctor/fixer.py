"""Safe remediation planner/executor for doctor fix suggestions.

Safety model:
  * ``apply=False`` (the default) is always a dry run: safe fixes are reported
    as ``planned`` and nothing touches the filesystem.
  * ``apply=True`` executes only ``safety == "safe"`` operations.  Manual
    suggestions are reported as ``skipped``.
  * Supported operations are intentionally narrow: ``mkdir``, ``chmod``, and
    ``write_file`` (never overwrites an existing file).
"""

from __future__ import annotations

import os
from typing import Any, Iterable, Optional, Sequence

from .models import FixResult, FixSafety, FixStatus, FixSuggestion


SAFE_OPERATIONS = {"mkdir", "chmod", "write_file"}


def apply_fixes(
    suggestions: Sequence[FixSuggestion],
    *,
    apply: bool = False,
    base_dirs: Optional[Iterable[str]] = None,
) -> list[FixResult]:
    """Plan or apply *suggestions*; never raises for per-fix failures."""

    results: list[FixResult] = []
    seen: set[str] = set()
    allowed_roots = None
    if base_dirs is not None:
        allowed_roots = [os.path.abspath(os.path.expanduser(d)) for d in base_dirs if d]

    for fix in suggestions:
        if fix.id in seen:
            continue
        seen.add(fix.id)
        results.append(_handle_fix(fix, apply=apply, allowed_roots=allowed_roots))
    return results


def _handle_fix(
    fix: FixSuggestion,
    *,
    apply: bool,
    allowed_roots: Optional[Sequence[str]],
) -> FixResult:
    paths = _operation_paths(fix)
    if fix.safety is not FixSafety.SAFE or not fix.auto_applicable:
        return FixResult(
            fix_id=fix.id,
            title=fix.title,
            safety=fix.safety,
            status=FixStatus.SKIPPED,
            message="manual fix: follow the suggestion/command manually",
            paths=paths,
        )
    op = fix.operation or {}
    op_type = str(op.get("type", ""))
    if op_type not in SAFE_OPERATIONS:
        return FixResult(
            fix_id=fix.id,
            title=fix.title,
            safety=fix.safety,
            status=FixStatus.FAILED,
            message=f"unsupported fix operation: {op_type!r}",
            paths=paths,
        )
    if not apply:
        return FixResult(
            fix_id=fix.id,
            title=fix.title,
            safety=fix.safety,
            status=FixStatus.PLANNED,
            message=f"dry-run: would {_describe(op)}",
            paths=paths,
        )
    try:
        message = _execute(op, allowed_roots)
    except Exception as exc:  # noqa: BLE001 - failure is reported per fix
        return FixResult(
            fix_id=fix.id,
            title=fix.title,
            safety=fix.safety,
            status=FixStatus.FAILED,
            message=f"{type(exc).__name__}: {exc}",
            paths=paths,
        )
    return FixResult(
        fix_id=fix.id,
        title=fix.title,
        safety=fix.safety,
        status=FixStatus.APPLIED,
        message=message,
        paths=paths,
    )


def _operation_paths(fix: FixSuggestion) -> list[str]:
    op = fix.operation or {}
    raw = op.get("path")
    if isinstance(raw, str) and raw:
        return [os.path.abspath(os.path.expanduser(raw))]
    return []


def _check_allowed(path: str, allowed_roots: Optional[Sequence[str]]) -> None:
    if not allowed_roots:
        return
    target = os.path.abspath(path)
    for root in allowed_roots:
        try:
            if os.path.commonpath([target, root]) == root:
                return
        except (ValueError, OSError):
            continue
    raise PermissionError(f"path outside allowed fix roots: {target}")


def _execute(op: dict[str, Any], allowed_roots: Optional[Sequence[str]]) -> str:
    op_type = str(op.get("type", ""))
    path_raw = op.get("path")
    if not isinstance(path_raw, str) or not path_raw.strip():
        raise ValueError("fix operation missing 'path'")
    path = os.path.abspath(os.path.expanduser(path_raw))
    _check_allowed(path, allowed_roots)

    if op_type == "mkdir":
        existed = os.path.isdir(path)
        os.makedirs(path, exist_ok=True)
        return f"directory already existed: {path}" if existed else f"created directory: {path}"

    if op_type == "chmod":
        mode = op.get("mode")
        if not isinstance(mode, int):
            raise ValueError("chmod fix requires integer 'mode'")
        if not os.path.exists(path):
            raise FileNotFoundError(f"chmod target does not exist: {path}")
        # Never add group/other-writable bits through an automated fix.
        if mode & 0o022:
            mode &= ~0o022
        os.chmod(path, mode & 0o7777)
        return f"set mode 0o{mode & 0o7777:04o} on {path}"

    if op_type == "write_file":
        if os.path.exists(path):
            if op.get("overwrite"):
                raise FileExistsError(
                    f"refusing to overwrite existing file via automated fix: {path}"
                )
            return f"file already exists; left untouched: {path}"
        content = op.get("content", "")
        if not isinstance(content, str):
            raise ValueError("write_file content must be a string")
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(path, "x", encoding="utf-8") as handle:
            handle.write(content)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        return f"created file: {path}"

    raise ValueError(f"unsupported fix operation: {op_type!r}")


def _describe(op: dict[str, Any]) -> str:
    op_type = op.get("type")
    path = op.get("path", "?")
    if op_type == "chmod":
        mode = op.get("mode")
        mode_text = f"0o{mode:04o}" if isinstance(mode, int) else "?"
        return f"chmod {mode_text} {path}"
    if op_type == "mkdir":
        return f"mkdir -p {path}"
    if op_type == "write_file":
        return f"create {path} (if absent)"
    return f"{op_type} {path}"


def format_fix_line(result: FixResult) -> str:
    status = result.status.value
    safety = result.safety.value
    return f"[{status}/{safety}] {result.fix_id}: {result.title} - {result.message}"
