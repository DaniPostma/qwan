"""Project templates (presets) for the QWAN first-open wizard.

Each template maps to a deterministic set of knob overrides relative to the
schema defaults in ``schema/qwan.schema.json``. Identity and workspace values
are filled in by the creation planner; template diffs only tune model,
training, tools, and runtime defaults.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Iterable, Mapping, Optional, Tuple

from .errors import TemplateError

TEMPLATE_IDS: Tuple[str, ...] = ("chat", "rag", "train", "agent")

TEMPLATE_ALIASES: Dict[str, str] = {
    "chat": "chat",
    "assistant": "chat",
    "conversation": "chat",
    "rag": "rag",
    "retrieval": "rag",
    "search": "rag",
    "qa": "rag",
    "train": "train",
    "training": "train",
    "lm": "train",
    "language-model": "train",
    "pretrain": "train",
    "agent": "agent",
    "tool-agent": "agent",
    "tools": "agent",
    "autonomous": "agent",
}

# Standard first-open project filetree (relative to the project root).
LAYOUT_DIRECTORIES: Tuple[str, ...] = (
    "corpus",
    "models",
    "adapters",
    "traces",
    "indexes",
    "logs",
)

# Directories that hold template-specific notes in the generated README.
TEMPLATE_DIR_NOTES: Dict[str, str] = {
    "corpus": "local text/data corpus used for training and retrieval",
    "models": "model specs, compiled banks, checkpoints, and downloaded weights",
    "adapters": "LoRA/adapter manifests and weights",
    "traces": "saved reasoning and tool traces",
    "indexes": "retrieval / vector / BM25 indexes built from corpus/",
    "logs": "local run, audit, and request logs",
}


@dataclass(frozen=True)
class TemplateInfo:
    id: str
    title: str
    description: str
    knobs: Tuple[Tuple[str, Any], ...]
    tags: Tuple[str, ...]
    readme_summary: str
    next_steps: Tuple[str, ...]

    def knob_dict(self) -> Dict[str, Any]:
        return {path: value for path, value in self.knobs}

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "description": self.description,
            "tags": list(self.tags),
            "knobs": {path: value for path, value in self.knobs},
            "readme_summary": self.readme_summary,
            "next_steps": list(self.next_steps),
        }


_CLI = "qwan wizard"

TEMPLATES: Dict[str, TemplateInfo] = {
    "chat": TemplateInfo(
        id="chat",
        title="Chat assistant",
        description=(
            "Compact decoder for local conversation with a concise assistant "
            "persona, low reasoning overhead, and tools off by default."
        ),
        knobs=(
            ("model.architecture.hidden_size", 1024),
            ("model.architecture.num_layers", 12),
            ("model.architecture.num_attention_heads", 8),
            ("model.architecture.num_kv_heads", 4),
            ("model.architecture.head_dim", 128),
            ("model.vocabulary.vocab_size", 32000),
            ("model.vocabulary.tokenizer", "bpe"),
            ("model.context.max_context_tokens", 8192),
            (
                "model.output.metadata_notes",
                "Chat preset: compact decoder tuned for local conversation.",
            ),
            ("inference.decoding.strategy", "sampling"),
            ("inference.decoding.temperature", 0.7),
            ("inference.decoding.top_p", 0.9),
            ("inference.limits.max_new_tokens", 512),
            (
                "inference.modes.system_prompt",
                "You are a helpful, concise local assistant. Answer clearly from "
                "the conversation and admit uncertainty.",
            ),
            ("personality.identity.enabled", True),
            ("personality.style.verbosity", "balanced"),
            ("personality.style.emoji_level", "none"),
            ("tools.registry.enabled", False),
            ("adapters.lora.enabled", False),
            ("reasoning_latent.mode.verbosity", "low"),
            ("reasoning_latent.traces.emit_traces", False),
            ("online.serving.enabled", False),
            ("cot_modes.prompting.enabled", True),
            ("cot_modes.prompting.default_mode", "concise"),
        ),
        tags=("chat", "assistant", "conversation"),
        readme_summary="Local chat assistant tuned for responsive conversation.",
        next_steps=(
            "Put model specs or compiled banks under models/",
            f"{_CLI} --open",
            "qwan doctor",
        ),
    ),
    "rag": TemplateInfo(
        id="rag",
        title="Retrieval-augmented QA",
        description=(
            "Grounded question answering over local documents: lower "
            "temperature, citation-required prompts, trace capture, and "
            "retrieval tooling pointed at corpus/ and indexes/."
        ),
        knobs=(
            ("model.architecture.hidden_size", 1024),
            ("model.architecture.num_layers", 16),
            ("model.architecture.num_attention_heads", 8),
            ("model.architecture.num_kv_heads", 4),
            ("model.architecture.head_dim", 128),
            ("model.vocabulary.vocab_size", 32000),
            ("model.vocabulary.tokenizer", "bpe"),
            ("model.context.max_context_tokens", 16384),
            (
                "model.output.metadata_notes",
                "RAG preset: long-context grounded QA over the local corpus.",
            ),
            ("inference.decoding.strategy", "sampling"),
            ("inference.decoding.temperature", 0.2),
            ("inference.decoding.top_p", 0.9),
            ("inference.limits.max_new_tokens", 512),
            (
                "inference.modes.system_prompt",
                "Answer using the retrieved local corpus context. Cite sources "
                "and say when the context is insufficient.",
            ),
            ("tools.registry.enabled", True),
            ("tools.registry.builtin_tools", ["read_file", "retrieval"]),
            ("tools.policy.allow_shell", False),
            ("tools.policy.allow_network", False),
            ("reasoning_latent.traces.emit_traces", True),
            ("reasoning_latent.traces.save_trace_dir", "traces"),
            ("reasoning_latent.traces.redact_traces", True),
            ("cot_modes.prompting.enabled", True),
            ("cot_modes.prompting.default_mode", "step_by_step"),
            ("cot_modes.verification.require_citations", True),
            ("personality.style.formatting", "structured"),
            ("adapters.registry.registry_path", "adapters"),
            ("online.serving.enabled", False),
        ),
        tags=("rag", "retrieval", "qa", "citations"),
        readme_summary="Grounded retrieval QA with citations and trace capture.",
        next_steps=(
            "Add documents to corpus/ and build retrieval indexes in indexes/",
            f"{_CLI} --open",
            "qwan doctor",
        ),
    ),
    "train": TemplateInfo(
        id="train",
        title="Training run",
        description=(
            "Full-size decoder configured for local pretraining/fine-tuning "
            "over corpus/ with larger batches, periodic checkpoints under "
            "models/checkpoints, and trace logging to traces/."
        ),
        knobs=(
            ("model.architecture.hidden_size", 2048),
            ("model.architecture.num_layers", 24),
            ("model.architecture.num_attention_heads", 16),
            ("model.architecture.num_kv_heads", 8),
            ("model.architecture.head_dim", 128),
            ("model.vocabulary.vocab_size", 32000),
            ("model.context.max_context_tokens", 8192),
            (
                "model.output.metadata_notes",
                "Training preset: decoder sized for local corpus training.",
            ),
            ("training.loop.enabled", True),
            ("training.loop.epochs", 10),
            ("training.loop.max_steps", 50000),
            ("training.loop.batch_size", 16),
            ("training.loop.shuffle", True),
            ("training.optimizer.learning_rate", 0.0003),
            ("training.data.dataset_path", "corpus"),
            ("training.data.max_seq_length", 4096),
            ("training.data.packing", True),
            ("training.checkpoints.checkpoint_dir", "models/checkpoints"),
            ("training.checkpoints.save_every_steps", 500),
            ("training.checkpoints.keep_last", 3),
            ("training.checkpoints.seed", 42),
            ("tools.registry.enabled", False),
            ("tools.policy.allow_shell", False),
            ("adapters.lora.enabled", False),
            ("reasoning_latent.traces.emit_traces", True),
            ("reasoning_latent.traces.save_trace_dir", "traces"),
            ("online.serving.enabled", False),
        ),
        tags=("train", "training", "pretraining", "checkpoints"),
        readme_summary="Local training workspace with checkpoints and corpus defaults.",
        next_steps=(
            "Place training text/data in corpus/",
            "Save a model spec under models/ and run qwan train",
            f"{_CLI} --open",
        ),
    ),
    "agent": TemplateInfo(
        id="agent",
        title="Tool-using agent",
        description=(
            "Long-context agent preset with sandboxed tools, bounded tool "
            "rounds, reasoning budget, adapter directory hooks, and trace "
            "capture under traces/."
        ),
        knobs=(
            ("model.architecture.hidden_size", 2048),
            ("model.architecture.num_layers", 32),
            ("model.architecture.num_attention_heads", 16),
            ("model.architecture.num_kv_heads", 8),
            ("model.architecture.head_dim", 128),
            ("model.vocabulary.vocab_size", 32000),
            ("model.vocabulary.tokenizer", "bpe"),
            ("model.context.max_context_tokens", 32768),
            (
                "model.output.metadata_notes",
                "Agent preset: long-context tool-using assistant with sandboxed tools.",
            ),
            ("inference.decoding.strategy", "sampling"),
            ("inference.decoding.temperature", 0.3),
            ("inference.decoding.top_p", 0.9),
            ("inference.limits.max_new_tokens", 1024),
            ("inference.limits.max_tool_rounds", 16),
            (
                "inference.modes.system_prompt",
                "You are a careful local agent. Plan briefly, call tools only "
                "when needed, and report results with their sources.",
            ),
            ("tools.registry.enabled", True),
            (
                "tools.registry.builtin_tools",
                ["read_file", "write_file", "shell", "retrieval"],
            ),
            ("tools.execution.timeout_ms", 30000),
            ("tools.sandbox.sandbox_mode", "process"),
            ("tools.sandbox.network", "deny"),
            ("tools.policy.deny_by_default", True),
            ("tools.policy.allow_shell", False),
            ("tools.policy.allow_network", False),
            ("tools.policy.audit_calls", True),
            ("tools.policy.confirm_irreversible", True),
            ("reasoning_latent.budget.enabled", True),
            ("reasoning_latent.budget.max_reasoning_tokens", 4096),
            ("reasoning_latent.mode.style", "hybrid"),
            ("reasoning_latent.mode.verbosity", "medium"),
            ("reasoning_latent.traces.emit_traces", True),
            ("reasoning_latent.traces.save_trace_dir", "traces"),
            ("reasoning_latent.traces.redact_traces", True),
            ("cot_modes.prompting.enabled", True),
            ("cot_modes.prompting.default_mode", "step_by_step"),
            ("cot_modes.safety.log_cot", False),
            ("adapters.lora.enabled", True),
            ("adapters.lora.rank", 16),
            ("adapters.registry.registry_path", "adapters"),
            ("personality.style.verbosity", "concise"),
            ("online.serving.enabled", False),
        ),
        tags=("agent", "tools", "reasoning", "sandbox"),
        readme_summary="Long-context local agent with sandboxed tools and traces.",
        next_steps=(
            "Put tool/model assets under models/ and adapters/",
            f"{_CLI} --open",
            "qwan doctor",
        ),
    ),
}


def template_ids() -> Tuple[str, ...]:
    return TEMPLATE_IDS


def normalize_template(value: Optional[str]) -> str:
    """Resolve a template/preset name or alias to a canonical id."""
    if value is None:
        return "chat"
    key = str(value).strip().lower().replace("_", "-")
    if key in TEMPLATE_ALIASES:
        return TEMPLATE_ALIASES[key]
    if key in TEMPLATES:
        return key
    accepted = ", ".join(TEMPLATE_IDS)
    raise TemplateError(
        f"unknown project template or preset '{value}'",
        hint=f"choose one of: {accepted}",
    )


def get_template(value: Optional[str]) -> TemplateInfo:
    return TEMPLATES[normalize_template(value)]


def list_templates() -> Tuple[TemplateInfo, ...]:
    return tuple(TEMPLATES[template_id] for template_id in TEMPLATE_IDS)


def template_as_dict(value: Optional[str]) -> Dict[str, Any]:
    return get_template(value).to_dict()


def template_knobs(value: Optional[str]) -> Dict[str, Any]:
    return dict(get_template(value).knobs)


def describe_templates_text() -> str:
    lines = ["Available project templates (presets):"]
    for template in list_templates():
        aliases = sorted(
            alias
            for alias, canonical in TEMPLATE_ALIASES.items()
            if canonical == template.id and alias != template.id
        )
        alias_text = f" (aliases: {', '.join(aliases)})" if aliases else ""
        lines.append(f"  {template.id:<6} {template.title}{alias_text}")
        lines.append(f"         {template.description}")
    return "\n".join(lines)
