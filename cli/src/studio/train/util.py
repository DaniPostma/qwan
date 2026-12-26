"""Formatting, deterministic RNG, and summary recomputation helpers."""

from __future__ import annotations

import json
import math
import time
from datetime import datetime, timezone
from typing import Any, Callable

from .models import (
    MetricPoint,
    MetricSeries,
    RunSummary,
    TrainConfig,
    TrainRunState,
    _json_number,
    series_color,
)


class DeterministicRNG:
    """Portable mulberry32 PRNG matching the Run 1 Studio TypeScript generator.

    Using our own PRNG keeps demo traces byte-for-byte repeatable across Python
    versions and platforms (unlike ``random.Random`` whose internals may vary).
    """

    def __init__(self, seed: int) -> None:
        self.state = int(seed) & 0xFFFFFFFF

    def random(self) -> float:
        self.state = (self.state + 0x6D2B79F5) & 0xFFFFFFFF
        t = self.state
        t = ((t ^ (t >> 15)) * (t | 1)) & 0xFFFFFFFF
        t = (t ^ (t + (((t ^ (t >> 7)) * (t | 61)) & 0xFFFFFFFF))) & 0xFFFFFFFF
        return ((t ^ (t >> 14)) & 0xFFFFFFFF) / 4294967296.0

    __call__ = random

    def uniform(self, low: float = 0.0, high: float = 1.0) -> float:
        return low + (high - low) * self.random()

    def randint(self, low: int, high: int) -> int:
        if high <= low:
            return low
        return low + int(self.random() * (high - low + 1))


def make_rng(seed: int) -> DeterministicRNG:
    return DeterministicRNG(seed)


def gaussian(rng: Callable[[], float]) -> float:
    """Box-Muller normal sample from a uniform [0,1) callable."""
    u = 0.0
    v = 0.0
    while u == 0.0:
        u = rng()
    while v == 0.0:
        v = rng()
    return math.sqrt(-2.0 * math.log(u)) * math.cos(2.0 * math.pi * v)


def clamp(value: float, low: float, high: float) -> float:
    if value < low:
        return low
    if value > high:
        return high
    return value


def lr_at_step(config: TrainConfig | Any, step: float) -> float:
    """Warmup + cosine decay schedule shared by demo traces and controls."""
    if isinstance(config, dict):
        lr = float(config.get("learning_rate", 3e-3))
        min_lr = float(config.get("min_learning_rate", 1e-4))
        warmup = float(config.get("warmup_steps", 100))
        total = float(config.get("total_steps", 2000))
    else:
        lr = float(config.learning_rate)
        min_lr = float(config.min_learning_rate)
        warmup = float(config.warmup_steps)
        total = float(config.total_steps)
    if step <= 0:
        return 0.0 if warmup > 0 else lr
    if warmup > 0 and step < warmup:
        return lr * step / warmup
    decay_steps = max(1.0, total - warmup)
    t = clamp((step - warmup) / decay_steps, 0.0, 1.0)
    cosine = 0.5 * (1.0 + math.cos(math.pi * t))
    return min_lr + (lr - min_lr) * cosine


def push_point(series: MetricSeries, point: MetricPoint) -> None:
    """Insert/replace a point keeping points sorted by step (idempotent)."""
    pts = series.points
    if points_contain_step(pts, point.step):
        for i, existing in enumerate(pts):
            if existing.step == point.step:
                pts[i] = point
                return
    if not pts or point.step > pts[-1].step:
        pts.append(point)
        return
    lo = 0
    hi = len(pts)
    while lo < hi:
        mid = (lo + hi) // 2
        if pts[mid].step < point.step:
            lo = mid + 1
        else:
            hi = mid
    pts.insert(lo, point)


def points_contain_step(points: list[MetricPoint], step: int) -> bool:
    lo = 0
    hi = len(points)
    while lo < hi:
        mid = (lo + hi) // 2
        if points[mid].step < step:
            lo = mid + 1
        else:
            hi = mid
    return lo < len(points) and points[lo].step == step


def recompute_summary(run: TrainRunState) -> None:
    """Recompute headline metrics derived from a run's series."""
    summary = run.summary
    train_loss = run.series_for("loss", "train")
    val_loss = run.series_for("loss", "val")
    lr_series = run.series_for("lr")
    grad_series = run.series_for("grad_norm")
    tps_series = run.series_for("tokens_per_sec")

    last_train = train_loss.points[-1] if train_loss and train_loss.points else None
    last_lr = lr_series.points[-1] if lr_series and lr_series.points else None
    last_grad = grad_series.points[-1] if grad_series and grad_series.points else None
    last_tps = tps_series.points[-1] if tps_series and tps_series.points else None

    summary.loss = last_train.value if last_train and math.isfinite(last_train.value) else None
    if last_lr is not None and math.isfinite(last_lr.value):
        summary.learning_rate = last_lr.value
    summary.grad_norm = last_grad.value if last_grad and math.isfinite(last_grad.value) else None
    if last_tps is not None and math.isfinite(last_tps.value):
        summary.tokens_per_sec = last_tps.value

    if val_loss and val_loss.points:
        best: MetricPoint | None = None
        for point in val_loss.points:
            if not math.isfinite(point.value):
                continue
            if best is None or point.value < best.value:
                best = point
        if best is not None:
            summary.best_loss = best.value
            summary.best_step = best.step

    if last_train is not None:
        summary.current_step = max(summary.current_step, last_train.step)
        summary.epoch = max(summary.epoch, last_train.epoch)
    cfg = run.config
    if cfg.total_steps > 0:
        summary.total_steps = cfg.total_steps
        summary.progress = clamp((summary.current_step / cfg.total_steps) * 100.0, 0.0, 100.0)
    summary.total_epochs = cfg.total_epochs
    summary.tokens_seen = summary.current_step * cfg.batch_size * cfg.seq_len

    if run.status == "running" and summary.tokens_per_sec and summary.tokens_per_sec > 0:
        remaining_tokens = max(0, summary.total_steps - summary.current_step) * cfg.batch_size * cfg.seq_len
        summary.eta_ms = int((remaining_tokens / summary.tokens_per_sec) * 1000)
    elif run.status == "completed":
        summary.eta_ms = 0
        summary.progress = 100.0
    else:
        summary.eta_ms = None

    if not run.sparkline and train_loss:
        run.sparkline = [p.value for p in train_loss.points[-24:]]


def default_series(run_id: str) -> list[MetricSeries]:
    return [
        MetricSeries(f"{run_id}:loss:train", "Train loss", "loss", "train", series_color("loss", "train")),
        MetricSeries(f"{run_id}:loss:val", "Validation loss", "loss", "val", series_color("loss", "val")),
        MetricSeries(f"{run_id}:lr", "Learning rate", "lr", None, series_color("lr")),
        MetricSeries(f"{run_id}:grad_norm", "Grad norm", "grad_norm", None, series_color("grad_norm")),
        MetricSeries(f"{run_id}:tokens_per_sec", "Tokens / s", "tokens_per_sec", None, series_color("tokens_per_sec")),
    ]


# ---------------------------------------------------------------------------
# Formatting helpers
# ---------------------------------------------------------------------------

DASH = "\u2014"


def fmt_number(value: float | None, digits: int = 4) -> str:
    if value is None:
        return DASH
    try:
        number = float(value)
    except (TypeError, ValueError):
        return DASH
    if math.isnan(number):
        return "NaN"
    if math.isinf(number):
        return "\u221e" if number > 0 else "-\u221e"
    absolute = abs(number)
    if absolute == 0:
        return "0"
    if absolute >= 1e6 or absolute < 1e-4:
        return f"{number:.{max(1, digits - 2)}e}"
    return f"{number:.{digits}f}"


def fmt_lr(value: float | None) -> str:
    if value is None:
        return DASH
    try:
        number = float(value)
    except (TypeError, ValueError):
        return DASH
    if not math.isfinite(number):
        return fmt_number(number)
    return f"{number:.2e}"


def fmt_int(value: float | None) -> str:
    if value is None:
        return DASH
    try:
        number = float(value)
    except (TypeError, ValueError):
        return DASH
    if not math.isfinite(number):
        return DASH
    return f"{int(round(number)):,}"


def fmt_percent(value: float | None, digits: int = 1) -> str:
    if value is None:
        return DASH
    try:
        number = float(value)
    except (TypeError, ValueError):
        return DASH
    if not math.isfinite(number):
        return DASH
    return f"{number:.{digits}f}%"


def fmt_bytes(value: float | None) -> str:
    if value is None:
        return DASH
    try:
        number = float(value)
    except (TypeError, ValueError):
        return DASH
    if not math.isfinite(number):
        return DASH
    units = ["B", "KiB", "MiB", "GiB", "TiB"]
    n = abs(number)
    unit = 0
    while n >= 1024 and unit < len(units) - 1:
        n /= 1024.0
        unit += 1
    sign = "-" if number < 0 else ""
    if unit == 0:
        return f"{sign}{round(n)} {units[unit]}"
    digits = 0 if n >= 100 else 1 if n >= 10 else 2
    return f"{sign}{n:.{digits}f} {units[unit]}"


def fmt_duration(ms: float | None) -> str:
    if ms is None:
        return DASH
    try:
        number = float(ms)
    except (TypeError, ValueError):
        return DASH
    if not math.isfinite(number) or number < 0:
        return DASH
    total_sec = int(number // 1000)
    hours = total_sec // 3600
    minutes = (total_sec % 3600) // 60
    seconds = total_sec % 60
    if hours > 0:
        return f"{hours}h {minutes:02d}m"
    if minutes > 0:
        return f"{minutes}m {seconds:02d}s"
    if total_sec > 0:
        return f"{seconds}s"
    return f"{int(number)}ms"


def fmt_clock(unix_ms: int | None) -> str:
    if not unix_ms:
        return DASH
    try:
        dt = datetime.fromtimestamp(unix_ms / 1000.0, tz=timezone.utc).astimezone()
    except (OverflowError, OSError, ValueError):
        return DASH
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def fmt_short_clock(unix_ms: int | None) -> str:
    if not unix_ms:
        return DASH
    try:
        dt = datetime.fromtimestamp(unix_ms / 1000.0, tz=timezone.utc).astimezone()
    except (OverflowError, OSError, ValueError):
        return DASH
    return dt.strftime("%H:%M:%S")


def fmt_signed(value: float | None, digits: int = 4) -> str:
    if value is None:
        return DASH
    try:
        number = float(value)
    except (TypeError, ValueError):
        return DASH
    if not math.isfinite(number):
        return fmt_number(number, digits)
    sign = "+" if number > 0 else ""
    if abs(number) != 0 and (abs(number) >= 1e6 or abs(number) < 10 ** (-digits)):
        return f"{sign}{number:.{max(1, digits - 2)}e}"
    return f"{sign}{number:.{digits}f}"


def truncate(text: str, width: int, ellipsis: str = "\u2026") -> str:
    if width <= 0:
        return ""
    if len(text) <= width:
        return text
    if width <= len(ellipsis):
        return text[:width]
    return text[: width - len(ellipsis)] + ellipsis


def fit(text: str, width: int, align: str = "left") -> str:
    text = truncate(text, width)
    if align == "right":
        return text.rjust(width)
    if align == "center":
        return text.center(width)
    return text.ljust(width)


def json_safe(value: Any) -> Any:
    """Recursively replace non-finite floats with None for strict JSON."""
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {str(k): json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(v) for v in value]
    if hasattr(value, "to_dict"):
        return json_safe(value.to_dict())
    return value


def dumps_strict(value: Any, *, indent: int | None = 2) -> str:
    return json.dumps(json_safe(value), indent=indent, sort_keys=False, allow_nan=False)


def now_iso(timestamp_ms: int | None = None) -> str:
    ms = timestamp_ms if timestamp_ms is not None else int(time.time() * 1000)
    dt = datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{int(ms % 1000):03d}Z"
