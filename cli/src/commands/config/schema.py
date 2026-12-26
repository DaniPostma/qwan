"""Schema registry and validation for QWAN configuration.

The schema is the single source of truth for:

* canonical keys (``section.key`` plus the top-level ``profile`` key),
* implicit value types, defaults, choices, and numeric/string constraints,
* environment variable mapping (including legacy/short aliases), and
* human-readable descriptions used by ``config list`` and the TUI.

Validation is intentionally strict: unknown keys and out-of-range values are
rejected with a structured :class:`~.errors.Diagnostic` instead of being
silently ignored.
"""

from __future__ import annotations

import copy
import difflib
import json
import math
import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Optional

from .errors import (
    CHOICE_ERROR,
    ConfigKeyError,
    ConfigValidationError,
    Diagnostic,
    LENGTH_ERROR,
    PATTERN_ERROR,
    RANGE_ERROR,
    TYPE_ERROR,
    UNKNOWN_KEY,
    diag,
)

SCALAR_TYPES = ("string", "path", "bool", "int", "float", "enum")
ITEM_TYPES = ("string", "path", "bool", "int", "float", "enum")


def _type_name(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "float"
    if isinstance(value, str):
        return "string"
    if isinstance(value, (list, tuple)):
        return "array"
    if isinstance(value, Mapping):
        return "table"
    return type(value).__name__


def _fail(
    code: str,
    message: str,
    *,
    key: Optional[str] = None,
    value: Any = None,
    hint: Optional[str] = None,
) -> ConfigValidationError:
    return ConfigValidationError(
        message,
        [diag(code, message, key=key, value=value, hint=hint)],
    )


_TRUE_STRINGS = {"true", "yes", "on", "1", "y", "t"}
_FALSE_STRINGS = {"false", "no", "off", "0", "n", "f"}


def parse_bool(value: Any, *, key: Optional[str] = None) -> bool:
    """Parse a boolean from a Python bool or a CLI/env string."""

    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in _TRUE_STRINGS:
            return True
        if lowered in _FALSE_STRINGS:
            return False
        raise _fail(
            TYPE_ERROR,
            f"expected a boolean (true/false), got {value!r}",
            key=key,
            value=value,
            hint="use true/false, yes/no, on/off, or 1/0",
        )
    raise _fail(
        TYPE_ERROR,
        f"expected a boolean, got {_type_name(value)}",
        key=key,
        value=value,
    )


def parse_int(value: Any, *, key: Optional[str] = None) -> int:
    if isinstance(value, bool):
        raise _fail(TYPE_ERROR, "expected an integer, got boolean", key=key, value=value)
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if math.isfinite(value) and value.is_integer():
            return int(value)
        raise _fail(TYPE_ERROR, f"expected an integer, got float {value!r}", key=key, value=value)
    if isinstance(value, str):
        text = value.strip()
        try:
            if text.lower().startswith(("0x", "+0x", "-0x")):
                return int(text, 16)
            if text.lower().startswith(("0o", "+0o", "-0o")):
                return int(text, 8)
            if text.lower().startswith(("0b", "+0b", "-0b")):
                return int(text, 2)
            return int(text, 10)
        except ValueError:
            pass
    raise _fail(TYPE_ERROR, f"expected an integer, got {value!r}", key=key, value=value)


def parse_float(value: Any, *, key: Optional[str] = None) -> float:
    if isinstance(value, bool):
        raise _fail(TYPE_ERROR, "expected a number, got boolean", key=key, value=value)
    if isinstance(value, (int, float)):
        number = float(value)
    elif isinstance(value, str):
        try:
            number = float(value.strip())
        except ValueError:
            raise _fail(TYPE_ERROR, f"expected a number, got {value!r}", key=key, value=value) from None
    else:
        raise _fail(TYPE_ERROR, f"expected a number, got {_type_name(value)}", key=key, value=value)
    if not math.isfinite(number):
        raise _fail(TYPE_ERROR, "number must be finite", key=key, value=value)
    return number


def parse_list(value: Any, *, key: Optional[str] = None) -> list[Any]:
    """Parse a list from a Python sequence, JSON array, or CSV string.

    An empty string parses to an empty list.  Commas inside JSON strings are
    handled because any input beginning with ``[`` is parsed as JSON first.
    """

    if isinstance(value, (list, tuple)):
        return list(value)
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return []
        if text.startswith("["):
            try:
                parsed = json.loads(text)
            except json.JSONDecodeError as exc:
                raise _fail(
                    TYPE_ERROR,
                    f"invalid JSON array: {exc.msg}",
                    key=key,
                    value=value,
                    hint='use e.g. ["a", "b"] or a,b',
                ) from None
            if not isinstance(parsed, list):
                raise _fail(TYPE_ERROR, "expected a JSON array", key=key, value=value)
            return parsed
        return [part.strip() for part in text.split(",") if part.strip()]
    raise _fail(TYPE_ERROR, f"expected a list, got {_type_name(value)}", key=key, value=value)


def TypeError_error() -> str:
    # Kept as a tiny helper so callers do not shadow the builtin ``TypeError``.
    return TYPE_ERROR


def parse_dict(value: Any, *, key: Optional[str] = None) -> dict[str, str]:
    """Parse a string->string table from JSON object, ``k=v`` CSV, or mapping."""

    if isinstance(value, Mapping):
        out: dict[str, str] = {}
        for raw_key, raw_val in value.items():
            if not isinstance(raw_key, str) or not raw_key.strip():
                raise _fail(TYPE_ERROR, "table keys must be non-empty strings", key=key, value=value)
            if not isinstance(raw_val, str):
                raise _fail(
                    TYPE_ERROR,
                    f"table values must be strings (key {raw_key!r} has {_type_name(raw_val)})",
                    key=key,
                    value=value,
                )
            out[raw_key] = raw_val
        return out
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return {}
        if text.startswith("{"):
            try:
                parsed = json.loads(text)
            except json.JSONDecodeError as exc:
                raise _fail(
                    TYPE_ERROR,
                    f"invalid JSON object: {exc.msg}",
                    key=key,
                    value=value,
                    hint='use e.g. {"k":"v"} or k=v,k2=v2',
                ) from None
            if not isinstance(parsed, dict):
                raise _fail(TYPE_ERROR, "expected a JSON object", key=key, value=value)
            return parse_dict(parsed, key=key)
        out = {}
        for part in text.split(","):
            chunk = part.strip()
            if not chunk:
                continue
            if "=" not in chunk:
                raise _fail(
                    TYPE_ERROR,
                    f"invalid table entry {chunk!r}",
                    key=key,
                    value=value,
                    hint="use comma-separated key=value entries",
                )
            entry_key, entry_val = chunk.split("=", 1)
            entry_key = entry_key.strip()
            if not entry_key:
                raise _fail(TYPE_ERROR, "table entry has an empty key", key=key, value=value)
            out[entry_key] = entry_val.strip()
        return out
    raise _fail(TYPE_ERROR, f"expected a table, got {_type_name(value)}", key=key, value=value)


def coerce_scalar(
    value: Any,
    *,
    type_name: str,
    key: Optional[str],
    choices: Iterable[str] = (),
    item_choices: Iterable[str] = (),
    nullable: bool = False,
    empty_is_none: bool = False,
) -> Any:
    """Coerce one scalar value according to a schema type."""

    choice_list = tuple(choices)
    if value is None or (empty_is_none and value == ""):
        if nullable:
            return None
        raise _fail(TYPE_ERROR, "value may not be empty or null", key=key, value=value)
    if type_name == "string" or type_name == "path":
        if not isinstance(value, str):
            raise _fail(TYPE_ERROR, f"expected a string, got {_type_name(value)}", key=key, value=value)
        if type_name == "path":
            if not value.strip():
                raise _fail(TYPE_ERROR, "path may not be empty", key=key, value=value)
            if "\x00" in value:
                raise _fail(TYPE_ERROR, "path contains a NUL byte", key=key, value=value)
        return value
    if type_name == "bool":
        return parse_bool(value, key=key)
    if type_name == "int":
        return parse_int(value, key=key)
    if type_name == "float":
        return parse_float(value, key=key)
    if type_name == "enum":
        if not isinstance(value, str):
            raise _fail(
                CHOICE_ERROR,
                f"expected one of {', '.join(choice_list)}; got {_type_name(value)}",
                key=key,
                value=value,
            )
        if value not in choice_list:
            raise _fail(
                CHOICE_ERROR,
                f"invalid value {value!r}; expected one of: {', '.join(choice_list)}",
                key=key,
                value=value,
                hint=f"choices: {', '.join(choice_list)}",
            )
        return value
    raise _fail(TYPE_ERROR, f"unsupported schema type {type_name!r}", key=key, value=value)


@dataclass(frozen=True)
class FieldSpec:
    """Specification for one config key."""

    key: str
    type: str
    default: Any = None
    description: str = ""
    choices: tuple[str, ...] = ()
    env: Optional[str] = None
    env_aliases: tuple[str, ...] = ()
    min: Optional[float] = None
    max: Optional[float] = None
    min_length: Optional[int] = None
    max_length: Optional[int] = None
    pattern: Optional[str] = None
    item_type: str = "string"
    item_choices: tuple[str, ...] = ()
    nullable: bool = False
    empty_is_none: bool = False
    restart_required: bool = False
    sensitive: bool = False
    deprecated: bool = False
    section: Optional[str] = field(init=False, default=None)
    name: str = field(init=False, default="")
    env_var: str = field(init=False, default="")

    def __post_init__(self) -> None:
        parts = self.key.split(".")
        if len(parts) == 1:
            object.__setattr__(self, "section", None)
            object.__setattr__(self, "name", parts[0])
        else:
            object.__setattr__(self, "section", ".".join(parts[:-1]))
            object.__setattr__(self, "name", parts[-1])
        env_name = self.env
        if env_name is None:
            env_name = "QWAN_" + self.key.replace(".", "_").replace("-", "_").upper()
        object.__setattr__(self, "env_var", env_name)
        if self.choices and self.type in ("enum", "list") and self.type == "enum":
            if self.default is not None and self.default not in self.choices:
                raise ValueError(f"schema default for {self.key} is not in choices")
        if self.type == "list" and self.item_type not in ITEM_TYPES:
            raise ValueError(f"invalid list item type {self.item_type!r} for {self.key}")
        if self.type not in SCALAR_TYPES + ("list", "dict"):
            raise ValueError(f"invalid schema type {self.type!r} for {self.key}")

    @property
    def env_names(self) -> tuple[str, ...]:
        names = [self.env_var]
        for alias in self.env_aliases:
            if alias and alias not in names:
                names.append(alias)
        return tuple(names)

    @property
    def type_label(self) -> str:
        if self.type == "enum":
            return "choice(" + "|".join(self.choices) + ")"
        if self.type == "list":
            return f"list<{self.item_type}>"
        if self.type == "dict":
            return "table<string,string>"
        return self.type

    def coerce(self, value: Any) -> Any:
        """Validate and coerce a raw value (from file, env, or CLI)."""

        if value is None:
            if self.nullable:
                return None
            raise _fail(TYPE_ERROR, "value may not be null", key=self.key)
        if self.empty_is_none and value == "":
            if self.nullable:
                return None
            raise _fail(TYPE_ERROR, "value may not be empty", key=self.key)

        if self.type == "list":
            raw_items = parse_list(value, key=self.key)
            coerced: list[Any] = []
            for index, item in enumerate(raw_items):
                item_key = f"{self.key}[{index}]"
                coerced.append(
                    coerce_scalar(
                        item,
                        type_name=self.item_type,
                        key=item_key,
                        choices=self.item_choices,
                        item_choices=(),
                        nullable=False,
                    )
                )
            result: Any = coerced
        elif self.type == "dict":
            result = parse_dict(value, key=self.key)
        else:
            result = coerce_scalar(
                value,
                type_name=self.type,
                key=self.key,
                choices=self.choices,
                item_choices=self.item_choices,
                nullable=self.nullable,
                empty_is_none=self.empty_is_none,
            )
            if result is None:
                return None

        # Constraints
        if self.type in ("int", "float") and result is not None:
            if self.min is not None and result < self.min:
                raise _fail(
                    RANGE_ERROR,
                    f"value {result} is below the minimum {self.min}",
                    key=self.key,
                    value=value,
                    hint=f"allowed range: {self.min}..{self.max if self.max is not None else 'inf'}",
                )
            if self.max is not None and result > self.max:
                raise _fail(
                    RANGE_ERROR,
                    f"value {result} is above the maximum {self.max}",
                    key=self.key,
                    value=value,
                    hint=f"allowed range: {self.min if self.min is not None else '-inf'}..{self.max}",
                )
        if self.type in ("string", "path") and result is not None:
            self._check_text(result, value)
        if self.type == "list":
            if self.min_length is not None and len(result) < self.min_length:
                raise _fail(
                    LENGTH_ERROR,
                    f"list needs at least {self.min_length} item(s), got {len(result)}",
                    key=self.key,
                    value=value,
                )
            if self.max_length is not None and len(result) > self.max_length:
                raise _fail(
                    LENGTH_ERROR,
                    f"list allows at most {self.max_length} item(s), got {len(result)}",
                    key=self.key,
                    value=value,
                )
        return result

    def _check_text(self, text: str, original: Any) -> None:
        if self.min_length is not None and len(text) < self.min_length:
            raise _fail(
                LENGTH_ERROR,
                f"value must be at least {self.min_length} character(s)",
                key=self.key,
                value=original,
            )
        if self.max_length is not None and len(text) > self.max_length:
            raise _fail(
                LENGTH_ERROR,
                f"value must be at most {self.max_length} character(s)",
                key=self.key,
                value=original,
            )
        if self.pattern is not None and re.fullmatch(self.pattern, text) is None:
            raise _fail(
                PATTERN_ERROR,
                f"value {text!r} does not match required pattern {self.pattern}",
                key=self.key,
                value=original,
                hint=f"must match {self.pattern}",
            )

    def is_default(self, value: Any) -> bool:
        return value == self.default

    def describe(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "key": self.key,
            "section": self.section,
            "name": self.name,
            "type": self.type,
            "type_label": self.type_label,
            "default": copy.deepcopy(self.default),
            "description": self.description,
            "env": list(self.env_names),
            "nullable": self.nullable,
        }
        if self.choices:
            data["choices"] = list(self.choices)
        if self.type == "list":
            data["item_type"] = self.item_type
            if self.item_choices:
                data["item_choices"] = list(self.item_choices)
        for attr in ("min", "max", "min_length", "max_length", "pattern"):
            val = getattr(self, attr)
            if val is not None:
                data[attr] = val
        if self.restart_required:
            data["restart_required"] = True
        if self.sensitive:
            data["sensitive"] = True
        if self.deprecated:
            data["deprecated"] = True
        return data


@dataclass(frozen=True)
class SectionSpec:
    """Display metadata for a config section."""

    name: str
    title: str
    description: str = ""
    order: int = 100


class ConfigSchema:
    """Registry of sections and fields with validation helpers."""

    def __init__(
        self,
        fields: Iterable[FieldSpec],
        sections: Iterable[SectionSpec] = (),
        *,
        name: str = "qwan",
        version: int = 1,
        profile_key: str = "profile",
    ) -> None:
        self.name = name
        self.version = version
        self.profile_key = profile_key
        self._fields: list[FieldSpec] = list(fields)
        self._by_key: dict[str, FieldSpec] = {}
        for spec in self._fields:
            if spec.key in self._by_key:
                raise ValueError(f"duplicate schema key {spec.key!r}")
            self._by_key[spec.key] = spec
        if profile_key not in self._by_key:
            raise ValueError(f"schema must define profile key {profile_key!r}")
        self._sections: dict[str, SectionSpec] = {}
        for section in sections:
            self._sections[section.name] = section
        for spec in self._fields:
            if spec.section is not None and spec.section not in self._sections:
                self._sections[spec.section] = SectionSpec(
                    name=spec.section,
                    title=spec.section.replace("_", " ").title(),
                    order=1000,
                )

    # -- registry access -------------------------------------------------
    def fields(self) -> list[FieldSpec]:
        return list(self._fields)

    def keys(self) -> list[str]:
        return [spec.key for spec in self._fields]

    def sections(self) -> list[SectionSpec]:
        return sorted(self._sections.values(), key=lambda s: (s.order, s.name))

    def section_for(self, key: str) -> Optional[str]:
        return self._by_key[key].section

    def fields_by_section(self) -> list[tuple[SectionSpec, list[FieldSpec]]]:
        grouped: list[tuple[SectionSpec, list[FieldSpec]]] = []
        # Root-level fields (profile) come first.
        root = [spec for spec in self._fields if spec.section is None]
        for spec in root:
            section = SectionSpec(name="", title="General", description="Top-level settings", order=-10)
            grouped.append((section, [spec]))
            break
        for section in self.sections():
            fields = [spec for spec in self._fields if spec.section == section.name]
            if fields:
                grouped.append((section, fields))
        return grouped

    def __contains__(self, key: object) -> bool:
        return key in self._by_key

    def __iter__(self):
        return iter(self._fields)

    def __len__(self) -> int:
        return len(self._fields)

    def get(self, key: str) -> FieldSpec:
        try:
            return self._by_key[key]
        except KeyError:
            raise ConfigKeyError(
                f"unknown config key {key!r}",
                [
                    diag(
                        UNKNOWN_KEY,
                        f"unknown config key {key!r}",
                        key=key,
                        hint=self.suggest_hint(key),
                    )
                ],
            ) from None

    def find(self, key: str) -> Optional[FieldSpec]:
        return self._by_key.get(key)

    def ensure_key(self, key: str) -> FieldSpec:
        if key == self.profile_key:
            return self._by_key[key]
        if not isinstance(key, str) or not key.strip():
            raise ConfigKeyError(
                "config key may not be empty",
                [diag(UNKNOWN_KEY, "config key may not be empty", key=key)],
            )
        if key not in self._by_key:
            raise ConfigKeyError(
                f"unknown config key {key!r}",
                [
                    diag(
                        UNKNOWN_KEY,
                        f"unknown config key {key!r}",
                        key=key,
                        hint=self.suggest_hint(key),
                    )
                ],
            )
        return self._by_key[key]

    def normalize_key(self, key: str) -> str:
        """Normalize case and surrounding whitespace for CLI convenience."""

        normalized = key.strip()
        if normalized in self._by_key:
            return normalized
        lowered = normalized.lower()
        if lowered in self._by_key:
            return lowered
        return normalized

    def suggest(self, key: str, limit: int = 5) -> list[str]:
        matches = difflib.get_close_matches(key, self.keys(), n=limit, cutoff=0.55)
        if not matches and "." in key:
            section = key.split(".", 1)[0]
            same = [candidate for candidate in self.keys() if candidate.startswith(section + ".")]
            matches = difflib.get_close_matches(key, same, n=limit, cutoff=0.4)
        return matches

    def suggest_hint(self, key: str) -> Optional[str]:
        matches = self.suggest(key)
        if matches:
            return "did you mean: " + ", ".join(matches) + "?"
        return "run 'qwan config list' to see all available keys"

    def coerce(self, key: str, value: Any) -> Any:
        return self.ensure_key(self.normalize_key(key)).coerce(value)

    def validate_key(self, key: str) -> FieldSpec:
        return self.ensure_key(self.normalize_key(key))

    def env_for(self, key: str) -> str:
        return self.get(key).env_var

    def env_map(self) -> dict[str, str]:
        mapping: dict[str, str] = {}
        for spec in self._fields:
            for env_name in spec.env_names:
                mapping[env_name] = spec.key
        return mapping

    def env_names_for(self, key: str) -> tuple[str, ...]:
        return self.get(key).env_names

    def defaults(self) -> dict[str, Any]:
        return {spec.key: copy.deepcopy(spec.default) for spec in self._fields}

    def profile_default(self) -> Any:
        return copy.deepcopy(self._by_key[self.profile_key].default)

    def validate_mapping(self, values: Mapping[str, Any]) -> dict[str, Any]:
        """Validate a flat mapping of keys to raw values.

        Raises :class:`ConfigValidationError` containing every diagnostic
        found rather than stopping at the first error.
        """

        diagnostics: list[Diagnostic] = []
        validated: dict[str, Any] = {}
        for raw_key, raw_value in values.items():
            normalized = self.normalize_key(raw_key)
            spec = self._by_key.get(normalized)
            if spec is None:
                diagnostics.append(
                    diag(
                        UNKNOWN_KEY,
                        f"unknown config key {raw_key!r}",
                        key=raw_key,
                        value=raw_value,
                        hint=self.suggest_hint(raw_key),
                    )
                )
                continue
            try:
                validated[normalized] = spec.coerce(raw_value)
            except ConfigValidationError as exc:
                for item in exc.diagnostics:
                    item.key = item.key or normalized
                    item.value = raw_value if item.value is None else item.value
                    based = diag(
                        item.code,
                        item.message,
                        key=item.key,
                        value=item.value,
                        hint=item.hint,
                        severity=item.severity,
                    )
                    diagnostics.append(based)
        if diagnostics:
            raise ConfigValidationError(
                f"{len(diagnostics)} config validation error(s)",
                diagnostics,
            )
        return validated

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "version": self.version,
            "profile_key": self.profile_key,
            "sections": [
                {
                    "name": section.name,
                    "title": section.title,
                    "description": section.description,
                    "order": section.order,
                }
                for section in self.sections()
            ],
            "fields": [spec.describe() for spec in self._fields],
            "env_map": self.env_map(),
        }


def _field(
    key: str,
    type_name: str,
    default: Any,
    description: str,
    **kwargs: Any,
) -> FieldSpec:
    return FieldSpec(key=key, type=type_name, default=default, description=description, **kwargs)


def build_default_schema() -> ConfigSchema:
    """Return the built-in QWAN configuration schema."""

    sections = [
        SectionSpec("general", "General", "Output, logging, and UI behavior", 10),
        SectionSpec("paths", "Paths", "Local data directories", 20),
        SectionSpec("runtime", "Runtime", "Inference/runtime execution settings", 30),
        SectionSpec("compile", "Compile", "Compiler defaults", 40),
        SectionSpec("train", "Train", "Training hyperparameters and checkpoints", 50),
        SectionSpec("chat", "Chat", "Local interactive generation defaults", 60),
        SectionSpec("serve", "Serve", "Local HTTP server settings", 70),
        SectionSpec("models", "Models", "Model resolution and cache policy", 80),
        SectionSpec("update", "Update", "Update channel and checks", 90),
        SectionSpec("bench", "Bench", "Benchmark defaults", 100),
        SectionSpec("studio", "Studio", "Local Studio settings", 110),
        SectionSpec("telemetry", "Telemetry", "Offline local diagnostics only", 120),
    ]

    fields: list[FieldSpec] = [
        _field(
            "profile",
            "string",
            None,
            "Active named profile; profile overrides live under [profiles.<name>].",
            nullable=True,
            empty_is_none=True,
            pattern=r"[A-Za-z0-9][A-Za-z0-9._-]*",
            env="QWAN_PROFILE",
            max_length=64,
        ),
        # general
        _field(
            "general.output",
            "enum",
            "rich",
            "Default output format for command results.",
            choices=("rich", "plain", "json"),
            env="QWAN_OUTPUT",
            env_aliases=("QWAN_FORMAT",),
        ),
        _field(
            "general.color",
            "enum",
            "auto",
            "Colorized output policy.",
            choices=("auto", "always", "never"),
            env="QWAN_COLOR",
        ),
        _field(
            "general.theme",
            "enum",
            "auto",
            "TUI color theme.",
            choices=("auto", "dark", "light"),
            env="QWAN_THEME",
        ),
        _field(
            "general.non_interactive",
            "bool",
            False,
            "Disable prompts and interactive TUIs by default.",
            env="QWAN_NON_INTERACTIVE",
        ),
        _field(
            "general.log_level",
            "enum",
            "info",
            "Diagnostic verbosity.",
            choices=("error", "warn", "info", "debug"),
            env="QWAN_LOG_LEVEL",
        ),
        _field(
            "general.quiet",
            "bool",
            False,
            "Suppress non-essential status output.",
            env="QWAN_QUIET",
        ),
        _field(
            "general.assume_yes",
            "bool",
            False,
            "Assume yes for confirmation prompts.",
            env="QWAN_ASSUME_YES",
            env_aliases=("QWAN_YES",),
        ),
        # paths
        _field(
            "paths.models_dir",
            "path",
            "~/.qwan/models",
            "Directory containing local model banks.",
            env="QWAN_MODELS_DIR",
        ),
        _field(
            "paths.cache_dir",
            "path",
            "~/.cache/qwan",
            "Directory for compiled/transient caches.",
            env="QWAN_CACHE_DIR",
        ),
        _field(
            "paths.state_dir",
            "path",
            "~/.local/state/qwan",
            "Directory for persistent command state.",
            env="QWAN_STATE_DIR",
        ),
        _field(
            "paths.data_dir",
            "path",
            "~/.qwan/data",
            "Directory for datasets and local artifacts.",
            env="QWAN_DATA_DIR",
        ),
        _field(
            "paths.studio_dir",
            "path",
            "~/.qwan/studio",
            "Directory for Studio projects and settings.",
            env="QWAN_STUDIO_DIR",
        ),
        # runtime
        _field(
            "runtime.backend",
            "enum",
            "auto",
            "Compute backend selection.",
            choices=("auto", "cpu"),
            env="QWAN_BACKEND",
            env_aliases=("QWAN_RUNTIME_BACKEND",),
        ),
        _field(
            "runtime.threads",
            "int",
            0,
            "Worker thread count; 0 selects automatically.",
            min=0,
            max=1024,
            env="QWAN_THREADS",
            env_aliases=("QWAN_RUNTIME_THREADS",),
        ),
        _field(
            "runtime.memory_limit_mb",
            "int",
            0,
            "Soft memory limit in MiB; 0 means unlimited.",
            min=0,
            max=16_777_216,
            env="QWAN_MEMORY_LIMIT_MB",
        ),
        _field(
            "runtime.default_dtype",
            "enum",
            "f32",
            "Default inference dtype.",
            choices=("f32", "f16", "i8", "i4"),
            env="QWAN_DEFAULT_DTYPE",
        ),
        _field(
            "runtime.seed",
            "int",
            42,
            "Default random seed.",
            min=0,
            max=4_294_967_295,
            env="QWAN_SEED",
        ),
        _field(
            "runtime.deterministic",
            "bool",
            True,
            "Request deterministic execution where available.",
            env="QWAN_DETERMINISTIC",
        ),
        # compile
        _field(
            "compile.optimization_level",
            "int",
            2,
            "Compiler optimization level (0-3).",
            min=0,
            max=3,
            env="QWAN_COMPILE_OPTIMIZATION_LEVEL",
            env_aliases=("QWAN_OPT_LEVEL",),
        ),
        _field(
            "compile.target",
            "enum",
            "native",
            "Code generation target.",
            choices=("native", "generic"),
            env="QWAN_COMPILE_TARGET",
            env_aliases=("QWAN_TARGET",),
        ),
        _field(
            "compile.emit_debug_info",
            "bool",
            False,
            "Emit debug metadata in compiled artifacts.",
            env="QWAN_COMPILE_DEBUG_INFO",
        ),
        _field(
            "compile.jobs",
            "int",
            0,
            "Parallel compile jobs; 0 selects automatically.",
            min=0,
            max=1024,
            env="QWAN_COMPILE_JOBS",
            env_aliases=("QWAN_JOBS",),
        ),
        _field(
            "compile.strict",
            "bool",
            False,
            "Treat compiler warnings as errors.",
            env="QWAN_COMPILE_STRICT",
        ),
        _field(
            "compile.include_dirs",
            "list",
            [],
            "Additional compiler include directories.",
            item_type="path",
            env="QWAN_COMPILE_INCLUDE_DIRS",
        ),
        _field(
            "compile.defines",
            "dict",
            {},
            "Preprocessor-style name=value definitions.",
            env="QWAN_COMPILE_DEFINES",
        ),
        # train
        _field(
            "train.epochs",
            "int",
            10,
            "Number of training epochs.",
            min=1,
            max=1_000_000,
            env="QWAN_TRAIN_EPOCHS",
        ),
        _field(
            "train.batch_size",
            "int",
            32,
            "Training batch size.",
            min=1,
            max=1_000_000,
            env="QWAN_TRAIN_BATCH_SIZE",
        ),
        _field(
            "train.learning_rate",
            "float",
            0.001,
            "Optimizer learning rate.",
            min=1e-12,
            max=10.0,
            env="QWAN_TRAIN_LEARNING_RATE",
            env_aliases=("QWAN_LEARNING_RATE",),
        ),
        _field(
            "train.optimizer",
            "enum",
            "adamw",
            "Training optimizer.",
            choices=("sgd", "adam", "adamw", "rmsprop"),
            env="QWAN_TRAIN_OPTIMIZER",
        ),
        _field(
            "train.weight_decay",
            "float",
            0.01,
            "Weight decay coefficient.",
            min=0.0,
            max=10.0,
            env="QWAN_TRAIN_WEIGHT_DECAY",
        ),
        _field(
            "train.seed",
            "int",
            42,
            "Training random seed.",
            min=0,
            max=4_294_967_295,
            env="QWAN_TRAIN_SEED",
        ),
        _field(
            "train.checkpoint_every",
            "int",
            100,
            "Checkpoint interval in optimizer steps.",
            min=1,
            max=1_000_000_000,
            env="QWAN_TRAIN_CHECKPOINT_EVERY",
        ),
        _field(
            "train.gradient_clip",
            "float",
            1.0,
            "Gradient clipping norm; 0 disables clipping.",
            min=0.0,
            max=1_000_000.0,
            env="QWAN_TRAIN_GRADIENT_CLIP",
        ),
        _field(
            "train.mixed_precision",
            "bool",
            False,
            "Use mixed-precision training when supported.",
            env="QWAN_TRAIN_MIXED_PRECISION",
        ),
        _field(
            "train.warmup_steps",
            "int",
            0,
            "Learning-rate warmup steps.",
            min=0,
            max=100_000_000,
            env="QWAN_TRAIN_WARMUP_STEPS",
        ),
        _field(
            "train.max_steps",
            "int",
            0,
            "Maximum optimizer steps; 0 means derive from epochs.",
            min=0,
            max=1_000_000_000,
            env="QWAN_TRAIN_MAX_STEPS",
        ),
        _field(
            "train.validation_split",
            "float",
            0.1,
            "Fraction of data reserved for validation.",
            min=0.0,
            max=0.9,
            env="QWAN_TRAIN_VALIDATION_SPLIT",
        ),
        _field(
            "train.shuffle",
            "bool",
            True,
            "Shuffle training examples each epoch.",
            env="QWAN_TRAIN_SHUFFLE",
        ),
        _field(
            "train.num_workers",
            "int",
            0,
            "Data loader worker processes; 0 runs in-process.",
            min=0,
            max=1024,
            env="QWAN_TRAIN_NUM_WORKERS",
        ),
        # chat
        _field(
            "chat.temperature",
            "float",
            0.8,
            "Sampling temperature.",
            min=0.0,
            max=2.0,
            env="QWAN_CHAT_TEMPERATURE",
            env_aliases=("QWAN_TEMPERATURE",),
        ),
        _field(
            "chat.top_p",
            "float",
            0.9,
            "Nucleus sampling probability mass.",
            min=0.0,
            max=1.0,
            env="QWAN_CHAT_TOP_P",
        ),
        _field(
            "chat.top_k",
            "int",
            40,
            "Top-k sampling cutoff; 0 disables top-k.",
            min=0,
            max=1_000_000,
            env="QWAN_CHAT_TOP_K",
        ),
        _field(
            "chat.max_tokens",
            "int",
            512,
            "Maximum generated tokens per reply.",
            min=1,
            max=1_000_000,
            env="QWAN_CHAT_MAX_TOKENS",
        ),
        _field(
            "chat.repeat_penalty",
            "float",
            1.1,
            "Repetition penalty factor.",
            min=0.0,
            max=10.0,
            env="QWAN_CHAT_REPEAT_PENALTY",
        ),
        _field(
            "chat.stream",
            "bool",
            True,
            "Stream generated tokens by default.",
            env="QWAN_CHAT_STREAM",
        ),
        _field(
            "chat.context_length",
            "int",
            2048,
            "Context window length in tokens.",
            min=1,
            max=1_000_000_000,
            env="QWAN_CHAT_CONTEXT_LENGTH",
        ),
        _field(
            "chat.system_prompt",
            "string",
            "You are a helpful local assistant.",
            "Default system prompt for interactive chat.",
            max_length=8192,
            env="QWAN_CHAT_SYSTEM_PROMPT",
        ),
        # serve
        _field(
            "serve.host",
            "string",
            "127.0.0.1",
            "Bind address for the local server.",
            min_length=1,
            max_length=255,
            env="QWAN_SERVE_HOST",
            env_aliases=("QWAN_HOST",),
        ),
        _field(
            "serve.port",
            "int",
            8080,
            "Bind port for the local server.",
            min=1,
            max=65535,
            env="QWAN_SERVE_PORT",
            env_aliases=("QWAN_PORT",),
        ),
        _field(
            "serve.workers",
            "int",
            1,
            "Number of local server workers.",
            min=1,
            max=128,
            env="QWAN_SERVE_WORKERS",
        ),
        _field(
            "serve.max_connections",
            "int",
            128,
            "Maximum concurrent server connections.",
            min=1,
            max=100_000,
            env="QWAN_SERVE_MAX_CONNECTIONS",
        ),
        _field(
            "serve.cors_origins",
            "list",
            [],
            "Allowed CORS origins for the local server.",
            item_type="string",
            env="QWAN_SERVE_CORS_ORIGINS",
        ),
        _field(
            "serve.request_timeout",
            "float",
            30.0,
            "Per-request timeout in seconds.",
            min=0.1,
            max=86_400.0,
            env="QWAN_SERVE_REQUEST_TIMEOUT",
        ),
        # models
        _field(
            "models.default",
            "string",
            "",
            "Default model name or path; empty selects interactively.",
            max_length=1024,
            env="QWAN_DEFAULT_MODEL",
            env_aliases=("QWAN_MODEL",),
        ),
        _field(
            "models.directory",
            "path",
            "~/.qwan/models",
            "Model search directory.",
            env="QWAN_MODELS_DIRECTORY",
        ),
        _field(
            "models.verify_checksums",
            "bool",
            True,
            "Verify checksums of local model artifacts when present.",
            env="QWAN_MODELS_VERIFY_CHECKSUMS",
        ),
        _field(
            "models.auto_clean",
            "bool",
            False,
            "Remove stale partial downloads/artifacts automatically.",
            env="QWAN_MODELS_AUTO_CLEAN",
        ),
        # update
        _field(
            "update.channel",
            "enum",
            "stable",
            "Release channel to follow when checking for updates.",
            choices=("stable", "beta", "dev"),
            env="QWAN_UPDATE_CHANNEL",
        ),
        _field(
            "update.auto_check",
            "bool",
            True,
            "Check for updates automatically when invoked.",
            env="QWAN_UPDATE_AUTO_CHECK",
        ),
        _field(
            "update.check_interval_hours",
            "int",
            24,
            "Minimum hours between automatic update checks.",
            min=1,
            max=720,
            env="QWAN_UPDATE_CHECK_INTERVAL_HOURS",
        ),
        # bench
        _field(
            "bench.iterations",
            "int",
            100,
            "Number of measured benchmark iterations.",
            min=1,
            max=10_000_000,
            env="QWAN_BENCH_ITERATIONS",
        ),
        _field(
            "bench.warmup_iterations",
            "int",
            10,
            "Number of unmeasured warmup iterations.",
            min=0,
            max=10_000_000,
            env="QWAN_BENCH_WARMUP_ITERATIONS",
        ),
        _field(
            "bench.sequence_length",
            "int",
            128,
            "Input sequence length for benchmarks.",
            min=1,
            max=10_000_000,
            env="QWAN_BENCH_SEQUENCE_LENGTH",
        ),
        _field(
            "bench.batch_size",
            "int",
            1,
            "Batch size for benchmarks.",
            min=1,
            max=1_000_000,
            env="QWAN_BENCH_BATCH_SIZE",
        ),
        _field(
            "bench.output",
            "enum",
            "table",
            "Benchmark result rendering.",
            choices=("table", "json", "csv"),
            env="QWAN_BENCH_OUTPUT",
        ),
        # studio
        _field(
            "studio.host",
            "string",
            "127.0.0.1",
            "Bind address for the local Studio server.",
            min_length=1,
            max_length=255,
            env="QWAN_STUDIO_HOST",
        ),
        _field(
            "studio.port",
            "int",
            7860,
            "Bind port for the local Studio server.",
            min=1,
            max=65535,
            env="QWAN_STUDIO_PORT",
        ),
        _field(
            "studio.auto_open",
            "bool",
            True,
            "Open Studio in a browser when started.",
            env="QWAN_STUDIO_AUTO_OPEN",
        ),
        _field(
            "studio.theme",
            "enum",
            "auto",
            "Studio theme preference.",
            choices=("auto", "dark", "light"),
            env="QWAN_STUDIO_THEME",
        ),
        # telemetry (local-only)
        _field(
            "telemetry.enabled",
            "bool",
            False,
            "Enable offline local diagnostic counters (never network telemetry).",
            env="QWAN_TELEMETRY_ENABLED",
        ),
        _field(
            "telemetry.retention_days",
            "int",
            7,
            "Days to retain local diagnostic records.",
            min=1,
            max=3650,
            env="QWAN_TELEMETRY_RETENTION_DAYS",
        ),
    ]

    return ConfigSchema(fields, sections)


DEFAULT_SCHEMA: ConfigSchema = build_default_schema()


def get_schema(name: str = "default") -> ConfigSchema:
    """Return a registered schema by name."""

    schemas = {"default": DEFAULT_SCHEMA, "qwan": DEFAULT_SCHEMA}
    try:
        return schemas[name]
    except KeyError:
        raise ConfigKeyError(
            f"unknown schema {name!r}",
            [diag(UNKNOWN_KEY, f"unknown schema {name!r}", hint="available: default")],
        ) from None


__all__ = [
    "ConfigSchema",
    "DEFAULT_SCHEMA",
    "FieldSpec",
    "SectionSpec",
    "build_default_schema",
    "coerce_scalar",
    "get_schema",
    "parse_bool",
    "parse_dict",
    "parse_float",
    "parse_int",
    "parse_list",
]
