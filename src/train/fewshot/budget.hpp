#pragma once

#include <cstdint>
#include <string>

namespace qwan::train::fewshot {

// Resource limits for a few-shot run. A value of 0 means "unlimited" for every
// counter except compute_units (also 0 = unlimited). Limits are compared with
// <= against cumulative usage.
struct BudgetLimits {
    uint64_t max_episodes = 0;
    uint64_t max_examples = 0;
    uint64_t max_context_tokens = 0;
    uint64_t max_forward_calls = 0;
    uint64_t max_backward_calls = 0;
    uint64_t max_gradient_steps = 0;
    uint64_t max_parameter_updates = 0;
    double max_compute_units = 0.0;
};

// Cumulative resource consumption. Compute units are an abstract, host-
// independent count (for example multiply-adds); no wall-clock timing enters
// this struct so repeated runs with the same inputs compare equal.
struct BudgetUsage {
    uint64_t episodes = 0;
    uint64_t examples = 0;
    uint64_t context_tokens = 0;
    uint64_t forward_calls = 0;
    uint64_t backward_calls = 0;
    uint64_t gradient_steps = 0;
    uint64_t parameter_updates = 0;
    double compute_units = 0.0;
};

bool validate_budget_limits(const BudgetLimits& limits, std::string* error = nullptr);

// Returns true if `usage` stays within `limits` for every configured limit.
bool within_budget(const BudgetLimits& limits, const BudgetUsage& usage);

// Deterministic resource accountant shared by episode builders, prototype
// evaluation, one-shot adapters, the MAML-style meta loop and evaluation
// planning. Charging operations are atomic: either the full delta is recorded
// or none of it is and `false` is returned with an error message.
class BudgetTracker {
public:
    BudgetTracker() = default;
    explicit BudgetTracker(BudgetLimits limits);

    const BudgetLimits& limits() const { return limits_; }
    const BudgetUsage& usage() const { return usage_; }
    void set_limits(const BudgetLimits& limits);
    void reset();

    bool charge_episode(uint64_t count = 1, std::string* error = nullptr);
    bool charge_examples(uint64_t count, std::string* error = nullptr);
    bool charge_context_tokens(uint64_t count, std::string* error = nullptr);
    bool charge_forward(uint64_t count = 1, std::string* error = nullptr);
    bool charge_backward(uint64_t count = 1, std::string* error = nullptr);
    bool charge_gradient_step(uint64_t count = 1, std::string* error = nullptr);
    bool charge_parameter_updates(uint64_t count = 1, std::string* error = nullptr);
    bool charge_compute(double units, std::string* error = nullptr);

    // Charges an episode together with its support+query example count and
    // context token count in one atomic check.
    bool charge_episode_bundle(uint64_t episode_count,
                               uint64_t example_count,
                               uint64_t context_token_count,
                               std::string* error = nullptr);

    bool can_afford(const BudgetUsage& delta) const;
    bool exhausted() const;
    double utilization() const;

private:
    BudgetLimits limits_;
    BudgetUsage usage_;

    bool check_delta(const BudgetUsage& delta, std::string* error) const;
    void add_delta(const BudgetUsage& delta);
};

}  // namespace qwan::train::fewshot
