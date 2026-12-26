#include "budget.hpp"

#include <algorithm>
#include <chrono>
#include <cmath>

namespace qwan::reasoning::cot {

BudgetLimits BudgetLimits::from_config(const CotConfig& cfg) {
    BudgetLimits limits;
    limits.enabled = cfg.budget.enabled;
    limits.min_steps = cfg.enforce_min_steps ? cfg.min_steps : 0;
    limits.max_steps = cfg.max_steps;
    if (cfg.prompting.max_steps > 0 &&
        (limits.max_steps == 0 || cfg.prompting.max_steps < limits.max_steps)) {
        limits.max_steps = cfg.prompting.max_steps;
    }
    limits.max_tokens = cfg.budget.enabled ? effective_token_budget(cfg) : 0;
    limits.max_chars = cfg.formats.max_chars;
    limits.max_depth = cfg.max_depth;
    uint64_t time_limit = 0;
    if (cfg.prompting.time_limit_ms > 0) {
        time_limit = cfg.prompting.time_limit_ms;
    }
    if (cfg.budget.enabled && cfg.budget.time_budget_ms > 0) {
        if (time_limit == 0 || cfg.budget.time_budget_ms < time_limit) {
            time_limit = cfg.budget.time_budget_ms;
        }
    }
    limits.max_time_ms = time_limit;
    limits.early_stop = cfg.control.early_stop &&
                        (!cfg.budget.enabled || cfg.budget.early_stop);
    limits.convergence_confidence = cfg.control.convergence_confidence;
    limits.convergence_epsilon = cfg.control.convergence_epsilon;
    limits.convergence_patience = std::max(1U, cfg.control.convergence_patience);
    limits.max_repetition_ratio = cfg.safety.max_repetition_ratio;
    limits.enforce_budget = cfg.budget.enabled;
    return limits;
}

BudgetTracker::BudgetTracker() : clock_(&BudgetTracker::steady_now_ms) {}

BudgetTracker::BudgetTracker(const BudgetLimits& limits, ClockFn clock)
    : limits_(limits), clock_(clock ? std::move(clock) : ClockFn(&BudgetTracker::steady_now_ms)) {}

uint64_t BudgetTracker::steady_now_ms() {
    using namespace std::chrono;
    return static_cast<uint64_t>(
        duration_cast<milliseconds>(steady_clock::now().time_since_epoch()).count());
}

void BudgetTracker::reset() {
    usage_ = BudgetUsage{};
    stop_reason_ = StopReason::None;
    last_content_hash_ = 0;
    has_last_hash_ = false;
    started_ = false;
    start_ms_ = 0;
}

void BudgetTracker::reset(const BudgetLimits& limits, ClockFn clock) {
    limits_ = limits;
    if (clock) {
        clock_ = std::move(clock);
    }
    reset();
}

void BudgetTracker::start() {
    if (!clock_) {
        clock_ = &BudgetTracker::steady_now_ms;
    }
    start_ms_ = clock_();
    started_ = true;
}

uint64_t BudgetTracker::elapsed_ms() const {
    if (!started_ || !clock_) {
        return usage_.elapsed_ms;
    }
    uint64_t now = clock_();
    return now >= start_ms_ ? now - start_ms_ : 0;
}

void BudgetTracker::set_clock(ClockFn clock) {
    clock_ = clock ? std::move(clock) : ClockFn(&BudgetTracker::steady_now_ms);
}

void BudgetTracker::request_stop(StopReason reason) {
    if (stop_reason_ == StopReason::None || reason == StopReason::Cancelled) {
        stop_reason_ = reason;
    }
}

void BudgetTracker::mark_complete() {
    stop_reason_ = StopReason::Completed;
}

uint32_t BudgetTracker::remaining_steps() const {
    if (limits_.max_steps == 0) {
        return 0;
    }
    return usage_.steps >= limits_.max_steps ? 0 : limits_.max_steps - usage_.steps;
}

uint32_t BudgetTracker::remaining_tokens() const {
    if (limits_.max_tokens == 0) {
        return 0;
    }
    return usage_.tokens >= limits_.max_tokens ? 0 : limits_.max_tokens - usage_.tokens;
}

uint32_t BudgetTracker::remaining_chars() const {
    if (limits_.max_chars == 0) {
        return 0;
    }
    return usage_.chars >= limits_.max_chars ? 0 : limits_.max_chars - usage_.chars;
}

BudgetCheck BudgetTracker::check(uint32_t depth) const {
    BudgetCheck out;
    uint32_t bucket_steps = remaining_steps();
    out.remaining_steps = bucket_steps;
    out.remaining_tokens = remaining_tokens();
    out.remaining_chars = remaining_chars();
    if (limits_.max_time_ms > 0) {
        uint64_t elapsed = elapsed_ms();
        out.remaining_ms = elapsed >= limits_.max_time_ms ? 0 : limits_.max_time_ms - elapsed;
    }
    if (stop_reason_ != StopReason::None) {
        out.allowed = false;
        out.reason = stop_reason_;
        return out;
    }
    if (limits_.enforce_budget && limits_.max_time_ms > 0 &&
        elapsed_ms() >= limits_.max_time_ms) {
        out.allowed = false;
        out.reason = StopReason::TimeLimit;
        return out;
    }
    if (limits_.enabled && limits_.max_steps > 0 && usage_.steps >= limits_.max_steps) {
        out.allowed = false;
        out.reason = StopReason::MaxSteps;
        return out;
    }
    if (limits_.enabled && limits_.max_tokens > 0 && usage_.tokens >= limits_.max_tokens) {
        out.allowed = false;
        out.reason = StopReason::MaxTokens;
        return out;
    }
    if (limits_.max_chars > 0 && usage_.chars >= limits_.max_chars) {
        out.allowed = false;
        out.reason = StopReason::MaxChars;
        return out;
    }
    if (limits_.max_depth > 0 && depth >= limits_.max_depth) {
        out.allowed = false;
        out.reason = StopReason::MaxDepth;
        return out;
    }
    return out;
}

BudgetCheck BudgetTracker::record_step(const StepMeasurement& m) {
    ++usage_.steps;
    usage_.tokens += m.tokens;
    usage_.chars += m.chars;
    usage_.elapsed_ms = elapsed_ms();
    double conf = std::isfinite(m.confidence) ? m.confidence : 0.0;
    if (conf < 0.0) conf = 0.0;
    if (conf > 1.0) conf = 1.0;

    bool stable = false;
    if (has_last_hash_) {
        double delta = std::fabs(conf - usage_.last_confidence);
        stable = (m.content_hash != 0 && m.content_hash == last_content_hash_) ||
                 (delta <= limits_.convergence_epsilon &&
                  conf >= limits_.convergence_confidence);
    }
    if (stable) {
        ++usage_.stable_steps;
    } else {
        usage_.stable_steps = 0;
    }
    last_content_hash_ = m.content_hash;
    has_last_hash_ = m.content_hash != 0;
    usage_.last_confidence = conf;
    if (conf > usage_.best_confidence) {
        usage_.best_confidence = conf;
    }
    if (m.repeated_ratio > usage_.max_repeated_ratio) {
        usage_.max_repeated_ratio = m.repeated_ratio;
    }
    usage_.elapsed_ms = elapsed_ms();

    BudgetCheck out;
    if (limits_.early_stop && limits_.enabled && usage_.steps >= limits_.min_steps &&
        usage_.stable_steps >= limits_.convergence_patience &&
        conf >= limits_.convergence_confidence) {
        stop_reason_ = StopReason::Converged;
        out.allowed = false;
        out.reason = stop_reason_;
        return out;
    }
    if (m.repeated_ratio > 0.0 && limits_.max_repetition_ratio > 0.0 &&
        m.repeated_ratio > limits_.max_repetition_ratio) {
        stop_reason_ = StopReason::RepeatedOutput;
        out.allowed = false;
        out.reason = stop_reason_;
        return out;
    }
    if (limits_.enabled && limits_.max_steps > 0 && usage_.steps >= limits_.max_steps) {
        stop_reason_ = StopReason::MaxSteps;
        out.allowed = false;
        out.reason = stop_reason_;
        return out;
    }
    if (limits_.enabled && limits_.max_tokens > 0 && usage_.tokens >= limits_.max_tokens) {
        stop_reason_ = StopReason::MaxTokens;
        out.allowed = false;
        out.reason = stop_reason_;
        return out;
    }
    if (limits_.max_chars > 0 && usage_.chars >= limits_.max_chars) {
        stop_reason_ = StopReason::MaxChars;
        out.allowed = false;
        out.reason = stop_reason_;
        return out;
    }
    if (limits_.enforce_budget && limits_.max_time_ms > 0 &&
        elapsed_ms() >= limits_.max_time_ms) {
        stop_reason_ = StopReason::TimeLimit;
        out.allowed = false;
        out.reason = stop_reason_;
        return out;
    }
    if (limits_.max_depth > 0 && m.depth >= limits_.max_depth) {
        stop_reason_ = StopReason::MaxDepth;
        out.allowed = false;
        out.reason = stop_reason_;
        return out;
    }
    out.allowed = true;
    out.remaining_steps = remaining_steps();
    out.remaining_tokens = remaining_tokens();
    out.remaining_chars = remaining_chars();
    if (limits_.max_time_ms > 0) {
        uint64_t elapsed = elapsed_ms();
        out.remaining_ms = elapsed >= limits_.max_time_ms ? 0 : limits_.max_time_ms - elapsed;
    }
    return out;
}

void BudgetTracker::rollback_step(const StepMeasurement& m) {
    if (usage_.steps > 0) --usage_.steps;
    usage_.tokens = usage_.tokens >= m.tokens ? usage_.tokens - m.tokens : 0;
    usage_.chars = usage_.chars >= m.chars ? usage_.chars - m.chars : 0;
    has_last_hash_ = false;
    last_content_hash_ = 0;
    usage_.stable_steps = 0;
    if (stop_reason_ == StopReason::Converged || stop_reason_ == StopReason::RepeatedOutput ||
        stop_reason_ == StopReason::MaxSteps || stop_reason_ == StopReason::MaxTokens ||
        stop_reason_ == StopReason::MaxChars || stop_reason_ == StopReason::TimeLimit ||
        stop_reason_ == StopReason::MaxDepth) {
        stop_reason_ = StopReason::None;
    }
}

}  // namespace qwan::reasoning::cot
