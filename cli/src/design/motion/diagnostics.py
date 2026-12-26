"""Frame-timing diagnostics for the motion scheduler.

:class:`FrameDiagnostics` records frame deltas in a bounded window and derives
FPS, percentiles, jitter, budget overruns, and missed-frame estimates.  It is
pure Python and has no clock or event-loop dependency, so it can be fed by the
scheduler, by a Textual timer, or by tests with synthetic deltas.
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import asdict, dataclass
from typing import Any, Final

__all__ = [
    "DEFAULT_BUDGET_MS",
    "FrameSample",
    "TimingSnapshot",
    "FrameDiagnostics",
]

DEFAULT_BUDGET_MS: Final[float] = 1000.0 / 60.0


@dataclass(frozen=True, slots=True)
class FrameSample:
    """One recorded frame interval."""

    index: int
    delta_ms: float
    budget_ms: float
    over_budget: bool
    dropped_frames: int


@dataclass(frozen=True, slots=True)
class TimingSnapshot:
    """Aggregated timing metrics.

    The unqualified ``avg_ms``/percentile/FPS/jitter/``*_ratio`` fields describe
    the current rolling window.  ``frames``, ``over_budget_frames``,
    ``dropped_frames``, and ``total_elapsed_ms`` are cumulative since the last
    :meth:`FrameDiagnostics.reset`.
    """

    frames: int
    window_frames: int
    budget_ms: float
    avg_ms: float
    p50_ms: float
    p95_ms: float
    p99_ms: float
    min_ms: float
    max_ms: float
    jitter_ms: float
    fps: float
    over_budget_frames: int
    over_budget_ratio: float
    dropped_frames: int
    window_over_budget_frames: int
    window_over_budget_ratio: float
    window_dropped_frames: int
    total_elapsed_ms: float

    @property
    def budget_utilization(self) -> float:
        """Average frame interval as a fraction of the frame budget."""

        if self.budget_ms <= 0.0:
            return 0.0
        return self.avg_ms / self.budget_ms

    @property
    def healthy(self) -> bool:
        """True when the window's p95 interval fits inside the frame budget."""

        return self.window_frames == 0 or self.p95_ms <= self.budget_ms + 1e-9

    @property
    def within_budget(self) -> bool:
        """Alias for :attr:`healthy`."""

        return self.healthy

    def as_dict(self) -> dict[str, Any]:
        """Return all snapshot fields (not properties) as a plain dict."""

        return asdict(self)

    def format_summary(self) -> str:
        """Single-line human-readable summary for status bars and logs."""

        return (
            f"{self.fps:.1f} fps | avg {self.avg_ms:.2f} ms | "
            f"p95 {self.p95_ms:.2f} ms | max {self.max_ms:.2f} ms | "
            f"budget {self.budget_ms:.2f} ms | "
            f"over {self.over_budget_ratio * 100.0:.1f}% | "
            f"dropped {self.dropped_frames}"
        )


def _percentile(sorted_values: list[float], quantile: float) -> float:
    """Linearly interpolated percentile on a non-empty sorted list."""

    count = len(sorted_values)
    if count == 1:
        return sorted_values[0]
    position = (count - 1) * quantile
    lower = int(math.floor(position))
    upper = int(math.ceil(position))
    if lower == upper:
        return sorted_values[lower]
    fraction = position - lower
    return sorted_values[lower] + (sorted_values[upper] - sorted_values[lower]) * fraction


class FrameDiagnostics:
    """Bounded rolling-window collector for frame timings in milliseconds."""

    def __init__(
        self,
        budget_ms: float = DEFAULT_BUDGET_MS,
        *,
        window_size: int = 600,
    ) -> None:
        budget = float(budget_ms)
        if not math.isfinite(budget) or budget <= 0.0:
            raise ValueError("budget_ms must be a finite number greater than 0")
        if isinstance(window_size, bool) or not isinstance(window_size, int):
            raise TypeError("window_size must be an int")
        if window_size < 1:
            raise ValueError("window_size must be at least 1")

        self._budget_ms = budget
        self._window_size = window_size
        self._samples: deque[FrameSample] = deque(maxlen=window_size)
        self._total_frames = 0
        self._total_elapsed_ms = 0.0
        self._total_over_budget_frames = 0
        self._total_dropped_frames = 0

    @property
    def budget_ms(self) -> float:
        return self._budget_ms

    @property
    def window_size(self) -> int:
        return self._window_size

    @property
    def total_frames(self) -> int:
        return self._total_frames

    @property
    def total_elapsed_ms(self) -> float:
        return self._total_elapsed_ms

    @property
    def total_over_budget_frames(self) -> int:
        return self._total_over_budget_frames

    @property
    def total_dropped_frames(self) -> int:
        return self._total_dropped_frames

    @property
    def samples(self) -> tuple[FrameSample, ...]:
        """Copy of the current rolling window, oldest first."""

        return tuple(self._samples)

    def record(
        self,
        delta_ms: float,
        *,
        dropped_frames: int = 0,
        over_budget: bool | None = None,
    ) -> FrameSample:
        """Record one frame interval and return the stored sample."""

        delta = float(delta_ms)
        if not math.isfinite(delta) or delta < 0.0:
            raise ValueError("delta_ms must be a finite number greater than or equal to 0")
        if isinstance(dropped_frames, bool) or not isinstance(dropped_frames, int):
            raise TypeError("dropped_frames must be an int")
        if dropped_frames < 0:
            raise ValueError("dropped_frames must be greater than or equal to 0")
        if over_budget is None:
            over = delta > self._budget_ms + 1e-9
        else:
            if not isinstance(over_budget, bool):
                raise TypeError("over_budget must be a bool or None")
            over = over_budget

        sample = FrameSample(
            index=self._total_frames,
            delta_ms=delta,
            budget_ms=self._budget_ms,
            over_budget=over,
            dropped_frames=dropped_frames,
        )
        self._samples.append(sample)
        self._total_frames += 1
        self._total_elapsed_ms += delta
        if over:
            self._total_over_budget_frames += 1
        self._total_dropped_frames += dropped_frames
        return sample

    def record_seconds(
        self,
        delta_seconds: float,
        *,
        dropped_frames: int = 0,
        over_budget: bool | None = None,
    ) -> FrameSample:
        """Record one frame interval expressed in seconds."""

        seconds = float(delta_seconds)
        if not math.isfinite(seconds) or seconds < 0.0:
            raise ValueError(
                "delta_seconds must be a finite number greater than or equal to 0"
            )
        return self.record(
            seconds * 1000.0,
            dropped_frames=dropped_frames,
            over_budget=over_budget,
        )

    def snapshot(self) -> TimingSnapshot:
        """Compute rolling-window and cumulative metrics."""

        samples = list(self._samples)
        window_frames = len(samples)
        if window_frames == 0:
            avg_ms = 0.0
            p50_ms = 0.0
            p95_ms = 0.0
            p99_ms = 0.0
            min_ms = 0.0
            max_ms = 0.0
            jitter_ms = 0.0
            fps = 0.0
            window_over = 0
            window_dropped = 0
            window_ratio = 0.0
        else:
            deltas = [sample.delta_ms for sample in samples]
            ordered = sorted(deltas)
            avg_ms = math.fsum(deltas) / window_frames
            p50_ms = _percentile(ordered, 0.50)
            p95_ms = _percentile(ordered, 0.95)
            p99_ms = _percentile(ordered, 0.99)
            min_ms = ordered[0]
            max_ms = ordered[-1]
            if window_frames > 1:
                variance = math.fsum((delta - avg_ms) ** 2 for delta in deltas) / window_frames
                jitter_ms = math.sqrt(max(0.0, variance))
            else:
                jitter_ms = 0.0
            fps = 1000.0 / avg_ms if avg_ms > 0.0 else 0.0
            window_over = sum(1 for sample in samples if sample.over_budget)
            window_dropped = sum(sample.dropped_frames for sample in samples)
            window_ratio = window_over / window_frames

        cumulative_ratio = (
            self._total_over_budget_frames / self._total_frames
            if self._total_frames
            else 0.0
        )
        return TimingSnapshot(
            frames=self._total_frames,
            window_frames=window_frames,
            budget_ms=self._budget_ms,
            avg_ms=avg_ms,
            p50_ms=p50_ms,
            p95_ms=p95_ms,
            p99_ms=p99_ms,
            min_ms=min_ms,
            max_ms=max_ms,
            jitter_ms=jitter_ms,
            fps=fps,
            over_budget_frames=self._total_over_budget_frames,
            over_budget_ratio=cumulative_ratio,
            dropped_frames=self._total_dropped_frames,
            window_over_budget_frames=window_over,
            window_over_budget_ratio=window_ratio,
            window_dropped_frames=window_dropped,
            total_elapsed_ms=self._total_elapsed_ms,
        )

    def reset(self) -> None:
        """Clear samples and cumulative counters while keeping configuration."""

        self._samples.clear()
        self._total_frames = 0
        self._total_elapsed_ms = 0.0
        self._total_over_budget_frames = 0
        self._total_dropped_frames = 0
