"""Notifications service (stub, §4.8 notifications)."""

from __future__ import annotations

from pydantic import BaseModel

__all__ = ["NotificationsRequest", "NotificationsService"]


class NotificationsRequest(BaseModel):
    client_id: str = "cli"
    unread_only: bool = False
    limit: int = 50


class NotificationsService:
    def list(self, req: NotificationsRequest) -> dict:
        return {"notifications": []}
