#pragma once

#include <cstdint>
#include <string>

namespace qwan::train {

enum class LRScheduleType : uint32_t {
    Constant = 0,
    LinearWarmupDecay = 1,
    Cosine = 2,
    CosineWarmRestarts = 3,
    StepDecay = 4,
    InverseSqrt = 5,
};

struct LRScheduleConfig {
    LRScheduleType type = LRScheduleType::Constant;
    float base_lr = 3.0e-4f;
    float min_lr = 0.0f;
    uint64_t warmup_steps = 0;
    uint64_t total_steps = 1000;  // decay horizon for linear/cosine
    uint64_t decay_steps = 0;     // interval for step decay
    float decay_rate = 0.5f;      // multiplicative gamma per interval
    float power = 0.5f;           // inverse-power exponent (0.5 = inverse sqrt)
    float restart_period = 100.0f;  // first cycle length in steps
    float restart_mult = 2.0f;      // cycle length multiplier (>= 1)
    float cycle_min_lr = 0.0f;      // trough of warm-restart cosine cycles
};

bool validate_lr_schedule(const LRScheduleConfig& cfg, std::string* error = nullptr);

// Pure, deterministic learning-rate function. `step` is the 0-based optimizer
// step index (the number of completed optimizer updates). During warmup the
// value ramps linearly as base_lr * (step + 1) / warmup_steps so the first
// update is non-zero and the value reaches base_lr at step = warmup_steps - 1.
class LRScheduler {
public:
    explicit LRScheduler(LRScheduleConfig config = LRScheduleConfig{});

    const LRScheduleConfig& config() const { return cfg_; }
    void set_config(const LRScheduleConfig& cfg);

    bool valid(std::string* error = nullptr) const;

    // Throws std::invalid_argument if the configuration is invalid.
    float value_at(uint64_t step) const;
    float operator()(uint64_t step) const { return value_at(step); }

private:
    LRScheduleConfig cfg_;
};

}  // namespace qwan::train
