"""Pydantic v2 models for the daemon JSON-RPC 2.0 interface (§4.11).

Imports nothing from the application beyond :mod:`qwan_studio.api.base`.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from .base import BaseRequest, BaseResponse, ErrorDetail, Kind, SchemaVersion

__all__ = [
    "JSONRPCError",
    "JSONRPCRequest",
    "JSONRPCResponse",
    "JSONRPCNotification",
    "DaemonTopic",
    "SubscribeParams",
    "SubscribeResult",
    "DaemonInfoParams",
    "DaemonInfoResult",
    "DaemonReloadParams",
    "DaemonReloadResult",
    "DaemonShutdownParams",
    "DaemonShutdownResult",
    "WorkspaceResolveParams",
    "WorkspaceResolveResult",
    "ConfigResolveParams",
    "ConfigResolveResult",
    "SessionCreateParams",
    "SessionCreateResult",
    "SessionListParams",
    "SessionListResult",
    "SessionUpdateParams",
    "SessionResult",
    "SessionDeleteParams",
    "SessionDeleteResult",
    "ProofGetParams",
    "ProofVerifyParams",
    "ProofExportParams",
    "ProofExportResult",
    "ProofDiffParams",
    "ProofDiffResult",
    "ReplayRunParams",
    "BankOpenParams",
    "BankOpenResult",
    "BankCloseParams",
    "BankCloseResult",
    "DatasetListParams",
    "DatasetListResult",
    "DatasetAddParams",
    "DatasetAddResult",
    "DatasetTeachParams",
    "DatasetTeachResult",
    "DatasetReviewParams",
    "DatasetReviewResult",
    "DatasetDedupParams",
    "DatasetDedupResult",
    "DatasetValidateParams",
    "DatasetValidateResult",
    "SearchParams",
    "SearchResult",
    "JobsStartParams",
    "JobsStartResult",
    "JobsGetParams",
    "JobsGetResult",
    "JobsAttachParams",
    "JobsAttachResult",
    "JobsCancelParams",
    "JobsCancelResult",
    "RunsListParams",
    "RunsListResult",
    "RunsShowParams",
    "RunsShowResult",
    "RunsPromoteParams",
    "RunsPromoteResult",
    "RunsResumeParams",
    "RunsResumeResult",
    "NotificationsListParams",
    "NotificationsListResult",
    "NotificationsUpdateParams",
    "NotificationsUpdateResult",
    "UIStateGetParams",
    "UIStateGetResult",
    "UIStatePutParams",
    "UIStatePutResult",
    "HistoryCommandsParams",
    "HistoryCommandsResult",
    "PluginsListParams",
    "PluginsListResult",
    "PluginsUpdateParams",
    "PluginsUpdateResult",
    "HealthzParams",
    "HealthzResult",
    "daemon_request",
    "daemon_response",
    "daemon_error",
    "daemon_notification",
]

JSONRPCError = ErrorDetail
JSONRPCRequest = BaseRequest
JSONRPCResponse = BaseResponse


class JSONRPCNotification(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    jsonrpc: Literal["2.0"] = Field(default="2.0")
    method: str
    params: dict[str, Any] = Field(default_factory=dict)


class DaemonTopic(str):
    pass


TOPICS: tuple[str, ...] = (
    "job.event",
    "job.finished",
    "bank.changed",
    "notification.new",
    "daemon.health",
    "run.updated",
    "config.changed",
)


class SubscribeParams(BaseRequest):
    topics: list[str] = Field(default_factory=list)


class SubscribeResult(BaseResponse):
    subscribed: list[str] = Field(default_factory=list)


class DaemonInfoParams(BaseRequest):
    pass


class DaemonInfoResult(BaseResponse):
    version: str
    protocol: int
    pid: int
    uptime_s: float
    socket: str
    started_at: str
    clients: int = 0
    workers: int = 0
    jobs: int = 0
    capabilities: dict[str, Any] = Field(default_factory=dict)


class DaemonReloadParams(BaseRequest):
    what: list[str] = Field(default_factory=list)


class DaemonReloadResult(BaseResponse):
    reloaded: list[str] = Field(default_factory=list)
    requires_restart: list[str] = Field(default_factory=list)


class DaemonShutdownParams(BaseRequest):
    drain: bool = True


class DaemonShutdownResult(BaseResponse):
    bye: bool = True


class WorkspaceResolveParams(BaseRequest):
    start_dir: str | None = None


class WorkspaceResolveResult(BaseResponse):
    workspace: str
    bank: str | None = None
    dataset: str | None = None
    layers: dict[str, str] = Field(default_factory=dict)


class ConfigResolveParams(BaseRequest):
    workspace_id: str | None = None
    overrides: dict[str, Any] = Field(default_factory=dict)


class ConfigResolveResult(BaseResponse):
    values: dict[str, Any] = Field(default_factory=dict)
    origins: dict[str, str] = Field(default_factory=dict)
    requires_restart: list[str] = Field(default_factory=list)


class SessionCreateParams(BaseRequest):
    client_id: str
    title: str | None = None
    bank_digest: str | None = None


class SessionCreateResult(BaseResponse):
    session_id: str


class SessionListParams(BaseRequest):
    client_id: str
    include_archived: bool = False


class SessionListResult(BaseResponse):
    sessions: list[dict[str, Any]] = Field(default_factory=list)


class SessionUpdateParams(BaseRequest):
    client_id: str
    session_id: str
    title: str | None = None
    pinned: bool | None = None
    archived: bool | None = None


class SessionResult(BaseResponse):
    session: dict[str, Any]


class SessionDeleteParams(BaseRequest):
    client_id: str
    session_id: str


class SessionDeleteResult(BaseResponse):
    deleted: bool


class ProofGetParams(BaseRequest):
    proof_id: str
    after: str | None = None
    limit: int = 2000


class ProofVerifyParams(BaseRequest):
    proof_id: str | None = None
    certificate: dict[str, Any] | None = None
    mode: Literal["engine", "independent"] = "engine"
    checks: list[str] | None = None


class ProofExportParams(BaseRequest):
    proof_id: str
    embed_evidence: bool = False
    sign: bool | None = None


class ProofExportResult(BaseResponse):
    path: str | None = None
    certificate: dict[str, Any]


class ProofDiffParams(BaseRequest):
    a: str
    b: str
    by: Literal["structural", "provenance", "energy"] = "structural"


class ProofDiffResult(BaseResponse):
    a: str
    b: str
    summary: dict[str, Any] = Field(default_factory=dict)
    changes: list[dict[str, Any]] = Field(default_factory=list)
    first_material_difference: dict[str, Any] | None = None


class ReplayRunParams(BaseRequest):
    artifact_path: str | None = None
    proof_id: str | None = None
    bank_path: str | None = None
    strict: bool = True


class BankOpenParams(BaseRequest):
    path: str
    mode: str = "read_only"


class BankOpenResult(BaseResponse):
    bank_id: str
    digest: str
    path: str
    bytes: int
    format: str
    documents: int
    sections: list[dict[str, Any]] = Field(default_factory=list)


class BankCloseParams(BaseRequest):
    bank_id: str


class BankCloseResult(BaseResponse):
    closed: bool


class DatasetListParams(BaseRequest):
    workspace_id: str | None = None
    status: str | None = None
    kind: str | None = None
    after: str | None = None
    limit: int = 50


class DatasetListResult(BaseResponse):
    records: list[dict[str, Any]] = Field(default_factory=list)
    total: int = 0


class DatasetAddParams(BaseRequest):
    client_id: str
    items: list[dict[str, Any]] = Field(default_factory=list)
    options: dict[str, Any] = Field(default_factory=dict)


class DatasetAddResult(BaseResponse):
    job_id: str | None = None
    run_id: str | None = None
    records: list[dict[str, Any]] = Field(default_factory=list)
    compile_pending: bool = False


class DatasetTeachParams(BaseRequest):
    client_id: str
    input: dict[str, Any] = Field(default_factory=dict)
    options: dict[str, Any] = Field(default_factory=dict)


class DatasetTeachResult(BaseResponse):
    job_id: str | None = None
    run_id: str | None = None
    records: list[dict[str, Any]] = Field(default_factory=list)
    compile_pending: bool = False


class DatasetReviewParams(BaseRequest):
    client_id: str
    ids: list[str]
    decision: Literal["accept", "reject"]
    reason: str | None = None


class DatasetReviewResult(BaseResponse):
    accepted: int
    rejected: int
    inbox_remaining: int


class DatasetDedupParams(BaseRequest):
    dry_run: bool = True


class DatasetDedupResult(BaseResponse):
    duplicates: list[dict[str, Any]] = Field(default_factory=list)
    removed: int = 0
    bytes_reclaimed: int = 0


class DatasetValidateParams(BaseRequest):
    strict: bool = False


class DatasetValidateResult(BaseResponse):
    ok: bool
    errors: list[dict[str, Any]] = Field(default_factory=list)
    warnings: list[dict[str, Any]] = Field(default_factory=list)


class SearchParams(BaseRequest):
    query: str
    scopes: list[str] = Field(default_factory=list)
    limit: int = 20
    page: int = 1


class SearchResult(BaseResponse):
    query: str
    groups: list[dict[str, Any]] = Field(default_factory=list)


class JobsStartParams(BaseRequest):
    kind: Literal["compile", "train", "eval", "ablate", "scrape"]
    params: dict[str, Any] = Field(default_factory=dict)


class JobsStartResult(BaseResponse):
    job_id: str
    run_id: str


class JobsGetParams(BaseRequest):
    job_id: str | None = None
    run_id: str | None = None


class JobsGetResult(BaseResponse):
    run: dict[str, Any]
    job: dict[str, Any] | None = None


class JobsAttachParams(BaseRequest):
    run_id: str
    after_seq: int = 0
    limit: int = 500


class JobsAttachResult(BaseResponse):
    events: list[dict[str, Any]] = Field(default_factory=list)
    next_seq: int = 0
    live: bool = True


class JobsCancelParams(BaseRequest):
    run_id: str
    force: bool = False


class JobsCancelResult(BaseResponse):
    status: str = "cancelling"


class RunsListParams(BaseRequest):
    status: str | None = None
    kind: str | None = None
    limit: int = 20
    after: str | None = None


class RunsListResult(BaseResponse):
    runs: list[dict[str, Any]] = Field(default_factory=list)
    next_after: str | None = None


class RunsShowParams(BaseRequest):
    run_id: str
    include_events: bool = False
    after_seq: int = 0
    limit: int = 500


class RunsShowResult(BaseResponse):
    run: dict[str, Any]
    events: list[dict[str, Any]] = Field(default_factory=list)
    next_seq: int = 0


class RunsPromoteParams(BaseRequest):
    run_id: str
    to: str | None = None
    allow_regression: bool = False
    dry_run: bool = False


class RunsPromoteResult(BaseResponse):
    promoted: bool
    previous_digest: str | None = None
    new_digest: str | None = None
    guard: str | None = None
    audit_id: str | None = None


class RunsResumeParams(BaseRequest):
    run_id: str


class RunsResumeResult(BaseResponse):
    run_id: str
    status: str = "queued"


class NotificationsListParams(BaseRequest):
    client_id: str
    unread_only: bool = False
    include_dismissed: bool = False
    limit: int = 50


class NotificationsListResult(BaseResponse):
    notifications: list[dict[str, Any]] = Field(default_factory=list)


class NotificationsUpdateParams(BaseRequest):
    ids: list[str]
    action: Literal["read", "dismiss", "snooze"]
    until: str | None = None


class NotificationsUpdateResult(BaseResponse):
    updated: int = 0


class UIStateGetParams(BaseRequest):
    client_id: str
    keys: list[str] = Field(default_factory=list)


class UIStateGetResult(BaseResponse):
    values: dict[str, str] = Field(default_factory=dict)


class UIStatePutParams(BaseRequest):
    client_id: str
    entries: dict[str, str] = Field(default_factory=dict)


class UIStatePutResult(BaseResponse):
    ok: bool = True


class HistoryCommandsParams(BaseRequest):
    client_id: str
    limit: int = 50
    prefix: str | None = None


class HistoryCommandsResult(BaseResponse):
    entries: list[dict[str, Any]] = Field(default_factory=list)


class PluginsListParams(BaseRequest):
    pass


class PluginsListResult(BaseResponse):
    plugins: list[dict[str, Any]] = Field(default_factory=list)


class PluginsUpdateParams(BaseRequest):
    id: str
    enabled: bool | None = None
    trust_token: str | None = None


class PluginsUpdateResult(BaseResponse):
    id: str
    enabled: bool
    info: dict[str, Any] = Field(default_factory=dict)


class HealthzParams(BaseRequest):
    pass


class HealthzResult(BaseResponse):
    ok: bool = True


# ---------------------------------------------------------------------------
# wire helpers
# ---------------------------------------------------------------------------


def daemon_request(method: str, params: dict[str, Any] | None = None, id: int = 1) -> BaseRequest:
    return BaseRequest(id=id, method=method, params=params or {})


def daemon_response(id: int, result: dict[str, Any]) -> BaseResponse:
    return BaseResponse(id=id, schema_version=1, kind="daemon.result", status="ok", result=result)


def daemon_error(id: int, code: str, message: str, *, retryable: bool = False, details: dict[str, Any] | None = None, hint: str = "") -> BaseResponse:
    return BaseResponse(
        id=id,
        schema_version=1,
        kind="daemon.error",
        status="error",
        error=ErrorDetail(code=code, message=message, retryable=retryable, details=details or {}, hint=hint),
    )


def daemon_notification(topic: str, event: dict[str, Any]) -> JSONRPCNotification:
    return JSONRPCNotification(method="events", params={"topic": topic, "event": event})
