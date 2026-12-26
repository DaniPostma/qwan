"""Retrieval network view model, fixtures, and service contracts.

This module is the single source of truth for the nine retrieval stations.
Every surface (home hero, persistent spine, query screen, and station detail)
renders from a :class:`RetrievalSnapshot` built here.  Missing metrics are
``None`` with an explicit availability state; they are never coerced to zero.

All fixture data is deterministic and marked ``demo=True`` so renderers stamp
``DEMO DATA`` in the same visual region.  The module imports only the standard
library and sibling value objects.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Any, Callable, Literal, Mapping, Optional, Protocol, Sequence, Tuple

from studio.design.glyphs.glyphset import GlyphSet

from .models import ActionSpec, ErrorInfo

STATION_ORDER: Tuple[str, ...] = (
    "source",
    "ingest",
    "chunk",
    "index",
    "query",
    "candidates",
    "score",
    "rag",
    "explain",
)

GroundingState = Literal["grounded", "partial", "ungrounded", "off", "check_failed"]
EvidenceState = Literal["supported", "unsupported", "contradicted", "not_checked"]
ComponentName = Literal["lexical", "semantic", "fusion", "rerank"]

FIXTURE_NAMES: Tuple[str, ...] = (
    "no_project",
    "empty_project",
    "healthy",
    "stale",
    "ingest_running",
    "query_grounded",
    "query_partial",
    "query_ungrounded",
    "query_error",
    "rag_off",
    "unavailable",
)


class Availability(str, Enum):
    """Explicit station availability from design spec section 9.2."""

    AVAILABLE = "available"
    EMPTY = "empty"
    DISABLED = "disabled"
    STALE = "stale"
    ERROR = "error"
    LOADING = "loading"
    UNAVAILABLE = "unavailable"

    @property
    def label(self) -> str:
        return {
            Availability.AVAILABLE: "available",
            Availability.EMPTY: "empty",
            Availability.DISABLED: "disabled",
            Availability.STALE: "stale",
            Availability.ERROR: "error",
            Availability.LOADING: "loading",
            Availability.UNAVAILABLE: "unavailable",
        }[self]

    @property
    def glyph_name(self) -> str:
        return {
            Availability.AVAILABLE: "success",
            Availability.EMPTY: "queued",
            Availability.DISABLED: "skipped",
            Availability.STALE: "warning",
            Availability.ERROR: "error",
            Availability.LOADING: "spinner_static",
            Availability.UNAVAILABLE: "blocked",
        }[self]

    @property
    def token(self) -> str:
        return {
            Availability.AVAILABLE: "success",
            Availability.EMPTY: "text_muted",
            Availability.DISABLED: "text_subtle",
            Availability.STALE: "warning",
            Availability.ERROR: "error",
            Availability.LOADING: "info",
            Availability.UNAVAILABLE: "error",
        }[self]

    @property
    def is_healthy(self) -> bool:
        return self is Availability.AVAILABLE

    @property
    def needs_attention(self) -> bool:
        return self in (Availability.STALE, Availability.ERROR, Availability.UNAVAILABLE)


@dataclass(frozen=True)
class StationMeta:
    """Static metadata for one pipeline station."""

    id: str
    label: str
    unicode_glyph: str
    ascii_code: str
    token: str
    declared_token: str
    order: int

    @property
    def ascii_badge(self) -> str:
        # Derived programmatically so no glyph literal appears in source.
        return "[" + self.ascii_code + "]"

    def badge(self, glyphs: GlyphSet) -> str:
        if getattr(glyphs, "ascii_mode", False):
            return self.ascii_badge
        return glyphs.glyph(self.unicode_glyph)

    def token_name(self) -> str:
        return self.token


STATION_META: Mapping[str, StationMeta] = {
    "source": StationMeta(
        "source",
        "source",
        "ui_folder",
        "S",
        "retrieval_index",
        "retrieval.source",
        0,
    ),
    "ingest": StationMeta(
        "ingest",
        "ingest",
        "ui_download",
        "I",
        "retrieval_index",
        "retrieval.ingest",
        1,
    ),
    "chunk": StationMeta(
        "chunk",
        "chunk",
        "retrieval_chunk",
        "c",
        "retrieval_graph",
        "retrieval.chunk",
        2,
    ),
    "index": StationMeta(
        "index",
        "index",
        "retrieval_index",
        "#",
        "retrieval_index",
        "retrieval.index",
        3,
    ),
    "query": StationMeta(
        "query",
        "query",
        "retrieval_search",
        "Q",
        "retrieval_neural",
        "retrieval.query",
        4,
    ),
    "candidates": StationMeta(
        "candidates",
        "candidates",
        "neural_graph",
        "C",
        "retrieval_graph",
        "retrieval.candidate",
        5,
    ),
    "score": StationMeta(
        "score",
        "score",
        "retrieval_hybrid",
        "=",
        "retrieval_graph",
        "retrieval.score",
        6,
    ),
    "rag": StationMeta(
        "rag",
        "RAG",
        "neural_attention",
        "R",
        "retrieval_neural",
        "retrieval.rag",
        7,
    ),
    "explain": StationMeta(
        "explain",
        "explain",
        "ui_home",
        "E",
        "retrieval_trace",
        "retrieval.trace",
        8,
    ),
}


def station_meta(station_id: str) -> StationMeta:
    try:
        return STATION_META[station_id]
    except KeyError as exc:
        raise KeyError(
            "Unknown retrieval station " + repr(station_id) + "; expected one of "
            + ", ".join(STATION_ORDER)
        ) from exc


def station_badge(station_id: str, glyphs: Optional[GlyphSet] = None) -> str:
    meta = station_meta(station_id)
    if glyphs is not None:
        return meta.badge(glyphs)
    return meta.ascii_badge


# ---------------------------------------------------------------------------
# Formatting helpers (honest None handling)
# ---------------------------------------------------------------------------

UNAVAILABLE_TEXT = "- (unavailable)"


def format_count(value: Optional[float | int]) -> str:
    if value is None:
        return UNAVAILABLE_TEXT
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, int):
        return f"{value:,}"
    number = float(value)
    if number.is_integer():
        return f"{int(number):,}"
    return f"{number:,.2f}"


def format_score(value: Optional[float | int], *, signed: bool = False) -> str:
    if value is None:
        return UNAVAILABLE_TEXT
    number = float(value)
    if signed:
        return f"{number:+.2f}"
    return f"{number:.2f}"


def format_age(age_s: Optional[int]) -> str:
    if age_s is None:
        return "age unknown"
    seconds = max(0, int(age_s))
    if seconds < 60:
        return "just now" if seconds < 5 else f"{seconds}s ago"
    minutes = seconds // 60
    if minutes < 60:
        return f"{minutes}m ago"
    hours = minutes // 60
    if hours < 48:
        return f"{hours}h ago"
    return f"{hours // 24}d ago"


def format_metric(value: Any, unit: str = "") -> str:
    """Format one metric value without ever turning ``None`` into zero."""

    if value is None:
        return UNAVAILABLE_TEXT
    if isinstance(value, bool):
        text = "yes" if value else "no"
    elif isinstance(value, (int, float)):
        text = format_count(value)
    else:
        text = str(value)
    return f"{text} {unit}".strip()


def format_metric_with_unit(
    station: StationSnapshot, key: str, unit: str = ""
) -> str:
    return format_metric(station.metrics.get(key), unit)


# ---------------------------------------------------------------------------
# Typed view model (spec section 9.9)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class StationSnapshot:
    id: str
    availability: Availability
    metrics: Mapping[str, Optional[float | int | str]]
    headline: str
    state_word: str
    age_s: Optional[int] = None
    primary_action: Optional[ActionSpec] = None
    error: Optional[ErrorInfo] = None
    aria_label: str = ""
    recommendation: Optional[ActionSpec] = None

    @property
    def label(self) -> str:
        return station_meta(self.id).label

    @property
    def token(self) -> str:
        return station_meta(self.id).token

    @property
    def is_stale(self) -> bool:
        return self.availability is Availability.STALE

    @property
    def is_error(self) -> bool:
        return self.availability is Availability.ERROR

    @property
    def is_unavailable(self) -> bool:
        return self.availability is Availability.UNAVAILABLE

    @property
    def age_text(self) -> str:
        return format_age(self.age_s) if self.age_s is not None else ""

    def metric(self, key: str, default: Any = None) -> Any:
        return self.metrics.get(key, default)

    def metric_text(self, key: str, unit: str = "") -> str:
        return format_metric(self.metrics.get(key), unit)

    def derived_aria_label(self) -> str:
        if self.aria_label:
            return self.aria_label
        return default_station_aria(self)


@dataclass(frozen=True)
class ScoreComponent:
    name: ComponentName
    raw: Optional[float]
    normalized: Optional[float]
    weight: Optional[float]
    available: bool
    note: Optional[str] = None

    def display_name(self) -> str:
        return str(self.name)

    def value_text(self, *, debug: bool = False) -> str:
        if not self.available:
            return "unavailable (" + (self.note or "not reported") + ")"
        if self.normalized is None:
            return "unavailable (not reported)"
        number = format_score(self.normalized)
        if debug and self.raw is not None:
            return number + " (raw " + format_score(self.raw) + ")"
        return number


@dataclass(frozen=True)
class Candidate:
    rank: int
    document_id: str
    chunk_id: str
    source_path: str
    span: Tuple[int, int]
    snippet: str
    score: float
    components: Tuple[ScoreComponent, ...]
    cited: bool
    evidence: EvidenceState
    stale: bool = False
    document_title: str = ""

    @property
    def span_text(self) -> str:
        return f"#L{self.span[0]}-L{self.span[1]}"

    @property
    def citation_label(self) -> str:
        if self.cited:
            return "cited"
        return self.evidence.replace("_", " ")

    def component(self, name: str) -> Optional[ScoreComponent]:
        for item in self.components:
            if item.name == name:
                return item
        return None

    def has_missing_component(self) -> bool:
        return any(not item.available for item in self.components)

    def score_breakdown_text(self, *, debug: bool = False) -> str:
        parts: list[str] = []
        for item in self.components:
            short = {
                "lexical": "lex",
                "semantic": "sem",
                "fusion": "fusion",
                "rerank": "rerank",
            }.get(str(item.name), str(item.name))
            value = item.value_text(debug=debug)
            if item.available and item.normalized is not None:
                if item.name == "rerank" and item.normalized >= 0:
                    value = "+" + format_score(item.normalized)
                else:
                    value = format_score(item.normalized).lstrip("0") if item.normalized < 1 else format_score(item.normalized)
            parts.append(short + " " + value)
        return " / ".join(parts)


@dataclass(frozen=True)
class GroundingClaim:
    text: str
    citation_numbers: Tuple[int, ...]
    status: EvidenceState

    @property
    def status_label(self) -> str:
        return self.status.replace("_", " ")


@dataclass(frozen=True)
class TraceStage:
    name: str
    duration_ms: Optional[int]
    input_count: Optional[int] = None
    output_count: Optional[int] = None
    parameters: Mapping[str, Any] = field(default_factory=dict)
    warnings: Tuple[str, ...] = ()
    error: Optional[ErrorInfo] = None
    skipped: bool = False
    events: Tuple[str, ...] = ()

    @property
    def status(self) -> str:
        if self.error is not None:
            return "error"
        if self.skipped:
            return "skipped"
        if self.duration_ms is None:
            return "unavailable"
        return "done"

    @property
    def duration_text(self) -> str:
        if self.skipped:
            return "skipped (disabled)"
        if self.duration_ms is None:
            return UNAVAILABLE_TEXT
        return f"{int(self.duration_ms)} ms"

    def aria_label(self) -> str:
        labels = [self.name, self.status, self.duration_text]
        if self.input_count is not None or self.output_count is not None:
            labels.append(
                "in "
                + format_metric(self.input_count)
                + " out "
                + format_metric(self.output_count)
            )
        if self.warnings:
            labels.append("warning: " + "; ".join(self.warnings))
        if self.error is not None:
            labels.append("error " + self.error.code + ": " + self.error.headline)
        return ", ".join(labels)


@dataclass(frozen=True)
class QueryRecord:
    query_id: str
    query: str
    scope: str
    top_k: int
    latency_ms: Optional[int]
    answer: Optional[str]
    grounding: GroundingState
    claims: Tuple[GroundingClaim, ...]
    candidates: Tuple[Candidate, ...]
    trace: Tuple[TraceStage, ...]
    record_hash: Optional[str]
    stale: bool

    # Provenance and reproducibility detail (spec section 9.5).
    normalized_query: str = ""
    filters: Tuple[str, ...] = ()
    index_id: Optional[str] = None
    index_version: Optional[str] = None
    embedding_model: Optional[str] = None
    reranker_model: Optional[str] = None
    generator_model: Optional[str] = None
    rag_enabled: bool = True
    weights_source: str = "default"
    lexical_weight: float = 0.35
    semantic_weight: float = 0.65
    rerank_weight: float = 1.0
    tie_break: str = "score desc, document id, chunk offset"
    error: Optional[ErrorInfo] = None
    generated_at: str = ""
    demo: bool = False

    @property
    def citation_numbers(self) -> Tuple[int, ...]:
        numbers: list[int] = []
        for candidate in self.candidates:
            if candidate.cited and candidate.rank not in numbers:
                numbers.append(candidate.rank)
        return tuple(sorted(numbers))

    @property
    def grounding_label(self) -> str:
        return {
            "grounded": "grounded",
            "partial": "partial",
            "ungrounded": "ungrounded",
            "off": "off",
            "check_failed": "check failed",
        }[self.grounding]

    @property
    def grounding_counts(self) -> Tuple[int, int, int]:
        supported = sum(1 for claim in self.claims if claim.status == "supported")
        unsupported = sum(
            1
            for claim in self.claims
            if claim.status in ("unsupported", "contradicted")
        )
        not_checked = sum(1 for claim in self.claims if claim.status == "not_checked")
        return supported, unsupported, not_checked

    def selected_candidate(self, index: int = 0) -> Optional[Candidate]:
        if not self.candidates:
            return None
        clamped = max(0, min(index, len(self.candidates) - 1))
        return self.candidates[clamped]

    def candidate_by_rank(self, rank: int) -> Optional[Candidate]:
        for candidate in self.candidates:
            if candidate.rank == rank:
                return candidate
        return None

    def record_summary(self) -> str:
        bits = [
            "query " + repr(self.query),
            "index " + (self.index_id or UNAVAILABLE_TEXT),
            "embedding " + (self.embedding_model or UNAVAILABLE_TEXT),
            "reranker " + (self.reranker_model or UNAVAILABLE_TEXT),
            "generator " + (self.generator_model or UNAVAILABLE_TEXT),
            "config " + (self.record_hash or UNAVAILABLE_TEXT),
            "top-k " + str(self.top_k),
            "weights lex " + format_score(self.lexical_weight) + " sem " + format_score(self.semantic_weight) + " rerank " + format_score(self.rerank_weight),
            "tie break " + self.tie_break,
        ]
        return " / ".join(bits)

    def accessible_summary(self) -> str:
        supported, unsupported, not_checked = self.grounding_counts
        parts = [
            "Query " + repr(self.query),
            "scope " + self.scope,
            str(len(self.candidates)) + " candidates",
            "latency " + (str(self.latency_ms) + " ms" if self.latency_ms is not None else UNAVAILABLE_TEXT),
            "grounding " + self.grounding_label,
            str(supported) + " supported claims",
            str(unsupported) + " unsupported claims",
        ]
        if not_checked:
            parts.append(str(not_checked) + " not checked")
        if self.answer:
            parts.append("answer: " + self.answer)
        return ". ".join(parts) + "."


@dataclass(frozen=True)
class QueryOptions:
    scope: str = "atlas-v3"
    top_k: int = 8
    rerank: bool = True
    rag: bool = True
    filters: Tuple[str, ...] = ()
    lexical_weight: float = 0.35
    semantic_weight: float = 0.65
    rerank_weight: float = 1.0
    debug_scores: bool = False
    citations: bool = True

    def summary(self) -> str:
        filters = ", ".join(self.filters) if self.filters else "none"
        return (
            f"scope: {self.scope} / top {self.top_k} / "
            + ("rerank on" if self.rerank else "rerank off")
            + " / filters: "
            + filters
        )


@dataclass
class QueryHandle:
    query_id: str
    query: str
    options: QueryOptions
    state: str = "running"
    cancelled: bool = False

    def cancel(self) -> None:
        self.cancelled = True
        self.state = "cancelled"


@dataclass(frozen=True)
class RetrievalSnapshot:
    generated_at: str
    index_id: Optional[str]
    index_version: Optional[str]
    embedding_model: Optional[str]
    reranker_model: Optional[str]
    generator_model: Optional[str]
    rag_enabled: bool
    stale_reasons: Tuple[str, ...]
    stations: Mapping[str, StationSnapshot]
    recent_queries: Tuple[QueryRecord, ...] = ()

    # Optional context used by the shell; defaults keep the spec shape.
    project_open: bool = True
    demo: bool = False
    error: Optional[ErrorInfo] = None
    last_activity_age_s: Optional[int] = None
    headline_override: str = ""

    def station(self, station_id: str) -> StationSnapshot:
        if station_id in self.stations:
            return self.stations[station_id]
        meta = station_meta(station_id)
        return StationSnapshot(
            id=station_id,
            availability=Availability.UNAVAILABLE,
            metrics={},
            headline=meta.label.capitalize() + " is unavailable",
            state_word="unavailable",
            aria_label=meta.label + " station unavailable",
        )

    def ordered_stations(self) -> Tuple[StationSnapshot, ...]:
        return tuple(self.station(station_id) for station_id in STATION_ORDER)

    @property
    def index_station(self) -> StationSnapshot:
        return self.station("index")

    @property
    def has_index(self) -> bool:
        return self.index_id is not None and self.index_station.availability in (
            Availability.AVAILABLE,
            Availability.STALE,
        )

    @property
    def is_stale(self) -> bool:
        return bool(self.stale_reasons) or any(
            item.availability is Availability.STALE for item in self.ordered_stations()
        )

    @property
    def is_unavailable(self) -> bool:
        return all(
            item.availability is Availability.UNAVAILABLE
            for item in self.ordered_stations()
        )

    @property
    def headline(self) -> str:
        if self.headline_override:
            return self.headline_override
        return derive_headline(self)

    @property
    def primary_actions(self) -> Tuple[ActionSpec, ...]:
        return primary_actions_for(self)

    @property
    def recommendations(self) -> Tuple[ActionSpec, ...]:
        return recommendations_for(self)

    def accessible_summary(self) -> str:
        if not self.project_open:
            return (
                "Neural retrieval network unavailable: no project open. "
                "Initialize or open a local project to see the station network."
            )
        if self.is_unavailable:
            code = self.error.code if self.error is not None else "E_RETRIEVAL_UNAVAILABLE"
            return (
                "Neural retrieval network unavailable (" + code + "). "
                "Open Doctor to check the local retrieval service."
            )
        segments: list[str] = []
        for item in self.ordered_stations():
            segments.append(item.derived_aria_label())
        return "Neural retrieval network: " + ", ".join(segments) + "."

    def to_dict(self) -> dict[str, Any]:
        return {
            "generated_at": self.generated_at,
            "index_id": self.index_id,
            "index_version": self.index_version,
            "embedding_model": self.embedding_model,
            "reranker_model": self.reranker_model,
            "generator_model": self.generator_model,
            "rag_enabled": self.rag_enabled,
            "stale_reasons": list(self.stale_reasons),
            "demo": self.demo,
            "headline": self.headline,
            "stations": [
                {
                    "id": item.id,
                    "availability": item.availability.value,
                    "metrics": dict(item.metrics),
                    "headline": item.headline,
                    "state_word": item.state_word,
                    "age_s": item.age_s,
                }
                for item in self.ordered_stations()
            ],
            "recent_queries": len(self.recent_queries),
        }


# ---------------------------------------------------------------------------
# Action catalog for the retrieval surface
# ---------------------------------------------------------------------------


def _action(
    action_id: str,
    label: str,
    description: str,
    group: str = "Retrieval",
    key: str = "",
) -> ActionSpec:
    return ActionSpec(
        id=action_id,
        label=label,
        description=description,
        group=group,
        key=key,
    )


_ACTION_SOURCE = _action(
    "go.ingest",
    "Open sources",
    "Open the Ingest screen to add, rescan, or inspect local sources.",
    group="Go",
    key="g i",
)
_ACTION_INGEST = _action(
    "go.ingest",
    "Open ingest queue",
    "Open the Ingest screen to review queue progress and failures.",
    group="Go",
    key="g i",
)
_ACTION_CHUNK = _action(
    "go.index",
    "Open chunks",
    "Open Index and browse chunks produced from the corpus.",
    group="Go",
    key="g x",
)
_ACTION_INDEX = _action(
    "go.index",
    "Open index health",
    "Open Index health, verify integrity, or rebuild the index.",
    group="Go",
    key="g x",
)
_ACTION_QUERY = _action(
    "go.retrieval",
    "Run a query",
    "Open the Retrieval screen and focus the query composer.",
    group="Go",
    key="g q",
)
_ACTION_CANDIDATES = _action(
    "go.retrieval",
    "Open candidates",
    "Open Retrieval and focus the ranked candidate list.",
    group="Go",
    key="g q",
)
_ACTION_SCORE = _action(
    "retrieval.explain",
    "Open score breakdown",
    "Show the selected candidate score decomposition.",
    key="e",
)
_ACTION_RAG = _action(
    "retrieval.citations",
    "Open citations",
    "Open the answer and its numbered citations.",
    key="c",
)
_ACTION_EXPLAIN = _action(
    "retrieval.trace",
    "Open trace",
    "Open the pipeline trace and explainability panel.",
    key="g e",
)

_STATION_ACTIONS: Mapping[str, ActionSpec] = {
    "source": _ACTION_SOURCE,
    "ingest": _ACTION_INGEST,
    "chunk": _ACTION_CHUNK,
    "index": _ACTION_INDEX,
    "query": _ACTION_QUERY,
    "candidates": _ACTION_CANDIDATES,
    "score": _ACTION_SCORE,
    "rag": _ACTION_RAG,
    "explain": _ACTION_EXPLAIN,
}


def station_primary_action(station_id: str) -> ActionSpec:
    return _STATION_ACTIONS[station_id]


def primary_actions_for(snapshot: RetrievalSnapshot) -> Tuple[ActionSpec, ...]:
    """At most three primary hero actions derived from snapshot state."""

    actions: list[ActionSpec] = []
    index = snapshot.station("index")
    query = snapshot.station("query")
    if snapshot.project_open and not snapshot.is_unavailable:
        if index.availability in (Availability.EMPTY, Availability.ERROR) or not snapshot.has_index:
            pass
        else:
            run = _action(
                "query.run",
                "Run a query",
                "Open Retrieval and ask against the local index.",
                group="Query",
                key="Ctrl-Enter",
            )
            actions.append(run)
    actions.append(
        _action(
            "ingest.add_source",
            "Add sources",
            "Add a local folder or file path to the corpus.",
            group="Ingest",
            key="a",
        )
    )
    rebuild = _action(
        "index.rebuild",
        "Rebuild index",
        "Rebuild the local index from configured sources.",
        group="Index",
        key="b",
    )
    actions.append(rebuild)
    del query
    return tuple(actions[:3])


def recommendations_for(snapshot: RetrievalSnapshot) -> Tuple[ActionSpec, ...]:
    """At most two recommended next actions from station state."""

    candidates: list[ActionSpec] = []
    for station in snapshot.ordered_stations():
        if station.recommendation is not None:
            candidates.append(station.recommendation)
        if len(candidates) >= 2:
            break
    if snapshot.stale_reasons and len(candidates) < 2:
        reason = snapshot.stale_reasons[0]
        candidates.append(
            _action(
                "go.index",
                "Review stale index (" + reason + ")",
                "Open Index to verify or rebuild after corpus changes.",
                group="Go",
                key="g x",
            )
        )
    return tuple(candidates[:2])


def derive_headline(snapshot: RetrievalSnapshot) -> str:
    """Single most important network truth in one sentence (ASCII)."""

    if not snapshot.project_open:
        return "No project open - initialize or open a local project to begin."
    if snapshot.is_unavailable:
        code = snapshot.error.code if snapshot.error is not None else "E_RETRIEVAL_UNAVAILABLE"
        return "Retrieval unavailable (" + code + ") - open Doctor to check the local service."
    ingest = snapshot.station("ingest")
    index = snapshot.station("index")
    chunk = snapshot.station("chunk")
    if ingest.availability is Availability.ERROR or ingest.metric("failed"):
        failed = ingest.metric("failed")
        if isinstance(failed, int) and failed > 0:
            return (
                "Ingest has "
                + str(failed)
                + " failed "
                + ("item" if failed == 1 else "items")
                + " - review failures before the next build."
            )
    if snapshot.stale_reasons:
        reason = snapshot.stale_reasons[0]
        return "Index is stale - " + reason + "."
    if index.availability is Availability.ERROR:
        code = index.error.code if index.error is not None else "E_INDEX"
        return "Index failed (" + code + ") - open Index health for the safe next action."
    if index.availability is Availability.DISABLED:
        return "Index is disabled - enable an embedding model in Settings to build."
    if index.availability is Availability.UNAVAILABLE:
        return "Index status unavailable - open Doctor to inspect the local service."
    if index.availability is Availability.LOADING:
        return "Index rebuild is running - current index stays active until it completes."
    if not snapshot.has_index or index.availability is Availability.EMPTY:
        if snapshot.station("source").availability is Availability.EMPTY:
            return "No sources yet - add a local folder or file to begin."
        return "No index yet - add sources, then build the local index."
    chunks = index.metric("chunks", chunk.metric("chunks"))
    documents = index.metric("documents", chunk.metric("documents"))
    built = format_age(index.age_s)
    chunk_text = format_count(chunks) + " chunks"
    doc_text = format_count(documents) + " documents"
    if index.age_s is None:
        age_text = "build age unknown"
    else:
        age_text = "last built " + built
    return "Index is ready - " + chunk_text + " from " + doc_text + " - " + age_text + "."


# ---------------------------------------------------------------------------
# Station and snapshot builders
# ---------------------------------------------------------------------------


def default_station_aria(station: StationSnapshot) -> str:
    meta = station_meta(station.id)
    parts = [
        meta.label,
        station.availability.value,
        station.state_word,
        station.headline,
    ]
    if station.age_s is not None:
        parts.append(format_age(station.age_s))
    if station.error is not None:
        parts.append("error " + station.error.code + ": " + station.error.headline)
    return ", ".join(part for part in parts if part)


def _restamp(station: StationSnapshot, **changes: Any) -> StationSnapshot:
    """Return a changed station with its accessible label resynchronized."""

    updated = replace(station, **changes)
    return replace(updated, aria_label=default_station_aria(updated))


def _station(
    station_id: str,
    availability: Availability,
    metrics: Mapping[str, Optional[float | int | str]],
    headline: str,
    state_word: str,
    *,
    age_s: Optional[int] = None,
    primary_action: Optional[ActionSpec] = None,
    error: Optional[ErrorInfo] = None,
    recommendation: Optional[ActionSpec] = None,
) -> StationSnapshot:
    draft = StationSnapshot(
        id=station_id,
        availability=availability,
        metrics=dict(metrics),
        headline=headline,
        state_word=state_word,
        age_s=age_s,
        primary_action=primary_action or station_primary_action(station_id),
        error=error,
        recommendation=recommendation,
    )
    return replace(draft, aria_label=default_station_aria(draft))


def _component(
    name: ComponentName,
    normalized: Optional[float],
    raw: Optional[float],
    weight: Optional[float],
    available: bool = True,
    note: Optional[str] = None,
) -> ScoreComponent:
    return ScoreComponent(
        name=name,
        raw=raw,
        normalized=normalized,
        weight=weight,
        available=available,
        note=note,
    )


def _candidate(
    rank: int,
    document_id: str,
    source_path: str,
    span: Tuple[int, int],
    snippet: str,
    score: float,
    *,
    cited: bool = True,
    evidence: EvidenceState = "supported",
    stale: bool = False,
    lexical: float = 0.38,
    semantic: float = 0.71,
    fusion: float = 0.65,
    rerank: Optional[float] = 0.12,
    missing_rerank: bool = False,
    title: str = "",
) -> Candidate:
    rerank_component = (
        _component(
            "rerank",
            None,
            None,
            None,
            available=False,
            note="reranker not configured",
        )
        if missing_rerank or rerank is None
        else _component("rerank", rerank, rerank, 1.0)
    )
    components = (
        _component("lexical", lexical, lexical, 0.35),
        _component("semantic", semantic, semantic, 0.65),
        _component("fusion", fusion, fusion, 1.0),
        rerank_component,
    )
    return Candidate(
        rank=rank,
        document_id=document_id,
        chunk_id=document_id + "#c" + str(rank),
        source_path=source_path,
        span=span,
        snippet=snippet,
        score=score,
        components=components,
        cited=cited,
        evidence=evidence,
        stale=stale,
        document_title=title or document_id,
    )


def _default_candidates(*, partial: bool = False, ungrounded: bool = False) -> Tuple[Candidate, ...]:
    rows = [
        (1, "docs/indexing.md", (40, 58), "Chunking at heading boundaries preserves section context before embedding each chunk.", 0.84, True, "supported", 0.38, 0.71, 0.65, 0.12),
        (2, "docs/ingest.md", (12, 30), "Ingest resolves local paths, hashes files, and enqueues changed documents only.", 0.79, True, "supported", 0.34, 0.68, 0.62, 0.09),
        (3, "docs/embedding.md", (4, 22), "Embeddings are computed locally with the configured embedding model.", 0.67, True, "supported", 0.29, 0.61, 0.57, 0.05),
        (4, "notes/design.md", (88, 104), "Fusion combines lexical and semantic scores before reranking candidates.", 0.61, not (partial or ungrounded), "unsupported" if (partial or ungrounded) else "supported", 0.26, 0.54, 0.51, 0.03),
        (5, "docs/trace.md", (6, 18), "Each trace stage records duration, input and output counts, and parameters.", 0.54, False, "not_checked", 0.22, 0.47, 0.45, 0.02),
        (6, "docs/architecture.md", (30, 44), "The retrieval pipeline has nine stations from source through explain.", 0.49, False, "not_checked", 0.20, 0.43, 0.42, 0.01),
        (7, "notes/meeting.md", (2, 14), "The local index stays active while a rebuild writes a new snapshot.", 0.44, False, "not_checked", 0.18, 0.39, 0.39, 0.0),
        (8, "docs/doctor.md", (10, 24), "Doctor checks index integrity, embedding presence, and stale sources.", 0.41, False, "not_checked", 0.16, 0.36, 0.36, 0.0),
    ]
    candidates: list[Candidate] = []
    for rank, doc, span, snippet, score, cited, evidence, lex, sem, fus, rr in rows:
        candidates.append(
            _candidate(
                rank,
                doc,
                doc,
                span,
                snippet,
                score,
                cited=cited,
                evidence=evidence,  # type: ignore[arg-type]
                lexical=lex,
                semantic=sem,
                fusion=fus,
                rerank=rr,
                missing_rerank=False,
            )
        )
    if partial:
        first = candidates[0]
        components = tuple(
            _component(
                "rerank",
                None,
                None,
                None,
                available=False,
                note="reranker not configured",
            )
            if item.name == "rerank"
            else item
            for item in first.components
        )
        candidates[0] = replace(first, components=components)
    return tuple(candidates)


def _default_trace(*, partial: bool = False, error: bool = False, rag_on: bool = True) -> Tuple[TraceStage, ...]:
    stages: list[TraceStage] = [
        TraceStage(
            "query normalize",
            2 if not error else 2,
            1,
            1,
            {"lowercase": True, "trim": True, "filters": "none"},
            events=("normalized query to lowercase",),
        ),
        TraceStage(
            "lexical search",
            8 if not error else 4,
            1240,
            50,
            {"analyzer": "bm25", "field": "body"},
        ),
        TraceStage(
            "semantic search",
            21 if not error else None,
            1240,
            50,
            {"embedding_model": "bge-m3", "metric": "cosine"},
            error=(
                ErrorInfo(
                    code="E_BACKEND_INDEX",
                    headline="Index checksum mismatch",
                    detail="The semantic index section could not be read for this query.",
                    retryable=True,
                    hint="Verify the index, then rerun the query.",
                )
                if error
                else None
            ),
        ),
        TraceStage(
            "fusion",
            3 if not error else None,
            100,
            8,
            {"method": "weighted", "lexical": 0.35, "semantic": 0.65},
            skipped=error,
        ),
        TraceStage(
            "rerank",
            6 if (not error and not partial) else None,
            8,
            8,
            {"model": "bge-reranker-v2" if not partial else None},
            skipped=partial or error,
        ),
        TraceStage(
            "context pack",
            1 if not error else None,
            8,
            3,
            {"max_tokens": 2048},
            skipped=error,
        ),
        TraceStage(
            "answer",
            1 if (not error and rag_on) else None,
            3,
            1,
            {"generator": "qwen-local-7b" if rag_on else None},
            skipped=(not rag_on) or error,
        ),
    ]
    return tuple(stages)


def _claims(*, grounded: bool = True, partial: bool = False, ungrounded: bool = False) -> Tuple[GroundingClaim, ...]:
    if grounded:
        return (
            GroundingClaim(
                "Indexing extracts chunks at heading boundaries before embedding.",
                (1,),
                "supported",
            ),
            GroundingClaim(
                "Boundary-aware chunking preserves section context.",
                (2, 3),
                "supported",
            ),
            GroundingClaim(
                "Fusion combines lexical and semantic scores before reranking.",
                (4,),
                "supported",
            ),
        )
    if partial:
        return (
            GroundingClaim(
                "Indexing extracts chunks at heading boundaries before embedding.",
                (1,),
                "supported",
            ),
            GroundingClaim(
                "Boundary-aware chunking preserves section context.",
                (2, 3),
                "supported",
            ),
            GroundingClaim(
                "Reranking always improves answer accuracy by a fixed margin.",
                (),
                "unsupported",
            ),
        )
    if ungrounded:
        return (
            GroundingClaim(
                "The index automatically refreshes after every file change.",
                (),
                "unsupported",
            ),
            GroundingClaim(
                "Queries are sent to a hosted model when the local queue is empty.",
                (),
                "unsupported",
            ),
            GroundingClaim(
                "Reranking always improves answer accuracy by a fixed margin.",
                (),
                "unsupported",
            ),
        )
    return ()


def _trace_summary(trace: Sequence[TraceStage]) -> Tuple[int, int]:
    stages = len(trace)
    total = sum(stage.duration_ms or 0 for stage in trace if not stage.skipped)
    return stages, int(total)


def _make_record(
    kind: str,
    *,
    query: str = "What changed in the indexing pipeline?",
    scope: str = "atlas-v3",
    top_k: int = 8,
    demo: bool = True,
) -> QueryRecord:
    if kind == "rag_off":
        candidates = _default_candidates()
        trace = _default_trace(rag_on=False)
        return QueryRecord(
            query_id="q-2026-01-01-0001",
            query=query,
            scope=scope,
            top_k=top_k,
            latency_ms=37,
            answer=None,
            grounding="off",
            claims=(),
            candidates=candidates,
            trace=trace,
            record_hash="sha256:8f2c41a9d7be",
            stale=False,
            normalized_query=query.strip().lower(),
            filters=(),
            index_id="atlas-v3",
            index_version="3",
            embedding_model="bge-m3",
            reranker_model="bge-reranker-v2",
            generator_model=None,
            rag_enabled=False,
            generated_at="2026-01-01T09:41:00+00:00",
            demo=demo,
        )
    if kind == "query_error":
        trace = _default_trace(error=True)
        candidates = _default_candidates()[:2]
        error = ErrorInfo(
            code="E_BACKEND_INDEX",
            headline="Query could not run",
            detail="The index file is unreadable (checksum mismatch).",
            retryable=True,
            hint="Verify the index, then rerun the query.",
        )
        return QueryRecord(
            query_id="q-2026-01-01-0004",
            query=query,
            scope=scope,
            top_k=top_k,
            latency_ms=None,
            answer=None,
            grounding="check_failed",
            claims=(),
            candidates=candidates,
            trace=trace,
            record_hash="sha256:ba91e0c4d7aa",
            stale=True,
            normalized_query=query.strip().lower(),
            filters=(),
            index_id="atlas-v3",
            index_version="3",
            embedding_model="bge-m3",
            reranker_model="bge-reranker-v2",
            generator_model="qwen-local-7b",
            rag_enabled=True,
            error=error,
            generated_at="2026-01-01T09:41:00+00:00",
            demo=demo,
        )
    if kind == "query_partial":
        candidates = _default_candidates(partial=True)
        trace = _default_trace(partial=True, rag_on=True)
        answer = (
            "Indexing extracts chunks at heading boundaries, then embeds each chunk [1]. "
            "Boundary-aware chunking preserved section context [2]; see also [3]. "
            "Reranking always improves answer accuracy by a fixed margin."
        )
        return QueryRecord(
            query_id="q-2026-01-01-0002",
            query=query,
            scope=scope,
            top_k=top_k,
            latency_ms=39,
            answer=answer,
            grounding="partial",
            claims=_claims(partial=True),
            candidates=candidates,
            trace=trace,
            record_hash="sha256:0c7d55e2b1f4",
            stale=False,
            normalized_query=query.strip().lower(),
            filters=(),
            index_id="atlas-v3",
            index_version="3",
            embedding_model="bge-m3",
            reranker_model=None,
            generator_model="qwen-local-7b",
            rag_enabled=True,
            generated_at="2026-01-01T09:41:00+00:00",
            demo=demo,
        )
    if kind == "query_ungrounded":
        candidates = _default_candidates(ungrounded=True)
        trace = _default_trace(rag_on=True)
        answer = (
            "The index automatically refreshes after every file change. "
            "Queries are sent to a hosted model when the local queue is empty. "
            "Reranking always improves answer accuracy by a fixed margin."
        )
        return QueryRecord(
            query_id="q-2026-01-01-0003",
            query=query,
            scope=scope,
            top_k=top_k,
            latency_ms=41,
            answer=answer,
            grounding="ungrounded",
            claims=_claims(ungrounded=True),
            candidates=candidates,
            trace=trace,
            record_hash="sha256:3b1e6f90a2cd",
            stale=False,
            normalized_query=query.strip().lower(),
            filters=(),
            index_id="atlas-v3",
            index_version="3",
            embedding_model="bge-m3",
            reranker_model="bge-reranker-v2",
            generator_model="qwen-local-7b",
            rag_enabled=True,
            generated_at="2026-01-01T09:41:00+00:00",
            demo=demo,
        )
    # grounded default
    candidates = _default_candidates()
    trace = _default_trace(rag_on=True)
    answer = (
        "Indexing extracts chunks at heading boundaries, then embeds each chunk [1]. "
        "Boundary-aware chunking preserved section context [2]; see also [3]."
    )
    return QueryRecord(
        query_id="q-2026-01-01-0001",
        query=query,
        scope=scope,
        top_k=top_k,
        latency_ms=42,
        answer=answer,
        grounding="grounded",
        claims=_claims(grounded=True),
        candidates=candidates,
        trace=trace,
        record_hash="sha256:7a4e9d2c51f0",
        stale=False,
        normalized_query=query.strip().lower(),
        filters=(),
        index_id="atlas-v3",
        index_version="3",
        embedding_model="bge-m3",
        reranker_model="bge-reranker-v2",
        generator_model="qwen-local-7b",
        rag_enabled=True,
        generated_at="2026-01-01T09:41:00+00:00",
        demo=demo,
    )


def fixture_query(name: str, **kwargs: Any) -> QueryRecord:
    """Return the deterministic query record associated with a fixture name."""

    kind = name
    if name not in ("query_grounded", "query_partial", "query_ungrounded", "query_error", "rag_off"):
        kind = "query_grounded"
    return _make_record(kind, **kwargs)


def _empty_station(
    station_id: str,
    headline: str,
    state_word: str,
    *,
    availability: Availability = Availability.EMPTY,
    metrics: Optional[Mapping[str, Optional[float | int | str]]] = None,
    error: Optional[ErrorInfo] = None,
    age_s: Optional[int] = None,
    primary_action: Optional[ActionSpec] = None,
) -> StationSnapshot:
    return _station(
        station_id,
        availability,
        metrics or {},
        headline,
        state_word,
        age_s=age_s,
        error=error,
        primary_action=primary_action,
    )


def _no_project_snapshot(demo: bool = True) -> RetrievalSnapshot:
    stations = {}
    for station_id in STATION_ORDER:
        stations[station_id] = _empty_station(
            station_id,
            "No project open",
            "unavailable",
            availability=Availability.EMPTY,
            metrics={
                "sources": None,
                "chunks": None,
                "candidates": None,
            },
        )
    return RetrievalSnapshot(
        generated_at="2026-01-01T09:41:00+00:00",
        index_id=None,
        index_version=None,
        embedding_model=None,
        reranker_model=None,
        generator_model=None,
        rag_enabled=False,
        stale_reasons=(),
        stations=stations,
        recent_queries=(),
        project_open=False,
        demo=demo,
        headline_override="No project open - initialize or open a local project to begin.",
    )


def _empty_project_snapshot(demo: bool = True) -> RetrievalSnapshot:
    stations: dict[str, StationSnapshot] = {}
    stations["source"] = _station(
        "source",
        Availability.EMPTY,
        {"sources": 0, "paths": 0, "changed": 0, "last_scan": None},
        "No sources configured yet",
        "no sources",
        age_s=None,
        recommendation=_action(
            "ingest.add_source",
            "Add sources",
            "Add a local folder or file to the corpus.",
            group="Ingest",
            key="a",
        ),
    )
    stations["ingest"] = _station(
        "ingest",
        Availability.EMPTY,
        {"queued": 0, "running": 0, "done": 0, "failed": 0},
        "Ingest queue is empty",
        "nothing queued",
        age_s=None,
    )
    stations["chunk"] = _station(
        "chunk",
        Availability.EMPTY,
        {"chunks": None, "documents": None, "stale": None},
        "No chunks yet - add sources and run ingest",
        "not built yet",
        age_s=None,
    )
    stations["index"] = _station(
        "index",
        Availability.EMPTY,
        {"index_name": None, "chunks": None, "documents": None, "built_age": None, "integrity": None},
        "No index yet - add sources, then build the local index",
        "not built yet",
        age_s=None,
        recommendation=_action(
            "go.ingest",
            "Add sources first",
            "Add local sources before building the index.",
            group="Go",
            key="g i",
        ),
    )
    stations["query"] = _station(
        "query",
        Availability.EMPTY,
        {"recent": 0, "latency_ms": None, "scope": None},
        "No queries yet - build an index to enable search",
        "no queries",
        age_s=None,
        primary_action=_action(
            "index.rebuild",
            "Build index",
            "Build the local index once sources are added.",
            group="Index",
            key="b",
        ),
    )
    stations["candidates"] = _station(
        "candidates",
        Availability.EMPTY,
        {"count": None, "top_score": None, "top_k": 8},
        "No candidates yet - run a query after building the index",
        "not built yet",
        age_s=None,
    )
    stations["score"] = _station(
        "score",
        Availability.EMPTY,
        {"min_score": None, "max_score": None, "mode": "hybrid"},
        "No score breakdown yet",
        "not built yet",
        age_s=None,
    )
    stations["rag"] = _station(
        "rag",
        Availability.DISABLED,
        {"grounding": None, "citations": None, "generator": None},
        "RAG is off - no generator model is configured",
        "off",
        age_s=None,
    )
    stations["explain"] = _station(
        "explain",
        Availability.EMPTY,
        {"stages": None, "total_ms": None, "trace": None},
        "No trace yet - run a query to record the pipeline",
        "no trace",
        age_s=None,
    )
    return RetrievalSnapshot(
        generated_at="2026-01-01T09:41:00+00:00",
        index_id=None,
        index_version=None,
        embedding_model="bge-m3",
        reranker_model=None,
        generator_model=None,
        rag_enabled=False,
        stale_reasons=(),
        stations=stations,
        recent_queries=(),
        project_open=True,
        demo=demo,
        headline_override="No index yet - add sources, then build the local index.",
    )


def _healthy_snapshot(*, demo: bool = True, record: Optional[QueryRecord] = None) -> RetrievalSnapshot:
    record = record or _make_record("query_grounded", demo=demo)
    candidates = record.candidates
    trace_stages, trace_ms = _trace_summary(record.trace)
    top_score = max((item.score for item in candidates), default=None)
    min_score = min((item.score for item in candidates), default=None)
    citations = sum(1 for item in candidates if item.cited)
    supported, unsupported, not_checked = record.grounding_counts
    stations: dict[str, StationSnapshot] = {}
    stations["source"] = _station(
        "source",
        Availability.AVAILABLE,
        {"sources": 12, "paths": 18, "changed": 0, "last_scan": "2m ago"},
        "12 local sources configured",
        "12 sources",
        age_s=120,
    )
    stations["ingest"] = _station(
        "ingest",
        Availability.AVAILABLE,
        {"queued": 0, "running": 0, "done": 48, "failed": 0, "total": 48},
        "Ingest queue is clear",
        "idle",
        age_s=120,
    )
    stations["chunk"] = _station(
        "chunk",
        Availability.AVAILABLE,
        {"chunks": 1240, "documents": 84, "avg_size": 362, "stale": 0},
        "1,240 chunks from 84 documents",
        "1,240 chunks",
        age_s=120,
    )
    stations["index"] = _station(
        "index",
        Availability.AVAILABLE,
        {
            "index_name": "atlas-v3",
            "chunks": 1240,
            "documents": 84,
            "embedding_model": "bge-m3",
            "size": "42.8 MB",
            "integrity": "verified",
            "changed_sources": 0,
        },
        "Index atlas-v3 is fresh - built 2m ago",
        "fresh",
        age_s=120,
    )
    query_metrics: dict[str, Optional[float | int | str]] = {
        "last_query": record.query,
        "latency_ms": record.latency_ms,
        "recent": 4 if record.query_id.endswith("0001") else 3,
        "scope": record.scope,
        "top_k": record.top_k,
    }
    stations["query"] = _station(
        "query",
        Availability.AVAILABLE,
        query_metrics,
        "4 recent queries - last took "
        + (str(record.latency_ms) + " ms" if record.latency_ms is not None else "latency unavailable"),
        "4 recent" if query_metrics["recent"] == 4 else "3 recent",
        age_s=60,
        primary_action=_ACTION_QUERY,
    )
    catalog_count = 1240
    stations["candidates"] = _station(
        "candidates",
        Availability.AVAILABLE if candidates else Availability.EMPTY,
        {
            "count": len(candidates),
            "top_score": top_score,
            "top_k": record.top_k,
            "catalog_chunks": catalog_count,
        },
        (
            str(len(candidates))
            + " candidates from "
            + format_count(catalog_count)
            + " chunks - top score "
            + format_score(top_score)
            if candidates
            else "No candidates returned"
        ),
        str(len(candidates)) + " candidates" if candidates else "no candidates",
        age_s=60,
    )
    mode = "hybrid+rerank" if record.reranker_model else "hybrid"
    stations["score"] = _station(
        "score",
        Availability.AVAILABLE if candidates else Availability.EMPTY,
        {
            "min_score": min_score,
            "max_score": top_score,
            "mode": mode,
            "components": 4 if record.reranker_model else 3,
            "weights_source": record.weights_source,
        },
        (
            "Scores range "
            + format_score(min_score)
            + " to "
            + format_score(top_score)
            + " using "
            + mode
            if candidates
            else "No scores yet"
        ),
        mode if candidates else "no scores",
        age_s=60,
    )
    if record.rag_enabled and record.grounding != "off":
        rag_availability = Availability.AVAILABLE
        if record.grounding == "check_failed":
            rag_availability = Availability.ERROR
        stations["rag"] = _station(
            "rag",
            rag_availability,
            {
                "grounding": record.grounding,
                "citations": citations,
                "claims": len(record.claims),
                "supported": supported,
                "unsupported": unsupported,
                "not_checked": not_checked,
                "generator": record.generator_model,
            },
            {
                "grounded": "Grounded answer with " + str(citations) + " citations",
                "partial": "Answer is partially grounded - "
                + str(unsupported)
                + " unsupported claim",
                "ungrounded": "Answer is not grounded - review sources before using it",
                "check_failed": "Grounding check failed - review the answer manually",
            }.get(record.grounding, "Grounded answer"),
            record.grounding_label,
            age_s=60,
            error=(
                ErrorInfo(
                    code="E_GROUNDING",
                    headline="Grounding check failed",
                    detail="The grounding verifier did not return claim support.",
                    retryable=True,
                    hint="Rerun the query or inspect the citations manually.",
                )
                if record.grounding == "check_failed"
                else None
            ),
            recommendation=(
                _action(
                    "go.retrieval",
                    "Review unsupported claims",
                    "Open the answer evidence and citations for this query.",
                    group="Go",
                    key="g q",
                )
                if record.grounding in ("partial", "ungrounded", "check_failed")
                else None
            ),
        )
    else:
        stations["rag"] = _station(
            "rag",
            Availability.DISABLED,
            {
                "grounding": None,
                "citations": None,
                "generator": None,
            },
            "RAG is off - showing candidates only",
            "off",
            age_s=60,
        )
    trace_ready = record.grounding != "check_failed"
    stations["explain"] = _station(
        "explain",
        Availability.AVAILABLE if trace_ready else Availability.ERROR,
        {
            "stages": trace_stages,
            "total_ms": trace_ms,
            "trace": "ready" if trace_ready else "failed",
            "index_version": record.index_version,
            "model_version": record.embedding_model,
        },
        (
            "Trace ready - "
            + str(trace_stages)
            + " stages - "
            + str(trace_ms)
            + " ms"
            if trace_ready
            else "Trace stopped at failed lexical stage"
        ),
        "trace ready" if trace_ready else "trace error",
        age_s=60,
    )
    return RetrievalSnapshot(
        generated_at="2026-01-01T09:41:00+00:00",
        index_id="atlas-v3",
        index_version="3",
        embedding_model="bge-m3",
        reranker_model=record.reranker_model,
        generator_model=record.generator_model,
        rag_enabled=record.rag_enabled,
        stale_reasons=(),
        stations=stations,
        recent_queries=(record,),
        project_open=True,
        demo=demo,
        last_activity_age_s=60,
    )


def _stale_snapshot(demo: bool = True) -> RetrievalSnapshot:
    base = _healthy_snapshot(demo=demo)
    stations = dict(base.stations)
    reason = "4 sources changed since build"
    stations["source"] = _restamp(
        base.station("source"),
        availability=Availability.STALE,
        metrics={
            "sources": 12,
            "paths": 18,
            "changed": 4,
            "last_scan": "2m ago",
        },
        headline="4 of 12 local sources changed on disk",
        state_word="4 changed",
        recommendation=_action(
            "go.index",
            "Verify index after corpus change",
            "Open Index to review changed sources and rebuild.",
            group="Go",
            key="g x",
        ),
    )
    stations["chunk"] = _restamp(
        base.station("chunk"),
        availability=Availability.STALE,
        metrics={"chunks": 1240, "documents": 84, "avg_size": 362, "stale": 120},
        headline="120 chunks are stale after source changes",
        state_word="120 stale",
    )
    stations["index"] = _restamp(
        base.station("index"),
        availability=Availability.STALE,
        metrics={
            "index_name": "atlas-v3",
            "chunks": 1240,
            "documents": 84,
            "embedding_model": "bge-m3",
            "size": "42.8 MB",
            "integrity": "verified",
            "changed_sources": 4,
        },
        headline="Index atlas-v3 is stale - built 2h ago - 4 sources changed",
        state_word="stale",
        age_s=7200,
        recommendation=_action(
            "index.rebuild",
            "Rebuild index",
            "Rebuild the local index from 12 sources and 1,240 chunks.",
            group="Index",
            key="b",
        ),
    )
    return replace(base, stale_reasons=(reason,), stations=stations)


def _ingest_running_snapshot(demo: bool = True) -> RetrievalSnapshot:
    base = _healthy_snapshot(demo=demo)
    stations = dict(base.stations)
    recommendation = _action(
        "go.ingest",
        "Review 1 failed ingest item (permission denied)",
        "Open the Ingest queue to inspect the failed document.",
        group="Go",
        key="g i",
    )
    stations["ingest"] = _station(
        "ingest",
        Availability.LOADING,
        {
            "queued": 3,
            "running": 1,
            "done": 44,
            "failed": 1,
            "total": 48,
            "current": "docs/guide.md",
            "progress": 0.42,
            "rate": "4 docs/min",
            "eta": "estimated 8m",
        },
        "Ingesting 12 of 48 documents - 3 queued - 1 failed",
        "3 queued",
        age_s=12,
        recommendation=recommendation,
    )
    stations["index"] = _restamp(
        base.station("index"),
        metrics={
            "index_name": "atlas-v3",
            "chunks": 1240,
            "documents": 84,
            "embedding_model": "bge-m3",
            "size": "42.8 MB",
            "integrity": "verified",
            "changed_sources": 0,
        },
    )
    return replace(base, stations=stations)


def _query_fixture_snapshot(kind: str, demo: bool = True) -> RetrievalSnapshot:
    record = _make_record(kind, demo=demo)
    if kind == "rag_off":
        base = _healthy_snapshot(demo=demo, record=record)
        stations = dict(base.stations)
        stations["rag"] = _station(
            "rag",
            Availability.DISABLED,
            {"grounding": None, "citations": None, "generator": None},
            "RAG is off - showing candidates only",
            "off",
            age_s=60,
        )
        return replace(
            base,
            rag_enabled=False,
            generator_model=None,
            stations=stations,
            recent_queries=(record,),
            headline_override="Index is ready - 1,240 chunks from 84 documents - last built 2m ago.",
        )
    if kind == "query_error":
        base = _healthy_snapshot(demo=demo, record=_make_record("query_grounded", demo=demo))
        stations = dict(base.stations)
        error = record.error or ErrorInfo(
            code="E_BACKEND_INDEX",
            headline="Query could not run",
            detail="The index file is unreadable (checksum mismatch).",
            retryable=True,
            hint="Verify the index, then rerun the query.",
        )
        stations["query"] = _station(
            "query",
            Availability.ERROR,
            {
                "last_query": record.query,
                "latency_ms": None,
                "recent": 3,
                "scope": record.scope,
                "top_k": record.top_k,
            },
            "Query could not run (" + error.code + ")",
            "error",
            age_s=60,
            error=error,
            recommendation=_action(
                "index.verify",
                "Verify index",
                "Check index checksums before rerunning the query.",
                group="Index",
                key="v",
            ),
        )
        stations["candidates"] = _station(
            "candidates",
            Availability.ERROR,
            {
                "count": None,
                "top_score": None,
                "top_k": record.top_k,
                "catalog_chunks": 1240,
            },
            "Candidate retrieval failed with " + error.code,
            "error",
            age_s=60,
            error=error,
        )
        stations["score"] = _station(
            "score",
            Availability.EMPTY,
            {"min_score": None, "max_score": None, "mode": "hybrid+rerank"},
            "No score breakdown - query did not complete",
            "not available",
            age_s=None,
        )
        stations["rag"] = _station(
            "rag",
            Availability.EMPTY,
            {"grounding": "check_failed", "citations": None, "claims": 0, "generator": record.generator_model},
            "No answer generated - query failed before RAG",
            "no answer",
            age_s=None,
            primary_action=_ACTION_QUERY,
        )
        stations["explain"] = _station(
            "explain",
            Availability.ERROR,
            {
                "stages": len(record.trace),
                "total_ms": _trace_summary(record.trace)[1],
                "trace": "failed",
                "index_version": record.index_version,
                "model_version": record.embedding_model,
            },
            "Trace stopped at the semantic search stage",
            "trace error",
            age_s=60,
            error=error,
        )
        return replace(
            base,
            stale_reasons=("index checksum mismatch",),
            stations=stations,
            recent_queries=(record,),
            headline_override="Index is stale - index checksum mismatch.",
            error=error,
        )
    base = _healthy_snapshot(demo=demo, record=record)
    return replace(base, recent_queries=(record,))


def _unavailable_snapshot(demo: bool = True) -> RetrievalSnapshot:
    error = ErrorInfo(
        code="E_RETRIEVAL_UNAVAILABLE",
        headline="Retrieval service unavailable",
        detail="The local retrieval service did not respond to the status request.",
        retryable=True,
        hint="Open Doctor to check the local service, then refresh with Ctrl-R.",
    )
    stations: dict[str, StationSnapshot] = {}
    for station_id in STATION_ORDER:
        stations[station_id] = _station(
            station_id,
            Availability.UNAVAILABLE,
            {},
            station_meta(station_id).label.capitalize() + " metrics are unavailable",
            "unavailable",
            error=error,
            recommendation=_action(
                "go.doctor",
                "Open Doctor",
                "Check the local retrieval service and index integrity.",
                group="Go",
                key="g d",
            ),
        )
    return RetrievalSnapshot(
        generated_at="2026-01-01T09:41:00+00:00",
        index_id=None,
        index_version=None,
        embedding_model=None,
        reranker_model=None,
        generator_model=None,
        rag_enabled=False,
        stale_reasons=(),
        stations=stations,
        recent_queries=(),
        project_open=True,
        demo=demo,
        error=error,
        headline_override="Retrieval unavailable (E_RETRIEVAL_UNAVAILABLE) - open Doctor to check the local service.",
    )


def fixture_snapshot(name: str, *, demo: bool = True) -> RetrievalSnapshot:
    """Return one deterministic fixture snapshot by name."""

    key = str(name or "").strip().lower()
    if key not in FIXTURE_NAMES:
        raise KeyError(
            "Unknown fixture " + repr(name) + "; expected one of " + ", ".join(FIXTURE_NAMES)
        )
    if key == "no_project":
        return _no_project_snapshot(demo=demo)
    if key == "empty_project":
        return _empty_project_snapshot(demo=demo)
    if key == "healthy":
        return _healthy_snapshot(demo=demo)
    if key == "stale":
        return _stale_snapshot(demo=demo)
    if key == "ingest_running":
        return _ingest_running_snapshot(demo=demo)
    if key in ("query_grounded", "query_partial", "query_ungrounded", "query_error", "rag_off"):
        return _query_fixture_snapshot(key, demo=demo)
    return _unavailable_snapshot(demo=demo)


def default_snapshot(demo: bool = True) -> RetrievalSnapshot:
    return fixture_snapshot("healthy", demo=demo)


# ---------------------------------------------------------------------------
# Service protocol and deterministic local fixture service
# ---------------------------------------------------------------------------


class RetrievalService(Protocol):
    """Local side-effect-free retrieval service contract."""

    def snapshot(self) -> RetrievalSnapshot: ...

    def query(self, text: str, scope: QueryOptions) -> QueryRecord: ...

    def cancel_query(self, handle: QueryHandle) -> None: ...

    def rerun(
        self, query_id: str, overrides: Optional[QueryOptions] = None
    ) -> QueryHandle: ...

    def subscribe(
        self, callback: Callable[[RetrievalSnapshot], None]
    ) -> Callable[[], None]: ...


class FixtureRetrievalService:
    """In-memory retrieval service backed by deterministic fixtures.

    Used for previews, galleries, headless scripting, and offline development.
    No network, no clock reads, no file IO.
    """

    def __init__(
        self,
        fixture: str = "healthy",
        *,
        demo: bool = True,
        initial_record: Optional[QueryRecord] = None,
    ) -> None:
        self.fixture = fixture
        self.demo = demo
        self._snapshot = fixture_snapshot(fixture, demo=demo)
        self._records: dict[str, QueryRecord] = {}
        for record in self._snapshot.recent_queries:
            self._records[record.query_id] = record
        if initial_record is not None:
            self._records[initial_record.query_id] = initial_record
        self._counter = len(self._records)
        self._subscribers: list[Callable[[RetrievalSnapshot], None]] = []

    def snapshot(self) -> RetrievalSnapshot:
        return self._snapshot

    def _record_kind(self) -> str:
        if self.fixture in (
            "query_partial",
            "query_ungrounded",
            "query_error",
            "rag_off",
        ):
            return self.fixture
        if self.fixture == "query_grounded":
            return "query_grounded"
        return "query_grounded"

    def query(self, text: str, scope: QueryOptions) -> QueryRecord:
        query_text = str(text or "").strip() or "What changed in the indexing pipeline?"
        kind = self._record_kind()
        base = _make_record(kind, query=query_text, scope=scope.scope, top_k=scope.top_k, demo=self.demo)
        self._counter += 1
        query_id = "q-session-" + f"{self._counter:04d}"
        record = replace(
            base,
            query_id=query_id,
            lexical_weight=scope.lexical_weight,
            semantic_weight=scope.semantic_weight,
            rerank_weight=scope.rerank_weight,
            filters=tuple(scope.filters),
            rag_enabled=scope.rag and base.grounding != "off",
            normalized_query=query_text.strip().lower(),
        )
        self._records[query_id] = record
        previous = self._snapshot
        updated = _with_record(previous, record)
        self._snapshot = updated
        for callback in list(self._subscribers):
            callback(updated)
        return record

    def cancel_query(self, handle: QueryHandle) -> None:
        handle.cancel()

    def rerun(
        self, query_id: str, overrides: Optional[QueryOptions] = None
    ) -> QueryHandle:
        record = self._records.get(query_id)
        text = record.query if record is not None else "What changed in the indexing pipeline?"
        options = overrides or QueryOptions(
            scope=record.scope if record is not None else "atlas-v3",
            top_k=record.top_k if record is not None else 8,
        )
        self._counter += 1
        return QueryHandle(
            query_id="q-session-" + f"{self._counter:04d}",
            query=text,
            options=options,
        )

    def subscribe(
        self, callback: Callable[[RetrievalSnapshot], None]
    ) -> Callable[[], None]:
        self._subscribers.append(callback)

        def unsubscribe() -> None:
            if callback in self._subscribers:
                self._subscribers.remove(callback)

        return unsubscribe

    def run_query(self, text: str, scope: QueryOptions) -> QueryRecord:
        return self.query(text, scope)


def _with_record(snapshot: RetrievalSnapshot, record: QueryRecord) -> RetrievalSnapshot:
    recent = (record,) + tuple(
        item for item in snapshot.recent_queries if item.query_id != record.query_id
    )
    recent = recent[:8]
    stations = dict(snapshot.stations)
    query_station = snapshot.station("query")
    stations["query"] = _restamp(
        query_station,
        availability=Availability.AVAILABLE,
        metrics={
            "last_query": record.query,
            "latency_ms": record.latency_ms,
            "recent": len(recent),
            "scope": record.scope,
            "top_k": record.top_k,
        },
        headline=(
            "Last query took "
            + (str(record.latency_ms) + " ms" if record.latency_ms is not None else "latency unavailable")
        ),
        state_word=str(len(recent)) + " recent",
    )
    candidates = record.candidates
    top_score = max((item.score for item in candidates), default=None)
    min_score = min((item.score for item in candidates), default=None)
    stations["candidates"] = _restamp(
        snapshot.station("candidates"),
        availability=Availability.AVAILABLE if candidates else Availability.EMPTY,
        metrics={
            "count": len(candidates),
            "top_score": top_score,
            "top_k": record.top_k,
            "catalog_chunks": snapshot.station("candidates").metric("catalog_chunks"),
        },
        headline=(
            str(len(candidates))
            + " candidates - top score "
            + format_score(top_score)
            if candidates
            else "No candidates returned"
        ),
        state_word=str(len(candidates)) + " candidates" if candidates else "no candidates",
    )
    mode = "hybrid+rerank" if record.reranker_model else "hybrid"
    stations["score"] = _restamp(
        snapshot.station("score"),
        availability=Availability.AVAILABLE if candidates else Availability.EMPTY,
        metrics={
            "min_score": min_score,
            "max_score": top_score,
            "mode": mode,
            "components": 4 if record.reranker_model else 3,
            "weights_source": record.weights_source,
        },
        headline=(
            "Scores range "
            + format_score(min_score)
            + " to "
            + format_score(top_score)
            + " using "
            + mode
            if candidates
            else "No scores yet"
        ),
        state_word=mode if candidates else "no scores",
    )
    citations = sum(1 for item in candidates if item.cited)
    supported, unsupported, not_checked = record.grounding_counts
    if record.rag_enabled and record.grounding != "off":
        stations["rag"] = _restamp(
            snapshot.station("rag"),
            availability=Availability.AVAILABLE,
            metrics={
                "grounding": record.grounding,
                "citations": citations,
                "claims": len(record.claims),
                "supported": supported,
                "unsupported": unsupported,
                "not_checked": not_checked,
                "generator": record.generator_model,
            },
            headline={
                "grounded": "Grounded answer with " + str(citations) + " citations",
                "partial": "Answer is partially grounded - "
                + str(unsupported)
                + " unsupported claim",
                "ungrounded": "Answer is not grounded - review sources before using it",
                "check_failed": "Grounding check failed - review the answer manually",
            }.get(record.grounding, "Grounded answer"),
            state_word=record.grounding_label,
            error=None,
        )
    else:
        stations["rag"] = _restamp(
            snapshot.station("rag"),
            availability=Availability.DISABLED,
            metrics={"grounding": None, "citations": None, "generator": None},
            headline="RAG is off - showing candidates only",
            state_word="off",
        )
    trace_stages, trace_ms = _trace_summary(record.trace)
    stations["explain"] = _restamp(
        snapshot.station("explain"),
        availability=Availability.AVAILABLE,
        metrics={
            "stages": trace_stages,
            "total_ms": trace_ms,
            "trace": "ready",
            "index_version": record.index_version,
            "model_version": record.embedding_model,
        },
        headline="Trace ready - " + str(trace_stages) + " stages - " + str(trace_ms) + " ms",
        state_word="trace ready",
    )
    return replace(snapshot, stations=stations, recent_queries=recent, error=None)


__all__ = [
    "Availability",
    "Candidate",
    "ComponentName",
    "EvidenceState",
    "FIXTURE_NAMES",
    "FixtureRetrievalService",
    "GroundingClaim",
    "GroundingState",
    "QueryHandle",
    "QueryOptions",
    "QueryRecord",
    "RetrievalService",
    "RetrievalSnapshot",
    "STATION_META",
    "STATION_ORDER",
    "ScoreComponent",
    "StationMeta",
    "StationSnapshot",
    "TraceStage",
    "UNAVAILABLE_TEXT",
    "default_snapshot",
    "default_station_aria",
    "derive_headline",
    "fixture_query",
    "fixture_snapshot",
    "format_age",
    "format_count",
    "format_metric",
    "format_metric_with_unit",
    "format_score",
    "primary_actions_for",
    "recommendations_for",
    "station_badge",
    "station_meta",
    "station_primary_action",
]
