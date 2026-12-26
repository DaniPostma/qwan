#include "config.hpp"

#include <algorithm>
#include <cctype>
#include <cerrno>
#include <cmath>
#include <cstdlib>
#include <sstream>
#include <type_traits>

namespace qwan::reasoning::cot {

CotConfig default_config() {
    CotConfig cfg;
    cfg.mode = Mode::Think;
    cfg.style = ReasoningStyle::Hybrid;
    cfg.verbosity = Verbosity::Medium;
    return cfg;
}

KnobValue KnobValue::from_bool(bool value) {
    KnobValue v;
    v.type = Type::Bool;
    v.bool_value = value;
    v.double_value = value ? 1.0 : 0.0;
    v.int_value = value ? 1 : 0;
    v.string_value = value ? "true" : "false";
    return v;
}

KnobValue KnobValue::from_int(int64_t value) {
    KnobValue v;
    v.type = Type::Int;
    v.int_value = value;
    v.double_value = static_cast<double>(value);
    v.bool_value = value != 0;
    v.string_value = std::to_string(value);
    return v;
}

KnobValue KnobValue::from_double(double value) {
    KnobValue v;
    v.type = Type::Double;
    v.double_value = value;
    v.int_value = static_cast<int64_t>(value);
    v.bool_value = value != 0.0;
    std::ostringstream os;
    os.precision(12);
    os << value;
    v.string_value = os.str();
    return v;
}

KnobValue KnobValue::from_string(std::string value) {
    KnobValue v;
    v.type = Type::String;
    v.string_value = std::move(value);
    return v;
}

namespace {

bool parse_bool_text(const std::string& raw, bool& out) {
    std::string s;
    for (char c : raw) {
        if (!std::isspace(static_cast<unsigned char>(c))) {
            s.push_back(static_cast<char>(std::tolower(static_cast<unsigned char>(c))));
        }
    }
    if (s == "true" || s == "1" || s == "yes" || s == "on") {
        out = true;
        return true;
    }
    if (s == "false" || s == "0" || s == "no" || s == "off") {
        out = false;
        return true;
    }
    return false;
}

bool parse_int_text(const std::string& raw, int64_t& out) {
    std::string s = trim_copy(raw);
    if (s.empty()) {
        return false;
    }
    char* end = nullptr;
    errno = 0;
    long long v = std::strtoll(s.c_str(), &end, 10);
    if (errno != 0 || end == s.c_str() || *end != '\0') {
        return false;
    }
    out = static_cast<int64_t>(v);
    return true;
}

bool parse_double_text(const std::string& raw, double& out) {
    std::string s = trim_copy(raw);
    if (s.empty()) {
        return false;
    }
    char* end = nullptr;
    errno = 0;
    double v = std::strtod(s.c_str(), &end);
    if (errno != 0 || end == s.c_str() || *end != '\0' || !std::isfinite(v)) {
        return false;
    }
    out = v;
    return true;
}

}  // namespace

bool KnobValue::as_bool(std::string& error) const {
    if (type == Type::Bool) return bool_value;
    if (type == Type::Int) return int_value != 0;
    if (type == Type::Double) return double_value != 0.0;
    bool out = false;
    if (!parse_bool_text(string_value, out)) {
        error = "expected boolean, got '" + string_value + "'";
        return false;
    }
    return out;
}

int64_t KnobValue::as_int(std::string& error) const {
    if (type == Type::Int) return int_value;
    if (type == Type::Bool) return bool_value ? 1 : 0;
    if (type == Type::Double) {
        if (std::floor(double_value) != double_value) {
            error = "expected integer, got fractional number";
            return 0;
        }
        return static_cast<int64_t>(double_value);
    }
    int64_t out = 0;
    if (!parse_int_text(string_value, out)) {
        error = "expected integer, got '" + string_value + "'";
        return 0;
    }
    return out;
}

double KnobValue::as_double(std::string& error) const {
    if (type == Type::Double) return double_value;
    if (type == Type::Int) return static_cast<double>(int_value);
    if (type == Type::Bool) return bool_value ? 1.0 : 0.0;
    double out = 0.0;
    if (!parse_double_text(string_value, out)) {
        error = "expected number, got '" + string_value + "'";
        return 0.0;
    }
    return out;
}

std::string KnobValue::as_string(std::string& error) const {
    if (type == Type::String) return string_value;
    error = "expected string, got " + to_text();
    return std::string();
}

std::string KnobValue::to_text() const {
    if (type == Type::String) {
        return string_value;
    }
    return string_value;
}

KnobMap config_to_knobs(const CotConfig& cfg) {
    KnobMap k;
    auto set_bool = [&](const char* path, bool v) { k[path] = KnobValue::from_bool(v); };
    auto set_int = [&](const char* path, int64_t v) { k[path] = KnobValue::from_int(v); };
    auto set_dbl = [&](const char* path, double v) { k[path] = KnobValue::from_double(v); };
    auto set_str = [&](const char* path, const std::string& v) { k[path] = KnobValue::from_string(v); };

    set_str("cot_modes.prompting.default_mode", prompt_mode_name(cfg.prompting.default_mode));
    set_bool("cot_modes.prompting.enabled", cfg.prompting.enabled);
    set_str("cot_modes.prompting.system_prefix", cfg.prompting.system_prefix);
    set_str("cot_modes.prompting.instruction", cfg.prompting.instruction);
    set_int("cot_modes.prompting.max_steps", cfg.prompting.max_steps);
    set_int("cot_modes.prompting.time_limit_ms", cfg.prompting.time_limit_ms);

    set_str("cot_modes.formats.format", trace_format_name(cfg.formats.format));
    set_bool("cot_modes.formats.show_work", cfg.formats.show_work);
    set_bool("cot_modes.formats.show_answer_only", cfg.formats.show_answer_only);
    set_str("cot_modes.formats.separator", cfg.formats.separator);
    set_str("cot_modes.formats.final_marker", cfg.formats.final_marker);
    set_int("cot_modes.formats.max_chars", cfg.formats.max_chars);

    set_bool("cot_modes.control.adaptive_depth", cfg.control.adaptive_depth);
    set_bool("cot_modes.control.retry_on_uncertain", cfg.control.retry_on_uncertain);
    set_dbl("cot_modes.control.confidence_threshold", cfg.control.confidence_threshold);
    set_int("cot_modes.control.branch_count", cfg.control.branch_count);
    set_bool("cot_modes.control.self_critique", cfg.control.self_critique);
    set_int("cot_modes.control.critique_rounds", cfg.control.critique_rounds);
    set_bool("cot_modes.control.early_stop", cfg.control.early_stop);
    set_dbl("cot_modes.control.convergence_confidence", cfg.control.convergence_confidence);
    set_dbl("cot_modes.control.convergence_epsilon", cfg.control.convergence_epsilon);
    set_int("cot_modes.control.convergence_patience", cfg.control.convergence_patience);
    set_int("cot_modes.control.max_depth", cfg.control.max_depth);

    set_bool("cot_modes.verification.require_citations", cfg.verification.require_citations);
    set_bool("cot_modes.verification.numeric_check", cfg.verification.numeric_check);
    set_bool("cot_modes.verification.unit_check", cfg.verification.unit_check);
    set_bool("cot_modes.verification.consistency_check", cfg.verification.consistency_check);
    set_bool("cot_modes.verification.fallback_direct", cfg.verification.fallback_direct);
    set_int("cot_modes.verification.max_verification_tokens", cfg.verification.max_verification_tokens);

    set_bool("cot_modes.safety.redact_private", cfg.safety.redact_private);
    set_bool("cot_modes.safety.forbid_hidden_instructions", cfg.safety.forbid_hidden_instructions);
    set_str("cot_modes.safety.output_filter", output_filter_name(cfg.safety.output_filter));
    set_dbl("cot_modes.safety.max_repetition_ratio", cfg.safety.max_repetition_ratio);
    set_bool("cot_modes.safety.pii_scrub", cfg.safety.pii_scrub);
    set_bool("cot_modes.safety.log_cot", cfg.safety.log_cot);

    set_str("reasoning_latent.budget.enabled", cfg.budget.enabled ? "true" : "false");
    set_int("reasoning_latent.budget.max_reasoning_tokens", cfg.budget.max_reasoning_tokens);
    set_int("reasoning_latent.budget.max_latent_steps", cfg.budget.max_latent_steps);
    set_dbl("reasoning_latent.budget.token_budget_ratio", cfg.budget.token_budget_ratio);
    set_int("reasoning_latent.budget.time_budget_ms", cfg.budget.time_budget_ms);
    set_bool("reasoning_latent.budget.early_stop", cfg.budget.early_stop);
    set_int("reasoning_latent.budget.context_tokens", cfg.budget.context_tokens);

    set_str("reasoning_latent.mode.style", reasoning_style_name(cfg.style));
    set_str("reasoning_latent.mode.verbosity", verbosity_name(cfg.verbosity));
    set_dbl("reasoning_latent.mode.temp_reasoning", cfg.temp_reasoning);
    set_dbl("reasoning_latent.mode.top_p_reasoning", cfg.top_p_reasoning);
    set_int("reasoning_latent.mode.min_steps", cfg.min_steps);
    set_int("reasoning_latent.mode.max_depth", cfg.max_depth);

    set_int("reasoning_latent.latent.latent_dim", cfg.latent.latent_dim);
    set_int("reasoning_latent.latent.num_recurrent_steps", cfg.latent.num_recurrent_steps);
    set_str("reasoning_latent.latent.recurrent_state_dtype", cfg.latent.recurrent_state_dtype);
    set_bool("reasoning_latent.latent.reset_between_turns", cfg.latent.reset_between_turns);
    set_dbl("reasoning_latent.latent.ponder_loss_weight", cfg.latent.ponder_loss_weight);
    set_bool("reasoning_latent.latent.state_checkpoint", cfg.latent.state_checkpoint);

    set_bool("reasoning_latent.verification.self_check", cfg.control.self_critique);
    set_int("reasoning_latent.verification.verification_samples", cfg.control.branch_count);
    set_dbl("reasoning_latent.verification.min_confidence", cfg.control.confidence_threshold);
    set_bool("reasoning_latent.verification.contradiction_check", cfg.verification.consistency_check);
    set_bool("reasoning_latent.verification.proof_required", cfg.verification.require_citations);
    set_int("reasoning_latent.verification.repair_attempts", cfg.control.critique_rounds);

    set_bool("reasoning_latent.traces.emit_traces", cfg.traces.emit_traces);
    set_str("reasoning_latent.traces.trace_level", trace_level_name(cfg.traces.trace_level));
    set_bool("reasoning_latent.traces.redact_traces", cfg.traces.redact_traces);
    set_int("reasoning_latent.traces.max_trace_bytes", cfg.traces.max_trace_bytes);
    set_str("reasoning_latent.traces.save_trace_dir", cfg.traces.save_trace_dir);
    set_bool("reasoning_latent.traces.structured_trace", cfg.traces.structured_trace);

    set_str("cot_modes.internal.mode", mode_name(cfg.mode));
    set_int("cot_modes.internal.max_steps", cfg.max_steps);
    set_int("cot_modes.internal.min_steps", cfg.min_steps);
    set_int("cot_modes.internal.seed", static_cast<int64_t>(cfg.seed & 0x7FFFFFFFFFFFFFFFULL));
    set_bool("cot_modes.internal.cache_enabled", cfg.cache_enabled);
    set_bool("cot_modes.internal.distill_enabled", cfg.distill_enabled);
    return k;
}

namespace {

template <typename T>
bool assign_uint(T& field, int64_t raw, uint32_t min_value, uint32_t max_value,
                 const std::string& path, std::string& error) {
    if (raw < static_cast<int64_t>(min_value) || raw > static_cast<int64_t>(max_value)) {
        error = path + ": value " + std::to_string(raw) + " out of range [" +
                std::to_string(min_value) + "," + std::to_string(max_value) + "]";
        return false;
    }
    field = static_cast<T>(raw);
    return true;
}

bool assign_double(double& field, double value, double min_value, double max_value,
                   const std::string& path, std::string& error) {
    if (!std::isfinite(value) || value < min_value || value > max_value) {
        error = path + ": value out of range";
        return false;
    }
    field = value;
    return true;
}

}  // namespace

bool apply_knob(CotConfig& cfg, const std::string& path, const KnobValue& value,
                std::string& error) {
    CotConfig next = cfg;
    std::string local_error;
    auto bool_k = [&](bool& field) -> bool {
        std::string e;
        bool v = value.as_bool(e);
        if (!e.empty()) {
            local_error = path + ": " + e;
            return false;
        }
        field = v;
        return true;
    };
    auto int_k = [&](auto& field, uint32_t min_v, uint32_t max_v) -> bool {
        std::string e;
        int64_t v = value.as_int(e);
        if (!e.empty()) {
            local_error = path + ": " + e;
            return false;
        }
        return assign_uint(field, v, min_v, max_v, path, local_error);
    };
    auto dbl_k = [&](double& field, double min_v, double max_v) -> bool {
        std::string e;
        double v = value.as_double(e);
        if (!e.empty()) {
            local_error = path + ": " + e;
            return false;
        }
        return assign_double(field, v, min_v, max_v, path, local_error);
    };
    auto str_k = [&](std::string& field) -> bool {
        std::string e;
        std::string v = value.as_string(e);
        if (!e.empty()) {
            local_error = path + ": " + e;
            return false;
        }
        field = v;
        return true;
    };
    auto enum_k = [&](auto& field, auto parser) -> bool {
        std::string e;
        std::string v = value.as_string(e);
        if (!e.empty()) {
            local_error = path + ": " + e;
            return false;
        }
        typename std::remove_reference<decltype(field)>::type parsed;
        if (!parser(v, parsed)) {
            local_error = path + ": unknown value '" + v + "'";
            return false;
        }
        field = parsed;
        return true;
    };

    bool ok = false;
    if (path == "cot_modes.prompting.enabled") ok = bool_k(next.prompting.enabled);
    else if (path == "cot_modes.prompting.default_mode") ok = enum_k(next.prompting.default_mode, parse_prompt_mode);
    else if (path == "cot_modes.prompting.system_prefix") ok = str_k(next.prompting.system_prefix);
    else if (path == "cot_modes.prompting.instruction") ok = str_k(next.prompting.instruction);
    else if (path == "cot_modes.prompting.max_steps") ok = int_k(next.prompting.max_steps, 0, 1024);
    else if (path == "cot_modes.prompting.time_limit_ms") ok = int_k(next.prompting.time_limit_ms, 0, 3600000);
    else if (path == "cot_modes.formats.format") ok = enum_k(next.formats.format, parse_trace_format);
    else if (path == "cot_modes.formats.show_work") ok = bool_k(next.formats.show_work);
    else if (path == "cot_modes.formats.show_answer_only") ok = bool_k(next.formats.show_answer_only);
    else if (path == "cot_modes.formats.separator") ok = str_k(next.formats.separator);
    else if (path == "cot_modes.formats.final_marker") ok = str_k(next.formats.final_marker);
    else if (path == "cot_modes.formats.max_chars") ok = int_k(next.formats.max_chars, 64, 1048576);
    else if (path == "cot_modes.control.adaptive_depth") ok = bool_k(next.control.adaptive_depth);
    else if (path == "cot_modes.control.retry_on_uncertain") ok = bool_k(next.control.retry_on_uncertain);
    else if (path == "cot_modes.control.confidence_threshold") ok = dbl_k(next.control.confidence_threshold, 0.0, 1.0);
    else if (path == "cot_modes.control.branch_count") ok = int_k(next.control.branch_count, 1, 32);
    else if (path == "cot_modes.control.self_critique") ok = bool_k(next.control.self_critique);
    else if (path == "cot_modes.control.critique_rounds") ok = int_k(next.control.critique_rounds, 0, 8);
    else if (path == "cot_modes.control.early_stop") ok = bool_k(next.control.early_stop);
    else if (path == "cot_modes.control.convergence_confidence") ok = dbl_k(next.control.convergence_confidence, 0.0, 1.0);
    else if (path == "cot_modes.control.convergence_epsilon") ok = dbl_k(next.control.convergence_epsilon, 0.0, 1.0);
    else if (path == "cot_modes.control.convergence_patience") ok = int_k(next.control.convergence_patience, 1, 64);
    else if (path == "cot_modes.control.max_depth") ok = int_k(next.control.max_depth, 1, 64);
    else if (path == "cot_modes.verification.require_citations") ok = bool_k(next.verification.require_citations);
    else if (path == "cot_modes.verification.numeric_check") ok = bool_k(next.verification.numeric_check);
    else if (path == "cot_modes.verification.unit_check") ok = bool_k(next.verification.unit_check);
    else if (path == "cot_modes.verification.consistency_check") ok = bool_k(next.verification.consistency_check);
    else if (path == "cot_modes.verification.fallback_direct") ok = bool_k(next.verification.fallback_direct);
    else if (path == "cot_modes.verification.max_verification_tokens") ok = int_k(next.verification.max_verification_tokens, 0, 1048576);
    else if (path == "cot_modes.safety.redact_private") ok = bool_k(next.safety.redact_private);
    else if (path == "cot_modes.safety.forbid_hidden_instructions") ok = bool_k(next.safety.forbid_hidden_instructions);
    else if (path == "cot_modes.safety.output_filter") ok = enum_k(next.safety.output_filter, parse_output_filter);
    else if (path == "cot_modes.safety.max_repetition_ratio") ok = dbl_k(next.safety.max_repetition_ratio, 0.0, 1.0);
    else if (path == "cot_modes.safety.pii_scrub") ok = bool_k(next.safety.pii_scrub);
    else if (path == "cot_modes.safety.log_cot") ok = bool_k(next.safety.log_cot);
    else if (path == "reasoning_latent.budget.enabled") ok = bool_k(next.budget.enabled);
    else if (path == "reasoning_latent.budget.max_reasoning_tokens") ok = int_k(next.budget.max_reasoning_tokens, 0, 1048576);
    else if (path == "reasoning_latent.budget.max_latent_steps") ok = int_k(next.budget.max_latent_steps, 0, 256);
    else if (path == "reasoning_latent.budget.token_budget_ratio") ok = dbl_k(next.budget.token_budget_ratio, 0.0, 1.0);
    else if (path == "reasoning_latent.budget.time_budget_ms") ok = int_k(next.budget.time_budget_ms, 0, 3600000);
    else if (path == "reasoning_latent.budget.early_stop") ok = bool_k(next.budget.early_stop);
    else if (path == "reasoning_latent.budget.context_tokens") ok = int_k(next.budget.context_tokens, 0, 1048576);
    else if (path == "reasoning_latent.mode.style") ok = enum_k(next.style, parse_reasoning_style);
    else if (path == "reasoning_latent.mode.verbosity") ok = enum_k(next.verbosity, parse_verbosity);
    else if (path == "reasoning_latent.mode.temp_reasoning") ok = dbl_k(next.temp_reasoning, 0.0, 3.0);
    else if (path == "reasoning_latent.mode.top_p_reasoning") ok = dbl_k(next.top_p_reasoning, 0.0, 1.0);
    else if (path == "reasoning_latent.mode.min_steps") ok = int_k(next.min_steps, 1, 256);
    else if (path == "reasoning_latent.mode.max_depth") ok = int_k(next.max_depth, 1, 64);
    else if (path == "reasoning_latent.latent.latent_dim") ok = int_k(next.latent.latent_dim, 8, 16384);
    else if (path == "reasoning_latent.latent.num_recurrent_steps") ok = int_k(next.latent.num_recurrent_steps, 1, 256);
    else if (path == "reasoning_latent.latent.recurrent_state_dtype") {
        std::string e;
        std::string v = value.as_string(e);
        if (!e.empty()) {
            local_error = path + ": " + e;
            ok = false;
        } else if (v != "f32" && v != "f16" && v != "bf16") {
            local_error = path + ": expected f32|f16|bf16";
            ok = false;
        } else {
            next.latent.recurrent_state_dtype = v;
            ok = true;
        }
    }
    else if (path == "reasoning_latent.latent.reset_between_turns") ok = bool_k(next.latent.reset_between_turns);
    else if (path == "reasoning_latent.latent.ponder_loss_weight") ok = dbl_k(next.latent.ponder_loss_weight, 0.0, 10.0);
    else if (path == "reasoning_latent.latent.state_checkpoint") ok = bool_k(next.latent.state_checkpoint);
    else if (path == "reasoning_latent.verification.self_check") ok = bool_k(next.control.self_critique);
    else if (path == "reasoning_latent.verification.verification_samples") ok = int_k(next.control.branch_count, 1, 64);
    else if (path == "reasoning_latent.verification.min_confidence") ok = dbl_k(next.control.confidence_threshold, 0.0, 1.0);
    else if (path == "reasoning_latent.verification.contradiction_check") ok = bool_k(next.verification.consistency_check);
    else if (path == "reasoning_latent.verification.proof_required") ok = bool_k(next.verification.require_citations);
    else if (path == "reasoning_latent.verification.repair_attempts") ok = int_k(next.control.critique_rounds, 0, 16);
    else if (path == "reasoning_latent.traces.emit_traces") ok = bool_k(next.traces.emit_traces);
    else if (path == "reasoning_latent.traces.trace_level") ok = enum_k(next.traces.trace_level, parse_trace_level);
    else if (path == "reasoning_latent.traces.redact_traces") ok = bool_k(next.traces.redact_traces);
    else if (path == "reasoning_latent.traces.max_trace_bytes") ok = int_k(next.traces.max_trace_bytes, 1024, 104857600);
    else if (path == "reasoning_latent.traces.save_trace_dir") ok = str_k(next.traces.save_trace_dir);
    else if (path == "reasoning_latent.traces.structured_trace") ok = bool_k(next.traces.structured_trace);
    else if (path == "cot_modes.internal.mode") ok = enum_k(next.mode, parse_mode);
    else if (path == "cot_modes.internal.max_steps") ok = int_k(next.max_steps, 0, 1024);
    else if (path == "cot_modes.internal.min_steps") ok = int_k(next.min_steps, 0, 1024);
    else if (path == "cot_modes.internal.cache_enabled") ok = bool_k(next.cache_enabled);
    else if (path == "cot_modes.internal.distill_enabled") ok = bool_k(next.distill_enabled);
    else if (path == "cot_modes.internal.seed") {
        std::string e;
        int64_t v = value.as_int(e);
        if (!e.empty() || v < 0) {
            local_error = path + ": expected non-negative integer";
            ok = false;
        } else {
            next.seed = static_cast<uint64_t>(v);
            ok = true;
        }
    } else {
        error = "unknown knob: " + path;
        return false;
    }

    if (!ok) {
        if (path == "reasoning_latent.budget.enabled" || path == "cot_modes.internal.seed") {
            // local_error already set or default
        }
        error = local_error.empty() ? ("invalid value for " + path) : local_error;
        return false;
    }
    cfg = next;
    return true;
}

bool apply_knobs(CotConfig& config, const KnobMap& knobs, std::string& error) {
    CotConfig working = config;
    for (const auto& entry : knobs) {
        if (!apply_knob(working, entry.first, entry.second, error)) {
            return false;
        }
    }
    config = working;
    return true;
}

bool parse_knob_lines(std::string_view text, KnobMap& out, std::string& error) {
    KnobMap result;
    std::size_t pos = 0;
    while (pos <= text.size()) {
        std::size_t end = text.find('\n', pos);
        if (end == std::string_view::npos) {
            end = text.size();
        }
        std::string line(text.substr(pos, end - pos));
        pos = end + 1;
        std::string trimmed = trim_copy(line);
        if (trimmed.empty() || trimmed[0] == '#') {
            if (end == text.size()) break;
            continue;
        }
        std::size_t eq = trimmed.find('=');
        if (eq == std::string::npos) {
            error = "expected path=value: " + trimmed;
            return false;
        }
        std::string path = trim_copy(trimmed.substr(0, eq));
        std::string val = trim_copy(trimmed.substr(eq + 1));
        size_t comment = val.find(" #");
        if (comment != std::string::npos) {
            val = trim_copy(val.substr(0, comment));
        }
        if (path.empty()) {
            error = "empty knob path";
            return false;
        }
        if (val.size() >= 2 && val.front() == '"' && val.back() == '"') {
            val = val.substr(1, val.size() - 2);
        }
        result[path] = KnobValue::from_string(val);
        if (end == text.size()) break;
    }
    out = std::move(result);
    return true;
}

std::string knobs_to_text(const KnobMap& knobs) {
    std::ostringstream os;
    for (const auto& entry : knobs) {
        os << entry.first << "=";
        if (entry.second.type == KnobValue::Type::String) {
            os << '"' << entry.second.string_value << '"';
        } else {
            os << entry.second.to_text();
        }
        os << '\n';
    }
    return os.str();
}

uint32_t effective_token_budget(const CotConfig& cfg) {
    uint32_t budget = cfg.budget.max_reasoning_tokens;
    if (cfg.budget.context_tokens > 0) {
        double ratio = std::max(0.0, std::min(1.0, cfg.budget.token_budget_ratio));
        double shared = static_cast<double>(cfg.budget.context_tokens) * ratio;
        uint32_t shared_u = static_cast<uint32_t>(std::max(0.0, std::floor(shared)));
        if (shared_u < budget) {
            budget = shared_u;
        }
    }
    return budget;
}

}  // namespace qwan::reasoning::cot
