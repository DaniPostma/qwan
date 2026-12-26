"""Theming, colour tiers, and motion policy for the Studio shell.

The shell prefers the shared ``design.tokens`` values when importable and
falls back to its own complete semantic palette otherwise.  No component
outside this module hard-codes colour values.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Any, Iterable, Mapping, Optional

from .models import Tone


class ColorTier(str, Enum):
    """Terminal colour capability."""

    TRUECOLOR = "truecolor"
    ANSI256 = "ansi256"
    ANSI16 = "ansi16"
    MONOCHROME = "monochrome"

    @classmethod
    def parse(cls, value: Any) -> "ColorTier":
        if isinstance(value, cls):
            return value
        text = str(value or "").strip().lower()
        aliases = {
            "truecolor": cls.TRUECOLOR,
            "24bit": cls.TRUECOLOR,
            "true": cls.TRUECOLOR,
            "256": cls.ANSI256,
            "ansi256": cls.ANSI256,
            "16": cls.ANSI16,
            "ansi16": cls.ANSI16,
            "color": cls.ANSI16,
            "none": cls.MONOCHROME,
            "mono": cls.MONOCHROME,
            "monochrome": cls.MONOCHROME,
            "no": cls.MONOCHROME,
        }
        return aliases.get(text, cls.TRUECOLOR)


# ---------------------------------------------------------------------------
# Built-in palettes (centralised here; mirrors docs/spec/cli-theme.md)
# ---------------------------------------------------------------------------

_DARK_TOKENS: dict[str, str] = {
    "background": "#080c12",
    "background_alt": "#0b111a",
    "surface": "#0f1620",
    "surface_raised": "#131c28",
    "elevated": "#182331",
    "inset": "#0a1018",
    "hover": "#16202d",
    "active": "#143733",
    "overlay": "#03060a",
    "border_subtle": "#1c2836",
    "border": "#243244",
    "border_strong": "#33475e",
    "border_accent": "#2f8f83",
    "text": "#e8eef6",
    "text_primary": "#e8eef6",
    "text_secondary": "#b8c4d4",
    "text_muted": "#8a9bb0",
    "text_subtle": "#63758b",
    "text_inverse": "#081016",
    "text_on_accent": "#04120f",
    "link": "#57e3c2",
    "accent": "#57e3c2",
    "accent_hover": "#7af0d3",
    "accent_pressed": "#3fc9aa",
    "accent_contrast": "#04120f",
    "accent_soft": "#143733",
    "accent_border": "#2f8f83",
    "neutral": "#9fb0c3",
    "neutral_soft": "#1a2432",
    "info": "#6cb6ff",
    "info_soft": "#12283f",
    "success": "#63d99a",
    "success_soft": "#123326",
    "warning": "#f2b65a",
    "warning_soft": "#3a2a12",
    "error": "#ff6b7a",
    "error_soft": "#3a1720",
    "danger": "#ff6b7a",
    "muted": "#8a9bb0",
    "focus": "#57e3c2",
    "focus_ring": "#57e3c2",
    "selection": "#143733",
    "scrollbar": "#2c3d51",
    "scrollbar_hover": "#3d546e",
    "shadow": "#020408",
    "code_bg": "#0c1420",
    "code_text": "#d5e0ee",
    "code_muted": "#7b8da4",
    "gradient_start": "#57e3c2",
    "gradient_mid": "#6cb6ff",
    "gradient_end": "#a78bfa",
}

_LIGHT_TOKENS: dict[str, str] = {
    "background": "#f7f9fc",
    "background_alt": "#eef2f8",
    "surface": "#ffffff",
    "surface_raised": "#ffffff",
    "elevated": "#ffffff",
    "inset": "#f0f4fa",
    "hover": "#e6eef8",
    "active": "#d7f2ec",
    "overlay": "#182331",
    "border_subtle": "#dbe4ef",
    "border": "#c6d3e2",
    "border_strong": "#9db0c6",
    "border_accent": "#078672",
    "text": "#122033",
    "text_primary": "#122033",
    "text_secondary": "#33465c",
    "text_muted": "#52657a",
    "text_subtle": "#74869b",
    "text_inverse": "#f7f9fc",
    "text_on_accent": "#ffffff",
    "link": "#078672",
    "accent": "#078672",
    "accent_hover": "#0a9c84",
    "accent_pressed": "#056a5b",
    "accent_contrast": "#ffffff",
    "accent_soft": "#d7f2ec",
    "accent_border": "#078672",
    "neutral": "#52657a",
    "neutral_soft": "#e9eef5",
    "info": "#1b6fc4",
    "info_soft": "#e0efff",
    "success": "#1c7f52",
    "success_soft": "#dff5e9",
    "warning": "#9a6410",
    "warning_soft": "#fff1d6",
    "error": "#c4314b",
    "error_soft": "#ffe2e7",
    "danger": "#c4314b",
    "muted": "#52657a",
    "focus": "#078672",
    "focus_ring": "#078672",
    "selection": "#d7f2ec",
    "scrollbar": "#b9c7d8",
    "scrollbar_hover": "#94a8be",
    "shadow": "#b8c4d4",
    "code_bg": "#f1f5fb",
    "code_text": "#1c2b3d",
    "code_muted": "#6a7c91",
    "gradient_start": "#078672",
    "gradient_mid": "#1b6fc4",
    "gradient_end": "#6b4fd8",
}

_HIGH_CONTRAST_TOKENS: dict[str, str] = {
    **_DARK_TOKENS,
    "background": "#000000",
    "background_alt": "#000000",
    "surface": "#000000",
    "surface_raised": "#0a0a0a",
    "elevated": "#0d0d0d",
    "inset": "#000000",
    "hover": "#1f1f1f",
    "active": "#173a36",
    "border_subtle": "#5a5a5a",
    "border": "#9a9a9a",
    "border_strong": "#ffffff",
    "border_accent": "#5fffe0",
    "text": "#ffffff",
    "text_primary": "#ffffff",
    "text_secondary": "#f0f0f0",
    "text_muted": "#c8c8c8",
    "text_subtle": "#a8a8a8",
    "text_inverse": "#000000",
    "text_on_accent": "#000000",
    "link": "#5fffe0",
    "accent": "#5fffe0",
    "accent_hover": "#9dfff0",
    "accent_pressed": "#3fe0c4",
    "accent_soft": "#173a36",
    "accent_border": "#5fffe0",
    "neutral": "#e0e0e0",
    "neutral_soft": "#262626",
    "info": "#8fd3ff",
    "info_soft": "#102c44",
    "success": "#8dffb8",
    "success_soft": "#10351f",
    "warning": "#ffd479",
    "warning_soft": "#3b2b08",
    "error": "#ff9aa5",
    "error_soft": "#401018",
    "danger": "#ff9aa5",
    "muted": "#c8c8c8",
    "focus": "#ffffff",
    "focus_ring": "#ffffff",
    "selection": "#173a36",
    "code_bg": "#0a0a0a",
    "code_text": "#ffffff",
    "code_muted": "#c8c8c8",
    "gradient_start": "#5fffe0",
    "gradient_mid": "#8fd3ff",
    "gradient_end": "#ffffff",
}

_MONO_TOKENS: dict[str, str] = {
    "background": "#000000",
    "background_alt": "#000000",
    "surface": "#000000",
    "surface_raised": "#111111",
    "elevated": "#161616",
    "inset": "#000000",
    "hover": "#222222",
    "active": "#303030",
    "overlay": "#000000",
    "border_subtle": "#4a4a4a",
    "border": "#6e6e6e",
    "border_strong": "#b0b0b0",
    "border_accent": "#e0e0e0",
    "text": "#f0f0f0",
    "text_primary": "#f0f0f0",
    "text_secondary": "#d0d0d0",
    "text_muted": "#a8a8a8",
    "text_subtle": "#808080",
    "text_inverse": "#000000",
    "text_on_accent": "#000000",
    "link": "#f0f0f0",
    "accent": "#f0f0f0",
    "accent_hover": "#ffffff",
    "accent_pressed": "#c0c0c0",
    "accent_contrast": "#000000",
    "accent_soft": "#2a2a2a",
    "accent_border": "#e0e0e0",
    "neutral": "#c0c0c0",
    "neutral_soft": "#202020",
    "info": "#d0d0d0",
    "info_soft": "#242424",
    "success": "#e8e8e8",
    "success_soft": "#242424",
    "warning": "#ffffff",
    "warning_soft": "#303030",
    "error": "#ffffff",
    "error_soft": "#383838",
    "danger": "#ffffff",
    "muted": "#a8a8a8",
    "focus": "#ffffff",
    "focus_ring": "#ffffff",
    "selection": "#303030",
    "scrollbar": "#606060",
    "scrollbar_hover": "#909090",
    "shadow": "#000000",
    "code_bg": "#111111",
    "code_text": "#f0f0f0",
    "code_muted": "#a8a8a8",
    "gradient_start": "#ffffff",
    "gradient_mid": "#cccccc",
    "gradient_end": "#999999",
}


@dataclass(frozen=True)
class ShellTheme:
    """A complete semantic theme consumed by shell renderers."""

    name: str
    label: str
    dark: bool = True
    description: str = ""
    tokens: Mapping[str, str] = field(default_factory=dict)

    def color(self, token: str, fallback: str = "") -> str:
        key = str(token).replace("-", "_")
        if key in self.tokens:
            return self.tokens[key]
        alias = _TOKEN_ALIASES.get(key)
        if alias and alias in self.tokens:
            return self.tokens[alias]
        if fallback:
            return fallback
        return self.tokens.get("text", "#ffffff")

    def token(self, token: str, fallback: str = "") -> str:
        return self.color(token, fallback)

    def tone_token(self, tone: Tone) -> str:
        return {
            Tone.NEUTRAL: "text_muted",
            Tone.INFO: "info",
            Tone.SUCCESS: "success",
            Tone.WARNING: "warning",
            Tone.ERROR: "error",
            Tone.ACCENT: "accent",
        }.get(tone, "text")

    def tone_color(self, tone: Tone) -> str:
        return self.color(self.tone_token(tone))

    def with_overrides(self, **overrides: str) -> "ShellTheme":
        merged = dict(self.tokens)
        merged.update({k.replace("-", "_"): v for k, v in overrides.items()})
        return replace(self, tokens=merged)

    def rich_style(self, token: str, *, bold: bool = False, dim: bool = False) -> Any:
        """Return a Rich ``Style`` for *token* (raises if Rich is absent)."""

        from rich.style import Style  # lazy import

        return Style(color=self.color(token), bold=bold, dim=dim)

    def rich_text_style(self, token: str, background: str = "", **attrs: Any) -> Any:
        from rich.style import Style  # lazy import

        kwargs: dict[str, Any] = {"color": self.color(token), **attrs}
        if background:
            kwargs["bgcolor"] = self.color(background)
        return Style(**kwargs)

    def textual_variables(self) -> dict[str, str]:
        """Flat mapping suitable for Textual ``App.CSS`` variables."""

        return {f"qwan-{key.replace('_', '-')}": value for key, value in self.tokens.items()}

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "label": self.label,
            "dark": self.dark,
            "description": self.description,
            "tokens": dict(self.tokens),
        }


_TOKEN_ALIASES: dict[str, str] = {
    "canvas": "background",
    "canvas_alt": "background_alt",
    "raised": "surface_raised",
    "border_default": "border",
    "muted": "text_muted",
    "focus": "focus_ring",
    "danger": "error",
    "text_dim": "text_muted",
    "bg": "background",
}


def _try_design_tokens(name: str) -> Optional[Mapping[str, str]]:
    """Optionally pull semantic colours from ``design.tokens``.

    Any import or lookup failure is treated as "design system unavailable" so
    the shell remains standalone.
    """

    try:
        from design.tokens import SemanticToken, ThemeName, theme_semantic  # type: ignore

        mapping = {
            "qwan-dark": ThemeName.DARK,
            "qwan-light": ThemeName.LIGHT,
            "qwan-high-contrast": ThemeName.HIGH_CONTRAST,
        }
        theme_name = mapping.get(name)
        if theme_name is None:
            return None
        sem = theme_semantic(theme_name)
        out: dict[str, str] = {}
        for token in SemanticToken:
            try:
                value = sem.get(token)
                out[token.value] = value.hex_rgb if hasattr(value, "hex_rgb") else str(value)
            except Exception:
                continue
        return out or None
    except Exception:
        return None


def _build_themes() -> dict[str, ShellTheme]:
    dark_tokens = dict(_DARK_TOKENS)
    light_tokens = dict(_LIGHT_TOKENS)
    hc_tokens = dict(_HIGH_CONTRAST_TOKENS)
    # Blend shared design tokens where available, keeping shell-specific names.
    for base, name in (
        (dark_tokens, "qwan-dark"),
        (light_tokens, "qwan-light"),
        (hc_tokens, "qwan-high-contrast"),
    ):
        shared = _try_design_tokens(name)
        if shared:
            for key, value in shared.items():
                base.setdefault(key, value)
    return {
        "qwan-dark": ShellTheme(
            name="qwan-dark",
            label="QWAN Dark",
            dark=True,
            description="Calm deep blue-black lab palette with a mint-teal accent.",
            tokens=dark_tokens,
        ),
        "qwan-light": ShellTheme(
            name="qwan-light",
            label="QWAN Light",
            dark=False,
            description="Bright paper surfaces with deep teal accent and dark ink.",
            tokens=light_tokens,
        ),
        "qwan-high-contrast": ShellTheme(
            name="qwan-high-contrast",
            label="QWAN High Contrast",
            dark=True,
            description="Maximum contrast for low-light and accessibility needs.",
            tokens=hc_tokens,
        ),
        "qwan-mono": ShellTheme(
            name="qwan-mono",
            label="QWAN Mono",
            dark=True,
            description="Monochrome palette relying on glyphs and weight.",
            tokens=dict(_MONO_TOKENS),
        ),
    }


THEMES: dict[str, ShellTheme] = _build_themes()
DEFAULT_THEME = "qwan-dark"
THEME_NAMES: tuple[str, ...] = tuple(THEMES.keys())


def list_themes() -> tuple[str, ...]:
    return THEME_NAMES


def resolve_theme(name: Optional[str] = None, *, env: Optional[Mapping[str, str]] = None) -> ShellTheme:
    """Resolve a theme name, falling back to ``QWAN_THEME`` then default."""

    source = os.environ if env is None else env
    candidate = name or source.get("QWAN_THEME") or source.get("QWAN_STUDIO_THEME") or DEFAULT_THEME
    key = str(candidate).strip().lower().replace("_", "-")
    aliases = {
        "dark": "qwan-dark",
        "light": "qwan-light",
        "high-contrast": "qwan-high-contrast",
        "contrast": "qwan-high-contrast",
        "mono": "qwan-mono",
        "monochrome": "qwan-mono",
    }
    key = aliases.get(key, key)
    return THEMES.get(key, THEMES[DEFAULT_THEME])


class ThemeManager:
    """Session theme registry with cycling and plugin registration."""

    def __init__(self, current: Optional[str] = None, *, env: Optional[Mapping[str, str]] = None) -> None:
        self._themes: dict[str, ShellTheme] = dict(THEMES)
        self._order: list[str] = list(THEME_NAMES)
        self._current = resolve_theme(current, env=env).name

    @property
    def current(self) -> ShellTheme:
        return self._themes[self._current]

    @property
    def current_name(self) -> str:
        return self._current

    def names(self) -> tuple[str, ...]:
        return tuple(self._order)

    def get(self, name: str) -> ShellTheme:
        return self._themes.get(str(name), self._themes[DEFAULT_THEME])

    def register(self, theme: ShellTheme, *, select: bool = False) -> None:
        if not theme.name:
            raise ValueError("theme name must be non-empty")
        if theme.name not in self._themes:
            self._order.append(theme.name)
        self._themes[theme.name] = theme
        if select:
            self._current = theme.name

    def select(self, name: str) -> ShellTheme:
        key = str(name).strip().lower()
        if key not in self._themes:
            raise KeyError(f"unknown theme: {name}")
        self._current = key
        return self._themes[key]

    def cycle(self, step: int = 1) -> ShellTheme:
        if not self._order:
            return self.current
        index = self._order.index(self._current) if self._current in self._order else 0
        self._current = self._order[(index + int(step)) % len(self._order)]
        return self.current


# ---------------------------------------------------------------------------
# Capability detection
# ---------------------------------------------------------------------------

_TRUE_VALUES = frozenset({"1", "true", "yes", "on"})
_FALSE_VALUES = frozenset({"0", "false", "no", "off", ""})


def detect_color_tier(
    *,
    env: Optional[Mapping[str, str]] = None,
    no_color: bool = False,
    force_color: Optional[str] = None,
    is_tty: bool = True,
) -> ColorTier:
    """Detect terminal colour capability with an optional explicit override."""

    source = os.environ if env is None else env
    if force_color:
        return ColorTier.parse(force_color)
    if no_color or source.get("NO_COLOR", ""):
        return ColorTier.MONOCHROME
    if source.get("TERM", "").lower() == "dumb":
        return ColorTier.MONOCHROME
    if not is_tty and not source.get("FORCE_COLOR"):
        return ColorTier.MONOCHROME
    colorterm = source.get("COLORTERM", "").lower()
    term = source.get("TERM", "").lower()
    if colorterm in ("truecolor", "24bit"):
        return ColorTier.TRUECOLOR
    if "truecolor" in term or "direct" in term:
        return ColorTier.TRUECOLOR
    if source.get("WT_SESSION") or "256" in term or "kitty" in term:
        return ColorTier.ANSI256
    if source.get("FORCE_COLOR") in ("3", "true", "yes"):
        return ColorTier.TRUECOLOR
    if source.get("FORCE_COLOR") in ("2",):
        return ColorTier.ANSI256
    if source.get("FORCE_COLOR") in ("1",):
        return ColorTier.ANSI16
    if source.get("COLORTERM", "").lower() in ("yes", "true"):
        return ColorTier.ANSI16
    return ColorTier.ANSI16


_ANSI16_NAMES: dict[str, str] = {
    "accent": "bright_cyan",
    "success": "bright_green",
    "info": "bright_blue",
    "warning": "bright_yellow",
    "error": "bright_red",
    "danger": "bright_red",
    "text": "white",
    "text_primary": "white",
    "text_secondary": "white",
    "text_muted": "grey70",
    "muted": "grey70",
    "text_subtle": "grey50",
    "border": "grey50",
    "border_subtle": "grey35",
    "border_strong": "white",
    "background": "black",
    "background_alt": "black",
    "surface": "black",
    "surface_raised": "grey11",
    "elevated": "grey15",
    "selection": "cyan",
    "accent_soft": "dark_cyan",
    "focus_ring": "bright_cyan",
}


def ansi16_color(token: str) -> str:
    key = str(token).replace("-", "_")
    return _ANSI16_NAMES.get(key, _ANSI16_NAMES.get(_TOKEN_ALIASES.get(key, ""), "white"))


@dataclass
class ShellStyle:
    """Renderer-neutral style intent for one canvas segment."""

    fg: str = ""
    bg: str = ""
    bold: bool = False
    dim: bool = False
    underline: bool = False
    reverse: bool = False
    italic: bool = False

    def merged(self, **changes: Any) -> "ShellStyle":
        data = {
            "fg": self.fg,
            "bg": self.bg,
            "bold": self.bold,
            "dim": self.dim,
            "underline": self.underline,
            "reverse": self.reverse,
            "italic": self.italic,
        }
        data.update(changes)
        return ShellStyle(**data)

    def is_plain(self) -> bool:
        return not any(
            (self.fg, self.bg, self.bold, self.dim, self.underline, self.reverse, self.italic)
        )


@dataclass
class StyleResolver:
    """Resolve semantic token names into :class:`ShellStyle` for a tier."""

    theme: ShellTheme = field(default_factory=lambda: THEMES[DEFAULT_THEME])
    tier: ColorTier = ColorTier.TRUECOLOR
    no_color: bool = False

    def color_for(self, token: str, *, background: bool = False) -> str:
        if self.no_color or self.tier is ColorTier.MONOCHROME:
            return ""
        if self.tier is ColorTier.ANSI16:
            return ansi16_color(token)
        # ANSI-256 and truecolor both accept hex in Rich; terminals down-convert.
        return self.theme.color(token)

    def style(
        self,
        fg: Optional[str] = None,
        bg: Optional[str] = None,
        *,
        bold: bool = False,
        dim: bool = False,
        underline: bool = False,
        reverse: bool = False,
        italic: bool = False,
    ) -> ShellStyle:
        return ShellStyle(
            fg=self.color_for(fg) if fg else "",
            bg=self.color_for(bg, background=True) if bg else "",
            bold=bold,
            dim=dim,
            underline=underline,
            reverse=reverse,
            italic=italic,
        )

    def tone(self, tone: Tone, *, bold: bool = False) -> ShellStyle:
        if self.no_color or self.tier is ColorTier.MONOCHROME:
            return ShellStyle(bold=bold or tone in (Tone.ERROR, Tone.WARNING))
        return self.style(self.theme.tone_token(tone), bold=bold)

    def rich_style(self, style: ShellStyle) -> Any:
        from rich.style import Style  # lazy import

        return Style(
            color=style.fg or None,
            bgcolor=style.bg or None,
            bold=style.bold,
            dim=style.dim,
            underline=style.underline,
            reverse=style.reverse,
            italic=style.italic,
        )


# ---------------------------------------------------------------------------
# Motion policy
# ---------------------------------------------------------------------------

_DURATIONS = {
    "instant": 60,
    "fast": 120,
    "base": 180,
    "slow": 280,
    "slower": 450,
    "modal_open": 160,
    "modal_close": 100,
    "palette_open": 120,
    "palette_close": 60,
    "toast_enter": 160,
    "toast_exit": 160,
    "toast_dwell": 4000,
    "toast_warning_dwell": 6000,
}


@dataclass(frozen=True)
class MotionConfig:
    """Reduced-motion aware duration table."""

    reduced: bool = False

    def duration(self, name: str, default: int = 0) -> int:
        if self.reduced:
            return 0
        return int(_DURATIONS.get(name, default))

    def dwell(self, tone: Tone) -> int:
        """Toast dwell is content, not motion, so it survives reduced motion."""

        if tone is Tone.ERROR:
            return 0  # sticky until dismissed
        if tone is Tone.WARNING:
            return _DURATIONS["toast_warning_dwell"]
        return _DURATIONS["toast_dwell"]


def resolve_reduced_motion(
    flag: Optional[bool] = None,
    *,
    env: Optional[Mapping[str, str]] = None,
) -> bool:
    """Resolve reduced motion from explicit flag, env vars, or CI/TERM."""

    if flag is not None:
        return bool(flag)
    source = os.environ if env is None else env
    for key in ("QWAN_REDUCED_MOTION", "QWAN_REDUCE_MOTION", "QWAN_NO_MOTION"):
        value = source.get(key)
        if value is not None:
            lowered = value.strip().lower()
            if lowered in _TRUE_VALUES:
                return True
            if lowered in _FALSE_VALUES:
                return False
    if source.get("CI") or source.get("TERM", "").lower() == "dumb":
        return True
    return False


def resolve_motion(
    *,
    no_motion: Optional[bool] = None,
    env: Optional[Mapping[str, str]] = None,
) -> MotionConfig:
    try:
        from design.motion import resolve_reduced_motion as design_reduced  # type: ignore

        if no_motion is None:
            return MotionConfig(bool(design_reduced()))
    except Exception:
        return MotionConfig(resolve_reduced_motion(no_motion, env=env))
    return MotionConfig(resolve_reduced_motion(no_motion, env=env))


def resolve_glyph_mode(
    *,
    ascii_mode: Optional[bool] = None,
    env: Optional[Mapping[str, str]] = None,
) -> bool:
    """Return True when ASCII glyphs should be used."""

    if ascii_mode is not None:
        return bool(ascii_mode)
    source = os.environ if env is None else env
    mode = source.get("QWAN_GLYPH_MODE", "").strip().lower()
    if mode in ("ascii", "plain"):
        return True
    if mode in ("unicode", "utf8", "utf-8", "nerd"):
        return False
    if source.get("TERM", "").lower() in ("dumb", "linux"):
        return True
    encoding = (source.get("LC_ALL") or source.get("LC_CTYPE") or source.get("LANG") or "").lower()
    if encoding and "utf" not in encoding and "utf-8" not in encoding:
        return True
    return False


__all__ = [
    "ColorTier",
    "DEFAULT_THEME",
    "MotionConfig",
    "ShellStyle",
    "ShellTheme",
    "StyleResolver",
    "THEMES",
    "THEME_NAMES",
    "ThemeManager",
    "ansi16_color",
    "detect_color_tier",
    "list_themes",
    "resolve_glyph_mode",
    "resolve_motion",
    "resolve_reduced_motion",
    "resolve_theme",
]
