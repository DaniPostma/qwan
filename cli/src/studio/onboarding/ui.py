"""Textual user interface for QWAN Studio onboarding.

The module imports Textual lazily/optionally: importing :mod:`studio.onboarding`
never requires the TUI dependency, and every interactive entry point has a
plain/Rich fallback in :mod:`studio.onboarding.render` and
:mod:`studio.onboarding.app`.

When Textual is available this module exposes:

* :class:`OnboardingWorkspace` / :class:`OnboardingView` — embeddable stage that
  hosts the six onboarding screens and drives an :class:`OnboardingFlow`.
* :class:`SplashStep`, :class:`ProjectStep`, :class:`PresetStep`,
  :class:`KnobsStep`, :class:`RetrievalStep`, :class:`ReadyStep` — reusable
  per-screen widgets.
* :class:`WhyKnobsScreen` — modal help for the ~1000-knob ``qwan.json``.
* :class:`OnboardingScreen` / :class:`OnboardingApp` — full-screen shell and
  standalone application.
* :func:`create_view`, :func:`build_view`, :func:`make_view`,
  :func:`create_studio_view`, :func:`mount` and :class:`StudioView` — the
  integration contract consumed by ``qwan studio``'s optional view loader.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Callable, Mapping, Optional

from .catalog import (
    DOCUMENTED_KNOB_TOTAL,
    catalog_stats,
    docs_links,
    retrieval_intro,
    why_1000_knobs,
)
from .models import (
    FLOW_STEPS,
    KnobValidationError,
    RETRIEVAL_MODES,
    TEMPLATE_CHOICES,
    template_info,
)
RETRIEVAL_BACKENDS: tuple[str, ...] = ("builtin", "ann", "exact", "disk")
from .render import WIDTH, render_plain, render_screen_rich, RICH_AVAILABLE
from .state import OnboardingPaths, OnboardingStore
from .theme import resolve_palette
from .workflow import OnboardingFlow

try:  # optional TUI dependency
    from rich.markup import escape as rich_escape
    from rich.text import Text as RichText
    from textual.app import App, ComposeResult
    from textual.binding import Binding
    from textual.containers import Horizontal, Vertical, VerticalScroll
    from textual.screen import ModalScreen, Screen
    from textual.widgets import Button, Checkbox, Input, Label, ListItem, ListView, Select, Static

    TEXTUAL_AVAILABLE = True
except Exception:  # pragma: no cover - minimal install without Textual/Rich
    rich_escape = None
    RichText = None
    App = object  # type: ignore[assignment,misc]
    ComposeResult = Any  # type: ignore[assignment,misc]
    Binding = None  # type: ignore[assignment]
    Horizontal = Vertical = VerticalScroll = None  # type: ignore[assignment,misc]
    ModalScreen = Screen = None  # type: ignore[assignment,misc]
    Button = Checkbox = Input = Label = ListItem = ListView = Select = Static = None  # type: ignore[assignment,misc]
    TEXTUAL_AVAILABLE = False


def _esc(value: Any) -> str:
    if rich_escape is None:
        return str(value)
    return str(rich_escape(str(value)))


ONBOARDING_CSS = """
OnboardingWorkspace {
    height: 1fr;
    width: 1fr;
    background: #080c12;
    color: #e8eef6;
    layout: vertical;
}

#ob-topbar {
    height: 3;
    padding: 0 2;
    background: #0f1620;
    border-bottom: solid #2a394a;
    layout: horizontal;
    align-vertical: middle;
}

#ob-brand {
    width: auto;
    height: 3;
    content-align: left middle;
    text-style: bold;
    color: #57e3c2;
}

#ob-rail {
    width: 1fr;
    height: 3;
    content-align: left middle;
    padding-left: 2;
}

#ob-progress {
    width: auto;
    height: 3;
    content-align: right middle;
    color: #9aa9bd;
}

#ob-step-host {
    height: 1fr;
    width: 1fr;
    layout: vertical;
}

.ob-step {
    height: 1fr;
    width: 1fr;
    padding: 1 2;
    background: #080c12;
}

.ob-kicker {
    height: auto;
    color: #57e3c2;
    text-style: bold;
}

.ob-title {
    height: auto;
    margin-top: 1;
    text-style: bold;
}

.ob-subtitle {
    height: auto;
    color: #9aa9bd;
    margin-bottom: 1;
}

.ob-section-title {
    height: auto;
    margin-top: 1;
    color: #62b6ff;
    text-style: bold;
}

.ob-muted {
    height: auto;
    color: #9aa9bd;
}

.ob-body {
    height: auto;
    margin-top: 1;
}

.ob-field {
    height: auto;
    margin-bottom: 1;
}

.ob-field Label {
    color: #9aa9bd;
    height: auto;
}

.ob-nav {
    height: auto;
    padding: 1 0;
    layout: horizontal;
    align-horizontal: right;
}

.ob-nav Button {
    margin-left: 1;
}

.ob-row-buttons {
    height: auto;
    layout: horizontal;
}

.ob-row-buttons Button {
    margin-right: 1;
}

#ob-preset-list {
    height: 1fr;
    min-height: 8;
    border: round #2a394a;
    background: #0f1620;
}

#ob-preset-list ListItem {
    height: auto;
    padding: 0 1;
}

#ob-preset-detail {
    height: auto;
    margin-top: 1;
    color: #e8eef6;
}

#ob-knob-body {
    height: 1fr;
    layout: horizontal;
}

#ob-knob-list {
    width: 44;
    height: 1fr;
    border: round #2a394a;
    background: #0f1620;
}

#ob-knob-list ListItem {
    height: auto;
    padding: 0 1;
}

#ob-knob-detail-pane {
    width: 1fr;
    height: 1fr;
    padding: 0 0 0 2;
}

#ob-knob-detail {
    height: auto;
    margin-bottom: 1;
}

#ob-knob-error {
    height: auto;
    color: #ff6f7f;
}

#ob-ready-body {
    height: auto;
}

#ob-action-list {
    height: auto;
    max-height: 12;
    min-height: 3;
    border: round #2a394a;
    background: #0f1620;
    margin-top: 1;
}

#ob-action-list ListItem {
    height: auto;
    padding: 0 1;
}

#ob-errors {
    height: auto;
    padding: 0 2;
    color: #ff6f7f;
    background: #080c12;
    border-top: solid #2a394a;
}

#ob-status-bar {
    height: auto;
    padding: 0 2;
    color: #9aa9bd;
    background: #0b111a;
}

#ob-why-screen {
    height: 1fr;
    background: #080c12;
    color: #e8eef6;
    layout: vertical;
    padding: 1 2;
}

#ob-why-scroll {
    height: 1fr;
    border: round #2f7f72;
    padding: 1 2;
    background: #0f1620;
}

#ob-why-title {
    height: auto;
    color: #57e3c2;
    text-style: bold;
}

#ob-why-body {
    height: auto;
    margin-top: 1;
}

#ob-why-nav {
    height: auto;
    padding-top: 1;
    layout: horizontal;
    align-horizontal: right;
}

#ob-why-nav Button {
    margin-left: 1;
}

ModalScreen {
    align: center middle;
}
"""


# ---------------------------------------------------------------------------
# Step widgets
# ---------------------------------------------------------------------------
if TEXTUAL_AVAILABLE:

    class _StepBase(VerticalScroll):
        """Shared plumbing for one onboarding step widget."""

        def __init__(self, owner: "OnboardingWorkspace", **kwargs: Any) -> None:
            kwargs.setdefault("classes", "ob-step")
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

    class SplashStep(_StepBase):
        """Welcome screen and the qwan.json explainer."""

        def compose(self) -> ComposeResult:
            yield Static("FIRST RUN", classes="ob-kicker")
            yield Static("Welcome to QWAN Studio", classes="ob-title")
            yield Static(
                "One guided pass from zero to a working local project: project, preset, "
                "knob review, the RBNN neural retrieval network + instant-train intro, "
                "and a ready screen that opens your project in Studio.",
                classes="ob-subtitle",
            )
            yield Static(
                "1  Project    name it, pick chat / rag / train / agent / custom, choose dirs\n"
                "2  Preset     start from a curated model + retrieval + safety profile\n"
                "3  Knobs      see every changed value beside its schema default\n"
                "4  Retrieval  choose RBNN retrieval + instant-train, or skip with defaults\n"
                "5  Ready      create files, write qwan.json, open in Studio",
                classes="ob-body",
            )
            yield Static(id="ob-splash-qwan-title", classes="ob-section-title")
            yield Static(id="ob-splash-qwan", classes="ob-body")
            yield Static("Docs and examples", classes="ob-section-title")
            yield Static(id="ob-splash-docs", classes="ob-body")
            yield Static(id="ob-splash-state", classes="ob-body ob-muted")
            with Horizontal(classes="ob-nav"):
                yield Button("Begin", id="ob-begin", variant="primary")
                yield Button("Why 1000 knobs?", id="ob-why")
                yield Button("Skip setup", id="ob-skip")
                yield Button("Quit", id="ob-quit")

        def refresh_step(self) -> None:
            stats = catalog_stats()
            self._set_static(
                "#ob-splash-qwan-title",
                "qwan.json · about 1,000 knobs, ~20 worth your attention",
            )
            qwan = (
                "qwan.json is the complete typed description of a QWAN project "
                f"({stats['documented_section_total']} sections, about "
                f"{stats['documented_knob_total']} leaf knobs in the published schema; "
                f"the bundled schema snapshot declares {stats['bundled_schema_knobs']}). "
                "It covers identity, model shape, quantization, inference, retrieval, "
                "training, tools, privacy, personality, and more. Onboarding surfaces only the "
                f"{stats['onboarding_knobs']} high-signal knobs; every other knob keeps "
                "its validated default until you need it.\n\n"
                "Why so many? One stable source of truth keeps types, bounds, and "
                "defaults consistent across every command. Simple projects only touch "
                "a few, and nothing is locked in: edit qwan.json or the studio settings later.\n\n"
                "RBNN neural retrieval network: QWAN's local hybrid lexical + dense "
                "retrieval index that chunks, reranks, and cites your corpus. "
                "Instant-train: a short local warm start with LoRA adapters and fast "
                "delta weights so a fresh project becomes runnable quickly."
            )
            self._set_static("#ob-splash-qwan", _esc(qwan))
            lines: list[str] = []
            for link in docs_links():
                lines.append(f"[#62b6ff]{_esc(link.path)}[/]  {_esc(link.description)}")
            lines.append("")
            lines.append("[#c9d5e4]qwan onboarding --why-knobs[/]  ·  [#c9d5e4]qwan onboarding --examples[/]  ·  [#c9d5e4]qwan onboarding --skip[/]")
            self._set_static("#ob-splash-docs", "\n".join(lines))
            state = self.owner.flow.store.state
            if state.completed:
                state_line = "State: onboarding was completed before — this run is a re-run. Use --reset to clear it."
            elif state.skipped:
                state_line = "State: onboarding was previously skipped. You can start again or reset it."
            else:
                state_line = "State: first run. No onboarding profile is saved yet."
            self._set_static("#ob-splash-state", _esc(state_line))

    class ProjectStep(_StepBase):
        """Project identity, template, and handoff options."""

        def compose(self) -> ComposeResult:
            yield Static("PROJECT SETUP", classes="ob-kicker")
            yield Static("Name the project, choose a wizard template, and choose where it lives.", classes="ob-subtitle")
            with Vertical(classes="ob-field"):
                yield Label("Project name (required)")
                yield Input(placeholder="my-local-model", id="ob-name")
            with Vertical(classes="ob-field"):
                yield Label("Target directory (optional; defaults to ./<name>)")
                yield Input(placeholder="path/to/project", id="ob-directory")
            with Vertical(classes="ob-field"):
                yield Label("Template")
                yield Select(
                    [(label, value) for value, label in TEMPLATE_CHOICES],
                    value="chat",
                    allow_blank=False,
                    id="ob-template",
                )
                yield Static(id="ob-template-info", classes="ob-muted")
            with Vertical(classes="ob-field"):
                yield Label("Model identifier (optional; derived from project name)")
                yield Input(placeholder="derived_model_name", id="ob-model-name")
            with Vertical(classes="ob-field"):
                yield Label("Description (optional)")
                yield Input(placeholder="what this project is for", id="ob-description")
            with Vertical(classes="ob-field"):
                yield Label("Dataset path")
                yield Input(placeholder="data/train.bin", id="ob-dataset")
            with Vertical(classes="ob-field"):
                yield Label("Checkpoint path (optional)")
                yield Input(placeholder="out/<name>.ckpt", id="ob-checkpoint")
            yield Checkbox("Include training plan (train block)", value=True, id="ob-include-train")
            yield Checkbox("Initialize git repository", value=False, id="ob-git")
            yield Checkbox("Overwrite generated files in a non-empty directory (--force)", value=False, id="ob-force")
            yield Checkbox("Dry run — validate and show the plan without writing", value=False, id="ob-dry-run")
            with Horizontal(classes="ob-nav"):
                yield Button("Quit", id="ob-quit")
                yield Button("Why 1000 knobs?", id="ob-why")
                yield Button("Back", id="ob-back")
                yield Button("Next", id="ob-next", variant="primary")

        def _set_input(self, selector: str, value: Any) -> None:
            try:
                widget = self.query_one(selector, Input)
            except Exception:
                return
            text = "" if value is None else str(value)
            if widget.value != text:
                widget.value = text

        def refresh_step(self) -> None:
            draft = self.owner.flow.draft
            self._loading = True
            try:
                self._set_input("#ob-name", draft.name)
                self._set_input("#ob-directory", draft.directory)
                self._set_input("#ob-model-name", draft.model_name)
                self._set_input("#ob-description", draft.description)
                self._set_input("#ob-dataset", draft.dataset)
                self._set_input("#ob-checkpoint", draft.checkpoint)
                try:
                    select = self.query_one("#ob-template", Select)
                    if str(select.value) != draft.template:
                        select.value = draft.template
                except Exception:
                    pass
                checks = {
                    "#ob-include-train": draft.include_train,
                    "#ob-git": draft.git,
                    "#ob-force": draft.force,
                    "#ob-dry-run": draft.dry_run,
                }
                for selector, value in checks.items():
                    try:
                        box = self.query_one(selector, Checkbox)
                        if bool(box.value) != bool(value):
                            box.value = bool(value)
                    except Exception:
                        pass
                info = template_info(draft.template)
                dirs = ", ".join(info["directories"])
                self._set_static(
                    "#ob-template-info",
                    _esc(
                        f"{info['title']}: {info['description']}\n"
                        f"Directories created: {dirs}"
                    ),
                )
            finally:
                self._loading = False

        def on_input_changed(self, event: Any) -> None:
            if self._loading:
                return
            widget = getattr(event, "input", None)
            widget_id = getattr(widget, "id", "") or ""
            value = getattr(event, "value", "")
            mapping = {
                "ob-name": "name",
                "ob-directory": "directory",
                "ob-model-name": "model_name",
                "ob-description": "description",
                "ob-dataset": "dataset",
                "ob-checkpoint": "checkpoint",
            }
            key = mapping.get(widget_id)
            if key is None:
                return
            event.stop()
            self.owner.flow.update_draft(**{key: value})

        def on_checkbox_changed(self, event: Any) -> None:
            if self._loading:
                return
            box = getattr(event, "checkbox", None)
            box_id = getattr(box, "id", "") or ""
            mapping = {
                "ob-include-train": "include_train",
                "ob-git": "git",
                "ob-force": "force",
                "ob-dry-run": "dry_run",
            }
            key = mapping.get(box_id)
            if key is None:
                return
            event.stop()
            self.owner.flow.update_draft(**{key: bool(getattr(event, "value", False))})

        def on_select_changed(self, event: Any) -> None:
            if self._loading:
                return
            select = getattr(event, "select", None)
            if getattr(select, "id", "") != "ob-template":
                return
            value = getattr(event, "value", None)
            known = {item[0] for item in TEMPLATE_CHOICES}
            if isinstance(value, str) and value in known:
                event.stop()
                self.owner.flow.update_draft(template=value)

        def on_input_submitted(self, event: Any) -> None:
            if self._loading:
                return
            event.stop()
            self.owner.next_action()

    class PresetStep(_StepBase):
        """Curated preset picker with highlights and detail."""

        def compose(self) -> ComposeResult:
            yield Static("STARTING POINT", classes="ob-kicker")
            yield Static(
                "Pick a preset. It fills the project template and knob draft; "
                "nothing is locked in and every value can be edited later.",
                classes="ob-subtitle",
            )
            with ListView(id="ob-preset-list"):
                for index, preset in enumerate(self.owner.flow.catalog_presets()):
                    badge = f"  [{preset.badge}]" if preset.badge else ""
                    yield ListItem(
                        Static(f"{_esc(preset.name)}[#57e3c2]{_esc(badge)}[/]  {_esc(preset.tagline)}"),
                        id=f"ob-preset-item-{index}",
                    )
            yield Static(id="ob-preset-detail")
            with Horizontal(classes="ob-nav"):
                yield Button("Quit", id="ob-quit")
                yield Button("Why 1000 knobs?", id="ob-why")
                yield Button("Skip knob review", id="ob-skip-knobs")
                yield Button("Back", id="ob-back")
                yield Button("Next", id="ob-next", variant="primary")

        def refresh_step(self) -> None:
            flow = self.owner.flow
            presets = flow.catalog_presets()
            selected_index = 0
            for index, preset in enumerate(presets):
                if preset.id == flow.draft.preset_id:
                    selected_index = index
                    break
            self._loading = True
            try:
                list_view = self.query_one("#ob-preset-list", ListView)
                if list_view.index != selected_index:
                    list_view.index = selected_index
            except Exception:
                pass
            finally:
                self._loading = False
            selected = flow.preset
            lines = [
                f"[bold #57e3c2]{_esc(selected.name)}[/]",
                _esc(selected.description),
                "",
                "[bold #62b6ff]Highlights[/]",
            ]
            for highlight in selected.highlights:
                lines.append(f"  · {_esc(highlight)}")
            lines.extend(
                [
                    "",
                    f"[#9aa9bd]Template:[/] {_esc(selected.template)}    "
                    f"[#9aa9bd]Audience:[/] {_esc(selected.audience)}",
                    f"[#9aa9bd]Knobs carried:[/] {len(selected.knobs)}    "
                    "[#9aa9bd]Next:[/] review them, or skip knob review and keep the preset as-is.",
                ]
            )
            self._set_static("#ob-preset-detail", "\n".join(lines))

        def _select_from_event(self, event: Any) -> None:
            if self._loading:
                return
            list_view = getattr(event, "list_view", None)
            if getattr(list_view, "id", "") != "ob-preset-list":
                return
            item = getattr(event, "item", None)
            item_id = getattr(item, "id", "") or ""
            if not item_id.startswith("ob-preset-item-"):
                return
            try:
                index = int(item_id[len("ob-preset-item-"):])
            except ValueError:
                return
            presets = self.owner.flow.catalog_presets()
            if not (0 <= index < len(presets)):
                return
            preset_id = presets[index].id
            if preset_id == self.owner.flow.draft.preset_id:
                return
            if self.owner.flow.select_preset(preset_id):
                self.owner.set_status(f"Preset selected: {presets[index].name}")
                self.owner.refresh_all()

        def on_list_view_highlighted(self, event: Any) -> None:
            self._select_from_event(event)

        def on_list_view_selected(self, event: Any) -> None:
            event.stop()
            self._select_from_event(event)

    class KnobsStep(_StepBase):
        """Diff-style knob review with a focused value editor."""

        def __init__(self, owner: "OnboardingWorkspace", **kwargs: Any) -> None:
            super().__init__(owner, **kwargs)
            self._paths = owner.flow.knob_paths()
            self.selected_index = 0
            self._load_error = ""

        def compose(self) -> ComposeResult:
            yield Static("REVIEW qwan.json KNOBS", classes="ob-kicker")
            yield Static(
                "Changed values are marked ●. Select a knob to edit it; unchanged rows keep "
                "their schema default. Every reviewed value is written to qwan.json.",
                classes="ob-subtitle",
            )
            yield Static(id="ob-knob-summary", classes="ob-muted")
            with Horizontal(id="ob-knob-body"):
                with ListView(id="ob-knob-list"):
                    for index, path in enumerate(self._paths):
                        yield ListItem(
                            Static("", id=f"ob-knob-label-{index}"),
                            id=f"ob-knob-item-{index}",
                        )
                with VerticalScroll(id="ob-knob-detail-pane"):
                    yield Static(id="ob-knob-detail")
                    yield Input(placeholder="value", id="ob-knob-value")
                    yield Static("", id="ob-knob-error")
                    with Horizontal(classes="ob-row-buttons"):
                        yield Button("Apply", id="ob-knob-apply", variant="primary")
                        yield Button("Toggle", id="ob-knob-toggle")
                        yield Button("Cycle", id="ob-knob-cycle")
                    with Horizontal(classes="ob-row-buttons"):
                        yield Button("Reset to preset", id="ob-knob-reset-preset")
                        yield Button("Reset to schema default", id="ob-knob-reset-default")
            with Horizontal(classes="ob-nav"):
                yield Button("Quit", id="ob-quit")
                yield Button("Why 1000 knobs?", id="ob-why")
                yield Button("Skip knob review", id="ob-skip-knobs")
                yield Button("Back", id="ob-back")
                yield Button("Next — retrieval intro", id="ob-next", variant="primary")

        def selected_path(self) -> str | None:
            flow_paths = self.owner.flow.knob_paths()
            if not flow_paths:
                return None
            self.selected_index = max(0, min(self.selected_index, len(flow_paths) - 1))
            return flow_paths[self.selected_index]

        def _set_error(self, message: str) -> None:
            self._load_error = message
            self._set_static("#ob-knob-error", _esc(message) if message else "")

        def refresh_step(self) -> None:
            flow = self.owner.flow
            changes = {change.path: change for change in flow.knob_changes(include_unchanged=True)}
            changed = len(flow.changed_knobs())
            total = len(self._paths)
            summary = (
                f"Preset: {flow.preset.name}  ·  {changed} changed vs schema default  ·  "
                f"{total} reviewed  ·  about {DOCUMENTED_KNOB_TOTAL} in the full schema"
            )
            self._set_static("#ob-knob-summary", f"[#9aa9bd]{_esc(summary)}[/]")
            for index, path in enumerate(self._paths):
                change = changes.get(path)
                if change is None:
                    label = path
                    marker = "○"
                else:
                    marker = "●" if change.changed else "○"
                    label = f"{change.spec.group}: {change.label} = {change.value_text}"
                style = "[#f6be5c]" if marker == "●" else "[#9aa9bd]"
                try:
                    self.query_one(f"#ob-knob-label-{index}", Static).update(
                        f"{style}{marker} {_esc(label)}[/]"
                    )
                except Exception:
                    pass
            self._loading = True
            try:
                list_view = self.query_one("#ob-knob-list", ListView)
                if list_view.index != self.selected_index:
                    list_view.index = self.selected_index
            except Exception:
                pass
            finally:
                self._loading = False
            self._update_detail()

        def _update_detail(self) -> None:
            path = self.selected_path()
            if path is None:
                self._set_static("#ob-knob-detail", "No preset knobs available.")
                return
            flow = self.owner.flow
            changes = {change.path: change for change in flow.knob_changes(include_unchanged=True)}
            change = changes.get(path)
            if change is None:
                self._set_static("#ob-knob-detail", _esc(path))
                return
            spec = change.spec
            lines = [
                f"[bold #57e3c2]{_esc(change.label)}[/]  [#9aa9bd]({_esc(spec.group)})[/]",
                f"[#62b6ff]{_esc(change.path)}[/]",
                "",
                _esc(spec.description or spec.why),
                "",
                f"[#9aa9bd]Type:[/] {_esc(spec.kind)}    "
                f"[#9aa9bd]Current:[/] [bold #57e3c2]{_esc(change.value_text)}[/]    "
                f"[#9aa9bd]Schema default:[/] {_esc(change.default_text)}",
            ]
            if spec.choices:
                lines.append(
                    "[#9aa9bd]Choices:[/] "
                    + ", ".join(_esc(spec.format_choice(choice)) for choice in spec.choices)
                )
            if spec.minimum is not None or spec.maximum is not None:
                bounds = []
                if spec.minimum is not None:
                    bounds.append(f"min {spec.minimum:g}")
                if spec.maximum is not None:
                    bounds.append(f"max {spec.maximum:g}")
                lines.append("[#9aa9bd]Bounds:[/] " + ", ".join(bounds))
            if spec.why:
                lines.extend(["", _esc(spec.why)])
            self._set_static("#ob-knob-detail", "\n".join(lines))
            self._loading = True
            try:
                input_widget = self.query_one("#ob-knob-value", Input)
                if input_widget.value != change.value_text:
                    input_widget.value = change.value_text
                toggle_btn = self.query_one("#ob-knob-toggle", Button)
                toggle_btn.disabled = not spec.is_bool
                cycle_btn = self.query_one("#ob-knob-cycle", Button)
                cycle_btn.disabled = not spec.is_enum
            except Exception:
                pass
            finally:
                self._loading = False
            self._set_error("")

        def _select_from_event(self, event: Any) -> None:
            if self._loading:
                return
            list_view = getattr(event, "list_view", None)
            if getattr(list_view, "id", "") != "ob-knob-list":
                return
            item = getattr(event, "item", None)
            item_id = getattr(item, "id", "") or ""
            if not item_id.startswith("ob-knob-item-"):
                return
            try:
                index = int(item_id[len("ob-knob-item-"):])
            except ValueError:
                return
            if index == self.selected_index:
                return
            self.selected_index = index
            self._update_detail()

        def on_list_view_highlighted(self, event: Any) -> None:
            self._select_from_event(event)

        def on_list_view_selected(self, event: Any) -> None:
            event.stop()
            self._select_from_event(event)

        def on_input_submitted(self, event: Any) -> None:
            if self._loading:
                return
            event.stop()
            self.apply_input()

        def apply_input(self) -> None:
            path = self.selected_path()
            if path is None:
                return
            try:
                raw = self.query_one("#ob-knob-value", Input).value
            except Exception:
                return
            try:
                value = self.owner.flow.set_knob(path, raw)
            except KnobValidationError as exc:
                message = "; ".join(exc.errors)
                self._set_error(message)
                self.owner.set_status(f"Invalid value: {message}", "error")
                return
            self._set_error("")
            self.owner.set_status(f"Updated {path} = {self.owner.flow.knob_specs[path].format_value(value)}")
            self.owner.refresh_all()

        def toggle_selected(self) -> None:
            path = self.selected_path()
            if path is None:
                return
            try:
                value = self.owner.flow.toggle_knob(path)
            except KnobValidationError as exc:
                self._set_error("; ".join(exc.errors))
                self.owner.set_status("; ".join(exc.errors), "error")
                return
            self._set_error("")
            self.owner.set_status(f"Toggled {path} → {'true' if value else 'false'}")
            self.owner.refresh_all()

        def cycle_selected(self) -> None:
            path = self.selected_path()
            if path is None:
                return
            try:
                value = self.owner.flow.cycle_knob(path)
            except KnobValidationError as exc:
                self._set_error("; ".join(exc.errors))
                self.owner.set_status("; ".join(exc.errors), "error")
                return
            self._set_error("")
            self.owner.set_status(f"Cycled {path} → {value}")
            self.owner.refresh_all()

        def reset_selected(self, *, to_preset: bool = False) -> None:
            path = self.selected_path()
            if path is None:
                return
            try:
                value = self.owner.flow.reset_knob(path, to_preset=to_preset)
            except KnobValidationError as exc:
                self._set_error("; ".join(exc.errors))
                self.owner.set_status("; ".join(exc.errors), "error")
                return
            self._set_error("")
            label = "preset" if to_preset else "schema default"
            self.owner.set_status(f"Reset {path} to {label}: {value}")
            self.owner.refresh_all()

    class RetrievalStep(_StepBase):
        """RBNN neural retrieval network + instant-train intro and choices."""

        def compose(self) -> ComposeResult:
            yield Static("RBNN + INSTANT-TRAIN", classes="ob-kicker")
            yield Static(
                "The last two decisions before your project is created. Every choice is "
                "optional, skipping never blocks creation, and everything can be changed "
                "later in qwan.json or Studio.",
                classes="ob-subtitle",
            )
            yield Static(id="ob-retrieval-summary", classes="ob-body")
            with Vertical(classes="ob-field"):
                yield Label("Corpus directory (relative to project root)")
                yield Input(placeholder="corpus", id="ob-corpus-path")
            yield Static(id="ob-retrieval-info", classes="ob-body")
            with Horizontal(classes="ob-row-buttons"):
                yield Button("Cycle retrieval mode", id="ob-retrieval-mode")
                yield Button("Cycle backend", id="ob-retrieval-backend")
                yield Button("Toggle instant-train", id="ob-retrieval-instant")
            with Horizontal(classes="ob-nav"):
                yield Button("Quit", id="ob-quit")
                yield Button("Skip with defaults", id="ob-skip-retrieval")
                yield Button("Back", id="ob-back")
                yield Button("Next — create project", id="ob-next", variant="primary")

        def refresh_step(self) -> None:
            flow = self.owner.flow
            draft = flow.draft
            mode = draft.effective_retrieval_mode()
            enabled = mode != "off"
            info = template_info(draft.template)
            lines = [
                f"[#9aa9bd]Template:[/] {_esc(draft.template)} — {_esc(info['title'])}",
                f"[#9aa9bd]Retrieval network:[/] "
                + (
                    f"[bold #57e3c2]RBNN · {_esc(mode)}[/]"
                    if enabled
                    else "[#f6be5c]off[/]"
                ),
                f"[#9aa9bd]Index backend:[/] {_esc(draft.retrieval_backend or 'builtin')}",
                f"[#9aa9bd]Corpus path:[/] {_esc(draft.corpus_path or 'corpus')}",
                f"[#9aa9bd]Instant-train:[/] "
                + (
                    "[bold #57e3c2]on[/] · 1 epoch · max 64 steps · LoRA + fast deltas"
                    if draft.instant_train
                    else "[#9aa9bd]off[/] · full training defaults"
                ),
            ]
            self._set_static("#ob-retrieval-summary", "\n".join(lines))
            try:
                input_widget = self.query_one("#ob-corpus-path", Input)
                if input_widget.value != draft.corpus_path:
                    self._loading = True
                    try:
                        input_widget.value = draft.corpus_path
                    finally:
                        self._loading = False
            except Exception:
                pass
            blocks: list[str] = []
            for section in retrieval_intro():
                blocks.append(f"[bold #62b6ff]{_esc(section.heading)}[/]")
                blocks.append(_esc(section.body))
                if section.example:
                    for line in section.example.splitlines():
                        blocks.append(f"[#c9d5e4]  │ {_esc(line)}[/]")
                blocks.append("")
            self._set_static("#ob-retrieval-info", "\n".join(blocks).rstrip())

        def on_input_changed(self, event: Any) -> None:
            if self._loading:
                return
            widget = getattr(event, "input", None)
            if getattr(widget, "id", "") != "ob-corpus-path":
                return
            event.stop()
            self.owner.flow.set_retrieval(corpus_path=getattr(event, "value", ""))

    class ReadyStep(_StepBase):
        """Summary, created files, and quick actions after creation."""

        def __init__(self, owner: "OnboardingWorkspace", **kwargs: Any) -> None:
            super().__init__(owner, **kwargs)
            self.selected_action = 0
            self._action_signature = ""

        def compose(self) -> ComposeResult:
            yield Static("READY TO GO", classes="ob-kicker")
            yield Static(id="ob-ready-body", classes="ob-body")
            yield Static("Quick actions", classes="ob-section-title")
            yield ListView(id="ob-action-list")
            with Horizontal(classes="ob-nav"):
                yield Button("Quit", id="ob-quit")
                yield Button("Re-run / reset", id="ob-rerun")
                yield Button("Back", id="ob-back")
                yield Button("Copy selected", id="ob-copy-selected")
                yield Button("Copy primary", id="ob-copy-primary", variant="primary")
                yield Button("Finish", id="ob-finish", variant="success")

        def actions(self) -> list[Any]:
            flow = self.owner.flow
            if flow.result is not None and flow.result.next_steps:
                return list(flow.result.next_steps)
            if flow.outcome is not None:
                return flow.build_next_steps(flow.outcome)
            return []

        def refresh_step(self) -> None:
            flow = self.owner.flow
            outcome = flow.outcome
            result = flow.result
            if outcome is None:
                body = "[bold #f6be5c]Project has not been created yet.[/]\nReturn to the retrieval intro and choose Next."
            elif not outcome.ok:
                lines = [
                    "[bold #ff6f7f]Project creation failed[/]",
                    "Fix these issues and try again:",
                ]
                for error in outcome.errors:
                    lines.append(f"  ! {_esc(error)}")
                lines.extend(["", "Back returns to the retrieval intro; your draft is preserved."])
                body = "\n".join(lines)
            else:
                title = "Dry run complete" if outcome.dry_run else "Project ready"
                title_style = "#f6be5c" if outcome.dry_run else "#47df9a"
                profile = result.profile if result is not None else flow.build_profile(outcome)
                lines = [
                    f"[bold {title_style}]{title}[/]",
                    (
                        "Nothing was written and onboarding state was not marked complete."
                        if outcome.dry_run
                        else "Scaffold and qwan.json are in place; profile state is saved. "
                        "Use Re-run / reset to start over."
                    ),
                    "",
                    f"[#9aa9bd]Project:[/] {_esc(profile.project_name)}",
                    f"[#9aa9bd]Directory:[/] {_esc(outcome.directory)}",
                    f"[#9aa9bd]Template:[/] {_esc(profile.template)}",
                    f"[#9aa9bd]Preset:[/] {_esc(profile.preset_name or flow.preset.name)} ({_esc(profile.preset_id)})",
                    f"[#9aa9bd]Retrieval:[/] "
                    + (
                        f"RBNN · {_esc(profile.retrieval_mode)}"
                        if profile.retrieval_enabled and profile.retrieval_mode != "off"
                        else "off"
                    ),
                    f"[#9aa9bd]Instant-train:[/] {'on' if profile.instant_train else 'off'}",
                    f"[#9aa9bd]Knob changes:[/] {flow.changed_count()} changed"
                    + (" · knob review skipped" if profile.skipped_review else ""),
                    f"[#9aa9bd]qwan.json:[/] {_esc(flow.qwan_json_path or '(dry run: not written)')}",
                    f"[#9aa9bd]Created by:[/] {_esc(outcome.adapter)}",
                    f"[#9aa9bd]Files:[/] {len(outcome.files)} planned/written",
                    f"[#9aa9bd]Git:[/] {_esc(outcome.git_status)} {_esc(outcome.git_message)}",
                ]
                if outcome.files:
                    lines.extend(["", "[bold #62b6ff]Files[/]"])
                    for item in outcome.files:
                        lines.append(
                            f"  {_esc(item.get('action', 'create')):<9} "
                            f"{_esc(item.get('path', ''))} ({_esc(item.get('size', '0'))} B)"
                        )
                if outcome.warnings:
                    lines.append("")
                    for warning in outcome.warnings:
                        lines.append(f"[#f6be5c]warning: {_esc(warning)}[/]")
                if result is not None and result.messages:
                    lines.append("")
                    for message in result.messages:
                        lines.append(_esc(message))
                body = "\n".join(lines)
            self._set_static("#ob-ready-body", body)
            self._rebuild_actions()

        def _rebuild_actions(self) -> None:
            actions = self.actions()
            signature = "|".join(
                f"{getattr(action, 'id', '')}:{getattr(action, 'command', '')}" for action in actions
            )
            if signature == self._action_signature:
                return
            self._action_signature = signature
            try:
                list_view = self.query_one("#ob-action-list", ListView)
            except Exception:
                return
            self._loading = True
            try:
                list_view.clear()
                self.selected_action = 0
                if not actions:
                    list_view.append(
                        ListItem(
                            Static("[#9aa9bd](No quick actions for this state.)[/]"),
                            id="ob-action-empty",
                        )
                    )
                    list_view.index = 0
                else:
                    for index, action in enumerate(actions):
                        marker = "▸" if action.primary else "·"
                        style = "#57e3c2" if action.primary else "#9aa9bd"
                        label = (
                            f"[{style}]{marker}[/] [bold]{_esc(action.label)}[/]\n"
                            f"    [#c9d5e4]{_esc(action.command)}[/]"
                        )
                        if action.detail:
                            label += f"\n    [#9aa9bd]{_esc(action.detail)}[/]"
                        list_view.append(ListItem(Static(label), id=f"ob-action-{index}"))
                    list_view.index = 0
            except Exception:
                pass
            finally:
                self._loading = False

        def _select_from_event(self, event: Any) -> None:
            if self._loading:
                return
            list_view = getattr(event, "list_view", None)
            if getattr(list_view, "id", "") != "ob-action-list":
                return
            item = getattr(event, "item", None)
            item_id = getattr(item, "id", "") or ""
            if not item_id.startswith("ob-action-"):
                return
            try:
                index = int(item_id[len("ob-action-"):])
            except ValueError:
                return
            self.selected_action = index

        def on_list_view_highlighted(self, event: Any) -> None:
            self._select_from_event(event)

        def on_list_view_selected(self, event: Any) -> None:
            event.stop()
            self._select_from_event(event)

        def selected(self) -> Any | None:
            actions = self.actions()
            if not actions:
                return None
            index = max(0, min(self.selected_action, len(actions) - 1))
            return actions[index]

        def primary(self) -> Any | None:
            actions = self.actions()
            for action in actions:
                if action.primary:
                    return action
            return actions[0] if actions else None

    STEP_WIDGETS: dict[str, type] = {
        "splash": SplashStep,
        "project": ProjectStep,
        "preset": PresetStep,
        "knobs": KnobsStep,
        "retrieval": RetrievalStep,
        "ready": ReadyStep,
    }

    # -----------------------------------------------------------------------
    # Help modal
    # -----------------------------------------------------------------------
    class WhyKnobsScreen(ModalScreen[Optional[str]]):
        """Modal explainer for the ~1000-knob qwan.json schema."""

        DEFAULT_CSS = ONBOARDING_CSS
        BINDINGS = [Binding("escape", "close", "Close", show=False)]

        def __init__(self, flow: OnboardingFlow, owner: Optional["OnboardingWorkspace"] = None) -> None:
            super().__init__()
            self.flow = flow
            self.owner = owner

        def compose(self) -> ComposeResult:
            stats = catalog_stats()
            with Vertical(id="ob-why-screen"):
                yield Static("Why 1000 knobs? · qwan.json explained", id="ob-why-title")
                with VerticalScroll(id="ob-why-scroll"):
                    lead = (
                        f"qwan.json documents about {stats['documented_knob_total']} typed knobs across "
                        f"{stats['documented_section_total']} sections. The bundled schema snapshot "
                        f"declares {stats['bundled_schema_knobs']} leaf knobs across "
                        f"{stats['bundled_schema_sections']} sections. Onboarding surfaces "
                        f"{stats['onboarding_knobs']} that shape your project today."
                    )
                    blocks = [f"[#e8eef6]{_esc(lead)}[/]"]
                    for section in why_1000_knobs():
                        blocks.append("")
                        blocks.append(f"[bold #62b6ff]{_esc(section.heading)}[/]")
                        blocks.append(_esc(section.body))
                        if section.example:
                            for line in section.example.splitlines():
                                blocks.append(f"[#c9d5e4]  │ {_esc(line)}[/]")
                    blocks.extend(["", "[bold #62b6ff]Docs[/]"])
                    for link in docs_links():
                        blocks.append(
                            f"  [#62b6ff]{_esc(link.path)}[/]  {_esc(link.description)}"
                        )
                    blocks.extend(["", "[bold #62b6ff]Example qwan.json (selected preset)[/]"])
                    for line in self.flow.qwan_json_example().splitlines():
                        blocks.append(f"[#c9d5e4]  {_esc(line)}[/]")
                    blocks.extend(
                        [
                            "",
                            "[#9aa9bd]Skip options: use Skip setup here, skip knob review from the "
                            "preset/knobs screen, skip retrieval with defaults, or run "
                            "qwan onboarding --skip later. Skipping never blocks project creation.[/]",
                        ]
                    )
                    yield Static("\n".join(blocks), id="ob-why-body")
                with Horizontal(id="ob-why-nav"):
                    yield Button("Close", id="ob-why-close", variant="primary")
                    yield Button("Skip setup", id="ob-why-skip")

        def on_button_pressed(self, event: Button.Pressed) -> None:
            button_id = event.button.id or ""
            if button_id == "ob-why-skip":
                event.stop()
                self.dismiss("skip")
            elif button_id == "ob-why-close":
                event.stop()
                self.dismiss(None)

        def action_close(self) -> None:
            self.dismiss(None)

    # -----------------------------------------------------------------------
    # Embeddable workspace / view
    # -----------------------------------------------------------------------
    class OnboardingWorkspace(Vertical):
        """Reusable onboarding stage that can run standalone or inside studio."""

        DEFAULT_CSS = ONBOARDING_CSS
        BINDINGS = [
            Binding("escape", "back", "Back", show=False),
            Binding("f1", "why", "Why 1000 knobs", show=False),
            Binding("ctrl+q", "quit", "Quit", show=False),
        ]

        def __init__(
            self,
            flow: Optional[OnboardingFlow] = None,
            *,
            context: Any = None,
            standalone: bool = False,
            workspace: str | Path | None = None,
            store: Optional[OnboardingStore] = None,
            adapter: Any = None,
            cwd: str | Path | None = None,
            env: Optional[Mapping[str, str]] = None,
            preset_id: Optional[str] = None,
            knob_overrides: Optional[Mapping[str, Any]] = None,
            initial_draft: Any = None,
            **kwargs: Any,
        ) -> None:
            kwargs.setdefault("id", "ob-workspace")
            super().__init__(**kwargs)
            self.context = context
            self.standalone = standalone
            if flow is None:
                context_workspace = None
                if context is not None:
                    context_workspace = (
                        context.get("workspace")
                        if isinstance(context, Mapping)
                        else getattr(context, "workspace", None)
                    )
                resolved_cwd = cwd or workspace or context_workspace or Path.cwd()
                if store is None:
                    env_map = env if env is not None else os.environ
                    store = OnboardingStore(OnboardingPaths.discover(env=env_map))
                flow = OnboardingFlow(
                    store=store,
                    adapter=adapter,
                    cwd=resolved_cwd,
                    env=env,
                    initial_draft=initial_draft,
                    preset_id=preset_id,
                    knob_overrides=knob_overrides,
                )
            self.flow = flow
            self._mounted = False
            self._last_step_id = ""
            self._status_message = ""
            self._status_tone = "info"
            self._reported_outcome: Any = None
            self._why_open = False

        # -- composition -------------------------------------------------
        def compose(self) -> ComposeResult:
            with Horizontal(id="ob-topbar"):
                yield Static("QWAN STUDIO", id="ob-brand")
                yield Static("", id="ob-rail")
                yield Static("", id="ob-progress")
            with Vertical(id="ob-step-host"):
                yield SplashStep(self, id="ob-step-splash")
                yield ProjectStep(self, id="ob-step-project")
                yield PresetStep(self, id="ob-step-preset")
                yield KnobsStep(self, id="ob-step-knobs")
                yield RetrievalStep(self, id="ob-step-retrieval")
                yield ReadyStep(self, id="ob-step-ready")
            yield Static("", id="ob-errors")
            yield Static("", id="ob-status-bar")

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
            palette = resolve_palette(theme=theme, env=self.flow.env)
            try:
                self.styles.background = palette.canvas
                self.styles.color = palette.text_primary
            except Exception:
                pass
            for selector, attr in (
                ("#ob-topbar", "surface"),
                ("#ob-errors", "canvas"),
                ("#ob-status-bar", "canvas_alt"),
            ):
                try:
                    self.query_one(selector).styles.background = palette.style(attr)
                except Exception:
                    pass

        def step_widget(self, step_id: Optional[str] = None) -> Any:
            step_id = step_id or self.flow.step_id
            cls = STEP_WIDGETS.get(step_id)
            if cls is None:
                return None
            try:
                return self.query_one(f"#ob-step-{step_id}", cls)
            except Exception:
                return None

        # -- chrome ------------------------------------------------------
        def _default_hint(self, step_id: str) -> str:
            hints = {
                "splash": "Enter / Begin to start  ·  F1 Why 1000 knobs  ·  Skip setup  ·  Esc / Ctrl+Q quit",
                "project": "Enter or Next validates  ·  Back returns  ·  F1 Why 1000 knobs  ·  Ctrl+Q quit",
                "preset": "↑/↓ choose preset  ·  Next continues  ·  Skip knob review  ·  F1 help  ·  Back",
                "knobs": "↑/↓ choose knob  ·  Enter/Apply edits  ·  Toggle / Cycle / Reset  ·  Next → retrieval  ·  Skip review",
                "retrieval": "R cycle mode  ·  B cycle backend  ·  I toggle instant-train  ·  Enter creates  ·  S skip defaults",
                "ready": "↑/↓ choose quick action  ·  Copy primary / selected  ·  Back  ·  Re-run / reset  ·  Finish",
            }
            return hints.get(step_id, "")

        def _update_status(self) -> None:
            flow = self.flow
            if self._status_message:
                style = {
                    "error": "bold #ff6f7f",
                    "warning": "bold #f6be5c",
                    "success": "bold #47df9a",
                }.get(self._status_tone, "#9aa9bd")
                text = f"[{style}]{_esc(self._status_message)}[/]"
            else:
                text = f"[#9aa9bd]{_esc(self._default_hint(flow.step_id))}[/]"
            try:
                self.query_one("#ob-status-bar", Static).update(text)
            except Exception:
                pass

        def _update_chrome(self) -> None:
            flow = self.flow
            try:
                rail_parts: list[str] = []
                for item in flow.progress_items():
                    title = _esc(item["title"])
                    if item["status"] == "current":
                        rail_parts.append(f"[bold #57e3c2]◉ {title}[/]")
                    elif item["status"] == "done":
                        rail_parts.append(f"[#47df9a]● {title}[/]")
                    elif item["status"] == "visited":
                        rail_parts.append(f"[#9aa9bd]○ {title}[/]")
                    else:
                        rail_parts.append(f"[#6f7f94]○ {title}[/]")
                self.query_one("#ob-rail", Static).update(
                    "[#2a394a] ── [/]".join(rail_parts)
                )
                self.query_one("#ob-progress", Static).update(
                    _esc(f"Step {flow.step_index + 1} of {flow.total_steps}")
                )
            except Exception:
                pass
            try:
                errors_bar = self.query_one("#ob-errors", Static)
                if flow.errors:
                    lines = ["[bold #ff6f7f]Fix before continuing[/]"]
                    for error in flow.errors:
                        lines.append(f"  ! {_esc(error)}")
                    errors_bar.update("\n".join(lines))
                    errors_bar.display = True
                else:
                    errors_bar.update("")
                    errors_bar.display = False
            except Exception:
                pass
            self._update_status()

        def set_status(self, message: str, tone: str = "info") -> None:
            self._status_message = message
            self._status_tone = tone
            self._update_status()

        def refresh_all(self) -> None:
            if not self._mounted:
                return
            flow = self.flow
            step_id = flow.step_id
            changed = step_id != self._last_step_id
            if changed:
                self._status_message = ""
            for sid in FLOW_STEPS:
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
                "splash": "#ob-begin",
                "project": "#ob-name",
                "preset": "#ob-preset-list",
                "knobs": "#ob-knob-list",
                "retrieval": "#ob-corpus-path",
                "ready": "#ob-action-list",
            }
            selector = selectors.get(step_id)
            if not selector:
                return
            try:
                self.query_one(selector).focus()
            except Exception:
                pass

        # -- actions -----------------------------------------------------
        def _report_completion(self) -> None:
            outcome = self.flow.outcome
            if outcome is None or not outcome.ok or outcome.dry_run:
                return
            if self._reported_outcome is outcome:
                return
            self._reported_outcome = outcome
            context = self.context
            if context is None:
                return
            profile = self.flow.result.profile if self.flow.result is not None else self.flow.build_profile(outcome)
            for method, args, kwargs in (
                ("set_status", ("Onboarding complete — project ready", "success"), {}),
                (
                    "add_recent",
                    (outcome.directory,),
                    {"title": profile.project_name or "QWAN project", "kind": "workspace"},
                ),
            ):
                fn = context.get(method) if isinstance(context, Mapping) else getattr(context, method, None)
                if callable(fn):
                    try:
                        fn(*args, **kwargs)
                    except Exception:
                        pass

        def next_action(self) -> bool:
            flow = self.flow
            previous = flow.step_id
            if flow.step_id == "ready":
                self.finish_action()
                return True
            ok = flow.next_step()
            if not ok:
                message = flow.errors[0] if flow.errors else "Fix the errors before continuing."
                self._status_message = ""
                self._status_tone = "error"
                if len(flow.errors) > 1:
                    message = f"{message} (+{len(flow.errors) - 1} more)"
                self.set_status(message, "error")
                self.refresh_all()
                return False
            if flow.step_id == "ready":
                self._report_completion()
            if previous != flow.step_id:
                self._status_message = ""
            self.refresh_all()
            return True

        def begin_action(self) -> None:
            self.next_action()

        def back_action(self) -> None:
            flow = self.flow
            if flow.can_back and flow.back_step():
                self._status_message = ""
                self.refresh_all()
            else:
                self.set_status("Already at the first screen (or project already created).", "warning")

        def skip_setup_action(self) -> None:
            self.flow.skip_onboarding(reason="skipped from interactive onboarding")
            if self.context is not None:
                notify = getattr(self.context, "notify", None)
                if callable(notify):
                    try:
                        notify("Onboarding skipped; you can re-run it any time.", "info")
                    except Exception:
                        pass
            if self.standalone:
                self.request_quit()
                return
            self._status_message = ""
            self.refresh_all()
            self.set_status("Onboarding skipped. Re-run any time with --rerun or reset with --reset.", "warning")

        def skip_knob_review_action(self) -> None:
            flow = self.flow
            previous = flow.step_id
            ok = flow.skip_knob_review()
            if not ok:
                message = flow.errors[0] if flow.errors else "Fix the errors before continuing."
                self._status_message = ""
                self.set_status(message, "error")
                self.refresh_all()
                return
            if flow.step_id == "ready":
                self._report_completion()
            if previous != flow.step_id:
                self._status_message = ""
                self.refresh_all()
                self.set_status(
                    "Knob review skipped — preset kept intact. Choose RBNN retrieval + instant-train or skip.",
                    "info",
                )
                return
            self.refresh_all()

        def skip_retrieval_action(self) -> None:
            flow = self.flow
            previous = flow.step_id
            ok = flow.skip_retrieval()
            if not ok:
                message = flow.errors[0] if flow.errors else "Fix the errors before continuing."
                self._status_message = ""
                self.set_status(message, "error")
                self.refresh_all()
                return
            if flow.step_id == "ready":
                self._report_completion()
            if previous != flow.step_id:
                self._status_message = ""
            self.refresh_all()

        def cycle_retrieval_mode_action(self) -> None:
            flow = self.flow
            current = flow.draft.effective_retrieval_mode()
            try:
                index = RETRIEVAL_MODES.index(current)
            except ValueError:
                index = 0
            mode = RETRIEVAL_MODES[(index + 1) % len(RETRIEVAL_MODES)]
            flow.set_retrieval(
                retrieval_enabled=mode != "off",
                retrieval_mode=mode,
            )
            flow.clear_errors()
            self.set_status(f"Retrieval mode: {mode}")
            self.refresh_all()

        def cycle_retrieval_backend_action(self) -> None:
            flow = self.flow
            current = flow.draft.retrieval_backend or "builtin"
            try:
                index = RETRIEVAL_BACKENDS.index(current)
            except ValueError:
                index = 0
            backend = RETRIEVAL_BACKENDS[(index + 1) % len(RETRIEVAL_BACKENDS)]
            flow.set_retrieval(retrieval_backend=backend)
            flow.clear_errors()
            self.set_status(f"Retrieval backend: {backend}")
            self.refresh_all()

        def toggle_instant_train_action(self) -> None:
            flow = self.flow
            enabled = not bool(flow.draft.instant_train)
            flow.set_retrieval(instant_train=enabled)
            flow.clear_errors()
            self.set_status(f"Instant-train {'on' if enabled else 'off'}")
            self.refresh_all()

        def reset_and_rerun_action(self) -> None:
            self.flow.reset_onboarding()
            self._reported_outcome = None
            self._status_message = ""
            self.refresh_all()
            self.set_status("Onboarding state reset. Starting a fresh run.", "info")

        def finish_action(self) -> None:
            if self.standalone:
                self.request_quit()
                return
            context = self.context
            if context is not None:
                set_status = getattr(context, "set_status", None)
                if callable(set_status):
                    try:
                        set_status("Onboarding complete", "success")
                    except Exception:
                        pass
                notify = getattr(context, "notify", None)
                if callable(notify):
                    try:
                        notify("Onboarding complete", "success")
                    except Exception:
                        pass
            self.set_status("Onboarding complete.", "success")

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
            self.set_status(f"{text}", "info")

        def copy_primary_action(self) -> None:
            ready = self.step_widget("ready")
            if ready is None:
                return
            action = ready.primary()
            if action is None:
                self.set_status("No quick action to copy yet.", "warning")
                return
            self.copy_text(action.command, "primary action")

        def copy_selected_action(self) -> None:
            ready = self.step_widget("ready")
            if ready is None:
                return
            action = ready.selected()
            if action is None:
                self.set_status("No quick action selected.", "warning")
                return
            self.copy_text(action.command, "selected action")

        def ask_why(self) -> None:
            try:
                self.flow.store.mark_seen_why()
            except Exception:
                pass
            if self._why_open:
                return
            try:
                screen = WhyKnobsScreen(self.flow, self)
                self._why_open = True
                self.app.push_screen(screen, callback=self._why_closed)
            except Exception as exc:
                self._why_open = False
                self.set_status(f"Could not open help: {exc}", "error")

        def _why_closed(self, result: Any = None) -> None:
            self._why_open = False
            if result == "skip":
                self.skip_setup_action()
                return
            self.refresh_all()

        def action_back(self) -> None:
            self.back_action()

        def action_why(self) -> None:
            self.ask_why()

        def action_quit(self) -> None:
            if self.flow.step_id == "ready":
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
            step = self.flow.step_id
            if key in ("question_mark", "?"):
                event.stop()
                event.prevent_default()
                self.ask_why()
                return
            if key == "s":
                if step == "splash":
                    event.stop()
                    event.prevent_default()
                    self.skip_setup_action()
                elif step in ("preset", "knobs"):
                    event.stop()
                    event.prevent_default()
                    self.skip_knob_review_action()
                elif step == "retrieval":
                    event.stop()
                    event.prevent_default()
                    self.skip_retrieval_action()
                return
            if step == "retrieval":
                if key == "r":
                    event.stop()
                    event.prevent_default()
                    self.cycle_retrieval_mode_action()
                elif key == "b":
                    event.stop()
                    event.prevent_default()
                    self.cycle_retrieval_backend_action()
                elif key == "i":
                    event.stop()
                    event.prevent_default()
                    self.toggle_instant_train_action()
                return
            if step == "ready":
                if key == "c":
                    event.stop()
                    event.prevent_default()
                    self.copy_primary_action()
                elif key == "r":
                    event.stop()
                    event.prevent_default()
                    self.reset_and_rerun_action()
                elif key == "q":
                    event.stop()
                    event.prevent_default()
                    self.finish_action()
                return
            if key == "q":
                event.stop()
                event.prevent_default()
                self.request_quit()

        def on_button_pressed(self, event: Button.Pressed) -> None:
            button_id = event.button.id or ""
            if not button_id.startswith("ob-"):
                return
            event.stop()
            if button_id in ("ob-begin", "ob-next"):
                self.begin_action() if button_id == "ob-begin" else self.next_action()
            elif button_id == "ob-back":
                self.back_action()
            elif button_id == "ob-why":
                self.ask_why()
            elif button_id == "ob-skip":
                self.skip_setup_action()
            elif button_id == "ob-skip-knobs":
                self.skip_knob_review_action()
            elif button_id == "ob-skip-retrieval":
                self.skip_retrieval_action()
            elif button_id == "ob-retrieval-mode":
                self.cycle_retrieval_mode_action()
            elif button_id == "ob-retrieval-backend":
                self.cycle_retrieval_backend_action()
            elif button_id == "ob-retrieval-instant":
                self.toggle_instant_train_action()
            elif button_id == "ob-quit":
                self.action_quit()
            elif button_id == "ob-finish":
                self.finish_action()
            elif button_id == "ob-rerun":
                self.reset_and_rerun_action()
            elif button_id == "ob-copy-primary":
                self.copy_primary_action()
            elif button_id == "ob-copy-selected":
                self.copy_selected_action()
            elif button_id.startswith("ob-knob-"):
                step = self.step_widget("knobs")
                if step is None:
                    return
                if button_id == "ob-knob-apply":
                    step.apply_input()
                elif button_id == "ob-knob-toggle":
                    step.toggle_selected()
                elif button_id == "ob-knob-cycle":
                    step.cycle_selected()
                elif button_id == "ob-knob-reset-preset":
                    step.reset_selected(to_preset=True)
                elif button_id == "ob-knob-reset-default":
                    step.reset_selected(to_preset=False)

    class OnboardingView(OnboardingWorkspace):
        """Embeddable studio view alias (the optional loader contract)."""

    StudioView = OnboardingView
    studio_view = OnboardingView

    # -----------------------------------------------------------------------
    # Full-screen shell and standalone app
    # -----------------------------------------------------------------------
    class OnboardingScreen(Screen):
        """Full-screen reusable onboarding screen."""

        DEFAULT_CSS = ONBOARDING_CSS

        def __init__(
            self,
            flow: Optional[OnboardingFlow] = None,
            *,
            context: Any = None,
            standalone: bool = False,
            **workspace_kwargs: Any,
        ) -> None:
            super().__init__()
            self.flow = flow
            self.context = context
            self.standalone = standalone
            self.workspace_kwargs = workspace_kwargs

        def compose(self) -> ComposeResult:
            yield OnboardingWorkspace(
                self.flow,
                context=self.context,
                standalone=self.standalone,
                **self.workspace_kwargs,
            )

        def workspace(self) -> Optional[OnboardingWorkspace]:
            try:
                return self.query_one(OnboardingWorkspace)
            except Exception:
                return None

    class OnboardingApp(App[Any]):
        """Standalone Textual application for first-run onboarding."""

        TITLE = "QWAN Studio Onboarding"
        CSS = ONBOARDING_CSS

        def __init__(
            self,
            flow: Optional[OnboardingFlow] = None,
            *,
            workspace: Optional[str | Path] = None,
            store: Optional[OnboardingStore] = None,
            adapter: Any = None,
            cwd: Optional[str | Path] = None,
            env: Optional[Mapping[str, str]] = None,
            preset_id: Optional[str] = None,
            knob_overrides: Optional[Mapping[str, Any]] = None,
            initial_draft: Any = None,
        ) -> None:
            super().__init__()
            if flow is None:
                if store is None:
                    env_map = env if env is not None else os.environ
                    store = OnboardingStore(OnboardingPaths.discover(env=env_map))
                flow = OnboardingFlow(
                    store=store,
                    adapter=adapter,
                    cwd=cwd or workspace or Path.cwd(),
                    env=env,
                    initial_draft=initial_draft,
                    preset_id=preset_id,
                    knob_overrides=knob_overrides,
                )
            self.flow = flow
            self.result = None

        def compose(self) -> ComposeResult:
            yield OnboardingScreen(self.flow, standalone=True)

        def on_unmount(self) -> None:
            if self.flow.result is not None:
                self.result = self.flow.result
            elif self.flow.cancelled:
                self.result = self.flow.cancel()

    # -----------------------------------------------------------------------
    # Factories consumed by qwan studio's optional view loader
    # -----------------------------------------------------------------------
    def create_view(
        context: Any = None,
        flow: Optional[OnboardingFlow] = None,
        **kwargs: Any,
    ) -> OnboardingView:
        """Create the embeddable studio view for an optional tab module."""

        return OnboardingView(flow, context=context, standalone=False, **kwargs)

    def build_view(
        context: Any = None,
        flow: Optional[OnboardingFlow] = None,
        **kwargs: Any,
    ) -> OnboardingView:
        return create_view(context, flow=flow, **kwargs)

    def make_view(
        context: Any = None,
        flow: Optional[OnboardingFlow] = None,
        **kwargs: Any,
    ) -> OnboardingView:
        return create_view(context, flow=flow, **kwargs)

    def create_studio_view(
        context: Any = None,
        flow: Optional[OnboardingFlow] = None,
        **kwargs: Any,
    ) -> OnboardingView:
        return create_view(context, flow=flow, **kwargs)

    def mount(host: Any, context: Any = None, **kwargs: Any) -> OnboardingView:
        """Return a widget for the studio view loader to mount into ``host``."""

        return OnboardingView(context=context, standalone=False, **kwargs)

    onboarding_view = OnboardingView

else:  # pragma: no cover - Textual unavailable

    def _missing(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError(
            "Textual is required for the interactive onboarding UI; "
            "use studio.onboarding.render or `qwan onboarding --plain` instead."
        )

    create_view = _missing
    build_view = _missing
    make_view = _missing
    create_studio_view = _missing
    mount = _missing
    OnboardingWorkspace = None  # type: ignore[assignment,misc]
    OnboardingView = None  # type: ignore[assignment,misc]
    StudioView = None  # type: ignore[assignment,misc]
    OnboardingScreen = None  # type: ignore[assignment,misc]
    OnboardingApp = None  # type: ignore[assignment,misc]
    WhyKnobsScreen = None  # type: ignore[assignment,misc]
    SplashStep = ProjectStep = PresetStep = KnobsStep = RetrievalStep = ReadyStep = None  # type: ignore[assignment,misc]
    onboarding_view = None  # type: ignore[assignment,misc]
    studio_view = None  # type: ignore[assignment,misc]


def show_plain(
    flow: OnboardingFlow,
    *,
    screen: Optional[str] = None,
    stream: Any = None,
) -> None:
    """Write one plain screen to ``stream`` (default stdout)."""

    import sys

    out = stream if stream is not None else sys.stdout
    out.write(render_plain(flow, screen, WIDTH))


def show_screen(
    flow: OnboardingFlow,
    *,
    screen: Optional[str] = None,
    plain: bool = False,
    stream: Any = None,
    width: int = WIDTH,
    palette: Any = None,
) -> None:
    """Print one screen using Rich when possible, plain text otherwise."""

    from .render import print_screen

    print_screen(flow, screen, plain=plain, stream=stream, width=width, palette=palette)


def show_rich_screen(
    flow: OnboardingFlow,
    *,
    screen: Optional[str] = None,
    palette: Any = None,
) -> Any:
    """Return the Rich renderable for a screen, or plain text as fallback."""

    if not RICH_AVAILABLE:
        return render_plain(flow, screen, WIDTH)
    return render_screen_rich(flow, screen, palette=palette)


def ui_status() -> dict[str, Any]:
    """Small capability report for CLI/tests without importing Textual."""

    return {
        "textual_available": bool(TEXTUAL_AVAILABLE),
        "rich_available": bool(RICH_AVAILABLE),
    }


__all__ = [
    "ONBOARDING_CSS",
    "TEXTUAL_AVAILABLE",
    "KnobsStep",
    "OnboardingApp",
    "OnboardingScreen",
    "OnboardingView",
    "OnboardingWorkspace",
    "PresetStep",
    "ProjectStep",
    "ReadyStep",
    "RetrievalStep",
    "SplashStep",
    "StudioView",
    "WhyKnobsScreen",
    "build_view",
    "create_studio_view",
    "create_view",
    "make_view",
    "mount",
    "onboarding_view",
    "show_plain",
    "show_rich_screen",
    "show_screen",
    "studio_view",
    "ui_status",
]
