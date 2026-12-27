"""Textual user interface for the QWAN Studio project wizard.

Textual is optional.  Importing this module never requires it, and the
plain/Rich renderers in :mod:`studio.views.wizard.render` (plus the CLI in
:mod:`studio.views.wizard.app`) cover hosts without Textual.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Mapping, Optional

from studio.onboarding.models import RETRIEVAL_MODES
from studio.onboarding.theme import resolve_palette

from .diff import render_diff_preview
from .handlers import WizardHandlers
from .models import RETRIEVAL_BACKENDS, WIZARD_STEPS
from .render import RICH_AVAILABLE, WIDTH
from .templates import list_templates
from .presets import list_presets

try:  # optional TUI dependency
    from rich.markup import escape as _rich_escape
    from textual.app import App, ComposeResult
    from textual.binding import Binding
    from textual.containers import Horizontal, Vertical, VerticalScroll
    from textual.screen import Screen
    from textual.widgets import Button, Checkbox, Input, Label, ListItem, ListView, Select, Static

    TEXTUAL_AVAILABLE = True
except Exception:  # pragma: no cover - minimal install without Textual/Rich
    _rich_escape = None
    App = object  # type: ignore[assignment,misc]
    ComposeResult = Any  # type: ignore[assignment,misc]
    Binding = None  # type: ignore[assignment]
    Horizontal = Vertical = VerticalScroll = None  # type: ignore[assignment,misc]
    Screen = None  # type: ignore[assignment,misc]
    Button = Checkbox = Input = Label = ListItem = ListView = Select = Static = None  # type: ignore[assignment,misc]
    TEXTUAL_AVAILABLE = False


def _esc(value: Any) -> str:
    if _rich_escape is None:
        return str(value)
    return str(_rich_escape(str(value)))


WIZARD_CSS = """
WizardView {
    height: 1fr;
    width: 1fr;
    background: #080c12;
    color: #e8eef6;
    layout: vertical;
}
#wz-topbar {
    height: 3;
    padding: 0 2;
    background: #0f1620;
    border-bottom: solid #2a394a;
    layout: horizontal;
    align-vertical: middle;
}
#wz-brand {
    width: auto;
    height: 3;
    content-align: left middle;
    text-style: bold;
    color: #57e3c2;
}
#wz-rail {
    width: 1fr;
    height: 3;
    content-align: left middle;
    padding-left: 2;
}
#wz-step-host {
    height: 1fr;
    width: 1fr;
    layout: vertical;
}
.wz-step {
    height: 1fr;
    width: 1fr;
    padding: 1 2;
    background: #080c12;
}
.wz-kicker {
    color: #57e3c2;
    text-style: bold;
}
.wz-title {
    color: #f4f8fc;
    text-style: bold;
    margin-bottom: 1;
}
.wz-subtitle, .wz-muted {
    color: #9aa9bd;
    margin-bottom: 1;
}
.wz-nav {
    height: auto;
    padding: 1 2;
    background: #0f1620;
    border-top: solid #2a394a;
}
.wz-nav Button {
    margin-right: 1;
}
#wz-status-bar {
    height: 1;
    padding: 0 2;
    background: #111a26;
    color: #9aa9bd;
}
#wz-errors {
    height: auto;
    padding: 0 2;
    color: #ff6f7f;
}
"""


if TEXTUAL_AVAILABLE:

    class _WizardStep(VerticalScroll):
        """Shared plumbing for one wizard screen widget."""

        def __init__(self, owner: "WizardView", **kwargs: Any) -> None:
            kwargs.setdefault("classes", "wz-step")
            super().__init__(**kwargs)
            self.owner = owner
            self._loading = False

        def refresh_step(self) -> None:  # pragma: no cover - overridden
            return None

        def _set_static(self, selector: str, markup: str) -> None:
            try:
                self.query_one(selector, Static).update(markup)
            except Exception:
                pass

    class TemplateStep(_WizardStep):
        """Template chooser with per-template directory and retrieval info."""

        def compose(self) -> ComposeResult:
            yield Static("PROJECT WIZARD · TEMPLATE", classes="wz-kicker")
            yield Static("Choose a starting template.", classes="wz-title")
            yield Static(
                "Each template maps to a scaffold, creates the right directories, and picks a default preset.",
                classes="wz-subtitle",
            )
            with ListView(id="wz-template-list"):
                for template in list_templates():
                    yield ListItem(
                        Static(f"{template.title} — {template.tagline}", id=f"wz-template-label-{template.id}"),
                        id=f"wz-template-item-{template.id}",
                    )
            yield Static(id="wz-template-info", classes="wz-muted")
            with Horizontal(classes="wz-nav"):
                yield Button("Quit", id="wz-quit")
                yield Button("Back", id="wz-back")
                yield Button("Skip — default template", id="wz-skip")
                yield Button("Next", id="wz-next", variant="primary")

        def refresh_step(self) -> None:
            handlers = self.owner.handlers
            self._loading = True
            try:
                ids = [template.id for template in list_templates()]
                try:
                    if handlers.draft.template in ids:
                        list_view = self.query_one("#wz-template-list", ListView)
                        index = ids.index(handlers.draft.template)
                        if list_view.index != index:
                            list_view.index = index
                except Exception:
                    pass
            finally:
                self._loading = False
            info = handlers.template.to_dict()
            text = (
                f"{info['title']}: {info['description']}\n"
                f"Init scaffold: {info['init_template']}\n"
                f"Directories: {', '.join(info['directories'])}\n"
                f"Default preset: {info['default_preset']}   ·   Retrieval: {info['retrieval_default']}"
            )
            self._set_static("#wz-template-info", _esc(text))

        def on_list_view_highlighted(self, event: Any) -> None:
            if self._loading:
                return
            self._select_from_event(event)

        def on_list_view_selected(self, event: Any) -> None:
            event.stop()
            self._select_from_event(event)

        def _select_from_event(self, event: Any) -> None:
            item = getattr(event, "item", None)
            item_id = getattr(item, "id", "") or ""
            prefix = "wz-template-item-"
            if not item_id.startswith(prefix):
                return
            template_id = item_id[len(prefix):]
            if template_id == self.owner.handlers.draft.template:
                return
            if self.owner.handlers.select_template(template_id):
                self.owner.set_status(f"Template: {template_id}")
            else:
                self.owner.set_status("; ".join(self.owner.handlers.errors), "error")
            self.owner.refresh_all()

    class DetailsStep(_WizardStep):
        """Project name, directory, model identifier, and scaffold options."""

        def compose(self) -> ComposeResult:
            yield Static("PROJECT WIZARD · DETAILS", classes="wz-kicker")
            yield Static("Name the project and choose where it lives.", classes="wz-title")
            with Vertical():
                yield Label("Project name (required)")
                yield Input(placeholder="my-local-model", id="wz-name")
            with Vertical():
                yield Label("Target directory (optional; defaults to ./<name>)")
                yield Input(placeholder="path/to/project", id="wz-directory")
            with Vertical():
                yield Label("Model identifier (optional; derived from project name)")
                yield Input(placeholder="derived_model_name", id="wz-model-name")
            with Vertical():
                yield Label("Description (optional)")
                yield Input(placeholder="what this project is for", id="wz-description")
            with Vertical():
                yield Label("Dataset path")
                yield Input(placeholder="data/train.bin", id="wz-dataset")
            with Vertical():
                yield Label("Checkpoint path (optional)")
                yield Input(placeholder="out/<name>.ckpt", id="wz-checkpoint")
            yield Checkbox("Include training plan (train block)", value=True, id="wz-include-train")
            yield Checkbox("Initialize git repository", value=False, id="wz-git")
            yield Checkbox("Overwrite generated files in a non-empty directory (--force)", value=False, id="wz-force")
            yield Checkbox("Dry run — validate and show the plan without writing", value=False, id="wz-dry-run")
            with Horizontal(classes="wz-nav"):
                yield Button("Quit", id="wz-quit")
                yield Button("Back", id="wz-back")
                yield Button("Skip — defaults", id="wz-skip")
                yield Button("Next", id="wz-next", variant="primary")

        def _set_input(self, selector: str, value: Any) -> None:
            try:
                widget = self.query_one(selector, Input)
            except Exception:
                return
            text = "" if value is None else str(value)
            if widget.value != text:
                widget.value = text

        def refresh_step(self) -> None:
            draft = self.owner.handlers.draft
            self._loading = True
            try:
                self._set_input("#wz-name", draft.name)
                self._set_input("#wz-directory", draft.directory)
                self._set_input("#wz-model-name", draft.model_name)
                self._set_input("#wz-description", draft.description)
                self._set_input("#wz-dataset", draft.dataset)
                self._set_input("#wz-checkpoint", draft.checkpoint)
                for selector, value in (
                    ("#wz-include-train", draft.include_train),
                    ("#wz-git", draft.git),
                    ("#wz-force", draft.force),
                    ("#wz-dry-run", draft.dry_run),
                ):
                    try:
                        box = self.query_one(selector, Checkbox)
                        if bool(box.value) != bool(value):
                            box.value = bool(value)
                    except Exception:
                        pass
            finally:
                self._loading = False

        def on_input_changed(self, event: Any) -> None:
            if self._loading:
                return
            widget = getattr(event, "input", None)
            widget_id = getattr(widget, "id", "") or ""
            mapping = {
                "wz-name": "name",
                "wz-directory": "directory",
                "wz-model-name": "model_name",
                "wz-description": "description",
                "wz-dataset": "dataset",
                "wz-checkpoint": "checkpoint",
            }
            key = mapping.get(widget_id)
            if key is None:
                return
            self.owner.handlers.update_draft(**{key: getattr(event, "value", "")})
            self.owner.sync_errors()

        def on_checkbox_changed(self, event: Any) -> None:
            if self._loading:
                return
            box = getattr(event, "checkbox", None)
            box_id = getattr(box, "id", "") or ""
            mapping = {
                "wz-include-train": "include_train",
                "wz-git": "git",
                "wz-force": "force",
                "wz-dry-run": "dry_run",
            }
            key = mapping.get(box_id)
            if key is None:
                return
            self.owner.handlers.update_draft(**{key: bool(getattr(event, "value", False))})
            self.owner.sync_errors()

        def on_input_submitted(self, event: Any) -> None:
            if self._loading:
                return
            event.stop()
            self.owner.next_action()

    class PresetStep(_WizardStep):
        """Preset chooser that fills template, knobs, and retrieval defaults."""

        def compose(self) -> ComposeResult:
            yield Static("PROJECT WIZARD · PRESET", classes="wz-kicker")
            yield Static("Pick a starting preset.", classes="wz-title")
            yield Static(
                "Presets are schema-validated knob bundles. Every value can be overridden later in qwan.json or Studio.",
                classes="wz-subtitle",
            )
            with ListView(id="wz-preset-list"):
                for preset in list_presets():
                    yield ListItem(
                        Static(f"{preset.name} — {preset.tagline}", id=f"wz-preset-label-{preset.id}"),
                        id=f"wz-preset-item-{preset.id}",
                    )
            yield Static(id="wz-preset-info", classes="wz-muted")
            with Horizontal(classes="wz-nav"):
                yield Button("Quit", id="wz-quit")
                yield Button("Back", id="wz-back")
                yield Button("Skip — preset defaults", id="wz-skip")
                yield Button("Next — preview", id="wz-next", variant="primary")

        def refresh_step(self) -> None:
            handlers = self.owner.handlers
            self._loading = True
            try:
                presets = list_presets()
                ids = [preset.id for preset in presets]
                if handlers.draft.preset_id in ids:
                    try:
                        list_view = self.query_one("#wz-preset-list", ListView)
                        index = ids.index(handlers.draft.preset_id)
                        if list_view.index != index:
                            list_view.index = index
                    except Exception:
                        pass
            finally:
                self._loading = False
            preset = handlers.preset
            counts = handlers.diff_counts()
            text = (
                f"{preset.name} ({preset.id}) · template {preset.template}\n"
                f"{preset.tagline}\n"
                f"{len(preset.knobs)} preset knobs · {counts['changed']} changed vs schema default"
            )
            self._set_static("#wz-preset-info", _esc(text))

        def on_list_view_highlighted(self, event: Any) -> None:
            if self._loading:
                return
            self._select_from_event(event)

        def on_list_view_selected(self, event: Any) -> None:
            event.stop()
            self._select_from_event(event)

        def _select_from_event(self, event: Any) -> None:
            item = getattr(event, "item", None)
            item_id = getattr(item, "id", "") or ""
            prefix = "wz-preset-item-"
            if not item_id.startswith(prefix):
                return
            preset_id = item_id[len(prefix):]
            if preset_id == self.owner.handlers.draft.preset_id:
                return
            if self.owner.handlers.select_preset(preset_id):
                self.owner.set_status(f"Preset: {preset_id}")
            else:
                self.owner.set_status("; ".join(self.owner.handlers.errors), "error")
            self.owner.refresh_all()

    class PreviewStep(_WizardStep):
        """Retrieval/instant-train controls, directory preview, and knob diff."""

        def compose(self) -> ComposeResult:
            yield Static("PROJECT WIZARD · PREVIEW", classes="wz-kicker")
            yield Static("Review directories, retrieval, and the knob diff.", classes="wz-title")
            with Vertical():
                yield Label("Retrieval mode (RBNN neural retrieval network)")
                yield Select(
                    [(mode, mode) for mode in RETRIEVAL_MODES],
                    value="hybrid",
                    allow_blank=False,
                    id="wz-retrieval-mode",
                )
            with Vertical():
                yield Label("Retrieval backend")
                yield Select(
                    [(backend, backend) for backend in RETRIEVAL_BACKENDS],
                    value="builtin",
                    allow_blank=False,
                    id="wz-retrieval-backend",
                )
            with Vertical():
                yield Label("Corpus directory (relative)")
                yield Input(placeholder="corpus", id="wz-corpus-path")
            yield Checkbox("Instant-train warm start (LoRA + fast deltas)", value=True, id="wz-instant-train")
            yield Checkbox("Open in Studio after creation", value=True, id="wz-open-studio")
            yield Static(id="wz-preview-summary", classes="wz-muted")
            yield Static(id="wz-preview-diff")
            with Horizontal(classes="wz-nav"):
                yield Button("Quit", id="wz-quit")
                yield Button("Back", id="wz-back")
                yield Button("Skip retrieval — defaults", id="wz-skip")
                yield Button("Create project", id="wz-next", variant="primary")

        def refresh_step(self) -> None:
            handlers = self.owner.handlers
            draft = handlers.draft
            self._loading = True
            try:
                for selector, value in (
                    ("#wz-retrieval-mode", draft.effective_retrieval_mode()),
                    ("#wz-retrieval-backend", draft.retrieval_backend or "builtin"),
                ):
                    try:
                        select = self.query_one(selector, Select)
                        if str(select.value) != value:
                            select.value = value
                    except Exception:
                        pass
                try:
                    path_input = self.query_one("#wz-corpus-path", Input)
                    if path_input.value != (draft.corpus_path or "corpus"):
                        path_input.value = draft.corpus_path or "corpus"
                except Exception:
                    pass
                for selector, value in (
                    ("#wz-instant-train", draft.instant_train),
                    ("#wz-open-studio", draft.open_in_studio),
                ):
                    try:
                        box = self.query_one(selector, Checkbox)
                        if bool(box.value) != bool(value):
                            box.value = bool(value)
                    except Exception:
                        pass
            finally:
                self._loading = False
            preview = handlers.planned_preview()
            summary = (
                f"Project: {preview.project_name}  ·  directory: {preview.directory}\n"
                f"Template: {preview.template} ({preview.template_title})  →  init {preview.init_template}\n"
                f"Preset: {preview.preset_name} ({preview.preset_id})\n"
                f"Directories: {', '.join(preview.directories)}\n"
                f"Retrieval: {preview.retrieval_mode} · {preview.retrieval_backend}"
                + (f" · corpus {preview.corpus_path}" if preview.retrieval_mode != "off" else "")
                + f"  ·  Instant-train: {'on' if preview.instant_train else 'off'}\n"
                f"Knob changes: {preview.changed_knobs} changed / {preview.total_knobs} reviewed"
            )
            self._set_static("#wz-preview-summary", _esc(summary))
            diff_text = render_diff_preview(draft, changed_only=False, width=WIDTH)
            self._set_static("#wz-preview-diff", _esc(diff_text))

        def on_select_changed(self, event: Any) -> None:
            if self._loading:
                return
            select = getattr(event, "select", None)
            select_id = getattr(select, "id", "") or ""
            value = str(getattr(event, "value", ""))
            if select_id == "wz-retrieval-mode":
                handlers = self.owner.handlers
                handlers.set_retrieval(
                    retrieval_enabled=value != "off",
                    retrieval_mode=value,
                )
            elif select_id == "wz-retrieval-backend":
                self.owner.handlers.set_retrieval(retrieval_backend=value)
            else:
                return
            self.owner.refresh_all()

        def on_input_changed(self, event: Any) -> None:
            if self._loading:
                return
            widget = getattr(event, "input", None)
            if getattr(widget, "id", "") != "wz-corpus-path":
                return
            self.owner.handlers.set_retrieval(corpus_path=getattr(event, "value", ""))
            self.owner.refresh_all()

        def on_checkbox_changed(self, event: Any) -> None:
            if self._loading:
                return
            box = getattr(event, "checkbox", None)
            box_id = getattr(box, "id", "") or ""
            value = bool(getattr(event, "value", False))
            if box_id == "wz-instant-train":
                self.owner.handlers.set_retrieval(instant_train=value)
            elif box_id == "wz-open-studio":
                self.owner.handlers.update_draft(open_in_studio=value)
            else:
                return
            self.owner.refresh_all()

    class ReadyStep(_WizardStep):
        """Creation summary and open-in-studio handoff."""

        def compose(self) -> ComposeResult:
            yield Static("PROJECT WIZARD · READY", classes="wz-kicker")
            yield Static("Your project is ready.", classes="wz-title")
            yield Static(id="wz-ready-summary", classes="wz-muted")
            with VerticalScroll():
                yield Static(id="wz-ready-body")
            with Horizontal(classes="wz-nav"):
                yield Button("Quit", id="wz-quit")
                yield Button("Re-run / reset", id="wz-rerun")
                yield Button("Copy command", id="wz-copy-primary")
                yield Button("Open in Studio", id="wz-open-studio", variant="primary")

        def primary_action(self):
            result = self.owner.handlers.result
            if result is None:
                return None
            for action in result.next_steps:
                if action.primary:
                    return action
            return result.next_steps[0] if result.next_steps else None

        def refresh_step(self) -> None:
            handlers = self.owner.handlers
            outcome = handlers.outcome
            result = handlers.result
            if outcome is None:
                self._set_static("#wz-ready-summary", "Project has not been created yet.")
                self._set_static("#wz-ready-body", "")
                return
            summary = (
                f"Project: {outcome.project_name or handlers.draft.name}  ·  "
                f"directory: {outcome.directory}\n"
                f"qwan.json: {handlers.qwan_json_path or '(dry run: not written)'}  ·  "
                f"created by: {outcome.adapter}"
            )
            self._set_static("#wz-ready-summary", _esc(summary))
            lines = []
            if outcome.created_dirs:
                lines.append("Directories:")
                lines.extend(f"  {rel}/" for rel in outcome.created_dirs)
                lines.append("")
            if outcome.files:
                lines.append("Files:")
                for item in outcome.files:
                    lines.append(
                        f"  {item.get('action', 'create'):<9} {item.get('path', '')} ({item.get('size', '0')} B)"
                    )
                lines.append("")
            for warning in outcome.warnings:
                lines.append(f"warning: {warning}")
            if result is not None and result.messages:
                for message in result.messages:
                    lines.append(message)
                lines.append("")
            actions = result.next_steps if result is not None else handlers.next_steps(outcome)
            if actions:
                lines.append("Next steps:")
                for index, action in enumerate(actions, 1):
                    flag = "*" if action.primary else " "
                    lines.append(f" {flag} {index}. {action.label}")
                    lines.append(f"       {action.command}")
                    if action.detail:
                        lines.append(f"       {action.detail}")
            self._set_static("#wz-ready-body", _esc("\n".join(lines)))

    STEP_WIDGETS = {
        "template": TemplateStep,
        "details": DetailsStep,
        "preset": PresetStep,
        "preview": PreviewStep,
        "ready": ReadyStep,
    }

    class WizardView(Vertical):
        """Embeddable project-wizard stage that runs standalone or in Studio."""

        DEFAULT_CSS = WIZARD_CSS
        BINDINGS = [
            Binding("escape", "back", "Back", show=False),
            Binding("ctrl+q", "quit", "Quit", show=False),
        ]

        def __init__(
            self,
            handlers: Optional[WizardHandlers] = None,
            *,
            context: Any = None,
            standalone: bool = False,
            workspace: str | Path | None = None,
            cwd: str | Path | None = None,
            initial_draft: Any = None,
            preset_id: Optional[str] = None,
            knob_overrides: Optional[Mapping[str, Any]] = None,
            store: Any = None,
            adapter: Any = None,
            progress: Any = None,
            **kwargs: Any,
        ) -> None:
            kwargs.setdefault("id", "wz-view")
            super().__init__(**kwargs)
            self.context = context
            self.standalone = standalone
            if handlers is None:
                context_workspace = None
                if context is not None:
                    context_workspace = (
                        context.get("workspace")
                        if isinstance(context, Mapping)
                        else getattr(context, "workspace", None)
                    )
                handlers = WizardHandlers(
                    cwd=cwd or workspace or context_workspace or Path.cwd(),
                    adapter=adapter,
                    store=store,
                    initial_draft=initial_draft,
                    preset_id=preset_id,
                    knob_overrides=knob_overrides,
                    progress=progress,
                )
            self.handlers = handlers
            self._mounted = False
            self._last_step_id = ""
            self._status_message = ""
            self._status_tone = "info"

        def compose(self) -> ComposeResult:
            with Horizontal(id="wz-topbar"):
                yield Static("QWAN STUDIO", id="wz-brand")
                yield Static("", id="wz-rail")
            with Vertical(id="wz-step-host"):
                yield TemplateStep(self, id="wz-step-template")
                yield DetailsStep(self, id="wz-step-details")
                yield PresetStep(self, id="wz-step-preset")
                yield PreviewStep(self, id="wz-step-preview")
                yield ReadyStep(self, id="wz-step-ready")
            yield Static("", id="wz-errors")
            yield Static("", id="wz-status-bar")

        def on_mount(self) -> None:
            self._mounted = True
            self._apply_palette()
            self.refresh_all()

        def _apply_palette(self) -> None:
            theme = None
            if self.context is not None:
                theme = (
                    self.context.get("theme")
                    if isinstance(self.context, Mapping)
                    else getattr(self.context, "theme", None)
                )
            palette = resolve_palette(theme=theme, env=os.environ)
            try:
                self.styles.background = palette.canvas
                self.styles.color = palette.text_primary
            except Exception:
                pass
            for selector, attr in (
                ("#wz-topbar", "surface"),
                ("#wz-errors", "canvas"),
                ("#wz-status-bar", "canvas_alt"),
            ):
                try:
                    self.query_one(selector).styles.background = palette.style(attr)
                except Exception:
                    pass

        def step_widget(self, step_id: Optional[str] = None) -> Any:
            step_id = step_id or self.handlers.step_id
            cls = STEP_WIDGETS.get(step_id)
            if cls is None:
                return None
            try:
                return self.query_one(f"#wz-step-{step_id}", cls)
            except Exception:
                return None

        def _default_hint(self, step_id: str) -> str:
            hints = {
                "template": "↑/↓ choose template  ·  Enter/Next  ·  Skip continues with chat  ·  Esc back",
                "details": "Enter validates  ·  Skip uses defaults  ·  Esc back  ·  Ctrl+Q quit",
                "preset": "↑/↓ choose preset  ·  Next previews diff  ·  Skip uses preset defaults",
                "preview": "R/B/I keys via buttons  ·  Enter creates  ·  Skip retrieval uses defaults",
                "ready": "Open in Studio hands off the workspace  ·  Copy primary command  ·  Re-run / reset",
            }
            return hints.get(step_id, "")

        def _update_status(self) -> None:
            handlers = self.handlers
            if self._status_message:
                style = {
                    "error": "bold #ff6f7f",
                    "warning": "bold #f6be5c",
                    "success": "bold #47df9a",
                }.get(self._status_tone, "#9aa9bd")
                text = f"[{style}]{_esc(self._status_message)}[/]"
            else:
                text = f"[#9aa9bd]{_esc(self._default_hint(handlers.step_id))}[/]"
            try:
                self.query_one("#wz-status-bar", Static).update(text)
            except Exception:
                pass

        def _update_chrome(self) -> None:
            handlers = self.handlers
            rail_parts: list[str] = []
            for item in handlers.progress_items():
                title = _esc(item["title"])
                if item["status"] == "current":
                    rail_parts.append(f"[bold #57e3c2]◉ {title}[/]")
                elif item["status"] == "done":
                    rail_parts.append(f"[#47df9a]● {title}[/]")
                else:
                    rail_parts.append(f"[#6f7f94]○ {title}[/]")
            try:
                self.query_one("#wz-rail", Static).update(
                    "[#2a394a] ── [/]".join(rail_parts)
                    + f"   [#9aa9bd]Step {handlers.step_index + 1} of {handlers.total_steps}[/]"
                )
            except Exception:
                pass
            self.sync_errors()
            self._update_status()

        def sync_errors(self) -> None:
            handlers = self.handlers
            try:
                errors_bar = self.query_one("#wz-errors", Static)
                if handlers.errors:
                    lines = ["Fix before continuing:"]
                    for error in handlers.errors:
                        lines.append(f"  ! {error}")
                    errors_bar.update("\n".join(_esc(line) for line in lines))
                    errors_bar.display = True
                else:
                    errors_bar.update("")
                    errors_bar.display = False
            except Exception:
                pass

        def set_status(self, message: str, tone: str = "info") -> None:
            self._status_message = message
            self._status_tone = tone
            self._update_status()

        def refresh_all(self) -> None:
            if not self._mounted:
                return
            handlers = self.handlers
            step_id = handlers.step_id
            changed = step_id != self._last_step_id
            if changed:
                self._status_message = ""
            for sid in WIZARD_STEPS:
                widget = self.step_widget(sid)
                if widget is not None:
                    widget.display = sid == step_id
            self._update_chrome()
            current = self.step_widget(step_id)
            if current is not None:
                try:
                    current.refresh_step()
                except Exception:
                    pass
            self._last_step_id = step_id
            if changed:
                self._focus_step(step_id)

        def _focus_step(self, step_id: str) -> None:
            selectors = {
                "template": "#wz-template-list",
                "details": "#wz-name",
                "preset": "#wz-preset-list",
                "preview": "#wz-corpus-path",
                "ready": "#wz-open-studio",
            }
            selector = selectors.get(step_id)
            if selector:
                try:
                    self.query_one(selector).focus()
                except Exception:
                    pass

        # -- actions -----------------------------------------------------
        def next_action(self) -> None:
            handlers = self.handlers
            if handlers.step_id == "ready":
                self.finish_action()
                return
            if handlers.next_step():
                if handlers.step_id == "ready":
                    self.set_status("Project ready.", "success")
            else:
                self.set_status("; ".join(handlers.errors) or "Fix the highlighted fields.", "error")
            self.refresh_all()

        def back_action(self) -> None:
            if self.handlers.back_step():
                self.refresh_all()

        def skip_action(self) -> None:
            handlers = self.handlers
            step = handlers.step_id
            if step == "template":
                handlers.select_template(handlers.draft.template or "chat")
                handlers.next_step()
            elif step == "details":
                fields = handlers.field_errors
                updates: dict[str, Any] = {}
                if not handlers.draft.name.strip() or "name" in fields:
                    updates["name"] = "qwan-project"
                if "directory" in fields:
                    updates["directory"] = ""
                if "model_name" in fields:
                    updates["model_name"] = ""
                if "description" in fields:
                    updates["description"] = ""
                if "dataset" in fields:
                    updates["dataset"] = "data/train.bin"
                if "checkpoint" in fields:
                    updates["checkpoint"] = ""
                if updates:
                    handlers.update_draft(**updates)
                handlers.next_step()
            elif step == "preset":
                handlers.skip_knobs()
            elif step == "preview":
                if not handlers.skip_retrieval():
                    self.set_status("; ".join(handlers.errors) or "Could not create project.", "error")
                    self.refresh_all()
                    return
                self.set_status("Retrieval defaults applied.", "success")
            elif step == "ready":
                self.finish_action()
                return
            if handlers.errors:
                self.set_status("; ".join(handlers.errors), "error")
            self.refresh_all()

        def reset_action(self) -> None:
            self.handlers.reset()
            self._status_message = ""
            self.refresh_all()
            self.set_status("Wizard reset.", "info")

        def copy_text(self, text: str, label: str = "command") -> None:
            if not text:
                return
            try:
                app = self.app
            except Exception:
                app = None
            if app is not None:
                for name in ("copy_text", "copy_to_clipboard"):
                    fn = getattr(app, name, None)
                    if callable(fn):
                        try:
                            fn(text)
                            self.set_status(f"Copied {label}: {text}", "success")
                            return
                        except Exception:
                            continue
            self.set_status(text, "info")

        def copy_primary_action(self) -> None:
            ready = self.step_widget("ready")
            action = ready.primary_action() if ready is not None else None
            if action is None:
                self.set_status("No command to copy yet.", "warning")
                return
            self.copy_text(action.command, "primary command")

        def open_studio_action(self) -> None:
            handlers = self.handlers
            if handlers.outcome is None or not handlers.outcome.ok:
                self.set_status("Create the project before opening Studio.", "warning")
                return
            ready = self.step_widget("ready")
            action = ready.primary_action() if ready is not None else None
            if action is None or not handlers.draft.open_in_studio:
                self.set_status("Open-in-Studio is disabled for this project.", "info")
                return
            self.copy_text(action.command, "Open in Studio command")
            context = self.context
            if context is not None:
                for name in ("open_studio", "open_in_studio"):
                    fn = getattr(context, name, None)
                    if callable(fn):
                        try:
                            fn(handlers.outcome.directory)
                            self.set_status("Opening project in Studio.", "success")
                            return
                        except Exception:
                            continue
            self.set_status(f"Run: {action.command}", "success")

        def finish_action(self) -> None:
            if self.standalone:
                self.request_quit()
                return
            context = self.context
            if context is not None:
                for name in ("set_status", "notify"):
                    fn = getattr(context, name, None)
                    if callable(fn):
                        try:
                            fn("Project ready")
                        except Exception:
                            pass
            self.set_status("Project ready.", "success")

        def request_quit(self) -> None:
            try:
                app = self.app
            except Exception:
                return
            exit_fn = getattr(app, "exit", None)
            if callable(exit_fn):
                try:
                    exit_fn()
                except Exception:
                    pass

        def action_back(self) -> None:
            self.back_action()

        def action_quit(self) -> None:
            if self.handlers.step_id == "ready" and self.handlers.outcome is not None:
                self.finish_action()
            else:
                self.request_quit()

        # -- events ------------------------------------------------------
        def on_key(self, event: Any) -> None:
            key = getattr(event, "key", "")
            try:
                focused = self.app.focused
            except Exception:
                focused = None
            if isinstance(focused, (Input, Select)) or (
                focused is not None and type(focused).__name__ in ("Input", "Select")
            ):
                return
            step = self.handlers.step_id
            if key == "s":
                event.stop()
                event.prevent_default()
                self.skip_action()
            elif key == "c" and step == "ready":
                event.stop()
                event.prevent_default()
                self.copy_primary_action()
            elif key == "q" and step == "ready":
                event.stop()
                event.prevent_default()
                self.finish_action()
            elif key == "q":
                event.stop()
                event.prevent_default()
                self.request_quit()
            elif key == "o" and step == "ready":
                event.stop()
                event.prevent_default()
                self.open_studio_action()

        def on_button_pressed(self, event: Button.Pressed) -> None:
            button_id = event.button.id or ""
            if not button_id.startswith("wz-"):
                return
            event.stop()
            if button_id == "wz-next":
                self.next_action()
            elif button_id == "wz-back":
                self.back_action()
            elif button_id == "wz-skip":
                self.skip_action()
            elif button_id == "wz-quit":
                self.action_quit()
            elif button_id == "wz-rerun":
                self.reset_action()
            elif button_id == "wz-copy-primary":
                self.copy_primary_action()
            elif button_id == "wz-open-studio":
                self.open_studio_action()

    class WizardScreen(Screen):
        """Full-screen reusable project-wizard screen."""

        DEFAULT_CSS = WIZARD_CSS

        def __init__(
            self,
            handlers: Optional[WizardHandlers] = None,
            *,
            context: Any = None,
            standalone: bool = False,
            **view_kwargs: Any,
        ) -> None:
            super().__init__()
            self.handlers = handlers
            self.context = context
            self.standalone = standalone
            self.view_kwargs = view_kwargs

        def compose(self) -> ComposeResult:
            yield WizardView(
                self.handlers,
                context=self.context,
                standalone=self.standalone,
                **self.view_kwargs,
            )

        def wizard(self) -> Optional[WizardView]:
            try:
                return self.query_one(WizardView)
            except Exception:
                return None

    class WizardApp(App[Any]):
        """Standalone Textual application for the project wizard."""

        TITLE = "QWAN Studio Project Wizard"
        CSS = WIZARD_CSS

        def __init__(
            self,
            handlers: Optional[WizardHandlers] = None,
            *,
            workspace: Optional[str | Path] = None,
            cwd: Optional[str | Path] = None,
            initial_draft: Any = None,
            preset_id: Optional[str] = None,
            knob_overrides: Optional[Mapping[str, Any]] = None,
            store: Any = None,
            adapter: Any = None,
        ) -> None:
            super().__init__()
            if handlers is None:
                handlers = WizardHandlers(
                    cwd=cwd or workspace or Path.cwd(),
                    adapter=adapter,
                    store=store,
                    initial_draft=initial_draft,
                    preset_id=preset_id,
                    knob_overrides=knob_overrides,
                )
            self.handlers = handlers
            self.result = None

        def compose(self) -> ComposeResult:
            yield WizardScreen(self.handlers, standalone=True)

        def on_unmount(self) -> None:
            self.result = self.handlers.result or self.handlers.cancel()

    def create_view(
        context: Any = None,
        handlers: Optional[WizardHandlers] = None,
        **kwargs: Any,
    ) -> WizardView:
        return WizardView(handlers, context=context, standalone=False, **kwargs)

    def build_view(
        context: Any = None,
        handlers: Optional[WizardHandlers] = None,
        **kwargs: Any,
    ) -> WizardView:
        return create_view(context, handlers, **kwargs)

    def make_view(
        context: Any = None,
        handlers: Optional[WizardHandlers] = None,
        **kwargs: Any,
    ) -> WizardView:
        return create_view(context, handlers, **kwargs)

    def create_studio_view(
        context: Any = None,
        handlers: Optional[WizardHandlers] = None,
        **kwargs: Any,
    ) -> WizardView:
        return create_view(context, handlers, **kwargs)

    def mount(host: Any, context: Any = None, **kwargs: Any) -> WizardView:
        return WizardView(context=context, standalone=False, **kwargs)

    wizard_view = WizardView

else:  # pragma: no cover - Textual unavailable

    def _missing(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError(
            "Textual is required for the interactive project wizard UI; "
            "use studio.views.wizard.render or `python -m studio.views.wizard --plain` instead."
        )

    create_view = _missing
    build_view = _missing
    make_view = _missing
    create_studio_view = _missing
    mount = _missing
    WizardView = None  # type: ignore[assignment,misc]
    WizardScreen = None  # type: ignore[assignment,misc]
    WizardApp = None  # type: ignore[assignment,misc]
    wizard_view = None  # type: ignore[assignment,misc]
    TemplateStep = DetailsStep = PresetStep = PreviewStep = ReadyStep = None  # type: ignore[assignment,misc]


def ui_status() -> dict[str, Any]:
    """Capability report for CLI/tests without importing Textual."""
    return {
        "textual_available": bool(TEXTUAL_AVAILABLE),
        "rich_available": bool(RICH_AVAILABLE),
    }


__all__ = [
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
]
