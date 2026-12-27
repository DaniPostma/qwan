"""Adapters that expose the full-stack studio lifecycle checks to the shared
``commands.doctor`` engine.

Both ``qwan doctor`` and ``qwan-studio doctor`` execute through the same
:class:`commands.doctor.registry.DoctorEngine`.  The studio lifecycle package
keeps the raw check implementations in :mod:`studio.lifecycle.doctor`; this
module converts their context/result shapes so they participate in the one
registry without duplicating check logic.
"""

from __future__ import annotations

from typing import Any, Callable

from ..models import CheckContext, CheckResult, Severity
from ..registry import CheckRegistry
from .common import make_result, manual_fix

_GROUP_CATEGORY = {
    "config": "configuration",
    "installer": "installer",
    "runtime": "runtime",
    "studio": "studio",
    "completions": "completions",
    "path": "path",
    "models": "models",
    "indexes": "indexes",
}

_STATUS_SEVERITY = {
    "ok": Severity.PASS,
    "pass": Severity.PASS,
    "warn": Severity.WARN,
    "fail": Severity.FAIL,
    "error": Severity.FAIL,
    "skip": Severity.SKIP,
}


def _convert_result(lifecycle_result: Any, *, check_id: str, title: str, category: str) -> CheckResult:
    status = getattr(getattr(lifecycle_result, "status", None), "value", None)
    if status is None:
        status = str(getattr(lifecycle_result, "status", "fail")).lower()
    severity = _STATUS_SEVERITY.get(str(status).lower(), Severity.FAIL)
    hints = [str(item) for item in (getattr(lifecycle_result, "hints", []) or [])]
    fixes = []
    for index, hint in enumerate(hints):
        command = hint[4:].strip() if hint.lower().startswith("run ") else None
        fixes.append(
            manual_fix(
                f"lifecycle.{check_id}.{index}",
                f"Remediation for {title or check_id}",
                hint,
                command=command,
            )
        )
    data = dict(getattr(lifecycle_result, "data", {}) or {})
    data.update(
        {
            "lifecycle_id": str(getattr(lifecycle_result, "id", check_id) or check_id),
            "group": str(getattr(lifecycle_result, "group", "") or ""),
            "fixable": bool(getattr(lifecycle_result, "fixable", False)),
            "hints": hints,
            "source": "studio.lifecycle",
        }
    )
    summary = str(getattr(lifecycle_result, "summary", "") or "")
    skipped_reason = summary if severity is Severity.SKIP else None
    return make_result(
        severity,
        summary,
        details=[str(item) for item in (getattr(lifecycle_result, "details", []) or [])],
        data=data,
        fixes=fixes,
        skipped_reason=skipped_reason,
    )


def _make_adapter(
    check_id: str,
    group: str,
    title: str,
    fn: Callable[..., Any],
) -> Callable[[CheckContext], CheckResult]:
    category = _GROUP_CATEGORY.get(group, group or "general")

    def adapter(ctx: CheckContext) -> CheckResult:
        # Import lazily so the shared doctor registry can load without
        # importing the lifecycle package twice during bootstrap.
        from studio.lifecycle.doctor import DoctorContext

        lifecycle_ctx = DoctorContext(
            env=dict(ctx.env),
            workspace=ctx.cwd,
            verbose=bool(getattr(ctx.options, "verbose", False)),
        )
        raw = fn(lifecycle_ctx)
        if isinstance(raw, (list, tuple)) and raw:
            raw = raw[0]
        if hasattr(raw, "status") and hasattr(raw, "summary"):
            result = _convert_result(raw, check_id=check_id, title=title, category=category)
            result.check_id = check_id
            result.title = title
            result.category = category
            return result
        return make_result(
            Severity.FAIL,
            "studio lifecycle check returned an invalid result",
            details=[f"type={type(raw).__name__}"],
        )

    return adapter


def register_studio_checks(registry: CheckRegistry) -> CheckRegistry:
    """Register full-stack studio checks that are not already registered.

    The core registry owns the richer implementations of shared ids such as
    ``config.files`` and ``path.environment``; duplicate lifecycle ids are
    skipped so there is exactly one check per id in the shared engine.
    """

    try:
        from studio.lifecycle.doctor import iter_check_entries
    except Exception:
        return registry
    try:
        entries = iter_check_entries()
    except Exception:
        return registry
    for check_id, group, title, order, fn in entries:
        if registry.get(check_id) is not None:
            continue
        category = _GROUP_CATEGORY.get(group, group or "general")
        adapter = _make_adapter(check_id, group, title, fn)
        doc = (getattr(fn, "__doc__", "") or "").strip().splitlines()
        description = doc[0] if doc else f"Full-stack studio lifecycle check: {title}"
        registry.register(
            check_id,
            adapter,
            title=title,
            category=category,
            description=description,
            order=200.0 + float(order),
            tags=("studio", "lifecycle", group),
            default_severity=Severity.FAIL,
        )
    return registry


__all__ = ["register_studio_checks"]
