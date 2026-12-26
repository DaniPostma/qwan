"""Keymap registry, scopes/modes, sequence resolution and conflict detection."""

from __future__ import annotations

import time
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Any, Callable, Iterable, Mapping, Sequence

from .chords import Chord, ChordParseError, parse_chord
from .keys import KeyEvent

__all__ = [
    "Mode",
    "Scope",
    "KeyContext",
    "Binding",
    "ResolutionStatus",
    "Resolution",
    "ConflictKind",
    "Conflict",
    "KeymapError",
    "KeymapConflictError",
    "KeymapRegistry",
    "KeySequenceResolver",
    "scope_for_mode",
]


class KeymapError(Exception):
    """Base class for keymap errors."""


class KeymapConflictError(KeymapError):
    """Raised when keymap registration or validation finds conflicts."""

    def __init__(self, conflicts: Sequence["Conflict"], message: str | None = None) -> None:
        self.conflicts = tuple(conflicts)
        if message is None:
            details = "; ".join(c.message for c in self.conflicts)
            message = f"keymap conflict(s): {details}" if details else "keymap conflict"
        super().__init__(message)


class Mode(str, Enum):
    """Editing/input mode used to select mode-specific bindings."""

    DEFAULT = "default"
    VIM_NORMAL = "vim.normal"
    VIM_INSERT = "vim.insert"
    VIM_VISUAL = "vim.visual"
    VIM_COMMAND = "vim.command"

    def __str__(self) -> str:
        return self.value

    @property
    def is_vim(self) -> bool:
        return self is not Mode.DEFAULT

    @classmethod
    def coerce(cls, value: "Mode | str | None") -> "Mode":
        if value is None:
            return cls.DEFAULT
        if isinstance(value, cls):
            return value
        text = str(value).strip().lower().replace("_", ".")
        aliases = {
            "default": cls.DEFAULT,
            "normal": cls.VIM_NORMAL,
            "vim": cls.VIM_NORMAL,
            "vim.normal": cls.VIM_NORMAL,
            "vim-normal": cls.VIM_NORMAL,
            "insert": cls.VIM_INSERT,
            "vim.insert": cls.VIM_INSERT,
            "vim-insert": cls.VIM_INSERT,
            "visual": cls.VIM_VISUAL,
            "vim.visual": cls.VIM_VISUAL,
            "vim-visual": cls.VIM_VISUAL,
            "command": cls.VIM_COMMAND,
            "vim.command": cls.VIM_COMMAND,
            "vim-command": cls.VIM_COMMAND,
            "vim.command_line": cls.VIM_COMMAND,
            "vim.command.line": cls.VIM_COMMAND,
        }
        try:
            return aliases[text]
        except KeyError as exc:
            raise KeymapError(f"unknown keymap mode: {value!r}") from exc


class Scope:
    """Well-known scope names.

    Scopes are plain strings so applications can define their own; these
    constants cover the shell, studio views and vim/default modes.
    """

    GLOBAL = "global"
    DEFAULT = "default"
    VIM_NORMAL = "vim.normal"
    VIM_INSERT = "vim.insert"
    VIM_VISUAL = "vim.visual"
    VIM_COMMAND = "vim.command"
    DIALOG = "dialog"
    PALETTE = "palette"
    SEARCH = "search"
    INPUT = "input"
    HELP = "help"
    LIST = "list"
    TREE = "tree"
    GRAPH = "graph"
    TABLE = "table"
    TRAIN = "train"
    CHAT = "chat"
    INSPECT = "inspect"
    SETTINGS = "settings"


def scope_for_mode(mode: Mode | str) -> str:
    """Return the conventional scope name for *mode*."""

    return Mode.coerce(mode).value


@dataclass(frozen=True)
class KeyContext:
    """Active input context: scope stack (most specific first) + mode."""

    scopes: tuple[str, ...] = ()
    mode: Mode = Mode.DEFAULT

    def __post_init__(self) -> None:
        object.__setattr__(self, "mode", Mode.coerce(self.mode))
        if isinstance(self.scopes, str):
            scopes: tuple[str, ...] = (self.scopes,)
        else:
            scopes = tuple(str(s).strip().lower() for s in self.scopes if str(s).strip())
        object.__setattr__(self, "scopes", scopes)

    @classmethod
    def of(
        cls,
        *scopes: str,
        mode: Mode | str = Mode.DEFAULT,
        mode_override: Mode | str | None = None,
    ) -> "KeyContext":
        active_mode = Mode.coerce(mode_override if mode_override is not None else mode)
        return cls(scopes=tuple(scopes), mode=active_mode)

    @classmethod
    def default(cls) -> "KeyContext":
        return cls(scopes=(), mode=Mode.DEFAULT)

    @classmethod
    def vim(cls, mode: Mode | str = Mode.VIM_NORMAL, *scopes: str) -> "KeyContext":
        return cls(scopes=tuple(scopes), mode=Mode.coerce(mode))

    def with_scope(self, scope: str) -> "KeyContext":
        return KeyContext(scopes=(scope,) + tuple(s for s in self.scopes if s != scope), mode=self.mode)

    def with_mode(self, mode: Mode | str) -> "KeyContext":
        return KeyContext(scopes=self.scopes, mode=Mode.coerce(mode))

    def active_scopes(self) -> tuple[str, ...]:
        """Scopes in lookup order: caller scopes, mode scope, then global."""

        ordered: list[str] = []
        for scope in (*self.scopes, self.mode.value, Scope.GLOBAL):
            if scope and scope not in ordered:
                ordered.append(scope)
        return tuple(ordered)


@dataclass(frozen=True)
class Binding:
    """A single keymap binding."""

    action: str
    chord: Chord
    scope: str = Scope.GLOBAL
    description: str = ""
    mode: Mode | None = None
    hidden: bool = False
    priority: int = 0
    allow_repeat: bool = True
    group: str = ""

    def __post_init__(self) -> None:
        if isinstance(self.chord, str):
            object.__setattr__(self, "chord", parse_chord(self.chord))
        elif isinstance(self.chord, KeyEvent):
            object.__setattr__(self, "chord", Chord([self.chord]))
        elif not isinstance(self.chord, Chord):
            raise TypeError("Binding.chord must be a Chord, KeyEvent or chord string")
        action = self.action.strip() if isinstance(self.action, str) else ""
        if not action:
            raise KeymapError("Binding.action must be a non-empty string")
        object.__setattr__(self, "action", action)
        scope = str(self.scope).strip().lower() if self.scope else Scope.GLOBAL
        object.__setattr__(self, "scope", scope)
        if self.mode is not None:
            object.__setattr__(self, "mode", Mode.coerce(self.mode))
        if not isinstance(self.description, str):
            object.__setattr__(self, "description", str(self.description))
        if not isinstance(self.group, str):
            object.__setattr__(self, "group", str(self.group))
        object.__setattr__(self, "priority", int(self.priority))

    @property
    def key(self) -> str:
        """Serialised chord text (convenience for hint/config code)."""

        return self.chord.serialize()

    def to_dict(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "chord": self.chord.serialize(),
            "scope": self.scope,
            "description": self.description,
            "mode": self.mode.value if self.mode is not None else None,
            "hidden": self.hidden,
            "priority": self.priority,
            "allow_repeat": self.allow_repeat,
            "group": self.group,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Binding":
        chord = data.get("chord", data.get("key", data.get("keys")))
        if chord is None:
            raise KeymapError("binding requires 'chord', 'key' or 'keys'")
        return cls(
            action=str(data["action"]),
            chord=chord,
            scope=str(data.get("scope", Scope.GLOBAL)),
            description=str(data.get("description", "")),
            mode=data.get("mode"),
            hidden=bool(data.get("hidden", False)),
            priority=int(data.get("priority", 0)),
            allow_repeat=bool(data.get("allow_repeat", True)),
            group=str(data.get("group", "")),
        )


class ResolutionStatus(str, Enum):
    MATCH = "match"
    PREFIX = "prefix"
    NO_MATCH = "no_match"


@dataclass(frozen=True)
class Resolution:
    """Result of resolving key events against a keymap."""

    status: ResolutionStatus
    binding: Binding | None = None
    pending: Chord | None = None
    candidates: tuple[Binding, ...] = ()
    consumed: bool = False

    @property
    def action(self) -> str | None:
        return self.binding.action if self.binding is not None else None

    @property
    def is_match(self) -> bool:
        return self.status is ResolutionStatus.MATCH and self.binding is not None

    @property
    def is_prefix(self) -> bool:
        return self.status is ResolutionStatus.PREFIX


class ConflictKind(str, Enum):
    DUPLICATE = "duplicate"
    PREFIX = "prefix"
    SHADOWED = "shadowed"


@dataclass(frozen=True)
class Conflict:
    kind: ConflictKind
    severity: str  # "error" or "warning"
    scope: str
    message: str
    chord: str
    existing: Binding | None = None
    incoming: Binding | None = None


class KeymapRegistry:
    """Registry of key bindings with scope/mode precedence and sequence lookup."""

    def __init__(self, bindings: Iterable[Binding] = ()) -> None:
        self._bindings: list[Binding] = []
        for binding in bindings:
            self.register(binding, check_conflict=False)

    # Registration -------------------------------------------------------
    def register(
        self,
        binding: Binding,
        *,
        replace: bool = False,
        check_conflict: bool = True,
    ) -> Binding:
        if not isinstance(binding, Binding):
            raise TypeError("register expects a Binding")
        duplicates = [
            existing
            for existing in self._bindings
            if existing.scope == binding.scope
            and existing.mode == binding.mode
            and existing.chord == binding.chord
        ]
        if duplicates:
            if not replace:
                existing = duplicates[0]
                conflict = Conflict(
                    kind=ConflictKind.DUPLICATE,
                    severity="error",
                    scope=binding.scope,
                    chord=binding.chord.serialize(),
                    message=(
                        f"{binding.chord.serialize()} in scope {binding.scope!r} is already bound to "
                        f"{existing.action!r} (cannot bind {binding.action!r})"
                    ),
                    existing=existing,
                    incoming=binding,
                )
                if check_conflict:
                    raise KeymapConflictError([conflict])
            else:
                for existing in duplicates:
                    self._bindings.remove(existing)
        self._bindings.append(binding)
        return binding

    def bind(
        self,
        action: str,
        chord: Chord | KeyEvent | str,
        *,
        scope: str = Scope.GLOBAL,
        description: str = "",
        mode: Mode | str | None = None,
        hidden: bool = False,
        priority: int = 0,
        allow_repeat: bool = True,
        group: str = "",
        replace: bool = False,
    ) -> Binding:
        binding = Binding(
            action=action,
            chord=chord if isinstance(chord, (Chord, KeyEvent)) else parse_chord(chord),
            scope=scope,
            description=description,
            mode=mode,
            hidden=hidden,
            priority=priority,
            allow_repeat=allow_repeat,
            group=group,
        )
        return self.register(binding, replace=replace)

    def unbind(
        self,
        chord: Chord | str,
        *,
        scope: str | None = None,
        mode: Mode | str | None = None,
    ) -> list[Binding]:
        target = parse_chord(chord) if isinstance(chord, str) else chord
        removed: list[Binding] = []
        for existing in list(self._bindings):
            if existing.chord != target:
                continue
            if scope is not None and existing.scope != str(scope).lower():
                continue
            if mode is not None and existing.mode != Mode.coerce(mode):
                continue
            self._bindings.remove(existing)
            removed.append(existing)
        return removed

    def remove_action(self, action: str, *, scope: str | None = None) -> int:
        count = 0
        for existing in list(self._bindings):
            if existing.action != action:
                continue
            if scope is not None and existing.scope != str(scope).lower():
                continue
            self._bindings.remove(existing)
            count += 1
        return count

    def clear(self, scope: str | None = None) -> None:
        if scope is None:
            self._bindings.clear()
        else:
            target = str(scope).lower()
            self._bindings = [b for b in self._bindings if b.scope != target]

    def copy(self) -> "KeymapRegistry":
        return KeymapRegistry(self._bindings)

    # Inspection ---------------------------------------------------------
    def scopes(self) -> tuple[str, ...]:
        return tuple(sorted({b.scope for b in self._bindings}))

    def bindings(
        self,
        scope: str | None = None,
        *,
        mode: Mode | str | None = None,
    ) -> tuple[Binding, ...]:
        result = self._bindings
        if scope is not None:
            target = str(scope).lower()
            result = [b for b in result if b.scope == target]
        if mode is not None:
            want = Mode.coerce(mode)
            result = [b for b in result if b.mode is None or b.mode == want]
        return tuple(result)

    def bindings_for_action(
        self,
        action: str,
        *,
        scope: str | None = None,
        mode: Mode | str | None = None,
    ) -> tuple[Binding, ...]:
        return tuple(b for b in self.bindings(scope=scope, mode=mode) if b.action == action)

    def active_bindings(self, context: KeyContext) -> tuple[Binding, ...]:
        active_scopes = context.active_scopes()
        active = [
            b
            for b in self._bindings
            if b.scope in active_scopes and (b.mode is None or b.mode == context.mode)
        ]
        active.sort(key=lambda b: self._rank(b, active_scopes))
        return tuple(active)

    @staticmethod
    def _rank(binding: Binding, active_scopes: Sequence[str]) -> tuple[int, int, int, int]:
        try:
            scope_rank = active_scopes.index(binding.scope)
        except ValueError:
            scope_rank = len(active_scopes)
        # Higher priority first; closer scope next; explicit mode over wildcard;
        # registration order as the final stable tie-breaker.
        mode_specificity = 0 if binding.mode is not None else 1
        return (-binding.priority, scope_rank, mode_specificity, 0)

    # Resolution ---------------------------------------------------------
    def resolve_chord(self, chord: Chord, context: KeyContext | None = None) -> Binding | None:
        ctx = context or KeyContext.default()
        active_scopes = ctx.active_scopes()
        matches = [
            b
            for b in self._bindings
            if b.scope in active_scopes
            and (b.mode is None or b.mode == ctx.mode)
            and b.chord.matches(chord)
        ]
        if not matches:
            return None
        matches.sort(key=lambda b: self._rank(b, active_scopes))
        return matches[0]

    def resolve_sequence(
        self,
        sequence: Chord,
        context: KeyContext | None = None,
    ) -> Resolution:
        ctx = context or KeyContext.default()
        active_scopes = ctx.active_scopes()
        matching: list[Binding] = []
        for binding in self._bindings:
            if binding.scope not in active_scopes:
                continue
            if binding.mode is not None and binding.mode != ctx.mode:
                continue
            if binding.chord.starts_with(sequence):
                matching.append(binding)
        if not matching:
            return Resolution(status=ResolutionStatus.NO_MATCH)
        matching.sort(key=lambda b: self._rank(b, active_scopes))
        exact = [b for b in matching if len(b.chord) == len(sequence)]
        longer = [b for b in matching if len(b.chord) > len(sequence)]
        if longer:
            return Resolution(
                status=ResolutionStatus.PREFIX,
                binding=exact[0] if exact else None,
                pending=sequence,
                candidates=tuple(matching),
                consumed=True,
            )
        assert exact
        return Resolution(
            status=ResolutionStatus.MATCH,
            binding=exact[0],
            pending=None,
            candidates=(exact[0],),
            consumed=True,
        )

    def possible_continuations(
        self,
        prefix: Chord,
        context: KeyContext | None = None,
    ) -> tuple[KeyEvent, ...]:
        """Next key steps that continue *prefix* in the active context."""

        ctx = context or KeyContext.default()
        active_scopes = ctx.active_scopes()
        result: list[KeyEvent] = []
        seen: set[tuple[str, int]] = set()
        n = len(prefix)
        for binding in self._bindings:
            if binding.scope not in active_scopes:
                continue
            if binding.mode is not None and binding.mode != ctx.mode:
                continue
            if len(binding.chord) > n and binding.chord.starts_with(prefix):
                step = binding.chord[n]
                if step.signature not in seen:
                    seen.add(step.signature)
                    result.append(step)
        return tuple(result)

    # Conflicts ----------------------------------------------------------
    def find_conflicts(self, *, include_shadowed: bool = True) -> list[Conflict]:
        conflicts: list[Conflict] = []
        by_scope_mode: dict[tuple[str, Mode | None], list[Binding]] = {}
        for binding in self._bindings:
            by_scope_mode.setdefault((binding.scope, binding.mode), []).append(binding)

        # Duplicate chords within the same scope + mode.
        for (scope, mode), group in by_scope_mode.items():
            by_chord: dict[tuple[tuple[str, int], ...], list[Binding]] = {}
            for binding in group:
                by_chord.setdefault(binding.chord.signature, []).append(binding)
            for sig, items in by_chord.items():
                if len(items) > 1:
                    first = items[0]
                    for other in items[1:]:
                        conflicts.append(
                            Conflict(
                                kind=ConflictKind.DUPLICATE,
                                severity="error",
                                scope=scope,
                                chord=first.chord.serialize(),
                                message=(
                                    f"duplicate binding in scope {scope!r}"
                                    + (f" mode {mode.value!r}" if mode else "")
                                    + f" for {first.chord.serialize()}: "
                                    f"{first.action!r} and {other.action!r}"
                                ),
                                existing=first,
                                incoming=other,
                            )
                        )
            # Prefix conflicts (single key is prefix of a multi-key chord).
            ordered = sorted(group, key=lambda b: len(b.chord))
            for i, short in enumerate(ordered):
                for long in ordered[i + 1 :]:
                    if len(short.chord) == len(long.chord):
                        continue
                    if long.chord.starts_with(short.chord):
                        conflicts.append(
                            Conflict(
                                kind=ConflictKind.PREFIX,
                                severity="warning",
                                scope=scope,
                                chord=short.chord.serialize(),
                                message=(
                                    f"{short.chord.serialize()} ({short.action!r}) is a prefix of "
                                    f"{long.chord.serialize()} ({long.action!r}) in scope {scope!r}; "
                                    "the short binding will wait for the sequence timeout"
                                ),
                                existing=short,
                                incoming=long,
                            )
                        )

        if include_shadowed:
            for i, first in enumerate(self._bindings):
                for second in self._bindings[i + 1 :]:
                    if first.chord.signature != second.chord.signature:
                        continue
                    if first.scope == second.scope:
                        if first.mode is None and second.mode is not None:
                            conflicts.append(
                                Conflict(
                                    kind=ConflictKind.SHADOWED,
                                    severity="warning",
                                    scope=first.scope,
                                    chord=first.chord.serialize(),
                                    message=(
                                        f"{second.action!r} in mode {second.mode.value!r} shadows "
                                        f"{first.action!r} (mode-independent) for {first.chord.serialize()} "
                                        f"in scope {first.scope!r}"
                                    ),
                                    existing=first,
                                    incoming=second,
                                )
                            )
                        elif second.mode is None and first.mode is not None:
                            conflicts.append(
                                Conflict(
                                    kind=ConflictKind.SHADOWED,
                                    severity="warning",
                                    scope=second.scope,
                                    chord=second.chord.serialize(),
                                    message=(
                                        f"{first.action!r} in mode {first.mode.value!r} shadows "
                                        f"{second.action!r} (mode-independent) for {second.chord.serialize()} "
                                        f"in scope {second.scope!r}"
                                    ),
                                    existing=second,
                                    incoming=first,
                                )
                            )
                        continue
                    modes_compatible = (
                        first.mode is None or second.mode is None or first.mode == second.mode
                    )
                    if not modes_compatible:
                        continue
                    # A non-global scope always shadows global; other scope
                    # combinations may co-occur depending on the context stack.
                    if first.scope == Scope.GLOBAL or second.scope == Scope.GLOBAL:
                        global_b = first if first.scope == Scope.GLOBAL else second
                        other_b = second if global_b is first else first
                        if _would_win(other_b, global_b):
                            conflicts.append(
                                Conflict(
                                    kind=ConflictKind.SHADOWED,
                                    severity="warning",
                                    scope=other_b.scope,
                                    chord=other_b.chord.serialize(),
                                    message=(
                                        f"{other_b.action!r} in scope {other_b.scope!r} shadows "
                                        f"{global_b.action!r} (global) for {other_b.chord.serialize()}"
                                    ),
                                    existing=global_b,
                                    incoming=other_b,
                                )
                            )
        return conflicts

    def validate(self, *, raise_on_error: bool = True) -> list[Conflict]:
        conflicts = self.find_conflicts()
        if raise_on_error:
            errors = [c for c in conflicts if c.severity == "error"]
            if errors:
                raise KeymapConflictError(errors)
        return conflicts

    @staticmethod
    def format_conflicts(conflicts: Sequence[Conflict]) -> str:
        lines = []
        for conflict in conflicts:
            lines.append(f"[{conflict.severity}] {conflict.kind.value}: {conflict.message}")
        return "\n".join(lines)


def _would_win(a: Binding, b: Binding) -> bool:
    if a.priority != b.priority:
        return a.priority > b.priority
    if a.scope != b.scope:
        return a.scope != Scope.GLOBAL
    return (a.mode is not None) and (b.mode is None)


class KeySequenceResolver:
    """Stateful multi-key chord recogniser with timeout and repeat policy."""

    def __init__(
        self,
        registry: KeymapRegistry,
        context: KeyContext | None = None,
        *,
        timeout: float = 1.5,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.registry = registry
        self.context = context or KeyContext.default()
        self.timeout = float(timeout)
        self._clock = clock or time.monotonic
        self._pending: tuple[KeyEvent, ...] = ()
        self._fallback: Binding | None = None
        self._last_time: float | None = None
        self._candidates: tuple[Binding, ...] = ()

    @property
    def pending(self) -> tuple[KeyEvent, ...]:
        return self._pending

    @property
    def pending_chord(self) -> Chord | None:
        return Chord(self._pending) if self._pending else None

    @property
    def candidates(self) -> tuple[Binding, ...]:
        return self._candidates

    def reset(self) -> None:
        self._pending = ()
        self._fallback = None
        self._last_time = None
        self._candidates = ()

    def set_context(self, context: KeyContext) -> None:
        self.context = context
        self.reset()

    def feed(
        self,
        event: KeyEvent,
        *,
        context: KeyContext | None = None,
        now: float | None = None,
    ) -> Resolution:
        if not isinstance(event, KeyEvent):
            raise TypeError("KeySequenceResolver.feed expects a KeyEvent")
        ctx = context or self.context
        timestamp = self._clock() if now is None else float(now)
        if self._pending and self._last_time is not None:
            expired = self.timeout <= 0 or timestamp - self._last_time > self.timeout
            if expired:
                # Timed-out prefixes are normally reported through flush();
                # when a new key arrives instead, it starts a fresh sequence.
                self.reset()
        sequence = self._pending + (event,)
        resolution = self.registry.resolve_sequence(Chord(sequence), ctx)
        if resolution.status is ResolutionStatus.PREFIX:
            self._pending = sequence
            self._fallback = resolution.binding
            self._candidates = resolution.candidates
            self._last_time = timestamp
            return resolution
        if resolution.status is ResolutionStatus.MATCH:
            binding = resolution.binding
            self.reset()
            if binding is not None and event.repeat > 0 and not binding.allow_repeat:
                return Resolution(
                    status=ResolutionStatus.NO_MATCH,
                    binding=None,
                    pending=None,
                    candidates=(binding,),
                    consumed=True,
                )
            return resolution
        # No match: if we had a pending prefix, try the event as a fresh start.
        had_pending = bool(self._pending)
        self.reset()
        if had_pending:
            fresh = self.registry.resolve_sequence(Chord([event]), ctx)
            if fresh.status is ResolutionStatus.PREFIX:
                self._pending = (event,)
                self._fallback = fresh.binding
                self._candidates = fresh.candidates
                self._last_time = timestamp
            return fresh
        return Resolution(status=ResolutionStatus.NO_MATCH)

    def flush(self, *, now: float | None = None, force: bool = False) -> Resolution | None:
        """Resolve a pending sequence on timeout/force.

        Returns ``None`` when nothing is pending or the timeout has not elapsed.
        If the pending sequence had an exact-match fallback binding, that
        binding is returned as a match; otherwise a no-match resolution.
        """

        if not self._pending:
            return None
        if not force:
            current = self._clock() if now is None else float(now)
            if (
                self._last_time is not None
                and self.timeout > 0
                and current - self._last_time <= self.timeout
            ):
                return None
        fallback = self._fallback
        pending = self._pending
        self.reset()
        if fallback is not None:
            return Resolution(
                status=ResolutionStatus.MATCH,
                binding=fallback,
                pending=None,
                candidates=(fallback,),
                consumed=True,
            )
        return Resolution(
            status=ResolutionStatus.NO_MATCH,
            binding=None,
            pending=pending if pending else None,
            consumed=False,
        )
