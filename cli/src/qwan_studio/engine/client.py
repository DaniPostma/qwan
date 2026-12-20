"""EngineClient interface + pool-backed implementation.

Services depend on this interface (not on the bridge/transport). The fake engine
(:mod:`qwan_studio.engine.fake`) implements the same interface for tests and
offline demos, so the real C++ bridge plugs in transparently.
"""

from __future__ import annotations

import abc
import asyncio
import time
from typing import Any, Callable

from ..api.base import ServiceError
from .errors import service_error_from_wire
from .pool import EnginePool
from .transport import Transport, BridgeNotFound


class EngineClient(abc.ABC):
    """Async client to the engine boundary. One method = one response line."""

    @abc.abstractmethod
    async def request(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        bank_id: str | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        ...

    @abc.abstractmethod
    async def stream(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        bank_id: str | None = None,
        on_event: Callable[[dict[str, Any]], None] | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        ...

    @abc.abstractmethod
    async def capabilities(self) -> dict[str, Any]:
        ...

    @abc.abstractmethod
    async def health(self) -> str:
        ...

    @abc.abstractmethod
    async def close(self) -> None:
        ...


class PoolEngineClient(EngineClient):
    def __init__(self, pool: EnginePool) -> None:
        self._pool = pool

    async def request(self, method, params=None, *, bank_id=None, timeout=None) -> dict[str, Any]:
        return await self._pool.request(method, params, bank_id=bank_id, timeout=timeout)

    async def stream(self, method, params=None, *, bank_id=None, on_event=None, timeout=None) -> dict[str, Any]:
        return await self._pool.request(
            method, params, bank_id=bank_id, stream=True, on_event=on_event, timeout=timeout
        )

    async def capabilities(self) -> dict[str, Any]:
        return await self._pool.capabilities()

    async def health(self) -> str:
        return await self._pool.health()

    async def close(self) -> None:
        await self._pool.stop()


def build_engine_client(
    *,
    bridge: str | None = None,
    fake: bool = False,
    max_open_banks: int = 8,
    idle_timeout: float = 15 * 60.0,
    call_timeout: float = 60.0,
) -> EngineClient:
    from .fake import FakeEngine

    if fake:
        return FakeEngine()
    transport_factory = lambda: Transport(bridge=bridge)
    pool = EnginePool(
        transport_factory=transport_factory,
        max_open_banks=max_open_banks,
        idle_timeout=idle_timeout,
        call_timeout=call_timeout,
    )
    return PoolEngineClient(pool)


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())
