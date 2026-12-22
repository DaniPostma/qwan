"""Snapshot matrix: every screen × state × size renders without error."""

from __future__ import annotations

import pytest

from qwan_studio.tui.app import QwanStudio
from qwan_studio.tui.states import state_labels
from tests.tui.fixtures.fake_client import FakeClient

STATES = ["empty", "loading", "populated", "error"]
SIZES = [(60, 20), (80, 24), (100, 30), (140, 40), (200, 60)]
SCREENS = ["home", "ask", "proof", "diff", "bank", "dataset", "runs",
           "eval", "verify", "preferences", "help"]


@pytest.mark.asyncio
@pytest.mark.parametrize("screen_id", SCREENS)
@pytest.mark.parametrize("size", SIZES)
async def test_every_screen_boots_at_every_size(screen_id, size):
    app = QwanStudio(FakeClient(), screen=screen_id)
    async with app.run_test(size=size) as pilot:
        await pilot.pause()
        assert app.screen.SCREEN_ID == screen_id
        assert app.state.resize_class != "too-small"


@pytest.mark.asyncio
@pytest.mark.parametrize("screen_id", ["home", "ask", "proof", "bank", "verify"])
@pytest.mark.parametrize("state", STATES)
async def test_every_core_state_renders(screen_id, state):
    app = QwanStudio(FakeClient(), screen=screen_id)
    async with app.run_test(size=(100, 30)) as pilot:
        await pilot.pause()
        app.screen.set_state(state)
        await pilot.pause()


@pytest.mark.asyncio
async def test_state_labels_coverage():
    for screen in SCREENS:
        labels = state_labels(screen)
        assert labels, screen
        assert "empty" in labels and "loading" in labels and "populated" in labels
