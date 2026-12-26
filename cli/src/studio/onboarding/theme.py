"""Visual tokens for the onboarding experience.

The palette mirrors the QWAN CLI dark "lab" tokens so onboarding reads as the
same product as the studio shell and splash.  Renderers use semantic tokens
only; plain output ignores colour entirely.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Mapping


@dataclass(frozen=True)
class OnboardingPalette:
    name: str
    dark: bool
    canvas: str
    canvas_alt: str
    surface: str
    raised: str
    elevated: str
    panel: str
    border_subtle: str
    border_default: str
    border_accent: str
    text_primary: str
    text_muted: str
    text_subtle: str
    text_on_accent: str
    accent: str
    accent_hover: str
    accent_soft: str
    info: str
    success: str
    warning: str
    danger: str
    code_bg: str
    code_text: str
    selection: str

    def style(self, token: str) -> str:
        mapping = {
            "canvas": self.canvas,
            "surface": self.surface,
            "raised": self.raised,
            "elevated": self.elevated,
            "panel": self.panel,
            "border": self.border_default,
            "border_accent": self.border_accent,
            "text": self.text_primary,
            "muted": self.text_muted,
            "subtle": self.text_subtle,
            "accent": self.accent,
            "accent_hover": self.accent_hover,
            "accent_soft": self.accent_soft,
            "info": self.info,
            "success": self.success,
            "warning": self.warning,
            "danger": self.danger,
            "code": self.code_text,
            "on_accent": self.text_on_accent,
            "selection": self.selection,
        }
        return mapping.get(token, self.text_primary)

    def hex(self, token: str) -> str:
        return self.style(token)


DARK = OnboardingPalette(
    name="dark",
    dark=True,
    canvas="#080c12",
    canvas_alt="#0b111a",
    surface="#0f1620",
    raised="#131c28",
    elevated="#182331",
    panel="#0f1620",
    border_subtle="#1c2836",
    border_default="#2a394a",
    border_accent="#2f7f72",
    text_primary="#e8eef6",
    text_muted="#9aa9bd",
    text_subtle="#6f7f94",
    text_on_accent="#05201a",
    accent="#57e3c2",
    accent_hover="#72eed1",
    accent_soft="#143733",
    info="#62b6ff",
    success="#47df9a",
    warning="#f6be5c",
    danger="#ff6f7f",
    code_bg="#070c12",
    code_text="#c9d5e4",
    selection="#17413d",
)

LIGHT = OnboardingPalette(
    name="light",
    dark=False,
    canvas="#f7f8fa",
    canvas_alt="#eef1f5",
    surface="#ffffff",
    raised="#f3f5f8",
    elevated="#e9edf3",
    panel="#ffffff",
    border_subtle="#d8dee7",
    border_default="#c2cad6",
    border_accent="#0f766e",
    text_primary="#16202b",
    text_muted="#526173",
    text_subtle="#748396",
    text_on_accent="#ffffff",
    accent="#0f766e",
    accent_hover="#0b5f59",
    accent_soft="#d9f4ef",
    info="#2563eb",
    success="#15803d",
    warning="#a16207",
    danger="#be123c",
    code_bg="#eef2f7",
    code_text="#1f2937",
    selection="#cdebe7",
)

MONO = OnboardingPalette(
    name="mono",
    dark=True,
    canvas="#000000",
    canvas_alt="#000000",
    surface="#000000",
    raised="#000000",
    elevated="#000000",
    panel="#000000",
    border_subtle="#555555",
    border_default="#888888",
    border_accent="#ffffff",
    text_primary="#ffffff",
    text_muted="#cccccc",
    text_subtle="#888888",
    text_on_accent="#000000",
    accent="#ffffff",
    accent_hover="#ffffff",
    accent_soft="#333333",
    info="#ffffff",
    success="#ffffff",
    warning="#ffffff",
    danger="#ffffff",
    code_bg="#000000",
    code_text="#ffffff",
    selection="#333333",
)

ANSI = OnboardingPalette(
    name="ansi",
    dark=True,
    canvas="black",
    canvas_alt="black",
    surface="black",
    raised="black",
    elevated="black",
    panel="black",
    border_subtle="bright_black",
    border_default="bright_black",
    border_accent="cyan",
    text_primary="bright_white",
    text_muted="white",
    text_subtle="bright_black",
    text_on_accent="black",
    accent="bright_cyan",
    accent_hover="bright_cyan",
    accent_soft="cyan",
    info="bright_blue",
    success="bright_green",
    warning="bright_yellow",
    danger="bright_red",
    code_bg="black",
    code_text="white",
    selection="cyan",
)


def resolve_palette(
    *,
    theme: str | None = None,
    env: Mapping[str, str] | None = None,
    color: bool = True,
) -> OnboardingPalette:
    """Resolve a palette from explicit theme, environment, and colour support."""
    env = os.environ if env is None else env
    name = (theme or env.get("QWAN_ONBOARDING_THEME") or env.get("QWAN_THEME") or "dark").strip().lower()
    if env.get("NO_COLOR") is not None and not theme:
        return MONO
    if env.get("FORCE_COLOR") in ("0", "false", "no", "off") and not theme:
        return MONO
    if not color:
        return MONO
    if name in ("light", "qwan-light", "dawn"):
        return LIGHT
    if name in ("mono", "monochrome", "qwan-mono", "none"):
        return MONO
    if name in ("ansi", "ansi16", "16"):
        return ANSI
    return DARK


__all__ = [
    "ANSI",
    "DARK",
    "LIGHT",
    "MONO",
    "OnboardingPalette",
    "resolve_palette",
]
