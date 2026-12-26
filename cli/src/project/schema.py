"""Schema loader, default flattening, validation, and knob diffs.

The authoritative source is ``schema/qwan.schema.json`` at the repository root.
It is read at runtime and never modified. If the file cannot be found, a small
built-in fallback covering the wizard templates and project metadata keeps the
wizard functional; the fallback is intentionally conservative and reports
``using_fallback=True`` so callers can surface a warning.
"""

from __future__ import annotations

import copy
import json
import math
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, MutableMapping, Optional, Sequence, Tuple

from .errors import ProjectIOError, ValidationError

SCHEMA_ENV = "QWAN_SCHEMA_PATH"
SCHEMA_RELATIVE = Path("schema") / "qwan.schema.json"
CURRENT_SCHEMA_VERSION = "3.0.0"
SUPPORTED_SCHEMA_VERSIONS: Tuple[str, ...] = ("2.0.0", "2.1.0", "3.0.0")


@dataclass(frozen=True)
class KnobSpec:
    """One leaf setting extracted from the JSON schema."""

    path: str
    type: str
    default: Any
    section: str
    group: str
    name: str
    description: str = ""
    enum: Tuple[Any, ...] = ()
    minimum: Optional[float] = None
    maximum: Optional[float] = None
    min_length: Optional[int] = None
    max_length: Optional[int] = None
    min_items: Optional[int] = None
    max_items: Optional[int] = None
    pattern: Optional[str] = None
    tags: Tuple[str, ...] = ()
    item_type: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        data: Dict[str, Any] = {
            "path": self.path,
            "type": self.type,
            "default": copy.deepcopy(self.default),
            "section": self.section,
            "group": self.group,
            "name": self.name,
            "description": self.description,
        }
        if self.enum:
            data["enum"] = list(self.enum)
        if self.minimum is not None:
            data["minimum"] = self.minimum
        if self.maximum is not None:
            data["maximum"] = self.maximum
        if self.min_length is not None:
            data["minLength"] = self.min_length
        if self.max_length is not None:
            data["maxLength"] = self.max_length
        if self.min_items is not None:
            data["minItems"] = self.min_items
        if self.max_items is not None:
            data["maxItems"] = self.max_items
        if self.pattern:
            data["pattern"] = self.pattern
        if self.tags:
            data["tags"] = list(self.tags)
        return data


@dataclass(frozen=True)
class ValidationIssue:
    path: str
    code: str
    message: str

    def format(self) -> str:
        location = self.path or "<root>"
        return f"{location}: {self.message}"

    def to_dict(self) -> Dict[str, str]:
        return {"path": self.path, "code": self.code, "message": self.message}


@dataclass(frozen=True)
class KnobDiff:
    """A difference between two configurations at one schema knob path."""

    path: str
    default: Any
    value: Any
    description: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "path": self.path,
            "default": copy.deepcopy(self.default),
            "value": copy.deepcopy(self.value),
            "description": self.description,
        }


def _schema_candidates(start: Optional[Path] = None) -> List[Path]:
    candidates: List[Path] = []
    env_value = os.environ.get(SCHEMA_ENV)
    if env_value:
        candidates.append(Path(env_value).expanduser())
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidates.append(parent / SCHEMA_RELATIVE)
    bases: List[Path] = []
    if start is not None:
        bases.append(Path(start).expanduser().resolve())
    try:
        bases.append(Path.cwd().resolve())
    except OSError:
        pass
    for base in bases:
        current = base if base.is_dir() else base.parent
        for parent in (current, *current.parents):
            candidates.append(parent / SCHEMA_RELATIVE)
    unique: List[Path] = []
    seen: set[str] = set()
    for candidate in candidates:
        key = str(candidate)
        if key not in seen:
            seen.add(key)
            unique.append(candidate)
    return unique


def find_schema_path(start: Optional[Path] = None, explicit: Optional[Path] = None) -> Optional[Path]:
    """Locate ``schema/qwan.schema.json`` respecting an explicit override."""
    if explicit is not None:
        path = Path(explicit).expanduser()
        if not path.is_file():
            raise ProjectIOError(
                f"schema file not found: {path}",
                code="E_SCHEMA_NOT_FOUND",
                hint="pass a readable qwan.schema.json path or unset --schema",
            )
        return path.resolve()
    for candidate in _schema_candidates(start):
        if candidate.is_file():
            return candidate.resolve()
    return None


# ---------------------------------------------------------------------------
# Built-in fallback schema (used only when schema/qwan.schema.json is absent)
# ---------------------------------------------------------------------------

_FALLBACK_KNOBS: Tuple[Tuple[str, Dict[str, Any]], ...] = (
    ("project.identity.schema_version", {"type": "string", "enum": list(SUPPORTED_SCHEMA_VERSIONS), "default": CURRENT_SCHEMA_VERSION}),
    ("project.identity.name", {"type": "string", "minLength": 1, "maxLength": 128, "default": "qwan-project"}),
    ("project.identity.slug", {"type": "string", "minLength": 1, "maxLength": 64, "default": "qwan-project"}),
    ("project.identity.description", {"type": "string", "minLength": 0, "maxLength": 1024, "default": "Local QWAN project."}),
    ("project.identity.author", {"type": "string", "minLength": 0, "maxLength": 256, "default": "local-user"}),
    ("project.identity.license", {"type": "string", "enum": ["MIT", "Apache-2.0", "BSD-3-Clause", "GPL-3.0-only", "proprietary"], "default": "MIT"}),
    ("project.workspace.root", {"type": "string", "minLength": 1, "maxLength": 4096, "default": "."}),
    ("project.workspace.data_dir", {"type": "string", "minLength": 1, "maxLength": 1024, "default": "data"}),
    ("project.workspace.models_dir", {"type": "string", "minLength": 1, "maxLength": 1024, "default": "models"}),
    ("project.workspace.artifacts_dir", {"type": "string", "minLength": 1, "maxLength": 1024, "default": "artifacts"}),
    ("project.workspace.cache_dir", {"type": "string", "minLength": 1, "maxLength": 1024, "default": ".qwan/cache"}),
    ("project.workspace.temp_dir", {"type": "string", "minLength": 1, "maxLength": 1024, "default": ".qwan/tmp"}),
    ("project.behavior.default_profile", {"type": "string", "enum": ["local", "dev", "ci", "prod", "experimental"], "default": "local"}),
    ("project.behavior.deterministic_seed", {"type": "integer", "minimum": 0, "maximum": 2147483647, "default": 42}),
    ("project.behavior.strict_mode", {"type": "boolean", "default": True}),
    ("project.behavior.offline_only", {"type": "boolean", "default": True}),
    ("project.behavior.locale", {"type": "string", "enum": ["en", "en-US", "de", "fr", "es", "ja", "zh-CN"], "default": "en"}),
    ("project.behavior.timezone", {"type": "string", "minLength": 1, "maxLength": 64, "default": "UTC"}),
    ("project.lineage.revision", {"type": "integer", "minimum": 1, "maximum": 1000000, "default": 1}),
    ("project.lineage.parent_project", {"type": "string", "minLength": 0, "maxLength": 256, "default": ""}),
    ("project.lineage.tags", {"type": "array", "items": {"type": "string"}, "default": ["local"]}),
    ("project.lineage.owners", {"type": "array", "items": {"type": "string"}, "default": ["local-user"]}),
    ("project.lineage.stage", {"type": "string", "enum": ["prototype", "development", "staging", "production", "archived"], "default": "prototype"}),
    ("project.lineage.created_with", {"type": "string", "minLength": 1, "maxLength": 64, "default": "qwan 2.0.0"}),
    ("project.governance.require_signed_config", {"type": "boolean", "default": False}),
    ("project.governance.allow_absolute_paths", {"type": "boolean", "default": False}),
    ("project.governance.allow_network", {"type": "boolean", "default": False}),
    ("project.governance.max_project_size_mb", {"type": "integer", "minimum": 1, "maximum": 1048576, "default": 4096}),
    ("project.governance.retention_days", {"type": "integer", "minimum": 1, "maximum": 3650, "default": 90}),
    ("project.governance.audit_changes", {"type": "boolean", "default": True}),
    ("model.architecture.family", {"type": "string", "enum": ["transformer", "mamba", "hybrid", "mlp", "custom"], "default": "transformer"}),
    ("model.architecture.hidden_size", {"type": "integer", "minimum": 64, "maximum": 65536, "default": 2048}),
    ("model.architecture.num_layers", {"type": "integer", "minimum": 1, "maximum": 512, "default": 24}),
    ("model.architecture.num_attention_heads", {"type": "integer", "minimum": 1, "maximum": 256, "default": 16}),
    ("model.architecture.num_kv_heads", {"type": "integer", "minimum": 1, "maximum": 256, "default": 8}),
    ("model.architecture.head_dim", {"type": "integer", "minimum": 16, "maximum": 1024, "default": 128}),
    ("model.vocabulary.vocab_size", {"type": "integer", "minimum": 512, "maximum": 1048576, "default": 32000}),
    ("model.vocabulary.tokenizer", {"type": "string", "enum": ["unigram", "bpe", "byte", "wordpiece"], "default": "unigram"}),
    ("model.vocabulary.byte_fallback", {"type": "boolean", "default": True}),
    ("model.normalization.norm_type", {"type": "string", "enum": ["rmsnorm", "layernorm", "none"], "default": "rmsnorm"}),
    ("model.normalization.rope_scaling", {"type": "string", "enum": ["none", "linear", "dynamic", "yarn"], "default": "none"}),
    ("model.normalization.activation", {"type": "string", "enum": ["silu", "gelu", "relu", "swiglu"], "default": "swiglu"}),
    ("model.context.max_context_tokens", {"type": "integer", "minimum": 128, "maximum": 1048576, "default": 8192}),
    ("model.context.sliding_window", {"type": "integer", "minimum": 0, "maximum": 1048576, "default": 0}),
    ("model.context.tie_embeddings", {"type": "boolean", "default": True}),
    ("model.output.lm_head_dtype", {"type": "string", "enum": ["f32", "f16", "i8", "i4"], "default": "f16"}),
    ("model.output.metadata_notes", {"type": "string", "minLength": 0, "maxLength": 4096, "default": ""}),
    ("io.files.input_format", {"type": "string", "enum": ["qbin", "qms", "json", "jsonl", "toml", "csv", "txt"], "default": "qbin"}),
    ("io.files.output_format", {"type": "string", "enum": ["qbin", "json", "jsonl", "text"], "default": "qbin"}),
    ("io.formats.json_indent", {"type": "integer", "minimum": 0, "maximum": 16, "default": 2}),
    ("io.formats.json_sort_keys", {"type": "boolean", "default": True}),
    ("io.formats.encoding", {"type": "string", "enum": ["utf-8", "utf-8-sig", "utf-16", "latin-1"], "default": "utf-8"}),
    ("io.safety.fsync_on_write", {"type": "boolean", "default": True}),
    ("inference.decoding.strategy", {"type": "string", "enum": ["greedy", "beam", "sampling", "contrastive", "mirostat"], "default": "sampling"}),
    ("inference.decoding.temperature", {"type": "number", "minimum": 0, "maximum": 5, "default": 0.7}),
    ("inference.decoding.top_k", {"type": "integer", "minimum": 0, "maximum": 1048576, "default": 40}),
    ("inference.decoding.top_p", {"type": "number", "minimum": 0, "maximum": 1, "default": 0.9}),
    ("inference.limits.max_new_tokens", {"type": "integer", "minimum": 1, "maximum": 1048576, "default": 512}),
    ("inference.limits.max_total_tokens", {"type": "integer", "minimum": 128, "maximum": 2097152, "default": 16384}),
    ("inference.limits.max_tool_rounds", {"type": "integer", "minimum": 0, "maximum": 256, "default": 8}),
    ("inference.modes.chat_template", {"type": "string", "default": "auto"}),
    ("inference.modes.system_prompt", {"type": "string", "default": "You are a helpful local assistant."}),
    ("inference.modes.stream", {"type": "boolean", "default": True}),
    ("inference.modes.grammar_mode", {"type": "string", "enum": ["none", "json_schema", "regex", "gbnf"], "default": "none"}),
    ("inference.runtime.device", {"type": "string", "enum": ["cpu", "igpu", "gpu", "npu", "auto"], "default": "auto"}),
    ("inference.runtime.precision", {"type": "string", "enum": ["auto", "f32", "f16", "bf16", "i8", "i4"], "default": "auto"}),
    ("inference.runtime.num_threads", {"type": "integer", "minimum": 1, "maximum": 1024, "default": 4}),
    ("inference.runtime.deterministic", {"type": "boolean", "default": True}),
    ("training.loop.enabled", {"type": "boolean", "default": True}),
    ("training.loop.epochs", {"type": "integer", "minimum": 1, "maximum": 100000, "default": 3}),
    ("training.loop.max_steps", {"type": "integer", "minimum": 1, "maximum": 100000000, "default": 10000}),
    ("training.loop.batch_size", {"type": "integer", "minimum": 1, "maximum": 65536, "default": 8}),
    ("training.loop.shuffle", {"type": "boolean", "default": True}),
    ("training.optimizer.optimizer", {"type": "string", "default": "adamw"}),
    ("training.optimizer.learning_rate", {"type": "number", "minimum": 0, "maximum": 1, "default": 0.0003}),
    ("training.data.dataset_path", {"type": "string", "default": "dataset"}),
    ("training.data.max_seq_length", {"type": "integer", "minimum": 1, "default": 2048}),
    ("training.data.packing", {"type": "boolean", "default": True}),
    ("training.checkpoints.checkpoint_dir", {"type": "string", "default": "artifacts/checkpoints"}),
    ("training.checkpoints.save_every_steps", {"type": "integer", "minimum": 1, "default": 500}),
    ("training.checkpoints.keep_last", {"type": "integer", "minimum": 1, "default": 3}),
    ("training.checkpoints.seed", {"type": "integer", "minimum": 0, "default": 42}),
    ("adapters.lora.enabled", {"type": "boolean", "default": False}),
    ("adapters.lora.rank", {"type": "integer", "minimum": 1, "maximum": 4096, "default": 16}),
    ("adapters.registry.registry_path", {"type": "string", "default": "adapters"}),
    ("tools.registry.enabled", {"type": "boolean", "default": True}),
    ("tools.registry.builtin_tools", {"type": "array", "items": {"type": "string"}, "default": ["read_file", "write_file", "shell", "http_get"]}),
    ("tools.registry.custom_tool_dirs", {"type": "array", "items": {"type": "string"}, "default": ["tools"]}),
    ("tools.execution.timeout_ms", {"type": "integer", "minimum": 1, "default": 30000}),
    ("tools.sandbox.sandbox_mode", {"type": "string", "enum": ["none", "process", "container", "wasm"], "default": "process"}),
    ("tools.sandbox.network", {"type": "string", "enum": ["deny", "allowlist", "allow"], "default": "deny"}),
    ("tools.policy.deny_by_default", {"type": "boolean", "default": True}),
    ("tools.policy.allow_shell", {"type": "boolean", "default": False}),
    ("tools.policy.allow_network", {"type": "boolean", "default": False}),
    ("tools.policy.audit_calls", {"type": "boolean", "default": True}),
    ("tools.policy.confirm_irreversible", {"type": "boolean", "default": True}),
    ("personality.identity.enabled", {"type": "boolean", "default": True}),
    ("personality.identity.name", {"type": "string", "minLength": 1, "maxLength": 64, "default": "Qwan"}),
    ("personality.identity.role", {"type": "string", "minLength": 1, "maxLength": 128, "default": "local assistant"}),
    ("personality.style.verbosity", {"type": "string", "enum": ["terse", "concise", "balanced", "detailed"], "default": "balanced"}),
    ("personality.style.emoji_level", {"type": "string", "enum": ["none", "minimal", "moderate", "high"], "default": "none"}),
    ("personality.style.formatting", {"type": "string", "enum": ["plain", "markdown", "light-markdown", "structured"], "default": "light-markdown"}),
    ("reasoning_latent.budget.enabled", {"type": "boolean", "default": True}),
    ("reasoning_latent.budget.max_reasoning_tokens", {"type": "integer", "minimum": 0, "maximum": 1048576, "default": 2048}),
    ("reasoning_latent.budget.early_stop", {"type": "boolean", "default": True}),
    ("reasoning_latent.mode.style", {"type": "string", "enum": ["off", "latent", "explicit", "hybrid", "tree", "self_consistency"], "default": "hybrid"}),
    ("reasoning_latent.mode.verbosity", {"type": "string", "enum": ["minimal", "low", "medium", "high"], "default": "medium"}),
    ("reasoning_latent.traces.emit_traces", {"type": "boolean", "default": False}),
    ("reasoning_latent.traces.save_trace_dir", {"type": "string", "default": ".qwan/traces"}),
    ("reasoning_latent.traces.redact_traces", {"type": "boolean", "default": True}),
    ("cot_modes.prompting.enabled", {"type": "boolean", "default": True}),
    ("cot_modes.prompting.default_mode", {"type": "string", "default": "concise"}),
    ("cot_modes.verification.require_citations", {"type": "boolean", "default": False}),
    ("cot_modes.safety.log_cot", {"type": "boolean", "default": False}),
    ("online.serving.enabled", {"type": "boolean", "default": False}),
    ("online.serving.host", {"type": "string", "default": "127.0.0.1"}),
)


def _fallback_schema_document() -> Dict[str, Any]:
    root: Dict[str, Any] = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": "QWAN built-in fallback settings",
        "type": "object",
        "additionalProperties": False,
        "properties": {},
        "_fallback": True,
    }
    for path, spec in _FALLBACK_KNOBS:
        node = root
        parts = path.split(".")
        for part in parts[:-1]:
            props = node.setdefault("properties", {})
            child = props.setdefault(part, {"type": "object", "additionalProperties": False, "properties": {}})
            node = child
        node.setdefault("properties", {})[parts[-1]] = dict(spec)
    return root


def _schema_type_for(node: Mapping[str, Any]) -> str:
    declared = node.get("type")
    if isinstance(declared, str):
        return declared
    if "enum" in node:
        values = node.get("enum") or []
        if values and all(isinstance(v, bool) for v in values):
            return "boolean"
        if values and all(isinstance(v, str) for v in values):
            return "string"
    if isinstance(declared, (list, tuple)) and declared:
        return str(declared[0])
    return "string"


def _extract_knobs(node: Mapping[str, Any], prefix: Tuple[str, ...] = ()) -> List[KnobSpec]:
    knobs: List[KnobSpec] = []
    properties = node.get("properties")
    if not isinstance(properties, Mapping):
        return knobs
    for key, child in properties.items():
        if not isinstance(child, Mapping):
            continue
        path_parts = (*prefix, str(key))
        if isinstance(child.get("properties"), Mapping):
            knobs.extend(_extract_knobs(child, path_parts))
            continue
        path = ".".join(path_parts)
        knob_type = _schema_type_for(child)
        if "default" not in child:
            continue
        group = path_parts[1] if len(path_parts) > 2 else path_parts[0]
        enum_values = child.get("enum")
        enum_tuple: Tuple[Any, ...] = ()
        if isinstance(enum_values, (list, tuple)):
            enum_tuple = tuple(enum_values)
        tags = child.get("tags")
        items = child.get("items") if isinstance(child.get("items"), Mapping) else {}
        knobs.append(
            KnobSpec(
                path=path,
                type=knob_type,
                default=copy.deepcopy(child.get("default")),
                section=path_parts[0],
                group=group,
                name=path_parts[-1],
                description=str(child.get("description", "")),
                enum=enum_tuple,
                minimum=child.get("minimum"),
                maximum=child.get("maximum"),
                min_length=child.get("minLength"),
                max_length=child.get("maxLength"),
                min_items=child.get("minItems"),
                max_items=child.get("maxItems"),
                pattern=child.get("pattern"),
                tags=tuple(str(t) for t in tags) if isinstance(tags, (list, tuple)) else (),
                item_type=_schema_type_for(items) if items else None,
            )
        )
    return knobs


def _deep_set(target: MutableMapping[str, Any], path: Sequence[str], value: Any) -> None:
    node = target
    for part in path[:-1]:
        child = node.get(part)
        if not isinstance(child, MutableMapping):
            child = {}
            node[part] = child
        node = child
    node[path[-1]] = value


def deep_get(config: Mapping[str, Any], path: str, default: Any = None) -> Any:
    node: Any = config
    for part in path.split("."):
        if not isinstance(node, Mapping) or part not in node:
            return default
        node = node[part]
    return node


def deep_set(config: MutableMapping[str, Any], path: str, value: Any) -> None:
    _deep_set(config, path.split("."), copy.deepcopy(value))


class SettingsSchema:
    """Parsed qwan.json schema with flattened defaults and validation helpers."""

    def __init__(
        self,
        document: Mapping[str, Any],
        *,
        source: Optional[Path] = None,
        using_fallback: bool = False,
    ) -> None:
        self.document: Dict[str, Any] = copy.deepcopy(dict(document))
        self.source = source
        self.using_fallback = using_fallback or bool(self.document.get("_fallback"))
        self.knobs: Dict[str, KnobSpec] = {}
        for knob in _extract_knobs(self.document):
            self.knobs[knob.path] = knob
        self.sections: Tuple[str, ...] = tuple(
            str(name)
            for name, value in (self.document.get("properties") or {}).items()
            if isinstance(value, Mapping)
            and name != "_fallback"
            and not str(name).startswith("__")
        )

    # -- construction -----------------------------------------------------
    @classmethod
    def load(cls, explicit: Optional[Path] = None, start: Optional[Path] = None) -> "SettingsSchema":
        path = find_schema_path(start=start, explicit=explicit)
        if path is None:
            return cls._fallback()
        try:
            raw = path.read_text(encoding="utf-8")
            document = json.loads(raw)
        except OSError as exc:
            raise ProjectIOError(f"cannot read schema {path}: {exc}", code="E_SCHEMA_READ") from exc
        except json.JSONDecodeError as exc:
            raise ProjectIOError(
                f"invalid schema JSON in {path}: line {exc.lineno} column {exc.colno}: {exc.msg}",
                code="E_SCHEMA_INVALID",
            ) from exc
        if not isinstance(document, dict) or not isinstance(document.get("properties"), dict):
            raise ProjectIOError(f"schema {path} has no properties object", code="E_SCHEMA_INVALID")
        schema = cls(document, source=path, using_fallback=False)
        if not schema.knobs:
            raise ProjectIOError(f"schema {path} defines no typed knobs", code="E_SCHEMA_INVALID")
        return schema

    @classmethod
    def _fallback(cls) -> "SettingsSchema":
        return cls(_fallback_schema_document(), source=None, using_fallback=True)

    @classmethod
    def fallback(cls) -> "SettingsSchema":
        return cls._fallback()

    # -- defaults and diffs ----------------------------------------------
    def default_for(self, path: str) -> Any:
        if path == "project.identity.schema_version":
            return CURRENT_SCHEMA_VERSION
        knob = self.knobs.get(path)
        if knob is None:
            raise KeyError(path)
        return copy.deepcopy(knob.default)

    def defaults(self) -> Dict[str, Any]:
        result: Dict[str, Any] = {}
        for path, knob in self.knobs.items():
            value = copy.deepcopy(knob.default)
            if path == "project.identity.schema_version":
                value = CURRENT_SCHEMA_VERSION
            _deep_set(result, path.split("."), value)
        return result

    def apply_knobs(
        self,
        base: Mapping[str, Any],
        changes: Mapping[str, Any],
        *,
        strict: bool = True,
    ) -> Dict[str, Any]:
        result = copy.deepcopy(dict(base))
        for path, value in changes.items():
            if strict and path not in self.knobs:
                raise ValidationError(
                    f"unknown schema knob '{path}'",
                    issues=[f"{path}: unknown knob"],
                )
            deep_set(result, path, value)
        return result

    def diff(self, base: Mapping[str, Any], current: Mapping[str, Any]) -> List[KnobDiff]:
        """Return ordered knob differences between *base* and *current*."""
        diffs: List[KnobDiff] = []
        for path, knob in self.knobs.items():
            old = deep_get(base, path, knob.default)
            new = deep_get(current, path, knob.default)
            if old != new or type(old) is not type(new) and not (
                isinstance(old, (int, float))
                and isinstance(new, (int, float))
                and not isinstance(old, bool)
                and not isinstance(new, bool)
            ):
                fill = CURRENT_SCHEMA_VERSION if path == "project.identity.schema_version" else knob.default
                diffs.append(
                    KnobDiff(
                        path=path,
                        default=fill,
                        value=copy.deepcopy(new),
                        description=knob.description,
                    )
                )
        return diffs

    def diff_from_defaults(self, config: Mapping[str, Any]) -> List[KnobDiff]:
        return self.diff(self.defaults(), config)

    # -- validation -------------------------------------------------------
    def validate(self, config: Any) -> List[ValidationIssue]:
        return self._validate_node(config, self.document, "")

    def validate_or_raise(self, config: Any) -> None:
        issues = self.validate(config)
        if issues:
            raise ValidationError(
                f"qwan.json failed schema validation ({len(issues)} issue"
                + ("s" if len(issues) != 1 else "")
                + ")",
                issues=[issue.format() for issue in issues[:20]],
                detail="\n".join(issue.format() for issue in issues),
            )

    def _validate_node(self, value: Any, node: Mapping[str, Any], path: str) -> List[ValidationIssue]:
        issues: List[ValidationIssue] = []
        expected = node.get("type")

        if expected == "object":
            if not isinstance(value, dict):
                issues.append(ValidationIssue(path, "E_TYPE", f"expected object, got {_type_name(value)}"))
                return issues
            properties = node.get("properties") or {}
            for key, child_value in value.items():
                child_path = f"{path}.{key}" if path else str(key)
                if key in properties:
                    issues.extend(self._validate_node(child_value, properties[key], child_path))
                else:
                    additional = node.get("additionalProperties", True)
                    if additional is False:
                        issues.append(ValidationIssue(child_path, "E_UNKNOWN_KEY", "unknown setting key"))
                    elif isinstance(additional, Mapping):
                        issues.extend(self._validate_node(child_value, additional, child_path))
            return issues

        if expected == "array":
            if not isinstance(value, list):
                issues.append(ValidationIssue(path, "E_TYPE", f"expected array, got {_type_name(value)}"))
                return issues
            min_items = node.get("minItems")
            max_items = node.get("maxItems")
            if isinstance(min_items, int) and len(value) < min_items:
                issues.append(ValidationIssue(path, "E_MIN_ITEMS", f"expected at least {min_items} items, got {len(value)}"))
            if isinstance(max_items, int) and len(value) > max_items:
                issues.append(ValidationIssue(path, "E_MAX_ITEMS", f"expected at most {max_items} items, got {len(value)}"))
            item_schema = node.get("items")
            if isinstance(item_schema, Mapping):
                for index, item in enumerate(value):
                    issues.extend(self._validate_node(item, item_schema, f"{path}[{index}]"))
            return issues

        if expected == "string":
            if not isinstance(value, str):
                issues.append(ValidationIssue(path, "E_TYPE", f"expected string, got {_type_name(value)}"))
                return issues
            min_length = node.get("minLength")
            max_length = node.get("maxLength")
            if isinstance(min_length, int) and len(value) < min_length:
                issues.append(ValidationIssue(path, "E_MIN_LENGTH", f"string shorter than {min_length} characters"))
            if isinstance(max_length, int) and len(value) > max_length:
                issues.append(ValidationIssue(path, "E_MAX_LENGTH", f"string longer than {max_length} characters"))
            pattern = node.get("pattern")
            if isinstance(pattern, str):
                try:
                    if re.search(pattern, value) is None:
                        issues.append(ValidationIssue(path, "E_PATTERN", f"string does not match {pattern!r}"))
                except re.error:
                    pass
        elif expected == "boolean":
            if not isinstance(value, bool):
                issues.append(ValidationIssue(path, "E_TYPE", f"expected boolean, got {_type_name(value)}"))
                return issues
        elif expected == "integer":
            if isinstance(value, bool) or not isinstance(value, int):
                issues.append(ValidationIssue(path, "E_TYPE", f"expected integer, got {_type_name(value)}"))
                return issues
            issues.extend(_range_issues(value, node, path))
        elif expected == "number":
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                issues.append(ValidationIssue(path, "E_TYPE", f"expected number, got {_type_name(value)}"))
                return issues
            if not math.isfinite(float(value)):
                issues.append(ValidationIssue(path, "E_NOT_FINITE", "number must be finite"))
                return issues
            issues.extend(_range_issues(value, node, path))

        enum_values = node.get("enum")
        if isinstance(enum_values, (list, tuple)) and enum_values:
            if value not in enum_values or (
                isinstance(value, bool)
                and not any(isinstance(item, bool) and item == value for item in enum_values)
            ):
                rendered = ", ".join(repr(item) for item in enum_values)
                issues.append(ValidationIssue(path, "E_ENUM", f"value {value!r} not in {{{rendered}}}"))
        return issues

    # -- confort helpers --------------------------------------------------
    def describe(self, path: str) -> Optional[KnobSpec]:
        return self.knobs.get(path)


def _range_issues(value: Any, node: Mapping[str, Any], path: str) -> List[ValidationIssue]:
    issues: List[ValidationIssue] = []
    minimum = node.get("minimum")
    maximum = node.get("maximum")
    if isinstance(minimum, (int, float)) and value < minimum:
        issues.append(ValidationIssue(path, "E_MINIMUM", f"value {value} is below minimum {minimum}"))
    if isinstance(maximum, (int, float)) and value > maximum:
        issues.append(ValidationIssue(path, "E_MAXIMUM", f"value {value} is above maximum {maximum}"))
    return issues


def _type_name(value: Any) -> str:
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
    if isinstance(value, dict):
        return "object"
    return type(value).__name__


def load_schema(
    explicit: Optional[Path] = None,
    start: Optional[Path] = None,
) -> SettingsSchema:
    """Convenience wrapper around :meth:`SettingsSchema.load`."""
    return SettingsSchema.load(explicit=explicit, start=start)


def get_schema() -> SettingsSchema:
    """Return a cached schema instance for the default search path."""
    global _CACHED_SCHEMA
    if _CACHED_SCHEMA is None:
        _CACHED_SCHEMA = SettingsSchema.load()
    return _CACHED_SCHEMA


_CACHED_SCHEMA: Optional[SettingsSchema] = None
