"""Data models and template catalogue for ``qwan init`` / ``qwan new``.

This module is intentionally free of I/O and third-party imports so that it
can be used by the plain Rich CLI path, the Textual wizard, and any test
harness without pulling in the UI stack.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Dict, Tuple


TEMPLATE_IDS: Tuple[str, ...] = (
    "language-model",
    "classifier",
    "embedding",
    "blank",
)

TEMPLATE_ALIASES: Dict[str, str] = {
    "language-model": "language-model",
    "language_model": "language-model",
    "lm": "language-model",
    "llm": "language-model",
    "text": "language-model",
    "classifier": "classifier",
    "classification": "classifier",
    "classify": "classifier",
    "embedding": "embedding",
    "embeddings": "embedding",
    "embed": "embedding",
    "blank": "blank",
    "minimal": "blank",
    "empty": "blank",
}

GENERATOR_VERSION = "0.1.0"
DEFAULT_DATASET = "data/train.bin"
DEFAULT_CHECKPOINT_DIR = "out"


@dataclass(frozen=True)
class TemplateInfo:
    """Human-facing metadata for one project template."""

    id: str
    title: str
    description: str
    dataset_hints: Tuple[str, ...]
    uses_tokenizer: bool
    supports_train: bool
    default_description: str


TEMPLATES: Dict[str, TemplateInfo] = {
    "language-model": TemplateInfo(
        id="language-model",
        title="Language model",
        description=(
            "Token embedding, residual RMSNorm/linear blocks, and a tied-width "
            "output head trained with token cross-entropy."
        ),
        dataset_hints=(
            "Plain UTF-8 text files, one document or line per record.",
            "The tokenizer builds a byte-level vocabulary of vocab_size tokens.",
            "Pack tokenized records into data/train.bin for the train block.",
            "Hold out a slice of documents as data/val.bin before training.",
        ),
        uses_tokenizer=True,
        supports_train=True,
        default_description="Causal token language model scaffolded by qwan init",
    ),
    "classifier": TemplateInfo(
        id="classifier",
        title="Classifier",
        description=(
            "Two-layer dense classifier (linear -> GELU -> linear) with "
            "cross-entropy loss over integer class targets."
        ),
        dataset_hints=(
            "Precompute fixed-size feature rows (feature_dim f32 values).",
            "Each record pairs one feature row with one integer class label.",
            "Class labels must be in [0, num_classes) and stored as i32.",
            "Write training records to data/train.bin and validation rows to data/val.bin.",
        ),
        uses_tokenizer=True,
        supports_train=True,
        default_description="Dense classifier scaffolded by qwan init",
    ),
    "embedding": TemplateInfo(
        id="embedding",
        title="Embedding encoder",
        description=(
            "Token embedding table followed by RMSNorm, exposing normalized "
            "embeddings as the graph output. Inference-focused; no train block."
        ),
        dataset_hints=(
            "Text corpus for tokenizer vocabulary construction (UTF-8).",
            "Embedding rows are produced by a training or import workflow.",
            "Keep token ids in [0, vocab_size) when running the encoder.",
            "Add a train block with an mse/cross-entropy objective if you train it.",
        ),
        uses_tokenizer=True,
        supports_train=False,
        default_description="Token embedding encoder scaffolded by qwan init",
    ),
    "blank": TemplateInfo(
        id="blank",
        title="Blank spec",
        description=(
            "Minimal numeric graph (one linear layer) with no tokenizer, "
            "training plan, or assumed dataset format."
        ),
        dataset_hints=(
            "No dataset is assumed by the blank template.",
            "Declare tensors and graph nodes in model.qms for your own inputs.",
            "Add a train block and dataset path when you are ready to train.",
            "Numeric inputs are f32 [batch, feature_dim] by default.",
        ),
        uses_tokenizer=False,
        supports_train=False,
        default_description="Minimal numeric model scaffolded by qwan init",
    ),
}


@dataclass(frozen=True)
class ModelSettings:
    """Hyper-parameters written into the generated spec and qwan.toml."""

    vocab_size: int = 4096
    dim: int = 128
    layers: int = 2
    seq_len: int = 128
    num_classes: int = 4
    embedding_dim: int = 128
    feature_dim: int = 64
    hidden_dim: int = 64
    epochs: int = 3
    batch_size: int = 16
    learning_rate: float = 0.001
    seed: int = 42

    def with_updates(self, **changes: object) -> "ModelSettings":
        return replace(self, **changes)


@dataclass(frozen=True)
class InitOptions:
    """Raw options collected from argparse or the wizard."""

    name: str | None = None
    directory: str | None = None
    command: str = "init"
    template: str = "language-model"
    model_name: str | None = None
    description: str | None = None
    dataset: str = DEFAULT_DATASET
    checkpoint: str | None = None
    include_train: bool = True
    git: bool = False
    force: bool = False
    dry_run: bool = False
    non_interactive: bool = False
    wizard: bool = False
    settings: ModelSettings = field(default_factory=ModelSettings)


@dataclass(frozen=True)
class ResolvedProject:
    """Validated, fully-resolved project ready for file generation."""

    name: str
    model_name: str
    template: str
    directory: Path
    display_directory: str
    description: str
    dataset: str
    checkpoint: str
    include_train: bool
    git: bool
    force: bool
    dry_run: bool
    settings: ModelSettings

    @property
    def template_info(self) -> TemplateInfo:
        return TEMPLATES[self.template]

    @property
    def spec_path(self) -> str:
        return "model.qms"

    @property
    def config_path(self) -> str:
        return "qwan.toml"

    @property
    def compiled_path(self) -> str:
        return f"compiled/{self.name}.qbin"


@dataclass(frozen=True)
class PlannedFile:
    """One generated file and the action that will be taken for it."""

    path: str
    content: str
    action: str  # "create" or "overwrite"


@dataclass
class InitResult:
    """Outcome of planning or writing a project."""

    project: ResolvedProject
    dry_run: bool
    files: list[PlannedFile] = field(default_factory=list)
    created_dirs: list[str] = field(default_factory=list)
    git_status: str = "skipped"
    git_message: str = ""
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors

    @property
    def exit_code(self) -> int:
        if self.ok:
            return 0
        return 1

    @property
    def created_files(self) -> list[str]:
        return [f.path for f in self.files if f.action == "create"]

    @property
    def overwritten_files(self) -> list[str]:
        return [f.path for f in self.files if f.action == "overwrite"]


class InitError(Exception):
    """Base error for the init command."""


class ValidationError(InitError):
    """One or more user-facing validation failures."""

    def __init__(self, errors: list[str] | tuple[str, ...]) -> None:
        self.errors = list(errors)
        super().__init__("; ".join(self.errors))


class ScaffoldError(InitError):
    """Raised when a project cannot be planned or written safely."""
