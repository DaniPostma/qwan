"""qwan.json viewer/editor summary and tolerant config loading.

The project home view treats ``qwan.json`` as the canonical project settings
file (matching ``schema/qwan.schema.json``) and falls back to legacy
``qwan.toml`` for projects created before the JSON schema landed.  Parsing is
offline and dependency-free; schema validation is best-effort and only
reports errors for keys that are actually present, so missing optional values
never fabricate issues.
"""

from __future__ import annotations

import copy
import json
import math
import os
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping, Optional, Sequence

from .models import (
    DEFAULT_PROJECT_CONFIG,
    LEGACY_PROJECT_CONFIG,
    ConfigFieldSummary,
    ConfigSummary,
)


try:  # Python 3.11+
    import tomllib as _tomllib  # type: ignore
except Exception:  # pragma: no cover - Python 3.10 fallback
    _tomllib = None


class ConfigEditError(Exception):
    """Raised when a qwan.json edit cannot be parsed or written safely."""


_DOTTED_KEY_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_-]*(\.[A-Za-z0-9_][A-Za-z0-9_-]*)*$")


def _json_kind(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, Mapping):
        return "object"
    return type(value).__name__


def parse_literal(raw: str, *, allow_bare_string: bool = True) -> Any:
    """Parse a user-entered value as a JSON literal (or bare string)."""

    text = str(raw).strip()
    if not text:
        if allow_bare_string:
            return ""
        raise ConfigEditError("empty value")
    try:
        return json.loads(text)
    except (ValueError, TypeError) as exc:
        if allow_bare_string:
            return text
        raise ConfigEditError(f"invalid JSON value: {exc}") from exc


def format_value(value: Any, *, max_length: int = 96) -> str:
    """Render any JSON-compatible value for one-line display."""

    if isinstance(value, str):
        text = value
    else:
        try:
            text = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
        except (TypeError, ValueError):
            text = str(value)
    text = text.replace("\n", "\\n")
    if max_length > 3 and len(text) > max_length:
        return text[: max_length - 3] + "..."
    return text


def _flatten_leaves(data: Any, prefix: str = "") -> list[tuple[str, Any]]:
    leaves: list[tuple[str, Any]] = []
    if not isinstance(data, Mapping):
        return leaves
    for raw_key, value in data.items():
        key = str(raw_key)
        full = f"{prefix}.{key}" if prefix else key
        if isinstance(value, Mapping):
            if not value:
                leaves.append((full, {}))
            else:
                leaves.extend(_flatten_leaves(value, full))
        else:
            leaves.append((full, value))
    return leaves


def schema_path_candidates(root: Optional[Path] = None) -> list[Path]:
    candidates: list[Path] = []
    env_path = os.environ.get("QWAN_SETTINGS_SCHEMA") or os.environ.get("QWAN_SCHEMA")
    if env_path:
        candidates.append(Path(env_path).expanduser())
    if root is not None:
        candidates.append(Path(root) / "schema" / "qwan.schema.json")
        candidates.append(Path(root) / "qwan.schema.json")
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidates.append(parent / "schema" / "qwan.schema.json")
        if parent.name == "cli" or (parent / "VERSION").is_file():
            candidates.append(parent / "schema" / "qwan.schema.json")
    candidates.append(Path.cwd() / "schema" / "qwan.schema.json")
    seen: set[str] = set()
    unique: list[Path] = []
    for item in candidates:
        key = str(item)
        if key not in seen:
            seen.add(key)
            unique.append(item)
    return unique


def load_settings_schema(root: Optional[Path] = None) -> tuple[Optional[dict[str, Any]], str]:
    """Load the project settings JSON schema if it is available locally."""

    for candidate in schema_path_candidates(root):
        try:
            if candidate.is_file():
                raw = json.loads(candidate.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    return raw, str(candidate)
        except (OSError, ValueError):
            continue
    return None, ""


def _schema_lookup(schema: Mapping[str, Any], dotted_key: str) -> Optional[Mapping[str, Any]]:
    node: Any = schema
    for part in dotted_key.split("."):
        if not isinstance(node, Mapping):
            return None
        props = node.get("properties")
        if isinstance(props, Mapping) and part in props:
            node = props[part]
        else:
            return None
    return node if isinstance(node, Mapping) else None


def _type_matches(value: Any, expected: str) -> bool:
    if expected == "object":
        return isinstance(value, Mapping)
    if expected == "array":
        return isinstance(value, list)
    if expected == "string":
        return isinstance(value, str)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))
    if expected == "null":
        return value is None
    return True


def _validate_node(
    schema: Mapping[str, Any],
    value: Any,
    path: str,
    errors: list[str],
    *,
    limit: int = 80,
) -> None:
    if len(errors) >= limit:
        return
    raw_type = schema.get("type")
    expected_types: list[str]
    if isinstance(raw_type, str):
        expected_types = [raw_type]
    elif isinstance(raw_type, list):
        expected_types = [str(item) for item in raw_type]
    else:
        expected_types = []
    if expected_types and not any(_type_matches(value, item) for item in expected_types):
        joined = "/".join(expected_types)
        errors.append(f"{path}: expected {joined}, got {_json_kind(value)}")
        return
    enum = schema.get("enum")
    if isinstance(enum, list) and enum and value not in enum:
        allowed = ", ".join(repr(item) for item in enum[:8])
        if len(enum) > 8:
            allowed += ", ..."
        errors.append(f"{path}: value {value!r} is not one of [{allowed}]")
        return
    if isinstance(value, str):
        min_length = schema.get("minLength")
        max_length = schema.get("maxLength")
        if isinstance(min_length, int) and len(value) < min_length:
            errors.append(f"{path}: string shorter than {min_length}")
        if isinstance(max_length, int) and len(value) > max_length:
            errors.append(f"{path}: string longer than {max_length}")
        pattern = schema.get("pattern")
        if isinstance(pattern, str):
            try:
                if re.search(pattern, value) is None:
                    errors.append(f"{path}: does not match pattern {pattern!r}")
            except re.error:
                pass
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        minimum = schema.get("minimum")
        maximum = schema.get("maximum")
        exclusive_min = schema.get("exclusiveMinimum")
        exclusive_max = schema.get("exclusiveMaximum")
        if isinstance(minimum, (int, float)) and value < minimum:
            errors.append(f"{path}: below minimum {minimum}")
        if isinstance(maximum, (int, float)) and value > maximum:
            errors.append(f"{path}: above maximum {maximum}")
        if isinstance(exclusive_min, (int, float)) and value <= exclusive_min:
            errors.append(f"{path}: must be greater than {exclusive_min}")
        if isinstance(exclusive_max, (int, float)) and value >= exclusive_max:
            errors.append(f"{path}: must be less than {exclusive_max}")
    if isinstance(value, list):
        min_items = schema.get("minItems")
        max_items = schema.get("maxItems")
        if isinstance(min_items, int) and len(value) < min_items:
            errors.append(f"{path}: fewer than {min_items} items")
        if isinstance(max_items, int) and len(value) > max_items:
            errors.append(f"{path}: more than {max_items} items")
        item_schema = schema.get("items")
        if isinstance(item_schema, Mapping):
            for index, item in enumerate(value):
                if len(errors) >= limit:
                    break
                _validate_node(item_schema, item, f"{path}[{index}]", errors, limit=limit)
    if isinstance(value, Mapping):
        props = schema.get("properties")
        additional = schema.get("additionalProperties", True)
        if isinstance(props, Mapping):
            for raw_key, child in value.items():
                if len(errors) >= limit:
                    break
                key = str(raw_key)
                child_path = f"{path}.{key}" if path else key
                child_schema = props.get(key)
                if isinstance(child_schema, Mapping):
                    _validate_node(child_schema, child, child_path, errors, limit=limit)
                elif additional is False:
                    errors.append(f"{child_path}: unknown key for this schema")
                elif isinstance(additional, Mapping):
                    _validate_node(additional, child, child_path, errors, limit=limit)
        elif additional is False and value:
            errors.append(f"{path}: object not allowed here")


def validate_against_schema(
    data: Mapping[str, Any],
    schema: Optional[Mapping[str, Any]],
) -> list[str]:
    errors: list[str] = []
    if schema is None or not isinstance(data, Mapping):
        return errors
    _validate_node(schema, data, "", errors)
    return errors


# ---------------------------------------------------------------------------
# Restricted TOML reader used for legacy qwan.toml summaries on Python 3.10
# ---------------------------------------------------------------------------


def _strip_toml_comment(line: str) -> str:
    in_single = False
    in_double = False
    escaped = False
    for index, char in enumerate(line):
        if escaped:
            escaped = False
            continue
        if char == "\\" and in_double:
            escaped = True
            continue
        if char == '"' and not in_single:
            in_double = not in_double
        elif char == "'" and not in_double:
            in_single = not in_single
        elif char == "#" and not in_single and not in_double:
            return line[:index]
    return line


def _split_top_level(text: str, delimiter: str = ",") -> list[str]:
    parts: list[str] = []
    current: list[str] = []
    depth = 0
    in_single = False
    in_double = False
    escaped = False
    for char in text:
        if escaped:
            current.append(char)
            escaped = False
            continue
        if char == "\\" and in_double:
            current.append(char)
            escaped = True
            continue
        if char == '"' and not in_single:
            in_double = not in_double
            current.append(char)
            continue
        if char == "'" and not in_double:
            in_single = not in_single
            current.append(char)
            continue
        if not in_single and not in_double:
            if char in "[{(":
                depth += 1
            elif char in "]})":
                depth = max(0, depth - 1)
            elif char == delimiter and depth == 0:
                parts.append("".join(current).strip())
                current = []
                continue
        current.append(char)
    tail = "".join(current).strip()
    if tail:
        parts.append(tail)
    return parts


def _parse_toml_value(text: str) -> Any:
    value = text.strip()
    if not value:
        return ""
    if value in ("true", "false"):
        return value == "true"
    if value[0:1] in ('"', "'"):
        if value[0] == '"' and value.endswith('"'):
            try:
                return json.loads(value)
            except ValueError:
                return value[1:-1]
        if value[0] == "'" and value.endswith("'"):
            return value[1:-1]
    if value.startswith("[") and value.endswith("]"):
        inner = value[1:-1].strip()
        if not inner:
            return []
        return [_parse_toml_value(part) for part in _split_top_level(inner)]
    if value.startswith("{") and value.endswith("}"):
        inner = value[1:-1].strip()
        result: dict[str, Any] = {}
        if not inner:
            return result
        for part in _split_top_level(inner):
            if "=" not in part:
                continue
            key, raw = part.split("=", 1)
            result[key.strip().strip('"').strip("'")] = _parse_toml_value(raw)
        return result
    try:
        if any(char in value for char in (".", "e", "E")):
            return float(value)
        return int(value)
    except ValueError:
        return value


def parse_toml_fallback(text: str) -> dict[str, Any]:
    """Parse the subset of TOML used by QWAN project files."""

    root: dict[str, Any] = {}
    current: dict[str, Any] = root
    for lineno, raw_line in enumerate(text.splitlines(), start=1):
        line = _strip_toml_comment(raw_line).strip()
        if not line:
            continue
        if line.startswith("[[") and line.endswith("]]"):
            # Array-of-tables is not part of the QWAN project config grammar.
            continue
        if line.startswith("[") and line.endswith("]"):
            table_path = line[1:-1].strip()
            if not table_path:
                continue
            node = root
            for part in table_path.split("."):
                key = part.strip().strip('"').strip("'")
                if not key:
                    continue
                existing = node.get(key)
                if not isinstance(existing, dict):
                    existing = {}
                    node[key] = existing
                node = existing
            current = node
            continue
        if "=" not in line:
            continue
        key_text, raw_value = line.split("=", 1)
        key = key_text.strip().strip('"').strip("'")
        if not key:
            continue
        try:
            current[key] = _parse_toml_value(raw_value)
        except Exception:
            current[key] = raw_value.strip()
    return root


def _parse_toml_document(text: str) -> tuple[Optional[dict[str, Any]], str]:
    if _tomllib is not None:
        try:
            parsed = _tomllib.loads(text)
            if isinstance(parsed, dict):
                return parsed, ""
            return None, "TOML document root must be a table"
        except Exception as exc:
            return None, f"invalid TOML: {exc}"
    try:
        parsed = parse_toml_fallback(text)
    except Exception as exc:  # pragma: no cover - defensive
        return None, f"invalid TOML: {exc}"
    return parsed, ""


# ---------------------------------------------------------------------------
# Document and summary
# ---------------------------------------------------------------------------


@dataclass
class QwanJsonDocument:
    """Mutable in-memory view of a qwan.json file with atomic save."""

    path: Path
    data: dict[str, Any] = field(default_factory=dict)
    exists: bool = False
    format: str = "json"
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    schema: Optional[dict[str, Any]] = None
    schema_path: str = ""
    dirty: bool = False

    @classmethod
    def load(
        cls,
        path: str | os.PathLike[str],
        *,
        schema: Optional[dict[str, Any]] = None,
        root: Optional[Path] = None,
    ) -> "QwanJsonDocument":
        config_path = Path(path).expanduser()
        doc = cls(
            path=config_path,
            data={},
            exists=False,
            format="json",
            schema=schema,
        )
        if doc.schema is None:
            doc.schema, doc.schema_path = load_settings_schema(root)
        try:
            if not config_path.exists():
                return doc
            if not config_path.is_file():
                doc.errors.append(f"config path is not a file: {config_path}")
                return doc
            doc.exists = True
            text = config_path.read_text(encoding="utf-8")
        except OSError as exc:
            doc.errors.append(f"cannot read {config_path}: {exc}")
            doc.exists = True
            return doc
        if config_path.suffix.lower() == ".toml":
            doc.format = "toml"
            parsed, error = _parse_toml_document(text)
            if error:
                doc.errors.append(error)
                return doc
            doc.data = parsed or {}
            doc.warnings.append("legacy qwan.toml loaded; qwan.json is the canonical settings file")
            return doc
        try:
            parsed_json = json.loads(text) if text.strip() else {}
        except ValueError as exc:
            doc.errors.append(f"invalid JSON: {exc}")
            return doc
        if not isinstance(parsed_json, dict):
            doc.errors.append("qwan.json root must be a JSON object")
            return doc
        doc.data = parsed_json
        return doc

    @classmethod
    def for_root(
        cls,
        root: str | os.PathLike[str],
        *,
        schema: Optional[dict[str, Any]] = None,
    ) -> "QwanJsonDocument":
        root_path = Path(root).expanduser()
        json_path = root_path / DEFAULT_PROJECT_CONFIG
        toml_path = root_path / LEGACY_PROJECT_CONFIG
        if json_path.exists() or not toml_path.exists():
            return cls.load(json_path, schema=schema, root=root_path)
        return cls.load(toml_path, schema=schema, root=root_path)

    @property
    def editable(self) -> bool:
        return self.format == "json"

    @property
    def valid(self) -> bool:
        return not self.errors and self.validate() == []

    def validate(self) -> list[str]:
        problems: list[str] = []
        if self.errors:
            problems.extend(self.errors)
        if self.format == "json":
            problems.extend(validate_against_schema(self.data, self.schema))
        return problems

    def get(self, dotted_key: str, default: Any = None) -> Any:
        current: Any = self.data
        for part in dotted_key.split("."):
            if not isinstance(current, Mapping) or part not in current:
                return default
            current = current[part]
        return current

    def set(self, dotted_key: str, value: Any) -> Any:
        key = dotted_key.strip()
        if not key or not _DOTTED_KEY_RE.match(key):
            raise ConfigEditError(f"invalid settings key: {dotted_key!r}")
        parts = key.split(".")
        current: dict[str, Any] = self.data
        for part in parts[:-1]:
            existing = current.get(part)
            if existing is None:
                existing = {}
                current[part] = existing
            if not isinstance(existing, dict):
                raise ConfigEditError(
                    f"cannot set {key}: {part!r} is a {_json_kind(existing)}, not an object"
                )
            current = existing
        old = current.get(parts[-1])
        current[parts[-1]] = value
        self.dirty = True
        return old

    def unset(self, dotted_key: str) -> Any:
        key = dotted_key.strip()
        if not key or not _DOTTED_KEY_RE.match(key):
            raise ConfigEditError(f"invalid settings key: {dotted_key!r}")
        parts = key.split(".")
        chain: list[tuple[dict[str, Any], str]] = []
        current: Any = self.data
        for part in parts[:-1]:
            if not isinstance(current, Mapping) or part not in current:
                return None
            chain.append((current, part))  # type: ignore[arg-type]
            current = current[part]
        if not isinstance(current, dict) or parts[-1] not in current:
            return None
        old = current.pop(parts[-1])
        # Prune now-empty intermediate objects while walking back up.
        for parent, name in reversed(chain):
            child = parent.get(name)
            if isinstance(child, dict) and not child:
                parent.pop(name, None)
            else:
                break
        self.dirty = True
        return old

    def set_from_raw(self, dotted_key: str, raw_value: str) -> Any:
        value = parse_literal(raw_value, allow_bare_string=True)
        return self.set(dotted_key, value)

    def dumps(self) -> str:
        return json.dumps(self.data, indent=2, ensure_ascii=False, sort_keys=False) + "\n"

    def save(self, *, create: bool = True) -> Path:
        if self.format != "json":
            raise ConfigEditError("only qwan.json can be saved by the project editor")
        if not create and not self.exists:
            raise ConfigEditError(f"config file does not exist: {self.path}")
        parent = self.path.parent
        parent.mkdir(parents=True, exist_ok=True)
        text = self.dumps()
        previous_mode: Optional[int] = None
        try:
            if self.path.exists():
                previous_mode = self.path.stat().st_mode & 0o777
        except OSError:
            previous_mode = None
        fd, temp_name = tempfile.mkstemp(
            prefix=f".{self.path.name}.",
            suffix=".tmp",
            dir=str(parent),
        )
        temp_path = Path(temp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(text)
                handle.flush()
                try:
                    os.fsync(handle.fileno())
                except OSError:
                    pass
            if previous_mode is not None:
                try:
                    os.chmod(temp_path, previous_mode)
                except OSError:
                    pass
            os.replace(temp_path, self.path)
        except Exception:
            try:
                temp_path.unlink()
            except OSError:
                pass
            raise
        self.exists = True
        self.dirty = False
        self.errors = []
        return self.path

    def summary(self) -> ConfigSummary:
        problems = list(self.errors)
        schema_errors: list[str] = []
        if self.format == "json":
            schema_errors = validate_against_schema(self.data, self.schema)
            problems.extend(schema_errors)
        schema_checked = bool(self.format == "json" and self.schema is not None)
        leaf_pairs = _flatten_leaves(self.data)
        section_counts: dict[str, int] = {}
        fields: list[ConfigFieldSummary] = []
        for key, value in sorted(leaf_pairs, key=lambda item: item[0]):
            section = key.split(".", 1)[0]
            section_counts[section] = section_counts.get(section, 0) + 1
            node = _schema_lookup(self.schema, key) if (self.schema and self.format == "json") else None
            description = str(node.get("description", "")) if node else ""
            has_default = bool(node and "default" in node)
            default = copy.deepcopy(node.get("default")) if has_default and node else None
            fields.append(
                ConfigFieldSummary(
                    key=key,
                    value=value,
                    kind=_json_kind(value),
                    section=section,
                    description=description,
                    default=default,
                    has_default=has_default,
                    is_modified=bool(has_default and value != default),
                )
            )
        identity = self.data.get("project") if isinstance(self.data.get("project"), Mapping) else {}
        identity_block = identity.get("identity") if isinstance(identity.get("identity"), Mapping) else {}
        workspace = identity.get("workspace") if isinstance(identity.get("workspace"), Mapping) else {}
        behavior = identity.get("behavior") if isinstance(identity.get("behavior"), Mapping) else {}
        name = (
            identity_block.get("name")
            if isinstance(identity_block, Mapping)
            else None
        )
        if not name and isinstance(identity, Mapping):
            name = identity.get("name")
        slug = identity_block.get("slug") if isinstance(identity_block, Mapping) else None
        if not slug and isinstance(identity, Mapping):
            slug = identity.get("slug") or workspace.get("root")
        description = identity_block.get("description") if isinstance(identity_block, Mapping) else None
        if not description and isinstance(identity, Mapping):
            description = identity.get("description")
        schema_version = identity_block.get("schema_version") if isinstance(identity_block, Mapping) else None
        if not schema_version and isinstance(self.data.get("schema_version"), (str, int, float)):
            schema_version = self.data.get("schema_version")
        project_version = None
        lineage = identity.get("lineage") if isinstance(identity, Mapping) else None
        if isinstance(lineage, Mapping):
            project_version = lineage.get("revision")
        if project_version is None and isinstance(identity.get("version") if isinstance(identity, Mapping) else None, (str, int, float)):
            project_version = identity.get("version")
        profile = behavior.get("default_profile") if isinstance(behavior, Mapping) else None
        if profile is None and isinstance(self.data.get("defaults"), Mapping):
            profile = self.data["defaults"].get("profile") or self.data["defaults"].get("default_profile")
        sections = tuple(sorted(str(key) for key in self.data.keys()))
        errors_tuple = tuple(dict.fromkeys(problems))
        warnings = list(self.warnings)
        error_text = errors_tuple[0] if errors_tuple else ""
        return ConfigSummary(
            path=str(self.path),
            exists=self.exists,
            format=self.format,
            valid=not errors_tuple,
            error=error_text,
            errors=errors_tuple,
            warnings=tuple(warnings),
            sections=sections,
            section_counts=section_counts,
            name=str(name or ""),
            slug=str(slug or ""),
            description=str(description or ""),
            schema_version=str(schema_version or ""),
            project_version=str(project_version or ""),
            profile=str(profile or ""),
            populated_count=len(leaf_pairs),
            fields=tuple(fields),
            data=copy.deepcopy(self.data),
            editable=self.editable,
            schema_checked=schema_checked,
            dirty=self.dirty,
        )


def load_project_config(
    root: str | os.PathLike[str],
    *,
    path: Optional[str | os.PathLike[str]] = None,
    schema: Optional[dict[str, Any]] = None,
) -> tuple[QwanJsonDocument, ConfigSummary]:
    """Load project config and return both the editor document and summary."""

    if path is not None:
        document = QwanJsonDocument.load(path, schema=schema, root=Path(root))
    else:
        document = QwanJsonDocument.for_root(root, schema=schema)
    return document, document.summary()


def dependency_values(summary: ConfigSummary) -> dict[str, str]:
    """Extract path-like settings used by project discovery."""

    data = summary.data

    def _get(*path: str, default: str = "") -> str:
        node: Any = data
        for part in path:
            if not isinstance(node, Mapping):
                return default
            node = node.get(part)
        return str(node) if node not in (None, "") else default

    return {
        "models_dir": _get("project", "workspace", "models_dir", default="models"),
        "artifacts_dir": _get("project", "workspace", "artifacts_dir", default="compiled"),
        "data_dir": _get("project", "workspace", "data_dir", default="data"),
        "dataset_path": _get("training", "data", "dataset_path", default="data"),
        "adapters_dir": _get("adapters", "registry", "registry_path", default="adapters"),
        "trace_dir": _get("reasoning_latent", "traces", "output_dir", default=""),
        "spec": _get("project", "spec", default=""),
        "compile_out": _get("compile", "out", default=""),
    }


def apply_config_edit(
    root: str | os.PathLike[str],
    key: str,
    raw_value: str,
    *,
    unset: bool = False,
    save: bool = True,
) -> tuple[QwanJsonDocument, ConfigSummary]:
    """Apply one edit to ``<root>/qwan.json`` atomically and return the result."""

    root_path = Path(root).expanduser()
    document = QwanJsonDocument.load(root_path / DEFAULT_PROJECT_CONFIG, root=root_path)
    if document.errors:
        raise ConfigEditError("; ".join(document.errors))
    if unset:
        document.unset(key)
    else:
        document.set_from_raw(key, raw_value)
    if save:
        document.save(create=True)
    return document, document.summary()


__all__ = [
    "ConfigEditError",
    "QwanJsonDocument",
    "apply_config_edit",
    "dependency_values",
    "format_value",
    "load_project_config",
    "load_settings_schema",
    "parse_literal",
    "parse_toml_fallback",
    "schema_path_candidates",
    "validate_against_schema",
]
