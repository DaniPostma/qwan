"""Ask screen: query input, certified/abstained answer card, inspector rail."""

from __future__ import annotations

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.widgets import Static, Input, Button

from qwan_studio.client.protocol import StudioClient
from qwan_studio.tui.screens import BaseScreen
from qwan_studio.tui.viewmodels import AnswerVM
from qwan_studio.tui.widgets import AnswerCard, Skeleton, ErrorCard


CHIPS = [
    "How do plants make energy?",
    "What is a qubit?",
    "How do rules fire?",
]


class SuggestionChips(Horizontal):
    def __init__(self) -> None:
        super().__init__(classes="chips-row")

    def compose(self) -> ComposeResult:
        for i, q in enumerate(CHIPS):
            yield Button(q, id=f"ask-chip-{i}", classes="chip")


class AskScreen(BaseScreen):
    SCREEN_ID = "ask"
    TOOLBAR_COMMANDS = ["ask.send", "ask.open_proof", "ask.evidence",
                        "ask.replay", "ask.copy_command"]
    HINTS = ["⏎ Send", "Tab Focus", "Esc Back", "^Q Quit"]

    def content(self) -> ComposeResult:
        with Horizontal(id="ask-body"):
            with Vertical(id="ask-main", classes="panel"):
                yield Static("ASK", classes="panel-title")
                yield Vertical(id="ask-card-area")
            with Vertical(id="ask-inspector", classes="panel-muted"):
                yield Static("INSPECTOR", classes="panel-title")
                yield Static("Waiting for a question.", id="ask-inspector-body", classes="meta")
        with Horizontal(id="ask-input-row"):
            yield Input(placeholder="Ask a question about this bank…  (Enter to send)",
                        id="ask-input")
            yield Button("Send  ⏎", id="ask-send", classes="primary")

    async def on_mount(self) -> None:
        self.set_state("empty")
        self.query_one("#ask-input", Input).focus()

    async def on_input_submitted(self, event: Input.Submitted) -> None:
        await self._submit(event.value)

    async def on_button_pressed(self, event: Button.Pressed) -> None:
        bid = event.button.id or ""
        if bid == "ask-send":
            await self._submit(self.query_one("#ask-input", Input).value)
        elif bid.startswith("ask-chip-"):
            q = str(event.button.label)
            self.query_one("#ask-input", Input).value = q
            await self._submit(q)

    async def _submit(self, question: str) -> None:
        question = question.strip()
        if not question:
            return
        self.set_state("loading")
        try:
            ask = getattr(self.client, "ask", None)
            if ask is not None:
                vm = await ask(question=question)
            else:
                vm = AnswerVM(
                    session_id="offline", query_id="offline", question=question,
                    status="abstained", reason_code="offline",
                    answer="No engine connected — offline preview. Run `qwan-studio ask` "
                           "or start the daemon to query a bank.",
                    energy_threshold=0.5, spectral_gap_threshold=0.25,
                )
        except Exception as exc:  # noqa: BLE001
            self.set_state("error", error=str(exc))
            return
        self.set_state("populated", vm)

    def show_answer(self, vm: AnswerVM) -> None:
        area = self.query_one("#ask-card-area", Vertical)
        area.set_class(False, "-empty")
        area.remove_children()
        area.mount(AnswerCard(vm))
        inspector = self.query_one("#ask-inspector-body", Static)
        t = Text()
        if vm.proof_id:
            t.append("✓ ", style="#78D69B")
            t.append("Certificate", style="bold #E6ECEA")
            t.append(f"\n\nproof    ", style="#8A9795")
            t.append(vm.proof_id, style="#58D6C7")
            if vm.energy is not None:
                t.append(f"\nenergy   {vm.energy:.2f} ≤ {vm.energy_threshold or 0:.2f}",
                         style="#B9C6C4")
            if vm.spectral_gap is not None:
                t.append(f"\nλ₂       {vm.spectral_gap:.2f} ≥ {vm.spectral_gap_threshold or 0:.2f}",
                         style="#B9C6C4")
            t.append(f"\nnodes    {vm.nodes}", style="#B9C6C4")
            t.append(f"\nsources  {vm.sources}", style="#B9C6C4")
        else:
            t.append("⊘ ", style="#D9B36C")
            t.append("No certificate", style="bold #E6ECEA")
            t.append(f"\n\nreason   ", style="#8A9795")
            t.append(vm.reason_code or "—", style="#D9B36C")
            t.append("\n\nThe answer was withheld rather than guessed.",
                     style="#8A9795")
        inspector.update(t)

    def set_state(self, state: str, vm=None, error: str | None = None) -> None:
        if state == "populated" and isinstance(vm, AnswerVM):
            self.show_answer(vm)
            return
        area = self.query_one("#ask-card-area", Vertical)
        area.remove_children()
        area.set_class(state == "empty", "-empty")
        if state == "loading":
            area.mount(Skeleton(count=3))
        elif state == "error":
            area.mount(ErrorCard(title="Query failed", code="ASK_FAILED_001",
                                 summary=error or "Failed"))
        elif state == "abstained" and isinstance(vm, AnswerVM):
            self.show_answer(vm)
        else:
            motif = Static("⌕", classes="empty-motif")
            motif.styles.text_align = "center"
            headline = Static("Ask anything about this bank.",
                              classes="empty-headline")
            headline.styles.text_align = "center"
            sub = Static("You will get a certified answer with a proof, or an honest abstention.",
                         classes="meta")
            sub.styles.text_align = "center"
            area.mount(motif)
            area.mount(headline)
            area.mount(sub)
            area.mount(SuggestionChips())
            try:
                self.query_one("#ask-inspector-body", Static).update(
                    Text("Waiting for a question.", style="#8A9795"))
            except Exception:
                pass
