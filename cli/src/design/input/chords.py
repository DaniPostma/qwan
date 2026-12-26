"""Key chords: parsing, serialisation and sequence/prefix matching.

A *chord* is one or more key steps.  Examples::

    Ctrl-K          -> single step (Ctrl + k)
    Cmd+K           -> single step (Meta/Command + k)
    Alt+1           -> single step (Alt + 1)
    g g             -> two-step Vim-style sequence (g, then g)
    Ctrl+X Ctrl+S   -> two-step sequence

Both ``Modifier-Key`` and ``Modifier+Key`` spellings are accepted; parsing is
case-insensitive for modifier and named-key names.  A bare upper-case letter
adds SHIFT (``G`` == ``Shift-G`` == ``g`` with SHIFT), while an upper-case
letter after Ctrl/Alt/Cmd is treated as ordinary spelling (``Ctrl-G`` means
Ctrl+g).
"""

from __future__ import annotations

from typing import Iterable, Iterator, Sequence

from .keys import (
    KeyEvent,
    KeyNameError,
    Modifiers,
    is_printable_key,
    modifier_for_name,
    normalize_key_name,
)

__all__ = [
    "Chord",
    "ChordParseError",
    "parse_chord",
    "try_parse_chord",
    "parse_chord_list",
    "serialize_chord",
    "chord_from_event",
    "chord_from_events",
    "event_from_chord",
    "is_prefix_chord",
    "MODIFIER_ORDER",
    "MODIFIER_DISPLAY",
]


class ChordParseError(ValueError):
    """Raised when chord text is malformed."""


#: Canonical modifier order used when serialising chords.
MODIFIER_ORDER: tuple[Modifiers, ...] = (
    Modifiers.CTRL,
    Modifiers.ALT,
    Modifiers.SHIFT,
    Modifiers.META,
)

MODIFIER_DISPLAY: tuple[tuple[Modifiers, str], ...] = (
    (Modifiers.CTRL, "Ctrl"),
    (Modifiers.ALT, "Alt"),
    (Modifiers.SHIFT, "Shift"),
    (Modifiers.META, "Cmd"),
)

_MODIFIER_TOKENS: dict[str, Modifiers] = {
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

_NAMED_DISPLAY: dict[str, str] = {
    "enter": "Enter",
    "esc": "Esc",
    "tab": "Tab",
    "backtab": "Shift-Tab",
    "space": "Space",
    "backspace": "Backspace",
    "delete": "Delete",
    "insert": "Insert",
    "home": "Home",
    "end": "End",
    "pageup": "PageUp",
    "pagedown": "PageDown",
    "up": "Up",
    "down": "Down",
    "left": "Left",
    "right": "Right",
    "menu": "Menu",
    "capslock": "CapsLock",
    "numlock": "NumLock",
    "printscreen": "PrintScreen",
    "pause": "Pause",
    "scrolllock": "ScrollLock",
}


class Chord:
    """Immutable key chord (one or more :class:`KeyEvent` steps)."""

    __slots__ = ("_steps", "_signature")

    def __init__(self, steps: Iterable[KeyEvent] | "Chord" | str) -> None:
        if isinstance(steps, str):
            parsed = parse_chord(steps)
            self._steps = parsed._steps
            self._signature = parsed._signature
            return
        if isinstance(steps, Chord):
            self._steps = steps._steps
            self._signature = steps._signature
            return
        normalised: list[KeyEvent] = []
        for step in steps:
            if not isinstance(step, KeyEvent):
                raise TypeError("Chord steps must be KeyEvent instances")
            mods = step.modifiers
            # SHIFT on punctuation/symbol characters is layout noise; fold it.
            if (
                len(step.key) == 1
                and not step.key.isalnum()
                and mods & Modifiers.SHIFT
            ):
                mods &= ~Modifiers.SHIFT
            if mods != step.modifiers:
                step = KeyEvent(
                    step.key,
                    mods,
                    step.printable,
                    step.repeat,
                )
            normalised.append(step)
        if not normalised:
            raise ChordParseError("a chord must contain at least one key step")
        self._steps = tuple(normalised)
        self._signature = tuple(step.signature for step in self._steps)

    @classmethod
    def parse(cls, text: str) -> "Chord":
        return parse_chord(text)

    @property
    def steps(self) -> tuple[KeyEvent, ...]:
        return self._steps

    @property
    def signature(self) -> tuple[tuple[str, int], ...]:
        return self._signature

    @property
    def is_sequence(self) -> bool:
        return len(self._steps) > 1

    @property
    def first(self) -> KeyEvent:
        return self._steps[0]

    @property
    def last(self) -> KeyEvent:
        return self._steps[-1]

    def serialize(self) -> str:
        return serialize_chord(self)

    def matches_event(self, event: KeyEvent) -> bool:
        """True when this is a single-step chord matching *event*."""

        return len(self._steps) == 1 and self._steps[0].matches(event)

    def matches(self, other: "Chord") -> bool:
        if len(self._steps) != len(other._steps):
            return False
        return all(a.matches(b) for a, b in zip(self._steps, other._steps))

    def starts_with(self, prefix: "Chord") -> bool:
        if len(prefix._steps) > len(self._steps):
            return False
        return all(a.matches(b) for a, b in zip(prefix._steps, self._steps))

    def __len__(self) -> int:
        return len(self._steps)

    def __iter__(self) -> Iterator[KeyEvent]:
        return iter(self._steps)

    def __getitem__(self, index: int) -> KeyEvent:
        return self._steps[index]

    def __eq__(self, other: object) -> bool:
        if isinstance(other, str):
            try:
                other = parse_chord(other)
            except ChordParseError:
                return False
        if not isinstance(other, Chord):
            return NotImplemented
        return self._signature == other._signature

    def __hash__(self) -> int:
        return hash(self._signature)

    def __str__(self) -> str:
        return self.serialize()

    def __repr__(self) -> str:
        return f"Chord({self.serialize()!r})"


def _split_steps(text: str) -> list[str]:
    """Split chord text into tokens, preserving quoted literal spaces."""

    if not isinstance(text, str):
        raise ChordParseError(f"chord must be a string, got {type(text).__name__}")
    tokens: list[str] = []
    current: list[str] = []
    quote: str | None = None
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
        raise ChordParseError("unterminated quote in chord")
    if current:
        tokens.append("".join(current))
    if not tokens:
        raise ChordParseError("empty chord")
    return tokens


def _parse_step_token(token: str) -> KeyEvent:
    mods = Modifiers.NONE
    rest = token
    saw_modifier = False
    # Consume leading modifier segments separated by '+' or '-'.  The final
    # remaining fragment is the key, which may itself be '-' or '+'.
    while True:
        sep_index = -1
        for i, ch in enumerate(rest):
            if ch in "+-":
                sep_index = i
                break
        if sep_index <= 0:
            break
        prefix = rest[:sep_index].strip().lower()
        if prefix not in _MODIFIER_TOKENS:
            break
        mods |= _MODIFIER_TOKENS[prefix]
        saw_modifier = True
        rest = rest[sep_index + 1 :]
        if rest == "":
            raise ChordParseError(f"chord step {token!r} is missing a key")
        # A trailing separator token is itself the key when it is '+' or '-';
        # loop will see sep_index <= 0 and break.
        if rest in ("+", "-"):
            break
    if rest == "":
        raise ChordParseError(f"chord step {token!r} is missing a key")
    if not saw_modifier and rest == token and len(rest) > 1:
        lowered = rest.lower()
        if lowered in _MODIFIER_TOKENS and lowered not in ("cmd",):
            raise ChordParseError(f"modifier {token!r} has no key")
    try:
        if len(rest) == 1:
            ch = rest
            if ch.isalpha():
                key = ch.lower()
                if ch.isupper() and not (mods & (Modifiers.CTRL | Modifiers.ALT | Modifiers.META)):
                    mods |= Modifiers.SHIFT
                return KeyEvent(key, mods)
            if ch == " ":
                return KeyEvent("space", mods)
            return KeyEvent(ch, mods)
        key = normalize_key_name(rest)
        if key == "backtab":
            mods |= Modifiers.SHIFT
            key = "tab"
        return KeyEvent(key, mods)
    except (KeyNameError, ValueError, TypeError) as exc:
        raise ChordParseError(f"invalid chord step {token!r}: {exc}") from exc


def parse_chord(text: str) -> Chord:
    """Parse a chord string into a :class:`Chord`.

    Whitespace separates sequence steps; ``+`` or ``-`` separates modifiers
    from the key within a step.
    """

    tokens = _split_steps(text)
    steps = [_parse_step_token(token) for token in tokens]
    return Chord(steps)


def try_parse_chord(text: str) -> Chord | None:
    """Return a parsed chord or ``None`` if *text* is invalid."""

    try:
        return parse_chord(text)
    except (ChordParseError, KeyNameError, ValueError, TypeError):
        return None


def parse_chord_list(value: str | Sequence[str]) -> list[Chord]:
    """Parse a comma/newline separated list of chords (or a sequence of them)."""

    if isinstance(value, str):
        parts = [
            part.strip()
            for part in value.replace("\n", ",").split(",")
            if part.strip()
        ]
    else:
        parts = [str(part) for part in value]
    return [parse_chord(part) for part in parts]


def _display_key(step: KeyEvent) -> str:
    key = step.key
    if key in _NAMED_DISPLAY:
        return _NAMED_DISPLAY[key]
    if len(key) > 1 and key.startswith("f") and key[1:].isdigit():
        return key.upper()
    if len(key) == 1 and key.isalpha():
        if step.shift or (step.modifiers & (Modifiers.CTRL | Modifiers.ALT | Modifiers.META)):
            return key.upper()
        return key.lower()
    return key


def serialize_chord(chord: Chord | KeyEvent | str) -> str:
    """Serialise a chord in canonical hint notation.

    Examples: ``Ctrl-K``, ``Cmd-K``, ``Alt-1``, ``g g``, ``Ctrl-X Ctrl-S``.
    """

    if isinstance(chord, str):
        chord = parse_chord(chord)
    if isinstance(chord, KeyEvent):
        chord = Chord([chord])
    parts: list[str] = []
    for step in chord.steps:
        mods = []
        has_other_modifier = bool(
            step.modifiers & (Modifiers.CTRL | Modifiers.ALT | Modifiers.META)
        )
        for flag, label in MODIFIER_DISPLAY:
            if (
                flag == Modifiers.SHIFT
                and len(step.key) == 1
                and step.key.isalpha()
                and not has_other_modifier
            ):
                # Bare Shift+letter serialises as upper-case (``G`` is
                # Shift+g), matching Vim notation.  With another
                # modifier the explicit Shift prefix is retained for clarity
                # and lossless round-tripping.
                continue
            if step.modifiers & flag:
                mods.append(label)
        display = _display_key(step)
        if mods:
            parts.append("-".join(mods + [display]))
        else:
            parts.append(display)
    return " ".join(parts)


def chord_from_event(event: KeyEvent) -> Chord:
    return Chord([event])


def chord_from_events(events: Iterable[KeyEvent]) -> Chord:
    return Chord(list(events))


def event_from_chord(chord: Chord) -> KeyEvent | None:
    """Return the sole key event of a single-step chord, else ``None``."""

    if len(chord.steps) != 1:
        return None
    return chord.steps[0]


def is_prefix_chord(prefix: Chord, full: Chord) -> bool:
    """True when every step of *prefix* matches the start of *full*."""

    return full.starts_with(prefix)
