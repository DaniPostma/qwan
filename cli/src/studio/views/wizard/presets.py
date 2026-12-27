"""Preset helpers for the QWAN Studio project wizard.

Presets are curated, schema-validated knob bundles from
:mod:`studio.onboarding.catalog`.  This module resolves preset ids/aliases and
projects a preset onto a :class:`WizardDraft` (template, knob draft, retrieval
mode, corpus path, and instant-train defaults).
"""

from __future__ import annotations

from typing import Any

from studio.onboarding.catalog import (
    get_preset as _get_preset,
    list_presets as _list_presets,
    preset_ids as _preset_ids,
    resolve_preset_id as _resolve_preset_id,
)
from studio.onboarding.models import OnboardingValidationError, normalize_retrieval_mode

from .models import WizardDraft
from .templates import get_template

__version__ = "1.0.0"


def list_presets():
    """Return onboarding presets sorted by display order."""
    return _list_presets()


def preset_ids() -> tuple[str, ...]:
    return _preset_ids()


def resolve_preset_id(raw: str) -> str:
    try:
        return _resolve_preset_id(raw)
    except ValueError as exc:
        raise OnboardingValidationError([str(exc)]) from exc


def get_preset(raw: str):
    canonical = resolve_preset_id(raw)
    return _get_preset(canonical)


def preset_knobs(raw: str) -> dict[str, Any]:
    """Return a mutable copy of the preset's flat knob map."""
    return dict(get_preset(raw).knobs)


def preset_template(raw: str) -> str:
    return get_preset(raw).template


def presets_for_template(raw_template: str) -> list[Any]:
    """List presets in display order whose template matches ``raw_template``."""
    from .templates import resolve_template_id

    try:
        canonical = resolve_template_id(raw_template)
    except OnboardingValidationError:
        return []
    return [preset for preset in list_presets() if preset.template == canonical]


def preset_summary(raw: str) -> dict[str, Any]:
    preset = get_preset(raw)
    return {
        "id": preset.id,
        "name": preset.name,
        "tagline": preset.tagline,
        "template": preset.template,
        "knob_count": len(preset.knobs),
        "badge": preset.badge,
        "order": preset.order,
    }


def apply_preset(
    draft: WizardDraft,
    raw: str,
    *,
    keep_project: bool = True,
) -> WizardDraft:
    """Apply a preset's template and knob defaults to ``draft`` in place."""
    canonical = resolve_preset_id(raw)
    preset = _get_preset(canonical)
    spec = get_template(preset.template)
    preserved = {
        "name": draft.name,
        "directory": draft.directory,
        "model_name": draft.model_name,
        "description": draft.description,
        "git": draft.git,
        "force": draft.force,
        "dry_run": draft.dry_run,
        "open_in_studio": draft.open_in_studio,
    }
    keep_dataset = draft.dataset if draft.dataset not in ("", "data/train.bin") else ""

    draft.preset_id = canonical
    draft.template = spec.id
    draft.knobs = dict(preset.knobs)
    draft.skipped_review = False
    draft.include_train = spec.supports_train

    knob_enabled = preset.knobs.get("retrieval_index.backend.enabled")
    default_mode = spec.retrieval_default
    if isinstance(knob_enabled, bool):
        draft.retrieval_enabled = knob_enabled
    else:
        draft.retrieval_enabled = default_mode != "off"

    index_type = preset.knobs.get("retrieval_index.backend.index_type")
    try:
        if isinstance(index_type, str) and index_type:
            draft.retrieval_mode = normalize_retrieval_mode(index_type)
        elif default_mode != "off":
            draft.retrieval_mode = normalize_retrieval_mode(default_mode)
        else:
            draft.retrieval_mode = "off"
    except OnboardingValidationError:
        draft.retrieval_mode = "hybrid" if draft.retrieval_enabled else "off"

    backend = preset.knobs.get("retrieval_index.backend.backend")
    if isinstance(backend, str) and backend:
        draft.retrieval_backend = backend
    else:
        draft.retrieval_backend = "builtin"

    paths = preset.knobs.get("corpus.sources.paths")
    if isinstance(paths, list) and paths and isinstance(paths[0], str):
        draft.corpus_path = paths[0]
    elif default_mode != "off":
        draft.corpus_path = "corpus"

    draft.instant_train = canonical != "blank"

    dataset_path = preset.knobs.get("training.data.dataset_path")
    if keep_dataset:
        draft.dataset = keep_dataset
    elif isinstance(dataset_path, str) and dataset_path:
        draft.dataset = dataset_path

    if keep_project:
        for key, value in preserved.items():
            setattr(draft, key, value)
    return draft


__all__ = [
    "apply_preset",
    "get_preset",
    "list_presets",
    "preset_ids",
    "preset_knobs",
    "preset_summary",
    "preset_template",
    "presets_for_template",
    "resolve_preset_id",
]
