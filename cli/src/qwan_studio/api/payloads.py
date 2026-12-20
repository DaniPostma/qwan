"""CLI payload kinds for ``--format json`` (§6.7).

These alias the engine/daemon models and add commands that have no engine
equivalent (init, doctor, config, daemon.status, version, search, stats).
Each payload carries ``schema_version`` and a stable ``kind``.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from .base import BaseResponse, ErrorDetail, Kind, SchemaVersion, ErrorEnvelope
from .engine import (
    AskResult,
    BankInspectResult,
    BankSearchResult,
    BankTernaryPageResult,
    BankContradictionsResult,
    BankProvenanceResult,
    ProofGetResult,
    ProofVerifyResult,
    ReplayRunResult,
)

__all__ = [
    "InitResult",
    "DoctorResult",
    "DoctorCheck",
    "ConfigShowResult",
    "DaemonStatusResult",
    "VersionResult",
    "SearchResult",
    "StatsResult",
    "RunShowResult",
    "JobEvent",
    "CLIPayload",
    "payload_for_kind",
]

# Kind constants
KIND_INIT = "init.result"
KIND_DOCTOR = "doctor.result"
KIND_CONFIG_SHOW = "config.show"
KIND_DAEMON_STATUS = "daemon.status"
KIND_VERSION = "version"
KIND_SEARCH = "search.result"
KIND_STATS = "stats.result"
KIND_RUN_SHOW = "run.show"
KIND_JOB_EVENT = "job.event"


class DoctorCheck(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    status: str  # ok | warn | fail
    detail: str
    fix: str | None = None
    data: dict[str, Any] = Field(default_factory=dict)


class InitResult(BaseResponse):
    created: bool
    workspace: str
    config: str | None = None
    dataset: dict[str, Any] | None = None
    bank: dict[str, Any] | None = None
    next: list[str] = Field(default_factory=list)


class DoctorResult(BaseResponse):
    checks: list[DoctorCheck] = Field(default_factory=list)


class ConfigShowResult(BaseResponse):
    values: dict[str, Any] = Field(default_factory=dict)
    origins: dict[str, str] = Field(default_factory=dict)
    requires_restart: list[str] = Field(default_factory=list)


class DaemonStatusResult(BaseResponse):
    pid: int | None = None
    uptime_s: float | None = None
    socket: str | None = None
    started_at: str | None = None
    clients: int = 0
    workers: int = 0
    jobs: int = 0
    store_path: str | None = None
    store_size_bytes: int | None = None
    open_banks: list[dict[str, Any]] = Field(default_factory=list)
    active_jobs: list[dict[str, Any]] = Field(default_factory=list)
    recent_errors: list[dict[str, Any]] = Field(default_factory=list)


class VersionResult(BaseResponse):
    studio: str
    engine: str | None = None
    protocol: int = 1
    bank_format: str = "qbin-v1_1"
    schemas: dict[str, int] = Field(default_factory=dict)
    build: str | None = None


class SearchResult(BaseResponse):
    query: str
    groups: list[dict[str, Any]] = Field(default_factory=list)


class StatsResult(BaseResponse):
    window: str
    totals: dict[str, int] = Field(default_factory=dict)
    by_reason: list[dict[str, Any]] = Field(default_factory=list)
    by_gate: list[dict[str, Any]] = Field(default_factory=list)
    clusters: list[dict[str, Any]] = Field(default_factory=list)
    days: list[dict[str, Any]] = Field(default_factory=list)


class RunShowResult(BaseResponse):
    id: str
    kind: str
    subject: str | None = None
    status: str
    resumable: bool = False
    stop_reason: str | None = None
    error_code: str | None = None
    bank_path: str | None = None
    bank_digest: str | None = None
    created_at: str
    started_at: str | None = None
    ended_at: str | None = None
    heartbeat_at: str | None = None
    events: list[dict[str, Any]] = Field(default_factory=list)


class JobEvent(BaseResponse):
    job_id: str
    run_id: str | None = None
    seq: int
    ts: str
    kind: str
    phase: str | None = None
    subphase: str | None = None
    level: str = "info"
    payload: dict[str, Any] = Field(default_factory=dict)


class CLIError(BaseResponse):
    """Error payload for CLI failure (kind ``error``)."""

    error: ErrorDetail


CLIPayload = CLIError  # backward-compatible alias

# kind -> model
_PAYLOAD_MODELS: dict[str, type[BaseResponse]] = {
    KIND_INIT: InitResult,
    KIND_DOCTOR: DoctorResult,
    KIND_CONFIG_SHOW: ConfigShowResult,
    KIND_DAEMON_STATUS: DaemonStatusResult,
    KIND_VERSION: VersionResult,
    KIND_SEARCH: SearchResult,
    KIND_STATS: StatsResult,
    KIND_RUN_SHOW: RunShowResult,
    KIND_JOB_EVENT: JobEvent,
    "ask.result": AskResult,
    "proof.verify.result": ProofVerifyResult,
    "bank.inspect.result": BankInspectResult,
    "bank.search.result": BankSearchResult,
    "bank.ternary.page.result": BankTernaryPageResult,
    "bank.contradictions.result": BankContradictionsResult,
    "bank.provenance.result": BankProvenanceResult,
    "proof.get.result": ProofGetResult,
    "replay.run.result": ReplayRunResult,
    "error": CLIError,
}


def payload_for_kind(kind: Kind) -> type[BaseResponse]:
    return _PAYLOAD_MODELS.get(kind, CLIError)
