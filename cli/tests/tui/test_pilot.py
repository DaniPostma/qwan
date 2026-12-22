"""Pilot integration tests: app boots at 5 sizes, screens render states."""

from __future__ import annotations

import pytest

from qwan_studio.tui.app import QwanStudio
from qwan_studio.tui.screens import HomeScreen, AskScreen, ProofScreen, BankScreen, VerifyScreen
from qwan_studio.tui.widgets import AnswerCard, ErrorCard, EmptyState, Skeleton
from qwan_studio.tui.widgets import ProofOutline, ProofCanvas
from tests.tui.fixtures.fake_client import FakeClient

SIZES = [(60, 20), (80, 24), (100, 30), (140, 40), (200, 60)]

SCREENS = [("home", HomeScreen), ("ask", AskScreen), ("proof", ProofScreen),
           ("bank", BankScreen), ("verify", VerifyScreen)]


def _make_app(screen="home"):
    return QwanStudio(FakeClient(), screen=screen)


@pytest.mark.parametrize("size", SIZES)
async def test_app_boots_without_too_small(size):
    app = _make_app("home")
    async with app.run_test(size=size) as pilot:
        await pilot.pause()
        assert app.screen.SCREEN_ID == "home"
        assert app.state.resize_class != "too-small"


@pytest.mark.parametrize("screen_id,screen_cls", SCREENS)
@pytest.mark.parametrize("size", [(80, 24), (100, 30)])
async def test_screens_render_populated(screen_id, screen_cls, size):
    app = _make_app(screen_id)
    async with app.run_test(size=size) as pilot:
        await pilot.pause()
        assert isinstance(app.screen, screen_cls)


async def test_ask_certified_card_renders():
    app = _make_app("ask")
    async with app.run_test(size=(100, 30)) as pilot:
        await pilot.pause()
        screen = app.screen
        screen.set_state("populated", screen.client.answer_vm)
        card = screen.query_one(AnswerCard)
        rendered = str(card.render())
        assert "CERTIFIED" in rendered
        assert "prf_7f3a91c2e0b4" in rendered


async def test_ask_abstained_card_no_energy():
    from qwan_studio.tui.viewmodels import AnswerVM
    app = _make_app("ask")
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.pause()
        abstained = AnswerVM(
            session_id="s", query_id="q", question="What is the airspeed of a swallow?",
            status="abstained", reason_code="no_evidence",
            answer="No passage supports this question.", energy=None,
            energy_threshold=0.5, spectral_gap=None, spectral_gap_threshold=0.25,
            nodes=0, sources=0, proof_id=None,
        )
        app.screen.set_state("abstained", abstained)
        rendered = str(app.screen.query_one(AnswerCard).render())
        assert "⊘ ABSTAINED" in rendered
        assert "no_evidence" in rendered
        assert "energy" not in rendered


async def test_bank_error_and_capability_gap():
    app = _make_app("bank")
    async with app.run_test(size=(100, 30)) as pilot:
        await pilot.pause()
        app.screen.set_state("error", error="section TernW truncated")
        assert isinstance(app.screen.query_one(ErrorCard), ErrorCard)
        app.screen.set_state("capability-gap", error="rebuild qwan-engine-bridge")
        rendered = str(app.screen.query_one(EmptyState).render())
        assert "Contradictions unavailable" in rendered


async def test_proof_empty_and_proof_populated():
    app = _make_app("proof")
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        app.screen.set_state("empty")
        assert isinstance(app.screen.query_one(EmptyState), EmptyState)
        app.screen.set_state("populated", app.client.proof_get("prf_7f3a91c2e0b4"))
        assert app.screen.query_one(ProofOutline) is not None
        assert app.screen.query_one(ProofCanvas) is not None
