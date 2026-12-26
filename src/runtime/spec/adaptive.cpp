#include "adaptive.hpp"

#include <algorithm>
#include <cmath>

namespace qwan {
namespace runtime {
namespace spec {

AdaptiveDraftLengthController::AdaptiveDraftLengthController(
    AdaptiveDraftConfig config)
    : config_(config) {
    if (config_.max_tokens < config_.min_tokens) {
        config_.max_tokens = config_.min_tokens;
    }
    if (!std::isfinite(config_.target_acceptance)) {
        config_.target_acceptance = 0.7;
    }
    config_.target_acceptance =
        std::max(0.0, std::min(1.0, config_.target_acceptance));
    if (!std::isfinite(config_.ema_alpha) || config_.ema_alpha <= 0.0) {
        config_.ema_alpha = 0.2;
    }
    if (config_.ema_alpha > 1.0) config_.ema_alpha = 1.0;
    if (!std::isfinite(config_.decrease_threshold) ||
        config_.decrease_threshold < 0.0) {
        config_.decrease_threshold = 0.0;
    }
    if (!std::isfinite(config_.increase_step) ||
        config_.increase_step < 0.0) {
        config_.increase_step = 0.0;
    }
    if (!std::isfinite(config_.decrease_step) ||
        config_.decrease_step < 0.0) {
        config_.decrease_step = 0.0;
    }
    current_ = std::max(config_.min_tokens,
                        std::min(config_.max_tokens,
                                 config_.initial_tokens));
    ema_ = 0.0;
    passes_ = 0;
    last_change_pass_ = 0;
    has_ema_ = false;
}

void AdaptiveDraftLengthController::observe(
    const VerificationOutcome& outcome) {
    if (outcome.proposed_draft_tokens == 0) return;
    double rate = static_cast<double>(outcome.accepted_draft_tokens) /
                  static_cast<double>(outcome.proposed_draft_tokens);
    observe_rate(rate, outcome.proposed_draft_tokens);
}

void AdaptiveDraftLengthController::observe_rate(double acceptance_rate,
                                                 uint32_t proposed_tokens) {
    if (proposed_tokens == 0) return;
    if (!std::isfinite(acceptance_rate)) acceptance_rate = 0.0;
    acceptance_rate = std::max(0.0, std::min(1.0, acceptance_rate));
    if (!has_ema_) {
        ema_ = acceptance_rate;
        has_ema_ = true;
    } else {
        ema_ = config_.ema_alpha * acceptance_rate +
               (1.0 - config_.ema_alpha) * ema_;
    }
    ++passes_;
    if (passes_ <= config_.warmup_passes) return;
    if (passes_ - last_change_pass_ <
        config_.min_passes_between_changes) {
        return;
    }
    if (ema_ >= config_.target_acceptance) {
        int step = static_cast<int>(std::lround(config_.increase_step));
        if (step < 1) step = 1;
        if (current_ < config_.max_tokens) {
            change_by(step);
        }
    } else if (ema_ <
               config_.target_acceptance - config_.decrease_threshold) {
        int step = static_cast<int>(std::lround(config_.decrease_step));
        if (step < 1) step = 1;
        if (current_ > config_.min_tokens) {
            change_by(-step);
        }
    }
}

void AdaptiveDraftLengthController::observe_error() {
    ++passes_;
    int step = static_cast<int>(std::lround(config_.decrease_step));
    if (step < 1) step = 1;
    if (current_ > config_.min_tokens) {
        change_by(-step);
    }
}

void AdaptiveDraftLengthController::change_by(int delta) {
    int64_t next = static_cast<int64_t>(current_) + delta;
    if (next < static_cast<int64_t>(config_.min_tokens)) {
        next = config_.min_tokens;
    }
    if (next > static_cast<int64_t>(config_.max_tokens)) {
        next = config_.max_tokens;
    }
    uint32_t new_length = static_cast<uint32_t>(next);
    if (new_length != current_) {
        current_ = new_length;
        last_change_pass_ = passes_;
    }
}

void AdaptiveDraftLengthController::set_length(uint32_t length) {
    current_ = std::max(config_.min_tokens,
                        std::min(config_.max_tokens, length));
}

void AdaptiveDraftLengthController::reset() {
    current_ = std::max(config_.min_tokens,
                        std::min(config_.max_tokens,
                                 config_.initial_tokens));
    ema_ = 0.0;
    passes_ = 0;
    last_change_pass_ = 0;
    has_ema_ = false;
}

}  // namespace spec
}  // namespace runtime
}  // namespace qwan
