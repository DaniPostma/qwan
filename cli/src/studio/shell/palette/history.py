"""Persistent command and argument history for the Studio palette.

History records only successfully executed commands, keeps the last five for
the ``Recent`` group, tracks usage counts for frecency ranking, and remembers
recent argument values per command for prompt prefill.  Persistence is
best-effort atomic JSON under the shell state directory.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import tempfile
from typing import Any, Iterable, Mapping, Optional

from .models import EMPTY_QUERY_RECENT, HistoryEntry

RECENT_LIMIT = EMPTY_QUERY_RECENT
MAX_HISTORY = 50
MAX_ARGUMENT_VALUES = 10


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def default_history_path(env: Optional[Mapping[str, str]] = None) -> Path:
    source = os.environ if env is None else env
    base = source.get("QWAN_STUDIO_STATE_DIR") or source.get("XDG_STATE_HOME")
    if base:
        root = Path(base)
        if source.get("QWAN_STUDIO_STATE_DIR"):
            return root / "palette-history.json"
        return root / "qwan" / "studio" / "palette-history.json"
    return Path.home() / ".local" / "state" / "qwan" / "studio" / "palette-history.json"


class CommandHistory:
    """In-memory + optional JSON-persisted palette history."""

    def __init__(
        self,
        path: Optional[Path | str] = None,
        *,
        env: Optional[Mapping[str, str]] = None,
        enabled: bool = True,
    ) -> None:
        self.path = Path(path) if path is not None else default_history_path(env)
        self.enabled = bool(enabled)
        self.entries: list[HistoryEntry] = []
        self.counts: dict[str, int] = {}
        self.argument_values: dict[str, list[str]] = {}
        self.last_error: str = ""
        self.load()

    # -- persistence -------------------------------------------------------

    def load(self) -> None:
        self.last_error = ""
        if not self.enabled:
            return
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return
        except OSError as exc:
            self.last_error = f"could not read palette history: {exc}"
            return
        try:
            data = json.loads(raw)
            if not isinstance(data, Mapping):
                raise ValueError("history root is not an object")
            entries: list[HistoryEntry] = []
            for item in data.get("entries") or ():
                if not isinstance(item, Mapping):
                    continue
                entry = HistoryEntry.from_dict(item)
                if entry.command_id:
                    entries.append(entry)
            self.entries = entries[:MAX_HISTORY]
            raw_counts = data.get("counts") or {}
            self.counts = {
                str(key): int(value)
                for key, value in raw_counts.items()
                if str(key)
            }
            raw_args = data.get("argument_values") or {}
            restored: dict[str, list[str]] = {}
            if isinstance(raw_args, Mapping):
                for key, values in raw_args.items():
                    if isinstance(values, Iterable) and not isinstance(values, (str, bytes)):
                        restored[str(key)] = [str(v) for v in values][:MAX_ARGUMENT_VALUES]
            self.argument_values = restored
        except Exception as exc:
            self.last_error = f"could not parse palette history: {exc}"
            self.entries = []
            self.counts = {}
            self.argument_values = {}

    def save(self) -> bool:
        if not self.enabled:
            return False
        payload = {
            "version": 1,
            "entries": [entry.to_dict() for entry in self.entries[:MAX_HISTORY]],
            "counts": self.counts,
            "argument_values": self.argument_values,
        }
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            handle = tempfile.NamedTemporaryFile(
                "w",
                encoding="utf-8",
                dir=str(self.path.parent),
                prefix=".palette-history-",
                suffix=".tmp",
                delete=False,
            )
            tmp_name = handle.name
            try:
                json.dump(payload, handle, indent=2, sort_keys=True)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            finally:
                handle.close()
            os.replace(tmp_name, self.path)
            return True
        except OSError as exc:
            self.last_error = f"could not write palette history: {exc}"
            try:
                if "tmp_name" in locals() and os.path.exists(tmp_name):
                    os.unlink(tmp_name)
            except OSError:
                pass
            return False

    # -- recording ---------------------------------------------------------

    def record(
        self,
        command_id: str,
        *,
        title: str = "",
        arguments: Optional[Mapping[str, Any]] = None,
        timestamp: str = "",
    ) -> HistoryEntry:
        command_id = str(command_id).strip()
        if not command_id:
            raise ValueError("command_id must not be empty")
        entry = HistoryEntry(
            command_id=command_id,
            title=title,
            timestamp=timestamp or utc_now(),
            arguments=dict(arguments or {}),
        )
        self.entries = [item for item in self.entries if item.command_id != command_id]
        self.entries.insert(0, entry)
        del self.entries[MAX_HISTORY:]
        self.counts[command_id] = int(self.counts.get(command_id, 0)) + 1
        for key, value in (arguments or {}).items():
            if value is None or isinstance(value, bool):
                continue
            text = str(value).strip()
            if not text:
                continue
            bucket = self.argument_values.setdefault(f"{command_id}.{key}", [])
            if text in bucket:
                bucket.remove(text)
            bucket.insert(0, text)
            del bucket[MAX_ARGUMENT_VALUES:]
        self.save()
        return entry

    def remember_argument(self, command_id: str, name: str, value: Any) -> None:
        if value is None or isinstance(value, bool):
            return
        text = str(value).strip()
        if not text:
            return
        bucket = self.argument_values.setdefault(f"{command_id}.{name}", [])
        if text in bucket:
            bucket.remove(text)
        bucket.insert(0, text)
        del bucket[MAX_ARGUMENT_VALUES:]
        self.save()

    def recent_ids(self, limit: int = RECENT_LIMIT) -> list[str]:
        out: list[str] = []
        for entry in self.entries:
            if entry.command_id not in out:
                out.append(entry.command_id)
            if len(out) >= limit:
                break
        return out

    def recent_entries(self, limit: int = RECENT_LIMIT) -> list[HistoryEntry]:
        return self.entries[:limit]

    def argument_suggestions(self, command_id: str, name: str) -> list[str]:
        return list(self.argument_values.get(f"{command_id}.{name}", ()))

    def frequency(self, command_id: str) -> int:
        return int(self.counts.get(command_id, 0))

    def frecency(self, command_id: str, *, recent_limit: int = RECENT_LIMIT) -> float:
        count = self.frequency(command_id)
        boost = 0.0
        for index, entry in enumerate(self.entries):
            if entry.command_id == command_id:
                rank = index + 1
                boost = max(0.0, float(recent_limit + 1 - rank)) * 2.0
                break
        return count + boost

    def clear(self) -> None:
        self.entries = []
        self.counts = {}
        self.argument_values = {}
        self.save()

    def clear_arguments(self, command_id: Optional[str] = None) -> None:
        if command_id is None:
            self.argument_values = {}
        else:
            prefix = f"{command_id}."
            self.argument_values = {
                key: value
                for key, value in self.argument_values.items()
                if not key.startswith(prefix)
            }
        self.save()

    def to_dict(self) -> dict[str, Any]:
        return {
            "entries": [entry.to_dict() for entry in self.entries],
            "counts": dict(self.counts),
            "argument_values": {k: list(v) for k, v in self.argument_values.items()},
        }


def format_history_plain(
    entries: Iterable[HistoryEntry],
    *,
    limit: int = 10,
    ascii_only: bool = False,
) -> list[str]:
    """Format recent command history for preview/help/diagnostics views."""

    rows: list[str] = []
    for index, entry in enumerate(list(entries)[: max(1, int(limit))], start=1):
        marker = f"{index}." if ascii_only else f"{index}."
        title = entry.title or entry.command_id
        args = ""
        if entry.arguments:
            joined = " ".join(f"{key}={value}" for key, value in entry.arguments.items())
            if joined:
                args = f" [{joined}]"
        stamp = f" · {entry.timestamp}" if entry.timestamp else ""
        rows.append(f"{marker} {title}{args}{stamp}")
    if not rows:
        rows.append("No recent commands yet." if not ascii_only else "No recent commands yet.")
    return rows


__all__ = [
    "CommandHistory",
    "HistoryEntry",
    "MAX_ARGUMENT_VALUES",
    "MAX_HISTORY",
    "RECENT_LIMIT",
    "default_history_path",
    "format_history_plain",
    "utc_now",
]
