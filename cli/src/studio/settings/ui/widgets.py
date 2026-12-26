"""Optional Textual widgets/app for the searchable QWAN settings browser.

Textual is imported lazily/optionally.  When Textual is unavailable the module
still imports and exposes ``TEXTUAL_AVAILABLE = False`` plus a clear
``create_view()`` error; plain/Rich fallback rendering lives in
:mod:`.render`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Optional

from .controller import (
    ApplyOutcome,
    ExportOutcome,
    ImportOutcome,
    SaveOutcome,
    SettingsBrowserController,
)
from .knobs import KnobCatalog, KnobKind, load_catalog
from .render import (
    esc,
    render_diff_rich,
    render_filters_rich,
    render_knob_rich,
    render_preview_rich,
    render_status_rich,
)

try:  # optional TUI dependency
    from rich.markup import escape as _rich_escape  # noqa: F401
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
        ListItem,
        ListView,
        Select,
        Static,
    )

    TEXTUAL_AVAILABLE = True
except Exception:  # pragma: no cover - fallback path
    TEXTUAL_AVAILABLE = False
    App = object  # type: ignore[assignment,misc]
    ComposeResult = Any  # type: ignore[assignment,misc]
    Binding = None  # type: ignore[assignment]
    Horizontal = Vertical = VerticalScroll = object  # type: ignore[assignment,misc]
    ModalScreen = Screen = object  # type: ignore[assignment,misc]
    Button = Checkbox = Footer = Header = Input = ListItem = ListView = Select = Static = object  # type: ignore[assignment,misc]


SETTINGS_CSS = """
#sb-root, #sb-workspace {
    layout: vertical;
    height: 1fr;
}
#sb-topbar {
    layout: horizontal;
    height: auto;
    padding: 0 1;
}
#sb-title {
    width: auto;
    padding: 0 1 0 0;
}
#sb-search {
    width: 2fr;
}
#sb-profile, #sb-preset {
    width: 18;
}
#sb-body {
    layout: horizontal;
    height: 1fr;
}
#sb-sidebar {
    width: 34;
    height: 1fr;
    padding: 0 1;
}
#sb-main {
    width: 1fr;
    height: 1fr;
    padding: 0 1;
}
#sb-detail-pane {
    width: 44;
    height: 1fr;
    padding: 0 1;
}
.sb-heading {
    text-style: bold;
    height: auto;
}
#sb-sections {
    height: 12;
}
#sb-groups {
    height: 7;
}
#sb-tags {
    height: 9;
}
#sb-filter-toggles {
    height: auto;
    layout: horizontal;
}
#sb-status, #sb-filters {
    height: auto;
}
#sb-pagebar {
    height: auto;
    layout: horizontal;
}
#sb-page-info {
    width: 1fr;
    content-align: center middle;
}
#sb-results {
    height: 1fr;
}
#sb-detail, #sb-error, #sb-preview, #sb-diff, #sb-message {
    height: auto;
}
#sb-knob-controls {
    height: auto;
}
#sb-knob-actions {
    height: auto;
    layout: horizontal;
}
#sb-dialog {
    width: 70;
    height: auto;
    padding: 1 2;
    border: solid $accent;
}
#sb-dialog-title {
    text-style: bold;
    height: auto;
}
#sb-dialog-error {
    height: auto;
    color: red;
}
#sb-dialog-actions {
    height: auto;
    layout: horizontal;
}
"""


def resolve_workspace_settings_path(
    context: Any = None,
    manager: Any = None,
) -> Optional[Path]:
    """Resolve the project ``qwan.json`` path for an embedded Studio view."""

    workspace: Any = None
    if context is not None:
        workspace = getattr(context, "workspace", None)
        if workspace is None:
            state = getattr(context, "state", None)
            workspace = getattr(state, "workspace", None) if state is not None else None
    if workspace is None and manager is not None:
        paths = getattr(manager, "paths", None)
        workspace = getattr(paths, "workspace", None) if paths is not None else None
    if workspace is None:
        return None
    root = Path(workspace).expanduser()
    canonical = root / ".qwan" / "qwan.json"
    fallback = root / "qwan.json"
    if canonical.is_file() or not fallback.is_file():
        return canonical
    return fallback


def _spawn(widget: Any, coro: Any) -> None:
    try:
        widget.run_worker(coro, exclusive=False)
    except Exception:
        try:
            coro.close()
        except Exception:
            pass


if TEXTUAL_AVAILABLE:

    class JsonTransferDialog(ModalScreen[Any]):
        """Modal dialog for importing/exporting ``qwan.json`` documents."""

        DEFAULT_CSS = SETTINGS_CSS
        BINDINGS = [Binding("escape", "cancel_dialog", "Cancel", show=False)]

        def __init__(self, mode: str, controller: SettingsBrowserController, **kwargs: Any) -> None:
            super().__init__(**kwargs)
            self.mode = "export" if str(mode).lower() == "export" else "import"
            self.controller = controller

        def _default_path(self) -> Path:
            base = self.controller.settings_path.parent
            if self.mode == "export":
                return base / "qwan.export.json"
            return base / "qwan.import.json"

        def compose(self) -> ComposeResult:
            title = "Export settings JSON" if self.mode == "export" else "Import settings JSON"
            confirm = "Export" if self.mode == "export" else "Import"
            with Vertical(id="sb-dialog"):
                yield Static(esc(title), id="sb-dialog-title")
                yield Static("File path", classes="sb-heading")
                yield Input(value=str(self._default_path()), id="sb-dialog-path")
                if self.mode == "export":
                    yield Static("Contents", classes="sb-heading")
                    yield Select(
                        [
                            ("Overrides differing from defaults", "diff"),
                            ("All effective (pending) values", "pending"),
                            ("Saved overrides only", "saved"),
                        ],
                        value="diff",
                        allow_blank=False,
                        id="sb-dialog-mode",
                    )
                else:
                    yield Static(
                        "JSON text is validated against the schema and staged as unsaved edits; "
                        "unknown keys are ignored with warnings. Invalid files apply nothing.",
                        id="sb-dialog-hint",
                    )
                yield Static("", id="sb-dialog-error")
                with Horizontal(id="sb-dialog-actions"):
                    yield Button("Cancel", id="sb-dialog-cancel")
                    yield Button(confirm, id="sb-dialog-confirm")

        def on_mount(self) -> None:
            try:
                self.query_one("#sb-dialog-path", Input).focus()
            except Exception:
                pass

        def _show_error(self, message: str) -> None:
            try:
                self.query_one("#sb-dialog-error", Static).update(f"[red]{esc(message)}[/red]")
            except Exception:
                pass

        def _confirm(self) -> None:
            try:
                path_text = self.query_one("#sb-dialog-path", Input).value.strip()
            except Exception:
                path_text = ""
            if not path_text:
                self._show_error("Enter a file path.")
                return
            target = Path(path_text).expanduser()
            if self.mode == "export":
                mode = "diff"
                try:
                    mode_value = self.query_one("#sb-dialog-mode", Select).value
                    if isinstance(mode_value, str) and mode_value:
                        mode = mode_value
                except Exception:
                    pass
                result = self.controller.export_json(target, mode=mode)
                if result.ok:
                    self.dismiss(result)
                else:
                    detail = "; ".join(f"{key}: {msg}" for key, msg in result.errors.items())
                    self._show_error(result.message + (f" ({detail})" if detail else ""))
            else:
                result = self.controller.import_json_file(target, replace=False)
                if result.ok:
                    self.dismiss(result)
                else:
                    detail = "; ".join(f"{key}: {msg}" for key, msg in result.errors.items())
                    self._show_error(result.message + (f" ({detail})" if detail else ""))

        def on_button_pressed(self, event: Button.Pressed) -> None:
            button_id = getattr(event.button, "id", "") or ""
            if button_id == "sb-dialog-cancel":
                event.stop()
                self.dismiss(None)
            elif button_id == "sb-dialog-confirm":
                event.stop()
                self._confirm()

        def on_input_submitted(self, event: Any) -> None:
            if getattr(getattr(event, "input", None), "id", "") == "sb-dialog-path":
                event.stop()
                self._confirm()

        def action_cancel_dialog(self) -> None:
            self.dismiss(None)


    class SettingsBrowserWorkspace(Vertical):
        """Searchable, paged settings browser with schema-driven editors."""

        DEFAULT_CSS = SETTINGS_CSS
        PAGE_SIZE = 30
        BINDINGS = [
            Binding("ctrl+s", "save", "Save"),
            Binding("ctrl+f", "search", "Search"),
            Binding("ctrl+z", "discard", "Discard"),
            Binding("ctrl+r", "reset_selected", "Reset knob"),
            Binding("ctrl+shift+r", "reset_all", "Reset all"),
            Binding("ctrl+t", "toggle_favorite", "Favorite"),
            Binding("ctrl+i", "import", "Import"),
            Binding("ctrl+e", "export", "Export"),
            Binding("ctrl+n", "next_knob", "Next"),
            Binding("ctrl+p", "previous_knob", "Previous"),
            Binding("f5", "revert_selected", "Revert"),
        ]

        def __init__(
            self,
            controller: Optional[SettingsBrowserController] = None,
            *,
            context: Any = None,
            catalog: Optional[KnobCatalog] = None,
            schema_path: Optional["str | Path"] = None,
            settings_path: Optional["str | Path"] = None,
            prefs_path: Optional["str | Path"] = None,
            manager: Any = None,
            embedded: bool = False,
            page_size: Optional[int] = None,
            on_theme_preview: Optional[Callable[[Any], None]] = None,
            **kwargs: Any,
        ) -> None:
            kwargs.pop("target_scope", None)
            kwargs.setdefault("id", "sb-workspace")
            super().__init__(**kwargs)
            if controller is None:
                controller = SettingsBrowserController(
                    catalog=catalog,
                    schema_path=schema_path,
                    settings_path=settings_path,
                    prefs_path=prefs_path,
                )
            self.controller = controller
            self.context = context
            self.manager = manager
            self.embedded = embedded
            self.on_theme_preview = on_theme_preview
            self.page_size = max(1, int(page_size or self.PAGE_SIZE))
            self.page = 0
            self._mounted = False
            self._building = False
            self._section_items: list[Optional[str]] = []
            self._group_items: list[Optional[str]] = []
            self._tag_items: list[str] = []
            self._result_items: list[str] = []
            self._message = ""

        # -- composition -------------------------------------------------
        def compose(self) -> ComposeResult:
            controller = self.controller
            profile_options = [("(no profile)", "")] + [
                (name, name) for name in controller.profile_names()
            ]
            preset_options = [("(no preset)", "")] + [
                (name, name) for name in controller.preset_names()
            ]
            with Horizontal(id="sb-topbar"):
                yield Static("[bold]Settings[/bold]", id="sb-title")
                yield Input(
                    value=controller.query,
                    placeholder="Search 1000+ knobs... (Ctrl+F)",
                    id="sb-search",
                )
                yield Select(
                    profile_options,
                    value=controller.active_profile or "",
                    allow_blank=False,
                    id="sb-profile",
                )
                yield Select(
                    preset_options,
                    value=controller.active_preset or "",
                    allow_blank=False,
                    id="sb-preset",
                )
                yield Button("Save", id="sb-save")
                yield Button("Discard", id="sb-discard")
                yield Button("Import", id="sb-import")
                yield Button("Export", id="sb-export")
            with Horizontal(id="sb-body"):
                with Vertical(id="sb-sidebar"):
                    yield Static("Sections", classes="sb-heading")
                    yield ListView(id="sb-sections")
                    yield Static("Groups", classes="sb-heading")
                    yield ListView(id="sb-groups")
                    yield Static("Tags", classes="sb-heading")
                    yield ListView(id="sb-tags")
                    with Horizontal(id="sb-filter-toggles"):
                        yield Button("Favorites", id="sb-fav-filter")
                        yield Button("Recent", id="sb-recent-filter")
                        yield Button("Dirty", id="sb-dirty-filter")
                        yield Button("Invalid", id="sb-invalid-filter")
                    yield Button("Clear filters", id="sb-clear-filters")
                with Vertical(id="sb-main"):
                    yield Static("", id="sb-status")
                    yield Static("", id="sb-filters")
                    with Horizontal(id="sb-pagebar"):
                        yield Button("Prev", id="sb-prev-page")
                        yield Static("", id="sb-page-info")
                        yield Button("Next", id="sb-next-page")
                    yield ListView(id="sb-results")
                with VerticalScroll(id="sb-detail-pane"):
                    yield Static("", id="sb-detail")
                    yield Static("", id="sb-error")
                    yield Vertical(id="sb-knob-controls")
                    yield Static("", id="sb-preview")
                    yield Static("", id="sb-diff")
                    yield Static("", id="sb-message")

        async def on_mount(self) -> None:
            self._mounted = True
            self._ensure_selection()
            await self._refresh_all_async(reset_editor=True)

        # -- notifications / context ------------------------------------
        def _notify(self, message: str, tone: str = "info") -> None:
            self._message = str(message)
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
                severity = "warning" if tone == "warning" else (
                    "error" if tone == "error" else "information"
                )
                try:
                    app.notify(message, severity=severity)
                except Exception:
                    pass

        # -- data population --------------------------------------------
        def _ensure_selection(self) -> bool:
            controller = self.controller
            results = controller.results()
            keys = [knob.key for knob in results]
            if keys and controller.selected_key not in keys:
                controller.select(keys[0])
                return True
            if not keys and not controller.selected_key and controller.catalog.fields:
                controller.select(controller.catalog.fields[0].key)
                return True
            return False

        def _populate_sidebar(self) -> None:
            controller = self.controller
            section_counts = controller.section_counts()
            all_count = sum(section_counts.values())
            self._section_items = [None] + [section.name for section in controller.catalog.sections]
            try:
                sections_view = self.query_one("#sb-sections", ListView)
                sections_view.clear()
                for index, section_name in enumerate(self._section_items):
                    if section_name is None:
                        label = f"All settings ({all_count})"
                    else:
                        section = controller.catalog.find_section(section_name)
                        title = section.title if section is not None else section_name
                        label = f"{title} ({section_counts.get(section_name, 0)})"
                    sections_view.append(
                        ListItem(Static(esc(label)), id=f"sb-sec-{index}")
                    )
                active_index = 0
                if controller.section in self._section_items:
                    active_index = self._section_items.index(controller.section)
                try:
                    sections_view.index = active_index
                except Exception:
                    pass
            except Exception:
                pass

            try:
                groups_view = self.query_one("#sb-groups", ListView)
                groups_view.clear()
                self._group_items = []
                if controller.section is not None:
                    group_counts = controller.group_counts(controller.section)
                    self._group_items = [None] + [
                        group.name
                        for group in controller.catalog.groups_for(controller.section)
                    ]
                    for index, group_name in enumerate(self._group_items):
                        if group_name is None:
                            label = "All groups"
                        else:
                            group_obj = next(
                                (
                                    item
                                    for item in controller.catalog.groups_for(controller.section)
                                    if item.name == group_name
                                ),
                                None,
                            )
                            title = group_obj.title if group_obj is not None else group_name
                            label = f"{title} ({group_counts.get(group_name, 0)})"
                        groups_view.append(
                            ListItem(Static(esc(label)), id=f"sb-grp-{index}")
                        )
                    active_group = 0
                    if controller.group in self._group_items:
                        active_group = self._group_items.index(controller.group)
                    try:
                        groups_view.index = active_group
                    except Exception:
                        pass
            except Exception:
                pass

            try:
                tags_view = self.query_one("#sb-tags", ListView)
                tags_view.clear()
                counts = controller.tag_counts()
                self._tag_items = controller.tags()
                for index, tag in enumerate(self._tag_items):
                    active = tag in controller.tag_filters
                    marker = "●" if active else "○"
                    label = f"{marker} {tag} ({counts.get(tag, 0)})"
                    tags_view.append(
                        ListItem(Static(esc(label)), id=f"sb-tag-{index}")
                    )
            except Exception:
                pass

        def _result_markup(self, key: str) -> str:
            controller = self.controller
            knob = controller.catalog.field(key)
            invalid = controller.is_invalid(key)
            dirty = controller.is_dirty(key)
            changed = controller.is_changed_from_default(key)
            color = "red" if invalid else ("yellow" if dirty else ("green" if changed else "white"))
            marker = "!" if invalid else ("*" if dirty else ("~" if changed else " "))
            favorite = "★" if key in controller.favorites else " "
            value = controller.pending_text(key)
            return (
                f"[{color}]{esc(marker)}{esc(favorite)} {esc(key)} = {esc(value)}[/{color}] "
                f"[dim]{esc(knob.label)}[/dim]"
            )

        def _populate_results(self) -> None:
            controller = self.controller
            results = controller.results()
            total = len(results)
            pages = max(1, (total + self.page_size - 1) // self.page_size)
            self.page = max(0, min(self.page, pages - 1))
            start = self.page * self.page_size
            chunk = results[start : start + self.page_size]
            self._result_items = [knob.key for knob in chunk]
            try:
                results_view = self.query_one("#sb-results", ListView)
                results_view.clear()
                if not chunk:
                    results_view.append(
                        ListItem(
                            Static("[dim]No settings match the current search/filter.[/dim]"),
                            id="sb-res-empty",
                        )
                    )
                else:
                    for local_index, knob in enumerate(chunk):
                        results_view.append(
                            ListItem(
                                Static(self._result_markup(knob.key)),
                                id=f"sb-res-{local_index}",
                            )
                        )
                    if controller.selected_key in self._result_items:
                        try:
                            results_view.index = self._result_items.index(controller.selected_key)
                        except Exception:
                            pass
            except Exception:
                pass
            try:
                info = f"Page {self.page + 1}/{pages} · {total} result(s)"
                if total:
                    info += f" · showing {start + 1}-{start + len(chunk)}"
                self.query_one("#sb-page-info", Static).update(esc(info))
            except Exception:
                pass

        def _update_live_details(self) -> None:
            controller = self.controller
            try:
                self.query_one("#sb-status", Static).update(render_status_rich(controller))
                self.query_one("#sb-filters", Static).update(render_filters_rich(controller))
            except Exception:
                pass
            selected = controller.selected_view()
            try:
                detail = self.query_one("#sb-detail", Static)
                if selected is None:
                    detail.update("[dim]Select a setting to inspect and edit it.[/dim]")
                else:
                    knob = controller.catalog.field(selected.key)
                    detail.update(render_knob_rich(controller, selected.key) if knob else "")
            except Exception:
                pass
            try:
                error_widget = self.query_one("#sb-error", Static)
                if selected is not None and selected.error:
                    error_widget.update(f"[red]Validation error: {esc(selected.error)}[/red]")
                elif selected is not None and selected.restart_required:
                    error_widget.update("[yellow]Restart required after changing this setting.[/yellow]")
                else:
                    error_widget.update("")
            except Exception:
                pass
            try:
                self.query_one("#sb-preview", Static).update(render_preview_rich(controller))
            except Exception:
                pass
            try:
                self.query_one("#sb-diff", Static).update(render_diff_rich(controller, from_saved=True))
            except Exception:
                pass
            try:
                self.query_one("#sb-message", Static).update(
                    f"[dim]{esc(self._message or controller.last_message)}[/dim]"
                    if (self._message or controller.last_message)
                    else ""
                )
            except Exception:
                pass
            self._update_filter_buttons()

        def _update_filter_buttons(self) -> None:
            controller = self.controller
            labels = (
                ("#sb-fav-filter", "Favorites", controller.only_favorites),
                ("#sb-recent-filter", "Recent", controller.only_recent),
                ("#sb-dirty-filter", "Dirty", controller.only_dirty),
                ("#sb-invalid-filter", "Invalid", controller.only_invalid),
            )
            for selector, label, active in labels:
                try:
                    button = self.query_one(selector, Button)
                    button.label = f"{label} {'●' if active else '○'}"
                except Exception:
                    pass

        def _sync_topbar_selects(self) -> None:
            controller = self.controller
            previous = self._building
            self._building = True
            try:
                profile_select = self.query_one("#sb-profile", Select)
                desired = controller.active_profile or ""
                if desired == "" or desired in controller.profile_names():
                    try:
                        profile_select.value = desired
                    except Exception:
                        pass
                preset_select = self.query_one("#sb-preset", Select)
                desired = controller.active_preset or ""
                if desired == "" or desired in controller.preset_names():
                    try:
                        preset_select.value = desired
                    except Exception:
                        pass
            except Exception:
                pass
            finally:
                self._building = previous

        async def _rebuild_editor_async(self) -> None:
            try:
                box = self.query_one("#sb-knob-controls", Vertical)
            except Exception:
                return
            previous = self._building
            self._building = True
            try:
                await box.remove_children()
            except Exception:
                pass
            try:
                view = self.controller.selected_view()
                if view is None:
                    await box.mount(Static("[dim]Select a knob to edit.[/dim]"))
                    return
                knob = self.controller.catalog.field(view.key)
                control: Any
                if knob.kind == KnobKind.TOGGLE:
                    control = Checkbox(
                        knob.label,
                        value=bool(self.controller.pending_value(view.key)),
                        id="sb-knob-toggle",
                    )
                elif knob.kind == KnobKind.SELECT:
                    choices = knob.choices()
                    tokens = [token for _label, token in choices]
                    current_token = knob.choice_token(self.controller.pending_value(view.key))
                    if current_token not in tokens:
                        current_token = tokens[0] if tokens else ""
                    control = Select(
                        choices or [("(no choices)", "")],
                        value=current_token,
                        allow_blank=False,
                        id="sb-knob-select",
                    )
                elif knob.kind in (KnobKind.INTEGER, KnobKind.NUMBER):
                    placeholder = "Whole number" if knob.kind == KnobKind.INTEGER else "Number"
                    if knob.minimum is not None or knob.maximum is not None:
                        placeholder += f" ({knob.hint_text()})"
                    control = Input(
                        value=view.input_text,
                        placeholder=placeholder,
                        id="sb-knob-input",
                    )
                elif knob.kind == KnobKind.TEXT:
                    placeholder = knob.hint_text() or "Text value"
                    control = Input(
                        value=view.input_text,
                        placeholder=placeholder,
                        id="sb-knob-input",
                    )
                else:
                    hint = "JSON value" if knob.kind == KnobKind.JSON else "JSON/comma-separated list"
                    placeholder = f"{hint} · {knob.hint_text()}" if knob.hint_text() else hint
                    control = Input(
                        value=view.input_text,
                        placeholder=placeholder,
                        id="sb-knob-input",
                    )
                await box.mount(control)
                actions = Horizontal(
                    Button("Reset to default", id="sb-knob-reset"),
                    Button("Revert to saved", id="sb-knob-revert"),
                    Button(
                        "Unfavorite" if view.favorite else "Favorite",
                        id="sb-knob-fav",
                    ),
                    id="sb-knob-actions",
                )
                await box.mount(actions)
            except Exception:
                pass
            finally:
                self._building = previous

        async def _refresh_all_async(self, *, reset_editor: bool = True) -> None:
            self._ensure_selection()
            self._populate_sidebar()
            self._populate_results()
            self._update_live_details()
            self._sync_topbar_selects()
            if reset_editor:
                await self._rebuild_editor_async()

        async def _refresh_results_only_async(self) -> None:
            self._populate_results()
            self._update_live_details()

        # -- controller operations --------------------------------------
        async def _apply_edit_async(self, raw: Any) -> None:
            key = self.controller.selected_key
            if not key:
                return
            ok, _value, _error = self.controller.set_pending(key, raw)
            self._message = "" if ok else f"{self.controller.catalog.field(key).label}: {_error}"
            self._update_live_details()

        async def _save_async(self) -> None:
            outcome = self.controller.save()
            self._notify(outcome.message, "success" if outcome.ok else "error")
            await self._refresh_all_async(reset_editor=outcome.ok)

        async def _discard_async(self) -> None:
            cleared = self.controller.discard_changes()
            self._notify(self.controller.last_message or f"Discarded {cleared} change(s)", "info")
            await self._refresh_all_async(reset_editor=True)

        async def _reset_all_async(self) -> None:
            self.controller.reset_all()
            self._notify(self.controller.last_message, "info")
            await self._refresh_all_async(reset_editor=True)

        async def _reset_selected_async(self) -> None:
            key = self.controller.selected_key
            if not key:
                return
            ok, error = self.controller.reset_knob(key)
            self._notify(self.controller.last_message, "success" if ok else "error")
            await self._refresh_all_async(reset_editor=True)

        async def _revert_selected_async(self) -> None:
            key = self.controller.selected_key
            if not key:
                return
            ok, error = self.controller.revert_knob(key)
            self._notify(self.controller.last_message, "success" if ok else "error")
            await self._refresh_all_async(reset_editor=True)

        async def _toggle_favorite_async(self) -> None:
            key = self.controller.selected_key
            if not key:
                return
            self.controller.toggle_favorite(key)
            self._notify(self.controller.last_message, "info")
            await self._refresh_all_async(reset_editor=True)

        async def _select_next_async(self, delta: int) -> None:
            keys = self.controller.result_keys()
            if not keys:
                return
            selected = self.controller.selected_key
            if selected in keys:
                new_key = keys[(keys.index(selected) + delta) % len(keys)]
            else:
                new_key = keys[0]
            self.controller.select(new_key)
            self.page = keys.index(new_key) // self.page_size
            await self._refresh_all_async(reset_editor=True)

        async def _after_json_result_async(self) -> None:
            await self._refresh_all_async(reset_editor=True)

        def _handle_json_result(self, result: Any) -> None:
            if result is None:
                return
            if isinstance(result, (ImportOutcome, ExportOutcome)):
                self._notify(result.message, "success" if result.ok else "error")
                if result.ok:
                    _spawn(self, self._after_json_result_async())
            else:
                _spawn(self, self._refresh_all_async(reset_editor=True))

        def _open_json_dialog(self, mode: str) -> None:
            if not TEXTUAL_AVAILABLE:
                return
            dialog = JsonTransferDialog(mode, self.controller)
            try:
                self.app.push_screen(dialog, callback=self._handle_json_result)
            except Exception as exc:
                self._notify(f"Could not open {mode} dialog: {exc}", "error")

        # -- search debounce --------------------------------------------
        def _schedule_search_flush(self) -> None:
            delay = max(0.001, self.controller.debounce_ms / 1000.0)
            try:
                self.set_timer(delay, self._flush_ui_search)
            except Exception:
                self._flush_ui_search()

        def _flush_ui_search(self) -> None:
            if not self._mounted:
                return
            self.controller.flush_search()
            self.page = 0
            _spawn(self, self._after_search_async())

        async def _after_search_async(self) -> None:
            self._ensure_selection()
            self._populate_sidebar()
            self._populate_results()
            self._update_live_details()
            await self._rebuild_editor_async()

        # -- Textual event handlers -------------------------------------
        async def on_input_changed(self, event: Any) -> None:
            if self._building:
                return
            input_widget = getattr(event, "input", None)
            input_id = getattr(input_widget, "id", "") or ""
            if input_id == "sb-search":
                event.stop()
                self.controller.set_query(getattr(event, "value", ""))
                self._schedule_search_flush()
                return
            if input_id == "sb-knob-input":
                event.stop()
                await self._apply_edit_async(getattr(event, "value", ""))

        async def on_input_submitted(self, event: Any) -> None:
            if getattr(getattr(event, "input", None), "id", "") == "sb-search":
                event.stop()
                self.controller.search_now(getattr(event, "input").value)
                self.page = 0
                await self._after_search_async()

        async def on_checkbox_changed(self, event: Any) -> None:
            if self._building:
                return
            checkbox = getattr(event, "checkbox", None)
            if getattr(checkbox, "id", "") != "sb-knob-toggle":
                return
            event.stop()
            await self._apply_edit_async(bool(getattr(event, "value", False)))

        async def on_select_changed(self, event: Any) -> None:
            if self._building:
                return
            select = getattr(event, "select", None)
            select_id = getattr(select, "id", "") or ""
            value = getattr(event, "value", None)
            if select_id == "sb-knob-select":
                event.stop()
                await self._apply_edit_async("" if value is None else str(value))
                return
            if select_id == "sb-profile":
                event.stop()
                if value is None or str(value) == "":
                    self.controller.clear_profile()
                    self._notify("Profile cleared", "info")
                else:
                    outcome = self.controller.switch_profile(str(value))
                    self._notify(outcome.message, "success" if outcome.ok else "error")
                await self._refresh_all_async(reset_editor=True)
                return
            if select_id == "sb-preset":
                event.stop()
                if value is None or str(value) == "":
                    return
                outcome = self.controller.apply_preset(str(value))
                self._notify(outcome.message, "success" if outcome.ok else "error")
                await self._refresh_all_async(reset_editor=True)

        async def on_list_view_selected(self, event: Any) -> None:
            if self._building:
                return
            list_view = getattr(event, "list_view", None)
            list_id = getattr(list_view, "id", "") or ""
            item = getattr(event, "item", None)
            item_id = getattr(item, "id", "") or ""
            if not item_id:
                return
            if list_id == "sb-sections" and item_id.startswith("sb-sec-"):
                event.stop()
                try:
                    index = int(item_id.rsplit("-", 1)[1])
                    section = self._section_items[index]
                except (ValueError, IndexError):
                    return
                self.controller.set_section(section)
                self.controller.set_group(None)
                self.page = 0
                await self._refresh_all_async(reset_editor=True)
                return
            if list_id == "sb-groups" and item_id.startswith("sb-grp-"):
                event.stop()
                try:
                    index = int(item_id.rsplit("-", 1)[1])
                    group = self._group_items[index]
                except (ValueError, IndexError):
                    return
                self.controller.set_group(group)
                self.page = 0
                await self._refresh_all_async(reset_editor=True)
                return
            if list_id == "sb-tags" and item_id.startswith("sb-tag-"):
                event.stop()
                try:
                    index = int(item_id.rsplit("-", 1)[1])
                    tag = self._tag_items[index]
                except (ValueError, IndexError):
                    return
                self.controller.toggle_tag(tag)
                self.page = 0
                await self._refresh_all_async(reset_editor=True)
                return
            if list_id == "sb-results" and item_id.startswith("sb-res-"):
                if item_id == "sb-res-empty":
                    return
                event.stop()
                try:
                    local_index = int(item_id.rsplit("-", 1)[1])
                    key = self._result_items[local_index]
                except (ValueError, IndexError):
                    return
                self.controller.select(key)
                await self._refresh_all_async(reset_editor=True)

        def on_list_view_highlighted(self, event: Any) -> None:
            if self._building:
                return
            list_view = getattr(event, "list_view", None)
            if getattr(list_view, "id", "") != "sb-results":
                return
            item = getattr(event, "item", None)
            item_id = getattr(item, "id", "") or ""
            if not item_id.startswith("sb-res-") or item_id == "sb-res-empty":
                return
            try:
                local_index = int(item_id.rsplit("-", 1)[1])
                key = self._result_items[local_index]
            except (ValueError, IndexError):
                return
            if key != self.controller.selected_key:
                _spawn(self, self._highlight_key_async(key))

        async def _highlight_key_async(self, key: str) -> None:
            self.controller.select(key)
            await self._refresh_all_async(reset_editor=True)

        async def on_button_pressed(self, event: Any) -> None:
            button = getattr(event, "button", None)
            button_id = getattr(button, "id", "") or ""
            if not button_id.startswith("sb-"):
                return
            event.stop()
            if button_id == "sb-save":
                await self._save_async()
            elif button_id == "sb-discard":
                await self._discard_async()
            elif button_id == "sb-import":
                self._open_json_dialog("import")
            elif button_id == "sb-export":
                self._open_json_dialog("export")
            elif button_id == "sb-knob-reset":
                await self._reset_selected_async()
            elif button_id == "sb-knob-revert":
                await self._revert_selected_async()
            elif button_id == "sb-knob-fav":
                await self._toggle_favorite_async()
            elif button_id == "sb-fav-filter":
                self.controller.toggle_only_favorites()
                self.page = 0
                await self._refresh_all_async(reset_editor=True)
            elif button_id == "sb-recent-filter":
                self.controller.toggle_only_recent()
                self.page = 0
                await self._refresh_all_async(reset_editor=True)
            elif button_id == "sb-dirty-filter":
                self.controller.toggle_only_dirty()
                self.page = 0
                await self._refresh_all_async(reset_editor=True)
            elif button_id == "sb-invalid-filter":
                self.controller.set_only_invalid(not self.controller.only_invalid)
                self.page = 0
                await self._refresh_all_async(reset_editor=True)
            elif button_id == "sb-clear-filters":
                self.controller.clear_filters()
                self.page = 0
                await self._refresh_all_async(reset_editor=True)
            elif button_id == "sb-prev-page":
                self.page = max(0, self.page - 1)
                await self._refresh_results_only_async()
            elif button_id == "sb-next-page":
                results = self.controller.results()
                pages = max(1, (len(results) + self.page_size - 1) // self.page_size)
                self.page = min(pages - 1, self.page + 1)
                await self._refresh_results_only_async()

        # -- actions -----------------------------------------------------
        def focus_search(self) -> None:
            try:
                self.query_one("#sb-search", Input).focus()
            except Exception:
                pass

        def refresh_data(self) -> None:
            if self._mounted:
                _spawn(self, self._refresh_all_async(reset_editor=False))

        def action_save(self) -> None:
            _spawn(self, self._save_async())

        def action_discard(self) -> None:
            _spawn(self, self._discard_async())

        def action_reset_selected(self) -> None:
            _spawn(self, self._reset_selected_async())

        def action_reset_all(self) -> None:
            _spawn(self, self._reset_all_async())

        def action_revert_selected(self) -> None:
            _spawn(self, self._revert_selected_async())

        def action_toggle_favorite(self) -> None:
            _spawn(self, self._toggle_favorite_async())

        def action_import(self) -> None:
            self._open_json_dialog("import")

        def action_export(self) -> None:
            self._open_json_dialog("export")

        def action_search(self) -> None:
            self.focus_search()

        def action_next_knob(self) -> None:
            _spawn(self, self._select_next_async(1))

        def action_previous_knob(self) -> None:
            _spawn(self, self._select_next_async(-1))


    class SettingsView(SettingsBrowserWorkspace):
        """Embeddable Studio view (A39/A30 ``create_view(context)`` contract)."""

        def __init__(
            self,
            context: Any = None,
            manager: Any = None,
            controller: Optional[SettingsBrowserController] = None,
            *,
            catalog: Optional[KnobCatalog] = None,
            schema_path: Optional["str | Path"] = None,
            settings_path: Optional["str | Path"] = None,
            prefs_path: Optional["str | Path"] = None,
            **kwargs: Any,
        ) -> None:
            kwargs.pop("embedded", None)
            kwargs.setdefault("id", "sb-root")
            if controller is None:
                if settings_path is None:
                    settings_path = resolve_workspace_settings_path(context, manager)
                controller = SettingsBrowserController(
                    catalog=catalog,
                    schema_path=schema_path,
                    settings_path=settings_path,
                    prefs_path=prefs_path,
                )
            super().__init__(
                controller=controller,
                context=context,
                manager=manager,
                embedded=True,
                **kwargs,
            )


    class SettingsScreen(Screen):
        """Full-screen reusable settings browser."""

        DEFAULT_CSS = SETTINGS_CSS
        BINDINGS = [
            Binding("ctrl+s", "save", "Save"),
            Binding("ctrl+f", "search", "Search"),
            Binding("ctrl+z", "discard", "Discard"),
            Binding("ctrl+r", "reset_selected", "Reset knob"),
            Binding("ctrl+shift+r", "reset_all", "Reset all"),
            Binding("ctrl+t", "toggle_favorite", "Favorite"),
            Binding("ctrl+i", "import_config", "Import"),
            Binding("ctrl+e", "export_config", "Export"),
            Binding("ctrl+n", "next_knob", "Next"),
            Binding("ctrl+p", "previous_knob", "Previous"),
            Binding("f5", "revert_selected", "Revert"),
            Binding("escape", "close", "Close", show=False),
        ]

        def __init__(
            self,
            controller: Optional[SettingsBrowserController] = None,
            *,
            manager: Any = None,
            context: Any = None,
            settings_path: Optional["str | Path"] = None,
            catalog: Optional[KnobCatalog] = None,
            schema_path: Optional["str | Path"] = None,
            prefs_path: Optional["str | Path"] = None,
            show_chrome: bool = True,
            on_theme_preview: Optional[Callable[[Any], None]] = None,
            **kwargs: Any,
        ) -> None:
            kwargs.pop("target_scope", None)
            super().__init__(**kwargs)
            if controller is not None and not isinstance(controller, SettingsBrowserController):
                if manager is None:
                    manager = controller
                controller = None
            self.show_chrome = show_chrome
            self.workspace = SettingsView(
                context=context,
                manager=manager,
                controller=controller,
                catalog=catalog,
                schema_path=schema_path,
                settings_path=settings_path,
                prefs_path=prefs_path,
                on_theme_preview=on_theme_preview,
            )
            self.controller = self.workspace.controller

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
                    self.sub_title = str(self.controller.settings_path)
            except Exception:
                pass

        def refresh_data(self) -> None:
            self.workspace.refresh_data()

        def action_save(self) -> None:
            self.workspace.action_save()

        def action_search(self) -> None:
            self.workspace.focus_search()

        def action_discard(self) -> None:
            self.workspace.action_discard()

        def action_reset_selected(self) -> None:
            self.workspace.action_reset_selected()

        def action_reset_all(self) -> None:
            self.workspace.action_reset_all()

        def action_revert_selected(self) -> None:
            self.workspace.action_revert_selected()

        def action_toggle_favorite(self) -> None:
            self.workspace.action_toggle_favorite()

        def action_import_config(self) -> None:
            self.workspace.action_import()

        def action_export_config(self) -> None:
            self.workspace.action_export()

        def action_next_knob(self) -> None:
            self.workspace.action_next_knob()

        def action_previous_knob(self) -> None:
            self.workspace.action_previous_knob()

        def action_close(self) -> None:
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


    class SettingsApp(App):
        """Standalone Textual app hosting the settings browser."""

        TITLE = "QWAN Studio Settings"
        CSS = SETTINGS_CSS
        is_standalone_settings = True

        def __init__(
            self,
            controller: Optional[SettingsBrowserController] = None,
            *,
            manager: Any = None,
            context: Any = None,
            workspace: Any = None,
            settings_path: Optional["str | Path"] = None,
            catalog: Optional[KnobCatalog] = None,
            schema_path: Optional["str | Path"] = None,
            prefs_path: Optional["str | Path"] = None,
            **kwargs: Any,
        ) -> None:
            kwargs.pop("target_scope", None)
            if controller is not None and not isinstance(controller, SettingsBrowserController):
                if manager is None:
                    manager = controller
                controller = None
            super().__init__(**kwargs)
            self.context = context
            if controller is None:
                if settings_path is None and workspace is not None:
                    settings_path = resolve_workspace_settings_path(
                        type("_Workspace", (), {"workspace": workspace})()
                    )
                if settings_path is None and manager is not None:
                    settings_path = resolve_workspace_settings_path(None, manager)
                controller = SettingsBrowserController(
                    catalog=catalog,
                    schema_path=schema_path,
                    settings_path=settings_path,
                    prefs_path=prefs_path,
                )
            self.controller = controller

        def on_mount(self) -> None:
            self.push_screen(
                SettingsScreen(self.controller, context=self.context)
            )


    def create_view(
        context: Any = None,
        manager: Any = None,
        controller: Optional[SettingsBrowserController] = None,
        **kwargs: Any,
    ) -> SettingsView:
        """Factory consumed by the Studio optional view loader."""

        return SettingsView(
            context=context, manager=manager, controller=controller, **kwargs
        )

    def build_view(
        context: Any = None,
        manager: Any = None,
        controller: Optional[SettingsBrowserController] = None,
        **kwargs: Any,
    ) -> SettingsView:
        return create_view(context=context, manager=manager, controller=controller, **kwargs)

    def make_view(
        context: Any = None,
        manager: Any = None,
        controller: Optional[SettingsBrowserController] = None,
        **kwargs: Any,
    ) -> SettingsView:
        return create_view(context=context, manager=manager, controller=controller, **kwargs)

    def create_studio_view(
        context: Any = None,
        manager: Any = None,
        controller: Optional[SettingsBrowserController] = None,
        **kwargs: Any,
    ) -> SettingsView:
        return create_view(context=context, manager=manager, controller=controller, **kwargs)

    StudioView = SettingsView
    studio_view = SettingsView

else:  # pragma: no cover - Textual unavailable

    class JsonTransferDialog:  # type: ignore[no-redef]
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            raise RuntimeError("Textual is required for the settings browser widgets.")

    class SettingsBrowserWorkspace:  # type: ignore[no-redef]
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            raise RuntimeError("Textual is required for the settings browser widgets.")

    class SettingsView(SettingsBrowserWorkspace):  # type: ignore[no-redef]
        pass

    class SettingsScreen:  # type: ignore[no-redef]
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            raise RuntimeError("Textual is required for the settings browser widgets.")

    class SettingsApp:  # type: ignore[no-redef]
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            raise RuntimeError("Textual is required for the settings browser widgets.")

    StudioView = SettingsView
    studio_view = SettingsView

    def create_view(
        context: Any = None,
        manager: Any = None,
        controller: Optional[SettingsBrowserController] = None,
        **kwargs: Any,
    ) -> SettingsView:
        raise RuntimeError(
            "Textual is required for the interactive settings browser view; "
            "use the --plain mode or render_browser_plain() instead."
        )

    build_view = create_view
    make_view = create_view
    create_studio_view = create_view


__all__ = [
    "SETTINGS_CSS",
    "TEXTUAL_AVAILABLE",
    "JsonTransferDialog",
    "SettingsApp",
    "SettingsBrowserWorkspace",
    "SettingsScreen",
    "SettingsView",
    "StudioView",
    "build_view",
    "create_studio_view",
    "create_view",
    "make_view",
    "resolve_workspace_settings_path",
    "studio_view",
]
