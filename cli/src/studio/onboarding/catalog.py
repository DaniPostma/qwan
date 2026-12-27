"""Curated presets, knob catalogue, and explainer content for onboarding.

The full ``qwan.json`` schema is intentionally broad.  Onboarding does not ask
anyone to read it end to end: it surfaces a small, high-signal slice, explains
why the rest exists, and shows exactly which values differ from defaults.

Schema defaults and bounds are read from ``schema/qwan.schema.json`` when the
checkout is available; a static fallback keeps the flow usable from an
installed wheel that does not ship the repository schema.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any, Mapping

from .models import DocLink, HelpSection, KnobSpec, Preset

# Documented size of the complete qwan.json schema.  The live schema file is
# inspected when present so the UI can stay honest about the bundled snapshot.
DOCUMENTED_KNOB_TOTAL = 1110
DOCUMENTED_SECTION_TOTAL = 37

DOC_LINKS: tuple[DocLink, ...] = (
    DocLink(
        "Projects guide",
        "docs/guides/projects.md",
        "Creating projects, qwan.toml vs qwan.json, and workspace layout.",
    ),
    DocLink(
        "Configuration guide",
        "docs/guides/config.md",
        "How layered configuration, profiles, and validation fit together.",
    ),
    DocLink(
        "Model specification",
        "docs/spec/model-spec-language.md",
        "The .qms model source that qwan.json accompanies.",
    ),
    DocLink(
        "Compiling guide",
        "docs/guides/compiling.md",
        "Turning model.qms into a runnable qbin artifact.",
    ),
    DocLink(
        "Training guide",
        "docs/guides/training.md",
        "Datasets, optimizers, and checkpoint knobs.",
    ),
    DocLink(
        "Master schema",
        "cli/schema/qwan.schema.json",
        "Every section, knob, type, bound, default, example, profile, validation, and migration.",
    ),
    DocLink(
        "Settings spec",
        "cli/docs/spec/settings.md",
        "How the 1110-knob file, profiles, validation, migration, and RBNN knobs fit together.",
    ),
)

# path -> (label, group, why, docs_anchor, advanced, fallback metadata)
_KNOB_META: dict[str, tuple[str, str, str, str, bool, dict[str, Any]]] = {
    "project.identity.name": (
        "Project name",
        "Project & identity",
        "Shown in the studio, generated docs, and project reports.",
        "project.identity.name",
        False,
        {"kind": "string", "default": "qwan-project"},
    ),
    "project.identity.slug": (
        "Project slug",
        "Project & identity",
        "Filesystem-friendly identifier used for artifact names and links.",
        "project.identity.slug",
        False,
        {"kind": "string", "default": "qwan-project"},
    ),
    "project.identity.description": (
        "Description",
        "Project & identity",
        "One line that explains what this project is for.",
        "project.identity.description",
        False,
        {"kind": "string", "default": "Local QWAN project."},
    ),
    "project.identity.license": (
        "License",
        "Project & identity",
        "Recorded with artifacts so shared models carry clear terms.",
        "project.identity.license",
        False,
        {
            "kind": "enum",
            "default": "MIT",
            "choices": ("MIT", "Apache-2.0", "BSD-3-Clause", "GPL-3.0-only", "proprietary"),
        },
    ),
    "project.behavior.default_profile": (
        "Default profile",
        "Project & identity",
        "Selects the baseline behavior profile for commands and services.",
        "project.behavior.default_profile",
        False,
        {
            "kind": "enum",
            "default": "local",
            "choices": ("local", "dev", "ci", "prod", "experimental", "auditor"),
        },
    ),
    "project.behavior.offline_only": (
        "Offline only",
        "Project & identity",
        "Keeps the project local by default; outbound network use must be explicit.",
        "project.behavior.offline_only",
        False,
        {"kind": "boolean", "default": True},
    ),
    "project.behavior.strict_mode": (
        "Strict validation",
        "Project & identity",
        "Rejects unknown keys instead of silently ignoring typos.",
        "project.behavior.strict_mode",
        False,
        {"kind": "boolean", "default": True},
    ),
    "project.behavior.deterministic_seed": (
        "Deterministic seed",
        "Project & identity",
        "Makes seeded operations reproducible across runs.",
        "project.behavior.deterministic_seed",
        False,
        {"kind": "integer", "default": 42, "minimum": 0, "maximum": 2147483647},
    ),
    "model.architecture.family": (
        "Architecture family",
        "Model shape",
        "Chooses the core block family the runtime expects.",
        "model.architecture.family",
        False,
        {
            "kind": "enum",
            "default": "transformer",
            "choices": ("transformer", "mamba", "hybrid", "mlp", "custom"),
        },
    ),
    "model.architecture.hidden_size": (
        "Hidden size",
        "Model shape",
        "Embedding width and residual stream size; the largest memory driver.",
        "model.architecture.hidden_size",
        False,
        {"kind": "integer", "default": 2048, "minimum": 64, "maximum": 65536},
    ),
    "model.architecture.num_layers": (
        "Layers",
        "Model shape",
        "Depth of the residual stack; trades quality for latency and memory.",
        "model.architecture.num_layers",
        False,
        {"kind": "integer", "default": 24, "minimum": 1, "maximum": 512},
    ),
    "model.architecture.num_attention_heads": (
        "Attention heads",
        "Model shape",
        "Query heads per attention block.",
        "model.architecture.num_attention_heads",
        False,
        {"kind": "integer", "default": 16, "minimum": 1, "maximum": 256},
    ),
    "model.architecture.num_kv_heads": (
        "KV heads",
        "Model shape",
        "Key/value heads for grouped-query attention; fewer saves cache memory.",
        "model.architecture.num_kv_heads",
        True,
        {"kind": "integer", "default": 8, "minimum": 1, "maximum": 256},
    ),
    "model.vocabulary.vocab_size": (
        "Vocabulary size",
        "Model shape",
        "Size of the tokenizer vocabulary and output projection.",
        "model.vocabulary.vocab_size",
        False,
        {"kind": "integer", "default": 32000, "minimum": 512, "maximum": 1048576},
    ),
    "model.vocabulary.tokenizer": (
        "Tokenizer",
        "Model shape",
        "Algorithm used to turn text into token ids.",
        "model.vocabulary.tokenizer",
        False,
        {
            "kind": "enum",
            "default": "unigram",
            "choices": ("unigram", "bpe", "byte", "wordpiece"),
        },
    ),
    "model.context.max_context_tokens": (
        "Max context tokens",
        "Model shape",
        "Upper bound on prompt plus generated tokens.",
        "model.context.max_context_tokens",
        False,
        {"kind": "integer", "default": 8192, "minimum": 128, "maximum": 1048576},
    ),
    "model.context.tie_embeddings": (
        "Tie embeddings",
        "Model shape",
        "Shares input and output embedding weights to save parameters.",
        "model.context.tie_embeddings",
        True,
        {"kind": "boolean", "default": True},
    ),
    "quant.scheme.enabled": (
        "Quantization enabled",
        "Quantization",
        "Stores weights at reduced precision for a smaller, faster artifact.",
        "quant.scheme.enabled",
        False,
        {"kind": "boolean", "default": True},
    ),
    "quant.scheme.weight_bits": (
        "Weight bits",
        "Quantization",
        "Bits per quantized weight; lower is smaller and usually less accurate.",
        "quant.scheme.weight_bits",
        False,
        {"kind": "enum", "default": 4, "choices": (2, 3, 4, 5, 6, 8)},
    ),
    "quant.scheme.group_size": (
        "Quantization group size",
        "Quantization",
        "Weights per scale group; smaller groups preserve more accuracy.",
        "quant.scheme.group_size",
        True,
        {"kind": "integer", "default": 128, "minimum": 16, "maximum": 4096},
    ),
    "inference.decoding.strategy": (
        "Decoding strategy",
        "Inference",
        "How the next token is selected: greedy, beam, or sampling.",
        "inference.decoding.strategy",
        False,
        {
            "kind": "enum",
            "default": "sampling",
            "choices": ("greedy", "beam", "sampling", "contrastive", "mirostat"),
        },
    ),
    "inference.decoding.temperature": (
        "Temperature",
        "Inference",
        "Sampling randomness; zero approaches deterministic greedy output.",
        "inference.decoding.temperature",
        False,
        {"kind": "number", "default": 0.7, "minimum": 0.0, "maximum": 5.0},
    ),
    "inference.decoding.top_p": (
        "Top-p",
        "Inference",
        "Nucleus sampling mass; lower values keep output tighter.",
        "inference.decoding.top_p",
        True,
        {"kind": "number", "default": 0.9, "minimum": 0.0, "maximum": 1.0},
    ),
    "inference.limits.max_new_tokens": (
        "Max new tokens",
        "Inference",
        "Default generation budget per response.",
        "inference.limits.max_new_tokens",
        False,
        {"kind": "integer", "default": 512, "minimum": 1, "maximum": 1048576},
    ),
    "inference.modes.stream": (
        "Stream responses",
        "Inference",
        "Stream tokens as they are produced instead of waiting for completion.",
        "inference.modes.stream",
        True,
        {"kind": "boolean", "default": True},
    ),
    "training.loop.epochs": (
        "Training epochs",
        "Training",
        "Number of passes over the training split.",
        "training.loop.epochs",
        False,
        {"kind": "integer", "default": 3, "minimum": 1, "maximum": 10000},
    ),
    "training.loop.batch_size": (
        "Batch size",
        "Training",
        "Examples per optimizer step.",
        "training.loop.batch_size",
        False,
        {"kind": "integer", "default": 8, "minimum": 1, "maximum": 1048576},
    ),
    "training.optimizer.learning_rate": (
        "Learning rate",
        "Training",
        "Step size for the optimizer.",
        "training.optimizer.learning_rate",
        False,
        {"kind": "number", "default": 0.0003, "minimum": 0.0, "maximum": 1.0},
    ),
    "training.data.dataset_path": (
        "Dataset path",
        "Training",
        "Project-relative path to the prepared training data.",
        "training.data.dataset_path",
        False,
        {"kind": "string", "default": "dataset"},
    ),
    "tools.registry.enabled": (
        "Tools enabled",
        "Tools & privacy",
        "Exposes the local tool registry to the runtime.",
        "tools.registry.enabled",
        False,
        {"kind": "boolean", "default": True},
    ),
    "tools.policy.allow_shell": (
        "Allow shell tool",
        "Tools & privacy",
        "Off by default: shell access is the highest-risk local capability.",
        "tools.policy.allow_shell",
        False,
        {"kind": "boolean", "default": False},
    ),
    "tools.policy.allow_network": (
        "Allow network tools",
        "Tools & privacy",
        "Off by default to preserve the local-only posture.",
        "tools.policy.allow_network",
        False,
        {"kind": "boolean", "default": False},
    ),
    "personality.identity.name": (
        "Assistant name",
        "Personality",
        "Display name used in chat and the studio.",
        "personality.identity.name",
        True,
        {"kind": "string", "default": "Qwan"},
    ),
    "personality.style.verbosity": (
        "Reply verbosity",
        "Personality",
        "Default answer length style.",
        "personality.style.verbosity",
        False,
        {
            "kind": "enum",
            "default": "balanced",
            "choices": ("terse", "concise", "balanced", "detailed"),
        },
    ),
    "personality.boundaries.privacy_first": (
        "Privacy first",
        "Personality",
        "Prefers local data and minimal disclosure in responses.",
        "personality.boundaries.privacy_first",
        True,
        {"kind": "boolean", "default": True},
    ),
    "retrieval_index.backend.enabled": (
        "Retrieval network",
        "Retrieval",
        "Builds the local RBNN neural retrieval index over the project corpus.",
        "retrieval_index.backend.enabled",
        False,
        {"kind": "boolean", "default": True},
    ),
    "retrieval_index.backend.index_type": (
        "RBNN index type",
        "Retrieval",
        "Hybrid fuses lexical BM25 and dense neural retrieval before reranking.",
        "retrieval_index.backend.index_type",
        False,
        {
            "kind": "enum",
            "default": "bm25",
            "choices": ("bm25", "dense", "hybrid", "sparse", "minhash"),
        },
    ),
    "retrieval_index.backend.backend": (
        "Index backend",
        "Retrieval",
        "Storage and search backend for the local retrieval index.",
        "retrieval_index.backend.backend",
        False,
        {"kind": "enum", "default": "builtin", "choices": ("builtin", "ann", "exact", "disk")},
    ),
    "retrieval_index.backend.index_path": (
        "Index path",
        "Retrieval",
        "Where the compiled RBNN index is written inside the project.",
        "retrieval_index.backend.index_path",
        False,
        {"kind": "string", "default": "artifacts/index.qidx"},
    ),
    "retrieval_index.chunking.chunk_size": (
        "Chunk size",
        "Retrieval",
        "Target size of each indexed chunk in tokens or characters.",
        "retrieval_index.chunking.chunk_size",
        False,
        {"kind": "integer", "default": 512, "minimum": 32, "maximum": 1048576},
    ),
    "retrieval_index.scoring.top_k": (
        "Top-k results",
        "Retrieval",
        "How many scored chunks the retrieval network returns per query.",
        "retrieval_index.scoring.top_k",
        False,
        {"kind": "integer", "default": 8, "minimum": 1, "maximum": 10000},
    ),
    "retrieval_index.query.cite_sources": (
        "Cite sources",
        "Retrieval",
        "Attach source references to retrieved context in answers.",
        "retrieval_index.query.cite_sources",
        False,
        {"kind": "boolean", "default": True},
    ),
    "retrieval_index.query.max_context_chunks": (
        "Context chunks",
        "Retrieval",
        "Maximum retrieved chunks inserted into the model context.",
        "retrieval_index.query.max_context_chunks",
        False,
        {"kind": "integer", "default": 8, "minimum": 1, "maximum": 256},
    ),
    "corpus.sources.enabled": (
        "Corpus enabled",
        "Retrieval",
        "Enable local corpus ingestion before indexing and training.",
        "corpus.sources.enabled",
        False,
        {"kind": "boolean", "default": True},
    ),
    "corpus.sources.paths": (
        "Corpus paths",
        "Retrieval",
        "Local files or directories included in the retrieval corpus.",
        "corpus.sources.paths",
        False,
        {"kind": "list", "default": ["dataset"]},
    ),
    "training.loop.enabled": (
        "Training enabled",
        "Training",
        "Allow training commands for this project.",
        "training.loop.enabled",
        False,
        {"kind": "boolean", "default": True},
    ),
    "training.loop.max_steps": (
        "Max optimizer steps",
        "Training",
        "Upper bound on optimizer steps; instant-train uses a small budget.",
        "training.loop.max_steps",
        False,
        {"kind": "integer", "default": 10000, "minimum": 1, "maximum": 100000000},
    ),
    "adapters.lora.enabled": (
        "LoRA adapters",
        "Training",
        "Enable low-rank instant adaptation without rewriting base weights.",
        "adapters.lora.enabled",
        False,
        {"kind": "boolean", "default": False},
    ),
    "fast_weights.delta.delta_enabled": (
        "Fast delta weights",
        "Training",
        "Apply fast delta weight patches on top of a base model.",
        "fast_weights.delta.delta_enabled",
        False,
        {"kind": "boolean", "default": False},
    ),
}

GROUP_ORDER: tuple[str, ...] = (
    "Project & identity",
    "Model shape",
    "Quantization",
    "Inference",
    "Retrieval",
    "Training",
    "Tools & privacy",
    "Personality",
)

GROUP_BLURBS: dict[str, str] = {
    "Project & identity": "Who the project is and how conservative its defaults are.",
    "Model shape": "Capacity, context, and vocabulary; the knobs that set memory and quality.",
    "Quantization": "How compactly weights are stored on disk and in memory.",
    "Inference": "How responses are sampled and bounded at run time.",
    "Retrieval": "The local RBNN neural retrieval network: corpus, index, chunks, citations.",
    "Training": "Optimizer, instant-train, adapters, and dataset defaults used by the train block.",
    "Tools & privacy": "Local capability boundaries; safe defaults stay off.",
    "Personality": "Voice and disclosure defaults for chat and the studio.",
}


def _repo_root() -> Path | None:
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidate = parent / "schema" / "qwan.schema.json"
        if candidate.is_file():
            return parent
    return None


@lru_cache(maxsize=1)
def _schema_leaves() -> dict[str, dict[str, Any]]:
    """Return flattened leaf metadata from the bundled schema, if present."""
    root = _repo_root()
    if root is None:
        return {}
    try:
        raw = json.loads((root / "schema" / "qwan.schema.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return {}
    leaves: dict[str, dict[str, Any]] = {}

    def walk(properties: Mapping[str, Any], prefix: str = "") -> None:
        for key, value in properties.items():
            if key == "__CHUNK__" or not isinstance(value, Mapping):
                continue
            path = f"{prefix}.{key}" if prefix else key
            if value.get("type") == "object" and isinstance(value.get("properties"), Mapping):
                walk(value["properties"], path)
            else:
                leaves[path] = dict(value)

    properties = raw.get("properties")
    if isinstance(properties, Mapping):
        walk(properties)
    return leaves


@lru_cache(maxsize=1)
def _knob_specs() -> dict[str, KnobSpec]:
    leaves = _schema_leaves()
    specs: dict[str, KnobSpec] = {}
    for path, (label, group, why, anchor, advanced, fallback) in _KNOB_META.items():
        leaf = leaves.get(path, {})
        raw_type = leaf.get("type", fallback.get("kind"))
        default = leaf.get("default", fallback.get("default"))
        choices: tuple[Any, ...] = ()
        kind = "string"
        if raw_type == "boolean":
            kind = "boolean"
        elif "enum" in leaf:
            enum_values = leaf.get("enum") or ()
            if enum_values and all(isinstance(item, bool) for item in enum_values):
                kind = "boolean"
            else:
                kind = "enum"
                choices = tuple(enum_values)
        elif raw_type == "integer":
            kind = "integer"
        elif raw_type == "number":
            kind = "number"
        elif raw_type == "array":
            kind = "list"
        if kind == "enum" and not choices:
            choices = tuple(fallback.get("choices", ()))
        minimum = leaf.get("minimum", fallback.get("minimum"))
        maximum = leaf.get("maximum", fallback.get("maximum"))
        specs[path] = KnobSpec(
            path=path,
            label=label,
            kind=kind,
            default=default,
            description=str(leaf.get("description") or why),
            example=leaf.get("example", default),
            choices=choices,
            minimum=float(minimum) if isinstance(minimum, (int, float)) and not isinstance(minimum, bool) else None,
            maximum=float(maximum) if isinstance(maximum, (int, float)) and not isinstance(maximum, bool) else None,
            group=group,
            why=why,
            docs_anchor=anchor,
            advanced=advanced,
        )
    return specs


def get_knob_specs() -> dict[str, KnobSpec]:
    """Return the ordered catalogue of onboarding knob specs."""
    return dict(_knob_specs())


def knob_ordered_paths(include_advanced: bool = True) -> list[str]:
    specs = _knob_specs()
    paths: list[str] = []
    for group in GROUP_ORDER:
        for path, spec in specs.items():
            if spec.group != group:
                continue
            if not include_advanced and spec.advanced:
                continue
            paths.append(path)
    for path in specs:
        if path not in paths:
            paths.append(path)
    return paths


def get_knob_spec(path: str) -> KnobSpec | None:
    return _knob_specs().get(path)


def resolve_knob_path(raw: str) -> str | None:
    """Resolve an exact knob path or a unique suffix such as ``hidden_size``."""
    text = (raw or "").strip()
    specs = _knob_specs()
    if text in specs:
        return text
    matches = [path for path in specs if path.endswith("." + text) or specs[path].label.lower() == text.lower()]
    if len(matches) == 1:
        return matches[0]
    return None


def grouped_paths(paths: list[str] | None = None) -> list[tuple[str, list[str]]]:
    specs = _knob_specs()
    selected = list(paths) if paths is not None else knob_ordered_paths()
    seen: set[str] = set()
    groups: list[tuple[str, list[str]]] = []
    for group in GROUP_ORDER:
        items = [path for path in selected if path in specs and specs[path].group == group]
        if items:
            groups.append((group, items))
            seen.update(items)
    rest = [path for path in selected if path in specs and path not in seen]
    if rest:
        groups.append(("Other", rest))
    return groups


# ---------------------------------------------------------------------------
# Presets
# ---------------------------------------------------------------------------
def _base_project_knobs() -> dict[str, Any]:
    return {
        "project.identity.name": "qwan-project",
        "project.identity.slug": "qwan-project",
        "project.identity.description": "Local QWAN project.",
        "project.identity.license": "MIT",
        "project.behavior.default_profile": "local",
        "project.behavior.offline_only": True,
        "project.behavior.strict_mode": True,
        "project.behavior.deterministic_seed": 42,
        "personality.boundaries.privacy_first": True,
    }


_PRESETS: tuple[Preset, ...] = (
    Preset(
        id="local-assistant",
        name="Local assistant",
        tagline="A private, local-first chat and document assistant.",
        description=(
            "Balanced transformer defaults with 4-bit quantization, streaming "
            "responses, local tools, and strict offline defaults. The best "
            "starting point for a personal assistant or internal knowledge tool."
        ),
        template="chat",
        audience="Personal assistant, internal knowledge base, private chat",
        highlights=(
            "Transformer · 24 layers · 2048 hidden · 8K context",
            "4-bit weights · 32K vocabulary · streaming on",
            "Offline-only · shell tool off · network tools off",
            "3 epochs · batch 8 · lr 0.0003",
        ),
        knobs={
            **_base_project_knobs(),
            "model.architecture.family": "transformer",
            "model.architecture.hidden_size": 2048,
            "model.architecture.num_layers": 24,
            "model.architecture.num_attention_heads": 16,
            "model.architecture.num_kv_heads": 8,
            "model.vocabulary.vocab_size": 32000,
            "model.vocabulary.tokenizer": "unigram",
            "model.context.max_context_tokens": 8192,
            "quant.scheme.enabled": True,
            "quant.scheme.weight_bits": 4,
            "quant.scheme.group_size": 128,
            "inference.decoding.strategy": "sampling",
            "inference.decoding.temperature": 0.7,
            "inference.decoding.top_p": 0.9,
            "inference.limits.max_new_tokens": 512,
            "inference.modes.stream": True,
            "training.loop.epochs": 3,
            "training.loop.batch_size": 8,
            "training.optimizer.learning_rate": 0.0003,
            "training.data.dataset_path": "dataset",
            "tools.registry.enabled": True,
            "tools.policy.allow_shell": False,
            "tools.policy.allow_network": False,
            "personality.style.verbosity": "balanced",
        },
        badge="Recommended",
        order=0,
    ),
    Preset(
        id="tiny-lab",
        name="Tiny lab",
        tagline="Fast iterations on a small model you can train locally.",
        description=(
            "A compact 6-layer model with a 4K vocabulary and no quantization. "
            "Use it to validate data pipelines, training loops, and workflows "
            "before scaling up."
        ),
        template="train",
        audience="Experiments, tutorials, CPU-friendly training",
        highlights=(
            "Transformer · 6 layers · 512 hidden · 2K context",
            "4K vocabulary · quantization off",
            "Dev profile · 5 epochs · batch 16 · lr 0.001",
            "Sampling at temperature 0.8 · 256 max new tokens",
        ),
        knobs={
            **_base_project_knobs(),
            "project.behavior.default_profile": "dev",
            "model.architecture.family": "transformer",
            "model.architecture.hidden_size": 512,
            "model.architecture.num_layers": 6,
            "model.architecture.num_attention_heads": 8,
            "model.architecture.num_kv_heads": 2,
            "model.vocabulary.vocab_size": 4096,
            "model.vocabulary.tokenizer": "unigram",
            "model.context.max_context_tokens": 2048,
            "quant.scheme.enabled": False,
            "inference.decoding.strategy": "sampling",
            "inference.decoding.temperature": 0.8,
            "inference.decoding.top_p": 0.9,
            "inference.limits.max_new_tokens": 256,
            "inference.modes.stream": True,
            "training.loop.epochs": 5,
            "training.loop.batch_size": 16,
            "training.optimizer.learning_rate": 0.001,
            "training.data.dataset_path": "data/train.bin",
            "tools.registry.enabled": False,
            "tools.policy.allow_shell": False,
            "tools.policy.allow_network": False,
            "personality.style.verbosity": "concise",
        },
        badge="Fast",
        order=1,
    ),
    Preset(
        id="retrieval-notes",
        name="Retrieval notes",
        tagline="Longer context and lower temperature for grounded answers.",
        description=(
            "Tuned for searching and summarizing local notes: 16K context, "
            "4-bit weights, lower temperature, and room for longer answers. "
            "Ships with the local RBNN neural retrieval network enabled."
        ),
        template="rag",
        audience="Notes search, research summaries, document Q&A",
        highlights=(
            "Transformer · 16 layers · 1024 hidden · 16K context",
            "4-bit weights · 32K vocabulary",
            "Temperature 0.3 · top-p 0.85 · 768 max new tokens",
            "Detailed replies · tools on · shell off",
        ),
        knobs={
            **_base_project_knobs(),
            "model.architecture.family": "transformer",
            "model.architecture.hidden_size": 1024,
            "model.architecture.num_layers": 16,
            "model.architecture.num_attention_heads": 16,
            "model.architecture.num_kv_heads": 4,
            "model.vocabulary.vocab_size": 32000,
            "model.vocabulary.tokenizer": "unigram",
            "model.context.max_context_tokens": 16384,
            "quant.scheme.enabled": True,
            "quant.scheme.weight_bits": 4,
            "quant.scheme.group_size": 128,
            "inference.decoding.strategy": "sampling",
            "inference.decoding.temperature": 0.3,
            "inference.decoding.top_p": 0.85,
            "inference.limits.max_new_tokens": 768,
            "inference.modes.stream": True,
            "training.loop.epochs": 3,
            "training.loop.batch_size": 8,
            "training.optimizer.learning_rate": 0.0002,
            "training.data.dataset_path": "dataset",
            "tools.registry.enabled": True,
            "tools.policy.allow_shell": False,
            "tools.policy.allow_network": False,
            "personality.style.verbosity": "detailed",
        },
        badge="Grounded",
        order=2,
    ),
    Preset(
        id="classifier",
        name="Classifier",
        tagline="A dense classifier over precomputed feature rows.",
        description=(
            "Starts from the classifier template with a small vocabulary, no "
            "quantization, and a longer training schedule. Swap in your "
            "feature width and class count after creation."
        ),
        template="train",
        audience="Label prediction, routing, small supervised tasks",
        highlights=(
            "Classifier template · linear → GELU → linear",
            "MLP family · 10 epochs · batch 32 · lr 0.001",
            "Offline-only · no tools · no quantization",
            "Deterministic seed 42",
        ),
        knobs={
            **_base_project_knobs(),
            "project.behavior.default_profile": "dev",
            "model.architecture.family": "mlp",
            "model.architecture.hidden_size": 512,
            "model.architecture.num_layers": 2,
            "model.architecture.num_attention_heads": 1,
            "model.architecture.num_kv_heads": 1,
            "model.vocabulary.vocab_size": 4096,
            "model.vocabulary.tokenizer": "byte",
            "model.context.max_context_tokens": 512,
            "quant.scheme.enabled": False,
            "inference.decoding.strategy": "greedy",
            "inference.decoding.temperature": 0.0,
            "inference.limits.max_new_tokens": 32,
            "inference.modes.stream": False,
            "training.loop.epochs": 10,
            "training.loop.batch_size": 32,
            "training.optimizer.learning_rate": 0.001,
            "training.data.dataset_path": "data/train.bin",
            "tools.registry.enabled": False,
            "tools.policy.allow_shell": False,
            "tools.policy.allow_network": False,
            "personality.style.verbosity": "terse",
        },
        badge="Supervised",
        order=3,
    ),
    Preset(
        id="edge-embedder",
        name="Edge embedder",
        tagline="A compact embedding encoder for local retrieval.",
        description=(
            "Uses the embedding template with 8-bit weights, a small hidden "
            "width, and production-oriented defaults. Good for local search "
            "indexes that stay on one machine."
        ),
        template="rag",
        audience="Local search indexes, embeddings, small footprint",
        highlights=(
            "Embedding template · 384 hidden · 4 layers",
            "8-bit weights · 32K vocabulary · 512 context",
            "Production profile · offline-only · tools off",
            "Greedy decoding · no streaming",
        ),
        knobs={
            **_base_project_knobs(),
            "project.behavior.default_profile": "prod",
            "model.architecture.family": "transformer",
            "model.architecture.hidden_size": 384,
            "model.architecture.num_layers": 4,
            "model.architecture.num_attention_heads": 6,
            "model.architecture.num_kv_heads": 2,
            "model.vocabulary.vocab_size": 32000,
            "model.vocabulary.tokenizer": "unigram",
            "model.context.max_context_tokens": 512,
            "quant.scheme.enabled": True,
            "quant.scheme.weight_bits": 8,
            "quant.scheme.group_size": 128,
            "inference.decoding.strategy": "greedy",
            "inference.decoding.temperature": 0.0,
            "inference.limits.max_new_tokens": 64,
            "inference.modes.stream": False,
            "training.loop.epochs": 3,
            "training.loop.batch_size": 16,
            "training.optimizer.learning_rate": 0.0005,
            "training.data.dataset_path": "dataset",
            "tools.registry.enabled": False,
            "tools.policy.allow_shell": False,
            "tools.policy.allow_network": False,
            "personality.style.verbosity": "terse",
        },
        badge="Compact",
        order=4,
    ),
    Preset(
        id="neural-rag",
        name="RBNN neural RAG",
        tagline="Corpus, hybrid retrieval network, cited grounded answers.",
        description=(
            "The hero retrieval path: 8K context, 4-bit weights, hybrid RBNN "
            "neural retrieval network over a local corpus, citations on, and "
            "strict local defaults. Answers are grounded in retrieved chunks."
        ),
        template="rag",
        audience="Document Q&A, research, private knowledge assistants",
        highlights=(
            "RBNN neural retrieval network · hybrid BM25 + dense",
            "Chunk 512 · overlap 64 · top-k 8 · 8 context chunks",
            "Citations on · corpus folder created · offline-only",
            "4-bit weights · 16 layers · 1024 hidden · 8K context",
        ),
        knobs={
            **_base_project_knobs(),
            "model.architecture.family": "transformer",
            "model.architecture.hidden_size": 1024,
            "model.architecture.num_layers": 16,
            "model.architecture.num_attention_heads": 16,
            "model.architecture.num_kv_heads": 4,
            "model.vocabulary.vocab_size": 32000,
            "model.vocabulary.tokenizer": "unigram",
            "model.context.max_context_tokens": 8192,
            "quant.scheme.enabled": True,
            "quant.scheme.weight_bits": 4,
            "quant.scheme.group_size": 128,
            "inference.decoding.strategy": "sampling",
            "inference.decoding.temperature": 0.2,
            "inference.decoding.top_p": 0.85,
            "inference.limits.max_new_tokens": 768,
            "inference.modes.stream": True,
            "retrieval_index.backend.enabled": True,
            "retrieval_index.backend.index_type": "hybrid",
            "retrieval_index.backend.backend": "builtin",
            "retrieval_index.backend.index_path": "artifacts/index.qidx",
            "retrieval_index.chunking.chunk_size": 512,
            "retrieval_index.scoring.top_k": 8,
            "retrieval_index.query.cite_sources": True,
            "retrieval_index.query.max_context_chunks": 8,
            "corpus.sources.enabled": True,
            "corpus.sources.paths": ["corpus"],
            "training.loop.epochs": 3,
            "training.loop.batch_size": 8,
            "training.optimizer.learning_rate": 0.0002,
            "training.data.dataset_path": "corpus",
            "tools.registry.enabled": True,
            "tools.policy.allow_shell": False,
            "tools.policy.allow_network": False,
            "personality.style.verbosity": "detailed",
        },
        badge="RBNN",
        order=5,
    ),
    Preset(
        id="agent-workbench",
        name="Agent workbench",
        tagline="Local tools, adapters, and retrieval-grounded actions.",
        description=(
            "An agent starter with the local tool registry, safe shell/network "
            "posture, hybrid RBNN retrieval grounding, and LoRA adapters ready "
            "for task-specific specialisation."
        ),
        template="agent",
        audience="Coding agents, local automation, tool-using assistants",
        highlights=(
            "Agent template · tools registry on · shell/network off",
            "RBNN hybrid retrieval grounded in the local corpus",
            "LoRA adapters enabled for instant task adaptation",
            "Streaming answers · balanced personality · offline-only",
        ),
        knobs={
            **_base_project_knobs(),
            "model.architecture.family": "transformer",
            "model.architecture.hidden_size": 2048,
            "model.architecture.num_layers": 24,
            "model.architecture.num_attention_heads": 16,
            "model.architecture.num_kv_heads": 8,
            "model.vocabulary.vocab_size": 32000,
            "model.vocabulary.tokenizer": "unigram",
            "model.context.max_context_tokens": 8192,
            "quant.scheme.enabled": True,
            "quant.scheme.weight_bits": 4,
            "quant.scheme.group_size": 128,
            "inference.decoding.strategy": "sampling",
            "inference.decoding.temperature": 0.4,
            "inference.decoding.top_p": 0.9,
            "inference.limits.max_new_tokens": 1024,
            "inference.modes.stream": True,
            "retrieval_index.backend.enabled": True,
            "retrieval_index.backend.index_type": "hybrid",
            "retrieval_index.backend.backend": "builtin",
            "retrieval_index.backend.index_path": "artifacts/index.qidx",
            "retrieval_index.chunking.chunk_size": 512,
            "retrieval_index.scoring.top_k": 8,
            "retrieval_index.query.cite_sources": True,
            "retrieval_index.query.max_context_chunks": 8,
            "corpus.sources.enabled": True,
            "corpus.sources.paths": ["corpus", "data"],
            "training.loop.epochs": 3,
            "training.loop.batch_size": 8,
            "training.optimizer.learning_rate": 0.0003,
            "training.data.dataset_path": "data/train.bin",
            "adapters.lora.enabled": True,
            "tools.registry.enabled": True,
            "tools.policy.allow_shell": False,
            "tools.policy.allow_network": False,
            "personality.style.verbosity": "balanced",
        },
        badge="Agent",
        order=6,
    ),
    Preset(
        id="instant-train",
        name="Instant-train",
        tagline="Fast local warm start with a tiny step budget.",
        description=(
            "A compact model with one epoch, a 64-step ceiling, LoRA adapters, "
            "and fast delta weights so a fresh project becomes runnable almost "
            "immediately. Scale up later without changing structure."
        ),
        template="train",
        audience="Fast prototypes, demos, smoke training, local warm starts",
        highlights=(
            "Instant-train · 1 epoch · max 64 optimizer steps",
            "LoRA adapters on · fast delta weight patches on",
            "Transformer · 6 layers · 512 hidden · 2K context",
            "No quantization · retrieval off until you enable it",
        ),
        knobs={
            **_base_project_knobs(),
            "project.behavior.default_profile": "dev",
            "model.architecture.family": "transformer",
            "model.architecture.hidden_size": 512,
            "model.architecture.num_layers": 6,
            "model.architecture.num_attention_heads": 8,
            "model.architecture.num_kv_heads": 2,
            "model.vocabulary.vocab_size": 4096,
            "model.vocabulary.tokenizer": "unigram",
            "model.context.max_context_tokens": 2048,
            "quant.scheme.enabled": False,
            "inference.decoding.strategy": "sampling",
            "inference.decoding.temperature": 0.8,
            "inference.decoding.top_p": 0.9,
            "inference.limits.max_new_tokens": 256,
            "inference.modes.stream": True,
            "retrieval_index.backend.enabled": False,
            "corpus.sources.enabled": False,
            "training.loop.enabled": True,
            "training.loop.epochs": 1,
            "training.loop.max_steps": 64,
            "training.loop.batch_size": 8,
            "training.optimizer.learning_rate": 0.001,
            "training.data.dataset_path": "data/train.bin",
            "adapters.lora.enabled": True,
            "fast_weights.delta.delta_enabled": True,
            "tools.registry.enabled": False,
            "tools.policy.allow_shell": False,
            "tools.policy.allow_network": False,
            "personality.style.verbosity": "concise",
        },
        badge="Instant",
        order=7,
    ),
    Preset(
        id="blank",
        name="Blank canvas",
        tagline="Minimal project with safe defaults and nothing assumed.",
        description=(
            "A minimal numeric graph and the project identity knobs only. "
            "Choose this when you already know the model spec you want to write."
        ),
        template="custom",
        audience="Custom specs, advanced users, from-scratch builds",
        highlights=(
            "Custom template · one linear layer",
            "Experimental profile · tools off · offline-only",
            "No training plan assumed",
            "Review every knob before you start",
        ),
        knobs={
            **_base_project_knobs(),
            "project.behavior.default_profile": "experimental",
            "tools.registry.enabled": False,
            "tools.policy.allow_shell": False,
            "tools.policy.allow_network": False,
        },
        badge="Minimal",
        order=8,
    ),
)

_PRESET_BY_ID = {preset.id: preset for preset in _PRESETS}
_PRESET_ALIASES: dict[str, str] = {
    "local": "local-assistant",
    "assistant": "local-assistant",
    "default": "local-assistant",
    "recommended": "local-assistant",
    "tiny": "tiny-lab",
    "lab": "tiny-lab",
    "dev": "tiny-lab",
    "notes": "retrieval-notes",
    "retrieval": "retrieval-notes",
    "research": "retrieval-notes",
    "rag": "neural-rag",
    "neural": "neural-rag",
    "neural-rag": "neural-rag",
    "rbnn": "neural-rag",
    "rag-notes": "neural-rag",
    "agent": "agent-workbench",
    "agents": "agent-workbench",
    "tools": "agent-workbench",
    "workbench": "agent-workbench",
    "instant": "instant-train",
    "instant-train": "instant-train",
    "warm-start": "instant-train",
    "fast-train": "instant-train",
    "classify": "classifier",
    "classification": "classifier",
    "embed": "edge-embedder",
    "embedding": "edge-embedder",
    "edge": "edge-embedder",
    "minimal": "blank",
    "custom": "blank",
    "empty": "blank",
}


def list_presets() -> list[Preset]:
    return sorted(_PRESETS, key=lambda item: item.order)


def preset_ids() -> tuple[str, ...]:
    return tuple(preset.id for preset in list_presets())


def resolve_preset_id(raw: str) -> str:
    key = (raw or "").strip().lower()
    if key in _PRESET_BY_ID:
        return key
    if key in _PRESET_ALIASES:
        return _PRESET_ALIASES[key]
    alt = key.replace("_", "-").replace(" ", "-")
    if alt in _PRESET_BY_ID:
        return alt
    if alt in _PRESET_ALIASES:
        return _PRESET_ALIASES[alt]
    choices = ", ".join(preset_ids())
    raise ValueError(f"unknown preset '{raw}'; choose one of: {choices}")


def get_preset(preset_id: str) -> Preset:
    return _PRESET_BY_ID[resolve_preset_id(preset_id)]


def preset_template(preset_id: str) -> str:
    return get_preset(preset_id).template


# ---------------------------------------------------------------------------
# Explainer content: the 1000-knob qwan.json
# ---------------------------------------------------------------------------
def why_1000_knobs() -> tuple[HelpSection, ...]:
    return (
        HelpSection(
            heading="One file, one source of truth",
            body=(
                "qwan.json is the complete description of a QWAN project: how it is "
                "built, trained, quantized, served, and governed. Small projects only "
                "change a few values, but large projects need one stable place to "
                "record every decision without inventing ad-hoc settings."
            ),
            example=(
                "qwan.json\n"
                "  project  → identity, workspace, behavior, governance\n"
                "  model    → architecture, vocabulary, context\n"
                "  training → loop, optimizer, data, checkpoints\n"
                "  inference / quant / tools / personality ..."
            ),
        ),
        HelpSection(
            heading="Why about a thousand knobs?",
            body=(
                "The schema is deliberately comprehensive so the whole toolchain agrees "
                "on types, bounds, defaults, examples, and tags. Most knobs are advanced "
                "runtime or research controls with a sensible default. Onboarding shows "
                "the small set that changes the shape, cost, and safety of a new project; "
                "you can ignore the rest until you need them."
            ),
            example=(
                "You review now: project name, model size, context, quantization,\n"
                "sampling, training schedule, and privacy defaults.\n"
                "Defaults handle the other ~1,000 knobs."
            ),
        ),
        HelpSection(
            heading="RBNN · the neural retrieval network",
            body=(
                "RBNN is QWAN's local neural retrieval network. It ingests your "
                "corpus, chunks documents, builds a hybrid lexical + dense index, "
                "and routes each query through a compact retrieval network that "
                "scores, reranks, deduplicates, and cites the best context chunks "
                "before the model answers. Everything runs on this machine; no "
                "hosted embedding or retrieval service is required."
            ),
            example=(
                "retrieval_index.backend.index_type = \"hybrid\"\n"
                "retrieval_index.chunking.chunk_size = 512\n"
                "retrieval_index.scoring.top_k = 8\n"
                "retrieval_index.query.cite_sources = true"
            ),
        ),
        HelpSection(
            heading="Instant-train · runnable in one short pass",
            body=(
                "Instant-train is QWAN's fast local warm start: one epoch, a small "
                "step ceiling, LoRA adapters, and fast delta weight patches let a "
                "fresh project become runnable quickly. You can then continue with "
                "a longer schedule or scale the model without changing structure."
            ),
            example=(
                "training.loop.epochs = 1\n"
                "training.loop.max_steps = 64\n"
                "adapters.lora.enabled = true\n"
                "fast_weights.delta.delta_enabled = true"
            ),
        ),
        HelpSection(
            heading="Nothing is locked in",
            body=(
                "The preset writes only the knobs it sets. Every value can be edited "
                "later in qwan.json or through the studio settings view, and strict "
                "validation catches typos and out-of-range values before a build starts."
            ),
            example=(
                "qwan config validate\n"
                "qwan studio --workspace ."
            ),
        ),
    )


def retrieval_intro() -> tuple[HelpSection, ...]:
    """Copy for the retrieval intro step: RBNN + instant-train + ready handoff."""
    return (
        HelpSection(
            heading="RBNN · neural retrieval network",
            body=(
                "When retrieval is enabled, QWAN ingests the local corpus, splits "
                "documents into overlapping chunks, and builds a hybrid lexical "
                "(BM25) + dense neural index. At query time the RBNN neural "
                "retrieval network scores and reranks chunks, injects the best "
                "context, and attaches citations. It stays fully local and works "
                "with chat, RAG, and agent projects."
            ),
            example=(
                "retrieval_index.backend.index_type = \"hybrid\"\n"
                "retrieval_index.backend.backend = \"builtin\"\n"
                "retrieval_index.backend.index_path = \"artifacts/index.qidx\"\n"
                "retrieval_index.query.cite_sources = true"
            ),
        ),
        HelpSection(
            heading="Instant-train · warm start in seconds",
            body=(
                "Instant-train gives you a runnable local model quickly: a compact "
                "schedule (1 epoch, tiny step ceiling), LoRA adapters, and fast "
                "delta weights. Leave it on for prototypes and demos, or turn it "
                "off when you are ready for a full training run. It is only a "
                "suggested set of qwan.json knobs, never a lock-in."
            ),
            example=(
                "training.loop.epochs = 1\n"
                "training.loop.max_steps = 64\n"
                "adapters.lora.enabled = true\n"
                "fast_weights.delta.delta_enabled = true"
            ),
        ),
        HelpSection(
            heading="Skip anytime",
            body=(
                "You can skip knob review, skip retrieval setup, or skip the whole "
                "flow with 's' or --skip. Skipping never blocks project creation: "
                "the preset stays intact, defaults fill everything else, and every "
                "knob can be changed later in Studio or qwan.json."
            ),
            example=(
                "qwan onboarding --skip-knobs\n"
                "qwan onboarding --retrieval off --yes\n"
                "qwan onboarding --skip\n"
                "qwan studio --workspace ."
            ),
        ),
    )


def retrieval_intro_dicts() -> list[dict[str, str]]:
    return [section.to_dict() for section in retrieval_intro()]


def qwan_json_example(preset_id: str = "local-assistant") -> str:
    """Return a pretty-printed, schema-shaped example for one preset."""
    preset = get_preset(preset_id)
    specs = get_knob_specs()
    nested: dict[str, Any] = {}
    for path, value in preset.knobs.items():
        spec = specs.get(path)
        if spec is None:
            continue
        parts = path.split(".")
        target = nested
        for part in parts[:-1]:
            child = target.get(part)
            if not isinstance(child, dict):
                child = {}
                target[part] = child
            target = child
        target[parts[-1]] = value
    return json.dumps(nested, indent=2, sort_keys=True, ensure_ascii=False)


def knob_count() -> int:
    leaves = _schema_leaves()
    return len(leaves) if leaves else DOCUMENTED_KNOB_TOTAL


def section_count() -> int:
    root = _repo_root()
    if root is not None:
        try:
            raw = json.loads((root / "schema" / "qwan.schema.json").read_text(encoding="utf-8"))
            props = raw.get("properties")
            if isinstance(props, Mapping):
                sections = [key for key in props if key != "__CHUNK__"]
                if sections:
                    return len(sections)
        except (OSError, ValueError, UnicodeDecodeError):
            pass
    return DOCUMENTED_SECTION_TOTAL


def catalog_stats() -> dict[str, Any]:
    return {
        "documented_knob_total": DOCUMENTED_KNOB_TOTAL,
        "documented_section_total": DOCUMENTED_SECTION_TOTAL,
        "bundled_schema_knobs": knob_count(),
        "bundled_schema_sections": section_count(),
        "onboarding_knobs": len(_KNOB_META),
        "presets": len(_PRESETS),
        "schema_loaded": bool(_schema_leaves()),
    }


def docs_links() -> tuple[DocLink, ...]:
    return DOC_LINKS


def describe_docs_links() -> list[str]:
    return [f"{item.path} — {item.description}" for item in DOC_LINKS]
