"""Train service (stub, §4.8 train)."""

from __future__ import annotations

from pydantic import BaseModel

from ..api.base import ServiceError

__all__ = ["TrainRequest", "TrainService"]


class TrainRequest(BaseModel):
    subject: str
    budget: str | None = None
    detach: bool = False


class TrainService:
    async def start(self, req: TrainRequest) -> dict:
        raise ServiceError("CAPABILITY_GAP", "train loop runner not yet wired (M2)",
                           hint="use `qwan-studio compile` and `qwan-studio ask` directly")
