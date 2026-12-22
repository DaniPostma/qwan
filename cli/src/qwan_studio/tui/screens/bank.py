"""Bank screen: sections, ternary, inspector."""

from __future__ import annotations

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.widgets import Static

from qwan_studio.client.protocol import StudioClient
from qwan_studio.tui.screens import BaseScreen, QuickActions, CenterState
from qwan_studio.tui.viewmodels import BankVM
from qwan_studio.tui.widgets import EmptyState, Skeleton, ErrorCard


def _hero(motif: str, headline: str, sub: str = "") -> Static:
    t = Text()
    t.append(f"\n  {motif}\n\n", style="bold #58D6C7")
    t.append(f"{headline}\n", style="bold #E6ECEA")
    if sub:
        t.append(f"\n{sub}\n", style="#8A9795")
    return Static(t, classes="hero")


class BankScreen(BaseScreen):
    SCREEN_ID = "bank"
    TOOLBAR_COMMANDS = ["bank.ternary", "bank.inspect", "bank.contradictions", "bank.search"]
    HINTS = ["T Ternary", "C Contradictions", "Esc Back", "^Q Quit"]

    def content(self) -> ComposeResult:
        with Horizontal(id="bank-body"):
            with Vertical(id="bank-main", classes="panel"):
                yield Static("BANK · SECTIONS", classes="panel-title")
                yield Vertical(id="bank-sections")
            with Vertical(id="bank-detail", classes="panel-muted"):
                yield Static("INSPECTOR", classes="panel-title")
                yield Vertical(id="bank-detail-body")

    async def on_mount(self) -> None:
        inspect = getattr(self.client, "bank_inspect", None)
        if inspect is None:
            self.set_state("empty")
            self.focus_self_nav()
            return
        await self._load(inspect())
        self.focus_self_nav()

    def set_state(self, state: str, vm=None, error: str | None = None) -> None:
        sections = self.query_one("#bank-sections", Vertical)
        detail = self.query_one("#bank-detail-body", Vertical)
        for w in (sections, detail):
            w.remove_children()
            w.set_class(False, "-empty")

        if state == "loading":
            sections.mount(Skeleton(count=4))
            detail.mount(Static("Loading bank…", classes="meta"))
            return

        if state == "error":
            sections.mount(ErrorCard(title="Bank failed to load", code="BANK_LOAD_001",
                                     summary=error or "Failed"))
            detail.mount(Static("No bank selected.", classes="meta"))
            return

        if state == "capability-gap":
            sections.set_class(True, "-empty")
            sections.mount(EmptyState(motif="!", headline="Contradictions unavailable",
                                      action="", chips=[]))
            sections.mount(QuickActions([("Ask a question", "goto-ask", "chip")]))
            detail.set_class(True, "-empty")
            detail.mount(Static("No bank selected.", classes="meta"))
            return

        if state == "populated" and isinstance(vm, BankVM):
            header = Text()
            header.append(f"{vm.bank_id or 'bank'}", style="bold #E6ECEA")
            header.append(f"   {vm.documents:,} documents", style="#B9C6C4")
            sections.mount(Static(header))
            if not vm.sections:
                sections.mount(CenterState(
                    _hero("▤", "No sections indexed yet.",
                          "Compile this dataset to browse sections and facts."),
                    QuickActions([("Ask a question", "goto-ask", "chip"),
                                  ("Verify certificate", "goto-verify", "chip")]),
                ))
            else:
                sections.mount(Static(""))
                for s in vm.sections:
                    sections.mount(Static(f"  {s.name:<16} {s.items:>6} items  {s.bytes:>8} B"))
            detail.mount(Static(""))
            detail.mount(Static(Text.assemble(("bank id    ", "#8A9795"),
                                              (vm.bank_id or "—", "bold #E6ECEA"))))
            detail.mount(Static(Text.assemble(("path       ", "#8A9795"),
                                              (vm.path or "—", "#B9C6C4"))))
            detail.mount(Static(Text.assemble(("digest     ", "#8A9795"),
                                              ((vm.digest[:12] if vm.digest else "—"), "#B9C6C4"))))
            detail.mount(Static(Text.assemble(("documents  ", "#8A9795"),
                                              (f"{vm.documents:,}", "#B9C6C4"))))
            return

        # Default / empty: no bank loaded.
        sections.mount(CenterState(
            _hero("▤", "No bank loaded.",
                  "Open or compile a bank to browse its sections."),
            QuickActions([("Ask a question", "goto-ask", "chip"),
                          ("Verify certificate", "goto-verify", "chip")]),
        ))
        detail.set_class(True, "-empty")
        detail.mount(Static("No bank selected.", classes="meta"))
