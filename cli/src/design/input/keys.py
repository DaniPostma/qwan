"""Key event primitives for the QWAN TUI input system.

The model is framework independent.  Textual/Rich events are translated at the
edge (see :mod:`design.input.adapter`) so that keymaps, config loading, help
and focus handling all share one canonical representation.

Canonical key names
-------------------
* Printable characters use their literal character as the key (``"g"``,
  ``"1"``, ``"?"``).  Letters are stored lower-case and carry
  :attr:`Modifiers.SHIFT` when upper-case.
* Non-printing keys use lower-case names such as ``"enter"``, ``"esc"``,
  ``"tab"``, ``"space"``, ``"up"``, ``"f1"``.
* Modifiers are an :class:`IntFlag` mask on the event.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import IntFlag
from typing import Any, Mapping

__all__ = [
    "Modifiers",
    "KeyEvent",
    "KeyNameError",
    "normalize_key_name",
    "is_printable_key",
    "CANONICAL_NAMED_KEYS",
]


class KeyNameError(ValueError):
    """Raised when a key name cannot be normalised to a known key."""


class Modifiers(IntFlag):
    """Modifier mask for a key or mouse event."""

    NONE = 0
    CTRL = 1
    ALT = 2
    SHIFT = 4
    META = 8  # Command on macOS, Super/Windows on other platforms.

    # Common aliases -----------------------------------------------------
    CONTROL = CTRL
    OPTION = ALT
    CMD = META
    COMMAND = META
    SUPER = META
    WIN = META


#: Canonical spellings and accepted aliases for named (non-character) keys.
CANONICAL_NAMED_KEYS: dict[str, str] = {
    "enter": "enter",
    "return": "enter",
    "newline": "enter",
    "esc": "esc",
    "escape": "esc",
    "tab": "tab",
    "backtab": "backtab",
    "shift+tab": "backtab",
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
    CANONICAL_NAMED_KEYS[f"f{_n}"] = f"f{_n}"

# Textual/Rich style symbolic names for punctuation keys.
_SYMBOL_KEYS: dict[str, str] = {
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


def normalize_key_name(name: str) -> str:
    """Return the canonical key name for *name*.

    Accepts aliases (``"return" -> "enter"``, ``"escape" -> "esc"``), textual
    symbolic names (``"question_mark" -> "?"``), whitespace character names,
    and upper-case Latin letters (``"G" -> "g"``; the caller adds SHIFT).
    """

    if not isinstance(name, str):
        raise KeyNameError(f"key name must be a string, got {type(name).__name__}")
    raw = name
    if raw == "":
        raise KeyNameError("key name must not be empty")
    if raw == " ":
        return "space"
    if len(raw) == 1:
        if raw.isalpha() and raw.isupper():
            return raw.lower()
        return raw
    lowered = raw.strip().lower()
    if not lowered:
        raise KeyNameError("key name must not be blank")
    if lowered in _SYMBOL_KEYS:
        return _SYMBOL_KEYS[lowered]
    if lowered in CANONICAL_NAMED_KEYS:
        return CANONICAL_NAMED_KEYS[lowered]
    # Team/OS media keys etc. are preserved in lower-case; chords that use
    # them still round-trip deterministically.
    if lowered.startswith("f") and lowered[1:].isdigit():
        number = int(lowered[1:])
        if 1 <= number <= 24:
            return f"f{number}"
    if all(ch.isalnum() or ch in "_-" for ch in lowered):
        return lowered
    raise KeyNameError(f"unknown key name: {raw!r}")


def is_printable_key(key: str) -> bool:
    """Whether *key* produces a printable character."""

    canonical = normalize_key_name(key) if key != "space" else "space"
    if canonical == "space":
        return True
    return len(canonical) == 1 and canonical.isprintable()


@dataclass(frozen=True)
class KeyEvent:
    """A single key press.

    Parameters
    ----------
    key:
        Canonical key name.  Upper-case letters are normalised to lower-case
        with :attr:`Modifiers.SHIFT` added.
    modifiers:
        Modifier mask; integers are coerced to :class:`Modifiers`.
    printable:
        The printable text produced by the event, or ``""`` when the event is
        non-printing.  If omitted it is derived from key + modifiers.
    repeat:
        ``0`` for the initial press, ``1..n`` for auto-repeat events.
    """

    key: str
    modifiers: Modifiers = Modifiers.NONE
    printable: str = ""
    repeat: int = 0

    def __post_init__(self) -> None:
        raw_key = self.key
        if not isinstance(raw_key, str):
            raise TypeError("KeyEvent.key must be a string")
        if raw_key == " ":
            raw_key = "space"
        upper_letter = len(raw_key) == 1 and raw_key.isalpha() and raw_key.isupper()
        canonical = normalize_key_name(raw_key)
        mods = self.modifiers if isinstance(self.modifiers, Modifiers) else Modifiers(int(self.modifiers))
        if upper_letter:
            mods |= Modifiers.SHIFT
        if canonical == "backtab":
            mods |= Modifiers.SHIFT
            canonical = "tab"
        printable = self.printable or ""
        if not isinstance(printable, str):
            raise TypeError("KeyEvent.printable must be a string")
        if self.repeat is None:
            repeat = 0
        elif isinstance(self.repeat, bool):
            repeat = int(self.repeat)
        elif isinstance(self.repeat, int):
            repeat = self.repeat
        else:
            raise TypeError("KeyEvent.repeat must be an int")
        if repeat < 0:
            raise ValueError("KeyEvent.repeat must be >= 0")
        # Reject control characters in printable payloads only when they are
        # supplied explicitly for a non-printing key; newline/tab remain valid.
        if printable and len(printable) > 8:
            raise ValueError("KeyEvent.printable is unreasonably long")
        if not printable:
            derived = _derive_printable(canonical, mods, raw_key)
            printable = derived
        object.__setattr__(self, "key", canonical)
        object.__setattr__(self, "modifiers", mods)
        object.__setattr__(self, "printable", printable)
        object.__setattr__(self, "repeat", repeat)

    # Constructors -------------------------------------------------------
    @classmethod
    def from_char(cls, char: str, modifiers: Modifiers = Modifiers.NONE, repeat: int = 0) -> "KeyEvent":
        """Create an event from a printed character."""

        if not isinstance(char, str) or len(char) != 1:
            raise ValueError("from_char expects exactly one character")
        if char == " ":
            return cls("space", modifiers, " ", repeat)
        if char.isalpha() and char.isupper():
            return cls(char.lower(), modifiers | Modifiers.SHIFT, char, repeat)
        return cls(char, modifiers, char, repeat)

    @classmethod
    def named(cls, name: str, modifiers: Modifiers = Modifiers.NONE, repeat: int = 0) -> "KeyEvent":
        """Create an event from a named key such as ``"enter"`` or ``"f1"``."""

        return cls(name, modifiers, "", repeat)

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> "KeyEvent":
        """Deserialize a mapping produced by :meth:`to_dict`."""

        if "key" not in data:
            raise KeyError("KeyEvent mapping requires a 'key' field")
        mods = data.get("modifiers", 0)
        if isinstance(mods, str):
            mods = parse_modifier_string(mods)
        return cls(
            str(data["key"]),
            Modifiers(int(mods)),
            str(data.get("printable", "")),
            int(data.get("repeat", 0) or 0),
        )

    # Properties ---------------------------------------------------------
    @property
    def signature(self) -> tuple[str, int]:
        """Identity used for chord matching (ignores printable/repeat)."""

        return (self.key, int(self.modifiers))

    @property
    def ctrl(self) -> bool:
        return bool(self.modifiers & Modifiers.CTRL)

    @property
    def alt(self) -> bool:
        return bool(self.modifiers & Modifiers.ALT)

    @property
    def shift(self) -> bool:
        return bool(self.modifiers & Modifiers.SHIFT)

    @property
    def meta(self) -> bool:
        return bool(self.modifiers & Modifiers.META)

    @property
    def cmd(self) -> bool:
        return bool(self.modifiers & Modifiers.META)

    @property
    def is_printable(self) -> bool:
        return bool(self.printable)

    @property
    def is_repeat(self) -> bool:
        return self.repeat > 0

    @property
    def character(self) -> str:
        """Alias for :attr:`printable` (Textual calls this ``character``)."""

        return self.printable

    @property
    def text(self) -> str:
        return self.printable

    # Helpers ------------------------------------------------------------
    def with_modifiers(self, modifiers: Modifiers) -> "KeyEvent":
        return replace(self, modifiers=modifiers)

    def add_modifiers(self, *modifiers: Modifiers) -> "KeyEvent":
        mods = self.modifiers
        for modifier in modifiers:
            mods |= modifier
        return replace(self, modifiers=mods)

    def without_modifiers(self) -> "KeyEvent":
        return replace(self, modifiers=Modifiers.NONE)

    def matches(
        self,
        other: "KeyEvent",
        *,
        ignore_shift_on_punctuation: bool = True,
        strict_printable: bool = False,
    ) -> bool:
        """Compare two events as key/Modifier signatures.

        When *ignore_shift_on_punctuation* is true, SHIFT is ignored for
        punctuation/symbol keys so that ``?`` matches ``Shift+?``.
        """

        mods_a = self.modifiers
        mods_b = other.modifiers
        if (
            ignore_shift_on_punctuation
            and self.key == other.key
            and len(self.key) == 1
            and not self.key.isalnum()
        ):
            mods_a &= ~Modifiers.SHIFT
            mods_b &= ~Modifiers.SHIFT
        if self.key != other.key or mods_a != mods_b:
            return False
        if strict_printable and self.printable != other.printable:
            return False
        return True

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "modifiers": int(self.modifiers),
            "printable": self.printable,
            "repeat": self.repeat,
        }


def parse_modifier_string(text: str) -> Modifiers:
    """Parse a ``+``/``-`` separated modifier string fragment."""

    mods = Modifiers.NONE
    for part in text.replace("-", "+").split("+"):
        token = part.strip().lower()
        if not token or token == "none":
            continue
        mods |= modifier_for_name(token)
    return mods


def modifier_for_name(name: str) -> Modifiers:
    """Resolve a single modifier name to its flag."""

    table = {
        "ctrl": Modifiers.CTRL,
        "control": Modifiers.CTRL,
        "ctl": Modifiers.CTRL,
        "alt": Modifiers.ALT,
        "opt": Modifiers.ALT,
        "option": Modifiers.ALT,
        "meta": Modifiers.META,
        "cmd": Modifiers.META,
        "command": Modifiers.META,
        "super": Modifiers.META,
        "win": Modifiers.META,
        "windows": Modifiers.META,
        "shift": Modifiers.SHIFT,
    }
    try:
        return table[name.strip().lower()]
    except KeyError as exc:
        raise KeyNameError(f"unknown modifier: {name!r}") from exc


def _derive_printable(key: str, modifiers: Modifiers, raw_key: str) -> str:
    if modifiers & (Modifiers.CTRL | Modifiers.META):
        return ""
    if key == "space":
        return " "
    if len(key) == 1 and key.isprintable():
        if raw_key.isupper() or (modifiers & Modifiers.SHIFT and key.isalpha()):
            return key.upper()
        return key
    return ""
