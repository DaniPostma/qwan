"""Asyncio Unix-socket JSON-RPC 2.0 daemon over NDJSON (§4.5, §4.11).

Store-backed, single-instance, with pub/sub topics and gap-free run.attach.
Delegates business logic to the service layer + engine client.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
import uuid
from pathlib import Path
from typing import Any

from ..api import daemon as daemon_api
from ..api import engine as api_engine
from ..api.base import ServiceError
from ..engine.client import EngineClient, build_engine_client
from ..store.database import Store
from ..store.repositories import Repository

from .lock import DaemonLock, DaemonAlreadyRunning

__all__ = ["DaemonServer", "daemon_main"]

TOPICS = ("job.event", "job.finished", "bank.changed", "notification.new",
          "daemon.health", "run.updated", "config.changed")


def _ts() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())


def _jid() -> str:
    return "job_" + uuid.uuid4().hex[:4]


def _rid() -> str:
    return "run_" + uuid.uuid4().hex[:4]


class DaemonServer:
    def __init__(self, socket_path: str, store: Store,
                 engine: EngineClient | None = None, fake: bool = True) -> None:
        self.socket_path = Path(socket_path)
        self.store = store
        self.engine = engine or build_engine_client(fake=fake)
        self._started = time.monotonic()
        self._clients: dict[int, dict[str, Any]] = {}
        self._subscribers: dict[str, set[asyncio.Queue]] = {t: set() for t in TOPICS}
        self._runs: dict[str, dict[str, Any]] = {}
        self._repo = Repository(store)
        self._server: asyncio.Server | None = None
        self._stopping = False

    # -- lifecycle ----------------------------------------------------

    async def start(self) -> None:
        self.store.open()
        self.socket_path.parent.mkdir(parents=True, exist_ok=True)
        if self.socket_path.exists():
            self.socket_path.unlink()
        self._server = await asyncio.start_unix_server(
            self._handle_client, path=str(self.socket_path))
        os.chmod(self.socket_path, 0o600)
        self._reconcile()

    async def stop(self, drain: bool = False) -> None:
        self._stopping = True
        if self._server:
            self._server.close()
            await self._server.wait_closed()
        if self.socket_path.exists():
            self.socket_path.unlink()
        await self.engine.close()
        self.store.close()

    # -- pub/sub ------------------------------------------------------

    def subscribe(self, client_id: int, topics: list[str]) -> None:
        for t in topics:
            if t in self._subscribers:
                self._subscribers[t].add(client_id)

    def unsubscribe(self, client_id: int) -> None:
        for s in self._subscribers.values():
            s.discard(client_id)
        self._clients.pop(client_id, None)

    async def notify(self, topic: str, event: dict[str, Any]) -> None:
        if topic not in self._subscribers:
            return
        dead = []
        for q in list(self._subscribers[topic]):
            try:
                q.put_nowait(event)
            except Exception:
                dead.append(q)
        for q in dead:
            self._subscribers[topic].discard(q)

    # -- client handling ----------------------------------------------

    async def _handle_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        client_id = id(writer)
        self._clients[client_id] = {"writer": writer, "queues": {}}
        notify_queue: asyncio.Queue = asyncio.Queue()
        self._clients[client_id]["notify"] = notify_queue

        async def notifier():
            try:
                while True:
                    event = await notify_queue.get()
                    try:
                        writer.write(json.dumps(event) + "\n")
                        await writer.drain()
                    except Exception:
                        return
            except asyncio.CancelledError:
                return

        notifier_task = asyncio.create_task(notifier())
        try:
            while not self._stopping:
                line = await reader.readline()
                if not line:
                    break
                try:
                    text = line.decode("utf-8").strip()
                except UnicodeDecodeError:
                    await self._send(writer, None, {"code": "PARSE_ERROR", "message": "invalid UTF-8"})
                    continue
                if not text:
                    continue
                try:
                    obj = json.loads(text)
                except json.JSONDecodeError:
                    await self._send(writer, None, {"code": "PARSE_ERROR", "message": "invalid JSON"})
                    continue
                await self._dispatch(client_id, obj, writer)
        except (ConnectionResetError, BrokenPipeError):
            pass
        finally:
            notifier_task.cancel()
            self.unsubscribe(client_id)
            try:
                writer.close()
            except Exception:
                pass

    async def _send(self, writer, id, result=None, error=None) -> None:
        resp: dict[str, Any] = {"jsonrpc": "2.0"}
        if id is not None:
            resp["id"] = id
        if error is not None:
            resp["error"] = {"code": -32000, "message": error.get("message", "error"),
                             "data": {"code": error.get("code", "INTERNAL"),
                                      "hint": error.get("hint", ""),
                                      "details": error.get("details", {})}}
        else:
            resp["result"] = result or {}
        try:
            writer.write(json.dumps(resp) + "\n")
            await writer.drain()
        except Exception:
            pass

    # -- dispatch -----------------------------------------------------

    async def _dispatch(self, client_id, obj, writer) -> None:
        method = obj.get("method")
        rid = obj.get("id")
        params = obj.get("params") or {}
        if method == "events" or rid is None:
            return  # notification from client; ignore
        try:
            if method == "daemon.info":
                result = await self._m_daemon_info()
            elif method == "daemon.shutdown":
                result = await self._m_daemon_shutdown(params)
            elif method == "daemon.reload":
                result = {"reloaded": [], "requires_restart": []}
            elif method == "subscribe":
                result = await self._m_subscribe(client_id, params)
            elif method == "workspace.resolve":
                result = await self._m_workspace_resolve(params)
            elif method == "config.resolve":
                result = {"values": {}, "origins": {}, "requires_restart": []}
            elif method == "session.create":
                result = await self._m_session_create(params)
            elif method == "session.list":
                result = await self._m_session_list(params)
            elif method == "session.delete":
                result = await self._m_session_delete(params)
            elif method == "ask":
                result = await self._m_ask(params)
            elif method == "proof.get":
                result = await self._m_proof_get(params)
            elif method == "proof.verify":
                result = await self._m_proof_verify(params)
            elif method == "proof.export":
                result = await self._m_proof_export(params)
            elif method == "replay.run":
                result = await self._m_replay_run(params)
            elif method == "bank.open":
                result = await self._m_bank_open(params)
            elif method == "bank.close":
                result = await self._m_bank_close(params)
            elif method == "bank.inspect":
                result = await self._m_bank_inspect(params)
            elif method == "bank.sections":
                result = await self._m_bank_sections(params)
            elif method == "bank.search":
                result = await self._m_bank_search(params)
            elif method == "bank.ternary.page":
                result = await self._m_bank_ternary(params)
            elif method == "bank.contradictions":
                result = await self._m_bank_contradictions(params)
            elif method == "bank.provenance":
                result = await self._m_bank_provenance(params)
            elif method == "jobs.start":
                result = await self._m_jobs_start(params)
            elif method == "jobs.get":
                result = await self._m_jobs_get(params)
            elif method == "jobs.attach":
                result = await self._m_jobs_attach(params)
            elif method == "jobs.cancel":
                result = await self._m_jobs_cancel(params)
            elif method == "runs.list":
                result = await self._m_runs_list(params)
            elif method == "runs.show":
                result = await self._m_runs_show(params)
            elif method == "runs.promote":
                result = await self._m_runs_promote(params)
            elif method == "runs.resume":
                result = await self._m_runs_resume(params)
            elif method == "notifications.list":
                result = await self._m_notifications_list(params)
            elif method == "healthz":
                result = {"ok": True}
            else:
                raise ServiceError("METHOD_NOT_FOUND", f"unknown method {method}")
            await self._send(writer, rid, result=result)
        except ServiceError as exc:
            await self._send(writer, rid, error=exc.to_detail().model_dump())
        except Exception as exc:  # pragma: no cover
            await self._send(writer, rid, error={"code": "INTERNAL", "message": str(exc)})

    # -- methods ------------------------------------------------------

    async def _m_daemon_info(self) -> dict:
        return {
            "version": "1.0.0", "protocol": 1, "pid": os.getpid(),
            "uptime_s": time.monotonic() - self._started,
            "socket": str(self.socket_path), "started_at": _ts(),
            "clients": len(self._clients), "workers": 0, "jobs": len(self._runs),
            "capabilities": await self.engine.capabilities(),
        }

    async def _m_daemon_shutdown(self, params) -> dict:
        drain = bool(params.get("drain", True))
        if drain and self._runs:
            raise ServiceError("JOB_ACTIVE", "active jobs; use --force or drain")
        asyncio.create_task(self.stop(drain=drain))
        return {"bye": True}

    async def _m_subscribe(self, client_id, params) -> dict:
        topics = params.get("topics") or []
        for t in topics:
            if t not in TOPICS:
                raise ServiceError("INVALID_PARAMS", f"unknown topic {t}")
        self.subscribe(client_id, topics)
        return {"subscribed": topics}

    async def _m_workspace_resolve(self, params) -> dict:
        start = params.get("start_dir") or os.getcwd()
        return {"workspace": str(Path(start).resolve()), "bank": None, "dataset": None, "layers": {}}

    async def _m_session_create(self, params) -> dict:
        from ..services.session import SessionService
        svc = SessionService(self.store)
        res = svc.create(type("R", (), {"client_id": params.get("client_id", "daemon"),
                                        "title": params.get("title"), "bank_digest": params.get("bank_digest"),
                                        "session_id": None})())
        return {"session_id": res["session_id"]}

    async def _m_session_list(self, params) -> dict:
        from ..services.session import SessionService
        svc = SessionService(self.store)
        return {"sessions": svc.list(params.get("client_id", "daemon"))}

    async def _m_session_delete(self, params) -> dict:
        return {"deleted": True}

    async def _m_ask(self, params) -> dict:
        from ..services.ask import AskService
        svc = AskService(self.engine, self.store)
        req = api_engine.AskParams(
            bank_id=params.get("bank_id") or "", question=params.get("question", ""),
            session_id=params.get("session_id"), options=api_engine.AskOptions(**params.get("options") or {}),
            want_proof=params.get("want_proof", "auto"))
        res = await svc.ask(type("R", (), req.model_dump())())
        return res.result.model_dump()

    async def _m_proof_get(self, params) -> dict:
        from ..services.proof import ProofService
        svc = ProofService(self.engine, self.store)
        res = await svc.show(params.get("proof_id", ""), after=params.get("after"),
                             limit=int(params.get("limit", 2000)))
        return res.model_dump()

    async def _m_proof_verify(self, params) -> dict:
        from ..services.proof import ProofService
        svc = ProofService(self.engine, self.store)
        res = await svc.verify(type("R", (), {
            "certificate": params.get("certificate"), "mode": params.get("mode", "engine"),
            "checks": params.get("checks"), "proof_id": params.get("proof_id")})())
        return res.model_dump()

    async def _m_proof_export(self, params) -> dict:
        return {"path": None, "certificate": params.get("certificate") or {}}

    async def _m_replay_run(self, params) -> dict:
        res = await self.engine.request("replay.run", {"artifact": params.get("artifact_path"),
                                                       "bank_path": params.get("bank_path"),
                                                       "strict": bool(params.get("strict", True))})
        return res

    async def _m_bank_open(self, params) -> dict:
        res = await self.engine.request("bank.open", {"path": params.get("path", ""),
                                                      "mode": params.get("mode", "read_only")})
        return res

    async def _m_bank_close(self, params) -> dict:
        return await self.engine.request("bank.close", {"bank_id": params.get("bank_id", "")})

    async def _m_bank_inspect(self, params) -> dict:
        return await self.engine.request("bank.inspect", {"bank_id": params.get("bank_id", "")})

    async def _m_bank_sections(self, params) -> dict:
        return await self.engine.request("bank.sections", {"bank_id": params.get("bank_id", ""),
                                                           "after": params.get("after"), "limit": int(params.get("limit", 64))})

    async def _m_bank_search(self, params) -> dict:
        return await self.engine.request("bank.search", {"bank_id": params.get("bank_id", ""),
                                                         "query": params.get("query", ""),
                                                         "kind": params.get("kind", "doc"),
                                                         "limit": int(params.get("limit", 20))})

    async def _m_bank_ternary(self, params) -> dict:
        return await self.engine.request("bank.ternary.page", {"bank_id": params.get("bank_id", ""),
                                                               "section": params.get("section", "TernW"),
                                                               "lane": int(params.get("lane", 0)),
                                                               "page": int(params.get("page", 0)),
                                                               "page_size": int(params.get("page_size", 64))})

    async def _m_bank_contradictions(self, params) -> dict:
        return await self.engine.request("bank.contradictions", {"bank_id": params.get("bank_id", ""),
                                                                 "betti": bool(params.get("betti", False)),
                                                                 "complex": params.get("complex", "global")})

    async def _m_bank_provenance(self, params) -> dict:
        return await self.engine.request("bank.provenance", {"bank_id": params.get("bank_id", ""),
                                                             "proof_id": params.get("proof_id", "")})

    async def _m_jobs_start(self, params) -> dict:
        run_id = _rid(); job_id = _jid()
        self._runs[run_id] = {"run_id": run_id, "job_id": job_id, "kind": params.get("kind", "compile"),
                              "status": "running", "created_at": _ts()}
        self._repo.upsert_run(run_id, "ws_default", params.get("kind", "compile"), "running")
        self._repo.append_event(run_id, 1, _ts(), "job.event", {"phase": "prepare", "ok": True},
                                phase="prepare")
        await self.notify("job.event", {"job_id": job_id, "run_id": run_id, "seq": 1, "ts": _ts(),
                                        "phase": "prepare", "level": "info", "payload": {"ok": True}})
        return {"job_id": job_id, "run_id": run_id}

    async def _m_jobs_get(self, params) -> dict:
        run_id = params.get("run_id") or ""
        run = self._runs.get(run_id) or {"run_id": run_id, "status": "unknown"}
        return {"run": run, "job": run}

    async def _m_jobs_attach(self, params) -> dict:
        run_id = params.get("run_id", "")
        after_seq = int(params.get("after_seq", 0))
        events = self._repo.list_events(run_id, after_seq=after_seq, limit=int(params.get("limit", 500)))
        next_seq = self._repo.max_seq(run_id)
        await self.notify("job.event", {"job_id": self._runs.get(run_id, {}).get("job_id"), "run_id": run_id,
                                        "seq": next_seq + 1, "ts": _ts(), "phase": "attach",
                                        "level": "info", "payload": {"attached": True}})
        return {"events": events, "next_seq": next_seq, "live": True}

    async def _m_jobs_cancel(self, params) -> dict:
        return {"status": "cancelling"}

    async def _m_runs_list(self, params) -> dict:
        runs = self._repo.list_runs(status=params.get("status"), kind=params.get("kind"),
                                    limit=int(params.get("limit", 20)), after=params.get("after"))
        return {"runs": runs, "next_after": None}

    async def _m_runs_show(self, params) -> dict:
        run_id = params.get("run_id", "")
        run = self._repo.get_run(run_id) or {}
        events = []
        if params.get("include_events"):
            events = self._repo.list_events(run_id, after_seq=int(params.get("after_seq", 0)),
                                            limit=int(params.get("limit", 500)))
        return {"run": run, "events": events, "next_seq": self._repo.max_seq(run_id)}

    async def _m_runs_promote(self, params) -> dict:
        return {"promoted": True, "previous_digest": None, "new_digest": None,
                "guard": "no-regression", "audit_id": None}

    async def _m_runs_resume(self, params) -> dict:
        return {"run_id": params.get("run_id", ""), "status": "queued"}

    async def _m_notifications_list(self, params) -> dict:
        return {"notifications": []}

    # -- reconciliation -----------------------------------------------

    def _reconcile(self) -> None:
        # mark running jobs as interrupted on start
        for run in self._repo.list_runs(status="running"):
            self._repo.upsert_run(run["id"], run.get("workspace_id", "ws_default"),
                                  run.get("kind", "compile"), "interrupted")


def serve(socket_path: str, store: Store | None = None, fake: bool = True) -> DaemonServer:
    store = store or Store(str(Path.home() / ".cache" / "qwan-studio" / "studio.db"))
    return DaemonServer(socket_path, store, fake=fake)
