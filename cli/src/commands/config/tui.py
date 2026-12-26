"""Custom Textual TUI editor for ``qwan config edit``.

Features:

* Schema browser with live hints (type, default, choices, range, env vars,
  description, effective value/source).
* Value editor using the same coercions/validation as the CLI.
* Live error diagnostics panel showing the exact diagnostic code and hint.
* Pending diff view (``~ key: old -> new``, ``+ key``, ``- key``).
* Batch save with one atomic write (TOML comments preserved), revert, and
  guarded quit for unsaved changes.

Textual is an optional runtime dependency: importing this module never fails
without it; :func:`tui_available` reports availability and
:func:`run_editor` raises :class:`ConfigTuiError` with an actionable hint.
"""

from __future__ import annotations

import copy
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Optional

from .errors import (
    ConfigError,
    ConfigTuiError,
    ConfigValidationError,
    Diagnostic,
    TUI_UNAVAILABLE,
    diag,
)
from .io import apply_key_changes, read_config_document
from .layered import ConfigLoader
from .paths import infer_format
from .schema import FieldSpec

try:  # pragma: no cover - import guard is exercised by CI environments
    from textual.app import App, ComposeResult
    from textual.binding import Binding
    from textual.containers import Horizontal, Vertical
    from textual.widgets import Button, Footer, Header, Input, Label, ListItem, ListView, Static

    TEXTUAL_AVAILABLE = True
except Exception:  # pragma: no cover
    TEXTUAL_AVAILABLE = False
    App = object  # type: ignore[assignment,misc]
    ComposeResult = Any  # type: ignore[assignment,misc]
    Binding = None  # type: ignore[assignment]
    Horizontal = Vertical = object  # type: ignore[assignment]
    Button = Footer = Header = Input = Label = ListItem = ListView = Static = object  # type: ignore[assignment]


def tui_available() -> bool:
    """Return True when Textual can be imported."""

    return TEXTUAL_AVAILABLE


def format_input_value(spec: FieldSpec, value: Any) -> str:
    """Render a config value into the text shown in the editor input."""

    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, (list, dict)):
        try:
            return json.dumps(value, ensure_ascii=False)
        except (TypeError, ValueError):
            return str(value)
    return str(value)


def schema_hint_text(
    loader: ConfigLoader,
    doc_values: Mapping[str, Any],
    spec: FieldSpec,
    *,
    profile: Optional[str],
    target_path: Path,
) -> str:
    """Build the schema/source hint block shown for the selected key."""

    lines = [
        f"KEY      {spec.key}",
        f"TYPE     {spec.type_label}",
        f"DEFAULT  {format_input_value(spec, spec.default) if spec.default is not None else '(none)'}",
        f"ENV      {', '.join(spec.env_names)}",
    ]
    if spec.choices:
        lines.append(f"CHOICES  {', '.join(spec.choices)}")
    if spec.type == "list":
        lines.append(f"ITEMS    {spec.item_type}")
        if spec.item_choices:
            lines.append(f"ITEM CH. {', '.join(spec.item_choices)}")
    bounds: list[str] = []
    if spec.min is not None:
        bounds.append(f"min={spec.min}")
    if spec.max is not None:
        bounds.append(f"max={spec.max}")
    if spec.min_length is not None:
        bounds.append(f"min_length={spec.min_length}")
    if spec.max_length is not None:
        bounds.append(f"max_length={spec.max_length}")
    if spec.pattern:
        bounds.append(f"pattern={spec.pattern}")
    if bounds:
        lines.append("LIMITS   " + " ".join(bounds))
    lines.append(f"DESC     {spec.description}")
    # Effective/source info from the active resolution when available.
    entry = loader.resolution.entries.get(spec.key)
    if entry is not None:
        value_text = format_input_value(spec, entry.value) if entry.value is not None else "(unset)"
        lines.append(f"ACTIVE   {value_text}  [{entry.layer}: {entry.origin}]")
    target_desc = f"target: {target_path}"
    if profile:
        target_desc += f"  [profile {profile} overrides]"
    lines.append(target_desc)
    if spec.key in doc_values:
        lines.append("IN FILE  yes (editing existing value)")
    else:
        lines.append("IN FILE  no (setting a new value in this target)")
    return "\n".join(lines)


def schema_list_label(spec: FieldSpec) -> str:
    return f"{spec.key}  [{spec.type_label}]"


@dataclass
class DraftEvaluation:
    """Evaluation of one key's draft input."""

    key: str
    changed: bool
    unset: bool = False
    value: Any = None
    error: Optional[Diagnostic] = None


def evaluate_draft(
    spec: FieldSpec,
    original_values: Mapping[str, Any],
    original_text: Mapping[str, str],
    draft_text: Mapping[str, str],
    removed_keys: set[str],
    key: str,
) -> DraftEvaluation:
    """Validate one draft key and compare it against the on-disk target."""

    text = draft_text.get(key, "")
    was_present = key in original_values
    original_value = original_values.get(key)
    was_empty = key not in original_values and original_values.get(key) is None

    if key in removed_keys:
        return DraftEvaluation(
            key=key,
            changed=was_present,
            unset=was_present,
            value=None,
        )

    # Untouched input (including new keys still showing the blank placeholder).
    if text == original_text.get(key, ""):
        return DraftEvaluation(key=key, changed=False, value=original_value)

    try:
        value = spec.coerce(text)
    except ConfigValidationError as exc:
        first = exc.diagnostics[0]
        item = diag(
            first.code,
            first.message,
            key=key,
            value=text,
            hint=first.hint,
        )
        return DraftEvaluation(key=key, changed=True, error=item)

    if value is None and spec.nullable:
        # Nullable keys (profile) become unset when cleared.
        return DraftEvaluation(key=key, changed=was_present, unset=True, value=None)

    changed = not (was_present and original_value == value)
    return DraftEvaluation(key=key, changed=changed, value=value)


if TEXTUAL_AVAILABLE:

    class DiffView(Static):  # type: ignore[misc,valid-type]
        """Custom diff view widget showing pending edits against disk."""

        DEFAULT_CSS = """
        DiffView {
            height: 1fr;
            padding: 0 1;
        }
        """

        def update_diff(self, lines: list[str]) -> None:
            text = "\n".join(lines) if lines else "No pending changes."
            self.update(text)

    class ConfigEditorApp(App):  # type: ignore[misc,valid-type]
        """Interactive schema-aware configuration editor."""

        TITLE = "QWAN Config Editor"
        SUB_TITLE = "Schema-aware layered config editor"
        CSS = """
        Screen {
            layout: vertical;
        }
        #main {
            height: 1fr;
        }
        #sidebar {
            width: 38;
            border: round $panel;
            padding: 0 1;
        }
        #editor {
            width: 1fr;
            padding: 0 1;
        }
        #diff-pane {
            height: 12;
            border: round $panel;
            padding: 0 1;
        }
        #diff-pane.hidden {
            display: none;
        }
        #key-list {
            height: 1fr;
        }
        #actions {
            height: auto;
            margin: 1 0;
        }
        Button {
            margin-right: 1;
        }
        #value-input {
            margin: 1 0;
        }
        #diagnostics {
            height: auto;
            margin-top: 1;
        }
        """
        BINDINGS = [
            Binding("ctrl+s", "save", "Save"),
            Binding("ctrl+r", "revert", "Revert"),
            Binding("d", "toggle_diff", "Diff"),
            Binding("q", "quit_editor", "Quit"),
            Binding("escape", "quit_editor", "Quit", show=False),
        ]

        def __init__(
            self,
            *,
            loader: ConfigLoader,
            target_path: Path,
            fmt: str,
            layer: str,
            scope: str,
            profile: Optional[str],
        ) -> None:
            super().__init__()
            self.loader = loader
            self.schema = loader.schema
            self.target_path = Path(target_path)
            self.fmt = fmt
            self.layer = layer
            self.scope = scope
            self.profile = profile
            self.specs: list[FieldSpec] = self.schema.fields()
            self.keys: list[str] = [spec.key for spec in self.specs]
            self.spec_by_key: dict[str, FieldSpec] = {spec.key: spec for spec in self.specs}
            self.doc = read_config_document(
                self.target_path,
                layer=layer,
                schema=self.schema,
                format_hint=fmt,
            )
            raw_target = (
                self.doc.profiles.get(profile, {}) if profile else self.doc.values
            )
            self.original_values: dict[str, Any] = {}
            self.original_text: dict[str, str] = {}
            for key, raw in raw_target.items():
                spec = self.schema.find(key)
                if spec is None:
                    continue
                self.original_values[key] = raw
                self.original_text[key] = format_input_value(spec, raw)
            for spec in self.specs:
                self.original_text.setdefault(spec.key, "")
            self.draft_text: dict[str, str] = dict(self.original_text)
            self.removed_keys: set[str] = set()
            self.current_key: str = self.keys[0] if self.keys else ""
            self._items_by_key: dict[str, Any] = {}
            self._diff_visible: bool = True
            self._quit_armed: bool = False
            self._status: str = ""
            self._last_key_index: int = 0

        # -- composition -------------------------------------------------
        def compose(self) -> ComposeResult:
            yield Header(show_clock=False)
            with Horizontal(id="main"):
                with Vertical(id="sidebar"):
                    yield Label("Config keys", id="sidebar-title")
                    items = []
                    for index, spec in enumerate(self.specs):
                        item = ListItem(Label(schema_list_label(spec)), id=f"item-{index}")
                        items.append(item)
                        self._items_by_key[spec.key] = item
                    yield ListView(*items, id="key-list")
                with Vertical(id="editor"):
                    yield Label("Schema hint", id="schema-title")
                    yield Static("", id="schema-hint")
                    yield Label("Value", id="value-title")
                    yield Input(placeholder="Enter value...", id="value-input")
                    with Horizontal(id="actions"):
                        yield Button("Apply", id="apply")
                        yield Button("Unset", id="unset")
                        yield Button("Save", id="save")
                        yield Button("Revert", id="revert")
                        yield Button("Hide diff", id="toggle-diff")
                        yield Button("Quit", id="quit")
                    yield Static("", id="diagnostics")
            with Vertical(id="diff-pane"):
                yield Label("Pending diff", id="diff-title")
                yield DiffView(id="diff-view")
            yield Footer()

        async def on_mount(self) -> None:
            if self.keys:
                self.current_key = self.keys[0]
                list_view = self.query_one("#key-list", ListView)
                try:
                    list_view.index = 0
                except Exception:
                    pass
                self._load_key_input(self.current_key)
            self._refresh_hints()
            self._refresh_diagnostics()
            self._refresh_diff()
            self._refresh_labels()
            try:
                self.query_one("#value-input", Input).focus()
            except Exception:
                pass

        # -- state helpers -----------------------------------------------
        def _evaluate(self, key: str) -> DraftEvaluation:
            spec = self.spec_by_key[key]
            return evaluate_draft(
                spec,
                self.original_values,
                self.original_text,
                self.draft_text,
                self.removed_keys,
                key,
            )

        def _all_evaluations(self) -> list[DraftEvaluation]:
            return [self._evaluate(key) for key in self.keys]

        def _pending_changes(self) -> list[DraftEvaluation]:
            return [ev for ev in self._all_evaluations() if ev.changed or ev.error is not None]

        def _load_key_input(self, key: str) -> None:
            self.current_key = key
            inp = self.query_one("#value-input", Input)
            value = self.draft_text.get(key, "")
            try:
                inp.value = value
            except Exception:
                pass
            removed = key in self.removed_keys
            try:
                inp.placeholder = "(marked for removal)" if removed else "Enter value..."
            except Exception:
                pass

        def _refresh_hints(self) -> None:
            if not self.current_key:
                return
            spec = self.spec_by_key[self.current_key]
            hint = schema_hint_text(
                self.loader,
                self.original_values,
                spec,
                profile=self.profile,
                target_path=self.target_path,
            )
            if self.current_key in self.removed_keys:
                hint += "\nPENDING  key will be removed on save"
            self.query_one("#schema-hint", Static).update(hint)

        def _refresh_labels(self) -> None:
            for key, item in self._items_by_key.items():
                label = schema_list_label(self.spec_by_key[key])
                evaluation = self._evaluate(key)
                marker = ""
                if key == self.current_key:
                    marker = "> "
                if key in self.removed_keys:
                    label = f"- {label}  [unset]"
                elif evaluation.changed and evaluation.error is not None:
                    label = f"! {label}  [invalid]"
                elif evaluation.changed:
                    label = f"* {label}  [modified]"
                elif key in self.original_values:
                    label = f"  {label}"
                else:
                    label = f"  {label}  [default]"
                try:
                    widget = item.query_one(Label)
                    widget.update(marker + label)
                except Exception:
                    pass

        def _refresh_diff(self) -> None:
            lines: list[str] = []
            for key in self.keys:
                ev = self._evaluate(key)
                if ev.error is not None:
                    lines.append(f"! {key}: invalid ({ev.error.message})")
                    continue
                if not ev.changed:
                    continue
                before = self.original_values.get(key)
                if ev.unset:
                    lines.append(f"- {key} = {format_input_value(self.spec_by_key[key], before)}   (unset)")
                elif key in self.original_values:
                    lines.append(
                        f"~ {key}: {format_input_value(self.spec_by_key[key], before)} -> "
                        f"{format_input_value(self.spec_by_key[key], ev.value)}"
                    )
                else:
                    lines.append(f"+ {key} = {format_input_value(self.spec_by_key[key], ev.value)}")
            try:
                diff_view = self.query_one("#diff-view", DiffView)
                diff_view.update_diff(lines)
            except Exception:
                pass

        def _refresh_diagnostics(self) -> None:
            lines: list[str] = []
            if self._status:
                lines.append(self._status)
                lines.append("")
            seen_file_errors: set[tuple[Any, ...]] = set()
            if self.doc.has_errors:
                for item in self.doc.all_diagnostics:
                    location = item.origin or ""
                    if item.line is not None:
                        location += f":{item.line}"
                    lines.append(f"FILE ERROR  {item.code}  {item.message}  ({location})")
                    seen_file_errors.add((item.code, item.key, item.origin, item.message))
            for item in self.loader.read_diagnostics():
                signature = (item.code, item.key, item.origin, item.message)
                if signature in seen_file_errors:
                    continue
                seen_file_errors.add(signature)
                hint = f"  hint: {item.hint}" if item.hint else ""
                lines.append(f"CONFIG ERROR  {item.code}  {item.key or ''}  {item.message}{hint}")
            for ev in self._all_evaluations():
                if ev.error is not None:
                    hint = f"  hint: {ev.error.hint}" if ev.error.hint else ""
                    lines.append(f"ERROR  {ev.error.key}  {ev.error.code}  {ev.error.message}{hint}")
            if not lines:
                lines.append("Ready.")
            try:
                self.query_one("#diagnostics", Static).update("\n".join(lines))
            except Exception:
                pass

        def _refresh_all(self) -> None:
            self._refresh_hints()
            self._refresh_labels()
            self._refresh_diff()
            self._refresh_diagnostics()

        def _selected_key_from_event(self, event: Any) -> Optional[str]:
            item = getattr(event, "item", None)
            if item is None:
                return None
            item_id = getattr(item, "id", None)
            if not item_id:
                return None
            for key, mapped in self._items_by_key.items():
                if mapped is item or getattr(mapped, "id", None) == item_id:
                    return key
            if item_id.startswith("item-"):
                try:
                    index = int(item_id.split("-", 1)[1])
                    if 0 <= index < len(self.keys):
                        return self.keys[index]
                except ValueError:
                    return None
            return None

        # -- event handlers ----------------------------------------------
        def on_list_view_highlighted(self, event: Any) -> None:
            key = self._selected_key_from_event(event)
            if key is not None and key != self.current_key:
                self.current_key = key
                self._load_key_input(key)
                self._refresh_all()

        def on_list_view_selected(self, event: Any) -> None:
            key = self._selected_key_from_event(event)
            if key is not None:
                self.current_key = key
                self._load_key_input(key)
                self._refresh_all()
                try:
                    self.query_one("#value-input", Input).focus()
                except Exception:
                    pass

        def on_input_changed(self, event: Any) -> None:
            key = self.current_key
            if not key:
                return
            value = getattr(event, "value", "")
            self.draft_text[key] = value
            if key in self.removed_keys:
                self.removed_keys.discard(key)
            self._quit_armed = False
            self._status = ""
            self._refresh_all()

        def on_input_submitted(self, event: Any) -> None:
            self._commit_current()
            self._refresh_all()

        def on_button_pressed(self, event: Any) -> None:
            button = getattr(event, "button", None)
            button_id = getattr(button, "id", None) or ""
            if button_id == "apply":
                self._commit_current()
            elif button_id == "unset":
                self._unset_current()
            elif button_id == "save":
                self.action_save()
            elif button_id == "revert":
                self.action_revert()
            elif button_id == "toggle-diff":
                self.action_toggle_diff()
            elif button_id == "quit":
                self.action_quit_editor()

        def _commit_current(self) -> None:
            key = self.current_key
            if not key:
                return
            ev = self._evaluate(key)
            if ev.error is not None:
                self._status = f"Invalid value for {key}: {ev.error.message}"
            elif ev.changed:
                self._status = f"Pending change for {key} (press Save to write)"
            else:
                self._status = f"{key} matches the target file"
            self._quit_armed = False
            self._refresh_all()

        def _unset_current(self) -> None:
            key = self.current_key
            if not key:
                return
            if key not in self.original_values:
                self._status = f"{key} is not set in this target; nothing to unset"
                self._refresh_all()
                return
            self.removed_keys.add(key)
            self.draft_text[key] = ""
            self._load_key_input(key)
            self._status = f"Marked {key} for removal (press Save to write)"
            self._quit_armed = False
            self._refresh_all()

        # -- actions -----------------------------------------------------
        def action_save(self) -> None:
            evaluations = self._all_evaluations()
            errors = [ev.error for ev in evaluations if ev.error is not None]
            changed = [ev for ev in evaluations if ev.changed and ev.error is None]
            if errors:
                self._status = f"Cannot save: {len(errors)} validation error(s)"
                self._refresh_all()
                return
            if not changed:
                self._status = "No changes to save"
                self._refresh_all()
                return
            sets: dict[str, Any] = {}
            unsets: list[str] = []
            for ev in changed:
                if ev.unset:
                    unsets.append(ev.key)
                else:
                    sets[ev.key] = ev.value
            try:
                apply_key_changes(
                    self.target_path,
                    schema=self.schema,
                    sets=sets,
                    unsets=unsets,
                    fmt=self.fmt,
                    profile=self.profile,
                    layer=self.layer,
                )
            except ConfigError as exc:
                self._status = f"Save failed: {exc.message}"
                diagnostics = [d for d in exc.diagnostics]
                if diagnostics:
                    lines = [self._status]
                    for item in diagnostics:
                        lines.append(f"ERROR  {item.code}  {item.message}")
                    try:
                        self.query_one("#diagnostics", Static).update("\n".join(lines))
                    except Exception:
                        pass
                return
            except Exception as exc:  # pragma: no cover - defensive UI guard
                self._status = f"Save failed: {exc}"
                self._refresh_diagnostics()
                return

            # Reload target from disk so diff/originals reflect the save.
            self.doc = read_config_document(
                self.target_path,
                layer=self.layer,
                schema=self.schema,
                format_hint=self.fmt,
            )
            raw_target = self.doc.profiles.get(self.profile, {}) if self.profile else self.doc.values
            self.original_values = {}
            self.original_text = {key: "" for key in self.keys}
            for key, raw in raw_target.items():
                spec = self.schema.find(key)
                if spec is None:
                    continue
                self.original_values[key] = raw
                self.original_text[key] = format_input_value(spec, raw)
            self.draft_text = dict(self.original_text)
            self.removed_keys.clear()
            self._status = (
                f"Saved {len(sets)} set(s) and {len(unsets)} unset(s) to {self.target_path}"
            )
            self._quit_armed = False
            self._load_key_input(self.current_key)
            self._refresh_all()

        def action_revert(self) -> None:
            self.draft_text = dict(self.original_text)
            self.removed_keys.clear()
            self._status = "Reverted pending changes"
            self._quit_armed = False
            self._load_key_input(self.current_key)
            self._refresh_all()

        def action_toggle_diff(self) -> None:
            pane = self.query_one("#diff-pane")
            self._diff_visible = not self._diff_visible
            try:
                pane.set_class(not self._diff_visible, "hidden")
            except Exception:
                try:
                    pane.display = self._diff_visible
                except Exception:
                    pass
            try:
                self.query_one("#toggle-diff", Button).label = "Hide diff" if self._diff_visible else "Show diff"
            except Exception:
                pass
            self._refresh_diff()

        def action_quit_editor(self) -> None:
            pending = any(ev.changed for ev in self._all_evaluations())
            if pending and not self._quit_armed:
                self._quit_armed = True
                self._status = "Unsaved changes: press q / Quit again to discard, or Ctrl+S to save"
                self._refresh_diagnostics()
                return
            self.exit()

else:  # pragma: no cover

    class DiffView:  # type: ignore[no-redef]
        pass

    class ConfigEditorApp:  # type: ignore[no-redef]
        def __init__(self, **kwargs: Any) -> None:
            raise ConfigTuiError(
                "Textual is not installed",
                [
                    diag(
                        TUI_UNAVAILABLE,
                        "Textual is required for the interactive config editor",
                        hint="install the 'textual' package or use 'qwan config edit --editor'",
                    )
                ],
            )


def run_editor(
    loader: ConfigLoader,
    *,
    target_path: "str | os.PathLike[str]",
    fmt: str,
    layer: str = "user",
    scope: str = "user",
    profile: Optional[str] = None,
) -> int:
    """Launch the Textual config editor for a target file."""

    if not TEXTUAL_AVAILABLE:
        raise ConfigTuiError(
            "Textual is not installed; cannot start the interactive editor",
            [
                diag(
                    TUI_UNAVAILABLE,
                    "Textual is required for the interactive config editor",
                    hint="install the 'textual' package or use 'qwan config edit --editor'",
                )
            ],
        )
    app = ConfigEditorApp(
        loader=loader,
        target_path=Path(target_path),
        fmt=fmt,
        layer=layer,
        scope=scope,
        profile=profile,
    )
    app.run()
    return 0


__all__ = [
    "ConfigEditorApp",
    "DiffView",
    "DraftEvaluation",
    "evaluate_draft",
    "format_input_value",
    "run_editor",
    "schema_hint_text",
    "schema_list_label",
    "tui_available",
]
