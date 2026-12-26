"""Colour and glyph resolution for toast rendering.

The shell design system (``design.tokens`` / ``design.glyphs`` /
``design.motion``) may or may not be present in a given checkout.  This
module resolves values through an injectable :class:`ToastTokenResolver` and
makes a best-effort lookup against the design modules, falling back to the
neutral defaults below.  No renderer hardcodes colours or glyphs directly;
everything flows through this resolver.
"""

from __future__ import annotations

import os
import threading
from dataclasses import dataclass
from typing import Any, Callable, Mapping

from .severity import Severity


@dataclass(frozen=True)
class SeverityStyle:
    """Resolved visual style for one severity level."""

    severity: Severity
    color: str
    background: str
    border: str
    glyph: str
    label: str


_FALLBACK_COLORS: dict[Severity, tuple[str, str, str]] = {
    Severity.DEBUG: ("#8b949e", "#161b22", "#484f58"),
    Severity.INFO: ("#58a6ff", "#0d1b2a", "#1f6feb"),
    Severity.SUCCESS: ("#3fb950", "#0f2417", "#238636"),
    Severity.WARN: ("#d29922", "#2b2100", "#9e6a03"),
    Severity.ERROR: ("#f85149", "#2d0f0e", "#da3633"),
}

_FALLBACK_GLYPHS: dict[Severity, str] = {
    Severity.DEBUG: "•",
    Severity.INFO: "ℹ",
    Severity.SUCCESS: "✓",
    Severity.WARN: "⚠",
    Severity.ERROR: "✕",
}

_ASCII_GLYPHS: dict[Severity, str] = {
    Severity.DEBUG: ".",
    Severity.INFO: "i",
    Severity.SUCCESS: "+",
    Severity.WARN: "!",
    Severity.ERROR: "x",
}

_TOKEN_CANDIDATES: dict[str, tuple[str, ...]] = {
    "color": (
        "toast.{sev}.fg",
        "toast.{sev}.color",
        "shell.toast.{sev}.fg",
        "color.toast.{sev}",
        "color.status.{sev}",
        "colors.toast.{sev}",
        "status.{sev}",
    ),
    "background": (
        "toast.{sev}.bg",
        "toast.{sev}.background",
        "shell.toast.{sev}.bg",
        "color.toast.{sev}.bg",
        "color.status.{sev}.bg",
        "colors.toast.{sev}.bg",
    ),
    "border": (
        "toast.{sev}.border",
        "shell.toast.{sev}.border",
        "color.toast.{sev}.border",
        "color.border.{sev}",
        "colors.toast.{sev}.border",
    ),
    "glyph": (
        "toast.{sev}.glyph",
        "toast.glyph.{sev}",
        "shell.toast.{sev}.glyph",
        "glyph.toast.{sev}",
        "glyph.status.{sev}",
        "glyphs.toast.{sev}",
        "status.{sev}.glyph",
    ),
}


def _lookup_design_value(kind: str, severity: Severity) -> str | None:
    """Best-effort lookup of a design token without requiring the package."""

    candidates = [
        pattern.format(sev=severity.value) for pattern in _TOKEN_CANDIDATES[kind]
    ]
    if kind == "glyph":
        module_names = ("design.glyphs",)
    else:
        module_names = ("design.tokens", "design.theme")
    for module_name in module_names:
        try:
            module = __import__(module_name, fromlist=["*"])
        except Exception:
            continue
        for candidate in candidates:
            value = _lookup_in_module(module, candidate)
            if isinstance(value, str) and value:
                return value
    return None


def _lookup_in_module(module: Any, path: str) -> Any:
    for func_name in ("get_token", "resolve_token", "resolve", "token", "get"):
        func = getattr(module, func_name, None)
        if not callable(func):
            continue
        try:
            value = func(path)
        except Exception:
            continue
        if value is not None:
            if isinstance(value, str):
                if value:
                    return value
            else:
                # Token objects often expose ``value`` or ``hex``.
                for attr in ("value", "hex", "color"):
                    inner = getattr(value, attr, None)
                    if isinstance(inner, str) and inner:
                        return inner
    for mapping_name in ("TOKENS", "tokens", "COLORS", "GLYPHS", "palette"):
        mapping = getattr(module, mapping_name, None)
        if isinstance(mapping, Mapping):
            if path in mapping:
                value = mapping[path]
                if isinstance(value, str) and value:
                    return value
            # Also try nested dicts split on dots.
            node: Any = mapping
            found = True
            for part in path.split("."):
                if isinstance(node, Mapping) and part in node:
                    node = node[part]
                else:
                    found = False
                    break
            if found and isinstance(node, str) and node:
                return node
    # Some glyph tables map severity names directly.
    glyph_value = _glyph_table_lookup(module, path)
    if glyph_value:
        return glyph_value
    return None


def _glyph_table_lookup(module: Any, path: str) -> str | None:
    """Look up glyphs from flat ``NAME -> glyph`` tables with suffix match."""

    for mapping_name in ("GLYPHS", "glyphs", "GLYPH"):
        mapping = getattr(module, mapping_name, None)
        if not isinstance(mapping, Mapping):
            continue
        normalized = path.replace(".", "_").upper()
        for key, value in mapping.items():
            if not isinstance(value, str) or not value:
                continue
            key_norm = str(key).replace(".", "_").replace("-", "_").upper()
            if key_norm in normalized or normalized.endswith(key_norm):
                return value
    return None


def ascii_mode_enabled(override: bool | None = None) -> bool:
    """Detect whether ASCII-only glyphs should be used."""

    if override is not None:
        return bool(override)
    for var in ("QWAN_ASCII_GLYPHS", "QWAN_ASCII"):
        value = os.environ.get(var)
        if value is not None:
            return value.strip().lower() not in ("", "0", "false", "no", "off")
    term = os.environ.get("TERM", "")
    if term.strip().lower() in ("dumb", "unknown"):
        return True
    encoding = (os.environ.get("PYTHONIOENCODING") or "").lower()
    if "ascii" in encoding:
        return True
    return False


class ToastTokenResolver:
    """Resolve severity styles and glyphs.

    ``overrides`` is a mapping of dotted token paths (for example
    ``"toast.info.color"``) to concrete values.  A custom ``token_lookup``
    callable ``(kind, severity) -> str | None`` can be supplied for full
    control; when omitted the resolver falls back to design-module lookups and
    then to built-in defaults.
    """

    def __init__(
        self,
        overrides: Mapping[str, str] | None = None,
        *,
        token_lookup: Callable[[str, Severity], str | None] | None = None,
        ascii_glyphs: bool | None = None,
        use_design_modules: bool = True,
    ) -> None:
        self._overrides = dict(overrides or {})
        self._token_lookup = token_lookup
        self._ascii_override = ascii_glyphs
        self._use_design = use_design_modules

    def _raw_lookup(self, kind: str, severity: Severity) -> str | None:
        for pattern in _TOKEN_CANDIDATES[kind]:
            key = pattern.format(sev=severity.value)
            if key in self._overrides:
                value = self._overrides[key]
                if isinstance(value, str) and value:
                    return value
        if self._token_lookup is not None:
            try:
                value = self._token_lookup(kind, severity)
            except Exception:
                value = None
            if isinstance(value, str) and value:
                return value
        if self._use_design:
            return _lookup_design_value(kind, severity)
        return None

    def glyph(self, severity: Severity | str, *, ascii_only: bool | None = None) -> str:
        level = Severity.coerce(severity)
        if ascii_mode_enabled(self._ascii_override if ascii_only is None else ascii_only):
            return _ASCII_GLYPHS[level]
        value = self._raw_lookup("glyph", level)
        return value or _FALLBACK_GLYPHS[level]

    def style(
        self,
        severity: Severity | str,
        *,
        ascii_only: bool | None = None,
    ) -> SeverityStyle:
        level = Severity.coerce(severity)
        fallback_color, fallback_bg, fallback_border = _FALLBACK_COLORS[level]
        color = self._raw_lookup("color", level) or fallback_color
        background = self._raw_lookup("background", level) or fallback_bg
        border = self._raw_lookup("border", level) or fallback_border
        glyph = self.glyph(level, ascii_only=ascii_only)
        return SeverityStyle(
            severity=level,
            color=color,
            background=background,
            border=border,
            glyph=glyph,
            label=level.label,
        )

    def palette(self, *, ascii_only: bool | None = None) -> dict[Severity, SeverityStyle]:
        return {
            severity: self.style(severity, ascii_only=ascii_only)
            for severity in Severity
        }


_DEFAULT_RESOLVER = ToastTokenResolver()
_RESOLVER_LOCK = threading.RLock()


def get_token_resolver() -> ToastTokenResolver:
    """Return the process-wide default resolver."""

    with _RESOLVER_LOCK:
        return _DEFAULT_RESOLVER


def set_token_resolver(resolver: ToastTokenResolver | None) -> ToastTokenResolver:
    """Install a process-wide resolver and return the previous one.

    Passing ``None`` restores a fresh built-in resolver.
    """

    global _DEFAULT_RESOLVER
    with _RESOLVER_LOCK:
        previous = _DEFAULT_RESOLVER
        _DEFAULT_RESOLVER = resolver if resolver is not None else ToastTokenResolver()
        return previous


__all__ = [
    "SeverityStyle",
    "ToastTokenResolver",
    "ascii_mode_enabled",
    "get_token_resolver",
    "set_token_resolver",
]
