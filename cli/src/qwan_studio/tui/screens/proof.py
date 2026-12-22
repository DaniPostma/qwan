"""Proof Inspector screen: outline, canvas, node inspector."""

from __future__ import annotations

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.widgets import Static

from qwan_studio.client.protocol import StudioClient
from qwan_studio.tui.screens import BaseScreen, QuickActions, CenterState
from qwan_studio.tui.viewmodels import ProofVM
from qwan_studio.tui.widgets import ProofOutline, ProofCanvas, EmptyState, Skeleton, ErrorCard


class ProofScreen(BaseScreen):
    SCREEN_ID = "proof"
    TOOLBAR_COMMANDS = ["proof.verify.independent", "proof.export",
                        "proof.diff", "replay.run", "proof.copy"]
    HINTS = ["p Proof", "v Verify", "Esc Back", "^Q Quit"]

    def content(self) -> ComposeResult:
        with Horizontal(id="proof-body"):
            with Vertical(id="proof-outline", classes="panel"):
                yield Static("OUTLINE", classes="panel-title")
                yield Vertical(id="proof-outline-body")
            with Vertical(id="proof-canvas", classes="panel"):
                yield Static("PROOF CANVAS", classes="panel-title")
                yield Vertical(id="proof-canvas-body")
            with Vertical(id="proof-inspector", classes="panel-muted"):
                yield Static("INSPECTOR", classes="panel-title")
                yield Vertical(id="proof-inspector-body")

    async def on_mount(self) -> None:
        self.set_state("empty")
        self.focus_self_nav()

    def set_state(self, state: str, vm=None, error: str | None = None) -> None:
        outline = self.query_one("#proof-outline-body", Vertical)
        canvas = self.query_one("#proof-canvas-body", Vertical)
        inspector = self.query_one("#proof-inspector-body", Vertical)
        for w in (outline, canvas, inspector):
            w.remove_children()
            w.set_class(False, "-empty")

        if state == "loading":
            for w in (outline, canvas, inspector):
                w.mount(Skeleton(count=2))
            return

        if state == "error":
            outline.mount(ErrorCard(title="Proof not found", code="PROOF_NOT_FOUND_001",
                                    summary=error or "Failed"))
            inspector.mount(Static("Nothing selected.", classes="meta"))
            return

        if state == "populated" and isinstance(vm, ProofVM):
            h = Text()
            h.append(" ✓ ", style="bold #0B0F12 on #78D69B")
            h.append(f" {vm.proof_id}", style="bold #E6ECEA")
            h.append(f"  root {vm.root or '—'}", style="#8A9795")
            outline.mount(Static(h))
            outline.mount(Static(""))
            outline.mount(ProofOutline(nodes=[{"id": n.id, "kind": n.kind,
                                               "label": n.label} for n in vm.nodes]))
            canvas.mount(ProofCanvas(nodes=[{"id": n.id, "kind": n.kind, "label": n.label}
                                            for n in vm.nodes],
                                     edges=[{"from": e.from_node, "to": e.to_node, "rel": e.rel}
                                            for e in vm.edges]))
            inspector.mount(Static("NODE", classes="section-label"))
            inspector.mount(Static(""))
            inspector.mount(Static(Text.assemble(("energy   ", "#8A9795"),
                                                 (str(vm.consistency_energy or "—"), "#B9C6C4"))))
            inspector.mount(Static(Text.assemble(("λ₂       ", "#8A9795"),
                                                 (str(vm.spectral_gap_value or "—"), "#B9C6C4"))))
            inspector.mount(Static(Text.assemble(("nodes    ", "#8A9795"),
                                                 (str(vm.total_nodes or len(vm.nodes)), "#B9C6C4"))))
            inspector.mount(Static(Text.assemble(("edges    ", "#8A9795"),
                                                 (str(vm.total_edges or len(vm.edges)), "#B9C6C4"))))
            return

        # Empty: keep the side rails quiet and centre the call to action in the canvas.
        outline.set_class(True, "-empty")
        outline.mount(Static("No nodes yet.", classes="meta"))
        inspector.set_class(True, "-empty")
        inspector.mount(Static("Nothing selected.", classes="meta"))
        canvas.mount(CenterState(
            EmptyState(motif="◈", headline="No proof selected.", action=""),
            QuickActions([("Ask a question", "goto-ask", "chip"),
                          ("Verify certificate", "goto-verify", "chip")]),
        ))
