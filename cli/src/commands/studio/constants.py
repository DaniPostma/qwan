"""Shared constants for the ``qwan studio`` command."""
from __future__ import annotations

APP_NAME = "QWAN Studio"
FALLBACK_VERSION = "2.0.0"

TABS = ("home", "models", "graph", "train", "inspect", "compiler", "settings")

TAB_LABELS = {
    "home": "Home",
    "models": "Models",
    "graph": "Graph",
    "train": "Train",
    "inspect": "Inspect",
    "compiler": "Compiler/Jobs",
    "settings": "Settings",
}

TAB_SHORTCUTS = {
    "home": "1",
    "models": "2",
    "graph": "3",
    "train": "4",
    "inspect": "5",
    "compiler": "6",
    "settings": "7",
}

TAB_DESCRIPTIONS = {
    "home": "Workspace overview, quick actions and recent work.",
    "models": "Browse and select local model artifacts.",
    "graph": "Inspect the model graph and edit model specifications.",
    "train": "Monitor training runs, checkpoints and metrics.",
    "inspect": "Inspect qbin sections, tensors and graph metadata.",
    "compiler": "Compile model specs and review build jobs.",
    "settings": "Theme, workspace and session preferences.",
}

MAX_RECENT = 24

SHORTCUTS: tuple[tuple[str, str], ...] = (
    ("1 ... 7", "Switch tab: Home, Models, Graph, Train, Inspect, Compiler/Jobs, Settings"),
    ("Ctrl+P", "Open command palette (tabs, actions and recent work)"),
    ("Ctrl+O", "Open model picker overlay"),
    ("Ctrl+T", "Toggle dark/light theme"),
    ("Ctrl+B", "Show or hide the sidebar"),
    ("Ctrl+R", "Refresh current view and overview"),
    ("?", "Show help"),
    ("F1", "Show help"),
    ("Ctrl+Q", "Quit studio (session state is saved)"),
    ("Esc", "Close overlays / skip splash"),
    ("Mouse", "Click sidebar tabs, quick action buttons, recent items and picker rows"),
)

# Files the studio recognises as model or project artifacts.
MODEL_SUFFIXES = (".qbin", ".qms", ".weights", ".qstate", ".qpack")

STATE_VERSION = 1
