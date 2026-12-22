"""Plain-render + view-model tests: fast, deterministic, no Textual."""

from __future__ import annotations

import pytest

from qwan_studio.tui.plain import render_plain
from qwan_studio.tui.viewmodels import (
    AnswerVM, BankVM, ProofVM, DiffVM, VerifyVM, SettingsVM, HomeVM,
)


def test_abstained_card_never_shows_energy():
    vm = AnswerVM(
        session_id="s", query_id="q", question="What is the airspeed of a swallow?",
        status="abstained", reason_code="no_evidence",
        answer="No passage supports this question.",
        energy=None, energy_threshold=0.5, spectral_gap=None,
        spectral_gap_threshold=0.25, nodes=0, sources=0, proof_id=None,
    )
    text = render_plain("ask", vm, width=80)
    assert "⊘ ABSTAINED" in text
    assert "no_evidence" in text
    assert "energy" not in text
    assert "λ₂" not in text


def test_certified_card_shows_gates():
    vm = AnswerVM(
        session_id="s", query_id="q", question="How do plants make energy?",
        status="certified", answer="Plants convert light to chemical energy.",
        energy=0.07, energy_threshold=0.5, spectral_gap=0.41,
        spectral_gap_threshold=0.25, nodes=4, sources=2, edges=3,
        proof_id="prf_7f3a91c2e0b4",
    )
    text = render_plain("ask", vm, width=80)
    assert "✓ CERTIFIED" in text
    assert "energy 0.07 ≤ 0.50" in text
    assert "λ₂ 0.41 ≥ 0.25" in text
    assert "prf_7f3a91c2e0b4" in text


def test_plain_readable_at_60x20():
    vm = AnswerVM(
        session_id="s", query_id="q", question="How do plants make energy?",
        status="certified", answer="Plants convert light to chemical energy.",
        energy=0.07, energy_threshold=0.5, spectral_gap=0.41,
        spectral_gap_threshold=0.25, nodes=4, sources=2, proof_id="prf_7f3a91c2e0b4",
    )
    text = render_plain("ask", vm, width=60)
    for line in text.split("\n"):
        assert len(line) <= 60, line
    assert "CERTIFIED" in text


def test_proof_plain():
    vm = ProofVM(
        proof_id="prf_7f3a91c2e0b4", admitted=True, abstained=False,
        goal="g", claim="c", root="n0",
        consistency_energy=0.07, consistency_threshold=0.5,
        spectral_gap_value=0.41, spectral_gap_threshold=0.25,
        total_nodes=2, total_edges=1,
    )
    text = render_plain("proof", vm, width=80)
    assert "prf_7f3a91c2e0b4" in text
    assert "CERTIFIED" in text


def test_bank_plain():
    vm = BankVM(bank_id="b", path="compiled/qwan.qbin", digest="sha256:9f3a",
                documents=5, sections=[])
    text = render_plain("bank", vm, width=80)
    assert "compiled/qwan.qbin" in text


def test_verify_plain():
    vm = VerifyVM(target="proof.qcert.json", ok=True, elapsed_ms=41.0)
    text = render_plain("verify", vm, width=80)
    assert "valid" in text


def test_home_plain():
    vm = HomeVM(empty=True)
    text = render_plain("home", vm, width=80)
    assert "No activity yet" in text
