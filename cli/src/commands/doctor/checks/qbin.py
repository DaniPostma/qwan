"""qbin v2 artifact discovery and integrity checks."""

from __future__ import annotations

import os
from typing import Any

from ..models import CheckContext, CheckResult, Severity
from ..paths import human_bytes, split_path_list, unique_paths
from ..qbin_probe import probe_qbin
from .common import make_result, manual_fix
from .native import model_search_dirs

MAX_QBN_FILES = 64
MAX_DEPTH = 4


def discover_qbin_files(ctx: CheckContext) -> tuple[list[str], list[str]]:
    """Return ``(files, explicit_missing)`` discovered from options/config."""

    explicit_paths: list[str] = []
    files: list[str] = []
    missing: list[str] = []
    seen_real: set[str] = set()

    def add_file(path: str) -> None:
        try:
            real = os.path.realpath(path)
        except OSError:
            real = path
        if real in seen_real:
            return
        seen_real.add(real)
        files.append(os.path.abspath(path))

    def walk(root: str, depth: int = MAX_DEPTH) -> None:
        if len(files) >= MAX_QBN_FILES:
            return
        try:
            with os.scandir(root) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError:
            return
        for entry in entries:
            if len(files) >= MAX_QBN_FILES:
                return
            try:
                if entry.is_file(follow_symlinks=True) and entry.name.lower().endswith(".qbin"):
                    add_file(entry.path)
                elif entry.is_dir(follow_symlinks=False) and depth > 0:
                    if entry.name.startswith(".") or entry.name in {"node_modules", "__pycache__"}:
                        continue
                    walk(entry.path, depth - 1)
            except OSError:
                continue

    # Explicit CLI paths (files or directories).
    for raw in ctx.options.qbin_paths:
        path = os.path.abspath(os.path.expanduser(raw))
        if not os.path.exists(path):
            missing.append(path)
        elif os.path.isfile(path):
            add_file(path)
        else:
            walk(path, MAX_DEPTH + 2)

    # Configured compiled directories.
    configured_dirs: list[str] = []
    compiled = ctx.config.effective.get("paths", {}).get("compiled") if isinstance(ctx.config.effective.get("paths"), dict) else None
    if isinstance(compiled, str) and compiled:
        configured_dirs.append(os.path.expanduser(compiled))
    for key in ("QWAN_COMPILED_DIR",):
        if ctx.env.get(key):
            configured_dirs.extend(split_path_list(ctx.env.get(key)))

    if ctx.repo_root:
        configured_dirs.append(os.path.join(ctx.repo_root, "compiled"))
        configured_dirs.append(os.path.join(ctx.repo_root, "config", "compiled"))
    configured_dirs.append(os.path.join(ctx.cwd, "compiled"))
    configured_dirs.append(os.path.join(ctx.cwd, ".qwan", "compiled"))
    for path, _source in model_search_dirs(ctx):
        configured_dirs.append(path)

    for directory in unique_paths(configured_dirs):
        if os.path.isdir(directory):
            walk(directory, MAX_DEPTH)
        if len(files) >= MAX_QBN_FILES:
            break
    return files, missing


def check_qbin_integrity(ctx: CheckContext) -> CheckResult:
    files, missing = discover_qbin_files(ctx)
    deep = bool(ctx.options.deep_qbin)
    details: list[str] = []
    fixes = []
    probed: list[dict[str, Any]] = []
    invalid_files: list[str] = []
    warning_files: list[str] = []

    for path in missing:
        details.append(f"missing explicit path: {path}")
        fixes.append(
            manual_fix(
                f"fix-qbin-missing-{_slug(path)}",
                "Provide qbin artifact",
                f"The explicit qbin path {path} does not exist.",
                command="qwan compile --help",
            )
        )

    for path in files:
        result = probe_qbin(path, deep=deep)
        probed.append(result.to_dict())
        status = "ok" if result.valid else "INVALID"
        line = (
            f"[{status}] {path} ({human_bytes(result.size)}, "
            f"version={result.version or '?'}, sections={result.section_count}"
            + (f", deep sections={result.sections_checked}" if deep else ", lazy checksums")
            + ")"
        )
        details.append(line)
        if not result.valid:
            invalid_files.append(path)
            details.extend(f"  error: {err}" for err in result.errors[:6])
            fixes.append(
                manual_fix(
                    f"fix-qbin-rebuild-{_slug(path)}",
                    "Rebuild invalid qbin file",
                    f"{os.path.basename(path)} failed structural validation: "
                    f"{result.errors[0] if result.errors else 'unknown error'}. "
                    "Recompile the model with qwan-compile.",
                    command=f"qwan compile --out {path}",
                )
            )
        elif result.warnings:
            warning_files.append(path)
            details.extend(f"  warning: {warn}" for warn in result.warnings[:4])

    data = {
        "discovered": len(files),
        "missing": missing,
        "deep": deep,
        "files": probed,
        "invalid": invalid_files,
        "warnings": warning_files,
        "truncated": len(files) >= MAX_QBN_FILES,
    }

    if not files and not missing:
        return make_result(
            Severity.SKIP,
            "No .qbin files discovered",
            details=[
                "searched ./compiled, ./models, QWAN_MODEL_DIR, config paths.compiled",
                "pass --qbin PATH to validate a specific artifact",
            ],
            data=data,
            fixes=[],
            skipped_reason="no qbin artifacts found",
        )
    if missing and not files:
        return make_result(
            Severity.FAIL,
            f"Explicit qbin path(s) missing: {', '.join(missing)}",
            details=details,
            data=data,
            fixes=fixes,
        )
    if invalid_files:
        return make_result(
            Severity.FAIL,
            f"{len(invalid_files)} of {len(files)} qbin file(s) failed integrity validation",
            details=details,
            data=data,
            fixes=fixes,
        )
    if missing:
        return make_result(
            Severity.FAIL,
            f"{len(missing)} explicit qbin path(s) missing",
            details=details,
            data=data,
            fixes=fixes,
        )
    if warning_files:
        return make_result(
            Severity.WARN,
            f"{len(files)} qbin file(s) valid with warnings",
            details=details,
            data=data,
            fixes=fixes,
        )
    mode = "deep" if deep else "header/directory/footer"
    return make_result(
        Severity.PASS,
        f"{len(files)} qbin file(s) passed {mode} integrity checks",
        details=details,
        data=data,
        fixes=fixes,
    )


def _slug(path: str) -> str:
    cleaned = "".join(ch if ch.isalnum() else "-" for ch in path)
    return cleaned.strip("-")[-64:] or "qbin"
