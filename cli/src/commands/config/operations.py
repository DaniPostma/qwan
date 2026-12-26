"""High-level operations for the ``qwan config`` command tree.

These functions return plain dictionaries ready for JSON serialization and
for Rich/plain rendering.  They never print; the CLI and TUI layers own
presentation.
"""

from __future__ import annotations

import os
from typing import Any, Mapping, Optional

from .errors import (
    ConfigKeyError,
    ConfigValidationError,
    Diagnostic,
    KEY_NOT_FOUND,
    UNKNOWN_VALUE,
    WRITE_ERROR,
    diag,
)
from .io import ConfigDocument, set_key_in_file, unset_key_in_file
from .layered import ConfigLoader, ResolvedValue, _UNSET
from .paths import FILE_LAYERS, LAYERS, infer_format
from .schema import ConfigSchema, DEFAULT_SCHEMA, FieldSpec

SNAPSHOT_LAYERS = ("env", "project", "user", "system", "default", "effective")


def _dedupe_diagnostics(items: list[Diagnostic]) -> list[Diagnostic]:
    seen: set[tuple[Any, ...]] = set()
    result: list[Diagnostic] = []
    for item in items:
        sig = (
            item.severity,
            item.code,
            item.key,
            item.layer,
            item.origin,
            str(item.value),
            item.message,
        )
        if sig in seen:
            continue
        seen.add(sig)
        result.append(item)
    return result


def _ensure_resolution_valid(resolution: Any) -> None:
    errors = [d for d in resolution.diagnostics if d.severity == "error"]
    if errors:
        raise ConfigValidationError(
            f"{len(errors)} config error(s)",
            _dedupe_diagnostics(errors),
        )


def _schema_summary(spec: FieldSpec) -> dict[str, Any]:
    data: dict[str, Any] = {
        "type": spec.type_label,
        "description": spec.description,
        "default": spec.default,
        "env": list(spec.env_names),
    }
    if spec.choices:
        data["choices"] = list(spec.choices)
    if spec.type == "list":
        data["item_type"] = spec.item_type
    if spec.sensitive:
        data["sensitive"] = True
    if spec.restart_required:
        data["restart_required"] = True
    return data


def _entry_payload(
    loader: ConfigLoader,
    entry: ResolvedValue,
    *,
    include_trace: bool = False,
    include_schema: bool = True,
) -> dict[str, Any]:
    spec = loader.schema.get(entry.key)
    data = entry.to_dict(include_trace=include_trace)
    if include_schema:
        data.update(_schema_summary(spec))
    return data


def get_value(
    loader: ConfigLoader,
    key: str,
    *,
    include_trace: bool = False,
    include_schema: bool = True,
) -> dict[str, Any]:
    """Return the effective value and provenance for one key."""

    loader.ensure_valid_read()
    normalized = loader.schema.normalize_key(key)
    spec = loader.schema.ensure_key(normalized)
    entry = loader.resolution.get(spec.key)
    payload = _entry_payload(
        loader,
        entry,
        include_trace=include_trace,
        include_schema=include_schema,
    )
    payload["section"] = spec.section
    return payload


def list_values(
    loader: ConfigLoader,
    *,
    prefix: Optional[str] = None,
    section: Optional[str] = None,
    modified_only: bool = False,
    source: Optional[str] = None,
    include_trace: bool = False,
    profile: Optional[str] = None,
    include_schema: bool = True,
) -> dict[str, Any]:
    """Return effective values, optionally filtered, with source metadata."""

    loader.ensure_valid_read()

    if source is not None and source not in LAYERS:
        raise ConfigValidationError(
            f"unknown source filter {source!r}",
            [
                diag(
                    UNKNOWN_VALUE,
                    f"unknown source filter {source!r}",
                    hint="sources: " + ", ".join(LAYERS),
                )
            ],
        )

    if profile is not None:
        resolution = loader.resolution_for_profile(profile)
        _ensure_resolution_valid(resolution)
        active_profile = resolution.active_profile
    else:
        resolution = loader.resolution
        active_profile = loader.active_profile

    entries: list[dict[str, Any]] = []
    for spec in loader.schema.fields():
        key = spec.key
        if prefix and not key.startswith(prefix):
            continue
        if section and spec.section != section and not (section == "general" and spec.section is None):
            continue
        entry = resolution.entries[key]
        if modified_only and not entry.modified:
            continue
        if source is not None and entry.layer != source:
            continue
        payload = _entry_payload(
            loader,
            entry,
            include_trace=include_trace,
            include_schema=include_schema,
        )
        payload["section"] = spec.section
        entries.append(payload)

    return {
        "active_profile": active_profile,
        "count": len(entries),
        "keys": entries,
    }


def list_profiles(loader: ConfigLoader) -> dict[str, Any]:
    """List profiles defined across layers and their override counts."""

    loader.ensure_valid_read()
    profiles: dict[str, dict[str, Any]] = {}
    for layer in FILE_LAYERS:
        doc = loader.documents.get(layer)
        if doc is None or not doc.exists or doc.has_errors:
            continue
        for name, table in doc.profiles.items():
            info = profiles.setdefault(
                name,
                {
                    "name": name,
                    "active": name == loader.active_profile,
                    "layers": [],
                    "keys": [],
                },
            )
            info["layers"].append(layer)
            for key in table:
                if key not in info["keys"]:
                    info["keys"].append(key)
    items = []
    for name in sorted(profiles):
        info = profiles[name]
        info["keys"] = sorted(info["keys"])
        info["key_count"] = len(info["keys"])
        items.append(info)
    return {
        "active_profile": loader.active_profile,
        "profile_origin": loader.profile_origin,
        "count": len(items),
        "profiles": items,
    }


def _profile_name_or_error(schema: ConfigSchema, profile: Optional[str]) -> Optional[str]:
    if profile is None:
        return None
    value = schema.get(schema.profile_key).coerce(profile)
    return value


def set_value(
    loader: ConfigLoader,
    key: str,
    raw_value: Any,
    *,
    scope: str = "user",
    file: Optional["str | os.PathLike[str]"] = None,
    profile: Optional[str] = None,
) -> dict[str, Any]:
    """Validate and persist one key to a target scope or file."""

    # Note: do not call ensure_valid_read here; setting a key should be able
    # to repair an invalid key in the target file.  The target file itself is
    # parsed and structurally checked by set_key_in_file.
    normalized = loader.schema.normalize_key(key)
    spec = loader.schema.ensure_key(normalized)
    value = spec.coerce(raw_value)
    target_profile = _profile_name_or_error(loader.schema, profile)

    target = loader.paths.target_path(scope, file)
    fmt = infer_format(target)
    layer = "project" if (file is not None or scope == "project") else scope

    text = set_key_in_file(
        target,
        key=spec.key,
        value=value,
        schema=loader.schema,
        layer=layer,
        fmt=fmt,
        profile=target_profile,
    )
    return {
        "action": "set",
        "key": spec.key,
        "value": value,
        "previous": None,
        "scope": "project" if file is not None else scope,
        "layer": layer,
        "profile": target_profile,
        "path": str(target),
        "format": fmt,
        "bytes": len(text.encode("utf-8")),
        "modified": True,
    }


def unset_value(
    loader: ConfigLoader,
    key: str,
    *,
    scope: str = "user",
    file: Optional["str | os.PathLike[str]"] = None,
    profile: Optional[str] = None,
    ignore_missing: bool = False,
) -> dict[str, Any]:
    """Remove one key from a target scope or file."""

    normalized = loader.schema.normalize_key(key)
    spec = loader.schema.ensure_key(normalized)
    target_profile = _profile_name_or_error(loader.schema, profile)
    target = loader.paths.target_path(scope, file)
    fmt = infer_format(target)
    layer = "project" if (file is not None or scope == "project") else scope

    removed, text = unset_key_in_file(
        target,
        key=spec.key,
        schema=loader.schema,
        layer=layer,
        fmt=fmt,
        profile=target_profile,
    )
    if not removed and not ignore_missing:
        # Distinguish "file missing" from "key absent" for a helpful message.
        if not target.exists():
            message = f"no config file at {target}; key {spec.key!r} is not set in {layer}"
        else:
            scope_desc = f"profile {target_profile!r}" if target_profile else layer
            message = f"key {spec.key!r} is not set in {scope_desc} ({target})"
        raise ConfigKeyError(
            message,
            [
                diag(
                    KEY_NOT_FOUND,
                    message,
                    key=spec.key,
                    layer=layer,
                    origin=str(target),
                    hint="use --ignore-missing to treat a missing key as success",
                )
            ],
        )
    return {
        "action": "unset",
        "key": spec.key,
        "removed": removed,
        "scope": "project" if file is not None else scope,
        "layer": layer,
        "profile": target_profile,
        "path": str(target),
        "format": fmt,
        "bytes": len(text.encode("utf-8")) if removed else 0,
    }


def validate_config(
    loader: ConfigLoader,
    *,
    include_inactive_profiles: bool = True,
) -> dict[str, Any]:
    """Validate all existing config files, profiles, env vars, and schema."""

    diagnostics = _dedupe_diagnostics(
        loader.validate_all() if include_inactive_profiles else loader.read_diagnostics()
    )
    errors = [d for d in diagnostics if d.severity == "error"]
    warnings = [d for d in diagnostics if d.severity != "error"]
    files: list[dict[str, Any]] = []
    for layer in FILE_LAYERS:
        doc = loader.documents.get(layer)
        if doc is None:
            continue
        files.append(
            {
                "layer": layer,
                "path": str(doc.path),
                "exists": doc.exists,
                "format": doc.format,
                "profiles": sorted(doc.profiles),
            }
        )
    return {
        "ok": not errors,
        "active_profile": loader.active_profile,
        "errors": len(errors),
        "warnings": len(warnings),
        "diagnostics": [d.to_dict() for d in diagnostics],
        "files": files,
        "env_overrides": {k: v[0] for k, v in loader.env_raw.items()},
        "keys_checked": len(loader.schema),
    }


def _snapshot_for_side(
    loader: ConfigLoader,
    layer: str,
    profile: Optional[str],
) -> tuple[dict[str, Any], str, str]:
    """Return ``(values, label, profile_used)`` for one diff side."""

    if layer not in SNAPSHOT_LAYERS:
        raise ConfigValidationError(
            f"unknown layer {layer!r}",
            [diag(UNKNOWN_VALUE, f"unknown layer {layer!r}", hint="layers: " + ", ".join(SNAPSHOT_LAYERS))],
        )
    # ``profile`` None -> active profile; "" or "none" -> base (no profile).
    if profile is None:
        effective_profile: Optional[str] = loader.active_profile
    elif str(profile).strip().lower() in ("", "none", "-"):
        effective_profile = None
    else:
        effective_profile = _profile_name_or_error(loader.schema, profile)

    if layer == "default":
        return loader.schema.defaults(), "default", ""
    if layer == "env":
        return loader.layer_values("env"), "env", ""
    if layer == "effective":
        resolution = loader.resolution_for_profile(effective_profile)
        label = f"effective[{effective_profile}]" if effective_profile else "effective"
        return dict(resolution.values), label, effective_profile or ""

    values = loader.layer_values(layer, profile=effective_profile)
    label = f"{layer}[{effective_profile}]" if effective_profile else layer
    return values, label, effective_profile or ""


def diff_configs(
    loader: ConfigLoader,
    *,
    source_from: str = "default",
    source_to: str = "effective",
    profile_from: Optional[str] = None,
    profile_to: Optional[str] = None,
) -> dict[str, Any]:
    """Compare two config snapshots (layers, effective, or profiles)."""

    # Validate all config files, profiles, and env overrides so diffs never
    # silently show sanitized values for malformed input.
    all_errors = [d for d in loader.validate_all() if d.severity == "error"]
    if all_errors:
        raise ConfigValidationError(
            f"{len(all_errors)} config error(s)",
            _dedupe_diagnostics(all_errors),
        )

    before, label_before, profile_before = _snapshot_for_side(loader, source_from, profile_from)
    after, label_after, profile_after = _snapshot_for_side(loader, source_to, profile_to)

    # Capture provenance for each side when available.
    provenance_before: dict[str, str] = {}
    provenance_after: dict[str, str] = {}
    if source_from == "effective":
        res = loader.resolution_for_profile(profile_before or None)
        provenance_before = {k: v.layer for k, v in res.entries.items()}
    if source_to == "effective":
        res = loader.resolution_for_profile(profile_after or None)
        provenance_after = {k: v.layer for k, v in res.entries.items()}

    keys: list[str] = []
    seen: set[str] = set()
    for spec in loader.schema.fields():
        if spec.key in before or spec.key in after:
            keys.append(spec.key)
            seen.add(spec.key)
    for key in list(before) + list(after):
        if key not in seen:
            keys.append(key)
            seen.add(key)

    changed: list[dict[str, Any]] = []
    for key in keys:
        present_before = key in before
        present_after = key in after
        value_before = before.get(key)
        value_after = after.get(key)
        if present_before and present_after and value_before == value_after:
            continue
        if not present_before and not present_after:
            continue
        item: dict[str, Any] = {
            "key": key,
            "present_before": present_before,
            "present_after": present_after,
            "before": value_before if present_before else None,
            "after": value_after if present_after else None,
            "changed": True,
        }
        if key in provenance_before:
            item["source_before"] = provenance_before[key]
        if key in provenance_after:
            item["source_after"] = provenance_after[key]
        changed.append(item)

    return {
        "from": source_from,
        "to": source_to,
        "from_label": label_before,
        "to_label": label_after,
        "profile_from": profile_before or None,
        "profile_to": profile_after or None,
        "active_profile": loader.active_profile,
        "count": len(changed),
        "changed": changed,
    }


def edit_target(
    loader: ConfigLoader,
    *,
    scope: str = "user",
    file: Optional["str | os.PathLike[str]"] = None,
    profile: Optional[str] = None,
) -> dict[str, Any]:
    """Resolve the editable target file and metadata."""

    target_profile = _profile_name_or_error(loader.schema, profile)
    target = loader.paths.target_path(scope, file)
    fmt = infer_format(target)
    layer = "project" if (file is not None or scope == "project") else scope
    return {
        "path": str(target),
        "format": fmt,
        "scope": "project" if file is not None else scope,
        "layer": layer,
        "profile": target_profile,
        "exists": target.exists(),
        "active_profile": loader.active_profile,
    }


def schema_info(loader: ConfigLoader, key: Optional[str] = None) -> dict[str, Any]:
    """Return schema metadata for all keys or one key."""

    if key is not None:
        spec = loader.schema.ensure_key(loader.schema.normalize_key(key))
        info = spec.describe()
        info["section_title"] = (
            loader.schema._sections[spec.section].title if spec.section in loader.schema._sections else None
        )
        return {"schema": loader.schema.name, "key": info}
    return {
        "schema": loader.schema.name,
        "version": loader.schema.version,
        "sections": [
            {
                "name": section.name,
                "title": section.title,
                "description": section.description,
            }
            for section in loader.schema.sections()
        ],
        "keys": [spec.describe() for spec in loader.schema.fields()],
        "env_map": loader.schema.env_map(),
    }


__all__ = [
    "diff_configs",
    "edit_target",
    "get_value",
    "list_profiles",
    "list_values",
    "schema_info",
    "set_value",
    "unset_value",
    "validate_config",
]
