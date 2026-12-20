"""Daemon administration service (stub, §4.8 daemon_admin)."""

from __future__ import annotations

from pydantic import BaseModel

__all__ = ["DaemonAdminRequest", "DaemonAdminService"]


class DaemonAdminRequest(BaseModel):
    drain: bool = False
    timeout: str = "60s"
    follow: bool = False
    lines: int = 50


class DaemonAdminService:
    def __init__(self) -> None:
        self._server = None

    async def ensure_running(self) -> dict:
        return {"running": False, "socket": None, "mode": "off"}

    async def start(self, foreground: bool = False) -> dict:
        return {"started": False, "socket": None}

    async def stop(self, req: DaemonAdminRequest) -> dict:
        return {"stopped": True}

    async def status(self) -> dict:
        return {"pid": None, "uptime_s": 0, "workers": 0, "jobs": 0}

    async def logs(self, req: DaemonAdminRequest) -> str:
        return ""
