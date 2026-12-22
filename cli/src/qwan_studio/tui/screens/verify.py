"""Verify screen: standalone, engine-free certificate verification."""

from __future__ import annotations

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.widgets import Static, Input, Button

from qwan_studio.client.protocol import StudioClient
from qwan_studio.tui.screens import BaseScreen, CenterState
from qwan_studio.tui.viewmodels import VerifyVM
from qwan_studio.tui.widgets import EmptyState, Skeleton, ErrorCard


class VerifyScreen(BaseScreen):
    SCREEN_ID = "verify"
    TOOLBAR_COMMANDS = ["verify.run", "verify.check_signature", "verify.export_checks"]
    HINTS = ["⏎ Verify", "Esc Back", "^Q Quit"]

    def content(self) -> ComposeResult:
        with Horizontal(id="verify-input-row"):
            yield Input(placeholder="Paste a certificate JSON or a file path…",
                        id="verify-input")
            yield Button("Verify  ⏎", id="verify-send", classes="primary")
        with Vertical(id="verify-main", classes="panel"):
            yield Static("VERIFICATION", classes="panel-title")
            yield Vertical(id="verify-body")

    async def on_mount(self) -> None:
        self.set_state("empty")
        self.query_one("#verify-input", Input).focus()

    async def on_input_submitted(self, event: Input.Submitted) -> None:
        await self._run(event.value)

    async def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "verify-send":
            await self._run(self.query_one("#verify-input", Input).value)

    async def _run(self, text: str) -> None:
        text = text.strip()
        if not text:
            self.set_state("empty")
            return
        self.set_state("loading")
        try:
            from qwan_studio.verify.verifier import VerifyCertificate
            if not text.startswith("{") and not text.startswith("["):
                from pathlib import Path
                cand = Path(text).expanduser()
                if cand.exists():
                    text = str(cand)
            result = VerifyCertificate(text)
        except Exception as exc:  # noqa: BLE001
            self.set_state("error", error=str(exc))
            return
        self.set_state("populated", result)

    def set_state(self, state: str, vm=None, error: str | None = None) -> None:
        body = self.query_one("#verify-body", Vertical)
        body.remove_children()
        body.set_class(state == "empty", "-empty")
        if state == "loading":
            body.mount(Skeleton(count=3))
        elif state == "error":
            body.mount(ErrorCard(title="Verification failed", code="VERIFY_FAILED_001",
                                 summary=error or "Failed"))
        elif state == "populated" and vm is not None and hasattr(vm, "checks"):
            t = Text()  # noqa: F841 - keep branch structure simple
            ok = getattr(vm, "ok", False)
            target = getattr(vm, "target", None) or getattr(vm, "proof_id", None) or "certificate"
            if ok:
                t.append(" ✓ VALID ", style="bold #0B0F12 on #78D69B")
            else:
                t.append(" ✕ INVALID ", style="bold #0B0F12 on #F0807B")
            t.append(f"  {target}\n", style="bold #E6ECEA")
            reason = getattr(vm, "reason_code", None)
            if reason:
                t.append(f" reason: {reason}\n", style="#F0807B")
            t.append("\n")
            for c in vm.checks:
                glyph = "✓" if c.ok else "✕"
                color = "#78D69B" if c.ok else "#F0807B"
                t.append(f"  {glyph} ", style=f"bold {color}")
                t.append(f"{c.id:<14}", style="#E6ECEA")
                val = getattr(c, "value", None)
                thr = getattr(c, "threshold", None)
                op = getattr(c, "op", None)
                detail = getattr(c, "detail", None)
                meta = []
                if val is not None:
                    meta.append(f"{val:.4g}" if isinstance(val, float) else str(val))
                if op and thr is not None:
                    meta.append(f"{op} {thr}")
                if detail:
                    meta.append(str(detail))
                if meta:
                    t.append("  " + "  ".join(meta), style="#8A9795")
                t.append("\n")
            elapsed = getattr(vm, "elapsed_ms", 0.0)
            t.append(f"\n  verified in {elapsed:.1f} ms · engine-free", style="#8A9795")
            body.mount(Static(t))
        else:
            sub = Static("Checks run engine-free: schema, digest, references, rules, "
                         "provenance, energy and spectral gap.",
                         classes="meta center-text")
            body.mount(CenterState(
                EmptyState(motif="✓",
                           headline="Paste a certificate to verify.",
                           action="",
                           chips=[]),
                sub,
            ))
