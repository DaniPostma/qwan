#include "types.hpp"

#include <algorithm>
#include <cmath>
#include <iomanip>
#include <limits>
#include <sstream>

namespace qwan::train::distill {

namespace {

uint64_t sat_add(uint64_t a, uint64_t b) {
    if (a > std::numeric_limits<uint64_t>::max() - b) {
        return std::numeric_limits<uint64_t>::max();
    }
    return a + b;
}

uint64_t sat_mul(uint64_t a, uint64_t b) {
    if (a != 0 && b > std::numeric_limits<uint64_t>::max() / a) {
        return std::numeric_limits<uint64_t>::max();
    }
    return a * b;
}

bool finite_ge(float v, float bound) { return std::isfinite(v) && v >= bound; }

}  // namespace

bool validate_distillation_config(const DistillationConfig& cfg, std::string* error) {
    auto fail = [&](const char* msg) {
        if (error) *error = msg;
        return false;
    };
    if (!std::isfinite(cfg.temperature) || cfg.temperature <= 0.0f) {
        return fail("temperature must be finite and > 0");
    }
    if (!std::isfinite(cfg.kd_weight) || cfg.kd_weight < 0.0f) {
        return fail("kd_weight must be finite and >= 0");
    }
    if (!std::isfinite(cfg.hard_weight) || cfg.hard_weight < 0.0f) {
        return fail("hard_weight must be finite and >= 0");
    }
    if (!std::isfinite(cfg.attention_weight) || cfg.attention_weight < 0.0f) {
        return fail("attention_weight must be finite and >= 0");
    }
    if (!std::isfinite(cfg.feature_weight) || cfg.feature_weight < 0.0f) {
        return fail("feature_weight must be finite and >= 0");
    }
    if (cfg.kd_weight == 0.0f && cfg.hard_weight == 0.0f &&
        cfg.attention_weight == 0.0f && cfg.feature_weight == 0.0f) {
        return fail("at least one loss weight must be positive");
    }
    if (!finite_ge(cfg.sparse_prob_threshold, 0.0f) || cfg.sparse_prob_threshold > 1.0f) {
        return fail("sparse_prob_threshold must be in [0, 1]");
    }
    if (!std::isfinite(cfg.sparse_keep_ratio) || cfg.sparse_keep_ratio < 0.0f ||
        cfg.sparse_keep_ratio > 1.0f) {
        return fail("sparse_keep_ratio must be in [0, 1]");
    }
    if (!std::isfinite(cfg.moe_aux_weight) || cfg.moe_aux_weight < 0.0f) {
        return fail("moe_aux_weight must be finite and >= 0");
    }
    if (cfg.hint_decay_start > 0 && cfg.hint_decay_steps == 0) {
        return fail("hint_decay_steps must be > 0 when hint_decay_start > 0");
    }
    return true;
}

LayerMapping LayerMapping::uniform(const std::string& teacher_prefix,
                                  uint32_t teacher_layers,
                                  const std::string& student_prefix,
                                  uint32_t student_layers) {
    LayerMapping mapping;
    if (teacher_layers == 0 || student_layers == 0) {
        return mapping;
    }
    mapping.entries.reserve(student_layers);
    for (uint32_t s = 0; s < student_layers; ++s) {
        uint32_t t = static_cast<uint32_t>(
            (static_cast<uint64_t>(s) * teacher_layers) / student_layers);
        LayerMapEntry e;
        e.teacher = teacher_prefix + std::to_string(t);
        e.student = student_prefix + std::to_string(s);
        mapping.entries.push_back(std::move(e));
    }
    return mapping;
}

bool validate_budget_config(const BudgetConfig& cfg, std::string* error) {
    // All fields use 0 as unlimited; no combination is internally invalid.
    (void)cfg;
    if (error) error->clear();
    return true;
}

bool BudgetTracker::can_consume(uint64_t tokens, uint64_t samples, uint64_t flops,
                                uint64_t trace_bytes, uint64_t steps) const {
    if (config_.max_tokens > 0 && sat_add(tokens_, tokens) > config_.max_tokens) return false;
    if (config_.max_samples > 0 && sat_add(samples_, samples) > config_.max_samples) return false;
    if (config_.max_flops > 0 && sat_add(flops_, flops) > config_.max_flops) return false;
    if (config_.max_trace_bytes > 0 &&
        sat_add(trace_bytes_, trace_bytes) > config_.max_trace_bytes) {
        return false;
    }
    if (config_.max_steps > 0 && sat_add(steps_, steps) > config_.max_steps) return false;
    return true;
}

bool BudgetTracker::consume(uint64_t tokens, uint64_t samples, uint64_t flops,
                            uint64_t trace_bytes, uint64_t steps) {
    if (!can_consume(tokens, samples, flops, trace_bytes, steps)) {
        return false;
    }
    tokens_ = sat_add(tokens_, tokens);
    samples_ = sat_add(samples_, samples);
    flops_ = sat_add(flops_, flops);
    trace_bytes_ = sat_add(trace_bytes_, trace_bytes);
    steps_ = sat_add(steps_, steps);
    return true;
}

void BudgetTracker::reset() {
    tokens_ = 0;
    samples_ = 0;
    steps_ = 0;
    flops_ = 0;
    trace_bytes_ = 0;
}

bool BudgetTracker::exhausted() const {
    // Exhausted means no further positive unit of any bounded resource fits.
    if (config_.max_tokens > 0 && tokens_ >= config_.max_tokens) return true;
    if (config_.max_samples > 0 && samples_ >= config_.max_samples) return true;
    if (config_.max_flops > 0 && flops_ >= config_.max_flops) return true;
    if (config_.max_trace_bytes > 0 && trace_bytes_ >= config_.max_trace_bytes) return true;
    if (config_.max_steps > 0 && steps_ >= config_.max_steps) return true;
    return false;
}

BudgetSnapshot BudgetTracker::snapshot() const {
    BudgetSnapshot s;
    s.tokens = tokens_;
    s.samples = samples_;
    s.steps = steps_;
    s.flops = flops_;
    s.trace_bytes = trace_bytes_;
    s.remaining_tokens = config_.max_tokens > tokens_ ? config_.max_tokens - tokens_ : 0;
    s.remaining_samples = config_.max_samples > samples_ ? config_.max_samples - samples_ : 0;
    s.remaining_steps = config_.max_steps > steps_ ? config_.max_steps - steps_ : 0;
    s.remaining_flops = config_.max_flops > flops_ ? config_.max_flops - flops_ : 0;
    s.remaining_trace_bytes =
        config_.max_trace_bytes > trace_bytes_ ? config_.max_trace_bytes - trace_bytes_ : 0;
    s.exhausted = exhausted();
    return s;
}

uint64_t estimate_distill_flops(uint64_t active_params, uint64_t tokens,
                                uint64_t vocab, bool attention_hints,
                                bool feature_hints) {
    uint64_t flops = sat_mul(sat_mul(active_params, tokens), 6);
    flops = sat_add(flops, sat_mul(sat_mul(vocab, tokens), 4));
    if (attention_hints) {
        flops = sat_add(flops, sat_mul(tokens, 16));
    }
    if (feature_hints) {
        flops = sat_add(flops, sat_mul(tokens, 8));
    }
    return flops;
}

std::string json_escape(const std::string& in) {
    std::string out;
    out.reserve(in.size() + 8);
    for (unsigned char c : in) {
        switch (c) {
            case '"': out += "\\\""; break;
            case '\\': out += "\\\\"; break;
            case '\b': out += "\\b"; break;
            case '\f': out += "\\f"; break;
            case '\n': out += "\\n"; break;
            case '\r': out += "\\r"; break;
            case '\t': out += "\\t"; break;
            default:
                if (c < 0x20) {
                    static const char* hex = "0123456789abcdef";
                    out += "\\u00";
                    out += hex[(c >> 4) & 0xF];
                    out += hex[c & 0xF];
                } else {
                    out += static_cast<char>(c);
                }
                break;
        }
    }
    return out;
}

std::string format_double(double v, int precision) {
    if (!std::isfinite(v)) {
        return "null";
    }
    std::ostringstream oss;
    oss << std::setprecision(precision) << v;
    std::string s = oss.str();
    if (s.find('.') == std::string::npos && s.find('e') == std::string::npos &&
        s.find('E') == std::string::npos) {
        s += ".0";
    }
    return s;
}

}  // namespace qwan::train::distill
