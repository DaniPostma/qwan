"""Keymap presets, chord parsing, conflict detection and Binding generation.

Presets map (context, command_id) -> chord string. A chord is either a single
key (bound directly via Textual ``Binding``) or a prefix sequence like
``"g a"`` (handled by the :class:`WhichKey` overlay: the prefix key opens it,
the continuation key dispatches).

Single-letter keys are only active when focus is not in a text input; the app
guards this by only binding them on screens/panels, never on inputs.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from textual.binding import Binding

PresetName = Literal["default", "vim", "emacs"]
Context = Literal[
    "global", "home", "ask", "proof", "diff", "bank", "dataset", "runs",
    "eval", "verify", "settings", "help", "ternary", "contradictions",
]

# Canonical glyph -> textual-friendly key used for the actual Binding.
# Display keeps the glyph; the binding key is the ASCII equivalent.
GLYPH_KEY = {
    "⇄": "s",
    "Δ": "d",
    "■": "c",
    "▶": "r",
    "⟳": "a",
}


def canon_key(chord: str) -> str:
    """Return the key Textual should bind for a chord string."""
    key = chord.split()[-1]
    return GLYPH_KEY.get(key, key)


def chord_display(chord: str) -> str:
    """Human display for a chord (keeps glyphs)."""
    return chord


def parse_chord(chord: str) -> tuple[str, ...]:
    """Split a chord into normalized key names, e.g. ``"ctrl+x h" -> ("ctrl+x","h")``."""
    return tuple(part.strip() for part in chord.split() if part.strip())


@dataclass(frozen=True)
class KeyBinding:
    command_id: str
    chord: str
    context: Context
    preset: PresetName


# ---------------------------------------------------------------------------
# Presets: context -> {command_id: chord}
# ---------------------------------------------------------------------------

GLOBAL: dict[str, str] = {
    "palette.open": "ctrl+p",
    "quick_open.open": "ctrl+o",
    "search.workspace": "ctrl+shift+f",
    "command_line.open": ":",
    "nav.home": "g h",
    "nav.ask": "g a",
    "nav.proofs": "g p",
    "nav.bank": "g b",
    "nav.dataset": "g d",
    "nav.runs": "g r",
    "nav.eval": "g e",
    "nav.verify": "g v",
    "nav.contradictions": "g c",
    "preferences.open": "ctrl+,",
    "help.open": "?",
    "help.manual": "f1",
    "help.next_tip": "f2",
    "help.reopen_onboarding": "",
    "help.show_tour": "",
    "help.search": "/",
    "help.close": "escape",
    "view.refresh": "f5",
    "view.focus_mode": "z",
    "view.toggle_inspector": "ctrl+i",
    "view.cycle_region": "f6",
    "view.label_jump": "ctrl+space",
    "view.pin": "p",
    "view.screendump": "ctrl+x p",
    "view.filter": "/",
    "view.copy_value": "y",
    "copy.menu": "y",
    "notifications.open": "ctrl+n",
    "notifications.dismiss_toasts": "alt+t",
    "scratch.capture": "f2",
    "edit.undo": "ctrl+z",
    "edit.redo": "ctrl+shift+z",
    "app.cancel": "ctrl+c",
    "app.quit": "ctrl+q",
    "tab.close": "ctrl+w",
    "tab.reopen": "ctrl+shift+t",
    "tab.prev": "alt+left",
    "tab.next": "alt+right",
    "open.in_new_tab": "ctrl+enter",
    "open.pin_tab": "alt+enter",
    "pane.split_h": "ctrl+x -",
    "pane.split_v": "ctrl+x |",
    "pane.close": "ctrl+x q",
    "pane.focus_left": "ctrl+x h",
    "pane.focus_down": "ctrl+x j",
    "pane.focus_up": "ctrl+x k",
    "pane.focus_right": "ctrl+x l",
    "pane.shrink": "ctrl+x [",
    "pane.grow": "ctrl+x ]",
    "pane.equalize": "ctrl+x 0",
    "pane.focus_n": "",
    "focus.next": "tab",
    "focus.prev": "shift+tab",
    "overlay.close": "escape",
}

ASK: dict[str, str] = {
    "ask.send": "enter",
    "ask.focus_input": "enter",
    "ask.open_proof": "p",
    "ask.evidence": "e",
    "ask.replay": "r",
    "ask.copy_command": "c",
    "ask.copy_proof_id": "n",
    "proof.compare": "d",
    "proof.export": "ctrl+e",
    "ask.options": "o",
    "ask.pin": "s",
    "ask.switch_session": "ctrl+shift+o",
    "ask.cancel": "ctrl+c",
    "ask.history_prev": "up",
    "ask.history_next": "down",
}

PROOF: dict[str, str] = {
    "proof.move_down": "down",
    "proof.move_up": "up",
    "proof.page_down": "pagedown",
    "proof.page_up": "pageup",
    "proof.collapse": "left",
    "proof.expand": "right",
    "proof.focus_node": "enter",
    "proof.verify.independent": "v",
    "proof.open_source": "e",
    "proof.diff": "d",
    "replay.run": "r",
    "proof.copy": "f",
    "proof.explain_value": "i",
    "view.filter": "/",
    "proof.nearest_miss": "m",
}

DIFF: dict[str, str] = {
    "diff.swap": "s",
    "diff.explain": "e",
    "diff.provenance": "p",
    "diff.next_change": "n",
    "view.filter": "/",
}

BANK: dict[str, str] = {
    "bank.ternary": "t",
    "bank.inspect": "i",
    "bank.contradictions": "c",
    "bank.search": "s",
    "bank.diff": "d",
    "bank.explain": "i",
}

PREFS: dict[str, str] = {
    "settings.search": "/",
    "settings.edit_toggle": "enter",
    "settings.origin": "o",
    "settings.reset": "r",
    "settings.reload": "f5",
    "keybindings.edit": "e",
}

VERIFY: dict[str, str] = {
    "verify.run": "enter",
    "verify.check_signature": "c",
    "verify.export_checks": "e",
    "verify.import_file": "i",
    "verify.copy_diagnostic": "y",
    "verify.clear": "ctrl+u",
}

OVERLAY: dict[str, str] = {
    "palette.select": "enter",
    "palette.keep_open": "ctrl+enter",
    "palette.copy_cli": "alt+enter",
    "quick_open.select": "enter",
    "search.select": "enter",
    "notification.dismiss": "d",
    "notification.snooze": "s",
    "notification.mark_unread": "u",
    "dialog.confirm": "enter",
    "dialog.cancel": "escape",
}

PRESETS: dict[PresetName, dict[Context, dict[str, str]]] = {
    "default": {
        "global": GLOBAL,
        "ask": ASK,
        "proof": PROOF,
        "diff": DIFF,
        "bank": BANK,
        "settings": PREFS,
        "verify": VERIFY,
        "overlay": OVERLAY,
    },
    "vim": {
        "global": {**GLOBAL, "nav.home": "g h", "nav.ask": "g a"},
        "ask": {**ASK},
        "proof": {**PROOF, "proof.move_down": "j", "proof.move_up": "k",
                  "proof.collapse": "h", "proof.expand": "l"},
        "settings": PREFS,
        "verify": VERIFY,
        "overlay": OVERLAY,
    },
    "emacs": {
        "global": GLOBAL,
        "ask": ASK,
        "proof": PROOF,
        "settings": PREFS,
        "verify": VERIFY,
        "overlay": OVERLAY,
    },
}


def preset_bindings(preset: PresetName, context: Context) -> list[KeyBinding]:
    out: list[KeyBinding] = []
    seen: set[str] = set()
    ctx_map = PRESETS[preset].get(context, {})
    for command_id, chord in ctx_map.items():
        if not chord:
            continue
        # Multi-key chords are dispatched by the WhichKey overlay, not bound.
        if len(parse_chord(chord)) != 1:
            continue
        key = canon_key(chord)
        if key in seen:
            continue
        seen.add(key)
        out.append(KeyBinding(command_id=command_id, chord=chord,
                              context=context, preset=preset))
    return out


def detect_conflicts(bindings: list[KeyBinding]) -> list[tuple[str, str, str]]:
    """Return [(chord, id_a, id_b)] for duplicate chords within a context."""
    seen: dict[str, str] = {}
    conflicts: list[tuple[str, str, str]] = []
    for b in bindings:
        key = canon_key(b.chord)
        if key in seen:
            conflicts.append((key, seen[key], b.command_id))
        else:
            seen[key] = b.command_id
    return conflicts


def build_textual_bindings(bindings: list[KeyBinding]) -> list[Binding]:
    """Convert KeyBindings into Textual Binding objects (single keys only)."""
    result: list[Binding] = []
    for b in bindings:
        key = canon_key(b.chord)
        result.append(Binding(key, b.command_id, description=b.command_id,
                              show=True, id=b.command_id))
    return result


def which_key_options(prefix: str, preset: PresetName, context: Context) -> list[tuple[str, str, str]]:
    """Continuation options for a pending prefix chord, e.g. prefix="g"."""
    options: list[tuple[str, str, str]] = []
    # Titles come from the registry at render time; here we only know ids.
    ctx_map = PRESETS[preset].get(context, {})
    g_map = PRESETS[preset].get("global", {})
    for command_id, chord in {**g_map, **ctx_map}.items():
        parts = parse_chord(chord)
        if len(parts) == 2 and parts[0] == prefix:
            options.append((parts[1], command_id, command_id))
    return options
