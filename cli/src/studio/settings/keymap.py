"""Keymap actions, chord canonicalisation and conflict validation.

This module is framework independent.  It provides the default QWAN Studio
keymap and the pure validation used by both :class:`SettingsManager` and the
Textual keymap editor.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Optional, Sequence


class KeymapError(ValueError):
    """Raised for malformed chords or invalid keymap operations."""

    def __init__(self, message: str, action: Optional[str] = None, chord: Optional[str] = None) -> None:
        super().__init__(message)
        self.message = message
        self.action = action
        self.chord = chord


@dataclass(frozen=True)
class KeymapAction:
    """One bindable action shown in the keymap editor."""

    action: str
    label: str
    description: str
    default: str
    group: str = "General"

    def as_dict(self) -> dict[str, str]:
        return {
            "action": self.action,
            "label": self.label,
            "description": self.description,
            "default": self.default,
            "group": self.group,
        }


@dataclass(frozen=True)
class KeymapIssue:
    """A validation problem attached to one action binding."""

    action: str
    chord: str
    message: str
    severity: str = "error"
    related: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "chord": self.chord,
            "message": self.message,
            "severity": self.severity,
            "related": list(self.related),
        }


#: Ordered registry of actions exposed by the settings keymap editor.
KEYMAP_ACTIONS: tuple[KeymapAction, ...] = (
    KeymapAction("app.command_palette", "Command palette", "Open the global command palette.", "Ctrl+P", "Application"),
    KeymapAction("app.help", "Help", "Show keyboard shortcuts and contextual help.", "F1", "Application"),
    KeymapAction("app.quit", "Quit", "Quit Studio or the standalone settings app.", "Ctrl+Q", "Application"),
    KeymapAction("app.theme_cycle", "Cycle theme", "Switch between dark and light Studio themes.", "Ctrl+T", "Application"),
    KeymapAction("app.sidebar_toggle", "Toggle sidebar", "Show or hide the Studio sidebar.", "Ctrl+B", "Application"),
    KeymapAction("app.refresh", "Refresh", "Reload the active view data.", "F5", "Application"),
    KeymapAction("app.model_picker", "Model picker", "Open the local model picker.", "Ctrl+O", "Application"),
    KeymapAction("studio.tab.home", "Home tab", "Switch to the Home tab.", "1", "Studio tabs"),
    KeymapAction("studio.tab.models", "Models tab", "Switch to the Models tab.", "2", "Studio tabs"),
    KeymapAction("studio.tab.graph", "Graph tab", "Switch to the Graph tab.", "3", "Studio tabs"),
    KeymapAction("studio.tab.train", "Train tab", "Switch to the Train tab.", "4", "Studio tabs"),
    KeymapAction("studio.tab.inspect", "Inspect tab", "Switch to the Inspect tab.", "5", "Studio tabs"),
    KeymapAction("studio.tab.compiler", "Compiler tab", "Switch to the Compiler/Jobs tab.", "6", "Studio tabs"),
    KeymapAction("studio.tab.settings", "Settings tab", "Switch to the Settings tab.", "7", "Studio tabs"),
    KeymapAction("settings.search", "Search settings", "Focus the settings search field.", "Ctrl+F", "Settings"),
    KeymapAction("settings.save", "Save settings", "Validate and save pending changes.", "Ctrl+S", "Settings"),
    KeymapAction("settings.reset_all", "Reset all settings", "Reset every editable field to its default.", "Ctrl+Shift+R", "Settings"),
    KeymapAction("settings.import", "Import settings", "Load settings from a TOML or JSON file.", "Ctrl+I", "Settings"),
    KeymapAction("settings.export", "Export settings", "Write the effective settings to a file.", "Ctrl+E", "Settings"),
    KeymapAction("settings.keymap", "Edit keymap", "Open the keymap editor.", "Ctrl+K", "Settings"),
    KeymapAction("settings.discard", "Discard changes", "Revert unsaved pending changes.", "Ctrl+Z", "Settings"),
    KeymapAction("settings.category_next", "Next category", "Select the next settings category.", "Alt+Down", "Settings"),
    KeymapAction("settings.category_prev", "Previous category", "Select the previous settings category.", "Alt+Up", "Settings"),
)

DEFAULT_KEYMAP: dict[str, str] = {item.action: item.default for item in KEYMAP_ACTIONS}
KEYMAP_ACTION_BY_ID: dict[str, KeymapAction] = {item.action: item for item in KEYMAP_ACTIONS}
KEYMAP_GROUPS: tuple[str, ...] = tuple(dict.fromkeys(item.group for item in KEYMAP_ACTIONS))


_MODIFIER_ORDER = ("ctrl", "alt", "shift", "meta")
_MODIFIER_ALIASES = {
    "ctrl": "ctrl",
    "control": "ctrl",
    "ctl": "ctrl",
    "alt": "alt",
    "opt": "alt",
    "option": "alt",
    "shift": "shift",
    "meta": "meta",
    "cmd": "meta",
    "command": "meta",
    "super": "meta",
    "win": "meta",
    "windows": "meta",
}
_MODIFIER_DISPLAY = {"ctrl": "Ctrl", "alt": "Alt", "shift": "Shift", "meta": "Cmd"}

_NAMED_KEYS = {
    "enter": "enter",
    "return": "enter",
    "newline": "enter",
    "esc": "esc",
    "escape": "esc",
    "tab": "tab",
    "backtab": "backtab",
    "space": "space",
    "spacebar": "space",
    "backspace": "backspace",
    "back_space": "backspace",
    "bs": "backspace",
    "delete": "delete",
    "del": "delete",
    "insert": "insert",
    "ins": "insert",
    "home": "home",
    "end": "end",
    "pageup": "pageup",
    "page_up": "pageup",
    "pgup": "pageup",
    "pagedown": "pagedown",
    "page_down": "pagedown",
    "pgdn": "pagedown",
    "up": "up",
    "arrowup": "up",
    "arrow_up": "up",
    "down": "down",
    "arrowdown": "down",
    "arrow_down": "down",
    "left": "left",
    "arrowleft": "left",
    "arrow_left": "left",
    "right": "right",
    "arrowright": "right",
    "arrow_right": "right",
    "menu": "menu",
    "capslock": "capslock",
    "caps_lock": "capslock",
    "numlock": "numlock",
    "num_lock": "numlock",
    "printscreen": "printscreen",
    "print_screen": "printscreen",
    "pause": "pause",
    "scrolllock": "scrolllock",
    "scroll_lock": "scrolllock",
}
for _n in range(1, 25):
    _NAMED_KEYS[f"f{_n}"] = f"f{_n}"

_SYMBOL_KEYS = {
    "question_mark": "?",
    "exclamation_mark": "!",
    "slash": "/",
    "backslash": "\\",
    "period": ".",
    "full_stop": ".",
    "comma": ",",
    "colon": ":",
    "semicolon": ";",
    "plus": "+",
    "minus": "-",
    "hyphen": "-",
    "equals_sign": "=",
    "equals": "=",
    "underscore": "_",
    "asterisk": "*",
    "ampersand": "&",
    "percent_sign": "%",
    "percent": "%",
    "dollar_sign": "$",
    "hash": "#",
    "number_sign": "#",
    "at": "@",
    "at_sign": "@",
    "caret": "^",
    "tilde": "~",
    "grave_accent": "`",
    "backtick": "`",
    "quote": "'",
    "apostrophe": "'",
    "quotation_mark": '"',
    "left_parenthesis": "(",
    "right_parenthesis": ")",
    "left_bracket": "[",
    "right_bracket": "]",
    "left_brace": "{",
    "right_brace": "}",
    "less_than": "<",
    "greater_than": ">",
    "vertical_bar": "|",
    "pipe": "|",
}

_NAMED_DISPLAY = {
    "enter": "Enter",
    "esc": "Esc",
    "tab": "Tab",
    "backtab": "Shift+Tab",
    "space": "Space",
    "backspace": "Backspace",
    "delete": "Delete",
    "insert": "Insert",
    "home": "Home",
    "end": "End",
    "pageup": "PageUp",
    "pagedown": "PageDown",
    "menu": "Menu",
    "capslock": "CapsLock",
    "numlock": "NumLock",
    "printscreen": "PrintScreen",
    "pause": "Pause",
    "scrolllock": "ScrollLock",
    "up": "Up",
    "down": "Down",
    "left": "Left",
    "right": "Right",
}


def _normalize_key_name(raw: str) -> str:
    text = raw.strip()
    if not text:
        raise KeymapError("empty key name in chord")
    if text == " ":
        return "space"
    if len(text) == 1:
        if text.isalpha():
            return text.lower()
        return text
    lowered = text.casefold()
    if lowered in _SYMBOL_KEYS:
        return _SYMBOL_KEYS[lowered]
    if lowered in _NAMED_KEYS:
        return _NAMED_KEYS[lowered]
    raise KeymapError(f"unknown key name {raw!r}")


def _split_steps(text: str) -> list[str]:
    if not isinstance(text, str):
        raise KeymapError("chord must be a string")
    tokens: list[str] = []
    current: list[str] = []
    quote: Optional[str] = None
    for ch in text.strip():
        if quote is not None:
            if ch == quote:
                quote = None
            else:
                current.append(ch)
            continue
        if ch in ("'", '"'):
            quote = ch
            continue
        if ch.isspace():
            if current:
                tokens.append("".join(current))
                current = []
            continue
        current.append(ch)
    if quote is not None:
        raise KeymapError("unterminated quote in chord")
    if current:
        tokens.append("".join(current))
    if not tokens:
        raise KeymapError("chord may not be empty")
    return tokens


def _parse_step(token: str) -> tuple[tuple[str, ...], str]:
    raw = token.strip()
    if raw in ("+", "-"):
        return (), raw
    if raw.endswith(("-", "+")) and len(raw) > 1:
        key_char = raw[-1]
        head = raw[:-1]
        raw_parts = [part for part in re.split(r"[+\-]", head) if part]
        raw_parts.append(key_char)
    else:
        raw_parts = [part for part in re.split(r"[+\-]", raw) if part]
    if not raw_parts:
        raise KeymapError(f"invalid chord step {token!r}")
    mods: list[str] = []
    key_token = raw_parts[-1]
    for part in raw_parts[:-1]:
        alias = _MODIFIER_ALIASES.get(part.casefold())
        if alias is None:
            raise KeymapError(f"unknown modifier {part!r} in chord")
        if alias not in mods:
            mods.append(alias)
    key = _normalize_key_name(key_token)
    # Bare upper-case letters imply Shift, matching common key notation.
    if len(key_token) == 1 and key_token.isalpha() and key_token.isupper():
        if not mods:
            mods.append("shift")
    ordered = tuple(mod for mod in _MODIFIER_ORDER if mod in mods)
    return ordered, key


def parse_chord(text: str) -> tuple[tuple[tuple[str, ...], str], ...]:
    """Parse *text* into an immutable tuple of ``(modifiers, key)`` steps."""

    steps: list[tuple[tuple[str, ...], str]] = []
    for token in _split_steps(text):
        steps.append(_parse_step(token))
    return tuple(steps)


def _format_step(mods: Sequence[str], key: str) -> str:
    if not mods and key == "backtab":
        return "Shift+Tab"
    parts = [_MODIFIER_DISPLAY[mod] for mod in _MODIFIER_ORDER if mod in mods]
    if key in _NAMED_DISPLAY:
        display = _NAMED_DISPLAY[key]
    elif len(key) == 2 and key.startswith("f") and key[1:].isdigit():
        display = key.upper()
    elif len(key) == 1 and key.isalpha():
        display = key.upper() if mods else key
    else:
        display = key
    return "+".join(parts + [display])


def serialize_chord(steps: Sequence[tuple[Sequence[str], str]]) -> str:
    """Serialise parsed chord steps into canonical display text."""

    return " ".join(_format_step(mods, key) for mods, key in steps)


def canonicalize_chord(text: str) -> str:
    """Return the canonical spelling of *text* or raise :class:`KeymapError`."""

    return serialize_chord(parse_chord(text))


def chord_signature(text: str) -> tuple[tuple[tuple[str, ...], str], ...]:
    """Return a comparison signature for conflict detection."""

    return parse_chord(text)


def chords_equal(left: str, right: str) -> bool:
    try:
        return chord_signature(left) == chord_signature(right)
    except KeymapError:
        return False


def chord_from_textual_key(key: str, character: Optional[str] = None) -> str:
    """Translate a Textual ``event.key`` (and optional character) to canonical text.

    Textual represents punctuation keys by names such as ``question_mark`` and
    encodes modifiers with ``+`` (for example ``ctrl+shift+r``).
    """

    if not isinstance(key, str) or not key.strip():
        raise KeymapError("empty key event")
    raw = key.strip()
    if raw in ("+", "-"):
        return raw
    if "+" in raw:
        parts = [part for part in raw.split("+") if part]
    elif "-" in raw and not len(raw) == 1:
        # Textual key names use hyphens only rarely; treat separator cautiously.
        parts = [part for part in raw.split("-") if part]
    else:
        parts = [raw]
    if not parts:
        raise KeymapError(f"invalid key event {key!r}")
    mods: list[str] = []
    remaining = parts[:]
    while len(remaining) > 1 and remaining[0].casefold() in _MODIFIER_ALIASES:
        alias = _MODIFIER_ALIASES[remaining[0].casefold()]
        if alias not in mods:
            mods.append(alias)
        remaining.pop(0)
    key_token = remaining[-1] if len(remaining) == 1 else "+".join(remaining)
    if len(remaining) > 1:
        # Unknown prefix: join as a single key token for error reporting.
        key_token = "+".join(remaining)
    lowered = key_token.casefold()
    if lowered == "space" and character == " ":
        normalized_key = "space"
    elif len(key_token) == 1:
        if character and len(character) == 1 and character.isupper() and character.isalpha():
            normalized_key = character.lower()
            if "shift" not in mods:
                mods.append("shift")
        else:
            normalized_key = key_token.lower() if key_token.isalpha() else key_token
    else:
        normalized_key = _normalize_key_name(key_token)
        if normalized_key != "space" and character and character == " ":
            normalized_key = "space"
    if normalized_key == "backtab":
        if "shift" not in mods:
            mods.append("shift")
        normalized_key = "tab"
    ordered = tuple(mod for mod in _MODIFIER_ORDER if mod in mods)
    return serialize_chord(((ordered, normalized_key),))


def normalize_binding_map(bindings: Mapping[str, Any]) -> dict[str, str]:
    """Canonicalise every valid binding, dropping invalid ones."""

    result: dict[str, str] = {}
    for action, chord in bindings.items():
        if not isinstance(action, str) or not isinstance(chord, str):
            continue
        if action not in KEYMAP_ACTION_BY_ID:
            continue
        try:
            result[action] = canonicalize_chord(chord)
        except KeymapError:
            continue
    return result


def validate_keymap(
    bindings: Mapping[str, Any],
    actions: Iterable[KeymapAction] = KEYMAP_ACTIONS,
) -> list[KeymapIssue]:
    """Return all validation issues for *bindings* (errors and conflicts)."""

    action_list = list(actions)
    known = {item.action for item in action_list}
    order = {item.action: index for index, item in enumerate(action_list)}
    issues: list[KeymapIssue] = []
    parsed: dict[str, tuple[tuple[str, ...], str]] = {}
    parsed_map: dict[str, tuple[tuple[tuple[str, ...], str], ...]] = {}

    for action in sorted(bindings, key=lambda a: order.get(a, 10_000)):
        chord = bindings[action]
        if action not in known:
            issues.append(
                KeymapIssue(
                    action=action,
                    chord=str(chord),
                    message="unknown keymap action",
                    related=(),
                )
            )
            continue
        if not isinstance(chord, str) or not chord.strip():
            issues.append(
                KeymapIssue(action=action, chord=str(chord), message="chord may not be empty")
            )
            continue
        try:
            signature = chord_signature(chord)
            parsed_map[action] = signature
            if len(signature) == 1:
                parsed[action] = signature[0]
        except KeymapError as exc:
            issues.append(KeymapIssue(action=action, chord=str(chord), message=str(exc)))

    actions_by_chord: dict[tuple[tuple[tuple[str, ...], str], ...], list[str]] = {}
    for action, signature in parsed_map.items():
        actions_by_chord.setdefault(signature, []).append(action)
    for signature, owners in actions_by_chord.items():
        if len(owners) < 2:
            continue
        canonical = serialize_chord(signature)
        for action in owners:
            others = tuple(other for other in owners if other != action)
            issues.append(
                KeymapIssue(
                    action=action,
                    chord=bindings.get(action, canonical),
                    message=(
                        f"chord {canonical} conflicts with "
                        + ", ".join(sorted(others))
                    ),
                    related=others,
                )
            )

    missing = [item.action for item in action_list if item.action not in bindings]
    for action in missing:
        issues.append(
            KeymapIssue(
                action=action,
                chord="",
                message="binding missing; using default",
                severity="warning",
                related=(),
            )
        )
    issues.sort(key=lambda issue: (order.get(issue.action, 10_000), issue.severity, issue.message))
    return issues


def keymap_errors(bindings: Mapping[str, Any]) -> dict[str, str]:
    """Return the first error message per action for form validation."""

    errors: dict[str, str] = {}
    for issue in validate_keymap(bindings):
        if issue.severity != "error":
            continue
        errors.setdefault(issue.action, issue.message)
    return errors


def format_keymap_lines(bindings: Mapping[str, Any], *, include_headers: bool = True) -> list[str]:
    """Render a readable keymap summary grouped by action group."""

    lines: list[str] = []
    order = {item.action: index for index, item in enumerate(KEYMAP_ACTIONS)}
    by_group: dict[str, list[KeymapAction]] = {}
    for item in KEYMAP_ACTIONS:
        by_group.setdefault(item.group, []).append(item)
    for group, items in by_group.items():
        if include_headers:
            lines.append(f"{group}")
        for item in sorted(items, key=lambda a: order.get(a.action, 999)):
            chord = bindings.get(item.action, item.default)
            lines.append(f"  {item.label:<24} {chord:<16} {item.action}")
    return lines


__all__ = [
    "DEFAULT_KEYMAP",
    "KEYMAP_ACTIONS",
    "KEYMAP_ACTION_BY_ID",
    "KEYMAP_GROUPS",
    "KeymapAction",
    "KeymapError",
    "KeymapIssue",
    "canonicalize_chord",
    "chord_from_textual_key",
    "chord_signature",
    "chords_equal",
    "format_keymap_lines",
    "keymap_errors",
    "normalize_binding_map",
    "parse_chord",
    "serialize_chord",
    "validate_keymap",
]
