#pragma once

#include <cstdint>
#include <string>

namespace qwan::train::optim {

// Learning-rate schedules designed for short wall-clock training budgets
// (seconds to a few minutes on weak CPUs). All functions are pure and
// deterministic given the step index.
enum class ScheduleKind : uint32_t {
    Constant = 0,
    WarmupCosine = 1,       // linear warmup + cosine decay to min_lr
    WarmupLinear = 2,       // linear warmup + linear decay to min_lr
    OneCycle = 3,           // one-cycle triangular/cosine with momentum cycle
    WarmupInverseSqrt = 4,  // linear warmup + 1/sqrt(1 + t) decay
    WarmupPolynomial = 5,   // linear warmup + polynomial (1-t)^power decay
};

struct LRScheduleSpec {
    ScheduleKind kind = ScheduleKind::WarmupCosine;
    float peak_lr = 3.0e-4f;
    float min_lr = 0.0f;          // cosine/linear/polynomial floor
    float warmup_start_lr = 0.0f; // value approached at step 0 (for OneCycle ignored)
    uint64_t total_steps = 1000;  // decay horizon (>= 1)
    uint64_t warmup_steps = 0;    // explicit warmup length
    float warmup_ratio = 0.0f;    // used when warmup_steps == 0; fraction of total
    float power = 2.0f;           // WarmupPolynomial exponent (> 0)
    float inverse_sqrt_scale = 1.0f;  // WarmupInverseSqrt horizon scale (steps)
    // OneCycle settings (ignored by other kinds).
    float one_cycle_pct_start = 0.3f;
    float one_cycle_div_factor = 25.0f;        // peak / initial
    float one_cycle_final_div_factor = 1.0e4f; // initial / final
    bool one_cycle_momentum = false;           // if true, momentum_at() interpolates
    float one_cycle_base_momentum = 0.85f;
    float one_cycle_max_momentum = 0.95f;
    float one_cycle_min_momentum = 0.85f;
};

bool validate_lr_schedule_spec(const LRScheduleSpec& spec, std::string* error = nullptr);

// Converts a wall-clock budget into a step budget. Returns 0 if inputs make an
// estimate impossible (seconds <= 0 or steps_per_second <= 0).
uint64_t steps_for_seconds(double seconds, double steps_per_second, uint64_t min_steps = 1,
                           uint64_t max_steps = 100000000ULL);

class SecondsBudgetSchedule {
public:
    explicit SecondsBudgetSchedule(LRScheduleSpec spec = LRScheduleSpec{});

    const LRScheduleSpec& spec() const { return spec_; }
    void set_spec(const LRScheduleSpec& spec);
    void set_peak_lr(float lr);

    // Derives total_steps from wall-clock budget and clamps to [min_steps,max_steps].
    bool configure_time_budget(double seconds, double steps_per_second,
                               uint64_t min_steps = 1,
                               uint64_t max_steps = 100000000ULL);

    // Adjusts total_steps after observing progress so a cosine/linear decay
    // still finishes at the deadline. Keeps at least one remaining step.
    bool replan_remaining_time(uint64_t current_step, double remaining_seconds,
                               double steps_per_second);

    uint64_t effective_warmup_steps() const;
    uint64_t total_steps() const { return spec_.total_steps; }

    // `step` is the 0-based optimizer step index (completed updates). Warmup
    // ramps from warmup_start_lr (or one-cycle initial lr) so the first update
    // is non-zero and reaches peak_lr at the end of warmup.
    float lr_at(uint64_t step) const;
    float operator()(uint64_t step) const { return lr_at(step); }

    // Momentum/beta1 schedule. For non-OneCycle or when momentum cycling is
    // disabled this returns spec.one_cycle_base_momentum (useful as beta1).
    float momentum_at(uint64_t step) const;

    // Convenience: maps elapsed wall-clock seconds to an optimizer step using
    // steps_per_second and evaluates lr_at. Clamps to total_steps.
    uint64_t step_for_elapsed(double elapsed_seconds, double steps_per_second) const;
    float lr_at_elapsed(double elapsed_seconds, double steps_per_second) const;
    double estimated_total_seconds(double steps_per_second) const;

    // Progress in [0, 1] over the full schedule.
    double progress_at(uint64_t step) const;

private:
    LRScheduleSpec spec_;
    double progress_clamp(double p) const;
};

}  // namespace qwan::train::optim
