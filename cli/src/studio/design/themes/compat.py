"""Optional, defensive bridge to the older ``design.tokens`` package.

The Studio theme package is fully standalone; this module is only a
best-effort bridge for callers that happen to have ``cli/src/design/tokens``
importable and want a snapshot of those tokens.  Every import is lazy and
wrapped: if the package is absent or incompatible, the helpers return empty
mappings / the original theme rather than raising.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .color import Color
from .theme import Theme
from .tokens import canonical_token_name, extract_token_mapping

__all__ = [
    "design_tokens_available",
    "external_token_snapshot",
    "external_token_map",
    "bridge_missing_tokens",
]


def _import_design_tokens() -> Any | None:
    import importlib

    for module_name in (
        "design.tokens",
        "design.tokens.palette",
        "cli.src.design.tokens",
    ):
        try:
            return importlib.import_module(module_name)
        except Exception:
            continue
    return None


def design_tokens_available() -> bool:
    """Return true when an older ``design.tokens`` module can be imported."""
    return _import_design_tokens() is not None


def external_token_snapshot(theme: str = "dark") -> dict[str, Color]:
    """Return a best-effort snapshot of legacy design tokens as Colors.

    Themes may be named ``"dark"`` / ``"light"``; modules that expose a
    mapping directly are also accepted.  Any failure results in an empty
    mapping.
    """
    module = _import_design_tokens()
    if module is None:
        return {}
    raw: Any = None
    for attribute in (
        "semantic_map",
        "raw_palette",
        "theme_semantic",
        "get_semantic",
        "semantic_tokens",
        "palette",
    ):
        candidate = getattr(module, attribute, None)
        if candidate is None:
            continue
        if callable(candidate):
            try:
                candidate = candidate(theme)
            except TypeError:
                try:
                    candidate = candidate()
                except Exception:
                    continue
            except Exception:
                continue
        if isinstance(candidate, Mapping):
            raw = candidate
            break
    if isinstance(raw, Mapping):
        # Some modules wrap the mapping under a theme key.
        nested = raw.get(theme)
        if isinstance(nested, Mapping):
            raw = nested
    if not isinstance(raw, Mapping):
        return {}
    snapshot: dict[str, Color] = {}
    try:
        pairs = extract_token_mapping(raw)
    except (TypeError, ValueError):
        return {}
    for raw_name, raw_value in pairs:
        if isinstance(raw_value, Mapping):
            raw_value = raw_value.get("hex", raw_value.get("color", raw_value.get("value")))
        if raw_value is None:
            continue
        try:
            token = canonical_token_name(raw_name)
            snapshot[token] = Color.parse(raw_value)
        except (TypeError, ValueError, KeyError):
            continue
    return snapshot


external_token_map = external_token_snapshot


def bridge_missing_tokens(
    theme: Theme,
    *,
    source_theme: str | None = None,
) -> Theme:
    """Fill only missing tokens from legacy tokens; return ``theme`` if none."""
    if not isinstance(theme, Theme):
        raise TypeError("bridge_missing_tokens expects a Theme instance")
    snapshot = external_token_snapshot(source_theme or theme.mode)
    if not snapshot:
        return theme
    missing = {
        token: color
        for token, color in snapshot.items()
        if token not in theme.tokens
    }
    if not missing:
        return theme
    return theme.with_tokens(missing, name=theme.name, mode=theme.mode)
