// Mode switching (fast / think / agentic / creative) with policy resolution and
// mode-to-settings knob mapping.
#pragma once

#include "config.hpp"
#include "types.hpp"

#include <cstdint>
#include <map>
#include <string>
#include <vector>

namespace qwan::reasoning::cot {

// Concrete mode policy. Resolving a policy into a CotConfig sets the
// mode-dependent style/budget fields; strings, safety storage paths and seed
// remain inherited from the base configuration unless overridden by knobs.
struct ModePolicy {
    Mode mode = Mode::Think;
    PromptMode prompt_mode = PromptMode::StepByStep;
    ReasoningStyle style = ReasoningStyle::Hybrid;
    Verbosity verbosity = Verbosity::Medium;
    TraceFormat format = TraceFormat::Numbered;
    TraceLevel trace_level = TraceLevel::Steps;
    bool show_work = false;
    bool show_answer_only = true;
    bool allow_latent = true;
    bool allow_tools = false;
    bool allow_branches = false;
    bool adaptive_depth = true;
    bool retry_on_uncertain = true;
    bool self_critique = false;
    uint32_t critique_rounds = 1;
    bool require_citations = false;
    bool numeric_check = true;
    bool unit_check = true;
    bool consistency_check = true;
    bool fallback_direct = true;
    bool early_stop = true;
    bool emit_traces = false;
    bool cache_enabled = true;
    bool distill_enabled = true;
    OutputFilter output_filter = OutputFilter::Basic;
    uint32_t max_steps = 12;
    uint32_t min_steps = 2;
    uint32_t max_depth = 4;
    uint32_t branch_count = 1;
    uint32_t latent_steps = 8;
    uint32_t max_reasoning_tokens = 2048;
    uint32_t max_chars = 16384;
    uint64_t time_limit_ms = 30000;
    double temp_reasoning = 0.6;
    double top_p_reasoning = 0.95;
    double confidence_threshold = 0.7;
    double convergence_confidence = 0.85;
    double convergence_epsilon = 0.015;
    uint32_t convergence_patience = 2;
    double max_repetition_ratio = 0.4;
    bool redact_private = true;
    bool pii_scrub = true;
    bool forbid_hidden_instructions = true;
};

ModePolicy default_mode_policy(Mode mode);

class ModePolicyTable {
public:
    ModePolicyTable();
    const ModePolicy& get(Mode mode) const;
    void set(const ModePolicy& policy);
    void reset_defaults();
    std::vector<Mode> modes() const;

private:
    std::map<Mode, ModePolicy> policies_;
};

struct ModeSwitchEvent {
    uint64_t sequence = 0;
    Mode from = Mode::Think;
    Mode to = Mode::Think;
    std::string reason;
    uint64_t seed = 0;
};

class ModeController {
public:
    ModeController();
    ModeController(Mode initial_mode, const ModePolicyTable& table);

    Mode current_mode() const { return current_; }
    const ModePolicy& current_policy() const;
    const ModePolicy& policy_for(Mode mode) const;
    const ModePolicyTable& table() const { return table_; }
    ModePolicyTable& table() { return table_; }

    // Switches mode and records a deterministic event. Switching to the same
    // mode is a no-op that still returns true.
    bool switch_mode(Mode mode, const std::string& reason = std::string(),
                     uint64_t seed = 0);
    bool switch_mode(std::string_view name, const std::string& reason = std::string(),
                     uint64_t seed = 0);
    Mode cycle(int delta = 1);
    const std::vector<ModeSwitchEvent>& history() const { return history_; }
    void clear_history() { history_.clear(); }
    uint64_t switch_count() const { return history_.size(); }

    // Resolves `base` + mode policy + explicit knob overrides into `out`.
    bool resolve(const CotConfig& base, Mode mode, const KnobMap& overrides,
                 CotConfig& out, std::string& error) const;

private:
    ModePolicyTable table_;
    Mode current_ = Mode::Think;
    std::vector<ModeSwitchEvent> history_;
    uint64_t next_sequence_ = 1;
};

// Canonical schema-path knob map describing a policy (cot_modes.* and
// reasoning_latent.* fields).
KnobMap mode_policy_to_knobs(const ModePolicy& policy);

// Default effective knobs for a mode applied to default_config().
KnobMap mode_to_knobs(Mode mode);

// Effective knobs for base + mode policy + overrides.
KnobMap mode_to_knobs(Mode mode, const CotConfig& base, const KnobMap& overrides = KnobMap());

// Resolve base + an explicit policy + overrides.
bool resolve_policy_config(const CotConfig& base, const ModePolicy& policy,
                           const KnobMap& overrides, CotConfig& out,
                           std::string& error);

// Resolve a mode configuration directly from defaults/custom base + overrides.
bool resolve_mode_config(const CotConfig& base, Mode mode, const KnobMap& overrides,
                         CotConfig& out, std::string& error);

}  // namespace qwan::reasoning::cot
