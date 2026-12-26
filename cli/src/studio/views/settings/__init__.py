"""QWAN Studio settings view (Run 3 A39).

A schema-driven settings view for 1000+ knobs built on the master
``schema/qwan.schema.json``.  The package provides:

* :mod:`knobs` — schema loader/index, coercion and validation.
* :mod:`store` — layered resolution, pending edits, profiles/presets,
  import/export and live-apply events.
* :mod:`navigation` — view model, breadcrumbs and unsaved-change guard.
* :mod:`impact` — subsystem impact and dependency hints.
* :mod:`render` — plain-text and Rich renderers.
* :mod:`a36` — defensive adapter for the optional A36 UI component package.
* :mod:`view` — Textual view, dialogs, screen and standalone app (lazy).
* :mod:`app` — standalone CLI / ``python -m studio.views.settings``.

Core modules import without Textual or Rich; Textual symbols are resolved
lazily so importing this package never fails when Textual is absent.
"""

from __future__ import annotations

from typing import Any

__version__ = "3.0.0"

from .a36 import (
    A36Adapter,
    A36_COMPONENT_NAMES,
    detect_a36_adapter,
    fallback_badge_markup,
    fallback_dirty_markup,
    fallback_status_markup,
)
from .fileio import (
    FORMATS,
    SettingsFileError,
    dumps_document,
    dumps_toml,
    flatten_document,
    get_document_key,
    infer_format,
    loads_document,
    read_document,
    remove_document_key,
    set_document_key,
    write_document,
    write_text_atomic,
)
from .impact import (
    DependencyHint,
    ImpactAnalyzer,
    ImpactReport,
    KEY_RULES,
    SECTION_RULES,
    SubsystemImpact,
)
from .knobs import (
    Knob,
    KnobError,
    KnobGroup,
    KnobNotFoundError,
    KnobSchema,
    KnobSection,
    KnobValidationError,
    Overlay,
    build_knob_schema,
    default_schema_path,
    humanize_name,
    load_knob_schema,
)
from .navigation import SettingsViewModel, UnsavedChangeGuard
from .render import (
    knob_value_text,
    render_header_plain,
    render_impact_plain,
    render_knob_detail_plain,
    render_knob_line,
    render_presets_plain,
    render_profiles_plain,
    render_rich,
    render_section_plain,
    render_settings_plain,
    render_tree_plain,
    source_badge,
)
from .store import (
    ChangeEvent,
    ExportResult,
    FILE_LAYERS,
    ImportResult,
    LAYERS,
    LayerValue,
    OverlayApplyResult,
    OverlayStore,
    SOURCE_LABELS,
    SaveResult,
    SettingsError,
    SettingsIOError,
    SettingsPaths,
    SettingsStore,
    ValueResolution,
    WRITE_SCOPES,
    env_names_for,
)

_VIEW_EXPORTS = {
    "ConfirmDialog",
    "ImportExportScreen",
    "KnobRow",
    "PresetsScreen",
    "ProfilesScreen",
    "SettingsStudioApp",
    "SettingsStudioScreen",
    "SettingsStudioView",
    "StudioView",
    "TEXTUAL_AVAILABLE",
    "VIEW_CSS",
    "build_view",
    "create_studio_view",
    "create_view",
    "make_view",
    "mount",
    "studio_view",
}

_APP_EXPORTS = {
    "build_snapshot",
    "build_parser",
    "main",
    "run",
}

__all__ = [
    "__version__",
    "A36Adapter",
    "A36_COMPONENT_NAMES",
    "ChangeEvent",
    "DependencyHint",
    "ExportResult",
    "FILE_LAYERS",
    "FORMATS",
    "ImpactAnalyzer",
    "ImpactReport",
    "ImportResult",
    "KEY_RULES",
    "Knob",
    "KnobError",
    "KnobGroup",
    "KnobNotFoundError",
    "KnobSchema",
    "KnobSection",
    "KnobValidationError",
    "LAYERS",
    "LayerValue",
    "Overlay",
    "OverlayApplyResult",
    "OverlayStore",
    "SECTION_RULES",
    "SOURCE_LABELS",
    "SaveResult",
    "SettingsError",
    "SettingsFileError",
    "SettingsIOError",
    "SettingsPaths",
    "SettingsStore",
    "SettingsViewModel",
    "SubsystemImpact",
    "UnsavedChangeGuard",
    "ValueResolution",
    "WRITE_SCOPES",
    "build_knob_schema",
    "build_parser",
    "build_snapshot",
    "default_schema_path",
    "detect_a36_adapter",
    "dumps_document",
    "dumps_toml",
    "env_names_for",
    "fallback_badge_markup",
    "fallback_dirty_markup",
    "fallback_status_markup",
    "flatten_document",
    "get_document_key",
    "humanize_name",
    "infer_format",
    "knob_value_text",
    "load_knob_schema",
    "loads_document",
    "main",
    "read_document",
    "remove_document_key",
    "render_header_plain",
    "render_impact_plain",
    "render_knob_detail_plain",
    "render_knob_line",
    "render_presets_plain",
    "render_profiles_plain",
    "render_rich",
    "render_section_plain",
    "render_settings_plain",
    "render_tree_plain",
    "run",
    "set_document_key",
    "source_badge",
    "write_document",
    "write_text_atomic",
    # lazy view exports
    "ConfirmDialog",
    "ImportExportScreen",
    "KnobRow",
    "PresetsScreen",
    "ProfilesScreen",
    "SettingsStudioApp",
    "SettingsStudioScreen",
    "SettingsStudioView",
    "StudioView",
    "TEXTUAL_AVAILABLE",
    "VIEW_CSS",
    "build_view",
    "create_studio_view",
    "create_view",
    "make_view",
    "mount",
    "studio_view",
]


def __getattr__(name: str) -> Any:
    if name in _VIEW_EXPORTS:
        from . import view as _view

        value = getattr(_view, name)
        globals()[name] = value
        return value
    if name in _APP_EXPORTS:
        from . import app as _app

        value = getattr(_app, name)
        globals()[name] = value
        return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(set(globals()) | _VIEW_EXPORTS | _APP_EXPORTS)
