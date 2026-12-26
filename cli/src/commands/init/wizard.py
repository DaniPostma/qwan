"""Full-screen Textual wizard for ``qwan init`` / ``qwan new``.

The wizard collects the same options as the plain CLI, validates each step,
shows the planned files, writes the project through the shared scaffold
engine, and finishes on a progress + summary/error screen.
"""

from __future__ import annotations

import asyncio
from typing import List, Optional

from textual.app import App, ComposeResult
from textual.containers import Container, Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, Checkbox, Footer, Header, Input, Label, ProgressBar, Select, Static
from rich.text import Text

from .models import (
    DEFAULT_CHECKPOINT_DIR,
    DEFAULT_DATASET,
    TEMPLATE_IDS,
    TEMPLATES,
    InitOptions,
    InitResult,
    ModelSettings,
    ValidationError,
)
from .scaffold import plan_project, write_plan
from .validation import resolve_project


STEPS = ("Project", "Template", "Model", "Options", "Review")
_TEMPLATE_CHOICES = [
    ("Language model — embedding + residual blocks + LM head", "language-model"),
    ("Classifier — dense MLP + cross-entropy loss", "classifier"),
    ("Embedding — token embedding + RMSNorm encoder", "embedding"),
    ("Blank — minimal numeric linear graph", "blank"),
]


def _default_name(options: InitOptions) -> str:
    if options.name:
        return options.name
    return ""


class InitWizardApp(App[None]):
    """Interactive project creation wizard."""

    TITLE = "QWAN project wizard"
    CSS = """
    Screen {
        layout: vertical;
    }
    #stepper {
        padding: 1 2 0 2;
        color: $text-muted;
    }
    #step-progress {
        margin: 0 2;
    }
    #body {
        height: 1fr;
        padding: 1 2;
    }
    .step {
        height: auto;
    }
    .field {
        height: auto;
        margin-bottom: 1;
    }
    .field Label {
        color: $text-muted;
        margin-bottom: 0;
    }
    .row {
        height: auto;
    }
    .row .field {
        width: 1fr;
        margin-right: 2;
    }
    #error-box {
        height: auto;
        margin: 1 2 0 2;
        padding: 1 2;
        border: round $error;
        display: none;
    }
    .hint {
        color: $text-muted;
        margin-bottom: 1;
    }
    #review-summary, #result-summary {
        height: auto;
        padding: 1 2;
        border: round $primary;
    }
    #write-progress {
        margin: 1 0;
        display: none;
    }
    #status-line {
        height: auto;
        color: $text-muted;
    }
    #result-errors {
        height: auto;
        margin-top: 1;
        padding: 1 2;
        border: round $error;
        display: none;
    }
    #nav {
        height: auto;
        padding: 1 2;
        align-horizontal: right;
    }
    #nav Button {
        margin-left: 1;
    }
    """

    def __init__(self, initial: InitOptions) -> None:
        super().__init__()
        self.initial = initial
        self.step_index = 0
        self.template = initial.template if initial.template in TEMPLATE_IDS else "language-model"
        self.result: Optional[InitResult] = None
        self._finished = False
        self._busy = False

    # ------------------------------------------------------------------ compose
    def _field(self, label: str, widget) -> Vertical:
        return Vertical(Label(label), widget, classes="field")

    def _input(self, id_: str, value: object, placeholder: str = "") -> Input:
        return Input(value="" if value is None else str(value), placeholder=placeholder, id=id_)

    def compose(self) -> ComposeResult:
        opts = self.initial
        s = opts.settings
        yield Header()
        yield Static(id="stepper")
        yield ProgressBar(total=len(STEPS), show_eta=False, show_percentage=False, id="step-progress")

        with VerticalScroll(id="body"):
            # Step 0: project name and directory
            with Container(id="step-0", classes="step"):
                yield Static(
                    "Name the project and choose where it should live. "
                    "Leave the directory blank to create ./<name> (or use the current "
                    "directory when the name is blank in 'qwan init').",
                    classes="hint",
                )
                yield self._field("Project name", self._input("project-name", _default_name(opts), "my-model"))
                yield self._field("Target directory (optional)", self._input("directory", opts.directory or "", "path/to/project"))

            # Step 1: template
            with Container(id="step-1", classes="step"):
                yield Static(
                    "Pick a starting model spec. You can edit model.qms after creation.",
                    classes="hint",
                )
                yield self._field(
                    "Template",
                    Select(_TEMPLATE_CHOICES, value=self.template, allow_blank=False, id="template-select"),
                )
                yield Static(id="template-description")

            # Step 2: model shape
            with Container(id="step-2", classes="step"):
                yield Static(
                    "Configure model dimensions. Values not used by the selected "
                    "template are ignored.",
                    classes="hint",
                )
                yield self._field("Model identifier (optional)", self._input("model-name", opts.model_name or "", "derived from project name"))
                yield self._field("Description (optional)", self._input("description", opts.description or "", "short project description"))
                with Container(id="group-vocab", classes="row"):
                    yield self._field("Tokenizer vocabulary size", self._input("vocab-size", s.vocab_size))
                with Container(id="group-seq", classes="row"):
                    yield self._field("Sequence length", self._input("seq-len", s.seq_len))
                with Container(id="group-lm", classes="row"):
                    with Horizontal(classes="row"):
                        yield self._field("Hidden width (dim)", self._input("dim", s.dim))
                        yield self._field("Residual layers", self._input("layers", s.layers))
                with Container(id="group-clf", classes="row"):
                    with Horizontal(classes="row"):
                        yield self._field("Hidden width", self._input("hidden-dim", s.hidden_dim))
                        yield self._field("Number of classes", self._input("num-classes", s.num_classes))
                with Container(id="group-embed", classes="row"):
                    yield self._field("Embedding width", self._input("embedding-dim", s.embedding_dim))
                with Container(id="group-feature", classes="row"):
                    yield self._field("Input feature width", self._input("feature-dim", s.feature_dim))
                with Container(id="group-train", classes="row"):
                    with Horizontal(classes="row"):
                        yield self._field("Epochs", self._input("epochs", s.epochs))
                        yield self._field("Batch size", self._input("batch-size", s.batch_size))
                    with Horizontal(classes="row"):
                        yield self._field("Learning rate", self._input("lr", s.learning_rate))
                        yield self._field("Seed", self._input("seed", s.seed))

            # Step 3: dataset and behavior options
            with Container(id="step-3", classes="step"):
                yield Static(
                    "Dataset paths are relative hints written to model.qms/qwan.toml. "
                    "Git init runs after files are written; --force overwrites generated "
                    "files in a non-empty directory.",
                    classes="hint",
                )
                yield self._field("Dataset path", self._input("dataset", opts.dataset, DEFAULT_DATASET))
                yield self._field(
                    "Checkpoint path (optional)",
                    self._input(
                        "checkpoint",
                        opts.checkpoint or "",
                        f"{DEFAULT_CHECKPOINT_DIR}/<name>.ckpt",
                    ),
                )
                yield Checkbox("Include training plan (train block)", value=opts.include_train, id="include-train")
                yield Checkbox("Initialize git repository (git init)", value=opts.git, id="git-init")
                yield Checkbox("Overwrite generated files in a non-empty directory (--force)", value=opts.force, id="force")
                yield Checkbox("Dry run — validate and show plan without writing", value=opts.dry_run, id="dry-run")

            # Step 4: review / progress / result
            with Container(id="step-4", classes="step"):
                yield Static(id="review-summary")
                yield ProgressBar(total=100, show_eta=False, show_percentage=True, id="write-progress")
                yield Static(id="status-line")
                yield Static(id="result-errors")

        yield Static(id="error-box")
        with Horizontal(id="nav"):
            yield Button("Cancel", id="cancel-btn", variant="error")
            yield Button("Back", id="back-btn")
            yield Button("Next", id="next-btn", variant="primary")
            yield Button("Create project", id="create-btn", variant="success")
            yield Button("Finish", id="finish-btn", variant="primary")
        yield Footer()

    # --------------------------------------------------------------- lifecycle
    def on_mount(self) -> None:
        self._update_template_visibility()
        self._sync_step()

    def on_select_changed(self, event: Select.Changed) -> None:
        try:
            value = str(event.value)
        except Exception:
            return
        if value in TEMPLATES:
            self.template = value
            self._update_template_visibility()

    # ---------------------------------------------------------------- helpers
    def _show_errors(self, errors: List[str]) -> None:
        box = self.query_one("#error-box", Static)
        if not errors:
            box.display = False
            box.update(Text(""))
            return
        text = Text()
        for index, error in enumerate(errors):
            if index:
                text.append("\n")
            text.append("• ", style="bold red")
            text.append(error)
        box.update(text)
        box.display = True

    def _current_step(self) -> int:
        return self.step_index

    def _update_template_visibility(self) -> None:
        info = TEMPLATES.get(self.template, TEMPLATES["language-model"])
        visible = {
            "group-vocab": self.template in ("language-model", "classifier", "embedding"),
            "group-seq": self.template in ("language-model", "embedding"),
            "group-lm": self.template == "language-model",
            "group-clf": self.template == "classifier",
            "group-embed": self.template == "embedding",
            "group-feature": self.template in ("classifier", "blank"),
            "group-train": info.supports_train,
        }
        for widget_id, show in visible.items():
            try:
                self.query_one(f"#{widget_id}").display = show
            except Exception:
                pass
        try:
            self.query_one("#include-train", Checkbox).display = info.supports_train
        except Exception:
            pass
        try:
            desc = self.query_one("#template-description", Static)
        except Exception:
            desc = None
        if desc is not None:
            text = Text()
            text.append(info.title, style="bold")
            text.append("\n")
            text.append(info.description)
            text.append("\n\nDataset hints:\n")
            for hint in info.dataset_hints:
                text.append("  • ")
                text.append(hint)
                text.append("\n")
            desc.update(text)

    def _sync_step(self) -> None:
        for index in range(len(STEPS)):
            self.query_one(f"#step-{index}", Container).display = index == self.step_index
        stepper = self.query_one("#stepper", Static)
        text = Text()
        for index, title in enumerate(STEPS):
            if index:
                text.append("  ›  ", style="dim")
            style = "bold cyan" if index == self.step_index else ("green" if index < self.step_index else "dim")
            text.append(f"{index + 1} {title}", style=style)
        stepper.update(text)
        self.query_one("#step-progress", ProgressBar).update(progress=self.step_index + 1)

        back_btn = self.query_one("#back-btn", Button)
        next_btn = self.query_one("#next-btn", Button)
        create_btn = self.query_one("#create-btn", Button)
        finish_btn = self.query_one("#finish-btn", Button)
        if self._finished:
            back_btn.display = False
            next_btn.display = False
            create_btn.display = False
            finish_btn.display = True
        else:
            back_btn.display = self.step_index > 0
            next_btn.display = self.step_index < len(STEPS) - 1
            create_btn.display = self.step_index == len(STEPS) - 1
            finish_btn.display = False
        self.query_one("#write-progress", ProgressBar).display = (
            self._finished or self.step_index == len(STEPS) - 1
        )

    def _input_int(self, widget_id: str, label: str, default: int, errors: List[str]) -> int:
        raw = self.query_one(f"#{widget_id}", Input).value.strip()
        if raw == "":
            return default
        try:
            return int(raw)
        except ValueError:
            errors.append(f"{label} must be an integer (got '{raw}')")
            return default

    def _input_float(self, widget_id: str, label: str, default: float, errors: List[str]) -> float:
        raw = self.query_one(f"#{widget_id}", Input).value.strip()
        if raw == "":
            return default
        try:
            return float(raw)
        except ValueError:
            errors.append(f"{label} must be a number (got '{raw}')")
            return default

    def _collect_options(self, force_override: Optional[bool] = None) -> InitOptions:
        errors: List[str] = []
        defaults = ModelSettings()
        name = self.query_one("#project-name", Input).value.strip() or None
        directory = self.query_one("#directory", Input).value.strip() or None
        model_name = self.query_one("#model-name", Input).value.strip() or None
        description = self.query_one("#description", Input).value.strip() or None
        dataset = self.query_one("#dataset", Input).value.strip() or DEFAULT_DATASET
        checkpoint = self.query_one("#checkpoint", Input).value.strip() or None

        settings = ModelSettings(
            vocab_size=self._input_int("vocab-size", "Vocabulary size", defaults.vocab_size, errors),
            dim=self._input_int("dim", "Hidden width", defaults.dim, errors),
            layers=self._input_int("layers", "Residual layers", defaults.layers, errors),
            seq_len=self._input_int("seq-len", "Sequence length", defaults.seq_len, errors),
            num_classes=self._input_int("num-classes", "Number of classes", defaults.num_classes, errors),
            embedding_dim=self._input_int("embedding-dim", "Embedding width", defaults.embedding_dim, errors),
            feature_dim=self._input_int("feature-dim", "Input feature width", defaults.feature_dim, errors),
            hidden_dim=self._input_int("hidden-dim", "Hidden width", defaults.hidden_dim, errors),
            epochs=self._input_int("epochs", "Epochs", defaults.epochs, errors),
            batch_size=self._input_int("batch-size", "Batch size", defaults.batch_size, errors),
            learning_rate=self._input_float("lr", "Learning rate", defaults.learning_rate, errors),
            seed=self._input_int("seed", "Seed", defaults.seed, errors),
        )
        if errors:
            raise ValidationError(errors)

        git = self.query_one("#git-init", Checkbox).value
        force = self.query_one("#force", Checkbox).value
        if force_override is not None:
            force = force_override
        dry_run = self.query_one("#dry-run", Checkbox).value
        include_train = self.query_one("#include-train", Checkbox).value

        return InitOptions(
            name=name,
            directory=directory,
            command=self.initial.command,
            template=self.template,
            model_name=model_name,
            description=description,
            dataset=dataset,
            checkpoint=checkpoint,
            include_train=include_train,
            git=git,
            force=force,
            dry_run=dry_run,
            non_interactive=False,
            wizard=True,
            settings=settings,
        )

    def _review_text(self, plan: InitResult) -> Text:
        project = plan.project
        text = Text()
        text.append(f"{project.name}\n", style="bold cyan")
        text.append(f"Model: {project.model_name}  ({project.spec_path})\n")
        text.append(f"Template: {project.template} — {project.template_info.title}\n")
        text.append(f"Directory: {project.directory.as_posix()}\n")
        text.append(f"Description: {project.description}\n")
        if project.template_info.supports_train:
            if project.include_train:
                text.append(
                    f"Training: epochs={project.settings.epochs} "
                    f"batch_size={project.settings.batch_size} "
                    f"lr={project.settings.learning_rate} seed={project.settings.seed}\n"
                )
                text.append(f"Dataset: {project.dataset}\n")
                text.append(f"Checkpoint: {project.checkpoint}\n")
            else:
                text.append("Training: train block omitted\n")
        text.append(f"Git init: {'yes' if project.git else 'no'}\n")
        text.append(f"Overwrite existing files: {'yes' if project.force else 'no'}\n")
        text.append(f"Dry run: {'yes' if project.dry_run else 'no'}\n\n")
        text.append("Files:\n", style="bold")
        for planned in plan.files:
            style = "yellow" if planned.action == "overwrite" else "green"
            text.append("  • ")
            text.append(f"{planned.action:9s}", style=style)
            text.append(f" {planned.path} ({len(planned.content.encode('utf-8'))} bytes)\n")
        if project.template_info.supports_train and project.include_train:
            hints = "\n".join(f"    - {h}" for h in project.template_info.dataset_hints)
            text.append("\nDataset hints:\n")
            text.append(hints + "\n")
        return text

    def _result_text(self, result: InitResult) -> Text:
        project = result.project
        text = Text()
        if result.dry_run:
            text.append("Dry run complete — no files written.\n", style="bold yellow")
        elif result.ok:
            text.append("Project created successfully.\n", style="bold green")
        else:
            text.append("Project finished with errors.\n", style="bold red")
        text.append(f"Directory: {project.directory.as_posix()}\n")
        if result.created_dirs:
            text.append(f"Created directories: {', '.join(result.created_dirs)}\n")
        text.append("Files:\n")
        for planned in result.files:
            text.append(f"  • {planned.action:9s} {planned.path}\n")
        if project.git:
            text.append(f"Git: {result.git_status} — {result.git_message}\n")
        for warning in result.warnings:
            text.append(f"Warning: {warning}\n", style="yellow")
        if result.ok and not result.dry_run:
            text.append("\nNext steps:\n", style="bold")
            text.append(f"  cd {project.display_directory}\n")
            text.append(f"  qwan compile {project.spec_path} --out {project.compiled_path}\n")
            if project.include_train:
                text.append(f"  qwan train {project.spec_path} --dataset {project.dataset}\n")
        return text

    def _enter_review(self, plan: InitResult) -> None:
        self.query_one("#review-summary", Static).update(self._review_text(plan))
        self.query_one("#status-line", Static).update(Text(""))
        self.query_one("#result-errors", Static).display = False
        self.query_one("#write-progress", ProgressBar).update(progress=0)
        self._show_errors([])

    def _validate_and_plan(self) -> InitResult:
        options = self._collect_options()
        return plan_project(options)

    def _validate_current(self) -> bool:
        try:
            if self.step_index < 3:
                # Ignore existing-directory conflicts until the Options step.
                options = self._collect_options(force_override=True)
                resolve_project(options)
            else:
                plan = self._validate_and_plan()
                self._enter_review(plan)
        except ValidationError as exc:
            self._show_errors(exc.errors)
            return False
        self._show_errors([])
        return True

    # ---------------------------------------------------------------- actions
    async def _create(self) -> None:
        if self._busy or self._finished:
            return
        try:
            plan = self._validate_and_plan()
        except ValidationError as exc:
            self._show_errors(exc.errors)
            return
        self._show_errors([])
        self._busy = True
        progress = self.query_one("#write-progress", ProgressBar)
        status = self.query_one("#status-line", Static)
        create_btn = self.query_one("#create-btn", Button)
        back_btn = self.query_one("#back-btn", Button)
        create_btn.disabled = True
        back_btn.disabled = True
        progress.display = True
        progress.update(progress=5)
        status.update(Text("Validating project plan…"))

        def on_progress(label: str, fraction: float) -> None:
            progress.update(progress=max(0, min(100, int(fraction * 100))))
            status.update(Text(label))

        await asyncio.sleep(0.05)
        on_progress("Preparing project directories", 0.15)
        await asyncio.sleep(0.05)
        result = write_plan(plan, on_progress)
        await asyncio.sleep(0.05)
        progress.update(progress=100)
        status.update(Text("Project ready" if result.ok else "Finished with errors"))

        self.result = result
        self._finished = True
        self.query_one("#review-summary", Static).update(self._result_text(result))
        errors_box = self.query_one("#result-errors", Static)
        if result.errors:
            error_text = Text()
            for index, error in enumerate(result.errors):
                if index:
                    error_text.append("\n")
                error_text.append("• ", style="bold red")
                error_text.append(error)
            errors_box.update(error_text)
            errors_box.display = True
        else:
            errors_box.display = False
        create_btn.disabled = False
        back_btn.disabled = False
        self._sync_step()

    async def on_button_pressed(self, event: Button.Pressed) -> None:
        button_id = event.button.id
        if button_id == "cancel-btn":
            self.exit()
            return
        if button_id == "finish-btn":
            self.exit()
            return
        if self._finished:
            return
        if button_id == "back-btn":
            if self.step_index > 0:
                self.step_index -= 1
                self._show_errors([])
                self._sync_step()
            return
        if button_id == "next-btn":
            if not self._validate_current():
                return
            if self.step_index < len(STEPS) - 1:
                self.step_index += 1
                self._sync_step()
            return
        if button_id == "create-btn":
            await self._create()
            return


def run_wizard(initial: InitOptions) -> Optional[InitResult]:
    """Launch the Textual wizard and return the scaffold result (or None)."""
    app = InitWizardApp(initial)
    app.run()
    return app.result
