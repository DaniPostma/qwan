"""Reduced-motion preference resolution.

The TUI and shell can disable non-essential animation for accessibility or
low-power terminals.  Preference can come from an explicit boolean/config
object or from environment variables.  Resolution happens on demand (never
cached at import time), so a config reload or test monkeypatch takes effect
immediately.

Precedence:

1. an explicit config value (``True``/``False``, ``"reduce"``/``"full"``, a
   mapping/object with a reduced-motion field, or :class:`ReducedMotionConfig`)
2. environment variables, unless ``ReducedMotionConfig.respect_env`` is false
3. ``ReducedMotionConfig.default`` (``False`` by default)

Environment values are case-insensitive: ``1/true/yes/on/reduce/reduced``
mean reduced, ``0/false/no/off/full/none`` mean full motion, and
``auto``/empty/unknown values are ignored.  ``QWAN_REDUCED_MOTION`` is checked
first, followed by ``QWAN_REDUCE_MOTION``.
"""

from __future__ import annotations

import math
import os
from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
from typing import Any, Final

__all__ = [
    "ReducedMotionMode",
    "ReducedMotionConfig",
    "MotionPolicy",
    "DEFAULT_REDUCED_MOTION_ENV_VAR",
    "REDUCED_MOTION_ENV_VARS",
    "parse_reduced_motion",
    "resolve_reduced_motion",
    "is_reduced_motion",
    "get_motion_policy",
    "motion_duration",
    "motion_easing",
]

DEFAULT_REDUCED_MOTION_ENV_VAR: Final[str] = "QWAN_REDUCED_MOTION"
REDUCED_MOTION_ENV_VARS: Final[tuple[str, ...]] = (
    "QWAN_REDUCED_MOTION",
    "QWAN_REDUCE_MOTION",
)

_TRUE_STRINGS: Final[frozenset[str]] = frozenset(
    {"1", "true", "yes", "on", "reduce", "reduced", "enable", "enabled"}
)
_FALSE_STRINGS: Final[frozenset[str]] = frozenset(
    {"0", "false", "no", "off", "full", "none", "disable", "disabled"}
)
_AUTO_STRINGS: Final[frozenset[str]] = frozenset({"", "auto", "default", "system", "inherit"})

_MISSING: Final[object] = object()
_CONFIG_KEYS: Final[tuple[str, ...]] = (
    "reduced_motion",
    "reduce_motion",
    "motion_reduced",
    "reduced",
    "mode",
)
_NESTED_CONFIG_KEYS: Final[tuple[str, ...]] = ("motion", "accessibility", "a11y")


class ReducedMotionMode(str, Enum):
    """How strongly the caller wants to reduce motion."""

    AUTO = "auto"
    REDUCE = "reduce"
    FULL = "full"


def _normalise_key(value: str) -> str:
    return value.strip().lower().replace("-", "_").replace(" ", "_")


def parse_reduced_motion(value: Any) -> bool | None:
    """Parse a reduced-motion value into ``True``, ``False``, or ``None``.

    ``None`` means "auto/unspecified" and lets the caller continue looking at
    lower-precedence sources.  Raises ``ValueError`` for unknown strings and
    ``TypeError`` for unsupported value types.
    """

    if value is None:
        return None
    if isinstance(value, ReducedMotionMode):
        if value is ReducedMotionMode.REDUCE:
            return True
        if value is ReducedMotionMode.FULL:
            return False
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value != 0
    if isinstance(value, str):
        key = _normalise_key(value)
        if key in _AUTO_STRINGS:
            return None
        if key in _TRUE_STRINGS:
            return True
        if key in _FALSE_STRINGS:
            return False
        raise ValueError(f"unknown reduced-motion value {value!r}")
    raise TypeError(f"unsupported reduced-motion value of type {type(value).__name__}")


def _coerce_mode(value: Any) -> ReducedMotionMode:
    if value is None:
        return ReducedMotionMode.AUTO
    if isinstance(value, ReducedMotionMode):
        return value
    if isinstance(value, bool):
        return ReducedMotionMode.REDUCE if value else ReducedMotionMode.FULL
    if isinstance(value, str):
        parsed = parse_reduced_motion(value)
        if parsed is None:
            return ReducedMotionMode.AUTO
        return ReducedMotionMode.REDUCE if parsed else ReducedMotionMode.FULL
    raise TypeError("mode must be 'auto', 'reduce', 'full', a bool, or ReducedMotionMode")


def _get_environment(env: Mapping[str, str] | None) -> Mapping[str, str]:
    if env is None:
        return os.environ
    if not isinstance(env, Mapping):
        raise TypeError("env must be a mapping of environment variables or None")
    return env


def _read_environment(env: Mapping[str, str] | None, names: tuple[str, ...]) -> bool | None:
    environment = _get_environment(env)
    for name in names:
        if not name:
            continue
        if name not in environment:
            continue
        raw = environment[name]
        if raw is None:
            continue
        try:
            parsed = parse_reduced_motion(raw)
        except (TypeError, ValueError):
            # A malformed environment variable should not break the UI; ignore
            # it and let later sources decide.
            continue
        if parsed is not None:
            return parsed
    return None


@dataclass(frozen=True, slots=True)
class ReducedMotionConfig:
    """Configuration for reduced-motion detection."""

    mode: ReducedMotionMode | str | bool = ReducedMotionMode.AUTO
    env_var: str = DEFAULT_REDUCED_MOTION_ENV_VAR
    fallback_env_vars: tuple[str, ...] = ("QWAN_REDUCE_MOTION",)
    respect_env: bool = True
    default: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "mode", _coerce_mode(self.mode))
        if not isinstance(self.env_var, str):
            raise TypeError("env_var must be a string")
        if not isinstance(self.fallback_env_vars, tuple) or not all(
            isinstance(name, str) for name in self.fallback_env_vars
        ):
            raise TypeError("fallback_env_vars must be a tuple of strings")
        if not isinstance(self.respect_env, bool):
            raise TypeError("respect_env must be a bool")
        if not isinstance(self.default, bool):
            raise TypeError("default must be a bool")

    @property
    def env_vars(self) -> tuple[str, ...]:
        names: list[str] = []
        for name in (self.env_var, *self.fallback_env_vars):
            if name and name not in names:
                names.append(name)
        return tuple(names)

    def resolve(self, env: Mapping[str, str] | None = None) -> bool:
        """Resolve this config against an environment mapping (or os.environ)."""

        if self.mode is ReducedMotionMode.REDUCE:
            return True
        if self.mode is ReducedMotionMode.FULL:
            return False
        if self.respect_env:
            from_env = _read_environment(env, self.env_vars)
            if from_env is not None:
                return from_env
        return self.default


def _extract_config_value(config: Any) -> Any:
    """Return a reduced-motion field from a mapping/object, or ``_MISSING``."""

    explicit_keys = _CONFIG_KEYS[:-1]  # everything except the generic "mode"
    if isinstance(config, Mapping):
        for key in explicit_keys:
            if key in config:
                return config[key]
        for container_key in _NESTED_CONFIG_KEYS:
            nested = config.get(container_key)
            if isinstance(nested, Mapping):
                for key in _CONFIG_KEYS:
                    if key in nested:
                        return nested[key]
        if "mode" in config:
            return config["mode"]
        return _MISSING

    for key in explicit_keys:
        if hasattr(config, key):
            return getattr(config, key)
    for container_key in _NESTED_CONFIG_KEYS:
        nested = getattr(config, container_key, None)
        if nested is not None and not isinstance(nested, (str, bytes)):
            for key in _CONFIG_KEYS:
                if hasattr(nested, key):
                    return getattr(nested, key)
    if hasattr(config, "mode"):
        return getattr(config, "mode")
    return _MISSING


def _resolve_environment_default(env: Mapping[str, str] | None) -> bool:
    return ReducedMotionConfig().resolve(env)


def resolve_reduced_motion(
    config: Any = None,
    *,
    env: Mapping[str, str] | None = None,
) -> bool:
    """Resolve whether motion should be reduced.

    ``config`` may be a bool, a recognised string, :class:`ReducedMotionConfig`,
    or a mapping/object with a ``reduced_motion`` (or similar) or ``mode``
    field.  When omitted or set to ``auto``, environment variables are checked
    before falling back to full motion.
    """

    if isinstance(config, ReducedMotionConfig):
        return config.resolve(env)
    if config is None:
        return _resolve_environment_default(env)
    if isinstance(config, ReducedMotionMode):
        if config is ReducedMotionMode.REDUCE:
            return True
        if config is ReducedMotionMode.FULL:
            return False
        return _resolve_environment_default(env)
    if isinstance(config, bool):
        return config
    if isinstance(config, int):
        return config != 0
    if isinstance(config, str):
        parsed = parse_reduced_motion(config)
        if parsed is None:
            return _resolve_environment_default(env)
        return parsed

    value = _extract_config_value(config)
    if value is _MISSING or value is None:
        return _resolve_environment_default(env)
    # A nested object that is itself a mapping/object is handled recursively;
    # a plain value resolves directly.  Strings like "auto" also fall through
    # to the environment via the recursive call.
    return resolve_reduced_motion(value, env=env)


def is_reduced_motion(
    config: Any = None,
    *,
    env: Mapping[str, str] | None = None,
) -> bool:
    """Boolean convenience wrapper around :func:`resolve_reduced_motion`."""

    return resolve_reduced_motion(config, env=env)


def _validate_duration(value: float, name: str = "duration") -> float:
    duration = float(value)
    if not math.isfinite(duration) or duration < 0.0:
        raise ValueError(f"{name} must be a finite number greater than or equal to 0")
    return duration


@dataclass(frozen=True, slots=True)
class MotionPolicy:
    """Resolved motion policy consumed by transitions and shell animations."""

    reduced: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.reduced, bool):
            raise TypeError("reduced must be a bool")

    @property
    def animations_enabled(self) -> bool:
        return not self.reduced

    def duration(self, seconds: float, *, reduced_duration: float = 0.0) -> float:
        """Scale a duration: unchanged normally, ``reduced_duration`` if reduced.

        ``reduced_duration`` defaults to 0 (instant), but callers can pass a
        short cross-fade duration when a hard cut would be disorienting.
        """

        normal = _validate_duration(seconds, "seconds")
        reduced_seconds = _validate_duration(reduced_duration, "reduced_duration")
        return reduced_seconds if self.reduced else normal

    def scale_duration(self, seconds: float, *, reduced_duration: float = 0.0) -> float:
        """Alias for :meth:`duration`."""

        return self.duration(seconds, reduced_duration=reduced_duration)

    def ease(self, easing: Any) -> Any:
        """Use linear progress when reduced motion replaces a timed animation."""

        return "linear" if self.reduced else easing

    @classmethod
    def from_config(
        cls,
        config: Any = None,
        *,
        env: Mapping[str, str] | None = None,
    ) -> "MotionPolicy":
        return cls(reduced=resolve_reduced_motion(config, env=env))


def get_motion_policy(
    config: Any = None,
    *,
    env: Mapping[str, str] | None = None,
) -> MotionPolicy:
    """Build a :class:`MotionPolicy` from config/environment sources."""

    return MotionPolicy.from_config(config, env=env)


def motion_duration(
    seconds: float,
    config: Any = None,
    *,
    env: Mapping[str, str] | None = None,
    reduced_duration: float = 0.0,
) -> float:
    """Convenience: scale ``seconds`` according to resolved reduced motion."""

    return get_motion_policy(config, env=env).duration(
        seconds,
        reduced_duration=reduced_duration,
    )


def motion_easing(easing: Any, config: Any = None, *, env: Mapping[str, str] | None = None) -> Any:
    """Convenience: return linear easing under reduced motion, else ``easing``."""

    return get_motion_policy(config, env=env).ease(easing)
