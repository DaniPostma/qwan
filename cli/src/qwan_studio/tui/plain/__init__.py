"""Plain-text renderers for view-models.

Used by ``--plain``/``--print``, snapshot CLI tests and screen readers. No
Textual import — pure ASCII string formatting, width-aware.

Design: every screen is a stack of bordered boxes (``+-- TITLE ---+``) with
word-wrapped content inside so nothing is cut at narrow widths.
"""

from __future__ import annotations

from qwan_studio.tui.viewmodels import (
    AnswerVM, BankVM, DiffVM, HomeVM, ProofVM, SettingsVM, VerifyVM,
)

HAIR = "─"
MAX_BOX = 100

_STATUS_GLYPH = {
    "certified": "✓",
    "abstained": "⊘",
    "pending": "…",
    "error": "✕",
    "cancelled": "⊘",
}


def _rule(width: int) -> str:
    return HAIR * max(10, min(width, MAX_BOX))


def _clip(line: str, width: int) -> str:
    if width <= 0 or len(line) <= width:
        return line
    if width == 1:
        return line[:1]
    return line[: width - 1] + "…"


def _wrap_words(text: str, width: int) -> list[str]:
    """Word-wrap text to width, no indent, never cutting a short word."""
    out: list[str] = []
    for para in (text or "").split("\n"):
        words = para.split()
        if not words:
            out.append("")
            continue
        line = ""
        for word in words:
            while len(word) > width:
                if line:
                    out.append(line)
                    line = ""
                out.append(word[:width])
                word = word[width:]
            if not line:
                line = word
            elif len(line) + 1 + len(word) <= width:
                line += " " + word
            else:
                out.append(line)
                line = word
        if line:
            out.append(line)
    return out


def _dims(width: int) -> tuple[int, int]:
    """Return (box width, content width) for the current terminal width."""
    w = max(20, min(width, MAX_BOX))
    return w, max(8, w - 4)


def _box(title: str, lines: list[str], width: int) -> list[str]:
    """Draw a bordered ASCII box; each input line is clipped to fit."""
    w, cw = _dims(width)
    title = _clip(title, max(4, w - 6)) if title else ""
    if title:
        head = "+-" + f" {title} ".center(w - 4, "-") + "-+"
    else:
        head = "+" + "-" * (w - 2) + "+"
    out = [head]
    for raw in lines:
        for piece in (raw or "").split("\n"):
            out.append("| " + _clip(piece, cw).ljust(cw) + " |")
    out.append("+" + "-" * (w - 2) + "+")
    return out


def _header(screen: str, width: int) -> list[str]:
    return [f"QWAN Studio · mylab   {screen}   ·   daemon   calm-dark   v1.0.0",
            _rule(width)]


# --------------------------------------------------------------------------- home
def render_plain_home(vm: HomeVM, width: int = 80) -> str:
    from qwan_studio.tui.menu import MENU_ITEMS
    _, cw = _dims(width)
    lines = _header("Home", width)
    lines += _box("MAIN MENU", [f"QWAN STUDIO  ·  compiled-reasoning workbench"], width)

    rows: list[str] = []
    for entry in MENU_ITEMS:
        row = f"{entry.glyph}  {entry.label:<10} {entry.hint}"
        rows.append(_clip(row, cw))
    lines += _box("ACTIONS", rows, width)

    status: list[str] = []
    if vm.empty:
        status.append("No activity yet.")
        status.extend(_wrap_words(
            "Ask a question to get your first certified answer or abstention.", cw))
    else:
        status.append("CONTINUE")
        for row in vm.continue_rows:
            status.extend(_wrap_words("▸ " + row, cw))
        if vm.bank_facts:
            status.append("")
            status.append("BANK")
            for fact in vm.bank_facts:
                status.extend(_wrap_words("· " + fact, cw))
    lines += _box("STATUS", status, width)

    lines.append("  ↑↓ move   Enter select   ? Help   ^Q Quit")
    return "\n".join(lines)


# --------------------------------------------------------------------------- ask
def _answer_card(vm: AnswerVM, width: int) -> list[str]:
    glyph = _STATUS_GLYPH.get(vm.status, "•")
    _, cw = _dims(width)
    title = f"{glyph} {vm.status_word}"

    if vm.status == "certified":
        body: list[str] = []
        if vm.question:
            body.extend(_wrap_words(vm.question, cw))
            body.append("")
        parts: list[str] = []
        if vm.energy is not None and vm.energy_threshold is not None:
            parts.append(f"energy {vm.energy:.2f} ≤ {vm.energy_threshold:.2f}")
        if vm.spectral_gap is not None and vm.spectral_gap_threshold is not None:
            parts.append(f"λ₂ {vm.spectral_gap:.2f} ≥ {vm.spectral_gap_threshold:.2f}")
        parts.append(f"{vm.nodes} nodes · {vm.sources} sources")
        body.extend(_wrap_words("  ".join(parts), cw))
        body.append("")
        body.extend(_wrap_words(vm.answer, cw))
        body.append("")
        body.append(f"proof {vm.proof_id or '—'}")
        card = _box(title, body, width)
        if vm.proof_id:
            card.append("  next: " + _clip(f"qwan-studio proof show {vm.proof_id}",
                                           max(10, width - 8)))
        return card

    if vm.status == "abstained":
        body = []
        if vm.question:
            body.extend(_wrap_words(vm.question, cw))
            body.append("")
        body.append(f"reason: {vm.reason_code or '—'}")
        body.append("")
        body.extend(_wrap_words(
            vm.answer or "No passage supports this question, so no certificate was produced.",
            cw))
        if vm.nearest_misses:
            body.append("")
            body.append("Nearest:")
            for m in vm.nearest_misses:
                body.extend(_wrap_words(
                    f"{m.get('doc_id')} \"{m.get('title')}\" ({m.get('score')})", cw))
        return _box(title, body, width)

    return _box(title, _wrap_words(vm.answer or "Working…", cw), width)


def render_plain_ask(vm: AnswerVM, width: int = 80) -> str:
    lines = _header("Ask", width)
    lines.append("Home  ›  Ask")
    if width >= 78:
        lines.append("  [ ↑ Ask ]  [ p Proof ]  [ e Evidence ]  [ r Replay ]  [ c Copy cmd ]  [ ⋮ More ]")
    else:
        lines.append("  [ ↑ Ask ] [ p Proof ] [ e Evidence ] [ r Replay ] [ ⋮ ]")
    lines.append(_rule(width))
    lines.extend(_answer_card(vm, width))
    lines.append(_rule(width))
    lines.append("  no bank  ·  idle  ·  ◉ 0")
    if width >= 78:
        lines.append("  Enter send   p proof   e evidence   r replay   c copy as CLI   ? Help")
    else:
        lines.append("  Enter send · p proof · e evidence · ? Help")
    return "\n".join(lines)


# --------------------------------------------------------------------------- proof
def _num(value) -> str:
    return "—" if value is None else f"{value:.2f}" if isinstance(value, float) else str(value)


def render_plain_proof(vm: ProofVM, width: int = 80) -> str:
    _, cw = _dims(width)
    lines = _header(f"Proof · {vm.proof_id}", width)
    lines.append(f"Home  ›  Proof {_clip(vm.proof_id, max(8, width - 18))}")

    glyph = "✓" if vm.admitted else "⊘" if vm.abstained else "•"
    head: list[str] = []
    if vm.goal:
        head.extend(_wrap_words(vm.goal, cw))
    head.append(f"root {vm.root or '—'}   {len(vm.nodes)} nodes · {len(vm.edges)} edges")
    lines += _box(f"{glyph} {vm.proof_id} · {vm.status_word}", head, width)

    if vm.nodes:
        outline = [f"{n.kind:<8} {n.id:<5} {_clip(n.label, max(8, cw - 14))}"
                   for n in vm.nodes[:12]]
        if len(vm.nodes) > 12:
            outline.append(f"… {len(vm.nodes) - 12} more rows")
        lines += _box("OUTLINE", outline, width)

    gates = [
        f"energy   {_num(vm.consistency_energy)}   ≤ {_num(vm.consistency_threshold)}",
        f"λ₂       {_num(vm.spectral_gap_value)}   ≥ {_num(vm.spectral_gap_threshold)}",
        f"status   {vm.status_word}",
    ]
    if vm.confidence is not None:
        gates.append(f"confidence {_num(vm.confidence)}")
    lines += _box("GATES", gates, width)

    if vm.checks:
        rows = [f"[{'✓' if c.ok else '✕'}] {c.id}"
                + (f"  {_num(c.value)} {c.op or ''} {_num(c.threshold)}"
                   if c.value is not None else "")
                for c in vm.checks]
        lines += _box("CHECKS", rows, width)

    lines.append(_rule(width))
    lines.append(f"  {_clip(vm.proof_id, 24)} · {vm.status_word} · energy "
                 f"{_num(vm.consistency_energy)} · λ₂ {_num(vm.spectral_gap_value)}")
    return "\n".join(lines)


# --------------------------------------------------------------------------- diff
def render_plain_diff(vm: DiffVM, width: int = 80) -> str:
    lines = _header("Proof Diff", width)
    lines.append("Home  ›  Proof Diff")
    lines += _box("SIDES", [
        f"A  {vm.proof_a}  {vm.status_a}".rstrip(),
        f"B  {vm.proof_b}  {vm.status_b}".rstrip(),
    ], width)
    lines += _box("SUMMARY", [
        f"unchanged {vm.unchanged}   added {vm.added}   removed {vm.removed}",
        f"relabeled {vm.relabeled}   re-premised {vm.re_premised}   "
        f"status-changed {vm.status_changed}",
        "",
        "first material difference:",
        vm.first_material_difference or "—",
    ], width)
    if vm.entries:
        rows = [f"{e.change:<15} {e.node_id}  {_clip(e.detail, max(8, _dims(width)[1] - 24))}"
                for e in vm.entries[:20]]
        if len(vm.entries) > 20:
            rows.append(f"… {len(vm.entries) - 20} more entries")
        lines += _box("ENTRIES", rows, width)
    lines.append(_rule(width))
    return "\n".join(lines)


# --------------------------------------------------------------------------- bank
def render_plain_bank(vm: BankVM, width: int = 80) -> str:
    w, cw = _dims(width)
    lines = _header("Bank", width)
    lines.append("Home  ›  Bank")
    lines += _box("BANK", [
        f"path   {vm.path or vm.bank_id or '—'}",
        f"docs   {vm.documents}   sections {len(vm.sections)}",
    ], width)
    if vm.sections:
        rows = [f"{_clip(s.name, max(8, cw - 22)):<16} {s.items:>4}  {s.bytes} B"
                for s in vm.sections]
        lines += _box("SECTIONS", rows, width)
    else:
        lines += _box("SECTIONS", ["No sections."], width)
    insp = [f"digest {vm.digest[:12] if vm.digest else '—'}"]
    for warning in vm.warnings[:3]:
        insp.append("warn   " + warning)
    if vm.capability_gap:
        insp.append("gap    " + (vm.capability_gap_hint or "capability gap"))
    lines += _box("INSPECTOR", insp, width)
    lines.append(_rule(width))
    return "\n".join(lines)


# --------------------------------------------------------------------------- verify
def render_plain_verify(vm: VerifyVM, width: int = 80) -> str:
    lines = _header("Verify", width)
    lines.append("Home  ›  Verify")
    lines += _box(f"{'✓' if vm.ok else '✕'} {'valid' if vm.ok else 'invalid'}", [
        f"target  {vm.target or '—'}",
        f"mode    {vm.mode}   signature {vm.signature}",
        f"time    {vm.elapsed_ms:.0f} ms",
    ], width)
    if vm.checks:
        lines += _box("CHECKS", [f"[{'✓' if c.ok else '✕'}] {c.id}" for c in vm.checks], width)
    lines.append(_rule(width))
    return "\n".join(lines)


# --------------------------------------------------------------------------- preferences
def render_plain_preferences(vm: SettingsVM, width: int = 80) -> str:
    _, cw = _dims(width)
    lines = _header("Settings", width)
    lines.append(f"Home  ›  Settings  ›  {vm.category}")
    if vm.categories:
        lines.append("  " + _clip("  |  ".join(vm.categories), width - 2))
    if vm.settings:
        rows = [f"{_clip(s.key, max(8, cw - 24)):<20} = {_clip(s.value, max(4, cw - 34))}"
                f"  ({s.origin})" for s in vm.settings]
    else:
        rows = ["No settings loaded."]
    lines += _box("SETTINGS", rows, width)
    lines.append(_rule(width))
    return "\n".join(lines)


# --------------------------------------------------------------------------- help
def render_plain_help(width: int = 80) -> str:
    lines = _header("Help", width)
    lines.append("Home  ›  Help")
    lines += _box("KEYBOARD SHORTCUTS", [
        "Ctrl+P   Commands palette",
        "Ctrl+O   Quick open",
        "?        This help",
        "F1       Manual",
        "g h      Home",
        "g a      Ask",
    ], width)
    lines += _box("MORE", [
        "qwan-studio man --list      manual topics",
        "qwan-studio help --all      every command",
        "qwan-studio studio --plain  this menu as text",
    ], width)
    lines.append(_rule(width))
    return "\n".join(lines)


def render_plain(screen_id: str, vm, width: int = 80) -> str:
    dispatch = {
        "home": render_plain_home,
        "ask": render_plain_ask,
        "proof": render_plain_proof,
        "diff": render_plain_diff,
        "bank": render_plain_bank,
        "verify": render_plain_verify,
        "preferences": render_plain_preferences,
        "help": lambda _vm, width=width: render_plain_help(width),
    }
    fn = dispatch.get(screen_id)
    if fn is None:
        return f"no plain renderer for {screen_id}"
    out = fn(vm, width)
    return "\n".join(_clip(line, width) for line in out.split("\n"))
