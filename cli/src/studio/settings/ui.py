"""Textual UI for the QWAN Studio settings / preferences view.

The module imports Textual lazily/optionally so importing the settings model
in a non-TUI environment never fails.  When Textual is available it exposes:

* :class:`SettingsWorkspace` — reusable settings panel body.
* :class:`SettingsView` — embeddable widget used by ``qwan studio`` (A30).
* :class:`SettingsScreen` — full-screen reusable settings screen.
* :class:`SettingsApp` — standalone Textual application.
* :class:`KeymapEditorScreen` / :class:`ConfigDialog` — modal editors.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Optional

from .config import (
    SOURCE_LABELS,
    ExportResult,
    ImportResult,
    SaveResult,
    SettingsManager,
    SettingsPaths,
    infer_format,
)
from .keymap import (
    KEYMAP_ACTION_BY_ID,
    KEYMAP_ACTIONS,
    KeymapError,
    chord_from_textual_key,
)
from .render import source_badge
from .schema import (
    DEFAULT_SETTINGS_SCHEMA,
    SettingField,
    SettingKind,
    SettingsValidationError,
)
from .theme import (
    ThemePalette,
    resolve_theme,
    render_preview_text,
    studio_theme_name,
)

try:  # optional TUI dependency
    from rich.markup import escape as rich_escape
    from rich.text import Text as RichText
    from textual.app import App, ComposeResult
    from textual.binding import Binding
    from textual.containers import Horizontal, Vertical, VerticalScroll
    from textual.screen import ModalScreen, Screen
    from textual.widgets import Button, Checkbox, Footer, Header, Input, ListView, ListItem, Select, Static

    TEXTUAL_AVAILABLE = True
except Exception:  # pragma: no cover - fallback path
    TEXTUAL_AVAILABLE = False
    rich_escape = None
    RichText = None
    App = object  # type: ignore[assignment,misc]
    ComposeResult = Any  # type: ignore[assignment,misc]
    Binding = None  # type: ignore[assignment]

    class _MissingWidget:  # type: ignore[no-redef]
        pass


SOURCE_STYLES: dict[str, str] = {
    "default": "dim",
    "system": "blue",
    "user": "cyan",
    "project": "magenta",
    "env": "yellow",
    "cli": "bold red",
}

BADGE_WIDTH = 9


def _esc(value: Any) -> str:
    if rich_escape is None:
        return str(value)
    return str(rich_escape(str(value)))


def _badge_markup(source: str, *, dirty: bool = False) -> str:
    label = SOURCE_LABELS.get(source, source.upper())
    style = SOURCE_STYLES.get(source, "white")
    mark = "*" if dirty else ""
    return f"[{style}]{_esc(label)}{mark}[/{style}]"


def _theme_matches(name: str) -> str:
    return studio_theme_name(name)


SETTINGS_CSS = """
#st-workspace {
    height: 1fr;
    layout: vertical;
}
#st-topbar {
    height: auto;
    padding: 0 1;
    layout: horizontal;
    align-vertical: middle;
}
#st-title {
    width: 22;
    height: auto;
}
#st-search {
    width: 1fr;
    height: 3;
}
#st-dirty-badge {
    width: auto;
    height: auto;
    padding: 0 1;
    color: $warning;
    text-style: bold;
}
#st-top-actions {
    width: auto;
    height: auto;
    layout: horizontal;
}
.st-btn {
    min-width: 10;
    height: 3;
    margin: 0 0 0 1;
}
#st-body {
    height: 1fr;
    layout: horizontal;
}
#st-sidebar {
    width: 26;
    height: 1fr;
    border: round $primary;
    padding: 0 1;
}
#st-category-list {
    height: 1fr;
}
#st-paths-mini {
    height: auto;
    color: $text-muted;
    padding: 1 0 0 0;
}
#st-rows-scroll {
    width: 1fr;
    height: 1fr;
    border: round $primary;
    padding: 0 1;
}
#st-rows {
    height: auto;
}
.st-row {
    height: auto;
    border-bottom: solid $boost;
}
.st-row-main {
    height: auto;
    layout: horizontal;
    align-vertical: middle;
}
.st-row-label {
    width: 1fr;
    height: auto;
    padding: 0 1 0 0;
}
.st-row-control {
    width: 28;
    height: auto;
}
.st-input {
    width: 1fr;
}
.st-select {
    width: 1fr;
}
.st-badge {
    width: 10;
    height: auto;
    text-align: center;
    text-style: bold;
    padding: 0;
}
.st-row-reset {
    min-width: 8;
    width: 10;
    height: 3;
    margin: 0 0 0 1;
}
.st-row-dirty .st-row-label {
    color: $warning;
}
.st-error {
    height: auto;
    color: $error;
    padding: 0 0 0 2;
}
#st-detail-pane {
    width: 34;
    height: 1fr;
    border: round $primary;
    padding: 0 1;
}
#st-preview {
    height: auto;
}
#st-detail {
    height: auto;
    padding: 1 0 0 0;
}
#st-legend {
    height: auto;
    color: $text-muted;
    padding: 1 0 0 0;
}
#st-footer-bar {
    height: auto;
    padding: 0 1;
    layout: horizontal;
    align-vertical: middle;
}
#st-status {
    width: 1fr;
    height: auto;
    padding: 0 1;
    color: $text-muted;
}
.st-section-title {
    color: $text-muted;
    text-style: bold;
    height: auto;
    padding: 0 0 1 0;
}
#st-no-matches {
    color: $text-muted;
    padding: 2;
}
.st-keymap-card {
    height: auto;
    padding: 1 0;
    border-bottom: solid $boost;
}
.st-keymap-card-main {
    height: auto;
    layout: horizontal;
    align-vertical: middle;
}
.st-keymap-label {
    width: 1fr;
    height: auto;
}
#st-keymap-open-btn {
    min-width: 14;
    height: 3;
    margin: 0 0 0 1;
}
ModalScreen {
    align: center middle;
}
.st-dialog {
    width: 76;
    height: auto;
    max-height: 90%;
    border: round $primary;
    background: $surface;
    padding: 1 2;
}
.st-dialog-title {
    text-style: bold;
    height: auto;
    margin-bottom: 1;
}
.st-dialog-hint {
    color: $text-muted;
    height: auto;
    margin-top: 1;
}
.st-dialog-error {
    color: $error;
    height: auto;
    margin-top: 1;
}
.st-dialog-actions {
    height: auto;
    layout: horizontal;
    align-horizontal: right;
    margin-top: 1;
}
.st-dialog-field {
    height: auto;
    margin-bottom: 1;
}
.st-field-label {
    color: $text-muted;
    height: auto;
}
#st-km-dialog {
    width: 92;
    height: 88%;
}
#st-km-body {
    height: 1fr;
    layout: horizontal;
}
#st-km-list-pane {
    width: 1fr;
    height: 1fr;
    border: round $primary;
    padding: 0 1;
}
#st-km-list {
    height: 1fr;
}
#st-km-editor-pane {
    width: 36;
    height: 1fr;
    border: round $primary;
    padding: 0 1;
}
#st-km-detail {
    height: auto;
    padding: 0 0 1 0;
}
#st-km-error {
    color: $error;
    height: auto;
    padding: 0 0 1 0;
}
#st-km-conflicts {
    height: auto;
    color: $warning;
    padding: 1 0 0 0;
}
#st-km-hint {
    color: $text-muted;
    height: auto;
    padding: 1 0 0 0;
}
"""


if TEXTUAL_AVAILABLE:

    class SettingRow(Vertical):
        """One schema-driven setting row with live indicator and reset."""

        def __init__(self, workspace: "SettingsWorkspace", field: SettingField, index: int) -> None:
            super().__init__(id=f"st-row-{index}", classes="st-row")
            self.workspace = workspace
            self.field = field
            self.index = index
            self.manager = workspace.manager
            self.control: Any = None
            self.control_id = f"st-field-{index}"
            self._lock = self.manager.resolution(field.key).locked

        def compose(self) -> ComposeResult:
            manager = self.manager
            field = self.field
            value = manager.pending_value(field.key)
            with Horizontal(classes="st-row-main"):
                yield Static(self._label_markup(), classes="st-row-label")
                with Horizontal(classes="st-row-control"):
                    if field.kind == SettingKind.TOGGLE:
                        self.control = Checkbox(
                            "On",
                            value=bool(value),
                            id=self.control_id,
                            classes="st-input st-toggle",
                        )
                    elif field.kind == SettingKind.SELECT:
                        options = [(choice.label, choice.value) for choice in field.choices]
                        select_value = value
                        if select_value not in field.choice_values():
                            select_value = field.default
                        self.control = Select(
                            options,
                            value=select_value,
                            allow_blank=False,
                            id=self.control_id,
                            classes="st-select",
                        )
                    else:
                        text_value = manager.pending_text(field.key)
                        placeholder = field.placeholder
                        if not placeholder and field.kind == SettingKind.NUMBER:
                            placeholder = "number"
                        self.control = Input(
                            value=text_value,
                            placeholder=placeholder,
                            id=self.control_id,
                            classes="st-input",
                        )
                    if self._lock:
                        try:
                            self.control.disabled = True
                        except Exception:
                            pass
                    yield self.control
                yield Static(self._badge_markup(), id=f"st-badge-{self.index}", classes="st-badge")
                reset_button = Button("Reset", id=f"st-reset-{self.index}", classes="st-row-reset")
                if self._lock:
                    try:
                        reset_button.disabled = True
                    except Exception:
                        pass
                yield reset_button
            yield Static(self._error_markup(), id=f"st-error-{self.index}", classes="st-error")

        def _label_markup(self) -> str:
            manager = self.manager
            field = self.field
            dirty = manager.is_dirty(field.key)
            marker = "* " if dirty else ""
            lock = "  [dim](locked)[/dim]" if self._lock else ""
            description = _esc(field.description)
            return (
                f"[bold]{_esc(marker + field.label)}[/bold]"
                f"  [dim]{_esc(field.key)}[/dim]{lock}\n"
                f"[dim]{description}[/dim]"
            )

        def _badge_markup(self) -> str:
            res = self.manager.resolution(self.field.key)
            dirty = self.manager.is_dirty(self.field.key)
            text = _badge_markup(res.source, dirty=dirty)
            if res.locked:
                text = text + "\n[dim]lock[/dim]"
            return text

        def _error_markup(self) -> str:
            manager = self.manager
            key = self.field.key
            error = manager.field_error(key)
            if error:
                return f"[red]{_esc(error)}[/red]"
            res = manager.resolution(key)
            if res.errors:
                return f"[yellow]{_esc('; '.join(res.errors))}[/yellow]"
            if self._lock:
                return f"[dim]{_esc('Managed by ' + res.source_label.lower() + ' layer')}[/dim]"
            return ""

        def refresh_indicator(self) -> None:
            try:
                res = self.manager.resolution(self.field.key)
                self._lock = res.locked
                self.query_one(".st-row-label", Static).update(self._label_markup())
                self.query_one(f"#st-badge-{self.index}", Static).update(self._badge_markup())
                self.query_one(f"#st-error-{self.index}", Static).update(self._error_markup())
                if self.manager.is_dirty(self.field.key):
                    self.add_class("st-row-dirty")
                else:
                    self.remove_class("st-row-dirty")
            except Exception:
                pass


    class KeymapCard(Vertical):
        """Entry point to the keymap editor shown in the Editor category."""

        def __init__(self, workspace: "SettingsWorkspace") -> None:
            super().__init__(id="st-keymap-card", classes="st-keymap-card")
            self.workspace = workspace
            self.manager = workspace.manager

        def compose(self) -> ComposeResult:
            with Horizontal(classes="st-keymap-card-main"):
                yield Static(self._label_markup(), id="st-keymap-label", classes="st-keymap-label")
                yield Button("Edit keymap", id="st-keymap-open-btn")
            yield Static(self._summary_markup(), id="st-keymap-summary", classes="st-error")

        def _label_markup(self) -> str:
            return (
                "[bold]Keymap editor[/bold]  [dim]editor.keymap[/dim]\n"
                "[dim]Rebind Studio and settings shortcuts; conflicts are detected before save.[/dim]"
            )

        def _summary_markup(self) -> str:
            manager = self.manager
            dirty = sum(1 for item in KEYMAP_ACTIONS if manager.is_keymap_dirty(item.action))
            conflicts = len(manager.keymap_conflicts())
            chord = manager.pending_keybinding("settings.keymap")
            summary = f"{len(KEYMAP_ACTIONS)} actions · keymap editor shortcut: {chord}"
            if dirty:
                summary += f" · {dirty} changed"
            if conflicts:
                summary += f" · {conflicts} conflict warning(s)"
            return f"[dim]{_esc(summary)}[/dim]"

        def refresh_indicator(self) -> None:
            try:
                self.query_one("#st-keymap-summary", Static).update(self._summary_markup())
            except Exception:
                pass


    class SettingsWorkspace(Vertical):
        """Reusable settings workspace widget (panel body)."""

        DEFAULT_CSS = SETTINGS_CSS

        def __init__(
            self,
            manager: Optional[SettingsManager] = None,
            *,
            context: Any = None,
            embedded: bool = False,
            on_theme_preview: Optional[Callable[[ThemePalette], None]] = None,
            **kwargs: Any,
        ) -> None:
            kwargs.setdefault("id", "st-workspace")
            super().__init__(**kwargs)
            self.manager = manager or SettingsManager()
            self.context = context
            self.embedded = embedded
            self.on_theme_preview = on_theme_preview
            self.selected_category: str = self.manager.schema.category_list()[0].name
            self.search_query: str = ""
            self._active_key: Optional[str] = None
            self._building: bool = False
            self._mounted: bool = False
            self._message: str = ""
            self._row_by_key: dict[str, SettingRow] = {}
            self._key_by_control: dict[str, str] = {}
            self._rows_by_index: dict[int, SettingRow] = {}
            self._keymap_card: Optional[KeymapCard] = None

        # -- composition -------------------------------------------------
        def compose(self) -> ComposeResult:
            with Horizontal(id="st-topbar"):
                yield Static(
                    "[bold]Settings[/bold]\n[dim]Studio preferences[/dim]",
                    id="st-title",
                )
                yield Input(
                    placeholder="Search settings... (Ctrl+F)",
                    id="st-search",
                )
                yield Static("", id="st-dirty-badge")
                with Horizontal(id="st-top-actions"):
                    yield Button("Discard", id="st-discard-btn", classes="st-btn")
                    yield Button("Save", id="st-save-btn", classes="st-btn")
            with Horizontal(id="st-body"):
                with Vertical(id="st-sidebar"):
                    yield Static("Categories", classes="st-section-title")
                    yield ListView(id="st-category-list")
                    yield Static("", id="st-paths-mini")
                with VerticalScroll(id="st-rows-scroll"):
                    yield Vertical(id="st-rows")
                with VerticalScroll(id="st-detail-pane"):
                    yield Static("", id="st-preview")
                    yield Static("", id="st-detail")
                    yield Static("", id="st-legend")
            with Horizontal(id="st-footer-bar"):
                yield Button("Reset all", id="st-reset-all-btn", classes="st-btn")
                yield Button("Import", id="st-import-btn", classes="st-btn")
                yield Button("Export", id="st-export-btn", classes="st-btn")
                yield Button("Scope: User", id="st-scope-btn", classes="st-btn")
                yield Static("", id="st-status")

        async def on_mount(self) -> None:
            self._mounted = True
            await self._populate_sidebar()
            await self._rebuild_rows()
            self._refresh_all_indicators()

        # -- sidebar / rows ----------------------------------------------
        async def _populate_sidebar(self) -> None:
            try:
                list_view = self.query_one("#st-category-list", ListView)
            except Exception:
                return
            try:
                list_view.clear()
            except Exception:
                pass
            categories = self.manager.schema.category_list()
            selected_index = 0
            for index, category in enumerate(categories):
                total = len(self.manager.schema.fields_for(category.name))
                if self.search_query.strip():
                    matches = len(self.manager.schema.search(self.search_query, category.name))
                    label = f"{category.title}  ({matches}/{total})"
                else:
                    label = f"{category.title}  ({total})"
                if category.name == self.selected_category:
                    selected_index = index
                try:
                    list_view.append(
                        ListItem(
                            Static(_esc(label)),
                            id=f"st-cat-{category.name}",
                        )
                    )
                except Exception:
                    pass
            try:
                list_view.index = selected_index
            except Exception:
                pass
            try:
                paths = self.manager.paths
                mini = (
                    f"Workspace:\n{_esc(paths.workspace)}\n\n"
                    f"Save target ({self.manager.target_scope}):\n{_esc(self.manager.target_path())}"
                )
                self.query_one("#st-paths-mini", Static).update(mini)
            except Exception:
                pass

        def _visible_fields(self) -> list[SettingField]:
            query = self.search_query.strip()
            if query:
                return self.manager.schema.search(query)
            return self.manager.schema.fields_for(self.selected_category)

        def _show_keymap_card(self) -> bool:
            query = self.search_query.strip().casefold()
            if query:
                tokens = query.split()
                haystack = (
                    "keymap keyboard shortcuts bindings editor keys chords "
                    + " ".join(item.label.lower() for item in KEYMAP_ACTIONS)
                )
                return all(token in haystack for token in tokens)
            return self.selected_category == "editor"

        async def _rebuild_rows(self) -> None:
            try:
                rows_box = self.query_one("#st-rows", Vertical)
            except Exception:
                return
            self._building = True
            self._row_by_key.clear()
            self._key_by_control.clear()
            self._rows_by_index.clear()
            self._keymap_card = None
            try:
                await rows_box.remove_children()
            except Exception:
                pass
            fields = self._visible_fields()
            widgets: list[Any] = []
            for index, field in enumerate(fields):
                row = SettingRow(self, field, index)
                widgets.append(row)
                self._row_by_key[field.key] = row
                self._key_by_control[row.control_id] = field.key
                self._rows_by_index[index] = row
            if self._show_keymap_card():
                card = KeymapCard(self)
                self._keymap_card = card
                widgets.append(card)
            if not widgets:
                widgets.append(
                    Static(
                        f"[dim]No settings match {_esc(self.search_query)!r}.[/dim]",
                        id="st-no-matches",
                    )
                )
            for widget in widgets:
                try:
                    await rows_box.mount(widget)
                except Exception:
                    pass
            self._building = False
            if fields:
                keys = [field.key for field in fields]
                if self._active_key not in keys:
                    self._active_key = keys[0]
            elif self._show_keymap_card():
                self._active_key = "keymap"
            else:
                self._active_key = None
            self._refresh_all_indicators()

        # -- indicators / detail / preview --------------------------------
        def _refresh_all_indicators(self) -> None:
            if not self._mounted:
                return
            for row in list(self._row_by_key.values()):
                row.refresh_indicator()
            if self._keymap_card is not None:
                self._keymap_card.refresh_indicator()
            self._update_chrome()
            self._update_detail()
            self._update_preview()

        def _update_chrome(self) -> None:
            manager = self.manager
            dirty = manager.dirty_count
            errors = manager.validation_error_count()
            try:
                badge = self.query_one("#st-dirty-badge", Static)
                if errors:
                    badge.update(f"[red]{errors} error(s)[/red]")
                elif dirty:
                    badge.update(f"[yellow]{dirty} unsaved[/yellow]")
                else:
                    badge.update("[green]saved[/green]")
            except Exception:
                pass
            try:
                save_btn = self.query_one("#st-save-btn", Button)
                save_btn.disabled = (not manager.has_dirty) or bool(manager.validation_errors())
                discard_btn = self.query_one("#st-discard-btn", Button)
                discard_btn.disabled = not manager.has_dirty
            except Exception:
                pass
            try:
                scope_btn = self.query_one("#st-scope-btn", Button)
                scope_btn.label = f"Scope: {manager.target_scope.title()}"
            except Exception:
                pass
            try:
                status = self.query_one("#st-status", Static)
                if self._message:
                    status.update(_esc(self._message))
                else:
                    saved = manager.last_saved_path or str(manager.target_path())
                    status.update(
                        _esc(
                            f"Save target: {saved} · Ctrl+S save · Ctrl+K keymap · / search"
                        )
                    )
            except Exception:
                pass

        def _set_active_key(self, key: Optional[str]) -> None:
            if key is None:
                return
            self._active_key = key
            self._update_detail()

        def _update_detail(self) -> None:
            try:
                widget = self.query_one("#st-detail", Static)
            except Exception:
                return
            text = RichText()
            key = self._active_key
            if key is None:
                text.append("Select a setting to inspect its layers and constraints.", style="dim")
                widget.update(text)
                return
            if key == "keymap":
                text.append("Keymap editor\n", style="bold")
                text.append(
                    "Edit keyboard shortcuts for Studio and settings actions. "
                    "Conflicts and malformed chords block saving until resolved.\n",
                    style="dim",
                )
                text.append("\nLayer order: CLI > ENV > project > user > system > default", style="dim")
                widget.update(text)
                return
            if key.startswith("keymap."):
                action = key[len("keymap."):]
                item = KEYMAP_ACTION_BY_ID.get(action)
                if item is None:
                    widget.update(RichText("Unknown keymap action"))
                    return
                res = self.manager.keymap_resolution(action)
                text.append(f"{item.label}\n", style="bold")
                text.append(f"{item.action}\n", style="dim")
                text.append(item.description + "\n\n")
                if res.locked:
                    text.append(f"Locked by {res.source_label} layer\n", style="yellow")
                for entry in res.layers:
                    value_text = str(entry.value) if entry.valid else f"invalid: {entry.error}"
                    text.append(f"  {source_badge(entry.layer):<8} ", style="bold")
                    text.append(f"{value_text:<18} ", style="cyan")
                    text.append(f"{entry.origin}\n", style="dim")
                widget.update(text)
                return
            field = self.manager.schema.find(key)
            if field is None:
                widget.update(text)
                return
            res = self.manager.resolution(field.key)
            category = self.manager.schema.category(field.category)
            text.append(f"{field.label}\n", style="bold")
            text.append(f"{field.key}  ·  {category.title}\n\n", style="dim")
            if field.description:
                text.append(field.description + "\n\n")
            if self.manager.is_invalid(field.key):
                text.append("Current input: ", style="bold")
                text.append(self.manager.pending_text(field.key) + "\n", style="red")
            else:
                text.append("Pending value: ", style="bold")
                text.append(field.format_value(self.manager.pending_value(field.key)) + "\n", style="cyan")
            text.append("Saved source: ", style="bold")
            text.append(f"{res.source_label}\n", style=SOURCE_STYLES.get(res.source, "white"))
            if res.locked:
                text.append(f"Locked by {res.source_label}; edit is disabled.\n", style="yellow")
            if field.hint_text():
                text.append(f"Constraints: {field.hint_text()}\n", style="dim")
            if not field.sensitive and field.env_names:
                text.append("Environment: " + ", ".join(field.env_names) + "\n", style="dim")
            error = self.manager.field_error(field.key)
            if error:
                text.append(f"Error: {error}\n", style="red")
            text.append("\nLayer stack (highest first):\n", style="bold")
            for entry in res.layers:
                if entry.valid:
                    value_text = field.format_value(entry.value)
                else:
                    value_text = f"invalid: {entry.error}"
                text.append(f"  {source_badge(entry.layer):<8} ", style=SOURCE_STYLES.get(entry.layer, "white"))
                text.append(f"{value_text}\n", style="cyan" if entry.valid else "red")
                if entry.origin and entry.layer != "default":
                    text.append(f"           {entry.origin}\n", style="dim")
            if res.errors:
                text.append("\nLayer warnings:\n", style="yellow")
                for warning in res.errors:
                    text.append(f"  • {warning}\n", style="yellow")
            widget.update(text)

        def _theme_values(self) -> tuple[str, str, bool]:
            manager = self.manager
            theme = str(manager.pending_value("appearance.theme"))
            accent = str(manager.pending_value("appearance.accent"))
            reduced = bool(manager.pending_value("terminal.reduced_motion"))
            return theme, accent, reduced

        def _update_preview(self) -> None:
            try:
                widget = self.query_one("#st-preview", Static)
            except Exception:
                return
            theme, accent, reduced = self._theme_values()
            palette = resolve_theme(theme, accent=accent)
            preview = render_preview_text(palette, reduced_motion=reduced, width=38)
            text = RichText()
            text.append("Live theme preview", style="bold")
            dirty_theme = self.manager.is_dirty("appearance.theme") or self.manager.is_dirty(
                "appearance.accent"
            )
            if dirty_theme:
                text.append("  (unsaved)", style="yellow")
            text.append("\n")
            if isinstance(preview, RichText):
                text.append_text(preview)
            else:
                text.append(str(preview))
            widget.update(text)
            try:
                legend = self.query_one("#st-legend", Static)
                legend.update(
                    "[dim]Source badges: DEFAULT · SYSTEM · USER · PROJECT · ENV · CLI\n"
                    "Dirty fields are marked with * · locked fields come from env/CLI layers.[/dim]"
                )
            except Exception:
                pass

        # -- editing -----------------------------------------------------
        def _row_from_control(self, control: Any) -> Optional[SettingRow]:
            control_id = getattr(control, "id", None) or ""
            key = self._key_by_control.get(control_id)
            if key is None:
                return None
            return self._row_by_key.get(key)

        def _apply_edit(self, row: SettingRow, raw: Any) -> None:
            if self._building:
                return
            key = row.field.key
            ok, _value, _error = self.manager.set_pending(key, raw)
            self._active_key = key
            self._message = f"{row.field.label}: {_error}" if (not ok and _error) else ""
            row.refresh_indicator()
            if key in ("appearance.theme", "appearance.accent", "terminal.reduced_motion"):
                self._update_preview()
                self._apply_theme_context(preview=True)
            self._update_chrome()
            self._update_detail()

        async def on_input_changed(self, event: Any) -> None:
            if self._building:
                return
            input_widget = getattr(event, "input", None)
            input_id = getattr(input_widget, "id", "") or ""
            if input_id == "st-search":
                event.stop()
                self.search_query = getattr(event, "value", "")
                await self._rebuild_rows()
                return
            if input_id.startswith("st-field-"):
                event.stop()
                row = self._row_from_control(input_widget)
                if row is not None:
                    self._apply_edit(row, getattr(event, "value", ""))

        def on_checkbox_changed(self, event: Any) -> None:
            if self._building:
                return
            checkbox = getattr(event, "checkbox", None)
            checkbox_id = getattr(checkbox, "id", "") or ""
            if checkbox_id.startswith("st-field-"):
                event.stop()
                row = self._row_from_control(checkbox)
                if row is not None:
                    self._apply_edit(row, bool(getattr(event, "value", False)))

        def on_select_changed(self, event: Any) -> None:
            if self._building:
                return
            select = getattr(event, "select", None)
            select_id = getattr(select, "id", "") or ""
            if not select_id.startswith("st-field-"):
                return
            event.stop()
            value = getattr(event, "value", None)
            if value is None:
                return
            row = self._row_from_control(select)
            if row is not None:
                self._apply_edit(row, str(value))

        async def on_list_view_selected(self, event: Any) -> None:
            list_view = getattr(event, "list_view", None)
            if getattr(list_view, "id", "") != "st-category-list":
                return
            event.stop()
            item = getattr(event, "item", None)
            item_id = getattr(item, "id", "") or ""
            if item_id.startswith("st-cat-"):
                category = item_id[len("st-cat-"):]
                self.selected_category = category
                if self.search_query:
                    self.search_query = ""
                    try:
                        search = self.query_one("#st-search", Input)
                        self._building = True
                        search.value = ""
                        self._building = False
                    except Exception:
                        self._building = False
                self._active_key = None
                await self._rebuild_rows()

        def on_click(self, event: Any) -> None:
            # Clicking a row label/area focuses the detail pane on that field.
            try:
                widget = getattr(event, "widget", None)
                current = widget
                while current is not None:
                    if isinstance(current, SettingRow):
                        self._set_active_key(current.field.key)
                        break
                    if isinstance(current, KeymapCard):
                        self._set_active_key("keymap")
                        break
                    current = getattr(current, "parent", None)
            except Exception:
                pass

        # -- context / notifications -------------------------------------
        def _notify(self, message: str, tone: str = "info") -> None:
            self._message = message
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
                    severity = "warning" if tone == "warning" else ("error" if tone == "error" else "information")
                    app.notify(message, severity=severity, timeout=4)
                except Exception:
                    pass

        def _apply_theme_context(self, *, preview: bool = True) -> None:
            theme, accent, reduced = self._theme_values()
            palette = resolve_theme(theme, accent=accent)
            if self.on_theme_preview is not None:
                try:
                    self.on_theme_preview(palette)
                except Exception:
                    pass
            if self.context is not None:
                set_theme = getattr(self.context, "set_theme", None)
                if callable(set_theme):
                    try:
                        set_theme(_theme_matches(theme))
                    except Exception:
                        pass

        def _persist_context_theme(self) -> None:
            if self.context is None:
                return
            theme = str(self.manager.pending_value("appearance.theme"))
            target = _theme_matches(theme)
            set_theme = getattr(self.context, "set_theme", None)
            if callable(set_theme):
                try:
                    set_theme(target)
                    return
                except Exception:
                    pass
            store = getattr(self.context, "store", None)
            if store is not None and hasattr(store, "set_theme"):
                try:
                    store.set_theme(target)
                except Exception:
                    pass

        # -- operations --------------------------------------------------
        async def _save_async(self) -> SaveResult:
            result = self.manager.save()
            if result.ok:
                self._message = result.message
                self._persist_context_theme()
                self._notify(result.message, "success")
                await self._populate_sidebar()
                await self._rebuild_rows()
                self._apply_theme_context()
            else:
                self._message = result.message
                self._notify(result.message, "error")
                self._update_chrome()
            return result

        async def _discard_async(self) -> None:
            self.manager.discard_changes()
            self._message = "Discarded pending changes"
            self._notify(self._message, "info")
            await self._populate_sidebar()
            await self._rebuild_rows()
            self._apply_theme_context()

        async def _reset_all_async(self) -> None:
            count = self.manager.reset_all()
            self._message = f"Reset {count} field(s) to defaults (unsaved)"
            self._notify(self._message, "info")
            await self._populate_sidebar()
            await self._rebuild_rows()
            self._update_preview()
            self._apply_theme_context()

        async def _reset_field_async(self, index: int) -> None:
            row = self._rows_by_index.get(index)
            if row is None:
                return
            ok, message = self.manager.reset_field(row.field.key)
            if ok:
                self._active_key = row.field.key
                self._message = f"Reset {row.field.label} to default (unsaved)"
            else:
                self._message = f"{row.field.label}: {message}"
            await self._rebuild_rows()
            if row.field.key in ("appearance.theme", "appearance.accent", "terminal.reduced_motion"):
                self._apply_theme_context()

        async def _cycle_scope_async(self) -> None:
            order = ["user", "project"]
            current = self.manager.target_scope
            if current not in order:
                next_scope = "user"
            else:
                next_scope = order[(order.index(current) + 1) % len(order)]
            self.manager.set_target_scope(next_scope)
            self._message = f"Save target set to {next_scope} config: {self.manager.target_path()}"
            await self._populate_sidebar()
            self._refresh_all_indicators()

        def _run_worker(self, coro: Any, group: str = "st-settings") -> None:
            try:
                self.run_worker(coro, group=group, exclusive=True)
            except Exception:
                # If a worker cannot run, close the coroutine cleanly.
                try:
                    coro.close()
                except Exception:
                    pass

        async def _open_config_dialog(self, mode: str) -> None:
            if not TEXTUAL_AVAILABLE:
                return
            dialog = ConfigDialog(mode, self.manager)
            try:
                self.app.push_screen(dialog, callback=self._handle_config_result)
            except Exception as exc:
                self._message = f"Could not open {mode} dialog: {exc}"
                self._update_chrome()

        def _handle_config_result(self, result: Any) -> None:
            if result is None:
                return
            self._run_worker(self._handle_config_result_async(result))

        async def _handle_config_result_async(self, result: Any) -> None:
            if result is None:
                return
            if isinstance(result, ImportResult):
                if result.ok:
                    self._message = result.message
                    if result.warnings:
                        self._message += f" ({len(result.warnings)} warning(s))"
                    self._notify(result.message, "success")
                    await self._populate_sidebar()
                    await self._rebuild_rows()
                    self._apply_theme_context()
                else:
                    self._message = result.message
                    self._notify(result.message, "error")
                    self._update_chrome()
            elif isinstance(result, ExportResult):
                self._message = result.message
                self._notify(result.message, "success" if result.ok else "error")
                self._update_chrome()
            elif isinstance(result, SaveResult):
                self._message = result.message
                self._update_chrome()

        async def _open_keymap_editor(self) -> None:
            if not TEXTUAL_AVAILABLE:
                return
            screen = KeymapEditorScreen(self.manager)
            try:
                self.app.push_screen(screen, callback=self._after_keymap_closed)
            except Exception as exc:
                self._message = f"Could not open keymap editor: {exc}"
                self._update_chrome()

        def _after_keymap_closed(self, _result: Any) -> None:
            self._run_worker(self._after_keymap_closed_async(True))

        async def _after_keymap_closed_async(self, _result: Any = True) -> None:
            self._message = "Keymap updated (unsaved)" if self.manager.has_dirty else "Keymap unchanged"
            await self._rebuild_rows()
            self._update_preview()

        # -- buttons / actions -------------------------------------------
        async def on_button_pressed(self, event: Any) -> None:
            button = getattr(event, "button", None)
            button_id = getattr(button, "id", "") or ""
            if not button_id.startswith("st-"):
                return
            event.stop()
            if button_id == "st-save-btn":
                await self._save_async()
            elif button_id == "st-discard-btn":
                await self._discard_async()
            elif button_id == "st-reset-all-btn":
                await self._reset_all_async()
            elif button_id == "st-import-btn":
                await self._open_config_dialog("import")
            elif button_id == "st-export-btn":
                await self._open_config_dialog("export")
            elif button_id == "st-scope-btn":
                await self._cycle_scope_async()
            elif button_id in ("st-keymap-btn", "st-keymap-open-btn"):
                await self._open_keymap_editor()
            elif button_id.startswith("st-reset-"):
                try:
                    index = int(button_id.rsplit("-", 1)[1])
                except ValueError:
                    return
                await self._reset_field_async(index)

        # public action methods used by SettingsScreen bindings
        def action_save(self) -> None:
            self._run_worker(self._save_async())

        def action_discard(self) -> None:
            self._run_worker(self._discard_async())

        def action_reset_all(self) -> None:
            self._run_worker(self._reset_all_async())

        def action_import(self) -> None:
            self._run_worker(self._open_config_dialog("import"))

        def action_export(self) -> None:
            self._run_worker(self._open_config_dialog("export"))

        def action_keymap(self) -> None:
            self._run_worker(self._open_keymap_editor())

        def action_scope(self) -> None:
            self._run_worker(self._cycle_scope_async())

        def focus_search(self) -> None:
            try:
                self.query_one("#st-search", Input).focus()
            except Exception:
                pass

        def refresh_data(self) -> None:
            if self._mounted:
                self._refresh_all_indicators()


    class SettingsView(SettingsWorkspace):
        """Embeddable Studio settings view (A30 ``studio.settings`` contract)."""

        def __init__(
            self,
            context: Any = None,
            manager: Optional[SettingsManager] = None,
            **kwargs: Any,
        ) -> None:
            if manager is None:
                workspace = None
                if context is not None:
                    workspace = getattr(context, "workspace", None)
                    if workspace is None:
                        state = getattr(context, "state", None)
                        workspace = getattr(state, "workspace", None) if state is not None else None
                paths = SettingsPaths.discover(workspace=str(workspace) if workspace else None)
                manager = SettingsManager(paths=paths)
            kwargs.pop("embedded", None)
            super().__init__(manager, context=context, embedded=True, **kwargs)


    class SettingsScreen(Screen):
        """Full-screen reusable settings screen."""

        DEFAULT_CSS = SETTINGS_CSS
        BINDINGS = [
            Binding("ctrl+s", "save", "Save"),
            Binding("ctrl+f", "search", "Search"),
            Binding("ctrl+k", "keymap", "Keymap"),
            Binding("ctrl+i", "import_config", "Import"),
            Binding("ctrl+e", "export_config", "Export"),
            Binding("ctrl+z", "discard", "Discard"),
            Binding("ctrl+shift+r", "reset_all", "Reset all"),
            Binding("escape", "close", "Close", show=False),
        ]

        def __init__(
            self,
            manager: Optional[SettingsManager] = None,
            *,
            context: Any = None,
            show_chrome: bool = True,
            on_theme_preview: Optional[Callable[[ThemePalette], None]] = None,
            **kwargs: Any,
        ) -> None:
            super().__init__(**kwargs)
            self.manager = manager or SettingsManager()
            self.context = context
            self.show_chrome = show_chrome
            self.on_theme_preview = on_theme_preview
            self.workspace = SettingsWorkspace(
                self.manager,
                context=context,
                on_theme_preview=on_theme_preview,
            )

        def compose(self) -> ComposeResult:
            if self.show_chrome:
                yield Header(show_clock=False)
            yield self.workspace
            if self.show_chrome:
                yield Footer()

        def on_mount(self) -> None:
            try:
                if self.show_chrome:
                    self.title = "QWAN Studio Settings"
                    self.sub_title = f"workspace {self.manager.paths.workspace}"
            except Exception:
                pass

        def action_save(self) -> None:
            self.workspace.action_save()

        def action_search(self) -> None:
            self.workspace.focus_search()

        def action_keymap(self) -> None:
            self.workspace.action_keymap()

        def action_import_config(self) -> None:
            self.workspace.action_import()

        def action_export_config(self) -> None:
            self.workspace.action_export()

        def action_discard(self) -> None:
            self.workspace.action_discard()

        def action_reset_all(self) -> None:
            self.workspace.action_reset_all()

        def action_close(self) -> None:
            try:
                app = self.app
                # In standalone mode the settings screen sits above Textual's
                # blank default screen, so closing should terminate the app.
                if getattr(app, "is_standalone_settings", False):
                    app.exit()
                elif len(getattr(app, "screen_stack", [])) > 1:
                    app.pop_screen()
                else:
                    app.exit()
            except Exception:
                pass


    class ConfigDialog(ModalScreen[Any]):
        """Import/export file and mode dialog."""

        DEFAULT_CSS = SETTINGS_CSS
        BINDINGS = [Binding("escape", "cancel", "Cancel", show=False)]

        def __init__(self, mode: str, manager: SettingsManager, **kwargs: Any) -> None:
            super().__init__(**kwargs)
            self.mode = "export" if mode == "export" else "import"
            self.manager = manager
            self._default_path = self._initial_path()

        def _initial_path(self) -> Path:
            if self.mode == "export":
                return self.manager.default_export_path()
            return self.manager.paths.workspace / "qwan-studio-settings.toml"

        def compose(self) -> ComposeResult:
            title = "Export settings" if self.mode == "export" else "Import settings"
            confirm_label = "Export" if self.mode == "export" else "Import"
            with Vertical(id="st-dialog", classes="st-dialog"):
                yield Static(title, classes="st-dialog-title")
                yield Static("File path", classes="st-field-label")
                yield Input(value=str(self._default_path), id="st-dialog-path", classes="st-dialog-field")
                if self.mode == "export":
                    yield Static("Format", classes="st-field-label")
                    yield Select(
                        [("TOML", "toml"), ("JSON", "json")],
                        value=infer_format(self._default_path),
                        allow_blank=False,
                        id="st-dialog-format",
                        classes="st-dialog-field",
                    )
                    yield Static("Export contents", classes="st-field-label")
                    yield Select(
                        [
                            ("Pending settings (full)", "pending"),
                            ("Saved effective settings", "effective"),
                            ("Overrides only", "overrides"),
                        ],
                        value="pending",
                        allow_blank=False,
                        id="st-dialog-mode",
                        classes="st-dialog-field",
                    )
                    hint = "Exports the current settings; validation errors block pending/overrides export."
                else:
                    yield Static("Format", classes="st-field-label")
                    yield Select(
                        [("TOML", "toml"), ("JSON", "json")],
                        value=infer_format(self._default_path),
                        allow_blank=False,
                        id="st-dialog-format",
                        classes="st-dialog-field",
                    )
                    yield Checkbox(
                        "Replace current pending values with defaults before importing",
                        value=False,
                        id="st-dialog-replace",
                        classes="st-dialog-field",
                    )
                    hint = (
                        "Imported values are validated and staged as unsaved changes. "
                        "Unknown keys are ignored with warnings."
                    )
                yield Static("", id="st-dialog-error", classes="st-dialog-error")
                yield Static(hint, classes="st-dialog-hint")
                with Horizontal(classes="st-dialog-actions"):
                    yield Button("Cancel", id="st-dialog-cancel")
                    yield Button(confirm_label, id="st-dialog-confirm")

        def on_mount(self) -> None:
            try:
                self.query_one("#st-dialog-path", Input).focus()
            except Exception:
                pass

        def _show_error(self, message: str) -> None:
            try:
                self.query_one("#st-dialog-error", Static).update(_esc(message))
            except Exception:
                pass

        def on_select_changed(self, event: Any) -> None:
            select = getattr(event, "select", None)
            if getattr(select, "id", "") != "st-dialog-format":
                return
            value = getattr(event, "value", None)
            if not value:
                return
            try:
                path_input = self.query_one("#st-dialog-path", Input)
                current = Path(path_input.value.strip()).expanduser()
                if current.suffix.lower() in (".toml", ".json"):
                    new_path = current.with_suffix("." + str(value))
                    path_input.value = str(new_path)
            except Exception:
                pass

        def _confirm(self) -> None:
            try:
                raw_path = self.query_one("#st-dialog-path", Input).value.strip()
                fmt_select = self.query_one("#st-dialog-format", Select)
                fmt = str(fmt_select.value or "toml")
            except Exception as exc:
                self._show_error(f"Could not read dialog fields: {exc}")
                return
            if not raw_path:
                self._show_error("Enter a file path")
                return
            path = Path(raw_path).expanduser()
            if self.mode == "export":
                try:
                    mode_select = self.query_one("#st-dialog-mode", Select)
                    mode = str(mode_select.value or "pending")
                except Exception:
                    mode = "pending"
                result = self.manager.export_to_file(path, fmt=fmt, mode=mode)
                if result.ok:
                    self.dismiss(result)
                else:
                    detail = result.message
                    if result.errors:
                        detail += ": " + "; ".join(f"{k}: {v}" for k, v in result.errors.items())
                    self._show_error(detail)
            else:
                try:
                    replace_checkbox = self.query_one("#st-dialog-replace", Checkbox)
                    replace = bool(replace_checkbox.value)
                except Exception:
                    replace = False
                result = self.manager.import_file(path, replace=replace, fmt=fmt)
                if result.ok:
                    self.dismiss(result)
                else:
                    detail = result.message
                    if result.errors:
                        detail = "; ".join(f"{k}: {v}" for k, v in result.errors.items())
                    self._show_error(detail)

        async def on_button_pressed(self, event: Any) -> None:
            button = getattr(event, "button", None)
            button_id = getattr(button, "id", "") or ""
            event.stop()
            if button_id == "st-dialog-cancel":
                self.dismiss(None)
            elif button_id == "st-dialog-confirm":
                self._confirm()

        def on_input_submitted(self, event: Any) -> None:
            event.stop()
            self._confirm()

        def action_cancel(self) -> None:
            self.dismiss(None)


    class KeymapEditorScreen(ModalScreen[bool]):
        """Interactive keymap editor with chord capture and conflict checks."""

        DEFAULT_CSS = SETTINGS_CSS
        BINDINGS = [Binding("escape", "close", "Close", show=False)]

        def __init__(self, manager: SettingsManager, **kwargs: Any) -> None:
            super().__init__(**kwargs)
            self.manager = manager
            self.selected_action = KEYMAP_ACTIONS[0].action
            self.capturing = False
            self._loading = False
            self._actions_by_index: list[str] = []

        def compose(self) -> ComposeResult:
            with Vertical(id="st-km-dialog", classes="st-dialog"):
                yield Static(
                    "Keymap editor  [dim]bindings from pending settings[/dim]",
                    classes="st-dialog-title",
                )
                with Horizontal(id="st-km-body"):
                    with Vertical(id="st-km-list-pane"):
                        yield Static("Actions", classes="st-section-title")
                        yield ListView(id="st-km-list")
                    with Vertical(id="st-km-editor-pane"):
                        yield Static("", id="st-km-detail")
                        yield Static("Chord", classes="st-field-label")
                        yield Input(placeholder="Ctrl+P", id="st-km-input")
                        with Horizontal(classes="st-dialog-actions"):
                            yield Button("Apply", id="st-km-apply")
                            yield Button("Capture", id="st-km-capture")
                        with Horizontal(classes="st-dialog-actions"):
                            yield Button("Reset action", id="st-km-reset")
                            yield Button("Reset all", id="st-km-reset-all")
                        yield Static("", id="st-km-error")
                        yield Static("", id="st-km-hint", classes="st-dialog-hint")
                        yield Static("", id="st-km-conflicts")
                with Horizontal(classes="st-dialog-actions"):
                    yield Button("Done", id="st-km-done")

        async def on_mount(self) -> None:
            await self._rebuild_list()
            self._load_action(self.selected_action)
            self._refresh_conflicts()

        def _item_label(self, action_id: str) -> str:
            item = KEYMAP_ACTION_BY_ID[action_id]
            manager = self.manager
            res = manager.keymap_resolution(action_id)
            chord = manager.pending_keybinding(action_id)
            dirty = "*" if manager.is_keymap_dirty(action_id) else " "
            error = manager.keymap_error_for(action_id)
            status = " [red]![/red]" if error else ""
            badge = _badge_markup(res.source)
            return (
                f"{dirty} [bold]{_esc(item.label)}[/bold]  "
                f"[cyan]{_esc(chord):<14}[/cyan] {badge}{status}\n"
                f"    [dim]{_esc(item.action)}[/dim]"
            )

        async def _rebuild_list(self) -> None:
            try:
                list_view = self.query_one("#st-km-list", ListView)
            except Exception:
                return
            self._loading = True
            try:
                list_view.clear()
            except Exception:
                pass
            self._actions_by_index = []
            selected_index = 0
            for index, item in enumerate(KEYMAP_ACTIONS):
                self._actions_by_index.append(item.action)
                if item.action == self.selected_action:
                    selected_index = index
                try:
                    list_view.append(
                        ListItem(
                            Static(self._item_label(item.action)),
                            id=f"st-km-action-{index}",
                        )
                    )
                except Exception:
                    pass
            try:
                list_view.index = selected_index
            except Exception:
                pass
            self._loading = False

        def _load_action(self, action_id: str) -> None:
            self.selected_action = action_id
            item = KEYMAP_ACTION_BY_ID.get(action_id)
            if item is None:
                return
            self._loading = True
            try:
                chord = self.manager.pending_keybinding(action_id)
                input_widget = self.query_one("#st-km-input", Input)
                input_widget.value = chord
                res = self.manager.keymap_resolution(action_id)
                detail = RichText()
                detail.append(f"{item.label}\n", style="bold")
                detail.append(f"{item.action}  ·  {item.group}\n", style="dim")
                detail.append(item.description + "\n")
                detail.append("Source: ", style="bold")
                detail.append(f"{source_badge(res.source)}", style=SOURCE_STYLES.get(res.source, "white"))
                if res.locked:
                    detail.append(" (locked)", style="yellow")
                detail.append("\nDefault: ", style="bold")
                detail.append(item.default)
                detail.append("\n")
                if res.errors:
                    detail.append("Layer warnings: " + "; ".join(res.errors) + "\n", style="yellow")
                self.query_one("#st-km-detail", Static).update(detail)
                error = self.manager.keymap_error_for(action_id)
                self.query_one("#st-km-error", Static).update(_esc(error))
                input_widget.disabled = res.locked
            except Exception:
                pass
            self._loading = False
            self._update_hint()

        def _update_hint(self) -> None:
            try:
                hint = self.query_one("#st-km-hint", Static)
                if self.capturing:
                    hint.update("[yellow]Press a key combination… Esc cancels capture.[/yellow]")
                else:
                    hint.update(
                        "[dim]Type a chord (e.g. Ctrl+Shift+R) and Apply, or use Capture. "
                        "Esc closes this editor.[/dim]"
                    )
            except Exception:
                pass

        def _refresh_conflicts(self) -> None:
            try:
                widget = self.query_one("#st-km-conflicts", Static)
                conflicts = self.manager.keymap_conflicts()
                if not conflicts:
                    widget.update("[dim]No keymap conflicts.[/dim]")
                else:
                    lines = ["[yellow]Conflicts to resolve before saving:[/yellow]"]
                    for issue in conflicts:
                        lines.append(
                            f"[yellow]  {_esc(issue.action)}: {_esc(issue.chord)} — {_esc(issue.message)}[/yellow]"
                        )
                    widget.update("\n".join(lines))
            except Exception:
                pass

        def _refresh_action_rows(self) -> None:
            # Rebuild list to refresh badges/conflict markers.
            self._run_worker(self._refresh_rows_async())

        async def _refresh_rows_async(self) -> None:
            await self._rebuild_list()
            self._load_action(self.selected_action)
            self._refresh_conflicts()

        def _run_worker(self, coro: Any) -> None:
            try:
                self.run_worker(coro, group="st-keymap", exclusive=True)
            except Exception:
                try:
                    coro.close()
                except Exception:
                    pass

        def on_list_view_selected(self, event: Any) -> None:
            if self._loading:
                return
            list_view = getattr(event, "list_view", None)
            if getattr(list_view, "id", "") != "st-km-list":
                return
            item = getattr(event, "item", None)
            item_id = getattr(item, "id", "") or ""
            if item_id.startswith("st-km-action-"):
                try:
                    index = int(item_id.rsplit("-", 1)[1])
                    action_id = self._actions_by_index[index]
                except (ValueError, IndexError):
                    return
                self.selected_action = action_id
                self.capturing = False
                self._load_action(action_id)

        def on_list_view_highlighted(self, event: Any) -> None:
            if self._loading:
                return
            list_view = getattr(event, "list_view", None)
            if getattr(list_view, "id", "") != "st-km-list":
                return
            item = getattr(event, "item", None)
            item_id = getattr(item, "id", "") or ""
            if item_id.startswith("st-km-action-"):
                try:
                    index = int(item_id.rsplit("-", 1)[1])
                    action_id = self._actions_by_index[index]
                except (ValueError, IndexError):
                    return
                self.selected_action = action_id
                self._load_action(action_id)

        def _apply_input(self) -> None:
            try:
                text = self.query_one("#st-km-input", Input).value
            except Exception:
                return
            ok, chord, error = self.manager.set_pending_keybinding(self.selected_action, text)
            if ok:
                self._loading = True
                try:
                    self.query_one("#st-km-input", Input).value = chord
                except Exception:
                    pass
                self._loading = False
                self._refresh_action_rows()
            else:
                try:
                    self.query_one("#st-km-error", Static).update(_esc(error))
                except Exception:
                    pass

        def on_button_pressed(self, event: Any) -> None:
            button = getattr(event, "button", None)
            button_id = getattr(button, "id", "") or ""
            event.stop()
            if button_id == "st-km-apply":
                self.capturing = False
                self._apply_input()
            elif button_id == "st-km-capture":
                self.capturing = True
                self._update_hint()
            elif button_id == "st-km-reset":
                ok, message = self.manager.reset_keybinding(self.selected_action)
                if not ok:
                    try:
                        self.query_one("#st-km-error", Static).update(_esc(message))
                    except Exception:
                        pass
                else:
                    self.capturing = False
                    self._refresh_action_rows()
            elif button_id == "st-km-reset-all":
                self.manager.reset_keymap()
                self.capturing = False
                self._refresh_action_rows()
            elif button_id == "st-km-done":
                self.dismiss(True)

        def on_input_submitted(self, event: Any) -> None:
            if getattr(event, "input", None) is not None:
                input_id = getattr(event.input, "id", "")
                if input_id == "st-km-input":
                    event.stop()
                    self.capturing = False
                    self._apply_input()

        def on_key(self, event: Any) -> None:
            key = getattr(event, "key", "")
            if self.capturing:
                event.prevent_default()
                event.stop()
                if key == "escape":
                    self.capturing = False
                    self._update_hint()
                    return
                character = getattr(event, "character", None)
                try:
                    chord = chord_from_textual_key(str(key), character)
                except KeymapError as exc:
                    self.capturing = False
                    try:
                        self.query_one("#st-km-error", Static).update(_esc(str(exc)))
                    except Exception:
                        pass
                    self._update_hint()
                    return
                self.capturing = False
                ok, canonical, error = self.manager.set_pending_keybinding(self.selected_action, chord)
                if ok:
                    self._loading = True
                    try:
                        self.query_one("#st-km-input", Input).value = canonical
                    except Exception:
                        pass
                    self._loading = False
                    self._refresh_action_rows()
                else:
                    try:
                        self.query_one("#st-km-error", Static).update(_esc(error))
                    except Exception:
                        pass
                    self._update_hint()
                return
            if key == "escape":
                event.prevent_default()
                event.stop()
                self.dismiss(True)

        def action_close(self) -> None:
            self.dismiss(True)


    class SettingsApp(App):
        """Standalone Textual app hosting the reusable settings screen."""

        TITLE = "QWAN Studio Settings"
        CSS = SETTINGS_CSS
        is_standalone_settings = True

        def __init__(
            self,
            manager: Optional[SettingsManager] = None,
            *,
            context: Any = None,
            workspace: Any = None,
            target_scope: str = "user",
            **kwargs: Any,
        ) -> None:
            super().__init__(**kwargs)
            if manager is None:
                manager = SettingsManager(
                    paths=SettingsPaths.discover(workspace=str(workspace) if workspace else None),
                    target_scope=target_scope,
                )
            self.manager = manager
            self.context = context

        def on_mount(self) -> None:
            self.push_screen(SettingsScreen(self.manager, context=self.context))


    def create_view(
        context: Any = None,
        manager: Optional[SettingsManager] = None,
        **kwargs: Any,
    ) -> SettingsView:
        """Factory consumed by A30's ``quarter studio`` optional view loader."""

        return SettingsView(context=context, manager=manager, **kwargs)


    def build_view(
        context: Any = None,
        manager: Optional[SettingsManager] = None,
        **kwargs: Any,
    ) -> SettingsView:
        return create_view(context=context, manager=manager, **kwargs)


    def make_view(
        context: Any = None,
        manager: Optional[SettingsManager] = None,
        **kwargs: Any,
    ) -> SettingsView:
        return create_view(context=context, manager=manager, **kwargs)


    def create_studio_view(
        context: Any = None,
        manager: Optional[SettingsManager] = None,
        **kwargs: Any,
    ) -> SettingsView:
        return create_view(context=context, manager=manager, **kwargs)


    studio_view = SettingsView
    StudioView = SettingsView

else:  # pragma: no cover - Textual unavailable

    def create_view(context: Any = None, manager: Any = None, **kwargs: Any) -> Any:
        raise RuntimeError(
            "Textual is required for the interactive settings view; "
            "use render_settings_plain() or the --plain mode instead."
        )

    build_view = create_view
    make_view = create_view
    create_studio_view = create_view
    SettingsWorkspace = None  # type: ignore[assignment,misc]
    SettingsView = None  # type: ignore[assignment,misc]
    SettingsScreen = None  # type: ignore[assignment,misc]
    SettingsApp = None  # type: ignore[assignment,misc]
    KeymapEditorScreen = None  # type: ignore[assignment,misc]
    ConfigDialog = None  # type: ignore[assignment,misc]
    StudioView = None  # type: ignore[assignment,misc]
    studio_view = None  # type: ignore[assignment,misc]
    SettingRow = None  # type: ignore[assignment,misc]
    KeymapCard = None  # type: ignore[assignment,misc]


__all__ = [
    "SETTINGS_CSS",
    "TEXTUAL_AVAILABLE",
    "ConfigDialog",
    "KeymapEditorScreen",
    "SettingRow",
    "SettingsApp",
    "SettingsScreen",
    "SettingsView",
    "SettingsWorkspace",
    "StudioView",
    "build_view",
    "create_studio_view",
    "create_view",
    "make_view",
]
