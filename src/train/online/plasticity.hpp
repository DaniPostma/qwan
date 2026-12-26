#pragma once

#include "codec.hpp"
#include "online_types.hpp"

#include <cstdint>
#include <string>
#include <vector>

namespace qwan::train::online {

struct PlasticityFeedback {
    double loss = 0.0;
    bool has_loss = true;
    bool drift = false;
    bool conflict = false;
    bool lora_active = false;
    double ewc_penalty = 0.0;
};

struct PlasticityState {
    double lr_factor = 1.0;
    double loss_ema = 0.0;
    bool has_loss_ema = false;
    double last_loss = 0.0;
    double last_base_lr = 0.0;
    double last_lr = 0.0;
    double last_ewc_penalty = 0.0;
    uint64_t steps = 0;
    uint64_t drift_events = 0;
    uint64_t conflict_events = 0;
    uint64_t rollbacks = 0;
};

// Learning-rate and plasticity policy layered on top of LRScheduler. The base
// schedule supplies the nominal learning rate; a multiplicative plasticity
// factor (bounded by [min_lr_factor, max_lr_factor]) adapts it online:
//   * drift            -> boost plasticity (faster adaptation to new data)
//   * conflict         -> damp (stability against opposing tasks)
//   * loss spike       -> damp (overfitting/instability guard)
//   * loss improvement -> small boost (underfitting signal)
//   * every step       -> exponential return of the factor toward 1.0
// Rollbacks restore a small boost so adaptation can recover after reverting.
class PlasticityController {
public:
    PlasticityController(PlasticityConfig config = PlasticityConfig{},
                         LRScheduleConfig schedule = LRScheduleConfig{},
                         uint64_t initial_step = 0);

    const PlasticityConfig& config() const { return cfg_; }
    void set_config(const PlasticityConfig& cfg) { cfg_ = cfg; }
    const LRScheduleConfig& schedule() const { return sched_.config(); }
    void set_schedule(const LRScheduleConfig& cfg) { sched_.set_config(cfg); }

    void reset(uint64_t step = 0);

    float base_lr(uint64_t step) const;
    float current_lr(uint64_t step) const;
    float lr_factor() const { return state_.lr_factor; }

    // Applies feedback after an optimizer step to update the factor used for
    // subsequent steps. Increments the internal step counter.
    void update(const PlasticityFeedback& feedback, uint64_t step);
    void on_rollback(uint64_t step);
    void on_drift(uint64_t step);
    void on_conflict(uint64_t step);

    // Normalized plasticity score in [0, 1] (0 = most conservative factor,
    // 1 = most plastic). Returns 1 when adaptation is disabled or bounds are
    // degenerate.
    double plasticity_score() const;
    const PlasticityState& state() const { return state_; }
    uint64_t steps() const { return state_.steps; }

    void write(ByteWriter& out) const;
    bool read(ByteReader& in);
    std::vector<uint8_t> serialize() const;
    bool deserialize(const std::vector<uint8_t>& bytes, std::string* error = nullptr);

private:
    PlasticityConfig cfg_;
    LRScheduler sched_;
    PlasticityState state_;

    void clamp_factor();
    void write_schedule(ByteWriter& out, const LRScheduleConfig& cfg) const;
    bool read_schedule(ByteReader& in, LRScheduleConfig& cfg) const;
};

}  // namespace qwan::train::online
