"""Declarative main-menu registry for the home screen.

The home menu is a single centered column built from ``MENU_ITEMS``. To add a
future feature, add one ``MenuEntry`` here (and, if it needs its own screen,
register that screen id in ``QwanStudio.VALID_SCREENS``). The menu renders and
navigates from this list, so new entries need no layout changes.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class MenuEntry:
    """One centered main-menu button."""

    id: str          # target screen id, or "quit"
    label: str       # button text
    glyph: str       # short unicode icon shown before the label
    color: str       # palette key from MC_COLORS
    hint: str = ""   # one-line description shown in the footer on focus


# Minecraft-inspired button palette: (bright, soft) hex pairs.
MC_COLORS: dict[str, tuple[str, str]] = {
    "green": ("#5DC23B", "#2E7D1F"),
    "gold": ("#F2C94C", "#A87F16"),
    "cyan": ("#3FC7C1", "#1F7A77"),
    "orange": ("#F2994A", "#A85E1F"),
    "blue": ("#4A90E2", "#2A5E9E"),
    "purple": ("#9B59D0", "#5E3482"),
    "lime": ("#A6E22E", "#648A14"),
    "pink": ("#E066B0", "#8E3D6D"),
    "gray": ("#8A9795", "#4E5A58"),
    "red": ("#E0533D", "#942C1D"),
}


MENU_ITEMS: list[MenuEntry] = [
    MenuEntry("train", "Train", "✦", "gold",
              "Teach a new subject with repeated training rounds."),
    MenuEntry("scrape", "Scrape", "⌁", "cyan",
              "Collect pages from a URL into the dataset."),
    MenuEntry("ask", "Ask", "❯", "green",
              "Ask the bank a question and get a certified answer or abstention."),
    MenuEntry("compile", "Compile", "▦", "orange",
              "Build a .qbin bank from the dataset."),
    MenuEntry("bank", "Bank", "▤", "blue",
              "Browse bank sections, documents and digest."),
    MenuEntry("proof", "Proofs", "◈", "purple",
              "Inspect a proof certificate and its evidence."),
    MenuEntry("verify", "Verify", "✓", "lime",
              "Check a certificate without the engine."),
    MenuEntry("preferences", "Settings", "⚙", "gray",
              "Change the theme, keys and workspace view."),
    MenuEntry("help", "Help", "?", "pink",
              "Read the shortcut manual."),
    MenuEntry("quit", "Quit", "⏻", "red",
              "Leave QWAN Studio."),
]

# Classic yellow splash lines (pick one per day so it is stable within a day).
SPLASHES: list[str] = [
    "Compiled reasoning!",
    "Now with proofs!",
    "Zero hallucination!",
    "Ask, don't guess!",
    "100% local!",
    "Certified or abstained!",
    "Built from blocks!",
    "Train it yourself!",
]


def entry_for(entry_id: str) -> MenuEntry | None:
    for entry in MENU_ITEMS:
        if entry.id == entry_id:
            return entry
    return None
