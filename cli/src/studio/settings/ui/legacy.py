"""Lazy bridge to the untouched Run 2 ``studio/settings/ui.py`` module.

The new ``studio.settings.ui`` package intentionally shadows the historical
single-file ``ui.py``.  Existing integrations may still import the Run 2
symbols (``SettingRow``, ``KeymapCard``, ``ConfigDialog``,
``KeymapEditorScreen``, ``SettingsWorkspace``, ...).  This module loads the old
file under the private module name ``studio.settings._legacy_ui`` with the
correct package context so its relative imports keep working.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

_LEGACY_MODULE: ModuleType | None = None

LEGACY_EXPORTS = frozenset(
    {
        "ConfigDialog",
        "KeymapCard",
        "KeymapEditorScreen",
        "LegacyConfigDialog",
        "LegacyKeymapCard",
        "LegacyKeymapEditorScreen",
        "LegacySettingRow",
        "LegacySettingsApp",
        "LegacySettingsScreen",
        "LegacySettingsView",
        "LegacySettingsWorkspace",
        "SettingRow",
        "SettingsWorkspace",
    }
)


def legacy_ui_path() -> Path:
    """Absolute path of the historical ``studio/settings/ui.py`` file."""

    # .../studio/settings/ui/legacy.py -> .../studio/settings/ui.py
    return Path(__file__).resolve().parent.parent / "ui.py"


def load_legacy_ui() -> ModuleType:
    """Load (and cache) the historical ``ui.py`` on first use."""

    global _LEGACY_MODULE
    if _LEGACY_MODULE is not None:
        return _LEGACY_MODULE
    package = __package__.rsplit(".", 1)[0] if "." in __package__ else "studio.settings"
    module_name = f"{package}._legacy_ui"
    existing = sys.modules.get(module_name)
    if existing is not None and getattr(existing, "__qwan_legacy_ui__", False):
        _LEGACY_MODULE = existing
        return existing
    path = legacy_ui_path()
    if not path.is_file():
        raise RuntimeError(f"Legacy settings UI module not found at {path}")
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not create import spec for legacy settings UI {path}")
    module = importlib.util.module_from_spec(spec)
    module.__package__ = package
    module.__qwan_legacy_ui__ = True  # type: ignore[attr-defined]
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
    except Exception:
        sys.modules.pop(module_name, None)
        raise
    _LEGACY_MODULE = module
    return module


def __getattr__(name: str) -> Any:
    if name in LEGACY_EXPORTS:
        module = load_legacy_ui()
        if hasattr(module, name):
            return getattr(module, name)
        if name.startswith("Legacy"):
            base = name[len("Legacy") :]
            if base == "SettingsWorkspace":
                return getattr(module, "SettingsWorkspace", None)
            if base == "SettingsView":
                return getattr(module, "SettingsView", None)
            if base == "SettingsScreen":
                return getattr(module, "SettingsScreen", None)
            if base == "SettingsApp":
                return getattr(module, "SettingsApp", None)
            if base == "SettingRow":
                return getattr(module, "SettingRow", None)
            if base == "KeymapCard":
                return getattr(module, "KeymapCard", None)
            if base == "ConfigDialog":
                return getattr(module, "ConfigDialog", None)
            if base == "KeymapEditorScreen":
                return getattr(module, "KeymapEditorScreen", None)
        raise AttributeError(f"legacy settings UI module has no attribute {name!r}")
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = ["LEGACY_EXPORTS", "legacy_ui_path", "load_legacy_ui"]
