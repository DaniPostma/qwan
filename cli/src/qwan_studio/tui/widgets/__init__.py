"""Custom components (§5.14). Typed view-models in, intent messages out."""

from __future__ import annotations

from rich.text import Text
from textual.widget import Widget
from textual.widgets import Static
from textual.containers import Horizontal, Vertical
from textual.message import Message

from qwan_studio.tui.viewmodels import (
    AnswerVM, ProofVM, BankVM, RunVM, VerifyVM, DatasetRecordVM,
    DiffVM, SettingsVM,
)
from qwan_studio.tui.messages import NodeFocused, RowActivated


class RenderState:
    """Mixin: render() emits render_state() as text."""

    def render(self) -> Text:
        return Text(self.render_state())


class StatusBadge(RenderState, Static):
    """Glyph + word + optional soft background."""

    def __init__(self, kind: str = "neutral", label: str = "", **kwargs) -> None:
        super().__init__(**kwargs)
        self.kind = kind
        self.label = label

    def render_state(self) -> str:
        glyph = {"certified": "✓", "abstained": "⊘", "danger": "✕",
                 "info": "ⓘ", "running": "◌", "stale": "!"}.get(self.kind, "○")
        return f"{glyph} {self.label or self.kind.upper()}"


class KeyValue(RenderState, Widget):
    """label column 12–14 cols, value column wraps."""

    def __init__(self, label: str, value: str = "—", **kwargs) -> None:
        super().__init__(**kwargs)
        self.label_text = label
        self.value_text = value

    def render_state(self) -> str:
        return f"{self.label_text:<14} {self.value_text}"


class Skeleton(RenderState, Widget):
    """3–5 bars in content shape; animated unless reduced-motion/idle."""

    def __init__(self, count: int = 3, **kwargs) -> None:
        super().__init__(**kwargs)
        self.count = count

    def render_state(self) -> str:
        return "░" * (10 * self.count)


class EmptyState(RenderState, Widget):
    """ASCII motif + headline + primary button + ≤2 chips."""

    def __init__(self, motif: str = "?", headline: str = "No activity yet.",
                 action: str = "Start with a question", chips: list[str] | None = None,
                 **kwargs) -> None:
        super().__init__(**kwargs)
        self.motif = motif
        self.headline = headline
        self.action = action
        self.chips = chips or []

    def render_state(self) -> str:
        lines = ["  " + self.motif, "", self.headline, "", self.action]
        if self.chips:
            lines.append("  " + "   ".join(self.chips))
        return "\n".join(lines)

    def render(self) -> Text:
        t = Text(justify="center")
        t.append(f"\n   {self.motif}\n\n", style="bold #58D6C7")
        t.append(f"{self.headline}\n", style="bold #E6ECEA")
        if self.action:
            t.append(f"\n  {self.action}  \n", style="bold #0B0F12 on #58D6C7")
        if self.chips:
            t.append("\n" + "   ".join(f"[ {c} ]" for c in self.chips) + "\n",
                     style="#8A9795")
        return t


class ErrorCard(RenderState, Static):
    """Title + code + summary + preserved-state sentence + actions + Details."""

    def __init__(self, title: str = "Error", code: str = "ERR_001",
                 summary: str = "", actions: list[str] | None = None,
                 details: str = "", **kwargs) -> None:
        super().__init__(**kwargs)
        self.title = title
        self.code = code
        self.summary = summary
        self.actions = actions or []
        self.details = details
        self.expanded = False

    def render_state(self) -> str:
        lines = [f"{self.title}  [{self.code}]", self.summary]
        if self.actions:
            lines.append("  " + "  ".join(self.actions))
        if self.expanded and self.details:
            lines.append("Details: " + self.details)
        return "\n".join(lines)


class AnswerCard(RenderState, Static):
    """Header badges + answer body + proof strip + action row."""

    def __init__(self, vm: AnswerVM | None = None, **kwargs) -> None:
        super().__init__(**kwargs)
        self.vm = vm or AnswerVM(session_id="s", query_id="q")
        if self.vm.status:
            self.add_class(f"-{self.vm.status}")

    def render_state(self) -> str:
        v = self.vm
        glyph = {"certified": "✓", "abstained": "⊘"}.get(v.status, "·")
        lines = [f"{glyph} {v.status_word}  {v.question}"]
        if v.status == "certified":
            parts = []
            if v.energy is not None and v.energy_threshold is not None:
                parts.append(f"energy {v.energy:.2f} ≤ {v.energy_threshold:.2f}")
            if v.spectral_gap is not None and v.spectral_gap_threshold is not None:
                parts.append(f"λ₂ {v.spectral_gap:.2f} ≥ {v.spectral_gap_threshold:.2f}")
            parts.append(f"{v.nodes} nodes · {v.sources} sources")
            lines.append("   " + "   ".join(parts))
            lines.append("")
            lines.append(v.answer)
            lines.append("")
            lines.append(f"proof {v.proof_id or '—'}   [ p Inspect proof ]   [ e Evidence ]   [ c Copy as CLI ]")
        elif v.status == "abstained":
            lines.append(f"   reason: {v.reason_code or '—'}")
            lines.append("")
            lines.append(v.answer or "No passage supports this question, so no certificate was produced.")
            lines.append("")
            lines.append("   [ t Teach this… ]   [ m Nearest misses ]   [ c Copy as CLI ]")
        else:
            lines.append("   " + (v.answer or "Working…"))
        return "\n".join(lines)

    def render(self) -> Text:
        v = self.vm
        accent, fg, muted = "#58D6C7", "#E6ECEA", "#8A9795"
        secondary, bg = "#B9C6C4", "#0B0F12"
        if v.status == "certified":
            badge, badge_color = "✓ CERTIFIED", "#78D69B"
        elif v.status == "abstained":
            badge, badge_color = "⊘ ABSTAINED", "#D9B36C"
        else:
            badge, badge_color = f"· {v.status_word}", secondary
        t = Text()
        t.append(f" {badge} ", style=f"bold {bg} on {badge_color}")
        t.append(f"  {v.question}", style=f"bold {fg}")
        if v.status == "certified":
            t.append("\n")
            sep = False
            if v.energy is not None and v.energy_threshold is not None:
                t.append(f"energy {v.energy:.2f} ≤ {v.energy_threshold:.2f}",
                         style="#78D69B")
                sep = True
            if v.spectral_gap is not None and v.spectral_gap_threshold is not None:
                if sep:
                    t.append("   ·   ", style=muted)
                t.append(f"λ₂ {v.spectral_gap:.2f} ≥ {v.spectral_gap_threshold:.2f}",
                         style="#78D69B")
                sep = True
            if sep:
                t.append("   ·   ", style=muted)
            t.append(f"{v.nodes} nodes · {v.sources} sources", style=secondary)
            t.append("\n\n")
            t.append(v.answer, style=fg)
            t.append("\n\n")
            t.append(f" proof {v.proof_id or '—'} ", style=f"bold {accent} on #12323A")
            t.append("  ")
            for label in ("p Inspect proof", "e Evidence", "c Copy as CLI"):
                t.append(f" [ {label} ] ", style=secondary)
                t.append(" ")
        elif v.status == "abstained":
            t.append("\n")
            t.append(f"reason: {v.reason_code or '—'}", style="#D9B36C")
            t.append("\n\n")
            t.append(v.answer or "No passage supports this question, so no certificate was produced.",
                     style=fg)
            t.append("\n\n")
            for label in ("t Teach this…", "m Nearest misses", "c Copy as CLI"):
                t.append(f" [ {label} ] ", style=secondary)
                t.append(" ")
        else:
            t.append(f"\n   {v.answer or 'Working…'}", style=muted)
        return t


class ProgressTimeline(RenderState, Static):
    """Vertical phases with state glyph, name, real counts, elapsed."""

    def __init__(self, phases: list[tuple[str, str]] | None = None, **kwargs) -> None:
        super().__init__(**kwargs)
        self.phases = phases or []

    def render_state(self) -> str:
        lines = []
        for name, state in self.phases:
            glyph = {"done": "✓", "running": "◌", "failed": "✕", "queued": "○"}.get(state, "○")
            lines.append(f"{glyph} {name}")
        return "\n".join(lines) or "—"


class Sparkline(RenderState, Widget):
    """Inline unicode bars + min/max/last labels."""

    def __init__(self, values: list[float] | None = None, **kwargs) -> None:
        super().__init__(**kwargs)
        self.values = values or []

    def render_state(self) -> str:
        bars = "▁▂▃▄▅▆▇█"
        if not self.values:
            return "no data"
        hi = max(self.values) or 1
        return "".join(bars[min(7, int(v / hi * 8))] for v in self.values)


class ProofOutline(RenderState, Widget):
    """Virtualized indented tree of proof nodes."""

    class NodeSelected(Message):
        def __init__(self, node_id: str) -> None:
            super().__init__()
            self.node_id = node_id

    def __init__(self, nodes: list[dict] | None = None, **kwargs) -> None:
        super().__init__(**kwargs)
        self.nodes = nodes or []
        self.expanded: set[str] = set()

    def render_state(self) -> str:
        lines = []
        for n in self.nodes:
            nid = n.get("id", "?")
            kind = n.get("kind", "?")
            label = n.get("label", "")
            glyph = {"goal": "◎", "concept": "◇", "document": "▤",
                     "hypothesis": "◈", "proof": "✓", "claim": "◆",
                     "plan": "▸"}.get(kind, "·")
            lines.append(f"{glyph} {nid} {kind} {label}")
        return "\n".join(lines) or "No proof selected."


class ProofCanvas(RenderState, Widget):
    """Layered DAG ≤150 nodes."""

    def __init__(self, nodes: list[dict] | None = None, edges: list[dict] | None = None,
                 **kwargs) -> None:
        super().__init__(**kwargs)
        self.nodes = nodes or []
        self.edges = edges or []

    def render_state(self) -> str:
        if not self.nodes:
            return "No graph."
        return f"Canvas · {len(self.nodes)} nodes · {len(self.edges)} edges"
