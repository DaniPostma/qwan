"""QWAN Studio searchable settings browser package.

This package replaces the import path of the historical single-file
``studio/settings/ui.py`` while leaving that file untouched (it is lazily
loaded by :mod:`.legacy` for Run 2 compatibility symbols).

Public layers
-------------

* :mod:`.knobs` — schema-derived knob catalogue, validation/coercion,
  presets/profiles, Studio preference schema adapter.
* :mod:`.search` — precomputed search index, fuzzy/substring ranking,
  debouncer and schedulers.
* :mod:`.controller` — Textual-independent browser state/controller with
  pending vs saved values, diffs, validation, JSON import/export, profiles,
  presets, favorites/recent, filters and live preview.
* :mod:`.render` — Rich markup and plain fallback renderers.
* :mod:`.widgets` — optional Textual widgets/screens/standalone app
  (``SettingsView`` / ``StudioView`` / ``SettingsScreen`` / ``SettingsApp``).
* :mod:`.legacy` — lazy bridge to the untouched Run 2 ``ui.py`` module.

Everything except the Textual classes imports without Textual or Rich.
"""

from __future__ import annotations

from typing import Any

from .controller import (
    ApplyOutcome,
    ChangeRecord,
    ExportOutcome,
    ImportOutcome,
    KnobView,
    PreviewState,
    SaveOutcome,
    SettingsBrowserController,
    SubsystemImpact,
    flatten_document,
    nest_document,
)
from .knobs import (
    KnobCatalog,
    KnobField,
    KnobGroup,
    KnobKind,
    KnobPreset,
    KnobProfile,
    KnobSchemaError,
    KnobSection,
    KnobValidationError,
    catalog_from_json_schema,
    catalog_from_studio_schema,
    default_schema_path,
    fallback_catalog,
    humanize,
    load_catalog,
    load_qwan_schema,
    merge_catalogs,
    resolve_schema_path,
)
from .render import (
    SettingsBrowserRenderer,
    print_browser_plain,
    print_browser_rich,
    render_browser_plain,
    render_browser_rich,
    render_diff_plain,
    render_diff_rich,
    render_errors_plain,
    render_errors_rich,
    render_filters_plain,
    render_filters_rich,
    render_knob_help_plain,
    render_knob_help_rich,
    render_knob_plain,
    render_knob_rich,
    render_preview_plain,
    render_preview_rich,
    render_results_plain,
    render_results_rich,
    render_status_plain,
    render_status_rich,
)
from .search import (
    Debouncer,
    ManualScheduler,
    SearchIndex,
    SearchResult,
    ThreadingScheduler,
    TimerHandle,
)
from .widgets import (
    SETTINGS_CSS,
    TEXTUAL_AVAILABLE,
    JsonTransferDialog,
    SettingsApp,
    SettingsBrowserWorkspace,
    SettingsScreen,
    SettingsView,
    StudioView,
    build_view,
    create_studio_view,
    create_view,
    make_view,
    resolve_workspace_settings_path,
    studio_view,
)

# Friendly aliases for the browser layer.
SettingsBrowser = SettingsBrowserWorkspace
SettingsBrowserView = SettingsView
SettingsBrowserScreen = SettingsScreen
SettingsBrowserApp = SettingsApp

#: Names that resolve lazily from the historical ``ui.py`` module.
_LEGACY_ATTRS = {
    "ConfigDialog": "ConfigDialog",
    "KeymapCard": "KeymapCard",
    "KeymapEditorScreen": "KeymapEditorScreen",
    "LegacyConfigDialog": "ConfigDialog",
    "LegacyKeymapCard": "KeymapCard",
    "LegacyKeymapEditorScreen": "KeymapEditorScreen",
    "LegacySettingRow": "SettingRow",
    "LegacySettingsApp": "SettingsApp",
    "LegacySettingsScreen": "SettingsScreen",
    "LegacySettingsView": "SettingsView",
    "LegacySettingsWorkspace": "SettingsWorkspace",
    "SettingRow": "SettingRow",
    "SettingsWorkspace": "SettingsWorkspace",
}


def __getattr__(name: str) -> Any:
    target = _LEGACY_ATTRS.get(name)
    if target is not None:
        from . import legacy as _legacy

        module = _legacy.load_legacy_ui()
        value = getattr(module, target, None)
        globals()[name] = value
        return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(_LEGACY_ATTRS))


__all__ = [
    "ApplyOutcome",
    "ChangeRecord",
    "Debouncer",
    "ExportOutcome",
    "ImportOutcome",
    "JsonTransferDialog",
    "KnobCatalog",
    "KnobField",
    "KnobGroup",
    "KnobKind",
    "KnobPreset",
    "KnobProfile",
    "KnobSchemaError",
    "KnobSection",
    "KnobValidationError",
    "KnobView",
    "ManualScheduler",
    "PreviewState",
    "SaveOutcome",
    "SearchIndex",
    "SearchResult",
    "SETTINGS_CSS",
    "SettingsApp",
    "SettingsBrowser",
    "SettingsBrowserApp",
    "SettingsBrowserController",
    "SettingsBrowserRenderer",
    "SettingsBrowserScreen",
    "SettingsBrowserView",
    "SettingsBrowserWorkspace",
    "SettingsScreen",
    "SettingsView",
    "StudioView",
    "SubsystemImpact",
    "TEXTUAL_AVAILABLE",
    "ThreadingScheduler",
    "TimerHandle",
    "build_view",
    "catalog_from_json_schema",
    "catalog_from_studio_schema",
    "create_studio_view",
    "create_view",
    "default_schema_path",
    "fallback_catalog",
    "flatten_document",
    "humanize",
    "load_catalog",
    "load_qwan_schema",
    "make_view",
    "merge_catalogs",
    "nest_document",
    "print_browser_plain",
    "print_browser_rich",
    "render_browser_plain",
    "render_browser_rich",
    "render_diff_plain",
    "render_diff_rich",
    "render_errors_plain",
    "render_errors_rich",
    "render_filters_plain",
    "render_filters_rich",
    "render_knob_help_plain",
    "render_knob_help_rich",
    "render_knob_plain",
    "render_knob_rich",
    "render_preview_plain",
    "render_preview_rich",
    "render_results_plain",
    "render_results_rich",
    "render_status_plain",
    "render_status_rich",
    "resolve_schema_path",
    "resolve_workspace_settings_path",
    "studio_view",
]
# Legacy lazy names are intentionally available through __getattr__ as well.
__all__ += sorted(_LEGACY_ATTRS)
