"""Plugins service (stub, §4.8 plugins)."""

from __future__ import annotations

from pydantic import BaseModel

__all__ = ["PluginsRequest", "PluginsService"]


class PluginsRequest(BaseModel):
    id: str
    enabled: bool | None = None
    trust_token: str | None = None


class PluginsService:
    def list(self) -> dict:
        return {"plugins": []}

    def update(self, req: PluginsRequest) -> dict:
        return {"id": req.id, "enabled": bool(req.enabled), "info": {}}
