"""Theme, token, glyph, and motion resolution for the studio widget library.

Widgets never hard-code colours or box-drawing characters.  Every visual
decision is resolved here from the Run 4 studio design tokens when available,
from the Run 2 ``design.tokens`` package as a compatible fallback, and finally
from the compact built-in fallback palette below.  The resolver also owns
terminal-tier quantisation (truecolor / 256 / 16 / monochrome), ASCII glyph
fallbacks, reduced-motion detection, and display-width helpers.

This module is deliberately import-safe: sibling packages may still be
landing, so every optional import is guarded and no environment variable is
read at import time.
"""

from __future__ import annotations

import os
import re
import sys
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

# ---------------------------------------------------------------------------
# Fallback palette (dark lab palette from the CLI theme specification)
# ---------------------------------------------------------------------------

_FALLBACK_DARK: Dict[str, str] = {
    "background": "#080c12",
    "background_alt": "#0b111a",
    "surface": "#0f1620",
    "surface_raised": "#131c28",
    "elevated": "#182331",
    "inset": "#0a1018",
    "hover": "#16222f",
    "active": "#12322f",
    "overlay": "#05080d",
    "border_subtle": "#1c2836",
    "border": "#2a394a",
    "border_strong": "#465b73",
    "border_accent": "#2f7f72",
    "text": "#e8eef6",
    "text_muted": "#9aa9bd",
    "text_subtle": "#6f7f94",
    "text_inverse": "#06110f",
    "text_on_accent": "#05201a",
    "link": "#62b6ff",
    "accent": "#57e3c2",
    "accent_hover": "#72eed1",
    "accent_pressed": "#3cc9a9",
    "accent_contrast": "#05201a",
    "accent_soft": "#143733",
    "accent_border": "#2f7f72",
    "accent_glow": "#245b53",
    "neutral": "#9aa9bd",
    "neutral_soft": "#1a2633",
    "info": "#62b6ff",
    "info_soft": "#12283d",
    "success": "#47df9a",
    "success_soft": "#123327",
    "warning": "#f6be5c",
    "warning_soft": "#332b18",
    "error": "#ff6f7f",
    "error_soft": "#351c22",
    "muted": "#9aa9bd",
    "muted_soft": "#1a2633",
    "focus": "#7cefd6",
    "focus_soft": "#183b3b",
    "selection": "#17413d",
    "scrollbar": "#3a4c60",
    "scrollbar_hover": "#52677f",
    "scrollbar_track": "#0b111a",
    "shadow": "#02060c",
    "code_bg": "#070c12",
    "code_header_bg": "#0c131d",
    "code_border": "#1c2836",
    "code_text": "#c9d5e4",
    "code_muted": "#6f8198",
    "code_keyword": "#ff9ac2",
    "code_string": "#9be7b4",
    "code_number": "#f6be5c",
    "code_comment": "#67788e",
    "graph_canvas": "#090f17",
    "graph_grid": "#1c2836",
    "graph_edge": "#2a394a",
    "graph_edge_active": "#57e3c2",
    "graph_selection": "#17413d",
    "graph_node_input": "#5eb8ff",
    "graph_node_op": "#b49cff",
    "graph_node_weights": "#f7c15c",
    "graph_node_attention": "#ff8fab",
    "graph_node_activation": "#57e3c2",
    "graph_node_output": "#ff9e64",
    "graph_node_control": "#94a3b8",
    "graph_node_const": "#4dd4c6",
    "viz_input": "#5eb8ff",
    "viz_op": "#b49cff",
    "viz_weights": "#f7c15c",
    "viz_attention": "#ff8fab",
    "viz_activation": "#57e3c2",
    "viz_output": "#ff9e64",
    "viz_control": "#94a3b8",
    "viz_const": "#4dd4c6",
    "viz_grid": "#1c2836",
    "viz_axis": "#2a394a",
    "viz_series2": "#b49cff",
}

_FALLBACK_LIGHT: Dict[str, str] = {
    **_FALLBACK_DARK,
    "background": "#eef2f6",
    "background_alt": "#e7edf3",
    "surface": "#ffffff",
    "surface_raised": "#f7f9fc",
    "elevated": "#ffffff",
    "inset": "#eef2f7",
    "hover": "#e9eef5",
    "active": "#d9efeb",
    "overlay": "#d6dee8",
    "border_subtle": "#dbe3ec",
    "border": "#c5d0dc",
    "border_strong": "#8fa1b5",
    "border_accent": "#078672",
    "text": "#12202f",
    "text_muted": "#4f6176",
    "text_subtle": "#718197",
    "accent": "#078672",
    "accent_hover": "#0a9a83",
    "accent_pressed": "#066c5c",
    "accent_soft": "#d9efeb",
    "accent_border": "#078672",
    "accent_glow": "#a8dcd3",
    "focus": "#078672",
    "focus_soft": "#cdeae4",
    "selection": "#cdeae4",
    "info": "#1668c7",
    "success": "#0f8a5f",
    "warning": "#a8620a",
    "error": "#c72f45",
    "code_bg": "#f4f7fb",
    "code_header_bg": "#e9eef5",
    "code_text": "#1b2a3a",
    "code_muted": "#6a7a8e",
    "code_keyword": "#a6267b",
    "code_string": "#0f7a47",
    "code_number": "#a8620a",
    "code_comment": "#6a7a8e",
    "viz_input": "#1b7fd0",
    "viz_op": "#6b4fd8",
    "viz_weights": "#a86b08",
    "viz_attention": "#c73b74",
    "viz_activation": "#078672",
    "viz_output": "#c2521a",
    "viz_control": "#5b6b7d",
    "viz_const": "#0f766e",
    "viz_grid": "#d5dee8",
    "viz_axis": "#b8c4d2",
    "viz_series2": "#6b4fd8",
}

_FALLBACK_HC: Dict[str, str] = {
    **_FALLBACK_DARK,
    "background": "#000000",
    "background_alt": "#000000",
    "surface": "#000000",
    "surface_raised": "#0a0a0a",
    "elevated": "#0a0a0a",
    "inset": "#000000",
    "hover": "#1a1a1a",
    "active": "#333300",
    "border_subtle": "#b0b0b0",
    "border": "#ffffff",
    "border_strong": "#ffffff",
    "border_accent": "#ffff00",
    "text": "#ffffff",
    "text_muted": "#e6e6e6",
    "text_subtle": "#bdbdbd",
    "accent": "#ffff00",
    "accent_hover": "#ffff66",
    "accent_pressed": "#cccc00",
    "accent_soft": "#333300",
    "accent_border": "#ffff00",
    "focus": "#00ffff",
    "focus_soft": "#003333",
    "selection": "#004444",
    "info": "#00ffff",
    "success": "#00ff00",
    "warning": "#ffff00",
    "error": "#ff5555",
    "code_bg": "#000000",
    "code_text": "#ffffff",
    "code_keyword": "#ffff00",
    "code_string": "#00ff00",
    "code_number": "#ffff00",
    "code_comment": "#cccccc",
    "viz_input": "#00ffff",
    "viz_op": "#ff00ff",
    "viz_weights": "#ffff00",
    "viz_attention": "#ff5555",
    "viz_activation": "#00ffff",
    "viz_output": "#ff8800",
    "viz_control": "#ffffff",
    "viz_const": "#00ffff",
    "viz_grid": "#666666",
    "viz_axis": "#999999",
    "viz_series2": "#ff00ff",
}

# Aliases accepted from widgets and token consumers.  All names resolve to a
# canonical semantic key above.
_TOKEN_ALIASES: Dict[str, str] = {
    "bg": "background",
    "canvas": "background",
    "canvas_alt": "background_alt",
    "fg": "text",
    "text_primary": "text",
    "text.primary": "text",
    "text.muted": "text_muted",
    "text.subtle": "text_subtle",
    "border.default": "border",
    "border.subtle": "border_subtle",
    "border.strong": "border_strong",
    "border.accent": "border_accent",
    "bg.canvas": "background",
    "bg.canvas_alt": "background_alt",
    "bg.surface": "surface",
    "bg.raised": "surface_raised",
    "bg.elevated": "elevated",
    "bg.inset": "inset",
    "bg.hover": "hover",
    "bg.active": "active",
    "bg.overlay": "overlay",
    "primary": "accent",
    "secondary": "info",
    "danger": "error",
    "warn": "warning",
    "panel": "surface_raised",
    "raise": "surface_raised",
    "add": "success",
    "del": "error",
    "muted": "text_muted",
    "subtle": "text_subtle",
    "dim": "text_subtle",
    "focus_ring": "focus",
    "selection_bg": "selection",
    "code": "code_text",
    "viz_series_2": "viz_series2",
}

_STATE_TOKEN = {
    "default": "text",
    "hover": "text",
    "focus": "focus",
    "active": "accent",
    "disabled": "text_subtle",
    "loading": "info",
    "error": "error",
    "empty": "text_muted",
}

_ASCII_GLYPHS: Dict[str, str] = {
    "brand": "*", "selected": ">", "pointer": ">", "focus": ">",
    "bullet": "-", "success": "+", "ok": "+", "error": "x",
    "fail": "x", "warning": "!", "warn": "!", "info": "i",
    "running": "*", "queued": "o", "idle": ".", "current": ">",
    "collapse": ">", "expand": "v", "separator": ">", "branch": "|-",
    "last_branch": "\\-", "vertical": "|", "arrow_up": "^",
    "arrow_down": "v", "arrow_left": "<", "arrow_right": ">",
    "enter": "Enter", "ellipsis": "...", "caret": ">",
    "external": "[open]", "check": "x", "uncheck": " ",
    "spinner_0": "|", "spinner_1": "/", "spinner_2": "-", "spinner_3": "\\",
    "static_spinner": "...", "rule": "=", "light_rule": "-",
    "bar_full": "#", "bar_empty": "-", "bar_partial": "+",
    "progress_full": "#", "progress_track": "-",
    "spark_0": "_", "spark_1": ".", "spark_2": ":", "spark_3": "-",
    "spark_4": "=", "spark_5": "+", "spark_6": "*", "spark_7": "#",
    "spark_8": "%", "gauge_fill": "#", "gauge_track": "-",
    "diff_add": "+", "diff_del": "-", "diff_ctx": " ",
    "toast_action": ">", "modal_close": "x", "empty": "o",
}

_UNICODE_GLYPHS: Dict[str, str] = {
    "brand": "◆", "selected": "›", "pointer": "›", "focus": "▌",
    "bullet": "•", "success": "✓", "ok": "✓", "error": "✕",
    "fail": "✕", "warning": "▲", "warn": "!", "info": "i",
    "running": "●", "queued": "○", "idle": "•", "current": "›",
    "collapse": "▸", "expand": "▾", "separator": "›", "branch": "├─",
    "last_branch": "└─", "vertical": "│", "arrow_up": "↑",
    "arrow_down": "↓", "arrow_left": "←", "arrow_right": "→",
    "enter": "⏎", "ellipsis": "…", "caret": "›", "external": "↗",
    "check": "✓", "uncheck": "○", "spinner_0": "⠋", "spinner_1": "⠙",
    "spinner_2": "⠹", "spinner_3": "⠸", "spinner_4": "⠼",
    "spinner_5": "⠴", "spinner_6": "⠦", "spinner_7": "⠧",
    "spinner_8": "⠇", "spinner_9": "⠏", "static_spinner": "…",
    "rule": "━", "light_rule": "─", "bar_full": "█", "bar_empty": "░",
    "bar_partial": "▒", "progress_full": "━", "progress_track": "─",
    "spark_0": "▁", "spark_1": "▂", "spark_2": "▃", "spark_3": "▄",
    "spark_4": "▅", "spark_5": "▆", "spark_6": "▇", "spark_7": "█",
    "spark_8": "█", "gauge_fill": "█", "gauge_track": "░",
    "diff_add": "+", "diff_del": "-", "diff_ctx": " ",
    "toast_action": "›", "modal_close": "✕", "empty": "○",
}

_BOX_STYLES: Dict[str, Dict[str, str]] = {
    "rounded": {"tl": "╭", "tr": "╮", "bl": "╰", "br": "╯", "h": "─", "v": "│"},
    "square": {"tl": "┌", "tr": "┐", "bl": "└", "br": "┘", "h": "─", "v": "│"},
    "heavy": {"tl": "┏", "tr": "┓", "bl": "┗", "br": "┛", "h": "━", "v": "┃"},
    "double": {"tl": "╔", "tr": "╗", "bl": "╚", "br": "╝", "h": "═", "v": "║"},
    "dashed": {"tl": "┌", "tr": "┐", "bl": "└", "br": "┘", "h": "┄", "v": "┆"},
    "ascii": {"tl": "+", "tr": "+", "bl": "+", "br": "+", "h": "-", "v": "|"},
}

_ANSI16_RGB: Tuple[Tuple[int, int, int], ...] = (
    (0, 0, 0), (128, 0, 0), (0, 128, 0), (128, 128, 0),
    (0, 0, 128), (128, 0, 128), (0, 128, 128), (192, 192, 192),
    (128, 128, 128), (255, 0, 0), (0, 255, 0), (255, 255, 0),
    (0, 0, 255), (255, 0, 255), (0, 255, 255), (255, 255, 255),
)
_ANSI16_NAMES: Tuple[str, ...] = (
    "black", "red", "green", "yellow", "blue", "magenta", "cyan", "white",
    "bright_black", "bright_red", "bright_green", "bright_yellow",
    "bright_blue", "bright_magenta", "bright_cyan", "bright_white",
)
_CUBE_LEVELS: Tuple[int, ...] = (0, 95, 135, 175, 215, 255)

_HEX_RE = re.compile(r"^#?([0-9a-fA-F]{6}|[0-9a-fA-F]{8}|[0-9a-fA-F]{3})([0-9a-fA-F]{0,2})$")


# ---------------------------------------------------------------------------
# Environment and sibling token access (all lazy / guarded)
# ---------------------------------------------------------------------------


def _env(name: str, default: str = "") -> str:
    return str(os.environ.get(name, default)).strip()


def env_truthy(*names: str) -> bool:
    for name in names:
        value = _env(name).lower()
        if value in {"1", "true", "yes", "on"}:
            return True
    return False


def env_reduced_motion(env: Optional[Mapping[str, str]] = None) -> bool:
    src: Mapping[str, str] = os.environ if env is None else env

    def get(key: str) -> str:
        return str(src.get(key, "")).strip().lower()

    if get("QWAN_NO_MOTION") in {"1", "true", "yes", "on"}:
        return True
    if get("QWAN_REDUCED_MOTION") in {"1", "true", "yes", "on"}:
        return True
    if get("ui.motion") in {"false", "0", "off"}:
        return True
    if get("TERM") in {"dumb", ""} and "TERM" in src:
        return True
    if get("CI") in {"1", "true", "yes"}:
        return True
    if get("QWAN_SCREEN_READER") in {"1", "true", "yes"}:
        return True
    return False


def env_ascii_glyphs(env: Optional[Mapping[str, str]] = None) -> bool:
    src: Mapping[str, str] = os.environ if env is None else env
    if str(src.get("QWAN_ASCII", "")).strip().lower() in {"1", "true", "yes", "on"}:
        return True
    encoding = str(src.get("PYTHONIOENCODING", "") or getattr(sys.stdout, "encoding", "") or "").lower()
    if encoding and "utf" not in encoding:
        return True
    return False


def parse_hex(value: str) -> Optional[Tuple[int, int, int]]:
    """Parse ``#rgb``/``#rrggbb``/``#rrggbbaa`` into an RGB tuple."""
    if not isinstance(value, str):
        return None
    raw = value.strip()
    match = _HEX_RE.match(raw)
    if not match:
        return None
    body = match.group(1)
    if len(body) == 3:
        body = "".join(ch * 2 for ch in body)
    try:
        return int(body[0:2], 16), int(body[2:4], 16), int(body[4:6], 16)
    except ValueError:
        return None


def rgb_to_hex(rgb: Tuple[int, int, int]) -> str:
    return "#{:02x}{:02x}{:02x}".format(*(max(0, min(255, int(c))) for c in rgb))


def rgb_to_ansi256(rgb: Tuple[int, int, int]) -> int:
    r, g, b = rgb
    if abs(r - g) < 8 and abs(g - b) < 8:
        gray = int(round((r + g + b) / 3.0))
        if gray < 4:
            return 16
        if gray > 246:
            return 231
        return 232 + int(round((gray - 8) / 10.0))
    ri = min(range(6), key=lambda i: abs(_CUBE_LEVELS[i] - r))
    gi = min(range(6), key=lambda i: abs(_CUBE_LEVELS[i] - g))
    bi = min(range(6), key=lambda i: abs(_CUBE_LEVELS[i] - b))
    return 16 + 36 * ri + 6 * gi + bi


def rgb_to_ansi16(rgb: Tuple[int, int, int]) -> str:
    r, g, b = rgb
    best = min(
        range(16),
        key=lambda i: (_ANSI16_RGB[i][0] - r) ** 2 + (_ANSI16_RGB[i][1] - g) ** 2 + (_ANSI16_RGB[i][2] - b) ** 2,
    )
    return _ANSI16_NAMES[best]


def _canonical_token(name: str) -> str:
    if not isinstance(name, str):
        raise TypeError("token name must be a string")
    key = name.strip().lower().replace("-", "_").replace(" ", "_")
    key = _TOKEN_ALIASES.get(key, key)
    if key not in _FALLBACK_DARK:
        # Dotted aliases (text.primary) were normalised above; also accept
        # raw dotted specification names.
        key = _TOKEN_ALIASES.get(name.strip().lower(), key.replace(".", "_"))
    return key


def _extract_color(value: Any) -> Optional[Tuple[int, int, int]]:
    """Best-effort extraction of RGB from token objects across providers."""
    if value is None:
        return None
    if isinstance(value, str):
        return parse_hex(value)
    if isinstance(value, (tuple, list)) and len(value) >= 3:
        try:
            return int(value[0]), int(value[1]), int(value[2])
        except Exception:
            return None
    for attr in ("rgb", "to_rgb", "rgb_tuple"):
        member = getattr(value, attr, None)
        if callable(member):
            try:
                got = member()
            except Exception:
                continue
            parsed = _extract_color(got)
            if parsed is not None:
                return parsed
        elif isinstance(member, (tuple, list)) and len(member) >= 3:
            try:
                return int(member[0]), int(member[1]), int(member[2])
            except Exception:
                pass
    if all(hasattr(value, ch) for ch in ("r", "g", "b")):
        try:
            return int(value.r), int(value.g), int(value.b)
        except Exception:
            pass
    hex_member = getattr(value, "hex", None)
    if isinstance(hex_member, str):
        return parse_hex(hex_member)
    hex_rgb = getattr(value, "hex_rgb", None)
    if isinstance(hex_rgb, str):
        return parse_hex(hex_rgb)
    return None


def _lookup_provider(name: str, theme: str) -> Optional[Tuple[int, int, int]]:
    """Resolve a semantic token from sibling packages if they are present."""
    candidates = []
    try:  # Run 4 studio tokens (may still be landing)
        import studio.design.tokens as studio_tokens  # type: ignore

        candidates.append(studio_tokens)
    except Exception:
        pass
    try:  # Run 2 compatible tokens (stable fallback)
        import design.tokens as design_tokens  # type: ignore

        candidates.append(design_tokens)
    except Exception:
        pass
    for module in candidates:
        # 1. theme_semantic(theme).get(name)
        for attr in ("theme_semantic", "semantic_colors", "theme_colors"):
            fn = getattr(module, attr, None)
            if not callable(fn):
                continue
            try:
                table = fn(theme)
            except Exception:
                continue
            value = None
            if hasattr(table, "get"):
                try:
                    value = table.get(name)
                except Exception:
                    value = None
                if value is None:
                    try:
                        from design.tokens import SemanticToken  # type: ignore

                        value = table.get(SemanticToken.parse(name))
                    except Exception:
                        value = None
            if value is None:
                try:
                    value = getattr(table, name, None)
                except Exception:
                    value = None
            rgb = _extract_color(value)
            if rgb is not None:
                return rgb
        # 2. semantic_map(theme) / tokens_for(theme)
        for attr in ("semantic_map", "tokens_for", "theme_tokens", "tokens"):
            fn = getattr(module, attr, None)
            if not callable(fn):
                continue
            try:
                table = fn(theme)
            except TypeError:
                try:
                    table = fn()
                except Exception:
                    continue
            except Exception:
                continue
            if isinstance(table, Mapping):
                value = table.get(name)
                rgb = _extract_color(value)
                if rgb is not None:
                    return rgb
        # 3. resolve_semantic(name, theme) / resolve_token(name, theme)
        for attr in ("resolve_semantic", "resolve_token", "get_token", "token_color"):
            fn = getattr(module, attr, None)
            if not callable(fn):
                continue
            for args in ((name, theme), (name,), (name, theme, None)):
                try:
                    value = fn(*args)
                except Exception:
                    continue
                rgb = _extract_color(value)
                if rgb is not None:
                    return rgb
    return None


def normalize_theme(value: Optional[str]) -> str:
    if value is None or not str(value).strip():
        selected = _env("QWAN_THEME") or _env("QWAN_CLI_THEME") or "dark"
    else:
        selected = str(value).strip()
    key = selected.lower().replace("_", "-").replace(" ", "-")
    if key.startswith("qwan-"):
        key = key[5:]
    if key in {"hc", "highcontrast", "high-contrast", "contrast"}:
        return "high-contrast"
    if key in {"light", "day", "qwan-light"}:
        return "light"
    if key in {"mono", "monochrome", "none", "no-color"}:
        return "monochrome"
    return "dark"


def normalize_tier(value: Optional[str] = None) -> str:
    if value is not None and str(value).strip():
        key = str(value).strip().lower().replace("_", "").replace("-", "")
        table = {
            "truecolor": "truecolor", "true": "truecolor", "24bit": "truecolor",
            "24": "truecolor", "rgb": "truecolor",
            "256": "ansi256", "ansi256": "ansi256", "8bit": "ansi256",
            "16": "ansi16", "ansi16": "ansi16", "4bit": "ansi16",
            "mono": "monochrome", "monochrome": "monochrome", "none": "monochrome",
            "nocolor": "monochrome",
        }
        return table.get(key, "truecolor")
    if env_truthy("NO_COLOR") or _env("QWAN_COLOR").lower() in {"never", "none", "0", "off"}:
        return "monochrome"
    forced = _env("QWAN_COLOR_TIER") or _env("QWAN_TIER")
    if forced:
        return normalize_tier(forced)
    if env_truthy("COLORTERM") or _env("COLORTERM").lower() in {"truecolor", "24bit"}:
        return "truecolor"
    try:
        import design.tokens as design_tokens  # type: ignore

        tier = design_tokens.detect_color_tier()
        name = getattr(tier, "value", str(tier)).lower()
        if "true" in name or "24" in name:
            return "truecolor"
        if "256" in name:
            return "ansi256"
        if "16" in name:
            return "ansi16"
        return "monochrome"
    except Exception:
        pass
    return "truecolor"


def _box_chars(style: str, ascii_glyphs: bool) -> Dict[str, str]:
    key = (style or "rounded").strip().lower()
    aliases = {"round": "rounded", "solid": "square", "single": "square", "thick": "heavy",
               "none": "ascii", "plain": "ascii", "hidden": "ascii"}
    key = aliases.get(key, key)
    if ascii_glyphs:
        return dict(_BOX_STYLES["ascii"])
    return dict(_BOX_STYLES.get(key, _BOX_STYLES["rounded"]))


# ---------------------------------------------------------------------------
# Resolver
# ---------------------------------------------------------------------------


@dataclass
class ThemeResolver:
    """Resolve semantic tokens to Rich styles, glyphs and motion timings."""

    theme: str = "dark"
    tier: str = "truecolor"
    reduced_motion: bool = False
    plain: bool = False
    ascii_glyphs: bool = False
    density: str = "comfortable"
    _cache: Dict[Tuple[Any, ...], Any] = field(default_factory=dict, repr=False, compare=False)

    @classmethod
    def detect(
        cls,
        *,
        theme: Optional[str] = None,
        tier: Optional[str] = None,
        reduced_motion: Optional[bool] = None,
        plain: bool = False,
        ascii_glyphs: Optional[bool] = None,
        density: Optional[str] = None,
    ) -> "ThemeResolver":
        resolved_theme = normalize_theme(theme)
        resolved_tier = normalize_tier(tier)
        if resolved_theme == "monochrome":
            resolved_tier = "monochrome"
        motion = env_reduced_motion() if reduced_motion is None else bool(reduced_motion)
        ascii_flag = bool(plain) if ascii_glyphs is None else bool(ascii_glyphs)
        if ascii_glyphs is None and not plain:
            ascii_flag = env_ascii_glyphs()
        dens = (density or _env("QWAN_DENSITY") or "comfortable").strip().lower()
        if dens not in {"compact", "comfortable", "spacious"}:
            dens = "comfortable"
        return cls(
            theme=resolved_theme,
            tier=resolved_tier,
            reduced_motion=bool(motion),
            plain=bool(plain),
            ascii_glyphs=ascii_flag,
            density=dens,
        )

    def derive(self, **changes: Any) -> "ThemeResolver":
        data = {
            "theme": self.theme,
            "tier": self.tier,
            "reduced_motion": self.reduced_motion,
            "plain": self.plain,
            "ascii_glyphs": self.ascii_glyphs,
            "density": self.density,
        }
        data.update(changes)
        if data.get("plain") and "ascii_glyphs" not in changes:
            data["ascii_glyphs"] = True
        return ThemeResolver(**data)

    # -- colours -----------------------------------------------------------
    def rgb(self, name: str) -> Tuple[int, int, int]:
        key = _canonical_token(name)
        cache_key = ("rgb", self.theme, key)
        if cache_key in self._cache:
            return self._cache[cache_key]
        rgb = _lookup_provider(key, self.theme)
        if rgb is None:
            table = _FALLBACK_HC if self.theme == "high-contrast" else _FALLBACK_LIGHT if self.theme == "light" else _FALLBACK_DARK
            value = table.get(key) or table.get("text") or "#e8eef6"
            rgb = parse_hex(value) or (232, 238, 246)
        self._cache[cache_key] = rgb
        return rgb

    def color(self, name: str) -> Optional[str]:
        """Return the Rich colour token for the active terminal tier."""
        if self.tier == "monochrome" or self.plain:
            return None
        cache_key = ("color", self.theme, self.tier, _canonical_token(name))
        if cache_key in self._cache:
            return self._cache[cache_key]
        rgb = self.rgb(name)
        if self.tier == "truecolor":
            value: Optional[str] = rgb_to_hex(rgb)
        elif self.tier == "ansi256":
            value = f"color({rgb_to_ansi256(rgb)})"
        else:
            value = rgb_to_ansi16(rgb)
        self._cache[cache_key] = value
        return value

    def hex(self, name: str) -> str:
        return rgb_to_hex(self.rgb(name))

    def style(
        self,
        token_name: str = "text",
        *,
        bg: Optional[str] = None,
        bold: bool = False,
        dim: bool = False,
        italic: bool = False,
        underline: bool = False,
        reverse: bool = False,
        strike: bool = False,
    ) -> str:
        """Build a Rich style string for a semantic token and background."""
        parts: List[str] = []
        if bold:
            parts.append("bold")
        if dim:
            parts.append("dim")
        if italic:
            parts.append("italic")
        if underline:
            parts.append("underline")
        if reverse:
            parts.append("reverse")
        if strike:
            parts.append("strike")
        if not self.plain and self.tier != "monochrome":
            fg = self.color(token_name)
            if fg:
                parts.append(fg)
            if bg is not None:
                bg_color = self.color(bg)
                if bg_color:
                    parts.append(f"on {bg_color}")
        elif self.tier == "monochrome" and not self.plain:
            # Monochrome tier keeps meaning through text attributes.
            key = _canonical_token(token_name)
            if key in {"accent", "focus", "success", "error", "info"}:
                if "bold" not in parts:
                    parts.append("bold")
            if key in {"text_muted", "text_subtle", "muted"}:
                if "dim" not in parts:
                    parts.append("dim")
            if key in {"warning", "link"} and not underline:
                parts.append("underline")
            if key in {"error", "accent"} and not underline and not bold:
                parts.append("underline")
        return " ".join(parts)

    def state_style(self, state: str, *, bg: Optional[str] = None, interactive: bool = False) -> str:
        key = (state or "default").lower()
        token_name = _STATE_TOKEN.get(key, "text")
        if key == "hover" and interactive:
            bg = bg or "hover"
        if key == "focus":
            return self.style("focus", bg=bg or "focus_soft", bold=True)
        if key == "disabled":
            return self.style("text_subtle", bg=bg, dim=True)
        if key == "loading":
            return self.style("info", bg=bg)
        if key == "error":
            return self.style("error", bg=bg, bold=True)
        if key == "empty":
            return self.style("text_muted", bg=bg)
        if key == "active":
            return self.style("accent", bg=bg or "accent_soft", bold=True)
        return self.style(token_name, bg=bg)

    def state_token(self, state: str) -> str:
        return _STATE_TOKEN.get((state or "default").lower(), "text")

    # -- glyphs ------------------------------------------------------------
    def glyph(self, name: str, default: Optional[str] = None) -> str:
        table = _ASCII_GLYPHS if self.ascii_glyphs else _UNICODE_GLYPHS
        key = (name or "").lower()
        if key in table:
            return table[key]
        if key in _UNICODE_GLYPHS:
            return _ASCII_GLYPHS.get(key, default if default is not None else "") if self.ascii_glyphs else _UNICODE_GLYPHS[key]
        return default if default is not None else ""

    def glyphs(self, *names: str, sep: str = "") -> str:
        return sep.join(self.glyph(name) for name in names)

    def box_chars(self, style: str = "rounded") -> Dict[str, str]:
        return _box_chars(style, self.ascii_glyphs)

    def spinner_frames(self) -> Tuple[str, ...]:
        if self.ascii_glyphs:
            return ("|", "/", "-", "\\")
        return tuple(_UNICODE_GLYPHS[f"spinner_{i}"] for i in range(10))

    def spark_levels(self) -> Tuple[str, ...]:
        if self.ascii_glyphs:
            return tuple(_ASCII_GLYPHS[f"spark_{i}"] for i in range(9))
        return tuple(_UNICODE_GLYPHS[f"spark_{i}"] for i in range(9))

    # -- motion ------------------------------------------------------------
    def duration(self, ms: int) -> int:
        return 0 if self.reduced_motion else max(0, int(ms))

    def animate(self) -> bool:
        return not self.reduced_motion

    # -- text fitting ------------------------------------------------------
    def width(self, text: str) -> int:
        return display_width(text)

    def truncate(self, text: str, width: int, ellipsis: Optional[str] = None) -> str:
        return truncate_text(text, width, ellipsis if ellipsis is not None else self.glyph("ellipsis", "..."))

    def truncate_middle(self, text: str, width: int, ellipsis: Optional[str] = None) -> str:
        return truncate_middle(text, width, ellipsis if ellipsis is not None else self.glyph("ellipsis", "..."))

    def pad(self, text: str, width: int, align: str = "left", fill: str = " ") -> str:
        return pad_text(text, width, align=align, fill=fill)

    def fit(self, text: str, width: int, align: str = "left", ellipsis: Optional[str] = None) -> str:
        return self.pad(self.truncate(text, width, ellipsis), width, align=align)

    def wrap(self, text: str, width: int) -> List[str]:
        return wrap_text(text, width)


# ---------------------------------------------------------------------------
# Display width / text helpers (width-aware, no dependencies)
# ---------------------------------------------------------------------------


def _char_width(ch: str) -> int:
    if not ch:
        return 0
    if unicodedata.combining(ch):
        return 0
    if ch in "\n\r":
        return 0
    if ch == "\t":
        return 4
    category = unicodedata.category(ch)
    if category in {"Cc", "Cf"}:
        return 0
    if unicodedata.east_asian_width(ch) in {"W", "F"}:
        return 2
    return 1


def display_width(text: str) -> int:
    total = 0
    for ch in str(text):
        total += _char_width(ch)
    return total


def truncate_text(text: str, width: int, ellipsis: str = "…") -> str:
    value = str(text)
    if width <= 0:
        return ""
    if display_width(value) <= width:
        return value
    ell_width = display_width(ellipsis)
    if ell_width >= width:
        out = ""
        used = 0
        for ch in ellipsis:
            w = _char_width(ch)
            if used + w > width:
                break
            out += ch
            used += w
        return out
    budget = width - ell_width
    out_chars: List[str] = []
    used = 0
    for ch in value:
        w = _char_width(ch)
        if used + w > budget:
            break
        out_chars.append(ch)
        used += w
    return "".join(out_chars) + ellipsis


def truncate_middle(text: str, width: int, ellipsis: str = "…") -> str:
    value = str(text)
    if width <= 0:
        return ""
    if display_width(value) <= width:
        return value
    ell_width = display_width(ellipsis)
    if ell_width >= width:
        return truncate_text(ellipsis, width, ellipsis)
    budget = width - ell_width
    left_budget = budget // 2
    right_budget = budget - left_budget
    left_chars: List[str] = []
    used = 0
    for ch in value:
        w = _char_width(ch)
        if used + w > left_budget:
            break
        left_chars.append(ch)
        used += w
    right_chars: List[str] = []
    used = 0
    for ch in reversed(value):
        w = _char_width(ch)
        if used + w > right_budget:
            break
        right_chars.append(ch)
        used += w
    return "".join(left_chars) + ellipsis + "".join(reversed(right_chars))


def pad_text(text: str, width: int, align: str = "left", fill: str = " ") -> str:
    value = str(text)
    current = display_width(value)
    if current >= width:
        return value
    gap = width - current
    fill_char = fill[0] if fill else " "
    if align == "right":
        return fill_char * gap + value
    if align == "center":
        left = gap // 2
        right = gap - left
        return fill_char * left + value + fill_char * right
    return value + fill_char * gap


def wrap_text(text: str, width: int, *, max_lines: Optional[int] = None, ellipsis: str = "…") -> List[str]:
    if width <= 0:
        return []
    lines: List[str] = []
    for raw in str(text).splitlines() or [""]:
        if display_width(raw) <= width:
            lines.append(raw)
            continue
        current = ""
        current_width = 0
        for word in raw.split(" "):
            word_w = display_width(word)
            addition = word if not current else " " + word
            add_w = display_width(addition)
            if current and current_width + add_w > width:
                lines.append(current)
                current = ""
                current_width = 0
            if word_w > width:
                chunk = ""
                chunk_w = 0
                for ch in word:
                    w = _char_width(ch)
                    if chunk and chunk_w + w > width:
                        lines.append(chunk)
                        chunk = ""
                        chunk_w = 0
                    chunk += ch
                    chunk_w += w
                current = chunk
                current_width = chunk_w
            else:
                current = word if not current else current + " " + word
                current_width = display_width(current)
        if current or not lines:
            lines.append(current)
    if max_lines is not None and len(lines) > max_lines:
        keep = max(1, max_lines)
        lines = lines[:keep]
        lines[-1] = truncate_text(lines[-1], width, ellipsis)
    return lines


def resolve_theme(
    *,
    theme: Optional[str] = None,
    tier: Optional[str] = None,
    reduced_motion: Optional[bool] = None,
    plain: bool = False,
    ascii_glyphs: Optional[bool] = None,
    density: Optional[str] = None,
) -> ThemeResolver:
    """Convenience constructor used by widgets and adapters."""
    if isinstance(theme, ThemeResolver):
        return theme
    return ThemeResolver.detect(
        theme=theme,
        tier=tier,
        reduced_motion=reduced_motion,
        plain=plain,
        ascii_glyphs=ascii_glyphs,
        density=density,
    )


__all__ = [
    "ThemeResolver",
    "resolve_theme",
    "normalize_theme",
    "normalize_tier",
    "env_reduced_motion",
    "env_ascii_glyphs",
    "parse_hex",
    "rgb_to_hex",
    "rgb_to_ansi256",
    "rgb_to_ansi16",
    "display_width",
    "truncate_text",
    "truncate_middle",
    "pad_text",
    "wrap_text",
]
