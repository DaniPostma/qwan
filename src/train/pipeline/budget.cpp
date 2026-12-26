#include "budget.hpp"

#include "util.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <locale>
#include <sstream>

namespace qwan::train::pipeline {

namespace {

// Basis-point stage fractions by strategy. Order:
//   Scrape, Ingest, Adapt, Evaluate, Ship. Each row sums to 10000.
constexpr uint32_t kWallFractions[kStrategyCount][kExecutableStageCount] = {
    // Adapter
    {800, 1200, 5200, 1600, 1200},
    // FastWeight
    {900, 1400, 4300, 1900, 1500},
    // Distill
    {500, 1000, 6100, 1400, 1000},
    // Retrieval
    {1700, 3000, 1900, 1900, 1500},
    // OnePass
    {500, 1000, 6500, 1000, 1000},
};

// Peak-memory caps per stage as fractions of total memory budget (not
// additive; every stage cap is bounded by the global limit).
constexpr uint32_t kMemoryCaps[kStrategyCount][kExecutableStageCount] = {
    // Adapter
    {2500, 4500, 8500, 5500, 5000},
    // FastWeight
    {2500, 4500, 7500, 5000, 4500},
    // Distill
    {2500, 4500, 9000, 6000, 5500},
    // Retrieval
    {2500, 5500, 7000, 5500, 6000},
    // OnePass
    {2000, 4000, 7000, 4500, 4500},
};

void allocate_by_fraction(uint64_t total, const uint32_t* bp,
                          std::array<uint64_t, kExecutableStageCount>& out) {
    out.fill(0);
    if (total == 0) return;
    uint64_t used = 0;
    uint64_t remainders[kExecutableStageCount] = {0};
    for (uint32_t i = 0; i < kExecutableStageCount; ++i) {
        // total * bp[i] / 10000 with overflow safety; total up to 2^64/10000.
        const uint64_t whole = total / 10000;
        const uint64_t rem = total % 10000;
        const uint64_t share = whole * bp[i] + (rem * bp[i]) / 10000;
        const uint64_t product_rem = (rem * bp[i]) % 10000;
        out[i] = share;
        remainders[i] = product_rem;
        used = sat_add_u64(used, share);
    }
    uint64_t leftover = sat_sub_u64(total, used);
    // Give leftovers to adapt (index 2), then others in deterministic order.
    while (leftover > 0) {
        out[2] = sat_add_u64(out[2], leftover);
        leftover = 0;
    }
    // Fix any rounding-induced overshoot by trimming from the largest share.
    uint64_t sum = 0;
    for (uint64_t v : out) sum = sat_add_u64(sum, v);
    while (sum > total) {
        std::size_t largest = 0;
        for (std::size_t i = 1; i < out.size(); ++i) {
            if (out[i] > out[largest]) largest = i;
        }
        if (out[largest] == 0) break;
        out[largest] -= 1;
        sum -= 1;
    }
    (void)remainders;
}

}  // namespace

StageAllocation& BudgetPlan::for_stage(Stage stage) {
    const std::size_t idx = static_cast<std::size_t>(stage);
    return stages[idx < kExecutableStageCount ? idx : kExecutableStageCount - 1];
}

const StageAllocation& BudgetPlan::for_stage(Stage stage) const {
    const std::size_t idx = static_cast<std::size_t>(stage);
    return stages[idx < kExecutableStageCount ? idx : kExecutableStageCount - 1];
}

uint64_t BudgetAllocator::tokens_per_step(Strategy strategy) {
    switch (strategy) {
        case Strategy::Adapter: return 2048;
        case Strategy::FastWeight: return 1024;
        case Strategy::Distill: return 2048;
        case Strategy::Retrieval: return 0;  // no optimizer steps
        case Strategy::OnePass: return 512;
    }
    return 1024;
}

uint32_t BudgetAllocator::adapt_fraction_bp(Strategy strategy) {
    const uint32_t idx = static_cast<uint32_t>(strategy);
    return kWallFractions[idx < kStrategyCount ? idx : 0][2];
}

uint32_t BudgetAllocator::stage_fraction_bp(Strategy strategy, Stage stage) {
    const uint32_t s = static_cast<uint32_t>(strategy);
    const uint32_t st = static_cast<uint32_t>(stage);
    if (s >= kStrategyCount || st >= kExecutableStageCount) return 0;
    return kWallFractions[s][st];
}

uint64_t BudgetAllocator::estimate_steps(uint64_t tokens, Strategy strategy) {
    const uint64_t per = tokens_per_step(strategy);
    if (per == 0) return 0;
    if (tokens == 0) return 1;
    const uint64_t steps = (tokens + per - 1) / per;
    return steps == 0 ? 1 : steps;
}

Budget BudgetAllocator::resolve(const Budget& requested,
                                const HardwareProfile& hardware,
                                const CorpusStats& corpus,
                                Strategy strategy) {
    Budget b = requested;
    if (b.wall_ms == 0) b.wall_ms = 60000;

    const uint64_t total_mem = hardware.total_memory_bytes();
    uint64_t mem = hardware.usable_memory_bytes();
    if (b.memory_bytes == 0) {
        b.memory_bytes = mem;
    } else {
        b.memory_bytes = std::min(b.memory_bytes, total_mem);
    }
    if (b.memory_bytes == 0) b.memory_bytes = 1;

    if (b.bandwidth_bytes == 0) {
        uint64_t io_bps = sat_add_u64(hardware.storage_read_bps, hardware.storage_write_bps);
        if (hardware.network_bps > 0) io_bps = sat_add_u64(io_bps, hardware.network_bps);
        const uint64_t seconds_floor = b.wall_ms / 1000;
        const uint64_t ms_rem = b.wall_ms % 1000;
        uint64_t derived = sat_add_u64(sat_mul_u64(io_bps, seconds_floor),
                                       sat_mul_u64(io_bps / 1000, ms_rem));
        // Keep a modest working set: half of raw IO capacity.
        b.bandwidth_bytes = std::max<uint64_t>(4096, derived / 2);
    }

    const double tps = hardware.estimated_tokens_per_sec(strategy);
    const uint32_t adapt_bp = adapt_fraction_bp(strategy);
    const double adapt_seconds =
        (static_cast<double>(b.wall_ms) / 1000.0) *
        (static_cast<double>(adapt_bp) / 10000.0);
    double derived_tokens_d = tps * std::max(0.0, adapt_seconds);
    if (strategy == Strategy::Retrieval) derived_tokens_d = 0.0;
    if (!std::isfinite(derived_tokens_d) || derived_tokens_d < 0.0) derived_tokens_d = 0.0;
    if (derived_tokens_d > static_cast<double>(std::numeric_limits<uint64_t>::max() / 4)) {
        derived_tokens_d = static_cast<double>(std::numeric_limits<uint64_t>::max() / 4);
    }
    uint64_t derived_tokens = static_cast<uint64_t>(derived_tokens_d);
    if (strategy != Strategy::Retrieval) {
        if (derived_tokens < 64) derived_tokens = 64;
        if (corpus.tokens > 0 && corpus.tokens < derived_tokens &&
            strategy != Strategy::Adapter && strategy != Strategy::Distill) {
            derived_tokens = std::max<uint64_t>(64, corpus.tokens);
        }
    }
    if (b.max_tokens == 0) {
        b.max_tokens = derived_tokens;
    } else if (strategy == Strategy::Retrieval) {
        b.max_tokens = 0;
    }

    if (strategy == Strategy::Retrieval) {
        b.max_steps = 0;
    } else if (b.max_steps == 0) {
        b.max_steps = estimate_steps(b.max_tokens, strategy);
        if (b.max_steps == 0) b.max_steps = 1;
    }
    return b;
}

BudgetPlan BudgetAllocator::allocate(const Budget& effective,
                                     const CorpusStats& corpus,
                                     const HardwareProfile& hardware,
                                     Strategy strategy) {
    (void)corpus;
    (void)hardware;
    const uint32_t s = static_cast<uint32_t>(strategy) < kStrategyCount
                           ? static_cast<uint32_t>(strategy)
                           : 0;
    BudgetPlan plan;
    plan.total_wall_ms = effective.wall_ms;
    plan.total_steps = effective.max_steps;
    plan.total_memory_bytes = effective.memory_bytes;
    plan.total_bandwidth_bytes = effective.bandwidth_bytes;
    plan.total_tokens = effective.max_tokens;

    std::array<uint64_t, kExecutableStageCount> wall{};
    std::array<uint64_t, kExecutableStageCount> bw{};
    allocate_by_fraction(effective.wall_ms, kWallFractions[s], wall);
    allocate_by_fraction(effective.bandwidth_bytes, kWallFractions[s], bw);
    for (uint32_t i = 0; i < kExecutableStageCount; ++i) {
        plan.stages[i].wall_ms = wall[i];
        plan.stages[i].bandwidth_bytes = bw[i];
        const uint64_t mem_cap = sat_mul_u64(effective.memory_bytes,
                                             kMemoryCaps[s][i]) / 10000;
        plan.stages[i].memory_bytes =
            std::max<uint64_t>(1, std::min(effective.memory_bytes, mem_cap));
    }

    // Steps and tokens are concentrated in Adapt; Evaluation receives a small
    // slice of steps when the total budget is large enough to matter.
    if (strategy == Strategy::Retrieval) {
        plan.stages[static_cast<std::size_t>(Stage::Adapt)].steps = 0;
        plan.stages[static_cast<std::size_t>(Stage::Adapt)].tokens = 0;
        plan.stages[static_cast<std::size_t>(Stage::Evaluate)].steps = 0;
        plan.stages[static_cast<std::size_t>(Stage::Evaluate)].tokens = 0;
    } else {
        const uint64_t total_steps = effective.max_steps;
        uint64_t eval_steps = (total_steps >= 20) ? total_steps / 20 : 0;
        if (eval_steps > 100000) eval_steps = 100000;
        const uint64_t adapt_steps = sat_sub_u64(total_steps, eval_steps);
        plan.stages[static_cast<std::size_t>(Stage::Adapt)].steps = adapt_steps;
        plan.stages[static_cast<std::size_t>(Stage::Evaluate)].steps = eval_steps;
        plan.stages[static_cast<std::size_t>(Stage::Adapt)].tokens = effective.max_tokens;
    }
    return plan;
}

bool BudgetAllocator::validate(const BudgetPlan& plan, const Budget& effective,
                               std::string* error) {
    auto fail = [&](const std::string& msg) {
        if (error) *error = msg;
        return false;
    };
    uint64_t wall_sum = 0, bw_sum = 0, steps_sum = 0, tokens_sum = 0, max_mem = 0;
    for (const StageAllocation& a : plan.stages) {
        wall_sum = sat_add_u64(wall_sum, a.wall_ms);
        bw_sum = sat_add_u64(bw_sum, a.bandwidth_bytes);
        steps_sum = sat_add_u64(steps_sum, a.steps);
        tokens_sum = sat_add_u64(tokens_sum, a.tokens);
        max_mem = std::max(max_mem, a.memory_bytes);
    }
    if (wall_sum > effective.wall_ms) return fail("stage wall budgets exceed total");
    if (bw_sum > effective.bandwidth_bytes) return fail("stage bandwidth budgets exceed total");
    if (steps_sum > effective.max_steps) return fail("stage step budgets exceed total");
    if (tokens_sum > effective.max_tokens) return fail("stage token budgets exceed total");
    if (max_mem > effective.memory_bytes) return fail("stage memory cap exceeds total");
    if (plan.total_wall_ms != effective.wall_ms) return fail("plan total wall mismatch");
    if (plan.total_memory_bytes != effective.memory_bytes) return fail("plan total memory mismatch");
    if (error) error->clear();
    return true;
}

BudgetAccount::BudgetAccount(const Budget& limits, const Clock* clock) {
    reset(limits, clock);
}

void BudgetAccount::reset(const Budget& limits, const Clock* clock) {
    limits_ = limits;
    clock_ = clock;
    usage_ = BudgetUsage{};
    base_elapsed_ms_ = 0;
    start_clock_ms_ = clock_ ? clock_->now_ms() : 0;
}

void BudgetAccount::start() {
    start_clock_ms_ = clock_ ? clock_->now_ms() : 0;
    base_elapsed_ms_ = usage_.elapsed_ms;
}

void BudgetAccount::adopt_usage(const BudgetUsage& usage) {
    usage_ = usage;
    base_elapsed_ms_ = usage.elapsed_ms;
    start_clock_ms_ = clock_ ? clock_->now_ms() : 0;
}

void BudgetAccount::sync_clock() {
    if (!clock_) return;
    const uint64_t now = clock_->now_ms();
    const uint64_t delta = now > start_clock_ms_ ? now - start_clock_ms_ : 0;
    const uint64_t elapsed = sat_add_u64(base_elapsed_ms_, delta);
    if (elapsed > usage_.elapsed_ms) usage_.elapsed_ms = elapsed;
}

bool BudgetAccount::can_afford(uint64_t elapsed_ms, uint64_t steps,
                               uint64_t tokens, uint64_t bandwidth,
                               uint64_t memory_peak, std::string* error) const {
    const uint64_t new_elapsed = sat_add_u64(usage_.elapsed_ms, elapsed_ms);
    if (limits_.wall_ms > 0 && new_elapsed > limits_.wall_ms) {
        if (error) *error = "wall-clock budget exceeded (" +
                            std::to_string(new_elapsed) + "ms > " +
                            std::to_string(limits_.wall_ms) + "ms)";
        return false;
    }
    const uint64_t new_steps = sat_add_u64(usage_.steps, steps);
    if (limits_.max_steps > 0 && new_steps > limits_.max_steps) {
        if (error) *error = "step budget exceeded (" + std::to_string(new_steps) +
                            " > " + std::to_string(limits_.max_steps) + ")";
        return false;
    }
    const uint64_t new_tokens = sat_add_u64(usage_.tokens, tokens);
    if (limits_.max_tokens > 0 && new_tokens > limits_.max_tokens) {
        if (error) *error = "token budget exceeded (" + std::to_string(new_tokens) +
                            " > " + std::to_string(limits_.max_tokens) + ")";
        return false;
    }
    const uint64_t new_bw = sat_add_u64(usage_.bandwidth_bytes, bandwidth);
    if (limits_.bandwidth_bytes > 0 && new_bw > limits_.bandwidth_bytes) {
        if (error) *error = "bandwidth budget exceeded (" + std::to_string(new_bw) +
                            " > " + std::to_string(limits_.bandwidth_bytes) + ")";
        return false;
    }
    if (limits_.memory_bytes > 0 && memory_peak > limits_.memory_bytes) {
        if (error) *error = "memory budget exceeded (" + std::to_string(memory_peak) +
                            " > " + std::to_string(limits_.memory_bytes) + ")";
        return false;
    }
    if (error) error->clear();
    return true;
}

bool BudgetAccount::charge(uint64_t elapsed_ms, uint64_t steps, uint64_t tokens,
                           uint64_t bandwidth, uint64_t memory_peak,
                           std::string* error) {
    if (!can_afford(elapsed_ms, steps, tokens, bandwidth, memory_peak, error)) {
        return false;
    }
    usage_.elapsed_ms = sat_add_u64(usage_.elapsed_ms, elapsed_ms);
    usage_.steps = sat_add_u64(usage_.steps, steps);
    usage_.tokens = sat_add_u64(usage_.tokens, tokens);
    usage_.bandwidth_bytes = sat_add_u64(usage_.bandwidth_bytes, bandwidth);
    if (memory_peak > usage_.memory_peak_bytes) usage_.memory_peak_bytes = memory_peak;
    return true;
}

bool BudgetAccount::time_exceeded() const {
    return limits_.wall_ms > 0 && usage_.elapsed_ms >= limits_.wall_ms;
}

bool BudgetAccount::exhausted_by_time() const { return time_exceeded(); }

bool BudgetAccount::exhausted() const {
    if (time_exceeded()) return true;
    if (limits_.max_steps > 0 && usage_.steps >= limits_.max_steps) return true;
    if (limits_.max_tokens > 0 && usage_.tokens >= limits_.max_tokens) return true;
    if (limits_.bandwidth_bytes > 0 && usage_.bandwidth_bytes >= limits_.bandwidth_bytes) {
        return true;
    }
    return false;
}

uint64_t BudgetAccount::remaining_ms() const {
    return sat_sub_u64(limits_.wall_ms, usage_.elapsed_ms);
}

uint64_t BudgetAccount::remaining_steps() const {
    return sat_sub_u64(limits_.max_steps, usage_.steps);
}

uint64_t BudgetAccount::remaining_tokens() const {
    return sat_sub_u64(limits_.max_tokens, usage_.tokens);
}

uint64_t BudgetAccount::remaining_bandwidth() const {
    return sat_sub_u64(limits_.bandwidth_bytes, usage_.bandwidth_bytes);
}

uint64_t BudgetAccount::memory_headroom() const {
    return sat_sub_u64(limits_.memory_bytes, usage_.memory_peak_bytes);
}

double BudgetAccount::time_utilization() const {
    return safe_fraction(usage_.elapsed_ms, limits_.wall_ms);
}

double BudgetAccount::step_utilization() const {
    return safe_fraction(usage_.steps, limits_.max_steps);
}

double BudgetAccount::token_utilization() const {
    return safe_fraction(usage_.tokens, limits_.max_tokens);
}

double BudgetAccount::bandwidth_utilization() const {
    return safe_fraction(usage_.bandwidth_bytes, limits_.bandwidth_bytes);
}

std::string BudgetAccount::summary() const {
    std::ostringstream oss;
    oss.imbue(std::locale::classic());
    oss << "time=" << usage_.elapsed_ms << "/" << limits_.wall_ms << "ms"
        << " steps=" << usage_.steps << "/" << limits_.max_steps
        << " tokens=" << usage_.tokens << "/" << limits_.max_tokens
        << " bandwidth=" << usage_.bandwidth_bytes << "/" << limits_.bandwidth_bytes
        << " peak_mem=" << usage_.memory_peak_bytes << "/" << limits_.memory_bytes;
    return oss.str();
}

}  // namespace qwan::train::pipeline
