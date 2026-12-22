"""Frozen view-models consumed by TUI screens.

Screens never format engine JSON. The client (real or fake) translates engine
payloads into these VMs. All models are frozen so screens treat them as
read-only snapshots.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

Status = Literal["pending", "certified", "abstained", "error", "cancelled"]
ScreenState = Literal["empty", "loading", "populated", "error"]
NodeKind = Literal["goal", "concept", "document", "hypothesis", "proof", "claim", "plan"]


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ProofNodeVM(_Frozen):
    id: str
    kind: NodeKind = "concept"
    label: str = ""
    relation: str = ""
    token: str = ""
    weight: float = 1.0
    energy: float | None = None
    premises: list[str] = []
    doc_id: str | None = None
    provenance: str = ""
    section: str | None = None


class ProofEdgeVM(_Frozen):
    from_node: str
    to_node: str
    rel: str = ""


class CheckVM(_Frozen):
    id: str
    ok: bool = True
    value: float | None = None
    threshold: float | None = None
    op: str | None = None
    detail: str = ""


class ProofVM(_Frozen):
    proof_id: str
    bank_id: str | None = None
    bank_digest: str | None = None
    admitted: bool = False
    abstained: bool = False
    goal: str = ""
    claim: str = ""
    root: str | None = None
    rejection: str = ""
    consistency_energy: float | None = None
    consistency_threshold: float | None = None
    spectral_gap_value: float | None = None
    spectral_gap_threshold: float | None = None
    confidence: float | None = None
    total_nodes: int = 0
    total_edges: int = 0
    nodes: list[ProofNodeVM] = []
    edges: list[ProofEdgeVM] = []
    checks: list[CheckVM] = []

    @property
    def status_word(self) -> str:
        if self.abstained:
            return "ABSTAINED"
        if self.admitted:
            return "CERTIFIED"
        return "PENDING"


class AnswerVM(_Frozen):
    session_id: str
    query_id: str
    question: str = ""
    status: Status = "pending"
    reason_code: str | None = None
    answer: str = ""
    energy: float | None = None
    energy_threshold: float | None = None
    spectral_gap: float | None = None
    spectral_gap_threshold: float | None = None
    nodes: int = 0
    sources: int = 0
    edges: int = 0
    proof_id: str | None = None
    bank_digest: str | None = None
    checks: list[CheckVM] = []
    nearest_misses: list[dict[str, object]] = []
    suggestion: str = ""
    timing_ms: dict[str, float] = {}

    @property
    def status_word(self) -> str:
        return {"certified": "CERTIFIED", "abstained": "ABSTAINED",
                "pending": "PENDING", "error": "ERROR",
                "cancelled": "CANCELLED"}[self.status]


class RunVM(_Frozen):
    run_id: str
    kind: str = "train"
    subject: str = ""
    status: str = "queued"  # queued|running|verifying|promoting|completed|failed|cancelled|interrupted
    round: int = 0
    progress: float = 0.0  # 0..100
    elapsed: str = ""
    champion_digest: str | None = None
    challenger_digest: str | None = None
    probes_passed: int = 0
    probes_total: int = 0
    abstain_rate: float | None = None
    energy: float | None = None
    guard_ok: bool | None = None


class SectionVM(_Frozen):
    id: int
    name: str
    group: str = ""
    items: int = 0
    bytes: int = 0
    pct_of_file: float | None = None
    status: str = "ok"
    encoding: str = "struct"
    ternary_compatible: bool | None = None


class BankVM(_Frozen):
    bank_id: str | None = None
    path: str = ""
    digest: str = ""
    documents: int = 0
    sections: list[SectionVM] = []
    health: dict[str, object] = {}
    warnings: list[str] = []
    capability_gap: bool = False
    capability_gap_hint: str = ""


class DatasetRecordVM(_Frozen):
    id: str
    path: str = ""
    kind: str = "doc"
    sha256: str = ""
    bytes: int = 0
    status: str = "inbox"  # inbox|accepted|rejected|duplicate
    quality: float | None = None
    source: str | None = None
    license: str | None = None
    tags: list[str] = []
    reason: str | None = None


class DiffEntryVM(_Frozen):
    node_id: str
    change: Literal["unchanged", "added", "removed", "relabeled", "re-premised", "status-changed"]
    detail: str = ""


class DiffVM(_Frozen):
    proof_a: str
    proof_b: str
    status_a: str = ""
    status_b: str = ""
    energy_a: float | None = None
    energy_b: float | None = None
    gap_a: float | None = None
    gap_b: float | None = None
    nodes_a: int = 0
    nodes_b: int = 0
    edges_a: int = 0
    edges_b: int = 0
    unchanged: int = 0
    added: int = 0
    removed: int = 0
    relabeled: int = 0
    re_premised: int = 0
    status_changed: int = 0
    first_material_difference: str = ""
    entries: list[DiffEntryVM] = []


class SettingVM(_Frozen):
    key: str
    label: str
    value: str
    type: str = "str"  # str|int|float|bool|enum|path|duration|bytes|list<str>
    enum_values: list[str] = []
    description: str = ""
    origin: str = "default"  # flag|env|workspace|user|system|default
    scope: str = "user"  # user|workspace
    live: bool = True
    restart_required: bool = False


class SettingsVM(_Frozen):
    category: str = "Appearance"
    settings: list[SettingVM] = []
    categories: list[str] = []


class CommandVM(_Frozen):
    id: str
    title: str
    category: str = "Navigation"
    description: str = ""
    key: str | None = None
    cli_equivalent: str | None = None
    disabled: bool = False
    enabled_reason: str = ""
    scope: str = "screen"  # global|screen|resource
    applicability_ok: bool = True


class HomeVM(_Frozen):
    greeting: str = "Good afternoon."
    continue_rows: list[str] = []
    bank_facts: list[str] = []
    pinned: list[str] = []
    recent: list[str] = []
    empty: bool = True


class VerifyVM(_Frozen):
    target: str = ""
    ok: bool = False
    mode: str = "engine"
    checks: list[CheckVM] = []
    verified_at: str = ""
    elapsed_ms: float = 0.0
    signature: str = "none"


class HomeContinueRow(_Frozen):
    label: str
    subtitle: str = ""
    glyph: str = "○"
    ref: str = ""
    status: str = ""


# ---------------------------------------------------------------------------
# Sample view-model constructors used by the plain-text render path in cli.py.
# These produce frozen snapshots; screens translate real engine payloads into
# these VMs at render time.
# ---------------------------------------------------------------------------


def _certified_answer() -> AnswerVM:
    return AnswerVM(
        session_id="sess_demo",
        query_id="q_demo",
        question="What is quantum tunnelling?",
        status="certified",
        reason_code=None,
        answer="Quantum tunnelling lets a particle cross a barrier its classical energy could not.",
        energy=0.10,
        energy_threshold=0.50,
        spectral_gap=0.92,
        spectral_gap_threshold=0.25,
        nodes=6,
        sources=1,
        edges=3,
        proof_id="prf_demo_001",
        bank_digest="sha256:demo",
        checks=[
            CheckVM(id="admission", ok=True, value=0.10, threshold=0.50, op="<="),
            CheckVM(id="spectral_gap", ok=True, value=0.92, threshold=0.25, op=">="),
        ],
        nearest_misses=[],
        suggestion="Try 'qwan-studio proof show prf_demo_001' to inspect the certificate.",
        timing_ms={"total": 12.3, "retrieve": 4.1, "proof": 6.2, "admit": 2.0},
    )


def _certified_proof() -> ProofVM:
    return ProofVM(
        proof_id="prf_demo_001",
        bank_id="bnk_demo",
        bank_digest="sha256:demo",
        admitted=True,
        abstained=False,
        goal="What is quantum tunnelling?",
        claim="Quantum tunnelling lets a particle cross a barrier its classical energy could not.",
        root="n5",
        rejection="",
        consistency_energy=0.10,
        consistency_threshold=0.5,
        spectral_gap_value=0.92,
        spectral_gap_threshold=0.25,
        confidence=0.79,
        total_nodes=6,
        total_edges=3,
        nodes=[
            ProofNodeVM(id="n0", kind="goal", label="What is quantum tunnelling?", relation="goal",
                        token="g:goal", provenance="g:goal", weight=1.0, premises=[],
                        section="[1, 1, 1, 1]"),
            ProofNodeVM(id="n5", kind="claim", label="answer", relation="compose",
                        token="claim:single", provenance="claim:single", weight=1.0,
                        premises=["n4"], section="[1, 0.41, 1, 1]"),
        ],
        edges=[
            ProofEdgeVM(from_node="n0", to_node="n5", rel="compose"),
        ],
        checks=[
            CheckVM(id="admission", ok=True, value=0.10, threshold=0.50, op="<="),
            CheckVM(id="spectral_gap", ok=True, value=0.92, threshold=0.25, op=">="),
        ],
    )
