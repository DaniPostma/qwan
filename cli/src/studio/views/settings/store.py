"""Layered knob store, profile/preset overlays and persistence.

Precedence (highest first):

1. ``cli``    — explicit overrides passed by the hosting command.
2. ``env``    — ``QWAN_<KEY>`` / ``QWAN_SETTINGS_<KEY>`` variables.
3. ``project``— ``<workspace>/qwan.json``.
4. ``user``   — ``$XDG_CONFIG_HOME/qwan/qwan.json``.
5. ``system`` — ``/etc/qwan/qwan.json``.
6. ``profile``— active profile overlay (built-in or user-defined).
7. ``preset`` — active preset overlay.
8. ``default``— schema default.

Pending edits are validated and kept separate from saved effective values so
the view can show dirty state, live impact previews and discard/revert without
writing anything.  Saving only touches the selected target scope.
"""

from __future__ import annotations

import copy
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence

from .fileio import (
    SettingsFileError,
    dumps_document,
    flatten_document,
    get_document_key,
    infer_format,
    loads_document,
    read_document,
    remove_document_key,
    set_document_key,
    write_document,
)
from .knobs import (
    Knob,
    KnobError,
    KnobSchema,
    KnobValidationError,
    Overlay,
    load_knob_schema,
)

LAYERS: tuple[str, ...] = (
    "cli",
    "env",
    "project",
    "user",
    "system",
    "profile",
    "preset",
    "default",
)
FILE_LAYERS: tuple[str, ...] = ("system", "user", "project")
WRITE_SCOPES: tuple[str, ...] = ("user", "project", "system")
SOURCE_LABELS: dict[str, str] = {
    "cli": "CLI",
    "env": "ENV",
    "project": "PROJECT",
    "user": "USER",
    "system": "SYSTEM",
    "profile": "PROFILE",
    "preset": "PRESET",
    "default": "DEFAULT",
}
OVERLAY_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")


class SettingsError(Exception):
    """Base error for the settings store."""


class SettingsIOError(SettingsError):
    """Raised when a settings file cannot be read or written."""


@dataclass(frozen=True)
class SettingsPaths:
    workspace: Path
    project_path: Path
    user_path: Path
    system_path: Path
    profiles_path: Path
    presets_path: Path
    explicit_project: bool = False

    def path_for(self, scope: str) -> Optional[Path]:
        if scope == "project":
            return self.project_path
        if scope == "user":
            return self.user_path
        if scope == "system":
            return self.system_path
        return None

    def origin_for(self, layer: str) -> str:
        if layer == "env":
            return "environment"
        if layer == "cli":
            return "command line overrides"
        if layer == "profile":
            return str(self.profiles_path)
        if layer == "preset":
            return str(self.presets_path)
        if layer == "default":
            return "schema defaults"
        path = self.path_for(layer)
        return str(path) if path is not None else layer

    @classmethod
    def discover(
        cls,
        workspace: Optional["str | os.PathLike[str]"] = None,
        env: Optional[Mapping[str, str]] = None,
        project_file: Optional["str | os.PathLike[str]"] = None,
        user_file: Optional["str | os.PathLike[str]"] = None,
        system_file: Optional["str | os.PathLike[str]"] = None,
        profiles_file: Optional["str | os.PathLike[str]"] = None,
        presets_file: Optional["str | os.PathLike[str]"] = None,
    ) -> "SettingsPaths":
        environment = os.environ if env is None else env
        raw_workspace = workspace or _env(environment, "QWAN_WORKSPACE") or os.getcwd()
        ws = Path(raw_workspace).expanduser()
        try:
            ws = ws.resolve()
        except OSError:
            pass
        explicit_project = False
        raw_project = (
            project_file
            or _env(environment, "QWAN_PROJECT_SETTINGS")
            or _env(environment, "QWAN_STUDIO_PROJECT_SETTINGS")
        )
        if raw_project:
            project_path = Path(raw_project).expanduser()
            explicit_project = True
        else:
            project_path = ws / "qwan.json"
        raw_user = (
            user_file
            or _env(environment, "QWAN_USER_SETTINGS")
            or _env(environment, "QWAN_STUDIO_USER_SETTINGS")
        )
        if raw_user:
            user_path = Path(raw_user).expanduser()
        else:
            user_path = _default_user_path(environment)
        raw_system = (
            system_file
            or _env(environment, "QWAN_SYSTEM_SETTINGS")
            or _env(environment, "QWAN_STUDIO_SYSTEM_SETTINGS")
        )
        if raw_system:
            system_path = Path(raw_system).expanduser()
        else:
            system_path = _default_system_path(environment)
        studio_dir = user_path.parent / "studio"
        raw_profiles = (
            profiles_file
            or _env(environment, "QWAN_STUDIO_PROFILES")
            or _env(environment, "QWAN_PROFILES_FILE")
        )
        profiles_path = (
            Path(raw_profiles).expanduser() if raw_profiles else studio_dir / "profiles.json"
        )
        raw_presets = (
            presets_file
            or _env(environment, "QWAN_STUDIO_PRESETS")
            or _env(environment, "QWAN_PRESETS_FILE")
        )
        presets_path = (
            Path(raw_presets).expanduser() if raw_presets else studio_dir / "presets.json"
        )
        return cls(
            workspace=ws,
            project_path=project_path,
            user_path=user_path,
            system_path=system_path,
            profiles_path=profiles_path,
            presets_path=presets_path,
            explicit_project=explicit_project,
        )

    def describe(self) -> dict[str, Any]:
        return {
            "workspace": str(self.workspace),
            "project_path": str(self.project_path),
            "user_path": str(self.user_path),
            "system_path": str(self.system_path),
            "profiles_path": str(self.profiles_path),
            "presets_path": str(self.presets_path),
        }


def _env(environment: Mapping[str, str], name: str) -> Optional[str]:
    value = environment.get(name)
    if value is None:
        return None
    value = value.strip()
    return value or None


def _default_user_path(environment: Mapping[str, str]) -> Path:
    appdata = _env(environment, "APPDATA")
    if os.name == "nt" and appdata:
        return Path(appdata) / "qwan" / "qwan.json"
    xdg = _env(environment, "XDG_CONFIG_HOME")
    if xdg:
        base = Path(xdg).expanduser()
    else:
        home = _env(environment, "HOME") or _env(environment, "USERPROFILE")
        base = (Path(home) if home else Path.home()) / ".config"
    return base / "qwan" / "qwan.json"


def _default_system_path(environment: Mapping[str, str]) -> Path:
    if os.name == "nt":
        programdata = _env(environment, "PROGRAMDATA")
        if programdata:
            return Path(programdata) / "qwan" / "qwan.json"
    return Path("/etc/qwan/qwan.json")


def env_names_for(key: str) -> tuple[str, str]:
    normalized = re.sub(r"[^A-Za-z0-9]+", "_", key).strip("_").upper()
    return (f"QWAN_{normalized}", f"QWAN_SETTINGS_{normalized}")


# ---------------------------------------------------------------------------
# Result / event records
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class LayerValue:
    layer: str
    value: Any
    origin: str
    raw: Any = None
    valid: bool = True
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "layer": self.layer,
            "label": SOURCE_LABELS.get(self.layer, self.layer.upper()),
            "value": self.value if self.valid else None,
            "raw": self.raw,
            "origin": self.origin,
            "valid": self.valid,
            "error": self.error,
        }


@dataclass(frozen=True)
class ValueResolution:
    key: str
    value: Any
    source: str
    locked: bool
    layers: tuple[LayerValue, ...] = ()
    errors: tuple[str, ...] = ()
    env_names: tuple[str, ...] = ()

    @property
    def source_label(self) -> str:
        return SOURCE_LABELS.get(self.source, self.source.upper())

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "value": self.value,
            "source": self.source,
            "source_label": self.source_label,
            "locked": self.locked,
            "layers": [layer.to_dict() for layer in self.layers],
            "errors": list(self.errors),
            "env_names": list(self.env_names),
        }


@dataclass(frozen=True)
class SaveResult:
    ok: bool
    path: Optional[str] = None
    saved: tuple[str, ...] = ()
    errors: dict[str, str] = field(default_factory=dict)
    message: str = ""
    scope: str = "user"

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "path": self.path,
            "saved": list(self.saved),
            "errors": dict(self.errors),
            "message": self.message,
            "scope": self.scope,
        }


@dataclass(frozen=True)
class ImportResult:
    ok: bool
    applied: tuple[str, ...] = ()
    errors: dict[str, str] = field(default_factory=dict)
    warnings: tuple[str, ...] = ()
    message: str = ""
    source: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "applied": list(self.applied),
            "errors": dict(self.errors),
            "warnings": list(self.warnings),
            "message": self.message,
            "source": self.source,
        }


@dataclass(frozen=True)
class ExportResult:
    ok: bool
    path: str = ""
    fmt: str = "json"
    mode: str = "pending"
    bytes_written: int = 0
    message: str = ""
    errors: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "path": self.path,
            "fmt": self.fmt,
            "mode": self.mode,
            "bytes_written": self.bytes_written,
            "message": self.message,
            "errors": dict(self.errors),
        }


@dataclass(frozen=True)
class OverlayApplyResult:
    ok: bool
    name: str
    kind: str
    applied: tuple[str, ...] = ()
    skipped: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    errors: dict[str, str] = field(default_factory=dict)
    message: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "name": self.name,
            "kind": self.kind,
            "applied": list(self.applied),
            "skipped": list(self.skipped),
            "warnings": list(self.warnings),
            "errors": dict(self.errors),
            "message": self.message,
        }


@dataclass(frozen=True)
class ChangeEvent:
    kind: str
    key: str = ""
    value: Any = None
    keys: tuple[str, ...] = ()
    message: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "key": self.key,
            "value": self.value,
            "keys": list(self.keys),
            "message": self.message,
        }


# ---------------------------------------------------------------------------
# Overlay store (profiles and presets)
# ---------------------------------------------------------------------------
class OverlayStore:
    """Built-in schema overlays plus user-defined profiles and presets."""

    def __init__(
        self,
        schema: KnobSchema,
        paths: SettingsPaths,
        env: Optional[Mapping[str, str]] = None,
    ) -> None:
        self.schema = schema
        self.paths = paths
        self._env = os.environ if env is None else env
        self.builtin_profiles: dict[str, Overlay] = dict(schema.profiles)
        self.builtin_presets: dict[str, Overlay] = dict(schema.presets)
        self.custom_profiles: dict[str, Overlay] = {}
        self.custom_presets: dict[str, Overlay] = {}
        self.load_errors: dict[str, str] = {}
        self._load()

    def _load(self) -> None:
        self.custom_profiles = {}
        self.custom_presets = {}
        self.load_errors = {}
        self._load_overlay_file(
            self.paths.profiles_path, "profile", self.custom_profiles
        )
        self._load_overlay_file(
            self.paths.presets_path, "preset", self.custom_presets
        )

    def _load_overlay_file(
        self, path: Path, kind: str, target: dict[str, Overlay]
    ) -> None:
        doc, error = read_document(path)
        if error:
            self.load_errors[kind] = error
            return
        if not doc:
            return
        body = doc
        wrapper_key = "profiles" if kind == "profile" else "presets"
        if isinstance(doc.get(wrapper_key), Mapping):
            body = doc[wrapper_key]
        for name, raw in body.items():
            if not isinstance(raw, Mapping):
                continue
            values = raw.get("values")
            if not isinstance(values, Mapping):
                values = {}
            extends_raw = raw.get("extends")
            if isinstance(extends_raw, str):
                extends = (extends_raw,)
            elif isinstance(extends_raw, (list, tuple)):
                extends = tuple(str(item) for item in extends_raw)
            else:
                extends = ()
            target[str(name)] = Overlay(
                name=str(name),
                kind=kind,
                description=str(raw.get("description") or ""),
                extends=extends,
                values={str(key): value for key, value in values.items()},
                builtin=False,
            )

    def _persist(self, kind: str) -> None:
        if kind == "profile":
            doc = {
                "profiles": {
                    name: {
                        "description": overlay.description,
                        "extends": list(overlay.extends),
                        "values": dict(overlay.values),
                    }
                    for name, overlay in sorted(self.custom_profiles.items())
                }
            }
            path = self.paths.profiles_path
        else:
            doc = {
                "presets": {
                    name: {
                        "description": overlay.description,
                        "values": dict(overlay.values),
                    }
                    for name, overlay in sorted(self.custom_presets.items())
                }
            }
            path = self.paths.presets_path
        try:
            write_document(path, doc, "json")
        except SettingsFileError as exc:
            raise SettingsIOError(str(exc)) from None

    # -- lookup ----------------------------------------------------------
    @property
    def profiles(self) -> dict[str, Overlay]:
        merged = dict(self.builtin_profiles)
        merged.update(self.custom_profiles)
        return merged

    @property
    def presets(self) -> dict[str, Overlay]:
        merged = dict(self.builtin_presets)
        merged.update(self.custom_presets)
        return merged

    def profile_names(self) -> list[str]:
        return sorted(self.profiles.keys())

    def preset_names(self) -> list[str]:
        return sorted(self.presets.keys())

    def get_profile(self, name: str) -> Overlay:
        try:
            return self.profiles[name]
        except KeyError:
            raise SettingsError(f"unknown profile {name!r}") from None

    def get_preset(self, name: str) -> Overlay:
        try:
            return self.presets[name]
        except KeyError:
            raise SettingsError(f"unknown preset {name!r}") from None

    def find_overlay(self, name: str) -> Optional[Overlay]:
        if name in self.profiles:
            return self.profiles[name]
        if name in self.presets:
            return self.presets[name]
        return None

    def resolve_values(
        self,
        name: str,
        kind: str = "profile",
        _stack: Optional[tuple[str, ...]] = None,
    ) -> dict[str, Any]:
        overlay = self.get_profile(name) if kind == "profile" else self.get_preset(name)
        stack = _stack or ()
        if name in stack:
            chain = " -> ".join(stack + (name,))
            raise SettingsError(f"overlay inheritance cycle: {chain}")
        values: dict[str, Any] = {}
        for parent in overlay.extends:
            parent_overlay = self.find_overlay(parent)
            if parent_overlay is None:
                raise SettingsError(
                    f"{kind} {name!r} extends unknown overlay {parent!r}"
                )
            parent_kind = "profile" if parent in self.profiles else "preset"
            values.update(
                self.resolve_values(parent, parent_kind, stack + (name,))
            )
        values.update(dict(overlay.values))
        return values

    def resolve_chain(self, name: str, kind: str = "profile") -> list[str]:
        overlay = self.get_profile(name) if kind == "profile" else self.get_preset(name)
        chain: list[str] = []

        def walk(item: Overlay, seen: set[str]) -> None:
            if item.name in seen:
                raise SettingsError(f"overlay inheritance cycle at {item.name!r}")
            seen.add(item.name)
            for parent in item.extends:
                parent_overlay = self.find_overlay(parent)
                if parent_overlay is None:
                    raise SettingsError(
                        f"{item.name!r} extends unknown overlay {parent!r}"
                    )
                walk(parent_overlay, seen)
            if item.name not in chain:
                chain.append(item.name)

        walk(overlay, set())
        return chain

    def overlay_warnings(self, name: str, kind: str = "profile") -> list[str]:
        try:
            values = self.resolve_values(name, kind)
        except SettingsError as exc:
            return [str(exc)]
        warnings: list[str] = []
        for key in values:
            if self.schema.find(key) is None:
                warnings.append(f"unknown knob {key!r} (ignored by this schema)")
        return warnings

    # -- mutation --------------------------------------------------------
    def validate_overlay_name(self, name: str) -> str:
        normalized = str(name).strip().lower()
        if not OVERLAY_NAME_RE.match(normalized):
            raise SettingsError(
                "overlay name must match [a-z0-9][a-z0-9_-]*"
            )
        return normalized

    def save_profile(self, overlay: Overlay) -> Path:
        name = self.validate_overlay_name(overlay.name)
        if not isinstance(overlay.values, Mapping):
            raise SettingsError("profile values must be a mapping")
        stored = Overlay(
            name=name,
            kind="profile",
            description=overlay.description,
            extends=tuple(overlay.extends),
            values={str(key): value for key, value in overlay.values.items()},
            builtin=False,
        )
        self.custom_profiles[name] = stored
        try:
            self._persist("profile")
        except SettingsIOError:
            self.custom_profiles.pop(name, None)
            raise
        return self.paths.profiles_path

    def save_preset(self, overlay: Overlay) -> Path:
        name = self.validate_overlay_name(overlay.name)
        if not isinstance(overlay.values, Mapping):
            raise SettingsError("preset values must be a mapping")
        stored = Overlay(
            name=name,
            kind="preset",
            description=overlay.description,
            extends=(),
            values={str(key): value for key, value in overlay.values.items()},
            builtin=False,
        )
        self.custom_presets[name] = stored
        try:
            self._persist("preset")
        except SettingsIOError:
            self.custom_presets.pop(name, None)
            raise
        return self.paths.presets_path

    def delete_profile(self, name: str) -> bool:
        if name not in self.custom_profiles:
            if name in self.builtin_profiles:
                raise SettingsError(
                    f"cannot delete built-in profile {name!r}; edit or override it instead"
                )
            raise SettingsError(f"unknown profile {name!r}")
        previous = self.custom_profiles.pop(name)
        try:
            self._persist("profile")
        except SettingsIOError:
            self.custom_profiles[name] = previous
            raise
        return True

    def delete_preset(self, name: str) -> bool:
        if name not in self.custom_presets:
            if name in self.builtin_presets:
                raise SettingsError(
                    f"cannot delete built-in preset {name!r}; edit or override it instead"
                )
            raise SettingsError(f"unknown preset {name!r}")
        previous = self.custom_presets.pop(name)
        try:
            self._persist("preset")
        except SettingsIOError:
            self.custom_presets[name] = previous
            raise
        return True

    def reset_profile(self, name: str) -> bool:
        if name in self.custom_profiles:
            del self.custom_profiles[name]
            self._persist("profile")
            return True
        return False

    def reset_preset(self, name: str) -> bool:
        if name in self.custom_presets:
            del self.custom_presets[name]
            self._persist("preset")
            return True
        return False

    def export_overlay(
        self,
        name: str,
        kind: str,
        path: Optional["str | os.PathLike[str]"] = None,
        fmt: Optional[str] = None,
    ) -> ExportResult:
        try:
            overlay = self.get_profile(name) if kind == "profile" else self.get_preset(name)
        except SettingsError as exc:
            return ExportResult(False, message=str(exc), errors={"overlay": str(exc)})
        wrapper_key = "profiles" if kind == "profile" else "presets"
        doc = {wrapper_key: {overlay.name: overlay.as_dict()}}
        doc[wrapper_key][overlay.name].pop("kind", None)
        doc[wrapper_key][overlay.name].pop("builtin", None)
        doc[wrapper_key][overlay.name].pop("name", None)
        if path is None:
            suffix = "json"
            path = self.paths.workspace / f"qwan-{kind}-{overlay.name}.{suffix}"
        target = Path(path).expanduser()
        try:
            chosen = infer_format(target, fmt)
            written = write_document(target, doc, chosen)
        except SettingsFileError as exc:
            return ExportResult(
                False,
                str(target),
                fmt=fmt or "json",
                message=str(exc),
                errors={"io": str(exc)},
            )
        return ExportResult(
            True,
            str(target),
            fmt=chosen,
            mode=f"{kind}:{overlay.name}",
            bytes_written=written,
            message=f"Exported {kind} {overlay.name!r} to {target}",
        )

    def import_overlay_file(
        self,
        path: "str | os.PathLike[str]",
        kind: str,
        *,
        replace: bool = False,
    ) -> ImportResult:
        file_path = Path(path).expanduser()
        try:
            text = file_path.read_text(encoding="utf-8")
        except OSError as exc:
            return ImportResult(
                False,
                errors={"io": str(exc)},
                message=f"Could not read {file_path}: {exc}",
                source=str(file_path),
            )
        try:
            doc = loads_document(text, infer_format(file_path))
        except SettingsFileError as exc:
            return ImportResult(
                False, errors={"parse": str(exc)}, message=str(exc), source=str(file_path)
            )
        wrapper_key = "profiles" if kind == "profile" else "presets"
        body = doc.get(wrapper_key) if isinstance(doc.get(wrapper_key), Mapping) else doc
        if not isinstance(body, Mapping):
            return ImportResult(
                False,
                errors={"payload": "expected an overlay object"},
                message="Invalid overlay document",
                source=str(file_path),
            )
        # Accept a single overlay file with name/description/extends/values.
        if "values" in body and isinstance(body.get("values"), Mapping):
            name = str(body.get("name") or file_path.stem)
            body = {name: body}
        saved: list[str] = []
        errors: dict[str, str] = {}
        for name, raw in body.items():
            if not isinstance(raw, Mapping):
                continue
            try:
                normalized = self.validate_overlay_name(str(name))
            except SettingsError as exc:
                errors[str(name)] = str(exc)
                continue
            values = raw.get("values") if isinstance(raw.get("values"), Mapping) else {}
            extends_raw = raw.get("extends")
            if isinstance(extends_raw, str):
                extends = (extends_raw,)
            elif isinstance(extends_raw, (list, tuple)):
                extends = tuple(str(item) for item in extends_raw)
            else:
                extends = ()
            overlay = Overlay(
                name=normalized,
                kind=kind,
                description=str(raw.get("description") or ""),
                extends=extends,
                values={str(k): v for k, v in values.items()},
                builtin=False,
            )
            try:
                if kind == "profile":
                    self.save_profile(overlay)
                else:
                    self.save_preset(overlay)
            except SettingsError as exc:
                errors[normalized] = str(exc)
                continue
            saved.append(normalized)
        if errors:
            return ImportResult(
                False,
                applied=tuple(saved),
                errors=errors,
                message=f"Imported {len(saved)} {kind}(s) with {len(errors)} error(s)",
                source=str(file_path),
            )
        return ImportResult(
            True,
            applied=tuple(saved),
            message=f"Imported {len(saved)} {kind}(s)",
            source=str(file_path),
        )

    def describe(self) -> dict[str, Any]:
        return {
            "profiles": [self.profiles[name].as_dict() for name in self.profile_names()],
            "presets": [self.presets[name].as_dict() for name in self.preset_names()],
            "load_errors": dict(self.load_errors),
        }


# ---------------------------------------------------------------------------
# Settings store
# ---------------------------------------------------------------------------
class SettingsStore:
    """Layered knob values with pending edits, validation and live events."""

    def __init__(
        self,
        schema: Optional[KnobSchema] = None,
        paths: Optional[SettingsPaths] = None,
        *,
        env: Optional[Mapping[str, str]] = None,
        cli_overrides: Optional[Mapping[str, Any]] = None,
        target_scope: str = "user",
        workspace: Optional["str | os.PathLike[str]"] = None,
        active_profile: Optional[str] = None,
        active_preset: Optional[str] = None,
        use_default_profile: bool = True,
        schema_path: Optional["str | os.PathLike[str]"] = None,
    ) -> None:
        self.schema = schema or load_knob_schema(schema_path)
        self._env = os.environ if env is None else env
        self.paths = paths or SettingsPaths.discover(workspace=workspace, env=self._env)
        if target_scope not in WRITE_SCOPES:
            raise SettingsError(
                f"unknown write scope {target_scope!r}; use one of {', '.join(WRITE_SCOPES)}"
            )
        self.target_scope = target_scope
        self.overlays = OverlayStore(self.schema, self.paths, env=self._env)
        self.layer_docs: dict[str, dict[str, Any]] = {layer: {} for layer in FILE_LAYERS}
        self.layer_flat: dict[str, dict[str, Any]] = {layer: {} for layer in FILE_LAYERS}
        self.layer_errors: dict[str, str] = {}
        self.cli_values: dict[str, Any] = {}
        self.cli_invalid: dict[str, tuple[Any, str]] = {}
        self.cli_warnings: list[str] = []
        self.env_values: dict[str, Any] = {}
        self.env_invalid: dict[str, tuple[str, str]] = {}
        self.overlay_errors: list[str] = []
        self._pending: dict[str, Any] = {}
        self._invalid: dict[str, tuple[Any, str]] = {}
        self._reset_keys: set[str] = set()
        self._subscribers: list[Callable[[ChangeEvent], None]] = []
        self._live_callback: Optional[Callable[[str, Any, Knob], None]] = None
        self.last_saved_path: Optional[str] = None
        self.last_save_keys: tuple[str, ...] = ()
        self.save_error: Optional[str] = None
        self._active_profile_values: dict[str, Any] = {}
        self._active_preset_values: dict[str, Any] = {}
        self.active_profile: Optional[str] = None
        self.active_preset: Optional[str] = None

        self._load_layers()
        self._load_env()
        self._load_cli(cli_overrides or {})
        resolved_profile = active_profile
        if resolved_profile is None and use_default_profile:
            env_profile = _env(self._env, "QWAN_PROFILE")
            if env_profile:
                resolved_profile = env_profile
            else:
                default_name = self._default_profile_from_layers()
                if default_name and default_name in self.overlays.profiles:
                    resolved_profile = default_name
        if resolved_profile is not None:
            self._validate_profile_exists(resolved_profile)
        if active_preset is not None:
            self._validate_preset_exists(active_preset)
        self.active_profile = resolved_profile
        self.active_preset = active_preset
        self._refresh_overlay_cache()
        self._initialise_pending()

    # -- loading ---------------------------------------------------------
    def _load_layers(self) -> None:
        self.layer_errors = {}
        for layer in FILE_LAYERS:
            path = self.paths.path_for(layer)
            if path is None:
                continue
            doc, error = read_document(path)
            if error:
                self.layer_errors[layer] = error
            self.layer_docs[layer] = doc
            self.layer_flat[layer] = flatten_document(doc)

    def _load_env(self) -> None:
        self.env_values = {}
        self.env_invalid = {}
        for knob in self.schema.knobs:
            for env_name in env_names_for(knob.key):
                if env_name not in self._env:
                    continue
                raw = self._env.get(env_name)
                if raw is None:
                    continue
                text = raw.strip() if isinstance(raw, str) else raw
                if text == "":
                    continue
                try:
                    self.env_values[knob.key] = knob.coerce(text)
                except KnobValidationError as exc:
                    self.env_invalid[knob.key] = (env_name, exc.message)
                break

    def _load_cli(self, overrides: Mapping[str, Any]) -> None:
        self.cli_values = {}
        self.cli_invalid = {}
        self.cli_warnings = []
        flat: dict[str, Any] = {}
        for key, value in overrides.items():
            if isinstance(value, Mapping):
                flat.update(flatten_document({str(key): value}))
            else:
                flat[str(key)] = value
        for raw_key, raw_value in flat.items():
            key = str(raw_key)
            knob = self.schema.find(key)
            if knob is None:
                self.cli_warnings.append(f"unknown knob {key!r} ignored")
                continue
            try:
                self.cli_values[key] = knob.coerce(raw_value)
            except KnobValidationError as exc:
                self.cli_invalid[key] = (raw_value, exc.message)

    def _default_profile_from_layers(self) -> Optional[str]:
        key = "project.behavior.default_profile"
        if self.schema.find(key) is None:
            return None
        for layer in ("project", "user", "system"):
            value, exists = get_document_key(self.layer_docs.get(layer, {}), key)
            if exists and isinstance(value, str) and value:
                return value
        return None

    def _validate_profile_exists(self, name: str) -> None:
        if name not in self.overlays.profiles:
            raise SettingsError(f"unknown profile {name!r}")

    def _validate_preset_exists(self, name: str) -> None:
        if name not in self.overlays.presets:
            raise SettingsError(f"unknown preset {name!r}")

    def _refresh_overlay_cache(self) -> None:
        self.overlay_errors = []
        self._active_profile_values = {}
        self._active_preset_values = {}
        if self.active_profile:
            try:
                self._active_profile_values = self.overlays.resolve_values(
                    self.active_profile, "profile"
                )
            except SettingsError as exc:
                self.overlay_errors.append(str(exc))
        if self.active_preset:
            try:
                self._active_preset_values = self.overlays.resolve_values(
                    self.active_preset, "preset"
                )
            except SettingsError as exc:
                self.overlay_errors.append(str(exc))

    def _initialise_pending(self) -> None:
        self._pending = {}
        self._invalid = {}
        self._reset_keys = set()
        for knob in self.schema.knobs:
            self._pending[knob.key] = self._resolve_field(knob).value

    # -- resolution ------------------------------------------------------
    def _resolve_field(self, knob: Knob) -> ValueResolution:
        layers: list[LayerValue] = []
        errors: list[str] = []

        def add(
            layer: str,
            value: Any,
            origin: str,
            *,
            raw: Any = None,
            valid: bool = True,
            error: str = "",
        ) -> None:
            layers.append(
                LayerValue(
                    layer=layer,
                    value=value,
                    origin=origin,
                    raw=raw,
                    valid=valid,
                    error=error,
                )
            )
            if error:
                errors.append(f"{layer}: {error}")

        key = knob.key
        if key in self.cli_values:
            add("cli", self.cli_values[key], self.paths.origin_for("cli"))
        elif key in self.cli_invalid:
            raw, message = self.cli_invalid[key]
            add(
                "cli",
                None,
                self.paths.origin_for("cli"),
                raw=raw,
                valid=False,
                error=message,
            )
        if key in self.env_values:
            add("env", self.env_values[key], self.paths.origin_for("env"))
        elif key in self.env_invalid:
            env_name, message = self.env_invalid[key]
            add(
                "env",
                None,
                self.paths.origin_for("env"),
                raw=env_name,
                valid=False,
                error=f"{env_name}: {message}",
            )
        for layer in ("project", "user", "system"):
            flat = self.layer_flat.get(layer, {})
            if key not in flat:
                continue
            raw = flat[key]
            try:
                coerced = knob.coerce(raw)
            except KnobValidationError as exc:
                add(
                    layer,
                    None,
                    self.paths.origin_for(layer),
                    raw=raw,
                    valid=False,
                    error=exc.message,
                )
                continue
            add(layer, coerced, self.paths.origin_for(layer), raw=raw)
        for layer, values, path in (
            ("profile", self._active_profile_values, self.paths.profiles_path),
            ("preset", self._active_preset_values, self.paths.presets_path),
        ):
            if key not in values:
                continue
            raw = values[key]
            try:
                coerced = knob.coerce(raw)
            except KnobValidationError as exc:
                origin = (
                    f"{path} ({self.active_profile})"
                    if layer == "profile"
                    else f"{path} ({self.active_preset})"
                )
                add(
                    layer,
                    None,
                    origin,
                    raw=raw,
                    valid=False,
                    error=exc.message,
                )
                continue
            origin = (
                f"{path} ({self.active_profile})"
                if layer == "profile"
                else f"{path} ({self.active_preset})"
            )
            add(layer, coerced, origin, raw=raw)
        chosen: Optional[LayerValue] = None
        for entry in layers:
            if entry.valid:
                chosen = entry
                break
        if chosen is None:
            chosen = LayerValue(
                layer="default",
                value=knob.default,
                origin=self.paths.origin_for("default"),
                raw=knob.default,
            )
            layers.append(chosen)
        else:
            layers.append(
                LayerValue(
                    layer="default",
                    value=knob.default,
                    origin=self.paths.origin_for("default"),
                    raw=knob.default,
                )
            )
        return ValueResolution(
            key=key,
            value=chosen.value,
            source=chosen.layer,
            locked=chosen.layer in ("cli", "env"),
            layers=tuple(layers),
            errors=tuple(errors),
            env_names=env_names_for(key),
        )

    def resolution(self, key: str) -> ValueResolution:
        return self._resolve_field(self.schema.knob(key))

    def effective_value(self, key: str) -> Any:
        return self.resolution(key).value

    def effective_values(self) -> dict[str, Any]:
        return {knob.key: self._resolve_field(knob).value for knob in self.schema.knobs}

    def layer_summary(self, key: str) -> list[tuple[str, str, str]]:
        knob = self.schema.knob(key)
        res = self._resolve_field(knob)
        return [
            (
                entry.layer,
                knob.format_value(entry.value)
                if entry.valid
                else f"invalid: {entry.error}",
                entry.origin,
            )
            for entry in res.layers
        ]

    # -- pending state ---------------------------------------------------
    def pending_value(self, key: str) -> Any:
        self.schema.knob(key)
        if key in self._pending:
            return self._pending[key]
        return self.effective_value(key)

    def pending_text(self, key: str) -> str:
        knob = self.schema.knob(key)
        if key in self._invalid:
            return str(self._invalid[key][0])
        return knob.format_value(self.pending_value(key))

    def is_invalid(self, key: str) -> bool:
        return key in self._invalid

    def field_error(self, key: str) -> str:
        if key in self._invalid:
            return self._invalid[key][1]
        return ""

    def set_pending(self, key: str, raw: Any) -> tuple[bool, Any, str]:
        knob = self.schema.knob(key)
        res = self._resolve_field(knob)
        if res.locked:
            message = f"managed by {res.source_label.lower()} ({res.source})"
            return False, self._pending.get(key), message
        try:
            value = knob.coerce(raw)
        except KnobValidationError as exc:
            self._invalid[key] = (raw, exc.message)
            self._emit(ChangeEvent("pending", key=key, value=raw, message=exc.message))
            return False, self._pending.get(key), exc.message
        self._invalid.pop(key, None)
        self._pending[key] = value
        if key in self._reset_keys and value != knob.default:
            self._reset_keys.discard(key)
        self._emit(ChangeEvent("pending", key=key, value=value))
        self._call_live(key, value, knob)
        return True, value, ""

    def set_value(self, key: str, raw: Any) -> Any:
        ok, value, error = self.set_pending(key, raw)
        if not ok:
            raise KnobValidationError(key, error)
        return value

    def _target_stores_key(self, flat_key: str) -> bool:
        doc = self.layer_docs.get(self.target_scope, {})
        _value, exists = get_document_key(doc, flat_key)
        return exists

    def is_dirty(self, key: str) -> bool:
        knob = self.schema.knob(key)
        if key in self._invalid:
            return True
        res = self._resolve_field(knob)
        if res.locked:
            return False
        pending = self._pending.get(key, res.value)
        if pending != res.value:
            return True
        if key in self._reset_keys and self._target_stores_key(key):
            return True
        return False

    def dirty_field_keys(self) -> list[str]:
        return [knob.key for knob in self.schema.knobs if self.is_dirty(knob.key)]

    def dirty_keys(self) -> list[str]:
        return self.dirty_field_keys()

    @property
    def has_dirty(self) -> bool:
        return bool(self.dirty_field_keys())

    @property
    def dirty_count(self) -> int:
        return len(self.dirty_field_keys())

    def dirty_sections(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for key in self.dirty_field_keys():
            section = self.schema.knob(key).section
            counts[section] = counts.get(section, 0) + 1
        return counts

    def revert_knob(self, key: str) -> tuple[bool, str]:
        knob = self.schema.knob(key)
        res = self._resolve_field(knob)
        if res.locked:
            return False, f"managed by {res.source_label.lower()}"
        self._invalid.pop(key, None)
        self._pending[key] = res.value
        if res.value == knob.default:
            if self._target_stores_key(key):
                self._reset_keys.add(key)
            else:
                self._reset_keys.discard(key)
        else:
            self._reset_keys.discard(key)
        self._emit(ChangeEvent("revert", key=key, value=res.value))
        self._call_live(key, res.value, knob)
        return True, ""

    def revert_section(self, section: str) -> int:
        self.schema.section(section)
        count = 0
        for knob in self.schema.knobs_for(section):
            ok, _message = self.revert_knob(knob.key)
            if ok:
                count += 1
        return count

    def revert_all(self) -> int:
        count = 0
        for knob in self.schema.knobs:
            ok, _message = self.revert_knob(knob.key)
            if ok:
                count += 1
        return count

    def reset_knob(self, key: str) -> tuple[bool, str]:
        knob = self.schema.knob(key)
        res = self._resolve_field(knob)
        if res.locked:
            return False, f"managed by {res.source_label.lower()}"
        self._invalid.pop(key, None)
        self._pending[key] = knob.default
        if knob.default != res.value or self._target_stores_key(key):
            self._reset_keys.add(key)
        else:
            self._reset_keys.discard(key)
        self._emit(ChangeEvent("reset", key=key, value=knob.default))
        self._call_live(key, knob.default, knob)
        return True, ""

    def reset_section(self, section: str) -> int:
        self.schema.section(section)
        count = 0
        for knob in self.schema.knobs_for(section):
            ok, _message = self.reset_knob(knob.key)
            if ok:
                count += 1
        return count

    def reset_all(self) -> int:
        count = 0
        for knob in self.schema.knobs:
            ok, _message = self.reset_knob(knob.key)
            if ok:
                count += 1
        return count

    def discard_changes(self) -> None:
        self._initialise_pending()
        self._emit(ChangeEvent("discard", message="Discarded pending changes"))

    # -- validation ------------------------------------------------------
    def validation_errors(self) -> dict[str, str]:
        return {key: message for key, (_raw, message) in self._invalid.items()}

    def validation_error_count(self) -> int:
        return len(self._invalid)

    def validate_all(self) -> bool:
        for knob in self.schema.knobs:
            if knob.key in self._invalid:
                continue
            try:
                knob.coerce(self._pending.get(knob.key, knob.default))
            except KnobValidationError as exc:
                self._invalid[knob.key] = (self._pending.get(knob.key), exc.message)
        return not self._invalid

    def layer_warnings(self) -> dict[str, str]:
        result: dict[str, str] = {}
        for knob in self.schema.knobs:
            res = self._resolve_field(knob)
            if res.errors:
                result[knob.key] = "; ".join(res.errors)
        for layer, error in self.layer_errors.items():
            result[f"file:{layer}"] = error
        if self.overlay_errors:
            result["overlays"] = "; ".join(self.overlay_errors)
        return result

    # -- live apply / events --------------------------------------------
    def subscribe(self, callback: Callable[[ChangeEvent], None]) -> Callable[[], None]:
        self._subscribers.append(callback)

        def unsubscribe() -> None:
            try:
                self._subscribers.remove(callback)
            except ValueError:
                pass

        return unsubscribe

    def set_live_apply(self, callback: Optional[Callable[[str, Any, Knob], None]]) -> None:
        self._live_callback = callback

    def _emit(self, event: ChangeEvent) -> None:
        for callback in list(self._subscribers):
            try:
                callback(event)
            except Exception:
                continue

    def _call_live(self, key: str, value: Any, knob: Knob) -> None:
        if self._live_callback is None:
            return
        try:
            self._live_callback(key, value, knob)
        except Exception:
            pass

    def apply_pending_live(self, keys: Optional[Iterable[str]] = None) -> dict[str, Any]:
        chosen = list(keys) if keys is not None else self.dirty_field_keys()
        snapshot: dict[str, Any] = {}
        for key in chosen:
            knob = self.schema.find(key)
            if knob is None:
                continue
            value = self.pending_value(key)
            snapshot[key] = value
            self._call_live(key, value, knob)
        self._emit(ChangeEvent("live", keys=tuple(chosen), message="Applied pending values live"))
        return snapshot

    # -- profile / preset switching -------------------------------------
    def profile_names(self) -> list[str]:
        return self.overlays.profile_names()

    def preset_names(self) -> list[str]:
        return self.overlays.preset_names()

    def profile_overlay(self, name: str) -> Overlay:
        return self.overlays.get_profile(name)

    def preset_overlay(self, name: str) -> Overlay:
        return self.overlays.get_preset(name)

    def resolve_profile_values(self, name: str) -> dict[str, Any]:
        return self.overlays.resolve_values(name, "profile")

    def resolve_preset_values(self, name: str) -> dict[str, Any]:
        return self.overlays.resolve_values(name, "preset")

    def set_active_profile(self, name: Optional[str]) -> None:
        if name is not None:
            self._validate_profile_exists(name)
        self.active_profile = name
        self._refresh_overlay_cache()
        self._initialise_pending()
        self._emit(ChangeEvent("profile", value=name, message=f"Active profile: {name or 'none'}"))

    def set_active_preset(self, name: Optional[str]) -> None:
        if name is not None:
            self._validate_preset_exists(name)
        self.active_preset = name
        self._refresh_overlay_cache()
        self._initialise_pending()
        self._emit(ChangeEvent("preset", value=name, message=f"Active preset: {name or 'none'}"))

    def _stage_overlay_values(
        self,
        name: str,
        kind: str,
        *,
        replace: bool = False,
    ) -> OverlayApplyResult:
        try:
            if kind == "profile":
                raw_values = self.resolve_profile_values(name)
            else:
                raw_values = self.resolve_preset_values(name)
        except SettingsError as exc:
            return OverlayApplyResult(
                False, name, kind, errors={"overlay": str(exc)}, message=str(exc)
            )
        warnings: list[str] = []
        errors: dict[str, str] = {}
        updates: dict[str, Any] = {}
        skipped: list[str] = []
        for key, raw in raw_values.items():
            knob = self.schema.find(key)
            if knob is None:
                warnings.append(f"unknown knob {key!r} skipped")
                skipped.append(key)
                continue
            res = self._resolve_field(knob)
            if res.locked:
                warnings.append(f"{key} skipped: managed by {res.source_label.lower()}")
                skipped.append(key)
                continue
            try:
                updates[key] = knob.coerce(raw)
            except KnobValidationError as exc:
                errors[key] = exc.message
                skipped.append(key)
        if errors:
            return OverlayApplyResult(
                False,
                name,
                kind,
                applied=(),
                skipped=tuple(skipped),
                warnings=tuple(warnings),
                errors=errors,
                message=(
                    f"Cannot apply {kind} {name!r}: {len(errors)} value(s) failed validation"
                ),
            )
        if replace:
            self._initialise_pending()
        for key, value in updates.items():
            knob = self.schema.knob(key)
            self._pending[key] = value
            self._invalid.pop(key, None)
            if key in self._reset_keys and value != knob.default:
                self._reset_keys.discard(key)
        applied = tuple(updates.keys())
        self._emit(
            ChangeEvent(
                kind if kind == "profile" else "preset",
                keys=applied,
                value=name,
                message=f"Applied {kind} {name!r} to pending values",
            )
        )
        for key, value in updates.items():
            knob = self.schema.knob(key)
            self._call_live(key, value, knob)
        return OverlayApplyResult(
            True,
            name,
            kind,
            applied=applied,
            skipped=tuple(skipped),
            warnings=tuple(warnings),
            message=f"Applied {len(applied)} value(s) from {kind} {name!r}",
        )

    def apply_preset(self, name: str, *, replace: bool = False) -> OverlayApplyResult:
        return self._stage_overlay_values(name, "preset", replace=replace)

    def apply_profile_to_pending(
        self, name: str, *, replace: bool = False
    ) -> OverlayApplyResult:
        return self._stage_overlay_values(name, "profile", replace=replace)

    def create_profile_from_pending(
        self,
        name: str,
        *,
        description: str = "",
        extends: Sequence[str] = (),
        only_dirty: bool = False,
    ) -> Overlay:
        values: dict[str, Any] = {}
        for knob in self.schema.knobs:
            if only_dirty and not self.is_dirty(knob.key):
                continue
            value = self.pending_value(knob.key)
            if only_dirty or value != knob.default:
                values[knob.key] = copy.deepcopy(value)
        return Overlay(
            name=str(name).strip().lower(),
            kind="profile",
            description=description,
            extends=tuple(extends),
            values=values,
            builtin=False,
        )

    def create_preset_from_pending(
        self,
        name: str,
        *,
        description: str = "",
        only_dirty: bool = False,
    ) -> Overlay:
        values: dict[str, Any] = {}
        for knob in self.schema.knobs:
            if only_dirty and not self.is_dirty(knob.key):
                continue
            value = self.pending_value(knob.key)
            if only_dirty or value != knob.default:
                values[knob.key] = copy.deepcopy(value)
        return Overlay(
            name=str(name).strip().lower(),
            kind="preset",
            description=description,
            values=values,
            builtin=False,
        )

    # -- save ------------------------------------------------------------
    def target_path(self, scope: Optional[str] = None) -> Path:
        chosen = scope or self.target_scope
        if chosen not in WRITE_SCOPES:
            raise SettingsError(f"unknown write scope {chosen!r}")
        path = self.paths.path_for(chosen)
        if path is None:  # pragma: no cover - defensive
            raise SettingsError(f"no path for scope {chosen!r}")
        return path

    def set_target_scope(self, scope: str) -> None:
        if scope not in WRITE_SCOPES:
            raise SettingsError(f"unknown write scope {scope!r}")
        self.target_scope = scope

    def save(self, scope: Optional[str] = None) -> SaveResult:
        chosen = scope or self.target_scope
        if chosen not in WRITE_SCOPES:
            return SaveResult(
                False,
                None,
                (),
                {"scope": f"unknown scope {chosen!r}"},
                "Invalid save scope",
                chosen,
            )
        try:
            target = self.target_path(chosen)
        except SettingsError as exc:
            return SaveResult(False, None, (), {"scope": str(exc)}, str(exc), chosen)
        errors = self.validation_errors()
        if errors:
            message = f"Validation failed: {len(errors)} knob(s) need attention"
            self.save_error = message
            return SaveResult(False, str(target), (), errors, message, chosen)
        if not self.has_dirty:
            return SaveResult(True, str(target), (), {}, "No changes to save", chosen)
        doc = copy.deepcopy(self.layer_docs.get(chosen, {}))
        saved: list[str] = []
        for knob in self.schema.knobs:
            key = knob.key
            if not self.is_dirty(key):
                continue
            res = self._resolve_field(knob)
            if res.locked:
                continue
            value = self._pending.get(key, knob.default)
            if value == knob.default or key in self._reset_keys:
                remove_document_key(doc, key)
            else:
                set_document_key(doc, key, copy.deepcopy(value))
            saved.append(key)
        if not saved:
            return SaveResult(True, str(target), (), {}, "No changes to save", chosen)
        try:
            write_document(target, doc, infer_format(target))
        except SettingsFileError as exc:
            self.save_error = str(exc)
            return SaveResult(False, str(target), (), {"io": str(exc)}, str(exc), chosen)
        self.layer_docs[chosen] = doc
        self.layer_flat[chosen] = flatten_document(doc)
        self.save_error = None
        self.last_saved_path = str(target)
        self.last_save_keys = tuple(saved)
        self._initialise_pending()
        message = f"Saved {len(saved)} knob(s) to {chosen} config"
        self._emit(ChangeEvent("save", keys=tuple(saved), message=message))
        return SaveResult(True, str(target), tuple(saved), {}, message, chosen)

    def reload(self) -> None:
        self._load_layers()
        self.overlays._load()
        self._refresh_overlay_cache()
        self._initialise_pending()
        self._emit(ChangeEvent("reload", message="Reloaded settings from disk"))

    # -- import / export -------------------------------------------------
    def _document_for(
        self,
        mode: str,
        *,
        section: Optional[str] = None,
        pending: bool = True,
    ) -> dict[str, Any]:
        if mode not in ("effective", "pending", "overrides"):
            raise SettingsError(f"unknown export mode {mode!r}")
        doc: dict[str, Any] = {}
        knobs = self.schema.knobs_for(section) if section else self.schema.knobs
        for knob in knobs:
            value = (
                self.pending_value(knob.key)
                if pending
                else self.effective_value(knob.key)
            )
            if mode == "overrides" and value == knob.default:
                continue
            set_document_key(doc, knob.key, copy.deepcopy(value))
        return doc

    def export_document(
        self, mode: str = "pending", *, section: Optional[str] = None
    ) -> dict[str, Any]:
        if section is not None:
            self.schema.section(section)
        if mode in ("pending", "overrides") and self.validation_errors():
            raise SettingsError(
                "cannot export pending/overrides settings while validation errors exist"
            )
        return self._document_for(mode, section=section, pending=mode != "effective")

    def export_text(
        self,
        fmt: str = "json",
        mode: str = "pending",
        *,
        section: Optional[str] = None,
    ) -> str:
        return dumps_document(
            self.export_document(mode, section=section), infer_format(f"settings.{fmt}", fmt)
        )

    def default_export_path(self, fmt: str = "json") -> Path:
        suffix = "json" if fmt == "json" else "toml"
        return self.paths.workspace / f"qwan-settings-export.{suffix}"

    def export_to_file(
        self,
        path: Optional["str | os.PathLike[str]"] = None,
        fmt: Optional[str] = None,
        mode: str = "pending",
        *,
        section: Optional[str] = None,
    ) -> ExportResult:
        errors = self.validation_errors()
        if mode in ("pending", "overrides") and errors:
            return ExportResult(
                False,
                fmt=fmt or "json",
                mode=mode,
                message="Fix validation errors before exporting",
                errors=errors,
            )
        target = Path(path).expanduser() if path else self.default_export_path(fmt or "json")
        try:
            chosen_fmt = infer_format(target, fmt)
            text = self.export_text(chosen_fmt, mode, section=section)
            written = write_document(target, self.export_document(mode, section=section), chosen_fmt)
        except (SettingsError, SettingsFileError) as exc:
            return ExportResult(
                False,
                str(target),
                fmt=fmt or "json",
                mode=mode,
                message=str(exc),
                errors={"io": str(exc)},
            )
        return ExportResult(
            True,
            str(target),
            fmt=chosen_fmt,
            mode=mode,
            bytes_written=written,
            message=f"Exported {mode} settings to {target}",
        )

    def import_file(
        self,
        path: "str | os.PathLike[str]",
        *,
        replace: bool = False,
        fmt: Optional[str] = None,
    ) -> ImportResult:
        file_path = Path(path).expanduser()
        try:
            text = file_path.read_text(encoding="utf-8")
        except OSError as exc:
            return ImportResult(
                False,
                errors={"io": str(exc)},
                message=f"Could not read {file_path}: {exc}",
                source=str(file_path),
            )
        try:
            chosen_fmt = infer_format(file_path, fmt)
        except SettingsFileError as exc:
            return ImportResult(
                False, errors={"format": str(exc)}, message=str(exc), source=str(file_path)
            )
        return self.import_text(
            text, fmt=chosen_fmt, replace=replace, source=str(file_path)
        )

    def import_text(
        self,
        text: str,
        *,
        fmt: str = "json",
        replace: bool = False,
        source: str = "<text>",
    ) -> ImportResult:
        try:
            data = loads_document(text, fmt)
        except SettingsFileError as exc:
            return ImportResult(
                False, errors={"parse": str(exc)}, message=str(exc), source=source
            )
        return self.import_payload(data, replace=replace, source=source)

    def import_payload(
        self,
        payload: Mapping[str, Any],
        *,
        replace: bool = False,
        source: str = "<payload>",
    ) -> ImportResult:
        if not isinstance(payload, Mapping):
            return ImportResult(
                False,
                errors={"payload": "settings payload must be an object/table"},
                message="Import payload must be an object",
                source=source,
            )
        flat = flatten_document(payload)
        errors: dict[str, str] = {}
        warnings: list[str] = []
        updates: dict[str, Any] = {}
        for raw_key, raw_value in flat.items():
            key = str(raw_key)
            knob = self.schema.find(key)
            if knob is None:
                warnings.append(f"unknown knob {key!r} ignored")
                continue
            res = self._resolve_field(knob)
            if res.locked:
                warnings.append(f"{key} ignored: managed by {res.source_label.lower()}")
                continue
            try:
                updates[key] = knob.coerce(raw_value)
            except KnobValidationError as exc:
                errors[key] = exc.message
        if errors:
            return ImportResult(
                False,
                errors=errors,
                warnings=tuple(warnings),
                message=(
                    f"Import validation failed: {len(errors)} error(s); no changes applied"
                ),
                source=source,
            )
        applied: list[str] = []
        if replace:
            for knob in self.schema.knobs:
                res = self._resolve_field(knob)
                if res.locked:
                    continue
                self._pending[knob.key] = knob.default
                self._invalid.pop(knob.key, None)
                if self._target_stores_key(knob.key):
                    self._reset_keys.add(knob.key)
                else:
                    self._reset_keys.discard(knob.key)
                applied.append(knob.key)
            self._invalid.clear()
        for key, value in updates.items():
            knob = self.schema.knob(key)
            self._pending[key] = value
            self._invalid.pop(key, None)
            if key in self._reset_keys and value != knob.default:
                self._reset_keys.discard(key)
            if not replace:
                applied.append(key)
        message = (
            f"Imported {len(updates)} knob(s)"
            + (" (replace mode)" if replace else " (merged)")
        )
        self._emit(
            ChangeEvent(
                "import",
                keys=tuple(applied),
                message=message,
            )
        )
        for key, value in updates.items():
            knob = self.schema.knob(key)
            self._call_live(key, value, knob)
        return ImportResult(
            True,
            applied=tuple(dict.fromkeys(applied)),
            errors={},
            warnings=tuple(warnings),
            message=message,
            source=source,
        )

    # -- diagnostics -----------------------------------------------------
    def describe(self) -> dict[str, Any]:
        return {
            "schema": {
                "name": self.schema.name,
                "version": self.schema.version,
                "path": str(self.schema.path) if self.schema.path else "",
                "knob_count": self.schema.knob_count,
                "section_count": len(self.schema.sections),
                "declared_knob_count": self.schema.declared_knob_count,
                "declared_section_count": self.schema.declared_section_count,
                "warnings": list(self.schema.warnings),
            },
            "paths": self.paths.describe(),
            "target_scope": self.target_scope,
            "active_profile": self.active_profile,
            "active_preset": self.active_preset,
            "dirty": self.dirty_field_keys(),
            "errors": self.validation_errors(),
            "layer_errors": dict(self.layer_errors),
            "overlay_errors": list(self.overlay_errors),
            "cli_warnings": list(self.cli_warnings),
        }


__all__ = [
    "ChangeEvent",
    "ExportResult",
    "FILE_LAYERS",
    "ImportResult",
    "LAYERS",
    "LayerValue",
    "OVERLAY_NAME_RE",
    "OverlayApplyResult",
    "OverlayStore",
    "SOURCE_LABELS",
    "SaveResult",
    "SettingsError",
    "SettingsIOError",
    "SettingsPaths",
    "SettingsStore",
    "ValueResolution",
    "WRITE_SCOPES",
    "env_names_for",
]
