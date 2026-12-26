"""Layered config resolution and precedence tracking.

Resolution order (highest precedence first): ``env`` → ``project`` → ``user``
→ ``system`` → ``default``.  Within a file layer, overrides from the active
profile table take precedence over that layer's base values.  Every effective
value carries its originating layer, origin path/env variable, and a full
precedence trace so ``config list --source`` and ``config sources`` can show
exactly why a value is in effect.
"""

from __future__ import annotations

import copy
import os
import re
from dataclasses import dataclass, field
from typing import Any, Mapping, Optional

from .errors import (
    ConfigKeyError,
    ConfigValidationError,
    Diagnostic,
    PROFILE_ERROR,
    UNKNOWN_KEY,
    diag,
)
from .io import ConfigDocument, read_config_document
from .paths import FILE_LAYERS, LAYERS, ConfigPaths, discover_paths
from .schema import ConfigSchema, DEFAULT_SCHEMA, FieldSpec

_PROFILE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_UNSET = object()


@dataclass
class Contribution:
    """One layer's contribution to a resolved key."""

    layer: str
    origin: str
    value: Any = None
    raw: Any = None
    valid: bool = True
    profile_override: bool = False
    profile: Optional[str] = None
    is_default: bool = False
    error: Optional[str] = None
    path: Optional[str] = None
    env_var: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "layer": self.layer,
            "origin": self.origin,
            "valid": self.valid,
            "profile_override": self.profile_override,
            "is_default": self.is_default,
        }
        if self.value is not None or self.is_default:
            out["value"] = copy.deepcopy(self.value)
        if self.raw is not None:
            out["raw"] = self.raw
        if self.profile is not None:
            out["profile"] = self.profile
        if self.path is not None:
            out["path"] = self.path
        if self.env_var is not None:
            out["env_var"] = self.env_var
        if self.error is not None:
            out["error"] = self.error
        return out


@dataclass
class ResolvedValue:
    """Effective value for one key and the full precedence trace."""

    key: str
    value: Any
    layer: str
    origin: str
    raw: Any = None
    is_default: bool = False
    profile_override: bool = False
    active_profile: Optional[str] = None
    path: Optional[str] = None
    env_var: Optional[str] = None
    contributions: list[Contribution] = field(default_factory=list)

    @property
    def modified(self) -> bool:
        """True when the effective value does not come from defaults."""

        return not self.is_default

    def to_dict(self, *, include_trace: bool = False, include_schema: bool = False) -> dict[str, Any]:
        out: dict[str, Any] = {
            "key": self.key,
            "value": copy.deepcopy(self.value),
            "source": self.layer,
            "origin": self.origin,
            "modified": self.modified,
            "is_default": self.is_default,
        }
        if self.profile_override:
            out["profile_override"] = True
        if self.active_profile:
            out["active_profile"] = self.active_profile
        if self.path is not None:
            out["path"] = self.path
        if self.env_var is not None:
            out["env_var"] = self.env_var
        if include_trace:
            out["trace"] = [c.to_dict() for c in self.contributions]
        return out


@dataclass
class Resolution:
    """Effective config for one active profile."""

    active_profile: Optional[str]
    entries: dict[str, ResolvedValue]
    diagnostics: list[Diagnostic] = field(default_factory=list)

    @property
    def values(self) -> dict[str, Any]:
        return {key: entry.value for key, entry in self.entries.items()}

    def get(self, key: str) -> ResolvedValue:
        try:
            return self.entries[key]
        except KeyError:
            raise ConfigKeyError(
                f"unknown config key {key!r}",
                [diag(UNKNOWN_KEY, f"unknown config key {key!r}", key=key)],
            ) from None

    def to_dict(self, *, include_trace: bool = False) -> dict[str, Any]:
        return {
            "active_profile": self.active_profile,
            "values": {key: entry.to_dict(include_trace=include_trace) for key, entry in self.entries.items()},
        }


def _translate_diagnostics(
    items: list[Diagnostic],
    *,
    layer: str,
    origin: str,
    key: str,
    path: Optional[str] = None,
    env_var: Optional[str] = None,
    profile: Optional[str] = None,
    profile_override: bool = False,
    raw: Any = None,
) -> list[Diagnostic]:
    """Copy validation diagnostics with layer/origin/key context attached."""

    translated: list[Diagnostic] = []
    for item in items:
        adjusted = diag(
            item.code,
            item.message,
            key=item.key or key,
            layer=layer,
            origin=origin,
            value=raw if item.value is None else item.value,
            hint=item.hint,
            severity=item.severity,
        )
        if path is not None:
            adjusted.extra["path"] = path
        if env_var is not None:
            adjusted.extra["env_var"] = env_var
        if profile is not None:
            adjusted.extra["profile"] = profile
        if profile_override:
            adjusted.extra["profile_override"] = True
        translated.append(adjusted)
    return translated


class ConfigLoader:
    """Discover, parse, and resolve QWAN config layers for one invocation."""

    def __init__(
        self,
        schema: Optional[ConfigSchema] = None,
        *,
        cwd: Optional["str | os.PathLike[str]"] = None,
        env: Optional[Mapping[str, str]] = None,
        explicit_config: Optional["str | os.PathLike[str]"] = None,
        paths: Optional[ConfigPaths] = None,
        profile: Optional[str] = None,
    ) -> None:
        self.schema = schema or DEFAULT_SCHEMA
        self.env: dict[str, str] = dict(os.environ if env is None else env)
        self.paths: ConfigPaths = paths or discover_paths(
            cwd=cwd, env=self.env, explicit_config=explicit_config
        )
        self.documents: dict[str, ConfigDocument] = {}
        for layer in FILE_LAYERS:
            path = self.paths.path_for(layer)
            if path is None:
                continue
            self.documents[layer] = read_config_document(path, layer=layer, schema=self.schema)
        self.env_raw: dict[str, tuple[str, str]] = self._collect_env()
        self.explicit_profile = profile
        self.profile_origin: str = "default"
        self.profile_diagnostics: list[Diagnostic] = []
        self.active_profile: Optional[str] = self._determine_active_profile()
        self.resolution: Resolution = self._resolve(self.active_profile, self.profile_diagnostics)

    # -- discovery helpers ----------------------------------------------
    def _collect_env(self) -> dict[str, tuple[str, str]]:
        found: dict[str, tuple[str, str]] = {}
        for spec in self.schema.fields():
            for env_name in spec.env_names:
                if env_name in self.env:
                    found[spec.key] = (env_name, self.env[env_name])
                    break
        return found

    def _validate_profile_name(
        self,
        raw: Any,
        *,
        layer: str,
        origin: str,
        env_var: Optional[str] = None,
    ) -> Optional[str]:
        spec = self.schema.get(self.schema.profile_key)
        try:
            value = spec.coerce(raw)
        except ConfigValidationError as exc:
            self.profile_diagnostics.extend(
                _translate_diagnostics(
                    exc.diagnostics,
                    layer=layer,
                    origin=origin,
                    key=self.schema.profile_key,
                    env_var=env_var,
                    raw=raw,
                )
            )
            return None
        if value is None:
            return None
        if not _PROFILE_RE.match(value) or len(value) > 64:
            self.profile_diagnostics.append(
                diag(
                    PROFILE_ERROR,
                    f"invalid profile name {value!r}",
                    key=self.schema.profile_key,
                    layer=layer,
                    origin=origin,
                    value=raw,
                    hint="profile names use letters, digits, '.', '_' and '-'",
                )
            )
            return None
        return value

    def _determine_active_profile(self) -> Optional[str]:
        profile_key = self.schema.profile_key
        if self.explicit_profile is not None and str(self.explicit_profile).strip() != "":
            raw = str(self.explicit_profile).strip()
            self.profile_origin = "--profile"
            return self._validate_profile_name(raw, layer="env", origin="--profile")

        if profile_key in self.env_raw:
            env_var, raw = self.env_raw[profile_key]
            value = self._validate_profile_name(raw, layer="env", origin=env_var, env_var=env_var)
            self.profile_origin = env_var
            return value

        for layer in FILE_LAYERS:
            doc = self.documents.get(layer)
            if doc is None or not doc.exists or doc.has_errors:
                continue
            if profile_key in doc.values:
                raw = doc.values[profile_key]
                origin = str(doc.path)
                self.profile_origin = origin
                if raw is None:
                    return None
                return self._validate_profile_name(raw, layer=layer, origin=origin)

        spec = self.schema.get(profile_key)
        self.profile_origin = "schema default"
        return spec.default if isinstance(spec.default, str) else None

    # -- resolution ------------------------------------------------------
    def _resolve(
        self,
        active_profile: Optional[str],
        profile_diagnostics: Optional[list[Diagnostic]] = None,
    ) -> Resolution:
        diagnostics: list[Diagnostic] = list(profile_diagnostics or [])
        entries: dict[str, ResolvedValue] = {}

        for spec in self.schema.fields():
            key = spec.key
            contributions: list[Contribution] = []

            # 1. Environment
            if key in self.env_raw:
                env_var, raw = self.env_raw[key]
                try:
                    value = spec.coerce(raw)
                    contributions.append(
                        Contribution(
                            layer="env",
                            origin=env_var,
                            value=value,
                            raw=raw,
                            env_var=env_var,
                        )
                    )
                except ConfigValidationError as exc:
                    contributions.append(
                        Contribution(
                            layer="env",
                            origin=env_var,
                            raw=raw,
                            valid=False,
                            env_var=env_var,
                            error="; ".join(d.message for d in exc.diagnostics),
                        )
                    )
                    diagnostics.extend(
                        _translate_diagnostics(
                            exc.diagnostics,
                            layer="env",
                            origin=env_var,
                            key=key,
                            env_var=env_var,
                            raw=raw,
                        )
                    )

            # 2-4. File layers (precedence order project > user > system)
            for layer in FILE_LAYERS:
                doc = self.documents.get(layer)
                if doc is None or not doc.exists or doc.has_errors:
                    continue
                path_str = str(doc.path)
                profile_table = doc.profiles.get(active_profile, {}) if active_profile else {}
                if active_profile and key in profile_table and key != self.schema.profile_key:
                    raw = profile_table[key]
                    origin = f"{path_str} [profile {active_profile}]"
                    try:
                        value = spec.coerce(raw)
                        contributions.append(
                            Contribution(
                                layer=layer,
                                origin=origin,
                                value=value,
                                raw=raw,
                                profile_override=True,
                                profile=active_profile,
                                path=path_str,
                            )
                        )
                    except ConfigValidationError as exc:
                        contributions.append(
                            Contribution(
                                layer=layer,
                                origin=origin,
                                raw=raw,
                                valid=False,
                                profile_override=True,
                                profile=active_profile,
                                path=path_str,
                                error="; ".join(d.message for d in exc.diagnostics),
                            )
                        )
                        for item in exc.diagnostics:
                            adjusted = diag(
                                item.code,
                                item.message,
                                key=key,
                                layer=layer,
                                origin=origin,
                                value=raw,
                                hint=item.hint,
                            )
                            adjusted.extra.update({"path": path_str, "profile": active_profile, "profile_override": True})
                            diagnostics.append(adjusted)
                if key in doc.values:
                    raw = doc.values[key]
                    origin = path_str
                    try:
                        value = spec.coerce(raw)
                        contributions.append(
                            Contribution(
                                layer=layer,
                                origin=origin,
                                value=value,
                                raw=raw,
                                path=path_str,
                            )
                        )
                    except ConfigValidationError as exc:
                        contributions.append(
                            Contribution(
                                layer=layer,
                                origin=origin,
                                raw=raw,
                                valid=False,
                                path=path_str,
                                error="; ".join(d.message for d in exc.diagnostics),
                            )
                        )
                        for item in exc.diagnostics:
                            adjusted = diag(
                                item.code,
                                item.message,
                                key=key,
                                layer=layer,
                                origin=origin,
                                value=raw,
                                hint=item.hint,
                            )
                            adjusted.extra["path"] = path_str
                            diagnostics.append(adjusted)

            # 5. Default
            contributions.append(
                Contribution(
                    layer="default",
                    origin="schema default",
                    value=copy.deepcopy(spec.default),
                    raw=copy.deepcopy(spec.default),
                    is_default=True,
                )
            )

            chosen = next((c for c in contributions if c.valid), contributions[-1])
            entries[key] = ResolvedValue(
                key=key,
                value=copy.deepcopy(chosen.value),
                layer=chosen.layer,
                origin=chosen.origin,
                raw=chosen.raw,
                is_default=chosen.is_default,
                profile_override=chosen.profile_override,
                active_profile=active_profile,
                path=chosen.path,
                env_var=chosen.env_var,
                contributions=contributions,
            )

        return Resolution(active_profile=active_profile, entries=entries, diagnostics=diagnostics)

    def resolution_for_profile(self, profile: Optional[str]) -> Resolution:
        """Resolve effective values for an arbitrary profile (used by diff)."""

        if profile is None:
            return self._resolve(None, [])
        spec = self.schema.get(self.schema.profile_key)
        normalized: Optional[str]
        try:
            normalized = spec.coerce(profile)
        except ConfigValidationError as exc:
            translated = _translate_diagnostics(
                exc.diagnostics,
                layer="env",
                origin="--profile",
                key=self.schema.profile_key,
                raw=profile,
            )
            raise ConfigValidationError(
                f"invalid profile name {profile!r}",
                translated,
            ) from None
        if normalized is None or not _PROFILE_RE.match(normalized) or len(normalized) > 64:
            raise ConfigValidationError(
                f"invalid profile name {profile!r}",
                [
                    diag(
                        PROFILE_ERROR,
                        f"invalid profile name {profile!r}",
                        key=self.schema.profile_key,
                        value=profile,
                        hint="profile names use letters, digits, '.', '_' and '-'",
                    )
                ],
            )
        return self._resolve(normalized, [])

    # -- diagnostics / validation ---------------------------------------
    def file_diagnostics(self, *, include_inactive_profiles: bool = False) -> list[Diagnostic]:
        result: list[Diagnostic] = []
        for layer in FILE_LAYERS:
            doc = self.documents.get(layer)
            if doc is None or not doc.exists:
                continue
            path_str = str(doc.path)
            if doc.read_error is not None:
                result.append(doc.read_error)
                continue
            if doc.parse_error is not None:
                result.append(doc.parse_error)
                continue
            result.extend(doc.diagnostics)
            result.extend(self._validate_raw_values(doc.values, layer=layer, origin=path_str, doc=doc))
            profiles = doc.profiles if include_inactive_profiles else {}
            if not include_inactive_profiles and self.active_profile and self.active_profile in doc.profiles:
                profiles = {self.active_profile: doc.profiles[self.active_profile]}
            for profile_name, table in profiles.items():
                origin = f"{path_str} [profile {profile_name}]"
                result.extend(
                    self._validate_raw_values(
                        table,
                        layer=layer,
                        origin=origin,
                        doc=doc,
                        profile=profile_name,
                    )
                )
        return result

    def _validate_raw_values(
        self,
        values: Mapping[str, Any],
        *,
        layer: str,
        origin: str,
        doc: ConfigDocument,
        profile: Optional[str] = None,
    ) -> list[Diagnostic]:
        result: list[Diagnostic] = []
        for key, raw in values.items():
            spec = self.schema.find(key)
            if spec is None:
                result.append(
                    diag(
                        UNKNOWN_KEY,
                        f"unknown config key {key!r}",
                        key=key,
                        layer=layer,
                        origin=origin,
                        value=raw,
                        hint=self.schema.suggest_hint(key),
                    )
                )
                continue
            if profile is not None and key == self.schema.profile_key:
                result.append(
                    diag(
                        PROFILE_ERROR,
                        f"profile {profile!r} may not override the active profile key",
                        key=key,
                        layer=layer,
                        origin=origin,
                        value=raw,
                    )
                )
                continue
            try:
                spec.coerce(raw)
            except ConfigValidationError as exc:
                for item in exc.diagnostics:
                    result.append(
                        diag(
                            item.code,
                            item.message,
                            key=key,
                            layer=layer,
                            origin=origin,
                            value=raw if item.value is None else item.value,
                            hint=item.hint,
                        )
                    )
        return result

    def env_diagnostics(self) -> list[Diagnostic]:
        result: list[Diagnostic] = []
        for key, (env_var, raw) in self.env_raw.items():
            spec = self.schema.find(key)
            if spec is None:
                continue
            try:
                spec.coerce(raw)
            except ConfigValidationError as exc:
                for item in exc.diagnostics:
                    result.append(
                        diag(
                            item.code,
                            item.message,
                            key=key,
                            layer="env",
                            origin=env_var,
                            value=raw,
                            hint=item.hint,
                        )
                    )
        return result

    def all_diagnostics(self, *, include_inactive_profiles: bool = False) -> list[Diagnostic]:
        result: list[Diagnostic] = []
        result.extend(self.file_diagnostics(include_inactive_profiles=include_inactive_profiles))
        result.extend(self.env_diagnostics())
        result.extend(self.profile_diagnostics)
        # Resolution diagnostics catch active-profile validation; add only
        # those not already present from file/env scans.
        seen = {(d.code, d.key, d.layer, d.origin, str(d.value), d.message) for d in result}
        for item in self.resolution.diagnostics:
            sig = (item.code, item.key, item.layer, item.origin, str(item.value), item.message)
            if sig not in seen:
                result.append(item)
                seen.add(sig)
        return result

    def read_diagnostics(self) -> list[Diagnostic]:
        """Diagnostics that should block normal read operations."""

        result: list[Diagnostic] = []
        for layer in FILE_LAYERS:
            doc = self.documents.get(layer)
            if doc is None or not doc.exists:
                continue
            result.extend(doc.all_diagnostics)
            result.extend(
                self._validate_raw_values(
                    doc.values,
                    layer=layer,
                    origin=str(doc.path),
                    doc=doc,
                )
            )
            if self.active_profile and self.active_profile in doc.profiles:
                origin = f"{doc.path} [profile {self.active_profile}]"
                result.extend(
                    self._validate_raw_values(
                        doc.profiles[self.active_profile],
                        layer=layer,
                        origin=origin,
                        doc=doc,
                        profile=self.active_profile,
                    )
                )
        result.extend(self.env_diagnostics())
        result.extend(self.profile_diagnostics)
        seen = {(d.code, d.key, d.layer, d.origin, d.message) for d in result}
        for item in self.resolution.diagnostics:
            sig = (item.code, item.key, item.layer, item.origin, item.message)
            if sig not in seen:
                result.append(item)
                seen.add(sig)
        deduped: list[Diagnostic] = []
        final_seen: set[tuple[Any, ...]] = set()
        for item in result:
            sig = (item.severity, item.code, item.key, item.layer, item.origin, item.message)
            if sig in final_seen:
                continue
            final_seen.add(sig)
            if item.severity == "error":
                deduped.append(item)
        return deduped

    def ensure_valid_read(self) -> None:
        diagnostics = self.read_diagnostics()
        if diagnostics:
            raise ConfigValidationError(
                f"{len(diagnostics)} config error(s)",
                diagnostics,
            )

    def validate_all(self) -> list[Diagnostic]:
        """Validate every file, active and inactive profile, and env value."""

        diagnostics = self.all_diagnostics(include_inactive_profiles=True)
        # Include resolution diagnostics for the active profile too.
        seen = {(d.code, d.key, d.layer, d.origin, d.message) for d in diagnostics}
        for item in self.resolution.diagnostics:
            sig = (item.code, item.key, item.layer, item.origin, item.message)
            if sig not in seen:
                diagnostics.append(item)
                seen.add(sig)
        return diagnostics

    # -- layer snapshots -------------------------------------------------
    def layer_values(self, layer: str, profile: Any = _UNSET) -> dict[str, Any]:
        """Return validated key->value for one layer or ``effective``.

        File/env layer results include only keys defined at that layer (plus
        profile overrides when a profile is active/selected).  ``default`` and
        ``effective`` include every schema key.  Unknown/invalid keys are
        omitted (validation reports them separately).
        """

        if layer == "effective":
            return copy.deepcopy(self.resolution.values)
        if layer == "default":
            return self.schema.defaults()
        if layer == "env":
            out: dict[str, Any] = {}
            for key, (_env, raw) in self.env_raw.items():
                spec = self.schema.find(key)
                if spec is None:
                    continue
                try:
                    out[key] = spec.coerce(raw)
                except ConfigValidationError:
                    continue
            return out
        if layer not in FILE_LAYERS:
            raise ValueError(f"unknown layer {layer!r}; expected one of {', '.join(LAYERS)} or 'effective'")

        doc = self.documents.get(layer)
        if doc is None or not doc.exists:
            return {}
        if profile is _UNSET:
            active = self.active_profile
        else:
            active = profile  # type: ignore[assignment]
        raw_map = doc.values_for_profile(active)
        out = {}
        for key, raw in raw_map.items():
            if key == self.schema.profile_key and active and key in doc.profiles.get(active, {}):
                continue
            spec = self.schema.find(key)
            if spec is None:
                continue
            try:
                out[key] = spec.coerce(raw)
            except ConfigValidationError:
                continue
        return out

    def layer_raw_values(self, layer: str, profile: Any = _UNSET) -> dict[str, Any]:
        """Raw flattened values for a layer (used for provenance display)."""

        if layer == "default":
            return self.schema.defaults()
        if layer == "env":
            return {key: raw for key, (_env, raw) in self.env_raw.items()}
        if layer == "effective":
            return copy.deepcopy(self.resolution.values)
        doc = self.documents.get(layer)
        if doc is None or not doc.exists:
            return {}
        active = self.active_profile if profile is _UNSET else profile
        return copy.deepcopy(doc.values_for_profile(active))

    def sources_report(self, keys: Optional[list[str]] = None) -> dict[str, Any]:
        """Build a structured layered source/precedence overview."""

        selected = keys or self.schema.keys()
        layers_info: list[dict[str, Any]] = []
        precedence = list(LAYERS)

        for layer in ("env", "project", "user", "system", "default"):
            entry: dict[str, Any] = {
                "layer": layer,
                "rank": precedence.index(layer) + 1,
                "precedence": "highest" if layer == "env" else ("lowest" if layer == "default" else "layer"),
                "origin": self.paths.origin_for(layer),
                "exists": True if layer in ("env", "default") else False,
                "keys": {},
            }
            if layer == "env":
                entry["keys"] = {k: v[1] for k, v in self.env_raw.items()}
                entry["count"] = len(self.env_raw)
            elif layer == "default":
                defaults = self.schema.defaults()
                entry["keys"] = {k: defaults[k] for k in selected}
                entry["count"] = len(defaults)
            else:
                doc = self.documents.get(layer)
                if doc is not None:
                    entry["path"] = str(doc.path)
                    entry["format"] = doc.format
                    entry["exists"] = doc.exists
                    entry["parse_ok"] = not doc.has_errors
                    if doc.exists and not doc.has_errors:
                        values = doc.values_for_profile(self.active_profile)
                        entry["keys"] = {k: v for k, v in values.items() if k in selected or k not in self.schema}
                        entry["profile_overrides"] = sorted(
                            self.active_profile and [
                                k for k in doc.profiles.get(self.active_profile, {}) if k in selected
                            ]
                            or []
                        )
                        entry["count"] = len(entry["keys"])
                    else:
                        entry["diagnostics"] = [d.to_dict() for d in doc.all_diagnostics]
                else:
                    entry["path"] = str(self.paths.path_for(layer)) if self.paths.path_for(layer) else None
            entry["keys"] = copy.deepcopy(entry["keys"])
            layers_info.append(entry)

        key_entries = {}
        for key in selected:
            if key in self.resolution.entries:
                key_entries[key] = self.resolution.entries[key].to_dict(include_trace=True)
        return {
            "cwd": str(self.paths.cwd),
            "project_root": str(self.paths.project_root),
            "active_profile": self.active_profile,
            "profile_origin": self.profile_origin,
            "precedence": precedence,
            "layers": layers_info,
            "keys": key_entries,
            "diagnostics": [d.to_dict() for d in self.all_diagnostics()],
        }


__all__ = [
    "ConfigLoader",
    "Contribution",
    "Resolution",
    "ResolvedValue",
]
