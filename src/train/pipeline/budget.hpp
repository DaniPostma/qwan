#pragma once

// QWAN Run 3 A33 — deterministic budget planning and accounting.
//
// The allocator converts a wall-clock budget ("train in N seconds") plus
// hardware and corpus descriptors into per-stage caps for wall time, steps,
// peak memory, I/O bandwidth and training tokens. All divisions use integer
// basis points and deterministic largest-remainder rounding so identical
// inputs always produce identical plans.

#include "types.hpp"

#include <array>
#include <string>

namespace qwan::train::pipeline {

struct StageAllocation {
    uint64_t wall_ms = 0;
    uint64_t steps = 0;
    uint64_t memory_bytes = 0;     // peak working-memory cap for this stage
    uint64_t bandwidth_bytes = 0;  // bytes read/written/indexed in this stage
    uint64_t tokens = 0;
};

struct BudgetPlan {
    uint64_t total_wall_ms = 0;
    uint64_t total_steps = 0;
    uint64_t total_memory_bytes = 0;
    uint64_t total_bandwidth_bytes = 0;
    uint64_t total_tokens = 0;
    std::array<StageAllocation, kExecutableStageCount> stages{};

    const StageAllocation& for_stage(Stage stage) const;
    StageAllocation& for_stage(Stage stage);
};

class BudgetAllocator {
public:
    // Fills zero-valued resource limits from hardware/corpus/strategy knobs.
    // Deterministic and overflow-safe.
    static Budget resolve(const Budget& requested, const HardwareProfile& hardware,
                          const CorpusStats& corpus, Strategy strategy);

    // Allocates an effective budget across the five pipeline stages.
    static BudgetPlan allocate(const Budget& effective, const CorpusStats& corpus,
                               const HardwareProfile& hardware, Strategy strategy);

    // Structural validation used before saving/running a plan.
    static bool validate(const BudgetPlan& plan, const Budget& effective,
                         std::string* error = nullptr);

    // Deterministic estimate of achievable optimizer steps for the plan.
    static uint64_t estimate_steps(uint64_t tokens, Strategy strategy);
    static uint64_t tokens_per_step(Strategy strategy);
    static uint32_t adapt_fraction_bp(Strategy strategy);

    // Percent of the adapt-stage wall budget (for progress reporting).
    static uint32_t stage_fraction_bp(Strategy strategy, Stage stage);
};

// Mutable accounting for a running pipeline. Each charge is atomic: either all
// deltas are recorded or none are and false is returned with an error. Memory
// is tracked as a peak rather than an additive quantity.
class BudgetAccount {
public:
    BudgetAccount() = default;
    BudgetAccount(const Budget& limits, const Clock* clock);

    void reset(const Budget& limits, const Clock* clock);
    void start();
    void adopt_usage(const BudgetUsage& usage);

    void sync_clock();
    const Budget& limits() const { return limits_; }
    const BudgetUsage& usage() const { return usage_; }

    bool can_afford(uint64_t elapsed_ms, uint64_t steps, uint64_t tokens,
                    uint64_t bandwidth, uint64_t memory_peak,
                    std::string* error = nullptr) const;
    bool charge(uint64_t elapsed_ms, uint64_t steps, uint64_t tokens,
                uint64_t bandwidth, uint64_t memory_peak,
                std::string* error = nullptr);

    bool time_exceeded() const;
    bool exhausted() const;
    bool exhausted_by_time() const;
    uint64_t remaining_ms() const;
    uint64_t remaining_steps() const;
    uint64_t remaining_tokens() const;
    uint64_t remaining_bandwidth() const;
    uint64_t memory_headroom() const;
    double time_utilization() const;
    double step_utilization() const;
    double token_utilization() const;
    double bandwidth_utilization() const;

    std::string summary() const;

private:
    Budget limits_;
    const Clock* clock_ = nullptr;
    uint64_t start_clock_ms_ = 0;
    uint64_t base_elapsed_ms_ = 0;
    BudgetUsage usage_;
};

}  // namespace qwan::train::pipeline
