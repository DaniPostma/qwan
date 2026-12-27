"""Stateful handlers for the QWAN Studio project wizard.

:class:`WizardHandlers` is the UI-agnostic controller behind the wizard view,
the plain renderer, and the standalone CLI.  It owns the editable
:class:`WizardDraft`, validates each step, computes the knob diff preview,
creates directories and project files through the onboarding ``InitAdapter``,
writes validated ``qwan.json``, and exposes the open-in-studio handoff.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping, Sequence

from studio.onboarding.adapters import InitAdapter, ProgressCallback
from studio.onboarding.catalog import (
    get_knob_spec,
    get_knob_specs,
    resolve_knob_path,
)
from studio.onboarding.models import (
    CreationOutcome,
    KnobValidationError,
    OnboardingProfile,
    OnboardingValidationError,
    QuickAction,
    init_template_for,
    normalize_retrieval_mode,
    normalize_template,
    open_in_studio_command,
    slugify,
    template_directories,
    template_info,
    validate_knobs,
)
from studio.onboarding.state import OnboardingStore, write_qwan_json

from .diff import (
    apply_knob_overrides,
    changed_entries,
    compute_diff,
    diff_counts,
    group_entries,
    render_diff_preview,
)
from .models import (
    DiffEntry,
    WIZARD_STEPS,
    WIZARD_STEP_DESCRIPTIONS,
    WIZARD_STEP_EYEBROWS,
    WIZARD_STEP_TITLES,
    WizardDraft,
    WizardPreview,
    WizardResult,
    validate_wizard_draft,
    validate_wizard_retrieval,
)
from .presets import apply_preset, get_preset, list_presets, resolve_preset_id
from .templates import (
    directories_for,
    get_template,
    init_template_for_wizard,
    list_templates,
)

__version__ = "1.0.0"


class WizardHandlers:
    """Deterministic controller for the project wizard view."""

    def __init__(
        self,
        *,
        cwd: str | Path | None = None,
        adapter: InitAdapter | None = None,
        store: OnboardingStore | None = None,
        initial_draft: WizardDraft | Mapping[str, Any] | None = None,
        preset_id: str | None = None,
        knob_overrides: Mapping[str, Any] | None = None,
        progress: ProgressCallback | None = None,
    ) -> None:
        self.cwd = Path(cwd or Path.cwd())
        self.adapter = adapter or InitAdapter(cwd=self.cwd)
        self.store = store
        self.progress = progress
        raw_mapping: Mapping[str, Any] | None = (
            initial_draft.to_dict()
            if isinstance(initial_draft, WizardDraft)
            else initial_draft
        )
        self.draft = WizardDraft.from_mapping(raw_mapping)
        self.step_index = 0
        self.max_step_index = 0
        self.visited: set[str] = {"template"}
        self.errors: list[str] = []
        self.field_errors: dict[str, str] = {}
        self.outcome: CreationOutcome | None = None
        self.result: WizardResult | None = None
        self.qwan_json_path: str = ""
        self._preview: WizardPreview | None = None

        if preset_id is not None:
            self.select_preset(preset_id)
        elif not self.draft.knobs:
            explicit_preset = isinstance(raw_mapping, Mapping) and bool(
                raw_mapping.get("preset_id")
            )
            if explicit_preset:
                self.select_preset(self.draft.preset_id)
            else:
                # Preserve an initial template by applying its default preset.
                self.select_preset(get_template(self.draft.template).default_preset)
        if knob_overrides:
            try:
                apply_knob_overrides(self.draft, knob_overrides)
            except KnobValidationError as exc:
                self.errors = [str(exc)]
                self.field_errors[exc.path] = "; ".join(exc.errors)
            self._sync_identity_knobs()

    # ------------------------------------------------------------ properties
    @property
    def step_id(self) -> str:
        return WIZARD_STEPS[self.step_index]

    @property
    def step_title(self) -> str:
        return WIZARD_STEP_TITLES.get(self.step_id, self.step_id)

    @property
    def step_eyebrow(self) -> str:
        return WIZARD_STEP_EYEBROWS.get(self.step_id, "PROJECT WIZARD")

    @property
    def step_description(self) -> str:
        return WIZARD_STEP_DESCRIPTIONS.get(self.step_id, "")

    @property
    def total_steps(self) -> int:
        return len(WIZARD_STEPS)

    @property
    def progress_fraction(self) -> float:
        return (self.step_index + 1) / max(1, self.total_steps)

    @property
    def can_back(self) -> bool:
        return self.step_index > 0 and self.outcome is None

    @property
    def can_next(self) -> bool:
        if self.outcome is not None and not self.outcome.ok:
            return True
        return self.step_id != "ready"

    @property
    def preset(self):
        return get_preset(self.draft.preset_id)

    @property
    def template(self):
        return get_template(self.draft.template)

    @property
    def knob_specs(self) -> dict[str, Any]:
        return get_knob_specs()

    def progress_items(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for index, step in enumerate(WIZARD_STEPS):
            if index == self.step_index:
                status = "current"
            elif step in self.visited:
                status = "done"
            else:
                status = "pending"
            items.append(
                {
                    "id": step,
                    "title": WIZARD_STEP_TITLES.get(step, step),
                    "status": status,
                    "index": index,
                }
            )
        return items

    def clear_errors(self) -> None:
        self.errors = []
        self.field_errors = {}

    # -------------------------------------------------------------- mutations
    def select_template(self, raw_template: str) -> bool:
        try:
            canonical = normalize_template(raw_template)
        except OnboardingValidationError as exc:
            self.errors = list(exc.errors)
            self.field_errors["template"] = exc.errors[0] if exc.errors else "invalid template"
            return False
        info = get_template(canonical)
        self.draft.template = canonical
        self.select_preset(info.default_preset)
        self.draft.instant_train = canonical != "custom"
        self.clear_errors()
        self._preview = None
        return True

    def update_draft(self, **changes: Any) -> None:
        allowed = {
            "name",
            "directory",
            "template",
            "model_name",
            "description",
            "dataset",
            "checkpoint",
            "include_train",
            "git",
            "force",
            "dry_run",
            "retrieval_enabled",
            "retrieval_mode",
            "retrieval_backend",
            "corpus_path",
            "instant_train",
            "open_in_studio",
        }
        apply_template = False
        template_value = None
        for key, value in changes.items():
            if key not in allowed:
                continue
            if key == "template" and isinstance(value, str):
                try:
                    normalized = normalize_template(value)
                except OnboardingValidationError as exc:
                    self.errors = list(exc.errors)
                    self.field_errors["template"] = exc.errors[0] if exc.errors else "invalid template"
                    continue
                if normalized != self.draft.template:
                    apply_template = True
                    template_value = normalized
                value = normalized
            elif key == "retrieval_mode" and isinstance(value, str):
                try:
                    value = normalize_retrieval_mode(value)
                except OnboardingValidationError as exc:
                    self.errors = list(exc.errors)
                    self.field_errors["retrieval_mode"] = exc.errors[0] if exc.errors else "invalid mode"
                    continue
            if isinstance(value, str) and key != "description":
                value = value.strip() if key != "directory" else value
            setattr(self.draft, key, value)
        if apply_template and template_value is not None:
            info = get_template(template_value)
            self.select_preset(info.default_preset)
            self.draft.instant_train = template_value != "custom"
        self._sync_identity_knobs()
        self._preview = None
        if not self.field_errors:
            self.clear_errors()

    def select_preset(self, raw_preset: str, *, keep_project: bool = True) -> bool:
        try:
            canonical = resolve_preset_id(raw_preset)
        except OnboardingValidationError as exc:
            self.errors = list(exc.errors)
            return False
        apply_preset(self.draft, canonical, keep_project=keep_project)
        self._sync_identity_knobs()
        self._preview = None
        self.clear_errors()
        return True

    def set_retrieval(self, **changes: Any) -> bool:
        allowed = {
            "retrieval_enabled",
            "retrieval_mode",
            "retrieval_backend",
            "corpus_path",
            "instant_train",
        }
        filtered = {key: value for key, value in changes.items() if key in allowed}
        self.update_draft(**filtered)
        self._preview = None
        return not self.errors

    def apply_retrieval_knobs(self) -> None:
        mode = self.draft.effective_retrieval_mode()
        enabled = mode != "off"
        self.draft.knobs["retrieval_index.backend.enabled"] = enabled
        if enabled:
            self.draft.knobs["retrieval_index.backend.index_type"] = mode
            self.draft.knobs["retrieval_index.backend.backend"] = (
                self.draft.retrieval_backend or "builtin"
            )
            self.draft.knobs["corpus.sources.enabled"] = True
            self.draft.knobs["corpus.sources.paths"] = [self.draft.corpus_path or "corpus"]
        else:
            self.draft.knobs["retrieval_index.backend.index_type"] = "hybrid"
            self.draft.knobs["corpus.sources.enabled"] = False
        if self.draft.instant_train:
            self.draft.knobs["training.loop.enabled"] = True
            self.draft.knobs.setdefault("training.loop.epochs", 1)
            self.draft.knobs["training.loop.max_steps"] = 64
            self.draft.knobs["adapters.lora.enabled"] = True
            self.draft.knobs["fast_weights.delta.delta_enabled"] = True
        else:
            self.draft.knobs["adapters.lora.enabled"] = False
            self.draft.knobs["fast_weights.delta.delta_enabled"] = False
            current = self.draft.knobs.get("training.loop.max_steps", 10000)
            if isinstance(current, int) and current <= 64:
                self.draft.knobs["training.loop.max_steps"] = 10000
        self._sync_identity_knobs()

    def _sync_identity_knobs(self) -> None:
        if "project.identity.name" in self.knob_specs:
            name = self.draft.name.strip() or "qwan-project"
            self.draft.knobs["project.identity.name"] = name
            self.draft.knobs["project.identity.slug"] = slugify(name)
            if self.draft.description.strip():
                self.draft.knobs["project.identity.description"] = self.draft.description.strip()

    # ------------------------------------------------------------------ knobs
    def set_knob(self, raw_path: str, value: Any) -> Any:
        path = resolve_knob_path(raw_path)
        if path is None:
            raise KnobValidationError(raw_path, ["unknown knob"])
        spec = get_knob_spec(path)
        if spec is None:
            raise KnobValidationError(raw_path, ["unknown knob"])
        coerced = spec.coerce(value)
        issues = spec.validate(coerced)
        if issues:
            raise KnobValidationError(path, issues)
        self.draft.knobs[path] = coerced
        self.draft.skipped_review = False
        self._preview = None
        self.clear_errors()
        return coerced

    def reset_knob(self, raw_path: str, *, to_preset: bool = False) -> Any:
        path = resolve_knob_path(raw_path)
        if path is None:
            raise KnobValidationError(raw_path, ["unknown knob"])
        spec = get_knob_spec(path)
        if spec is None:
            raise KnobValidationError(raw_path, ["unknown knob"])
        if to_preset:
            value = spec.coerce(self.preset.knobs.get(path, spec.default))
        else:
            value = spec.default
        self.draft.knobs[path] = value
        self._preview = None
        self.clear_errors()
        return value

    def toggle_knob(self, raw_path: str) -> bool:
        path = resolve_knob_path(raw_path)
        if path is None:
            raise KnobValidationError(raw_path, ["unknown knob"])
        spec = get_knob_spec(path)
        if spec is None or spec.kind != "boolean":
            raise KnobValidationError(raw_path, ["not a boolean knob"])
        current = bool(self.draft.knobs.get(path, spec.default))
        self.draft.knobs[path] = not current
        self.draft.skipped_review = False
        self._preview = None
        self.clear_errors()
        return not current

    def cycle_knob(self, raw_path: str, *, reverse: bool = False) -> Any:
        path = resolve_knob_path(raw_path)
        if path is None:
            raise KnobValidationError(raw_path, ["unknown knob"])
        spec = get_knob_spec(path)
        if spec is None or spec.kind != "enum" or not spec.choices:
            raise KnobValidationError(raw_path, ["not an enum knob"])
        current = self.draft.knobs.get(path, spec.default)
        choices = list(spec.choices)
        try:
            index = choices.index(current)
        except ValueError:
            index = 0
        step = -1 if reverse else 1
        value = choices[(index + step) % len(choices)]
        self.draft.knobs[path] = value
        self.draft.skipped_review = False
        self._preview = None
        self.clear_errors()
        return value

    def skip_knobs(self) -> bool:
        """Restore the preset's knob values and continue to the diff preview."""
        self.draft.knobs = dict(self.preset.knobs)
        self.draft.skipped_review = True
        self._sync_identity_knobs()
        self._preview = None
        preview_index = WIZARD_STEPS.index("preview")
        if self.step_index < preview_index:
            self.step_index = preview_index
            self.max_step_index = max(self.max_step_index, preview_index)
            self.visited.add(self.step_id)
            self.clear_errors()
        return True

    def skip_retrieval(self) -> bool:
        """Restore retrieval/instant-train defaults, apply, and create if previewing."""
        info = self.template
        mode = info.retrieval_default or "off"
        preset_knobs = self.preset.knobs
        enabled = preset_knobs.get("retrieval_index.backend.enabled")
        if isinstance(enabled, bool):
            self.draft.retrieval_enabled = enabled
        else:
            self.draft.retrieval_enabled = mode != "off"
        index_type = preset_knobs.get("retrieval_index.backend.index_type")
        try:
            if isinstance(index_type, str) and index_type:
                self.draft.retrieval_mode = normalize_retrieval_mode(index_type)
            elif mode != "off":
                self.draft.retrieval_mode = normalize_retrieval_mode(mode)
            else:
                self.draft.retrieval_mode = "off"
        except OnboardingValidationError:
            self.draft.retrieval_mode = "hybrid" if self.draft.retrieval_enabled else "off"
        if not self.draft.retrieval_enabled:
            self.draft.retrieval_mode = "off"
        backend = preset_knobs.get("retrieval_index.backend.backend")
        self.draft.retrieval_backend = backend if isinstance(backend, str) and backend else "builtin"
        paths = preset_knobs.get("corpus.sources.paths")
        if isinstance(paths, list) and paths and isinstance(paths[0], str):
            self.draft.corpus_path = paths[0]
        elif mode != "off":
            self.draft.corpus_path = "corpus"
        self.draft.instant_train = self.draft.preset_id != "blank"
        self._preview = None
        if self.step_id == "preview":
            return self.create()
        return True

    # ------------------------------------------------------------------- diff
    def diff(self, *, include_unchanged: bool = True) -> list[DiffEntry]:
        return compute_diff(self.draft, include_unchanged=include_unchanged)

    def changed_knobs(self) -> list[DiffEntry]:
        return changed_entries(self.draft)

    def diff_counts(self) -> dict[str, int]:
        return diff_counts(self.draft)

    def preview_text(self, *, changed_only: bool = False) -> str:
        return render_diff_preview(self.draft, changed_only=changed_only)

    # -------------------------------------------------------------- validation
    def validate_template(self) -> list[str]:
        try:
            normalize_template(self.draft.template)
        except OnboardingValidationError as exc:
            return list(exc.errors)
        return []

    def validate_preset(self) -> list[str]:
        errors: list[str] = []
        try:
            resolve_preset_id(self.draft.preset_id)
        except OnboardingValidationError as exc:
            errors.extend(exc.errors)
        issues = validate_knobs(self.draft.knobs, self.knob_specs)
        for path, problems in issues.items():
            label = self.knob_specs[path].label if path in self.knob_specs else path
            errors.extend(f"{label} ({path}): {problem}" for problem in problems)
        return errors

    def validate_knob_review(self) -> list[str]:
        return self.validate_preset()

    def validate_current(self) -> list[str]:
        step = self.step_id
        if step == "template":
            errors = self.validate_template()
        elif step == "details":
            errors, field_errors = validate_wizard_draft(self.draft)
            self.field_errors = field_errors
        elif step == "preset":
            errors = self.validate_preset()
        elif step == "preview":
            errors, field_errors = validate_wizard_draft(self.draft)
            self.field_errors = field_errors
            errors.extend(self.validate_preset())
            errors.extend(validate_wizard_retrieval(self.draft))
        elif step == "ready":
            if self.outcome is None:
                errors = ["Project has not been created yet."]
            elif not self.outcome.ok:
                errors = list(self.outcome.errors) or ["Project creation failed."]
            else:
                errors = []
        else:
            errors = [f"Unknown wizard step '{step}'."]
        self.errors = errors
        return errors

    # -------------------------------------------------------------- navigation
    def next_step(self) -> bool:
        if self.step_id == "ready":
            return self.validate_current() == []
        errors = self.validate_current()
        if errors:
            return False
        if self.step_id == "template":
            if not self.draft.knobs:
                self.select_preset(self.draft.preset_id)
        if self.step_id == "details":
            if not self.draft.knobs:
                self.select_preset(self.draft.preset_id)
        if self.step_id == "preset":
            self._sync_identity_knobs()
        if self.step_id == "preview":
            if not self.create():
                return False
        return self._advance()

    def back_step(self) -> bool:
        if not self.can_back:
            return False
        self.step_index -= 1
        self.clear_errors()
        return True

    def go_to(self, step: str) -> bool:
        if step not in WIZARD_STEPS:
            self.errors = [f"Unknown wizard step '{step}'."]
            return False
        target = WIZARD_STEPS.index(step)
        if target == self.step_index:
            return True
        if target < self.step_index:
            self.step_index = target
            self.clear_errors()
            return True
        while self.step_index < target:
            if self.step_id == "preview":
                return self.create() and self.step_index == target
            if not self.next_step():
                return False
        return self.step_index == target

    def _advance(self) -> bool:
        if self.step_index >= len(WIZARD_STEPS) - 1:
            return True
        self.step_index += 1
        self.max_step_index = max(self.max_step_index, self.step_index)
        self.visited.add(WIZARD_STEPS[self.step_index])
        self.clear_errors()
        return True

    # ------------------------------------------------------------------ create
    def build_profile(self, outcome: CreationOutcome | None = None) -> OnboardingProfile:
        project_name = self.draft.name.strip() or (
            outcome.project_name if outcome and outcome.project_name else "qwan-project"
        )
        if outcome is not None and outcome.directory:
            directory = outcome.directory
        else:
            directory = self.adapter.resolved_directory(self.draft)
        self.draft.name = project_name
        self._sync_identity_knobs()
        knobs = dict(self.draft.knobs)
        knobs.update(
            {
                "project.identity.name": project_name,
                "project.identity.slug": slugify(project_name),
            }
        )
        return OnboardingProfile(
            preset_id=self.preset.id,
            preset_name=self.preset.name,
            project_name=project_name,
            project_directory=directory,
            template=self.draft.template,
            retrieval_enabled=bool(self.draft.retrieval_enabled),
            retrieval_mode=self.draft.retrieval_mode,
            corpus_path=self.draft.corpus_path,
            instant_train=bool(self.draft.instant_train),
            open_in_studio=bool(self.draft.open_in_studio),
            knobs=knobs,
            skipped_review=bool(self.draft.skipped_review),
            qwan_json_path=self.qwan_json_path,
        )

    def planned_preview(self) -> WizardPreview:
        info = get_template(self.draft.template)
        directories = directories_for(
            self.draft.template,
            retrieval_mode=self.draft.effective_retrieval_mode(),
            corpus_path=self.draft.corpus_path or "corpus",
            instant_train=bool(self.draft.instant_train),
        )
        counts = self.diff_counts()
        files = ("model.qms", "qwan.toml", "README.md", ".gitignore", "qwan.json")
        warnings: list[str] = []
        if self.draft.template == "custom":
            warnings.append("Custom template uses a minimal one-layer graph; add your own spec.")
        if self.draft.effective_retrieval_mode() != "off" and not self.draft.corpus_path.strip():
            warnings.append("Corpus path is empty; defaulting to 'corpus'.")
        return WizardPreview(
            project_name=self.draft.name.strip() or "qwan-project",
            directory=self.adapter.resolved_directory(self.draft),
            template=self.draft.template,
            template_title=info.title,
            preset_id=self.draft.preset_id,
            preset_name=self.preset.name,
            directories=directories,
            retrieval_mode=self.draft.effective_retrieval_mode(),
            retrieval_backend=self.draft.retrieval_backend or "builtin",
            corpus_path=self.draft.corpus_path or "corpus",
            instant_train=bool(self.draft.instant_train),
            open_in_studio=bool(self.draft.open_in_studio),
            init_template=init_template_for(self.draft.template),
            changed_knobs=counts["changed"],
            total_knobs=counts["total"],
            files=files,
            warnings=tuple(warnings),
        )

    def preview(self) -> dict[str, Any]:
        preview = self.planned_preview()
        payload = preview.to_dict()
        payload["grouped_diff"] = {
            group: [entry.to_dict() for entry in entries]
            for group, entries in group_entries(self.diff(include_unchanged=True))
        }
        return payload

    def next_steps(self, outcome: CreationOutcome | None = None) -> list[QuickAction]:
        outcome = outcome or self.outcome
        project = self.draft.name.strip() or (
            outcome.project_name if outcome and outcome.project_name else "qwan-project"
        )
        directory = outcome.directory if outcome and outcome.directory else self.adapter.resolved_directory(self.draft)
        compiled = (
            outcome.compiled_path if outcome and outcome.compiled_path else f"compiled/{project}.qbin"
        )
        spec = outcome.spec_path if outcome else "model.qms"
        actions: list[QuickAction] = []
        if self.draft.dry_run:
            actions.append(
                QuickAction(
                    id="create",
                    label="Create for real",
                    command=(
                        f"qwan project new --name {project} --template {self.draft.template} "
                        f"--preset {self.draft.preset_id} --yes"
                    ),
                    detail="Drop --dry-run, or re-run the wizard without dry-run.",
                    primary=True,
                )
            )
            return actions
        if self.draft.open_in_studio:
            actions.append(
                QuickAction(
                    id="studio",
                    label="Open in Studio",
                    command=open_in_studio_command(directory),
                    detail="Explore the project, review knobs, build the RBNN index, and train.",
                    primary=True,
                )
            )
        actions.append(
            QuickAction(
                id="compile",
                label="Compile the model",
                command=f"qwan compile {spec} --out {compiled}",
                detail="Build a runnable qbin artifact from model.qms.",
            )
        )
        if self.draft.include_train and self.template.supports_train:
            detail = (
                "Instant-train warm start is on: a short local pass makes the project runnable."
                if self.draft.instant_train
                else "Use the dataset hints written into the project."
            )
            actions.append(
                QuickAction(
                    id="train",
                    label="Start training",
                    command=f"qwan train {spec} --dataset {self.draft.dataset}",
                    detail=detail,
                )
            )
        if self.draft.effective_retrieval_mode() != "off":
            actions.append(
                QuickAction(
                    id="index",
                    label="Build the RBNN retrieval index",
                    command=f"qwan retrieval build --corpus {self.draft.corpus_path or 'corpus'}",
                    detail="Chunk the corpus and build the local neural retrieval network index.",
                )
            )
        actions.append(
            QuickAction(
                id="doctor",
                label="Check the environment",
                command="qwan doctor",
                detail="Verify toolchain and project readiness before a long run.",
            )
        )
        actions.append(
            QuickAction(
                id="docs",
                label="Read the project guide",
                command="docs/guides/projects.md",
                detail="qwan.json, qwan.toml, and workspace conventions.",
            )
        )
        return actions

    def create(self) -> bool:
        """Validate, create directories/files, write qwan.json, land on ready."""
        self.apply_retrieval_knobs()
        errors = self.validate_template()
        detail_errors, field_errors = validate_wizard_draft(self.draft)
        self.field_errors = field_errors
        errors.extend(detail_errors)
        errors.extend(self.validate_preset())
        errors.extend(validate_wizard_retrieval(self.draft))
        if errors:
            self.errors = errors
            return False
        self._sync_identity_knobs()
        draft = self.draft.copy()
        try:
            outcome = self.adapter.create(draft, progress=self.progress)
        except Exception as exc:  # adapters catch; last-resort safety
            outcome = CreationOutcome(
                ok=False,
                directory=self.adapter.resolved_directory(draft),
                project_name=draft.name.strip(),
                adapter=self.adapter.source,
                errors=[f"project creation failed: {exc}"],
                dry_run=draft.dry_run,
            )
        self.outcome = outcome
        if not outcome.ok:
            self.errors = list(outcome.errors) or ["Project creation failed."]
            return False
        self.qwan_json_path = ""
        if not draft.dry_run:
            try:
                path = write_qwan_json(
                    outcome.directory or self.adapter.resolved_directory(draft),
                    draft.knobs,
                )
                self.qwan_json_path = str(path)
            except Exception as exc:
                outcome.ok = False
                outcome.errors.append(f"could not write qwan.json: {exc}")
                self.errors = list(outcome.errors)
                return False
            profile = self.build_profile(outcome)
            profile.qwan_json_path = self.qwan_json_path
            if self.store is not None:
                saved = self.store.complete(
                    profile,
                    creation=outcome,
                    qwan_json_path=self.qwan_json_path,
                )
                if not saved and self.store.save_error:
                    outcome.warnings.append(self.store.save_error)
            self.result = WizardResult(
                ok=True,
                profile=profile.to_dict(),
                outcome=outcome,
                qwan_json_path=self.qwan_json_path,
                next_steps=self.next_steps(outcome),
            )
        else:
            profile = self.build_profile(outcome)
            self.result = WizardResult(
                ok=True,
                profile=profile.to_dict(),
                outcome=outcome,
                qwan_json_path="",
                next_steps=self.next_steps(outcome),
                messages=["Dry run: no project files, directories, qwan.json, or state were written."],
            )
        self.step_index = WIZARD_STEPS.index("ready")
        self.max_step_index = max(self.max_step_index, self.step_index)
        self.visited.add("ready")
        self._preview = None
        self.clear_errors()
        return True

    def reset(self) -> None:
        self.draft = WizardDraft()
        self.step_index = 0
        self.max_step_index = 0
        self.visited = {"template"}
        self.errors = []
        self.field_errors = {}
        self.outcome = None
        self.result = None
        self.qwan_json_path = ""
        self._preview = None
        self.select_preset("local-assistant")

    def cancel(self) -> WizardResult:
        self.result = WizardResult(
            ok=False,
            cancelled=True,
            profile=self.build_profile(self.outcome).to_dict(),
            outcome=self.outcome,
            qwan_json_path=self.qwan_json_path,
            next_steps=self.next_steps(self.outcome) if self.outcome else [],
            messages=["Wizard cancelled. No new changes were written."],
        )
        return self.result

    # --------------------------------------------------------------- snapshots
    def snapshot(self) -> dict[str, Any]:
        info = template_info(self.draft.template)
        return {
            "step": self.step_id,
            "step_index": self.step_index,
            "step_title": self.step_title,
            "step_eyebrow": self.step_eyebrow,
            "step_description": self.step_description,
            "total_steps": self.total_steps,
            "progress": self.progress_items(),
            "visited": sorted(self.visited),
            "can_back": self.can_back,
            "can_next": self.can_next,
            "errors": list(self.errors),
            "field_errors": dict(self.field_errors),
            "draft": self.draft.to_dict(),
            "template": info,
            "template_directories": list(template_directories(self.draft.template)),
            "init_template": init_template_for_wizard(self.draft.template),
            "preset": self.preset.to_dict(),
            "diff_counts": self.diff_counts(),
            "changed_knobs": [entry.to_dict() for entry in self.changed_knobs()],
            "knobs": [entry.to_dict() for entry in self.diff(include_unchanged=True)],
            "preview": self.preview(),
            "outcome": self.outcome.to_dict() if self.outcome else None,
            "qwan_json_path": self.qwan_json_path,
            "next_steps": [action.to_dict() for action in self.result.next_steps]
            if self.result
            else [],
            "result": self.result.to_dict() if self.result else None,
            "templates": [spec.to_dict() for spec in list_templates()],
            "presets": [preset.to_dict() for preset in list_presets()],
            "adapter": {
                "available": self.adapter.available,
                "source": self.adapter.source,
            },
        }


#: Friendly aliases for embedders that prefer controller/wizard naming.
WizardController = WizardHandlers
ProjectWizardHandlers = WizardHandlers


__all__ = [
    "ProjectWizardHandlers",
    "WizardController",
    "WizardHandlers",
]
