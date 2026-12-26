"""Design-token, glyph and motion adapters for the palette.

The Run 2 design packages (``design.tokens``, ``design.glyphs``,
``design.motion``, ``design.themes``) may or may not be available depending on
which layers are installed. Every import here is defensive and falls back to a
self-contained palette theme so the palette always works standalone.
"""

from __future__ import annotations

import importlib
import os
import sys
import threading
from dataclasses import dataclass, field, replace
from typing import Any, Mapping, Sequence

__all__ = [
    "PaletteTheme",
    "MotionConfig",
    "resolve_theme",
    "get_active_theme",
    "resolve_motion",
    "supports_unicode",
    "clear_caches",
]

_LOCK = threading.RLock()
_THEME_CACHE: dict[str, "PaletteTheme"] = {}


@dataclass(frozen=True)
class PaletteTheme:
    name: str = "qwan-dark"
    background: str = "#0d1117"
    surface: str = "#161b22"
    surface_alt: str = "#1f2630"
    border: str = "#30363d"
    border_focus: str = "#58a6ff"
    text: str = "#e6edf3"
    muted: str = "#8b949e"
    accent: str = "#58a6ff"
    accent_text: str = "#0d1117"
    success: str = "#3fb950"
    warning: str = "#d29922"
    danger: str = "#f85149"
    highlight_bg: str = "#f2cc60"
    highlight_fg: str = "#0d1117"
    selection_bg: str = "#1f6feb"
    selection_fg: str = "#ffffff"
    preview_bg: str = "#0f151c"
    badge_bg: str = "#21262d"
    match_bg: str = "#264f78"
    match_fg: str = "#ffffff"
    dim_overlay: str = "#000000"
    glyphs: Mapping[str, str] = field(default_factory=dict)

    def glyph(self, key: str, fallback: str = "") -> str:
        value = self.glyphs.get(key)
        if value:
            return value
        return _DEFAULT_GLYPHS.get(key, fallback)

    def with_glyphs(self, glyphs: Mapping[str, str]) -> "PaletteTheme":
        merged = dict(_DEFAULT_GLYPHS)
        merged.update(self.glyphs)
        merged.update({str(k): str(v) for k, v in glyphs.items() if v})
        return replace(self, glyphs=merged)

    def as_dict(self) -> dict[str, Any]:
        data = {
            field_name: getattr(self, field_name)
            for field_name in self.__dataclass_fields__
            if field_name not in {"glyphs"}
        }
        data["glyphs"] = dict(self.glyphs or _DEFAULT_GLYPHS)
        return data

    def textual_css(self) -> str:
        return f"""
ModalScreen {{
    align: center middle;
    background: rgba(0, 0, 0, 0.58);
}}
#palette-dialog {{
    width: 92%;
    max-width: 112;
    height: 84%;
    max-height: 34;
    min-height: 16;
    background: {self.surface};
    color: {self.text};
    border: round {self.border};
    padding: 0 1;
}}
#palette-dialog.palette-focused {{
    border: round {self.border_focus};
}}
#palette-header {{
    height: 1;
    color: {self.accent};
    text-style: bold;
    padding: 0 1;
}}
#palette-input {{
    height: 3;
    background: {self.surface_alt};
    color: {self.text};
    border: round {self.border};
    padding: 0 1;
    margin: 0 0 0 0;
}}
#palette-input:focus {{
    border: round {self.border_focus};
    background: {self.background};
}}
#palette-categories {{
    height: 1;
    color: {self.muted};
    padding: 0 1;
}}
#palette-body {{
    height: 1fr;
    min-height: 8;
}}
#palette-results {{
    width: 62%;
    height: 100%;
    background: {self.background};
    color: {self.text};
    border: round {self.border};
    padding: 0 1;
    overflow-y: auto;
}}
#palette-preview {{
    width: 38%;
    height: 100%;
    background: {self.preview_bg};
    color: {self.text};
    border: round {self.border};
    padding: 0 1;
    margin-left: 1;
    overflow-y: auto;
}}
#palette-preview.preview-hidden {{
    display: none;
}}
#palette-footer {{
    height: 1;
    color: {self.muted};
    padding: 0 1;
}}
#palette-status {{
    height: 1;
    color: {self.muted};
    padding: 0 1;
}}
#palette-confirm {{
    height: 1;
    color: {self.warning};
    text-style: bold;
    padding: 0 1;
}}
.palette-danger {{
    color: {self.danger};
    text-style: bold;
}}
.palette-success {{
    color: {self.success};
}}
.palette-muted {{
    color: {self.muted};
}}
.palette-accent {{
    color: {self.accent};
    text-style: bold;
}}
"""


_DEFAULT_GLYPHS: dict[str, str] = {
    "pointer": "▸",
    "pointer_empty": " ",
    "search": "⌕",
    "preview": "◈",
    "category": "▸",
    "tag": "#",
    "separator": " · ",
    "close": "✕",
    "warning": "!",
    "enter": "⏎",
    "arrows": "↑↓",
    "tab": "⇥",
    "dot": "•",
    "check": "✓",
    "empty": "∅",
    "recent": "◷",
    "plugin": "◆",
    "key": "⌘",
    "danger": "⚠",
    "match": "•",
    "spinner": ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏"),
    "ellipsis": "…",
}

_ASCII_GLYPHS: dict[str, str] = {
    "pointer": ">",
    "pointer_empty": " ",
    "search": "/",
    "preview": "i",
    "category": ">",
    "tag": "#",
    "separator": " | ",
    "close": "x",
    "warning": "!",
    "enter": "Enter",
    "arrows": "^v",
    "tab": "Tab",
    "dot": "-",
    "check": "ok",
    "empty": "(none)",
    "recent": "*",
    "plugin": "+",
    "key": "Key",
    "danger": "!",
    "match": "*",
    "spinner": ("|", "/", "-", "\\"),
    "ellipsis": "...",
}

# Candidate token keys per theme slot (checked in order, exact then suffix).
_TOKEN_CANDIDATES: dict[str, tuple[str, ...]] = {
    "background": ("color.bg", "color.background", "background", "bg", "surface.canvas", "surface.base", "semantic.background", "background.base", "canvas"),
    "surface": ("color.surface", "surface", "surface.default", "surface.primary", "semantic.surface", "bg.surface", "panel.background"),
    "surface_alt": ("color.surface.alt", "surface.alt", "surface.elevated", "surface.secondary", "surface.raised", "panel.background.alt"),
    "border": ("color.border", "border", "border.default", "border.subtle", "semantic.border", "outline"),
    "border_focus": ("color.border.focus", "border.focus", "border.active", "focus", "accent", "color.accent", "semantic.focus"),
    "text": ("color.text", "text", "text.primary", "foreground", "fg", "semantic.text", "content.text"),
    "muted": ("color.text.muted", "text.muted", "text.secondary", "muted", "fg.muted", "subtle", "semantic.muted"),
    "accent": ("color.accent", "accent", "accent.primary", "brand", "primary", "semantic.accent"),
    "accent_text": ("color.accent.text", "accent.text", "accent.contrast", "on.accent", "text.on_accent", "primary.contrast"),
    "success": ("color.success", "success", "semantic.success", "status.success", "green"),
    "warning": ("color.warning", "warning", "semantic.warning", "status.warning", "yellow"),
    "danger": ("color.danger", "danger", "color.error", "error", "semantic.danger", "semantic.error", "status.error", "red"),
    "highlight_bg": ("color.highlight", "highlight", "highlight.bg", "match.bg", "search.highlight", "yellow"),
    "highlight_fg": ("color.highlight.text", "highlight.fg", "highlight.text", "match.fg", "on.highlight"),
    "selection_bg": ("color.selection", "selection", "selection.bg", "list.selection", "accent.muted", "primary"),
    "selection_fg": ("color.selection.text", "selection.fg", "selection.text", "on.selection", "list.selection.text"),
    "preview_bg": ("color.panel", "panel.background", "surface.panel", "preview.bg", "surface.alt"),
    "badge_bg": ("color.badge", "badge.bg", "badge", "surface.alt"),
    "match_bg": ("match.bg", "search.match", "color.match", "highlight.muted"),
    "match_fg": ("match.fg", "search.match.text"),
}

_GLYPH_KEYS: dict[str, tuple[str, ...]] = {
    "pointer": ("pointer", "arrow", "chevron.right", "cursor"),
    "search": ("search", "magnifier"),
    "preview": ("preview", "eye", "info"),
    "tag": ("tag", "hash"),
    "close": ("close", "x", "cross"),
    "warning": ("warning", "alert", "warn"),
    "enter": ("enter", "return"),
    "check": ("check", "success", "done"),
    "dot": ("dot", "bullet"),
    "recent": ("recent", "clock", "history"),
    "plugin": ("plugin", "puzzle", "extension"),
    "danger": ("danger", "error", "skull"),
    "ellipsis": ("ellipsis", "more"),
}


def supports_unicode() -> bool:
    override = os.environ.get("QWAN_ASCII", "").strip().lower()
    if override in {"1", "true", "yes", "on"}:
        return False
    encoding = getattr(sys.stdout, "encoding", None) or os.environ.get("PYTHONIOENCODING", "")
    if not encoding:
        return True
    lowered = encoding.lower().replace("_", "-")
    if "utf" in lowered:
        return True
    try:
        "▸".encode(encoding)
        return True
    except (UnicodeEncodeError, LookupError):
        return False


def _is_color(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    text = value.strip()
    if not text or len(text) > 40:
        return False
    if text.startswith(("#", "rgb", "hsl", "var(")):
        return True
    # Named CSS/Textual colors (e.g. "blue", "bright_red").
    return all(ch.isalnum() or ch in "_-" for ch in text) and not text.isdigit()


def _flatten(prefix: str, value: Any, out: dict[str, Any], depth: int = 0) -> None:
    if depth > 4:
        return
    if isinstance(value, Mapping):
        for key, child in value.items():
            name = str(key).strip().lower().replace("-", "_")
            joined = f"{prefix}.{name}" if prefix else name
            _flatten(joined, child, out, depth + 1)
        return
    if isinstance(value, (str, int, float, bool)) or value is None:
        if prefix:
            out[prefix.lower()] = value
        return
    # Dataclass-like / token object with a small number of string attrs.
    attrs = getattr(value, "__dict__", None)
    if isinstance(attrs, Mapping):
        for key, child in attrs.items():
            if str(key).startswith("_"):
                continue
            if isinstance(child, (str, int, float, bool, Mapping)) or hasattr(child, "__dict__"):
                name = str(key).strip().lower().replace("-", "_")
                joined = f"{prefix}.{name}" if prefix else name
                _flatten(joined, child, out, depth + 1)


def _collect_design_data() -> tuple[dict[str, Any], dict[str, str], str | None]:
    values: dict[str, Any] = {}
    glyphs: dict[str, str] = {}
    theme_name: str | None = None

    candidates = (
        "design.tokens",
        "design.tokens.semantic",
        "design.tokens.colors",
        "design.tokens.color",
        "design.tokens.theme",
        "design.themes",
        "design.theme",
    )
    for module_name in candidates:
        try:
            module = importlib.import_module(module_name)
        except Exception:
            continue
        try:
            names = [n for n in dir(module) if not n.startswith("_")]
        except Exception:
            continue
        for attr_name in names:
            if attr_name in {
                "TOKENS",
                "tokens",
                "SEMANTIC",
                "semantic",
                "COLORS",
                "colors",
                "THEME",
                "theme",
                "PALETTE",
                "palette",
                "get_tokens",
                "get_semantic_tokens",
                "active_theme",
                "get_theme",
                "get_active_theme",
                "DEFAULT_THEME",
            } or attr_name.lower().endswith("tokens"):
                try:
                    obj = getattr(module, attr_name)
                except Exception:
                    continue
                if callable(obj) and not isinstance(obj, type):
                    try:
                        obj = obj()
                    except Exception:
                        continue
                if isinstance(obj, Mapping):
                    _flatten("", obj, values)
                elif hasattr(obj, "__dict__"):
                    _flatten("", obj, values)
                if isinstance(obj, Mapping) and "name" in obj and isinstance(obj.get("name"), str):
                    theme_name = theme_name or obj.get("name")

    for module_name in ("design.glyphs", "design.glyphs.symbols", "design.glyphs.set"):
        try:
            module = importlib.import_module(module_name)
        except Exception:
            continue
        try:
            names = [n for n in dir(module) if not n.startswith("_")]
        except Exception:
            continue
        for attr_name in names:
            if attr_name in {
                "GLYPHS",
                "glyphs",
                "SYMBOLS",
                "symbols",
                "ICONS",
                "icons",
                "get_glyphs",
                "get_symbols",
                "default_glyphs",
            } or "glyph" in attr_name.lower():
                try:
                    obj = getattr(module, attr_name)
                except Exception:
                    continue
                if callable(obj) and not isinstance(obj, type):
                    try:
                        obj = obj()
                    except Exception:
                        continue
                if isinstance(obj, Mapping):
                    for key, value in obj.items():
                        if isinstance(value, str) and value:
                            glyphs.setdefault(str(key).lower(), value)
    return values, glyphs, theme_name


def _resolve_token(flat: Mapping[str, Any], candidates: Sequence[str]) -> str | None:
    for key in candidates:
        value = flat.get(key.lower())
        if _is_color(value):
            return str(value).strip()
    for key in candidates:
        key_low = key.lower()
        for flat_key, value in flat.items():
            if flat_key.endswith("." + key_low) or flat_key == key_low:
                if _is_color(value):
                    return str(value).strip()
    return None


def resolve_theme(
    theme_name: str | None = None,
    *,
    overrides: Mapping[str, str] | None = None,
    force: bool = False,
) -> PaletteTheme:
    """Resolve the palette theme from design tokens + palette fallbacks."""
    cache_key = (theme_name or "__active__") + ("|override" if overrides else "")
    with _LOCK:
        if not force and overrides is None and cache_key in _THEME_CACHE:
            return _THEME_CACHE[cache_key]
        flat, design_glyphs, detected_name = _collect_design_data()
        updates: dict[str, Any] = {}
        for slot, candidates in _TOKEN_CANDIDATES.items():
            resolved = _resolve_token(flat, candidates)
            if resolved is not None:
                updates[slot] = resolved
        if detected_name:
            updates.setdefault("name", detected_name)
        if theme_name:
            updates["name"] = theme_name
        if overrides:
            for key, value in overrides.items():
                if key in PaletteTheme.__dataclass_fields__ and key != "glyphs" and value:
                    updates[str(key)] = str(value)
        glyph_map = dict(_DEFAULT_GLYPHS if supports_unicode() else _ASCII_GLYPHS)
        # Only adopt design glyph keys we know how to use; preserve dot names too.
        for upstream_key, glyph in design_glyphs.items():
            simple = upstream_key.split(".")[-1]
            glyph_map.setdefault(upstream_key, glyph)
            if simple in _DEFAULT_GLYPHS:
                glyph_map[simple] = glyph
        for canonical, aliases in _GLYPH_KEYS.items():
            for alias in aliases:
                if alias in design_glyphs and design_glyphs[alias]:
                    glyph_map[canonical] = design_glyphs[alias]
                    break
        updates["glyphs"] = glyph_map
        theme = PaletteTheme(**updates)
        if overrides is None:
            _THEME_CACHE[cache_key] = theme
        return theme


def get_active_theme(overrides: Mapping[str, str] | None = None) -> PaletteTheme:
    return resolve_theme(os.environ.get("QWAN_THEME") or None, overrides=overrides)


@dataclass(frozen=True)
class MotionConfig:
    enabled: bool = True
    duration_ms: int = 150
    close_duration_ms: int = 100
    spinner: bool = True
    reason: str = "default"

    @property
    def reduced(self) -> bool:
        return not self.enabled

    def seconds(self, *, closing: bool = False) -> float:
        if not self.enabled:
            return 0.0
        return max(0.0, (self.close_duration_ms if closing else self.duration_ms) / 1000.0)


def _truthy_env(name: str) -> bool | None:
    raw = os.environ.get(name)
    if raw is None:
        return None
    lowered = raw.strip().lower()
    if lowered in {"1", "true", "yes", "on", "reduce", "reduced"}:
        return True
    if lowered in {"0", "false", "no", "off", "full", "normal"}:
        return False
    return None


def _probe_design_motion() -> tuple[bool | None, int | None]:
    reduced: bool | None = None
    duration: int | None = None
    for module_name in ("design.motion", "design.motion.prefs", "design.motion.durations"):
        try:
            module = importlib.import_module(module_name)
        except Exception:
            continue
        for attr_name in ("reduced_motion", "prefers_reduced_motion", "is_reduced_motion", "should_reduce_motion"):
            fn = getattr(module, attr_name, None)
            if callable(fn):
                try:
                    result = fn()
                    if isinstance(result, bool):
                        reduced = result
                        break
                    if hasattr(result, "reduced"):
                        reduced = bool(getattr(result, "reduced"))
                        break
                except Exception:
                    continue
            elif isinstance(fn, bool):
                reduced = fn
                break
        if reduced is not None:
            break
        for attr_name in ("motion_enabled", "animations_enabled", "is_motion_enabled"):
            fn = getattr(module, attr_name, None)
            if callable(fn):
                try:
                    result = fn()
                    if isinstance(result, bool):
                        reduced = not result
                        break
                except Exception:
                    continue
        if reduced is not None:
            break
        for attr_name in ("MOTION", "motion", "MOTION_CONFIG", "config", "CONFIG"):
            obj = getattr(module, attr_name, None)
            if obj is None:
                continue
            if isinstance(obj, Mapping):
                if "reduced_motion" in obj:
                    reduced = bool(obj["reduced_motion"])
                elif "enabled" in obj:
                    reduced = not bool(obj["enabled"])
                for key in ("duration_ms", "duration", "fast_ms"):
                    if isinstance(obj.get(key), (int, float)):
                        duration = int(obj[key])
            elif hasattr(obj, "reduced_motion"):
                reduced = bool(obj.reduced_motion)
            elif hasattr(obj, "enabled"):
                reduced = not bool(obj.enabled)
            if reduced is not None:
                break
        if reduced is not None:
            break
    return reduced, duration


def resolve_motion(
    *,
    override_reduced: bool | None = None,
    context: Any = None,
    duration_ms: int | None = None,
) -> MotionConfig:
    """Resolve animation preferences honouring reduced-motion settings."""
    explicit: bool | None = override_reduced
    if context is not None:
        ctx_value = None
        try:
            if isinstance(context, Mapping):
                ctx_value = context.get("reduced_motion")
            else:
                ctx_value = getattr(context, "reduced_motion", None)
                if ctx_value is None and hasattr(context, "get"):
                    ctx_value = context.get("reduced_motion")
        except Exception:
            ctx_value = None
        if isinstance(ctx_value, bool):
            explicit = ctx_value if explicit is None else explicit
    reduced: bool | None = explicit
    reason = "explicit" if explicit is not None else ""
    env_reduce = _truthy_env("QWAN_REDUCED_MOTION")
    if env_reduce is None:
        env_reduce = _truthy_env("NO_MOTION")
    if env_reduce is None:
        env_reduce = _truthy_env("QWAN_NO_MOTION")
    motion_env = os.environ.get("QWAN_MOTION", "").strip().lower()
    if reduced is None and env_reduce is not None:
        reduced = env_reduce
        reason = "environment"
    if reduced is None and motion_env in {"off", "none", "false", "0", "reduced"}:
        reduced = True
        reason = "environment"
    design_reduced, design_duration = _probe_design_motion()
    if reduced is None and design_reduced is not None:
        reduced = design_reduced
        reason = "design.motion"
    if reduced is None:
        reduced = False
        reason = "default"
    resolved_duration = duration_ms
    if resolved_duration is None:
        env_duration = os.environ.get("QWAN_MOTION_DURATION_MS")
        if env_duration:
            try:
                resolved_duration = int(float(env_duration))
            except ValueError:
                resolved_duration = None
    if resolved_duration is None:
        resolved_duration = design_duration if design_duration is not None else 150
    resolved_duration = max(0, min(2000, int(resolved_duration)))
    close_duration = max(20, int(resolved_duration * 0.66)) if resolved_duration else 0
    enabled = not reduced and resolved_duration > 0
    return MotionConfig(
        enabled=enabled,
        duration_ms=resolved_duration if enabled else 0,
        close_duration_ms=close_duration if enabled else 0,
        spinner=enabled,
        reason=reason if reduced else (reason or "default"),
    )


def clear_caches() -> None:
    with _LOCK:
        _THEME_CACHE.clear()
