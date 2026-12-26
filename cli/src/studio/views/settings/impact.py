"""Dependency and impact analysis for QWAN Studio knob changes.

The master schema is intentionally flat at the leaf level, so cross-knob
relationships live here as declarative rules.  Rules map knob path patterns to
affected subsystems, restart hints and cross-knob dependency notes.  The view
uses the same analyzer for its live "affected subsystems" preview and for
per-knob hints in the detail pane.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Optional, Sequence

from .knobs import Knob, KnobSchema, humanize_name

SEVERITY_ORDER = {"info": 0, "notice": 1, "warning": 2, "critical": 3}


@dataclass(frozen=True)
class SubsystemImpact:
    subsystem: str
    title: str
    severity: str
    reason: str
    knobs: tuple[str, ...] = ()
    restart_required: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "subsystem": self.subsystem,
            "title": self.title,
            "severity": self.severity,
            "reason": self.reason,
            "knobs": list(self.knobs),
            "restart_required": self.restart_required,
        }


@dataclass(frozen=True)
class DependencyHint:
    key: str
    severity: str
    message: str
    related: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "severity": self.severity,
            "message": self.message,
            "related": list(self.related),
        }


@dataclass(frozen=True)
class ImpactReport:
    changed_keys: tuple[str, ...]
    subsystems: tuple[SubsystemImpact, ...]
    hints: tuple[DependencyHint, ...]
    restart_required: bool = False
    error_count: int = 0
    dirty_count: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "changed_keys": list(self.changed_keys),
            "subsystems": [item.as_dict() for item in self.subsystems],
            "hints": [item.as_dict() for item in self.hints],
            "restart_required": self.restart_required,
            "error_count": self.error_count,
            "dirty_count": self.dirty_count,
        }


@dataclass(frozen=True)
class _Rule:
    section: str
    subsystem: str
    title: str
    description: str
    severity: str = "notice"
    group: str = "*"
    key_pattern: Optional[str] = None
    restart_required: bool = False


# Section/group level rules.  These intentionally cover every section in the
# current schema plus sections that are declared by the schema description and
# may appear in future schema chunks.
SECTION_RULES: tuple[_Rule, ...] = (
    _Rule("project", "studio.config", "Project config", "Project identity, workspace and behavior defaults.", "notice", restart_required=True),
    _Rule("project", "compiler.defaults", "Compiler defaults", "Project behavior feeds compiler defaults and strictness checks.", "info"),
    _Rule("model", "compiler.model", "Model compiler", "Architecture, vocabulary, normalization and context settings shape compiled graphs.", "warning", restart_required=True),
    _Rule("model", "runtime.loader", "Model loader", "Model shape and output settings affect qbin loading and validation.", "warning", restart_required=True),
    _Rule("model", "inference.runtime", "Inference runtime", "Model architecture changes affect inference execution.", "warning", restart_required=True),
    _Rule("io", "io.storage", "IO and storage", "File discovery, formats and write safety govern artifact IO.", "warning"),
    _Rule("io", "runtime.loader", "Model loader", "IO safety and streaming settings affect model loading.", "warning"),
    _Rule("inference", "inference.runtime", "Inference runtime", "Decoding, sampling, limits and runtime defaults drive token generation.", "warning"),
    _Rule("inference", "serve.online", "Online serving", "Serving reuses inference decoding and runtime limits.", "notice"),
    _Rule("quant", "compiler.quantizer", "Quantizer", "Quantization scheme, granularity and calibration alter compiled weights.", "warning", restart_required=True),
    _Rule("quant", "runtime.loader", "Model loader", "Quantized artifacts require matching loader support.", "warning", restart_required=True),
    _Rule("quant", "inference.memory", "Inference memory", "Weight and activation precision change memory use.", "notice"),
    _Rule("sparsity_moe", "compiler.sparsity", "Sparsity compiler", "Sparsity, pruning and MoE topology change compiled graphs.", "warning", restart_required=True),
    _Rule("sparsity_moe", "runtime.moe", "MoE runtime", "Routing and sparse kernel settings affect runtime execution.", "warning"),
    _Rule("kvcache", "inference.memory", "KV cache memory", "Cache capacity, layout and quantization affect memory footprint.", "warning"),
    _Rule("kvcache", "serve.online", "Online serving", "Cache eviction and reuse policy affect concurrent serving.", "notice"),
    _Rule("spec_decode", "inference.runtime", "Speculative decoding", "Draft model, verification and tree settings affect generation.", "warning", restart_required=True),
    _Rule("spec_decode", "runtime.draft", "Draft model", "Draft model configuration is loaded alongside the target model.", "warning", restart_required=True),
    _Rule("early_exit", "inference.runtime", "Early exit", "Exit strategy and confidence thresholds change inference flow.", "warning"),
    _Rule("early_exit", "model.exit_heads", "Exit heads", "Exit layers must match compiled model heads.", "warning", restart_required=True),
    _Rule("batching_scheduler", "serve.scheduler", "Request scheduler", "Batching, queueing and priority settings govern serving throughput.", "warning"),
    _Rule("batching_scheduler", "inference.runtime", "Inference runtime", "Batch limits also bound local inference runs.", "notice"),
    _Rule("kernels_simd_igpu", "runtime.kernels", "Kernel dispatch", "Backend, SIMD and threading choices select runtime kernels.", "warning", restart_required=True),
    _Rule("kernels_simd_igpu", "compiler.backend", "Compiler backend", "Kernel/backend settings affect compiled code generation.", "warning", restart_required=True),
    _Rule("kernels_simd_igpu", "hardware.dispatch", "Hardware dispatch", "Device and iGPU settings determine hardware placement.", "notice"),
    _Rule("reasoning_latent", "inference.reasoning", "Latent reasoning", "Reasoning budget, recurrence and verification alter inference.", "warning", restart_required=True),
    _Rule("reasoning_latent", "train", "Training", "Latent reasoning modules may participate in training.", "notice"),
    _Rule("cot_modes", "inference.prompting", "Prompting modes", "Chain-of-thought mode and format control prompting.", "notice"),
    _Rule("cot_modes", "chat", "Chat", "Prompting policy affects interactive chat output.", "info"),
    _Rule("personality", "chat.persona", "Chat persona", "Identity, tone and style shape assistant responses.", "notice"),
    _Rule("personality", "serve.online", "Online serving", "Persona and safety boundaries apply to served responses.", "info"),
    _Rule("tools", "tools.execution", "Tool execution", "Tool registry, limits and call formats control tool use.", "warning"),
    _Rule("tools", "security", "Security boundary", "Sandboxing and tool policy define execution safety boundaries.", "warning"),
    _Rule("training", "train", "Training", "Training loop, optimizer, data and checkpoint settings drive training.", "warning"),
    _Rule("fast_weights", "runtime.loader", "Model loader", "Fast-weight format and delta loading affect runtime loading.", "warning"),
    _Rule("fast_weights", "inference.memory", "Inference memory", "Fast-weight caching and preload affect memory.", "notice"),
    _Rule("adapters", "runtime.adapters", "Adapter runtime", "LoRA and adapter routing affect runtime model composition.", "warning"),
    _Rule("adapters", "serve.online", "Online serving", "Multi-adapter serving changes request routing.", "notice"),
    _Rule("onepass", "inference.runtime", "Inference runtime", "Single-pass and recurrent execution change long-context inference.", "warning", restart_required=True),
    _Rule("onepass", "inference.memory", "Inference memory", "Onepass state caches contribute to memory use.", "notice"),
    _Rule("online", "serve.online", "Online serving", "Endpoint, transport, safety and resilience settings govern `qwan serve`.", "warning"),
    _Rule("online", "networking", "Networking", "Transport and binding settings expose a local network endpoint.", "notice"),
    _Rule("online", "security", "Security boundary", "Online safety and access controls affect exposure.", "warning"),
    _Rule("optim", "compiler.optimizer", "Compiler optimizer", "Memory, compute, fusion and compile passes alter optimized graphs.", "warning", restart_required=True),
    _Rule("optim", "runtime.kernels", "Kernel dispatch", "Optimization settings influence kernel selection.", "notice"),
    _Rule("fewshot", "inference.prompting", "Prompting modes", "Example selection and formatting alter prompt construction.", "notice"),
    _Rule("fewshot", "chat", "Chat", "Few-shot stores and budgets affect chat context.", "info"),
    _Rule("distill", "train.distill", "Distillation", "Teacher/student, loss and schedule settings drive distillation runs.", "warning"),
    _Rule("distill", "compiler.model", "Model compiler", "Student model configuration must compile with distillation settings.", "notice"),
    _Rule("pipeline", "compiler.pipeline", "Build pipeline", "Stage orchestration, caching and recovery govern builds.", "warning"),
    _Rule("pipeline", "cli.build", "CLI build commands", "Pipeline stages change compile/pack command behavior.", "info"),
    _Rule("logging", "observability.logs", "Logging", "Log levels, rotation and format affect diagnostics and audit output.", "notice"),
    _Rule("telemetry_privacy", "privacy", "Privacy", "Telemetry and local-only policy control outbound data behavior.", "warning"),
    _Rule("telemetry_privacy", "networking", "Networking", "Network blocking policy affects update and online features.", "notice"),
    _Rule("security_signing", "security", "Security", "Signing and verification settings protect artifacts and tools.", "warning", restart_required=True),
    _Rule("security_signing", "runtime.loader", "Model loader", "Artifact verification runs during model loading.", "notice"),
    _Rule("updates_install", "updates", "Updates", "Update channels, removal and install behavior affect `qwan update`.", "notice"),
    _Rule("compiler", "compiler", "Compiler", "Compiler diagnostics and behavior settings affect builds.", "warning"),
    _Rule("cli", "cli", "CLI", "Prompting and non-interactive fallback behavior affect CLI output.", "notice"),
    _Rule("studio_ui", "studio.ui", "Studio UI", "Studio view behavior and confirmations affect the Studio shell.", "notice"),
    _Rule("studio_ui", "studio.settings", "Settings view", "Studio UI settings affect this settings view.", "info"),
    _Rule("experiments", "runtime.experiments", "Experimental features", "Experimental flags may enable latent or research paths.", "warning", restart_required=True),
    _Rule("memory", "retrieval", "Retrieval", "Memory and retrieval settings affect context assembly.", "notice"),
    _Rule("retrieval", "retrieval", "Retrieval", "Index, ranking and context settings affect retrieval.", "warning"),
    _Rule("interface", "studio.ui", "Interface", "Interface preferences affect Studio and TUI rendering.", "info"),
    _Rule("governance", "governance", "Governance", "Governance and audit policy affect project behavior.", "warning"),
)

# Knob-specific rules override/add detail on top of section rules.
KEY_RULES: tuple[_Rule, ...] = (
    _Rule("project", "profiles", "Profiles", "Default profile changes which profile overlay is active on launch.", "notice", key_pattern=r"^project\.behavior\.default_profile$"),
    _Rule("project", "networking", "Networking", "Offline-only mode blocks outbound network features when enabled.", "warning", key_pattern=r"^project\.behavior\.offline_only$"),
    _Rule("project", "compiler.defaults", "Strict mode", "Strict mode escalates diagnostics in compiler and config validation.", "notice", key_pattern=r"^project\.behavior\.strict_mode$"),
    _Rule("online", "networking", "Local endpoint", "Enabling online serving starts a local listening endpoint.", "warning", key_pattern=r"^online\.serving\.enabled$", restart_required=True),
    _Rule("online", "security", "Access control", "Allowed origins and IPs control who can reach the local server.", "warning", key_pattern=r"^online\.(safety|transport)\."),
    _Rule("security_signing", "packaging", "Packaging", "Signing policy affects release packaging and verification.", "notice", key_pattern=r"^security_signing\."),
    _Rule("telemetry_privacy", "privacy", "Local-only guarantee", "Privacy settings determine whether data leaves the machine.", "warning", key_pattern=r"^telemetry_privacy\."),
    _Rule("kernels_simd_igpu", "hardware.dispatch", "iGPU execution", "iGPU enablement changes device placement and shared memory use.", "warning", key_pattern=r"^kernels_simd_igpu\.igpu\.", restart_required=True),
    _Rule("kernels_simd_igpu", "runtime.kernels", "SIMD/threading", "CPU thread count and SIMD ISA affect kernel throughput.", "notice", key_pattern=r"^kernels_simd_igpu\.(cpu|simd)\."),
    _Rule("quant", "inference.memory", "Quantized weights", "Quantization scheme and bit width change weight memory and accuracy.", "warning", key_pattern=r"^quant\.(scheme|granularity|mixed)\."),
    _Rule("kvcache", "inference.memory", "KV cache sizing", "Cache token capacity and quantization directly change memory use.", "warning", key_pattern=r"^kvcache\.(capacity|quantization)\."),
    _Rule("batching_scheduler", "serve.scheduler", "Concurrency limits", "Max batch size and queue limits change latency and memory pressure.", "notice", key_pattern=r"^batching_scheduler\.(batching|limits)\."),
    _Rule("training", "train", "Training loop", "Training settings require a new training run to take effect.", "warning", key_pattern=r"^training\.(loop|optimizer|checkpoints)\.", restart_required=True),
    _Rule("tools", "security", "Sandbox policy", "Sandbox roots and policy control filesystem and command access.", "warning", key_pattern=r"^tools\.(sandbox|policy)\."),
    _Rule("model", "compiler.model", "Model architecture", "Architecture changes require recompiling the model artifact.", "warning", key_pattern=r"^model\.(architecture|vocabulary|context)\.", restart_required=True),
    _Rule("io", "io.storage", "Artifact IO", "IO format and safety changes affect artifact reads/writes.", "notice", key_pattern=r"^io\."),
    _Rule("optim", "compiler.optimizer", "Optimization passes", "Graph fusion and compile passes require rebuilding artifacts.", "warning", key_pattern=r"^optim\.(graph|fusion|compile)\.", restart_required=True),
    _Rule("personality", "chat.persona", "Assistant identity", "Identity and tone changes are visible in the next chat response.", "info", key_pattern=r"^personality\."),
    _Rule("tools", "tools.execution", "Tool runtime", "Tool limits and call formats affect tool invocation.", "notice", key_pattern=r"^tools\.(registry|execution|formats)\."),
    _Rule("adapters", "runtime.adapters", "Adapter loading", "Adapter registry and routing changes require reloading adapters.", "notice", key_pattern=r"^adapters\."),
    _Rule("pipeline", "cli.build", "Pipeline stages", "Pipeline stage list changes build orchestration.", "notice", key_pattern=r"^pipeline\.stages\."),
)


@dataclass
class ImpactAnalyzer:
    """Derive subsystem impact and dependency hints for knob changes."""

    schema: KnobSchema
    rules: tuple[_Rule, ...] = field(default_factory=lambda: SECTION_RULES + KEY_RULES)

    def _matching_rules(self, key: str) -> list[_Rule]:
        knob = self.schema.find(key)
        section = knob.section if knob is not None else key.split(".", 1)[0]
        matches: list[_Rule] = []
        for rule in self.rules:
            if rule.section != section:
                continue
            if rule.key_pattern and re.search(rule.key_pattern, key) is None:
                continue
            if rule.group != "*" and rule.key_pattern is None:
                if knob is None or knob.group != rule.group:
                    continue
            matches.append(rule)
        if not matches and knob is None:
            matches.append(
                _Rule(
                    section,
                    f"{section}.config",
                    humanize_name(section),
                    f"{humanize_name(section)} settings.",
                    "info",
                )
            )
        return matches

    def impact_for_changes(
        self,
        changed_keys: Iterable[str],
        store: Any = None,
    ) -> ImpactReport:
        keys = tuple(dict.fromkeys(str(key) for key in changed_keys if str(key)))
        subsystems: dict[str, SubsystemImpact] = {}
        hints: list[DependencyHint] = []
        for key in keys:
            for rule in self._matching_rules(key):
                previous = subsystems.get(rule.subsystem)
                knob_list = tuple(dict.fromkeys((previous.knobs if previous else ()) + (key,)))
                if previous is None or SEVERITY_ORDER.get(rule.severity, 0) > SEVERITY_ORDER.get(previous.severity, 0):
                    severity = rule.severity
                    reason = rule.description
                    restart = rule.restart_required or (previous.restart_required if previous else False)
                else:
                    severity = previous.severity
                    reason = previous.reason
                    restart = previous.restart_required or rule.restart_required
                subsystems[rule.subsystem] = SubsystemImpact(
                    subsystem=rule.subsystem,
                    title=rule.title,
                    severity=severity,
                    reason=reason,
                    knobs=knob_list,
                    restart_required=restart,
                )
            hints.extend(self.dependency_hints(key, store=store))
        ordered = sorted(
            subsystems.values(),
            key=lambda item: (-SEVERITY_ORDER.get(item.severity, 0), item.subsystem),
        )
        deduped_hints: list[DependencyHint] = []
        seen: set[tuple[str, str]] = set()
        for hint in hints:
            token = (hint.key, hint.message)
            if token in seen:
                continue
            seen.add(token)
            deduped_hints.append(hint)
        restart_required = any(item.restart_required for item in ordered)
        error_count = 0
        dirty_count = len(keys)
        if store is not None:
            try:
                error_count = store.validation_error_count()
                dirty_count = store.dirty_count
            except Exception:
                pass
        return ImpactReport(
            changed_keys=keys,
            subsystems=tuple(ordered),
            hints=tuple(deduped_hints),
            restart_required=restart_required,
            error_count=error_count,
            dirty_count=dirty_count,
        )

    def preview(self, store: Any, keys: Optional[Iterable[str]] = None) -> ImpactReport:
        if keys is None:
            try:
                keys = store.dirty_keys()
            except Exception:
                keys = ()
        return self.impact_for_changes(keys, store=store)

    # -- dependency hints ------------------------------------------------
    def _value(self, store: Any, key: str, default: Any = None) -> Any:
        if store is None:
            knob = self.schema.find(key)
            return knob.default if knob is not None else default
        try:
            return store.pending_value(key)
        except Exception:
            try:
                return store.effective_value(key)
            except Exception:
                knob = self.schema.find(key)
                return knob.default if knob is not None else default

    def dependency_hints(self, key: str, store: Any = None) -> list[DependencyHint]:
        hints: list[DependencyHint] = []
        knob = self.schema.find(key)
        section = knob.section if knob is not None else key.split(".", 1)[0]
        value = self._value(store, key)

        if key == "project.behavior.offline_only" and value is True:
            hints.append(DependencyHint(key, "info", "Offline-only blocks outbound updates and online serving network access.", ("online.serving.enabled", "updates_install.channels.offline_only")))
        if key == "project.behavior.offline_only" and value is False:
            hints.append(DependencyHint(key, "notice", "Outbound features may be enabled; review online and telemetry settings.", ("online.serving.enabled", "telemetry_privacy.telemetry.enabled")))
        if key == "project.behavior.default_profile" and value:
            hints.append(DependencyHint(key, "notice", f"Default profile on launch: {value}. Profile overlays may change many knobs.", ()))
        if key == "project.behavior.strict_mode" and value is True:
            hints.append(DependencyHint(key, "notice", "Strict mode escalates warnings in compiler and config validation.", ("compiler.diagnostics.warnings_as_errors",)))
        if key == "online.serving.enabled" and value is True:
            hints.append(DependencyHint(key, "warning", "Enabling online serving opens a local listening endpoint; review bind host and access controls.", ("online.transport.host", "online.transport.port", "online.safety.allowed_ips")))
            hints.append(DependencyHint(key, "notice", "Serving reuses inference decoding and batching settings.", ("inference.runtime", "batching_scheduler.batching.max_batch_size")))
        if key.startswith("online.safety.") and store is not None:
            serving = self._value(store, "online.serving.enabled", False)
            if serving:
                hints.append(DependencyHint(key, "notice", "Online serving is enabled; safety changes apply to the running server.", ("online.serving.enabled",)))
        if key == "online.safety.audit_log" and value is False:
            hints.append(DependencyHint(key, "warning", "Audit logging is disabled for served requests.", ("online.serving.enabled",)))
        if key == "telemetry_privacy.telemetry.enabled" and value is True:
            hints.append(DependencyHint(key, "warning", "Telemetry is enabled; verify the privacy policy for this workspace.", ("telemetry_privacy.local_only.block_outbound_network",)))
        if key == "telemetry_privacy.local_only.block_outbound_network" and value is True:
            hints.append(DependencyHint(key, "info", "Outbound network is blocked; online serving and remote updates are unavailable.", ("online.serving.enabled",)))
        if key == "security_signing.signing.enabled" and value is True:
            hints.append(DependencyHint(key, "notice", "Signing requires configured keys and affects artifact verification.", ("security_signing.verification.verify_models",)))
        if key == "quant.scheme.enabled":
            if value is True:
                hints.append(DependencyHint(key, "notice", "Quantization changes compiled weights; rebuild or reload the model artifact.", ("quant.scheme.weight_bits", "quant.granularity", "runtime.loader")))
            else:
                hints.append(DependencyHint(key, "info", "Quantization is disabled; quant knobs have no effect until enabled.", ("quant.scheme.weight_bits", "quant.granularity")))
        if key == "quant.scheme.weight_bits" and isinstance(value, (int, float)) and value <= 4:
            hints.append(DependencyHint(key, "warning", f"{value}-bit weights reduce quality; validate model output after loading.", ("quant.scheme.enabled", "quant.calibration")))
        if key.startswith("kvcache.capacity.") and isinstance(value, (int, float)) and value >= 32768:
            hints.append(DependencyHint(key, "notice", f"Large KV cache ({int(value)} tokens) increases memory pressure.", ("kvcache.layout", "kvcache.quantization")))
        if key == "kvcache.quantization.enabled" and value is True:
            hints.append(DependencyHint(key, "notice", "KV cache quantization reduces memory but may affect generation quality.", ("kvcache.quantization",)))
        if key == "kernels_simd_igpu.igpu.enabled" and value is True:
            hints.append(DependencyHint(key, "notice", "iGPU execution requires a compatible backend and sufficient shared memory.", ("kernels_simd_igpu.dispatch.backend", "kernels_simd_igpu.igpu.shared_memory_mb")))
            backend = self._value(store, "kernels_simd_igpu.dispatch.backend")
            if backend == "cpu":
                hints.append(DependencyHint(key, "warning", "iGPU is enabled but dispatch backend is set to CPU; GPU execution will not be used.", ("kernels_simd_igpu.dispatch.backend",)))
        if key == "kernels_simd_igpu.dispatch.backend" and value == "cpu":
            igpu = self._value(store, "kernels_simd_igpu.igpu.enabled", False)
            if igpu:
                hints.append(DependencyHint(key, "warning", "Dispatch backend is CPU while iGPU is enabled.", ("kernels_simd_igpu.igpu.enabled",)))
        if key == "inference.runtime.device":
            hints.append(DependencyHint(key, "notice", f"Device placement set to {value}; verify available hardware and kernels.", ("kernels_simd_igpu.dispatch.backend", "inference.runtime.num_threads")))
        if key == "inference.runtime.deterministic" and value is True:
            hints.append(DependencyHint(key, "info", "Deterministic mode may disable parallel kernels and speculative decoding.", ("spec_decode.mode.enabled", "batching_scheduler.scheduling.continuous_batching")))
        if key.startswith("spec_decode.") and value is True:
            hints.append(DependencyHint(key, "notice", "Speculative decoding requires a compatible draft model and verification settings.", ("spec_decode.draft", "spec_decode.verify")))
        if key == "training.loop.epochs" and isinstance(value, (int, float)) and value > 100:
            hints.append(DependencyHint(key, "notice", "High epoch count will take a long time on local hardware.", ("training.checkpoints",)))
        if key.startswith("training.") and value is not None:
            hints.append(DependencyHint(key, "info", "Training changes take effect on the next training run.", ("training.loop", "training.optimizer")))
        if key.startswith("tools.sandbox.") and section == "tools":
            hints.append(DependencyHint(key, "warning", "Sandbox roots define filesystem access for tool execution.", ("tools.policy", "tools.execution")))
        if key == "tools.policy.require_confirmation" and value is False:
            hints.append(DependencyHint(key, "warning", "Confirmation is disabled for tool execution; destructive calls may run automatically.", ("tools.sandbox",)))
        if key.startswith("model.") and section == "model":
            hints.append(DependencyHint(key, "info", "Model architecture changes require recompiling the model artifact.", ("pipeline.stages",)))
        if key.startswith("optim.") and section == "optim":
            hints.append(DependencyHint(key, "info", "Optimization changes affect compiled graphs and may require rebuild.", ("pipeline.stages",)))
        if key.startswith("personality.") and section == "personality":
            hints.append(DependencyHint(key, "info", "Persona changes apply to subsequent chat turns.", ()))
        if key.startswith("pipeline.") and section == "pipeline":
            hints.append(DependencyHint(key, "info", "Pipeline changes apply to the next build/compile invocation.", ("pipeline.stages",)))
        if key == "studio_ui.views.confirm_destructive" and value is False:
            hints.append(DependencyHint(key, "warning", "Destructive Studio actions will not ask for confirmation.", ()))
        if key.startswith("logging.") and section == "logging":
            hints.append(DependencyHint(key, "info", "Logging changes apply to new log output.", ()))
        if key.startswith("experiments.") and value is True:
            hints.append(DependencyHint(key, "warning", "Experimental features may be unstable and require restart.", ()))
        if knob is not None and knob.is_enum and value not in knob.enum and knob.enum:
            hints.append(DependencyHint(key, "warning", f"Value {value!r} is not in the schema enum for this knob.", ()))
        if knob is not None and knob.section in {
            "model",
            "quant",
            "sparsity_moe",
            "spec_decode",
            "kernels_simd_igpu",
            "reasoning_latent",
            "onepass",
            "optim",
            "online",
            "security_signing",
            "training",
        }:
            hints.append(DependencyHint(key, "notice", "This section may require restarting the affected subsystem after applying changes.", ()))
        # Deduplicate while preserving order.
        result: list[DependencyHint] = []
        seen: set[tuple[str, str]] = set()
        for hint in hints:
            token = (hint.key, hint.message)
            if token in seen:
                continue
            seen.add(token)
            result.append(hint)
        return result

    def related_knobs(self, key: str, *, limit: int = 12) -> list[Knob]:
        knob = self.schema.find(key)
        if knob is None:
            return []
        related: list[Knob] = []
        seen: set[str] = {key}
        hints = self.dependency_hints(key)
        for hint in hints:
            for related_key in hint.related:
                item = self.schema.find(related_key)
                if item is not None and item.key not in seen:
                    seen.add(item.key)
                    related.append(item)
        for item in self.schema.knobs_for(knob.section, knob.group):
            if item.key not in seen:
                seen.add(item.key)
                related.append(item)
            if len(related) >= limit:
                break
        return related[:limit]


__all__ = [
    "DependencyHint",
    "ImpactAnalyzer",
    "ImpactReport",
    "SubsystemImpact",
    "KEY_RULES",
    "SECTION_RULES",
]
