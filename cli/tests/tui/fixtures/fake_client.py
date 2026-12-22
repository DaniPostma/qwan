"""Fake StudioClient for TUI development and testing.

Canned view-models, a controllable clock and a scriptable event stream. Never
spawns a daemon, engine or compiler.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from typing import Any

from qwan_studio.client.protocol import StudioClient, ClientError
from qwan_studio.tui.viewmodels import (
    AnswerVM, BankVM, DiffVM, HomeVM, ProofVM, SettingsVM, VerifyVM,
    ProofNodeVM, ProofEdgeVM, CheckVM, DatasetRecordVM, SettingVM,
)


def _certified_nodes() -> list[ProofNodeVM]:
    return [
        ProofNodeVM(id="n0", kind="goal", label="how do plants make energy",
                    relation="root", weight=1.0),
        ProofNodeVM(id="n1", kind="concept", label="photosynthesis",
                    relation="supports", premises=["n0"], weight=0.9),
        ProofNodeVM(id="n2", kind="document", label="doc07",
                    relation="mentions", premises=["n1"], doc_id="doc07",
                    provenance="dataset/corpus/doc07.md"),
        ProofNodeVM(id="n4", kind="claim", label="plants convert light to chemical energy",
                    relation="concludes", premises=["n1", "n2"], weight=0.91),
    ]


def _certified_proof() -> ProofVM:
    return ProofVM(
        proof_id="prf_7f3a91c2e0b4", bank_id="bnk_9f3a", bank_digest="sha256:9f3a2c10",
        admitted=True, abstained=False, goal="how do plants make energy",
        claim="plants convert light to chemical energy", root="n0",
        consistency_energy=0.07, consistency_threshold=0.5,
        spectral_gap_value=0.41, spectral_gap_threshold=0.25, confidence=0.93,
        total_nodes=4, total_edges=3,
        nodes=_certified_nodes(),
        edges=[ProofEdgeVM(from_node="n0", to_node="n1", rel="supports"),
               ProofEdgeVM(from_node="n1", to_node="n2", rel="mentions"),
               ProofEdgeVM(from_node="n1", to_node="n4", rel="concludes")],
        checks=[CheckVM(id="admission", ok=True, value=0.07, threshold=0.5, op="<="),
                CheckVM(id="spectral_gap", ok=True, value=0.41, threshold=0.25, op=">=")],
    )


def _abstained_answer() -> AnswerVM:
    return AnswerVM(
        session_id="s_1", query_id="q_1",
        question="What is the airspeed of a swallow?",
        status="abstained", reason_code="no_evidence",
        answer="No passage in this bank supports this question, so no certificate was produced.",
        energy=None, energy_threshold=0.5, spectral_gap=None, spectral_gap_threshold=0.25,
        nodes=0, sources=0, edges=0, proof_id=None,
        nearest_misses=[{"doc_id": "doc112", "title": "swallow (bird) flight speed", "score": 0.36}],
        suggestion="Teach a source about this, or ask what the bank covers.",
    )


def _certified_answer() -> AnswerVM:
    return AnswerVM(
        session_id="s_1", query_id="q_1",
        question="How do plants make energy?",
        status="certified", reason_code=None,
        answer="Plants make energy by converting light into chemical energy through "
               "photosynthesis, using chlorophyll to drive the synthesis of sugars "
               "from carbon dioxide and water.",
        energy=0.07, energy_threshold=0.5, spectral_gap=0.41, spectral_gap_threshold=0.25,
        nodes=4, sources=2, edges=3, proof_id="prf_7f3a91c2e0b4",
        checks=[CheckVM(id="admission", ok=True, value=0.07, threshold=0.5),
                CheckVM(id="spectral_gap", ok=True, value=0.41, threshold=0.25)],
    )


class FakeClient:
    def __init__(self) -> None:
        self.clock = time.monotonic()
        self.asked_questions: list[str] = []
        self.answer_vm = _certified_answer()
        self.home_vm = HomeVM(
            greeting="Good afternoon.",
            continue_rows=["Photosynthesis basics  12m ago · 3 certified · 1 abstained",
                           "Quantum tunnelling  2h ago · 1 certified"],
            bank_facts=["✓ 214 probes passing", "! 3 contradictions", "dataset in sync"],
            empty=False,
        )
        self.bank_vm = BankVM(
            bank_id="bnk_9f3a", path="compiled/qwan.qbin", digest="sha256:9f3a2c10",
            documents=25410, sections=[],
        )
        self.events: list[dict] = []
        self.event_subscribers: list[Callable[[dict], Awaitable[None]]] = []
        self.raise_on: str | None = None
        self.answer_delay: float = 0.0

    # -- protocol surface -------------------------------------------------
    async def connect(self) -> None:
        pass

    async def close(self) -> None:
        pass

    async def home(self) -> HomeVM:
        await self._sleep(0.01)
        return self.home_vm

    async def sessions(self) -> list[str]:
        return ["s_1"]

    async def ask(self, *, question, session_id=None, threshold=0.5, spectral_gap=0.25,
                  creativity=0, pushback=0, allow_abstain=True, context_turns=2) -> AnswerVM:
        self.asked_questions.append(question)
        if self.raise_on == "ask":
            raise ClientError("ASK_FAILED_001", "query failed", hint="retry")
        await self._sleep(self.answer_delay)
        return self.answer_vm

    async def cancel_ask(self, session_id=None) -> None:
        pass

    def proof_get(self, proof_id: str) -> ProofVM:
        return _certified_proof()

    async def proof_subgraph(self, proof_id: str, node: str, depth: int = 2) -> ProofVM:
        return _certified_proof()

    async def proof_verify(self, proof_id: str, *, independent: bool = True) -> VerifyVM:
        return VerifyVM(target=proof_id, ok=True, checks=[
            CheckVM(id="schema", ok=True), CheckVM(id="energy", ok=True),
            CheckVM(id="spectral_gap", ok=True),
        ], elapsed_ms=41.0)

    async def proof_export(self, proof_id: str, fmt: str = "json") -> str:
        return '{"proof_id":"prf_7f3a91c2e0b4"}'

    async def proof_diff(self, a: str, b: str) -> DiffVM:
        return DiffVM(proof_a=a, proof_b=b, status_a="certified", status_b="certified",
                      energy_a=0.07, energy_b=0.06, nodes_a=4, nodes_b=5,
                      unchanged=3, added=1, removed=0,
                      first_material_difference="n12 re-premised from doc42 → doc51")

    async def bank_inspect(self, path=None) -> BankVM:
        return self.bank_vm

    async def bank_sections(self, bank_id: str) -> list[dict]:
        return []

    async def runs_list(self):
        return []

    async def dataset_list(self) -> list[DatasetRecordVM]:
        return []

    async def verify_certificate(self, path_or_json: str, *, independent: bool = True) -> VerifyVM:
        ok = "invalid" not in path_or_json
        return VerifyVM(target=path_or_json, ok=ok, checks=[
            CheckVM(id="schema", ok=ok),
            CheckVM(id="energy", ok=True),
        ], elapsed_ms=41.0)

    async def settings(self) -> SettingsVM:
        return SettingsVM(category="Appearance", settings=[
            SettingVM(key="theme", label="Theme", value="calm-dark", origin="user"),
        ])

    async def commands(self) -> list[dict]:
        return []

    async def invoke(self, command_id: str, context=None) -> Any:
        return {"command_id": command_id, "ok": True}

    async def theme_list(self) -> list[str]:
        return ["calm-dark", "calm-light", "high-contrast", "colorblind-safe"]

    async def theme_set(self, name: str) -> None:
        pass

    async def screendump(self) -> str:
        return "screendump"

    def on_event(self):
        return None

    # -- test helpers -----------------------------------------------------
    async def _sleep(self, seconds: float) -> None:
        self.clock += seconds
        if seconds:
            await asyncio.sleep(seconds)

    def set_answer(self, vm: AnswerVM) -> None:
        self.answer_vm = vm

    def set_home(self, vm: HomeVM) -> None:
        self.home_vm = vm

    def set_bank(self, vm: BankVM) -> None:
        self.bank_vm = vm

    def push_event(self, event: dict) -> None:
        self.events.append(event)
