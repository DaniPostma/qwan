#pragma once

#include "codec.hpp"
#include "online_types.hpp"

#include <cstddef>
#include <cstdint>
#include <string>
#include <utility>
#include <vector>

namespace qwan::train::online {

struct ReplayEntry {
    OnlineExample example;
    uint64_t entry_id = 0;
    double priority = 1.0;
    uint64_t insertion_order = 0;
    uint64_t sample_count = 0;
    uint64_t last_sample_step = 0;
};

struct ReplaySample {
    OnlineExample example;
    double weight = 1.0;
    double priority = 1.0;
    uint64_t entry_id = 0;
};

// Deterministic experience replay buffer supporting three policies:
//   Reservoir  - uniform reservoir sampling with capacity-bounded eviction.
//   Priority   - proportional (prioritized) sampling with importance weights;
//                updates priority from observed losses via loss^alpha.
//   Stratified - reservoir storage with diversity-preserving eviction and
//                balanced round-robin sampling across task or domain strata.
// All randomness flows through SplitMix64 so replay draws are reproducible
// across sessions when the seed and operations match.
class ReplayBuffer {
public:
    explicit ReplayBuffer(ReplayConfig config = ReplayConfig{}, uint64_t seed = 0);

    const ReplayConfig& config() const { return cfg_; }
    void set_config(const ReplayConfig& cfg);

    void clear();
    void reseed(uint64_t seed);

    // Inserts an example. `priority_hint` < 0 selects the default priority:
    // example.priority for priority replay, otherwise 1.0 (priority replay
    // uses the current max priority for new samples when no hint is given).
    bool add(const OnlineExample& example, double priority_hint = -1.0);

    // Updates stored priorities from observed losses keyed by entry id (the
    // example.id assigned to the stored example). Missing ids are ignored.
    // Returns the number of updated entries.
    std::size_t update_priorities(
        const std::vector<std::pair<uint64_t, double>>& id_losses, uint64_t step = 0);

    // Draws up to `count` samples. Does not return more than stored entries.
    std::vector<ReplaySample> sample(std::size_t count, uint64_t step = 0);

    const std::vector<ReplayEntry>& entries() const { return entries_; }
    std::size_t size() const { return entries_.size(); }
    bool empty() const { return entries_.empty(); }
    double total_priority() const;

    ReplayStats stats() const;
    uint64_t rng_state() const { return rng_.state(); }
    void set_rng_state(uint64_t state) { rng_.set_state(state); }
    uint64_t total_additions() const { return total_additions_; }
    uint64_t total_evictions() const { return total_evictions_; }
    uint64_t total_draws() const { return total_draws_; }
    uint64_t total_priority_updates() const { return total_priority_updates_; }

    // Deterministic persistence used by session files.
    void write(ByteWriter& out) const;
    bool read(ByteReader& in);
    std::vector<uint8_t> serialize() const;
    bool deserialize(const std::vector<uint8_t>& bytes, std::string* error = nullptr);

private:
    ReplayConfig cfg_;
    std::vector<ReplayEntry> entries_;
    SplitMix64 rng_;
    uint64_t total_additions_ = 0;
    uint64_t total_evictions_ = 0;
    uint64_t total_draws_ = 0;
    uint64_t next_entry_id_ = 1;
    uint64_t next_insertion_order_ = 1;
    uint64_t total_priority_updates_ = 0;

    uint32_t stratum_of(const OnlineExample& example) const;
    double default_priority(const OnlineExample& example, double hint) const;
    double clamp_priority(double p) const;
    std::size_t count_in_stratum(uint32_t stratum) const;
    std::size_t find_entry(uint64_t entry_id) const;
    void write_example(ByteWriter& out, const OnlineExample& ex) const;
    bool read_example(ByteReader& in, OnlineExample& ex) const;
};

}  // namespace qwan::train::online
