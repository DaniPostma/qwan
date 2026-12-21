"""Ask service (§4.8, §6.1.2 ask)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, Field

from ..api import engine as api_engine
from ..api.base import ServiceError, empty_object
from ..engine.client import EngineClient
from ..store.database import Store

__all__ = ["AskRequest", "AskService"]


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=8192)
    bank_id: str | None = None
    session_id: str | None = None
    save_session: bool = False
    use_context: bool = True
    options: api_engine.AskOptions = Field(default_factory=api_engine.AskOptions)
    want_proof: str = "auto"
    timeout: float | None = None


class AskService:
    def __init__(self, engine: EngineClient, store: Store | None = None) -> None:
        self.engine = engine
        self.store = store

    async def ask(self, req: AskRequest, *, bank_id: str | None = None) -> api_engine.AskResult:
        target_bank = bank_id or req.bank_id
        if not target_bank:
            raise ServiceError("BANK_NOT_FOUND", "no bank configured", hint="pass --bank or run `qwan-studio init` first")
        # Ensure the bank is open on the worker that will handle the ask.
        # bank.open is idempotent; calling it again on an already-open bank is a no-op.
        await self.engine.request("bank.open", {"path": target_bank}, bank_id=target_bank)
        params: dict[str, Any] = {
            "bank_id": target_bank,
            "question": req.question,
            "options": req.options.model_dump(),
            "want_proof": req.want_proof,
        }
        if req.session_id:
            params["session_id"] = req.session_id
        if req.use_context:
            params["context"] = {"turns": 2, "query_ids": []}
        result = await self.engine.request("ask", params, bank_id=target_bank, timeout=req.timeout)
        inner = api_engine.AskResultInner.model_validate(result)
        ask_result = api_engine.AskResult(result=inner)
        if self.store is not None:
            self._persist(target_bank, req, ask_result)
        return ask_result

    def _persist(self, bank_id: str, req: AskRequest, res: api_engine.AskResult) -> None:
        from ..store.repositories import Repository
        repo = Repository(self.store)
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
        ps = res.result.proof_summary
        session_id = req.session_id
        if session_id:
            try:
                existing = repo.get_session(session_id)
                if existing is None:
                    repo.upsert_session(session_id, "cli", res.result.bank_digest,
                                        req.question[:80] or "Untitled")
            except Exception:
                pass
        else:
            # One-shot queries are not listed as sessions but are still counted
            # by local analytics; keep them under a hidden session row.
            session_id = "ses_oneshot"
            try:
                conn = self.store.writer()
                conn.execute(
                    "INSERT INTO sessions (id, client_id, bank_digest, title, created_at, "
                    "updated_at, deleted_at, meta_json) VALUES (?, 'cli', ?, 'One-shot queries', "
                    "?, ?, ?, '{}') ON CONFLICT(id) DO UPDATE SET updated_at=excluded.updated_at",
                    (session_id, res.result.bank_digest, now, now, now))
                conn.commit()
            except Exception:
                pass
        try:
            row = self.store.fetchone(
                "SELECT COALESCE(MAX(ordinal), 0) AS m FROM query_cards WHERE session_id=?",
                (session_id,))
            ordinal = int(row["m"]) + 1 if row else 1
            conn = self.store.writer()
            conn.execute(
                "INSERT INTO query_cards (id, session_id, ordinal, question, answer, status, reason_code, "
                "proof_id, bank_digest, options_json, context_json, timing_json, nearest_misses_json, "
                "warnings_json, created_at, completed_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET status=excluded.status, answer=excluded.answer, "
                "reason_code=excluded.reason_code, proof_id=excluded.proof_id",
                (
                    res.result.query_id, session_id, ordinal, req.question, res.result.answer,
                    res.result.status, res.result.reason_code, res.result.proof_id, bank_id,
                    json.dumps(req.options.model_dump()), json.dumps({}),
                    json.dumps(res.result.timing_ms.model_dump()),
                    json.dumps([m.model_dump() for m in res.result.nearest_misses]),
                    json.dumps(res.result.warnings), now, now,
                ))
            conn.commit()
        except Exception:
            pass
        if res.result.proof_id and res.result.proof is not None:
            repo.upsert_proof(
                res.result.proof_id, bank_id, ps.admitted, ps.abstained,
                req.question, res.result.answer,
                json.dumps(res.result.proof, sort_keys=True),
                root=ps.root, rejection=ps.rejection or "",
                consistency_energy=ps.energy, consistency_threshold=ps.energy_threshold,
                spectral_gap_value=ps.spectral_gap, spectral_gap_threshold=ps.spectral_gap_threshold,
                confidence=None, node_count=ps.nodes, source_count=ps.sources,
            )
