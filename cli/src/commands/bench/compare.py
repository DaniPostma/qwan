"""Baseline/candidate comparison with metric deltas and regression status."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from .models import CaseResult, RunResult, utc_now_iso

STATUS_IMPROVED = "improved"
STATUS_REGRESSED = "regressed"
STATUS_UNCHANGED = "unchanged"
STATUS_NEW = "new"
STATUS_REMOVED = "removed"


@dataclass(frozen=True)
class ComparisonThresholds:
    """Percentage change thresholds used to classify metric deltas."""

    regression_pct: float = 5.0
    improvement_pct: float = 5.0

    def validate(self) -> "ComparisonThresholds":
        if self.regression_pct < 0 or self.improvement_pct < 0:
            raise ValueError("comparison thresholds must be >= 0")
        return self

    def classify(
        self,
        delta_pct: Optional[float],
        *,
        lower_is_better: bool,
        baseline: Optional[float] = None,
        candidate: Optional[float] = None,
    ) -> str:
        if delta_pct is None:
            # Baseline was zero; fall back to absolute direction.
            if baseline is None or candidate is None:
                return STATUS_UNCHANGED
            if candidate == baseline:
                return STATUS_UNCHANGED
            if lower_is_better:
                return STATUS_REGRESSED if candidate > baseline else STATUS_IMPROVED
            return STATUS_IMPROVED if candidate > baseline else STATUS_REGRESSED
        if lower_is_better:
            if delta_pct <= -self.improvement_pct:
                return STATUS_IMPROVED
            if delta_pct >= self.regression_pct:
                return STATUS_REGRESSED
            return STATUS_UNCHANGED
        if delta_pct >= self.improvement_pct:
            return STATUS_IMPROVED
        if delta_pct <= -self.regression_pct:
            return STATUS_REGRESSED
        return STATUS_UNCHANGED

    def to_dict(self) -> Dict[str, float]:
        return {
            "regression_pct": float(self.regression_pct),
            "improvement_pct": float(self.improvement_pct),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ComparisonThresholds":
        return cls(
            regression_pct=float(data.get("regression_pct", 5.0)),
            improvement_pct=float(data.get("improvement_pct", 5.0)),
        )


@dataclass(frozen=True)
class MetricDelta:
    """One baseline-vs-candidate metric delta."""

    metric: str
    baseline: Optional[float]
    candidate: Optional[float]
    delta: Optional[float]
    delta_pct: Optional[float]
    unit: str
    lower_is_better: bool
    status: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "metric": self.metric,
            "baseline": None if self.baseline is None else round(float(self.baseline), 6),
            "candidate": None if self.candidate is None else round(float(self.candidate), 6),
            "delta": None if self.delta is None else round(float(self.delta), 6),
            "delta_pct": None if self.delta_pct is None else round(float(self.delta_pct), 4),
            "unit": self.unit,
            "lower_is_better": bool(self.lower_is_better),
            "status": self.status,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "MetricDelta":
        def _opt_float(key: str) -> Optional[float]:
            value = data.get(key)
            return None if value is None else float(value)

        return cls(
            metric=str(data.get("metric", "")),
            baseline=_opt_float("baseline"),
            candidate=_opt_float("candidate"),
            delta=_opt_float("delta"),
            delta_pct=_opt_float("delta_pct"),
            unit=str(data.get("unit", "")),
            lower_is_better=bool(data.get("lower_is_better", True)),
            status=str(data.get("status", STATUS_UNCHANGED)),
        )


def make_metric_delta(
    metric: str,
    baseline: Optional[float],
    candidate: Optional[float],
    *,
    unit: str,
    lower_is_better: bool,
    thresholds: ComparisonThresholds,
) -> MetricDelta:
    if baseline is None or candidate is None:
        return MetricDelta(
            metric=metric,
            baseline=baseline,
            candidate=candidate,
            delta=None,
            delta_pct=None,
            unit=unit,
            lower_is_better=lower_is_better,
            status=STATUS_UNCHANGED,
        )
    delta = float(candidate) - float(baseline)
    if float(baseline) == 0.0:
        delta_pct = 0.0 if float(candidate) == 0.0 else None
    else:
        delta_pct = (delta / abs(float(baseline))) * 100.0
    status = thresholds.classify(
        delta_pct,
        lower_is_better=lower_is_better,
        baseline=float(baseline),
        candidate=float(candidate),
    )
    return MetricDelta(
        metric=metric,
        baseline=float(baseline),
        candidate=float(candidate),
        delta=delta,
        delta_pct=delta_pct,
        unit=unit,
        lower_is_better=lower_is_better,
        status=status,
    )


@dataclass
class CaseComparison:
    """Comparison of one case (matched by ``case_id``)."""

    case_id: str
    suite: str
    title: str
    status: str
    metrics: Dict[str, MetricDelta] = field(default_factory=dict)

    @property
    def latency_p95(self) -> Optional[MetricDelta]:
        return self.metrics.get("latency_p95_ms")

    @property
    def throughput(self) -> Optional[MetricDelta]:
        return self.metrics.get("throughput_units_per_sec")

    @property
    def memory_peak(self) -> Optional[MetricDelta]:
        return self.metrics.get("memory_traced_peak_bytes")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "case_id": self.case_id,
            "suite": self.suite,
            "title": self.title,
            "status": self.status,
            "metrics": {name: delta.to_dict() for name, delta in self.metrics.items()},
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "CaseComparison":
        metrics = {
            str(name): MetricDelta.from_dict(value)
            for name, value in (data.get("metrics") or {}).items()
        }
        return cls(
            case_id=str(data.get("case_id", "")),
            suite=str(data.get("suite", "")),
            title=str(data.get("title", "")),
            status=str(data.get("status", STATUS_UNCHANGED)),
            metrics=metrics,
        )


@dataclass
class RunComparison:
    """Full baseline-vs-candidate comparison across all cases."""

    baseline_run_id: str
    baseline_label: str
    candidate_run_id: str
    candidate_label: str
    baseline_created_at: str
    candidate_created_at: str
    generated_at: str
    thresholds: ComparisonThresholds
    cases: List[CaseComparison] = field(default_factory=list)
    baseline_synthetic: bool = False
    candidate_synthetic: bool = False
    baseline_backend_label: str = ""
    candidate_backend_label: str = ""

    @property
    def counts(self) -> Dict[str, int]:
        counts = {
            STATUS_IMPROVED: 0,
            STATUS_REGRESSED: 0,
            STATUS_UNCHANGED: 0,
            STATUS_NEW: 0,
            STATUS_REMOVED: 0,
        }
        for item in self.cases:
            counts[item.status] = counts.get(item.status, 0) + 1
        return counts

    @property
    def is_regression(self) -> bool:
        return any(item.status == STATUS_REGRESSED for item in self.cases)

    @property
    def has_synthetic(self) -> bool:
        return bool(self.baseline_synthetic or self.candidate_synthetic)

    def case(self, case_id: str) -> Optional[CaseComparison]:
        for item in self.cases:
            if item.case_id == case_id:
                return item
        return None

    def to_dict(self) -> Dict[str, Any]:
        counts = self.counts
        return {
            "schema_version": 1,
            "generated_at": self.generated_at,
            "baseline": {
                "run_id": self.baseline_run_id,
                "label": self.baseline_label,
                "created_at": self.baseline_created_at,
                "synthetic": self.baseline_synthetic,
                "backend_label": self.baseline_backend_label,
            },
            "candidate": {
                "run_id": self.candidate_run_id,
                "label": self.candidate_label,
                "created_at": self.candidate_created_at,
                "synthetic": self.candidate_synthetic,
                "backend_label": self.candidate_backend_label,
            },
            "thresholds": self.thresholds.to_dict(),
            "summary": {
                "total": len(self.cases),
                "improved": counts.get(STATUS_IMPROVED, 0),
                "regressed": counts.get(STATUS_REGRESSED, 0),
                "unchanged": counts.get(STATUS_UNCHANGED, 0),
                "new": counts.get(STATUS_NEW, 0),
                "removed": counts.get(STATUS_REMOVED, 0),
                "is_regression": self.is_regression,
            },
            "cases": [item.to_dict() for item in self.cases],
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "RunComparison":
        baseline = data.get("baseline") or {}
        candidate = data.get("candidate") or {}
        return cls(
            baseline_run_id=str(baseline.get("run_id", "")),
            baseline_label=str(baseline.get("label", "")),
            candidate_run_id=str(candidate.get("run_id", "")),
            candidate_label=str(candidate.get("label", "")),
            baseline_created_at=str(baseline.get("created_at", "")),
            candidate_created_at=str(candidate.get("created_at", "")),
            generated_at=str(data.get("generated_at", "")),
            thresholds=ComparisonThresholds.from_dict(data.get("thresholds") or {}),
            cases=[CaseComparison.from_dict(item) for item in (data.get("cases") or [])],
            baseline_synthetic=bool(baseline.get("synthetic", False)),
            candidate_synthetic=bool(candidate.get("synthetic", False)),
            baseline_backend_label=str(baseline.get("backend_label", "")),
            candidate_backend_label=str(candidate.get("backend_label", "")),
        )


def _case_metrics(
    baseline: CaseResult,
    candidate: CaseResult,
    thresholds: ComparisonThresholds,
) -> Dict[str, MetricDelta]:
    return {
        "latency_p50_ms": make_metric_delta(
            "latency_p50_ms",
            baseline.latency.p50_ms,
            candidate.latency.p50_ms,
            unit="ms",
            lower_is_better=True,
            thresholds=thresholds,
        ),
        "latency_p95_ms": make_metric_delta(
            "latency_p95_ms",
            baseline.latency.p95_ms,
            candidate.latency.p95_ms,
            unit="ms",
            lower_is_better=True,
            thresholds=thresholds,
        ),
        "latency_p99_ms": make_metric_delta(
            "latency_p99_ms",
            baseline.latency.p99_ms,
            candidate.latency.p99_ms,
            unit="ms",
            lower_is_better=True,
            thresholds=thresholds,
        ),
        "latency_mean_ms": make_metric_delta(
            "latency_mean_ms",
            baseline.latency.mean_ms,
            candidate.latency.mean_ms,
            unit="ms",
            lower_is_better=True,
            thresholds=thresholds,
        ),
        "throughput_iterations_per_sec": make_metric_delta(
            "throughput_iterations_per_sec",
            baseline.iterations_per_second,
            candidate.iterations_per_second,
            unit="iter/s",
            lower_is_better=False,
            thresholds=thresholds,
        ),
        "throughput_units_per_sec": make_metric_delta(
            "throughput_units_per_sec",
            baseline.units_per_second,
            candidate.units_per_second,
            unit=f"{candidate.unit_label}/s",
            lower_is_better=False,
            thresholds=thresholds,
        ),
        "memory_traced_peak_bytes": make_metric_delta(
            "memory_traced_peak_bytes",
            float(baseline.memory.traced_peak_bytes)
            if baseline.memory.measured
            else None,
            float(candidate.memory.traced_peak_bytes)
            if candidate.memory.measured
            else None,
            unit="bytes",
            lower_is_better=True,
            thresholds=thresholds,
        ),
        "memory_rss_delta_bytes": make_metric_delta(
            "memory_rss_delta_bytes",
            float(baseline.memory.rss_delta_bytes) if baseline.memory.measured else None,
            float(candidate.memory.rss_delta_bytes) if candidate.memory.measured else None,
            unit="bytes",
            lower_is_better=True,
            thresholds=thresholds,
        ),
    }


# Metrics that drive the overall per-case verdict, in priority order.
_OVERALL_METRICS = (
    "latency_p95_ms",
    "throughput_units_per_sec",
    "memory_traced_peak_bytes",
)


def _overall_case_status(metrics: Dict[str, MetricDelta]) -> str:
    statuses = [metrics[name].status for name in _OVERALL_METRICS if name in metrics]
    if STATUS_REGRESSED in statuses:
        return STATUS_REGRESSED
    if STATUS_IMPROVED in statuses:
        return STATUS_IMPROVED
    return STATUS_UNCHANGED


def compare_runs(
    baseline: RunResult,
    candidate: RunResult,
    thresholds: Optional[ComparisonThresholds] = None,
) -> RunComparison:
    """Compare a candidate run against a baseline run by case id."""

    cfg = (thresholds or ComparisonThresholds()).validate()
    candidate_map = {case.case_id: case for case in candidate.cases}
    baseline_map = {case.case_id: case for case in baseline.cases}
    ordered_ids: List[str] = [case.case_id for case in candidate.cases]
    for case in baseline.cases:
        if case.case_id not in candidate_map and case.case_id not in ordered_ids:
            ordered_ids.append(case.case_id)

    comparisons: List[CaseComparison] = []
    for case_id in ordered_ids:
        base_case = baseline_map.get(case_id)
        cand_case = candidate_map.get(case_id)
        if base_case is None and cand_case is not None:
            comparisons.append(
                CaseComparison(
                    case_id=case_id,
                    suite=cand_case.suite,
                    title=cand_case.title,
                    status=STATUS_NEW,
                )
            )
        elif cand_case is None and base_case is not None:
            comparisons.append(
                CaseComparison(
                    case_id=case_id,
                    suite=base_case.suite,
                    title=base_case.title,
                    status=STATUS_REMOVED,
                )
            )
        elif base_case is not None and cand_case is not None:
            metrics = _case_metrics(base_case, cand_case, cfg)
            comparisons.append(
                CaseComparison(
                    case_id=case_id,
                    suite=cand_case.suite,
                    title=cand_case.title or base_case.title,
                    status=_overall_case_status(metrics),
                    metrics=metrics,
                )
            )

    return RunComparison(
        baseline_run_id=baseline.run_id,
        baseline_label=baseline.label,
        candidate_run_id=candidate.run_id,
        candidate_label=candidate.label,
        baseline_created_at=baseline.created_at,
        candidate_created_at=candidate.created_at,
        generated_at=utc_now_iso(),
        thresholds=cfg,
        cases=comparisons,
        baseline_synthetic=baseline.synthetic,
        candidate_synthetic=candidate.synthetic,
        baseline_backend_label=baseline.backend_label,
        candidate_backend_label=candidate.backend_label,
    )
