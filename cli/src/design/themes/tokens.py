"""Semantic design-token vocabulary and A02 compatibility mapping.

Canonical theme token names use dotted lower-case names (``bg.canvas``,
``text.primary``, ``accent.default``).  The :func:`canonical_token_name` helper
also understands common aliases, camelCase, dashed names, and A02 design-token
naming variants (for example ``surface-canvas``, ``color.text.primary``,
``foreground`` or ``syntax.keyword``).

A02 owns ``design.tokens``.  This module never imports A02 directly so that
both packages can be developed independently; instead
:func:`map_semantic_tokens` accepts flat mappings, nested mappings, mappings of
``Color`` values, and mappings/sequences produced by token dataclasses.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Sequence

from .color import Color


@dataclass(frozen=True)
class TokenSpec:
    """Definition of one semantic theme token."""

    name: str
    group: str
    description: str
    required: bool = True


def _spec(name: str, group: str, description: str) -> TokenSpec:
    return TokenSpec(name=name, group=group, description=description)


TOKEN_SPECS: tuple[TokenSpec, ...] = (
    # Surfaces ---------------------------------------------------------
    _spec("bg.canvas", "surface", "Root application background."),
    _spec("bg.canvas-alt", "surface", "Alternate root background."),
    _spec("bg.surface", "surface", "Primary panel / card surface."),
    _spec("bg.surface-raised", "surface", "Raised panel surface."),
    _spec("bg.elevated", "surface", "Elevated / focused surface."),
    _spec("bg.inset", "surface", "Sunken or inset region."),
    _spec("bg.hover", "surface", "Hover overlay."),
    _spec("bg.active", "surface", "Active / selected overlay."),
    _spec("bg.overlay", "surface", "Modal / popover overlay."),
    _spec("bg.scrim", "surface", "Full-screen dimming scrim."),
    _spec("bg.topbar", "surface", "Top bar background."),
    _spec("bg.glass", "surface", "Translucent glass panel."),
    # Borders ----------------------------------------------------------
    _spec("border.subtle", "border", "Hairline / decorative divider."),
    _spec("border.default", "border", "Standard component border."),
    _spec("border.strong", "border", "Emphasised border."),
    _spec("border.accent", "border", "Accent-tinted border."),
    # Text -------------------------------------------------------------
    _spec("text.primary", "text", "Primary foreground text."),
    _spec("text.muted", "text", "Secondary / muted text."),
    _spec("text.subtle", "text", "Tertiary / subtle text."),
    _spec("text.inverse", "text", "Text on inverted surfaces."),
    _spec("text.on-accent", "text", "Text drawn on the accent colour."),
    _spec("text.link", "text", "Hyperlink / reference text."),
    _spec("text.disabled", "text", "Disabled control text."),
    # Accent -----------------------------------------------------------
    _spec("accent.default", "accent", "Primary brand accent."),
    _spec("accent.hover", "accent", "Accent hover state."),
    _spec("accent.pressed", "accent", "Accent pressed state."),
    _spec("accent.contrast", "accent", "Text / icon colour on accent."),
    _spec("accent.soft", "accent", "Low-emphasis accent fill."),
    _spec("accent.border", "accent", "Accent border tint."),
    _spec("accent.glow", "accent", "Accent glow / focus halo."),
    # Status -----------------------------------------------------------
    _spec("info.default", "status", "Informational signal colour."),
    _spec("info.soft", "status", "Informational soft fill."),
    _spec("info.border", "status", "Informational border."),
    _spec("success.default", "status", "Success signal colour."),
    _spec("success.soft", "status", "Success soft fill."),
    _spec("success.border", "status", "Success border."),
    _spec("warning.default", "status", "Warning signal colour."),
    _spec("warning.soft", "status", "Warning soft fill."),
    _spec("warning.border", "status", "Warning border."),
    _spec("danger.default", "status", "Danger / error signal colour."),
    _spec("danger.soft", "status", "Danger soft fill."),
    _spec("danger.border", "status", "Danger border."),
    _spec("neutral.soft", "status", "Neutral soft fill."),
    # Code / syntax ----------------------------------------------------
    _spec("code.bg", "code", "Code block background."),
    _spec("code.bg-header", "code", "Code block header background."),
    _spec("code.border", "code", "Code block border."),
    _spec("code.text", "code", "Default code text."),
    _spec("code.muted", "code", "Line numbers / muted code text."),
    _spec("code.keyword", "code", "Syntax: keyword."),
    _spec("code.string", "code", "Syntax: string / literal."),
    _spec("code.number", "code", "Syntax: numeric literal."),
    _spec("code.comment", "code", "Syntax: comment."),
    _spec("code.function", "code", "Syntax: function / callable."),
    _spec("code.type", "code", "Syntax: type / class."),
    _spec("code.operator", "code", "Syntax: operator / punctuation."),
    _spec("code.variable", "code", "Syntax: variable / identifier."),
    # Graph ------------------------------------------------------------
    _spec("graph.canvas", "graph", "Graph view canvas."),
    _spec("graph.grid", "graph", "Graph grid lines."),
    _spec("graph.edge", "graph", "Graph edge."),
    _spec("graph.edge-active", "graph", "Active graph edge."),
    _spec("graph.selection", "graph", "Graph selection halo."),
    _spec("graph.node-input", "graph", "Graph: input node."),
    _spec("graph.node-op", "graph", "Graph: operator node."),
    _spec("graph.node-weights", "graph", "Graph: weights node."),
    _spec("graph.node-attention", "graph", "Graph: attention node."),
    _spec("graph.node-activation", "graph", "Graph: activation node."),
    _spec("graph.node-output", "graph", "Graph: output node."),
    _spec("graph.node-control", "graph", "Graph: control node."),
    _spec("graph.node-const", "graph", "Graph: constant node."),
    # Interactive ------------------------------------------------------
    _spec("focus.ring", "interactive", "Keyboard focus ring."),
    _spec("selection.bg", "interactive", "Text / item selection background."),
    _spec("scrollbar.track", "interactive", "Scrollbar track."),
    _spec("scrollbar.thumb", "interactive", "Scrollbar thumb."),
    _spec("scrollbar.thumb-hover", "interactive", "Scrollbar thumb hover."),
)

TOKEN_SPECS_BY_NAME: dict[str, TokenSpec] = {spec.name: spec for spec in TOKEN_SPECS}
CANONICAL_TOKENS: tuple[str, ...] = tuple(spec.name for spec in TOKEN_SPECS)
CANONICAL_TOKEN_SET: frozenset[str] = frozenset(CANONICAL_TOKENS)
REQUIRED_TOKENS: tuple[str, ...] = tuple(
    spec.name for spec in TOKEN_SPECS if spec.required
)
TOKEN_GROUPS: dict[str, tuple[str, ...]] = {}
for _token_spec in TOKEN_SPECS:
    TOKEN_GROUPS.setdefault(_token_spec.group, ())
    TOKEN_GROUPS[_token_spec.group] = TOKEN_GROUPS[_token_spec.group] + (
        _token_spec.name,
    )


# Alias strings are normalised through the same normaliser before lookup.
TOKEN_ALIASES: dict[str, tuple[str, ...]] = {
    "bg.canvas": (
        "bg",
        "background",
        "canvas",
        "surface.canvas",
        "bg-base",
        "bg.base",
        "background.main",
    ),
    "bg.canvas-alt": ("bg.canvas2", "canvas.alt", "background.alt", "bg.alternate"),
    "bg.surface": ("surface", "panel", "card", "bg.panel", "background.surface"),
    "bg.surface-raised": (
        "surface.raised",
        "bg.raised",
        "panel.raised",
        "card.raised",
    ),
    "bg.elevated": ("elevated", "bg.elevation", "surface.elevated"),
    "bg.inset": ("inset", "bg.sunken", "surface.inset"),
    "bg.hover": ("hover", "surface.hover", "background.hover"),
    "bg.active": ("active", "surface.active", "background.active"),
    "bg.overlay": ("overlay", "modal.bg", "bg.modal"),
    "bg.scrim": ("scrim", "backdrop", "bg.backdrop"),
    "bg.topbar": ("topbar", "header.bg", "bg.header"),
    "bg.glass": ("glass", "surface.glass"),
    "border.subtle": ("border.hairline", "line.subtle", "divider"),
    "border.default": ("border", "line", "border.normal"),
    "border.strong": ("border.emphasized", "line.strong"),
    "border.accent": ("border.focus", "line.accent"),
    "text.primary": (
        "fg",
        "foreground",
        "text",
        "ink",
        "text.default",
        "text.main",
        "text.base",
        "text.normal",
    ),
    "text.muted": (
        "text.secondary",
        "muted",
        "text.dim",
        "text.muted.foreground",
    ),
    "text.subtle": (
        "text.tertiary",
        "subtle",
        "text.faint",
    ),
    "text.inverse": ("inverse", "text.on-inverse", "text.inverted"),
    "text.on-accent": (
        "text.on.primary",
        "on-accent",
        "text.accent-contrast",
        "accent.foreground",
        "text.on-accent.default",
    ),
    "text.link": ("link", "link.color", "text.url"),
    "text.disabled": ("disabled", "text.dimmed", "text.inactive"),
    "accent.default": (
        "accent",
        "primary",
        "brand",
        "accent.primary",
        "accent.normal",
        "color.accent",
    ),
    "accent.hover": ("accent.hovered", "primary.hover"),
    "accent.pressed": ("accent.active", "primary.active", "accent.press"),
    "accent.contrast": (
        "accent.fg",
        "accent.foreground",
        "on-accent",
        "text.on-accent",
    ),
    "accent.soft": ("accent.subtle", "accent.fill", "accent.muted"),
    "accent.border": ("accent.outline",),
    "accent.glow": ("accent.halo",),
    "info.default": ("info", "status.info", "info.main"),
    "info.soft": ("info.subtle", "info.fill"),
    "info.border": ("info.outline",),
    "success.default": ("success", "status.success", "ok", "success.main"),
    "success.soft": ("success.subtle", "success.fill"),
    "success.border": ("success.outline",),
    "warning.default": ("warning", "warn", "status.warning", "warning.main"),
    "warning.soft": ("warning.subtle", "warning.fill"),
    "warning.border": ("warning.outline",),
    "danger.default": (
        "danger",
        "error",
        "status.danger",
        "status.error",
        "danger.main",
    ),
    "danger.soft": ("danger.subtle", "error.soft", "danger.fill"),
    "danger.border": ("danger.outline", "error.border"),
    "neutral.soft": ("neutral", "muted.fill", "neutral.fill"),
    "code.bg": ("code.background", "syntax.bg", "code.block.bg"),
    "code.bg-header": ("code.header.bg", "syntax.header.bg"),
    "code.border": ("syntax.border",),
    "code.text": ("code.foreground", "syntax.text", "syntax.fg"),
    "code.muted": ("code.line-number", "code.lineno", "syntax.muted"),
    "code.keyword": ("syntax.keyword", "code.kw"),
    "code.string": ("syntax.string", "syntax.literal"),
    "code.number": ("syntax.number", "syntax.numeric"),
    "code.comment": ("syntax.comment",),
    "code.function": ("syntax.function", "syntax.callable"),
    "code.type": ("syntax.type", "syntax.class"),
    "code.operator": ("syntax.operator", "syntax.punctuation"),
    "code.variable": ("syntax.variable", "syntax.identifier"),
    "graph.canvas": ("graph.background", "graph.bg"),
    "graph.grid": ("graph.grid-lines",),
    "graph.edge": ("graph.link",),
    "graph.edge-active": ("graph.edge.selected", "graph.edge.highlight"),
    "graph.selection": ("graph.select", "graph.halo"),
    "graph.node-input": ("graph.node.input", "graph.input"),
    "graph.node-op": ("graph.node.op", "graph.op"),
    "graph.node-weights": ("graph.node.weights", "graph.weights"),
    "graph.node-attention": ("graph.node.attention", "graph.attention"),
    "graph.node-activation": ("graph.node.activation", "graph.activation"),
    "graph.node-output": ("graph.node.output", "graph.output"),
    "graph.node-control": ("graph.node.control", "graph.control"),
    "graph.node-const": ("graph.node.const", "graph.node.constant", "graph.const"),
    "focus.ring": ("focus", "focus-ring", "focus.outline"),
    "selection.bg": ("selection", "selection.background"),
    "scrollbar.track": ("scrollbar.background", "scrollbar.bg"),
    "scrollbar.thumb": ("scrollbar", "scrollbar.foreground"),
    "scrollbar.thumb-hover": ("scrollbar.hover", "scrollbar.active"),
}


def normalize_token_name(name: Any) -> str:
    """Normalise an arbitrary token name to dotted lower-case form."""
    text = str(name).strip()
    if not text:
        return ""
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1.\2", text)
    text = re.sub(r"([A-Za-z])([0-9])$", r"\1\2", text)
    text = text.lower()
    text = re.sub(r"[^a-z0-9]+", ".", text).strip(".")
    while True:
        for prefix in ("qwan", "qw", "semantic", "theme", "color", "colors", "token", "tokens"):
            if text.startswith(prefix + ".") and len(text) > len(prefix) + 1:
                text = text[len(prefix) + 1 :]
                break
        else:
            break
    return text


def _build_alias_lookup() -> dict[str, str]:
    lookup: dict[str, str] = {}
    for canonical in CANONICAL_TOKENS:
        lookup[normalize_token_name(canonical)] = canonical
    for canonical, aliases in TOKEN_ALIASES.items():
        for alias in aliases:
            key = normalize_token_name(alias)
            if key:
                lookup.setdefault(key, canonical)
    # Common suffix normalisations used by A02-style token trees.
    extra = {
        "surface.canvas": "bg.canvas",
        "surface.default": "bg.surface",
        "status.info.default": "info.default",
        "status.success.default": "success.default",
        "status.warning.default": "warning.default",
        "status.danger.default": "danger.default",
        "status.neutral.soft": "neutral.soft",
    }
    for alias, canonical in extra.items():
        lookup.setdefault(normalize_token_name(alias), canonical)
    return lookup


_ALIAS_LOOKUP: dict[str, str] = _build_alias_lookup()


def canonical_token_name(name: Any, *, allow_unknown: bool = True) -> str:
    """Resolve a token name/alias to its canonical dotted name.

    Unknown names are returned in normalised dotted form when
    ``allow_unknown`` is true, otherwise a :class:`KeyError` is raised.
    """
    key = normalize_token_name(name)
    if key in _ALIAS_LOOKUP:
        return _ALIAS_LOOKUP[key]
    if allow_unknown:
        if not key:
            raise ValueError("token name must not be empty")
        return key
    raise KeyError(f"unknown design token: {name!r}")


def is_known_token(name: Any) -> bool:
    return normalize_token_name(name) in _ALIAS_LOOKUP


def token_aliases() -> dict[str, tuple[str, ...]]:
    """Return a copy of the canonical-token -> aliases mapping."""
    return {key: tuple(value) for key, value in TOKEN_ALIASES.items()}


def token_group(name: Any) -> str | None:
    canonical = canonical_token_name(name, allow_unknown=False) if is_known_token(name) else None
    if canonical is None:
        return None
    spec = TOKEN_SPECS_BY_NAME.get(canonical)
    return spec.group if spec is not None else None


def _flatten_mapping(mapping: Mapping[str, Any], prefix: str = "") -> list[tuple[str, Any]]:
    items: list[tuple[str, Any]] = []
    for raw_key, value in mapping.items():
        key = str(raw_key)
        full = f"{prefix}.{key}" if prefix else key
        if isinstance(value, Mapping):
            items.extend(_flatten_mapping(value, full))
        else:
            items.append((full, value))
    return items


def extract_token_mapping(source: Any) -> list[tuple[str, Any]]:
    """Extract ``(name, value)`` pairs from token-like objects or mappings.

    Supports flat mappings, nested mappings, objects exposing ``.tokens`` or
    ``.semantic``, sequences of mappings with ``name``/``value`` keys, and
    sequences of dataclass-like objects with ``name``/``token``/``key`` and
    ``value``/``color`` attributes.
    """
    if source is None:
        return []
    if isinstance(source, Mapping):
        # A wrapper object such as a tokens container: prefer its token map.
        for wrapper_key in ("tokens", "semantic", "semantic_colors", "colors"):
            if wrapper_key in source and isinstance(source[wrapper_key], Mapping):
                if len(source) == 1 or wrapper_key == "tokens":
                    return extract_token_mapping(source[wrapper_key])
        return _flatten_mapping(source)
    for attr in ("tokens", "semantic", "semantic_colors", "colors"):
        candidate = getattr(source, attr, None)
        if isinstance(candidate, Mapping):
            return extract_token_mapping(candidate)
    if isinstance(source, (list, tuple)):
        items: list[tuple[str, Any]] = []
        for entry in source:
            if isinstance(entry, Mapping):
                name = entry.get("name", entry.get("token", entry.get("key")))
                if name is None:
                    items.extend(_flatten_mapping(entry))
                    continue
                value = entry.get("value", entry.get("color"))
                items.append((str(name), value))
            elif isinstance(entry, (tuple, list)) and len(entry) == 2:
                items.append((str(entry[0]), entry[1]))
            else:
                name = None
                for attr in ("name", "token", "key"):
                    if hasattr(entry, attr):
                        name = getattr(entry, attr)
                        break
                value = None
                for attr in ("value", "color", "hex"):
                    if hasattr(entry, attr):
                        value = getattr(entry, attr)
                        break
                if name is not None and value is not None:
                    items.append((str(name), value))
        return items
    raise TypeError(f"cannot extract tokens from {type(source).__name__}")


def map_semantic_tokens(
    source: Any,
    *,
    strict: bool = False,
    unknown: str = "keep",
) -> dict[str, Color]:
    """Map A02-style semantic token data onto canonical theme tokens.

    ``unknown`` controls what happens to names that are not part of the
    canonical vocabulary: ``"keep"`` preserves them under their normalised
    name, ``"drop"`` ignores them, and ``"error"`` raises ``ValueError``.
    """
    mapped: dict[str, Color] = {}
    for raw_name, raw_value in extract_token_mapping(source):
        normalised = normalize_token_name(raw_name)
        known = normalised in _ALIAS_LOOKUP
        if not known:
            if unknown == "drop":
                continue
            if unknown == "error" or strict:
                raise ValueError(f"unknown semantic token: {raw_name!r}")
            canonical = normalised
        else:
            canonical = _ALIAS_LOOKUP[normalised]
        if raw_value is None:
            raise ValueError(f"token {raw_name!r} has no value")
        try:
            color = Color.parse(raw_value)
        except (ValueError, TypeError) as exc:
            raise ValueError(f"token {canonical!r} has invalid colour {raw_value!r}: {exc}") from exc
        mapped[canonical] = color
    return mapped


__all__ = [
    "TokenSpec",
    "TOKEN_SPECS",
    "TOKEN_SPECS_BY_NAME",
    "CANONICAL_TOKENS",
    "CANONICAL_TOKEN_SET",
    "REQUIRED_TOKENS",
    "TOKEN_GROUPS",
    "TOKEN_ALIASES",
    "normalize_token_name",
    "canonical_token_name",
    "is_known_token",
    "token_aliases",
    "token_group",
    "extract_token_mapping",
    "map_semantic_tokens",
]
