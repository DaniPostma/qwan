"""Textual adapters for key events, bindings and mouse events.

Textual is imported lazily inside methods that need its classes so the design
input package remains importable in non-TUI/Rich fallback environments.
"""

from __future__ import annotations

from typing import Any, Callable, Iterable, Mapping, Sequence

from .chords import Chord, parse_chord
from .hints import format_hint_bar
from .keymap import (
    Binding,
    KeyContext,
    KeySequenceResolver,
    KeymapRegistry,
    Mode,
    Resolution,
    ResolutionStatus,
)
from .keys import KeyEvent, KeyNameError, Modifiers, normalize_key_name
from .mouse import MouseAction, MouseButton, MouseEvent

__all__ = [
    "textual_key_to_design",
    "design_key_to_textual",
    "key_event_from_textual",
    "key_event_to_textual",
    "chord_to_textual_keys",
    "binding_to_textual_kwargs",
    "binding_to_textual_binding",
    "TextualKeybindingAdapter",
    "mouse_event_from_textual",
    "mouse_action_from_textual",
    "dispatch_design_action",
]

_DESIGN_TO_TEXTUAL_SYMBOL: dict[str, str] = {
    "?": "question_mark",
    "!": "exclamation_mark",
    "/": "slash",
    "\\": "backslash",
    ".": "full_stop",
    ",": "comma",
    ":": "colon",
    ";": "semicolon",
    "+": "plus",
    "-": "minus",
    "=": "equals_sign",
    "_": "underscore",
    "*": "asterisk",
    "&": "ampersand",
    "%": "percent_sign",
    "$": "dollar_sign",
    "#": "number_sign",
    "@": "at",
    "^": "caret",
    "~": "tilde",
    "`": "grave_accent",
    "'": "apostrophe",
    '"': "quotation_mark",
    "(": "left_parenthesis",
    ")": "right_parenthesis",
    "[": "left_bracket",
    "]": "right_bracket",
    "{": "left_brace",
    "}": "right_brace",
    "<": "less_than",
    ">": "greater_than",
    "|": "vertical_bar",
}

_DESIGN_TO_TEXTUAL_NAMED: dict[str, str] = {
    "esc": "escape",
    "enter": "enter",
    "tab": "tab",
    "space": "space",
    "backspace": "backspace",
    "delete": "delete",
    "insert": "insert",
    "home": "home",
    "end": "end",
    "pageup": "pageup",
    "pagedown": "pagedown",
    "up": "up",
    "down": "down",
    "left": "left",
    "right": "right",
}

_TEXTUAL_MODIFIERS: dict[str, Modifiers] = {
    "ctrl": Modifiers.CTRL,
    "control": Modifiers.CTRL,
    "ctl": Modifiers.CTRL,
    "shift": Modifiers.SHIFT,
    "alt": Modifiers.ALT,
    "opt": Modifiers.ALT,
    "option": Modifiers.ALT,
    "meta": Modifiers.META,
    "cmd": Modifiers.META,
    "command": Modifiers.META,
    "super": Modifiers.META,
}


def _parse_textual_key_text(text: str) -> tuple[Modifiers, str]:
    """Split Textual's ``ctrl+shift+k`` style key string."""

    raw = str(text)
    mods = Modifiers.NONE
    # Textual represents plus/minus as named keys; handle literal '+' forms too.
    if raw == "+":
        return mods, "+"
    working = raw
    if working.endswith("++"):
        # e.g. "ctrl++" -> ctrl modifier + literal '+'
        working = working[:-1]
    parts = working.split("+")
    index = 0
    while index < len(parts) - 1:
        token = parts[index].strip().lower()
        if token in _TEXTUAL_MODIFIERS:
            mods |= _TEXTUAL_MODIFIERS[token]
            index += 1
        else:
            break
    key_part = "+".join(parts[index:]) if index < len(parts) else ""
    if not key_part and raw.endswith("++"):
        key_part = "+"
    return mods, key_part


def textual_key_to_design(key: str) -> KeyEvent:
    """Convert a Textual key string (``"ctrl+k"``) into a :class:`KeyEvent`."""

    mods, key_part = _parse_textual_key_text(key)
    if key_part == "":
        raise KeyNameError(f"Textual key {key!r} has no key component")
    if len(key_part) == 1 and key_part.isalpha():
        if key_part.isupper():
            mods |= Modifiers.SHIFT
        return KeyEvent(key_part.lower(), mods)
    if len(key_part) == 1:
        return KeyEvent(key_part, mods)
    try:
        canonical = normalize_key_name(key_part)
    except KeyNameError:
        # Unknown named key: keep lower-case so custom bindings can still match.
        canonical = key_part.strip().lower()
    if canonical == "backtab":
        mods |= Modifiers.SHIFT
        canonical = "tab"
    return KeyEvent(canonical, mods)


def design_key_to_textual(event: KeyEvent | Chord) -> str:
    """Convert a key step to Textual's binding-key notation."""

    if isinstance(event, Chord):
        if len(event.steps) != 1:
            raise ValueError("Textual bindings support single key steps only")
        step = event.steps[0]
    else:
        step = event
    parts: list[str] = []
    if step.modifiers & Modifiers.CTRL:
        parts.append("ctrl")
    if step.modifiers & Modifiers.ALT:
        parts.append("alt")
    if step.modifiers & Modifiers.SHIFT:
        parts.append("shift")
    if step.modifiers & Modifiers.META:
        parts.append("meta")
    key = step.key
    if key in _DESIGN_TO_TEXTUAL_NAMED:
        rendered = _DESIGN_TO_TEXTUAL_NAMED[key]
    elif key in _DESIGN_TO_TEXTUAL_SYMBOL:
        rendered = _DESIGN_TO_TEXTUAL_SYMBOL[key]
    elif len(key) > 1 and key.startswith("f") and key[1:].isdigit():
        rendered = key
    else:
        rendered = key
    parts.append(rendered)
    return "+".join(parts)


def key_event_from_textual(
    event_or_key: Any,
    character: str | None = None,
    repeat: int = 0,
) -> KeyEvent:
    """Create a :class:`KeyEvent` from a Textual Key event or key string."""

    if isinstance(event_or_key, KeyEvent):
        return event_or_key
    if isinstance(event_or_key, str):
        key_text = event_or_key
        char = character
        repeat_value = repeat
    else:
        key_text = str(getattr(event_or_key, "key", ""))
        if character is not None:
            char = character
        else:
            char = getattr(event_or_key, "character", None)
        if repeat == 0:
            raw_repeat = getattr(event_or_key, "repeat", 0)
            if isinstance(raw_repeat, bool):
                repeat_value = int(raw_repeat)
            elif isinstance(raw_repeat, int):
                repeat_value = raw_repeat
            else:
                repeat_value = 0
        else:
            repeat_value = repeat
    if not key_text:
        raise KeyNameError("Textual event has an empty key")
    mods, key_part = _parse_textual_key_text(key_text)
    if key_part == "":
        raise KeyNameError(f"Textual key {key_text!r} has no key component")
    if len(key_part) == 1 and key_part.isalpha():
        if key_part.isupper():
            mods |= Modifiers.SHIFT
        canonical = key_part.lower()
    elif len(key_part) == 1:
        canonical = key_part
    else:
        try:
            canonical = normalize_key_name(key_part)
        except KeyNameError:
            canonical = key_part.strip().lower()
        if canonical == "backtab":
            mods |= Modifiers.SHIFT
            canonical = "tab"
    # Filter control characters from printable text (e.g. ctrl+k -> "\x0b").
    printable = ""
    if char is not None and char != "":
        if len(char) == 1 and char.isprintable():
            printable = char
        elif char == " ":
            printable = " "
    if printable and mods & (Modifiers.CTRL | Modifiers.META):
        printable = ""
    if printable and len(canonical) == 1 and canonical.isalpha() and printable.isupper():
        mods |= Modifiers.SHIFT
    return KeyEvent(canonical, mods, printable, int(repeat_value))


def key_event_to_textual(event: KeyEvent) -> str:
    return design_key_to_textual(event)


def chord_to_textual_keys(chord: Chord | str) -> tuple[str, ...]:
    """Return one textual key string per chord step (for sequence handlers)."""

    parsed = parse_chord(chord) if isinstance(chord, str) else chord
    return tuple(design_key_to_textual(step) for step in parsed.steps)


def binding_to_textual_kwargs(binding: Binding) -> dict[str, Any]:
    """Return kwargs suitable for ``textual.binding.Binding``.

    Multi-step sequences are not natively supported by Textual's Binding;
    call :func:`chord_to_textual_keys` and build a sequence controller for those.
    """

    if len(binding.chord.steps) != 1:
        raise ValueError(
            f"binding {binding.action!r} ({binding.key}) is a multi-key sequence; "
            "Textual Binding requires a single key step"
        )
    return {
        "key": design_key_to_textual(binding.chord.steps[0]),
        "action": binding.action,
        "description": binding.description,
        "show": not binding.hidden,
    }


def binding_to_textual_binding(binding: Binding) -> Any:
    """Create a real ``textual.binding.Binding`` (lazy Textual import)."""

    from textual.binding import Binding as TextualBinding  # type: ignore[import-not-found]

    kwargs = binding_to_textual_kwargs(binding)
    return TextualBinding(**kwargs)


def dispatch_design_action(target: Any, action: str) -> bool:
    """Invoke *action* on *target*.

    Resolution order: ``target.run_design_action(action)``, then a method named
    after the action with dots/hyphens replaced by underscores (for example
    ``nav.down`` -> ``nav_down``), then ``target.action_<name>``.
    """

    runner = getattr(target, "run_design_action", None)
    if callable(runner):
        result = runner(action)
        return True if result is None else bool(result)
    method_name = action.replace(".", "_").replace("-", "_")
    for candidate in (method_name, f"action_{method_name}"):
        method = getattr(target, candidate, None)
        if callable(method):
            result = method()
            return True if result is None else bool(result)
    return False


class TextualKeybindingAdapter:
    """Bridge between :class:`KeymapRegistry` and Textual bindings/events."""

    def __init__(
        self,
        registry: KeymapRegistry,
        context: KeyContext | None = None,
        *,
        timeout: float = 1.5,
        include_sequences: bool = False,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.registry = registry
        self.context = context or KeyContext.default()
        self.include_sequences = include_sequences
        self._resolver = KeySequenceResolver(
            registry,
            self.context,
            timeout=timeout,
            clock=clock,
        )

    # Context/mode -------------------------------------------------------
    def set_context(self, context: KeyContext) -> None:
        self.context = context
        self._resolver.set_context(context)

    def set_mode(self, mode: Mode | str, scopes: Sequence[str] | None = None) -> KeyContext:
        new_context = KeyContext(
            scopes=tuple(scopes) if scopes is not None else self.context.scopes,
            mode=Mode.coerce(mode),
        )
        self.set_context(new_context)
        return new_context

    def add_scope(self, scope: str) -> KeyContext:
        new_context = self.context.with_scope(scope)
        self.set_context(new_context)
        return new_context

    def remove_scope(self, scope: str) -> KeyContext:
        new_context = KeyContext(
            scopes=tuple(s for s in self.context.scopes if s != scope),
            mode=self.context.mode,
        )
        self.set_context(new_context)
        return new_context

    # Bindings -----------------------------------------------------------
    def active_bindings(self, context: KeyContext | None = None) -> tuple[Binding, ...]:
        ctx = context or self.context
        return self.registry.active_bindings(ctx)

    def binding_kwargs(
        self,
        *,
        context: KeyContext | None = None,
        include_sequences: bool | None = None,
        include_hidden: bool = True,
    ) -> list[dict[str, Any]]:
        """Single-step active bindings as Textual Binding kwargs dicts."""

        ctx = context or self.context
        allow_sequences = self.include_sequences if include_sequences is None else include_sequences
        result: list[dict[str, Any]] = []
        seen_keys: dict[str, str] = {}
        for binding in self.registry.active_bindings(ctx):
            if binding.hidden and not include_hidden:
                continue
            if len(binding.chord.steps) > 1:
                if not allow_sequences:
                    continue
                # Textual has no native sequence binding; sequence bindings are
                # handled through resolve()/resolver instead.
                continue
            kwargs = binding_to_textual_kwargs(binding)
            key = kwargs["key"]
            if key in seen_keys:
                continue
            seen_keys[key] = binding.action
            result.append(kwargs)
        return result

    def textual_bindings(
        self,
        *,
        context: KeyContext | None = None,
        include_sequences: bool | None = None,
        include_hidden: bool = True,
    ) -> tuple[Any, ...]:
        """Return real Textual ``Binding`` objects for single-step chords."""

        from textual.binding import Binding as TextualBinding  # type: ignore[import-not-found]

        kwargs_list = self.binding_kwargs(
            context=context,
            include_sequences=include_sequences,
            include_hidden=include_hidden,
        )
        return tuple(TextualBinding(**kwargs) for kwargs in kwargs_list)

    def binding_map(self, *, context: KeyContext | None = None) -> dict[str, str]:
        """Mapping of Textual key notation -> design action id."""

        return {
            item["key"]: item["action"]
            for item in self.binding_kwargs(context=context, include_hidden=True)
        }

    def sequence_bindings(self, *, context: KeyContext | None = None) -> tuple[Binding, ...]:
        ctx = context or self.context
        return tuple(
            binding
            for binding in self.registry.active_bindings(ctx)
            if len(binding.chord.steps) > 1
        )

    # Events -------------------------------------------------------------
    @staticmethod
    def to_key_event(event_or_key: Any, character: str | None = None, repeat: int = 0) -> KeyEvent:
        return key_event_from_textual(event_or_key, character, repeat)

    @staticmethod
    def from_key_event(event: KeyEvent) -> str:
        return key_event_to_textual(event)

    def resolve(
        self,
        event_or_key: Any,
        *,
        character: str | None = None,
        repeat: int = 0,
        context: KeyContext | None = None,
        now: float | None = None,
    ) -> Resolution:
        """Resolve a Textual key event or key string, maintaining sequences."""

        event = key_event_from_textual(event_or_key, character, repeat)
        return self._resolver.feed(event, context=context, now=now)

    def flush(self, *, now: float | None = None, force: bool = False) -> Resolution | None:
        return self._resolver.flush(now=now, force=force)

    @property
    def pending(self) -> tuple[KeyEvent, ...]:
        return self._resolver.pending

    def reset_sequence(self) -> None:
        self._resolver.reset()

    def dispatch(
        self,
        event_or_key: Any,
        target: Any | None = None,
        *,
        character: str | None = None,
        repeat: int = 0,
        context: KeyContext | None = None,
        now: float | None = None,
        on_prefix: Callable[[Resolution], None] | None = None,
    ) -> Resolution:
        """Resolve and optionally invoke the matched action on *target*."""

        resolution = self.resolve(
            event_or_key,
            character=character,
            repeat=repeat,
            context=context,
            now=now,
        )
        if resolution.status is ResolutionStatus.PREFIX and on_prefix is not None:
            on_prefix(resolution)
        if resolution.is_match and resolution.binding is not None and target is not None:
            binding = resolution.binding
            if binding.allow_repeat or repeat == 0:
                dispatch_design_action(target, binding.action)
        return resolution

    # Hints --------------------------------------------------------------
    def hint_bar(self, *, width: int | None = None, context: KeyContext | None = None, **kwargs: Any) -> str:
        return format_hint_bar(
            self.registry,
            context or self.context,
            width=width,
            **kwargs,
        )


# -- Mouse adapter ---------------------------------------------------------


def mouse_action_from_textual(event: Any) -> MouseAction:
    """Infer a semantic mouse action from a Textual mouse event instance."""

    cls_name = type(event).__name__.lower()
    if "scrollup" in cls_name or "scroll_up" in cls_name:
        return MouseAction.SCROLL_UP
    if "scrolldown" in cls_name or "scroll_down" in cls_name:
        return MouseAction.SCROLL_DOWN
    if "mousedown" in cls_name:
        return MouseAction.PRESS
    if "mouseup" in cls_name:
        return MouseAction.RELEASE
    if "mousemove" in cls_name:
        return MouseAction.MOVE
    if "mousedrag" in cls_name:
        return MouseAction.DRAG
    if "mouse" in cls_name and "click" in cls_name:
        chain = int(getattr(event, "chain", getattr(event, "click_count", 1)) or 1)
        button = getattr(event, "button", 1)
        if button in (3, "right", MouseButton.RIGHT):
            return MouseAction.RIGHT_CLICK
        return MouseAction.DOUBLE_CLICK if chain >= 2 else MouseAction.CLICK
    action_attr = getattr(event, "action", None)
    if isinstance(action_attr, MouseAction):
        return action_attr
    return MouseAction.CLICK


def mouse_event_from_textual(
    event: Any,
    *,
    x: int | None = None,
    y: int | None = None,
    action: MouseAction | None = None,
) -> MouseEvent:
    """Translate a Textual mouse event to our :class:`MouseEvent`.

    Uses ``screen_x``/``screen_y`` when available (falling back to ``x``/``y``)
    and accepts explicit *x*/*y* overrides from callers that track offsets.
    """

    if isinstance(event, MouseEvent):
        return event
    resolved_action = action or mouse_action_from_textual(event)
    if x is None:
        x = getattr(event, "screen_x", None)
        if x is None:
            x = getattr(event, "x", 0)
    if y is None:
        y = getattr(event, "screen_y", None)
        if y is None:
            y = getattr(event, "y", 0)
    raw_button = getattr(event, "button", None)
    if isinstance(raw_button, MouseButton):
        button = raw_button
    elif isinstance(raw_button, str):
        lowered = raw_button.lower()
        button = MouseButton.coerce(lowered) if lowered in {b.value for b in MouseButton} else MouseButton.LEFT
    elif raw_button == 2:
        button = MouseButton.MIDDLE
    elif raw_button == 3:
        button = MouseButton.RIGHT
    elif raw_button in (1, None):
        button = MouseButton.LEFT
    else:
        try:
            button = MouseButton.coerce(str(raw_button))
        except ValueError:
            button = MouseButton.LEFT
    mods = Modifiers.NONE
    raw_mods = getattr(event, "modifiers", None)
    if isinstance(raw_mods, Modifiers):
        mods = raw_mods
    else:
        if getattr(event, "ctrl", False):
            mods |= Modifiers.CTRL
        if getattr(event, "alt", False):
            mods |= Modifiers.ALT
        if getattr(event, "shift", False):
            mods |= Modifiers.SHIFT
        if getattr(event, "meta", False):
            mods |= Modifiers.META
    delta_x = int(getattr(event, "delta_x", 0) or 0)
    delta_y = int(getattr(event, "delta_y", 0) or 0)
    if resolved_action is MouseAction.SCROLL_UP and delta_y == 0:
        delta_y = -1
    if resolved_action is MouseAction.SCROLL_DOWN and delta_y == 0:
        delta_y = 1
    click_count = int(
        getattr(event, "click_count", None)
        or getattr(event, "chain", None)
        or (2 if resolved_action is MouseAction.DOUBLE_CLICK else 1)
    )
    region_id = getattr(event, "region_id", None)
    return MouseEvent(
        action=resolved_action,
        x=max(0, int(x)),
        y=max(0, int(y)),
        button=button,
        modifiers=mods,
        delta_x=delta_x,
        delta_y=delta_y,
        click_count=max(1, click_count),
        region_id=region_id,
    )
