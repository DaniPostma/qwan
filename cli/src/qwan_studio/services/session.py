"""Session service (§4.8 session)."""

from __future__ import annotations

from pydantic import BaseModel, Field

from ..api.base import ServiceError
from ..store.database import Store

__all__ = ["SessionRequest", "SessionService"]


class SessionRequest(BaseModel):
    client_id: str = "cli"
    title: str | None = None
    bank_digest: str | None = None
    session_id: str | None = None
    include_archived: bool = False


class SessionService:
    def __init__(self, store: Store | None = None) -> None:
        self.store = store

    def create(self, req: SessionRequest) -> dict[str, Any]:
        if self.store is None:
            return {"session_id": "ses_" + req.client_id[:4]}
        from ..store.repositories import Repository
        import hashlib
        repo = Repository(self.store)
        sid = req.session_id or "ses_" + hashlib.sha256((req.client_id + req.title or "" + str(__import__("time").time())).encode()).hexdigest()[:8]
        repo.upsert_session(sid, req.client_id, req.bank_digest or "", req.title or "Untitled")
        return {"session_id": sid}

    def list(self, client_id: str) -> list[dict[str, Any]]:
        if self.store is None:
            return []
        from ..store.repositories import Repository
        repo = Repository(self.store)
        return repo.list_sessions(client_id)

    def delete(self, client_id: str, session_id: str) -> dict[str, Any]:
        if self.store is None:
            return {"deleted": True}
        from ..store.repositories import Repository
        repo = Repository(self.store)
        repo.delete_session(session_id)
        return {"deleted": True}
