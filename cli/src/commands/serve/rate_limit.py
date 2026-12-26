"""Token-bucket rate limiting for the serve HTTP API."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Dict, Optional, Tuple

from .config import RateLimitConfig


@dataclass(frozen=True)
class RateLimitDecision:
    allowed: bool
    limit: int
    remaining: int
    reset_after: float
    retry_after: float
    burst: int = 0
    key: str = ""

    def headers(self, *, now: Optional[float] = None) -> Dict[str, str]:
        """Return standard X-RateLimit-* headers plus Retry-After when blocked."""
        current = time.time() if now is None else now
        headers = {
            "X-RateLimit-Limit": str(self.limit),
            "X-RateLimit-Remaining": str(max(0, self.remaining)),
            "X-RateLimit-Reset": str(int(current + max(0.0, self.reset_after)) + 1),
        }
        if not self.allowed:
            headers["Retry-After"] = str(max(1, int(self.retry_after + 0.999)))
        return headers


@dataclass
class _Bucket:
    tokens: float
    last_refill: float = field(default_factory=time.monotonic)
    last_seen: float = field(default_factory=time.monotonic)


class RateLimiter:
    """Thread-safe per-client token bucket.

    ``limit`` tokens are replenished per ``window_seconds``; ``burst`` (or
    ``limit`` when unset) is the bucket capacity.  Disabled configurations
    always allow the request.
    """

    def __init__(self, config: RateLimitConfig, *, max_buckets: int = 10_000) -> None:
        self.config = config
        self.max_buckets = max(1, int(max_buckets))
        self._buckets: Dict[str, _Bucket] = {}
        self._lock = threading.Lock()
        self._checks = 0

    @property
    def enabled(self) -> bool:
        return self.config.enabled

    @property
    def rate_per_second(self) -> float:
        if self.config.window_seconds <= 0:
            return float(self.config.limit)
        return float(self.config.limit) / float(self.config.window_seconds)

    @property
    def capacity(self) -> float:
        return float(self.config.capacity)

    def check(self, key: str, *, now: Optional[float] = None) -> RateLimitDecision:
        """Consume one token for ``key`` if available."""
        if not self.config.enabled:
            limit = max(0, int(self.config.limit))
            return RateLimitDecision(
                allowed=True,
                limit=limit,
                remaining=limit,
                reset_after=0.0,
                retry_after=0.0,
                burst=self.config.capacity,
                key=key,
            )
        current = time.monotonic() if now is None else float(now)
        capacity = self.capacity
        rate = self.rate_per_second
        with self._lock:
            self._checks += 1
            if self._checks % 256 == 0:
                self._cleanup(current)
            bucket = self._buckets.get(key)
            if bucket is None:
                bucket = _Bucket(tokens=capacity, last_refill=current, last_seen=current)
                if len(self._buckets) >= self.max_buckets:
                    self._evict_one(current)
                self._buckets[key] = bucket
            else:
                elapsed = max(0.0, current - bucket.last_refill)
                if elapsed > 0:
                    bucket.tokens = min(capacity, bucket.tokens + elapsed * rate)
                    bucket.last_refill = current
                bucket.last_seen = current

            if bucket.tokens >= 1.0 - 1e-12:
                bucket.tokens = max(0.0, bucket.tokens - 1.0)
                remaining = int(bucket.tokens + 1e-9)
                # Time until the bucket is full again.
                reset_after = (capacity - bucket.tokens) / rate if rate > 0 else 0.0
                return RateLimitDecision(
                    allowed=True,
                    limit=self.config.limit,
                    remaining=remaining,
                    reset_after=reset_after,
                    retry_after=0.0,
                    burst=self.config.capacity,
                    key=key,
                )
            missing = max(0.0, 1.0 - bucket.tokens)
            retry_after = missing / rate if rate > 0 else float(self.config.window_seconds)
            reset_after = max(0.0, capacity - bucket.tokens) / rate if rate > 0 else retry_after
            return RateLimitDecision(
                allowed=False,
                limit=self.config.limit,
                remaining=0,
                reset_after=reset_after,
                retry_after=retry_after,
                burst=self.config.capacity,
                key=key,
            )

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()

    def _cleanup(self, now: float) -> None:
        idle_limit = max(300.0, float(self.config.window_seconds) * 4.0)
        stale = [
            key
            for key, bucket in self._buckets.items()
            if now - bucket.last_seen > idle_limit and bucket.tokens >= self.capacity - 1e-9
        ]
        for key in stale:
            self._buckets.pop(key, None)

    def _evict_one(self, now: float) -> None:
        if not self._buckets:
            return
        # Prefer evicting the oldest idle bucket; otherwise evict the least
        # recently seen bucket so active clients keep their state.
        oldest_key: Optional[str] = None
        oldest_seen: Tuple[float, str] | None = None
        for key, bucket in self._buckets.items():
            marker = (bucket.last_seen, key)
            if oldest_seen is None or marker < (oldest_seen[0], oldest_seen[1]):
                oldest_seen = marker
                oldest_key = key
        if oldest_key is not None:
            self._buckets.pop(oldest_key, None)


__all__ = ["RateLimitDecision", "RateLimiter"]
