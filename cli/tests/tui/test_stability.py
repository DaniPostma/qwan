"""Stability fuzz: 500 random keys per context, no unhandled exceptions."""

from __future__ import annotations

import random

import pytest

from qwan_studio.tui.app import QwanStudio
from tests.tui.fixtures.fake_client import FakeClient


SAFE_KEYS = [
    "up", "down", "left", "right", "enter", "space", "tab", "shift+tab",
    "escape", "backspace", "delete", "home", "end", "pageup", "pagedown",
    "?", "a", "p", "e", "r", "c", "v", "d", "o", "s", "i", "m", "t",
    "x", "z", "1", "2", "3", "4", "h", "j", "k", "l",
]


def _press_random(app, pilot, seed: int, count: int = 500) -> None:
    rng = random.Random(seed)
    for _ in range(count):
        key = rng.choice(SAFE_KEYS)
        pilot.press(key)


@pytest.mark.asyncio
@pytest.mark.parametrize("screen", ["home", "ask", "proof", "bank", "verify", "preferences", "help"])
@pytest.mark.parametrize("size", [(80, 24), (100, 30), (140, 40)])
async def test_stability_fuzz(screen, size, seed=1234):
    app = QwanStudio(FakeClient(), screen=screen)
    async with app.run_test(size=size) as pilot:
        await pilot.pause()
        _press_random(app, pilot, seed)
        focused = app.screen.focused
        assert focused is not None
