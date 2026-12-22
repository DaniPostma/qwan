"""Keymap chord-dispatch matrix tests."""

from __future__ import annotations

import pytest

from qwan_studio.tui.keymap import (
    parse_chord, canon_key, chord_display, detect_conflicts,
    preset_bindings, build_textual_bindings, which_key_options,
    PRESETS,
)
from textual.binding import Binding


def test_parse_chord_single():
    assert parse_chord("ctrl+p") == ("ctrl+p",)


def test_parse_chord_chord():
    assert parse_chord("g a") == ("g", "a")
    assert parse_chord("ctrl+x h") == ("ctrl+x", "h")


def test_canon_key_glyph():
    assert canon_key("⇄ / s") == "s"
    assert canon_key("ctrl+p") == "ctrl+p"


def test_conflict_detection():
    from qwan_studio.tui.keymap import KeyBinding
    bs = [
        KeyBinding(command_id="a", chord="ctrl+p", context="global", preset="default"),
        KeyBinding(command_id="b", chord="ctrl+p", context="global", preset="default"),
    ]
    conflicts = detect_conflicts(bs)
    assert conflicts == [("ctrl+p", "a", "b")]


def test_preset_bindings_unique_keys():
    for preset in ("default", "vim", "emacs"):
        for context in ("global", "ask", "proof", "settings", "verify"):
            bs = preset_bindings(preset, context)
            keys = [b.chord.split()[-1] for b in bs]
            assert len(keys) == len(set(keys)), (preset, context, keys)


def test_build_textual_bindings_are_bindings():
    bs = preset_bindings("default", "global")
    textual = build_textual_bindings(bs)
    assert all(isinstance(b, Binding) for b in textual)
    assert any(b.key == "ctrl+p" and b.action == "palette.open" for b in textual)


def test_which_key_options():
    opts = which_key_options("g", "default", "global")
    continuations = [k for k, _, _ in opts]
    assert "h" in continuations and "a" in continuations and "p" in continuations
