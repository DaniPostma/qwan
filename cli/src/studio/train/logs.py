"""Log tail filtering helpers for the training dashboard."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable, Sequence

from .models import LOG_LEVELS, LogEntry
from .util import fmt_short_clock

LEVEL_ORDER = {"debug": 10, "info": 20, "warn": 30, "error": 40}
LEVEL_STYLES = {
    "debug": "grey54",
    "info": "bright_blue",
    "warn": "yellow",
    "error": "bright_red",
}
LEVEL_LABELS = {
    "debug": "DEBUG",
    "info": "INFO ",
    "warn": "WARN ",
    "error": "ERROR",
}


def infer_level(message: str, default: str = "info") -> str:
    """Best-effort level inference for plain trainer log lines."""
    lowered = message.lower()
    if any(token in lowered for token in ("traceback", "error", "exception", "fatal", "nan", "overflow", "diverg")):
        return "error"
    if any(token in lowered for token in ("warn", "deprecat", "slow", "clip", "retry")):
        return "warn"
    if any(token in lowered for token in ("debug", "trace")):
        return "debug"
    return default if default in LEVEL_ORDER else "info"


@dataclass
class LogFilter:
    """Filter for log tail panels.

    ``min_level`` sets the lowest severity included; ``query`` is a
    case-insensitive substring match (or regex when ``use_regex`` is true).
    ``step_from`` / ``step_to`` optionally constrain log step numbers.
    """

    min_level: str = "debug"
    query: str = ""
    use_regex: bool = False
    step_from: int | None = None
    step_to: int | None = None
    include_no_step: bool = True

    def validate(self) -> str | None:
        if self.use_regex and self.query:
            try:
                re.compile(self.query)
            except re.error as exc:
                return f"invalid regex: {exc}"
        return None

    def matches(self, entry: LogEntry) -> bool:
        threshold = LEVEL_ORDER.get(self.min_level, 0)
        if LEVEL_ORDER.get(entry.level, 20) < threshold:
            return False
        if self.step_from is not None or self.step_to is not None:
            if entry.step is None:
                if not self.include_no_step:
                    return False
            else:
                if self.step_from is not None and entry.step < self.step_from:
                    return False
                if self.step_to is not None and entry.step > self.step_to:
                    return False
        if self.query:
            if self.use_regex:
                try:
                    if re.search(self.query, entry.message, re.IGNORECASE) is None:
                        return False
                except re.error:
                    return False
            elif self.query.lower() not in entry.message.lower():
                return False
        return True

    def apply(self, entries: Iterable[LogEntry], tail: int | None = None) -> list[LogEntry]:
        out = [entry for entry in entries if self.matches(entry)]
        if tail is not None and tail >= 0 and len(out) > tail:
            out = out[-tail:]
        return out


def next_level(current: str) -> str:
    """Cycle log level filter: debug -> info -> warn -> error -> debug."""
    try:
        idx = LOG_LEVELS.index(current)
    except ValueError:
        idx = 0
    return LOG_LEVELS[(idx + 1) % len(LOG_LEVELS)]


def format_log_line(entry: LogEntry, *, show_source: bool = False) -> str:
    clock = fmt_short_clock(entry.timestamp)
    level = LEVEL_LABELS.get(entry.level, entry.level.upper().ljust(5))
    step = f" step={entry.step}" if entry.step is not None else ""
    source = f" [{entry.source}]" if show_source and entry.source else ""
    return f"{clock} {level}{source}{step}  {entry.message}"


def filter_logs(
    entries: Sequence[LogEntry],
    *,
    min_level: str = "debug",
    query: str = "",
    use_regex: bool = False,
    tail: int | None = None,
) -> list[LogEntry]:
    return LogFilter(min_level=min_level, query=query, use_regex=use_regex).apply(entries, tail=tail)
