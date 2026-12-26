"""Benchmark orchestration: select workloads, run cases, assemble a RunResult."""

from __future__ import annotations

import hashlib
import os
import platform
import sys
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence

from .harness import MeasurementHarness
from .models import (
    CUSTOM_BACKEND_LABEL,
    SCHEMA_VERSION,
    SYNTHETIC_BACKEND_LABEL,
    BenchmarkConfig,
    CaseResult,
    RunResult,
    utc_now_iso,
)
from .suites import Workload, select_workloads

ProgressCallback = Callable[[CaseResult, int, int], None]


class BenchmarkError(Exception):
    """Base error for benchmark execution failures."""


class WorkloadExecutionError(BenchmarkError):
    """Raised when a workload runner raises during execution."""

    def __init__(self, case_id: str, original: BaseException) -> None:
        super().__init__(f"workload {case_id!r} failed: {original}")
        self.case_id = case_id
        self.original = original


def derive_case_seed(base_seed: int, case_id: str, suite: str) -> int:
    """Deterministically derive a stable per-case seed from the run seed."""

    digest = hashlib.blake2b(
        f"{int(base_seed)}:{suite}:{case_id}".encode("utf-8"), digest_size=8
    ).digest()
    return int.from_bytes(digest, "big")


def system_metadata() -> Dict[str, Any]:
    """Collect lightweight environment details for result reproducibility."""

    return {
        "python_version": platform.python_version(),
        "python_implementation": platform.python_implementation(),
        "platform": platform.platform(),
        "machine": platform.machine(),
        "processor": platform.processor() or "unknown",
        "cpu_count": os.cpu_count(),
        "pid": os.getpid(),
        "perf_counter_ns_resolution": time.get_clock_info("perf_counter").resolution,
    }


def make_run_id(prefix: str = "bench") -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"{prefix}-{stamp}-{uuid.uuid4().hex[:6]}"


def _resolve_custom_workloads(
    workloads: Sequence[Workload],
    suites: Sequence[str],
    cases: Sequence[str],
) -> List[Workload]:
    if not workloads:
        raise ValueError("custom workloads list must not be empty")
    suite_filter = set(suites or ())
    case_filter = set(cases or ())
    if not suite_filter and not case_filter:
        return list(workloads)
    selected = [
        workload
        for workload in workloads
        if (not suite_filter or workload.suite in suite_filter)
        and (not case_filter or workload.case_id in case_filter)
    ]
    if not selected:
        raise ValueError("no custom workloads matched the requested suite/case filters")
    return selected


def _backend_label(workloads: Sequence[Workload]) -> tuple[str, bool]:
    synthetic_flags = {bool(workload.synthetic) for workload in workloads}
    labels = {
        workload.backend_label
        or (SYNTHETIC_BACKEND_LABEL if workload.synthetic else CUSTOM_BACKEND_LABEL)
        for workload in workloads
    }
    any_synthetic = any(bool(workload.synthetic) for workload in workloads)
    if synthetic_flags == {True} and len(labels) == 1:
        return next(iter(labels)), True
    if synthetic_flags == {False}:
        return (next(iter(labels)) if len(labels) == 1 else "custom-mixed"), False
    return "mixed", any_synthetic


class BenchmarkRunner:
    """Orchestrate a benchmark run over built-in or custom workloads."""

    def __init__(
        self,
        harness: Optional[MeasurementHarness] = None,
        workloads: Optional[Sequence[Workload]] = None,
    ) -> None:
        self.harness = harness or MeasurementHarness()
        self.workloads = list(workloads) if workloads is not None else None

    def resolve_workloads(self, config: BenchmarkConfig) -> List[Workload]:
        if self.workloads is None:
            return select_workloads(config.suites, config.cases)
        return _resolve_custom_workloads(self.workloads, config.suites, config.cases)

    def run(
        self,
        config: Optional[BenchmarkConfig] = None,
        *,
        progress: Optional[ProgressCallback] = None,
        label: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
        run_id: Optional[str] = None,
    ) -> RunResult:
        """Execute all selected workloads and return an immutable-by-convention run."""

        cfg = (config or BenchmarkConfig()).validate()
        workloads = self.resolve_workloads(cfg)
        actual_run_id = run_id or make_run_id()
        backend_label, synthetic = _backend_label(workloads)
        started_at = utc_now_iso()
        run_start = time.perf_counter_ns()
        cases: List[CaseResult] = []
        total = len(workloads)

        for index, workload in enumerate(workloads):
            case_seed = derive_case_seed(cfg.seed, workload.case_id, workload.suite)
            try:
                result = self.harness.measure_workload(
                    workload,
                    cfg,
                    seed=case_seed,
                    run_id=actual_run_id,
                )
            except WorkloadExecutionError:
                raise
            except Exception as exc:  # wrap with case context while preserving cause
                raise WorkloadExecutionError(workload.case_id, exc) from exc
            cases.append(result)
            if progress is not None:
                try:
                    progress(result, index + 1, total)
                except Exception:
                    # A presentation callback must never invalidate a measurement.
                    pass

        finished_at = utc_now_iso()
        duration_ms = max(0, time.perf_counter_ns() - run_start) / 1_000_000.0
        merged_metadata: Dict[str, Any] = {
            "environment": system_metadata(),
            "case_count": len(cases),
            "workload_selection": {
                "suites": list(cfg.suites),
                "cases": list(cfg.cases),
            },
        }
        if metadata:
            merged_metadata.update(metadata)
        if label is None:
            suite_names = list(dict.fromkeys(workload.suite for workload in workloads))
            label = "local-synthetic" if synthetic else "custom"
            if len(suite_names) <= 3:
                label = f"{label}:{'+'.join(suite_names)}"
        return RunResult(
            run_id=actual_run_id,
            label=label,
            created_at=started_at,
            started_at=started_at,
            finished_at=finished_at,
            duration_ms=duration_ms,
            config=cfg,
            backend_label=backend_label,
            synthetic=synthetic,
            cases=cases,
            metadata=merged_metadata,
            schema_version=SCHEMA_VERSION,
        )


def run_benchmark(
    config: Optional[BenchmarkConfig] = None,
    *,
    harness: Optional[MeasurementHarness] = None,
    workloads: Optional[Sequence[Workload]] = None,
    progress: Optional[ProgressCallback] = None,
    label: Optional[str] = None,
    metadata: Optional[Dict[str, Any]] = None,
    run_id: Optional[str] = None,
) -> RunResult:
    """Convenience function equivalent to ``BenchmarkRunner(...).run(...)``."""

    runner = BenchmarkRunner(harness=harness, workloads=workloads)
    return runner.run(
        config,
        progress=progress,
        label=label,
        metadata=metadata,
        run_id=run_id,
    )


def run_callable_benchmark(
    case_id: str,
    runner: Any,
    *,
    suite: str = "custom",
    title: Optional[str] = None,
    description: str = "",
    unit_label: str = "ops",
    units_per_iteration: float = 1.0,
    config: Optional[BenchmarkConfig] = None,
    harness: Optional[MeasurementHarness] = None,
    progress: Optional[ProgressCallback] = None,
    label: Optional[str] = None,
    run_id: Optional[str] = None,
) -> RunResult:
    """Benchmark a single user-provided callable runner.

    The resulting workload is marked non-synthetic with the ``custom-callable``
    backend label. Timing uses the supplied ``harness`` (default wall clock).
    """

    workload = Workload(
        case_id=case_id,
        suite=suite,
        title=title or case_id,
        description=description or "Custom callable benchmark workload.",
        unit_label=unit_label,
        units_per_iteration=float(units_per_iteration),
        runner=runner,
        synthetic=False,
        backend_label=CUSTOM_BACKEND_LABEL,
    )
    return run_benchmark(
        config,
        harness=harness,
        workloads=[workload],
        progress=progress,
        label=label or f"custom:{case_id}",
        run_id=run_id,
    )
