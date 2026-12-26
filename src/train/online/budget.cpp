#include "budget.hpp"

#include <algorithm>
#include <limits>

namespace qwan::train::online {

namespace {

constexpr uint32_t kBudgetSerializeVersion = 1;
constexpr uint64_t kUnlimited = std::numeric_limits<uint64_t>::max();

uint64_t remaining_of(uint64_t limit, uint64_t used) {
    if (limit == 0) {
        return kUnlimited;
    }
    return used >= limit ? 0 : limit - used;
}

bool limit_reached(uint64_t limit, uint64_t used) {
    return limit != 0 && used >= limit;
}

}  // namespace

BudgetAccountant::BudgetAccountant(BudgetConfig config) : cfg_(config) {}

void BudgetAccountant::reset() { usage_ = BudgetUsage{}; }

bool BudgetAccountant::can_step() const {
    return !limit_reached(cfg_.max_steps, usage_.steps);
}

bool BudgetAccountant::can_add_example(uint64_t tokens) const {
    if (limit_reached(cfg_.max_examples_seen, usage_.examples_seen)) {
        return false;
    }
    if (cfg_.max_tokens != 0) {
        if (tokens > kUnlimited - usage_.tokens) {
            return false;
        }
        if (usage_.tokens + tokens > cfg_.max_tokens) {
            return false;
        }
    }
    return true;
}

bool BudgetAccountant::can_draw_replay(uint64_t draws) const {
    if (cfg_.max_replay_draws == 0) {
        return true;
    }
    if (draws > kUnlimited - usage_.replay_draws) {
        return false;
    }
    return usage_.replay_draws + draws <= cfg_.max_replay_draws;
}

bool BudgetAccountant::can_spend_param_updates(uint64_t updates) const {
    if (cfg_.max_param_updates == 0) {
        return true;
    }
    if (updates > kUnlimited - usage_.param_updates) {
        return false;
    }
    return usage_.param_updates + updates <= cfg_.max_param_updates;
}

bool BudgetAccountant::can_write_snapshot(uint64_t bytes) const {
    if (cfg_.max_snapshot_bytes == 0) {
        return true;
    }
    if (bytes > kUnlimited - usage_.snapshot_bytes_written) {
        return false;
    }
    return usage_.snapshot_bytes_written + bytes <= cfg_.max_snapshot_bytes;
}

bool BudgetAccountant::can_use_memory(uint64_t footprint_bytes) const {
    if (cfg_.max_memory_bytes == 0) {
        return true;
    }
    return footprint_bytes <= cfg_.max_memory_bytes;
}

void BudgetAccountant::record_step() { usage_.steps += 1; }

void BudgetAccountant::record_example(uint64_t tokens) {
    usage_.examples_seen += 1;
    if (tokens > kUnlimited - usage_.tokens) {
        usage_.tokens = kUnlimited;
    } else {
        usage_.tokens += tokens;
    }
}

void BudgetAccountant::record_replay_draws(uint64_t draws) {
    if (draws > kUnlimited - usage_.replay_draws) {
        usage_.replay_draws = kUnlimited;
    } else {
        usage_.replay_draws += draws;
    }
}

void BudgetAccountant::record_param_updates(uint64_t updates) {
    if (updates > kUnlimited - usage_.param_updates) {
        usage_.param_updates = kUnlimited;
    } else {
        usage_.param_updates += updates;
    }
}

void BudgetAccountant::record_snapshot_write(uint64_t bytes) {
    if (bytes > kUnlimited - usage_.snapshot_bytes_written) {
        usage_.snapshot_bytes_written = kUnlimited;
    } else {
        usage_.snapshot_bytes_written += bytes;
    }
    if (bytes > kUnlimited - usage_.snapshot_bytes_current) {
        usage_.snapshot_bytes_current = kUnlimited;
    } else {
        usage_.snapshot_bytes_current += bytes;
    }
    record_memory(usage_.snapshot_bytes_current);
}

void BudgetAccountant::record_snapshot_released(uint64_t bytes) {
    if (bytes >= usage_.snapshot_bytes_current) {
        usage_.snapshot_bytes_current = 0;
    } else {
        usage_.snapshot_bytes_current -= bytes;
    }
}

void BudgetAccountant::record_memory(uint64_t current_footprint_bytes) {
    if (current_footprint_bytes > usage_.peak_memory_bytes) {
        usage_.peak_memory_bytes = current_footprint_bytes;
    }
}

BudgetStatus BudgetAccountant::status() const {
    if (cfg_.max_steps != 0 && usage_.steps > cfg_.max_steps) {
        return BudgetStatus::StepLimit;
    }
    if (cfg_.max_examples_seen != 0 &&
        usage_.examples_seen > cfg_.max_examples_seen) {
        return BudgetStatus::ExampleLimit;
    }
    if (cfg_.max_param_updates != 0 &&
        usage_.param_updates > cfg_.max_param_updates) {
        return BudgetStatus::ParamUpdateLimit;
    }
    if (cfg_.max_replay_draws != 0 &&
        usage_.replay_draws > cfg_.max_replay_draws) {
        return BudgetStatus::ReplayDrawLimit;
    }
    if (cfg_.max_tokens != 0 && usage_.tokens > cfg_.max_tokens) {
        return BudgetStatus::TokenLimit;
    }
    if (cfg_.max_snapshot_bytes != 0 &&
        usage_.snapshot_bytes_written > cfg_.max_snapshot_bytes) {
        return BudgetStatus::SnapshotBytesLimit;
    }
    if (cfg_.max_memory_bytes != 0 &&
        usage_.peak_memory_bytes > cfg_.max_memory_bytes) {
        return BudgetStatus::MemoryLimit;
    }
    return BudgetStatus::Ok;
}

const char* BudgetAccountant::status_name(BudgetStatus status) {
    switch (status) {
        case BudgetStatus::Ok:
            return "ok";
        case BudgetStatus::StepLimit:
            return "step_limit";
        case BudgetStatus::ExampleLimit:
            return "example_limit";
        case BudgetStatus::ParamUpdateLimit:
            return "param_update_limit";
        case BudgetStatus::ReplayDrawLimit:
            return "replay_draw_limit";
        case BudgetStatus::TokenLimit:
            return "token_limit";
        case BudgetStatus::SnapshotBytesLimit:
            return "snapshot_bytes_limit";
        case BudgetStatus::MemoryLimit:
            return "memory_limit";
    }
    return "unknown";
}

BudgetRemaining BudgetAccountant::remaining() const {
    BudgetRemaining r;
    r.steps = remaining_of(cfg_.max_steps, usage_.steps);
    r.examples = remaining_of(cfg_.max_examples_seen, usage_.examples_seen);
    r.tokens = remaining_of(cfg_.max_tokens, usage_.tokens);
    r.replay_draws = remaining_of(cfg_.max_replay_draws, usage_.replay_draws);
    r.param_updates = remaining_of(cfg_.max_param_updates, usage_.param_updates);
    r.snapshot_bytes = remaining_of(cfg_.max_snapshot_bytes, usage_.snapshot_bytes_written);
    r.memory_bytes = remaining_of(cfg_.max_memory_bytes, usage_.peak_memory_bytes);
    return r;
}

void BudgetAccountant::write(ByteWriter& out) const {
    out.u32(kBudgetSerializeVersion);
    out.u64(cfg_.max_steps);
    out.u64(cfg_.max_examples_seen);
    out.u64(cfg_.max_param_updates);
    out.u64(cfg_.max_replay_draws);
    out.u64(cfg_.max_tokens);
    out.u64(cfg_.max_snapshot_bytes);
    out.u64(cfg_.max_memory_bytes);
    out.u64(usage_.steps);
    out.u64(usage_.examples_seen);
    out.u64(usage_.param_updates);
    out.u64(usage_.replay_draws);
    out.u64(usage_.tokens);
    out.u64(usage_.snapshot_bytes_written);
    out.u64(usage_.snapshot_bytes_current);
    out.u64(usage_.peak_memory_bytes);
}

bool BudgetAccountant::read(ByteReader& in) {
    const uint32_t version = in.u32();
    if (!in.ok() || version != kBudgetSerializeVersion) {
        return false;
    }
    BudgetConfig cfg;
    cfg.max_steps = in.u64();
    cfg.max_examples_seen = in.u64();
    cfg.max_param_updates = in.u64();
    cfg.max_replay_draws = in.u64();
    cfg.max_tokens = in.u64();
    cfg.max_snapshot_bytes = in.u64();
    cfg.max_memory_bytes = in.u64();
    BudgetUsage usage;
    usage.steps = in.u64();
    usage.examples_seen = in.u64();
    usage.param_updates = in.u64();
    usage.replay_draws = in.u64();
    usage.tokens = in.u64();
    usage.snapshot_bytes_written = in.u64();
    usage.snapshot_bytes_current = in.u64();
    usage.peak_memory_bytes = in.u64();
    if (!in.ok()) {
        return false;
    }
    if (usage.snapshot_bytes_current > usage.snapshot_bytes_written) {
        return false;
    }
    if (usage.peak_memory_bytes < usage.snapshot_bytes_current) {
        return false;
    }
    cfg_ = cfg;
    usage_ = usage;
    return true;
}

std::vector<uint8_t> BudgetAccountant::serialize() const {
    ByteWriter w;
    write(w);
    return w.data;
}

bool BudgetAccountant::deserialize(const std::vector<uint8_t>& bytes,
                                   std::string* error) {
    ByteReader r(bytes);
    BudgetAccountant tmp;
    if (!tmp.read(r) || !r.empty_left()) {
        if (error) {
            *error = "budget: failed to decode serialized state";
        }
        return false;
    }
    *this = std::move(tmp);
    return true;
}

}  // namespace qwan::train::online
