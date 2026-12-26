"""Semantic token vocabulary and default glyph/motion/gradient metadata.

This module is dependency-free.  It defines the canonical token names used by
the Studio theme system, a permissive alias/normalisation layer for legacy and
A02/A07 token spellings, and the default glyph, duration and gradient tables.

Token names are dotted lower-case identifiers with optional hyphenated
segments (``bg.canvas-alt``, ``text.primary``, ``accent.default``).  Built-in
themes always define the complete canonical vocabulary; custom themes may
override a subset and inherit the remainder from a base theme.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

__all__ = [
    "TokenSpec",
    "TOKEN_SPECS",
    "TOKEN_SPECS_BY_NAME",
    "CANONICAL_TOKENS",
    "CANONICAL_TOKEN_SET",
    "REQUIRED_TOKENS",
    "TOKEN_GROUPS",
    "TOKEN_ALIASES",
    "DEFAULT_UNICODE_GLYPHS",
    "DEFAULT_ASCII_GLYPHS",
    "DEFAULT_DURATIONS_MS",
    "DEFAULT_GRADIENT_STOPS",
    "NON_ANIMATED_DURATIONS",
    "normalize_token_name",
    "canonical_token_name",
    "is_known_token",
    "token_aliases",
    "token_group",
    "extract_token_mapping",
    "flatten_token_mapping",
    "map_token_mapping",
]


@dataclass(frozen=True)
class TokenSpec:
    """Definition of one semantic colour token."""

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
    _spec("bg.elevated", "surface", "Elevated / modal surface."),
    _spec("bg.inset", "surface", "Sunken or inset region."),
    _spec("bg.hover", "surface", "Hover overlay."),
    _spec("bg.active", "surface", "Active / selected overlay."),
    _spec("bg.overlay", "surface", "Modal / popover scrim overlay."),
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
    _spec("neutral.default", "status", "Neutral / idle status text."),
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
    # Graph / viz ------------------------------------------------------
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
    TOKEN_GROUPS[_token_spec.group] = TOKEN_GROUPS.get(_token_spec.group, ()) + (
        _token_spec.name,
    )
del _token_spec

# Canonical token -> accepted aliases (normalised through the same helper).
TOKEN_ALIASES: dict[str, tuple[str, ...]] = {
    "bg.canvas": (
        "bg",
        "background",
        "canvas",
        "surface.canvas",
        "bg.base",
        "background.main",
    ),
    "bg.canvas-alt": (
        "bg.canvas2",
        "canvas.alt",
        "background.alt",
        "background-alt",
        "bg.alternate",
        "bg.canvas.alt",
        "bg.canvas_alt",
    ),
    "bg.surface": (
        "surface",
        "panel",
        "card",
        "bg.panel",
        "background.surface",
        "surface.default",
    ),
    "bg.surface-raised": (
        "surface.raised",
        "bg.raised",
        "panel.raised",
        "card.raised",
        "raised",
    ),
    "bg.elevated": ("elevated", "bg.elevation", "surface.elevated"),
    "bg.inset": ("inset", "bg.sunken", "surface.inset"),
    "bg.hover": ("hover", "surface.hover", "background.hover"),
    "bg.active": ("active", "surface.active", "background.active"),
    "bg.overlay": ("overlay", "modal.bg", "bg.modal"),
    "bg.scrim": ("scrim", "backdrop", "bg.backdrop"),
    "bg.topbar": ("topbar", "header.bg", "bg.header", "topbar.bg"),
    "bg.glass": ("glass", "surface.glass"),
    "border.subtle": ("border.hairline", "line.subtle", "divider", "border.subtle.line"),
    "border.default": ("border", "line", "border.normal"),
    "border.strong": ("border.emphasized", "line.strong", "border.emphasis"),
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
        "secondary",
    ),
    "text.subtle": ("text.tertiary", "subtle", "text.faint"),
    "text.inverse": ("inverse", "text.on-inverse", "text.inverted"),
    "text.on-accent": (
        "on-accent",
        "text.on.primary",
        "text.accent-contrast",
        "accent.foreground",
        "text.on-accent.default",
        "on_accent",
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
    "accent.hover": ("accent.hovered", "primary.hover", "accent-hover"),
    "accent.pressed": ("accent.active", "primary.active", "accent.press", "accent-pressed"),
    "accent.contrast": (
        "accent.fg",
        "accent-on",
        "accent.contrast.foreground",
        "primary.contrast",
    ),
    "accent.soft": ("accent.subtle", "accent.fill", "accent.muted", "accent-soft"),
    "accent.border": ("accent.outline", "accent-border"),
    "accent.glow": ("accent.halo", "accent-glow"),
    "info.default": ("info", "status.info", "info.main"),
    "info.soft": ("info.subtle", "info.fill", "info-soft"),
    "info.border": ("info.outline", "info-border"),
    "success.default": ("success", "status.success", "ok", "success.main"),
    "success.soft": ("success.subtle", "success.fill", "success-soft"),
    "success.border": ("success.outline", "success-border"),
    "warning.default": ("warning", "warn", "status.warning", "warning.main"),
    "warning.soft": ("warning.subtle", "warning.fill", "warning-soft"),
    "warning.border": ("warning.outline", "warning-border"),
    "danger.default": (
        "danger",
        "error",
        "status.danger",
        "status.error",
        "danger.main",
        "error.default",
    ),
    "danger.soft": ("danger.subtle", "error.soft", "danger.fill", "error-soft", "danger-soft"),
    "danger.border": ("danger.outline", "error.border", "danger-border", "error-border"),
    "neutral.default": ("neutral", "status.neutral", "neutral.main"),
    "neutral.soft": ("neutral.subtle", "neutral.fill", "muted.fill", "neutral-soft"),
    "code.bg": ("code.background", "syntax.bg", "code.block.bg"),
    "code.bg-header": ("code.header", "code.header.bg", "syntax.header.bg"),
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
    "graph.grid": ("graph.grid-lines", "viz.grid"),
    "graph.edge": ("graph.link",),
    "graph.edge-active": ("graph.edge.selected", "graph.edge.highlight"),
    "graph.selection": ("graph.select", "graph.halo"),
    "graph.node-input": ("graph.node.input", "graph.input", "viz.input"),
    "graph.node-op": ("graph.node.op", "graph.op", "viz.op", "viz.series2"),
    "graph.node-weights": ("graph.node.weights", "graph.weights", "viz.weights"),
    "graph.node-attention": ("graph.node.attention", "graph.attention", "viz.attention"),
    "graph.node-activation": (
        "graph.node.activation",
        "graph.activation",
        "viz.activation",
    ),
    "graph.node-output": ("graph.node.output", "graph.output", "viz.output"),
    "graph.node-control": ("graph.node.control", "graph.control", "viz.control"),
    "graph.node-const": ("graph.node.const", "graph.node.constant", "graph.const", "viz.const"),
    "focus.ring": ("focus", "focus-ring", "focus.outline"),
    "selection.bg": ("selection", "selection.background", "selection-bg"),
    "scrollbar.track": ("scrollbar.background", "scrollbar.bg"),
    "scrollbar.thumb": ("scrollbar", "scrollbar.foreground"),
    "scrollbar.thumb-hover": ("scrollbar.hover", "scrollbar.active"),
}

_PREFIXES: tuple[str, ...] = (
    "qwan",
    "qw",
    "semantic",
    "theme",
    "color",
    "colors",
    "token",
    "tokens",
)


def normalize_token_name(name: Any) -> str:
    """Normalise an arbitrary token name to dotted lower-case form."""
    text = str(name).strip()
    if not text:
        return ""
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1.\2", text)
    text = text.lower()
    text = text.replace("_", "-")
    text = re.sub(r"[^a-z0-9.\-]+", ".", text)
    text = re.sub(r"\.+", ".", text).strip(".")
    while True:
        for prefix in _PREFIXES:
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
    extra = {
        "surface.canvas": "bg.canvas",
        "surface.default": "bg.surface",
        "status.info.default": "info.default",
        "status.success.default": "success.default",
        "status.warning.default": "warning.default",
        "status.danger.default": "danger.default",
        "status.neutral.default": "neutral.default",
        "status.neutral.soft": "neutral.soft",
        "accent.default": "accent.default",
        "text.on.accent": "text.on-accent",
        "graph.node.const": "graph.node-const",
    }
    for alias, canonical in extra.items():
        lookup.setdefault(normalize_token_name(alias), canonical)
    # Handle the alternate spelling "bg.canvas-alt" from underscore input
    # (normalisation already produces it, but keep explicit for safety).
    lookup.setdefault("bg.canvas-alt", "bg.canvas-alt")
    return lookup


_ALIAS_LOOKUP: dict[str, str] = _build_alias_lookup()


def canonical_token_name(name: Any, *, allow_unknown: bool = True) -> str:
    """Resolve a token name/alias to its canonical dotted name.

    Unknown names are returned in normalised form when ``allow_unknown`` is
    true, otherwise :class:`KeyError` is raised.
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
    """Return true if ``name`` maps to a canonical token."""
    try:
        return normalize_token_name(name) in _ALIAS_LOOKUP
    except (TypeError, ValueError):
        return False


def token_aliases() -> dict[str, tuple[str, ...]]:
    """Return a copy of the canonical-token -> aliases mapping."""
    return {key: tuple(value) for key, value in TOKEN_ALIASES.items()}


def token_group(name: Any) -> str | None:
    """Return the semantic group for a token name, or ``None``."""
    if not is_known_token(name):
        return None
    canonical = canonical_token_name(name)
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
    """Extract ``(name, value)`` pairs from token-like mappings or objects."""
    if source is None:
        return []
    if isinstance(source, Mapping):
        for wrapper_key in ("tokens", "palette", "semantic", "semantic_colors", "colors"):
            if wrapper_key in source and isinstance(source[wrapper_key], Mapping):
                if len(source) == 1 or wrapper_key in ("tokens", "palette"):
                    return extract_token_mapping(source[wrapper_key])
        return _flatten_mapping(source)
    for attr in ("tokens", "palette", "semantic", "semantic_colors", "colors"):
        candidate = getattr(source, attr, None)
        if isinstance(candidate, Mapping):
            return extract_token_mapping(candidate)
    if isinstance(source, Sequence) and not isinstance(source, (str, bytes, bytearray)):
        items: list[tuple[str, Any]] = []
        for entry in source:
            if isinstance(entry, Mapping):
                name = entry.get("name", entry.get("token", entry.get("key")))
                if name is None:
                    items.extend(_flatten_mapping(entry))
                    continue
                value = entry.get("value", entry.get("color", entry.get("hex")))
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


flatten_token_mapping = extract_token_mapping


def map_token_mapping(
    source: Any,
    *,
    unknown: str = "keep",
) -> dict[str, Any]:
    """Map a token source onto canonical names, preserving raw values.

    ``unknown`` is ``"keep"`` (normalise and keep), ``"ignore"`` (drop), or
    ``"error"`` (raise :class:`ValueError`).
    """
    if unknown not in ("keep", "ignore", "error"):
        raise ValueError(f"unknown token policy: {unknown!r}")
    mapped: dict[str, Any] = {}
    for raw_name, raw_value in extract_token_mapping(source):
        if raw_value is None:
            raise ValueError(f"token {raw_name!r} has no value")
        if is_known_token(raw_name):
            canonical = canonical_token_name(raw_name)
        else:
            if unknown == "ignore":
                continue
            if unknown == "error":
                raise ValueError(f"unknown semantic token: {raw_name!r}")
            canonical = normalize_token_name(raw_name)
            if not canonical:
                raise ValueError(f"invalid token name: {raw_name!r}")
        mapped[canonical] = raw_value
    return mapped


# ---------------------------------------------------------------------------
# Glyph catalogue (Unicode + ASCII structural/icon fallbacks)
# ---------------------------------------------------------------------------

DEFAULT_UNICODE_GLYPHS: dict[str, str] = {
    "brand": "◆",
    "success": "✓",
    "error": "✕",
    "warning": "▲",
    "warning_small": "!",
    "info": "i",
    "running": "●",
    "queued": "○",
    "idle": "•",
    "cancelled": "⊘",
    "skipped": "–",
    "selected": "›",
    "selected_bar": "▌",
    "collapsed": "▸",
    "expanded": "▾",
    "separator": "›",
    "tree_branch": "├─",
    "tree_last": "└─",
    "tree_vertical": "│",
    "spinner": "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏",
    "arrow_up": "↑",
    "arrow_down": "↓",
    "arrow_right": "→",
    "enter": "⏎",
    "bullet": "•",
    "ellipsis": "…",
    "caret": "›",
    "external": "↗",
    "rule_heavy": "━",
    "rule_light": "─",
    "progress_fill": "━",
    "progress_track": "─",
    "box_tl": "╭",
    "box_tr": "╮",
    "box_bl": "╰",
    "box_br": "╯",
    "box_h": "─",
    "box_v": "│",
    "tab_underline": "^^",
}

DEFAULT_ASCII_GLYPHS: dict[str, str] = {
    "brand": "*",
    "success": "+",
    "error": "x",
    "warning": "!",
    "warning_small": "!",
    "info": "i",
    "running": "*",
    "queued": "o",
    "idle": ".",
    "cancelled": "-",
    "skipped": "-",
    "selected": ">",
    "selected_bar": ">",
    "collapsed": ">",
    "expanded": "v",
    "separator": ">",
    "tree_branch": "|--",
    "tree_last": "\\--",
    "tree_vertical": "|",
    "spinner": "|/-\\",
    "arrow_up": "^",
    "arrow_down": "v",
    "arrow_right": "->",
    "enter": "Enter",
    "bullet": "-",
    "ellipsis": "...",
    "caret": ">",
    "external": "[open]",
    "rule_heavy": "=",
    "rule_light": "-",
    "progress_fill": "#",
    "progress_track": "-",
    "box_tl": "+",
    "box_tr": "+",
    "box_bl": "+",
    "box_br": "+",
    "box_h": "-",
    "box_v": "|",
    "tab_underline": "^^^^",
}

# ---------------------------------------------------------------------------
# Motion durations (ms) from the shared studio/CLI motion contract
# ---------------------------------------------------------------------------

DEFAULT_DURATIONS_MS: dict[str, int] = {
    "instant": 60,
    "fast": 120,
    "base": 180,
    "slow": 280,
    "slower": 450,
    "focus": 60,
    "panel_slide": 180,
    "modal_open": 160,
    "modal_close": 100,
    "palette_open": 120,
    "palette_close": 60,
    "toast_enter": 160,
    "toast_exit": 160,
    "toast_dwell": 4000,
    "error_toast_dwell": 0,
    "signal_loop": 1200,
    "spinner_frame": 100,
    "progress_refresh": 100,
    "stream_coalesce": 33,
    "tree_toggle": 120,
}

#: Durations that represent content dwell, not motion; reduced motion leaves
#: these untouched.
NON_ANIMATED_DURATIONS: frozenset[str] = frozenset({"toast_dwell", "error_toast_dwell"})

#: Default gradient stop token names (resolved against a theme's tokens).
DEFAULT_GRADIENT_STOPS: dict[str, tuple[str, ...]] = {
    "signal": ("accent.default", "info.default", "graph.node-op"),
    "progress": ("accent.default", "info.default"),
}
