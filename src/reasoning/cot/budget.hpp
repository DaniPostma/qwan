// Reasoning budget accounting and deterministic early-stop policy.
#pragma once

#include "config.hpp"
#include "types.hpp"

#include <cstdint>
#include <functional>
#include <string>

namespace qwan::reasoning::cot {

struct BudgetLimits {
    bool enabled = true;
    uint32_t min_steps = 0;
    uint32_t max_steps = 12;          // 0 = unlimited
    uint32_t max_tokens = 2048;       // 0 = unlimited
    uint32_t max_chars = 16384;       // 0 = unlimited
    uint32_t max_depth = 4;           // 0 = unlimited
    uint64_t max_time_ms = 30000;     // 0 = unlimited
    bool early_stop = true;
    double convergence_confidence = 0.85;
    double convergence_epsilon = 0.015;
    uint32_t convergence_patience = 2;
    double max_repetition_ratio = 0.4;
    bool enforce_budget = true;

    static BudgetLimits from_config(const CotConfig& config);
};

struct BudgetUsage {
    uint32_t steps = 0;
    uint32_t tokens = 0;
    uint32_t chars = 0;
    uint64_t elapsed_ms = 0;
    double last_confidence = 0.0;
    double best_confidence = 0.0;
    uint32_t stable_steps = 0;
    double max_repeated_ratio = 0.0;
};

struct BudgetCheck {
    bool allowed = true;
    StopReason reason = StopReason::None;
    uint32_t remaining_steps = 0;
    uint32_t remaining_tokens = 0;
    uint32_t remaining_chars = 0;
    uint64_t remaining_ms = 0;
};

struct StepMeasurement {
    uint32_t tokens = 0;
    uint32_t chars = 0;
    uint32_t depth = 0;
    double confidence = 0.0;
    uint64_t content_hash = 0;
    double repeated_ratio = 0.0;
};

class BudgetTracker {
public:
    using ClockFn = std::function<uint64_t()>;

    BudgetTracker();
    explicit BudgetTracker(const BudgetLimits& limits,
                           ClockFn clock = ClockFn());

    static uint64_t steady_now_ms();

    void reset();
    void reset(const BudgetLimits& limits, ClockFn clock = ClockFn());
    void start();
    void set_clock(ClockFn clock);
    const BudgetLimits& limits() const { return limits_; }
    const BudgetUsage& usage() const { return usage_; }
    uint64_t elapsed_ms() const;
    StopReason stop_reason() const { return stop_reason_; }
    bool stopped() const { return stop_reason_ != StopReason::None; }
    void request_stop(StopReason reason);
    void mark_complete();
    void clear_stop() { stop_reason_ = StopReason::None; }

    // Checks whether another step may be admitted at `depth`.
    BudgetCheck check(uint32_t depth = 0) const;
    // Records an admitted step and updates early-stop state.
    BudgetCheck record_step(const StepMeasurement& measurement);
    // Rewinds the last recorded step when a provider declines a step after the
    // budget was charged by the caller.
    void rollback_step(const StepMeasurement& measurement);

    uint32_t remaining_steps() const;
    uint32_t remaining_tokens() const;
    uint32_t remaining_chars() const;

private:
    BudgetLimits limits_;
    BudgetUsage usage_;
    BudgetTracker::ClockFn clock_;
    uint64_t start_ms_ = 0;
    bool started_ = false;
    StopReason stop_reason_ = StopReason::None;
    uint64_t last_content_hash_ = 0;
    bool has_last_hash_ = false;
};

}  // namespace qwan::reasoning::cot
