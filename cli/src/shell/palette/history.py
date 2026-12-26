"""Recent command history and usage/frecency ranking for the palette.

The history is intentionally pure-stdlib and persistence is opt-in: pass a
``Path`` to ``CommandHistory`` to enable JSON load/save, otherwise everything
stays in memory. All timestamps are injectable for deterministic tests/CI.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

__all__ = ["HistoryEntry", "CommandHistory"]

_SCHEMA_VERSION = 1


@dataclass
class HistoryEntry:
    name: str
    count: int = 0
    successes: int = 0
    failures: int = 0
    first_used: float = 0.0
    last_used: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "count": self.count,
            "successes": self.successes,
            "failures": self.failures,
            "first_used": self.first_used,
            "last_used": self.last_used,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "HistoryEntry | None":
        try:
            name = str(data["name"]).strip()
            if not name:
                return None
            count = max(0, int(data.get("count", 0)))
            successes = max(0, int(data.get("successes", count)))
            failures = max(0, int(data.get("failures", 0)))
            first_used = float(data.get("first_used", 0.0))
            last_used = float(data.get("last_used", first_used))
            if count == 0 and successes == 0 and failures == 0:
                return None
            return cls(
                name=name,
                count=count,
                successes=successes,
                failures=failures,
                first_used=first_used,
                last_used=last_used,
            )
        except (KeyError, TypeError, ValueError):
            return None


class CommandHistory:
    """Tracks recency/frequency and produces bounded ranking boosts.

    Frecency combines:

    * exponentially decayed usage count (half-life default 7 days),
    * a short-term recency bonus (last 5 minutes),
    * raw frequency saturation (10 uses -> full credit).

    The resulting boost is in ``[0, max_boost]`` (default 18 points), which is
    added to fuzzy match scores by the registry.
    """

    def __init__(
        self,
        path: str | os.PathLike[str] | None = None,
        *,
        max_entries: int = 200,
        half_life_seconds: float = 7 * 24 * 3600.0,
        recent_window_seconds: float = 300.0,
        max_boost: float = 18.0,
        clock: Callable[[], float] | None = None,
        autosave: bool = False,
    ) -> None:
        self.path = Path(path).expanduser() if path is not None else None
        self.max_entries = max(1, int(max_entries))
        self.half_life_seconds = max(1.0, float(half_life_seconds))
        self.recent_window_seconds = max(1.0, float(recent_window_seconds))
        self.max_boost = max(0.0, float(max_boost))
        self._clock = clock or time.time
        self._autosave = bool(autosave)
        self._lock = threading.RLock()
        self._entries: dict[str, HistoryEntry] = {}
        self._recent: list[tuple[str, float]] = []
        if self.path is not None and self.path.exists():
            self.load()

    # ------------------------------------------------------------------ core
    def now(self) -> float:
        try:
            return float(self._clock())
        except Exception:
            return time.time()

    def record(
        self,
        name: str,
        *,
        timestamp: float | None = None,
        success: bool = True,
    ) -> HistoryEntry:
        key = str(name).strip()
        if not key:
            raise ValueError("command name must not be empty")
        ts = float(timestamp) if timestamp is not None else self.now()
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                entry = HistoryEntry(
                    name=key,
                    count=0,
                    successes=0,
                    failures=0,
                    first_used=ts,
                    last_used=ts,
                )
                self._entries[key] = entry
            entry.count += 1
            if success:
                entry.successes += 1
            else:
                entry.failures += 1
            entry.first_used = min(entry.first_used or ts, ts)
            entry.last_used = max(entry.last_used, ts)
            self._recent.append((key, ts))
            # Keep only a bounded recent ring; entry-level pruning happens below.
            max_ring = max(32, self.max_entries * 2)
            if len(self._recent) > max_ring:
                self._recent = self._recent[-max_ring:]
            self._prune_locked()
            if self._autosave:
                self._save_locked()
            return entry

    def record_result(self, name: str, *, success: bool, timestamp: float | None = None) -> HistoryEntry:
        return self.record(name, timestamp=timestamp, success=success)

    def get(self, name: str) -> HistoryEntry | None:
        with self._lock:
            return self._entries.get(str(name).strip())

    def count(self, name: str) -> int:
        entry = self.get(name)
        return entry.count if entry is not None else 0

    def recent_names(self, limit: int = 10) -> tuple[str, ...]:
        with self._lock:
            order: list[str] = []
            seen: set[str] = set()
            for name, _ts in reversed(self._recent):
                if name in seen:
                    continue
                # Only include names that still have history entries.
                if name not in self._entries:
                    continue
                seen.add(name)
                order.append(name)
                if len(order) >= max(0, limit):
                    break
            return tuple(order)

    def recent_entries(self, limit: int = 10) -> tuple[HistoryEntry, ...]:
        names = self.recent_names(limit)
        with self._lock:
            return tuple(self._entries[n] for n in names if n in self._entries)

    def frecency(self, name: str, *, now: float | None = None) -> float:
        """Raw decaying usage weight for *name* (0 if unknown)."""
        current = self.now() if now is None else float(now)
        with self._lock:
            entry = self._entries.get(str(name).strip())
            if entry is None or entry.count <= 0:
                return 0.0
            age = max(0.0, current - entry.last_used)
            decayed = entry.count * (0.5 ** (age / self.half_life_seconds))
            recent_age = current - entry.last_used
            recent_bonus = 0.0
            if -self.recent_window_seconds <= recent_age <= self.recent_window_seconds:
                # Timeline is roughly linear within the recent window.
                recency_factor = max(0.0, 1.0 - max(0.0, recent_age) / self.recent_window_seconds)
                recent_bonus = 0.75 * recency_factor
            # Slight penalty for repeatedly failing commands.
            attempts = entry.successes + entry.failures
            success_ratio = (entry.successes / attempts) if attempts > 0 else 1.0
            reliability = 0.6 + 0.4 * success_ratio
            return max(0.0, (decayed + recent_bonus) * reliability)

    def normalized_frecency(self, name: str, *, now: float | None = None) -> float:
        raw = self.frecency(name, now=now)
        if raw <= 0:
            return 0.0
        # Saturating transform keeps old power-users from drowning fuzzy quality.
        return raw / (raw + 1.5)

    def boost(self, name: str, *, now: float | None = None) -> float:
        """Ranking bonus in ``[0, max_boost]`` for registry search."""
        current = self.now() if now is None else float(now)
        return self.max_boost * self.normalized_frecency(name, now=current)

    def boosts(self, names: list[str] | tuple[str, ...], *, now: float | None = None) -> dict[str, float]:
        current = self.now() if now is None else float(now)
        return {name: self.boost(name, now=current) for name in names}

    def remove(self, name: str) -> bool:
        key = str(name).strip()
        with self._lock:
            removed = self._entries.pop(key, None) is not None
            self._recent = [(n, t) for n, t in self._recent if n != key]
            if removed and self._autosave:
                self._save_locked()
            return removed

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._recent.clear()
            if self._autosave:
                self._save_locked()

    def _prune_locked(self) -> None:
        if len(self._entries) <= self.max_entries:
            return
        ordered = sorted(self._entries.values(), key=lambda e: (e.last_used, e.name))
        drop = len(self._entries) - self.max_entries
        for entry in ordered[:drop]:
            self._entries.pop(entry.name, None)
            self._recent = [(n, t) for n, t in self._recent if n != entry.name]

    # ------------------------------------------------------------ persistence
    def to_dict(self) -> dict[str, Any]:
        with self._lock:
            return {
                "version": _SCHEMA_VERSION,
                "entries": [e.to_dict() for e in self._entries.values()],
                "recent": [{"name": n, "timestamp": t} for n, t in self._recent],
            }

    def load(self, path: str | os.PathLike[str] | None = None) -> bool:
        target = Path(path).expanduser() if path is not None else self.path
        if target is None or not target.exists():
            return False
        try:
            raw = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            return False
        if not isinstance(raw, dict):
            return False
        entries: dict[str, HistoryEntry] = {}
        raw_entries = raw.get("entries", [])
        if isinstance(raw_entries, list):
            for item in raw_entries:
                if not isinstance(item, dict):
                    continue
                entry = HistoryEntry.from_dict(item)
                if entry is not None:
                    entries[entry.name] = entry
        recent: list[tuple[str, float]] = []
        raw_recent = raw.get("recent", [])
        if isinstance(raw_recent, list):
            for item in raw_recent:
                if not isinstance(item, dict):
                    continue
                try:
                    name = str(item.get("name", "")).strip()
                    ts = float(item.get("timestamp", 0.0))
                except (TypeError, ValueError):
                    continue
                if name and name in entries:
                    recent.append((name, ts))
        with self._lock:
            self._entries = entries
            self._recent = recent[-max(32, self.max_entries * 2) :]
            self._prune_locked()
        return True

    def save(self, path: str | os.PathLike[str] | None = None) -> bool:
        with self._lock:
            return self._save_locked(path)

    def _save_locked(self, path: str | os.PathLike[str] | None = None) -> bool:
        target = Path(path).expanduser() if path is not None else self.path
        if target is None:
            return False
        payload = json.dumps(self.to_dict(), indent=2, sort_keys=True) + "\n"
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(
                prefix=f".{target.name}.",
                suffix=".tmp",
                dir=str(target.parent),
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    handle.write(payload)
                    handle.flush()
                    try:
                        os.fsync(handle.fileno())
                    except OSError:
                        pass
                os.replace(tmp_name, target)
            except Exception:
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
                raise
            return True
        except OSError:
            return False

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)
