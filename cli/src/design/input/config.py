"""Keymap configuration loading and application.

Supported formats
-----------------
* JSON (``.json``) via the standard library.
* TOML (``.toml``) via ``tomllib`` on Python 3.11+ (or ``tomli`` if present).
* Any in-memory mapping with the same shape.

Schema (TOML example)::

    mode = "vim"                 # default | vim.normal | vim.insert | ...

    [bindings]                   # global, all modes; chord = action
    "Alt+1" = "workspace.graph"
    "Alt+2" = "workspace.train"

    [[bindings]]                 # long form is also accepted
    chord = "Alt+3"
    action = "workspace.inspect"
    description = "Inspect model"
    scope = "global"

    [scopes.list]                # scope-specific bindings
    "g g" = "nav.top"

    [modes."vim.normal"]         # mode-specific bindings
    "z z" = "nav.center"

    [unbind]                     # remove bindings from the base keymap
    "Ctrl-Q" = "global"

    disabled_actions = ["view.refresh"]

Mapping forms for ``unbind``::

    unbind = ["Ctrl-Q", "Ctrl-P@global"]
    # or
    [unbind]
    "Ctrl-Q" = { scope = "global", mode = "default" }
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from .chords import Chord, ChordParseError, parse_chord
from .defaults import build_default_keymap
from .keymap import Binding, KeymapError, KeymapRegistry, Mode, Scope

__all__ = [
    "KeymapConfigError",
    "UnbindSpec",
    "KeymapConfig",
    "KeymapLoadResult",
    "default_keymap_path",
    "parse_keymap_config",
    "load_keymap_json",
    "load_keymap_toml",
    "load_keymap_text",
    "load_keymap_file",
    "apply_keymap_config",
    "load_keymap",
]


class KeymapConfigError(KeymapError):
    """Raised when a keymap configuration cannot be parsed or applied."""


@dataclass(frozen=True)
class UnbindSpec:
    chord: Chord
    scope: str | None = None
    mode: Mode | None = None


@dataclass(frozen=True)
class KeymapConfig:
    mode: Mode = Mode.DEFAULT
    bindings: tuple[Binding, ...] = ()
    unbinds: tuple[UnbindSpec, ...] = ()
    disabled_actions: tuple[str, ...] = ()

    def apply(self, registry: KeymapRegistry | None = None) -> KeymapRegistry:
        """Apply this config to *registry* (or a fresh built-in keymap)."""

        return apply_keymap_config(self, registry)

    def merge(self, other: "KeymapConfig") -> "KeymapConfig":
        """Merge *other* on top of this config (other wins)."""

        chords = {(b.scope, b.mode, b.chord.signature) for b in other.bindings}
        kept_bindings = tuple(
            b for b in self.bindings if (b.scope, b.mode, b.chord.signature) not in chords
        )
        unbind_keys = {(u.scope, u.mode, u.chord.signature) for u in other.unbinds}
        kept_unbinds = tuple(
            u for u in self.unbinds if (u.scope, u.mode, u.chord.signature) not in unbind_keys
        )
        return KeymapConfig(
            mode=other.mode if other.mode is not None else self.mode,
            bindings=kept_bindings + other.bindings,
            unbinds=kept_unbinds + other.unbinds,
            disabled_actions=tuple(
                dict.fromkeys((*self.disabled_actions, *other.disabled_actions))
            ),
        )


@dataclass(frozen=True)
class KeymapLoadResult:
    registry: KeymapRegistry
    mode: Mode
    config: KeymapConfig


def default_keymap_path(
    env: Mapping[str, str] | None = None,
    home: str | os.PathLike[str] | None = None,
) -> Path:
    """Return the default per-user keymap path (XDG-aware)."""

    environment = os.environ if env is None else env
    if environment.get("QWAN_KEYMAP"):
        return Path(environment["QWAN_KEYMAP"]).expanduser()
    xdg = environment.get("XDG_CONFIG_HOME")
    if xdg:
        base = Path(xdg).expanduser()
    else:
        base_home = Path(home).expanduser() if home is not None else Path.home()
        base = base_home / ".config"
    return base / "qwan" / "keymap.toml"


# Parsing -----------------------------------------------------------------


def _coerce_scope(value: Any, default: str | None) -> str:
    if value is None:
        return (default or Scope.GLOBAL).strip().lower()
    scope = str(value).strip().lower()
    if not scope:
        raise KeymapConfigError("scope must not be empty")
    return scope


def _coerce_mode(value: Any, *, default: Mode | None = None) -> Mode | None:
    if value is None or value == "":
        return default
    if isinstance(value, Mode):
        return value
    try:
        return Mode.coerce(str(value))
    except KeymapError as exc:
        raise KeymapConfigError(str(exc)) from exc


def _parse_chord_safe(text: Any, where: str) -> Chord:
    if isinstance(text, Chord):
        return text
    try:
        return parse_chord(str(text))
    except (ChordParseError, ValueError, TypeError) as exc:
        raise KeymapConfigError(f"{where}: invalid chord {text!r}: {exc}") from exc


def _binding_from_mapping(
    data: Mapping[str, Any],
    *,
    where: str,
    default_scope: str | None = None,
    default_mode: Mode | None = None,
    chord_hint: str | None = None,
) -> Binding:
    chord_value = data.get("chord", data.get("key", data.get("keys", chord_hint)))
    if chord_value is None:
        raise KeymapConfigError(f"{where}: binding is missing 'chord'/'key'")
    if "action" not in data:
        raise KeymapConfigError(f"{where}: binding is missing 'action'")
    action = str(data["action"]).strip()
    if not action:
        raise KeymapConfigError(f"{where}: action must not be empty")
    chord = _parse_chord_safe(chord_value, where)
    scope = _coerce_scope(data.get("scope"), default_scope)
    mode = _coerce_mode(data.get("mode"), default=default_mode)
    try:
        return Binding(
            action=action,
            chord=chord,
            scope=scope,
            description=str(data.get("description", "")),
            mode=mode,
            hidden=bool(data.get("hidden", False)),
            priority=int(data.get("priority", 0)),
            allow_repeat=bool(data.get("allow_repeat", True)),
            group=str(data.get("group", "")),
        )
    except (KeymapError, ValueError, TypeError) as exc:
        raise KeymapConfigError(f"{where}: {exc}") from exc


def _bindings_from_entries(
    entries: Any,
    *,
    where: str,
    default_scope: str | None = None,
    default_mode: Mode | None = None,
) -> list[Binding]:
    result: list[Binding] = []
    if entries is None:
        return result
    if isinstance(entries, Mapping):
        # Single binding mapping vs chord -> action mapping.
        if "action" in entries and any(k in entries for k in ("chord", "key", "keys")):
            return [
                _binding_from_mapping(
                    entries,
                    where=where,
                    default_scope=default_scope,
                    default_mode=default_mode,
                )
            ]
        for chord_text, spec in entries.items():
            entry_where = f"{where}[{chord_text!r}]"
            if isinstance(spec, str):
                action = spec.strip()
                if not action:
                    raise KeymapConfigError(f"{entry_where}: action must not be empty")
                result.append(
                    Binding(
                        action=action,
                        chord=_parse_chord_safe(chord_text, entry_where),
                        scope=_coerce_scope(None, default_scope),
                        mode=default_mode,
                    )
                )
            elif isinstance(spec, Mapping):
                combined = dict(spec)
                combined.setdefault("chord", chord_text)
                result.append(
                    _binding_from_mapping(
                        combined,
                        where=entry_where,
                        default_scope=default_scope,
                        default_mode=default_mode,
                    )
                )
            else:
                raise KeymapConfigError(
                    f"{entry_where}: expected an action string or mapping"
                )
        return result
    if isinstance(entries, Sequence):
        for index, item in enumerate(entries):
            entry_where = f"{where}[{index}]"
            if isinstance(item, str):
                if "=" not in item:
                    raise KeymapConfigError(
                        f"{entry_where}: string binding must look like 'Chord = action'"
                    )
                chord_text, action = item.split("=", 1)
                result.append(
                    Binding(
                        action=action.strip(),
                        chord=_parse_chord_safe(chord_text.strip(), entry_where),
                        scope=_coerce_scope(None, default_scope),
                        mode=default_mode,
                    )
                )
            elif isinstance(item, Mapping):
                result.append(
                    _binding_from_mapping(
                        item,
                        where=entry_where,
                        default_scope=default_scope,
                        default_mode=default_mode,
                    )
                )
            else:
                raise KeymapConfigError(f"{entry_where}: unsupported binding entry")
        return result
    raise KeymapConfigError(f"{where}: expected a mapping or list of bindings")


def _parse_unbind_chord_text(text: str, where: str) -> tuple[Chord, str | None]:
    chord_text = text.strip()
    scope: str | None = None
    if "@" in chord_text:
        chord_text, scope_text = chord_text.rsplit("@", 1)
        scope = scope_text.strip().lower() or None
    return _parse_chord_safe(chord_text.strip(), where), scope


def _unbinds_from_entries(entries: Any, *, where: str) -> list[UnbindSpec]:
    result: list[UnbindSpec] = []
    if entries is None:
        return result
    if isinstance(entries, str):
        entries = [entries]
    if isinstance(entries, Sequence) and not isinstance(entries, (bytes, bytearray)):
        for index, item in enumerate(entries):
            entry_where = f"{where}[{index}]"
            if isinstance(item, str):
                chord, scope = _parse_unbind_chord_text(item, entry_where)
                result.append(UnbindSpec(chord=chord, scope=scope))
            elif isinstance(item, Mapping):
                chord_value = item.get("chord", item.get("key", item.get("keys")))
                if chord_value is None:
                    raise KeymapConfigError(f"{entry_where}: missing chord")
                result.append(
                    UnbindSpec(
                        chord=_parse_chord_safe(chord_value, entry_where),
                        scope=_coerce_scope(item.get("scope"), None)
                        if item.get("scope") is not None
                        else None,
                        mode=_coerce_mode(item.get("mode")),
                    )
                )
            else:
                raise KeymapConfigError(f"{entry_where}: unsupported unbind entry")
        return result
    if isinstance(entries, Mapping):
        for key, value in entries.items():
            entry_where = f"{where}[{key!r}]"
            if isinstance(value, str):
                # "chord" = "scope" form.
                if " " in key:
                    raise KeymapConfigError(
                        f"{entry_where}: ambiguous unbind entry; use a list or mapping value"
                    )
                chord = _parse_chord_safe(key, entry_where)
                scope_text = value.strip().lower() or None
                result.append(UnbindSpec(chord=chord, scope=scope_text))
            elif isinstance(value, Mapping):
                combined = dict(value)
                combined.setdefault("chord", key)
                if "chord" not in combined and "key" not in combined:
                    raise KeymapConfigError(f"{entry_where}: missing chord")
                chord_value = combined.get("chord", combined.get("key"))
                result.append(
                    UnbindSpec(
                        chord=_parse_chord_safe(chord_value, entry_where),
                        scope=_coerce_scope(combined.get("scope"), None)
                        if combined.get("scope") is not None
                        else None,
                        mode=_coerce_mode(combined.get("mode")),
                    )
                )
            elif isinstance(value, Sequence):
                # scope -> list of chords
                scope = str(key).strip().lower() or None
                for index, chord_item in enumerate(value):
                    result.append(
                        UnbindSpec(
                            chord=_parse_chord_safe(chord_item, f"{entry_where}[{index}]"),
                            scope=scope,
                        )
                    )
            else:
                raise KeymapConfigError(f"{entry_where}: unsupported unbind entry")
        return result
    raise KeymapConfigError(f"{where}: expected a list or mapping of chords")


def _string_sequence(value: Any, *, where: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        return (value,)
    if isinstance(value, Sequence) and not isinstance(value, (bytes, bytearray)):
        return tuple(str(item) for item in value)
    raise KeymapConfigError(f"{where}: expected a list of strings")


def parse_keymap_config(data: Mapping[str, Any]) -> KeymapConfig:
    """Parse a keymap configuration mapping into :class:`KeymapConfig`."""

    if not isinstance(data, Mapping):
        raise KeymapConfigError("keymap config must be a mapping/table")
    mode = _coerce_mode(data.get("mode"), default=Mode.DEFAULT)
    assert mode is not None

    bindings: list[Binding] = []
    if "bindings" in data:
        bindings.extend(
            _bindings_from_entries(
                data["bindings"],
                where="bindings",
                default_scope=Scope.GLOBAL,
                default_mode=None,
            )
        )

    scopes = data.get("scopes", data.get("scope"))
    if scopes is not None:
        if not isinstance(scopes, Mapping):
            raise KeymapConfigError("'scopes' must be a mapping of scope -> bindings")
        for scope_name, entries in scopes.items():
            scope = _coerce_scope(scope_name, None)
            bindings.extend(
                _bindings_from_entries(
                    entries,
                    where=f"scopes.{scope_name}",
                    default_scope=scope,
                    default_mode=None,
                )
            )

    modes = data.get("modes", data.get("mode_bindings"))
    if modes is not None:
        if not isinstance(modes, Mapping):
            raise KeymapConfigError("'modes' must be a mapping of mode -> bindings")
        for mode_name, entries in modes.items():
            mode_key = str(mode_name).strip().lower().replace("_", ".")
            default_mode = _coerce_mode(mode_key)
            bindings.extend(
                _bindings_from_entries(
                    entries,
                    where=f"modes.{mode_name}",
                    default_scope=Scope.GLOBAL,
                    default_mode=default_mode,
                )
            )

    unbinds = _unbinds_from_entries(
        data.get("unbind", data.get("unbinds")),
        where="unbind",
    )
    disabled = _string_sequence(
        data.get("disable_actions", data.get("disabled_actions")),
        where="disabled_actions",
    )
    # Deduplicate bindings by (scope, mode, chord), last definition wins.
    deduped: dict[tuple[str, Mode | None, tuple[tuple[str, int], ...]], Binding] = {}
    for binding in bindings:
        deduped[(binding.scope, binding.mode, binding.chord.signature)] = binding
    return KeymapConfig(
        mode=mode,
        bindings=tuple(deduped.values()),
        unbinds=tuple(unbinds),
        disabled_actions=disabled,
    )


def _load_toml_library() -> Any:
    try:
        import tomllib  # type: ignore[import-not-found]
        return tomllib
    except ModuleNotFoundError:
        try:
            import tomli  # type: ignore[import-not-found]
            return tomli
        except ModuleNotFoundError as exc:
            raise KeymapConfigError(
                "TOML keymap config requires Python 3.11+ (tomllib) or the optional "
                "'tomli' package; JSON configs are always supported"
            ) from exc


def load_keymap_toml(text: str) -> KeymapConfig:
    """Parse TOML keymap configuration text."""

    library = _load_toml_library()
    try:
        data = library.loads(text)
    except Exception as exc:  # tomllib.TOMLDecodeError and tomli equivalents
        raise KeymapConfigError(f"invalid TOML keymap config: {exc}") from exc
    if not isinstance(data, Mapping):
        raise KeymapConfigError("TOML keymap config must be a table")
    return parse_keymap_config(data)


def load_keymap_json(text: str) -> KeymapConfig:
    """Parse JSON keymap configuration text."""

    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise KeymapConfigError(f"invalid JSON keymap config: {exc}") from exc
    if not isinstance(data, Mapping):
        raise KeymapConfigError("JSON keymap config must be an object")
    return parse_keymap_config(data)


def load_keymap_text(text: str, *, format: str = "toml") -> KeymapConfig:
    """Parse keymap config text in an explicit format (``toml`` or ``json``)."""

    fmt = format.strip().lower().lstrip(".")
    if fmt in ("toml", "tml"):
        return load_keymap_toml(text)
    if fmt == "json":
        return load_keymap_json(text)
    raise KeymapConfigError(f"unsupported keymap config format: {format!r}")


def load_keymap_file(path: str | os.PathLike[str]) -> KeymapConfig:
    """Read and parse a keymap config file (``.json`` or ``.toml``)."""

    cfg_path = Path(path).expanduser()
    try:
        text = cfg_path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise KeymapConfigError(f"keymap config not found: {cfg_path}") from exc
    except OSError as exc:
        raise KeymapConfigError(f"cannot read keymap config {cfg_path}: {exc}") from exc
    suffix = cfg_path.suffix.lower()
    if suffix == ".json":
        return load_keymap_json(text)
    if suffix in (".toml", ".tml", ""):
        return load_keymap_toml(text)
    # Unknown extension: try JSON if it looks like JSON, otherwise TOML.
    stripped = text.lstrip()
    if stripped.startswith("{") or stripped.startswith("["):
        try:
            return load_keymap_json(text)
        except KeymapConfigError:
            pass
    return load_keymap_toml(text)


def apply_keymap_config(
    config: KeymapConfig,
    registry: KeymapRegistry | None = None,
) -> KeymapRegistry:
    """Apply *config* on top of *registry* (defaults to the built-in keymap)."""

    target = registry.copy() if registry is not None else build_default_keymap()
    for action in config.disabled_actions:
        target.remove_action(action)
    for unbind in config.unbinds:
        target.unbind(unbind.chord, scope=unbind.scope, mode=unbind.mode)
    for binding in config.bindings:
        try:
            target.register(binding, replace=True, check_conflict=False)
        except KeymapError as exc:
            raise KeymapConfigError(str(exc)) from exc
    return target


def load_keymap(
    path: str | os.PathLike[str] | Mapping[str, Any],
    registry: KeymapRegistry | None = None,
) -> KeymapLoadResult:
    """Load a config from a path or mapping and apply it to a registry."""

    if isinstance(path, Mapping):
        config = parse_keymap_config(path)
    else:
        config = load_keymap_file(path)
    applied = apply_keymap_config(config, registry)
    return KeymapLoadResult(registry=applied, mode=config.mode, config=config)
