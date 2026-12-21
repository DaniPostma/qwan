"""Bank service (§4.8 bank). Pass-through to the engine with cached metadata."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from ..api import engine as api_engine

__all__ = ["BankRequest", "BankService"]


class BankRequest(BaseModel):
    bank_id: str | None = None
    path: str | None = None
    query: str | None = None
    kind: str = "doc"
    limit: int = 20
    lane: int | None = None
    page: int = 0
    page_size: int = 64
    section: str = "TernW"
    betti: bool = False
    complex: str = "global"
    proof_id: str | None = None


class BankService:
    def __init__(self, engine) -> None:
        self.engine = engine

    async def inspect(self, bank_id: str) -> api_engine.BankInspectResult:
        result = await self.engine.request("bank.inspect", {"bank_id": bank_id})
        return api_engine.BankInspectResult.model_validate(result)

    async def open(self, path: str, mode: str = "read_only") -> api_engine.BankOpenResult:
        result = await self.engine.request("bank.open", {"path": path, "mode": mode})
        return api_engine.BankOpenResult.model_validate(result)

    async def close(self, bank_id: str) -> dict[str, Any]:
        return await self.engine.request("bank.close", {"bank_id": bank_id})

    async def search(self, bank_id: str, query: str, kind: str = "doc",
                     limit: int = 20) -> api_engine.BankSearchResult:
        result = await self.engine.request("bank.search",
                                           {"bank_id": bank_id, "query": query, "kind": kind, "limit": limit})
        return api_engine.BankSearchResult.model_validate(result)

    async def ternary_page(self, bank_id: str, lane: int, section: str = "TernW",
                           page: int = 0, page_size: int = 64) -> api_engine.BankTernaryPageResult:
        result = await self.engine.request("bank.ternary.page",
                                           {"bank_id": bank_id, "section": section, "lane": lane,
                                            "page": page, "page_size": page_size})
        return api_engine.BankTernaryPageResult.model_validate(result)

    async def contradictions(self, bank_id: str, betti: bool = False,
                             complex: str = "global") -> api_engine.BankContradictionsResult:
        result = await self.engine.request("bank.contradictions",
                                           {"bank_id": bank_id, "betti": betti, "complex": complex})
        return api_engine.BankContradictionsResult.model_validate(result)

    async def provenance(self, bank_id: str, proof_id: str) -> api_engine.BankProvenanceResult:
        result = await self.engine.request("bank.provenance", {"bank_id": bank_id, "proof_id": proof_id})
        return api_engine.BankProvenanceResult.model_validate(result)
