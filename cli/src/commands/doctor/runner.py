"""High-level orchestration helpers for doctor runs and report export."""

from __future__ import annotations

import os
from typing import Any, Callable, Optional, Sequence

from .fixer import apply_fixes
from .models import (
    CheckContext,
    CheckResult,
    CheckSpec,
    DoctorOptions,
    DoctorReport,
    Severity,
    base_context,
)
from .registry import CheckRegistry, DoctorEngine, get_registry

FORMAT_EXTENSIONS = {
    ".json": "json",
    ".md": "markdown",
    ".markdown": "markdown",
    ".txt": "text",
    ".text": "text",
    ".log": "text",
}


def run_doctor(
    *,
    options: Optional[DoctorOptions] = None,
    include: Optional[Sequence[str]] = None,
    exclude: Optional[Sequence[str]] = None,
    categories: Optional[Sequence[str]] = None,
    tags: Optional[Sequence[str]] = None,
    fix: bool = False,
    apply: bool = False,
    context: Optional[CheckContext] = None,
    registry: Optional[CheckRegistry] = None,
    progress: Optional[Callable[[int, int, CheckSpec, Optional[CheckResult]], None]] = None,
) -> DoctorReport:
    """Run checks, optionally plan/apply fixes, and return the report."""

    reg = registry or get_registry()
    opts = options or DoctorOptions()
    ctx = context or base_context(options=opts)
    ctx.options = opts
    engine = DoctorEngine(registry=reg, context=ctx, progress=progress)
    report = engine.run(
        include=include,
        exclude=exclude,
        categories=categories,
        tags=tags,
        options=opts,
        context=ctx,
        registry=reg,
        progress=progress,
    )
    if fix or apply:
        fix_results = apply_fixes(report.fixes_suggested, apply=bool(apply))
        report.fix_results = fix_results
        report.metadata["fix_mode"] = "apply" if apply else "dry-run"
    else:
        report.metadata["fix_mode"] = "none"
    return report


def export_report(report: DoctorReport, path: str, fmt: Optional[str] = None) -> str:
    """Write *report* to *path* in ``text``, ``json``, or ``markdown`` format."""

    target = os.path.abspath(os.path.expanduser(path))
    chosen = (fmt or "").lower()
    if not chosen or chosen == "auto":
        ext = os.path.splitext(target)[1].lower()
        chosen = FORMAT_EXTENSIONS.get(ext, "text")
    if chosen == "md":
        chosen = "markdown"
    if chosen not in {"text", "json", "markdown"}:
        raise ValueError(f"Unsupported export format: {chosen!r}")
    if chosen == "json":
        payload = report.to_json() + "\n"
    elif chosen == "markdown":
        payload = report.to_markdown()
        if not payload.endswith("\n"):
            payload += "\n"
    else:
        payload = report.to_text()
        if not payload.endswith("\n"):
            payload += "\n"
    parent = os.path.dirname(target)
    if parent and not os.path.isdir(parent):
        os.makedirs(parent, exist_ok=True)
    with open(target, "w", encoding="utf-8") as handle:
        handle.write(payload)
    return target


__all__ = ["run_doctor", "export_report", "Severity", "get_registry", "DoctorEngine"]
