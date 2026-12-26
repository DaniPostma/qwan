"""QWAN Studio settings / preferences package.

This package provides the schema-driven settings model, layered configuration
storage, keymap validation, theme previews and a reusable Textual TUI.

Public integration surface
--------------------------

* Model / storage (no Textual required):
  :class:`SettingsManager`, :class:`SettingsPaths`, :class:`SettingsSchema`,
  :class:`SettingField`, :class:`SettingKind`, :class:`SettingChoice`,
  :class:`SettingCategory`, :class:`SettingsValidationError`,
  :func:`build_default_settings_schema`, :data:`DEFAULT_SETTINGS_SCHEMA`.
* Keymap: :data:`KEYMAP_ACTIONS`, :data:`DEFAULT_KEYMAP`,
  :func:`validate_keymap`, :func:`canonicalize_chord`.
* Themes / rendering: :func:`resolve_theme`, :func:`render_preview_text`,
  :func:`studio_theme_name`, :func:`render_settings_plain`,
  :func:`render_settings_rich`.
* Textual UI (resolved lazily so importing the package works without Textual):
  :class:`SettingsView`, :class:`SettingsScreen`, :class:`SettingsApp`,
  :class:`SettingsWorkspace`, :func:`create_view`, :func:`build_view`,
  :func:`make_view`, :func:`create_studio_view`, :class:`StudioView`.
* Standalone app: :func:`studio.settings.app.main` / ``python -m studio.settings``.
"""

from __future__ import annotations

from typing import Any

from .config import (
    FILE_LAYERS,
    FORMATS,
    LAYERS,
    SOURCE_LABELS,
    WRITE_SCOPES,
    ExportResult,
    ImportResult,
    LayerValue,
    SaveResult,
    SettingsError,
    SettingsIOError,
    SettingsManager,
    SettingsPaths,
    ValueResolution,
    dump_settings_text,
    dumps_toml,
    flatten_document,
    get_document_key,
    infer_format,
    keymap_env_name,
    loads_settings_text,
    read_settings_file,
    remove_document_key,
    set_document_key,
    write_text_atomic,
)
from .keymap import (
    DEFAULT_KEYMAP,
    KEYMAP_ACTION_BY_ID,
    KEYMAP_ACTIONS,
    KEYMAP_GROUPS,
    KeymapAction,
    KeymapError,
    KeymapIssue,
    canonicalize_chord,
    chord_from_textual_key,
    chord_signature,
    chords_equal,
    format_keymap_lines,
    keymap_errors,
    normalize_binding_map,
    parse_chord,
    serialize_chord,
    validate_keymap,
)
from .render import (
    render_field_plain,
    render_layers_plain,
    render_settings_plain,
    render_settings_rich,
    source_badge,
    value_text,
)
from .schema import (
    DEFAULT_SETTINGS_SCHEMA,
    SettingCategory,
    SettingChoice,
    SettingField,
    SettingKind,
    SettingsSchema,
    SettingsValidationError,
    build_default_settings_schema,
)
from .theme import (
    ACCENT_HEXES,
    PALETTES,
    THEME_NAMES,
    ThemePalette,
    list_themes,
    motion_duration,
    preview_lines,
    render_preview_markup,
    render_preview_text,
    resolve_theme,
    studio_theme_name,
)

__version__ = "1.0.0"

#: Symbols served from :mod:`studio.settings.ui` on first access.
_UI_EXPORTS = frozenset(
    {
        "SETTINGS_CSS",
        "TEXTUAL_AVAILABLE",
        "ConfigDialog",
        "KeymapCard",
        "KeymapEditorScreen",
        "SettingRow",
        "SettingsApp",
        "SettingsScreen",
        "SettingsView",
        "SettingsWorkspace",
        "StudioView",
        "build_view",
        "create_studio_view",
        "create_view",
        "make_view",
        "studio_view",
    }
)


def __getattr__(name: str) -> Any:
    if name in _UI_EXPORTS:
        from . import ui as _ui

        value = getattr(_ui, name)
        globals()[name] = value
        return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(_UI_EXPORTS))


__all__ = [
    "ACCENT_HEXES",
    "DEFAULT_KEYMAP",
    "DEFAULT_SETTINGS_SCHEMA",
    "FILE_LAYERS",
    "FORMATS",
    "KEYMAP_ACTIONS",
    "KEYMAP_ACTION_BY_ID",
    "KEYMAP_GROUPS",
    "LAYERS",
    "PALETTES",
    "SOURCE_LABELS",
    "THEME_NAMES",
    "WRITE_SCOPES",
    "ConfigDialog",
    "ExportResult",
    "ImportResult",
    "KeymapAction",
    "KeymapCard",
    "KeymapEditorScreen",
    "KeymapError",
    "KeymapIssue",
    "LayerValue",
    "SaveResult",
    "SettingCategory",
    "SettingChoice",
    "SettingField",
    "SettingKind",
    "SettingRow",
    "SettingsApp",
    "SettingsError",
    "SettingsIOError",
    "SettingsManager",
    "SettingsPaths",
    "SettingsSchema",
    "SettingsScreen",
    "SettingsValidationError",
    "SettingsView",
    "SettingsWorkspace",
    "StudioView",
    "TEXTUAL_AVAILABLE",
    "ThemePalette",
    "ValueResolution",
    "__version__",
    "build_default_settings_schema",
    "build_view",
    "canonicalize_chord",
    "chord_from_textual_key",
    "chord_signature",
    "chords_equal",
    "create_studio_view",
    "create_view",
    "dump_settings_text",
    "dumps_toml",
    "flatten_document",
    "format_keymap_lines",
    "get_document_key",
    "infer_format",
    "keymap_env_name",
    "keymap_errors",
    "list_themes",
    "loads_settings_text",
    "make_view",
    "motion_duration",
    "normalize_binding_map",
    "parse_chord",
    "preview_lines",
    "read_settings_file",
    "remove_document_key",
    "render_field_plain",
    "render_layers_plain",
    "render_preview_markup",
    "render_preview_text",
    "render_settings_plain",
    "render_settings_rich",
    "resolve_theme",
    "serialize_chord",
    "set_document_key",
    "source_badge",
    "studio_theme_name",
    "studio_view",
    "validate_keymap",
    "value_text",
    "write_text_atomic",
]
