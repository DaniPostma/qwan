#include "budget.hpp"

#include <cmath>
#include <limits>

namespace qwan::train::fewshot {

namespace {

bool exceed_u64(uint64_t used, uint64_t delta, uint64_t limit, uint64_t* out) {
    if (delta > std::numeric_limits<uint64_t>::max() - used) {
        return true;
    }
    const uint64_t total = used + delta;
    if (out != nullptr) {
        *out = total;
    }
    return limit != 0 && total > limit;
}

}  // namespace

bool validate_budget_limits(const BudgetLimits& limits, std::string* error) {
    if (!std::isfinite(limits.max_compute_units) || limits.max_compute_units < 0.0) {
        if (error != nullptr) {
            *error = "budget max_compute_units must be finite and >= 0";
        }
        return false;
    }
    return true;
}

bool within_budget(const BudgetLimits& limits, const BudgetUsage& usage) {
    if (limits.max_episodes != 0 && usage.episodes > limits.max_episodes) return false;
    if (limits.max_examples != 0 && usage.examples > limits.max_examples) return false;
    if (limits.max_context_tokens != 0 && usage.context_tokens > limits.max_context_tokens) return false;
    if (limits.max_forward_calls != 0 && usage.forward_calls > limits.max_forward_calls) return false;
    if (limits.max_backward_calls != 0 && usage.backward_calls > limits.max_backward_calls) return false;
    if (limits.max_gradient_steps != 0 && usage.gradient_steps > limits.max_gradient_steps) return false;
    if (limits.max_parameter_updates != 0 && usage.parameter_updates > limits.max_parameter_updates) return false;
    if (limits.max_compute_units > 0.0 && usage.compute_units > limits.max_compute_units) return false;
    return true;
}

BudgetTracker::BudgetTracker(BudgetLimits limits) : limits_(limits) {
    std::string ignored;
    if (!validate_budget_limits(limits_, &ignored)) {
        // Invalid limits normalize to unlimited rather than carrying NaN into
        // comparisons; callers validate explicitly via validate_budget_limits.
        limits_.max_compute_units = 0.0;
    }
}

void BudgetTracker::set_limits(const BudgetLimits& limits) {
    limits_ = limits;
    std::string ignored;
    if (!validate_budget_limits(limits_, &ignored)) {
        limits_.max_compute_units = 0.0;
    }
}

void BudgetTracker::reset() { usage_ = BudgetUsage{}; }

bool BudgetTracker::check_delta(const BudgetUsage& delta, std::string* error) const {
    if (!std::isfinite(delta.compute_units) || delta.compute_units < 0.0) {
        if (error != nullptr) {
            *error = "budget delta compute_units must be finite and >= 0";
        }
        return false;
    }
    const struct {
        const char* name;
        uint64_t used;
        uint64_t add;
        uint64_t limit;
    } fields[] = {
        {"episodes", usage_.episodes, delta.episodes, limits_.max_episodes},
        {"examples", usage_.examples, delta.examples, limits_.max_examples},
        {"context_tokens", usage_.context_tokens, delta.context_tokens, limits_.max_context_tokens},
        {"forward_calls", usage_.forward_calls, delta.forward_calls, limits_.max_forward_calls},
        {"backward_calls", usage_.backward_calls, delta.backward_calls, limits_.max_backward_calls},
        {"gradient_steps", usage_.gradient_steps, delta.gradient_steps, limits_.max_gradient_steps},
        {"parameter_updates", usage_.parameter_updates, delta.parameter_updates,
         limits_.max_parameter_updates},
    };
    for (const auto& f : fields) {
        uint64_t total = 0;
        if (exceed_u64(f.used, f.add, f.limit, &total)) {
            if (error != nullptr) {
                *error = std::string("few-shot budget exceeded: ") + f.name;
            }
            return false;
        }
    }
    if (limits_.max_compute_units > 0.0) {
        if (!std::isfinite(usage_.compute_units) ||
            delta.compute_units > limits_.max_compute_units - usage_.compute_units) {
            if (error != nullptr) {
                *error = "few-shot budget exceeded: compute_units";
            }
            return false;
        }
    }
    return true;
}

void BudgetTracker::add_delta(const BudgetUsage& delta) {
    usage_.episodes += delta.episodes;
    usage_.examples += delta.examples;
    usage_.context_tokens += delta.context_tokens;
    usage_.forward_calls += delta.forward_calls;
    usage_.backward_calls += delta.backward_calls;
    usage_.gradient_steps += delta.gradient_steps;
    usage_.parameter_updates += delta.parameter_updates;
    usage_.compute_units += delta.compute_units;
}

bool BudgetTracker::can_afford(const BudgetUsage& delta) const {
    return check_delta(delta, nullptr);
}

bool BudgetTracker::charge_episode(uint64_t count, std::string* error) {
    BudgetUsage d;
    d.episodes = count;
    if (!check_delta(d, error)) return false;
    add_delta(d);
    return true;
}

bool BudgetTracker::charge_examples(uint64_t count, std::string* error) {
    BudgetUsage d;
    d.examples = count;
    if (!check_delta(d, error)) return false;
    add_delta(d);
    return true;
}

bool BudgetTracker::charge_context_tokens(uint64_t count, std::string* error) {
    BudgetUsage d;
    d.context_tokens = count;
    if (!check_delta(d, error)) return false;
    add_delta(d);
    return true;
}

bool BudgetTracker::charge_forward(uint64_t count, std::string* error) {
    BudgetUsage d;
    d.forward_calls = count;
    if (!check_delta(d, error)) return false;
    add_delta(d);
    return true;
}

bool BudgetTracker::charge_backward(uint64_t count, std::string* error) {
    BudgetUsage d;
    d.backward_calls = count;
    if (!check_delta(d, error)) return false;
    add_delta(d);
    return true;
}

bool BudgetTracker::charge_gradient_step(uint64_t count, std::string* error) {
    BudgetUsage d;
    d.gradient_steps = count;
    if (!check_delta(d, error)) return false;
    add_delta(d);
    return true;
}

bool BudgetTracker::charge_parameter_updates(uint64_t count, std::string* error) {
    BudgetUsage d;
    d.parameter_updates = count;
    if (!check_delta(d, error)) return false;
    add_delta(d);
    return true;
}

bool BudgetTracker::charge_compute(double units, std::string* error) {
    BudgetUsage d;
    d.compute_units = units;
    if (!check_delta(d, error)) return false;
    add_delta(d);
    return true;
}

bool BudgetTracker::charge_episode_bundle(uint64_t episode_count,
                                          uint64_t example_count,
                                          uint64_t context_token_count,
                                          std::string* error) {
    BudgetUsage d;
    d.episodes = episode_count;
    d.examples = example_count;
    d.context_tokens = context_token_count;
    if (!check_delta(d, error)) return false;
    add_delta(d);
    return true;
}

bool BudgetTracker::exhausted() const {
    if (limits_.max_episodes != 0 && usage_.episodes >= limits_.max_episodes) return true;
    if (limits_.max_examples != 0 && usage_.examples >= limits_.max_examples) return true;
    if (limits_.max_context_tokens != 0 && usage_.context_tokens >= limits_.max_context_tokens) return true;
    if (limits_.max_forward_calls != 0 && usage_.forward_calls >= limits_.max_forward_calls) return true;
    if (limits_.max_backward_calls != 0 && usage_.backward_calls >= limits_.max_backward_calls) return true;
    if (limits_.max_gradient_steps != 0 && usage_.gradient_steps >= limits_.max_gradient_steps) return true;
    if (limits_.max_parameter_updates != 0 &&
        usage_.parameter_updates >= limits_.max_parameter_updates) return true;
    if (limits_.max_compute_units > 0.0 &&
        usage_.compute_units >= limits_.max_compute_units) return true;
    return false;
}

double BudgetTracker::utilization() const {
    // Reports the highest fractional use across configured limits, or 0 when
    // no limits are configured. Compute units are the only fractional budget.
    double best = 0.0;
    auto ratio = [&best](uint64_t used, uint64_t limit) {
        if (limit != 0) {
            const double r = static_cast<double>(used) / static_cast<double>(limit);
            if (r > best) best = r;
        }
    };
    ratio(usage_.episodes, limits_.max_episodes);
    ratio(usage_.examples, limits_.max_examples);
    ratio(usage_.context_tokens, limits_.max_context_tokens);
    ratio(usage_.forward_calls, limits_.max_forward_calls);
    ratio(usage_.backward_calls, limits_.max_backward_calls);
    ratio(usage_.gradient_steps, limits_.max_gradient_steps);
    ratio(usage_.parameter_updates, limits_.max_parameter_updates);
    if (limits_.max_compute_units > 0.0) {
        const double r = usage_.compute_units / limits_.max_compute_units;
        if (r > best) best = r;
    }
    return best;
}

}  // namespace qwan::train::fewshot
