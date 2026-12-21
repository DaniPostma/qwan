"""Eval service (stub, §4.8 eval)."""

from __future__ import annotations

from pydantic import BaseModel

from ..api.base import ServiceError

__all__ = ["EvalRequest", "EvalService"]


class EvalRequest(BaseModel):
    suite: str
    bank: str | None = None
    baseline: str | None = None


class EvalService:
    async def run(self, req: EvalRequest) -> dict:
        raise ServiceError("CAPABILITY_GAP", "eval runner not yet wired (M2)",
                           hint="use `qwan-studio ask` per probe manually")
