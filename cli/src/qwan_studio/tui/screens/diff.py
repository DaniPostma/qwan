"""Proof Diff screen: compare two proofs."""

from __future__ import annotations

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.widgets import Static, Button

from qwan_studio.client.protocol import StudioClient
from qwan_studio.tui.screens import BaseScreen, QuickActions, CenterState
from qwan_studio.tui.viewmodels import DiffVM
from qwan_studio.tui.widgets import EmptyState, Skeleton, ErrorCard


class DiffScreen(BaseScreen):
    SCREEN_ID = "diff"
    TOOLBAR_COMMANDS = ["diff.swap", "diff.explain", "diff.provenance"]
    HINTS = ["Esc Back", "^Q Quit"]

    def content(self) -> ComposeResult:
        with Horizontal(id="diff-body"):
            with Vertical(id="diff-main", classes="panel"):
                yield Static("PROOF DIFF", classes="panel-title")
                yield Vertical(id="diff-delta")
            with Vertical(id="diff-details", classes="panel-muted"):
                yield Static("DETAILS", classes="panel-title")
                yield Vertical(id="diff-details-body")

    async def on_mount(self) -> None:
        self.set_state("empty")
        self.set_timer(0.05, self._focus_first_action)

    def _focus_first_action(self) -> None:
        try:
            self.query_one("#goto-proof", Button).focus()
        except Exception:
            pass

    def set_state(self, state: str, vm=None, error: str | None = None) -> None:
        delta = self.query_one("#diff-delta", Vertical)
        details = self.query_one("#diff-details-body", Vertical)
        for w in (delta, details):
            w.remove_children()
            w.set_class(False, "-empty")
        if state == "loading":
            delta.mount(Skeleton(count=2))
            details.mount(Skeleton(count=1))
        elif state == "error":
            delta.mount(ErrorCard(title="Comparison failed", code="PROOF_DIFF_001",
                                  summary=error or "Failed"))
            details.mount(Static("Nothing selected.", classes="meta"))
        elif state == "populated" and isinstance(vm, DiffVM):
            t = Text()
            t.append(" A ", style="bold #0B0F12 on #58D6C7")
            t.append(f" {vm.proof_a}  ", style="bold #E6ECEA")
            t.append(f"{vm.status_a}\n", style="#78D69B" if vm.status_a == "certified" else "#D9B36C")
            t.append(" B ", style="bold #0B0F12 on #58D6C7")
            t.append(f" {vm.proof_b}  ", style="bold #E6ECEA")
            t.append(f"{vm.status_b}\n", style="#78D69B" if vm.status_b == "certified" else "#D9B36C")
            t.append(f"\n unchanged {vm.unchanged}   ", style="#B9C6C4")
            t.append(f"+{vm.added} added   ", style="#78D69B")
            t.append(f"-{vm.removed} removed", style="#F0807B")
            t.append(f"\n\n first material difference\n {vm.first_material_difference or '—'}",
                     style="#8A9795")
            delta.mount(Static(t))
            details.mount(Static("Pick a change to see the responsible node.", classes="meta"))
        else:
            delta.mount(CenterState(
                EmptyState(motif="⇄", headline="Pick two proofs to compare.", action=""),
                QuickActions([("Inspect proofs", "goto-proof", "chip"),
                              ("Ask a question", "goto-ask", "chip")]),
            ))
            details.set_class(True, "-empty")
            details.mount(Static("Nothing selected.", classes="meta"))
