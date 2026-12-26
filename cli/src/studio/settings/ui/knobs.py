"""Schema-driven knob catalogue for the QWAN settings browser.

This module is framework independent (stdlib only).  It loads
``schema/qwan.schema.json`` (JSON Schema 2020-12, 1000+ typed knobs grouped
into sections and groups) into immutable :class:`KnobField` records and adds a
small adapter for the older Studio preference schema (``studio.settings.schema``).

The loader is deliberately tolerant of evolving schema files:

* nested ``properties`` groups of any depth are flattened to dotted keys,
* local ``$ref`` pointers and ``allOf``/``oneOf``/``anyOf`` wrappers are
  resolved,
* JSON Schema types/enums/bounds/length/item constraints are preserved,
* ``x-qwan-presets`` and ``x-qwan-profiles`` become typed preset/profile
  records for the profile switcher and preset apply actions.

Nothing here imports Textual or Rich, so the browser model, validation, diff
and search layers remain testable in a plain Python environment.
"""

from __future__ import annotations

import copy
import json
import os
import re
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Iterable, Mapping, Optional, Sequence

try:  # Python 3.11+
    import tomllib as _tomllib  # type: ignore
except Exception:  # pragma: no cover - Python 3.10 fallback
    _tomllib = None


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------
class KnobSchemaError(ValueError):
    """Raised when a knob schema document cannot be loaded."""


class KnobValidationError(ValueError):
    """Raised when a raw knob value fails schema coercion."""

    def __init__(self, key: str, message: str) -> None:
        super().__init__(f"{key}: {message}")
        self.key = key
        self.message = message


# ---------------------------------------------------------------------------
# Types
# ---------------------------------------------------------------------------
class KnobKind(str, Enum):
    """Widget/validation kinds supported by the browser."""

    TOGGLE = "toggle"
    SELECT = "select"
    INTEGER = "integer"
    NUMBER = "number"
    TEXT = "text"
    ARRAY = "array"
    JSON = "json"

    def __str__(self) -> str:  # pragma: no cover - trivial
        return self.value


def humanize(name: str) -> str:
    """Turn ``max_tokens`` / ``studio-ui`` into a readable title."""

    text = str(name).replace("_", " ").replace("-", " ").strip()
    if not text:
        return str(name)
    text = re.sub(r"\s+", " ", text)
    return text[0].upper() + text[1:]


def _fmt_number(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if value != value:
            return "nan"
        if value in (float("inf"), float("-inf")):
            return "inf" if value > 0 else "-inf"
        if value.is_integer():
            return str(int(value))
        return f"{value:g}"
    return str(value)


def _json_token(value: Any) -> str:
    if isinstance(value, str):
        return value
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return _fmt_number(value)
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def default_schema_path() -> Path:
    """Locate ``schema/qwan.schema.json`` near this package or the repository."""

    env = os.environ.get("QWAN_SCHEMA_PATH")
    if env:
        return Path(env).expanduser()
    here = Path(__file__).resolve()
    # .../cli/src/studio/settings/ui/knobs.py -> repository root is parents[5]
    repo = here.parents[5] if len(here.parents) > 5 else Path.cwd()
    candidates = (
        repo / "schema" / "qwan.schema.json",
        Path.cwd() / "schema" / "qwan.schema.json",
        Path.cwd() / "qwan.schema.json",
    )
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return candidates[0]


def resolve_schema_path(path: Optional["str | os.PathLike[str]"] = None) -> Path:
    return Path(path).expanduser() if path is not None else default_schema_path()


# ---------------------------------------------------------------------------
# Knob field
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class KnobField:
    """One leaf setting knob with schema constraints and metadata."""

    key: str
    label: str
    section: str
    group: str
    kind: KnobKind
    default: Any
    description: str = ""
    example: Any = None
    tags: tuple[str, ...] = ()
    enum: tuple[Any, ...] = ()
    minimum: Optional[float] = None
    maximum: Optional[float] = None
    exclusive_minimum: Optional[float] = None
    exclusive_maximum: Optional[float] = None
    min_length: Optional[int] = None
    max_length: Optional[int] = None
    pattern: Optional[str] = None
    min_items: Optional[int] = None
    max_items: Optional[int] = None
    unique_items: bool = False
    multiple_of: Optional[float] = None
    integer: bool = False
    item_type: str = ""
    item_enum: tuple[Any, ...] = ()
    item_default: Any = None
    source: str = "qwan"
    order: int = 0
    advanced: bool = False
    restart_required: bool = False
    sensitive: bool = False
    path: bool = False
    schema_type: str = ""

    # -- metadata --------------------------------------------------------
    @property
    def leaf(self) -> str:
        return self.key.rsplit(".", 1)[-1]

    @property
    def choice_values(self) -> tuple[Any, ...]:
        return self.enum

    @property
    def is_select(self) -> bool:
        return self.kind == KnobKind.SELECT

    @property
    def is_numeric(self) -> bool:
        return self.kind in (KnobKind.INTEGER, KnobKind.NUMBER)

    @property
    def default_text(self) -> str:
        return self.format_value(self.default)

    def choice_label(self, value: Any) -> str:
        if isinstance(value, bool):
            return "On" if value else "Off"
        if value is None:
            return "null"
        return str(value)

    def choices(self) -> tuple[tuple[str, str], ...]:
        """Return ``(label, select_token)`` pairs for the editor widget."""

        return tuple((self.choice_label(value), _json_token(value)) for value in self.enum)

    def choice_token(self, value: Any) -> str:
        return _json_token(value)

    def choice_from_token(self, token: str) -> Any:
        raw = str(token)
        for value in self.enum:
            if _json_token(value) == raw:
                return value
        # Tolerate labels / stringified values from older widgets.
        for value in self.enum:
            if self.choice_label(value) == raw:
                return value
        try:
            parsed = json.loads(raw)
        except (TypeError, ValueError):
            parsed = raw
        for value in self.enum:
            if value == parsed:
                return value
        return raw

    def format_value(self, value: Any) -> str:
        if self.kind == KnobKind.TOGGLE:
            return "on" if bool(value) else "off"
        if self.kind == KnobKind.SELECT:
            return self.choice_label(value)
        if self.kind in (KnobKind.INTEGER, KnobKind.NUMBER):
            if self.sensitive:
                return "••••••"
            return _fmt_number(value)
        if self.kind == KnobKind.ARRAY:
            if value is None:
                return "[]"
            try:
                return json.dumps(value, separators=(",", ":"), sort_keys=True)
            except (TypeError, ValueError):
                return str(value)
        if self.kind == KnobKind.JSON:
            try:
                return json.dumps(value, sort_keys=True, separators=(",", ":"))
            except (TypeError, ValueError):
                return str(value)
        if self.sensitive and value:
            return "••••••"
        return str(value)

    def input_text(self, value: Any) -> str:
        """Text shown inside an Input widget for the current value."""

        if self.kind in (KnobKind.INTEGER, KnobKind.NUMBER):
            return _fmt_number(value)
        if self.kind == KnobKind.ARRAY:
            try:
                return json.dumps(value)
            except (TypeError, ValueError):
                return str(value)
        if self.kind == KnobKind.JSON:
            try:
                return json.dumps(value, indent=2)
            except (TypeError, ValueError):
                return str(value)
        if self.kind == KnobKind.TOGGLE:
            return "on" if bool(value) else "off"
        return "" if value is None else str(value)

    def hint_text(self) -> str:
        """Human readable validation constraints."""

        parts: list[str] = []
        if self.kind == KnobKind.ARRAY:
            if self.min_items is not None:
                parts.append(f"min {self.min_items} items")
            if self.max_items is not None:
                parts.append(f"max {self.max_items} items")
            if self.unique_items:
                parts.append("unique items")
            if self.item_type:
                parts.append(f"items: {self.item_type}")
            if self.item_enum:
                parts.append("values: " + ", ".join(_json_token(v) for v in self.item_enum))
        elif self.kind in (KnobKind.INTEGER, KnobKind.NUMBER):
            low = self.minimum
            high = self.maximum
            if self.exclusive_minimum is not None:
                parts.append(f"> {_fmt_number(self.exclusive_minimum)}")
            if self.exclusive_maximum is not None:
                parts.append(f"< {_fmt_number(self.exclusive_maximum)}")
            if low is not None and high is not None:
                parts.append(f"range {_fmt_number(low)}–{_fmt_number(high)}")
            elif low is not None:
                parts.append(f"minimum {_fmt_number(low)}")
            elif high is not None:
                parts.append(f"maximum {_fmt_number(high)}")
            if self.integer or self.kind == KnobKind.INTEGER:
                parts.append("whole number")
            if self.multiple_of is not None:
                parts.append(f"multiple of {_fmt_number(self.multiple_of)}")
        elif self.kind == KnobKind.TEXT:
            if self.min_length is not None:
                parts.append(f"min {self.min_length} chars")
            if self.max_length is not None:
                parts.append(f"max {self.max_length} chars")
            if self.pattern:
                parts.append(f"pattern {self.pattern}")
            if self.path:
                parts.append("filesystem path")
        elif self.kind == KnobKind.SELECT:
            parts.append("choices: " + ", ".join(self.choice_label(v) for v in self.enum))
        if self.restart_required:
            parts.append("restart required")
        return " · ".join(parts)

    # -- coercion / validation ------------------------------------------
    def coerce(self, raw: Any) -> Any:
        """Validate *raw* and return the canonical typed value."""

        try:
            if self.kind == KnobKind.TOGGLE:
                value: Any = _coerce_bool(raw, self.key)
            elif self.kind == KnobKind.SELECT:
                value = self._coerce_select(raw)
            elif self.kind in (KnobKind.INTEGER, KnobKind.NUMBER):
                value = self._coerce_number(raw)
            elif self.kind == KnobKind.TEXT:
                value = self._coerce_text(raw)
            elif self.kind == KnobKind.ARRAY:
                value = self._coerce_array(raw)
            elif self.kind == KnobKind.JSON:
                value = self._coerce_json(raw)
            else:  # pragma: no cover - defensive
                raise KnobValidationError(self.key, f"unsupported kind {self.kind!r}")
        except KnobValidationError:
            raise
        except (TypeError, ValueError) as exc:
            raise KnobValidationError(self.key, str(exc)) from None
        self._check_constraints(value)
        return value

    def validate(self, raw: Any) -> tuple[bool, Any, str]:
        """Return ``(ok, coerced_value, error_message)`` without raising."""

        try:
            value = self.coerce(raw)
        except KnobValidationError as exc:
            return False, None, exc.message
        return True, value, ""

    def _coerce_select(self, raw: Any) -> Any:
        if raw is None:
            raise KnobValidationError(self.key, "expected one of: " + self._allowed())
        for value in self.enum:
            if raw == value and type(raw) is type(value):
                return value
        if raw in self.enum:
            return raw
        if isinstance(raw, str):
            text = raw.strip()
            for token_value in self.enum:
                if _json_token(token_value) == text:
                    return token_value
            lowered = text.casefold()
            str_matches = [
                value for value in self.enum if isinstance(value, str) and value.casefold() == lowered
            ]
            if len(str_matches) == 1:
                return str_matches[0]
            label_matches = [
                value
                for value in self.enum
                if self.choice_label(value).casefold() == lowered
            ]
            if len(label_matches) == 1:
                return label_matches[0]
            # Numeric/boolean text fallback.
            try:
                parsed = json.loads(text)
            except (TypeError, ValueError):
                parsed = text
            for value in self.enum:
                if value == parsed and not isinstance(value, str):
                    return value
        raise KnobValidationError(self.key, f"expected one of: {self._allowed()}")

    def _allowed(self) -> str:
        return ", ".join(self.choice_label(value) for value in self.enum)

    def _coerce_number(self, raw: Any) -> Any:
        if isinstance(raw, bool):
            raise KnobValidationError(self.key, "expected a number, got boolean")
        value: Any
        if isinstance(raw, (int, float)):
            value = raw
        elif isinstance(raw, str):
            text = raw.strip()
            if not text:
                raise KnobValidationError(self.key, "number may not be empty")
            cleaned = text.replace("_", "")
            if not re.fullmatch(r"[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?", cleaned):
                raise KnobValidationError(self.key, "expected a number")
            if self.kind == KnobKind.INTEGER:
                if any(ch in cleaned for ch in (".", "e", "E")):
                    try:
                        number = float(cleaned)
                    except ValueError:
                        raise KnobValidationError(self.key, "expected a number") from None
                    if not number.is_integer():
                        raise KnobValidationError(self.key, "must be a whole number")
                    value = int(number)
                else:
                    value = int(cleaned)
            else:
                value = float(cleaned) if any(ch in cleaned for ch in (".", "e", "E")) else int(cleaned)
        else:
            raise KnobValidationError(self.key, "expected a number")
        if isinstance(value, float):
            if value != value or value in (float("inf"), float("-inf")):
                raise KnobValidationError(self.key, "number must be finite")
            if (self.integer or self.kind == KnobKind.INTEGER) and value.is_integer():
                pass
        if self.integer or self.kind == KnobKind.INTEGER:
            if isinstance(value, float):
                if not value.is_integer():
                    raise KnobValidationError(self.key, "must be a whole number")
                value = int(value)
            elif not isinstance(value, int):
                raise KnobValidationError(self.key, "must be a whole number")
        return value

    def _coerce_text(self, raw: Any) -> str:
        if not isinstance(raw, str):
            raise KnobValidationError(self.key, "expected text")
        if self.path and "\x00" in raw:
            raise KnobValidationError(self.key, "path contains a NUL byte")
        return raw

    def _coerce_array(self, raw: Any) -> list[Any]:
        if isinstance(raw, (list, tuple)):
            values = list(raw)
        elif isinstance(raw, str):
            text = raw.strip()
            if not text:
                values = []
            elif text.startswith("["):
                try:
                    parsed = json.loads(text)
                except ValueError as exc:
                    raise KnobValidationError(self.key, f"invalid JSON array: {exc}") from None
                if not isinstance(parsed, list):
                    raise KnobValidationError(self.key, "expected a JSON array")
                values = list(parsed)
            else:
                pieces = [piece.strip() for piece in text.split(",")]
                values = [piece for piece in pieces if piece != ""] if text != "," else []
        else:
            raise KnobValidationError(self.key, "expected an array (JSON array or comma-separated text)")
        if self.min_items is not None and len(values) < self.min_items:
            raise KnobValidationError(self.key, f"must contain at least {self.min_items} item(s)")
        if self.max_items is not None and len(values) > self.max_items:
            raise KnobValidationError(self.key, f"must contain at most {self.max_items} item(s)")
        converted: list[Any] = []
        for index, item in enumerate(values):
            converted.append(self._coerce_item(item, index))
        if self.unique_items:
            seen: list[Any] = []
            for item in converted:
                if item in seen:
                    raise KnobValidationError(self.key, f"duplicate array item {item!r}")
                seen.append(item)
        return converted

    def _coerce_item(self, item: Any, index: int) -> Any:
        if self.item_enum:
            for allowed in self.item_enum:
                if item == allowed and type(item) is type(allowed):
                    return allowed
            if isinstance(item, str):
                for allowed in self.item_enum:
                    if _json_token(allowed) == item.strip() or str(allowed) == item.strip():
                        return allowed
            raise KnobValidationError(
                self.key,
                f"item {index + 1} must be one of: "
                + ", ".join(_json_token(v) for v in self.item_enum),
            )
        item_type = (self.item_type or "any").lower()
        if item_type == "string":
            if not isinstance(item, str):
                if isinstance(item, (int, float)) and not isinstance(item, bool):
                    return str(item)
                raise KnobValidationError(self.key, f"item {index + 1} must be text")
            return item
        if item_type == "boolean":
            try:
                return _coerce_bool(item, self.key)
            except KnobValidationError as exc:
                raise KnobValidationError(self.key, f"item {index + 1}: {exc.message}") from None
        if item_type == "integer":
            if isinstance(item, bool):
                raise KnobValidationError(self.key, f"item {index + 1} must be a whole number")
            try:
                number = int(item) if not isinstance(item, float) else int(item)
            except (TypeError, ValueError):
                raise KnobValidationError(self.key, f"item {index + 1} must be a whole number") from None
            if isinstance(item, float) and not item.is_integer():
                raise KnobValidationError(self.key, f"item {index + 1} must be a whole number")
            return number
        if item_type == "number":
            if isinstance(item, bool):
                raise KnobValidationError(self.key, f"item {index + 1} must be a number")
            try:
                return float(item)
            except (TypeError, ValueError):
                raise KnobValidationError(self.key, f"item {index + 1} must be a number") from None
        if item_type == "object":
            if not isinstance(item, Mapping):
                raise KnobValidationError(self.key, f"item {index + 1} must be an object")
            return copy.deepcopy(dict(item))
        if item_type == "array":
            if not isinstance(item, (list, tuple)):
                raise KnobValidationError(self.key, f"item {index + 1} must be an array")
            return copy.deepcopy(list(item))
        return copy.deepcopy(item)

    def _coerce_json(self, raw: Any) -> Any:
        if isinstance(raw, str):
            try:
                value = json.loads(raw)
            except ValueError as exc:
                raise KnobValidationError(self.key, f"invalid JSON: {exc}") from None
        else:
            value = raw
        try:
            json.dumps(value)
        except (TypeError, ValueError) as exc:
            raise KnobValidationError(self.key, f"value is not JSON-serialisable: {exc}") from None
        return copy.deepcopy(value)

    def _check_constraints(self, value: Any) -> None:
        if self.kind in (KnobKind.INTEGER, KnobKind.NUMBER):
            if self.minimum is not None and value < self.minimum:
                raise KnobValidationError(self.key, f"must be >= {_fmt_number(self.minimum)}")
            if self.maximum is not None and value > self.maximum:
                raise KnobValidationError(self.key, f"must be <= {_fmt_number(self.maximum)}")
            if self.exclusive_minimum is not None and value <= self.exclusive_minimum:
                raise KnobValidationError(self.key, f"must be > {_fmt_number(self.exclusive_minimum)}")
            if self.exclusive_maximum is not None and value >= self.exclusive_maximum:
                raise KnobValidationError(self.key, f"must be < {_fmt_number(self.exclusive_maximum)}")
            if self.multiple_of is not None and self.multiple_of > 0:
                ratio = float(value) / float(self.multiple_of)
                if abs(ratio - round(ratio)) > 1e-7:
                    raise KnobValidationError(
                        self.key, f"must be a multiple of {_fmt_number(self.multiple_of)}"
                    )
        elif self.kind == KnobKind.TEXT:
            if self.min_length is not None and len(value) < self.min_length:
                raise KnobValidationError(
                    self.key, f"must be at least {self.min_length} character(s)"
                )
            if self.max_length is not None and len(value) > self.max_length:
                raise KnobValidationError(
                    self.key, f"must be at most {self.max_length} character(s)"
                )
            if self.pattern is not None and re.search(self.pattern, value) is None:
                raise KnobValidationError(self.key, f"must match pattern {self.pattern}")

    # -- serialisation ---------------------------------------------------
    def describe(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "key": self.key,
            "label": self.label,
            "section": self.section,
            "group": self.group,
            "kind": self.kind.value,
            "type": self.schema_type or self.kind.value,
            "default": copy.deepcopy(self.default),
            "description": self.description,
            "tags": list(self.tags),
            "source": self.source,
        }
        if self.enum:
            data["enum"] = list(self.enum)
        if self.example is not None:
            data["example"] = copy.deepcopy(self.example)
        for attr in (
            "minimum",
            "maximum",
            "exclusive_minimum",
            "exclusive_maximum",
            "min_length",
            "max_length",
            "pattern",
            "min_items",
            "max_items",
            "multiple_of",
        ):
            value = getattr(self, attr)
            if value is not None:
                data[attr] = value
        if self.integer:
            data["integer"] = True
        if self.unique_items:
            data["unique_items"] = True
        if self.item_type:
            data["item_type"] = self.item_type
        if self.item_enum:
            data["item_enum"] = list(self.item_enum)
        if self.restart_required:
            data["restart_required"] = True
        if self.advanced:
            data["advanced"] = True
        return data


def _coerce_bool(raw: Any, key: str) -> bool:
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


# ---------------------------------------------------------------------------
# Sections, groups, presets, profiles, catalogue
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class KnobGroup:
    name: str
    title: str
    section: str
    description: str = ""
    knobs: tuple[KnobField, ...] = ()

    @property
    def key(self) -> str:
        return f"{self.section}.{self.name}" if self.name else self.section

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "title": self.title,
            "section": self.section,
            "description": self.description,
            "count": len(self.knobs),
            "knobs": [knob.key for knob in self.knobs],
        }


@dataclass(frozen=True)
class KnobSection:
    name: str
    title: str
    description: str = ""
    order: int = 0
    groups: tuple[KnobGroup, ...] = ()

    @property
    def knobs(self) -> tuple[KnobField, ...]:
        return tuple(knob for group in self.groups for knob in group.knobs)

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "order": self.order,
            "count": sum(len(group.knobs) for group in self.groups),
            "groups": [group.as_dict() for group in self.groups],
        }


@dataclass(frozen=True)
class KnobPreset:
    name: str
    description: str = ""
    values: Mapping[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {"name": self.name, "description": self.description, "values": dict(self.values)}


@dataclass(frozen=True)
class KnobProfile:
    name: str
    description: str = ""
    extends: tuple[str, ...] = ()
    values: Mapping[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "extends": list(self.extends),
            "values": dict(self.values),
        }


class KnobCatalog:
    """Immutable-looking indexed catalogue of knob fields plus presets/profiles."""

    def __init__(
        self,
        fields: Sequence[KnobField],
        *,
        sections: Optional[Sequence[KnobSection]] = None,
        presets: Optional[Mapping[str, KnobPreset]] = None,
        profiles: Optional[Mapping[str, KnobProfile]] = None,
        name: str = "qwan",
        version: str = "",
        title: str = "QWAN Settings",
        description: str = "",
        declared_knob_count: Optional[int] = None,
        warnings: Sequence[str] = (),
        source_path: Optional[str] = None,
    ) -> None:
        # Preserve schema order and reject duplicate keys.
        ordered = tuple(fields)
        by_key: dict[str, KnobField] = {}
        for index, knob in enumerate(ordered):
            if knob.key in by_key:
                raise KnobSchemaError(f"duplicate knob key {knob.key!r}")
            if not knob.key or any(part == "" for part in knob.key.split(".")):
                raise KnobSchemaError(f"invalid knob key {knob.key!r}")
            by_key[knob.key] = knob
        self.fields = ordered
        self.by_key = by_key
        self._order = {knob.key: index for index, knob in enumerate(ordered)}
        self.presets: dict[str, KnobPreset] = dict(presets or {})
        self.profiles: dict[str, KnobProfile] = dict(profiles or {})
        self.name = name
        self.version = version
        self.title = title
        self.description = description
        self.declared_knob_count = declared_knob_count
        self.warnings = tuple(warnings)
        self.source_path = source_path
        if sections is None:
            sections = self._build_sections()
        self.sections = tuple(sections)
        self._section_order = {section.name: index for index, section in enumerate(self.sections)}
        self._group_order: dict[tuple[str, str], int] = {}
        for s_index, section in enumerate(self.sections):
            for g_index, group in enumerate(section.groups):
                self._group_order[(section.name, group.name)] = g_index
        self._tag_counts: dict[str, int] = {}
        for knob in ordered:
            for tag in knob.tags:
                self._tag_counts[tag] = self._tag_counts.get(tag, 0) + 1

    def _build_sections(self) -> list[KnobSection]:
        grouped: dict[str, dict[str, list[KnobField]]] = {}
        section_desc: dict[str, str] = {}
        group_desc: dict[tuple[str, str], str] = {}
        for knob in self.fields:
            grouped.setdefault(knob.section, {}).setdefault(knob.group, []).append(knob)
            section_desc.setdefault(knob.section, "")
            group_desc.setdefault((knob.section, knob.group), "")
        sections: list[KnobSection] = []
        for section_name, groups_map in grouped.items():
            groups = tuple(
                KnobGroup(
                    name=group_name,
                    title=humanize(group_name) if group_name else humanize(section_name),
                    section=section_name,
                    description=group_desc.get((section_name, group_name), ""),
                    knobs=tuple(knobs),
                )
                for group_name, knobs in groups_map.items()
            )
            sections.append(
                KnobSection(
                    name=section_name,
                    title=humanize(section_name),
                    description=section_desc.get(section_name, ""),
                    order=len(sections),
                    groups=groups,
                )
            )
        return sections

    # -- accessors -------------------------------------------------------
    def __len__(self) -> int:
        return len(self.fields)

    def __iter__(self):
        return iter(self.fields)

    def __contains__(self, key: object) -> bool:
        return isinstance(key, str) and key in self.by_key

    def field(self, key: str) -> KnobField:
        try:
            return self.by_key[key]
        except KeyError:
            raise KeyError(f"unknown knob {key!r}") from None

    def find(self, key: str) -> Optional[KnobField]:
        return self.by_key.get(key)

    def index_of(self, key: str) -> int:
        return self._order.get(key, len(self.fields))

    def keys(self) -> list[str]:
        return [knob.key for knob in self.fields]

    def defaults(self) -> dict[str, Any]:
        return {knob.key: copy.deepcopy(knob.default) for knob in self.fields}

    @property
    def tag_counts(self) -> dict[str, int]:
        return dict(self._tag_counts)

    def tags(self, limit: Optional[int] = None) -> list[str]:
        ordered = sorted(self._tag_counts, key=lambda tag: (-self._tag_counts[tag], tag))
        if limit is not None:
            ordered = ordered[:limit]
        return ordered

    def section(self, name: str) -> KnobSection:
        for section in self.sections:
            if section.name == name:
                return section
        raise KeyError(f"unknown section {name!r}")

    def find_section(self, name: Optional[str]) -> Optional[KnobSection]:
        if not name:
            return None
        for section in self.sections:
            if section.name == name:
                return section
        return None

    def section_names(self) -> list[str]:
        return [section.name for section in self.sections]

    def fields_for(self, section: Optional[str] = None, group: Optional[str] = None) -> list[KnobField]:
        result = list(self.fields)
        if section is not None:
            result = [knob for knob in result if knob.section == section]
        if group is not None:
            result = [knob for knob in result if knob.group == group]
        return result

    def section_fields(self, section: str, group: Optional[str] = None) -> list[KnobField]:
        return self.fields_for(section, group)

    def groups_for(self, section: Optional[str]) -> list[KnobGroup]:
        if section is None:
            return []
        sec = self.find_section(section)
        return list(sec.groups) if sec is not None else []

    def preset_names(self) -> list[str]:
        return list(self.presets)

    def profile_names(self) -> list[str]:
        return list(self.profiles)

    def resolve_profile_values(self, name: str) -> tuple[dict[str, Any], list[str], list[str]]:
        """Resolve extends chains; returns ``(values, warnings, errors)``."""

        if name not in self.profiles:
            return {}, [], [f"unknown profile {name!r}"]
        values: dict[str, Any] = {}
        warnings: list[str] = []
        errors: list[str] = []

        def merge_values(source: Mapping[str, Any], origin: str) -> None:
            for key, value in source.items():
                if key not in self.by_key:
                    warnings.append(f"{origin}: unknown knob {key!r} ignored")
                    continue
                values[key] = value

        def apply_preset(preset_name: str, stack: tuple[str, ...]) -> None:
            if preset_name in stack:
                errors.append(f"cyclic preset/profile reference: {' -> '.join(stack + (preset_name,))}")
                return
            preset = self.presets.get(preset_name)
            if preset is None:
                if preset_name in self.profiles:
                    apply_profile(preset_name, stack)
                else:
                    errors.append(f"unknown preset {preset_name!r}")
                return
            merge_values(preset.values, f"preset {preset_name}")

        def apply_profile(profile_name: str, stack: tuple[str, ...]) -> None:
            if profile_name in stack:
                errors.append(
                    f"cyclic profile reference: {' -> '.join(stack + (profile_name,))}"
                )
                return
            profile = self.profiles.get(profile_name)
            if profile is None:
                errors.append(f"unknown profile {profile_name!r}")
                return
            next_stack = stack + (profile_name,)
            for parent in profile.extends:
                if parent in self.presets:
                    apply_preset(parent, next_stack)
                elif parent in self.profiles:
                    apply_profile(parent, next_stack)
                else:
                    errors.append(
                        f"profile {profile_name!r}: unknown extends target {parent!r}"
                    )
            merge_values(profile.values, f"profile {profile_name}")

        # Profile values override all inherited presets/profiles.
        apply_profile(name, ())
        return values, warnings, errors

    def resolve_preset_values(self, name: str) -> tuple[dict[str, Any], list[str], list[str]]:
        if name not in self.presets:
            return {}, [], [f"unknown preset {name!r}"]
        values: dict[str, Any] = {}
        warnings: list[str] = []
        for key, value in self.presets[name].values.items():
            if key not in self.by_key:
                warnings.append(f"preset {name}: unknown knob {key!r} ignored")
                continue
            values[key] = value
        return values, warnings, []

    def to_dict(self, *, include_fields: bool = True) -> dict[str, Any]:
        data: dict[str, Any] = {
            "name": self.name,
            "title": self.title,
            "version": self.version,
            "description": self.description,
            "knob_count": len(self.fields),
            "sections": [section.as_dict() for section in self.sections],
            "presets": {name: preset.as_dict() for name, preset in self.presets.items()},
            "profiles": {name: profile.as_dict() for name, profile in self.profiles.items()},
            "warnings": list(self.warnings),
        }
        if self.source_path:
            data["source_path"] = self.source_path
        if include_fields:
            data["fields"] = [knob.describe() for knob in self.fields]
        return data


# ---------------------------------------------------------------------------
# Schema loader
# ---------------------------------------------------------------------------
def _schema_leaf_type(node: Mapping[str, Any]) -> str:
    raw_type = node.get("type")
    if isinstance(raw_type, str):
        return raw_type
    if isinstance(raw_type, list):
        for item in raw_type:
            if item != "null":
                return str(item)
        return str(raw_type[0]) if raw_type else ""
    if "enum" in node:
        values = node.get("enum") or []
        if values and all(isinstance(value, bool) for value in values):
            return "boolean"
        if values and all(isinstance(value, int) and not isinstance(value, bool) for value in values):
            return "integer"
        if values and all(isinstance(value, (int, float)) and not isinstance(value, bool) for value in values):
            return "number"
        if values and all(isinstance(value, str) for value in values):
            return "string"
    default = node.get("default")
    if isinstance(default, bool):
        return "boolean"
    if isinstance(default, int):
        return "integer"
    if isinstance(default, float):
        return "number"
    if isinstance(default, str):
        return "string"
    if isinstance(default, (list, tuple)):
        return "array"
    if isinstance(default, Mapping):
        return "object"
    if "items" in node:
        return "array"
    return ""


def _looks_like_leaf(node: Mapping[str, Any]) -> bool:
    if not isinstance(node, Mapping):
        return False
    if "properties" in node and isinstance(node.get("properties"), Mapping) and node["properties"]:
        return False
    return any(
        marker in node
        for marker in ("type", "enum", "default", "const", "items", "minimum", "maximum", "pattern")
    )


def _merge_schema_nodes(nodes: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    merged: dict[str, Any] = {}
    for node in nodes:
        for key, value in node.items():
            if key == "properties" and isinstance(value, Mapping):
                existing = merged.setdefault("properties", {})
                if isinstance(existing, dict):
                    for prop, child in value.items():
                        existing[prop] = child
            elif key == "allOf" and isinstance(value, list):
                merged["allOf"] = list(merged.get("allOf", [])) + list(value)
            elif key not in merged:
                merged[key] = value
    return merged


def _resolve_schema_node(node: Any, defs: Mapping[str, Any], seen: tuple[str, ...] = ()) -> dict[str, Any]:
    if not isinstance(node, Mapping):
        return {}
    current: dict[str, Any] = dict(node)
    ref = current.get("$ref")
    if isinstance(ref, str) and ref.startswith("#/"):
        parts = [part.replace("~1", "/").replace("~0", "~") for part in ref[2:].split("/")]
        target: Any = None
        if len(parts) >= 2 and parts[0] in ("$defs", "definitions"):
            candidates = [defs.get(parts[1])]
        else:
            candidates = []
            root_holder = defs.get("__root__")
            if isinstance(root_holder, Mapping):
                target = root_holder
                for part in parts:
                    if isinstance(target, Mapping) and part in target:
                        target = target[part]
                    else:
                        target = None
                        break
                candidates = [target]
        target = candidates[0] if candidates else None
        if isinstance(target, Mapping) and ref not in seen:
            resolved = _resolve_schema_node(target, defs, seen + (ref,))
            siblings = {k: v for k, v in current.items() if k != "$ref"}
            if siblings:
                resolved = _merge_schema_nodes((resolved, siblings))
            current = resolved
    all_of = current.get("allOf")
    if isinstance(all_of, list) and all_of:
        parts = [_resolve_schema_node(part, defs, seen) for part in all_of]
        without_allof = {k: v for k, v in current.items() if k != "allOf"}
        current = _merge_schema_nodes([*parts, without_allof])
    for combinator in ("oneOf", "anyOf"):
        options = current.get(combinator)
        if isinstance(options, list) and options and "type" not in current and "properties" not in current:
            resolved_options = [_resolve_schema_node(item, defs, seen) for item in options]
            resolved_options = [item for item in resolved_options if item]
            if resolved_options:
                # Prefer an object branch when present, otherwise merge scalar metadata.
                object_branch = next(
                    (item for item in resolved_options if isinstance(item.get("properties"), Mapping)),
                    None,
                )
                if object_branch is not None:
                    merged = _merge_schema_nodes(resolved_options)
                    merged.update(object_branch)
                    current.update(merged)
                else:
                    enums: list[Any] = []
                    for item in resolved_options:
                        values = item.get("enum")
                        if isinstance(values, list):
                            for value in values:
                                if value not in enums:
                                    enums.append(value)
                    merged = _merge_schema_nodes(resolved_options)
                    if enums:
                        merged["enum"] = enums
                    current.update(merged)
    return current


def _make_knob(
    path: tuple[str, ...],
    node: Mapping[str, Any],
    *,
    order: int,
    section_title: str = "",
    group_title: str = "",
    source: str = "qwan",
) -> KnobField:
    key = ".".join(path)
    section = path[0]
    if len(path) > 2:
        group = ".".join(path[1:-1])
    elif len(path) == 2:
        group = "general"
    else:
        group = ""
    leaf = path[-1]
    schema_type = _schema_leaf_type(node)
    enum_raw = node.get("enum")
    enum_values: tuple[Any, ...] = ()
    if isinstance(enum_raw, list):
        enum_values = tuple(enum_raw)
    elif "const" in node:
        enum_values = (node.get("const"),)

    kind: KnobKind
    if schema_type == "boolean":
        if enum_values and not all(isinstance(value, bool) for value in enum_values):
            kind = KnobKind.SELECT
        else:
            kind = KnobKind.TOGGLE
    elif schema_type == "integer":
        kind = KnobKind.SELECT if enum_values else KnobKind.INTEGER
    elif schema_type == "number":
        kind = KnobKind.SELECT if enum_values else KnobKind.NUMBER
    elif schema_type == "string":
        kind = KnobKind.SELECT if enum_values else KnobKind.TEXT
    elif schema_type == "array":
        kind = KnobKind.ARRAY
    elif schema_type == "object":
        kind = KnobKind.JSON
    else:
        if enum_values:
            kind = KnobKind.SELECT
        else:
            kind = KnobKind.JSON

    default = node.get("default", None)
    if default is None and "default" not in node:
        if kind == KnobKind.TOGGLE:
            default = False
        elif kind == KnobKind.INTEGER:
            default = 0
        elif kind == KnobKind.NUMBER:
            default = 0.0
        elif kind in (KnobKind.TEXT, KnobKind.SELECT):
            default = "" if kind == KnobKind.TEXT else (enum_values[0] if enum_values else "")
        elif kind == KnobKind.ARRAY:
            default = []
        else:
            default = {}
    if kind == KnobKind.ARRAY:
        default = list(default) if isinstance(default, (list, tuple)) else []
    elif kind == KnobKind.JSON and isinstance(default, Mapping):
        default = dict(default)

    items_nodes: list[Mapping[str, Any]] = []
    raw_items = node.get("items")
    if isinstance(raw_items, Mapping):
        items_nodes.append(raw_items)
    elif isinstance(raw_items, list):
        items_nodes.extend(item for item in raw_items if isinstance(item, Mapping))
    item_node = items_nodes[0] if items_nodes else {}
    item_type = _schema_leaf_type(item_node) if item_node else ""
    item_enum_raw = item_node.get("enum") if isinstance(item_node, Mapping) else None
    item_enum = tuple(item_enum_raw) if isinstance(item_enum_raw, list) else ()
    item_default = item_node.get("default") if isinstance(item_node, Mapping) else None

    tags_raw = node.get("tags")
    tags: tuple[str, ...]
    if isinstance(tags_raw, list):
        tags = tuple(str(tag) for tag in tags_raw if str(tag))
    elif isinstance(tags_raw, str):
        tags = (tags_raw,)
    else:
        tags = ()

    description = str(node.get("description") or node.get("$comment") or "")
    label = str(node.get("title") or humanize(leaf))
    if not label:
        label = key

    minimum = _number_or_none(node.get("minimum"))
    maximum = _number_or_none(node.get("maximum"))
    raw_exclusive_min = node.get("exclusiveMinimum")
    raw_exclusive_max = node.get("exclusiveMaximum")
    if isinstance(raw_exclusive_min, bool):
        exclusive_minimum = minimum if raw_exclusive_min else None
    else:
        exclusive_minimum = _number_or_none(raw_exclusive_min)
    if isinstance(raw_exclusive_max, bool):
        exclusive_maximum = maximum if raw_exclusive_max else None
    else:
        exclusive_maximum = _number_or_none(raw_exclusive_max)

    pattern = node.get("pattern")
    if not isinstance(pattern, str) or not pattern:
        pattern = None
    else:
        try:
            re.compile(pattern)
        except re.error:
            pattern = None

    field_adv = bool(node.get("x-advanced") or node.get("advanced"))
    field_restart = bool(node.get("x-restart-required") or node.get("restart_required"))
    field_sensitive = bool(node.get("x-sensitive") or node.get("sensitive"))
    field_path = bool(node.get("x-path") or node.get("path"))

    return KnobField(
        key=key,
        label=label,
        section=section,
        group=group,
        kind=kind,
        default=default,
        description=description,
        example=node.get("example", None),
        tags=tags,
        enum=enum_values if kind == KnobKind.SELECT or enum_values else (),
        minimum=minimum,
        maximum=maximum,
        exclusive_minimum=exclusive_minimum,
        exclusive_maximum=exclusive_maximum,
        min_length=_int_or_none(node.get("minLength")),
        max_length=_int_or_none(node.get("maxLength")),
        pattern=pattern,
        min_items=_int_or_none(node.get("minItems")),
        max_items=_int_or_none(node.get("maxItems")),
        unique_items=bool(node.get("uniqueItems", False)),
        multiple_of=_number_or_none(node.get("multipleOf")),
        integer=(kind == KnobKind.INTEGER or bool(node.get("x-integer", False))),
        item_type=item_type,
        item_enum=item_enum,
        item_default=item_default,
        source=source,
        order=order,
        advanced=field_adv,
        restart_required=field_restart,
        sensitive=field_sensitive,
        path=field_path,
        schema_type=schema_type,
    )


def _number_or_none(value: Any) -> Optional[float]:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, str):
        try:
            return float(value) if any(ch in value for ch in ".eE") else int(value)
        except ValueError:
            return None
    return None


def _int_or_none(value: Any) -> Optional[int]:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            return None
    return None


def load_qwan_schema(path: Optional["str | os.PathLike[str]"] = None) -> KnobCatalog:
    """Load and flatten ``qwan.schema.json`` into a :class:`KnobCatalog`."""

    schema_path = resolve_schema_path(path)
    try:
        text = schema_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise KnobSchemaError(f"could not read knob schema {schema_path}: {exc}") from None
    try:
        raw = json.loads(text)
    except ValueError as exc:
        raise KnobSchemaError(f"could not parse knob schema {schema_path}: {exc}") from None
    if not isinstance(raw, Mapping):
        raise KnobSchemaError("knob schema root must be a JSON object")
    return catalog_from_json_schema(raw, source_path=str(schema_path))


def catalog_from_json_schema(
    raw: Mapping[str, Any], *, source_path: Optional[str] = None
) -> KnobCatalog:
    """Flatten an already-parsed JSON Schema object into a catalogue."""

    defs: dict[str, Any] = {}
    if isinstance(raw.get("$defs"), Mapping):
        defs.update(raw["$defs"])
    if isinstance(raw.get("definitions"), Mapping):
        defs.update(raw["definitions"])
    defs["__root__"] = raw

    warnings: list[str] = []
    section_meta: dict[str, tuple[str, str]] = {}
    group_meta: dict[tuple[str, str], tuple[str, str]] = {}
    fields: list[KnobField] = []
    order_counter = 0

    def walk(node: Any, path: tuple[str, ...], last_section: str = "", last_group: str = "") -> None:
        nonlocal order_counter
        resolved = _resolve_schema_node(node, defs)
        if not resolved:
            return
        props = resolved.get("properties")
        if isinstance(props, Mapping) and props:
            description = str(resolved.get("description") or resolved.get("title") or "")
            section_title = last_section
            group_title = last_group
            if len(path) == 0:
                section_title = str(resolved.get("title") or "")
            elif len(path) == 1:
                section_name = path[0]
                title = str(resolved.get("title") or humanize(section_name))
                section_meta[section_name] = (title, description)
                section_title = title
            elif len(path) == 2:
                section_name, group_name = path[0], path[1]
                title = str(resolved.get("title") or humanize(group_name))
                group_meta[(section_name, group_name)] = (title, description)
                group_title = title
            else:
                section_name = path[0]
                group_name = ".".join(path[1:])
                title = str(resolved.get("title") or humanize(path[-1]))
                group_meta[(section_name, group_name)] = (title, description)
                group_title = title
            for key, child in props.items():
                walk(child, path + (str(key),), section_title, group_title)
            return
        if not path:
            return
        if not _looks_like_leaf(resolved):
            return
        section_name = path[0]
        if len(path) == 2:
            # leaf directly under a section; use a synthetic "general" group
            group_name = "general"
            group_key_for_meta = "general"
        elif len(path) == 3:
            group_key_for_meta = path[1]
            group_name = path[1]
        else:
            group_name = ".".join(path[1:-1])
            group_key_for_meta = group_name
        if section_name not in section_meta:
            section_meta[section_name] = (humanize(section_name), "")
        if (section_name, group_key_for_meta) not in group_meta:
            group_meta[(section_name, group_key_for_meta)] = (humanize(group_key_for_meta), "")

        knob = _make_knob(
            path,
            resolved,
            order=order_counter,
            section_title=section_meta[section_name][0],
            group_title=group_meta[(section_name, group_name)][0],
            source="qwan",
        )
        order_counter += 1
        fields.append(knob)

    top_props = raw.get("properties")
    if not isinstance(top_props, Mapping):
        raise KnobSchemaError("knob schema has no top-level properties")
    for section_key, section_node in top_props.items():
        section_name = str(section_key)
        resolved = _resolve_schema_node(section_node, defs)
        if not isinstance(resolved.get("properties"), Mapping) or not resolved.get("properties"):
            # Empty placeholder groups such as __CHUNK__ are ignored.
            if section_name.startswith("__"):
                continue
        walk(section_node, (section_name,))

    presets: dict[str, KnobPreset] = {}
    raw_presets = raw.get("x-qwan-presets")
    if isinstance(raw_presets, Mapping):
        for name, node in raw_presets.items():
            if not isinstance(node, Mapping):
                continue
            values = node.get("values")
            presets[str(name)] = KnobPreset(
                name=str(name),
                description=str(node.get("description") or ""),
                values=dict(values) if isinstance(values, Mapping) else {},
            )
    profiles: dict[str, KnobProfile] = {}
    raw_profiles = raw.get("x-qwan-profiles")
    if isinstance(raw_profiles, Mapping):
        for name, node in raw_profiles.items():
            if not isinstance(node, Mapping):
                continue
            values = node.get("values")
            extends_raw = node.get("extends")
            if isinstance(extends_raw, str):
                extends: tuple[str, ...] = (extends_raw,)
            elif isinstance(extends_raw, list):
                extends = tuple(str(item) for item in extends_raw)
            else:
                extends = ()
            profiles[str(name)] = KnobProfile(
                name=str(name),
                description=str(node.get("description") or ""),
                extends=extends,
                values=dict(values) if isinstance(values, Mapping) else {},
            )

    declared = raw.get("x-qwan-knob-count")
    declared_count = int(declared) if isinstance(declared, (int, float)) and not isinstance(declared, bool) else None
    if declared_count is not None and declared_count != len(fields):
        warnings.append(
            f"schema declares {declared_count} knobs but {len(fields)} were loaded"
        )

    sections = _sections_from_meta(fields, section_meta, group_meta)
    version = str(
        raw.get("x-qwan-schema-version")
        or raw.get("version")
        or (raw.get("properties", {}).get("project", {}).get("properties", {}).get("identity", {}).get("properties", {}).get("schema_version", {}).get("default", ""))
        or ""
    )
    return KnobCatalog(
        fields,
        sections=sections,
        presets=presets,
        profiles=profiles,
        name=str(raw.get("$id") or "qwan"),
        version=version,
        title=str(raw.get("title") or "QWAN Settings"),
        description=str(raw.get("description") or ""),
        declared_knob_count=declared_count,
        warnings=warnings,
        source_path=source_path,
    )


def _sections_from_meta(
    fields: Sequence[KnobField],
    section_meta: Mapping[str, tuple[str, str]],
    group_meta: Mapping[tuple[str, str], tuple[str, str]],
) -> list[KnobSection]:
    section_order: list[str] = []
    grouped: dict[str, dict[str, list[KnobField]]] = {}
    for knob in fields:
        if knob.section not in grouped:
            grouped[knob.section] = {}
            section_order.append(knob.section)
        grouped[knob.section].setdefault(knob.group, []).append(knob)
    sections: list[KnobSection] = []
    for order, section_name in enumerate(section_order):
        title, description = section_meta.get(section_name, (humanize(section_name), ""))
        groups: list[KnobGroup] = []
        for group_name, knobs in grouped[section_name].items():
            g_title, g_desc = group_meta.get(
                (section_name, group_name), (humanize(group_name), "")
            )
            groups.append(
                KnobGroup(
                    name=group_name,
                    title=g_title,
                    section=section_name,
                    description=g_desc,
                    knobs=tuple(knobs),
                )
            )
        sections.append(
            KnobSection(
                name=section_name,
                title=title,
                description=description,
                order=order,
                groups=tuple(groups),
            )
        )
    return sections


# ---------------------------------------------------------------------------
# Adapter for the Studio preference schema (studio.settings.schema)
# ---------------------------------------------------------------------------
def catalog_from_studio_schema(schema: Any) -> KnobCatalog:
    """Adapt a ``studio.settings.schema.SettingsSchema`` into knob records."""

    fields: list[KnobField] = []
    for order, item in enumerate(getattr(schema, "fields", ())):
        kind_value = getattr(getattr(item, "kind", None), "value", str(getattr(item, "kind", "")))
        if kind_value == "toggle":
            kind = KnobKind.TOGGLE
        elif kind_value == "select":
            kind = KnobKind.SELECT
        elif kind_value == "number":
            kind = KnobKind.INTEGER if getattr(item, "integer", False) else KnobKind.NUMBER
        else:
            kind = KnobKind.TEXT
        enum_values = tuple(
            getattr(choice, "value", choice) for choice in getattr(item, "choices", ())
        )
        tags = tuple(str(tag) for tag in getattr(item, "tags", ())) + tuple(
            str(name) for name in getattr(item, "env_names", ())
        )
        key = str(getattr(item, "key", ""))
        category = str(getattr(item, "category", "studio"))
        fields.append(
            KnobField(
                key=key,
                label=str(getattr(item, "label", key) or key),
                section=category,
                group=category,
                kind=kind,
                default=copy.deepcopy(getattr(item, "default", None)),
                description=str(getattr(item, "description", "") or ""),
                tags=tags,
                enum=enum_values if kind == KnobKind.SELECT else (),
                minimum=getattr(item, "minimum", None),
                maximum=getattr(item, "maximum", None),
                min_length=getattr(item, "min_length", None),
                max_length=getattr(item, "max_length", None),
                pattern=getattr(item, "pattern", None),
                integer=bool(getattr(item, "integer", False)),
                source="studio",
                order=order,
                advanced=bool(getattr(item, "advanced", False)),
                restart_required=bool(getattr(item, "restart_required", False)),
                sensitive=bool(getattr(item, "sensitive", False)),
                path=bool(getattr(item, "path", False)),
                schema_type=kind_value,
            )
        )
    section_meta: dict[str, tuple[str, str]] = {}
    for category in getattr(schema, "category_list", lambda: [])():
        section_meta[str(getattr(category, "name", ""))] = (
            str(getattr(category, "title", "") or humanize(str(getattr(category, "name", "")))),
            str(getattr(category, "description", "") or ""),
        )
    group_meta = {
        (knob.section, knob.group): (humanize(knob.group), "") for knob in fields
    }
    return KnobCatalog(
        fields,
        sections=_sections_from_meta(fields, section_meta, group_meta),
        name="qwan-studio-preferences",
        version=str(getattr(schema, "version", 1)),
        title="QWAN Studio Preferences",
        description="Studio appearance, terminal, editor, paths, model and runtime preferences.",
        source_path=None,
    )


def merge_catalogs(*catalogs: KnobCatalog, name: Optional[str] = None, title: Optional[str] = None) -> KnobCatalog:
    """Merge catalogues preserving order; duplicate keys keep the first field."""

    fields: list[KnobField] = []
    seen: set[str] = set()
    presets: dict[str, KnobPreset] = {}
    profiles: dict[str, KnobProfile] = {}
    warnings: list[str] = []
    sections: list[KnobSection] = []
    section_names: set[str] = set()
    for catalog in catalogs:
        if catalog is None:
            continue
        for knob in catalog.fields:
            if knob.key in seen:
                warnings.append(f"duplicate knob {knob.key!r} ignored during merge")
                continue
            seen.add(knob.key)
            fields.append(knob)
        for preset_name, preset in catalog.presets.items():
            presets.setdefault(preset_name, preset)
        for profile_name, profile in catalog.profiles.items():
            profiles.setdefault(profile_name, profile)
        warnings.extend(catalog.warnings)
        for section in catalog.sections:
            if section.name in section_names:
                existing = next(item for item in sections if item.name == section.name)
                existing_keys = {knob.key for group in existing.groups for knob in group.knobs}
                extra_groups = tuple(
                    KnobGroup(
                        name=group.name,
                        title=group.title,
                        section=group.section,
                        description=group.description,
                        knobs=tuple(knob for knob in group.knobs if knob.key not in existing_keys),
                    )
                    for group in section.groups
                    if any(knob.key not in existing_keys for knob in group.knobs)
                )
                if extra_groups:
                    index = sections.index(existing)
                    sections[index] = KnobSection(
                        name=existing.name,
                        title=existing.title,
                        description=existing.description,
                        order=existing.order,
                        groups=existing.groups + extra_groups,
                    )
            else:
                section_names.add(section.name)
                sections.append(section)
    first = next((catalog for catalog in catalogs if catalog is not None), None)
    return KnobCatalog(
        fields,
        sections=sections,
        presets=presets,
        profiles=profiles,
        name=name or (first.name if first else "qwan"),
        version=first.version if first else "",
        title=title or (first.title if first else "QWAN Settings"),
        description=first.description if first else "",
        declared_knob_count=sum(catalog.declared_knob_count or 0 for catalog in catalogs if catalog),
        warnings=warnings,
        source_path=first.source_path if first else None,
    )


def fallback_catalog() -> KnobCatalog:
    """Small built-in catalogue used only when no schema file is available."""

    builtins = (
        ("appearance.theme", "Theme", "appearance", "appearance", KnobKind.SELECT, "auto", ("auto", "midnight", "dawn", "high-contrast", "monochrome", "amber")),
        ("appearance.accent", "Accent colour", "appearance", "appearance", KnobKind.SELECT, "cyan", ("cyan", "blue", "magenta", "green", "amber")),
        ("appearance.show_icons", "Show icons", "appearance", "appearance", KnobKind.TOGGLE, True, ()),
        ("terminal.reduced_motion", "Reduced motion", "terminal", "terminal", KnobKind.TOGGLE, False, ()),
        ("terminal.bell", "Terminal bell", "terminal", "terminal", KnobKind.TOGGLE, False, ()),
        ("editor.tab_width", "Tab width", "editor", "editor", KnobKind.INTEGER, 4, ()),
        ("editor.word_wrap", "Word wrap", "editor", "editor", KnobKind.TOGGLE, True, ()),
        ("paths.workspace", "Workspace directory", "paths", "paths", KnobKind.TEXT, "", ()),
        ("runtime.threads", "Worker threads", "runtime", "runtime", KnobKind.INTEGER, 0, ()),
        ("runtime.log_level", "Log level", "runtime", "runtime", KnobKind.SELECT, "info", ("error", "warn", "info", "debug")),
        ("runtime.offline_only", "Offline only", "runtime", "runtime", KnobKind.TOGGLE, True, ()),
        ("advanced.dev_mode", "Developer mode", "advanced", "advanced", KnobKind.TOGGLE, False, ()),
    )
    fields: list[KnobField] = []
    for order, (key, label, section, group, kind, default, enum) in enumerate(builtins):
        fields.append(
            KnobField(
                key=key,
                label=label,
                section=section,
                group=group,
                kind=kind,
                default=default,
                description=f"Built-in fallback knob for {label.lower()}.",
                enum=tuple(enum) if kind == KnobKind.SELECT else (),
                tags=(section,),
                source="fallback",
                order=order,
                schema_type=kind.value,
                integer=(kind == KnobKind.INTEGER),
                minimum=1 if key == "editor.tab_width" else (0 if kind == KnobKind.INTEGER else None),
                maximum=16 if key == "editor.tab_width" else None,
            )
        )
    warnings = ("schema/qwan.schema.json unavailable; using built-in fallback catalogue",)
    return KnobCatalog(
        fields,
        name="qwan-fallback",
        title="QWAN Settings (fallback)",
        description="Minimal built-in fallback settings catalogue.",
        warnings=warnings,
    )


def load_catalog(
    path: Optional["str | os.PathLike[str]"] = None,
    *,
    fallback: bool = True,
    include_studio: bool = False,
    studio_schema: Any = None,
) -> KnobCatalog:
    """Convenience loader used by the controller and UI.

    Falls back to Studio preferences / built-in fields when the JSON schema
    cannot be read and ``fallback`` is true; explicit missing paths still raise
    when ``fallback`` is false.
    """

    catalog: Optional[KnobCatalog] = None
    warnings: list[str] = []
    try:
        catalog = load_qwan_schema(path)
    except KnobSchemaError as exc:
        if not fallback:
            raise
        warnings.append(str(exc))
        studio_catalog: Optional[KnobCatalog] = None
        if studio_schema is not None or include_studio:
            try:
                if studio_schema is None:
                    from ..schema import DEFAULT_SETTINGS_SCHEMA  # local import

                    studio_schema = DEFAULT_SETTINGS_SCHEMA
                studio_catalog = catalog_from_studio_schema(studio_schema)
            except Exception:
                studio_catalog = None
        if studio_catalog is not None and studio_catalog.fields:
            catalog = studio_catalog
        else:
            catalog = fallback_catalog()
        catalog = KnobCatalog(
            catalog.fields,
            sections=catalog.sections,
            presets=catalog.presets,
            profiles=catalog.profiles,
            name=catalog.name,
            version=catalog.version,
            title=catalog.title,
            description=catalog.description,
            declared_knob_count=catalog.declared_knob_count,
            warnings=tuple(warnings) + tuple(catalog.warnings),
            source_path=catalog.source_path,
        )
    if include_studio:
        studio_schema = studio_schema
        if studio_schema is None:
            try:
                from ..schema import DEFAULT_SETTINGS_SCHEMA  # local import

                studio_schema = DEFAULT_SETTINGS_SCHEMA
            except Exception:
                studio_schema = None
        if studio_schema is not None:
            studio_catalog = catalog_from_studio_schema(studio_schema)
            catalog = merge_catalogs(catalog, studio_catalog)
    return catalog


__all__ = [
    "KnobCatalog",
    "KnobField",
    "KnobGroup",
    "KnobKind",
    "KnobPreset",
    "KnobProfile",
    "KnobSchemaError",
    "KnobSection",
    "KnobValidationError",
    "catalog_from_json_schema",
    "catalog_from_studio_schema",
    "default_schema_path",
    "fallback_catalog",
    "humanize",
    "load_catalog",
    "load_qwan_schema",
    "merge_catalogs",
    "resolve_schema_path",
]
