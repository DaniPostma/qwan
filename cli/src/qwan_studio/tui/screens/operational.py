"""Dataset, Runs and Eval screens (list-oriented views over client VMs)."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Vertical
from textual.widgets import Static

from qwan_studio.tui.screens import BaseScreen


class DatasetScreen(BaseScreen):
    SCREEN_ID = "dataset"
    TOOLBAR_COMMANDS = ["dataset.add", "dataset.teach", "dataset.validate", "dataset.dedup"]
    HINTS = ["A Add", "T Teach", "V Validate", "Esc Back", "^Q Quit"]

    def content(self) -> ComposeResult:
        with Vertical(id="dataset-panel", classes="panel"):
            yield Static("DATASET · RECORDS", classes="panel-title")

    async def on_mount(self) -> None:
        self.set_state("empty")
        self.focus_self_nav()

    def set_state(self, state: str, vm=None, error: str | None = None) -> None:
        if state == "populated" and vm is None:
            vm = getattr(self.client, "_dataset_records", [])
        super().set_state(state, vm, error)


class RunsScreen(BaseScreen):
    SCREEN_ID = "runs"
    TOOLBAR_COMMANDS = ["runs.list", "runs.attach", "runs.cancel", "runs.promote"]
    HINTS = ["⏎ Show", "C Cancel", "P Promote", "Esc Back", "^Q Quit"]

    def content(self) -> ComposeResult:
        with Vertical(id="runs-panel", classes="panel"):
            yield Static("RUNS · JOBS", classes="panel-title")

    async def on_mount(self) -> None:
        self.set_state("empty")
        self.focus_self_nav()


class EvalScreen(BaseScreen):
    SCREEN_ID = "eval"
    TOOLBAR_COMMANDS = ["eval.run", "eval.compare", "eval.export"]
    HINTS = ["R Run eval", "C Compare", "Esc Back", "^Q Quit"]

    def content(self) -> ComposeResult:
        with Vertical(id="eval-panel", classes="panel"):
            yield Static("EVAL · SUITES", classes="panel-title")

    async def on_mount(self) -> None:
        self.set_state("empty")
        self.focus_self_nav()
