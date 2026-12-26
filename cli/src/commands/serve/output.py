"""Plain-text and JSON event output for serve startup, shutdown, and requests."""

from __future__ import annotations

import json
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional, TextIO

from .logstore import RequestLogEntry


def _now_iso() -> str:
    return (
        datetime.now(tz=timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


class OutputWriter:
    """Write structured events to the console and/or a JSONL log file.

    ``log_format`` controls console output: ``"plain"`` prints human-readable
    lines and ``"json"`` emits one JSON object per line.  When ``log_file`` is
    configured, that file always receives JSON Lines regardless of console
    format so it can be parsed by tooling.  Passing ``stream=None`` disables
    console output (used while the Textual TUI owns the terminal).
    """

    def __init__(
        self,
        *,
        log_format: str = "plain",
        stream: Optional[TextIO] = sys.stdout,
        log_file: Optional[str] = None,
    ) -> None:
        self.log_format = log_format if log_format in ("plain", "json") else "plain"
        self.stream = stream
        self._lock = threading.Lock()
        self._file: Optional[TextIO] = None
        if log_file:
            path = Path(log_file)
            path.parent.mkdir(parents=True, exist_ok=True)
            self._file = path.open("a", encoding="utf-8")

    @property
    def json_mode(self) -> bool:
        return self.log_format == "json"

    def event(
        self,
        event: str,
        message: str,
        *,
        level: str = "info",
        **fields: Any,
    ) -> None:
        timestamp = _now_iso()
        record: Dict[str, Any] = {
            "timestamp": timestamp,
            "level": level,
            "event": event,
            "message": message,
        }
        record.update(fields)
        with self._lock:
            if self.stream is not None:
                if self.json_mode:
                    self.stream.write(
                        json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
                    )
                else:
                    details = " ".join(
                        f"{key}={_plain_value(value)}"
                        for key, value in fields.items()
                        if value is not None
                    )
                    line = f"[{timestamp}] {level.upper():<5} {message}"
                    if details:
                        line += f" {details}"
                    self.stream.write(line + "\n")
                self.stream.flush()
            if self._file is not None:
                self._file.write(
                    json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
                )
                self._file.flush()

    def request(self, entry: RequestLogEntry) -> None:
        with self._lock:
            if self.stream is not None:
                if self.json_mode:
                    payload = {"event": "request", "level": "info", **entry.to_dict()}
                    self.stream.write(
                        json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n"
                    )
                else:
                    self.stream.write(entry.format_plain() + "\n")
                self.stream.flush()
            if self._file is not None:
                payload = {"event": "request", "level": "info", **entry.to_dict()}
                self._file.write(
                    json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n"
                )
                self._file.flush()

    def close(self) -> None:
        with self._lock:
            if self._file is not None:
                try:
                    self._file.close()
                finally:
                    self._file = None


def _plain_value(value: Any) -> str:
    if isinstance(value, str):
        if not value or any(ch.isspace() for ch in value):
            return json.dumps(value, ensure_ascii=False)
        return value
    if isinstance(value, (list, tuple, dict)):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return str(value)


__all__ = ["OutputWriter"]
