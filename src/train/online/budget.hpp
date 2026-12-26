#pragma once

#include "codec.hpp"
#include "online_types.hpp"

#include <cstdint>
#include <string>
#include <vector>

namespace qwan::train::online {

struct BudgetRemaining {
    uint64_t steps = 0;
    uint64_t examples = 0;
    uint64_t tokens = 0;
    uint64_t replay_draws = 0;
    uint64_t param_updates = 0;
    uint64_t snapshot_bytes = 0;
    uint64_t memory_bytes = 0;
};

// Deterministic resource accounting for online adaptation. Limits equal to 0
// mean unlimited. The accountant never stops work itself; callers query
// can_*() before an action and record_*() after it.
class BudgetAccountant {
public:
    explicit BudgetAccountant(BudgetConfig config = BudgetConfig{});

    const BudgetConfig& config() const { return cfg_; }
    void set_config(const BudgetConfig& cfg) { cfg_ = cfg; }
    void reset();
    const BudgetUsage& usage() const { return usage_; }

    bool can_step() const;
    bool can_add_example(uint64_t tokens = 0) const;
    bool can_draw_replay(uint64_t draws = 1) const;
    bool can_spend_param_updates(uint64_t updates) const;
    bool can_write_snapshot(uint64_t bytes) const;
    bool can_use_memory(uint64_t footprint_bytes) const;

    void record_step();
    void record_example(uint64_t tokens);
    void record_replay_draws(uint64_t draws);
    void record_param_updates(uint64_t updates);
    void record_snapshot_write(uint64_t bytes);
    void record_snapshot_released(uint64_t bytes);
    void record_memory(uint64_t current_footprint_bytes);

    // Returns the first limit exceeded by current usage (Ok if none).
    BudgetStatus status() const;
    bool exceeded() const { return status() != BudgetStatus::Ok; }
    static const char* status_name(BudgetStatus status);
    BudgetRemaining remaining() const;

    void write(ByteWriter& out) const;
    bool read(ByteReader& in);
    std::vector<uint8_t> serialize() const;
    bool deserialize(const std::vector<uint8_t>& bytes, std::string* error = nullptr);

private:
    BudgetConfig cfg_;
    BudgetUsage usage_;
};

}  // namespace qwan::train::online
