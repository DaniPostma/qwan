"""Deterministic benchmarking harness abstraction.

A benchmark workload is a callable runner receiving a :class:`WorkloadContext`.
The harness owns iteration/warmup/target control, clock reads, latency sample
collection and memory probing. The default clock is ``time.perf_counter_ns``;
``SteppingClock`` and ``SequenceClock`` are provided for deterministic,
synthetic timing in tests or dry runs.
"""

from __future__ import annotations

import gc
import os
import random
import sys
import time
import tracemalloc
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from .models import (
    BenchmarkConfig,
    CaseResult,
    LatencyStats,
    MemoryStats,
    TargetCheck,
    utc_now_iso,
)

RunnerCallable = Callable[["WorkloadContext"], Any]
ClockNs = Callable[[], int]


@dataclass(frozen=True)
class WorkloadContext:
    """Per-invocation context passed to a workload runner.

    ``iteration`` is the measured iteration index (0-based). Warmup and the
    dedicated memory probe re-use deterministic iteration indices with a
    distinct ``phase`` so workloads stay reproducible independent of how many
    warmup iterations are configured.
    """

    case_id: str
    suite: str
    iteration: int
    seed: int
    phase: str = "measure"
    params: Mapping[str, Any] = field(default_factory=dict)

    def rng(self) -> random.Random:
        """Return a deterministic per-invocation RNG."""

        mixed = (int(self.seed) + (int(self.iteration) + 1) * 0x9E3779B97F4A7C15) & 0xFFFFFFFFFFFFFFFF
        return random.Random(mixed)


def as_runner(runner: Any) -> RunnerCallable:
    """Normalise a callable (or an object with ``run``/``invoke``) to a callable.

    This is the public callable-runner abstraction: custom benchmarks can pass
    any plain function ``(WorkloadContext) -> Any``.
    """

    if callable(runner):
        return runner
    for attr in ("run", "invoke", "__call__"):
        candidate = getattr(runner, attr, None)
        if callable(candidate):
            return candidate
    raise TypeError(
        "runner must be callable or expose a callable .run(context)/.invoke(context) method"
    )


class SteppingClock:
    """Deterministic fake clock advancing by ``step_ns`` on every call.

    With a constant step, each timed invocation (two reads: start/end) has a
    duration of ``step_ns``. Useful for verifying the harness without relying
    on wall-clock jitter.
    """

    def __init__(self, step_ns: int = 1_000_000, start_ns: int = 0) -> None:
        if step_ns < 0:
            raise ValueError("step_ns must be >= 0")
        self.step_ns = int(step_ns)
        self._now = int(start_ns)
        self._calls = 0

    @property
    def calls(self) -> int:
        return self._calls

    def __call__(self) -> int:
        self._calls += 1
        self._now += self.step_ns
        return self._now


class SequenceClock:
    """Deterministic clock returning a predetermined sequence of timestamps."""

    def __init__(self, timestamps_ns: Sequence[int]) -> None:
        self._values: List[int] = [int(v) for v in timestamps_ns]
        self._index = 0

    def __call__(self) -> int:
        if not self._values:
            return 0
        if self._index >= len(self._values):
            return self._values[-1]
        value = self._values[self._index]
        self._index += 1
        return value


def measure_callable(
    runner: Any,
    context: WorkloadContext,
    clock: ClockNs = time.perf_counter_ns,
) -> Tuple[int, Any]:
    """Execute a callable runner once and return ``(duration_ns, result)``."""

    func = as_runner(runner)
    start = clock()
    result = func(context)
    end = clock()
    return max(0, int(end) - int(start)), result


def read_rss_bytes() -> int:
    """Best-effort current process RSS in bytes (0 when unavailable)."""

    try:
        with open("/proc/self/statm", "r", encoding="ascii") as handle:
            parts = handle.read().split()
        if len(parts) >= 2:
            page_size = os.sysconf("SC_PAGE_SIZE")
            return int(parts[1]) * int(page_size)
    except (OSError, ValueError, AttributeError):
        pass
    try:
        import resource  # local import; unavailable on some platforms

        usage = resource.getrusage(resource.RUSAGE_SELF)
        rss = int(usage.ru_maxrss)
        if sys.platform == "darwin":
            return rss
        return rss * 1024
    except Exception:
        return 0


def _probe_memory(
    runner: Any,
    context: WorkloadContext,
) -> Tuple[int, int]:
    """Run one dedicated probe invocation under tracemalloc.

    Returns ``(traced_current_delta_bytes, traced_peak_delta_bytes)``. The
    probe is excluded from latency samples.
    """

    func = as_runner(runner)
    was_tracing = tracemalloc.is_tracing()
    baseline_current = 0
    baseline_peak = 0
    try:
        gc.collect()
        if not was_tracing:
            tracemalloc.start()
        else:
            tracemalloc.reset_peak()
        baseline_current, baseline_peak = tracemalloc.get_traced_memory()
        func(context)
        current, peak = tracemalloc.get_traced_memory()
        current_delta = max(0, int(current) - int(baseline_current))
        peak_delta = max(0, int(peak) - int(baseline_peak))
        peak_delta = max(peak_delta, current_delta)
        return current_delta, peak_delta
    except Exception:
        return 0, 0
    finally:
        if not was_tracing and tracemalloc.is_tracing():
            tracemalloc.stop()


class MeasurementHarness:
    """Measure a callable workload with warmup, target duration and memory.

    Parameters
    ----------
    clock_ns:
        Monotonic nanosecond clock callable. Defaults to
        ``time.perf_counter_ns``; inject :class:`SteppingClock` for
        deterministic synthetic timings.
    clock_label:
        Optional label recorded in case metadata. When a custom clock is
        supplied this defaults to ``"synthetic-clock"`` so synthetic timings
        are clearly labelled.
    """

    def __init__(
        self,
        clock_ns: Optional[ClockNs] = None,
        *,
        clock_label: Optional[str] = None,
    ) -> None:
        self._custom_clock = clock_ns is not None
        self.clock_ns: ClockNs = clock_ns or time.perf_counter_ns
        if clock_label:
            self.clock_label = clock_label
        elif self._custom_clock:
            self.clock_label = "synthetic-clock"
        else:
            self.clock_label = "time.perf_counter_ns"

    @property
    def synthetic_clock(self) -> bool:
        return self._custom_clock

    def _context(
        self,
        workload: Any,
        iteration: int,
        seed: int,
        phase: str,
    ) -> WorkloadContext:
        return WorkloadContext(
            case_id=str(getattr(workload, "case_id", "")),
            suite=str(getattr(workload, "suite", "")),
            iteration=iteration,
            seed=seed,
            phase=phase,
            params=dict(getattr(workload, "params", {}) or {}),
        )

    def measure_workload(
        self,
        workload: Any,
        config: Optional[BenchmarkConfig] = None,
        *,
        seed: Optional[int] = None,
        run_id: str = "",
    ) -> CaseResult:
        """Run warmup + measured iterations for a workload, returning a result."""

        cfg = (config or BenchmarkConfig()).validate()
        runner = as_runner(getattr(workload, "runner", workload))
        case_seed = int(seed if seed is not None else cfg.seed)
        case_id = str(getattr(workload, "case_id", "case"))
        suite = str(getattr(workload, "suite", "custom"))
        started_at = utc_now_iso()

        total_start = self.clock_ns()
        warmup_start = self.clock_ns()
        for index in range(cfg.warmup):
            runner(self._context(workload, index, case_seed, "warmup"))
        warmup_end = self.clock_ns()

        rss_before = read_rss_bytes() if cfg.measure_memory else 0

        latencies_ns: List[int] = []
        measured_start = self.clock_ns()
        deadline_ns: Optional[int] = None
        if cfg.target_seconds > 0:
            deadline_ns = measured_start + int(cfg.target_seconds * 1_000_000_000)

        last_timestamp_ns = measured_start
        iteration = 0
        while True:
            context = self._context(workload, iteration, case_seed, "measure")
            start = self.clock_ns()
            runner(context)
            end = self.clock_ns()
            latencies_ns.append(max(0, int(end) - int(start)))
            last_timestamp_ns = int(end)
            iteration += 1
            if iteration < cfg.iterations:
                continue
            if deadline_ns is None:
                break
            if last_timestamp_ns >= deadline_ns:
                break
            if iteration >= cfg.max_iterations:
                break

        measured_end = last_timestamp_ns

        memory = MemoryStats(measured=False)
        if cfg.measure_memory:
            probe_context = self._context(workload, 0, case_seed, "memory_probe")
            traced_delta, traced_peak_delta = _probe_memory(runner, probe_context)
            rss_after = read_rss_bytes()
            memory = MemoryStats(
                rss_before_bytes=int(rss_before),
                rss_after_bytes=int(rss_after),
                rss_peak_bytes=max(int(rss_before), int(rss_after)),
                rss_delta_bytes=int(rss_after) - int(rss_before),
                traced_current_bytes=int(traced_delta),
                traced_peak_bytes=int(traced_peak_delta),
                traced_delta_bytes=int(traced_delta),
                measured=True,
            )

        total_end = self.clock_ns()
        finished_at = utc_now_iso()

        latency = LatencyStats.from_nanoseconds(latencies_ns)
        measured_latency_seconds = latency.total_ms / 1000.0
        if measured_latency_seconds > 0 and len(latencies_ns) > 0:
            iterations_per_second = len(latencies_ns) / measured_latency_seconds
        else:
            iterations_per_second = 0.0
        units_per_iteration = float(getattr(workload, "units_per_iteration", 1.0) or 0.0)
        units_per_second = iterations_per_second * units_per_iteration

        checks: List[TargetCheck] = []
        if cfg.target_p95_ms is not None:
            checks.append(
                TargetCheck(
                    name="p95_latency",
                    metric="p95_ms",
                    actual=latency.p95_ms,
                    limit=float(cfg.target_p95_ms),
                    comparison="max",
                    passed=latency.p95_ms <= float(cfg.target_p95_ms),
                    unit="ms",
                )
            )
        if cfg.target_throughput is not None:
            unit_label = str(getattr(workload, "unit_label", "ops"))
            checks.append(
                TargetCheck(
                    name="throughput",
                    metric="units_per_second",
                    actual=units_per_second,
                    limit=float(cfg.target_throughput),
                    comparison="min",
                    passed=units_per_second >= float(cfg.target_throughput),
                    unit=f"{unit_label}/s",
                )
            )

        latencies_ms = tuple(ns / 1_000_000.0 for ns in latencies_ns)
        return CaseResult(
            run_id=run_id,
            case_id=case_id,
            suite=suite,
            title=str(getattr(workload, "title", case_id)),
            description=str(getattr(workload, "description", "")),
            synthetic=bool(getattr(workload, "synthetic", False)),
            backend_label=str(getattr(workload, "backend_label", "")),
            unit_label=str(getattr(workload, "unit_label", "ops")),
            units_per_iteration=units_per_iteration,
            iterations=len(latencies_ns),
            warmup_iterations=cfg.warmup,
            latency=latency,
            iterations_per_second=iterations_per_second,
            units_per_second=units_per_second,
            memory=memory,
            warmup_duration_ms=max(0, warmup_end - warmup_start) / 1_000_000.0,
            measured_duration_ms=latency.total_ms,
            total_duration_ms=max(0, total_end - total_start) / 1_000_000.0,
            target_checks=tuple(checks),
            latencies_ms=latencies_ms,
            started_at=started_at,
            finished_at=finished_at,
            seed=case_seed,
            metadata={
                "clock": self.clock_label,
                "synthetic_clock": self.synthetic_clock,
                "measured_wall_ms": round(max(0, measured_end - measured_start) / 1_000_000.0, 6),
                "params": dict(getattr(workload, "params", {}) or {}),
            },
        )


# Friendly aliases for integrators/tests.
Harness = MeasurementHarness
BenchmarkHarness = MeasurementHarness
