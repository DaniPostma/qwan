"""State/controller layer for the QWAN settings browser.

The controller is intentionally free of Textual and Rich imports so it can be
unit-tested and used headlessly.  It owns:

* the loaded schema catalogue and indexed search,
* pending values vs saved overrides (dirty/diff/validation state),
* reset to default, reset section/all, revert/discard, save and reload,
* profile switching and preset application from the schema metadata,
* JSON import/export,
* favorites and recent knobs,
* debounced search and filter state (section/group/tag/favorites/recent/dirty),
* a live preview model grouping pending changes by affected subsystem.

Persistence uses JSON (``qwan.json``) with dotted-key/nested mapping helpers.
Invalid edits are remembered so validation diagnostics and save/export blocking
work exactly like a form.
"""

from __future__ import annotations

import copy
import json
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Sequence

from .knobs import (
    KnobCatalog,
    KnobField,
    KnobKind,
    KnobPreset,
    KnobProfile,
    KnobValidationError,
    load_catalog,
)
from .search import Debouncer, ManualScheduler, SearchIndex, SearchResult


# ---------------------------------------------------------------------------
# Document helpers
# ---------------------------------------------------------------------------
def flatten_document(document: Any, prefix: str = "") -> dict[str, Any]:
    """Flatten nested mappings into dotted keys; lists/scalars stay leaves."""

    flat: dict[str, Any] = {}
    if not isinstance(document, Mapping):
        return flat
    for raw_key, value in document.items():
        key = str(raw_key)
        full = f"{prefix}.{key}" if prefix else key
        if isinstance(value, Mapping):
            flat.update(flatten_document(value, full))
        else:
            flat[full] = value
    return flat


def nest_document(flat: Mapping[str, Any]) -> dict[str, Any]:
    """Build a nested mapping from dotted keys."""

    root: dict[str, Any] = {}
    for key, value in flat.items():
        parts = str(key).split(".")
        current = root
        for part in parts[:-1]:
            child = current.get(part)
            if not isinstance(child, dict):
                child = {}
                current[part] = child
            current = child
        current[parts[-1]] = copy.deepcopy(value)
    return root


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_name: Optional[str] = None
    try:
        fd, tmp_name = tempfile.mkstemp(
            prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
        )
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
        tmp_name = None
    finally:
        if tmp_name is not None:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


# ---------------------------------------------------------------------------
# Result / view dataclasses
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class ChangeRecord:
    key: str
    label: str
    section: str
    section_title: str
    group: str
    group_title: str
    default: Any
    pending: Any
    saved: Any
    formatted: str
    default_text: str
    text: str
    dirty: bool
    changed_from_default: bool
    valid: bool = True
    error: str = ""
    raw: Any = None
    restart_required: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "label": self.label,
            "section": self.section,
            "group": self.group,
            "default": copy.deepcopy(self.default),
            "pending": copy.deepcopy(self.pending),
            "saved": copy.deepcopy(self.saved),
            "formatted": self.formatted,
            "default_text": self.default_text,
            "text": self.text,
            "dirty": self.dirty,
            "changed_from_default": self.changed_from_default,
            "valid": self.valid,
            "error": self.error,
            "restart_required": self.restart_required,
        }


@dataclass(frozen=True)
class KnobView:
    key: str
    label: str
    section: str
    section_title: str
    group: str
    group_title: str
    kind: str
    value: Any
    default: Any
    saved: Any
    text: str
    input_text: str
    default_text: str
    formatted: str
    dirty: bool
    changed_from_default: bool
    valid: bool
    error: str
    favorite: bool
    description: str
    example: Any
    constraints: str
    tags: tuple[str, ...]
    choices: tuple[tuple[str, str], ...]
    restart_required: bool
    source: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "label": self.label,
            "section": self.section,
            "group": self.group,
            "kind": self.kind,
            "value": copy.deepcopy(self.value),
            "default": copy.deepcopy(self.default),
            "saved": copy.deepcopy(self.saved),
            "text": self.text,
            "input_text": self.input_text,
            "default_text": self.default_text,
            "formatted": self.formatted,
            "dirty": self.dirty,
            "changed_from_default": self.changed_from_default,
            "valid": self.valid,
            "error": self.error,
            "favorite": self.favorite,
            "description": self.description,
            "example": copy.deepcopy(self.example),
            "constraints": self.constraints,
            "tags": list(self.tags),
            "choices": [{"label": label, "token": token} for label, token in self.choices],
            "restart_required": self.restart_required,
            "source": self.source,
        }


@dataclass(frozen=True)
class SubsystemImpact:
    section: str
    title: str
    changes: tuple[ChangeRecord, ...]

    @property
    def count(self) -> int:
        return len(self.changes)

    def as_dict(self) -> dict[str, Any]:
        return {
            "section": self.section,
            "title": self.title,
            "count": len(self.changes),
            "changes": [change.as_dict() for change in self.changes],
        }


@dataclass(frozen=True)
class PreviewState:
    selected_key: Optional[str]
    selected: Optional[KnobView]
    active_profile: Optional[str]
    active_preset: Optional[str]
    diffs: tuple[ChangeRecord, ...]
    dirty: tuple[ChangeRecord, ...]
    errors: tuple[tuple[str, str], ...]
    subsystems: tuple[SubsystemImpact, ...]
    summary: tuple[str, ...]
    saved_path: str = ""

    @property
    def changed_count(self) -> int:
        return len(self.diffs)

    @property
    def dirty_count(self) -> int:
        return len(self.dirty)

    @property
    def error_count(self) -> int:
        return len(self.errors)

    def as_dict(self) -> dict[str, Any]:
        return {
            "selected_key": self.selected_key,
            "selected": self.selected.as_dict() if self.selected else None,
            "active_profile": self.active_profile,
            "active_preset": self.active_preset,
            "changed_count": len(self.diffs),
            "dirty_count": len(self.dirty),
            "error_count": len(self.errors),
            "diffs": [change.as_dict() for change in self.diffs],
            "dirty": [change.as_dict() for change in self.dirty],
            "errors": [{"key": key, "message": message} for key, message in self.errors],
            "subsystems": [impact.as_dict() for impact in self.subsystems],
            "summary": list(self.summary),
            "saved_path": self.saved_path,
        }


@dataclass(frozen=True)
class SaveOutcome:
    ok: bool
    path: str = ""
    saved_keys: tuple[str, ...] = ()
    errors: dict[str, str] = field(default_factory=dict)
    message: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "path": self.path,
            "saved_keys": list(self.saved_keys),
            "errors": dict(self.errors),
            "message": self.message,
        }


@dataclass(frozen=True)
class ExportOutcome:
    ok: bool
    path: str = ""
    format: str = "json"
    mode: str = "diff"
    count: int = 0
    message: str = ""
    errors: dict[str, str] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "path": self.path,
            "format": self.format,
            "mode": self.mode,
            "count": self.count,
            "message": self.message,
            "errors": dict(self.errors),
        }


@dataclass(frozen=True)
class ImportOutcome:
    ok: bool
    applied: tuple[str, ...] = ()
    errors: dict[str, str] = field(default_factory=dict)
    warnings: tuple[str, ...] = ()
    message: str = ""
    source: str = ""
    replaced: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "applied": list(self.applied),
            "errors": dict(self.errors),
            "warnings": list(self.warnings),
            "message": self.message,
            "source": self.source,
            "replaced": self.replaced,
        }


@dataclass(frozen=True)
class ApplyOutcome:
    ok: bool
    applied: tuple[str, ...] = ()
    errors: dict[str, str] = field(default_factory=dict)
    warnings: tuple[str, ...] = ()
    message: str = ""
    profile: Optional[str] = None
    preset: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "applied": list(self.applied),
            "errors": dict(self.errors),
            "warnings": list(self.warnings),
            "message": self.message,
            "profile": self.profile,
            "preset": self.preset,
        }

    as_dict = to_dict


# ---------------------------------------------------------------------------
# Controller
# ---------------------------------------------------------------------------
class SettingsBrowserController:
    """Testable state/controller for the searchable settings browser."""

    RECENT_LIMIT = 24

    def __init__(
        self,
        catalog: Optional[KnobCatalog] = None,
        *,
        schema_path: Optional["str | os.PathLike[str]"] = None,
        settings_path: Optional["str | os.PathLike[str]"] = None,
        prefs_path: Optional["str | os.PathLike[str]"] = None,
        load_saved: bool = True,
        load_prefs: bool = True,
        include_studio: bool = False,
        debounce_ms: float = 60.0,
        scheduler: Optional[Any] = None,
        recent_limit: Optional[int] = None,
    ) -> None:
        if catalog is None:
            catalog = load_catalog(schema_path, fallback=True, include_studio=include_studio)
        self.catalog = catalog
        self.index = SearchIndex(catalog)
        self.debounce_ms = max(0.0, float(debounce_ms))
        self._scheduler = scheduler
        self._debouncer = Debouncer(self.debounce_ms / 1000.0, scheduler=scheduler)

        if settings_path is None:
            env_path = os.environ.get("QWAN_SETTINGS_PATH") or os.environ.get("QWAN_BROWSER_SETTINGS_PATH")
            settings_path = env_path or str(Path.cwd() / "qwan.json")
        self.settings_path = Path(settings_path).expanduser()
        if prefs_path is None:
            env_prefs = os.environ.get("QWAN_SETTINGS_UI_STATE")
            prefs_path = env_prefs if env_prefs else None
        self.prefs_path: Optional[Path] = Path(prefs_path).expanduser() if prefs_path else None
        self._recent_limit = max(1, int(recent_limit or self.RECENT_LIMIT))

        self.saved: dict[str, Any] = {}
        self._pending: dict[str, Any] = {}
        self._invalid: dict[str, tuple[Any, str]] = {}
        self._unknown_saved: dict[str, Any] = {}
        self.load_error: str = ""
        self.load_warnings: list[str] = []
        self.prefs_error: str = ""
        self.last_saved_path: Optional[str] = None
        self.last_message: str = ""

        self.selected_key: Optional[str] = None
        self.favorites: list[str] = []
        self.recent: list[str] = []
        self.active_profile: Optional[str] = None
        self.active_preset: Optional[str] = None

        # Search / filter state
        self.query: str = ""
        self.applied_query: str = ""
        self.section: Optional[str] = None
        self.group: Optional[str] = None
        self.tag_filters: tuple[str, ...] = ()
        self.only_favorites: bool = False
        self.only_recent: bool = False
        self.only_dirty: bool = False
        self.only_invalid: bool = False

        self._content_version = 0
        self._query_cache: dict[str, tuple[SearchResult, ...]] = {}
        self._result_cache: Optional[tuple[Any, tuple[SearchResult, ...]]] = None
        self._listeners: list[Callable[[str, Optional[str]], None]] = []

        if load_saved:
            self._load_saved()
            self._pending = copy.deepcopy(self.saved)
        if load_prefs:
            self._load_prefs()

    # -- events ----------------------------------------------------------
    def add_listener(self, callback: Callable[[str, Optional[str]], None]) -> Callable[[], None]:
        self._listeners.append(callback)

        def remove() -> None:
            try:
                self._listeners.remove(callback)
            except ValueError:
                pass

        return remove

    on_change = add_listener

    def _touch(self, event: str = "change", key: Optional[str] = None) -> None:
        self._content_version += 1
        self._result_cache = None
        for callback in list(self._listeners):
            try:
                callback(event, key)
            except Exception:
                pass

    # -- disk load / save ------------------------------------------------
    def _load_saved(self) -> None:
        self.saved = {}
        self._unknown_saved = {}
        self.load_error = ""
        self.load_warnings = []
        if not self.settings_path.exists():
            return
        try:
            text = self.settings_path.read_text(encoding="utf-8")
        except OSError as exc:
            self.load_error = f"could not read {self.settings_path}: {exc}"
            return
        if not text.strip():
            return
        try:
            document = json.loads(text)
        except ValueError as exc:
            self.load_error = f"could not parse {self.settings_path}: {exc}"
            return
        if not isinstance(document, Mapping):
            self.load_error = f"{self.settings_path} root must be a JSON object"
            return
        for key, raw in flatten_document(document).items():
            knob = self.catalog.find(key)
            if knob is None:
                self._unknown_saved[key] = copy.deepcopy(raw)
                self.load_warnings.append(f"unknown key {key!r} preserved in file")
                continue
            ok, value, error = knob.validate(raw)
            if not ok:
                self.load_warnings.append(f"{key}: ignored saved value ({error})")
                continue
            if value != knob.default:
                self.saved[key] = value

    def _load_prefs(self) -> None:
        if self.prefs_path is None or not self.prefs_path.exists():
            return
        try:
            raw = json.loads(self.prefs_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            self.prefs_error = str(exc)
            return
        if not isinstance(raw, Mapping):
            return
        favorites_raw = raw.get("favorites")
        if isinstance(favorites_raw, list):
            self.favorites = [
                str(key) for key in favorites_raw if isinstance(key, str) and key in self.catalog
            ]
        recent_raw = raw.get("recent")
        if isinstance(recent_raw, list):
            seen: list[str] = []
            for key in recent_raw:
                if isinstance(key, str) and key in self.catalog and key not in seen:
                    seen.append(key)
            self.recent = seen[: self._recent_limit]
        if isinstance(raw.get("active_profile"), str) and raw["active_profile"] in self.catalog.profiles:
            self.active_profile = str(raw["active_profile"])
        if isinstance(raw.get("active_preset"), str) and raw["active_preset"] in self.catalog.presets:
            self.active_preset = str(raw["active_preset"])

    def _save_prefs(self) -> None:
        if self.prefs_path is None:
            return
        payload = {
            "favorites": list(self.favorites),
            "recent": list(self.recent),
            "active_profile": self.active_profile,
            "active_preset": self.active_preset,
        }
        try:
            _atomic_write_text(
                self.prefs_path, json.dumps(payload, indent=2, sort_keys=True) + "\n"
            )
            self.prefs_error = ""
        except OSError as exc:
            self.prefs_error = str(exc)

    def reload_from_disk(self) -> str:
        """Reload saved overrides from disk, discarding pending edits."""

        self._load_saved()
        self._pending = copy.deepcopy(self.saved)
        self._invalid.clear()
        self.last_message = "Reloaded settings from disk"
        self._touch("reload")
        return self.load_error

    # -- value helpers ---------------------------------------------------
    def saved_value(self, key: str) -> Any:
        knob = self.catalog.field(key)
        return copy.deepcopy(self.saved.get(key, knob.default))

    def pending_value(self, key: str) -> Any:
        knob = self.catalog.field(key)
        if key in self._pending:
            return copy.deepcopy(self._pending[key])
        return copy.deepcopy(knob.default)

    # Aliases matching the older SettingsManager naming.
    def value(self, key: str) -> Any:
        return self.pending_value(key)

    def effective_value(self, key: str) -> Any:
        return self.pending_value(key)

    def effective_values(self) -> dict[str, Any]:
        return {knob.key: self.pending_value(knob.key) for knob in self.catalog.fields}

    def default_value(self, key: str) -> Any:
        return copy.deepcopy(self.catalog.field(key).default)

    def is_dirty(self, key: str) -> bool:
        knob = self.catalog.field(key)
        if key in self._invalid:
            return True
        return self.pending_value(key) != self.saved_value(key)

    def is_invalid(self, key: str) -> bool:
        self.catalog.field(key)
        return key in self._invalid

    def field_error(self, key: str) -> str:
        entry = self._invalid.get(key)
        return entry[1] if entry is not None else ""

    def error_for(self, key: str) -> str:
        return self.field_error(key)

    def pending_text(self, key: str) -> str:
        knob = self.catalog.field(key)
        if key in self._invalid:
            raw = self._invalid[key][0]
            if isinstance(raw, str):
                return raw
            try:
                return json.dumps(raw)
            except (TypeError, ValueError):
                return str(raw)
        return knob.format_value(self.pending_value(key))

    def pending_input_text(self, key: str) -> str:
        knob = self.catalog.field(key)
        if key in self._invalid:
            return self.pending_text(key)
        return knob.input_text(self.pending_value(key))

    def is_changed_from_default(self, key: str) -> bool:
        knob = self.catalog.field(key)
        return self.pending_value(key) != knob.default or key in self._invalid

    def set_pending(self, key: str, raw: Any) -> tuple[bool, Any, str]:
        """Stage *raw* for *key*; return ``(ok, value, error)``."""

        knob = self.catalog.field(key)
        ok, value, error = knob.validate(raw)
        if not ok:
            self._invalid[key] = (copy.deepcopy(raw), error)
            self.last_message = f"{knob.label}: {error}"
            self._touch("invalid", key)
            return False, self.pending_value(key), error
        self._invalid.pop(key, None)
        self._pending[key] = value
        self.last_message = ""
        self._touch("edit", key)
        return True, value, ""

    def set_value(self, key: str, raw: Any) -> Any:
        ok, value, error = self.set_pending(key, raw)
        if not ok:
            raise KnobValidationError(key, error)
        return value

    def reset_knob(self, key: str) -> tuple[bool, str]:
        knob = self.catalog.field(key)
        self._invalid.pop(key, None)
        self._pending[key] = copy.deepcopy(knob.default)
        self.last_message = f"Reset {knob.label} to default"
        self._touch("reset", key)
        return True, ""

    reset_field = reset_knob
    reset_to_default = reset_knob

    def revert_knob(self, key: str) -> tuple[bool, str]:
        """Revert one pending knob to its saved value."""

        knob = self.catalog.field(key)
        self._invalid.pop(key, None)
        if key in self.saved:
            self._pending[key] = copy.deepcopy(self.saved[key])
        else:
            self._pending.pop(key, None)
        self.last_message = f"Reverted {knob.label} to saved value"
        self._touch("revert", key)
        return True, ""

    revert_field = revert_knob

    def reset_section(self, section: str) -> int:
        if self.catalog.find_section(section) is None:
            raise KeyError(f"unknown section {section!r}")
        count = 0
        for knob in self.catalog.fields_for(section):
            self._invalid.pop(knob.key, None)
            self._pending[knob.key] = copy.deepcopy(knob.default)
            count += 1
        self.last_message = f"Reset {count} knob(s) in {section} to default"
        self._touch("reset_section")
        return count

    def reset_all(self) -> int:
        count = 0
        for knob in self.catalog.fields:
            self._invalid.pop(knob.key, None)
            self._pending[knob.key] = copy.deepcopy(knob.default)
            count += 1
        self.active_profile = None
        self.active_preset = None
        self.last_message = f"Reset {count} knob(s) to defaults (unsaved)"
        self._touch("reset_all")
        return count

    def discard_changes(self) -> int:
        """Discard pending edits, reverting to saved values."""

        cleared = len(self.dirty_keys())
        self._pending = copy.deepcopy(self.saved)
        self._invalid.clear()
        self.last_message = "Discarded pending changes"
        self._touch("discard")
        return cleared

    def dirty_keys(self) -> list[str]:
        keys: list[str] = []
        for knob in self.catalog.fields:
            if self.is_dirty(knob.key):
                keys.append(knob.key)
        return keys

    def changed_keys(self) -> list[str]:
        return [knob.key for knob in self.catalog.fields if self.is_changed_from_default(knob.key)]

    @property
    def has_dirty(self) -> bool:
        return bool(self.dirty_keys())

    @property
    def dirty_count(self) -> int:
        return len(self.dirty_keys())

    @property
    def changed_count(self) -> int:
        return len(self.changed_keys())

    def validation_errors(self) -> dict[str, str]:
        return {key: message for key, (_raw, message) in self._invalid.items()}

    def validation_error_count(self) -> int:
        return len(self._invalid)

    def validate_all(self) -> bool:
        for knob in self.catalog.fields:
            try:
                value = self.pending_value(knob.key)
                knob.coerce(value)
            except KnobValidationError as exc:
                self._invalid[knob.key] = (value, exc.message)
        return not self._invalid

    # -- views / diffs / preview ----------------------------------------
    def _view(self, knob: KnobField) -> KnobView:
        pending_value = self.pending_value(knob.key)
        invalid = knob.key in self._invalid
        error = self.field_error(knob.key)
        saved_value = self.saved_value(knob.key)
        default = copy.deepcopy(knob.default)
        section = self.catalog.find_section(knob.section)
        section_title = section.title if section is not None else knob.section
        return KnobView(
            key=knob.key,
            label=knob.label,
            section=knob.section,
            section_title=section_title,
            group=knob.group,
            group_title=_group_title(self.catalog, knob.section, knob.group),
            kind=knob.kind.value,
            value=pending_value,
            default=default,
            saved=saved_value,
            text=knob.format_value(pending_value),
            input_text=self.pending_input_text(knob.key),
            default_text=knob.format_value(default),
            formatted=knob.format_value(pending_value),
            dirty=self.is_dirty(knob.key),
            changed_from_default=self.is_changed_from_default(knob.key),
            valid=not invalid,
            error=error,
            favorite=knob.key in self.favorites,
            description=knob.description,
            example=copy.deepcopy(knob.example),
            constraints=knob.hint_text(),
            tags=tuple(knob.tags),
            choices=knob.choices() if knob.kind == KnobKind.SELECT else (),
            restart_required=knob.restart_required,
            source=knob.source,
        )

    def view(self, key: str) -> KnobView:
        return self._view(self.catalog.field(key))

    field_view = view
    knob_view = view

    def selected_view(self) -> Optional[KnobView]:
        if not self.selected_key:
            return None
        knob = self.catalog.find(self.selected_key)
        return self._view(knob) if knob is not None else None

    def _change_record(
        self,
        knob: KnobField,
        *,
        pending_value: Any = None,
        saved_value: Any = None,
        raw: Any = None,
        include_invalid: bool = True,
    ) -> ChangeRecord:
        invalid = knob.key in self._invalid
        if pending_value is None:
            pending_value = self.pending_value(knob.key)
        if saved_value is None:
            saved_value = self.saved_value(knob.key)
        section = self.catalog.find_section(knob.section)
        error = self.field_error(knob.key)
        pending = pending_value
        default = copy.deepcopy(knob.default)
        text = knob.format_value(pending)
        if invalid and raw is not None:
            try:
                text = raw if isinstance(raw, str) else json.dumps(raw)
            except (TypeError, ValueError):
                text = str(raw)
        return ChangeRecord(
            key=knob.key,
            label=knob.label,
            section=knob.section,
            section_title=section.title if section is not None else knob.section,
            group=knob.group,
            group_title=_group_title(self.catalog, knob.section, knob.group),
            default=default,
            pending=copy.deepcopy(pending),
            saved=copy.deepcopy(saved_value),
            formatted=text,
            default_text=knob.format_value(default),
            text=text,
            dirty=(invalid or pending != saved_value),
            changed_from_default=(invalid or pending != default),
            valid=not invalid,
            error=error,
            raw=copy.deepcopy(raw),
            restart_required=knob.restart_required,
        )

    def diff_from_defaults(self) -> list[ChangeRecord]:
        records: list[ChangeRecord] = []
        for knob in self.catalog.fields:
            if knob.key in self._invalid:
                raw, _msg = self._invalid[knob.key]
                records.append(
                    self._change_record(
                        knob,
                        pending_value=self.pending_value(knob.key),
                        raw=raw,
                    )
                )
                continue
            pending_value = self.pending_value(knob.key)
            if pending_value != knob.default:
                records.append(
                    self._change_record(
                        knob, pending_value=pending_value, saved_value=self.saved_value(knob.key)
                    )
                )
        return records

    def diff_from_saved(self) -> list[ChangeRecord]:
        records: list[ChangeRecord] = []
        for knob in self.catalog.fields:
            if not self.is_dirty(knob.key):
                continue
            raw = self._invalid[knob.key][0] if knob.key in self._invalid else None
            records.append(self._change_record(knob, raw=raw))
        return records

    diff = diff_from_defaults

    def subsystem_impacts(self, diffs: Optional[Sequence[ChangeRecord]] = None) -> list[SubsystemImpact]:
        if diffs is None:
            diffs = self.diff_from_defaults()
        grouped: dict[str, list[ChangeRecord]] = {}
        order: list[str] = []
        for change in diffs:
            if change.section not in grouped:
                grouped[change.section] = []
                order.append(change.section)
            grouped[change.section].append(change)
        order.sort(key=lambda name: (self.catalog._section_order.get(name, 999), name))
        impacts: list[SubsystemImpact] = []
        for section_name in order:
            section = self.catalog.find_section(section_name)
            title = section.title if section is not None else section_name
            impacts.append(
                SubsystemImpact(
                    section=section_name,
                    title=title,
                    changes=tuple(grouped[section_name]),
                )
            )
        return impacts

    def preview(self) -> PreviewState:
        diffs = tuple(self.diff_from_defaults())
        dirty = tuple(self.diff_from_saved())
        errors = tuple(sorted(self.validation_errors().items()))
        impacts = tuple(self.subsystem_impacts(diffs))
        selected = self.selected_view()
        summary_lines: list[str] = []
        summary_lines.append(
            f"Profile: {self.active_profile or '(none)'} · Preset: {self.active_preset or '(none)'}"
        )
        summary_lines.append(
            f"Pending changes: {len(diffs)} knob(s) across {len(impacts)} subsystem(s) · "
            f"dirty {len(dirty)} · invalid {len(errors)}"
        )
        if selected is not None:
            status = "changed" if selected.changed_from_default else "default"
            if selected.error:
                status = f"invalid: {selected.error}"
            elif selected.dirty:
                status = "unsaved"
            summary_lines.append(
                f"Selected: {selected.label} [{selected.key}] = {selected.formatted} "
                f"(default {selected.default_text}, {status})"
            )
            summary_lines.append(
                f"Affects: {selected.section_title} › {selected.group_title} "
                f"({selected.kind}{'; restart required' if selected.restart_required else ''})"
            )
        else:
            summary_lines.append("Selected: (none)")
        if impacts:
            for impact in impacts:
                values = ", ".join(
                    f"{change.key}={change.formatted}" for change in impact.changes[:3]
                )
                if len(impact.changes) > 3:
                    values += f", +{len(impact.changes) - 3} more"
                summary_lines.append(f"  {impact.title}: {values}")
        else:
            summary_lines.append("No pending differences from defaults.")
        if errors:
            for key, message in errors[:5]:
                summary_lines.append(f"  ✗ {key}: {message}")
            if len(errors) > 5:
                summary_lines.append(f"  ✗ +{len(errors) - 5} more validation error(s)")
        return PreviewState(
            selected_key=self.selected_key,
            selected=selected,
            active_profile=self.active_profile,
            active_preset=self.active_preset,
            diffs=diffs,
            dirty=dirty,
            errors=errors,
            subsystems=impacts,
            summary=tuple(summary_lines),
            saved_path=str(self.settings_path),
        )

    # -- selection / favorites / recent ---------------------------------
    def select(self, key: Optional[str]) -> Optional[KnobView]:
        if key is None:
            self.selected_key = None
            self._touch("select")
            return None
        knob = self.catalog.field(key)
        changed = self.selected_key != key
        self.selected_key = knob.key
        added_recent = self.note_recent(knob.key)
        if changed or added_recent:
            self._touch("select", knob.key)
        return self._view(knob)

    def select_next(self, delta: int = 1) -> Optional[str]:
        results = self.results()
        if not results:
            self.selected_key = None
            return None
        keys = [knob.key for knob in results]
        if self.selected_key in keys:
            index = (keys.index(self.selected_key) + delta) % len(keys)
        else:
            index = 0 if delta >= 0 else len(keys) - 1
        self.select(keys[index])
        return self.selected_key

    def ensure_selected(self) -> Optional[str]:
        if self.selected_key and self.selected_key in self.catalog:
            return self.selected_key
        results = self.results()
        if results:
            self.select(results[0].key)
            return results[0].key
        return None

    def is_favorite(self, key: str) -> bool:
        self.catalog.field(key)
        return key in self.favorites

    def toggle_favorite(self, key: str) -> bool:
        knob = self.catalog.field(key)
        if key in self.favorites:
            self.favorites.remove(key)
            active = False
        else:
            self.favorites.append(key)
            active = True
        self._save_prefs()
        self.last_message = f"{'Added' if active else 'Removed'} favorite: {knob.label}"
        self._touch("favorite", key)
        return active

    def toggle_favorite_selected(self) -> bool:
        if not self.selected_key:
            return False
        return self.toggle_favorite(self.selected_key)

    def note_recent(self, key: str) -> bool:
        knob = self.catalog.field(key)
        if key in self.recent:
            if self.recent[0] == key:
                return False
            self.recent.remove(key)
        self.recent.insert(0, key)
        del self.recent[self._recent_limit :]
        self._save_prefs()
        return True

    def recent_keys(self) -> list[str]:
        return list(self.recent)

    def favorite_keys(self) -> list[str]:
        return list(self.favorites)

    # -- search / filters ------------------------------------------------
    def set_query(self, query: str) -> None:
        """Set search text; results update after the debounce interval."""

        self.query = str(query)
        self._touch("query")
        if self.debounce_ms <= 0:
            self._apply_query()
        else:
            self._debouncer.schedule(self._apply_query)

    def _apply_query(self) -> None:
        self.applied_query = self.query
        self._touch("search")

    def flush_search(self) -> list[KnobField]:
        """Apply a pending debounced query immediately and return results."""

        if self._debouncer.pending:
            self._debouncer.flush()
        elif self.applied_query != self.query:
            self._apply_query()
        return self.results()

    def search_now(self, query: Optional[str] = None) -> list[KnobField]:
        if query is not None:
            self.query = str(query)
        self._debouncer.cancel()
        self.applied_query = self.query
        self._touch("search")
        return self.results()

    @property
    def search_pending(self) -> bool:
        return self._debouncer.pending

    def set_section(self, section: Optional[str]) -> None:
        if section is not None and self.catalog.find_section(section) is None:
            raise KeyError(f"unknown section {section!r}")
        self.section = section
        self.group = None
        self._touch("filter")

    def set_group(self, group: Optional[str]) -> None:
        self.group = group
        self._touch("filter")

    def set_tag_filters(self, tags: Sequence[str]) -> None:
        unique: list[str] = []
        for tag in tags:
            text = str(tag)
            if text not in unique:
                unique.append(text)
        self.tag_filters = tuple(unique)
        self._touch("filter")

    def toggle_tag(self, tag: str) -> None:
        tag = str(tag)
        if tag in self.tag_filters:
            self.set_tag_filters([item for item in self.tag_filters if item != tag])
        else:
            self.set_tag_filters([*self.tag_filters, tag])

    def clear_tag_filters(self) -> None:
        if self.tag_filters:
            self.tag_filters = ()
            self._touch("filter")

    def set_only_favorites(self, value: bool) -> None:
        self.only_favorites = bool(value)
        self._touch("filter")

    def set_only_recent(self, value: bool) -> None:
        self.only_recent = bool(value)
        self._touch("filter")

    def set_only_dirty(self, value: bool) -> None:
        self.only_dirty = bool(value)
        self._touch("filter")

    def set_only_invalid(self, value: bool) -> None:
        self.only_invalid = bool(value)
        self._touch("filter")

    def toggle_only_favorites(self) -> bool:
        self.set_only_favorites(not self.only_favorites)
        return self.only_favorites

    def toggle_only_recent(self) -> bool:
        self.set_only_recent(not self.only_recent)
        return self.only_recent

    def toggle_only_dirty(self) -> bool:
        self.set_only_dirty(not self.only_dirty)
        return self.only_dirty

    def clear_filters(self) -> None:
        self.section = None
        self.group = None
        self.tag_filters = ()
        self.only_favorites = False
        self.only_recent = False
        self.only_dirty = False
        self.only_invalid = False
        self._touch("filter")

    def clear_all(self) -> None:
        self.clear_filters()
        self.search_now("")

    @property
    def has_filters(self) -> bool:
        return bool(
            self.section
            or self.group
            or self.tag_filters
            or self.only_favorites
            or self.only_recent
            or self.only_dirty
            or self.only_invalid
        )

    def filter_signature(self) -> tuple[Any, ...]:
        return (
            self.applied_query,
            self.section,
            self.group,
            self.tag_filters,
            self.only_favorites,
            self.only_recent,
            self.only_dirty,
            self.only_invalid,
            self._content_version,
        )

    def _query_results(self, query: str) -> tuple[SearchResult, ...]:
        cached = self._query_cache.get(query)
        if cached is not None:
            return cached
        results = tuple(self.index.query(query))
        if len(self._query_cache) > 32:
            self._query_cache.clear()
        self._query_cache[query] = results
        return results

    def _matches_filters(
        self,
        result: SearchResult,
        *,
        honor_section: bool = True,
        honor_group: bool = True,
        honor_tags: bool = True,
        honor_flags: bool = True,
    ) -> bool:
        knob = result.knob
        if honor_section and self.section is not None and knob.section != self.section:
            return False
        if honor_group and self.group is not None and knob.group != self.group:
            return False
        if honor_tags and self.tag_filters:
            tag_set = {tag.casefold() for tag in knob.tags}
            for tag in self.tag_filters:
                if tag.casefold() not in tag_set:
                    return False
        if honor_flags:
            if self.only_favorites and knob.key not in self.favorites:
                return False
            if self.only_recent and knob.key not in self.recent:
                return False
            if self.only_dirty and not self.is_dirty(knob.key):
                return False
            if self.only_invalid and knob.key not in self._invalid:
                return False
        return True

    def search_results(self) -> list[SearchResult]:
        signature = self.filter_signature()
        cache = self._result_cache
        if cache is not None and cache[0] == signature:
            return list(cache[1])
        query_results = self._query_results(self.applied_query)
        filtered = tuple(
            result for result in query_results if self._matches_filters(result)
        )
        self._result_cache = (signature, filtered)
        return list(filtered)

    def results(self) -> list[KnobField]:
        return [result.knob for result in self.search_results()]

    def result_keys(self) -> list[str]:
        return [result.key for result in self.search_results()]

    @property
    def result_count(self) -> int:
        return len(self.search_results())

    def section_counts(self) -> dict[str, int]:
        """Counts per section under query/tags/flags (ignoring section/group)."""

        counts: dict[str, int] = {}
        for result in self._query_results(self.applied_query):
            if not self._matches_filters(
                result, honor_section=False, honor_group=False, honor_tags=True, honor_flags=True
            ):
                continue
            section = result.knob.section
            counts[section] = counts.get(section, 0) + 1
        return counts

    def group_counts(self, section: Optional[str] = None) -> dict[str, int]:
        target = self.section if section is None else section
        counts: dict[str, int] = {}
        for result in self._query_results(self.applied_query):
            if target is not None and result.knob.section != target:
                continue
            if not self._matches_filters(
                result, honor_section=False, honor_group=False, honor_tags=True, honor_flags=True
            ):
                continue
            group = result.knob.group
            counts[group] = counts.get(group, 0) + 1
        return counts

    def tag_counts(self) -> dict[str, int]:
        """Tag counts among query-filtered knobs (for the tag filter panel)."""

        counts: dict[str, int] = {}
        base_results = self._query_results(self.applied_query)
        for result in base_results:
            if self.section is not None and result.knob.section != self.section:
                continue
            if self.group is not None and result.knob.group != self.group:
                continue
            for tag in result.knob.tags:
                counts[tag] = counts.get(tag, 0) + 1
        # Ensure selected tags remain visible even when their count is zero.
        for tag in self.tag_filters:
            counts.setdefault(tag, 0)
        return counts

    def tags(self, limit: Optional[int] = None) -> list[str]:
        counts = self.tag_counts()
        ordered = sorted(counts, key=lambda tag: (-counts[tag], tag))
        if limit is not None:
            ordered = ordered[:limit]
        return ordered

    # -- profiles and presets -------------------------------------------
    def profiles(self) -> list[KnobProfile]:
        return list(self.catalog.profiles.values())

    def presets(self) -> list[KnobPreset]:
        return list(self.catalog.presets.values())

    def profile_names(self) -> list[str]:
        return self.catalog.profile_names()

    def preset_names(self) -> list[str]:
        return self.catalog.preset_names()

    def _apply_values(
        self, values: Mapping[str, Any], *, replace: bool
    ) -> tuple[dict[str, Any], dict[str, str], list[str]]:
        coerced: dict[str, Any] = {}
        errors: dict[str, str] = {}
        warnings: list[str] = []
        for key, raw in values.items():
            knob = self.catalog.find(key)
            if knob is None:
                warnings.append(f"unknown knob {key!r} ignored")
                continue
            ok, value, error = knob.validate(raw)
            if not ok:
                errors[key] = error
                continue
            coerced[key] = value
        if errors:
            return {}, errors, warnings
        if replace:
            self._pending = {}
            self._invalid.clear()
        for key, value in coerced.items():
            self._pending[key] = copy.deepcopy(value)
            self._invalid.pop(key, None)
        return coerced, {}, warnings

    def apply_profile(self, name: str, *, replace: bool = False) -> ApplyOutcome:
        if name not in self.catalog.profiles:
            return ApplyOutcome(False, errors={"profile": f"unknown profile {name!r}"}, message=f"Unknown profile {name!r}")
        values, warnings, resolve_errors = self.catalog.resolve_profile_values(name)
        if resolve_errors:
            return ApplyOutcome(
                False,
                errors={"profile": "; ".join(resolve_errors)},
                warnings=tuple(warnings),
                message="Profile could not be resolved",
                profile=name,
            )
        coerced, errors, apply_warnings = self._apply_values(values, replace=replace)
        warnings.extend(apply_warnings)
        if errors:
            return ApplyOutcome(
                False,
                errors=errors,
                warnings=tuple(warnings),
                message=f"Profile {name!r} has invalid value(s)",
                profile=name,
            )
        self.active_profile = name
        if replace:
            self.active_preset = None
        self._save_prefs()
        self.last_message = f"Applied profile {name} to {len(coerced)} knob(s) (unsaved)"
        self._touch("profile")
        return ApplyOutcome(
            True,
            applied=tuple(coerced),
            warnings=tuple(warnings),
            message=self.last_message,
            profile=name,
        )

    def switch_profile(self, name: str) -> ApplyOutcome:
        """Switch to profile *name*, replacing prior pending overrides."""

        return self.apply_profile(name, replace=True)

    def clear_profile(self) -> None:
        self.active_profile = None
        self._save_prefs()
        self._touch("profile")

    def apply_preset(self, name: str) -> ApplyOutcome:
        if name not in self.catalog.presets:
            return ApplyOutcome(False, errors={"preset": f"unknown preset {name!r}"}, message=f"Unknown preset {name!r}")
        values, warnings, resolve_errors = self.catalog.resolve_preset_values(name)
        if resolve_errors:
            return ApplyOutcome(
                False,
                errors={"preset": "; ".join(resolve_errors)},
                warnings=tuple(warnings),
                message="Preset could not be resolved",
                preset=name,
            )
        coerced, errors, apply_warnings = self._apply_values(values, replace=False)
        warnings.extend(apply_warnings)
        if errors:
            return ApplyOutcome(
                False,
                errors=errors,
                warnings=tuple(warnings),
                message=f"Preset {name!r} has invalid value(s)",
                preset=name,
            )
        self.active_preset = name
        self._save_prefs()
        self.last_message = f"Applied preset {name} to {len(coerced)} knob(s) (unsaved)"
        self._touch("preset")
        return ApplyOutcome(
            True,
            applied=tuple(coerced),
            warnings=tuple(warnings),
            message=self.last_message,
            preset=name,
        )

    # -- JSON import / export -------------------------------------------
    def document(self, mode: str = "diff") -> dict[str, Any]:
        """Build a nested JSON document for *mode*.

        ``diff``/``overrides``: pending values differing from defaults.
        ``pending``/``effective``: every knob's pending value.
        ``saved``: saved overrides from disk.
        """

        normalized = str(mode).casefold()
        if normalized in ("diff", "overrides"):
            flat: dict[str, Any] = {}
            for knob in self.catalog.fields:
                if knob.key in self._invalid:
                    raise KnobValidationError(knob.key, "cannot export invalid value")
                value = self.pending_value(knob.key)
                if value != knob.default:
                    flat[knob.key] = value
            return nest_document(flat)
        if normalized in ("pending", "effective", "all"):
            flat = {knob.key: self.pending_value(knob.key) for knob in self.catalog.fields}
            return nest_document(flat)
        if normalized == "saved":
            return nest_document(self.saved)
        raise ValueError(f"unknown export mode {mode!r}; use diff, pending or saved")

    def export_json_text(self, mode: str = "diff") -> str:
        document = self.document(mode)
        return json.dumps(document, indent=2, sort_keys=True) + "\n"

    def export_json(
        self,
        path: Optional["str | os.PathLike[str]"] = None,
        *,
        mode: str = "diff",
    ) -> ExportOutcome:
        target = Path(path).expanduser() if path is not None else self.settings_path
        normalized = str(mode).casefold()
        if normalized in ("diff", "overrides"):
            mode = "diff"
        elif normalized in ("pending", "effective", "all"):
            mode = "pending"
        elif normalized == "saved":
            mode = "saved"
        else:
            return ExportOutcome(
                False,
                str(target),
                mode=str(mode),
                errors={"mode": f"unknown export mode {mode!r}"},
                message=f"Unknown export mode {mode!r}",
            )
        if self.validation_error_count():
            errors = self.validation_errors()
            return ExportOutcome(
                False,
                str(target),
                mode=mode,
                errors=errors,
                message=f"Validation failed: {len(errors)} invalid knob(s)",
            )
        try:
            document = self.document(mode)
            text = json.dumps(document, indent=2, sort_keys=True) + "\n"
            flat_count = len(flatten_document(document))
            _atomic_write_text(target, text)
        except (OSError, ValueError, KnobValidationError) as exc:
            return ExportOutcome(
                False,
                str(target),
                mode=mode,
                errors={"io": str(exc)},
                message=f"Could not export settings: {exc}",
            )
        message = f"Exported {flat_count} knob(s) ({mode}) to {target}"
        self.last_message = message
        self.last_saved_path = str(target) if mode in ("diff", "pending") else self.last_saved_path
        return ExportOutcome(
            True, str(target), format="json", mode=mode, count=flat_count, message=message
        )

    export_to_json = export_json

    def import_json_text(
        self,
        text: str,
        *,
        replace: bool = False,
        source: str = "<json>",
    ) -> ImportOutcome:
        source = str(source)
        try:
            document = json.loads(text) if str(text).strip() else {}
        except ValueError as exc:
            return ImportOutcome(
                False,
                errors={"json": str(exc)},
                message=f"Invalid JSON: {exc}",
                source=source,
            )
        if not isinstance(document, Mapping):
            return ImportOutcome(
                False,
                errors={"json": "root must be a JSON object"},
                message="Settings JSON root must be an object",
                source=source,
            )
        flat = flatten_document(document)
        valid: dict[str, Any] = {}
        errors: dict[str, str] = {}
        warnings: list[str] = []
        for key, raw in flat.items():
            knob = self.catalog.find(key)
            if knob is None:
                warnings.append(f"unknown key {key!r} ignored")
                continue
            ok, value, error = knob.validate(raw)
            if not ok:
                errors[key] = error
                continue
            valid[key] = value
        if errors:
            return ImportOutcome(
                False,
                applied=(),
                errors=errors,
                warnings=tuple(warnings),
                message=f"Import rejected: {len(errors)} invalid knob(s)",
                source=source,
            )
        if replace:
            self._pending = {}
            self._invalid.clear()
        for key, value in valid.items():
            self._pending[key] = copy.deepcopy(value)
            self._invalid.pop(key, None)
        self.last_message = (
            f"Imported {len(valid)} knob(s) from {source}"
            + (" (replaced pending values)" if replace else "")
        )
        self._touch("import")
        return ImportOutcome(
            True,
            applied=tuple(valid),
            errors={},
            warnings=tuple(warnings),
            message=self.last_message,
            source=source,
            replaced=replace,
        )

    def import_json_file(
        self,
        path: "str | os.PathLike[str]",
        *,
        replace: bool = False,
    ) -> ImportOutcome:
        target = Path(path).expanduser()
        try:
            text = target.read_text(encoding="utf-8")
        except OSError as exc:
            return ImportOutcome(
                False,
                errors={"io": str(exc)},
                message=f"Could not read {target}: {exc}",
                source=str(target),
            )
        return self.import_json_text(text, replace=replace, source=str(target))

    import_json = import_json_file

    # -- save ------------------------------------------------------------
    def save(self, path: Optional["str | os.PathLike[str]"] = None) -> SaveOutcome:
        target = Path(path).expanduser() if path is not None else self.settings_path
        errors = self.validation_errors()
        if errors:
            message = f"Validation failed: {len(errors)} knob(s) need attention"
            self.last_message = message
            return SaveOutcome(False, str(target), (), dict(errors), message)
        dirty = self.dirty_keys()
        if not dirty:
            message = "No changes to save"
            self.last_message = message
            return SaveOutcome(True, str(target), (), {}, message)
        flat_saved = copy.deepcopy(self.saved)
        for key in dirty:
            knob = self.catalog.field(key)
            value = self.pending_value(key)
            if value == knob.default:
                flat_saved.pop(key, None)
            else:
                flat_saved[key] = value
        document = nest_document(flat_saved)
        # Preserve unknown keys that were already in the file.
        for key, value in self._unknown_saved.items():
            parts = key.split(".")
            current = document
            for part in parts[:-1]:
                child = current.get(part)
                if not isinstance(child, dict):
                    child = {}
                    current[part] = child
                current = child
            current.setdefault(parts[-1], copy.deepcopy(value))
        try:
            text = json.dumps(document, indent=2, sort_keys=True) + "\n"
            _atomic_write_text(target, text)
        except OSError as exc:
            message = f"Could not save {target}: {exc}"
            self.last_message = message
            return SaveOutcome(False, str(target), (), {"io": str(exc)}, message)
        self.saved = flat_saved
        self.settings_path = target
        self._pending = copy.deepcopy(self.saved)
        self._invalid.clear()
        self.last_saved_path = str(target)
        self.last_message = f"Saved {len(dirty)} knob(s) to {target}"
        self._touch("save")
        return SaveOutcome(True, str(target), tuple(dirty), {}, self.last_message)


def _group_title(catalog: KnobCatalog, section: str, group: str) -> str:
    sec = catalog.find_section(section)
    if sec is not None:
        for item in sec.groups:
            if item.name == group:
                return item.title
    return group


__all__ = [
    "ApplyOutcome",
    "ChangeRecord",
    "ExportOutcome",
    "ImportOutcome",
    "KnobView",
    "PreviewState",
    "SaveOutcome",
    "SettingsBrowserController",
    "SubsystemImpact",
    "flatten_document",
    "nest_document",
]
