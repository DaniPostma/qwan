"""Helpers shared by built-in doctor checks."""

from __future__ import annotations

from typing import Any, Iterable, Optional, Sequence

from ..models import CheckResult, FixSafety, FixSuggestion, Severity


def make_result(
    severity: Severity | str,
    summary: str,
    *,
    details: Optional[Sequence[str]] = None,
    data: Optional[dict[str, Any]] = None,
    fixes: Optional[Sequence[FixSuggestion]] = None,
    skipped_reason: Optional[str] = None,
) -> CheckResult:
    return CheckResult(
        check_id="",
        title="",
        category="",
        severity=Severity.coerce(severity),
        summary=summary,
        details=list(details or []),
        data=dict(data or {}),
        fixes=list(fixes or []),
        skipped_reason=skipped_reason,
    )


def skip_result(summary: str, reason: str, **kwargs: Any) -> CheckResult:
    result = make_result(Severity.SKIP, summary, skipped_reason=reason, **kwargs)
    return result


def safe_fix(
    fix_id: str,
    title: str,
    description: str,
    operation: dict[str, Any],
    command: Optional[str] = None,
) -> FixSuggestion:
    return FixSuggestion(
        id=fix_id,
        title=title,
        description=description,
        safety=FixSafety.SAFE,
        operation=operation,
        command=command,
    )


def manual_fix(
    fix_id: str,
    title: str,
    description: str,
    command: Optional[str] = None,
) -> FixSuggestion:
    return FixSuggestion(
        id=fix_id,
        title=title,
        description=description,
        safety=FixSafety.MANUAL,
        operation={},
        command=command,
    )


def worst_severity(severities: Iterable[Severity | str]) -> Severity:
    return Severity.most_severe(severities)


def normalize_severity(severity: Severity | str) -> Severity:
    return Severity.coerce(severity)


def format_mode(mode: Optional[int]) -> str:
    if mode is None:
        return "unknown"
    return f"0o{mode & 0o7777:04o}"


def first_lines(items: Sequence[str], limit: int = 5) -> list[str]:
    if len(items) <= limit:
        return list(items)
    return list(items[:limit]) + [f"... and {len(items) - limit} more"]
