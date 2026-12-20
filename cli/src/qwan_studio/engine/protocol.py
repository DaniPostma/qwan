"""Engine protocol framing: request/response models, id allocator, handshake, event demux.

Builds on the Pydantic models in :mod:`qwan_studio.api.engine`. Does not spawn
any process; transport and worker handle the bridge.
"""

from __future__ import annotations

import asyncio
from collections import defaultdict
from typing import Any, Callable

from ..api import engine as api_engine
from ..api.base import EngineRequest, EngineResponse, ErrorDetail, Status, empty_object, utc_now_iso

EventHandler = Callable[[dict[str, Any]], None]


class ProtocolError(Exception):
    """Raised on malformed wire frames / protocol violations."""


class IdAllocator:
    """Monotonic request-id allocator per connection."""

    def __init__(self, start: int = 1) -> None:
        self._next = start
        self._lock = asyncio.Lock()

    async def next_id(self) -> int:
        async with self._lock:
        # pragma: no branch - trivial
            nid = self._next
            self._next += 1
            return nid

    def next_id_sync(self) -> int:
        nid = self._next
        self._next += 1
        return nid


class Protocol:
    """Encodes/decodes wire lines and demuxes responses vs events."""

    def __init__(self) -> None:
        self.ids = IdAllocator()
        # pending request id -> Future
        self._pending: dict[int | str, asyncio.Future[EngineResponse]] = {}
        # event handlers keyed by event kind or job id
        self._event_handlers: dict[str, list[EventHandler]] = defaultdict(list)
        self._stream_handlers: dict[str, list[EventHandler]] = defaultdict(list)

    # -- encoding -------------------------------------------------------

    def encode_request(self, method: str, params: dict[str, Any] | None = None, id: int | str | None = None) -> str:
        if id is None:
            # sync allocator; callers in async context use next_id via submit
            id = self.ids.next_id_sync()
        req = api_engine.engine_request(method, params, id=id)
        return req.model_dump_json() + "\n"

    def encode_response(self, response: EngineResponse) -> str:
        return response.model_dump_json() + "\n"

    # -- pending request management -------------------------------------

    def register(self, id: int | str) -> asyncio.Future[EngineResponse]:
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[EngineResponse] = loop.create_future()
        self._pending[id] = fut
        return fut

    def deregister(self, id: int | str) -> None:
        self._pending.pop(id, None)

    def has_pending(self, id: int | str) -> bool:
        return id in self._pending

    # -- demux ----------------------------------------------------------

    def on_response(self, line: str) -> EngineResponse | None:
        """Parse one wire line. Returns a response if it resolves a pending id,
        None if it is a pure event (event handlers are invoked inline)."""
        import json

        try:
            obj = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ProtocolError(f"invalid JSON frame: {exc}") from exc
        if not isinstance(obj, dict):
            raise ProtocolError("frame is not a JSON object")
        rid = obj.get("id")
        # streaming job.event / job.log lines carry no matching request id
        kind = obj.get("kind") or obj.get("method")
        if rid is None or rid not in self._pending:
            event = obj
            self._dispatch_event(event)
            return None
        fut = self._pending.pop(rid)
        # validate minimal envelope
        resp = EngineResponse(
            id=rid,
            schema_version=obj.get("schema_version", 1),
            kind=str(obj.get("kind", "")),
            status=obj.get("status", "ok"),
            result=obj.get("result"),
            error=ErrorDetail(**obj["error"]) if obj.get("error") else None,
        )
        if not fut.done():
            fut.set_result(resp)
        return resp

    def _dispatch_event(self, event: dict[str, Any]) -> None:
        kind = str(event.get("kind") or event.get("method") or "")
        job_id = event.get("job_id") or event.get("run_id")
        handlers = list(self._event_handlers.get(kind, []))
        if job_id:
            handlers += list(self._stream_handlers.get(str(job_id), []))
        for h in handlers:
            try:
                h(event)
            except Exception:
                # event handlers must never break the reader loop
                pass

    def on_event(self, kind: str, handler: EventHandler) -> None:
        self._event_handlers[kind].append(handler)

    def on_stream(self, job_id: str, handler: EventHandler) -> None:
        self._stream_handlers[str(job_id)].append(handler)

    def remove_stream(self, job_id: str) -> None:
        self._stream_handlers.pop(str(job_id), None)

    # -- request building helpers --------------------------------------

    def request_line(self, method: str, params: dict[str, Any] | None = None) -> tuple[int, str]:
        """Assign an id and return (id, encoded line) for the transport to write."""
        id = self.ids.next_id_sync()
        return id, self.encode_request(method, params, id=id)

    @staticmethod
    def initialize_line(client: str = "qwan-studio/1.0.0", id: int = 1) -> str:
        return api_engine.initialize_request(
            client=client, protocol_version=1, id=id
        ).model_dump_json() + "\n"

    @staticmethod
    def error_response(id: int | str, code: str, message: str, **kw: Any) -> str:
        resp = EngineResponse(
            id=id,
            schema_version=1,
            kind="error",
            status="error",
            error=ErrorDetail(code=code, message=message, **kw),
        )
        return resp.model_dump_json() + "\n"


class Handshake:
    """Result of the initialize handshake."""

    def __init__(self, result: dict[str, Any]) -> None:
        self.engine_version: str = result.get("engine_version", "unknown")
        self.protocol_version: int = int(result.get("protocol_version", 1))
        self.bank_format: str = result.get("bank_format", "unknown")
        self.compiler_version: str | None = result.get("compiler_version")
        self.capabilities: dict[str, Any] = result.get("capabilities") or {}
        self.limits: dict[str, Any] = result.get("limits") or {}
        self.raw: dict[str, Any] = result

    def capability(self, name: str, default: bool = False) -> bool:
        return bool(self.capabilities.get(name, default))

    def limit(self, name: str, default: Any = None) -> Any:
        return self.limits.get(name, default)
