"""Palette visual tokens with plain/ASCII/color-tier fallbacks."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Optional


THEME_ALIASES = {
    "dark": "qwan-dark",
    "midnight": "qwan-dark",
    "default": "qwan-dark",
    "light": "qwan-light",
    "dawn": "qwan-light",
    "high-contrast": "qwan-high-contrast",
    "high_contrast": "qwan-high-contrast",
    "hc": "qwan-high-contrast",
    "contrast": "qwan-high-contrast",
    "mono": "qwan-mono",
    "monochrome": "qwan-mono",
}


@dataclass(frozen=True)
class PaletteTheme:
    name: str = "qwan-dark"
    tier: str = "truecolor"  # truecolor | 256 | 16 | mono
    background: str = "#0b1017"
    elevated: str = "#182331"
    overlay: str = "#0b1017"
    border: str = "#26374d"
    accent: str = "#5eead4"
    accent_soft: str = "#123c3a"
    text: str = "#e8eef6"
    text_secondary: str = "#b3c1d1"
    text_muted: str = "#7c8ea3"
    danger: str = "#f87171"
    warning: str = "#fbbf24"
    success: str = "#4ade80"
    highlight: str = "#5eead4"

    def rich_style(self, role: str = "text", *, bold: bool = False, underline: bool = False, dim: bool = False) -> str:
        colors = {
            "background": self.background,
            "elevated": self.elevated,
            "overlay": self.overlay,
            "border": self.border,
            "accent": self.accent,
            "accent_soft": self.accent_soft,
            "text": self.text,
            "text_secondary": self.text_secondary,
            "text_muted": self.text_muted,
            "danger": self.danger,
            "warning": self.warning,
            "success": self.success,
            "highlight": self.highlight,
        }
        color = colors.get(role, colors["text"])
        if self.tier == "mono":
            color = "white" if role not in ("text_muted", "danger") else ("bright_white" if role == "text_muted" else "red")
        style = f"fg:{color}" if str(color).startswith("#") else f"fg:{color}"
        if bold:
            style += " bold"
        if underline:
            style += " underline"
        if dim:
            style += " dim"
        return style

    def to_dict(self) -> dict[str, str]:
        return {
            "name": self.name,
            "tier": self.tier,
            "background": self.background,
            "elevated": self.elevated,
            "border": self.border,
            "accent": self.accent,
            "accent_soft": self.accent_soft,
            "text": self.text,
            "text_secondary": self.text_secondary,
            "text_muted": self.text_muted,
            "danger": self.danger,
            "warning": self.warning,
            "success": self.success,
        }


_THEMES: dict[str, PaletteTheme] = {
    "qwan-dark": PaletteTheme(),
    "qwan-light": PaletteTheme(
        name="qwan-light",
        background="#f7f5f0",
        elevated="#ffffff",
        overlay="#f7f5f0",
        border="#c9c2b6",
        accent="#0f766e",
        accent_soft="#ccfbf1",
        text="#1f2933",
        text_secondary="#4b5563",
        text_muted="#6b7280",
        danger="#b91c1c",
        warning="#b45309",
        success="#15803d",
        highlight="#0f766e",
    ),
    "qwan-high-contrast": PaletteTheme(
        name="qwan-high-contrast",
        background="#000000",
        elevated="#000000",
        overlay="#000000",
        border="#ffffff",
        accent="#ffff00",
        accent_soft="#333300",
        text="#ffffff",
        text_secondary="#ffffff",
        text_muted="#e0e0e0",
        danger="#ff5555",
        warning="#ffcc00",
        success="#55ff55",
        highlight="#ffff00",
    ),
    "qwan-mono": PaletteTheme(
        name="qwan-mono",
        tier="mono",
        background="black",
        elevated="black",
        overlay="black",
        border="white",
        accent="bright_white",
        accent_soft="black",
        text="white",
        text_secondary="white",
        text_muted="bright_black",
        danger="red",
        warning="yellow",
        success="green",
        highlight="bright_white",
    ),
}


def resolve_theme(
    name: str = "qwan-dark",
    *,
    tier: str = "truecolor",
    no_color: bool = False,
    ascii_only: bool = False,
    env: Optional[Mapping[str, str]] = None,
) -> PaletteTheme:
    """Resolve a palette theme by name, color tier, and accessibility flags."""

    raw = str(name or "qwan-dark").strip().lower()
    canonical = THEME_ALIASES.get(raw, raw)
    base = _THEMES.get(canonical) or _THEMES["qwan-dark"]
    effective_tier = "mono" if (no_color or ascii_only) else str(tier or base.tier)
    if effective_tier not in ("truecolor", "256", "16", "mono"):
        effective_tier = "truecolor"
    if effective_tier == base.tier:
        return base
    return PaletteTheme(
        name=base.name,
        tier=effective_tier,
        background=base.background,
        elevated=base.elevated,
        overlay=base.overlay,
        border=base.border,
        accent=base.accent,
        accent_soft=base.accent_soft,
        text=base.text,
        text_secondary=base.text_secondary,
        text_muted=base.text_muted,
        danger=base.danger,
        warning=base.warning,
        success=base.success,
        highlight=base.highlight,
    )


def theme_names() -> tuple[str, ...]:
    return tuple(_THEMES.keys())


__all__ = ["PaletteTheme", "THEME_ALIASES", "resolve_theme", "theme_names"]
