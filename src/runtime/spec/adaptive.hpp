// Adaptive draft-length controller driven by observed acceptance rates.
#pragma once

#include "verification.hpp"

#include <cstdint>

namespace qwan {
namespace runtime {
namespace spec {

struct AdaptiveDraftConfig {
    uint32_t min_tokens = 1;
    uint32_t max_tokens = 8;
    uint32_t initial_tokens = 4;
    double target_acceptance = 0.7;
    double ema_alpha = 0.2;
    double decrease_threshold = 0.1;
    double increase_step = 1.0;
    double decrease_step = 1.0;
    uint32_t warmup_passes = 2;
    uint32_t min_passes_between_changes = 1;
};

class AdaptiveDraftLengthController {
public:
    explicit AdaptiveDraftLengthController(
        AdaptiveDraftConfig config = AdaptiveDraftConfig());

    void observe(const VerificationOutcome& outcome);
    void observe_rate(double acceptance_rate, uint32_t proposed_tokens);
    void observe_error();

    uint32_t current_length() const { return current_; }
    void set_length(uint32_t length);
    void reset();

    double ema_acceptance() const { return ema_; }
    uint64_t passes() const { return passes_; }
    const AdaptiveDraftConfig& config() const { return config_; }

private:
    void change_by(int delta);

    AdaptiveDraftConfig config_;
    uint32_t current_ = 1;
    double ema_ = 0.0;
    uint64_t passes_ = 0;
    uint64_t last_change_pass_ = 0;
    bool has_ema_ = false;
};

}  // namespace spec
}  // namespace runtime
}  // namespace qwan
