"""Typed API contracts for QWAN Studio.

This package imports nothing from the rest of the application (one-direction
rule). It defines Pydantic v2 request/response models for every engine method,
every daemon method, and every CLI payload kind, plus the shared error model.
JSON Schema snapshots are emitted from these models into ``schemas/v1/``.
"""

from __future__ import annotations

from typing import Any, Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field

__all__ = [
    "SchemaVersion",
    "Kind",
    "Status",
    "ErrorDetail",
    "ErrorEnvelope",
    "ServiceError",
    "BaseRequest",
    "BaseResponse",
    "EngineRequest",
    "EngineResponse",
    "EngineResult",
    "EngineError",
    "P",
    "R",
    "empty_object",
]

SchemaVersion = Literal[1]
"""Protocol / payload schema version. v1 for the initial release."""

Kind = str
"""Stable payload kind string (e.g. ``ask.result``, ``proof.verify.result``)."""

Status = Literal["ok", "certified", "abstained", "error", "cancelled"]


class ErrorDetail(BaseModel):
    """Structured error carried inside a result or an error envelope."""

    model_config = ConfigDict(frozen=True)

    code: str = Field(..., description="Stable error code (see §4.4.3 / §6.3).")
    message: str = Field(..., description="Plain-English prose.")
    retryable: bool = Field(default=False, description="Whether the caller may retry.")
    details: dict[str, Any] = Field(default_factory=dict, description="Structured context.")
    hint: str = Field(
        default="",
        description="One imperative sentence naming a concrete next step.",
    )


class ErrorEnvelope(BaseModel):
    """Top-level error payload emitted on CLI / HTTP failure."""

    model_config = ConfigDict(frozen=True)

    schema_version: SchemaVersion = Field(default=1)
    kind: Kind = Field(default="error")
    error: ErrorDetail


class ServiceError(Exception):
    """Raised by services; carries a stable code mapped to a CLI exit code.

    Services never render user-facing prose outside ``message``/``hint``.
    """

    def __init__(
        self,
        code: str,
        message: str,
        *,
        retryable: bool = False,
        details: dict[str, Any] | None = None,
        hint: str = "",
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable
        self.details = details or {}
        self.hint = hint

    def __str__(self) -> str:  # pragma: no cover - trivial
        return f"{self.code}: {self.message}"

    def to_detail(self) -> ErrorDetail:
        return ErrorDetail(
            code=self.code,
            message=self.message,
            retryable=self.retryable,
            details=self.details,
            hint=self.hint,
        )

    def to_envelope(self) -> ErrorEnvelope:
        return ErrorEnvelope(error=self.to_detail())


class BaseRequest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class BaseResponse(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class EngineResult(BaseModel):
    """Application result carried inside an engine response line."""

    model_config = ConfigDict(frozen=True, extra="allow")

    status: Status
    error: ErrorDetail | None = None


class EngineRequest(BaseModel):
    """Wire request: ``{"id","method","params"}``."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str | int
    method: str
    params: dict[str, Any] = Field(default_factory=dict)


class EngineResponse(BaseModel):
    """Wire response: ``{"id","schema_version","kind","status","result"|"error"}``."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str | int
    schema_version: SchemaVersion = Field(default=1)
    kind: Kind
    status: Status
    result: dict[str, Any] | None = None
    error: ErrorDetail | None = None


P = TypeVar("P", bound=BaseRequest)
R = TypeVar("R", bound=BaseResponse)


def empty_object() -> dict[str, Any]:
    return {}


def utc_now_iso() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
