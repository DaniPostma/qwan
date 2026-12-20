"""EngineWorker state machine: pending table, heartbeat, timeout→cancel→kill, respawn + circuit breaker.

One worker per open bank (or shared single-bank worker). Owns a Transport and a
Protocol. Services talk to the pool; the pool owns workers.
"""

from __future__ import annotations

import asyncio
import time
from enum import Enum
from typing import Any, Callable

from ..api import engine as api_engine
from ..api.base import ServiceError
from .errors import service_error_from_wire
from .protocol import Handshake, Protocol, ProtocolError
from .transport import Transport, BridgeNotFound, FrameTooLarge, TransportError

WORKER_STATES = ("spawned", "handshaking", "ready", "busy", "idle", "evicted", "dead")


class WorkerState(Enum):
    SPAWNED = "spawned"
    HANDSHAKING = "handshaking"
    READY = "ready"
    BUSY = "busy"
    IDLE = "idle"
    EVICTED = "evicted"
    DEAD = "dead"


class EngineWorker:
    def __init__(
        self,
        worker_id: str,
        bank_id: str | None,
        transport_factory: Callable[[], Transport],
        *,
        call_timeout: float = 60.0,
        heartbeat_interval: float = 2.0,
        heartbeat_miss_limit: int = 3,
        spawn_backoff: tuple[float, ...] = (0.1, 0.5, 2.0),
        max_spawn_failures: int = 3,
        breaker_window: float = 30.0,
        breaker_cooldown: float = 60.0,
    ) -> None:
        self.worker_id = worker_id
        self.bank_id = bank_id
        self._transport_factory = transport_factory
        self.call_timeout = call_timeout
        self.heartbeat_interval = heartbeat_interval
        self.heartbeat_miss_limit = heartbeat_miss_limit
        self.spawn_backoff = spawn_backoff
        self.max_spawn_failures = max_spawn_failures
        self.breaker_window = breaker_window
        self.breaker_cooldown = breaker_cooldown

        self._state = WorkerState.SPAWNED
        self._transport: Transport | None = None
        self._protocol = Protocol()
        self._handshake: Handshake | None = None
        self._pending: dict[int | str, asyncio.Future[dict[str, Any]]] = {}
        self._lock = asyncio.Lock()
        self._heartbeat_task: asyncio.Task[None] | None = None
        self._spawn_failures: list[float] = []
        self._breaker_open_until: float = 0.0
        self._started = False
        self._closing = False

    # -- lifecycle ------------------------------------------------------

    @property
    def state(self) -> WorkerState:
        return self._state

    @property
    def handshake(self) -> Handshake | None:
        return self._handshake

    @property
    def healthy(self) -> bool:
        return self._state in (WorkerState.READY, WorkerState.IDLE, WorkerState.BUSY) and not self.breaker_open

    @property
    def breaker_open(self) -> bool:
        return time.monotonic() < self._breaker_open_until

    def capability(self, name: str, default: bool = False) -> bool:
        if not self._handshake:
            return default
        return self._handshake.capability(name, default)

    async def start(self) -> None:
        if self._started:
            return
        self._started = True
        await self._spawn_and_handshake()

    async def stop(self) -> None:
        self._closing = True
        if self._heartbeat_task:
            self._heartbeat_task.cancel()
        futs = list(self._pending.values())
        for f in futs:
            if not f.done():
                f.set_exception(ServiceError("ENGINE_CRASHED", "worker shutting down"))
        self._pending.clear()
        if self._transport:
            await self._transport.stop()
        self._transport = None
        self._state = WorkerState.DEAD

    # -- request path ---------------------------------------------------

    async def request(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        async with self._lock:
            if self._closing:
                raise ServiceError("ENGINE_CRASHED", "worker closing")
            if self.breaker_open:
                raise ServiceError("ENGINE_CRASHED", "circuit breaker open", retryable=True)
            if self._state == WorkerState.DEAD:
                await self._respawn()
            if self._state != WorkerState.READY and self._state != WorkerState.IDLE and self._state != WorkerState.BUSY:
                await self._ensure_ready()
            if self._state == WorkerState.BUSY:
                # serialize stateful asks; queue until ready
                pass
            self._state = WorkerState.BUSY
        timeout = timeout or self.call_timeout
        fut = self._protocol.register(id := self._protocol.ids.next_id_sync())  # type: ignore[arg-type]
        self._pending[id] = fut
        line = self._protocol.encode_request(method, params, id=id)
        try:
            assert self._transport
            await self._transport.write_line(line)
            try:
                resp = await asyncio.wait_for(fut, timeout=timeout)
            except asyncio.TimeoutError:
                self._protocol.deregister(id)
                self._pending.pop(id, None)
                # cancel attempt then kill
                try:
                    cancel_line = self._protocol.encode_request(
                        f"{method}.cancel", {"id": id}, id=self._protocol.ids.next_id_sync()
                    )
                    await self._transport.write_line(cancel_line)
                except Exception:
                    pass
                await self._kill()
                raise ServiceError("ENGINE_TIMEOUT", f"request timed out after {timeout}s", retryable=True)
            return self._resolve(resp)
        finally:
            self._protocol.deregister(id)
            self._pending.pop(id, None)
            async with self._lock:
                if self._state == WorkerState.BUSY:
                    self._state = WorkerState.IDLE

    async def stream(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        on_event: Callable[[dict[str, Any]], None],
        timeout: float | None = None,
    ) -> dict[str, Any]:
        job_id = str(params.get("job_id") or params.get("run_id") or "job") if params else "job"
        self._protocol.on_stream(job_id, on_event)
        try:
            return await self.request(method, params, timeout=timeout)
        finally:
            self._protocol.remove_stream(job_id)

    def _resolve(self, resp: api_engine.EngineResponse) -> dict[str, Any]:
        if resp.error is not None:
            raise service_error_from_wire(resp.error.model_dump())
        return resp.result or {}

    # -- internal -------------------------------------------------------

    async def _ensure_ready(self) -> None:
        if self._state in (WorkerState.READY, WorkerState.IDLE, WorkerState.BUSY):
            return
        await self._spawn_and_handshake()

    async def _spawn_and_handshake(self) -> None:
        self._state = WorkerState.SPAWNED
        last_err: Exception | None = None
        for delay in self.spawn_backoff:
            try:
                self._protocol = Protocol()
                transport = self._transport_factory()
                await transport.start()
                transport.bind_protocol(self._protocol)
                self._transport = transport
                # handshake — register the id so _read_stdout/on_response resolves the future
                hs_id = self._protocol.ids.next_id_sync()
                fut = self._protocol.register(hs_id)
                line = Protocol.initialize_line(id=hs_id)
                await transport.write_line(line)
                resp = await asyncio.wait_for(fut, timeout=self.call_timeout)
                if resp is None:
                    raise ProtocolError("handshake returned an event, not a response")
                self._handshake = Handshake(resp.result or {})
                self._state = WorkerState.READY
                self._start_heartbeat()
                return
            except (BridgeNotFound, TransportError, ProtocolError, OSError) as exc:
                last_err = exc
                await asyncio.sleep(delay)
        # breaker
        now = time.monotonic()
        self._spawn_failures = [t for t in self._spawn_failures if now - t < self.breaker_window]
        self._spawn_failures.append(now)
        if len(self._spawn_failures) >= self.max_spawn_failures:
            self._breaker_open_until = now + self.breaker_cooldown
        self._state = WorkerState.DEAD
        raise ServiceError(
            "ENGINE_CRASHED",
            f"failed to spawn/handshake engine worker: {last_err}",
            retryable=True,
            hint="check QWAN_ENGINE_BRIDGE and `qwan-studio doctor`",
        ) from last_err

    async def _respawn(self) -> None:
        self._state = WorkerState.DEAD
        await self._spawn_and_handshake()

    async def _kill(self) -> None:
        self._state = WorkerState.DEAD
        try:
            if self._transport:
                await self._transport.stop(timeout=5.0)
        except Exception:
            pass
        self._transport = None
        self._handshake = None
        self._protocol = Protocol()
        # fail pending
        for f in list(self._pending.values()):
            if not f.done():
                f.set_exception(ServiceError("ENGINE_CRASHED", "worker died mid-request", retryable=True))
        self._pending.clear()

    def _start_heartbeat(self) -> None:
        if self._heartbeat_task:
            self._heartbeat_task.cancel()
        self._heartbeat_task = asyncio.create_task(self._heartbeat_loop(), name=f"worker-{self.worker_id}-heartbeat")

    async def _heartbeat_loop(self) -> None:
        misses = 0
        while not self._closing and self._state != WorkerState.DEAD:
            try:
                await asyncio.sleep(self.heartbeat_interval)
                if self._closing:
                    break
                # ping only when idle to avoid perturbing in-flight work
                if self._state in (WorkerState.READY, WorkerState.IDLE):
                    try:
                        fut = self._protocol.register(id := self._protocol.ids.next_id_sync())  # type: ignore[arg-type]
                        assert self._transport
                        await self._transport.write_line(self._protocol.encode_request("ping", id=id))
                        resp = await asyncio.wait_for(fut, timeout=self.heartbeat_interval)
                        self._protocol.deregister(id)
                        self._pending.pop(id, None)
                        misses = 0
                    except Exception:
                        misses += 1
                        if misses >= self.heartbeat_miss_limit:
                            await self._kill()
                            return
            except asyncio.CancelledError:
                return

    def event_handler(self) -> Callable[[dict[str, Any]], None]:
        return self._protocol.on_response  # type: ignore[return-value]
