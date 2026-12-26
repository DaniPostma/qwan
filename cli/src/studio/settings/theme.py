"""Built-in theme palettes and live preview rendering for settings.

The settings view is intentionally self-contained: themes are defined here as
named palettes so the standalone settings app and the Studio settings tab can
render an immediate preview even when the wider design-system theme registry
is unavailable.  A palette can be rendered with Rich (``render_preview_text``)
or as plain text for non-TTY fallbacks.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Iterable, Mapping, Optional


@dataclass(frozen=True)
class ThemePalette:
    """Named colour palette with semantic token names."""

    name: str
    label: str
    dark: bool
    description: str
    tokens: Mapping[str, str] = field(default_factory=dict)

    def color(self, token: str, fallback: str = "") -> str:
        return self.tokens.get(token, fallback or self.tokens.get("foreground", "#ffffff"))

    @property
    def background(self) -> str:
        return self.color("background", "#000000")

    @property
    def foreground(self) -> str:
        return self.color("foreground", "#ffffff")

    @property
    def accent(self) -> str:
        return self.color("accent", "#22d3ee")

    @property
    def accent_alt(self) -> str:
        return self.color("accent_alt", self.accent)

    @property
    def surface(self) -> str:
        return self.color("surface", self.background)

    @property
    def panel(self) -> str:
        return self.color("panel", self.surface)

    @property
    def selection(self) -> str:
        return self.color("selection", self.surface)

    @property
    def muted(self) -> str:
        return self.color("muted", self.foreground)

    @property
    def success(self) -> str:
        return self.color("success", "#22c55e")

    @property
    def warning(self) -> str:
        return self.color("warning", "#eab308")

    @property
    def error(self) -> str:
        return self.color("error", "#ef4444")

    @property
    def border(self) -> str:
        return self.color("border", self.muted)

    def with_accent(self, accent_hex: str) -> "ThemePalette":
        if not accent_hex:
            return self
        tokens = dict(self.tokens)
        tokens["accent"] = accent_hex
        tokens["accent_alt"] = accent_hex
        return replace(self, tokens=tokens)

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "label": self.label,
            "dark": self.dark,
            "description": self.description,
            "tokens": dict(self.tokens),
        }


def _palette(
    name: str,
    label: str,
    dark: bool,
    description: str,
    **tokens: str,
) -> ThemePalette:
    return ThemePalette(name=name, label=label, dark=dark, description=description, tokens=tokens)


PALETTES: dict[str, ThemePalette] = {
    "auto": _palette(
        "auto",
        "Auto (follow terminal)",
        True,
        "Resolves to Midnight when a dark terminal is assumed; follows Studio theme toggles.",
        background="#0f1216",
        surface="#171c23",
        panel="#1d242d",
        foreground="#e6edf3",
        muted="#8b949e",
        accent="#22d3ee",
        accent_alt="#38bdf8",
        border="#30363d",
        selection="#253545",
        success="#3fb950",
        warning="#d29922",
        error="#f85149",
    ),
    "midnight": _palette(
        "midnight",
        "Midnight",
        True,
        "Calm blue-black surfaces with a cyan accent for long local sessions.",
        background="#0f1216",
        surface="#171c23",
        panel="#1d242d",
        foreground="#e6edf3",
        muted="#8b949e",
        accent="#22d3ee",
        accent_alt="#38bdf8",
        border="#30363d",
        selection="#253545",
        success="#3fb950",
        warning="#d29922",
        error="#f85149",
    ),
    "dawn": _palette(
        "dawn",
        "Dawn",
        False,
        "Bright paper-like surfaces with high legibility in daylight.",
        background="#f7f8fa",
        surface="#ffffff",
        panel="#eef1f5",
        foreground="#1f2328",
        muted="#57606a",
        accent="#0969da",
        accent_alt="#1a7f37",
        border="#d0d7de",
        selection="#dbeafe",
        success="#1a7f37",
        warning="#9a6700",
        error="#cf222e",
    ),
    "high-contrast": _palette(
        "high-contrast",
        "High contrast",
        True,
        "Maximal contrast with bright borders and saturated focus colours.",
        background="#000000",
        surface="#0a0a0a",
        panel="#111111",
        foreground="#ffffff",
        muted="#c9d1d9",
        accent="#00ffff",
        accent_alt="#ffff00",
        border="#ffffff",
        selection="#003b46",
        success="#00ff66",
        warning="#ffd400",
        error="#ff3b30",
    ),
    "monochrome": _palette(
        "monochrome",
        "Monochrome",
        False,
        "Neutral grayscale palette for colour-blind friendly readability.",
        background="#f4f4f4",
        surface="#ffffff",
        panel="#e6e6e6",
        foreground="#111111",
        muted="#555555",
        accent="#222222",
        accent_alt="#444444",
        border="#777777",
        selection="#cccccc",
        success="#333333",
        warning="#555555",
        error="#000000",
    ),
    "amber": _palette(
        "amber",
        "Amber terminal",
        True,
        "Warm amber-on-black terminal style inspired by classic CRTs.",
        background="#120d00",
        surface="#1c1400",
        panel="#241a00",
        foreground="#ffcc66",
        muted="#b3863a",
        accent="#ffb000",
        accent_alt="#ffd166",
        border="#6b4e16",
        selection="#3a2a05",
        success="#9bd35a",
        warning="#ffb000",
        error="#ff5f56",
    ),
}

THEME_NAMES: tuple[str, ...] = tuple(PALETTES.keys())

ACCENT_HEXES: dict[str, str] = {
    "cyan": "#22d3ee",
    "blue": "#3b82f6",
    "magenta": "#d946ef",
    "green": "#22c55e",
    "amber": "#f59e0b",
}


def list_themes() -> list[ThemePalette]:
    """Return all built-in palettes in display order."""

    return [PALETTES["auto"], PALETTES["midnight"], PALETTES["dawn"], PALETTES["high-contrast"], PALETTES["monochrome"], PALETTES["amber"]]


def resolve_theme(
    name: str,
    *,
    accent: Optional[str] = None,
    auto_dark: bool = True,
) -> ThemePalette:
    """Resolve a theme name (including ``auto``) to a palette."""

    key = (name or "auto").strip().casefold()
    if key == "dark":
        key = "midnight"
    elif key == "light":
        key = "dawn"
    palette = PALETTES.get(key)
    if palette is None:
        palette = PALETTES["midnight"]
    if key == "auto":
        palette = PALETTES["midnight"] if auto_dark else PALETTES["dawn"]
        # Keep the resolved auto palette labelled as Auto so previews show the
        # user's selected theme name.
        palette = replace(palette, name="auto", label="Auto (follow terminal)")
    if accent:
        accent_hex = ACCENT_HEXES.get(accent.strip().casefold(), accent if accent.startswith("#") else "")
        if accent_hex:
            palette = palette.with_accent(accent_hex)
    return palette


def studio_theme_name(name: str) -> str:
    """Map a settings theme key to Studio's dark/light theme family."""

    key = (name or "auto").strip().casefold()
    if key == "dawn" or key == "monochrome":
        return "light"
    if key == "auto":
        return "dark"
    return "dark"


def motion_duration(
    base_seconds: float,
    *,
    reduced_motion: bool = False,
    speed_percent: float = 100.0,
) -> float:
    """Return an effective animation duration after accessibility scaling."""

    if reduced_motion:
        return 0.0
    scale = max(0.0, float(speed_percent)) / 100.0
    if scale <= 0.0:
        return 0.0
    return max(0.0, float(base_seconds)) / scale


def preview_lines(palette: ThemePalette, *, reduced_motion: bool = False) -> list[str]:
    """Plain-text sample lines used by the non-TTY preview."""

    motion = "reduced" if reduced_motion else "full"
    return [
        f"Theme: {palette.label} ({palette.name})",
        f"Surfaces: {palette.background} / {palette.surface} / {palette.panel}",
        f"Text: {palette.foreground} · muted {palette.muted}",
        f"Accent: {palette.accent}",
        f"Status: success {palette.success} · warning {palette.warning} · error {palette.error}",
        f"Motion: {motion}",
        "Sample graph: [input] → [dense] → [output]",
    ]


def render_preview_text(
    palette: ThemePalette,
    *,
    reduced_motion: bool = False,
    width: int = 36,
) -> Any:
    """Render a Rich ``Text`` preview, falling back to a plain string."""

    lines = [
        (" QWAN Studio ", f"bold {palette.foreground} on {palette.accent}"),
        (f" Theme: {palette.label}", f"bold {palette.foreground} on {palette.background}"),
        (f" Surface {palette.surface} · Panel {palette.panel}", f"{palette.muted} on {palette.background}"),
        (" Selected settings row", f"bold {palette.foreground} on {palette.selection}"),
        (" Accent · focus ring", f"bold {palette.accent} on {palette.panel}"),
        (" OK saved · WARN changed · ERR invalid", f"{palette.success} on {palette.panel}"),
        (f" Motion: {'reduced' if reduced_motion else 'animated'}", f"{palette.muted} on {palette.background}"),
        (" [input] → [dense] → [output]", f"{palette.accent_alt if 'accent_alt' in palette.tokens else palette.accent} on {palette.surface}"),
    ]
    try:
        from rich.text import Text  # type: ignore

        text = Text()
        for index, (segment, style) in enumerate(lines):
            if index:
                text.append("\n")
            text.append(segment.ljust(max(4, width - 2)), style=style)
        return text
    except Exception:  # pragma: no cover - Rich is optional in fallbacks
        return "\n".join(line for line, _style in lines)


def render_preview_markup(palette: ThemePalette, *, reduced_motion: bool = False) -> str:
    """Return safe Rich markup for a compact preview block."""

    lines = preview_lines(palette, reduced_motion=reduced_motion)
    out = []
    for index, line in enumerate(lines):
        if index == 0:
            out.append(f"[bold {palette.accent}]{line}[/]")
        elif index == len(lines) - 1:
            out.append(f"[{palette.accent}]{line}[/]")
        else:
            out.append(f"[{palette.foreground} on {palette.surface}]{line}[/]")
    return "\n".join(out)


__all__ = [
    "ACCENT_HEXES",
    "PALETTES",
    "THEME_NAMES",
    "ThemePalette",
    "list_themes",
    "motion_duration",
    "preview_lines",
    "render_preview_markup",
    "render_preview_text",
    "resolve_theme",
    "studio_theme_name",
]
