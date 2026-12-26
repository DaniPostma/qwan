// Configuration for chain-of-thought, scratchpad and mode policies.
//
// Field names and defaults mirror schema/qwan.schema.json sections
// `cot_modes.*` and `reasoning_latent.*`. A `KnobMap` uses the schema dotted
// path syntax (`section.group.knob`) so config files, the CLI settings command
// and mode switching all share one representation.
#pragma once

#include "types.hpp"

#include <cstdint>
#include <map>
#include <string>
#include <string_view>
#include <vector>

namespace qwan::reasoning::cot {

struct PromptingConfig {
    bool enabled = true;
    PromptMode default_mode = PromptMode::Concise;
    std::string system_prefix = "Think privately, answer clearly.";
    std::string instruction = "Reason step by step before the final answer.";
    uint32_t max_steps = 12;
    uint32_t time_limit_ms = 60000;
};

struct FormatConfig {
    TraceFormat format = TraceFormat::Numbered;
    bool show_work = false;
    bool show_answer_only = true;
    std::string separator = "\n\n";
    std::string final_marker = "Final answer:";
    uint32_t max_chars = 16384;
};

struct ControlConfig {
    bool adaptive_depth = true;
    bool retry_on_uncertain = true;
    double confidence_threshold = 0.7;
    uint32_t branch_count = 1;
    bool self_critique = false;
    uint32_t critique_rounds = 1;
    // Early-stop controls. They are not all schema knobs yet; they are exposed
    // through the `reasoning_latent.budget.*` and `cot_modes.control.*` paths
    // where noted and through direct struct assignment.
    bool early_stop = true;
    double convergence_confidence = 0.85;
    double convergence_epsilon = 0.015;
    uint32_t convergence_patience = 2;
    uint32_t max_depth = 4;
};

struct VerificationConfig {
    bool require_citations = false;
    bool numeric_check = true;
    bool unit_check = true;
    bool consistency_check = true;
    bool fallback_direct = true;
    uint32_t max_verification_tokens = 512;
};

struct SafetyConfig {
    bool redact_private = true;
    bool forbid_hidden_instructions = true;
    OutputFilter output_filter = OutputFilter::Basic;
    double max_repetition_ratio = 0.4;
    bool pii_scrub = true;
    bool log_cot = false;
};

struct TracingConfig {
    bool emit_traces = false;
    TraceLevel trace_level = TraceLevel::Summary;
    bool redact_traces = true;
    uint32_t max_trace_bytes = 1048576;
    std::string save_trace_dir = ".qwan/traces";
    bool structured_trace = true;
};

struct LatentConfig {
    uint32_t latent_dim = 128;
    uint32_t num_recurrent_steps = 8;
    std::string recurrent_state_dtype = "f32";
    bool reset_between_turns = true;
    double ponder_loss_weight = 0.01;
    bool state_checkpoint = true;
};

struct BudgetConfig {
    bool enabled = true;
    uint32_t max_reasoning_tokens = 2048;
    uint32_t max_latent_steps = 16;
    double token_budget_ratio = 0.5;
    uint32_t time_budget_ms = 30000;
    bool early_stop = true;
    uint32_t context_tokens = 0;
    uint32_t max_latent_steps_override = 0;
};

// Complete effective configuration. `mode` is informational; mode.hpp resolves
// a ModePolicy into this structure for each request.
struct CotConfig {
    Mode mode = Mode::Think;
    ReasoningStyle style = ReasoningStyle::Hybrid;
    Verbosity verbosity = Verbosity::Medium;
    PromptingConfig prompting;
    FormatConfig formats;
    ControlConfig control;
    VerificationConfig verification;
    SafetyConfig safety;
    TracingConfig traces;
    LatentConfig latent;
    BudgetConfig budget;

    double temp_reasoning = 0.6;
    double top_p_reasoning = 0.95;
    uint32_t min_steps = 2;
    uint32_t max_depth = 4;
    uint32_t max_steps = 12;
    uint64_t seed = 0;

    bool cache_enabled = true;
    bool distill_enabled = true;
    bool distill_on_cache_hit = false;
    bool enforce_min_steps = true;
};

CotConfig default_config();

// Typed value for schema-style knob maps.
struct KnobValue {
    enum class Type { Bool, Int, Double, String };
    Type type = Type::String;
    bool bool_value = false;
    int64_t int_value = 0;
    double double_value = 0.0;
    std::string string_value;

    static KnobValue from_bool(bool value);
    static KnobValue from_int(int64_t value);
    static KnobValue from_double(double value);
    static KnobValue from_string(std::string value);

    bool as_bool(std::string& error) const;
    int64_t as_int(std::string& error) const;
    double as_double(std::string& error) const;
    std::string as_string(std::string& error) const;
    std::string to_text() const;
};

using KnobMap = std::map<std::string, KnobValue>;

// Flatten config into canonical `section.group.knob` paths.
KnobMap config_to_knobs(const CotConfig& config);

// Apply one knob to a config. Unknown paths, invalid types and out-of-range
// values fail without partially mutating the config.
bool apply_knob(CotConfig& config, const std::string& path, const KnobValue& value,
                std::string& error);
bool apply_knobs(CotConfig& config, const KnobMap& knobs, std::string& error);

// Parse `path=value` lines (comments with '#' and blank lines ignored). Values
// are typed by the schema path when applied; parse_knob_lines keeps them as
// strings and apply_knobs coerces them.
bool parse_knob_lines(std::string_view text, KnobMap& out, std::string& error);
std::string knobs_to_text(const KnobMap& knobs);

// Effective token budget given `context_tokens` and `token_budget_ratio`.
uint32_t effective_token_budget(const CotConfig& config);

}  // namespace qwan::reasoning::cot
