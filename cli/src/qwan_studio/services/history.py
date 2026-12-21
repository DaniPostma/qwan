"""History service (stub, §4.8 history)."""

from __future__ import annotations

from pydantic import BaseModel

__all__ = ["HistoryRequest", "HistoryService"]


class HistoryRequest(BaseModel):
    client_id: str = "cli"
    limit: int = 50


class HistoryService:
    def commands(self, req: HistoryRequest) -> dict:
        return {"entries": []}
