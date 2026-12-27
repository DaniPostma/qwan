"""Headless first-run onboarding state machine.

``OnboardingFlow`` owns step navigation, validation, preset/knob mutation,
project-creation handoff, persistence, and the final result.  Both the
Textual screens and the plain/Rich CLI renderers drive this single class, so
validation and state transitions cannot drift between UIs.

Flow: splash -> project -> preset -> knobs -> ready

* The splash is the welcome + qwan.json explainer with a skip option.
* Project collects the handoff options for the project wizard.
* Preset selects a curated starting point and fills the knob draft.
* Knobs reviews changed values against schema defaults, with a skip option
  that keeps the preset untouched.
* Advancing from knobs creates the project through the defensive init
  adapter, writes ``qwan.json``, persists completion/profile state, and lands
  on the ready screen with next steps.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from .adapters import InitAdapter, ProgressCallback
from .catalog import (
    docs_links,
    get_knob_spec,
    get_knob_specs,
    get_preset,
    grouped_paths,
    knob_ordered_paths,
    list_presets,
    preset_ids,
    qwan_json_example,
    resolve_knob_path,
    resolve_preset_id,
    retrieval_intro,
    why_1000_knobs,
)
from .models import (
    CreationOutcome,
    FLOW_STEPS,
    KnobChange,
    KnobSpec,
    KnobValidationError,
    OnboardingProfile,
    OnboardingResult,
    OnboardingState,
    OnboardingValidationError,
    ProjectDraft,
    QuickAction,
    STEP_DESCRIPTIONS,
    STEP_EYEBROWS,
    STEP_TITLES,
    TEMPLATE_IDS,
    TEMPLATE_INFO,
    derive_model_name,
    diff_knobs,
    init_template_for,
    normalize_retrieval_mode,
    normalize_template,
    open_in_studio_command,
    slugify,
    template_directories,
    template_info,
    validate_backend,
    validate_retrieval_mode,
    validate_description,
    validate_directory,
    validate_knobs,
    validate_model_name,
    validate_project_name,
    validate_relative_path,
)
from .state import OnboardingPaths, OnboardingStore, write_qwan_json


class OnboardingFlow:
    """Deterministic, UI-agnostic controller for first-run onboarding."""

    def __init__(
        self,
        *,
        store: OnboardingStore | None = None,
        adapter: InitAdapter | None = None,
        cwd: str | Path | None = None,
        env: Mapping[str, str] | None = None,
        initial_draft: ProjectDraft | Mapping[str, Any] | None = None,
        preset_id: str | None = None,
        knob_overrides: Mapping[str, Any] | None = None,
        progress: ProgressCallback | None = None,
    ) -> None:
        self.cwd = Path(cwd or Path.cwd()).expanduser()
        self.env = os.environ if env is None else env
        self.store = store if store is not None else OnboardingStore(OnboardingPaths.discover(env=self.env))
        self.adapter = adapter if adapter is not None else InitAdapter(cwd=self.cwd)
        self.progress = progress

        self.step_index = 0
        self.visited: set[str] = {"splash"}
        self.max_step_index = 0
        self.errors: list[str] = []
        self.field_errors: dict[str, str] = {}
        self.outcome: CreationOutcome | None = None
        self.result: OnboardingResult | None = None
        self.qwan_json_path: str = ""
        self.completed_this_run = False
        self.skipped_onboarding = False
        self.cancelled = False
        self.started = False
        self.draft = ProjectDraft()

        self._seed_from_state(initial_draft, preset_id, knob_overrides)

    # ------------------------------------------------------------------ setup
    def _seed_from_state(
        self,
        initial_draft: ProjectDraft | Mapping[str, Any] | None,
        preset_id: str | None,
        knob_overrides: Mapping[str, Any] | None,
    ) -> None:
        profile = self.store.state.profile
        draft = ProjectDraft()
        explicit_template = False
        explicit_knobs = False
        # Rehydrate previous profile choices for effortless re-runs.
        if profile.preset_id:
            try:
                resolve_preset_id(profile.preset_id)
                draft.preset_id = resolve_preset_id(profile.preset_id)
            except ValueError:
                pass
        if profile.project_name:
            draft.name = profile.project_name
        if profile.project_directory:
            draft.directory = profile.project_directory
        if profile.template in TEMPLATE_IDS:
            draft.template = profile.template
        if profile.knobs:
            draft.knobs = dict(profile.knobs)
        if profile.skipped_review:
            draft.skipped_review = True
        draft.retrieval_enabled = bool(profile.retrieval_enabled)
        if profile.retrieval_mode:
            try:
                draft.retrieval_mode = normalize_retrieval_mode(profile.retrieval_mode)
            except OnboardingValidationError:
                draft.retrieval_mode = "hybrid"
        if profile.corpus_path:
            draft.corpus_path = profile.corpus_path
        draft.instant_train = bool(profile.instant_train)
        draft.open_in_studio = bool(profile.open_in_studio)

        if isinstance(initial_draft, ProjectDraft):
            merged = initial_draft.copy()
            if draft.knobs and not merged.knobs:
                merged.knobs = dict(draft.knobs)
            else:
                explicit_knobs = bool(merged.knobs)
            explicit_template = bool(merged.template)
            draft = merged
        elif isinstance(initial_draft, Mapping):
            for key in (
                "name", "directory", "template", "model_name", "description",
                "dataset", "checkpoint", "retrieval_mode", "retrieval_backend",
                "corpus_path",
            ):
                value = initial_draft.get(key)
                if isinstance(value, str) and value:
                    if key == "template":
                        try:
                            value = normalize_template(value)
                        except OnboardingValidationError as exc:
                            self.errors.extend(exc.errors)
                            continue
                        explicit_template = True
                    elif key == "retrieval_mode":
                        try:
                            value = normalize_retrieval_mode(value)
                        except OnboardingValidationError as exc:
                            self.errors.extend(exc.errors)
                            continue
                    setattr(draft, key, value)
            for key in (
                "include_train", "git", "force", "dry_run", "skipped_review",
                "retrieval_enabled", "instant_train", "open_in_studio",
            ):
                value = initial_draft.get(key)
                if isinstance(value, bool):
                    setattr(draft, key, value)
            if isinstance(initial_draft.get("preset_id"), str):
                draft.preset_id = initial_draft["preset_id"]
            knobs = initial_draft.get("knobs")
            if isinstance(knobs, Mapping):
                explicit_knobs = bool(knobs)
                draft.knobs.update(dict(knobs))

        if preset_id:
            try:
                resolved = resolve_preset_id(preset_id)
                draft.preset_id = resolved
                # An explicit preset is a new baseline unless the caller also
                # supplied a template or knob map for this run.
                if not explicit_template:
                    draft.template = get_preset(resolved).template
                if not explicit_knobs:
                    draft.knobs = dict(get_preset(resolved).knobs)
            except ValueError as exc:
                self.errors = [str(exc)]
        if draft.preset_id not in preset_ids():
            draft.preset_id = "local-assistant"
        if draft.template not in TEMPLATE_IDS:
            draft.template = get_preset(draft.preset_id).template
        # If there are no preset knobs yet, populate the baseline preset.
        if not draft.knobs:
            base = get_preset(draft.preset_id)
            draft.knobs = dict(base.knobs)
            if not draft.template or draft.template not in TEMPLATE_IDS:
                draft.template = base.template
        self.draft = draft
        self._sync_identity_knobs()
        if knob_overrides:
            for raw_path, value in knob_overrides.items():
                path = resolve_knob_path(raw_path)
                if path is None:
                    self.errors.append(f"Unknown knob '{raw_path}'.")
                    continue
                spec = get_knob_spec(path)
                if spec is None:
                    self.errors.append(f"Unknown knob '{raw_path}'.")
                    continue
                try:
                    self.draft.knobs[path] = spec.coerce(value)
                except KnobValidationError as exc:
                    self.errors.extend(f"{raw_path}: {error}" for error in exc.errors)
        # Project directory stays blank until the user provides one; the
        # derived ./<name> target is shown as a placeholder in the UI.

    def start(self) -> None:
        if self.started:
            return
        self.started = True
        self.store.mark_run()

    # -------------------------------------------------------------- properties
    @property
    def step_id(self) -> str:
        return FLOW_STEPS[self.step_index]

    @property
    def step_title(self) -> str:
        return STEP_TITLES[self.step_id]

    @property
    def step_eyebrow(self) -> str:
        return STEP_EYEBROWS[self.step_id]

    @property
    def step_description(self) -> str:
        return STEP_DESCRIPTIONS[self.step_id]

    @property
    def total_steps(self) -> int:
        return len(FLOW_STEPS)

    @property
    def preset(self):
        try:
            return get_preset(self.draft.preset_id)
        except ValueError:
            return get_preset("local-assistant")

    @property
    def knob_specs(self) -> dict[str, KnobSpec]:
        return get_knob_specs()

    @property
    def progress_fraction(self) -> float:
        return (self.step_index + 1) / max(len(FLOW_STEPS), 1)

    @property
    def can_back(self) -> bool:
        if self.step_index <= 0:
            return False
        if self.step_id == "ready" and self.completed_this_run:
            return False
        return True

    @property
    def can_next(self) -> bool:
        return self.step_id != "ready"

    @property
    def is_finished(self) -> bool:
        return self.step_id == "ready" and self.outcome is not None and self.outcome.ok

    def progress_items(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for index, step in enumerate(FLOW_STEPS):
            if index < self.step_index:
                status = "done"
            elif index == self.step_index:
                status = "current"
            else:
                status = "pending"
            if step in self.visited and status == "pending":
                status = "visited"
            items.append(
                {
                    "id": step,
                    "index": index,
                    "title": STEP_TITLES[step],
                    "eyebrow": STEP_EYEBROWS[step],
                    "status": status,
                }
            )
        return items

    def progress_text(self) -> str:
        return f"Step {self.step_index + 1} of {self.total_steps} · {self.step_title}"

    def clear_errors(self) -> None:
        self.errors = []
        self.field_errors = {}

    # ------------------------------------------------------------- validation
    def _sync_identity_knobs(self) -> None:
        name = self.draft.name.strip()
        if name:
            self.draft.knobs["project.identity.name"] = name
            self.draft.knobs["project.identity.slug"] = slugify(name)
        description = self.draft.description.strip()
        if description:
            self.draft.knobs["project.identity.description"] = description
        dataset = self.draft.dataset.strip()
        if dataset and "training.data.dataset_path" in self.draft.knobs:
            self.draft.knobs["training.data.dataset_path"] = dataset

    def validate_project(self) -> list[str]:
        errors: list[str] = []
        field_errors: dict[str, str] = {}
        name_errors = validate_project_name(self.draft.name)
        if name_errors:
            errors.extend(name_errors)
            field_errors["name"] = name_errors[0]
        dir_errors = validate_directory(self.draft.directory)
        if dir_errors:
            errors.extend(dir_errors)
            field_errors["directory"] = dir_errors[0]
        try:
            normalize_template(self.draft.template)
        except OnboardingValidationError as exc:
            errors.extend(exc.errors)
            field_errors["template"] = exc.errors[0]
        model_errors = validate_model_name(self.draft.model_name)
        if model_errors:
            errors.extend(model_errors)
            field_errors["model_name"] = model_errors[0]
        desc_errors = validate_description(self.draft.description)
        if desc_errors:
            errors.extend(desc_errors)
            field_errors["description"] = desc_errors[0]
        dataset_errors = validate_relative_path(self.draft.dataset, "Dataset path")
        if dataset_errors:
            errors.extend(dataset_errors)
            field_errors["dataset"] = dataset_errors[0]
        if self.draft.checkpoint.strip():
            checkpoint_errors = validate_relative_path(self.draft.checkpoint, "Checkpoint path")
            if checkpoint_errors:
                errors.extend(checkpoint_errors)
                field_errors["checkpoint"] = checkpoint_errors[0]
        self.field_errors = field_errors
        return errors

    def validate_preset(self) -> list[str]:
        try:
            resolve_preset_id(self.draft.preset_id)
        except ValueError as exc:
            return [str(exc)]
        if self.draft.template not in TEMPLATE_IDS:
            return [f"Unknown template '{self.draft.template}'."]
        return []

    def validate_knob_review(self) -> list[str]:
        errors: list[str] = []
        specs = self.knob_specs
        for path, issues in validate_knobs(self.draft.knobs, specs).items():
            label = specs[path].label if path in specs else path
            errors.extend(f"{label} ({path}): {issue}" for issue in issues)
        return errors

    def validate_retrieval(self) -> list[str]:
        errors: list[str] = []
        errors.extend(validate_retrieval_mode(self.draft.retrieval_mode))
        errors.extend(validate_backend(self.draft.retrieval_backend))
        corpus_errors = validate_relative_path(self.draft.corpus_path or "corpus", "Corpus path")
        errors.extend(corpus_errors)
        return errors

    def validate_current(self) -> list[str]:
        step = self.step_id
        if step == "splash":
            errors: list[str] = []
        elif step == "project":
            errors = self.validate_project()
        elif step == "preset":
            errors = self.validate_preset()
        elif step == "knobs":
            errors = self.validate_knob_review()
        elif step == "retrieval":
            errors = self.validate_retrieval()
            errors.extend(self.validate_knob_review())
        elif step == "ready":
            errors = []
            if self.outcome is None:
                errors = ["Project has not been created yet."]
            elif not self.outcome.ok:
                errors = list(self.outcome.errors) or ["Project creation failed."]
        else:
            errors = [f"Unknown onboarding step '{step}'."]
        self.errors = errors
        return errors

    # -------------------------------------------------------------- navigation
    def next_step(self) -> bool:
        if not self.started:
            self.start()
        if self.step_id == "ready":
            return self.validate_current() == []
        errors = self.validate_current()
        if errors:
            return False
        if self.step_id == "preset":
            # Ensure knobs mirror the chosen preset while preserving identity.
            if not self.draft.knobs:
                self.select_preset(self.draft.preset_id)
        if self.step_id == "retrieval":
            self.apply_retrieval_knobs()
            errors = self.validate_knob_review()
            if errors:
                self.errors = errors
                return False
            if not self.create_project():
                return False
        return self._advance()

    def _advance(self) -> bool:
        if self.step_index >= len(FLOW_STEPS) - 1:
            return True
        self.step_index += 1
        self.max_step_index = max(self.max_step_index, self.step_index)
        self.visited.add(self.step_id)
        self.clear_errors()
        return True

    def back_step(self) -> bool:
        if not self.can_back:
            return False
        self.step_index -= 1
        self.visited.add(self.step_id)
        self.clear_errors()
        return True

    def jump_to(self, step: str) -> bool:
        """Jump to a visited step (or the current one)."""
        if step not in FLOW_STEPS:
            return False
        target = FLOW_STEPS.index(step)
        if target == self.step_index:
            return True
        if target > self.max_step_index and target != self.step_index + 1:
            return False
        if target > self.step_index:
            current = self.step_id
            errors = self.validate_current()
            if errors:
                return False
            if current == "retrieval" or (current == "knobs" and target > FLOW_STEPS.index("retrieval")):
                if current == "knobs":
                    self.apply_retrieval_knobs()
                if not self.create_project():
                    return False
        self.step_index = target
        self.max_step_index = max(self.max_step_index, target)
        self.visited.add(self.step_id)
        self.clear_errors()
        return True

    # ------------------------------------------------------------- draft edits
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
        template_changed = False
        for key, value in changes.items():
            if key not in allowed:
                continue
            if key == "template" and isinstance(value, str):
                try:
                    normalized = normalize_template(value)
                    template_changed = normalized != self.draft.template
                    value = normalized
                except OnboardingValidationError:
                    pass
            if key == "retrieval_mode" and isinstance(value, str):
                try:
                    value = normalize_retrieval_mode(value)
                except OnboardingValidationError:
                    pass
            if isinstance(value, str) and key not in ("description",):
                value = value.strip() if key != "directory" else value
            setattr(self.draft, key, value)
        if template_changed:
            info = TEMPLATE_INFO.get(self.draft.template, {})
            self.draft.include_train = bool(info.get("supports_train", True))
            default_mode = str(info.get("retrieval_default", "off"))
            self.draft.retrieval_enabled = default_mode != "off"
            if default_mode != "off":
                self.draft.retrieval_mode = default_mode
            if self.draft.template == "custom":
                self.draft.instant_train = False
        self._sync_identity_knobs()
        self.clear_errors()

    def select_preset(self, preset_id: str, *, keep_project: bool = True) -> bool:
        try:
            canonical = resolve_preset_id(preset_id)
        except ValueError as exc:
            self.errors = [str(exc)]
            return False
        preset = get_preset(canonical)
        self.draft.preset_id = canonical
        self.draft.template = preset.template
        if keep_project:
            keep_name = self.draft.name
            keep_dir = self.draft.directory
            keep_model = self.draft.model_name
            keep_desc = self.draft.description
            keep_dataset = self.draft.dataset if self.draft.dataset not in ("", "data/train.bin") else ""
            keep_git = self.draft.git
            keep_force = self.draft.force
            keep_dry = self.draft.dry_run
        self.draft.knobs = dict(preset.knobs)
        self.draft.skipped_review = False
        if keep_project:
            self.draft.name = keep_name
            self.draft.directory = keep_dir
            self.draft.model_name = keep_model
            self.draft.description = keep_desc
            self.draft.git = keep_git
            self.draft.force = keep_force
            self.draft.dry_run = keep_dry
            dataset_path = preset.knobs.get("training.data.dataset_path")
            if keep_dataset:
                self.draft.dataset = keep_dataset
            elif isinstance(dataset_path, str) and dataset_path:
                self.draft.dataset = dataset_path
        info = TEMPLATE_INFO.get(preset.template, {})
        self.draft.include_train = bool(info.get("supports_train", True))
        default_mode = str(info.get("retrieval_default", "off"))
        enabled = preset.knobs.get("retrieval_index.backend.enabled")
        self.draft.retrieval_enabled = bool(enabled) if isinstance(enabled, bool) else default_mode != "off"
        index_type = preset.knobs.get("retrieval_index.backend.index_type")
        if isinstance(index_type, str) and index_type:
            self.draft.retrieval_mode = index_type
        elif default_mode != "off":
            self.draft.retrieval_mode = default_mode
        else:
            self.draft.retrieval_mode = "off"
        backend = preset.knobs.get("retrieval_index.backend.backend")
        if isinstance(backend, str) and backend:
            self.draft.retrieval_backend = backend
        paths = preset.knobs.get("corpus.sources.paths")
        if isinstance(paths, list) and paths and isinstance(paths[0], str):
            self.draft.corpus_path = paths[0]
        elif default_mode != "off":
            self.draft.corpus_path = "corpus"
        self.draft.instant_train = canonical != "blank"
        self._sync_identity_knobs()
        self.clear_errors()
        return True

    def set_retrieval(self, **changes: Any) -> None:
        self.update_draft(**{
            key: value
            for key, value in changes.items()
            if key in (
                "retrieval_enabled",
                "retrieval_mode",
                "retrieval_backend",
                "corpus_path",
                "instant_train",
            )
        })

    def apply_retrieval_knobs(self) -> None:
        """Project the retrieval intro choices onto schema-valid knobs."""
        mode = self.draft.effective_retrieval_mode()
        enabled = mode != "off"
        self.draft.knobs["retrieval_index.backend.enabled"] = enabled
        if enabled:
            self.draft.knobs["retrieval_index.backend.index_type"] = mode
            self.draft.knobs["retrieval_index.backend.backend"] = (
                self.draft.retrieval_backend or "builtin"
            )
            self.draft.knobs["corpus.sources.enabled"] = True
            corpus = self.draft.corpus_path or "corpus"
            self.draft.knobs["corpus.sources.paths"] = [corpus]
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
            current_steps = self.draft.knobs.get("training.loop.max_steps", 10000)
            if isinstance(current_steps, int) and current_steps <= 64:
                self.draft.knobs["training.loop.max_steps"] = 10000
        self._sync_identity_knobs()

    def set_knob(self, raw_path: str, value: Any) -> Any:
        path = resolve_knob_path(raw_path)
        if path is None:
            raise KnobValidationError(raw_path, ["unknown knob"])
        spec = get_knob_spec(path)
        if spec is None:
            raise KnobValidationError(raw_path, ["unknown knob"])
        coerced = spec.coerce(value)
        self.draft.knobs[path] = coerced
        self.draft.skipped_review = False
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
            value = self.preset.knobs.get(path, spec.default)
            value = spec.coerce(value)
        else:
            value = spec.default
        self.draft.knobs[path] = value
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
        self.clear_errors()
        return value

    def skip_knob_review(self) -> bool:
        """Keep the preset values untouched and continue to the retrieval step."""
        errors = self.validate_preset()
        if errors:
            self.errors = errors
            return False
        preset = self.preset
        self.draft.knobs = dict(preset.knobs)
        self.draft.skipped_review = True
        self._sync_identity_knobs()
        target = FLOW_STEPS.index("retrieval")
        if self.step_index < target:
            if self.step_id != "knobs":
                # Move forward through the normal order until knob review.
                while self.step_id != "knobs" and self.step_index < FLOW_STEPS.index("knobs"):
                    if not self.next_step():
                        return False
            self.step_index = target
            self.max_step_index = max(self.max_step_index, target)
            self.visited.add(self.step_id)
            self.clear_errors()
        return True

    def skip_retrieval(self, *, defaults: Mapping[str, Any] | None = None) -> bool:
        """Apply default retrieval/instant-train choices, create, and land on ready."""
        if defaults:
            self.set_retrieval(**dict(defaults))
        self.apply_retrieval_knobs()
        errors = self.validate_preset()
        errors.extend(self.validate_retrieval())
        errors.extend(self.validate_knob_review())
        if errors:
            self.errors = errors
            return False
        if self.outcome is None:
            if not self.create_project():
                return False
        target = FLOW_STEPS.index("ready")
        if self.step_index < target:
            self.step_index = target
            self.max_step_index = max(self.max_step_index, target)
            self.visited.add(self.step_id)
            self.clear_errors()
        return True

    # ------------------------------------------------------------------- diff
    def knob_paths(self) -> list[str]:
        return knob_ordered_paths()

    def knob_changes(self, *, include_unchanged: bool = True) -> list[KnobChange]:
        specs = self.knob_specs
        paths = self.knob_paths()
        changes = diff_knobs(self.draft.knobs, specs, paths)
        if include_unchanged:
            return changes
        return [change for change in changes if change.changed]

    def changed_knobs(self) -> list[KnobChange]:
        return self.knob_changes(include_unchanged=False)

    def changed_count(self) -> int:
        return len(self.changed_knobs())

    def knob_groups(self, *, include_unchanged: bool = True) -> list[tuple[str, list[KnobChange]]]:
        changes = self.knob_changes(include_unchanged=include_unchanged)
        by_path = {change.path: change for change in changes}
        result: list[tuple[str, list[KnobChange]]] = []
        for group, paths in grouped_paths(list(by_path.keys())):
            rows = [by_path[path] for path in paths if path in by_path]
            if rows:
                result.append((group, rows))
        return result

    # --------------------------------------------------------------- creation
    def build_profile(self, outcome: CreationOutcome | None = None) -> OnboardingProfile:
        preset = self.preset
        project_name = self.draft.name.strip() or (outcome.project_name if outcome else "qwan-project")
        directory = ""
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
            preset_id=preset.id,
            preset_name=preset.name,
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

    def create_project(self) -> bool:
        """Create the project, write qwan.json, persist state, prepare ready."""
        self.apply_retrieval_knobs()
        errors = self.validate_project()
        errors.extend(self.validate_preset())
        errors.extend(self.validate_retrieval())
        errors.extend(self.validate_knob_review())
        if errors:
            self.errors = errors
            return False
        self._sync_identity_knobs()
        draft = self.draft.copy()
        try:
            outcome = self.adapter.create(draft, progress=self.progress or self._progress_bridge)
        except Exception as exc:  # adapters should catch, this is last-resort safety
            outcome = CreationOutcome(
                ok=False,
                directory=draft.effective_directory(str(self.cwd)),
                project_name=draft.name.strip(),
                adapter=self.adapter.source,
                errors=[f"project creation failed: {exc}"],
                dry_run=draft.dry_run,
            )
        self.outcome = outcome
        if not outcome.ok:
            self.errors = list(outcome.errors) or ["Project creation failed."]
            return False
        self.errors = []
        self.qwan_json_path = ""
        if not draft.dry_run:
            try:
                path = write_qwan_json(outcome.directory or draft.effective_directory(str(self.cwd)), draft.knobs)
                self.qwan_json_path = str(path)
            except Exception as exc:
                outcome.ok = False
                outcome.errors.append(f"could not write qwan.json: {exc}")
                self.errors = list(outcome.errors)
                return False
            profile = self.build_profile(outcome)
            profile.qwan_json_path = self.qwan_json_path
            saved = self.store.complete(profile, creation=outcome, qwan_json_path=self.qwan_json_path)
            if not saved and self.store.save_error:
                outcome.warnings.append(self.store.save_error)
            self.result = OnboardingResult(
                dry_run=False,
                profile=profile,
                creation=outcome,
                qwan_json_path=self.qwan_json_path,
                next_steps=self.build_next_steps(outcome),
            )
        else:
            profile = self.build_profile(outcome)
            self.result = OnboardingResult(
                dry_run=True,
                profile=profile,
                creation=outcome,
                qwan_json_path="",
                next_steps=self.build_next_steps(outcome),
                messages=["Dry run: no project files, qwan.json, or onboarding state were written."],
            )
        self.completed_this_run = not draft.dry_run
        return True

    def _progress_bridge(self, message: str, fraction: float) -> None:
        if self.progress is not None:
            self.progress(message, fraction)

    def build_next_steps(self, outcome: CreationOutcome | None = None) -> list[QuickAction]:
        outcome = outcome or self.outcome
        project = self.draft.name.strip() or (outcome.project_name if outcome else "qwan-project")
        directory = outcome.directory if outcome and outcome.directory else self.effective_directory()
        compiled = outcome.compiled_path if outcome and outcome.compiled_path else f"compiled/{project}.qbin"
        spec = outcome.spec_path if outcome else "model.qms"
        actions: list[QuickAction] = []
        if self.draft.dry_run:
            actions.append(
                QuickAction(
                    id="create",
                    label="Create for real",
                    command=f"qwan onboarding --name {project} --preset {self.draft.preset_id} --yes",
                    detail="Drop --dry-run, or finish onboarding in the studio.",
                    primary=True,
                )
            )
            return actions
        actions.append(
            QuickAction(
                id="studio",
                label="Open in Studio",
                command=open_in_studio_command(directory),
                detail="Open the project workspace to chat, inspect the RBNN index, train, and tune settings.",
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
        if self.draft.include_train and self.draft.template in ("chat", "rag", "train", "agent"):
            train_detail = (
                "Instant-train warm start is enabled: a short local pass makes the project runnable."
                if self.draft.instant_train
                else "Use the dataset hints written into the project."
            )
            actions.append(
                QuickAction(
                    id="train",
                    label="Start training",
                    command=f"qwan train {spec} --dataset {self.draft.dataset}",
                    detail=train_detail,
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

    # ---------------------------------------------------------------- results
    def skip_onboarding(self, *, reason: str = "") -> OnboardingResult:
        self.store.skip(reason=reason or "skipped from onboarding", workspace=str(self.cwd))
        self.skipped_onboarding = True
        self.result = OnboardingResult(
            skipped=True,
            profile=self.store.state.profile,
            messages=["Onboarding skipped. Run onboarding again any time with --rerun."],
        )
        return self.result

    def cancel(self) -> OnboardingResult:
        self.cancelled = True
        self.result = OnboardingResult(
            cancelled=True,
            profile=self.build_profile(self.outcome),
            creation=self.outcome,
            qwan_json_path=self.qwan_json_path,
            next_steps=self.build_next_steps(self.outcome) if self.outcome else [],
            messages=["Onboarding cancelled. No changes were saved by this step."],
        )
        return self.result

    def rerun_onboarding(self) -> None:
        """Re-open onboarding for a fresh run while keeping saved defaults.

        The completion marker is removed so the splash/studio prompt again,
        but the saved profile remains loaded into the editable draft.
        """
        self.store.reopen()
        self.step_index = 0
        self.visited = {"splash"}
        self.max_step_index = 0
        self.clear_errors()
        self.outcome = None
        self.result = None
        self.qwan_json_path = ""
        self.completed_this_run = False
        self.skipped_onboarding = False
        self.cancelled = False
        self.started = False

    def reset_onboarding(self) -> OnboardingState:
        state = self.store.reset()
        self.step_index = 0
        self.visited = {"splash"}
        self.max_step_index = 0
        self.clear_errors()
        self.outcome = None
        self.result = None
        self.qwan_json_path = ""
        self.completed_this_run = False
        self.skipped_onboarding = False
        self.cancelled = False
        self.started = False
        self.draft = ProjectDraft()
        self.select_preset("local-assistant")
        return state

    # -------------------------------------------------------------- snapshots
    def snapshot(self) -> dict[str, Any]:
        return {
            "step": self.step_id,
            "step_index": self.step_index,
            "step_title": self.step_title,
            "progress_text": self.progress_text(),
            "progress": self.progress_items(),
            "visited": sorted(self.visited),
            "can_back": self.can_back,
            "can_next": self.can_next,
            "errors": list(self.errors),
            "field_errors": dict(self.field_errors),
            "draft": self.draft.to_dict(),
            "template": template_info(self.draft.template),
            "template_directories": list(template_directories(self.draft.template)),
            "init_template": init_template_for(self.draft.template),
            "retrieval": {
                "enabled": bool(self.draft.retrieval_enabled),
                "mode": self.draft.effective_retrieval_mode(),
                "backend": self.draft.retrieval_backend,
                "corpus_path": self.draft.corpus_path,
                "instant_train": bool(self.draft.instant_train),
                "intro": [section.to_dict() for section in retrieval_intro()],
            },
            "preset": self.preset.to_dict(),
            "changed_knobs": [item.to_dict() for item in self.changed_knobs()],
            "knobs": [item.to_dict() for item in self.knob_changes(include_unchanged=True)],
            "outcome": self.outcome.to_dict() if self.outcome else None,
            "qwan_json_path": self.qwan_json_path,
            "next_steps": [item.to_dict() for item in (self.result.next_steps if self.result else [])],
            "result": self.result.to_dict() if self.result else None,
            "store": self.store.status(),
            "adapter": {
                "available": self.adapter.available,
                "source": self.adapter.source,
            },
        }

    def help_sections(self):
        return why_1000_knobs()

    def retrieval_sections(self):
        return retrieval_intro()

    def docs(self):
        return docs_links()

    def qwan_json_example(self) -> str:
        return qwan_json_example(self.draft.preset_id if self.draft.preset_id in preset_ids() else "local-assistant")

    def catalog_presets(self):
        return list_presets()

    def is_dismissed(self) -> bool:
        return self.store.is_dismissed

    def effective_directory(self) -> str:
        return self.adapter.resolved_directory(self.draft)


__all__ = ["OnboardingFlow"]
