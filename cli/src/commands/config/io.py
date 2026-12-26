"""Config file reading, canonical writing, and atomic persistence.

TOML edits are surgical and comment-preserving; JSON edits preserve existing
object key order and emit deterministic pretty JSON.  All writes use a
same-directory temporary file, ``fsync``, and ``os.replace`` so a crash never
leaves a truncated config file.
"""

from __future__ import annotations

import copy
import json
import os
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

from ._toml import (
    TomlEditError,
    TomlParseError,
    dump_toml,
    parse_toml,
    toml_set_value,
    toml_unset_value,
)
from .errors import (
    ConfigIOError,
    ConfigKeyError,
    ConfigParseError,
    ConfigValidationError,
    Diagnostic,
    PARSE_ERROR,
    PROFILE_ERROR,
    READ_ERROR,
    UNKNOWN_KEY,
    WRITE_ERROR,
    diag,
)
from .paths import infer_format
from .schema import ConfigSchema

_PROFILE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


@dataclass
class ConfigDocument:
    """One parsed config file (or a non-existent placeholder)."""

    layer: str
    path: Path
    format: str
    exists: bool = False
    raw_text: str = ""
    values: dict[str, Any] = field(default_factory=dict)
    profiles: dict[str, dict[str, Any]] = field(default_factory=dict)
    diagnostics: list[Diagnostic] = field(default_factory=list)
    parse_error: Optional[Diagnostic] = None
    read_error: Optional[Diagnostic] = None

    @property
    def has_errors(self) -> bool:
        return self.parse_error is not None or self.read_error is not None

    @property
    def all_diagnostics(self) -> list[Diagnostic]:
        result: list[Diagnostic] = []
        if self.read_error is not None:
            result.append(self.read_error)
        if self.parse_error is not None:
            result.append(self.parse_error)
        result.extend(self.diagnostics)
        return result

    def values_for_profile(self, profile: Optional[str]) -> dict[str, Any]:
        """Return base values overlaid with one profile's overrides."""

        merged = dict(self.values)
        if profile:
            overrides = self.profiles.get(profile)
            if overrides:
                merged.update(overrides)
        return merged

    def has_profile(self, profile: str) -> bool:
        return profile in self.profiles

    def to_dict(self) -> dict[str, Any]:
        return {
            "layer": self.layer,
            "path": str(self.path),
            "format": self.format,
            "exists": self.exists,
            "values": copy.deepcopy(self.values),
            "profiles": copy.deepcopy(self.profiles),
            "diagnostics": [d.to_dict() for d in self.all_diagnostics],
        }


def _flatten_table(
    out: dict[str, Any],
    mapping: Mapping[str, Any],
    schema: ConfigSchema,
    schema_parts: tuple[str, ...],
    value_parts: tuple[str, ...],
    layer: str,
    origin: str,
    diagnostics: list[Diagnostic],
) -> None:
    for raw_key, raw_value in mapping.items():
        key = str(raw_key)
        schema_path = schema_parts + (key,)
        value_path = value_parts + (key,)
        dotted = ".".join(value_path)
        if isinstance(raw_value, Mapping):
            field_key = ".".join(schema_path)
            spec = schema.find(field_key)
            if spec is not None and spec.type == "dict":
                out[dotted] = dict(raw_value)
            else:
                _flatten_table(
                    out,
                    raw_value,
                    schema,
                    schema_path,
                    value_path,
                    layer,
                    origin,
                    diagnostics,
                )
        else:
            out[dotted] = raw_value


def _flatten_profile(
    profile_name: str,
    mapping: Mapping[str, Any],
    schema: ConfigSchema,
    layer: str,
    origin: str,
    diagnostics: list[Diagnostic],
) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for raw_key, raw_value in mapping.items():
        key = str(raw_key)
        if "." in key:
            out[key] = raw_value
            continue
        if isinstance(raw_value, Mapping):
            _flatten_table(
                out,
                raw_value,
                schema,
                (key,),
                (key,),
                layer,
                origin,
                diagnostics,
            )
        else:
            if key == schema.profile_key:
                diagnostics.append(
                    diag(
                        PROFILE_ERROR,
                        f"profile {profile_name!r} may not override the active profile key",
                        key=key,
                        layer=layer,
                        origin=origin,
                        value=raw_value,
                        hint="set 'profile' in the base config instead",
                    )
                )
            else:
                out[key] = raw_value
    return out


def flatten_parsed_config(
    parsed: Mapping[str, Any],
    schema: ConfigSchema,
    *,
    layer: str,
    origin: str,
) -> tuple[dict[str, Any], dict[str, dict[str, Any]], list[Diagnostic]]:
    """Flatten a parsed TOML/JSON tree into config keys and profile maps."""

    values: dict[str, Any] = {}
    profiles: dict[str, dict[str, Any]] = {}
    diagnostics: list[Diagnostic] = []

    for raw_key, raw_value in parsed.items():
        key = str(raw_key)
        if key == "profiles":
            if not isinstance(raw_value, Mapping):
                diagnostics.append(
                    diag(
                        PROFILE_ERROR,
                        "'profiles' must be a table of named profile overrides",
                        key="profiles",
                        layer=layer,
                        origin=origin,
                        value=raw_value,
                    )
                )
                continue
            for raw_profile, profile_table in raw_value.items():
                name = str(raw_profile)
                profile_key = f"profiles.{name}"
                if not _PROFILE_NAME_RE.match(name) or len(name) > 64:
                    diagnostics.append(
                        diag(
                            PROFILE_ERROR,
                            f"invalid profile name {name!r}",
                            key=profile_key,
                            layer=layer,
                            origin=origin,
                            hint="profile names use letters, digits, '.', '_' and '-'",
                        )
                    )
                    continue
                if not isinstance(profile_table, Mapping):
                    diagnostics.append(
                        diag(
                            PROFILE_ERROR,
                            f"profile {name!r} must be a table",
                            key=profile_key,
                            layer=layer,
                            origin=origin,
                            value=profile_table,
                        )
                    )
                    continue
                profiles[name] = _flatten_profile(
                    name,
                    profile_table,
                    schema,
                    layer,
                    origin,
                    diagnostics,
                )
            continue
        if isinstance(raw_value, Mapping):
            _flatten_table(
                values,
                raw_value,
                schema,
                (key,),
                (key,),
                layer,
                origin,
                diagnostics,
            )
        else:
            values[key] = raw_value
    return values, profiles, diagnostics


def parse_document_text(
    text: str,
    *,
    fmt: str,
    layer: str,
    path: Path,
    schema: ConfigSchema,
) -> ConfigDocument:
    """Parse already-read text into a :class:`ConfigDocument`."""

    document = ConfigDocument(
        layer=layer,
        path=path,
        format=fmt,
        exists=True,
        raw_text=text,
    )
    try:
        if fmt == "json":
            try:
                parsed = json.loads(text)
            except json.JSONDecodeError as exc:
                document.parse_error = diag(
                    PARSE_ERROR,
                    f"invalid JSON: {exc.msg}",
                    layer=layer,
                    origin=str(path),
                    line=exc.lineno,
                    column=exc.colno,
                    hint=f"(line {exc.lineno}, column {exc.colno})",
                )
                return document
            if not isinstance(parsed, dict):
                document.parse_error = diag(
                    PARSE_ERROR,
                    "config root must be a JSON object",
                    layer=layer,
                    origin=str(path),
                    line=1,
                    column=1,
                )
                return document
        else:
            parsed = parse_toml(text)
    except TomlParseError as exc:
        document.parse_error = diag(
            PARSE_ERROR,
            f"invalid TOML: {exc.message}",
            layer=layer,
            origin=str(path),
            line=exc.line,
            column=exc.column,
        )
        return document
    except Exception as exc:  # defensive: parser bug or unusual input
        document.parse_error = diag(
            PARSE_ERROR,
            f"could not parse config: {exc}",
            layer=layer,
            origin=str(path),
        )
        return document

    values, profiles, diagnostics = flatten_parsed_config(
        parsed,
        schema,
        layer=layer,
        origin=str(path),
    )
    document.values = values
    document.profiles = profiles
    document.diagnostics = diagnostics
    return document


def read_config_document(
    path: "str | os.PathLike[str]",
    *,
    layer: str,
    schema: ConfigSchema,
    format_hint: Optional[str] = None,
) -> ConfigDocument:
    """Read and parse a config file, returning diagnostics instead of raising."""

    file_path = Path(path)
    try:
        fmt = infer_format(file_path, format_hint)
    except ValueError as exc:
        fmt = "toml"
        doc = ConfigDocument(layer=layer, path=file_path, format=fmt, exists=False)
        doc.read_error = diag(
            READ_ERROR,
            str(exc),
            layer=layer,
            origin=str(file_path),
        )
        return doc

    if not file_path.exists():
        return ConfigDocument(layer=layer, path=file_path, format=fmt, exists=False)
    if file_path.is_dir():
        doc = ConfigDocument(layer=layer, path=file_path, format=fmt, exists=True)
        doc.read_error = diag(
            READ_ERROR,
            f"config path is a directory, not a file: {file_path}",
            layer=layer,
            origin=str(file_path),
        )
        return doc
    try:
        raw_bytes = file_path.read_bytes()
    except OSError as exc:
        doc = ConfigDocument(layer=layer, path=file_path, format=fmt, exists=True)
        doc.read_error = diag(
            READ_ERROR,
            f"could not read {file_path}: {exc.strerror or exc}",
            layer=layer,
            origin=str(file_path),
        )
        return doc
    try:
        text = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        doc = ConfigDocument(layer=layer, path=file_path, format=fmt, exists=True)
        doc.read_error = diag(
            READ_ERROR,
            f"{file_path} is not valid UTF-8: {exc}",
            layer=layer,
            origin=str(file_path),
        )
        return doc
    return parse_document_text(text, fmt=fmt, layer=layer, path=file_path, schema=schema)


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------


def _ordered_values_for_document(
    values: Mapping[str, Any],
    profiles: Mapping[str, Mapping[str, Any]],
    values_order: Optional[Sequence[str]],
    schema: ConfigSchema,
    *,
    include_none: bool = False,
) -> dict[str, Any]:
    """Build canonical nested data for TOML/JSON rendering."""

    def ordered_keys(mapping: Mapping[str, Any]) -> list[str]:
        seen: set[str] = set()
        result: list[str] = []
        if values_order:
            for key in values_order:
                if key in mapping and key not in seen:
                    result.append(key)
                    seen.add(key)
        for spec in schema.fields():
            if spec.key in mapping and spec.key not in seen:
                result.append(spec.key)
                seen.add(spec.key)
        for key in mapping:
            if key not in seen:
                result.append(key)
                seen.add(key)
        return result

    def insert_flat(target: dict[str, Any], flat: Mapping[str, Any]) -> None:
        for key in ordered_keys(flat):
            value = flat[key]
            if value is None and not include_none:
                continue
            parts = key.split(".")
            node = target
            for part in parts[:-1]:
                existing = node.get(part)
                if not isinstance(existing, dict):
                    existing = {}
                    node[part] = existing
                node = existing
            node[parts[-1]] = value

    root: dict[str, Any] = {}
    insert_flat(root, values)
    if profiles:
        profile_root: dict[str, Any] = {}
        for profile_name in sorted(profiles):
            profile_table: dict[str, Any] = {}
            insert_flat(profile_table, profiles[profile_name])
            if profile_table:
                profile_root[profile_name] = profile_table
        if profile_root:
            root["profiles"] = profile_root
    return root


def render_toml_document(
    values: Mapping[str, Any],
    profiles: Mapping[str, Mapping[str, Any]],
    schema: ConfigSchema,
    *,
    values_order: Optional[Sequence[str]] = None,
) -> str:
    """Render a full TOML config file (used for new files/fallbacks)."""

    data = _ordered_values_for_document(values, profiles, values_order, schema)

    def is_inline(path: tuple[str, ...]) -> bool:
        if len(path) < 2:
            return False
        if path[0] == "profiles" and len(path) >= 4:
            section = ".".join(path[2:-1])
            leaf = path[-1]
        else:
            section = ".".join(path[:-1])
            leaf = path[-1]
        spec = schema.find(f"{section}.{leaf}" if section else leaf)
        return spec is not None and spec.type == "dict"

    return dump_toml(data, inline=is_inline)


def render_json_document(
    values: Mapping[str, Any],
    profiles: Mapping[str, Mapping[str, Any]],
    schema: ConfigSchema,
    *,
    values_order: Optional[Sequence[str]] = None,
) -> str:
    data = _ordered_values_for_document(values, profiles, values_order, schema)
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def render_document(
    values: Mapping[str, Any],
    profiles: Mapping[str, Mapping[str, Any]],
    schema: ConfigSchema,
    fmt: str,
    *,
    values_order: Optional[Sequence[str]] = None,
) -> str:
    if fmt == "json":
        return render_json_document(values, profiles, schema, values_order=values_order)
    return render_toml_document(values, profiles, schema, values_order=values_order)


# ---------------------------------------------------------------------------
# Atomic writes
# ---------------------------------------------------------------------------


def atomic_write_text(
    path: "str | os.PathLike[str]",
    text: str,
    *,
    encoding: str = "utf-8",
    create_mode: int = 0o600,
) -> None:
    """Atomically write UTF-8 text via temp file + fsync + replace."""

    target = Path(path).expanduser()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ConfigIOError(
            f"could not create config directory {target.parent}: {exc.strerror or exc}",
            [
                diag(
                    WRITE_ERROR,
                    f"could not create config directory {target.parent}: {exc.strerror or exc}",
                    origin=str(target),
                )
            ],
        ) from None

    mode = create_mode
    try:
        if target.exists():
            st = target.stat()
            mode = st.st_mode & 0o777
    except OSError:
        pass

    fd = -1
    tmp_path: Optional[str] = None
    try:
        fd, tmp_path = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
        try:
            os.fchmod(fd, mode)
        except (AttributeError, OSError):
            pass
        with os.fdopen(fd, "w", encoding=encoding, newline="\n") as handle:
            fd = -1
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, target)
        tmp_path = None
        try:
            dir_fd = os.open(str(target.parent), os.O_RDONLY)
        except OSError:
            dir_fd = -1
        if dir_fd >= 0:
            try:
                os.fsync(dir_fd)
            except OSError:
                pass
            finally:
                os.close(dir_fd)
    except OSError as exc:
        raise ConfigIOError(
            f"could not write config {target}: {exc.strerror or exc}",
            [
                diag(
                    WRITE_ERROR,
                    f"could not write config {target}: {exc.strerror or exc}",
                    origin=str(target),
                )
            ],
        ) from None
    finally:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
        if tmp_path is not None:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def save_config_document(
    path: "str | os.PathLike[str]",
    values: Mapping[str, Any],
    profiles: Mapping[str, Mapping[str, Any]],
    schema: ConfigSchema,
    fmt: str,
    *,
    values_order: Optional[Sequence[str]] = None,
) -> None:
    text = render_document(values, profiles, schema, fmt, values_order=values_order)
    atomic_write_text(path, text)


# ---------------------------------------------------------------------------
# Targeted set / unset with format-specific preservation
# ---------------------------------------------------------------------------


def _validate_existing_or_raise(document: ConfigDocument) -> None:
    if document.read_error is not None:
        raise ConfigIOError(document.read_error.message, document.all_diagnostics)
    if document.parse_error is not None:
        raise ConfigParseError(document.parse_error.message, document.all_diagnostics)


def _full_toml_path(key: str, profile: Optional[str]) -> tuple[str, ...]:
    parts = tuple(key.split("."))
    if profile:
        return ("profiles", profile, *parts)
    return parts


def _json_parent(root: dict[str, Any], path: Sequence[str], create: bool) -> Optional[dict[str, Any]]:
    node: Any = root
    for part in path[:-1]:
        child = node.get(part)
        if child is None:
            if not create:
                return None
            child = {}
            node[part] = child
        if not isinstance(child, dict):
            if not create:
                return None
            raise ConfigIOError(
                f"cannot descend into non-object JSON key {part!r}",
                [diag(WRITE_ERROR, f"JSON key {part!r} is not an object")],
            )
        node = child
    return node


def set_key_in_file(
    path: "str | os.PathLike[str]",
    *,
    key: str,
    value: Any,
    schema: ConfigSchema,
    layer: str = "user",
    fmt: Optional[str] = None,
    profile: Optional[str] = None,
    values_order: Optional[Sequence[str]] = None,
) -> str:
    """Persist one key into a config file, preserving comments where possible.

    Returns the rendered file text.  The caller is responsible for schema
    validation of ``value`` (done here too via ``schema.ensure_key`` for safety).
    """

    target = Path(path).expanduser()
    resolved_fmt = infer_format(target, fmt)
    schema.ensure_key(key)

    if profile is not None:
        if key == schema.profile_key:
            raise ConfigValidationError(
                "the 'profile' key cannot be overridden inside a profile",
                [
                    diag(
                        PROFILE_ERROR,
                        "the 'profile' key cannot be set inside a profile table",
                        key=key,
                        hint="use 'qwan config set profile <name>' for the active profile",
                    )
                ],
            )

    existing = read_config_document(target, layer=layer, schema=schema, format_hint=resolved_fmt)
    _validate_existing_or_raise(existing)
    if existing.exists and existing.diagnostics:
        # Structural problems such as invalid profile names should not be
        # silently overwritten.
        structural = [d for d in existing.diagnostics if d.severity == "error"]
        if structural:
            raise ConfigValidationError("existing config has structural errors", structural)

    if resolved_fmt == "json":
        root = _parse_json_for_edit(existing)
        full_path = _full_toml_path(key, profile)
        parent = _json_parent(root, full_path, create=True)
        assert parent is not None
        parent[full_path[-1]] = value
        text = json.dumps(root, indent=2, ensure_ascii=False) + "\n"
        atomic_write_text(target, text)
        return text

    raw_text = existing.raw_text if existing.exists else ""
    full_path = _full_toml_path(key, profile)
    if value is None:
        # TOML has no null literal; setting a nullable key to null clears it.
        try:
            new_text, removed = toml_unset_value(raw_text, full_path)
        except TomlEditError as exc:
            raise ConfigIOError(
                f"could not edit TOML config {target}: {exc}",
                [diag(WRITE_ERROR, str(exc), key=key, layer=layer, origin=str(target))],
            ) from None
        if not removed:
            return raw_text
    else:
        try:
            new_text = toml_set_value(raw_text, full_path, value)
        except TomlEditError as exc:
            raise ConfigIOError(
                f"could not edit TOML config {target}: {exc}",
                [diag(WRITE_ERROR, str(exc), key=key, layer=layer, origin=str(target))],
            ) from None
    # Verify the edit produced valid TOML before touching disk.
    try:
        parse_toml(new_text)
    except TomlParseError as exc:
        raise ConfigIOError(
            f"refusing to write invalid TOML to {target}: {exc.message}",
            [diag(WRITE_ERROR, exc.message, key=key, layer=layer, origin=str(target))],
        ) from None
    atomic_write_text(target, new_text)
    return new_text


def _parse_json_for_edit(document: ConfigDocument) -> dict[str, Any]:
    if not document.exists or not document.raw_text.strip():
        return {}
    try:
        parsed = json.loads(document.raw_text)
    except json.JSONDecodeError as exc:
        raise ConfigParseError(
            f"invalid JSON in {document.path}: {exc.msg}",
            [document.parse_error or diag(PARSE_ERROR, f"invalid JSON: {exc.msg}")],
        ) from None
    if not isinstance(parsed, dict):
        raise ConfigParseError(
            f"JSON config root must be an object: {document.path}",
            [diag(PARSE_ERROR, "config root must be a JSON object")],
        )
    return parsed


def unset_key_in_file(
    path: "str | os.PathLike[str]",
    *,
    key: str,
    schema: ConfigSchema,
    layer: str = "user",
    fmt: Optional[str] = None,
    profile: Optional[str] = None,
) -> tuple[bool, str]:
    """Remove one key from a config file.  Returns ``(removed, text)``."""

    target = Path(path).expanduser()
    resolved_fmt = infer_format(target, fmt)
    if profile is not None and key == schema.profile_key:
        raise ConfigValidationError(
            "the 'profile' key is not stored inside profile tables",
            [diag(PROFILE_ERROR, "cannot unset 'profile' inside a profile table", key=key)],
        )

    existing = read_config_document(target, layer=layer, schema=schema, format_hint=resolved_fmt)
    _validate_existing_or_raise(existing)
    if not existing.exists:
        return False, ""

    if resolved_fmt == "json":
        root = _parse_json_for_edit(existing)
        full_path = _full_toml_path(key, profile)
        parent = _json_parent(root, full_path, create=False)
        if parent is None or full_path[-1] not in parent:
            return False, existing.raw_text
        del parent[full_path[-1]]
        # Prune empty parent tables (section/profile) without touching siblings.
        node: Any = root
        trail: list[tuple[dict[str, Any], str]] = []
        ok = True
        for part in full_path[:-1]:
            if not isinstance(node, dict) or part not in node:
                ok = False
                break
            trail.append((node, part))
            node = node[part]
        if ok:
            for parent_obj, child_key in reversed(trail):
                child = parent_obj.get(child_key)
                if isinstance(child, dict) and not child:
                    del parent_obj[child_key]
                else:
                    break
        text = json.dumps(root, indent=2, ensure_ascii=False) + "\n"
        atomic_write_text(target, text)
        return True, text

    raw_text = existing.raw_text
    full_path = _full_toml_path(key, profile)
    try:
        new_text, removed = toml_unset_value(raw_text, full_path)
    except TomlEditError as exc:
        raise ConfigIOError(
            f"could not edit TOML config {target}: {exc}",
            [diag(WRITE_ERROR, str(exc), key=key, layer=layer, origin=str(target))],
        ) from None
    if not removed:
        return False, raw_text
    try:
        parse_toml(new_text)
    except TomlParseError as exc:
        raise ConfigIOError(
            f"refusing to write invalid TOML to {target}: {exc.message}",
            [diag(WRITE_ERROR, exc.message, key=key, layer=layer, origin=str(target))],
        ) from None
    atomic_write_text(target, new_text)
    return True, new_text


def apply_key_changes(
    path: "str | os.PathLike[str]",
    *,
    schema: ConfigSchema,
    sets: Mapping[str, Any],
    unsets: Sequence[str] = (),
    fmt: Optional[str] = None,
    profile: Optional[str] = None,
    layer: str = "user",
) -> str:
    """Apply a batch of set/unset operations in one atomic file write.

    Used by the TUI editor so a multi-key save either lands completely or not
    at all.  TOML comments are preserved across all edits.
    """

    target = Path(path).expanduser()
    resolved_fmt = infer_format(target, fmt)
    target_profile = None
    if profile is not None:
        target_profile = schema.get(schema.profile_key).coerce(profile)
    existing = read_config_document(target, layer=layer, schema=schema, format_hint=resolved_fmt)
    _validate_existing_or_raise(existing)
    if existing.exists and existing.diagnostics:
        structural = [d for d in existing.diagnostics if d.severity == "error"]
        if structural:
            raise ConfigValidationError("existing config has structural errors", structural)

    normalized_sets: dict[str, Any] = {}
    for raw_key, raw_value in sets.items():
        key = schema.normalize_key(raw_key)
        schema.ensure_key(key)
        if target_profile is not None and key == schema.profile_key:
            raise ConfigValidationError(
                "the 'profile' key cannot be overridden inside a profile",
                [diag(PROFILE_ERROR, "the 'profile' key cannot be set inside a profile table", key=key)],
            )
        normalized_sets[key] = schema.get(key).coerce(raw_value)

    normalized_unsets: list[str] = []
    for raw_key in unsets:
        key = schema.normalize_key(raw_key)
        schema.ensure_key(key)
        if target_profile is not None and key == schema.profile_key:
            raise ConfigValidationError(
                "the 'profile' key is not stored inside profile tables",
                [diag(PROFILE_ERROR, "cannot unset 'profile' inside a profile table", key=key)],
            )
        if key not in normalized_unsets:
            normalized_unsets.append(key)

    if resolved_fmt == "json":
        root = _parse_json_for_edit(existing)
        for key in normalized_unsets:
            full_path = _full_toml_path(key, target_profile)
            parent = _json_parent(root, full_path, create=False)
            if parent is not None and full_path[-1] in parent:
                del parent[full_path[-1]]
            _prune_json_path(root, full_path[:-1])
        for key, value in normalized_sets.items():
            full_path = _full_toml_path(key, target_profile)
            parent = _json_parent(root, full_path, create=True)
            assert parent is not None
            parent[full_path[-1]] = value
        text = json.dumps(root, indent=2, ensure_ascii=False) + "\n"
        atomic_write_text(target, text)
        return text

    text = existing.raw_text if existing.exists else ""
    try:
        for key in normalized_unsets:
            full_path = _full_toml_path(key, target_profile)
            text, _removed = toml_unset_value(text, full_path)
        for key, value in normalized_sets.items():
            full_path = _full_toml_path(key, target_profile)
            if value is None:
                text, _removed = toml_unset_value(text, full_path)
            else:
                text = toml_set_value(text, full_path, value)
    except TomlEditError as exc:
        raise ConfigIOError(
            f"could not edit TOML config {target}: {exc}",
            [diag(WRITE_ERROR, str(exc), layer=layer, origin=str(target))],
        ) from None
    try:
        parse_toml(text)
    except TomlParseError as exc:
        raise ConfigIOError(
            f"refusing to write invalid TOML to {target}: {exc.message}",
            [diag(WRITE_ERROR, exc.message, layer=layer, origin=str(target))],
        ) from None
    atomic_write_text(target, text)
    return text


def _prune_json_path(root: dict[str, Any], parent_parts: Sequence[str]) -> None:
    """Remove empty tables along ``parent_parts`` after a deletion."""

    if not parent_parts:
        return
    chain: list[tuple[dict[str, Any], str]] = []
    node: Any = root
    for part in parent_parts:
        if not isinstance(node, dict) or part not in node:
            return
        chain.append((node, part))
        node = node[part]
    for parent_obj, child_key in reversed(chain):
        child = parent_obj.get(child_key)
        if isinstance(child, dict) and not child:
            del parent_obj[child_key]
        else:
            break


__all__ = [
    "ConfigDocument",
    "apply_key_changes",
    "atomic_write_text",
    "flatten_parsed_config",
    "parse_document_text",
    "read_config_document",
    "render_document",
    "render_json_document",
    "render_toml_document",
    "save_config_document",
    "set_key_in_file",
    "unset_key_in_file",
]
