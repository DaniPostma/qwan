"""Theme metadata shared by the Textual app and Rich/plain fallback."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ThemeColors:
    name: str
    label: str
    dark: bool
    accent: str
    background: str
    foreground: str
    muted: str
    success: str
    warning: str
    error: str


THEMES: dict[str, ThemeColors] = {
    "dark": ThemeColors(
        name="dark",
        label="Dark",
        dark=True,
        accent="cyan",
        background="#0f1216",
        foreground="#e6e6e6",
        muted="#8b949e",
        success="green",
        warning="yellow",
        error="red",
    ),
    "light": ThemeColors(
        name="light",
        label="Light",
        dark=False,
        accent="blue",
        background="#f7f8fa",
        foreground="#1f2328",
        muted="#57606a",
        success="green",
        warning="dark_orange",
        error="red",
    ),
}


def get_theme(name: str) -> ThemeColors:
    return THEMES.get(name, THEMES["dark"])


def other_theme(name: str) -> str:
    return "light" if name == "dark" else "dark"
