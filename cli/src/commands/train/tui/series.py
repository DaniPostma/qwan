"""Pluggable time-series storage for the dashboard charts.

``SeriesStore`` is intentionally independent from Textual and from the demo
feed. A native trainer can write directly into the same store (thread-safe) or
emit metric events through a feed; charts only ever read from this interface.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from typing import Deque, Dict, Iterable, List, Optional, Sequence, Tuple

from .models import (
    DEFAULT_SERIES,
    MetricPoint,
    SeriesSpec,
    default_series_spec,
    normalize_metric_key,
)


class SeriesStore:
    """Bounded, thread-safe store of metric time series.

    Parameters
    ----------
    max_points:
        Maximum number of points retained per series (oldest dropped first).
    specs:
        Optional initial series metadata.
    """

    def __init__(
        self,
        max_points: int = 600,
        specs: Optional[Iterable[SeriesSpec]] = None,
    ) -> None:
        self.max_points = max(2, int(max_points))
        self._lock = threading.RLock()
        self._specs: Dict[str, SeriesSpec] = {}
        self._data: Dict[str, Deque[MetricPoint]] = {}
        initial = list(DEFAULT_SERIES) if specs is None else list(specs)
        for spec in initial:
            self.register(spec)

    # -- metadata ---------------------------------------------------------
    def register(self, spec: SeriesSpec, *, replace: bool = False) -> SeriesSpec:
        """Register (or ignore an existing) series specification."""
        key = normalize_metric_key(spec.key)
        with self._lock:
            existing = self._specs.get(key)
            if existing is not None and not replace:
                return existing
            if key != spec.key:
                spec = SeriesSpec(
                    key=key,
                    label=spec.label,
                    unit=spec.unit,
                    color_token=spec.color_token,
                    log_scale=spec.log_scale,
                    min_value=spec.min_value,
                    max_value=spec.max_value,
                )
            self._specs[key] = spec
            self._data.setdefault(key, deque(maxlen=self.max_points))
            return spec

    def spec(self, key: str) -> SeriesSpec:
        key = normalize_metric_key(key)
        with self._lock:
            existing = self._specs.get(key)
            if existing is not None:
                return existing
            inferred = default_series_spec(key)
            self.register(inferred)
            return self._specs[key]

    def specs(self) -> List[SeriesSpec]:
        with self._lock:
            return list(self._specs.values())

    def keys(self) -> List[str]:
        with self._lock:
            return list(self._data.keys())

    def has_data(self, key: str) -> bool:
        key = normalize_metric_key(key)
        with self._lock:
            return bool(self._data.get(key))

    # -- writes -----------------------------------------------------------
    def append(
        self,
        key: str,
        value: float,
        *,
        step: Optional[int] = None,
        epoch: Optional[float] = None,
        timestamp: Optional[float] = None,
        split: Optional[str] = None,
    ) -> MetricPoint:
        """Append a scalar observation, auto-registering unknown keys."""
        key = normalize_metric_key(key)
        with self._lock:
            if key not in self._specs:
                self.register(default_series_spec(key))
            series = self._data.setdefault(key, deque(maxlen=self.max_points))
            if step is None:
                if series:
                    step = series[-1].step + 1
                else:
                    step = 0
            point = MetricPoint(
                step=int(step),
                value=float(value),
                timestamp=float(timestamp) if timestamp is not None else time.time(),
                epoch=epoch,
                split=split,
            )
            series.append(point)
            return point

    def append_point(self, key: str, point: MetricPoint) -> MetricPoint:
        key = normalize_metric_key(key)
        with self._lock:
            if key not in self._specs:
                self.register(default_series_spec(key))
            self._data.setdefault(key, deque(maxlen=self.max_points)).append(point)
            return point

    def extend(self, key: str, points: Iterable[MetricPoint]) -> int:
        key = normalize_metric_key(key)
        count = 0
        with self._lock:
            if key not in self._specs:
                self.register(default_series_spec(key))
            series = self._data.setdefault(key, deque(maxlen=self.max_points))
            for point in points:
                series.append(point)
                count += 1
        return count

    def clear(self, key: Optional[str] = None) -> None:
        with self._lock:
            if key is None:
                for series in self._data.values():
                    series.clear()
                return
            normalized = normalize_metric_key(key)
            series = self._data.get(normalized)
            if series is not None:
                series.clear()

    # -- reads ------------------------------------------------------------
    def points(self, key: str) -> List[MetricPoint]:
        key = normalize_metric_key(key)
        with self._lock:
            return list(self._data.get(key, ()))

    def latest(self, key: str) -> Optional[MetricPoint]:
        key = normalize_metric_key(key)
        with self._lock:
            series = self._data.get(key)
            return series[-1] if series else None

    def latest_value(self, key: str) -> Optional[float]:
        point = self.latest(key)
        return point.value if point is not None else None

    def min_max(self, key: str) -> Tuple[Optional[float], Optional[float]]:
        values = [p.value for p in self.points(key)]
        if not values:
            return None, None
        return min(values), max(values)

    def step_range(self, keys: Sequence[str]) -> Tuple[Optional[int], Optional[int]]:
        steps: List[int] = []
        with self._lock:
            for key in keys:
                series = self._data.get(normalize_metric_key(key))
                if series:
                    steps.append(series[0].step)
                    steps.append(series[-1].step)
        if not steps:
            return None, None
        return min(steps), max(steps)

    def snapshot(self) -> Dict[str, List[MetricPoint]]:
        with self._lock:
            return {key: list(points) for key, points in self._data.items()}


__all__ = ["SeriesStore"]
