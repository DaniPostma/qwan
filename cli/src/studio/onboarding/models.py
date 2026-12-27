"""Data models and validation for the QWAN Studio onboarding flow.

This module is pure standard-library code.  It has no Rich, Textual, or
command-package imports so the workflow, plain renderer, CLI, and Textual UI
can all share the same state and validation rules.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field, replace
from typing import Any, Iterable, Mapping, Sequence

ONBOARDING_SCHEMA_VERSION = 1
STATE_VERSION = 1

# Ordered first-run flow.  The splash doubles as the qwan.json / RBNN /
# instant-train explainer and skip entry point; the final screen is ready.
FLOW_STEPS: tuple[str, ...] = ("splash", "project", "preset", "knobs", "retrieval", "ready")

STEP_TITLES: dict[str, str] = {
    "splash": "Welcome",
    "project": "Project",
    "preset": "Preset",
    "knobs": "Review knobs",
    "retrieval": "Retrieval network",
    "ready": "Ready",
}

STEP_EYEBROWS: dict[str, str] = {
    "splash": "FIRST RUN",
    "project": "PROJECT WIZARD",
    "preset": "STARTING POINT",
    "knobs": "qwan.json",
    "retrieval": "RBNN + INSTANT-TRAIN",
    "ready": "READY TO GO",
}

STEP_DESCRIPTIONS: dict[str, str] = {
    "splash": "A calm first-run path from zero to a working local project.",
    "project": "Name the project, pick a wizard template, and choose where it lives.",
    "preset": "Choose a proven starting point. Every value can be tuned later.",
    "knobs": "Review the handful of qwan.json knobs that matter right now.",
    "retrieval": "Introduce the RBNN neural retrieval network and instant-train, then create.",
    "ready": "Project is ready: copy a command or open it in Studio.",
}

TEMPLATE_CHOICES: tuple[tuple[str, str], ...] = (
    ("chat", "Chat — local assistant with streaming replies and personality"),
    ("rag", "RAG — corpus, RBNN neural retrieval network, cited answers"),
    ("train", "Train — dataset, training loop, and instant-train warm start"),
    ("agent", "Agent — local tools, adapters, and grounded multi-step work"),
    ("custom", "Custom — minimal graph and directories to build your own"),
)

TEMPLATE_IDS: tuple[str, ...] = tuple(item[0] for item in TEMPLATE_CHOICES)

TEMPLATE_ALIASES: dict[str, str] = {
    "chat": "chat",
    "assistant": "chat",
    "local-assistant": "chat",
    "language-model": "chat",
    "language_model": "chat",
    "lm": "chat",
    "llm": "chat",
    "text": "chat",
    "rag": "rag",
    "retrieval": "rag",
    "retrieval-notes": "rag",
    "embedding": "rag",
    "embeddings": "rag",
    "embed": "rag",
    "train": "train",
    "training": "train",
    "classifier": "train",
    "classification": "train",
    "classify": "train",
    "agent": "agent",
    "agents": "agent",
    "tools": "agent",
    "custom": "custom",
    "custom-build": "custom",
    "blank": "custom",
    "minimal": "custom",
    "empty": "custom",
}

# Human-facing template metadata used by onboarding and the studio wizard.
TEMPLATE_INFO: dict[str, dict[str, Any]] = {
    "chat": {
        "title": "Chat",
        "tagline": "A local conversational assistant.",
        "description": (
            "Transformer chat scaffold with streaming replies, personality "
            "defaults, optional tools, and an instant-train warm start."
        ),
        "init_template": "language-model",
        "supports_train": True,
        "directories": ("data", "compiled", "out", "docs"),
        "default_preset": "local-assistant",
        "retrieval_default": "off",
    },
    "rag": {
        "title": "RAG",
        "tagline": "Corpus plus RBNN neural retrieval network.",
        "description": (
            "Retrieval-augmented project with corpus, chunking, a local RBNN "
            "neural retrieval network index, citations, and grounded chat."
        ),
        "init_template": "embedding",
        "supports_train": True,
        "directories": ("corpus", "data", "artifacts", "compiled", "out", "docs"),
        "default_preset": "neural-rag",
        "retrieval_default": "hybrid",
    },
    "train": {
        "title": "Train",
        "tagline": "Dataset-first training project with instant-train defaults.",
        "description": (
            "Language-model or classifier scaffold with a train block, dataset "
            "pipeline, checkpoint directory, and instant-train preset support."
        ),
        "init_template": "language-model",
        "supports_train": True,
        "directories": ("data", "out", "compiled", "docs", "artifacts"),
        "default_preset": "instant-train",
        "retrieval_default": "off",
    },
    "agent": {
        "title": "Agent",
        "tagline": "Tools, adapters, and local action loops.",
        "description": (
            "Agent scaffold with local tools registry, adapter directories, "
            "retrieval grounding, audit-friendly logging, and safe defaults."
        ),
        "init_template": "language-model",
        "supports_train": True,
        "directories": ("data", "tools", "adapters", "compiled", "out", "docs"),
        "default_preset": "agent-workbench",
        "retrieval_default": "hybrid",
    },
    "custom": {
        "title": "Custom",
        "tagline": "Minimal directories and a blank graph to shape yourself.",
        "description": (
            "Minimal scaffold with project directories and a one-layer graph; "
            "add your own model spec, training block, and retrieval settings."
        ),
        "init_template": "blank",
        "supports_train": False,
        "directories": ("data", "compiled", "out", "docs"),
        "default_preset": "blank",
        "retrieval_default": "off",
    },
}

TEMPLATE_DIRECTORIES: dict[str, tuple[str, ...]] = {
    key: tuple(value["directories"]) for key, value in TEMPLATE_INFO.items()
}

INIT_TEMPLATE_FOR: dict[str, str] = {
    key: str(value["init_template"]) for key, value in TEMPLATE_INFO.items()
}

RETRIEVAL_MODES: tuple[str, ...] = ("hybrid", "dense", "bm25", "off")

RETRIEVAL_MODE_DESCRIPTIONS: dict[str, str] = {
    "hybrid": "RBNN hybrid index: lexical BM25 + dense neural retrieval, reranked and cited.",
    "dense": "RBNN dense index: neural embedding similarity over local chunks.",
    "bm25": "Classic lexical BM25 index: fast, deterministic, no embeddings.",
    "off": "No retrieval index yet; enable it later in qwan.json or Studio.",
}

BOOL_TRUE = frozenset({"1", "true", "yes", "on", "y"})
BOOL_FALSE = frozenset({"0", "false", "no", "off", "n"})

_WINDOWS_RESERVED = frozenset(
    {
        "con",
        "prn",
        "aux",
        "nul",
        *(f"com{i}" for i in range(1, 10)),
        *(f"lpt{i}" for i in range(1, 10)),
    }
)

_PROJECT_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_MODEL_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_QMS_KEYWORDS = frozenset(
    {
        "qms",
        "import",
        "as",
        "model",
        "meta",
        "tokenizer",
        "tensor",
        "op",
        "graph",
        "input",
        "output",
        "node",
        "train",
        "let",
        "return",
        "true",
        "false",
        "zeros",
        "ones",
        "const",
        "file",
        "inline",
        "quant",
    }
)


class OnboardingError(Exception):
    """Base error for onboarding operations."""


class OnboardingValidationError(OnboardingError):
    """One or more user-facing validation failures."""

    def __init__(self, errors: Sequence[str]) -> None:
        self.errors = list(errors)
        super().__init__("; ".join(self.errors))


class KnobValidationError(OnboardingError):
    """A single knob value failed coercion or bounds validation."""

    def __init__(self, path: str, errors: Sequence[str]) -> None:
        self.path = path
        self.errors = list(errors)
        super().__init__(f"{path}: " + "; ".join(self.errors))


# ---------------------------------------------------------------------------
# Knob model
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class KnobSpec:
    """One typed qwan.json knob surfaced during onboarding."""

    path: str
    label: str
    kind: str
    default: Any
    description: str = ""
    example: Any = None
    choices: tuple[Any, ...] = ()
    minimum: float | None = None
    maximum: float | None = None
    group: str = "General"
    why: str = ""
    docs_anchor: str = ""
    advanced: bool = False

    @property
    def short_path(self) -> str:
        return self.path

    @property
    def is_bool(self) -> bool:
        return self.kind == "boolean"

    @property
    def is_enum(self) -> bool:
        return self.kind == "enum" and bool(self.choices)

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "label": self.label,
            "kind": self.kind,
            "default": self.default,
            "description": self.description,
            "example": self.example,
            "choices": list(self.choices),
            "minimum": self.minimum,
            "maximum": self.maximum,
            "group": self.group,
            "why": self.why,
            "docs_anchor": self.docs_anchor,
            "advanced": self.advanced,
        }

    def format_value(self, value: Any) -> str:
        if self.kind == "boolean":
            return "true" if bool(value) else "false"
        if self.kind == "enum" and not isinstance(value, str):
            hope = self.coerce(value)
            return str(hope)
        if isinstance(value, bool):
            return "true" if value else "false"
        if isinstance(value, (list, tuple)):
            return json.dumps(list(value), ensure_ascii=False)
        if value is None:
            return "null"
        return str(value)

    def validate(self, value: Any) -> list[str]:
        errors: list[str] = []
        if self.kind == "boolean":
            if not isinstance(value, bool):
                errors.append(f"must be true or false (got {value!r})")
            return errors
        if self.kind == "integer":
            if isinstance(value, bool) or not isinstance(value, int):
                errors.append(f"must be an integer (got {value!r})")
                return errors
            if self.minimum is not None and value < self.minimum:
                errors.append(f"must be >= {int(self.minimum)} (got {value})")
            if self.maximum is not None and value > self.maximum:
                errors.append(f"must be <= {int(self.maximum)} (got {value})")
            return errors
        if self.kind == "number":
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                errors.append(f"must be a number (got {value!r})")
                return errors
            number = float(value)
            if number != number or number in (float("inf"), float("-inf")):
                errors.append("must be a finite number")
                return errors
            if self.minimum is not None and number < self.minimum:
                errors.append(f"must be >= {self.minimum:g} (got {number:g})")
            if self.maximum is not None and number > self.maximum:
                errors.append(f"must be <= {self.maximum:g} (got {number:g})")
            return errors
        if self.kind == "enum":
            if self.choices and value not in self.choices:
                rendered = ", ".join(self.format_choice(choice) for choice in self.choices)
                errors.append(f"must be one of: {rendered} (got {value!r})")
            return errors
        if self.kind == "string":
            if not isinstance(value, str):
                errors.append(f"must be a string (got {value!r})")
                return errors
            if _CONTROL_RE.search(value):
                errors.append("cannot contain control characters")
            if len(value) > 4096:
                errors.append("must be 4096 characters or fewer")
            return errors
        if self.kind == "list":
            if not isinstance(value, (list, tuple)):
                errors.append(f"must be a list (got {value!r})")
            return errors
        errors.append(f"unsupported knob kind {self.kind!r}")
        return errors

    def format_choice(self, choice: Any) -> str:
        if isinstance(choice, bool):
            return "true" if choice else "false"
        if isinstance(choice, int) and not isinstance(choice, bool):
            return str(choice)
        if isinstance(choice, float):
            return f"{choice:g}"
        return str(choice)

    def coerce(self, value: Any) -> Any:
        """Coerce a scalar (often text input) to the typed knob value."""
        if self.kind == "boolean":
            if isinstance(value, bool):
                return value
            if isinstance(value, str):
                key = value.strip().lower()
                if key in BOOL_TRUE:
                    return True
                if key in BOOL_FALSE:
                    return False
            raise KnobValidationError(self.path, ["must be true or false"])
        if self.kind == "integer":
            if isinstance(value, bool):
                raise KnobValidationError(self.path, ["must be an integer"])
            if isinstance(value, int):
                coerced: Any = value
            elif isinstance(value, float) and value.is_integer():
                coerced = int(value)
            elif isinstance(value, str):
                try:
                    coerced = int(value.strip(), 10)
                except ValueError as exc:
                    raise KnobValidationError(
                        self.path, [f"must be an integer (got {value!r})"]
                    ) from exc
            else:
                raise KnobValidationError(self.path, [f"must be an integer (got {value!r})"])
        elif self.kind == "number":
            if isinstance(value, bool):
                raise KnobValidationError(self.path, ["must be a number"])
            if isinstance(value, (int, float)):
                coerced = float(value)
            elif isinstance(value, str):
                try:
                    coerced = float(value.strip())
                except ValueError as exc:
                    raise KnobValidationError(
                        self.path, [f"must be a number (got {value!r})"]
                    ) from exc
            else:
                raise KnobValidationError(self.path, [f"must be a number (got {value!r})"])
        elif self.kind == "enum":
            if isinstance(value, str):
                text = value.strip()
                for choice in self.choices:
                    if text == self.format_choice(choice):
                        coerced = choice
                        break
                    if isinstance(choice, str) and text.lower() == choice.lower():
                        coerced = choice
                        break
                else:
                    rendered = ", ".join(self.format_choice(c) for c in self.choices)
                    raise KnobValidationError(
                        self.path, [f"must be one of: {rendered} (got {value!r})"]
                    )
            else:
                coerced = value
        elif self.kind == "list":
            if isinstance(value, str):
                text = value.strip()
                if not text:
                    coerced = []
                elif text.startswith("["):
                    try:
                        parsed = json.loads(text)
                    except ValueError as exc:
                        raise KnobValidationError(
                            self.path, [f"must be a JSON list (got {value!r})"]
                        ) from exc
                    if not isinstance(parsed, list):
                        raise KnobValidationError(self.path, ["must be a JSON list"])
                    coerced = parsed
                else:
                    coerced = [part.strip() for part in text.split(",") if part.strip()]
            elif isinstance(value, tuple):
                coerced = list(value)
            else:
                coerced = value
        else:
            coerced = value
        errors = self.validate(coerced)
        if errors:
            raise KnobValidationError(self.path, errors)
        if self.kind == "integer":
            return int(coerced)
        if self.kind == "number":
            return float(coerced)
        return coerced


@dataclass(frozen=True)
class KnobChange:
    """One row in the knob diff review."""

    spec: KnobSpec
    value: Any
    default: Any
    changed: bool

    @property
    def path(self) -> str:
        return self.spec.path

    @property
    def label(self) -> str:
        return self.spec.label

    @property
    def value_text(self) -> str:
        return self.spec.format_value(self.value)

    @property
    def default_text(self) -> str:
        return self.spec.format_value(self.default)

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "label": self.label,
            "kind": self.spec.kind,
            "group": self.spec.group,
            "value": self.value,
            "formatted": self.value_text,
            "default": self.default,
            "default_formatted": self.default_text,
            "changed": self.changed,
            "advanced": self.spec.advanced,
            "why": self.spec.why,
            "description": self.spec.description,
        }


# ---------------------------------------------------------------------------
# Preset model
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Preset:
    """Curated starting point for a new project."""

    id: str
    name: str
    tagline: str
    description: str
    template: str
    audience: str
    highlights: tuple[str, ...] = ()
    knobs: Mapping[str, Any] = field(default_factory=dict)
    badge: str = ""
    order: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "tagline": self.tagline,
            "description": self.description,
            "template": self.template,
            "audience": self.audience,
            "highlights": list(self.highlights),
            "knobs": dict(self.knobs),
            "badge": self.badge,
            "order": self.order,
        }


# ---------------------------------------------------------------------------
# Project draft and onboarding state
# ---------------------------------------------------------------------------
@dataclass
class ProjectDraft:
    """Everything needed to hand a project off to the init scaffold."""

    name: str = ""
    directory: str = ""
    template: str = "chat"
    model_name: str = ""
    description: str = ""
    dataset: str = "data/train.bin"
    checkpoint: str = ""
    include_train: bool = True
    git: bool = False
    force: bool = False
    dry_run: bool = False
    preset_id: str = "local-assistant"
    retrieval_enabled: bool = True
    retrieval_mode: str = "hybrid"
    retrieval_backend: str = "builtin"
    corpus_path: str = "corpus"
    instant_train: bool = True
    open_in_studio: bool = True
    knobs: dict[str, Any] = field(default_factory=dict)
    skipped_review: bool = False

    def copy(self) -> "ProjectDraft":
        return replace(self, knobs=dict(self.knobs))

    def effective_model_name(self) -> str:
        if self.model_name.strip():
            return self.model_name.strip()
        return derive_model_name(self.name or "qwan_project")

    def effective_directory(self, cwd: str | None = None) -> str:
        raw = self.directory.strip()
        if raw:
            return raw
        base = self.name.strip() or "qwan-project"
        return base

    def effective_retrieval_mode(self) -> str:
        mode = (self.retrieval_mode or "hybrid").strip().lower()
        if mode not in RETRIEVAL_MODES:
            return "hybrid"
        if not self.retrieval_enabled:
            return "off"
        return mode

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "directory": self.directory,
            "template": self.template,
            "model_name": self.model_name,
            "description": self.description,
            "dataset": self.dataset,
            "checkpoint": self.checkpoint,
            "include_train": self.include_train,
            "git": self.git,
            "force": self.force,
            "dry_run": self.dry_run,
            "preset_id": self.preset_id,
            "retrieval_enabled": self.retrieval_enabled,
            "retrieval_mode": self.retrieval_mode,
            "retrieval_backend": self.retrieval_backend,
            "corpus_path": self.corpus_path,
            "instant_train": self.instant_train,
            "open_in_studio": self.open_in_studio,
            "knobs": dict(self.knobs),
            "skipped_review": self.skipped_review,
        }


@dataclass
class OnboardingProfile:
    """The persisted selection made during onboarding."""

    schema_version: int = ONBOARDING_SCHEMA_VERSION
    preset_id: str = "local-assistant"
    preset_name: str = ""
    project_name: str = ""
    project_directory: str = ""
    template: str = "chat"
    retrieval_enabled: bool = True
    retrieval_mode: str = "hybrid"
    corpus_path: str = "corpus"
    instant_train: bool = True
    open_in_studio: bool = True
    knobs: dict[str, Any] = field(default_factory=dict)
    skipped_review: bool = False
    qwan_json_path: str = ""
    updated_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "preset_id": self.preset_id,
            "preset_name": self.preset_name,
            "project_name": self.project_name,
            "project_directory": self.project_directory,
            "template": self.template,
            "retrieval_enabled": self.retrieval_enabled,
            "retrieval_mode": self.retrieval_mode,
            "corpus_path": self.corpus_path,
            "instant_train": self.instant_train,
            "open_in_studio": self.open_in_studio,
            "knobs": dict(self.knobs),
            "skipped_review": self.skipped_review,
            "qwan_json_path": self.qwan_json_path,
            "updated_at": float(self.updated_at),
        }

    @classmethod
    def from_dict(cls, data: Any) -> "OnboardingProfile":
        if not isinstance(data, Mapping):
            return cls()
        knobs = data.get("knobs")
        return cls(
            schema_version=_positive_int(data.get("schema_version"), ONBOARDING_SCHEMA_VERSION),
            preset_id=_text(data.get("preset_id"), "local-assistant") or "local-assistant",
            preset_name=_text(data.get("preset_name"), ""),
            project_name=_text(data.get("project_name"), ""),
            project_directory=_text(data.get("project_directory"), ""),
            template=_normalize_template_safe(data.get("template")),
            retrieval_enabled=bool(data.get("retrieval_enabled")) if isinstance(data.get("retrieval_enabled"), bool) else True,
            retrieval_mode=_text(data.get("retrieval_mode"), "hybrid") or "hybrid",
            corpus_path=_text(data.get("corpus_path"), "corpus") or "corpus",
            instant_train=bool(data.get("instant_train")) if isinstance(data.get("instant_train"), bool) else True,
            open_in_studio=bool(data.get("open_in_studio")) if isinstance(data.get("open_in_studio"), bool) else True,
            knobs=dict(knobs) if isinstance(knobs, Mapping) else {},
            skipped_review=bool(data.get("skipped_review")) if isinstance(data.get("skipped_review"), bool) else False,
            qwan_json_path=_text(data.get("qwan_json_path"), ""),
            updated_at=_timestamp(data.get("updated_at")),
        )


@dataclass
class OnboardingState:
    """Persisted onboarding completion / skip profile state."""

    version: int = STATE_VERSION
    completed: bool = False
    skipped: bool = False
    completed_at: float = 0.0
    skipped_at: float = 0.0
    updated_at: float = 0.0
    seen_why_knobs: bool = False
    runs: int = 0
    profile: OnboardingProfile = field(default_factory=OnboardingProfile)

    @property
    def dismissed(self) -> bool:
        return bool(self.completed or self.skipped)

    @property
    def status(self) -> str:
        if self.completed:
            return "complete"
        if self.skipped:
            return "skipped"
        return "pending"

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "completed": self.completed,
            "skipped": self.skipped,
            "completed_at": float(self.completed_at),
            "skipped_at": float(self.skipped_at),
            "updated_at": float(self.updated_at),
            "seen_why_knobs": self.seen_why_knobs,
            "runs": int(self.runs),
            "profile": self.profile.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: Any) -> "OnboardingState":
        if not isinstance(data, Mapping):
            return cls()
        return cls(
            version=_positive_int(data.get("version"), STATE_VERSION),
            completed=bool(data.get("completed")) if isinstance(data.get("completed"), bool) else False,
            skipped=bool(data.get("skipped")) if isinstance(data.get("skipped"), bool) else False,
            completed_at=_timestamp(data.get("completed_at")),
            skipped_at=_timestamp(data.get("skipped_at")),
            updated_at=_timestamp(data.get("updated_at")),
            seen_why_knobs=bool(data.get("seen_why_knobs")) if isinstance(data.get("seen_why_knobs"), bool) else False,
            runs=max(0, _positive_int(data.get("runs"), 0)),
            profile=OnboardingProfile.from_dict(data.get("profile")),
        )


@dataclass
class CreationOutcome:
    """Normalised result returned by the project-creation adapter."""

    ok: bool
    directory: str = ""
    project_name: str = ""
    adapter: str = ""
    files: list[dict[str, str]] = field(default_factory=list)
    created_dirs: list[str] = field(default_factory=list)
    git_status: str = "skipped"
    git_message: str = ""
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    dry_run: bool = False
    compiled_path: str = ""
    spec_path: str = "model.qms"

    @property
    def exit_code(self) -> int:
        return 0 if self.ok else 1

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "directory": self.directory,
            "project_name": self.project_name,
            "adapter": self.adapter,
            "files": [dict(item) for item in self.files],
            "created_dirs": list(self.created_dirs),
            "git_status": self.git_status,
            "git_message": self.git_message,
            "warnings": list(self.warnings),
            "errors": list(self.errors),
            "dry_run": self.dry_run,
            "compiled_path": self.compiled_path,
            "spec_path": self.spec_path,
        }


@dataclass
class QuickAction:
    """One ready-screen next step."""

    id: str
    label: str
    command: str
    detail: str = ""
    primary: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "command": self.command,
            "detail": self.detail,
            "primary": self.primary,
        }


@dataclass
class OnboardingResult:
    """Final result of a completed (or cancelled) onboarding run."""

    cancelled: bool = False
    skipped: bool = False
    dry_run: bool = False
    profile: OnboardingProfile = field(default_factory=OnboardingProfile)
    creation: CreationOutcome | None = None
    qwan_json_path: str = ""
    next_steps: list[QuickAction] = field(default_factory=list)
    messages: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.cancelled and not self.skipped and (
            self.creation is None or self.creation.ok
        )

    @property
    def exit_code(self) -> int:
        if self.cancelled:
            return 130
        if self.skipped:
            return 0
        if self.creation is not None and not self.creation.ok:
            return 1
        return 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "cancelled": self.cancelled,
            "skipped": self.skipped,
            "ok": self.ok,
            "exit_code": self.exit_code,
            "dry_run": self.dry_run,
            "profile": self.profile.to_dict(),
            "creation": self.creation.to_dict() if self.creation else None,
            "qwan_json_path": self.qwan_json_path,
            "next_steps": [item.to_dict() for item in self.next_steps],
            "messages": list(self.messages),
        }


# ---------------------------------------------------------------------------
# Helpers and validation
# ---------------------------------------------------------------------------
def _text(value: Any, default: str = "") -> str:
    if isinstance(value, str):
        return value
    if value is None:
        return default
    return str(value)


def _positive_int(value: Any, default: int) -> int:
    if isinstance(value, bool):
        return default
    if isinstance(value, int) and value >= 0:
        return value
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return parsed if parsed >= 0 else default


def _timestamp(value: Any) -> float:
    if isinstance(value, bool):
        return 0.0
    if isinstance(value, (int, float)) and value > 0:
        return float(value)
    return 0.0


def _normalize_template_safe(value: Any) -> str:
    try:
        return normalize_template(str(value or "chat"))
    except OnboardingValidationError:
        return "chat"


def normalize_template(raw: str) -> str:
    key = (raw or "").strip().lower()
    if key in TEMPLATE_ALIASES:
        return TEMPLATE_ALIASES[key]
    alt = key.replace(" ", "-")
    if alt in TEMPLATE_ALIASES:
        return TEMPLATE_ALIASES[alt]
    choices = ", ".join(TEMPLATE_IDS)
    raise OnboardingValidationError([f"unknown template '{raw}'; choose one of: {choices}"])


def template_info(raw: str) -> dict[str, Any]:
    """Return metadata for a wizard template or a legacy alias."""
    canonical = normalize_template(raw)
    info = dict(TEMPLATE_INFO[canonical])
    info["id"] = canonical
    return info


def template_directories(raw: str) -> tuple[str, ...]:
    return TEMPLATE_DIRECTORIES[normalize_template(raw)]


def init_template_for(raw: str) -> str:
    """Map an onboarding wizard template to a commands.init template name."""
    return INIT_TEMPLATE_FOR[normalize_template(raw)]


def normalize_retrieval_mode(raw: str) -> str:
    key = (raw or "").strip().lower().replace("_", "-")
    aliases = {
        "enabled": "hybrid",
        "on": "hybrid",
        "true": "hybrid",
        "neural": "dense",
        "vector": "dense",
        "lexical": "bm25",
        "none": "off",
        "disabled": "off",
        "false": "off",
    }
    key = aliases.get(key, key)
    if key not in RETRIEVAL_MODES:
        choices = ", ".join(RETRIEVAL_MODES)
        raise OnboardingValidationError(
            [f"unknown retrieval mode '{raw}'; choose one of: {choices}"]
        )
    return key


def validate_retrieval_mode(value: str) -> list[str]:
    try:
        normalize_retrieval_mode(value)
    except OnboardingValidationError as exc:
        return list(exc.errors)
    return []


def validate_backend(value: str) -> list[str]:
    raw = (value or "").strip().lower()
    if raw in ("builtin", "ann", "exact", "disk"):
        return []
    return ["Retrieval backend must be one of: builtin, ann, exact, disk."]


def open_in_studio_command(directory: str) -> str:
    target = (directory or ".").strip() or "."
    return f"qwan studio --workspace {target}"


def slugify(value: str) -> str:
    """Turn a project name into a filesystem-friendly slug."""
    cleaned = re.sub(r"[^a-z0-9]+", "-", (value or "").strip().lower())
    cleaned = re.sub(r"-+", "-", cleaned).strip("-")
    if not cleaned:
        cleaned = "qwan-project"
    return cleaned[:64].rstrip("-") or "qwan-project"


def derive_model_name(project_name: str) -> str:
    """Turn a project name into a safe .qms model identifier."""
    cleaned = re.sub(r"[^A-Za-z0-9_]+", "_", (project_name or "").strip())
    cleaned = re.sub(r"_+", "_", cleaned).strip("_")
    if not cleaned:
        cleaned = "qwan_model"
    if cleaned[0].isdigit():
        cleaned = "model_" + cleaned
    if cleaned in _QMS_KEYWORDS:
        cleaned = "model_" + cleaned
    if len(cleaned) > 64:
        cleaned = cleaned[:64].rstrip("_") or "qwan_model"
        if cleaned in _QMS_KEYWORDS:
            cleaned = "model_" + cleaned[:58]
    return cleaned


def validate_project_name(name: str) -> list[str]:
    name = (name or "").strip()
    errors: list[str] = []
    if not name:
        errors.append("Project name is required.")
        return errors
    if len(name) > 64:
        errors.append("Project name must be 64 characters or fewer.")
    if name in {".", ".."}:
        errors.append("Project name cannot be '.' or '..'.")
        return errors
    if "/" in name or "\\" in name:
        errors.append("Project name cannot contain path separators.")
    if _CONTROL_RE.search(name):
        errors.append("Project name cannot contain control characters.")
    if not _PROJECT_NAME_RE.match(name):
        errors.append(
            "Use letters, digits, '.', '_' or '-' and start with a letter or digit."
        )
    if name.endswith(".") or name.endswith(" "):
        errors.append("Project name cannot end with '.' or a space.")
    if name.split(".")[0].lower() in _WINDOWS_RESERVED:
        errors.append(f"Project name '{name}' is a reserved device name.")
    return errors


def validate_directory(value: str) -> list[str]:
    raw = (value or "").strip()
    if not raw:
        return []
    errors: list[str] = []
    if len(raw) > 1024:
        errors.append("Directory path must be 1024 characters or fewer.")
    if "\x00" in raw or _CONTROL_RE.search(raw):
        errors.append("Directory path cannot contain control characters.")
    if raw in {"/", "\\"}:
        errors.append("Refusing to use the filesystem root as a project directory.")
    return errors


def validate_model_name(name: str) -> list[str]:
    raw = (name or "").strip()
    if not raw:
        return []
    errors: list[str] = []
    if len(raw) > 64:
        errors.append("Model identifier must be 64 characters or fewer.")
    if not _MODEL_NAME_RE.match(raw):
        errors.append(
            "Model identifier must be an ASCII identifier: letters, digits and '_'."
        )
    elif raw in _QMS_KEYWORDS:
        errors.append(f"Model identifier '{raw}' is reserved by the model spec language.")
    return errors


def validate_description(value: str, limit: int = 240) -> list[str]:
    raw = (value or "").strip()
    if not raw:
        return []
    errors: list[str] = []
    if len(raw) > limit:
        errors.append(f"Description must be {limit} characters or fewer.")
    if _CONTROL_RE.search(raw):
        errors.append("Description must be a single line of printable text.")
    return errors


def validate_relative_path(value: str, label: str) -> list[str]:
    raw = (value or "").strip()
    if not raw:
        return [f"{label} cannot be empty."]
    errors: list[str] = []
    if len(raw) > 256:
        errors.append(f"{label} must be 256 characters or fewer.")
    if _CONTROL_RE.search(raw):
        errors.append(f"{label} cannot contain control characters.")
    if "\\" in raw:
        errors.append(f"{label} must use '/' separators.")
    if raw.startswith("/") or raw.startswith("~"):
        errors.append(f"{label} must be a relative path inside the project.")
    if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", raw):
        errors.append(f"{label} must be a local relative path, not a URL.")
    parts = [part for part in raw.split("/") if part not in ("", ".")]
    if any(part == ".." for part in parts):
        errors.append(f"{label} cannot contain '..'.")
    if not parts:
        errors.append(f"{label} must name a file or directory.")
    return errors


def validate_knobs(knobs: Mapping[str, Any], specs: Mapping[str, KnobSpec]) -> dict[str, list[str]]:
    errors: dict[str, list[str]] = {}
    for path, value in knobs.items():
        spec = specs.get(path)
        if spec is None:
            errors[path] = [f"unknown knob '{path}'"]
            continue
        issues = spec.validate(value)
        if issues:
            errors[path] = issues
    return errors


def diff_knobs(
    knobs: Mapping[str, Any],
    specs: Mapping[str, KnobSpec],
    paths: Iterable[str] | None = None,
) -> list[KnobChange]:
    """Build a deterministic diff view of changed vs default values."""
    ordered = list(paths) if paths is not None else list(specs.keys())
    changes: list[KnobChange] = []
    for path in ordered:
        spec = specs.get(path)
        if spec is None:
            continue
        if path in knobs:
            value = knobs[path]
        else:
            value = spec.default
        changes.append(
            KnobChange(
                spec=spec,
                value=value,
                default=spec.default,
                changed=not _values_equal(value, spec.default),
            )
        )
    return changes


def _values_equal(left: Any, right: Any) -> bool:
    if isinstance(left, bool) or isinstance(right, bool):
        return left is right
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return float(left) == float(right)
    if isinstance(left, (list, tuple)) and isinstance(right, (list, tuple)):
        return list(left) == list(right)
    return left == right


def utc_timestamp() -> float:
    return time.time()


@dataclass(frozen=True)
class DocLink:
    title: str
    path: str
    description: str

    def to_dict(self) -> dict[str, str]:
        return {"title": self.title, "path": self.path, "description": self.description}


@dataclass(frozen=True)
class HelpSection:
    heading: str
    body: str
    example: str = ""

    def to_dict(self) -> dict[str, str]:
        return {"heading": self.heading, "body": self.body, "example": self.example}
