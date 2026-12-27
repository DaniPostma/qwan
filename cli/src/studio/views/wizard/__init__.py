"""QWAN Studio project wizard view.

The reusable project-creation experience shared by first-run onboarding and
Studio project creation:

* :mod:`models` — pure-stdlib draft, diff, preview, and result models plus
  step metadata and validation helpers.
* :mod:`templates` — canonical ``chat``, ``rag``, ``train``, ``agent``,
  ``custom`` templates with aliases, init mappings, directories, and presets.
* :mod:`presets` — preset resolution and application onto a wizard draft.
* :mod:`diff` — knob diff preview, grouping, and override application.
* :mod:`handlers` — stateful, UI-agnostic :class:`WizardHandlers` controller.
* :mod:`render` — plain-text and Rich renderers for all five screens.
* :mod:`screen` — optional Textual view/app (imported lazily so importing this
  package works without Textual or Rich).
* :mod:`app` — standalone CLI / ``python -m studio.views.wizard``.

The wizard steps are ``template → details → preset → preview → ready``.
Creation happens on the transition out of ``preview``; the ``ready`` screen
exposes the Open in Studio handoff and quick actions.
"""

from __future__ import annotations

from typing import Any

from .diff import (
    apply_knob_overrides,
    changed_entries,
    compute_diff,
    diff_counts,
    diff_to_dict,
    group_entries,
    render_diff_preview,
    wizard_knob_paths,
)
from .handlers import ProjectWizardHandlers, WizardController, WizardHandlers
from .models import (
    DiffEntry,
    KnobValidationError,
    OnboardingValidationError,
    RETRIEVAL_BACKENDS,
    RETRIEVAL_MODES,
    TEMPLATE_IDS,
    WIZARD_STEPS,
    WIZARD_STEP_DESCRIPTIONS,
    WIZARD_STEP_EYEBROWS,
    WIZARD_STEP_TITLES,
    WizardDraft,
    WizardPreview,
    WizardResult,
    diff_entry_from_change,
    validate_wizard_draft,
    validate_wizard_retrieval,
)
from .presets import (
    apply_preset,
    get_preset,
    list_presets,
    preset_ids,
    preset_knobs,
    preset_summary,
    preset_template,
    presets_for_template,
    resolve_preset_id,
)
from .render import (
    RICH_AVAILABLE,
    WIDTH,
    print_wizard_screen,
    render_wizard_plain,
    render_wizard_rich,
    wizard_to_json,
)
from .templates import (
    TEMPLATE_ORDER,
    TEMPLATES,
    TemplateSpec,
    directories_for,
    get_template,
    init_template_for_wizard,
    list_templates,
    resolve_template_id,
    template_choices,
    template_ids,
    template_metadata,
    template_summary,
)

__version__ = "1.0.0"

_WIZARD_SCREEN_EXPORTS = {
    "DetailsStep",
    "PresetStep",
    "PreviewStep",
    "ReadyStep",
    "TEXTUAL_AVAILABLE",
    "TemplateStep",
    "WIZARD_CSS",
    "WizardApp",
    "WizardScreen",
    "WizardView",
    "build_view",
    "create_studio_view",
    "create_view",
    "make_view",
    "mount",
    "ui_status",
    "wizard_view",
}

_WIZARD_APP_EXPORTS = {
    "EXIT_FAILURE",
    "EXIT_OK",
    "EXIT_USAGE",
    "build_parser",
    "main",
}


def __getattr__(name: str) -> Any:
    if name in _WIZARD_SCREEN_EXPORTS:
        from . import screen as _screen

        value = getattr(_screen, name)
        globals()[name] = value
        return value
    if name in _WIZARD_APP_EXPORTS:
        from . import app as _app

        value = getattr(_app, name)
        globals()[name] = value
        return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(set(globals()) | _WIZARD_SCREEN_EXPORTS | _WIZARD_APP_EXPORTS)


__all__ = [
    "__version__",
    "DetailsStep",
    "DiffEntry",
    "EXIT_FAILURE",
    "EXIT_OK",
    "EXIT_USAGE",
    "KnobValidationError",
    "OnboardingValidationError",
    "PresetStep",
    "PreviewStep",
    "ProjectWizardHandlers",
    "RICH_AVAILABLE",
    "RETRIEVAL_BACKENDS",
    "RETRIEVAL_MODES",
    "ReadyStep",
    "TEMPLATES",
    "TEMPLATE_IDS",
    "TEMPLATE_ORDER",
    "TEXTUAL_AVAILABLE",
    "TemplateSpec",
    "TemplateStep",
    "WIDTH",
    "WIZARD_CSS",
    "WIZARD_STEPS",
    "WIZARD_STEP_DESCRIPTIONS",
    "WIZARD_STEP_EYEBROWS",
    "WIZARD_STEP_TITLES",
    "WizardApp",
    "WizardController",
    "WizardDraft",
    "WizardHandlers",
    "WizardPreview",
    "WizardResult",
    "WizardScreen",
    "WizardView",
    "apply_knob_overrides",
    "apply_preset",
    "build_parser",
    "build_view",
    "changed_entries",
    "compute_diff",
    "create_studio_view",
    "create_view",
    "diff_counts",
    "diff_entry_from_change",
    "diff_to_dict",
    "directories_for",
    "get_preset",
    "get_template",
    "group_entries",
    "init_template_for_wizard",
    "list_presets",
    "list_templates",
    "main",
    "make_view",
    "mount",
    "preset_ids",
    "preset_knobs",
    "preset_summary",
    "preset_template",
    "presets_for_template",
    "print_wizard_screen",
    "render_diff_preview",
    "render_wizard_plain",
    "render_wizard_rich",
    "resolve_preset_id",
    "resolve_template_id",
    "template_choices",
    "template_ids",
    "template_metadata",
    "template_summary",
    "ui_status",
    "validate_wizard_draft",
    "validate_wizard_retrieval",
    "wizard_knob_paths",
    "wizard_to_json",
    "wizard_view",
]
