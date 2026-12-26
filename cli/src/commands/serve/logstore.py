"""In-memory request log store used by the live TUI and diagnostics."""

from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Deque, Dict, Iterable, List, Optional


def utc_now_iso(timestamp: Optional[float] = None) -> str:
    value = time.time() if timestamp is None else timestamp
    return datetime.fromtimestamp(value, tz=timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


@dataclass
class RequestLogEntry:
    """One completed HTTP request."""

    seq: int
    timestamp: str
    timestamp_unix: float
    request_id: str
    method: str
    path: str
    query: str
    route: str
    status: int
    duration_ms: float
    client: str
    bytes_in: int
    bytes_out: int
    outcome: str
    error: Optional[str] = None
    user_agent: Optional[str] = None
    rate_limited: bool = False
    model: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, separators=(",", ":"))

    def format_plain(self) -> str:
        target = self.path + (f"?{self.query}" if self.query else "")
        status = f"{self.status:>3}"
        outcome = self.outcome or "-"
        error = f" error={self.error}" if self.error else ""
        return (
            f"{self.timestamp} {self.seq:>6} {self.method:<7} {status} "
            f"{self.duration_ms:8.2f}ms {self.client:<15} {target} "
            f"{outcome} in={self.bytes_in} out={self.bytes_out}{error}"
        )


class RequestLogStore:
    """Thread-safe bounded ring buffer of :class:`RequestLogEntry` records.

    Sequence numbers are monotonically increasing for the lifetime of the store.
    Clearing the store removes entries but does not reset sequence numbering.
    """

    def __init__(self, max_entries: int = 2000) -> None:
        if max_entries < 1:
            raise ValueError("max_entries must be >= 1")
        self.max_entries = int(max_entries)
        self._entries: Deque[RequestLogEntry] = deque(maxlen=self.max_entries)
        self._next_seq = 1
        self._lock = threading.Lock()
        self._cleared_at = 0.0

    def record(
        self,
        *,
        request_id: str,
        method: str,
        path: str,
        query: str,
        route: str,
        status: int,
        duration_ms: float,
        client: str,
        bytes_in: int = 0,
        bytes_out: int = 0,
        outcome: str = "",
        error: Optional[str] = None,
        user_agent: Optional[str] = None,
        rate_limited: bool = False,
        model: Optional[str] = None,
        timestamp: Optional[float] = None,
    ) -> RequestLogEntry:
        now = time.time() if timestamp is None else float(timestamp)
        with self._lock:
            seq = self._next_seq
            self._next_seq += 1
            entry = RequestLogEntry(
                seq=seq,
                timestamp=utc_now_iso(now),
                timestamp_unix=now,
                request_id=request_id,
                method=method.upper(),
                path=path,
                query=query,
                route=route,
                status=int(status),
                duration_ms=round(max(0.0, float(duration_ms)), 3),
                client=client,
                bytes_in=int(bytes_in),
                bytes_out=int(bytes_out),
                outcome=outcome,
                error=error,
                user_agent=user_agent,
                rate_limited=bool(rate_limited),
                model=model,
            )
            self._entries.append(entry)
            return entry

    def append(self, entry: RequestLogEntry) -> RequestLogEntry:
        """Append a pre-built entry, assigning a sequence if needed."""
        with self._lock:
            if entry.seq <= 0:
                entry.seq = self._next_seq
            if entry.seq >= self._next_seq:
                self._next_seq = entry.seq + 1
            if not entry.timestamp:
                entry.timestamp = utc_now_iso(entry.timestamp_unix)
            self._entries.append(entry)
            return entry

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._cleared_at = time.time()

    @property
    def last_clear_time(self) -> float:
        with self._lock:
            return self._cleared_at

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)

    def snapshot(
        self,
        *,
        limit: Optional[int] = None,
        since_seq: Optional[int] = None,
        method: Optional[str] = None,
        status: Optional[int] = None,
        status_class: Optional[int] = None,
        search: Optional[str] = None,
        outcome: Optional[str] = None,
    ) -> List[RequestLogEntry]:
        """Return matching entries in chronological (oldest-first) order."""
        with self._lock:
            entries = list(self._entries)
        result: List[RequestLogEntry] = []
        method_filter = method.upper() if method else None
        needle = search.lower() if search else None
        for entry in entries:
            if since_seq is not None and entry.seq <= since_seq:
                continue
            if method_filter and entry.method != method_filter:
                continue
            if status is not None and entry.status != int(status):
                continue
            if status_class is not None and entry.status // 100 != int(status_class):
                continue
            if outcome and entry.outcome != outcome:
                continue
            if needle:
                haystack = " ".join(
                    [
                        entry.method,
                        entry.path,
                        entry.query,
                        entry.request_id,
                        entry.client,
                        entry.outcome,
                        entry.error or "",
                        entry.user_agent or "",
                    ]
                ).lower()
                if needle not in haystack:
                    continue
            result.append(entry)
        if limit is not None and limit >= 0:
            result = result[-int(limit):] if limit else []
        return result

    def tail(self, count: int = 50, **filters: Any) -> List[RequestLogEntry]:
        return self.snapshot(limit=count, **filters)

    def stats(self) -> Dict[str, Any]:
        with self._lock:
            entries = list(self._entries)
            next_seq = self._next_seq
        status_counts: Dict[str, int] = {}
        outcome_counts: Dict[str, int] = {}
        total_ms = 0.0
        for entry in entries:
            key = str(entry.status)
            status_counts[key] = status_counts.get(key, 0) + 1
            outcome = entry.outcome or "unknown"
            outcome_counts[outcome] = outcome_counts.get(outcome, 0) + 1
            total_ms += entry.duration_ms
        return {
            "stored": len(entries),
            "capacity": self.max_entries,
            "next_seq": next_seq,
            "status_counts": status_counts,
            "outcome_counts": outcome_counts,
            "average_duration_ms": round(total_ms / len(entries), 3) if entries else 0.0,
        }

    def to_jsonl(self, entries: Optional[Iterable[RequestLogEntry]] = None) -> str:
        selected = list(self.snapshot()) if entries is None else list(entries)
        return "".join(entry.to_json() + "\n" for entry in selected)

    def export_jsonl(self, path: str | os.PathLike[str]) -> Path:
        """Atomically write the current request log as JSON Lines."""
        destination = Path(path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        payload = self.to_jsonl()
        fd, tmp_name = tempfile.mkstemp(
            prefix=destination.name + ".", suffix=".tmp", dir=str(destination.parent)
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
            os.replace(tmp_name, destination)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
        return destination

    def format_plain(self, entries: Optional[Iterable[RequestLogEntry]] = None) -> str:
        selected = list(self.snapshot()) if entries is None else list(entries)
        return "\n".join(entry.format_plain() for entry in selected)


__all__ = ["RequestLogEntry", "RequestLogStore", "utc_now_iso"]
