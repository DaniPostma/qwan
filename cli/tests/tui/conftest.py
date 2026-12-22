"""Pytest fixtures for TUI tests."""

from __future__ import annotations

import pytest

from qwan_studio.tui.app import QwanStudio
from tests.tui.fixtures.fake_client import FakeClient


@pytest.fixture
def fake_client():
    return FakeClient()


@pytest.fixture
def make_app(fake_client):
    def factory(client=None, screen="home"):
        client = client or FakeClient()
        return QwanStudio(client, screen=screen), client
    return factory


SIZES = [(60, 20), (80, 24), (100, 30), (140, 40), (200, 60)]
