"""Atomic JSON persistence for notification history and persistent toasts.

The store is opt-in: callers pass a :class:`NotificationStore` to the queue
only when they want history or unresolved persistent notifications to survive
a Studio restart.  Reads are defensive (corrupt or partial files fall back to
an empty payload with ``last_error`` set) and writes are atomic temp-file +
``os.replace`` in the destination directory.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any, Mapping, Optional

from .models import Toast, utc_now_iso

STORE_VERSION = 1
MAX_STORED_RECORDS = 200


def default_store_path(env: Optional[Mapping[str, str]] = None) -> Path:
    """Resolve the notification state file without touching project config."""

    source = os.environ if env is None else env
    explicit = source.get("QWAN_STUDIO_NOTIFICATION_STORE")
    if explicit:
        return Path(explicit).expanduser()
    base = source.get("QWAN_STUDIO_STATE_DIR") or source.get("XDG_STATE_HOME")
    if base:
        root = Path(base).expanduser()
        if source.get("QWAN_STUDIO_STATE_DIR"):
            return root / "notifications.json"
        return root / "qwan" / "studio" / "notifications.json"
    return Path.home() / ".local" / "state" / "qwan" / "studio" / "notifications.json"


class NotificationStore:
    """Durable history and persistent-notification store."""

    def __init__(
        self,
        path: Optional[Path | str] = None,
        *,
        env: Optional[Mapping[str, str]] = None,
        autosave: bool = True,
    ) -> None:
        self.path = Path(path).expanduser() if path is not None else default_store_path(env)
        self.autosave = bool(autosave)
        self.last_error: str = ""
        self._last_payload: dict[str, Any] = {}

    def load(self) -> dict[str, Any]:
        """Read and validate the stored payload; never raises."""

        self.last_error = ""
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return self._empty()
        except OSError as exc:
            self.last_error = f"could not read notification store: {exc}"
            return self._empty()
        try:
            data = json.loads(raw)
            if not isinstance(data, Mapping):
                raise ValueError("notification store root is not an object")
            version = int(data.get("version", STORE_VERSION) or STORE_VERSION)
            if version > STORE_VERSION:
                raise ValueError(f"unsupported notification store version {version}")
            history = self._sanitize_records(data.get("history"))
            persistent = self._sanitize_records(data.get("persistent"))
            next_id = max(1, int(data.get("next_id", 1) or 1))
            payload = {
                "version": STORE_VERSION,
                "updated_at": str(data.get("updated_at", "")),
                "next_id": next_id,
                "history": [toast.to_dict() for toast in history],
                "persistent": [toast.to_dict() for toast in persistent],
            }
            self._last_payload = payload
            return payload
        except Exception as exc:  # corrupt file: ignore rather than crash
            self.last_error = f"ignored invalid notification store: {exc}"
            return self._empty()

    def save(
        self,
        *,
        history: list[Toast],
        persistent: list[Toast],
        next_id: int = 1,
    ) -> bool:
        """Write *history* and persistent records atomically."""

        if not self.autosave:
            return True
        payload = {
            "version": STORE_VERSION,
            "updated_at": utc_now_iso(),
            "next_id": max(1, int(next_id)),
            "history": [toast.to_dict() for toast in history[:MAX_STORED_RECORDS]],
            "persistent": [toast.to_dict() for toast in persistent[:MAX_STORED_RECORDS]],
        }
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            text = json.dumps(payload, indent=2, sort_keys=True) + "\n"
            fd, tmp_name = tempfile.mkstemp(
                prefix=".notifications-",
                suffix=".json",
                dir=str(self.path.parent),
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    handle.write(text)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(tmp_name, self.path)
            except Exception:
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
                raise
            try:
                os.chmod(self.path, 0o600)
            except OSError:
                pass
            self._last_payload = payload
            self.last_error = ""
            return True
        except OSError as exc:
            self.last_error = f"could not save notification store: {exc}"
            return False

    def clear(self) -> bool:
        """Remove the stored file if present."""

        self.last_error = ""
        try:
            self.path.unlink()
        except FileNotFoundError:
            return True
        except OSError as exc:
            self.last_error = f"could not clear notification store: {exc}"
            return False
        self._last_payload = {}
        return True

    @property
    def exists(self) -> bool:
        try:
            return self.path.exists()
        except OSError:
            return False

    def _empty(self) -> dict[str, Any]:
        return {
            "version": STORE_VERSION,
            "updated_at": "",
            "next_id": 1,
            "history": [],
            "persistent": [],
        }

    @staticmethod
    def _sanitize_records(raw: Any) -> list[Toast]:
        if not isinstance(raw, list):
            return []
        records: list[Toast] = []
        for item in raw:
            if not isinstance(item, Mapping):
                continue
            try:
                records.append(Toast.from_dict(item))
            except Exception:
                continue
            if len(records) >= MAX_STORED_RECORDS:
                break
        return records


__all__ = [
    "MAX_STORED_RECORDS",
    "NotificationStore",
    "STORE_VERSION",
    "default_store_path",
]
