"""Theme definitions for the QWAN training dashboard TUI.

The dashboard is usable standalone (all colours have dark fallbacks) and is
also easy to re-skin from the shell/design layer: pass a ``Theme`` instance or
one of the built-in theme names to :func:`get_theme`.
"""

from __future__ import annotations

from dataclasses import dataclass, fields
from typing import Dict, Mapping, Optional


@dataclass(frozen=True)
class Theme:
    """A complete colour token set consumed by every dashboard widget."""

    name: str
    label: str
    dark: bool = True

    # Surfaces
    bg: str = "#0b0f14"
    panel: str = "#101720"
    panel_alt: str = "#151f2b"
    header_bg: str = "#132234"
    border: str = "#26384c"
    border_focus: str = "#4cc9f0"
    selection_bg: str = "#1d3a57"

    # Text
    text: str = "#e6edf3"
    muted: str = "#9fb0c3"
    dim: str = "#64748b"
    inverse_text: str = "#06121c"

    # Semantic colours
    accent: str = "#4cc9f0"
    accent_alt: str = "#a78bfa"
    success: str = "#4ade80"
    warning: str = "#fbbf24"
    danger: str = "#f87171"
    info: str = "#60a5fa"

    # Charts
    chart_loss: str = "#4cc9f0"
    chart_loss_val: str = "#a78bfa"
    chart_lr: str = "#fbbf24"
    chart_grad: str = "#fb7185"
    chart_grid: str = "#223142"
    chart_axis: str = "#64748b"

    # Progress / bars
    bar_fill: str = "#4cc9f0"
    bar_empty: str = "#1d2a38"

    # Status badges
    status_idle: str = "#9fb0c3"
    status_running: str = "#4ade80"
    status_paused: str = "#fbbf24"
    status_completed: str = "#60a5fa"
    status_failed: str = "#f87171"
    status_stopped: str = "#94a3b8"

    def color(self, token: str, default: str = "#e6edf3") -> str:
        """Return a colour by token name with a safe fallback."""
        value = getattr(self, token, None)
        if isinstance(value, str) and value:
            return value
        return default


def theme_from_mapping(
    name: str,
    values: Mapping[str, str],
    *,
    label: Optional[str] = None,
    dark: bool = True,
) -> Theme:
    """Build a :class:`Theme` from a loose token mapping (design-system hook).

    Unknown keys are ignored; recognised dataclass fields are overlaid on a
    dark base theme. This lets an embedding shell pass its ``--qw-*`` token
    mapping or a partial palette without importing the dashboard's internals.
    """
    known = {f.name for f in fields(Theme)}
    kwargs: Dict[str, object] = {"name": name, "label": label or name.replace("_", " ").title(), "dark": dark}
    for key, value in values.items():
        if key in known and isinstance(value, str) and value:
            kwargs[key] = value
    return Theme(**kwargs)  # type: ignore[arg-type]


DARK = Theme(name="dark", label="Dark", dark=True)

LIGHT = Theme(
    name="light",
    label="Light",
    dark=False,
    bg="#f4f6f9",
    panel="#ffffff",
    panel_alt="#eef2f7",
    header_bg="#e2e8f0",
    border="#c6d0dc",
    border_focus="#0369a1",
    selection_bg="#dbeafe",
    text="#111827",
    muted="#4b5563",
    dim="#6b7280",
    inverse_text="#ffffff",
    accent="#0369a1",
    accent_alt="#6d28d9",
    success="#15803d",
    warning="#b45309",
    danger="#b91c1c",
    info="#1d4ed8",
    chart_loss="#0369a1",
    chart_loss_val="#6d28d9",
    chart_lr="#b45309",
    chart_grad="#be123c",
    chart_grid="#d7dee8",
    chart_axis="#6b7280",
    bar_fill="#0369a1",
    bar_empty="#dbe3ec",
    status_idle="#4b5563",
    status_running="#15803d",
    status_paused="#b45309",
    status_completed="#1d4ed8",
    status_failed="#b91c1c",
    status_stopped="#64748b",
)

HIGH_CONTRAST = Theme(
    name="high_contrast",
    label="High contrast",
    dark=True,
    bg="#000000",
    panel="#050505",
    panel_alt="#101010",
    header_bg="#101820",
    border="#9ca3af",
    border_focus="#fde047",
    selection_bg="#1e3a5f",
    text="#ffffff",
    muted="#e5e7eb",
    dim="#a3a3a3",
    inverse_text="#000000",
    accent="#fde047",
    accent_alt="#67e8f9",
    success="#4ade80",
    warning="#fde047",
    danger="#ff6b6b",
    info="#7dd3fc",
    chart_loss="#fde047",
    chart_loss_val="#67e8f9",
    chart_lr="#fb923c",
    chart_grad="#ff6b6b",
    chart_grid="#2f2f2f",
    chart_axis="#a3a3a3",
    bar_fill="#fde047",
    bar_empty="#262626",
    status_idle="#e5e7eb",
    status_running="#4ade80",
    status_paused="#fde047",
    status_completed="#7dd3fc",
    status_failed="#ff6b6b",
    status_stopped="#cbd5e1",
)

QWAN = Theme(
    name="qwan",
    label="QWAN",
    dark=True,
    bg="#0a0d12",
    panel="#11161f",
    panel_alt="#17202c",
    header_bg="#102a3a",
    border="#2a4157",
    border_focus="#38bdf8",
    accent="#38bdf8",
    accent_alt="#c084fc",
    chart_loss="#38bdf8",
    chart_loss_val="#c084fc",
    chart_lr="#facc15",
    chart_grad="#fb7185",
)

THEMES: Dict[str, Theme] = {
    "dark": DARK,
    "qwan": QWAN,
    "light": LIGHT,
    "high_contrast": HIGH_CONTRAST,
}

THEME_ALIASES: Dict[str, str] = {
    "default": "dark",
    "qwan_dark": "qwan",
    "contrast": "high_contrast",
    "hc": "high_contrast",
}

DEFAULT_THEME = DARK


def theme_names() -> list[str]:
    """Return built-in theme names in cycle order."""
    return list(THEMES.keys())


def get_theme(theme: "str | Theme | None") -> Theme:
    """Resolve a theme name, alias, or ``Theme`` instance."""
    if isinstance(theme, Theme):
        return theme
    if not theme:
        return DEFAULT_THEME
    key = str(theme).strip().lower().replace("-", "_").replace(" ", "_")
    key = THEME_ALIASES.get(key, key)
    return THEMES.get(key, DEFAULT_THEME)


def next_theme(current: "str | Theme | None") -> Theme:
    """Return the next built-in theme in cycle order."""
    resolved = get_theme(current)
    names = theme_names()
    try:
        index = names.index(resolved.name)
    except ValueError:
        return DEFAULT_THEME
    return THEMES[names[(index + 1) % len(names)]]


__all__ = [
    "Theme",
    "DARK",
    "LIGHT",
    "HIGH_CONTRAST",
    "QWAN",
    "THEMES",
    "DEFAULT_THEME",
    "theme_from_mapping",
    "theme_names",
    "get_theme",
    "next_theme",
]
