"""Theme service (stub, §4.8 theme)."""

from __future__ import annotations

from pydantic import BaseModel

__all__ = ["ThemeRequest", "ThemeService"]


class ThemeRequest(BaseModel):
    name: str | None = None


class ThemeService:
    def list(self) -> list[str]:
        return ["calm-dark", "calm-light", "high-contrast"]

    def active(self) -> str:
        return "calm-dark"

    def set(self, req: ThemeRequest) -> dict:
        return {"theme": req.name or "calm-dark"}

    def tokens(self, name: str) -> dict:
        return {"name": name}
