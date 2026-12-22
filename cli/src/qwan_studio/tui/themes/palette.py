"""Theme definitions: semantic tokens -> Textual Theme objects.

All four themes define the same token keys (§5.1 / §8.19). Widgets reference
only `$studio-*` variables plus Textual's built-in shades; no hex appears in
component CSS. Calm Dark / Light use a transparent canvas by default.
"""

from __future__ import annotations

from textual.theme import Theme

_SHARED = {
    "studio-certified-soft": "#173326",
    "studio-abstained-soft": "#332B19",
    "studio-danger-soft": "#3A1D1C",
    "studio-ink-disabled": "#4E5A58",
    "studio-ink-muted": "#8A9795",
    "studio-ink-secondary": "#B9C6C4",
    "studio-info": "#7FB6E6",
    "block-cursor-background": "#12323A",
    "block-cursor-foreground": "#E6ECEA",
    "input-selection-background": "#12323A 80%",
    # Minecraft-style main-menu palette (bright, soft, ink on bright).
    "studio-mc-green": "#5DC23B", "studio-mc-green-soft": "#2E7D1F",
    "studio-mc-gold": "#F2C94C", "studio-mc-gold-soft": "#A87F16",
    "studio-mc-cyan": "#3FC7C1", "studio-mc-cyan-soft": "#1F7A77",
    "studio-mc-orange": "#F2994A", "studio-mc-orange-soft": "#A85E1F",
    "studio-mc-blue": "#4A90E2", "studio-mc-blue-soft": "#2A5E9E",
    "studio-mc-purple": "#9B59D0", "studio-mc-purple-soft": "#5E3482",
    "studio-mc-lime": "#A6E22E", "studio-mc-lime-soft": "#648A14",
    "studio-mc-pink": "#E066B0", "studio-mc-pink-soft": "#8E3D6D",
    "studio-mc-gray": "#8A9795", "studio-mc-gray-soft": "#4E5A58",
    "studio-mc-red": "#E0533D", "studio-mc-red-soft": "#942C1D",
    "studio-mc-ink": "#F7FBF5", "studio-mc-ink-hot": "#0B0F12",
}

_OVERLAY = {
    "calm-dark": "#1B262D",
    "calm-light": "#E8ECEA",
    "high-contrast": "#161616",
    "colorblind-safe": "#1B262D",
}

THEMES = {
    "calm-dark": Theme(
        name="calm-dark", primary="#58D6C7", secondary="#163B3C", accent="#58D6C7",
        foreground="#E6ECEA", background="#0B0F12", surface="#11171B", panel="#172127",
        success="#78D69B", warning="#D9B36C", error="#F0807B", dark=True,
        variables={
            "studio-titlebar": "#0E1418", "studio-sunken": "#070A0C",
            "studio-selected": "#12323A", "studio-line-subtle": "#1B252B",
            "studio-line-default": "#2B3A41", "studio-line-strong": "#3E5058",
            "studio-line-focus": "#58D6C7", "studio-line-inactive": "#162026",
            "studio-backdrop": "#050708", "studio-toast": "#172127",
            "studio-skeleton": "#1A2329", "studio-tab-active": "#11171B",
            "studio-tab-inactive": "#0B0F12", "studio-overlay": "#1B262D",
            "studio-link": "#58D6C7", **_SHARED,
        },
    ),
    "calm-light": Theme(
        name="calm-light", primary="#0E7C6F", secondary="#D5ECE8", accent="#0E7C6F",
        foreground="#18201F", background="#F7F8F7", surface="#FFFFFF", panel="#FFFFFF",
        success="#1E7A4B", warning="#8A5A0B", error="#B3261E", dark=False,
        variables={
            "studio-titlebar": "#E9ECEB", "studio-sunken": "#EEF0EF",
            "studio-selected": "#DDF1EE", "studio-line-subtle": "#E3E8E6",
            "studio-line-default": "#CDD5D2", "studio-line-strong": "#A9B4B0",
            "studio-line-focus": "#0E7C6F", "studio-line-inactive": "#E8ECEA",
            "studio-backdrop": "#5B6563", "studio-toast": "#FFFFFF",
            "studio-skeleton": "#E3E7E5", "studio-tab-active": "#FFFFFF",
            "studio-tab-inactive": "#EDF1EE", "studio-overlay": "#E8ECEA",
            "studio-link": "#0E7C6F", **_SHARED,
        },
    ),
    "high-contrast": Theme(
        name="high-contrast", primary="#00E5FF", secondary="#003B4A", accent="#00E5FF",
        foreground="#FFFFFF", background="#000000", surface="#0A0A0A", panel="#141414",
        success="#33FF77", warning="#FFD54A", error="#FF4D4D", dark=True,
        variables={
            "studio-titlebar": "#000000", "studio-sunken": "#000000",
            "studio-selected": "#003B4A", "studio-line-subtle": "#3A3A3A",
            "studio-line-default": "#7A7A7A", "studio-line-strong": "#BFBFBF",
            "studio-line-focus": "#00E5FF", "studio-line-inactive": "#4A4A4A",
            "studio-backdrop": "#000000", "studio-toast": "#141414",
            "studio-skeleton": "#262626", "studio-tab-active": "#000000",
            "studio-tab-inactive": "#000000", "studio-overlay": "#161616",
            "studio-link": "#00E5FF", **_SHARED,
        },
    ),
    "colorblind-safe": Theme(
        name="colorblind-safe", primary="#7FD1FF", secondary="#12294A", accent="#7FD1FF",
        foreground="#E6ECEA", background="#0B0F12", surface="#11171B", panel="#172127",
        success="#5BC8FF", warning="#FFC857", error="#FF8A3D", dark=True,
        variables={
            "studio-titlebar": "#0E1418", "studio-sunken": "#070A0C",
            "studio-selected": "#12294A", "studio-line-subtle": "#1B252B",
            "studio-line-default": "#2B3A41", "studio-line-strong": "#3E5058",
            "studio-line-focus": "#7FD1FF", "studio-line-inactive": "#162026",
            "studio-backdrop": "#050708", "studio-toast": "#172127",
            "studio-skeleton": "#1A2329", "studio-tab-active": "#11171B",
            "studio-tab-inactive": "#0B0F12", "studio-overlay": "#1B262D",
            "studio-link": "#7FD1FF", **_SHARED,
        },
    ),
}


def build_theme(name: str) -> Theme:
    theme = THEMES.get(name)
    if theme is None:
        raise KeyError(f"unknown theme: {name}")
    return theme


def theme_names() -> list[str]:
    return list(THEMES)
