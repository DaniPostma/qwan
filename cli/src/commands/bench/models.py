"""Data models for the QWAN benchmark command.

The models in this module are deliberately dependency-free and serialisable so
that benchmark runs can be stored, compared and exported without importing the
Rich/Textual presentation layer.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

SCHEMA_VERSION = 1
SYNTHETIC_BACKEND_LABEL = "demo-local-synthetic"
CUSTOM_BACKEND_LABEL = "custom-callable"
SYNTHETIC_NOTICE = (
    "Synthetic demo/local workloads and timings for harness validation only; "
    "these numbers are NOT real model or hardware benchmark measurements."
)


def utc_now_iso() -> str:
    """Return the current UTC time as an ISO-8601 string with a Z suffix."""

    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _round(value: Optional[float], digits: int = 6) -> Optional[float]:
    if value is None:
        return None
    if math.isnan(value) or math.isinf(value):
        return None
    return round(float(value), digits)


def percentile(sorted_values: Sequence[float], p: float) -> float:
    """Linear-interpolated percentile (``p`` in the range 0..100).

    The input must be sorted in ascending order. Returns ``0.0`` for an empty
    sequence. This implementation intentionally avoids a NumPy dependency.
    """

    if not sorted_values:
        return 0.0
    if p <= 0:
        return float(sorted_values[0])
    if p >= 100:
        return float(sorted_values[-1])
    if len(sorted_values) == 1:
        return float(sorted_values[0])
    rank = (p / 100.0) * (len(sorted_values) - 1)
    low = int(math.floor(rank))
    high = int(math.ceil(rank))
    if low == high:
        return float(sorted_values[low])
    weight = rank - low
    return float(sorted_values[low] * (1.0 - weight) + sorted_values[high] * weight)


@dataclass(frozen=True)
class LatencyStats:
    """Latency summary in milliseconds for a single benchmark case."""

    count: int
    min_ms: float
    max_ms: float
    mean_ms: float
    median_ms: float
    p50_ms: float
    p90_ms: float
    p95_ms: float
    p99_ms: float
    stdev_ms: float
    total_ms: float

    @classmethod
    def from_samples(cls, samples_ms: Iterable[float]) -> "LatencyStats":
        values = sorted(float(v) for v in samples_ms)
        count = len(values)
        if count == 0:
            return cls(
                count=0,
                min_ms=0.0,
                max_ms=0.0,
                mean_ms=0.0,
                median_ms=0.0,
                p50_ms=0.0,
                p90_ms=0.0,
                p95_ms=0.0,
                p99_ms=0.0,
                stdev_ms=0.0,
                total_ms=0.0,
            )
        total = math.fsum(values)
        mean = total / count
        if count > 1:
            variance = math.fsum((v - mean) ** 2 for v in values) / (count - 1)
            stdev = math.sqrt(variance)
        else:
            stdev = 0.0
        return cls(
            count=count,
            min_ms=values[0],
            max_ms=values[-1],
            mean_ms=mean,
            median_ms=percentile(values, 50.0),
            p50_ms=percentile(values, 50.0),
            p90_ms=percentile(values, 90.0),
            p95_ms=percentile(values, 95.0),
            p99_ms=percentile(values, 99.0),
            stdev_ms=stdev,
            total_ms=total,
        )

    @classmethod
    def from_nanoseconds(cls, samples_ns: Iterable[int]) -> "LatencyStats":
        return cls.from_samples(ns / 1_000_000.0 for ns in samples_ns)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "count": self.count,
            "min_ms": _round(self.min_ms),
            "max_ms": _round(self.max_ms),
            "mean_ms": _round(self.mean_ms),
            "median_ms": _round(self.median_ms),
            "p50_ms": _round(self.p50_ms),
            "p90_ms": _round(self.p90_ms),
            "p95_ms": _round(self.p95_ms),
            "p99_ms": _round(self.p99_ms),
            "stdev_ms": _round(self.stdev_ms),
            "total_ms": _round(self.total_ms),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "LatencyStats":
        return cls(
            count=int(data.get("count", 0)),
            min_ms=float(data.get("min_ms", 0.0) or 0.0),
            max_ms=float(data.get("max_ms", 0.0) or 0.0),
            mean_ms=float(data.get("mean_ms", 0.0) or 0.0),
            median_ms=float(data.get("median_ms", 0.0) or 0.0),
            p50_ms=float(data.get("p50_ms", 0.0) or 0.0),
            p90_ms=float(data.get("p90_ms", 0.0) or 0.0),
            p95_ms=float(data.get("p95_ms", 0.0) or 0.0),
            p99_ms=float(data.get("p99_ms", 0.0) or 0.0),
            stdev_ms=float(data.get("stdev_ms", 0.0) or 0.0),
            total_ms=float(data.get("total_ms", 0.0) or 0.0),
        )


@dataclass(frozen=True)
class MemoryStats:
    """Memory observations for a case.

    ``rss_*`` values are process-level readings before/after the case (sampled
    from ``/proc/self/statm`` or ``resource.getrusage`` when available).
    ``traced_*`` values come from a dedicated ``tracemalloc`` probe invocation
    performed after the timed iterations so tracing overhead never pollutes
    latency samples.
    """

    rss_before_bytes: int = 0
    rss_after_bytes: int = 0
    rss_peak_bytes: int = 0
    rss_delta_bytes: int = 0
    traced_current_bytes: int = 0
    traced_peak_bytes: int = 0
    traced_delta_bytes: int = 0
    measured: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "rss_before_bytes": int(self.rss_before_bytes),
            "rss_after_bytes": int(self.rss_after_bytes),
            "rss_peak_bytes": int(self.rss_peak_bytes),
            "rss_delta_bytes": int(self.rss_delta_bytes),
            "traced_current_bytes": int(self.traced_current_bytes),
            "traced_peak_bytes": int(self.traced_peak_bytes),
            "traced_delta_bytes": int(self.traced_delta_bytes),
            "measured": bool(self.measured),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "MemoryStats":
        return cls(
            rss_before_bytes=int(data.get("rss_before_bytes", 0) or 0),
            rss_after_bytes=int(data.get("rss_after_bytes", 0) or 0),
            rss_peak_bytes=int(data.get("rss_peak_bytes", 0) or 0),
            rss_delta_bytes=int(data.get("rss_delta_bytes", 0) or 0),
            traced_current_bytes=int(data.get("traced_current_bytes", 0) or 0),
            traced_peak_bytes=int(data.get("traced_peak_bytes", 0) or 0),
            traced_delta_bytes=int(data.get("traced_delta_bytes", 0) or 0),
            measured=bool(data.get("measured", False)),
        )


@dataclass(frozen=True)
class TargetCheck:
    """Result of checking a single configurable benchmark target/SLO."""

    name: str
    metric: str
    actual: float
    limit: float
    comparison: str  # "max" or "min"
    passed: bool
    unit: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "metric": self.metric,
            "actual": _round(self.actual),
            "limit": _round(self.limit),
            "comparison": self.comparison,
            "passed": bool(self.passed),
            "unit": self.unit,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "TargetCheck":
        return cls(
            name=str(data.get("name", "")),
            metric=str(data.get("metric", "")),
            actual=float(data.get("actual", 0.0) or 0.0),
            limit=float(data.get("limit", 0.0) or 0.0),
            comparison=str(data.get("comparison", "max")),
            passed=bool(data.get("passed", False)),
            unit=str(data.get("unit", "")),
        )


@dataclass
class BenchmarkConfig:
    """Configuration for a benchmark run.

    ``iterations`` is the minimum number of measured iterations per case.
    ``warmup`` iterations are executed before timing starts.
    When ``target_seconds`` is greater than zero the runner keeps executing
    measured iterations until at least that much measured wall time has
    elapsed, capped by ``max_iterations``. ``target_p95_ms`` and
    ``target_throughput`` are optional SLO checks evaluated after each case.
    """

    iterations: int = 10
    warmup: int = 2
    target_seconds: float = 0.0
    max_iterations: int = 1000
    seed: int = 42
    suites: Tuple[str, ...] = ()
    cases: Tuple[str, ...] = ()
    measure_memory: bool = True
    target_p95_ms: Optional[float] = None
    target_throughput: Optional[float] = None

    def validate(self) -> "BenchmarkConfig":
        if int(self.iterations) < 1:
            raise ValueError("iterations must be >= 1")
        if int(self.warmup) < 0:
            raise ValueError("warmup must be >= 0")
        if self.target_seconds < 0:
            raise ValueError("target_seconds must be >= 0")
        if int(self.max_iterations) < int(self.iterations):
            raise ValueError("max_iterations must be >= iterations")
        if self.target_p95_ms is not None and self.target_p95_ms <= 0:
            raise ValueError("target_p95_ms must be > 0 when provided")
        if self.target_throughput is not None and self.target_throughput <= 0:
            raise ValueError("target_throughput must be > 0 when provided")
        return self

    def to_dict(self) -> Dict[str, Any]:
        return {
            "iterations": int(self.iterations),
            "warmup": int(self.warmup),
            "target_seconds": float(self.target_seconds),
            "max_iterations": int(self.max_iterations),
            "seed": int(self.seed),
            "suites": list(self.suites),
            "cases": list(self.cases),
            "measure_memory": bool(self.measure_memory),
            "target_p95_ms": self.target_p95_ms,
            "target_throughput": self.target_throughput,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "BenchmarkConfig":
        raw_p95 = data.get("target_p95_ms")
        raw_tp = data.get("target_throughput")
        return cls(
            iterations=int(data.get("iterations", 10)),
            warmup=int(data.get("warmup", 2)),
            target_seconds=float(data.get("target_seconds", 0.0) or 0.0),
            max_iterations=int(data.get("max_iterations", 1000)),
            seed=int(data.get("seed", 42)),
            suites=tuple(str(s) for s in (data.get("suites") or [])),
            cases=tuple(str(c) for c in (data.get("cases") or [])),
            measure_memory=bool(data.get("measure_memory", True)),
            target_p95_ms=float(raw_p95) if raw_p95 is not None else None,
            target_throughput=float(raw_tp) if raw_tp is not None else None,
        )


@dataclass
class CaseResult:
    """Measured result for one benchmark case."""

    run_id: str
    case_id: str
    suite: str
    title: str
    description: str
    synthetic: bool
    backend_label: str
    unit_label: str
    units_per_iteration: float
    iterations: int
    warmup_iterations: int
    latency: LatencyStats
    iterations_per_second: float
    units_per_second: float
    memory: MemoryStats
    warmup_duration_ms: float = 0.0
    measured_duration_ms: float = 0.0
    total_duration_ms: float = 0.0
    target_checks: Tuple[TargetCheck, ...] = ()
    latencies_ms: Tuple[float, ...] = ()
    started_at: str = ""
    finished_at: str = ""
    seed: int = 0
    metadata: Dict[str, Any] = field(default_factory=dict)

    @property
    def targets_passed(self) -> Optional[bool]:
        if not self.target_checks:
            return None
        return all(check.passed for check in self.target_checks)

    @property
    def target_status(self) -> str:
        if not self.target_checks:
            return "n/a"
        return "pass" if self.targets_passed else "miss"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "run_id": self.run_id,
            "case_id": self.case_id,
            "suite": self.suite,
            "title": self.title,
            "description": self.description,
            "synthetic": bool(self.synthetic),
            "backend_label": self.backend_label,
            "unit_label": self.unit_label,
            "units_per_iteration": _round(self.units_per_iteration),
            "iterations": int(self.iterations),
            "warmup_iterations": int(self.warmup_iterations),
            "latency": self.latency.to_dict(),
            "iterations_per_second": _round(self.iterations_per_second),
            "units_per_second": _round(self.units_per_second),
            "memory": self.memory.to_dict(),
            "warmup_duration_ms": _round(self.warmup_duration_ms),
            "measured_duration_ms": _round(self.measured_duration_ms),
            "total_duration_ms": _round(self.total_duration_ms),
            "target_checks": [check.to_dict() for check in self.target_checks],
            "target_status": self.target_status,
            "latencies_ms": [_round(v) for v in self.latencies_ms],
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "seed": int(self.seed),
            "metadata": dict(self.metadata),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "CaseResult":
        return cls(
            run_id=str(data.get("run_id", "")),
            case_id=str(data.get("case_id", "")),
            suite=str(data.get("suite", "")),
            title=str(data.get("title", "")),
            description=str(data.get("description", "")),
            synthetic=bool(data.get("synthetic", False)),
            backend_label=str(data.get("backend_label", "")),
            unit_label=str(data.get("unit_label", "")),
            units_per_iteration=float(data.get("units_per_iteration", 0.0) or 0.0),
            iterations=int(data.get("iterations", 0)),
            warmup_iterations=int(data.get("warmup_iterations", 0)),
            latency=LatencyStats.from_dict(data.get("latency") or {}),
            iterations_per_second=float(data.get("iterations_per_second", 0.0) or 0.0),
            units_per_second=float(data.get("units_per_second", 0.0) or 0.0),
            memory=MemoryStats.from_dict(data.get("memory") or {}),
            warmup_duration_ms=float(data.get("warmup_duration_ms", 0.0) or 0.0),
            measured_duration_ms=float(data.get("measured_duration_ms", 0.0) or 0.0),
            total_duration_ms=float(data.get("total_duration_ms", 0.0) or 0.0),
            target_checks=tuple(
                TargetCheck.from_dict(item) for item in (data.get("target_checks") or [])
            ),
            latencies_ms=tuple(float(v) for v in (data.get("latencies_ms") or [])),
            started_at=str(data.get("started_at", "")),
            finished_at=str(data.get("finished_at", "")),
            seed=int(data.get("seed", 0) or 0),
            metadata=dict(data.get("metadata") or {}),
        )


@dataclass
class RunResult:
    """Complete benchmark run across one or more suites/cases."""

    run_id: str
    label: str
    created_at: str
    started_at: str
    finished_at: str
    duration_ms: float
    config: BenchmarkConfig
    backend_label: str
    synthetic: bool
    cases: List[CaseResult] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)
    schema_version: int = SCHEMA_VERSION

    def case(self, case_id: str) -> Optional[CaseResult]:
        for item in self.cases:
            if item.case_id == case_id:
                return item
        return None

    @property
    def case_ids(self) -> Tuple[str, ...]:
        return tuple(item.case_id for item in self.cases)

    @property
    def targets_passed(self) -> Optional[bool]:
        checks = [item.targets_passed for item in self.cases if item.targets_passed is not None]
        if not checks:
            return None
        return all(checks)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "schema_version": int(self.schema_version),
            "run_id": self.run_id,
            "label": self.label,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "duration_ms": _round(self.duration_ms),
            "config": self.config.to_dict(),
            "backend_label": self.backend_label,
            "synthetic": bool(self.synthetic),
            "synthetic_notice": SYNTHETIC_NOTICE if self.synthetic else None,
            "cases": [item.to_dict() for item in self.cases],
            "metadata": dict(self.metadata),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "RunResult":
        return cls(
            run_id=str(data.get("run_id", "")),
            label=str(data.get("label", "")),
            created_at=str(data.get("created_at", "")),
            started_at=str(data.get("started_at", "")),
            finished_at=str(data.get("finished_at", "")),
            duration_ms=float(data.get("duration_ms", 0.0) or 0.0),
            config=BenchmarkConfig.from_dict(data.get("config") or {}),
            backend_label=str(data.get("backend_label", "")),
            synthetic=bool(data.get("synthetic", False)),
            cases=[CaseResult.from_dict(item) for item in (data.get("cases") or [])],
            metadata=dict(data.get("metadata") or {}),
            schema_version=int(data.get("schema_version", SCHEMA_VERSION) or SCHEMA_VERSION),
        )
