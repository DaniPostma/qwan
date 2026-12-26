"""Small thread-safe TTL/LRU caches used by shell completion."""

from __future__ import annotations

import hashlib
import json
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, Generic, Hashable, TypeVar

T = TypeVar("T")


@dataclass
class CacheStats:
    hits: int = 0
    misses: int = 0
    evictions: int = 0
    expired: int = 0
    size: int = 0


class TTLCache(Generic[T]):
    """Bounded mapping with per-entry expiry and optional version invalidation."""

    def __init__(self, *, maxsize: int = 256, ttl: float = 5.0) -> None:
        self.maxsize = max(1, int(maxsize))
        self.ttl = max(0.0, float(ttl))
        self._data: "OrderedDict[Hashable, tuple[float, T]]" = OrderedDict()
        self._lock = threading.RLock()
        self._version = 0
        self._stats = CacheStats()

    def _now(self) -> float:
        return time.monotonic()

    def _expired(self, expires_at: float, now: float) -> bool:
        return expires_at <= now

    def get(self, key: Hashable) -> T | None:
        with self._lock:
            item = self._data.get(key)
            if item is None:
                self._stats.misses += 1
                return None
            expires_at, value = item
            if self._expired(expires_at, self._now()):
                del self._data[key]
                self._stats.expired += 1
                self._stats.misses += 1
                return None
            self._data.move_to_end(key)
            self._stats.hits += 1
            return value

    def set(self, key: Hashable, value: T, *, ttl: float | None = None) -> None:
        lifetime = self.ttl if ttl is None else max(0.0, float(ttl))
        if lifetime == 0.0:
            return
        with self._lock:
            now = self._now()
            self._data[key] = (now + lifetime, value)
            self._data.move_to_end(key)
            while len(self._data) > self.maxsize:
                self._data.popitem(last=False)
                self._stats.evictions += 1
            self._stats.size = len(self._data)

    def get_or_set(self, key: Hashable, factory: Any, *, ttl: float | None = None) -> T:
        cached = self.get(key)
        if cached is not None:
            return cached
        value = factory()
        self.set(key, value, ttl=ttl)
        return value

    def delete(self, key: Hashable) -> bool:
        with self._lock:
            existed = key in self._data
            self._data.pop(key, None)
            self._stats.size = len(self._data)
            return existed

    def clear(self) -> None:
        with self._lock:
            self._data.clear()
            self._stats.size = 0
            self._version += 1

    def invalidate_by_tag(self, tag: str) -> int:
        """Delete entries whose key contains ``tag`` as a tuple component or string prefix."""
        removed = 0
        with self._lock:
            keys = list(self._data.keys())
            for key in keys:
                if self._key_has_tag(key, tag):
                    del self._data[key]
                    removed += 1
            self._stats.evictions += removed
            self._stats.size = len(self._data)
            if removed:
                self._version += 1
        return removed

    @staticmethod
    def _key_has_tag(key: Hashable, tag: str) -> bool:
        if isinstance(key, tuple):
            return any(part == tag for part in key)
        return str(key) == tag or str(key).startswith(tag + ":")

    def stats(self) -> CacheStats:
        with self._lock:
            return CacheStats(
                hits=self._stats.hits,
                misses=self._stats.misses,
                evictions=self._stats.evictions,
                expired=self._stats.expired,
                size=len(self._data),
            )

    def __len__(self) -> int:
        with self._lock:
            return len(self._data)


class CompletionCache:
    """Layered cache for completion specs and dynamic candidate lists."""

    def __init__(
        self,
        *,
        spec_maxsize: int = 32,
        provider_maxsize: int = 256,
        provider_ttl: float = 2.0,
        spec_ttl: float = 300.0,
    ) -> None:
        self.specs: TTLCache[Any] = TTLCache(maxsize=spec_maxsize, ttl=spec_ttl)
        self.providers: TTLCache[list[Any]] = TTLCache(
            maxsize=provider_maxsize, ttl=provider_ttl
        )
        self.responses: TTLCache[list[Any]] = TTLCache(
            maxsize=provider_maxsize, ttl=provider_ttl
        )

    def provider_key(
        self,
        kind: str,
        prefix: str,
        cwd: str,
        *,
        version: str = "",
        extra: Any = None,
    ) -> tuple[Any, ...]:
        return ("provider", kind, prefix, cwd, version, extra)

    def clear(self) -> None:
        self.specs.clear()
        self.providers.clear()
        self.responses.clear()

    def invalidate(self, tag: str) -> int:
        return (
            self.specs.invalidate_by_tag(tag)
            + self.providers.invalidate_by_tag(tag)
            + self.responses.invalidate_by_tag(tag)
        )

    def stats(self) -> dict[str, CacheStats]:
        return {
            "specs": self.specs.stats(),
            "providers": self.providers.stats(),
            "responses": self.responses.stats(),
        }


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def digest_spec(spec: Any) -> str:
    try:
        payload = spec.to_dict()
    except Exception:
        payload = spec
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


DEFAULT_CACHE = CompletionCache()
