"""Service execution context (§4.8).

Services take a Ctx (resolved paths, config, clock, hasher, engine client,
store, cancel token, event sink) and return typed Pydantic models. Services
never touch a terminal, never print, never call sys.exit.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from ..api.base import ServiceError
from ..engine.client import EngineClient
from ..store.database import Store

__all__ = ["Ctx", "CancelToken", "ServiceError"]


class CancelToken:
    """Cooperative cancellation token. Services check `cancelled` at boundaries."""

    def __init__(self) -> None:
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    @property
    def cancelled(self) -> bool:
        return self._cancelled

    def throw_if_cancelled(self) -> None:
        if self._cancelled:
            raise ServiceError("CANCELLED", "operation cancelled", retryable=False, hint="re-run the command to resume")


@dataclass
class Ctx:
    workspace: str
    config: dict[str, Any] = field(default_factory=dict)
    clock: Callable[[], str] = field(default_factory=lambda: _utc_now)
    hasher: Callable[[str], str] = field(default_factory=lambda: _sha)
    engine: EngineClient | None = None
    store: Store | None = None
    cancel: CancelToken = field(default_factory=CancelToken)
    event_sink: Callable[[dict[str, Any]], None] = field(default_factory=lambda: None)
    client_id: str = "cli"
    read_only: bool = False
    offline: bool = False
    dry_run: bool = False


def _utc_now() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _sha(text: str) -> str:
    import hashlib
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
