"""Knob schema model for the QWAN Studio settings view.

Loads ``schema/qwan.schema.json`` (including any chunk files discovered next to
it), exposes a searchable/navigable index of sections, groups and knobs, and
implements coercion/validation for every JSON-schema type used by the schema.

The module has no third-party dependencies and never requires Textual or Rich.
"""

from __future__ import annotations

import copy
import json
import math
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping, Optional, Sequence


class KnobError(Exception):
    """Base error raised by the knob schema layer."""


class KnobValidationError(KnobError):
    """Raised when a value cannot be coerced or validated for a knob."""

    def __init__(self, key: str, message: str) -> None:
        super().__init__(f"{key}: {message}")
        self.key = key
        self.message = message


class KnobNotFoundError(KnobError, KeyError):
    """Raised when a knob, section or group is not present in the schema."""


def humanize_name(name: str) -> str:
    """Turn a snake_case or kebab-case identifier into a display label."""

    text = str(name).replace("-", "_")
    words = [part for part in text.split("_") if part]
    if not words:
        return str(name)
    out: list[str] = []
    for word in words:
        if word.isupper() and len(word) <= 4:
            out.append(word)
        else:
            out.append(word[:1].upper() + word[1:])
    return " ".join(out)


def _as_tuple(value: Any) -> tuple[Any, ...]:
    if value is None:
        return ()
    if isinstance(value, (list, tuple)):
        return tuple(value)
    return (value,)


def _format_number(value: Any) -> str:
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if math.isfinite(value) and value.is_integer():
            return str(int(value))
        return f"{value:g}"
    return str(value)


def _json_safe(value: Any) -> Any:
    if isinstance(value, tuple):
        return [_json_safe(item) for item in value]
    if isinstance(value, list):
        return [_json_safe(item) for item in value]
    if isinstance(value, Mapping):
        return {str(k): _json_safe(v) for k, v in value.items()}
    return value


@dataclass(frozen=True)
class Knob:
    """One leaf setting (knob) described by the project schema."""

    key: str
    section: str
    group: str
    name: str
    label: str
    description: str
    type: str
    default: Any
    enum: tuple[Any, ...] = ()
    minimum: Optional[float] = None
    maximum: Optional[float] = None
    min_length: Optional[int] = None
    max_length: Optional[int] = None
    min_items: Optional[int] = None
    max_items: Optional[int] = None
    pattern: Optional[str] = None
    example: Any = None
    tags: tuple[str, ...] = ()
    item_type: str = "string"
    raw: Mapping[str, Any] = field(default_factory=dict, compare=False, repr=False)

    # -- metadata --------------------------------------------------------
    @property
    def path(self) -> str:
        return self.key

    @property
    def is_enum(self) -> bool:
        return bool(self.enum)

    @property
    def is_boolean(self) -> bool:
        return self.type == "boolean"

    @property
    def is_numeric(self) -> bool:
        return self.type in ("integer", "number")

    @property
    def is_array(self) -> bool:
        return self.type == "array"

    @property
    def is_object(self) -> bool:
        return self.type == "object"

    @property
    def short_label(self) -> str:
        return self.label

    def choice_label(self, value: Any) -> str:
        if isinstance(value, bool):
            return "on" if value else "off"
        return str(value)

    def format_value(self, value: Any) -> str:
        if self.is_boolean:
            return "on" if bool(value) else "off"
        if self.is_array or self.is_object:
            try:
                return json.dumps(_json_safe(value), ensure_ascii=False, sort_keys=True)
            except (TypeError, ValueError):
                return str(value)
        if isinstance(value, float):
            return _format_number(value)
        if value is None:
            return ""
        return str(value)

    def value_hint(self) -> str:
        parts: list[str] = []
        if self.enum:
            if all(isinstance(item, bool) for item in self.enum):
                parts.append("on/off")
            else:
                shown = ", ".join(str(item) for item in self.enum[:8])
                if len(self.enum) > 8:
                    shown += f", … ({len(self.enum)} options)"
                parts.append(f"one of: {shown}")
        if self.minimum is not None and self.maximum is not None:
            parts.append(f"range {_format_number(self.minimum)}–{_format_number(self.maximum)}")
        elif self.minimum is not None:
            parts.append(f"min {_format_number(self.minimum)}")
        elif self.maximum is not None:
            parts.append(f"max {_format_number(self.maximum)}")
        if self.min_length is not None and self.max_length is not None:
            parts.append(f"length {self.min_length}–{self.max_length}")
        elif self.min_length is not None:
            parts.append(f"min length {self.min_length}")
        elif self.max_length is not None:
            parts.append(f"max length {self.max_length}")
        if self.min_items is not None or self.max_items is not None:
            lo = 0 if self.min_items is None else self.min_items
            hi = "∞" if self.max_items is None else self.max_items
            parts.append(f"items {lo}–{hi}")
        if self.pattern:
            parts.append(f"pattern {self.pattern}")
        if self.is_array:
            parts.append(f"list of {self.item_type}")
        if self.is_object:
            parts.append("JSON object")
        return " · ".join(parts)

    def describe(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "key": self.key,
            "section": self.section,
            "group": self.group,
            "name": self.name,
            "label": self.label,
            "description": self.description,
            "type": self.type,
            "default": _json_safe(self.default),
            "enum": _json_safe(self.enum),
            "tags": list(self.tags),
            "example": _json_safe(self.example),
        }
        for attr in (
            "minimum",
            "maximum",
            "min_length",
            "max_length",
            "min_items",
            "max_items",
            "pattern",
        ):
            value = getattr(self, attr)
            if value is not None:
                data[attr] = value
        if self.is_array:
            data["item_type"] = self.item_type
        return data

    # -- coercion / validation ------------------------------------------
    def coerce(self, raw: Any) -> Any:
        """Validate *raw* and return the canonical typed value."""

        try:
            value = self._coerce_type(raw)
        except KnobValidationError:
            raise
        except Exception as exc:  # noqa: BLE001 - normalize as validation error
            raise KnobValidationError(self.key, str(exc)) from None
        if self.enum:
            if not self._matches_enum(value):
                allowed = ", ".join(
                    ("true" if item is True else "false" if item is False else str(item))
                    for item in self.enum
                )
                raise KnobValidationError(self.key, f"expected one of: {allowed}")
        if self.minimum is not None and value < self.minimum:
            raise KnobValidationError(
                self.key, f"must be >= {_format_number(self.minimum)}"
            )
        if self.maximum is not None and value > self.maximum:
            raise KnobValidationError(
                self.key, f"must be <= {_format_number(self.maximum)}"
            )
        return value

    def parse_text(self, text: str) -> Any:
        return self.coerce(text)

    def _matches_enum(self, value: Any) -> bool:
        for item in self.enum:
            if isinstance(item, bool) or isinstance(value, bool):
                if isinstance(item, bool) and isinstance(value, bool) and item == value:
                    return True
                continue
            if item == value:
                return True
        # Tolerant case-insensitive match for string enums.
        if isinstance(value, str):
            folded = value.casefold()
            matches = [
                item
                for item in self.enum
                if isinstance(item, str) and item.casefold() == folded
            ]
            if len(matches) == 1:
                return True
        return False

    def _coerce_type(self, raw: Any) -> Any:
        if self.type == "boolean":
            return _coerce_bool(self.key, raw)
        if self.type == "integer":
            value = _coerce_number(self.key, raw, integer=True)
            return int(value)
        if self.type == "number":
            return _coerce_number(self.key, raw, integer=False)
        if self.type == "string":
            if isinstance(raw, str):
                value = raw
            elif isinstance(raw, (int, float)) and not isinstance(raw, bool):
                value = str(raw)
            else:
                raise KnobValidationError(self.key, "expected a string")
            if self.min_length is not None and len(value) < self.min_length:
                raise KnobValidationError(
                    self.key, f"must be at least {self.min_length} character(s)"
                )
            if self.max_length is not None and len(value) > self.max_length:
                raise KnobValidationError(
                    self.key, f"must be at most {self.max_length} character(s)"
                )
            if self.pattern is not None and re.fullmatch(self.pattern, value) is None:
                raise KnobValidationError(self.key, f"must match pattern {self.pattern}")
            return value
        if self.type == "array":
            return self._coerce_array(raw)
        if self.type == "object":
            return self._coerce_object(raw)
        raise KnobValidationError(self.key, f"unsupported knob type {self.type!r}")

    def _coerce_array(self, raw: Any) -> list[Any]:
        if isinstance(raw, str):
            text = raw.strip()
            if not text:
                items: Any = []
            elif text.startswith("["):
                try:
                    items = json.loads(text)
                except ValueError as exc:
                    raise KnobValidationError(self.key, f"invalid list JSON: {exc}") from None
            else:
                items = [part.strip() for part in text.split(",") if part.strip()]
        elif isinstance(raw, (list, tuple)):
            items = list(raw)
        else:
            raise KnobValidationError(self.key, "expected a list")
        if not isinstance(items, list):
            raise KnobValidationError(self.key, "expected a list")
        if self.min_items is not None and len(items) < self.min_items:
            raise KnobValidationError(
                self.key, f"needs at least {self.min_items} item(s)"
            )
        if self.max_items is not None and len(items) > self.max_items:
            raise KnobValidationError(
                self.key, f"accepts at most {self.max_items} item(s)"
            )
        converted: list[Any] = []
        for index, item in enumerate(items):
            try:
                converted.append(_coerce_scalar(self.item_type, item))
            except KnobValidationError as exc:
                raise KnobValidationError(
                    self.key, f"item {index + 1}: {exc.message}"
                ) from None
        return converted

    def _coerce_object(self, raw: Any) -> dict[str, Any]:
        if isinstance(raw, str):
            text = raw.strip()
            if not text:
                return {}
            try:
                raw = json.loads(text)
            except ValueError as exc:
                raise KnobValidationError(self.key, f"invalid JSON object: {exc}") from None
        if not isinstance(raw, Mapping):
            raise KnobValidationError(self.key, "expected a JSON object")
        return {str(key): _json_safe(value) for key, value in raw.items()}


def _coerce_scalar(kind: str, raw: Any) -> Any:
    if kind == "boolean":
        return _coerce_bool("<item>", raw)
    if kind == "integer":
        return int(_coerce_number("<item>", raw, integer=True))
    if kind == "number":
        return _coerce_number("<item>", raw, integer=False)
    if raw is None:
        return ""
    return str(raw)


def _coerce_bool(key: str, raw: Any) -> bool:
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, int) and raw in (0, 1):
        return bool(raw)
    if isinstance(raw, str):
        text = raw.strip().lower()
        if text in ("1", "true", "yes", "on", "enabled", "enable"):
            return True
        if text in ("0", "false", "no", "off", "disabled", "disable"):
            return False
    raise KnobValidationError(key, "expected a boolean (on/off)")


def _coerce_number(key: str, raw: Any, *, integer: bool) -> float:
    if isinstance(raw, bool):
        raise KnobValidationError(key, "expected a number, got boolean")
    if isinstance(raw, (int, float)):
        value: float = float(raw)
    elif isinstance(raw, str):
        text = raw.strip()
        if not text:
            raise KnobValidationError(key, "number may not be empty")
        try:
            value = float(text)
        except ValueError:
            raise KnobValidationError(key, "expected a number") from None
    else:
        raise KnobValidationError(key, "expected a number")
    if not math.isfinite(value):
        raise KnobValidationError(key, "number must be finite")
    if integer and not value.is_integer():
        raise KnobValidationError(key, "must be a whole number")
    return int(value) if integer else value


@dataclass(frozen=True)
class KnobGroup:
    section: str
    name: str
    label: str
    description: str
    knobs: tuple[Knob, ...] = ()

    @property
    def key(self) -> str:
        return f"{self.section}.{self.name}"

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "label": self.label,
            "description": self.description,
            "knob_count": len(self.knobs),
            "knobs": [knob.key for knob in self.knobs],
        }


@dataclass(frozen=True)
class KnobSection:
    name: str
    label: str
    description: str
    groups: tuple[KnobGroup, ...] = ()

    @property
    def knobs(self) -> tuple[Knob, ...]:
        out: list[Knob] = []
        for group in self.groups:
            out.extend(group.knobs)
        return tuple(out)

    @property
    def knob_count(self) -> int:
        return sum(len(group.knobs) for group in self.groups)

    def group(self, name: str) -> KnobGroup:
        for item in self.groups:
            if item.name == name:
                return item
        raise KnobNotFoundError(f"unknown group {name!r} in section {self.name!r}")

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "label": self.label,
            "description": self.description,
            "knob_count": self.knob_count,
            "groups": [group.as_dict() for group in self.groups],
        }


@dataclass(frozen=True)
class Overlay:
    """A named preset or profile overlay."""

    name: str
    kind: str
    description: str = ""
    extends: tuple[str, ...] = ()
    values: Mapping[str, Any] = field(default_factory=dict)
    builtin: bool = True

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "kind": self.kind,
            "description": self.description,
            "extends": list(self.extends),
            "values": {str(k): _json_safe(v) for k, v in self.values.items()},
            "builtin": self.builtin,
        }


@dataclass
class KnobSchema:
    """Indexed collection of sections, groups, knobs, presets and profiles."""

    name: str
    version: str
    path: Optional[Path]
    sections: tuple[KnobSection, ...]
    knobs: tuple[Knob, ...]
    presets: dict[str, Overlay]
    profiles: dict[str, Overlay]
    declared_knob_count: int = 0
    declared_section_count: int = 0
    warnings: tuple[str, ...] = ()
    _by_key: dict[str, Knob] = field(default_factory=dict, init=False, repr=False)
    _sections: dict[str, KnobSection] = field(default_factory=dict, init=False, repr=False)
    _groups: dict[str, KnobGroup] = field(default_factory=dict, init=False, repr=False)
    _by_section: dict[str, tuple[Knob, ...]] = field(default_factory=dict, init=False, repr=False)
    _by_group: dict[str, tuple[Knob, ...]] = field(default_factory=dict, init=False, repr=False)
    _by_tag: dict[str, tuple[Knob, ...]] = field(default_factory=dict, init=False, repr=False)
    _search_rows: list[tuple[Knob, str, str, int]] = field(
        default_factory=list, init=False, repr=False
    )

    def __post_init__(self) -> None:
        for section in self.sections:
            self._sections[section.name] = section
            for group in section.groups:
                self._groups[group.key] = group
        for index, knob in enumerate(self.knobs):
            self._by_key[knob.key] = knob
            section = self._sections.get(knob.section)
            cat_title = section.label if section else knob.section
            choices = " ".join(str(item) for item in knob.enum)
            haystack = " ".join(
                (
                    knob.key,
                    knob.label,
                    knob.description,
                    knob.section,
                    cat_title,
                    knob.group,
                    humanize_name(knob.group),
                    " ".join(knob.tags),
                    choices,
                )
            ).casefold()
            label_key = f"{knob.label} {knob.key}".casefold()
            self._search_rows.append((knob, haystack, label_key, index))
        grouped: dict[str, list[Knob]] = {}
        for knob in self.knobs:
            grouped.setdefault(knob.section, []).append(knob)
        self._by_section = {key: tuple(value) for key, value in grouped.items()}
        group_map: dict[str, list[Knob]] = {}
        for knob in self.knobs:
            group_map.setdefault(f"{knob.section}.{knob.group}", []).append(knob)
        self._by_group = {key: tuple(value) for key, value in group_map.items()}
        tag_map: dict[str, list[Knob]] = {}
        for knob in self.knobs:
            for tag in knob.tags:
                tag_map.setdefault(str(tag), []).append(knob)
        self._by_tag = {key: tuple(value) for key, value in tag_map.items()}

    # -- lookups ---------------------------------------------------------
    @property
    def section_names(self) -> tuple[str, ...]:
        return tuple(section.name for section in self.sections)

    @property
    def knob_count(self) -> int:
        return len(self.knobs)

    def section(self, name: str) -> KnobSection:
        try:
            return self._sections[name]
        except KeyError:
            raise KnobNotFoundError(f"unknown section {name!r}") from None

    def find_section(self, name: Optional[str]) -> Optional[KnobSection]:
        if not name:
            return None
        return self._sections.get(name)

    def group(self, section: str, group: str) -> KnobGroup:
        return self.section(section).group(group)

    def knob(self, key: str) -> Knob:
        try:
            return self._by_key[key]
        except KeyError:
            raise KnobNotFoundError(f"unknown knob {key!r}") from None

    def find(self, key: str) -> Optional[Knob]:
        return self._by_key.get(key)

    def knobs_for(
        self,
        section: Optional[str] = None,
        group: Optional[str] = None,
    ) -> list[Knob]:
        if section is not None and group is not None:
            return list(self._by_group.get(f"{section}.{group}", ()))
        if section is not None:
            return list(self._by_section.get(section, ()))
        if group is not None:
            out: list[Knob] = []
            for sec in self.sections:
                out.extend(self._by_group.get(f"{sec.name}.{group}", ()))
            return out
        return list(self.knobs)

    def groups_for(self, section: str) -> list[KnobGroup]:
        return list(self.section(section).groups)

    def tags(self) -> list[tuple[str, int]]:
        counts = [(tag, len(items)) for tag, items in self._by_tag.items()]
        counts.sort(key=lambda row: (-row[1], row[0]))
        return counts

    def knobs_with_tag(self, tag: str) -> list[Knob]:
        return list(self._by_tag.get(tag, ()))

    def defaults(self) -> dict[str, Any]:
        return {knob.key: knob.default for knob in self.knobs}

    # -- search ----------------------------------------------------------
    def search(
        self,
        query: str = "",
        *,
        section: Optional[str] = None,
        group: Optional[str] = None,
        tag: Optional[str] = None,
        limit: Optional[int] = None,
    ) -> list[Knob]:
        """Return knobs matching all whitespace-separated query tokens."""

        tokens = [token.casefold() for token in str(query or "").split() if token.strip()]
        tag_filter = tag.strip() if isinstance(tag, str) and tag.strip() else None
        if section is not None and section not in self._sections:
            return []
        ranked: list[tuple[int, int, Knob]] = []
        for knob, haystack, label_key, order in self._search_rows:
            if section is not None and knob.section != section:
                continue
            if group is not None and knob.group != group:
                continue
            if tag_filter is not None and tag_filter not in knob.tags:
                continue
            if tokens and not all(token in haystack for token in tokens):
                continue
            score = 0
            if tokens:
                first = tokens[0]
                if first in label_key:
                    score -= 2
                if label_key.startswith(first):
                    score -= 1
            ranked.append((score, order, knob))
        ranked.sort(key=lambda row: (row[0], row[1]))
        result = [row[2] for row in ranked]
        if limit is not None and limit >= 0:
            result = result[:limit]
        return result

    def describe(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "version": self.version,
            "path": str(self.path) if self.path else "",
            "knob_count": self.knob_count,
            "section_count": len(self.sections),
            "group_count": sum(len(section.groups) for section in self.sections),
            "declared_knob_count": self.declared_knob_count,
            "declared_section_count": self.declared_section_count,
            "warnings": list(self.warnings),
            "sections": [section.as_dict() for section in self.sections],
            "presets": [overlay.as_dict() for overlay in self.presets.values()],
            "profiles": [overlay.as_dict() for overlay in self.profiles.values()],
        }


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------
def default_schema_path() -> Optional[Path]:
    env_path = (
        os.environ.get("QWAN_SETTINGS_SCHEMA")
        or os.environ.get("QWAN_SCHEMA_PATH")
    )
    if env_path:
        candidate = Path(env_path).expanduser()
        if candidate.is_file():
            return candidate
    here = Path(__file__).resolve()
    candidates = [
        here.parents[5] / "schema" / "qwan.schema.json",
        here.parents[4] / "schema" / "qwan.schema.json",
        Path.cwd() / "schema" / "qwan.schema.json",
        Path.cwd().parent / "schema" / "qwan.schema.json",
    ]
    for candidate in candidates:
        try:
            if candidate.is_file():
                return candidate
        except OSError:
            continue
    return None


def _load_json(path: Path) -> dict[str, Any]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise KnobError(f"could not read schema {path}: {exc}") from None
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise KnobError(f"could not parse schema {path}: {exc}") from None
    if not isinstance(data, dict):
        raise KnobError(f"schema {path} root must be an object")
    return data


def _merge_properties(target: dict[str, Any], source: Mapping[str, Any]) -> None:
    for key, value in source.items():
        if key == "__CHUNK__":
            continue
        existing = target.get(key)
        if isinstance(existing, dict) and isinstance(value, dict):
            existing_props = existing.get("properties")
            value_props = value.get("properties")
            if isinstance(existing_props, dict) and isinstance(value_props, dict):
                _merge_properties(existing_props, value_props)
                continue
        target[key] = value


def _merge_chunk_document(base: dict[str, Any], chunk: Mapping[str, Any]) -> None:
    props = base.setdefault("properties", {})
    if not isinstance(props, dict):
        return
    if isinstance(chunk.get("properties"), Mapping):
        _merge_properties(props, chunk["properties"])
    chunk_body = chunk.get("__CHUNK__")
    if isinstance(chunk_body, Mapping):
        if isinstance(chunk_body.get("properties"), Mapping):
            _merge_properties(props, chunk_body["properties"])
        else:
            for key, value in chunk_body.items():
                if isinstance(value, Mapping) and isinstance(value.get("properties"), Mapping):
                    _merge_properties(props, {str(key): value})
    for key, value in chunk.items():
        if key in ("properties", "__CHUNK__", "$schema", "$id"):
            continue
        if key in ("x-qwan-presets", "x-qwan-profiles") and isinstance(value, Mapping):
            merged = base.setdefault(key, {})
            if isinstance(merged, dict):
                for name, overlay in value.items():
                    merged.setdefault(str(name), overlay)
        elif key not in base:
            base[key] = value


def _discover_chunks(schema_path: Path) -> list[Path]:
    directory = schema_path.parent
    stem = schema_path.stem  # e.g. qwan.schema
    candidates: list[Path] = []
    patterns = (
        f"{stem}.*.json",
        f"{stem}.d/*.json",
        "chunks/*.json",
        "qwan.schema.d/*.json",
    )
    for pattern in patterns:
        try:
            for item in sorted(directory.glob(pattern)):
                if item.resolve() == schema_path.resolve():
                    continue
                if item.is_file() and item not in candidates:
                    candidates.append(item)
        except OSError:
            continue
    return candidates


def _infer_type(raw: Mapping[str, Any]) -> str:
    declared = raw.get("type")
    if isinstance(declared, list):
        for item in declared:
            if item != "null":
                declared = item
                break
    if isinstance(declared, str) and declared:
        return declared
    if "enum" in raw:
        enum_values = _as_tuple(raw.get("enum"))
        if enum_values and all(isinstance(item, bool) for item in enum_values):
            return "boolean"
        if enum_values and all(
            isinstance(item, int) and not isinstance(item, bool) for item in enum_values
        ):
            return "integer"
        return "string"
    default = raw.get("default")
    if isinstance(default, bool):
        return "boolean"
    if isinstance(default, int):
        return "integer"
    if isinstance(default, float):
        return "number"
    if isinstance(default, list):
        return "array"
    if isinstance(default, Mapping):
        return "object"
    return "string"


def _build_knob(section: str, group: str, name: str, raw: Mapping[str, Any]) -> Knob:
    key = f"{section}.{group}.{name}"
    kind = _infer_type(raw)
    enum_values = _as_tuple(raw.get("enum"))
    default = copy.deepcopy(raw.get("default"))
    if default is None:
        if enum_values:
            default = copy.deepcopy(enum_values[0])
        elif kind == "boolean":
            default = False
        elif kind == "integer":
            default = 0
        elif kind == "number":
            default = 0.0
        elif kind == "string":
            default = ""
        elif kind == "array":
            default = []
        else:
            default = {}
    item_raw = raw.get("items") if isinstance(raw.get("items"), Mapping) else {}
    item_type = str(item_raw.get("type") or "string")
    tags_raw = raw.get("tags")
    tags = tuple(str(item) for item in tags_raw) if isinstance(tags_raw, (list, tuple)) else ()
    description = str(raw.get("description") or "")
    label = str(raw.get("title") or raw.get("label") or humanize_name(name))

    def _num(name_: str) -> Optional[float]:
        value = raw.get(name_)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        return float(value) if not isinstance(value, int) else value

    def _int(name_: str) -> Optional[int]:
        value = raw.get(name_)
        if isinstance(value, bool) or not isinstance(value, int):
            return None
        return value

    return Knob(
        key=key,
        section=section,
        group=group,
        name=name,
        label=label,
        description=description,
        type=kind,
        default=default,
        enum=enum_values,
        minimum=_num("minimum"),
        maximum=_num("maximum"),
        min_length=_int("minLength"),
        max_length=_int("maxLength"),
        min_items=_int("minItems"),
        max_items=_int("maxItems"),
        pattern=raw.get("pattern") if isinstance(raw.get("pattern"), str) else None,
        example=raw.get("example"),
        tags=tags,
        item_type=item_type,
        raw=dict(raw),
    )


def _parse_overlays(data: Mapping[str, Any], kind: str, builtin: bool = True) -> dict[str, Overlay]:
    overlays: dict[str, Overlay] = {}
    for name, body in data.items():
        if not isinstance(body, Mapping):
            continue
        values = body.get("values")
        if not isinstance(values, Mapping):
            values = {}
        extends_raw = body.get("extends")
        extends = tuple(str(item) for item in _as_tuple(extends_raw))
        overlays[str(name)] = Overlay(
            name=str(name),
            kind=kind,
            description=str(body.get("description") or ""),
            extends=extends,
            values={str(key): value for key, value in values.items()},
            builtin=builtin,
        )
    return overlays


def build_knob_schema(document: Mapping[str, Any], *, path: Optional[Path] = None) -> KnobSchema:
    """Build a :class:`KnobSchema` from a parsed schema document."""

    props = document.get("properties")
    if not isinstance(props, Mapping):
        raise KnobError("schema document has no 'properties' object")
    sections: list[KnobSection] = []
    knobs: list[Knob] = []
    for section_name, section_body in props.items():
        if str(section_name).startswith("__"):
            continue
        if not isinstance(section_body, Mapping):
            continue
        group_props = section_body.get("properties")
        if not isinstance(group_props, Mapping):
            continue
        groups: list[KnobGroup] = []
        for group_name, group_body in group_props.items():
            if str(group_name).startswith("__") or not isinstance(group_body, Mapping):
                continue
            leaf_props = group_body.get("properties")
            if not isinstance(leaf_props, Mapping):
                continue
            group_knobs: list[Knob] = []
            for leaf_name, leaf_body in leaf_props.items():
                if str(leaf_name).startswith("__") or not isinstance(leaf_body, Mapping):
                    continue
                # Support one extra nesting level defensively (deep sub-groups).
                if isinstance(leaf_body.get("properties"), Mapping):
                    for sub_name, sub_body in leaf_body["properties"].items():
                        if isinstance(sub_body, Mapping):
                            knob = _build_knob(
                                str(section_name),
                                f"{group_name}.{leaf_name}",
                                str(sub_name),
                                sub_body,
                            )
                            group_knobs.append(knob)
                            knobs.append(knob)
                    continue
                knob = _build_knob(
                    str(section_name), str(group_name), str(leaf_name), leaf_body
                )
                group_knobs.append(knob)
                knobs.append(knob)
            groups.append(
                KnobGroup(
                    section=str(section_name),
                    name=str(group_name),
                    label=humanize_name(str(group_name)),
                    description=str(group_body.get("description") or ""),
                    knobs=tuple(group_knobs),
                )
            )
        sections.append(
            KnobSection(
                name=str(section_name),
                label=humanize_name(str(section_name)),
                description=str(section_body.get("description") or ""),
                groups=tuple(groups),
            )
        )
    presets = _parse_overlays(
        document.get("x-qwan-presets") if isinstance(document.get("x-qwan-presets"), Mapping) else {},
        "preset",
    )
    profiles = _parse_overlays(
        document.get("x-qwan-profiles") if isinstance(document.get("x-qwan-profiles"), Mapping) else {},
        "profile",
    )
    declared_knobs = document.get("x-qwan-knob-count")
    declared_sections = document.get("x-qwan-section-count")
    if not isinstance(declared_knobs, int):
        match = re.search(r"(\d+)\s+typed knobs", str(document.get("description") or ""))
        declared_knobs = int(match.group(1)) if match else len(knobs)
    if not isinstance(declared_sections, int):
        match = re.search(r"(\d+)\s+sections", str(document.get("description") or ""))
        declared_sections = int(match.group(1)) if match else len(sections)
    warnings: list[str] = []
    if declared_knobs and declared_knobs != len(knobs):
        warnings.append(
            f"schema declares {declared_knobs} knobs but {len(knobs)} were loaded"
        )
    if declared_sections and declared_sections != len(sections):
        warnings.append(
            f"schema declares {declared_sections} sections but {len(sections)} were loaded"
        )
    if not knobs:
        raise KnobError("schema contains no knobs")
    return KnobSchema(
        name=str(document.get("title") or "QWAN project settings"),
        version=str(document.get("x-qwan-schema-version") or document.get("version") or "3.0.0"),
        path=path,
        sections=tuple(sections),
        knobs=tuple(knobs),
        presets=presets,
        profiles=profiles,
        declared_knob_count=declared_knobs or len(knobs),
        declared_section_count=declared_sections or len(sections),
        warnings=tuple(warnings),
    )


def load_knob_schema(path: Optional["str | os.PathLike[str]"] = None) -> KnobSchema:
    """Load the master schema from *path* (or discover it) plus any chunks."""

    if path is not None:
        schema_path = Path(path).expanduser()
    else:
        schema_path = default_schema_path()
    if schema_path is None or not schema_path.is_file():
        raise KnobError(
            "could not locate schema/qwan.schema.json; set QWAN_SETTINGS_SCHEMA "
            "or pass schema_path explicitly"
        )
    document = _load_json(schema_path)
    for chunk_path in _discover_chunks(schema_path):
        try:
            chunk = _load_json(chunk_path)
        except KnobError:
            continue
        _merge_chunk_document(document, chunk)
    return build_knob_schema(document, path=schema_path)


__all__ = [
    "Knob",
    "KnobError",
    "KnobGroup",
    "KnobNotFoundError",
    "KnobSchema",
    "KnobSection",
    "KnobValidationError",
    "Overlay",
    "build_knob_schema",
    "default_schema_path",
    "humanize_name",
    "load_knob_schema",
]
