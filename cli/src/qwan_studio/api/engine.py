"""Pydantic v2 models for the QWAN engine protocol (Appendix A / §4.4.2).

Every method is a request line followed by exactly one response line, unless
streaming. This module imports nothing from the application.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from .base import (
    BaseRequest,
    BaseResponse,
    EngineRequest,
    EngineResponse,
    ErrorDetail,
    ErrorEnvelope,
    Kind,
    SchemaVersion,
    Status,
    empty_object,
    utc_now_iso,
)

__all__ = [
    # Capabilities / limits
    "EngineCapabilities",
    "EngineLimits",
    # initialize
    "InitializeParams",
    "InitializeResult",
    "initialize_request",
    "initialize_response",
    # bank
    "BankOpenParams",
    "BankOpenResult",
    "BankSection",
    "BankHealth",
    "BankInspectResult",
    "BankCounts",
    "BankSectionsParams",
    "BankSectionsResult",
    "BankSearchParams",
    "BankSearchHit",
    "BankSearchResult",
    "BankTernaryPageParams",
    "BankTernaryRow",
    "BankTernaryPageResult",
    "BankContradictionsParams",
    "Conflict",
    "Betti",
    "BankContradictionsResult",
    "BankProvenanceParams",
    "ProvenanceNode",
    "ProvenanceEdge",
    "BankProvenanceResult",
    # ask
    "AskContext",
    "AskOptions",
    "AskParams",
    "ProofSummary",
    "TimingMs",
    "NearestMiss",
    "Suggestion",
    "AskReplay",
    "AskResultInner",
    "AskResult",
    # proof
    "ProofGetParams",
    "ProofGetResult",
    "ProofSubgraphParams",
    "ProofSubgraphResult",
    "ProofVerifyParams",
    "VerifyCheck",
    "ProofVerifyResult",
    # replay
    "ReplayRunParams",
    "ReplayCheck",
    "ReplayRunResult",
    # jobs
    "JobOptions",
    "CompileStartParams",
    "CompileStartResult",
    "TrainStartParams",
    "EvalStartParams",
    "JobStartResult",
    "JobCancelParams",
    "JobCancelResult",
    # ping / shutdown
    "PingParams",
    "PingResult",
    "ShutdownParams",
    "ShutdownResult",
    # wire helpers
    "engine_request",
    "engine_response",
    "engine_error_envelope",
]

# ---------------------------------------------------------------------------
# Capabilities / limits
# ---------------------------------------------------------------------------


class EngineCapabilities(BaseModel):
    model_config = ConfigDict(frozen=True)

    max_concurrency: int = 1
    supports_trace: bool = True
    supports_proof_verify: bool = True
    supports_streaming: bool = True
    supports_ternary: bool = True
    supports_contradictions: bool = False
    supports_provenance: bool = True
    supports_replay: bool = True
    supports_ablation: bool = False


class EngineLimits(BaseModel):
    model_config = ConfigDict(frozen=True)

    max_frame_bytes: int = 16777216
    max_proof_page_nodes: int = 2000
    max_question_chars: int = 8192
    max_open_banks: int = 8


# ---------------------------------------------------------------------------
# initialize
# ---------------------------------------------------------------------------


class InitializeParams(BaseRequest):
    client: str = "qwan-studio/1.0.0"
    protocol_version: int = 1
    python: str | None = None
    platform: str | None = None


class InitializeResult(BaseResponse):
    engine_version: str
    protocol_version: int
    bank_format: str
    compiler_version: str | None = None
    capabilities: EngineCapabilities = Field(default_factory=EngineCapabilities)
    limits: EngineLimits = Field(default_factory=EngineLimits)


def initialize_request(
    client: str = "qwan-studio/1.0.0",
    protocol_version: int = 1,
    python: str | None = None,
    platform: str | None = None,
    id: str | int = 1,
) -> EngineRequest:
    return EngineRequest(
        id=id,
        method="initialize",
        params=InitializeParams(
            client=client,
            protocol_version=protocol_version,
            python=python,
            platform=platform,
        ).model_dump(),
    )


def initialize_response(
    id: str | int,
    *,
    engine_version: str,
    protocol_version: int,
    bank_format: str,
    compiler_version: str | None = None,
    capabilities: EngineCapabilities | None = None,
    limits: EngineLimits | None = None,
) -> EngineResponse:
    return EngineResponse(
        id=id,
        schema_version=1,
        kind="initialize.result",
        status="ok",
        result=InitializeResult(
            engine_version=engine_version,
            protocol_version=protocol_version,
            bank_format=bank_format,
            compiler_version=compiler_version,
            capabilities=capabilities or EngineCapabilities(),
            limits=limits or EngineLimits(),
        ).model_dump(),
    )


# ---------------------------------------------------------------------------
# bank
# ---------------------------------------------------------------------------


class BankSection(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: int
    name: str
    group: str | None = None
    items: int | None = None
    bytes: int | None = None
    pct_of_file: float | None = None
    status: str = "ok"
    offset: int | None = None
    encoding: str | None = None
    verified: bool | None = None
    ternary_compatible: bool | None = None


class BankHealth(BaseModel):
    model_config = ConfigDict(frozen=True)

    footer_ok: bool = True
    digest_ok: bool = True
    unknown_sections: list[str] = Field(default_factory=list)
    warnings: list[dict[str, Any]] = Field(default_factory=list)


class BankCounts(BaseModel):
    model_config = ConfigDict(frozen=True)

    documents: int
    terms: int | None = None
    patterns: int | None = None
    symbols: int | None = None
    postings: int | None = None
    edges: int | None = None
    rules: int | None = None
    types: int | None = None
    cues: int | None = None
    state_rules: int | None = None
    logic_rules: int | None = None
    evidence_links: int | None = None
    ternary_rows: int | None = None
    ternary_blocks: int | None = None
    repeat_blocks: int | None = None
    gen_vocab: int | None = None
    ctx_buckets: int | None = None


class BankOpenParams(BaseRequest):
    path: str
    mode: str = "read_only"


class BankOpenResult(BaseResponse):
    bank_id: str
    path: str
    digest: str
    bytes: int
    format: str
    compiler_version: str | None = None
    created_at: str | None = None
    header_flags: dict[str, Any] = Field(default_factory=dict)
    documents: int
    sections: list[BankSection] = Field(default_factory=list)
    warnings: list[dict[str, Any]] = Field(default_factory=list)


class BankCloseParams(BaseRequest):
    bank_id: str


class BankCloseResult(BaseResponse):
    closed: bool
    evicted_workers: int = 0


class BankInspectParams(BaseRequest):
    bank_id: str


class BankInspectResult(BaseResponse):
    bank_id: str
    digest: str
    format: str | None = None
    documents: int
    counts: BankCounts = Field(default_factory=BankCounts)
    sections: list[BankSection] = Field(default_factory=list)
    health: BankHealth = Field(default_factory=BankHealth)


class BankSectionsParams(BaseRequest):
    bank_id: str
    after: str | None = None
    limit: int = 64


class BankSectionsResult(BaseResponse):
    sections: list[BankSection] = Field(default_factory=list)
    next_after: str | None = None


class BankSearchParams(BaseRequest):
    bank_id: str
    query: str
    kind: Literal["doc", "rule", "symbol", "operator", "all"] = "doc"
    limit: int = 20
    filters: dict[str, Any] = Field(default_factory=dict)
    exact: bool = False


class BankSearchHit(BaseModel):
    model_config = ConfigDict(frozen=True)

    doc_id: str
    title: str | None = None
    path: str | None = None
    score: float
    span: dict[str, int] | None = None
    snippet: str | None = None
    source: str | None = None
    tags: list[str] = Field(default_factory=list)
    license: str | None = None


class BankSearchResult(BaseResponse):
    query: str
    total: int
    hits: list[BankSearchHit] = Field(default_factory=list)


class BankTernaryRow(BaseModel):
    model_config = ConfigDict(frozen=True)

    row: int
    features: list[int] = Field(default_factory=list)
    hist: dict[str, float] = Field(default_factory=dict)


class BankTernaryPageParams(BaseRequest):
    bank_id: str
    section: str
    lane: int
    page: int = 0
    page_size: int = 64


class BankTernaryPageResult(BaseResponse):
    section: str
    lane: int
    page: int
    page_size: int
    total_rows: int
    rows: list[BankTernaryRow] = Field(default_factory=list)
    histogram: dict[str, float] = Field(default_factory=dict)
    next_page: int | None = None


class Conflict(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    subject: str
    relation: str
    sources: list[str] = Field(default_factory=list)
    weight: float
    object_a: str | None = None
    object_b: str | None = None
    complex: str | None = None


class Betti(BaseModel):
    model_config = ConfigDict(frozen=True)

    complex: str
    b0: int
    b1: int
    solver: str
    tolerance: float
    computed_at: str


class BankContradictionsParams(BaseRequest):
    bank_id: str
    betti: bool = False
    complex: str = "global"
    tolerance: float = 1e-9


class BankContradictionsResult(BaseResponse):
    conflicts: list[Conflict] = Field(default_factory=list)
    betti: Betti | None = None
    timeline: list[dict[str, Any]] = Field(default_factory=list)


class BankProvenanceParams(BaseRequest):
    bank_id: str
    proof_id: str


class ProvenanceNode(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    kind: str
    path: str | None = None
    source: str | None = None
    license: str | None = None
    added_at: str | None = None
    digest: str | None = None
    doc: str | None = None
    span: list[int] | None = None
    support: float | None = None


class ProvenanceEdge(BaseModel):
    model_config = ConfigDict(frozen=True)

    from_: str = Field(alias="from")
    to: str
    rel: str


class BankProvenanceResult(BaseResponse):
    proof_id: str
    root: str
    nodes: list[ProvenanceNode] = Field(default_factory=list)
    edges: list[ProvenanceEdge] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# ask
# ---------------------------------------------------------------------------


class AskContext(BaseModel):
    model_config = ConfigDict(frozen=True)

    turns: int = 0
    query_ids: list[str] = Field(default_factory=list)


class AskOptions(BaseModel):
    model_config = ConfigDict(frozen=True)

    creativity: int = 0
    pushback: int = 1
    threshold: float = 0.5
    spectral_gap: float = 0.25
    allow_abstain: bool = True
    trace: bool = False
    llm_compose: bool = False
    memory: bool = False
    reason_graph: bool = False
    prove: bool = False
    learn: bool = False
    semantic_rerank: bool = False
    consistency_threshold: float = 0.5
    spectral_gap_value: float = 0.25
    retrieve_top_k: int = 8
    max_answer_chars: int = 4000
    max_hops: int = 2
    beam_width: int = 8
    max_active_syms: int = 64


class AskParams(BaseRequest):
    bank_id: str
    question: str = Field(min_length=1, max_length=8192)
    session_id: str | None = None
    context: AskContext = Field(default_factory=AskContext)
    options: AskOptions = Field(default_factory=AskOptions)
    want_proof: Literal["auto", "true", "false"] = "auto"


class Check(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    ok: bool
    value: float | None = None
    threshold: float | None = None
    op: str | None = None
    detail: str | None = None


class ProofSummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    admitted: bool
    abstained: bool
    nodes: int
    sources: int
    edges: int
    energy: float | None = None
    energy_threshold: float | None = None
    spectral_gap: float | None = None
    spectral_gap_threshold: float | None = None
    root: str | None = None
    rejection: str | None = None
    checks: list[Check] = Field(default_factory=list)


class TimingMs(BaseModel):
    model_config = ConfigDict(frozen=True)

    total: float
    retrieve: float | None = None
    proof: float | None = None
    admit: float | None = None


class NearestMiss(BaseModel):
    model_config = ConfigDict(frozen=True)

    doc_id: str
    title: str | None = None
    score: float
    reason: str | None = None


class Suggestion(BaseModel):
    model_config = ConfigDict(frozen=True)

    kind: str
    text: str


class AskReplay(BaseModel):
    model_config = ConfigDict(frozen=True)

    bank_digest: str
    options_digest: str | None = None
    engine_build: str | None = None
    protocol_version: int | None = None


class AskResultInner(BaseModel):
    query_id: str
    proof_id: str | None = None
    status: Status
    answer: str
    reason_code: str | None = None
    bank_digest: str
    engine_version: str
    proof_summary: ProofSummary = Field(default_factory=ProofSummary)
    nearest_misses: list[NearestMiss] = Field(default_factory=list)
    suggestion: Suggestion | None = None
    timing_ms: TimingMs = Field(default_factory=lambda: TimingMs(total=0.0))
    proof_id_kind: str | None = None
    replay: AskReplay = Field(default_factory=AskReplay)
    proof: dict[str, Any] | None = None
    warnings: list[str] = Field(default_factory=list)


class AskResult(BaseResponse):
    result: AskResultInner


def ask_result(
    *,
    query_id: str,
    status: Status,
    answer: str,
    bank_digest: str,
    engine_version: str,
    proof_id: str | None = None,
    reason_code: str | None = None,
    proof_summary: ProofSummary | None = None,
    **extra: Any,
) -> AskResult:
    return AskResult(
        id=extra.pop("id", 0),
        schema_version=1,
        kind="ask.result",
        status=status,
        result=AskResultInner(
            query_id=query_id,
            proof_id=proof_id,
            status=status,
            answer=answer,
            reason_code=reason_code,
            bank_digest=bank_digest,
            engine_version=engine_version,
            proof_summary=proof_summary or ProofSummary(),
            **{k: v for k, v in extra.items() if k != "id"},
        ),
    )


# ---------------------------------------------------------------------------
# proof
# ---------------------------------------------------------------------------


class ProofGetParams(BaseRequest):
    proof_id: str
    after: str | None = None
    limit: int = 2000
    include_edges: bool = True


class ProofGetResult(BaseResponse):
    proof_id: str
    bank_id: str | None = None
    bank_digest: str | None = None
    admitted: bool
    abstained: bool
    goal: str
    claim: str
    root: str | None = None
    rejection: str = ""
    consistency_energy: float | None = None
    consistency_threshold: float | None = None
    spectral_gap_value: float | None = None
    spectral_gap_threshold: float | None = None
    confidence: float | None = None
    total_nodes: int = 0
    total_edges: int = 0
    nodes: list[dict[str, Any]] = Field(default_factory=list)
    edges: list[dict[str, Any]] = Field(default_factory=list)
    next_after: str | None = None
    complete: bool = True


class ProofSubgraphParams(BaseRequest):
    proof_id: str
    node: str
    depth: int = 2
    max_nodes: int = 150


class ProofSubgraphResult(BaseResponse):
    proof_id: str
    center: str
    nodes: list[dict[str, Any]] = Field(default_factory=list)
    edges: list[dict[str, Any]] = Field(default_factory=list)
    truncated: bool = False


class ProofVerifyParams(BaseRequest):
    certificate: dict[str, Any]
    bank: dict[str, Any] | None = None
    mode: Literal["engine", "independent"] = "engine"
    checks: list[str] | None = None


class VerifyCheck(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    ok: bool
    value: float | None = None
    threshold: float | None = None
    op: str | None = None
    detail: str | None = None


class ProofVerifyResult(BaseResponse):
    ok: bool
    reason_code: str | None = None
    mode: Literal["engine", "independent"] = "engine"
    checks: list[VerifyCheck] = Field(default_factory=list)
    verified_at: str = Field(default_factory=utc_now_iso)
    elapsed_ms: float = 0.0
    proof_id: str | None = None


# ---------------------------------------------------------------------------
# replay
# ---------------------------------------------------------------------------


class ReplayCheck(BaseModel):
    model_config = ConfigDict(frozen=True)

    field: str
    expected: Any
    actual: Any
    match: bool


class ReplayRunParams(BaseRequest):
    artifact: str | None = None
    bank_path: str | None = None
    strict: bool = True


class ReplayRunResult(BaseResponse):
    match: bool
    checks: list[ReplayCheck] = Field(default_factory=list)
    first_divergence: dict[str, Any] | None = None
    bank_digest: dict[str, str] | None = None


# ---------------------------------------------------------------------------
# jobs
# ---------------------------------------------------------------------------


class JobOptions(BaseModel):
    model_config = ConfigDict(frozen=True)

    jobs: int = 0
    incremental: bool = True
    ternary_only: bool = False
    sources: dict[str, bool] = Field(default_factory=dict)


class CompileStartParams(BaseRequest):
    dataset: str
    out: str
    options: JobOptions = Field(default_factory=JobOptions)


class CompileStartResult(BaseResponse):
    job_id: str
    run_id: str
    kind: str = "compile"
    accepted_at: str = Field(default_factory=utc_now_iso)
    detached: bool = True


class TrainStartParams(BaseRequest):
    subject: str
    dataset: str | None = None
    out: str | None = None
    probes: str | None = None
    budget: str | None = None
    budget_iters: int | None = None
    saturation_patience: int = 3
    transactional: bool = True


class EvalStartParams(BaseRequest):
    suite: str
    bank: str | None = None
    baseline: str | None = None


class JobStartResult(BaseResponse):
    job_id: str
    run_id: str
    kind: str
    accepted_at: str = Field(default_factory=utc_now_iso)
    detached: bool = True
    stream: dict[str, str] = Field(default_factory=dict)


class JobCancelParams(BaseRequest):
    job_id: str


class JobCancelResult(BaseResponse):
    status: str = "cancelling"
    job_id: str | None = None


# ---------------------------------------------------------------------------
# ping / shutdown
# ---------------------------------------------------------------------------


class PingParams(BaseRequest):
    pass


class PingResult(BaseResponse):
    pong: bool = True
    uptime_s: float = 0.0
    rss_bytes: int = 0


class ShutdownParams(BaseRequest):
    drain: bool = True


class ShutdownResult(BaseResponse):
    bye: bool = True


# ---------------------------------------------------------------------------
# wire helpers
# ---------------------------------------------------------------------------


def engine_request(method: str, params: dict[str, Any] | None = None, id: str | int = 1) -> EngineRequest:
    return EngineRequest(id=id, method=method, params=params or empty_object())


def engine_response(
    id: str | int,
    kind: Kind,
    status: Status,
    result: dict[str, Any] | None = None,
    error: ErrorDetail | None = None,
    schema_version: SchemaVersion = 1,
) -> EngineResponse:
    return EngineResponse(
        id=id,
        schema_version=schema_version,
        kind=kind,
        status=status,
        result=result,
        error=error,
    )


def engine_error_envelope(code: str, message: str, *, retryable: bool = False, details: dict[str, Any] | None = None, hint: str = "") -> ErrorEnvelope:
    return ErrorEnvelope(error=ErrorDetail(code=code, message=message, retryable=retryable, details=details or {}, hint=hint))
