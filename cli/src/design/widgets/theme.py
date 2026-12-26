"""Token and glyph bridge for the QWAN widget library.

The widgets in this package never *require* the sibling design systems to be
importable.  When :mod:`design.tokens` or :mod:`design.glyphs` are available
they are preferred; otherwise small, documented fallbacks keep standalone
Rich rendering (docs, tests, plain consoles) working.

Nothing in this module performs I/O or reads environment variables at import
time beyond lazy capability detection in the glyph layer.
"""

from __future__ import annotations

import importlib
import os
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

# ---------------------------------------------------------------------------
# Fallback palette (only used when design.tokens cannot be imported/resolved)
# ---------------------------------------------------------------------------

FALLBACK_TOKENS: Dict[str, str] = {
    "background": "#181825",
    "surface": "#1e1e2e",
    "panel": "#282a36",
    "border": "#6c7086",
    "text": "#cdd6f4",
    "muted": "#9399b2",
    "primary": "#89b4fa",
    "accent": "#cba6f7",
    "secondary": "#f5c2e7",
    "success": "#a6e3a1",
    "warning": "#f9e2af",
    "error": "#f38ba8",
    "danger": "#f38ba8",
    "info": "#89dceb",
    "selection": "#45475a",
    "highlight": "#585b70",
    "focus": "#89b4fa",
}

# Semantic aliases resolved against tokens before falling back.
_TOKEN_ALIASES: Dict[str, Tuple[str, ...]] = {
    "background": ("background", "bg", "base"),
    "bg": ("background", "bg", "base"),
    "surface": ("surface", "background", "bg"),
    "panel": ("panel", "surface", "background"),
    "border": ("border", "surface", "muted"),
    "text": ("text", "foreground", "fg"),
    "foreground": ("text", "foreground", "fg"),
    "muted": ("muted", "text_muted", "text-muted", "dim"),
    "primary": ("primary", "brand", "accent"),
    "accent": ("accent", "secondary", "primary"),
    "secondary": ("secondary", "accent", "primary"),
    "success": ("success", "ok", "green"),
    "warning": ("warning", "warn", "yellow"),
    "error": ("error", "danger", "failure", "red"),
    "danger": ("error", "danger", "failure", "red"),
    "info": ("info", "cyan", "blue"),
    "selection": ("selection", "selected", "highlight", "surface"),
    "highlight": ("highlight", "selection", "surface"),
    "focus": ("focus", "primary", "accent"),
}

# Candidate modules in the sibling design.tokens package (if present).
_TOKEN_MODULE_NAMES: Tuple[str, ...] = (
    "design.tokens",
    "design.tokens.tokens",
    "design.tokens.palette",
    "design.tokens.defaults",
    "design.tokens.values",
    "design.tokens.theme",
    "design.themes",
    "design.themes.palette",
)

_TOKEN_MAPPING_ATTRS: Tuple[str, ...] = (
    "TOKENS",
    "DEFAULT_TOKENS",
    "DARK_TOKENS",
    "LIGHT_TOKENS",
    "PALETTE",
    "COLORS",
    "COLOR",
    "THEME",
    "DARK",
    "SEMANTIC_TOKENS",
)

_TOKEN_CALLABLES: Tuple[str, ...] = (
    "get_token",
    "resolve_token",
    "token",
    "color",
    "resolve_color",
    "get_color",
)

_token_modules_loaded = False
_token_modules: List[Any] = []
_token_cache: Dict[str, str] = {}


def _load_token_modules() -> List[Any]:
    global _token_modules_loaded, _token_modules
    if _token_modules_loaded:
        return _token_modules
    _token_modules_loaded = True
    modules: List[Any] = []
    for name in _TOKEN_MODULE_NAMES:
        try:
            modules.append(importlib.import_module(name))
        except Exception:
            continue
    _token_modules = modules
    return modules


def _semantic_mapping(module: Any) -> Optional[Mapping[Any, Any]]:
    """Extract a semantic token mapping from a design.tokens module."""
    for fn_name in ("semantic_map", "theme_semantic", "get_semantic"):
        fn = getattr(module, fn_name, None)
        if not callable(fn):
            continue
        try:
            table = fn()
        except Exception:
            continue
        if hasattr(table, "as_dict"):
            try:
                table = table.as_dict()
            except Exception:
                continue
        if isinstance(table, Mapping):
            return table
    return None


def _coerce_color(value: Any) -> Optional[str]:
    """Best-effort conversion of a token value into a Rich-compatible style."""
    if value is None:
        return None
    if isinstance(value, str):
        return value.strip() or None
    if isinstance(value, (int, float)):
        return str(value)
    # Common token dataclass shapes: .hex, .value, .color, .rich, .style
    for attr in ("rich", "style", "css", "hex", "value", "color", "name"):
        try:
            candidate = getattr(value, attr)
        except Exception:
            continue
        if candidate is not None and candidate is not value:
            converted = _coerce_color(candidate)
            if converted:
                return converted
    if isinstance(value, Mapping):
        for key in ("hex", "value", "color", "css", "rich", "name"):
            if key in value:
                converted = _coerce_color(value[key])
                if converted:
                    return converted
    return None


def _lookup_in_mapping(mapping: Mapping[Any, Any], candidate: str) -> Optional[str]:
    candidates: List[str] = [candidate]
    if "-" in candidate:
        candidates.append(candidate.replace("-", "_"))
    if "_" in candidate:
        candidates.append(candidate.replace("_", "-"))
    for name in candidates:
        if name in mapping:
            converted = _coerce_color(mapping[name])
            if converted:
                return converted
    lowered = {str(k).lower().replace("-", "_"): v for k, v in mapping.items()}
    for name in candidates:
        key = name.lower().replace("-", "_")
        if key in lowered:
            converted = _coerce_color(lowered[key])
            if converted:
                return converted
    return None


def _lookup_in_module(module: Any, candidate: str) -> Optional[str]:
    # Canonical semantic tables (design.tokens.palette.semantic_map etc.).
    semantic = _semantic_mapping(module)
    if semantic is not None:
        resolved = _lookup_in_mapping(semantic, candidate)
        if resolved:
            return resolved
    # Callable resolvers first.
    for fn_name in _TOKEN_CALLABLES:
        fn = getattr(module, fn_name, None)
        if not callable(fn):
            continue
        for name in (candidate, candidate.replace("-", "_"), candidate.replace("_", "-")):
            try:
                resolved = fn(name)
            except Exception:
                continue
            converted = _coerce_color(resolved)
            if converted:
                return converted
    # Mapping registries.
    for mapping_name in _TOKEN_MAPPING_ATTRS:
        mapping = getattr(module, mapping_name, None)
        if isinstance(mapping, Mapping):
            resolved = _lookup_in_mapping(mapping, candidate)
            if resolved:
                return resolved
    # Direct module attributes.
    for name in (candidate, candidate.replace("-", "_"), candidate.replace("_", "-")):
        try:
            value = getattr(module, name)
        except Exception:
            continue
        resolved = _coerce_color(value)
        if resolved:
            return resolved
    return None


def token(name: str, default: Optional[str] = None) -> str:
    """Resolve a design token to a Rich-compatible color/style string.

    Resolution order: sibling ``design.tokens`` modules (callables, mappings,
    module attributes) -> semantic aliases -> built-in fallback palette ->
    ``default``.  Never raises for unknown token names.
    """
    key = str(name).strip()
    lowered = key.lower().replace(" ", "_")
    cached = _token_cache.get(lowered)
    if cached is not None:
        return cached
    candidates: List[str] = []
    for alias in _TOKEN_ALIASES.get(lowered, (lowered,)):
        if alias not in candidates:
            candidates.append(alias)
    if lowered not in candidates:
        candidates.append(lowered)

    for module in _load_token_modules():
        for candidate in candidates:
            resolved = _lookup_in_module(module, candidate)
            if resolved:
                _token_cache[lowered] = resolved
                return resolved

    for candidate in candidates:
        normalized = candidate.replace("-", "_")
        if normalized in FALLBACK_TOKENS:
            fallback = FALLBACK_TOKENS[normalized]
            _token_cache[lowered] = fallback
            return fallback
    if default is not None:
        return default
    fallback = FALLBACK_TOKENS["text"]
    _token_cache[lowered] = fallback
    return fallback


def color(name: str, default: Optional[str] = None) -> str:
    """Alias for :func:`token` (kept explicit for semantic color lookups)."""
    return token(name, default)


def style(name: str, default: Optional[str] = None) -> str:
    """Alias for :func:`token` returning a Rich style string."""
    return token(name, default)


def has_token_provider() -> bool:
    """Return True when a sibling design.tokens module was importable."""
    return bool(_load_token_modules())


# ---------------------------------------------------------------------------
# Glyph layer
# ---------------------------------------------------------------------------

# (unicode, ascii) pairs keyed by canonical glyph name from design.glyphs.
_GLYPH_FALLBACKS: Dict[str, Tuple[str, str]] = {
    "check": ("✓", "v"),
    "cross": ("✗", "x"),
    "close": ("×", "x"),
    "chevron_left": ("‹", "<"),
    "chevron_right": ("›", ">"),
    "chevron_up": ("⌃", "^"),
    "chevron_down": ("⌄", "v"),
    "triangle_left": ("◂", "<"),
    "triangle_right": ("▸", ">"),
    "triangle_up": ("▴", "^"),
    "triangle_down": ("▾", "v"),
    "arrow_left": ("←", "<-"),
    "arrow_right": ("→", "->"),
    "arrow_up": ("↑", "^"),
    "arrow_down": ("↓", "v"),
    "arrow_cycle": ("⟳", "@"),
    "warn": ("⚠", "!"),
    "info": ("ℹ", "i"),
    "success": ("●", "o"),
    "error": ("●", "x"),
    "dot": ("·", "."),
    "dot_filled": ("•", "*"),
    "ellipsis": ("…", "..."),
    "plus": ("+", "+"),
    "minus": ("−", "-"),
    "sort": ("↕", "^v"),
    "filter": ("⏷", "f"),
    "search": ("🔍", "[?]"),
    "folder": ("📁", "[d]"),
    "folder_open": ("📂", "[D]"),
    "file": ("📄", "[f]"),
    "file_code": ("📜", "[f]"),
    "file_config": ("⚙", "[f]"),
    "play": ("▶", ">"),
    "stop": ("■", "#"),
    "pause": ("⏸", "||"),
    "refresh": ("↻", "@"),
    "clock": ("◷", "o"),
    "lock": ("🔒", "[L]"),
    "key": ("🔑", "k"),
    "star": ("★", "*"),
    "circle": ("○", "o"),
    "circle_filled": ("●", "*"),
    "running": ("◐", "~"),
    "blocked": ("⊘", "x"),
    "copy": ("⧉", "[c]"),
    "edit": ("✎", "[e]"),
    "trash": ("🗑", "[x]"),
    "bulb": ("●", "*"),
}

_GLYPH_ALIASES: Dict[str, str] = {
    "checkbox": "check",
    "checks": "check",
    "x": "cross",
    "warning": "warn",
    "success_dot": "success",
    "error_dot": "error",
    "bullet": "dot_filled",
    "sort_up": "triangle_up",
    "sort_down": "triangle_down",
    "expand": "chevron_down",
    "collapse": "chevron_right",
}

_glyphset: Any = None
_glyphset_loaded = False
_glyph_mode_cache: Optional[str] = None


def _load_glyphset() -> Any:
    global _glyphset, _glyphset_loaded
    if _glyphset_loaded:
        return _glyphset
    _glyphset_loaded = True
    for module_name, factory_name in (
        ("design.glyphs.glyphset", "default_glyphset"),
        ("design.glyphs", "default_glyphset"),
    ):
        try:
            module = importlib.import_module(module_name)
            factory = getattr(module, factory_name, None)
            if callable(factory):
                _glyphset = factory()
                if _glyphset is not None:
                    return _glyphset
        except Exception:
            continue
    try:
        module = importlib.import_module("design.glyphs.glyphset")
        cls = getattr(module, "GlyphSet", None)
        if cls is not None:
            _glyphset = cls()
    except Exception:
        _glyphset = None
    return _glyphset


def glyph_mode() -> str:
    """Return the active glyph mode (``unicode``, ``ascii`` or ``nerd``)."""
    global _glyph_mode_cache
    if _glyph_mode_cache is not None:
        return _glyph_mode_cache
    mode: Optional[str] = None
    glyphset = _load_glyphset()
    if glyphset is not None:
        try:
            value = getattr(glyphset, "mode", None)
            if isinstance(value, str) and value:
                mode = value
        except Exception:
            mode = None
    if mode is None:
        env_mode = os.environ.get("QWAN_GLYPHS", "").strip().lower()
        if env_mode in ("ascii", "unicode", "nerd"):
            mode = env_mode
        elif os.environ.get("QWAN_ASCII", "").strip() in ("1", "true", "yes"):
            mode = "ascii"
        else:
            mode = "unicode"
    _glyph_mode_cache = mode
    return mode


def reset_caches() -> None:
    """Clear lazy caches (useful for tests and capability changes)."""
    global _token_modules_loaded, _token_modules, _token_cache
    global _glyphset, _glyphset_loaded, _glyph_mode_cache
    _token_modules_loaded = False
    _token_modules = []
    _token_cache = {}
    _glyphset = None
    _glyphset_loaded = False
    _glyph_mode_cache = None


def glyph(name: str, default: Optional[str] = None) -> str:
    """Return a glyph by canonical name, honoring the active glyph mode."""
    key = str(name).strip().lower()
    key = _GLYPH_ALIASES.get(key, key)

    glyphset = _load_glyphset()
    if glyphset is not None:
        try:
            resolved = glyphset.glyph(key, default)
            if resolved:
                return resolved
        except Exception:
            pass
        try:
            entry = glyphset.entry(key)
            value = entry.for_mode(glyph_mode())
            if value:
                return value
        except Exception:
            pass

    fallback = _GLYPH_FALLBACKS.get(key)
    if fallback is None:
        if default is not None:
            return default
        return "?"
    unicode_char, ascii_char = fallback
    if glyph_mode() == "ascii":
        return ascii_char
    return unicode_char


def glyphs(*names: str, sep: str = " ") -> str:
    """Join several glyphs by name."""
    return sep.join(glyph(name) for name in names)


# ---------------------------------------------------------------------------
# Box drawing characters
# ---------------------------------------------------------------------------

_BOX_FALLBACK: Dict[str, Dict[str, str]] = {
    "light": {
        "tl": "┌", "tr": "┐", "bl": "└", "br": "┘", "h": "─", "v": "│",
        "lt": "├", "rt": "┤", "tt": "┬", "bt": "┴", "cross": "┼",
    },
    "rounded": {
        "tl": "╭", "tr": "╮", "bl": "╰", "br": "╯", "h": "─", "v": "│",
        "lt": "├", "rt": "┤", "tt": "┬", "bt": "┴", "cross": "┼",
    },
    "heavy": {
        "tl": "┏", "tr": "┓", "bl": "┗", "br": "┛", "h": "━", "v": "┃",
        "lt": "┣", "rt": "┫", "tt": "┳", "bt": "┻", "cross": "╋",
    },
    "double": {
        "tl": "╔", "tr": "╗", "bl": "╚", "br": "╝", "h": "═", "v": "║",
        "lt": "╠", "rt": "╣", "tt": "╦", "bt": "╩", "cross": "╬",
    },
    "mixed": {
        "tl": "╒", "tr": "╕", "bl": "╘", "br": "╛", "h": "─", "v": "│",
        "lt": "╞", "rt": "╡", "tt": "╤", "bt": "╧", "cross": "╪",
    },
    "dashed": {
        "tl": "┌", "tr": "┐", "bl": "└", "br": "┘", "h": "┄", "v": "┊",
        "lt": "├", "rt": "┤", "tt": "┬", "bt": "┴", "cross": "┼",
    },
    "ascii": {
        "tl": "+", "tr": "+", "bl": "+", "br": "+", "h": "-", "v": "|",
        "lt": "+", "rt": "+", "tt": "+", "bt": "+", "cross": "+",
    },
}

BOX_STYLES: Tuple[str, ...] = ("light", "rounded", "heavy", "double", "mixed", "dashed", "ascii")


def normalize_box_style(style: Optional[str]) -> str:
    """Normalize a box style name to one of :data:`BOX_STYLES`."""
    key = (style or "rounded").strip().lower().replace("_", "-")
    aliases = {
        "default": "rounded",
        "round": "rounded",
        "none": "ascii",
        "plain": "ascii",
        "single": "light",
        "square": "light",
        "thick": "heavy",
        "bold": "heavy",
        "dash": "dashed",
        "unicode": "rounded",
    }
    key = aliases.get(key, key)
    if key not in BOX_STYLES:
        return "rounded"
    if key == "ascii" or glyph_mode() == "ascii":
        return "ascii"
    return key


def box_chars(style: str = "rounded") -> Dict[str, str]:
    """Return box-drawing characters for ``style`` as a plain dict.

    Prefers sibling ``design.glyphs.glyphset`` when available, falling back to
    built-in light/rounded/heavy/double/mixed/dashed/ascii sets.
    """
    normalized = normalize_box_style(style)
    glyphset = _load_glyphset()
    if glyphset is not None:
        try:
            chars = glyphset.box_chars(normalized)
            return {
                "tl": chars.tl, "tr": chars.tr, "bl": chars.bl, "br": chars.br,
                "h": chars.h, "v": chars.v, "lt": chars.lt, "rt": chars.rt,
                "tt": chars.tt, "bt": chars.bt, "cross": chars.cross,
            }
        except Exception:
            pass
    return dict(_BOX_FALLBACK[normalized])


# ---------------------------------------------------------------------------
# Spinner and progress glyph helpers
# ---------------------------------------------------------------------------

_SPINNER_FALLBACKS: Dict[str, Tuple[str, ...]] = {
    "braille": ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏"),
    "dots": ("⠋", "⠙", "⠚", "⠞", "⠖", "⠦", "⠴", "⠲", "⠳", "⠓"),
    "line": ("|", "/", "-", "\\"),
    "arc": ("◜", "◠", "◝", "◞", "◡", "◟"),
    "circle": ("◐", "◓", "◑", "◒"),
    "toggle": ("⊶", "⊷"),
    "box": ("▖", "▘", "▝", "▗"),
    "bounce": ("⠁", "⠂", "⠄", "⠂"),
    "grow": ("▏", "▎", "▍", "▌", "▋", "▊", "▉", "▊", "▋", "▌", "▍", "▎"),
    "pulse": ("█", "▓", "▒", "░", "▒", "▓"),
    "arrow": ("←", "↖", "↑", "↗", "→", "↘", "↓", "↙"),
    "clock": ("🕛", "🕐", "🕑", "🕒", "🕓", "🕔", "🕕", "🕖", "🕗", "🕘", "🕙", "🕚"),
    "moon": ("🌑", "🌒", "🌓", "🌔", "🌕", "🌖", "🌗", "🌘"),
    "pipe": ("┤", "┘", "┴", "└", "├", "┌", "┬", "┐"),
}

_SPINNER_ASCII: Dict[str, Tuple[str, ...]] = {
    "braille": ("|", "/", "-", "\\"),
    "dots": (".", "o", "O", "o"),
    "line": ("|", "/", "-", "\\"),
    "arc": ("(", "(", "-", ")", ")", "-"),
    "circle": ("|", "/", "-", "\\"),
    "toggle": ("[>", "<]"),
    "box": ("+", "+", "+", "+"),
    "bounce": (".", "o", "O", "o"),
    "grow": ("_", "_", ".", ".", "-", "-", "+", "#"),
    "pulse": ("#", "+", "-", ".", "-", "+"),
    "arrow": ("<-", "^", "->", "v"),
    "clock": ("|", "/", "-", "\\"),
    "moon": ("(", "O", ")", "O"),
    "pipe": ("|", "/", "-", "\\"),
}

SPINNER_NAMES: Tuple[str, ...] = tuple(_SPINNER_FALLBACKS.keys())


def spinner_names() -> Tuple[str, ...]:
    """Return available spinner preset names (peer + fallback)."""
    names: List[str] = list(_SPINNER_FALLBACKS.keys())
    try:
        module = importlib.import_module("design.glyphs.spinners")
        peer_names = getattr(module, "SPINNER_NAMES", ())
        for name in peer_names:
            if name not in names:
                names.append(name)
    except Exception:
        pass
    return tuple(names)


def spinner_spec(name: str = "braille") -> Tuple[Tuple[str, ...], float]:
    """Return ``(frames, interval_seconds)`` for a spinner preset."""
    key = str(name).strip().lower()
    mode = glyph_mode()
    try:
        module = importlib.import_module("design.glyphs.spinners")
        frames = module.spinner_frames(key, "ascii" if mode == "ascii" else "unicode")
        interval_ms = module.spinner_interval(key)
        if frames:
            return tuple(frames), max(0.02, float(interval_ms) / 1000.0)
    except Exception:
        pass
    if mode == "ascii":
        frames = _SPINNER_ASCII.get(key, _SPINNER_ASCII["braille"])
    else:
        frames = _SPINNER_FALLBACKS.get(key, _SPINNER_FALLBACKS["braille"])
    intervals = {"braille": 0.08, "dots": 0.08, "line": 0.1, "grow": 0.09, "clock": 0.1}
    return tuple(frames), intervals.get(key, 0.1)


def progress_chars(style: str = "block") -> Tuple[str, Tuple[str, ...], str]:
    """Return ``(full, partials, empty)`` for progress/gauge bars.

    ``partials`` is a sequence of increasing-width partial block glyphs; an
    ASCII terminal returns ``("#", (":", "="), ".")`` for compatibility.
    """
    key = (style or "block").strip().lower()
    if glyph_mode() == "ascii" or key == "ascii":
        if key == "line":
            return "=", ("=",), "-"
        return "#", (":", "="), "."
    if key == "line":
        return "━", ("╸",), "─"
    if key == "shade":
        return "█", ("░", "▒", "▓"), "░"
    if key == "solid":
        return "█", (), "░"
    if key == "dense":
        return "█", ("▏", "▎", "▍", "▌", "▋", "▊", "▉"), " "
    return "█", ("▏", "▎", "▍", "▌", "▋", "▊", "▉"), " "


def spark_levels() -> Tuple[str, ...]:
    """Return the eight sparkline intensity glyphs for the active mode."""
    if glyph_mode() == "ascii":
        return ("_", "_", ".", ".", "-", "-", "+", "#")
    return ("▁", "▂", "▃", "▄", "▅", "▆", "▇", "█")


def bar_levels() -> Tuple[str, ...]:
    """Return partial-height glyphs used for fractional vertical bars."""
    if glyph_mode() == "ascii":
        return (" ", ":", ":", "=", "=", "+", "+", "#", "#")
    return (" ", "▁", "▂", "▃", "▄", "▅", "▆", "▇", "█")


# ---------------------------------------------------------------------------
# Text measurement / color helpers
# ---------------------------------------------------------------------------

try:  # sibling glyph package provides full Unicode width handling
    from design.glyphs.unicode_width import (  # type: ignore
        char_width as _peer_char_width,
        pad_text as _peer_pad_text,
        text_width as _peer_text_width,
        truncate_text as _peer_truncate_text,
    )
except Exception:  # pragma: no cover - fallback for standalone usage
    _peer_char_width = None
    _peer_pad_text = None
    _peer_text_width = None
    _peer_truncate_text = None

try:
    from rich.cells import cell_len as _rich_cell_len
except Exception:  # pragma: no cover
    _rich_cell_len = None


def text_width(text: str) -> int:
    """Display width of ``text`` in terminal cells."""
    plain = str(text)
    if not plain:
        return 0
    if _peer_text_width is not None:
        try:
            return int(_peer_text_width(plain))
        except Exception:
            pass
    if _rich_cell_len is not None:
        try:
            return int(_rich_cell_len(plain))
        except Exception:
            pass
    return len(plain)


def truncate(text: str, width: int, ellipsis: Optional[str] = None) -> str:
    """Truncate ``text`` to at most ``width`` terminal cells."""
    if width <= 0:
        return ""
    plain = str(text)
    if text_width(plain) <= width:
        return plain
    suffix = glyph("ellipsis") if ellipsis is None else ellipsis
    if _peer_truncate_text is not None:
        try:
            return str(_peer_truncate_text(plain, width, suffix))
        except Exception:
            pass
    suffix_width = text_width(suffix)
    if suffix_width >= width:
        return suffix[:width]
    limit = width - suffix_width
    out: List[str] = []
    used = 0
    for ch in plain:
        w = text_width(ch)
        if used + w > limit:
            break
        out.append(ch)
        used += w
    return "".join(out) + suffix


def pad(text: str, width: int, align: str = "left", fill: str = " ") -> str:
    """Pad/truncate ``text`` to exactly ``width`` cells (ANSI-unaware)."""
    plain = truncate(str(text), width, ellipsis="") if text_width(str(text)) > width else str(text)
    gap = max(0, width - text_width(plain))
    if align == "right":
        return fill * gap + plain
    if align == "center":
        left = gap // 2
        return fill * left + plain + fill * (gap - left)
    return plain + fill * gap


def fit(text: str, width: int, align: str = "left", ellipsis: Optional[str] = None) -> str:
    """Truncate then pad ``text`` to exactly ``width`` cells."""
    return pad(truncate(str(text), width, ellipsis), width, align)


def _parse_hex(value: str) -> Optional[Tuple[int, int, int]]:
    text = value.strip().lstrip("#")
    if len(text) == 3:
        text = "".join(ch * 2 for ch in text)
    if len(text) != 6:
        return None
    try:
        return int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16)
    except ValueError:
        return None


def blend(color_a: str, color_b: str, factor: float) -> str:
    """Blend two hex colors; returns ``color_a`` if either is not hex."""
    a = _parse_hex(color_a)
    b = _parse_hex(color_b)
    if a is None or b is None:
        return color_a if factor < 0.5 else color_b
    t = max(0.0, min(1.0, float(factor)))
    mixed = tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))
    return "#{:02x}{:02x}{:02x}".format(*mixed)


def hex_to_rgb(value: str) -> Optional[Tuple[int, int, int]]:
    """Public helper returning an RGB tuple for hex colors, else ``None``."""
    return _parse_hex(value)


def tint(color_value: str, amount: float = 0.25) -> str:
    """Lighten (positive amount) or darken (negative) a hex color."""
    rgb = _parse_hex(color_value)
    if rgb is None:
        return color_value
    if amount >= 0:
        target = (255, 255, 255)
        factor = min(1.0, amount)
    else:
        target = (0, 0, 0)
        factor = min(1.0, -amount)
    return "#{:02x}{:02x}{:02x}".format(
        *[int(round(rgb[i] + (target[i] - rgb[i]) * factor)) for i in range(3)]
    )


def severity_color(severity: str) -> str:
    """Map a semantic severity/variant name to a token color."""
    key = (severity or "default").strip().lower()
    mapping = {
        "info": "info",
        "default": "border",
        "neutral": "border",
        "muted": "muted",
        "primary": "primary",
        "accent": "accent",
        "success": "success",
        "ok": "success",
        "warning": "warning",
        "warn": "warning",
        "error": "error",
        "danger": "error",
        "critical": "error",
    }
    return token(mapping.get(key, key), token("border"))


def severity_icon(severity: str) -> str:
    """Map a semantic severity to a glyph name."""
    key = (severity or "info").strip().lower()
    mapping = {
        "info": "info",
        "success": "check",
        "ok": "check",
        "warning": "warn",
        "warn": "warn",
        "error": "cross",
        "danger": "cross",
        "critical": "cross",
        "muted": "dot",
        "loading": "running",
    }
    return glyph(mapping.get(key, "info"))


__all__ = [
    "FALLBACK_TOKENS",
    "BOX_STYLES",
    "SPINNER_NAMES",
    "token",
    "color",
    "style",
    "has_token_provider",
    "glyph",
    "glyphs",
    "glyph_mode",
    "spinner_names",
    "spinner_spec",
    "progress_chars",
    "spark_levels",
    "bar_levels",
    "box_chars",
    "normalize_box_style",
    "text_width",
    "truncate",
    "pad",
    "fit",
    "blend",
    "tint",
    "hex_to_rgb",
    "severity_color",
    "severity_icon",
    "reset_caches",
]
