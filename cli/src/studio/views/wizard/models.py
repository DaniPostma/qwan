"""Pure-stdlib data models for the QWAN Studio project wizard.

The project wizard is the reusable project-creation view that lives beside the
first-run onboarding flow.  It shares the schema-validated knob catalogue and
template metadata with :mod:`studio.onboarding`, but keeps its own step model
so it can be embedded in Studio or driven headlessly from ``python -m
studio.views.wizard``.

No Textual, Rich, or command-package imports live here.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Mapping

from studio.onboarding.models import (
    CreationOutcome,
    KnobChange,
    KnobValidationError,
    OnboardingValidationError,
    QuickAction,
    derive_model_name,
    normalize_retrieval_mode,
    normalize_template,
    slugify,
    template_directories,
    template_info,
    validate_backend,
    validate_description,
    validate_directory,
    validate_model_name,
    validate_project_name,
    validate_relative_path,
    validate_retrieval_mode,
)

__version__ = "1.0.0"

#: Ordered screens of the project wizard view.
WIZARD_STEPS: tuple[str, ...] = (
    "template",
    "details",
    "preset",
    "preview",
    "ready",
)

WIZARD_STEP_TITLES: dict[str, str] = {
    "template": "Template",
    "details": "Project details",
    "preset": "Preset",
    "preview": "Knob diff preview",
    "ready": "Ready",
}

WIZARD_STEP_EYEBROWS: dict[str, str] = {
    "template": "PROJECT WIZARD",
    "details": "PROJECT DETAILS",
    "preset": "STARTING POINT",
    "preview": "KNOB DIFF PREVIEW",
    "ready": "READY",
}

WIZARD_STEP_DESCRIPTIONS: dict[str, str] = {
    "template": "Choose chat, rag, train, agent, or custom. Each creates the right directories.",
    "details": "Name the project, choose where it lives, and set the model identifier.",
    "preset": "Pick a preset to fill the template and schema-validated knob draft.",
    "preview": "Review directories, retrieval choices, and the knob diff against defaults.",
    "ready": "Create the project, write qwan.json, and open it in Studio.",
}

TEMPLATE_IDS: tuple[str, ...] = ("chat", "rag", "train", "agent", "custom")
RETRIEVAL_MODES: tuple[str, ...] = ("hybrid", "dense", "bm25", "off")
RETRIEVAL_BACKENDS: tuple[str, ...] = ("builtin", "ann", "exact", "disk")


@dataclass
class WizardDraft:
    """Editable project definition driven by the wizard handlers."""

    name: str = ""
    directory: str = ""
    template: str = "chat"
    model_name: str = ""
    description: str = ""
    dataset: str = "data/train.bin"
    checkpoint: str = ""
    include_train: bool = True
    git: bool = False
    force: bool = False
    dry_run: bool = False
    preset_id: str = "local-assistant"
    retrieval_enabled: bool = True
    retrieval_mode: str = "hybrid"
    retrieval_backend: str = "builtin"
    corpus_path: str = "corpus"
    instant_train: bool = True
    open_in_studio: bool = True
    knobs: dict[str, Any] = field(default_factory=dict)
    skipped_review: bool = False

    def copy(self) -> "WizardDraft":
        return replace(self, knobs=dict(self.knobs))

    def effective_model_name(self) -> str:
        if self.model_name.strip():
            return self.model_name.strip()
        return derive_model_name(self.name or "qwan_project")

    def effective_directory(self) -> str:
        raw = self.directory.strip()
        if raw:
            return raw
        return (self.name.strip() or "qwan-project")

    def effective_retrieval_mode(self) -> str:
        try:
            mode = normalize_retrieval_mode(self.retrieval_mode or "hybrid")
        except OnboardingValidationError:
            mode = "hybrid"
        if not self.retrieval_enabled:
            return "off"
        return mode

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "directory": self.directory,
            "template": self.template,
            "model_name": self.model_name,
            "description": self.description,
            "dataset": self.dataset,
            "checkpoint": self.checkpoint,
            "include_train": self.include_train,
            "git": self.git,
            "force": self.force,
            "dry_run": self.dry_run,
            "preset_id": self.preset_id,
            "retrieval_enabled": self.retrieval_enabled,
            "retrieval_mode": self.retrieval_mode,
            "retrieval_backend": self.retrieval_backend,
            "corpus_path": self.corpus_path,
            "instant_train": self.instant_train,
            "open_in_studio": self.open_in_studio,
            "knobs": dict(self.knobs),
            "skipped_review": self.skipped_review,
        }

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any] | None) -> "WizardDraft":
        draft = cls()
        if not isinstance(data, Mapping):
            return draft
        for key in (
            "name",
            "directory",
            "model_name",
            "description",
            "dataset",
            "checkpoint",
            "corpus_path",
            "retrieval_backend",
        ):
            value = data.get(key)
            if isinstance(value, str):
                setattr(draft, key, value)
        for key in (
            "include_train",
            "git",
            "force",
            "dry_run",
            "retrieval_enabled",
            "instant_train",
            "open_in_studio",
            "skipped_review",
        ):
            value = data.get(key)
            if isinstance(value, bool):
                setattr(draft, key, value)
        template = data.get("template")
        if isinstance(template, str) and template:
            draft.template = normalize_template(template)
        preset_id = data.get("preset_id")
        if isinstance(preset_id, str) and preset_id:
            draft.preset_id = preset_id
        retrieval_mode = data.get("retrieval_mode")
        if isinstance(retrieval_mode, str) and retrieval_mode:
            draft.retrieval_mode = normalize_retrieval_mode(retrieval_mode)
        knobs = data.get("knobs")
        if isinstance(knobs, Mapping):
            draft.knobs = dict(knobs)
        return draft


@dataclass
class DiffEntry:
    """One knob row in the wizard's diff preview."""

    path: str
    label: str
    group: str
    kind: str
    value: Any
    default: Any
    changed: bool
    description: str = ""
    why: str = ""
    choices: tuple[Any, ...] = ()
    minimum: float | int | None = None
    maximum: float | int | None = None

    def value_text(self) -> str:
        return _format_wizard_value(self.value)

    def default_text(self) -> str:
        return _format_wizard_value(self.default)

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "label": self.label,
            "group": self.group,
            "kind": self.kind,
            "value": self.value,
            "default": self.default,
            "changed": self.changed,
            "description": self.description,
            "why": self.why,
            "choices": list(self.choices),
            "minimum": self.minimum,
            "maximum": self.maximum,
        }


def _format_wizard_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        text = f"{value:.10g}"
        return text
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_format_wizard_value(item) for item in value) + "]"
    if value is None:
        return "(unset)"
    return str(value)


def diff_entry_from_change(change: KnobChange) -> DiffEntry:
    spec = change.spec
    return DiffEntry(
        path=change.path,
        label=change.label,
        group=spec.group,
        kind=spec.kind,
        value=change.value,
        default=change.default,
        changed=change.changed,
        description=spec.description,
        why=spec.why,
        choices=tuple(spec.choices or ()),
        minimum=spec.minimum,
        maximum=spec.maximum,
    )


@dataclass
class WizardPreview:
    """Serializable preview of what the wizard will create."""

    project_name: str
    directory: str
    template: str
    template_title: str
    preset_id: str
    preset_name: str
    directories: tuple[str, ...]
    retrieval_mode: str
    retrieval_backend: str
    corpus_path: str
    instant_train: bool
    open_in_studio: bool
    init_template: str
    changed_knobs: int
    total_knobs: int
    files: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_name": self.project_name,
            "directory": self.directory,
            "template": self.template,
            "template_title": self.template_title,
            "preset_id": self.preset_id,
            "preset_name": self.preset_name,
            "directories": list(self.directories),
            "retrieval_mode": self.retrieval_mode,
            "retrieval_backend": self.retrieval_backend,
            "corpus_path": self.corpus_path,
            "instant_train": self.instant_train,
            "open_in_studio": self.open_in_studio,
            "init_template": self.init_template,
            "changed_knobs": self.changed_knobs,
            "total_knobs": self.total_knobs,
            "files": list(self.files),
            "warnings": list(self.warnings),
        }


@dataclass
class WizardResult:
    """Final state returned once the wizard reaches the ready screen."""

    ok: bool = False
    cancelled: bool = False
    skipped: bool = False
    profile: dict[str, Any] = field(default_factory=dict)
    outcome: CreationOutcome | None = None
    qwan_json_path: str = ""
    next_steps: list[QuickAction] = field(default_factory=list)
    messages: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "cancelled": self.cancelled,
            "skipped": self.skipped,
            "profile": dict(self.profile),
            "outcome": self.outcome.to_dict() if self.outcome else None,
            "qwan_json_path": self.qwan_json_path,
            "next_steps": [action.to_dict() for action in self.next_steps],
            "messages": list(self.messages),
        }


def validate_wizard_draft(draft: WizardDraft) -> tuple[list[str], dict[str, str]]:
    """Return ``(errors, field_errors)`` for the details screen."""
    errors: list[str] = []
    field_errors: dict[str, str] = {}
    name_errors = validate_project_name(draft.name)
    if name_errors:
        errors.extend(name_errors)
        field_errors["name"] = name_errors[0]
    dir_errors = validate_directory(draft.directory)
    if dir_errors:
        errors.extend(dir_errors)
        field_errors["directory"] = dir_errors[0]
    try:
        normalize_template(draft.template)
    except OnboardingValidationError as exc:
        errors.extend(exc.errors)
        field_errors["template"] = exc.errors[0]
    model_errors = validate_model_name(draft.model_name)
    if model_errors:
        errors.extend(model_errors)
        field_errors["model_name"] = model_errors[0]
    desc_errors = validate_description(draft.description)
    if desc_errors:
        errors.extend(desc_errors)
        field_errors["description"] = desc_errors[0]
    dataset_errors = validate_relative_path(draft.dataset, "Dataset path")
    if dataset_errors:
        errors.extend(dataset_errors)
        field_errors["dataset"] = dataset_errors[0]
    if draft.checkpoint.strip():
        ckpt_errors = validate_relative_path(draft.checkpoint, "Checkpoint path")
        if ckpt_errors:
            errors.extend(ckpt_errors)
            field_errors["checkpoint"] = ckpt_errors[0]
    return errors, field_errors


def validate_wizard_retrieval(draft: WizardDraft) -> list[str]:
    errors: list[str] = []
    errors.extend(validate_retrieval_mode(draft.retrieval_mode))
    errors.extend(validate_backend(draft.retrieval_backend))
    errors.extend(validate_relative_path(draft.corpus_path or "corpus", "Corpus path"))
    return errors


__all__ = [
    "DiffEntry",
    "KnobValidationError",
    "OnboardingValidationError",
    "RETRIEVAL_BACKENDS",
    "RETRIEVAL_MODES",
    "TEMPLATE_IDS",
    "WIZARD_STEPS",
    "WIZARD_STEP_DESCRIPTIONS",
    "WIZARD_STEP_EYEBROWS",
    "WIZARD_STEP_TITLES",
    "WizardDraft",
    "WizardPreview",
    "WizardResult",
    "diff_entry_from_change",
    "slugify",
    "template_directories",
    "template_info",
    "validate_wizard_draft",
    "validate_wizard_retrieval",
]
