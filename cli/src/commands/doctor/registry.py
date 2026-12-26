"""Check registry and execution framework for ``qwan doctor``.

The registry owns check metadata, deterministic ordering, filtering, and
severity precedence.  Checks are plain callables decorated with
:func:`register_check`; they receive a :class:`CheckContext` and return a
:class:`CheckResult`, a list of results, or a lightweight tuple.
"""

from __future__ import annotations

import time
from typing import Any, Callable, Iterable, Optional, Sequence

from .models import (
    CheckContext,
    CheckResult,
    CheckSpec,
    DoctorOptions,
    FixSuggestion,
    Severity,
    base_context,
    hostname_safe,
    now_iso,
    DoctorReport,
)


CheckCallable = Callable[[CheckContext], Any]


class RegistryError(RuntimeError):
    """Raised for malformed registry operations (duplicate/missing checks)."""


class CheckRegistry:
    """Ordered, validated registry of doctor checks."""

    def __init__(self, name: str = "default") -> None:
        self.name = name
        self._checks: dict[str, CheckSpec] = {}
        self._categories: dict[str, str] = {}

    def register(
        self,
        check_id: str,
        fn: CheckCallable,
        *,
        title: Optional[str] = None,
        category: str = "general",
        description: str = "",
        order: float = 100.0,
        tags: Sequence[str] = (),
        default_severity: Severity | str = Severity.FAIL,
        replace: bool = False,
    ) -> CheckSpec:
        if check_id in self._checks and not replace:
            raise RegistryError(f"Check already registered: {check_id!r}")
        spec = CheckSpec(
            id=check_id,
            title=title or _humanize(check_id),
            category=category,
            description=description or (fn.__doc__ or "").strip().split("\n")[0],
            fn=fn,
            order=order,
            tags=tuple(tags),
            default_severity=Severity.coerce(default_severity),
        )
        self._checks[check_id] = spec
        return spec

    def decorator(
        self,
        check_id: str,
        *,
        title: Optional[str] = None,
        category: str = "general",
        description: str = "",
        order: float = 100.0,
        tags: Sequence[str] = (),
        default_severity: Severity | str = Severity.FAIL,
    ) -> Callable[[CheckCallable], CheckCallable]:
        def wrap(fn: CheckCallable) -> CheckCallable:
            self.register(
                check_id,
                fn,
                title=title,
                category=category,
                description=description,
                order=order,
                tags=tags,
                default_severity=default_severity,
            )
            return fn

        return wrap

    def unregister(self, check_id: str) -> bool:
        return self._checks.pop(check_id, None) is not None

    def get(self, check_id: str) -> Optional[CheckSpec]:
        return self._checks.get(check_id)

    def specs(self) -> list[CheckSpec]:
        return sorted(self._checks.values(), key=lambda s: (s.order, s.id))

    def ids(self) -> list[str]:
        return [spec.id for spec in self.specs()]

    def categories(self) -> list[str]:
        seen: list[str] = []
        for spec in self.specs():
            if spec.category not in seen:
                seen.append(spec.category)
        return seen

    def filter(
        self,
        include: Optional[Sequence[str]] = None,
        exclude: Optional[Sequence[str]] = None,
        categories: Optional[Sequence[str]] = None,
        tags: Optional[Sequence[str]] = None,
    ) -> tuple[list[CheckSpec], list[str]]:
        """Return matching specs plus warnings for unknown selectors."""

        warnings: list[str] = []
        known_ids = set(self._checks)
        known_cats = set(self.categories())
        known_tags = {tag for spec in self._checks.values() for tag in spec.tags}

        include_set: Optional[set[str]] = None
        if include:
            include_set = set()
            for item in include:
                if item not in known_ids:
                    warnings.append(f"Unknown check id: {item}")
                include_set.add(item)
        exclude_set = set(exclude or ())
        for item in exclude_set:
            if item not in known_ids:
                warnings.append(f"Unknown excluded check id: {item}")
        category_set: Optional[set[str]] = None
        if categories:
            category_set = set()
            for item in categories:
                if item not in known_cats:
                    warnings.append(f"Unknown check category: {item}")
                category_set.add(item)
        tag_set: Optional[set[str]] = None
        if tags:
            tag_set = set()
            for item in tags:
                if item not in known_tags:
                    warnings.append(f"Unknown check tag: {item}")
                tag_set.add(item)

        selected: list[CheckSpec] = []
        for spec in self.specs():
            if include_set is not None and spec.id not in include_set:
                # Allow selecting by prefix category-style wildcard? No: exact ids only.
                continue
            if spec.id in exclude_set:
                continue
            if category_set is not None and spec.category not in category_set:
                continue
            if tag_set is not None and not (set(spec.tags) & tag_set):
                continue
            selected.append(spec)
        return selected, warnings

    def summary(self) -> dict[str, Any]:
        specs = self.specs()
        by_category: dict[str, int] = {}
        for spec in specs:
            by_category[spec.category] = by_category.get(spec.category, 0) + 1
        return {
            "name": self.name,
            "count": len(specs),
            "categories": by_category,
            "checks": [spec.to_dict() for spec in specs],
        }


_REGISTRY_SINGLETON: Optional[CheckRegistry] = None


def get_registry(create: bool = True) -> CheckRegistry:
    """Return the process-wide default registry (built-ins loaded lazily)."""

    global _REGISTRY_SINGLETON
    if _REGISTRY_SINGLETON is None and create:
        registry = CheckRegistry("builtin")
        from . import checks as _checks

        _checks.register_builtin_checks(registry)
        _REGISTRY_SINGLETON = registry
    assert _REGISTRY_SINGLETON is not None
    return _REGISTRY_SINGLETON


def reset_registry() -> None:
    """Drop the singleton registry (useful for tests/embedding)."""

    global _REGISTRY_SINGLETON
    _REGISTRY_SINGLETON = None


def register_check(
    check_id: str,
    *,
    title: Optional[str] = None,
    category: str = "general",
    description: str = "",
    order: float = 100.0,
    tags: Sequence[str] = (),
    default_severity: Severity | str = Severity.FAIL,
    registry: Optional[CheckRegistry] = None,
) -> Callable[[CheckCallable], CheckCallable]:
    """Decorator that registers a check on the default (or given) registry."""

    target = registry or get_registry()
    return target.decorator(
        check_id,
        title=title,
        category=category,
        description=description,
        order=order,
        tags=tags,
        default_severity=default_severity,
    )


def _humanize(check_id: str) -> str:
    tail = check_id.replace(".", " ").replace("_", " ").replace("-", " ")
    return tail[:1].upper() + tail[1:]


def normalize_result(spec: CheckSpec, raw: Any, duration_ms: float) -> CheckResult:
    """Convert a check return value into a fully-populated CheckResult."""

    if isinstance(raw, CheckResult):
        result = raw
        if not result.check_id:
            result.check_id = spec.id
        if not result.title:
            result.title = spec.title
        if not result.category:
            result.category = spec.category
        result.duration_ms = duration_ms
        return result

    if isinstance(raw, (list, tuple)):
        items = list(raw)
        if items and all(isinstance(item, CheckResult) for item in items):
            return aggregate_results(spec, items, duration_ms)
        if len(items) == 2 and isinstance(items[0], (str, Severity)):
            severity = Severity.coerce(items[0])
            summary = str(items[1])
            details = [str(x) for x in items[2]] if len(items) > 2 else []
            return CheckResult(
                check_id=spec.id,
                title=spec.title,
                category=spec.category,
                severity=severity,
                summary=summary,
                details=details,
                duration_ms=duration_ms,
            )

    if isinstance(raw, tuple) and len(raw) >= 2 and isinstance(raw[0], (str, Severity)):
        severity = Severity.coerce(raw[0])
        summary = str(raw[1])
        details = [str(x) for x in raw[2]] if len(raw) > 2 else []
        return CheckResult(
            check_id=spec.id,
            title=spec.title,
            category=spec.category,
            severity=severity,
            summary=summary,
            details=details,
            duration_ms=duration_ms,
        )

    if raw is None:
        return CheckResult(
            check_id=spec.id,
            title=spec.title,
            category=spec.category,
            severity=Severity.PASS,
            summary="Check completed with no findings.",
            duration_ms=duration_ms,
        )

    if isinstance(raw, str):
        return CheckResult(
            check_id=spec.id,
            title=spec.title,
            category=spec.category,
            severity=spec.default_severity,
            summary=raw,
            duration_ms=duration_ms,
        )

    if isinstance(raw, dict):
        severity = Severity.coerce(raw.get("severity", spec.default_severity))
        return CheckResult(
            check_id=spec.id,
            title=spec.title,
            category=spec.category,
            severity=severity,
            summary=str(raw.get("summary", "")),
            details=[str(x) for x in raw.get("details", []) or []],
            data=dict(raw.get("data", {}) or {}),
            fixes=list(raw.get("fixes", []) or []),
            skipped_reason=raw.get("skipped_reason"),
            duration_ms=duration_ms,
        )

    raise TypeError(
        f"Check {spec.id!r} returned unsupported value of type {type(raw).__name__}"
    )


def aggregate_results(
    spec: CheckSpec, items: Sequence[CheckResult], duration_ms: float
) -> CheckResult:
    """Combine sub-results under one registered check using severity precedence."""

    severity = Severity.most_severe(item.severity for item in items)
    summary_bits: list[str] = []
    details: list[str] = []
    data: dict[str, Any] = {"subchecks": []}
    fixes: list[FixSuggestion] = []
    skipped_reasons: list[str] = []
    seen_fixes: set[str] = set()
    for item in items:
        summary_bits.append(f"{item.check_id}: {item.severity.value} ({item.summary})")
        for detail in item.details:
            details.append(f"[{item.check_id}] {detail}")
        data["subchecks"].append(
            {
                "id": item.check_id,
                "severity": item.severity.value,
                "summary": item.summary,
                "details": list(item.details),
            }
        )
        if item.skipped_reason:
            skipped_reasons.append(item.skipped_reason)
        for fix in item.fixes:
            if fix.id not in seen_fixes:
                seen_fixes.add(fix.id)
                fixes.append(fix)
    if severity is Severity.SKIP and len(items) == 1 and items[0].skipped_reason:
        summary = items[0].summary
    elif not summary_bits:
        summary = "No subchecks ran."
    else:
        counts = {s.value: 0 for s in Severity}
        for item in items:
            counts[item.severity.value] += 1
        summary = ", ".join(
            f"{counts[key]} {key}" for key in ("fail", "warn", "pass", "skip") if counts[key]
        )
        summary += f" across {len(items)} subcheck(s)"
    skipped_reason = "; ".join(skipped_reasons) if severity is Severity.SKIP else None
    return CheckResult(
        check_id=spec.id,
        title=spec.title,
        category=spec.category,
        severity=severity,
        summary=summary,
        details=details,
        data=data,
        fixes=fixes,
        duration_ms=duration_ms,
        skipped_reason=skipped_reason,
    )


class DoctorEngine:
    """Executes registered checks and builds a :class:`DoctorReport`."""

    def __init__(
        self,
        registry: Optional[CheckRegistry] = None,
        context: Optional[CheckContext] = None,
        progress: Optional[Callable[[int, int, CheckSpec, CheckResult], None]] = None,
    ) -> None:
        self.registry = registry or get_registry()
        self.context = context
        self.progress = progress

    def run(
        self,
        *,
        include: Optional[Sequence[str]] = None,
        exclude: Optional[Sequence[str]] = None,
        categories: Optional[Sequence[str]] = None,
        tags: Optional[Sequence[str]] = None,
        options: Optional[DoctorOptions] = None,
        context: Optional[CheckContext] = None,
        registry: Optional[CheckRegistry] = None,
        progress: Optional[Callable[[int, int, CheckSpec, CheckResult], None]] = None,
    ) -> DoctorReport:
        reg = registry or self.registry
        ctx = context or self.context or base_context(options=options)
        if options is not None:
            ctx.options = options
        callback = progress or self.progress
        specs, selector_warnings = reg.filter(
            include=include, exclude=exclude, categories=categories, tags=tags
        )

        started = time.perf_counter()
        started_iso = now_iso()
        results: list[CheckResult] = []
        total = len(specs)
        for index, spec in enumerate(specs, start=1):
            if callback is not None:
                callback(index - 1, total, spec, None)  # type: ignore[arg-type]
            t0 = time.perf_counter()
            try:
                raw = spec.fn(ctx)
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                result = normalize_result(spec, raw, elapsed_ms)
            except Exception as exc:  # noqa: BLE001 - a crashing check must not abort the run
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                result = CheckResult(
                    check_id=spec.id,
                    title=spec.title,
                    category=spec.category,
                    severity=Severity.FAIL,
                    summary=f"Check crashed: {type(exc).__name__}: {exc}",
                    details=[f"{type(exc).__name__}: {exc}"],
                    error=f"{type(exc).__name__}: {exc}",
                    duration_ms=elapsed_ms,
                )
            results.append(result)
            if callback is not None:
                callback(index, total, spec, result)

        elapsed_ms = (time.perf_counter() - started) * 1000.0
        meta = {
            "registry": reg.name,
            "registry_size": len(reg.specs()),
            "selected": [spec.id for spec in specs],
            "selector_warnings": selector_warnings,
            "context": ctx.to_dict(),
            "precedence_rule": "fail > warn > pass > skip",
        }
        return DoctorReport(
            results=results,
            started_at=started_iso,
            finished_at=now_iso(),
            duration_ms=elapsed_ms,
            hostname=hostname_safe(),
            platform_info=ctx.platform,
            python_info=".".join(str(p) for p in ctx.python_version),
            cwd=ctx.cwd,
            repo_root=ctx.repo_root,
            qwan_version=str(ctx.cached("qwan_version", lambda: "unknown")),
            strict=bool(ctx.options.strict),
            network_checked=bool(ctx.options.network),
            metadata=meta,
        )


def resolve_precedence(results: Iterable[CheckResult]) -> Severity:
    """Public helper mirroring report overall precedence resolution."""

    return Severity.most_severe(r.severity for r in results)
