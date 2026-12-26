#include "mode.hpp"

#include <algorithm>
#include <string>

namespace qwan::reasoning::cot {

ModePolicy default_mode_policy(Mode mode) {
    ModePolicy p;
    p.mode = mode;
    switch (mode) {
        case Mode::Fast:
            p.prompt_mode = PromptMode::Direct;
            p.style = ReasoningStyle::Off;
            p.verbosity = Verbosity::Minimal;
            p.format = TraceFormat::Numbered;
            p.trace_level = TraceLevel::Summary;
            p.show_work = false;
            p.show_answer_only = true;
            p.allow_latent = false;
            p.allow_tools = false;
            p.allow_branches = false;
            p.adaptive_depth = false;
            p.retry_on_uncertain = false;
            p.self_critique = false;
            p.critique_rounds = 0;
            p.require_citations = false;
            p.numeric_check = true;
            p.unit_check = false;
            p.consistency_check = false;
            p.fallback_direct = true;
            p.early_stop = true;
            p.emit_traces = false;
            p.cache_enabled = true;
            p.distill_enabled = false;
            p.output_filter = OutputFilter::Basic;
            p.max_steps = 1;
            p.min_steps = 0;
            p.max_depth = 1;
            p.branch_count = 1;
            p.latent_steps = 0;
            p.max_reasoning_tokens = 256;
            p.max_chars = 2048;
            p.time_limit_ms = 5000;
            p.temp_reasoning = 0.0;
            p.top_p_reasoning = 1.0;
            p.confidence_threshold = 0.5;
            p.convergence_confidence = 0.8;
            p.convergence_epsilon = 0.02;
            p.convergence_patience = 1;
            p.max_repetition_ratio = 0.5;
            break;
        case Mode::Think:
            p.prompt_mode = PromptMode::StepByStep;
            p.style = ReasoningStyle::Hybrid;
            p.verbosity = Verbosity::Medium;
            p.format = TraceFormat::Numbered;
            p.trace_level = TraceLevel::Steps;
            p.show_work = false;
            p.show_answer_only = true;
            p.allow_latent = true;
            p.allow_tools = false;
            p.allow_branches = false;
            p.adaptive_depth = true;
            p.retry_on_uncertain = true;
            p.self_critique = true;
            p.critique_rounds = 1;
            p.require_citations = false;
            p.numeric_check = true;
            p.unit_check = true;
            p.consistency_check = true;
            p.fallback_direct = true;
            p.early_stop = true;
            p.emit_traces = false;
            p.cache_enabled = true;
            p.distill_enabled = true;
            p.output_filter = OutputFilter::Basic;
            p.max_steps = 12;
            p.min_steps = 2;
            p.max_depth = 4;
            p.branch_count = 1;
            p.latent_steps = 8;
            p.max_reasoning_tokens = 2048;
            p.max_chars = 16384;
            p.time_limit_ms = 30000;
            p.temp_reasoning = 0.6;
            p.top_p_reasoning = 0.95;
            p.confidence_threshold = 0.7;
            p.convergence_confidence = 0.85;
            p.convergence_epsilon = 0.015;
            p.convergence_patience = 2;
            p.max_repetition_ratio = 0.4;
            break;
        case Mode::Agentic:
            p.prompt_mode = PromptMode::Reflexion;
            p.style = ReasoningStyle::Explicit;
            p.verbosity = Verbosity::High;
            p.format = TraceFormat::Numbered;
            p.trace_level = TraceLevel::Steps;
            p.show_work = true;
            p.show_answer_only = false;
            p.allow_latent = false;
            p.allow_tools = true;
            p.allow_branches = false;
            p.adaptive_depth = true;
            p.retry_on_uncertain = true;
            p.self_critique = true;
            p.critique_rounds = 2;
            p.require_citations = true;
            p.numeric_check = true;
            p.unit_check = true;
            p.consistency_check = true;
            p.fallback_direct = true;
            p.early_stop = true;
            p.emit_traces = false;
            p.cache_enabled = true;
            p.distill_enabled = true;
            p.output_filter = OutputFilter::Basic;
            p.max_steps = 24;
            p.min_steps = 2;
            p.max_depth = 8;
            p.branch_count = 1;
            p.latent_steps = 16;
            p.max_reasoning_tokens = 4096;
            p.max_chars = 32768;
            p.time_limit_ms = 120000;
            p.temp_reasoning = 0.4;
            p.top_p_reasoning = 0.9;
            p.confidence_threshold = 0.75;
            p.convergence_confidence = 0.88;
            p.convergence_epsilon = 0.01;
            p.convergence_patience = 3;
            p.max_repetition_ratio = 0.35;
            break;
        case Mode::Creative:
            p.prompt_mode = PromptMode::Socratic;
            p.style = ReasoningStyle::SelfConsistency;
            p.verbosity = Verbosity::High;
            p.format = TraceFormat::Bullets;
            p.trace_level = TraceLevel::Steps;
            p.show_work = true;
            p.show_answer_only = false;
            p.allow_latent = true;
            p.allow_tools = false;
            p.allow_branches = true;
            p.adaptive_depth = true;
            p.retry_on_uncertain = true;
            p.self_critique = true;
            p.critique_rounds = 1;
            p.require_citations = false;
            p.numeric_check = false;
            p.unit_check = false;
            p.consistency_check = true;
            p.fallback_direct = true;
            p.early_stop = false;
            p.emit_traces = false;
            p.cache_enabled = true;
            p.distill_enabled = true;
            p.output_filter = OutputFilter::None;
            p.max_steps = 16;
            p.min_steps = 2;
            p.max_depth = 6;
            p.branch_count = 3;
            p.latent_steps = 8;
            p.max_reasoning_tokens = 4096;
            p.max_chars = 32768;
            p.time_limit_ms = 60000;
            p.temp_reasoning = 0.9;
            p.top_p_reasoning = 0.98;
            p.confidence_threshold = 0.65;
            p.convergence_confidence = 0.85;
            p.convergence_epsilon = 0.02;
            p.convergence_patience = 2;
            p.max_repetition_ratio = 0.5;
            break;
    }
    return p;
}

ModePolicyTable::ModePolicyTable() { reset_defaults(); }

void ModePolicyTable::reset_defaults() {
    policies_.clear();
    for (Mode mode : all_modes()) {
        policies_[mode] = default_mode_policy(mode);
    }
}

const ModePolicy& ModePolicyTable::get(Mode mode) const {
    auto it = policies_.find(mode);
    if (it != policies_.end()) {
        return it->second;
    }
    static const ModePolicy fallback = default_mode_policy(Mode::Think);
    return fallback;
}

void ModePolicyTable::set(const ModePolicy& policy) {
    ModePolicy normalized = policy;
    normalized.mode = policy.mode;
    policies_[normalized.mode] = normalized;
}

std::vector<Mode> ModePolicyTable::modes() const {
    std::vector<Mode> out;
    out.reserve(policies_.size());
    for (const auto& entry : policies_) {
        out.push_back(entry.first);
    }
    return out;
}

ModeController::ModeController() : table_(), current_(Mode::Think) {}

ModeController::ModeController(Mode initial_mode, const ModePolicyTable& table)
    : table_(table), current_(initial_mode) {}

const ModePolicy& ModeController::current_policy() const { return table_.get(current_); }

const ModePolicy& ModeController::policy_for(Mode mode) const { return table_.get(mode); }

bool ModeController::switch_mode(Mode mode, const std::string& reason, uint64_t seed) {
    if (mode == current_) {
        return true;
    }
    ModeSwitchEvent ev;
    ev.sequence = next_sequence_++;
    ev.from = current_;
    ev.to = mode;
    ev.reason = reason;
    ev.seed = seed;
    history_.push_back(std::move(ev));
    current_ = mode;
    return true;
}

bool ModeController::switch_mode(std::string_view name, const std::string& reason,
                                 uint64_t seed) {
    Mode parsed = Mode::Think;
    if (!parse_mode(name, parsed)) {
        return false;
    }
    return switch_mode(parsed, reason, seed);
}

Mode ModeController::cycle(int delta) {
    std::vector<Mode> modes = all_modes();
    std::size_t index = 0;
    for (std::size_t i = 0; i < modes.size(); ++i) {
        if (modes[i] == current_) {
            index = i;
            break;
        }
    }
    std::size_t count = modes.size();
    long long next = static_cast<long long>(index) + static_cast<long long>(delta);
    long long wrapped = ((next % static_cast<long long>(count)) +
                         static_cast<long long>(count)) %
                        static_cast<long long>(count);
    Mode target = modes[static_cast<std::size_t>(wrapped)];
    switch_mode(target, "cycle", 0);
    return current_;
}

namespace {

void apply_policy(CotConfig& cfg, const ModePolicy& p) {
    cfg.mode = p.mode;
    cfg.prompting.default_mode = p.prompt_mode;
    cfg.style = p.style;
    cfg.verbosity = p.verbosity;
    cfg.formats.format = p.format;
    cfg.formats.show_work = p.show_work;
    cfg.formats.show_answer_only = p.show_answer_only;
    cfg.formats.max_chars = p.max_chars;
    cfg.traces.trace_level = p.trace_level;
    cfg.traces.emit_traces = p.emit_traces;
    cfg.control.adaptive_depth = p.adaptive_depth;
    cfg.control.retry_on_uncertain = p.retry_on_uncertain;
    cfg.control.confidence_threshold = p.confidence_threshold;
    cfg.control.branch_count = p.branch_count;
    cfg.control.self_critique = p.self_critique;
    cfg.control.critique_rounds = p.critique_rounds;
    cfg.control.early_stop = p.early_stop;
    cfg.control.convergence_confidence = p.convergence_confidence;
    cfg.control.convergence_epsilon = p.convergence_epsilon;
    cfg.control.convergence_patience = p.convergence_patience;
    cfg.control.max_depth = p.max_depth;
    cfg.verification.require_citations = p.require_citations;
    cfg.verification.numeric_check = p.numeric_check;
    cfg.verification.unit_check = p.unit_check;
    cfg.verification.consistency_check = p.consistency_check;
    cfg.verification.fallback_direct = p.fallback_direct;
    cfg.safety.redact_private = p.redact_private;
    cfg.safety.pii_scrub = p.pii_scrub;
    cfg.safety.forbid_hidden_instructions = p.forbid_hidden_instructions;
    cfg.safety.output_filter = p.output_filter;
    cfg.safety.max_repetition_ratio = p.max_repetition_ratio;
    cfg.max_steps = p.max_steps;
    cfg.min_steps = p.min_steps;
    cfg.max_depth = p.max_depth;
    cfg.temp_reasoning = p.temp_reasoning;
    cfg.top_p_reasoning = p.top_p_reasoning;
    cfg.budget.max_reasoning_tokens = p.max_reasoning_tokens;
    cfg.budget.max_latent_steps = p.latent_steps;
    cfg.budget.time_budget_ms = p.time_limit_ms > 0xFFFFFFFFULL
                                    ? 0xFFFFFFFFU
                                    : static_cast<uint32_t>(p.time_limit_ms);
    cfg.prompting.time_limit_ms = cfg.budget.time_budget_ms;
    cfg.cache_enabled = p.cache_enabled;
    cfg.distill_enabled = p.distill_enabled;
}

}  // namespace

KnobMap mode_policy_to_knobs(const ModePolicy& p) {
    CotConfig defaults = default_config();
    apply_policy(defaults, p);
    KnobMap all = config_to_knobs(defaults);
    // Keep only mode-dependent policy paths in the policy map.
    static const char* prefixes[] = {
        "cot_modes.prompting.default_mode",
        "cot_modes.prompting.max_steps",
        "cot_modes.prompting.time_limit_ms",
        "cot_modes.formats.format",
        "cot_modes.formats.show_work",
        "cot_modes.formats.show_answer_only",
        "cot_modes.formats.max_chars",
        "cot_modes.control.",
        "cot_modes.verification.",
        "cot_modes.safety.",
        "reasoning_latent.budget.",
        "reasoning_latent.mode.",
        "reasoning_latent.verification.",
        "reasoning_latent.traces.emit_traces",
        "reasoning_latent.traces.trace_level",
        "cot_modes.internal.mode",
        "cot_modes.internal.min_steps",
        "cot_modes.internal.max_steps",
        "cot_modes.internal.cache_enabled",
        "cot_modes.internal.distill_enabled",
    };
    KnobMap out;
    for (const auto& entry : all) {
        bool include = false;
        for (const char* prefix : prefixes) {
            std::string pre(prefix);
            if (pre.size() > 1 && pre.back() == '.') {
                if (entry.first.compare(0, pre.size(), pre) == 0) {
                    include = true;
                    break;
                }
            } else if (entry.first == pre) {
                include = true;
                break;
            }
        }
        if (include) {
            out[entry.first] = entry.second;
        } else if (entry.first == "cot_modes.prompting.max_steps" ||
                   entry.first == "cot_modes.prompting.time_limit_ms" ||
                   entry.first == "cot_modes.prompting.default_mode" ||
                   entry.first == "cot_modes.formats.format" ||
                   entry.first == "cot_modes.formats.show_work" ||
                   entry.first == "cot_modes.formats.show_answer_only" ||
                   entry.first == "cot_modes.formats.max_chars") {
            out[entry.first] = entry.second;
        }
    }
    out["reasoning_latent.mode.style"] = KnobValue::from_string(reasoning_style_name(p.style));
    out["reasoning_latent.mode.verbosity"] = KnobValue::from_string(verbosity_name(p.verbosity));
    out["reasoning_latent.mode.temp_reasoning"] = KnobValue::from_double(p.temp_reasoning);
    out["reasoning_latent.mode.top_p_reasoning"] = KnobValue::from_double(p.top_p_reasoning);
    out["reasoning_latent.mode.min_steps"] = KnobValue::from_int(p.min_steps == 0 ? 1 : p.min_steps);
    out["reasoning_latent.mode.max_depth"] = KnobValue::from_int(p.max_depth);
    out["reasoning_latent.latent.latent_dim"] =
        KnobValue::from_int(defaults.latent.latent_dim);
    out["cot_modes.prompting.default_mode"] =
        KnobValue::from_string(prompt_mode_name(p.prompt_mode));
    out["cot_modes.prompting.max_steps"] = KnobValue::from_int(p.max_steps);
    out["cot_modes.prompting.time_limit_ms"] = KnobValue::from_int(
        static_cast<int64_t>(std::min<uint64_t>(p.time_limit_ms, 3600000ULL)));
    out["cot_modes.formats.format"] = KnobValue::from_string(trace_format_name(p.format));
    out["cot_modes.formats.show_work"] = KnobValue::from_bool(p.show_work);
    out["cot_modes.formats.show_answer_only"] = KnobValue::from_bool(p.show_answer_only);
    out["cot_modes.formats.max_chars"] = KnobValue::from_int(p.max_chars);
    out["cot_modes.control.branch_count"] = KnobValue::from_int(p.branch_count);
    out["cot_modes.control.self_critique"] = KnobValue::from_bool(p.self_critique);
    out["cot_modes.control.critique_rounds"] = KnobValue::from_int(p.critique_rounds);
    out["cot_modes.control.early_stop"] = KnobValue::from_bool(p.early_stop);
    out["reasoning_latent.budget.early_stop"] = KnobValue::from_bool(p.early_stop);
    out["reasoning_latent.budget.max_reasoning_tokens"] =
        KnobValue::from_int(p.max_reasoning_tokens);
    out["reasoning_latent.budget.max_latent_steps"] = KnobValue::from_int(p.latent_steps);
    out["reasoning_latent.budget.time_budget_ms"] = KnobValue::from_int(
        static_cast<int64_t>(std::min<uint64_t>(p.time_limit_ms, 3600000ULL)));
    return out;
}

KnobMap mode_to_knobs(Mode mode) {
    CotConfig cfg = default_config();
    apply_policy(cfg, default_mode_policy(mode));
    return config_to_knobs(cfg);
}

KnobMap mode_to_knobs(Mode mode, const CotConfig& base, const KnobMap& overrides) {
    CotConfig resolved = base;
    apply_policy(resolved, default_mode_policy(mode));
    std::string error;
    if (!overrides.empty()) {
        apply_knobs(resolved, overrides, error);
    }
    return config_to_knobs(resolved);
}

bool ModeController::resolve(const CotConfig& base, Mode mode, const KnobMap& overrides,
                             CotConfig& out, std::string& error) const {
    return resolve_policy_config(base, table_.get(mode), overrides, out, error);
}

bool resolve_policy_config(const CotConfig& base, const ModePolicy& policy,
                           const KnobMap& overrides, CotConfig& out,
                           std::string& error) {
    CotConfig resolved = base;
    apply_policy(resolved, policy);
    if (resolved.max_steps > 0 && resolved.min_steps > resolved.max_steps) {
        resolved.min_steps = resolved.max_steps;
    }
    if (!overrides.empty()) {
        if (!apply_knobs(resolved, overrides, error)) {
            return false;
        }
    }
    out = resolved;
    return true;
}

bool resolve_mode_config(const CotConfig& base, Mode mode, const KnobMap& overrides,
                         CotConfig& out, std::string& error) {
    return resolve_policy_config(base, default_mode_policy(mode), overrides, out, error);
}

}  // namespace qwan::reasoning::cot
