"""Optional Textual UI for the QWAN Studio settings view.

The module imports Textual lazily/optionally.  When Textual is available it
exposes a reusable :class:`SettingsStudioView`, a full-screen
:class:`SettingsStudioScreen`, a standalone :class:`SettingsStudioApp`, and
modal dialogs for import/export, profiles and presets.  When Textual is absent
the module still imports and the factory functions raise a clear error while
the Rich/plain renderer and CLI remain usable.
"""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any, Callable, Optional

from .a36 import A36Adapter, detect_a36_adapter
from .fileio import infer_format
from .impact import ImpactAnalyzer
from .knobs import Knob, KnobSchema, KnobValidationError, Overlay, load_knob_schema
from .navigation import SettingsViewModel, UnsavedChangeGuard
from .render import (
    knob_value_text,
    render_impact_plain,
    render_knob_detail_plain,
    source_badge,
)
from .store import (
    ExportResult,
    ImportResult,
    OverlayApplyResult,
    SaveResult,
    SettingsError,
    SettingsPaths,
    SettingsStore,
    WRITE_SCOPES,
)

try:  # optional TUI dependency
    from rich.markup import escape as rich_escape
    from rich.text import Text as RichText
    from textual.app import App, ComposeResult
    from textual.binding import Binding
    from textual.containers import Horizontal, Vertical, VerticalScroll
    from textual.screen import ModalScreen, Screen
    from textual.widgets import (
        Button,
        Checkbox,
        Footer,
        Header,
        Input,
        ListView,
        ListItem,
        Select,
        Static,
        Tree,
    )

    TEXTUAL_AVAILABLE = True
except Exception:  # pragma: no cover - fallback path
    TEXTUAL_AVAILABLE = False
    rich_escape = None
    RichText = None
    App = object  # type: ignore[assignment,misc]
    ComposeResult = Any  # type: ignore[assignment,misc]
    Binding = None  # type: ignore[assignment]
    ModalScreen = object  # type: ignore[assignment,misc]
    Screen = object  # type: ignore[assignment,misc]


SOURCE_STYLES: dict[str, str] = {
    "default": "dim",
    "system": "blue",
    "user": "cyan",
    "project": "magenta",
    "profile": "green",
    "preset": "green",
    "env": "yellow",
    "cli": "bold red",
}


def _esc(value: Any) -> str:
    text = str(value)
    if rich_escape is not None:
        try:
            return str(rich_escape(text))
        except Exception:
            pass
    return text.replace("[", "\\[")


def _badge_markup(adapter: A36Adapter, source: str, *, dirty: bool = False) -> str:
    label = source_badge(source) + ("*" if dirty else "")
    if adapter.available:
        return adapter.badge_markup(label, "info")
    style = SOURCE_STYLES.get(source, "white")
    return f"[{style}]{_esc(label)}[/{style}]"


VIEW_CSS = """
#ss-workspace {
    height: 1fr;
    layout: vertical;
}
#ss-topbar {
    height: auto;
    padding: 0 1;
    layout: horizontal;
    align-vertical: middle;
}
#ss-title {
    width: 22;
    height: auto;
}
#ss-search {
    width: 1fr;
    height: 3;
}
#ss-breadcrumbs {
    width: 1fr;
    height: auto;
    padding: 0 1;
    color: $text-muted;
}
#ss-dirty {
    width: auto;
    height: auto;
    padding: 0 1;
    text-style: bold;
}
#ss-body {
    height: 1fr;
    layout: horizontal;
}
#ss-sidebar {
    width: 30;
    height: 1fr;
    border: round $primary;
    padding: 0 1;
}
#ss-tree {
    height: 1fr;
}
#ss-tags-title {
    height: auto;
    color: $text-muted;
    text-style: bold;
    padding: 1 0 0 0;
}
#ss-tag-list {
    height: 10;
}
#ss-paths {
    height: auto;
    color: $text-muted;
    padding: 1 0 0 0;
}
#ss-center {
    width: 1fr;
    height: 1fr;
    border: round $primary;
    padding: 0 1;
}
#ss-section-header {
    height: auto;
    text-style: bold;
}
#ss-group-header {
    height: auto;
    color: $text-muted;
    padding: 0 0 1 0;
}
#ss-scroll {
    height: 1fr;
}
#ss-rows {
    height: auto;
}
.ss-row {
    height: auto;
    border-bottom: solid $boost;
    padding: 0 0 1 0;
}
.ss-row-main {
    height: auto;
    layout: horizontal;
    align-vertical: middle;
}
.ss-row-label {
    width: 1fr;
    height: auto;
    padding: 0 1 0 0;
}
.ss-row-control {
    width: 30;
    height: auto;
}
.ss-input {
    width: 1fr;
}
.ss-select {
    width: 1fr;
}
.ss-badge {
    width: 12;
    height: auto;
    text-align: center;
    text-style: bold;
}
.ss-row-btn {
    min-width: 8;
    width: 9;
    height: 3;
    margin: 0 0 0 1;
}
.ss-row-dirty .ss-row-label {
    color: $warning;
}
.ss-error {
    height: auto;
    color: $error;
    padding: 0 0 0 2;
}
.ss-hint {
    height: auto;
    color: $text-muted;
    padding: 0 0 0 2;
}
#ss-result-note {
    height: auto;
    color: $text-muted;
    padding: 0 0 1 0;
}
#ss-detail-pane {
    width: 44;
    height: 1fr;
    border: round $primary;
    padding: 0 1;
}
#ss-detail {
    height: auto;
}
#ss-impact {
    height: auto;
    padding: 1 0 0 0;
}
#ss-preview {
    height: auto;
    padding: 1 0 0 0;
    color: $text-muted;
}
#ss-footer-bar {
    height: auto;
    padding: 0 1;
    layout: horizontal;
    align-vertical: middle;
}
.ss-btn {
    min-width: 9;
    height: 3;
    margin: 0 0 0 1;
}
#ss-status {
    width: 1fr;
    height: auto;
    padding: 0 1;
    color: $text-muted;
}
.ss-section-title {
    color: $text-muted;
    text-style: bold;
    height: auto;
    padding: 0 0 1 0;
}
.ss-dialog {
    width: 84;
    height: auto;
    max-height: 90%;
    border: round $primary;
    background: $surface;
    padding: 1 2;
}
.ss-dialog-title {
    text-style: bold;
    height: auto;
    margin-bottom: 1;
}
.ss-dialog-hint {
    color: $text-muted;
    height: auto;
    margin-top: 1;
}
.ss-dialog-error {
    color: $error;
    height: auto;
    margin-top: 1;
}
.ss-dialog-actions {
    height: auto;
    layout: horizontal;
    align-horizontal: right;
    margin-top: 1;
}
.ss-field-label {
    color: $text-muted;
    height: auto;
}
.ss-dialog-field {
    height: auto;
    margin-bottom: 1;
}
#ss-confirm-dialog {
    width: 64;
    height: auto;
    border: round $warning;
    background: $surface;
    padding: 1 2;
}
#ss-profile-dialog, #ss-preset-dialog {
    width: 104;
    height: 88%;
}
.ss-modal-body {
    height: 1fr;
    layout: horizontal;
}
.ss-modal-list-pane {
    width: 34;
    height: 1fr;
    border: round $primary;
    padding: 0 1;
}
.ss-modal-list {
    height: 1fr;
}
.ss-modal-editor-pane {
    width: 1fr;
    height: 1fr;
    border: round $primary;
    padding: 0 1;
}
.ss-modal-scroll {
    height: 1fr;
}
.ss-modal-detail {
    height: auto;
    padding: 0 0 1 0;
}
ModalScreen {
    align: center middle;
}
"""


if TEXTUAL_AVAILABLE:

    class KnobRow(Vertical):
        """One schema-driven knob row with live dirty/error indicators."""

        def __init__(self, view: "SettingsStudioView", knob: Knob, index: int) -> None:
            super().__init__(id=f"ss-row-{index}", classes="ss-row")
            self.view = view
            self.store = view.store
            self.adapter = view.adapter
            self.knob = knob
            self.index = index
            self.control: Any = None
            self.control_id = f"ss-field-{index}"
            self._lock = self.store.resolution(knob.key).locked

        def compose(self) -> ComposeResult:
            store = self.store
            knob = self.knob
            value = store.pending_value(knob.key)
            with Horizontal(classes="ss-row-main"):
                yield Static(self._label_markup(), classes="ss-row-label")
                with Horizontal(classes="ss-row-control"):
                    if knob.is_boolean:
                        self.control = Checkbox(
                            "On",
                            value=bool(value),
                            id=self.control_id,
                            classes="ss-input",
                        )
                    elif knob.enum and not all(
                        isinstance(item, bool) for item in knob.enum
                    ):
                        options = [
                            (str(item), str(item))
                            for item in knob.enum
                        ]
                        current = str(value)
                        valid_values = {str(item) for item in knob.enum}
                        if current not in valid_values:
                            current = str(knob.default)
                        if current not in valid_values and knob.enum:
                            current = str(knob.enum[0])
                        self.control = Select(
                            options,
                            value=current,
                            allow_blank=False,
                            id=self.control_id,
                            classes="ss-select",
                        )
                    else:
                        self.control = Input(
                            value=store.pending_text(knob.key),
                            placeholder=knob.value_hint() or "value",
                            id=self.control_id,
                            classes="ss-input",
                        )
                    if self._lock:
                        try:
                            self.control.disabled = True
                        except Exception:
                            pass
                    yield self.control
                yield Static(
                    self._badge_markup(), id=f"ss-badge-{self.index}", classes="ss-badge"
                )
                revert_btn = Button("Revert", id=f"ss-revert-{self.index}", classes="ss-row-btn")
                reset_btn = Button("Reset", id=f"ss-reset-{self.index}", classes="ss-row-btn")
                if self._lock:
                    try:
                        revert_btn.disabled = True
                        reset_btn.disabled = True
                    except Exception:
                        pass
                yield revert_btn
                yield reset_btn
            yield Static(self._error_markup(), id=f"ss-error-{self.index}", classes="ss-error")
            yield Static(self._hint_markup(), id=f"ss-hint-{self.index}", classes="ss-hint")

        def _label_markup(self) -> str:
            store = self.store
            knob = self.knob
            dirty = store.is_dirty(knob.key)
            error = store.is_invalid(knob.key)
            marker = "! " if error else ("* " if dirty else "")
            lock = "  [dim](locked)[/dim]" if self._lock else ""
            return (
                f"[bold]{_esc(marker + knob.label)}[/bold]"
                f"  [dim]{_esc(knob.key)}[/dim]{lock}\n"
                f"[dim]{_esc(knob.description)}[/dim]"
            )

        def _badge_markup(self) -> str:
            res = self.store.resolution(self.knob.key)
            text = _badge_markup(
                self.adapter, res.source, dirty=self.store.is_dirty(self.knob.key)
            )
            if res.locked:
                text += "\n[dim]lock[/dim]"
            return text

        def _error_markup(self) -> str:
            store = self.store
            key = self.knob.key
            error = store.field_error(key)
            if error:
                return f"[red]{_esc(error)}[/red]"
            res = store.resolution(key)
            if res.errors:
                return f"[yellow]{_esc('; '.join(res.errors))}[/yellow]"
            if self._lock:
                return f"[dim]{_esc('Managed by ' + res.source_label.lower() + ' layer')}[/dim]"
            return ""

        def _hint_markup(self) -> str:
            knob = self.knob
            parts: list[str] = []
            hint = knob.value_hint()
            if hint:
                parts.append(hint)
            if knob.tags:
                parts.append("tags: " + ", ".join(knob.tags))
            return f"[dim]{_esc(' · '.join(parts))}[/dim]"

        def refresh_indicator(self) -> None:
            try:
                res = self.store.resolution(self.knob.key)
                self._lock = res.locked
                self.query_one(".ss-row-label", Static).update(self._label_markup())
                self.query_one(f"#ss-badge-{self.index}", Static).update(self._badge_markup())
                self.query_one(f"#ss-error-{self.index}", Static).update(self._error_markup())
                if self.store.is_dirty(self.knob.key):
                    self.add_class("ss-row-dirty")
                else:
                    self.remove_class("ss-row-dirty")
            except Exception:
                pass

    class ConfirmDialog(ModalScreen[str]):
        """Unsaved-change guard: save, discard or cancel a guarded action."""

        DEFAULT_CSS = VIEW_CSS
        BINDINGS = [Binding("escape", "cancel", "Cancel", show=False)]

        def __init__(
            self,
            label: str,
            *,
            dirty: int,
            errors: int,
            **kwargs: Any,
        ) -> None:
            super().__init__(**kwargs)
            self.label = label
            self.dirty = dirty
            self.errors = errors

        def compose(self) -> ComposeResult:
            with Vertical(id="ss-confirm-dialog", classes="ss-dialog"):
                yield Static("Unsaved changes", classes="ss-dialog-title")
                yield Static(
                    f"{self.label} is guarded: {self.dirty} pending change(s)"
                    + (f" and {self.errors} validation error(s)" if self.errors else "")
                    + " have not been saved.",
                    classes="ss-dialog-hint",
                )
                yield Static(
                    "Save writes to the current target scope. Discard reverts all "
                    "pending edits. Cancel keeps editing.",
                    classes="ss-dialog-hint",
                )
                with Horizontal(classes="ss-dialog-actions"):
                    yield Button("Cancel", id="ss-confirm-cancel")
                    yield Button("Discard", id="ss-confirm-discard")
                    yield Button("Save", id="ss-confirm-save")

        def on_button_pressed(self, event: Any) -> None:
            button_id = getattr(getattr(event, "button", None), "id", "") or ""
            if not button_id.startswith("ss-confirm-"):
                return
            event.stop()
            if button_id == "ss-confirm-save":
                self.dismiss("save")
            elif button_id == "ss-confirm-discard":
                self.dismiss("discard")
            else:
                self.dismiss("cancel")

        def action_cancel(self) -> None:
            self.dismiss("cancel")

    class ImportExportScreen(ModalScreen[Any]):
        """Import or export settings documents."""

        DEFAULT_CSS = VIEW_CSS
        BINDINGS = [Binding("escape", "cancel", "Cancel", show=False)]

        def __init__(self, mode: str, store: SettingsStore, **kwargs: Any) -> None:
            super().__init__(**kwargs)
            self.mode = "export" if mode == "export" else "import"
            self.store = store
            self._default_path = (
                store.default_export_path("json")
                if self.mode == "export"
                else store.paths.workspace / "qwan-settings-import.json"
            )

        def compose(self) -> ComposeResult:
            title = "Export settings" if self.mode == "export" else "Import settings"
            confirm_label = "Export" if self.mode == "export" else "Import"
            with Vertical(id="ss-dialog", classes="ss-dialog"):
                yield Static(title, classes="ss-dialog-title")
                yield Static("File path", classes="ss-field-label")
                yield Input(
                    value=str(self._default_path),
                    id="ss-dialog-path",
                    classes="ss-dialog-field",
                )
                yield Static("Format", classes="ss-field-label")
                yield Select(
                    [("JSON", "json"), ("TOML", "toml")],
                    value=infer_format(self._default_path),
                    allow_blank=False,
                    id="ss-dialog-format",
                    classes="ss-dialog-field",
                )
                if self.mode == "export":
                    yield Static("Export contents", classes="ss-field-label")
                    yield Select(
                        [
                            ("Pending settings (full)", "pending"),
                            ("Saved effective settings", "effective"),
                            ("Overrides only", "overrides"),
                        ],
                        value="pending",
                        allow_blank=False,
                        id="ss-dialog-mode",
                        classes="ss-dialog-field",
                    )
                    hint = (
                        "Exports current pending settings; validation errors block "
                        "pending/overrides export."
                    )
                else:
                    yield Checkbox(
                        "Replace current pending values with defaults before importing",
                        value=False,
                        id="ss-dialog-replace",
                        classes="ss-dialog-field",
                    )
                    hint = (
                        "Imported values are validated and staged as unsaved changes. "
                        "Unknown keys are ignored with warnings."
                    )
                yield Static("", id="ss-dialog-error", classes="ss-dialog-error")
                yield Static(hint, classes="ss-dialog-hint")
                with Horizontal(classes="ss-dialog-actions"):
                    yield Button("Cancel", id="ss-dialog-cancel")
                    yield Button(confirm_label, id="ss-dialog-confirm")

        def on_mount(self) -> None:
            try:
                self.query_one("#ss-dialog-path", Input).focus()
            except Exception:
                pass

        def _show_error(self, message: str) -> None:
            try:
                self.query_one("#ss-dialog-error", Static).update(_esc(message))
            except Exception:
                pass

        def on_select_changed(self, event: Any) -> None:
            select = getattr(event, "select", None)
            if getattr(select, "id", "") != "ss-dialog-format":
                return
            value = getattr(event, "value", None)
            if not value:
                return
            try:
                path_input = self.query_one("#ss-dialog-path", Input)
                current = Path(path_input.value.strip()).expanduser()
                if current.suffix.lower() in (".json", ".toml"):
                    path_input.value = str(current.with_suffix("." + str(value)))
            except Exception:
                pass

        def _confirm(self) -> None:
            try:
                raw_path = self.query_one("#ss-dialog-path", Input).value.strip()
                fmt_select = self.query_one("#ss-dialog-format", Select)
                fmt = str(fmt_select.value or "json")
            except Exception as exc:
                self._show_error(f"Could not read dialog fields: {exc}")
                return
            if not raw_path:
                self._show_error("Enter a file path")
                return
            path = Path(raw_path).expanduser()
            if self.mode == "export":
                try:
                    mode = str(self.query_one("#ss-dialog-mode", Select).value or "pending")
                except Exception:
                    mode = "pending"
                result = self.store.export_to_file(path, fmt=fmt, mode=mode)
                if result.ok:
                    self.dismiss(result)
                else:
                    detail = result.message
                    if result.errors:
                        detail += ": " + "; ".join(
                            f"{key}: {value}" for key, value in result.errors.items()
                        )
                    self._show_error(detail)
            else:
                try:
                    replace = bool(self.query_one("#ss-dialog-replace", Checkbox).value)
                except Exception:
                    replace = False
                result = self.store.import_file(path, replace=replace, fmt=fmt)
                if result.ok:
                    self.dismiss(result)
                else:
                    detail = result.message
                    if result.errors:
                        detail += ": " + "; ".join(
                            f"{key}: {value}" for key, value in result.errors.items()
                        )
                    self._show_error(detail)

        async def on_button_pressed(self, event: Any) -> None:
            button_id = getattr(getattr(event, "button", None), "id", "") or ""
            event.stop()
            if button_id == "ss-dialog-cancel":
                self.dismiss(None)
            elif button_id == "ss-dialog-confirm":
                self._confirm()

        def on_input_submitted(self, event: Any) -> None:
            event.stop()
            self._confirm()

        def action_cancel(self) -> None:
            self.dismiss(None)

    class ProfilesScreen(ModalScreen[Any]):
        """Profile editor with value validation and overlay actions."""

        DEFAULT_CSS = VIEW_CSS
        BINDINGS = [Binding("escape", "close", "Close", show=False)]

        def __init__(self, store: SettingsStore, **kwargs: Any) -> None:
            super().__init__(**kwargs)
            self.store = store
            self.overlays = store.overlays
            self.selected_name: Optional[str] = None
            self.draft_name = ""
            self.draft_description = ""
            self.draft_extends: list[str] = []
            self.draft_values: dict[str, Any] = {}
            self._names: list[str] = []
            self._loading = False

        def compose(self) -> ComposeResult:
            with Vertical(id="ss-profile-dialog", classes="ss-dialog"):
                yield Static(
                    "Profiles  [dim]edit, create, activate or apply overlays[/dim]",
                    classes="ss-dialog-title",
                )
                with Horizontal(classes="ss-modal-body"):
                    with Vertical(classes="ss-modal-list-pane"):
                        yield Static("Profiles", classes="ss-section-title")
                        yield ListView(id="ss-profile-list", classes="ss-modal-list")
                        yield Static(
                            "Activate changes the overlay layer; Apply stages values "
                            "as pending edits.",
                            classes="ss-dialog-hint",
                        )
                    with VerticalScroll(classes="ss-modal-editor-pane"):
                        yield Static("", id="ss-profile-detail", classes="ss-modal-detail")
                        yield Static("Name", classes="ss-field-label")
                        yield Input(id="ss-profile-name", classes="ss-dialog-field")
                        yield Static("Description", classes="ss-field-label")
                        yield Input(id="ss-profile-desc", classes="ss-dialog-field")
                        yield Static("Extends (comma separated profile/preset names)", classes="ss-field-label")
                        yield Input(id="ss-profile-extends", classes="ss-dialog-field")
                        yield Static("Values", classes="ss-field-label")
                        yield Static("", id="ss-profile-values", classes="ss-modal-detail")
                        yield Static("Knob key", classes="ss-field-label")
                        yield Input(
                            placeholder="section.group.knob",
                            id="ss-profile-value-key",
                            classes="ss-dialog-field",
                        )
                        yield Static("Value", classes="ss-field-label")
                        yield Input(
                            placeholder="true / 12 / text / [\"a\"]",
                            id="ss-profile-value-input",
                            classes="ss-dialog-field",
                        )
                        with Horizontal(classes="ss-dialog-actions"):
                            yield Button("Set value", id="ss-profile-set-value")
                            yield Button("Remove value", id="ss-profile-remove-value")
                        yield Static("Import/export file", classes="ss-field-label")
                        yield Input(id="ss-profile-file", classes="ss-dialog-field")
                        with Horizontal(classes="ss-dialog-actions"):
                            yield Button("Import file", id="ss-profile-import")
                            yield Button("Export file", id="ss-profile-export")
                        yield Static("", id="ss-profile-error", classes="ss-dialog-error")
                        yield Static(
                            "Saving writes to the user overlay store. Editing a built-in "
                            "profile creates a custom override.",
                            classes="ss-dialog-hint",
                        )
                        with Horizontal(classes="ss-dialog-actions"):
                            yield Button("New", id="ss-profile-new")
                            yield Button("Save", id="ss-profile-save")
                            yield Button("Delete", id="ss-profile-delete")
                            yield Button("Reset built-in", id="ss-profile-reset")
                        with Horizontal(classes="ss-dialog-actions"):
                            yield Button("Apply to pending", id="ss-profile-apply")
                            yield Button("Activate", id="ss-profile-activate")
                with Horizontal(classes="ss-dialog-actions"):
                    yield Button("Close", id="ss-profile-close")

        async def on_mount(self) -> None:
            await self._rebuild_list()
            names = self.store.profile_names()
            if names:
                initial = self.store.active_profile if self.store.active_profile in names else names[0]
                self._load_profile(initial)
            else:
                self._new_draft()

        async def _rebuild_list(self) -> None:
            try:
                list_view = self.query_one("#ss-profile-list", ListView)
            except Exception:
                return
            self._loading = True
            try:
                cleared = list_view.clear()
                if hasattr(cleared, "__await__"):
                    await cleared
            except Exception:
                pass
            self._names = self.store.profile_names()
            selected_index = 0
            for index, name in enumerate(self._names):
                overlay = self.store.profile_overlay(name)
                active = " *active*" if self.store.active_profile == name else ""
                origin = "built-in" if overlay.builtin else "custom"
                dirty = "*" if name in self.overlays.custom_profiles and overlay.builtin else ""
                if name == self.selected_name:
                    selected_index = index
                try:
                    list_view.append(
                        ListItem(
                            Static(
                                f"{_esc(name)}  [{origin}]{active}\n"
                                f"[dim]{_esc(overlay.description or '(no description)')}[/dim]"
                            ),
                            id=f"ss-profile-item-{index}",
                        )
                    )
                except Exception:
                    pass
            try:
                list_view.index = selected_index if self._names else None
            except Exception:
                pass
            self._loading = False

        def _set_error(self, message: str) -> None:
            try:
                self.query_one("#ss-profile-error", Static).update(
                    f"[red]{_esc(message)}[/red]" if message else ""
                )
            except Exception:
                pass

        def _load_profile(self, name: str) -> None:
            try:
                overlay = self.store.profile_overlay(name)
            except SettingsError as exc:
                self._set_error(str(exc))
                return
            self.selected_name = name
            self.draft_name = overlay.name
            self.draft_description = overlay.description
            self.draft_extends = list(overlay.extends)
            self.draft_values = copy.deepcopy(dict(overlay.values))
            self._sync_fields()
            self._set_error("")

        def _new_draft(self) -> None:
            self.selected_name = None
            self.draft_name = ""
            self.draft_description = ""
            self.draft_extends = []
            self.draft_values = {}
            self._sync_fields()
            self._set_error("")

        def _sync_fields(self) -> None:
            self._loading = True
            try:
                self.query_one("#ss-profile-name", Input).value = self.draft_name
                self.query_one("#ss-profile-desc", Input).value = self.draft_description
                self.query_one("#ss-profile-extends", Input).value = ", ".join(
                    self.draft_extends
                )
                self.query_one("#ss-profile-value-key", Input).value = ""
                self.query_one("#ss-profile-value-input", Input).value = ""
            except Exception:
                pass
            self._loading = False
            self._refresh_detail()

        def _refresh_detail(self) -> None:
            try:
                detail = self.query_one("#ss-profile-detail", Static)
                values_widget = self.query_one("#ss-profile-values", Static)
            except Exception:
                return
            lines: list[str] = []
            if self.selected_name:
                overlay = self.store.profile_overlay(self.selected_name)
                origin = "built-in" if overlay.builtin else "custom"
                active = " · active" if self.store.active_profile == self.selected_name else ""
                lines.append(
                    f"[bold]{_esc(self.selected_name)}[/bold] ({origin}{active})"
                )
            else:
                lines.append("[bold]New profile[/bold]")
            lines.append(
                "Draft: "
                + (", ".join(self.draft_extends) if self.draft_extends else "(no extends)")
            )
            detail.update("\n".join(lines))
            value_lines: list[str] = []
            if not self.draft_values:
                value_lines.append("[dim](no values)[/dim]")
            for key in sorted(self.draft_values):
                knob = self.store.schema.find(key)
                value = self.draft_values[key]
                if knob is not None:
                    try:
                        shown = knob.format_value(knob.coerce(value))
                    except KnobValidationError as exc:
                        shown = f"[red]invalid: {_esc(exc.message)}[/red]"
                    value_lines.append(
                        f"{_esc(key)} = {_esc(shown) if '[' not in str(shown) else shown}"
                    )
                else:
                    value_lines.append(
                        f"{_esc(key)} = {_esc(value)}  [yellow](unknown knob)[/yellow]"
                    )
            values_widget.update("\n".join(value_lines[:80]) + (
                f"\n[dim]… {len(value_lines) - 80} more[/dim]" if len(value_lines) > 80 else ""
            ))

        def _collect_fields(self) -> bool:
            try:
                name = self.query_one("#ss-profile-name", Input).value.strip().lower()
                description = self.query_one("#ss-profile-desc", Input).value.strip()
                extends_text = self.query_one("#ss-profile-extends", Input).value
            except Exception as exc:
                self._set_error(f"Could not read fields: {exc}")
                return False
            try:
                name = self.overlays.validate_overlay_name(name)
            except SettingsError as exc:
                self._set_error(str(exc))
                return False
            extends = [part.strip() for part in extends_text.split(",") if part.strip()]
            for parent in extends:
                if self.overlays.find_overlay(parent) is None:
                    self._set_error(f"extends unknown overlay {parent!r}")
                    return False
            self.draft_name = name
            self.draft_description = description
            self.draft_extends = extends
            return True

        def _save_draft(self) -> Optional[Overlay]:
            if not self._collect_fields():
                return None
            values: dict[str, Any] = {}
            for key, raw in self.draft_values.items():
                knob = self.store.schema.find(key)
                if knob is None:
                    values[key] = raw
                    continue
                try:
                    values[key] = knob.coerce(raw)
                except KnobValidationError as exc:
                    self._set_error(f"{key}: {exc.message}")
                    return None
            overlay = Overlay(
                name=self.draft_name,
                kind="profile",
                description=self.draft_description,
                extends=tuple(self.draft_extends),
                values=values,
                builtin=False,
            )
            try:
                self.overlays.save_profile(overlay)
            except SettingsError as exc:
                self._set_error(str(exc))
                return None
            self.selected_name = overlay.name
            self._set_error("")
            return overlay

        def _set_value(self) -> None:
            try:
                key = self.query_one("#ss-profile-value-key", Input).value.strip()
                raw = self.query_one("#ss-profile-value-input", Input).value
            except Exception as exc:
                self._set_error(f"Could not read value fields: {exc}")
                return
            if not key:
                self._set_error("Enter a knob key")
                return
            knob = self.store.schema.find(key)
            if knob is None:
                self._set_error(f"Unknown knob {key!r}")
                return
            try:
                value = knob.coerce(raw)
            except KnobValidationError as exc:
                self._set_error(f"{key}: {exc.message}")
                return
            self.draft_values[key] = value
            self._set_error("")
            try:
                self.query_one("#ss-profile-value-input", Input).value = ""
            except Exception:
                pass
            self._refresh_detail()

        def _remove_value(self) -> None:
            try:
                key = self.query_one("#ss-profile-value-key", Input).value.strip()
            except Exception:
                key = ""
            if not key:
                self._set_error("Enter the knob key to remove")
                return
            if key not in self.draft_values:
                self._set_error(f"{key} is not in this profile draft")
                return
            self.draft_values.pop(key, None)
            self._set_error("")
            self._refresh_detail()

        def _file_path(self) -> Path:
            try:
                raw = self.query_one("#ss-profile-file", Input).value.strip()
            except Exception:
                raw = ""
            if raw:
                return Path(raw).expanduser()
            name = self.draft_name or self.selected_name or "profile"
            return self.store.paths.workspace / f"qwan-profile-{name}.json"

        async def _handle_button(self, button_id: str) -> None:
            if button_id == "ss-profile-new":
                self._new_draft()
            elif button_id == "ss-profile-save":
                overlay = self._save_draft()
                if overlay is not None:
                    self._load_profile(overlay.name)
                    await self._rebuild_list()
            elif button_id == "ss-profile-delete":
                if not self.selected_name:
                    self._set_error("Select a profile to delete")
                    return
                try:
                    self.overlays.delete_profile(self.selected_name)
                except SettingsError as exc:
                    self._set_error(str(exc))
                    return
                self.selected_name = None
                self._new_draft()
                await self._rebuild_list()
            elif button_id == "ss-profile-reset":
                if not self.selected_name:
                    return
                if self.overlays.reset_profile(self.selected_name):
                    self._load_profile(self.selected_name)
                    await self._rebuild_list()
                    self._set_error("Removed custom override")
                else:
                    self._set_error("No custom override to remove")
            elif button_id == "ss-profile-apply":
                if not self.selected_name:
                    self._set_error("Select a profile first")
                    return
                self.dismiss(("apply_profile", self.selected_name))
            elif button_id == "ss-profile-activate":
                if not self.selected_name:
                    self._set_error("Select a profile first")
                    return
                self.dismiss(("activate_profile", self.selected_name))
            elif button_id == "ss-profile-export":
                name = self.selected_name or self.draft_name
                if not name:
                    self._set_error("Save or select a profile first")
                    return
                result = self.overlays.export_overlay(name, "profile", self._file_path())
                self._set_error(result.message if not result.ok else f"Exported to {result.path}")
            elif button_id == "ss-profile-import":
                result = self.overlays.import_overlay_file(self._file_path(), "profile")
                if not result.ok:
                    detail = result.message
                    if result.errors:
                        detail += ": " + "; ".join(
                            f"{key}: {value}" for key, value in result.errors.items()
                        )
                    self._set_error(detail)
                else:
                    self._set_error(result.message)
                    await self._rebuild_list()
                    names = result.applied
                    if names:
                        self._load_profile(names[0])
            elif button_id == "ss-profile-set-value":
                self._set_value()
            elif button_id == "ss-profile-remove-value":
                self._remove_value()
            elif button_id == "ss-profile-close":
                self.dismiss(None)

        def on_button_pressed(self, event: Any) -> None:
            button_id = getattr(getattr(event, "button", None), "id", "") or ""
            if not button_id.startswith("ss-profile-"):
                return
            event.stop()
            self._run_worker(self._handle_button(button_id))

        def _run_worker(self, coro: Any) -> None:
            try:
                self.run_worker(coro, group="ss-profiles", exclusive=True)
            except Exception:
                try:
                    coro.close()
                except Exception:
                    pass

        async def on_list_view_selected(self, event: Any) -> None:
            if self._loading:
                return
            list_view = getattr(event, "list_view", None)
            if getattr(list_view, "id", "") != "ss-profile-list":
                return
            item = getattr(event, "item", None)
            item_id = getattr(item, "id", "") or ""
            if item_id.startswith("ss-profile-item-"):
                try:
                    index = int(item_id.rsplit("-", 1)[1])
                    name = self._names[index]
                except (ValueError, IndexError):
                    return
                self._load_profile(name)

        def action_close(self) -> None:
            self.dismiss(None)

    class PresetsScreen(ModalScreen[Any]):
        """Preset browser/editor with apply, activate, import and export."""

        DEFAULT_CSS = VIEW_CSS
        BINDINGS = [Binding("escape", "close", "Close", show=False)]

        def __init__(self, store: SettingsStore, **kwargs: Any) -> None:
            super().__init__(**kwargs)
            self.store = store
            self.overlays = store.overlays
            self.selected_name: Optional[str] = None
            self.draft_name = ""
            self.draft_description = ""
            self.draft_values: dict[str, Any] = {}
            self._names: list[str] = []
            self._loading = False

        def compose(self) -> ComposeResult:
            with Vertical(id="ss-preset-dialog", classes="ss-dialog"):
                yield Static(
                    "Presets  [dim]apply a bundle of knob values to pending edits[/dim]",
                    classes="ss-dialog-title",
                )
                with Horizontal(classes="ss-modal-body"):
                    with Vertical(classes="ss-modal-list-pane"):
                        yield Static("Presets", classes="ss-section-title")
                        yield ListView(id="ss-preset-list", classes="ss-modal-list")
                        yield Static(
                            "Apply stages values as pending edits; Activate adds the "
                            "preset as a low-precedence overlay.",
                            classes="ss-dialog-hint",
                        )
                    with VerticalScroll(classes="ss-modal-editor-pane"):
                        yield Static("", id="ss-preset-detail", classes="ss-modal-detail")
                        yield Static("Name", classes="ss-field-label")
                        yield Input(id="ss-preset-name", classes="ss-dialog-field")
                        yield Static("Description", classes="ss-field-label")
                        yield Input(id="ss-preset-desc", classes="ss-dialog-field")
                        yield Static("Values", classes="ss-field-label")
                        yield Static("", id="ss-preset-values", classes="ss-modal-detail")
                        yield Static("Import/export file", classes="ss-field-label")
                        yield Input(id="ss-preset-file", classes="ss-dialog-field")
                        with Horizontal(classes="ss-dialog-actions"):
                            yield Button("Import file", id="ss-preset-import")
                            yield Button("Export file", id="ss-preset-export")
                        yield Static("", id="ss-preset-error", classes="ss-dialog-error")
                        with Horizontal(classes="ss-dialog-actions"):
                            yield Button("New", id="ss-preset-new")
                            yield Button("From pending", id="ss-preset-from-pending")
                            yield Button("Save", id="ss-preset-save")
                            yield Button("Delete", id="ss-preset-delete")
                        with Horizontal(classes="ss-dialog-actions"):
                            yield Button("Apply to pending", id="ss-preset-apply")
                            yield Button("Activate", id="ss-preset-activate")
                with Horizontal(classes="ss-dialog-actions"):
                    yield Button("Close", id="ss-preset-close")

        async def on_mount(self) -> None:
            await self._rebuild_list()
            names = self.store.preset_names()
            if names:
                initial = self.store.active_preset if self.store.active_preset in names else names[0]
                self._load_preset(initial)
            else:
                self._new_draft()

        async def _rebuild_list(self) -> None:
            try:
                list_view = self.query_one("#ss-preset-list", ListView)
            except Exception:
                return
            self._loading = True
            try:
                cleared = list_view.clear()
                if hasattr(cleared, "__await__"):
                    await cleared
            except Exception:
                pass
            self._names = self.store.preset_names()
            selected_index = 0
            for index, name in enumerate(self._names):
                overlay = self.store.preset_overlay(name)
                active = " *active*" if self.store.active_preset == name else ""
                origin = "built-in" if overlay.builtin else "custom"
                if name == self.selected_name:
                    selected_index = index
                try:
                    list_view.append(
                        ListItem(
                            Static(
                                f"{_esc(name)}  [{origin}]{active}\n"
                                f"[dim]{_esc(overlay.description or '(no description)')}[/dim]"
                            ),
                            id=f"ss-preset-item-{index}",
                        )
                    )
                except Exception:
                    pass
            try:
                list_view.index = selected_index if self._names else None
            except Exception:
                pass
            self._loading = False

        def _set_error(self, message: str) -> None:
            try:
                self.query_one("#ss-preset-error", Static).update(
                    f"[red]{_esc(message)}[/red]" if message else ""
                )
            except Exception:
                pass

        def _load_preset(self, name: str) -> None:
            try:
                overlay = self.store.preset_overlay(name)
            except SettingsError as exc:
                self._set_error(str(exc))
                return
            self.selected_name = name
            self.draft_name = overlay.name
            self.draft_description = overlay.description
            self.draft_values = copy.deepcopy(dict(overlay.values))
            self._sync_fields()
            self._set_error("")

        def _new_draft(self) -> None:
            self.selected_name = None
            self.draft_name = ""
            self.draft_description = ""
            self.draft_values = {}
            self._sync_fields()
            self._set_error("")

        def _sync_fields(self) -> None:
            self._loading = True
            try:
                self.query_one("#ss-preset-name", Input).value = self.draft_name
                self.query_one("#ss-preset-desc", Input).value = self.draft_description
            except Exception:
                pass
            self._loading = False
            self._refresh_detail()

        def _refresh_detail(self) -> None:
            try:
                detail = self.query_one("#ss-preset-detail", Static)
                values_widget = self.query_one("#ss-preset-values", Static)
            except Exception:
                return
            if self.selected_name:
                overlay = self.store.preset_overlay(self.selected_name)
                origin = "built-in" if overlay.builtin else "custom"
                active = " · active" if self.store.active_preset == self.selected_name else ""
                detail.update(f"[bold]{_esc(self.selected_name)}[/bold] ({origin}{active})")
            else:
                detail.update("[bold]New preset[/bold]")
            lines: list[str] = []
            if not self.draft_values:
                lines.append("[dim](no values)[/dim]")
            for key in sorted(self.draft_values):
                knob = self.store.schema.find(key)
                value = self.draft_values[key]
                if knob is None:
                    lines.append(f"{_esc(key)} = {_esc(value)}  [yellow](unknown knob)[/yellow]")
                else:
                    try:
                        shown = knob.format_value(knob.coerce(value))
                    except KnobValidationError as exc:
                        shown = f"invalid: {exc.message}"
                    lines.append(f"{_esc(key)} = {_esc(shown)}")
            values_widget.update(
                "\n".join(lines[:80])
                + (f"\n[dim]… {len(lines) - 80} more[/dim]" if len(lines) > 80 else "")
            )

        def _file_path(self) -> Path:
            try:
                raw = self.query_one("#ss-preset-file", Input).value.strip()
            except Exception:
                raw = ""
            if raw:
                return Path(raw).expanduser()
            name = self.draft_name or self.selected_name or "preset"
            return self.store.paths.workspace / f"qwan-preset-{name}.json"

        def _save_draft(self) -> Optional[Overlay]:
            try:
                name = self.query_one("#ss-preset-name", Input).value.strip().lower()
                description = self.query_one("#ss-preset-desc", Input).value.strip()
            except Exception as exc:
                self._set_error(f"Could not read fields: {exc}")
                return None
            try:
                name = self.overlays.validate_overlay_name(name)
            except SettingsError as exc:
                self._set_error(str(exc))
                return None
            values: dict[str, Any] = {}
            for key, raw in self.draft_values.items():
                knob = self.store.schema.find(key)
                if knob is None:
                    values[key] = raw
                    continue
                try:
                    values[key] = knob.coerce(raw)
                except KnobValidationError as exc:
                    self._set_error(f"{key}: {exc.message}")
                    return None
            overlay = Overlay(
                name=name,
                kind="preset",
                description=description,
                values=values,
                builtin=False,
            )
            try:
                self.overlays.save_preset(overlay)
            except SettingsError as exc:
                self._set_error(str(exc))
                return None
            self.selected_name = overlay.name
            self._set_error("")
            return overlay

        async def _handle_button(self, button_id: str) -> None:
            if button_id == "ss-preset-new":
                self._new_draft()
            elif button_id == "ss-preset-from-pending":
                for knob in self.store.schema.knobs:
                    value = self.store.pending_value(knob.key)
                    if value != knob.default:
                        self.draft_values[knob.key] = copy.deepcopy(value)
                self._refresh_detail()
            elif button_id == "ss-preset-save":
                overlay = self._save_draft()
                if overlay is not None:
                    self._load_preset(overlay.name)
                    await self._rebuild_list()
            elif button_id == "ss-preset-delete":
                if not self.selected_name:
                    self._set_error("Select a preset to delete")
                    return
                try:
                    self.overlays.delete_preset(self.selected_name)
                except SettingsError as exc:
                    self._set_error(str(exc))
                    return
                self.selected_name = None
                self._new_draft()
                await self._rebuild_list()
            elif button_id == "ss-preset-apply":
                if not self.selected_name:
                    self._set_error("Select a preset first")
                    return
                self.dismiss(("apply_preset", self.selected_name))
            elif button_id == "ss-preset-activate":
                if not self.selected_name:
                    self._set_error("Select a preset first")
                    return
                self.dismiss(("activate_preset", self.selected_name))
            elif button_id == "ss-preset-export":
                name = self.selected_name or self.draft_name
                if not name:
                    self._set_error("Save or select a preset first")
                    return
                result = self.overlays.export_overlay(name, "preset", self._file_path())
                self._set_error(result.message if not result.ok else f"Exported to {result.path}")
            elif button_id == "ss-preset-import":
                result = self.overlays.import_overlay_file(self._file_path(), "preset")
                if not result.ok:
                    detail = result.message
                    if result.errors:
                        detail += ": " + "; ".join(
                            f"{key}: {value}" for key, value in result.errors.items()
                        )
                    self._set_error(detail)
                else:
                    self._set_error(result.message)
                    await self._rebuild_list()
                    if result.applied:
                        self._load_preset(result.applied[0])
            elif button_id == "ss-preset-close":
                self.dismiss(None)

        def on_button_pressed(self, event: Any) -> None:
            button_id = getattr(getattr(event, "button", None), "id", "") or ""
            if not button_id.startswith("ss-preset-"):
                return
            event.stop()
            self._run_worker(self._handle_button(button_id))

        def _run_worker(self, coro: Any) -> None:
            try:
                self.run_worker(coro, group="ss-presets", exclusive=True)
            except Exception:
                try:
                    coro.close()
                except Exception:
                    pass

        async def on_list_view_selected(self, event: Any) -> None:
            if self._loading:
                return
            list_view = getattr(event, "list_view", None)
            if getattr(list_view, "id", "") != "ss-preset-list":
                return
            item = getattr(event, "item", None)
            item_id = getattr(item, "id", "") or ""
            if item_id.startswith("ss-preset-item-"):
                try:
                    index = int(item_id.rsplit("-", 1)[1])
                    name = self._names[index]
                except (ValueError, IndexError):
                    return
                self._load_preset(name)

        def action_close(self) -> None:
            self.dismiss(None)

    class SettingsStudioView(Vertical):
        """Reusable Studio settings view with 1000+ knob navigation."""

        DEFAULT_CSS = VIEW_CSS
        BINDINGS = [
            Binding("ctrl+s", "save", "Save"),
            Binding("ctrl+f", "search", "Search"),
            Binding("ctrl+p", "profiles", "Profiles"),
            Binding("ctrl+i", "import_config", "Import"),
            Binding("ctrl+e", "export_config", "Export"),
            Binding("ctrl+z", "discard", "Discard"),
            Binding("ctrl+r", "reset_section", "Reset section"),
            Binding("ctrl+shift+r", "reset_all", "Reset all"),
            Binding("ctrl+t", "focus_tags", "Tags", show=False),
            Binding("ctrl+q", "quit", "Quit", show=False),
        ]

        def __init__(
            self,
            store: Optional[SettingsStore] = None,
            view_model: Optional[SettingsViewModel] = None,
            *,
            context: Any = None,
            adapter: Optional[A36Adapter] = None,
            on_live_apply: Optional[Callable[[str, Any, Knob, SettingsStore], None]] = None,
            on_theme_preview: Optional[Callable[[Any], None]] = None,
            **kwargs: Any,
        ) -> None:
            kwargs.setdefault("id", "ss-workspace")
            super().__init__(**kwargs)
            self.store = store or SettingsStore()
            self.vm = view_model or SettingsViewModel(self.store)
            self.context = context
            self.adapter = adapter or detect_a36_adapter()
            self.on_live_apply = on_live_apply
            self.on_theme_preview = on_theme_preview
            self.analyzer = ImpactAnalyzer(self.store.schema)
            self._mounted = False
            self._building = False
            self._in_action = False
            self._message = ""
            self._message_tone = "info"
            self._row_by_key: dict[str, KnobRow] = {}
            self._key_by_control: dict[str, str] = {}
            self._row_by_index: dict[int, KnobRow] = {}
            self._tag_by_index: dict[int, str] = {}
            self._tag_index_by_name: dict[str, int] = {}
            self._unsubscribe: Optional[Callable[[], None]] = None

        # -- composition -------------------------------------------------
        def compose(self) -> ComposeResult:
            with Horizontal(id="ss-topbar"):
                yield Static(
                    "[bold]Settings[/bold]\n[dim]Studio knobs[/dim]", id="ss-title"
                )
                yield Input(
                    placeholder="Search knobs, tags, descriptions… (Ctrl+F)",
                    id="ss-search",
                )
                yield Static("", id="ss-breadcrumbs")
                yield Static("", id="ss-dirty")
            with Horizontal(id="ss-body"):
                with Vertical(id="ss-sidebar"):
                    yield Static("Sections", classes="ss-section-title")
                    yield Tree("Sections", id="ss-tree")
                    yield Static("Tags", id="ss-tags-title")
                    yield ListView(id="ss-tag-list")
                    yield Static("", id="ss-paths")
                with Vertical(id="ss-center"):
                    yield Static("", id="ss-section-header")
                    yield Static("", id="ss-group-header")
                    yield Static("", id="ss-result-note")
                    with VerticalScroll(id="ss-scroll"):
                        yield Vertical(id="ss-rows")
                with VerticalScroll(id="ss-detail-pane"):
                    yield Static("", id="ss-detail")
                    yield Static("", id="ss-impact")
                    yield Static("", id="ss-preview")
            with Horizontal(id="ss-footer-bar"):
                yield Button("Save", id="ss-save", classes="ss-btn")
                yield Button("Discard", id="ss-discard", classes="ss-btn")
                yield Button("Revert", id="ss-revert", classes="ss-btn")
                yield Button("Reset section", id="ss-reset-section", classes="ss-btn")
                yield Button("Reset all", id="ss-reset-all", classes="ss-btn")
                yield Button("Profiles", id="ss-profiles", classes="ss-btn")
                yield Button("Presets", id="ss-presets", classes="ss-btn")
                yield Button("Import", id="ss-import", classes="ss-btn")
                yield Button("Export", id="ss-export", classes="ss-btn")
                yield Button("Scope: User", id="ss-scope", classes="ss-btn")
                yield Static("", id="ss-status")

        async def on_mount(self) -> None:
            self._mounted = True
            self._unsubscribe = self.store.subscribe(self._on_store_event)
            self._populate_tree()
            self._populate_tags()
            self._populate_paths()
            await self._rebuild_rows()
            self._refresh_all()

        def on_unmount(self) -> None:
            if self._unsubscribe is not None:
                try:
                    self._unsubscribe()
                except Exception:
                    pass
                self._unsubscribe = None

        def _on_store_event(self, event: Any) -> None:
            # External store mutations (e.g. profile activation) refresh the UI.
            if not self._mounted or self._building or self._in_action:
                return
            if getattr(event, "kind", "") in ("profile", "preset", "reload"):
                self._run_worker(self._refresh_after_external_change())

        async def _refresh_after_external_change(self) -> None:
            self._populate_tree()
            self._populate_tags()
            self._populate_paths()
            await self._rebuild_rows()
            self._refresh_all()

        # -- sidebar / tags / paths --------------------------------------
        def _populate_tree(self) -> None:
            try:
                tree = self.query_one("#ss-tree", Tree)
            except Exception:
                return
            try:
                tree.clear()
            except Exception:
                pass
            try:
                tree.root.expand()
            except Exception:
                pass
            for summary in self.vm.sections_summary():
                label = f"{summary['label']} ({summary['knob_count']})"
                flags: list[str] = []
                if summary["dirty"]:
                    flags.append(f"*{summary['dirty']}")
                if summary["errors"]:
                    flags.append(f"!{summary['errors']}")
                if flags:
                    label += "  [" + " ".join(flags) + "]"
                if self.vm.section == summary["name"]:
                    label = f"[bold]{label}[/bold]"
                try:
                    node = tree.root.add(label, data=("section", summary["name"]))
                except Exception:
                    continue
                for group in summary["groups"]:
                    glabel = f"{group['label']} ({group['knob_count']})"
                    if group["dirty"]:
                        glabel += f"  *{group['dirty']}"
                    if (
                        self.vm.section == summary["name"]
                        and self.vm.group == group["name"]
                    ):
                        glabel = f"[bold]{glabel}[/bold]"
                    try:
                        node.add(
                            glabel,
                            data=("group", summary["name"], group["name"]),
                        )
                    except Exception:
                        pass
                if self.vm.section == summary["name"]:
                    try:
                        node.expand()
                    except Exception:
                        pass
            try:
                tree.root.expand()
            except Exception:
                pass

        def _populate_tags(self) -> None:
            try:
                list_view = self.query_one("#ss-tag-list", ListView)
            except Exception:
                return
            self._building = True
            try:
                list_view.clear()
            except Exception:
                pass
            self._tag_by_index = {}
            self._tag_index_by_name = {}
            try:
                list_view.append(ListItem(Static("All tags"), id="ss-tag-all"))
            except Exception:
                pass
            for index, (tag, count) in enumerate(self.vm.tags_summary(limit=40)):
                self._tag_by_index[index] = tag
                self._tag_index_by_name[tag] = index
                try:
                    list_view.append(
                        ListItem(
                            Static(f"#{_esc(tag)}  ({count})"),
                            id=f"ss-tag-{index}",
                        )
                    )
                except Exception:
                    pass
            try:
                if self.vm.tag in self._tag_index_by_name:
                    list_view.index = self._tag_index_by_name[self.vm.tag] + 1
                else:
                    list_view.index = 0
            except Exception:
                pass
            self._building = False

        def _populate_paths(self) -> None:
            try:
                widget = self.query_one("#ss-paths", Static)
            except Exception:
                return
            store = self.store
            adapter_line = (
                f"A36 UI: {self.adapter.source}"
                if self.adapter.available
                else "A36 UI: fallback components"
            )
            text = (
                f"Workspace:\n{_esc(store.paths.workspace)}\n\n"
                f"Save target ({store.target_scope}):\n{_esc(store.target_path())}\n\n"
                f"Profile: {_esc(store.active_profile or '(none)')}\n"
                f"Preset: {_esc(store.active_preset or '(none)')}\n"
                f"{_esc(adapter_line)}"
            )
            widget.update(text)

        # -- rows / headers ----------------------------------------------
        async def _rebuild_rows(self) -> None:
            try:
                rows_box = self.query_one("#ss-rows", Vertical)
            except Exception:
                return
            self._building = True
            self._row_by_key.clear()
            self._key_by_control.clear()
            self._row_by_index.clear()
            try:
                await rows_box.remove_children()
            except Exception:
                pass
            knobs = self.vm.visible_knobs()
            widgets: list[Any] = []
            for index, knob in enumerate(knobs):
                row = KnobRow(self, knob, index)
                widgets.append(row)
                self._row_by_key[knob.key] = row
                self._key_by_control[row.control_id] = knob.key
                self._row_by_index[index] = row
            if not widgets:
                widgets.append(
                    Static(
                        "[dim]No knobs match the current search/tag filter.[/dim]",
                        id="ss-no-matches",
                    )
                )
            for widget in widgets:
                try:
                    await rows_box.mount(widget)
                except Exception:
                    pass
            self._building = False
            self._update_headers()
            self._refresh_all()

        def _update_headers(self) -> None:
            try:
                section_header = self.query_one("#ss-section-header", Static)
                group_header = self.query_one("#ss-group-header", Static)
                result_note = self.query_one("#ss-result-note", Static)
            except Exception:
                return
            if self.vm.has_filters:
                total = self.vm.visible_total()
                shown = len(self.vm.visible_knobs())
                section_header.update(
                    f"[bold]Search results[/bold]  ({shown} of {total})"
                )
                filters = []
                if self.vm.query.strip():
                    filters.append(f"query={_esc(self.vm.query.strip())!r}")
                if self.vm.tag:
                    filters.append(f"tag=#{_esc(self.vm.tag)}")
                group_header.update("[dim]" + " · ".join(filters) + "[/dim]")
                if shown < total:
                    result_note.update(
                        f"[dim]Showing first {shown} of {total} results; narrow the search.[/dim]"
                    )
                else:
                    result_note.update("")
                return
            section = self.vm.section_object()
            group = self.vm.group_object()
            if section is not None:
                section_header.update(
                    f"[bold]{_esc(section.label)}[/bold]  [dim]{_esc(section.name)} · "
                    f"{section.knob_count} knobs[/dim]"
                )
            else:
                section_header.update("[bold]Settings[/bold]")
            if group is not None:
                group_header.update(
                    f"{_esc(group.label)}  [dim]{_esc(group.name)} · "
                    f"{len(group.knobs)} knobs[/dim]\n[dim]{_esc(group.description)}[/dim]"
                )
            else:
                group_header.update("")
            result_note.update("")

        # -- refresh -----------------------------------------------------
        def _refresh_all(self) -> None:
            if not self._mounted:
                return
            for row in list(self._row_by_key.values()):
                row.refresh_indicator()
            self._update_chrome()
            self._update_detail()
            self._update_impact()
            self._update_preview()

        def _update_chrome(self) -> None:
            store = self.store
            errors = store.validation_error_count()
            dirty = store.dirty_count
            try:
                self.query_one("#ss-dirty", Static).update(
                    self.adapter.dirty_markup(dirty, errors)
                )
            except Exception:
                pass
            try:
                self.query_one("#ss-breadcrumbs", Static).update(
                    _esc(self.vm.breadcrumb_text())
                )
            except Exception:
                pass
            try:
                save_btn = self.query_one("#ss-save", Button)
                save_btn.disabled = (not store.has_dirty) or bool(errors)
                discard_btn = self.query_one("#ss-discard", Button)
                discard_btn.disabled = not store.has_dirty
                revert_btn = self.query_one("#ss-revert", Button)
                revert_btn.disabled = self.vm.knob_key is None
            except Exception:
                pass
            try:
                scope_btn = self.query_one("#ss-scope", Button)
                scope_btn.label = f"Scope: {store.target_scope.title()}"
            except Exception:
                pass
            try:
                status = self.query_one("#ss-status", Static)
                if self._message:
                    status.update(
                        self.adapter.status_markup(self._message, self._message_tone)
                    )
                else:
                    saved = store.last_saved_path or str(store.target_path())
                    status.update(
                        _esc(
                            f"Target: {saved} · Ctrl+S save · Ctrl+P profiles · "
                            "Ctrl+F search · Ctrl+Q quit"
                        )
                    )
            except Exception:
                pass

        def _update_detail(self) -> None:
            try:
                widget = self.query_one("#ss-detail", Static)
            except Exception:
                return
            key = self.vm.knob_key
            text = render_knob_detail_plain(
                self.store,
                key,
                show_layers=True,
                show_hints=True,
            )
            try:
                widget.update(RichText(text))
            except Exception:
                widget.update(_esc(text))

        def _update_impact(self) -> None:
            try:
                widget = self.query_one("#ss-impact", Static)
            except Exception:
                return
            keys = self.store.dirty_field_keys()
            if self.vm.knob_key and self.vm.knob_key not in keys:
                report = self.analyzer.impact_for_changes(
                    [self.vm.knob_key] + keys, self.store
                )
            else:
                report = self.analyzer.preview(self.store, keys)
            lines = ["[bold]Impact preview[/bold]"]
            lines.append(
                f"[dim]changed: {len(report.changed_keys)} · dirty: {report.dirty_count} · "
                f"errors: {report.error_count} · restart: "
                f"{'yes' if report.restart_required else 'no'}[/dim]"
            )
            if not report.changed_keys:
                lines.append("[dim]No pending changes.[/dim]")
            for item in report.subsystems[:10]:
                restart = " [yellow](restart)[/yellow]" if item.restart_required else ""
                lines.append(
                    f"• [bold]{_esc(item.title)}[/bold] [{item.severity}]{restart}\n"
                    f"  [dim]{_esc(item.reason)}[/dim]"
                )
            if report.hints:
                lines.append("[bold]Dependency hints[/bold]")
                for hint in report.hints[:8]:
                    lines.append(f"  [{hint.severity}] {_esc(hint.message)}")
            widget.update("\n".join(lines))

        def _update_preview(self) -> None:
            try:
                widget = self.query_one("#ss-preview", Static)
            except Exception:
                return
            store = self.store
            lines = ["[bold]Live apply preview[/bold]"]
            theme_keys = [
                knob
                for knob in store.schema.knobs
                if knob.name == "theme" or knob.key.endswith(".theme")
            ]
            if theme_keys:
                for knob in theme_keys[:3]:
                    lines.append(
                        f"{_esc(knob.key)} = {_esc(knob_value_text(store, knob))}"
                    )
            else:
                lines.append("[dim]No theme knob in this schema.[/dim]")
            lines.append(
                f"[dim]Pending edits apply live to previews; save writes "
                f"{_esc(store.target_scope)} scope.[/dim]"
            )
            widget.update("\n".join(lines))

        # -- editing -----------------------------------------------------
        def _row_from_control(self, control: Any) -> Optional[KnobRow]:
            control_id = getattr(control, "id", None) or ""
            key = self._key_by_control.get(control_id)
            if key is None:
                return None
            return self._row_by_key.get(key)

        def _apply_edit(self, row: KnobRow, raw: Any) -> None:
            if self._building:
                return
            key = row.knob.key
            ok, _value, error = self.store.set_pending(key, raw)
            if not ok and error:
                self._set_message(f"{row.knob.label}: {error}", "error")
            elif ok:
                self._message = ""
            self.vm.select_knob(key)
            row.refresh_indicator()
            self._live_apply(key)
            self._refresh_all()

        def _live_apply(self, key: str) -> None:
            knob = self.store.schema.find(key)
            if knob is None:
                return
            value = self.store.pending_value(key)
            if self.on_live_apply is not None:
                try:
                    self.on_live_apply(key, value, knob, self.store)
                except Exception:
                    pass
            if self.context is not None and (
                knob.name == "theme" or key.endswith(".theme")
            ):
                theme_value = str(value).lower()
                mapped = None
                if theme_value in ("dark", "midnight", "high-contrast", "amber"):
                    mapped = "dark"
                elif theme_value in ("light", "dawn", "monochrome", "auto"):
                    mapped = "light"
                if mapped is not None:
                    set_theme = getattr(self.context, "set_theme", None)
                    if callable(set_theme):
                        try:
                            set_theme(mapped)
                        except Exception:
                            pass
            if self.on_theme_preview is not None and (
                knob.name == "theme" or key.endswith(".theme")
            ):
                try:
                    self.on_theme_preview(value)
                except Exception:
                    pass

        def _set_message(self, message: str, tone: str = "info") -> None:
            self._message = message
            self._message_tone = tone
            if self.context is not None:
                notify = getattr(self.context, "notify", None)
                if callable(notify):
                    try:
                        notify(message, tone)
                        return
                    except Exception:
                        pass
            app = getattr(self, "app", None)
            if app is not None and hasattr(app, "notify"):
                try:
                    severity = (
                        "warning"
                        if tone == "warning"
                        else ("error" if tone == "error" else "information")
                    )
                    app.notify(message, severity=severity, timeout=4)
                except Exception:
                    pass

        # -- events ------------------------------------------------------
        async def on_input_changed(self, event: Any) -> None:
            if self._building:
                return
            input_widget = getattr(event, "input", None)
            input_id = getattr(input_widget, "id", "") or ""
            if input_id == "ss-search":
                event.stop()
                self.vm.set_query(getattr(event, "value", ""))
                await self._rebuild_rows()
                return
            if input_id.startswith("ss-field-"):
                event.stop()
                row = self._row_from_control(input_widget)
                if row is not None:
                    self._apply_edit(row, getattr(event, "value", ""))

        def on_checkbox_changed(self, event: Any) -> None:
            if self._building:
                return
            checkbox = getattr(event, "checkbox", None)
            checkbox_id = getattr(checkbox, "id", "") or ""
            if checkbox_id.startswith("ss-field-"):
                event.stop()
                row = self._row_from_control(checkbox)
                if row is not None:
                    self._apply_edit(row, bool(getattr(event, "value", False)))

        def on_select_changed(self, event: Any) -> None:
            if self._building:
                return
            select = getattr(event, "select", None)
            select_id = getattr(select, "id", "") or ""
            if not select_id.startswith("ss-field-"):
                return
            event.stop()
            value = getattr(event, "value", None)
            if value is None:
                return
            row = self._row_from_control(select)
            if row is not None:
                self._apply_edit(row, str(value))

        async def on_list_view_selected(self, event: Any) -> None:
            if self._building:
                return
            list_view = getattr(event, "list_view", None)
            if getattr(list_view, "id", "") != "ss-tag-list":
                return
            event.stop()
            item = getattr(event, "item", None)
            item_id = getattr(item, "id", "") or ""
            if item_id == "ss-tag-all":
                self.vm.set_tag(None)
            elif item_id.startswith("ss-tag-"):
                try:
                    index = int(item_id.rsplit("-", 1)[1])
                    tag = self._tag_by_index.get(index)
                except ValueError:
                    tag = None
                if tag:
                    self.vm.set_tag(tag)
            await self._rebuild_rows()

        async def on_tree_node_selected(self, event: Any) -> None:
            node = getattr(event, "node", None)
            data = getattr(node, "data", None)
            if not isinstance(data, (tuple, list)) or not data:
                return
            event.stop()
            try:
                if data[0] == "section" and len(data) >= 2:
                    self.vm.select_section(str(data[1]))
                elif data[0] == "group" and len(data) >= 3:
                    self.vm.select_group(str(data[1]), str(data[2]))
                else:
                    return
            except Exception as exc:
                self._set_message(f"Navigation failed: {exc}", "error")
                return
            self._populate_tags()
            await self._rebuild_rows()

        def on_click(self, event: Any) -> None:
            try:
                widget = getattr(event, "widget", None)
                current = widget
                while current is not None:
                    if isinstance(current, KnobRow):
                        self.vm.select_knob(current.knob.key)
                        self._update_detail()
                        self._update_impact()
                        self._update_chrome()
                        break
                    current = getattr(current, "parent", None)
            except Exception:
                pass

        # -- guard / actions ---------------------------------------------
        def _run_worker(self, coro: Any) -> None:
            try:
                self.run_worker(coro, group="ss-settings", exclusive=True)
            except Exception:
                try:
                    coro.close()
                except Exception:
                    pass

        def request_action(self, action: str, payload: Any = None, label: str = "") -> None:
            if action == "discard":
                self._run_worker(self._execute_action(action, payload))
                return
            if self.vm.guard.request(action, payload, label):
                self._run_worker(self._execute_action(action, payload))
                return
            try:
                dialog = ConfirmDialog(
                    self.vm.guard.pending_label or action,
                    dirty=self.store.dirty_count,
                    errors=self.store.validation_error_count(),
                )
                self.app.push_screen(dialog, callback=self._on_guard_result)
            except Exception:
                # Without a modal host, fall back to explicit cancellation.
                self.vm.guard.clear()
                self._set_message("Unsaved changes: save or discard first", "warning")

        def _on_guard_result(self, choice: Any) -> None:
            resolved = self.vm.guard.resolve(str(choice or "cancel"))
            if resolved is None:
                if str(choice).lower() == "save" and self.store.validation_error_count():
                    self._set_message("Save failed: fix validation errors first", "error")
                    self._refresh_all()
                return
            action, payload = resolved
            self._run_worker(self._execute_action(action, payload))

        async def _execute_action(self, action: str, payload: Any = None) -> None:
            store = self.store
            self._in_action = True
            try:
                if action == "discard":
                    store.discard_changes()
                    self._set_message("Discarded pending changes", "info")
                elif action == "reset_section":
                    section = payload or self.vm.section
                    if section:
                        count = store.reset_section(str(section))
                        self._set_message(
                            f"Reset {count} knob(s) in {section} to defaults (unsaved)",
                            "info",
                        )
                elif action == "reset_all":
                    count = store.reset_all()
                    self._set_message(
                        f"Reset {count} knob(s) to defaults (unsaved)", "info"
                    )
                elif action == "activate_profile":
                    store.set_active_profile(payload)
                    self._set_message(f"Active profile: {payload or '(none)'}", "success")
                elif action == "apply_profile":
                    result = store.apply_profile_to_pending(str(payload))
                    if result.ok:
                        tone = "warning" if result.warnings else "success"
                        message = result.message
                        if result.warnings:
                            message += f" ({len(result.warnings)} warning(s))"
                        self._set_message(message, tone)
                    else:
                        self._set_message(result.message, "error")
                elif action == "activate_preset":
                    store.set_active_preset(payload)
                    self._set_message(f"Active preset: {payload or '(none)'}", "success")
                elif action == "apply_preset":
                    result = store.apply_preset(str(payload))
                    if result.ok:
                        tone = "warning" if result.warnings else "success"
                        message = result.message
                        if result.warnings:
                            message += f" ({len(result.warnings)} warning(s))"
                        self._set_message(message, tone)
                    else:
                        self._set_message(result.message, "error")
                elif action == "open_import":
                    await self._open_dialog(ImportExportScreen("import", store), self._handle_dialog_result)
                    return
                elif action == "close":
                    self._close_host()
                    return
                elif action == "quit":
                    self._quit_host()
                    return
                elif action == "reload":
                    store.reload()
                    self._set_message("Reloaded settings from disk", "info")
                else:
                    return
            except Exception as exc:
                self._set_message(f"{action} failed: {exc}", "error")
            finally:
                self._in_action = False
            self._populate_tree()
            self._populate_tags()
            self._populate_paths()
            await self._rebuild_rows()
            self._refresh_all()

        def _close_host(self) -> None:
            try:
                app = self.app
                if getattr(app, "is_standalone_settings", False):
                    app.exit()
                elif len(getattr(app, "screen_stack", [])) > 1:
                    app.pop_screen()
                else:
                    app.exit()
            except Exception:
                pass

        def _quit_host(self) -> None:
            try:
                self.app.exit()
            except Exception:
                pass

        async def _open_dialog(self, dialog: Any, callback: Callable[[Any], None]) -> None:
            try:
                self.app.push_screen(dialog, callback=callback)
            except Exception as exc:
                self._set_message(f"Could not open dialog: {exc}", "error")
                self._refresh_all()

        def _handle_dialog_result(self, result: Any) -> None:
            self._run_worker(self._handle_dialog_result_async(result))

        async def _handle_dialog_result_async(self, result: Any) -> None:
            if result is None:
                return
            if isinstance(result, ImportResult):
                if result.ok:
                    message = result.message
                    if result.warnings:
                        message += f" ({len(result.warnings)} warning(s))"
                    self._set_message(message, "warning" if result.warnings else "success")
                    self._notify_import_warnings(result.warnings)
                else:
                    self._set_message(result.message, "error")
            elif isinstance(result, ExportResult):
                self._set_message(result.message, "success" if result.ok else "error")
            elif isinstance(result, SaveResult):
                self._set_message(result.message, "success" if result.ok else "error")
            elif isinstance(result, OverlayApplyResult):
                self._set_message(result.message, "success" if result.ok else "error")
            elif isinstance(result, tuple) and len(result) >= 2:
                action, payload = result[0], result[1]
                self.request_action(str(action), payload, label=str(action).replace("_", " "))
                return
            self._populate_tree()
            self._populate_tags()
            self._populate_paths()
            await self._rebuild_rows()
            self._refresh_all()

        def _notify_import_warnings(self, warnings: tuple[str, ...]) -> None:
            if not warnings:
                return
            try:
                self._set_message(
                    self._message + " · " + warnings[0]
                    + (f" (+{len(warnings) - 1} more)" if len(warnings) > 1 else ""),
                    "warning",
                )
            except Exception:
                pass

        # -- button/action handlers --------------------------------------
        async def on_button_pressed(self, event: Any) -> None:
            button = getattr(event, "button", None)
            button_id = getattr(button, "id", "") or ""
            if not button_id.startswith("ss-"):
                return
            event.stop()
            if button_id == "ss-save":
                await self._save_async()
            elif button_id == "ss-discard":
                self.request_action("discard", label="Discard pending changes")
            elif button_id == "ss-revert":
                await self._revert_selected()
            elif button_id == "ss-reset-section":
                self.request_action(
                    "reset_section",
                    self.vm.section,
                    label=f"Reset section {self.vm.section}",
                )
            elif button_id == "ss-reset-all":
                self.request_action("reset_all", label="Reset all knobs")
            elif button_id == "ss-profiles":
                await self._open_dialog(ProfilesScreen(self.store), self._handle_dialog_result)
            elif button_id == "ss-presets":
                await self._open_dialog(PresetsScreen(self.store), self._handle_dialog_result)
            elif button_id == "ss-import":
                self.request_action("open_import", label="Import settings")
            elif button_id == "ss-export":
                await self._open_dialog(
                    ImportExportScreen("export", self.store), self._handle_dialog_result
                )
            elif button_id == "ss-scope":
                await self._cycle_scope()
            elif button_id.startswith("ss-revert-"):
                try:
                    index = int(button_id.rsplit("-", 1)[1])
                except ValueError:
                    return
                await self._revert_index(index)
            elif button_id.startswith("ss-reset-"):
                try:
                    index = int(button_id.rsplit("-", 1)[1])
                except ValueError:
                    return
                await self._reset_index(index)

        async def _save_async(self) -> SaveResult:
            result = self.store.save()
            if result.ok:
                self._set_message(result.message, "success")
                self._persist_context_theme()
            else:
                self._set_message(result.message, "error")
            self._populate_tree()
            self._populate_paths()
            await self._rebuild_rows()
            self._refresh_all()
            return result

        async def _revert_selected(self) -> None:
            key = self.vm.knob_key
            if key is None:
                return
            ok, message = self.store.revert_knob(key)
            if ok:
                self._set_message(f"Reverted {key} to saved value", "info")
            else:
                self._set_message(f"{key}: {message}", "error")
            self._live_apply(key)
            await self._rebuild_rows()

        async def _revert_index(self, index: int) -> None:
            row = self._row_by_index.get(index)
            if row is None:
                return
            ok, message = self.store.revert_knob(row.knob.key)
            if ok:
                self._set_message(f"Reverted {row.knob.label} to saved value", "info")
            else:
                self._set_message(f"{row.knob.label}: {message}", "error")
            self._live_apply(row.knob.key)
            await self._rebuild_rows()

        async def _reset_index(self, index: int) -> None:
            row = self._row_by_index.get(index)
            if row is None:
                return
            ok, message = self.store.reset_knob(row.knob.key)
            if ok:
                self._set_message(f"Reset {row.knob.label} to default (unsaved)", "info")
            else:
                self._set_message(f"{row.knob.label}: {message}", "error")
            self._live_apply(row.knob.key)
            await self._rebuild_rows()

        async def _cycle_scope(self) -> None:
            order = list(WRITE_SCOPES)
            current = self.store.target_scope
            try:
                index = order.index(current)
            except ValueError:
                index = 0
            next_scope = order[(index + 1) % len(order)]
            self.store.set_target_scope(next_scope)
            self._set_message(
                f"Save target set to {next_scope}: {self.store.target_path()}", "info"
            )
            self._populate_paths()
            self._refresh_all()

        def _persist_context_theme(self) -> None:
            if self.context is None:
                return
            theme_keys = [
                knob
                for knob in self.store.schema.knobs
                if knob.name == "theme" or knob.key.endswith(".theme")
            ]
            if not theme_keys:
                return
            value = str(self.store.pending_value(theme_keys[0].key)).lower()
            mapped = (
                "dark"
                if value in ("dark", "midnight", "high-contrast", "amber")
                else "light"
                if value in ("light", "dawn", "monochrome", "auto")
                else None
            )
            if mapped is None:
                return
            set_theme = getattr(self.context, "set_theme", None)
            if callable(set_theme):
                try:
                    set_theme(mapped)
                except Exception:
                    pass

        # -- public actions / integration --------------------------------
        def action_save(self) -> None:
            self._run_worker(self._save_async())

        def action_search(self) -> None:
            self.focus_search()

        def focus_search(self) -> None:
            try:
                self.query_one("#ss-search", Input).focus()
            except Exception:
                pass

        def action_focus_tags(self) -> None:
            try:
                self.query_one("#ss-tag-list", ListView).focus()
            except Exception:
                pass

        def action_discard(self) -> None:
            self.request_action("discard", label="Discard pending changes")

        def action_reset_section(self) -> None:
            self.request_action(
                "reset_section",
                self.vm.section,
                label=f"Reset section {self.vm.section}",
            )

        def action_reset_all(self) -> None:
            self.request_action("reset_all", label="Reset all knobs")

        def action_profiles(self) -> None:
            self._run_worker(
                self._open_dialog(ProfilesScreen(self.store), self._handle_dialog_result)
            )

        def action_presets(self) -> None:
            self._run_worker(
                self._open_dialog(PresetsScreen(self.store), self._handle_dialog_result)
            )

        def action_import_config(self) -> None:
            self.request_action("open_import", label="Import settings")

        def action_export_config(self) -> None:
            self._run_worker(
                self._open_dialog(
                    ImportExportScreen("export", self.store), self._handle_dialog_result
                )
            )

        def action_reload(self) -> None:
            self.request_action("reload", label="Reload settings")

        def action_close(self) -> None:
            self.request_action("close", label="Close settings")

        def action_quit(self) -> None:
            self.request_action("quit", label="Quit settings")

        def refresh_data(self) -> None:
            if self._mounted:
                self._refresh_all()

    class SettingsStudioScreen(Screen):
        """Full-screen reusable settings screen for host applications."""

        DEFAULT_CSS = VIEW_CSS
        BINDINGS = [
            Binding("ctrl+s", "save", "Save"),
            Binding("ctrl+f", "search", "Search"),
            Binding("ctrl+p", "profiles", "Profiles"),
            Binding("ctrl+i", "import_config", "Import"),
            Binding("ctrl+e", "export_config", "Export"),
            Binding("ctrl+z", "discard", "Discard"),
            Binding("ctrl+r", "reset_section", "Reset section"),
            Binding("ctrl+shift+r", "reset_all", "Reset all"),
            Binding("escape", "close", "Close", show=False),
        ]

        def __init__(
            self,
            store: Optional[SettingsStore] = None,
            *,
            context: Any = None,
            adapter: Optional[A36Adapter] = None,
            show_chrome: bool = True,
            on_live_apply: Optional[Callable[[str, Any, Knob, SettingsStore], None]] = None,
            on_theme_preview: Optional[Callable[[Any], None]] = None,
            **kwargs: Any,
        ) -> None:
            super().__init__(**kwargs)
            self.store = store or SettingsStore()
            self.context = context
            self.adapter = adapter or detect_a36_adapter()
            self.show_chrome = show_chrome
            self.view = SettingsStudioView(
                self.store,
                context=context,
                adapter=self.adapter,
                on_live_apply=on_live_apply,
                on_theme_preview=on_theme_preview,
            )

        def compose(self) -> ComposeResult:
            if self.show_chrome:
                yield Header(show_clock=False)
            yield self.view
            if self.show_chrome:
                yield Footer()

        def on_mount(self) -> None:
            try:
                if self.show_chrome:
                    self.title = "QWAN Studio Settings"
                    self.sub_title = f"workspace {self.store.paths.workspace}"
            except Exception:
                pass

        def action_save(self) -> None:
            self.view.action_save()

        def action_search(self) -> None:
            self.view.action_search()

        def action_profiles(self) -> None:
            self.view.action_profiles()

        def action_presets(self) -> None:
            self.view.action_presets()

        def action_import_config(self) -> None:
            self.view.action_import_config()

        def action_export_config(self) -> None:
            self.view.action_export_config()

        def action_discard(self) -> None:
            self.view.action_discard()

        def action_reset_section(self) -> None:
            self.view.action_reset_section()

        def action_reset_all(self) -> None:
            self.view.action_reset_all()

        def action_close(self) -> None:
            self.view.action_close()

    class SettingsStudioApp(App):
        """Standalone Textual app hosting the reusable settings view."""

        TITLE = "QWAN Studio Settings"
        CSS = VIEW_CSS
        is_standalone_settings = True
        BINDINGS = [
            Binding("ctrl+s", "save", "Save"),
            Binding("ctrl+f", "search", "Search"),
            Binding("ctrl+p", "profiles", "Profiles"),
            Binding("ctrl+i", "import_config", "Import"),
            Binding("ctrl+e", "export_config", "Export"),
            Binding("ctrl+z", "discard", "Discard"),
            Binding("ctrl+r", "reset_section", "Reset section"),
            Binding("ctrl+shift+r", "reset_all", "Reset all"),
            Binding("ctrl+q", "quit", "Quit"),
        ]

        def __init__(
            self,
            store: Optional[SettingsStore] = None,
            *,
            context: Any = None,
            adapter: Optional[A36Adapter] = None,
            workspace: Any = None,
            target_scope: str = "user",
            active_profile: Optional[str] = None,
            active_preset: Optional[str] = None,
            on_live_apply: Optional[Callable[[str, Any, Knob, SettingsStore], None]] = None,
            on_theme_preview: Optional[Callable[[Any], None]] = None,
            **kwargs: Any,
        ) -> None:
            super().__init__(**kwargs)
            if store is None:
                store = SettingsStore(
                    paths=SettingsPaths.discover(workspace=str(workspace) if workspace else None),
                    target_scope=target_scope,
                    active_profile=active_profile,
                    active_preset=active_preset,
                )
            self.store = store
            self.context = context
            self.adapter = adapter or detect_a36_adapter()
            if self.adapter.extra_css:
                self.CSS = VIEW_CSS + "\n" + self.adapter.extra_css
            self.view = SettingsStudioView(
                self.store,
                context=context,
                adapter=self.adapter,
                on_live_apply=on_live_apply,
                on_theme_preview=on_theme_preview,
            )

        def compose(self) -> ComposeResult:
            yield Header(show_clock=False)
            yield self.view
            yield Footer()

        def on_mount(self) -> None:
            try:
                self.title = "QWAN Studio Settings"
                self.sub_title = f"workspace {self.store.paths.workspace}"
            except Exception:
                pass

        def action_save(self) -> None:
            self.view.action_save()

        def action_search(self) -> None:
            self.view.action_search()

        def action_profiles(self) -> None:
            self.view.action_profiles()

        def action_presets(self) -> None:
            self.view.action_presets()

        def action_import_config(self) -> None:
            self.view.action_import_config()

        def action_export_config(self) -> None:
            self.view.action_export_config()

        def action_discard(self) -> None:
            self.view.action_discard()

        def action_reset_section(self) -> None:
            self.view.action_reset_section()

        def action_reset_all(self) -> None:
            self.view.action_reset_all()

        def action_quit(self) -> None:
            self.view.action_quit()

    def _resolve_store(
        context: Any = None,
        manager: Any = None,
        *,
        schema: Optional[KnobSchema] = None,
        paths: Optional[SettingsPaths] = None,
        workspace: Any = None,
        target_scope: str = "user",
        active_profile: Optional[str] = None,
        active_preset: Optional[str] = None,
        env: Optional[dict[str, str]] = None,
        cli_overrides: Optional[dict[str, Any]] = None,
        schema_path: Any = None,
    ) -> SettingsStore:
        if isinstance(manager, SettingsStore):
            return manager
        workspace_value = workspace
        if workspace_value is None and context is not None:
            workspace_value = getattr(context, "workspace", None)
            if workspace_value is None:
                state = getattr(context, "state", None)
                workspace_value = getattr(state, "workspace", None) if state is not None else None
        resolved_paths = paths or SettingsPaths.discover(
            workspace=str(workspace_value) if workspace_value else None,
            env=env,
        )
        return SettingsStore(
            schema=schema,
            paths=resolved_paths,
            env=env,
            cli_overrides=cli_overrides,
            target_scope=target_scope,
            active_profile=active_profile,
            active_preset=active_preset,
            schema_path=schema_path,
        )

    def create_view(
        context: Any = None,
        manager: Any = None,
        *,
        schema: Optional[KnobSchema] = None,
        paths: Optional[SettingsPaths] = None,
        workspace: Any = None,
        target_scope: str = "user",
        active_profile: Optional[str] = None,
        active_preset: Optional[str] = None,
        env: Optional[dict[str, str]] = None,
        cli_overrides: Optional[dict[str, Any]] = None,
        schema_path: Any = None,
        adapter: Optional[A36Adapter] = None,
        on_live_apply: Optional[Callable[[str, Any, Knob, SettingsStore], None]] = None,
        on_theme_preview: Optional[Callable[[Any], None]] = None,
        **kwargs: Any,
    ) -> "SettingsStudioView":
        """Factory consumed by host shells / A30-style view loaders."""

        store = _resolve_store(
            context=context,
            manager=manager,
            schema=schema,
            paths=paths,
            workspace=workspace,
            target_scope=target_scope,
            active_profile=active_profile,
            active_preset=active_preset,
            env=env,
            cli_overrides=cli_overrides,
            schema_path=schema_path,
        )
        return SettingsStudioView(
            store,
            context=context,
            adapter=adapter or detect_a36_adapter(),
            on_live_apply=on_live_apply,
            on_theme_preview=on_theme_preview,
            **kwargs,
        )

    def build_view(context: Any = None, manager: Any = None, **kwargs: Any) -> "SettingsStudioView":
        return create_view(context=context, manager=manager, **kwargs)

    def make_view(context: Any = None, manager: Any = None, **kwargs: Any) -> "SettingsStudioView":
        return create_view(context=context, manager=manager, **kwargs)

    def create_studio_view(context: Any = None, manager: Any = None, **kwargs: Any) -> "SettingsStudioView":
        return create_view(context=context, manager=manager, **kwargs)

    def mount(host: Any, context: Any = None, **kwargs: Any) -> "SettingsStudioView":
        """Mount the settings view into a host container (sync or async)."""

        view = create_view(context=context, **kwargs)
        mounted = host.mount(view)
        if hasattr(mounted, "__await__"):
            return mounted  # type: ignore[return-value]
        return view

    StudioView = SettingsStudioView
    studio_view = SettingsStudioView

else:  # pragma: no cover - Textual unavailable

    def create_view(context: Any = None, manager: Any = None, **kwargs: Any) -> Any:
        raise RuntimeError(
            "Textual is required for the interactive Studio settings view; "
            "use render_settings_plain() or the --plain CLI mode instead."
        )

    build_view = create_view
    make_view = create_view
    create_studio_view = create_view
    mount = create_view
    SettingsStudioView = None  # type: ignore[assignment,misc]
    SettingsStudioScreen = None  # type: ignore[assignment,misc]
    SettingsStudioApp = None  # type: ignore[assignment,misc]
    ProfilesScreen = None  # type: ignore[assignment,misc]
    PresetsScreen = None  # type: ignore[assignment,misc]
    ImportExportScreen = None  # type: ignore[assignment,misc]
    ConfirmDialog = None  # type: ignore[assignment,misc]
    KnobRow = None  # type: ignore[assignment,misc]
    StudioView = None  # type: ignore[assignment,misc]
    studio_view = None  # type: ignore[assignment,misc]


__all__ = [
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
