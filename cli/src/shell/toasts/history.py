"""Notification history and persistent notification storage.

History is stored as a small versioned JSON document.  Writes are atomic
(temp file in the same directory + ``os.replace``) and guarded by a re-entrant
lock so the manager can be driven from a UI thread or a background ticker.
Persistent notifications (``Toast.persistent`` / configured persistent
severities) are kept separately from the rolling history cap and remain
``active`` until explicitly dismissed, allowing :meth:`ToastManager.restore_persistent`
to replay them after a restart.
"""

from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from .models import Toast, ToastProgress
from .severity import Severity


_SCHEMA_VERSION = 1
_VALID_LIFECYCLES = frozenset({"active", "dismissed", "expired", "replaced"})


def default_history_path() -> Path:
    """Return the default history location.

    Honours ``QWAN_TOAST_HISTORY`` then ``QWAN_STATE_DIR``/``XDG_STATE_HOME``,
    falling back to ``~/.qwan/toasts/history.json``.
    """

    explicit = os.environ.get("QWAN_TOAST_HISTORY")
    if explicit:
        return Path(explicit).expanduser()
    state_dir = os.environ.get("QWAN_STATE_DIR")
    if state_dir:
        return Path(state_dir).expanduser() / "toasts" / "history.json"
    xdg_state = os.environ.get("XDG_STATE_HOME")
    if xdg_state:
        return Path(xdg_state).expanduser() / "qwan" / "toasts" / "history.json"
    return Path.home() / ".qwan" / "toasts" / "history.json"


def json_safe(value: Any) -> Any:
    """Recursively convert a value into JSON-serialisable primitives."""

    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            return str(value)
        return value
    if isinstance(value, Mapping):
        return {str(key): json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [json_safe(item) for item in value]
    try:
        json.dumps(value)
    except (TypeError, ValueError, OverflowError):
        return str(value)
    return value


@dataclass
class HistoryRecord:
    """Serialisable snapshot of a notification for history and restore."""

    id: str
    severity: Severity = Severity.INFO
    title: str = ""
    message: str = ""
    created_at: float = 0.0
    updated_at: float = 0.0
    dedup_key: str | None = None
    count: int = 1
    persistent: bool = False
    timeout: float | None = None
    progress_value: float | None = None
    progress_label: str = ""
    has_progress: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)
    actions: list[dict[str, Any]] = field(default_factory=list)
    lifecycle: str = "active"
    dismiss_reason: str | None = None
    source: str | None = None
    sequence: int = 0

    def __post_init__(self) -> None:
        self.severity = Severity.coerce(self.severity)
        if self.lifecycle not in _VALID_LIFECYCLES:
            self.lifecycle = "active"
        if not isinstance(self.metadata, dict):
            self.metadata = {}
        if not isinstance(self.actions, list):
            self.actions = []

    @classmethod
    def from_toast(
        cls,
        toast: Toast,
        *,
        lifecycle: str | None = None,
        reason: str | None = None,
        now: float | None = None,
    ) -> "HistoryRecord":
        progress = toast.progress
        timestamp = time.time() if now is None else now
        resolved_lifecycle = lifecycle or toast.lifecycle or "active"
        if resolved_lifecycle not in _VALID_LIFECYCLES:
            resolved_lifecycle = "active"
        return cls(
            id=toast.id,
            severity=toast.severity,
            title=toast.title,
            message=toast.message,
            created_at=float(toast.created_at),
            updated_at=float(toast.updated_at or timestamp),
            dedup_key=toast.dedup_key,
            count=int(toast.count),
            persistent=bool(toast.persistent),
            timeout=toast.timeout,
            progress_value=None if progress is None else progress.value,
            progress_label="" if progress is None else progress.label,
            has_progress=progress is not None,
            metadata=json_safe(toast.metadata),
            actions=[json_safe(action.descriptor()) for action in toast.actions],
            lifecycle=resolved_lifecycle,
            dismiss_reason=reason if reason is not None else toast.dismiss_reason,
            source=toast.source,
            sequence=int(toast.sequence),
        )

    def to_toast(self) -> Toast:
        """Recreate a ``Toast`` for replay.

        Action callbacks cannot be persisted; restored actions carry their
        descriptors so integrations can rebind callbacks with
        ``Toast.bind_action`` or ``ToastManager.rebind_action``.
        """

        from .models import ToastAction

        actions: list[ToastAction] = []
        for raw in self.actions:
            if not isinstance(raw, Mapping):
                continue
            try:
                action_id = str(raw.get("id", ""))
                label = str(raw.get("label", action_id))
                if not action_id:
                    continue
                actions.append(
                    ToastAction(
                        id=action_id,
                        label=label,
                        callback=None,
                        closes=bool(raw.get("closes", True)),
                        primary=bool(raw.get("primary", False)),
                        disabled=bool(raw.get("disabled", False)),
                        shortcut=(
                            None
                            if raw.get("shortcut") is None
                            else str(raw.get("shortcut"))
                        ),
                        metadata=dict(raw.get("metadata") or {}),
                    )
                )
            except Exception:
                continue
        progress: ToastProgress | None = None
        if self.has_progress or self.progress_value is not None:
            progress = ToastProgress(
                value=self.progress_value,
                label=self.progress_label or "",
            )
        toast = Toast(
            title=self.title,
            message=self.message,
            severity=self.severity,
            id=self.id,
            created_at=self.created_at or time.time(),
            updated_at=self.updated_at or time.time(),
            timeout=self.timeout,
            persistent=self.persistent,
            dedup_key=self.dedup_key,
            source=self.source,
            actions=actions,
            progress=progress,
            metadata=dict(self.metadata),
            count=max(1, int(self.count)),
            sequence=int(self.sequence),
        )
        toast.dismiss_reason = self.dismiss_reason
        toast.lifecycle = self.lifecycle
        return toast

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "severity": self.severity.value,
            "title": self.title,
            "message": self.message,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "dedup_key": self.dedup_key,
            "count": self.count,
            "persistent": self.persistent,
            "timeout": self.timeout,
            "progress_value": self.progress_value,
            "progress_label": self.progress_label,
            "has_progress": self.has_progress,
            "metadata": json_safe(self.metadata),
            "actions": json_safe(self.actions),
            "lifecycle": self.lifecycle,
            "dismiss_reason": self.dismiss_reason,
            "source": self.source,
            "sequence": self.sequence,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "HistoryRecord":
        if not isinstance(data, Mapping):
            raise ValueError("history record must be an object")
        record_id = data.get("id")
        if not isinstance(record_id, str) or not record_id:
            raise ValueError("history record missing id")
        progress_value = data.get("progress_value")
        if progress_value is not None:
            try:
                progress_value = float(progress_value)
            except (TypeError, ValueError):
                progress_value = None
        timeout = data.get("timeout")
        if timeout is not None:
            try:
                timeout = float(timeout)
            except (TypeError, ValueError):
                timeout = None
        actions_raw = data.get("actions")
        actions = (
            [dict(item) for item in actions_raw if isinstance(item, Mapping)]
            if isinstance(actions_raw, list)
            else []
        )
        metadata_raw = data.get("metadata")
        metadata = dict(metadata_raw) if isinstance(metadata_raw, Mapping) else {}
        return cls(
            id=record_id,
            severity=Severity.coerce(str(data.get("severity", "info"))),
            title=str(data.get("title", "")),
            message=str(data.get("message", "")),
            created_at=_as_float(data.get("created_at"), 0.0),
            updated_at=_as_float(data.get("updated_at"), 0.0),
            dedup_key=(
                None
                if data.get("dedup_key") is None
                else str(data.get("dedup_key"))
            ),
            count=max(1, _as_int(data.get("count"), 1)),
            persistent=bool(data.get("persistent", False)),
            timeout=timeout,
            progress_value=progress_value,
            progress_label=str(data.get("progress_label", "")),
            has_progress=bool(data.get("has_progress", False)),
            metadata=metadata,
            actions=actions,
            lifecycle=str(data.get("lifecycle", "active")),
            dismiss_reason=(
                None
                if data.get("dismiss_reason") is None
                else str(data.get("dismiss_reason"))
            ),
            source=None if data.get("source") is None else str(data.get("source")),
            sequence=_as_int(data.get("sequence"), 0),
        )


def _as_float(value: Any, default: float) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return default
    if result != result or result in (float("inf"), float("-inf")):
        return default
    return result


def _as_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


class HistoryStore:
    """Thread-safe, optionally file-backed notification history."""

    SCHEMA_VERSION = _SCHEMA_VERSION

    def __init__(
        self,
        path: str | Path | None = None,
        *,
        max_records: int = 200,
        max_persistent: int = 100,
        autosave: bool = True,
    ) -> None:
        if max_records < 0:
            raise ValueError("max_records must be >= 0")
        if max_persistent < 0:
            raise ValueError("max_persistent must be >= 0")
        self.path: Path | None = Path(path).expanduser() if path else None
        self.max_records = int(max_records)
        self.max_persistent = int(max_persistent)
        self.autosave = bool(autosave)
        self.last_error: str | None = None
        self._lock = threading.RLock()
        self._records: list[HistoryRecord] = []
        if self.path is not None:
            self.load()

    # ------------------------------------------------------------------ io
    def load(self) -> list[HistoryRecord]:
        """Load records from disk, tolerating missing or corrupt files."""

        with self._lock:
            if self.path is None:
                return list(self._records)
            self.last_error = None
            if not self.path.exists():
                self._records = []
                return []
            try:
                raw_text = self.path.read_text(encoding="utf-8")
                payload = json.loads(raw_text)
            except Exception as exc:
                self.last_error = f"failed to read history: {exc}"
                self._quarantine_corrupt_file()
                self._records = []
                return []
            items: Iterable[Any]
            if isinstance(payload, Mapping):
                raw_records = payload.get("records", [])
                items = raw_records if isinstance(raw_records, list) else []
            elif isinstance(payload, list):
                items = payload
            else:
                items = []
            loaded: list[HistoryRecord] = []
            seen: set[str] = set()
            for item in items:
                try:
                    record = HistoryRecord.from_dict(item)
                except Exception:
                    continue
                if record.id in seen:
                    continue
                seen.add(record.id)
                loaded.append(record)
            loaded.sort(key=lambda rec: (rec.sequence, rec.created_at))
            self._records = loaded
            self._trim_locked()
            return list(self._records)

    def _quarantine_corrupt_file(self) -> None:
        if self.path is None or not self.path.exists():
            return
        backup = self.path.with_name(
            f"{self.path.name}.corrupt.{int(time.time())}"
        )
        try:
            os.replace(self.path, backup)
        except OSError:
            pass

    def save(self) -> bool:
        """Persist records atomically.  Returns False when saving failed."""

        with self._lock:
            if self.path is None:
                return True
            payload = {
                "version": self.SCHEMA_VERSION,
                "updated_at": time.time(),
                "records": [record.to_dict() for record in self._records],
            }
            tmp_path: Path | None = None
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                tmp_path = self.path.with_name(
                    f".{self.path.name}.{os.getpid()}.{threading.get_ident()}.tmp"
                )
                text = json.dumps(payload, ensure_ascii=False, indent=2)
                with open(tmp_path, "w", encoding="utf-8") as handle:
                    handle.write(text)
                    handle.write("\n")
                    handle.flush()
                    try:
                        os.fsync(handle.fileno())
                    except OSError:
                        pass
                os.replace(tmp_path, self.path)
                self.last_error = None
                return True
            except Exception as exc:
                self.last_error = f"failed to save history: {exc}"
                if tmp_path is not None:
                    try:
                        if tmp_path.exists():
                            tmp_path.unlink()
                    except OSError:
                        pass
                return False

    # --------------------------------------------------------------- writes
    def upsert(self, record: HistoryRecord, *, save: bool | None = None) -> HistoryRecord:
        """Insert or replace a record by id."""

        with self._lock:
            replaced = False
            for index, existing in enumerate(self._records):
                if existing.id == record.id:
                    self._records[index] = record
                    replaced = True
                    break
            if not replaced:
                self._records.append(record)
            self._trim_locked()
            if save is None:
                save = self.autosave
            if save:
                self.save()
            return record

    def record_toast(
        self,
        toast: Toast,
        *,
        lifecycle: str | None = None,
        reason: str | None = None,
        now: float | None = None,
        save: bool | None = None,
    ) -> HistoryRecord:
        record = HistoryRecord.from_toast(
            toast, lifecycle=lifecycle, reason=reason, now=now
        )
        return self.upsert(record, save=save)

    def mark_lifecycle(
        self,
        toast_id: str,
        lifecycle: str,
        *,
        reason: str | None = None,
        updated_at: float | None = None,
        save: bool | None = None,
    ) -> HistoryRecord | None:
        with self._lock:
            for index, existing in enumerate(self._records):
                if existing.id != toast_id:
                    continue
                existing.lifecycle = (
                    lifecycle if lifecycle in _VALID_LIFECYCLES else existing.lifecycle
                )
                if reason is not None:
                    existing.dismiss_reason = reason
                existing.updated_at = (
                    time.time() if updated_at is None else float(updated_at)
                )
                self._records[index] = existing
                if save is None:
                    save = self.autosave
                if save:
                    self.save()
                return existing
            return None

    def remove(self, toast_id: str, *, save: bool | None = None) -> bool:
        with self._lock:
            before = len(self._records)
            self._records = [rec for rec in self._records if rec.id != toast_id]
            removed = len(self._records) != before
            if removed:
                if save is None:
                    save = self.autosave
                if save:
                    self.save()
            return removed

    def clear(
        self,
        *,
        include_persistent: bool = False,
        save: bool | None = None,
    ) -> int:
        """Remove history records; returns the number removed."""

        with self._lock:
            before = len(self._records)
            if include_persistent:
                self._records = []
            else:
                self._records = [
                    rec for rec in self._records if rec.persistent
                ]
            removed = before - len(self._records)
            if removed:
                if save is None:
                    save = self.autosave
                if save:
                    self.save()
            return removed

    def _trim_locked(self) -> None:
        regular = [rec for rec in self._records if not rec.persistent]
        persistent = [rec for rec in self._records if rec.persistent]

        if len(regular) > self.max_records:
            regular.sort(key=lambda rec: (rec.sequence, rec.created_at, rec.id))
            regular = regular[len(regular) - self.max_records :]
        if len(persistent) > self.max_persistent:
            persistent.sort(key=lambda rec: (rec.sequence, rec.created_at, rec.id))
            persistent = persistent[len(persistent) - self.max_persistent :]

        combined = regular + persistent
        combined.sort(key=lambda rec: (rec.sequence, rec.created_at, rec.id))
        self._records = combined

    # ---------------------------------------------------------------- reads
    @property
    def records(self) -> list[HistoryRecord]:
        with self._lock:
            return list(self._records)

    def get(self, toast_id: str) -> HistoryRecord | None:
        with self._lock:
            for record in self._records:
                if record.id == toast_id:
                    return record
            return None

    def query(
        self,
        *,
        severities: Iterable[Severity | str] | None = None,
        text: str | None = None,
        persistent_only: bool = False,
        lifecycle: str | None = None,
        source: str | None = None,
        since: float | None = None,
        until: float | None = None,
        limit: int | None = None,
        newest_first: bool = True,
    ) -> list[HistoryRecord]:
        """Filter history records.

        ``text`` performs a case-insensitive substring match over title,
        message and source.  ``since``/``until`` compare against
        ``created_at``.
        """

        levels: set[Severity] | None = None
        if severities is not None:
            levels = {Severity.coerce(item) for item in severities}
        needle = text.lower() if text else None
        with self._lock:
            results: list[HistoryRecord] = []
            for record in self._records:
                if levels is not None and record.severity not in levels:
                    continue
                if persistent_only and not record.persistent:
                    continue
                if lifecycle is not None and record.lifecycle != lifecycle:
                    continue
                if source is not None and record.source != source:
                    continue
                if since is not None and record.created_at < since:
                    continue
                if until is not None and record.created_at > until:
                    continue
                if needle:
                    haystack = f"{record.title}\n{record.message}\n{record.source or ''}"
                    if needle not in haystack.lower():
                        continue
                results.append(record)
            results.sort(
                key=lambda rec: (rec.sequence, rec.created_at, rec.id),
                reverse=newest_first,
            )
            if limit is not None:
                if limit <= 0:
                    return []
                results = results[:limit]
            return results

    def active_persistent(self) -> list[HistoryRecord]:
        """Return persistent notifications that have not been dismissed."""

        with self._lock:
            records = [
                rec
                for rec in self._records
                if rec.persistent and rec.lifecycle == "active"
            ]
            records.sort(key=lambda rec: (rec.sequence, rec.created_at, rec.id))
            return records

    def __len__(self) -> int:
        with self._lock:
            return len(self._records)


__all__ = [
    "HistoryRecord",
    "HistoryStore",
    "default_history_path",
    "json_safe",
]
