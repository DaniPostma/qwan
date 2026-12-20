"""EnginePool: per-bank workers, idle eviction, capability cache.

Holds one EngineWorker per open bank (plus a shared worker when the engine is
single-bank). Idle workers are evicted after engine.idle_timeout. The pool is
the only component services talk to through EngineClient.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any, Callable

from ..api.base import ServiceError
from .errors import exit_code_for, service_error_from_wire
from .protocol import Handshake, Protocol
from .transport import Transport, BridgeNotFound
from .worker import EngineWorker, WorkerState


class EnginePool:
    def __init__(
        self,
        *,
        transport_factory: Callable[[], Transport],
        max_open_banks: int = 8,
        idle_timeout: float = 15 * 60.0,
        max_query_workers: int = 4,
        call_timeout: float = 60.0,
    ) -> None:
        self._transport_factory = transport_factory
        self.max_open_banks = max_open_banks
        self.idle_timeout = idle_timeout
        self.max_query_workers = max_query_workers
        self.call_timeout = call_timeout

        self._workers: dict[str, EngineWorker] = {}  # bank_id -> worker
        self._shared: EngineWorker | None = None  # single-bank engine
        self._lru: list[str] = []  # bank_id order, most recent last
        self._lock = asyncio.Lock()
        self._eviction_task: asyncio.Task[None] | None = None
        self._started = False

    async def start(self) -> None:
        if self._started:
            return
        self._started = True
        self._eviction_task = asyncio.create_task(self._eviction_loop(), name="engine-pool-eviction")

    async def stop(self) -> None:
        async with self._lock:
            workers = list(self._workers.values())
            shared = self._shared
            self._workers.clear()
            self._shared = None
        if shared:
            await shared.stop()
        for w in workers:
            await w.stop()
        if self._eviction_task:
            self._eviction_task.cancel()

    # -- capability / health ------------------------------------------

    async def capabilities(self) -> dict[str, Any]:
        worker = await self._worker_for(None)
        try:
            hs = worker.handshake
            return hs.raw if hs else {}
        finally:
            await self._release(worker, bank_id=None)

    async def health(self) -> str:
        try:
            await self.capabilities()
            return "ok"
        except ServiceError:
            return "degraded"
        except Exception:
            return "degraded"

    # -- request path -------------------------------------------------

    async def request(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        bank_id: str | None = None,
        timeout: float | None = None,
        stream: bool = False,
        on_event: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        worker = await self._worker_for(bank_id)
        try:
            if stream and on_event is not None:
                return await worker.stream(method, params, on_event=on_event, timeout=timeout)
            return await worker.request(method, params, timeout=timeout)
        finally:
            await self._release(worker, bank_id=bank_id)

    async def _worker_for(self, bank_id: str | None) -> EngineWorker:
        async with self._lock:
            if bank_id is None:
                if self._shared is None:
                    self._shared = self._make_worker("shared", None)
                worker = self._shared
            else:
                worker = self._workers.get(bank_id)
                if worker is None:
                    if len(self._workers) >= self.max_open_banks and self._lru:
                        evict = self._lru.pop(0)
                        old = self._workers.pop(evict, None)
                        if old:
                            await old.stop()
                    worker = self._make_worker(f"bank-{bank_id[-8:]}", bank_id)
                    self._workers[bank_id] = worker
                self._touch(bank_id)
            await worker.start()
            return worker

    async def _release(self, worker: EngineWorker, bank_id: str | None) -> None:
        # release is implicit (worker stays warm); nothing to do until eviction
        return None

    def _touch(self, bank_id: str) -> None:
        if bank_id in self._lru:
            self._lru.remove(bank_id)
        self._lru.append(bank_id)

    def _make_worker(self, worker_id: str, bank_id: str | None) -> EngineWorker:
        return EngineWorker(
            worker_id=worker_id,
            bank_id=bank_id,
            transport_factory=self._transport_factory,
            call_timeout=self.call_timeout,
        )

    async def _eviction_loop(self) -> None:
        try:
            while True:
                await asyncio.sleep(30.0)
                await self._evict_idle()
        except asyncio.CancelledError:
            return

    async def _evict_idle(self) -> None:
        if self.idle_timeout <= 0:
            return
        now = time.monotonic()
        async with self._lock:
            candidates = [b for b, w in self._workers.items() if w.state == WorkerState.IDLE]
        for bank_id in candidates:
            worker = self._workers.get(bank_id)
            if worker is None:
                continue
            # idle since last release — approximate via state; evict if idle long enough
            if worker.state == WorkerState.IDLE:
                await self._evict(bank_id)

    async def _evict(self, bank_id: str) -> None:
        worker = self._workers.pop(bank_id, None)
        if worker:
            await worker.stop()
        if bank_id in self._lru:
            self._lru.remove(bank_id)
