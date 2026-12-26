#pragma once

// A10 (Run 3) — Fast-weight store: owns blocks, session/reset policies,
// ephemeral vs persisted lifetime, hooks, budgets and accounting.

#include "fastweight_memory.hpp"
#include "fastweight_types.hpp"

#include <cstddef>
#include <cstdint>
#include <functional>
#include <string>
#include <utility>
#include <vector>

namespace qwan::train::fastweights {

struct FastWeightHooks {
    std::function<void(uint32_t entry_id, const FloatView& key)> on_before_read;
    std::function<void(uint32_t entry_id, const FloatView& key, const FloatView& out)>
        on_after_read;
    std::function<void(uint32_t entry_id, const FloatView& key, const FloatView& target)>
        on_before_write;
    std::function<void(uint32_t entry_id, const FloatView& key, const FloatView& target,
                       float error_norm)>
        on_after_write;
    std::function<void(uint32_t entry_id, ResetPolicy policy, const char* reason)>
        on_reset;
    std::function<void(uint64_t session_id)> on_session_begin;
    std::function<void(uint64_t session_id)> on_session_end;
};

class FastWeightStore {
public:
    FastWeightStore() = default;
    explicit FastWeightStore(FastWeightConfig config);

    // Validates and installs configuration. If entries already exist, every
    // entry is revalidated against the new limits (and current memory must
    // still fit).
    bool configure(const FastWeightConfig& config, FastWeightError* error = nullptr);
    const FastWeightConfig& config() const { return cfg_; }

    bool enabled() const { return cfg_.enabled; }
    void set_enabled(bool enabled) { cfg_.enabled = enabled; }

    // Entry lifecycle. Entry IDs are stable indices in insertion order until
    // remove_entry() shifts subsequent IDs.
    bool add_entry(FastWeightEntryConfig entry_config, uint32_t* out_id = nullptr,
                   FastWeightError* error = nullptr);
    bool remove_entry(uint32_t entry_id, FastWeightError* error = nullptr);
    int find_entry(const std::string& name) const;

    std::size_t entry_count() const { return entries_.size(); }
    bool has_entry(uint32_t entry_id) const { return entry_id < entries_.size(); }
    FastWeightEntry* entry_at(uint32_t entry_id);
    const FastWeightEntry* entry_at(uint32_t entry_id) const;

    // Inference-time operations. Both enforce enabled/frozen/budget rules and
    // emit hooks. `read` writes entry.value_dim floats into out; `write` runs
    // one gradient step on the association key -> target.
    FastWeightReadResult read(uint32_t entry_id, const float* key, std::size_t key_len,
                              float* out, std::size_t out_len);
    FastWeightReadResult read_vec(uint32_t entry_id, const std::vector<float>& key,
                                  std::vector<float>& out);
    FastWeightWriteResult write(uint32_t entry_id, const float* key, std::size_t key_len,
                                const float* target, std::size_t target_len);
    FastWeightWriteResult write_vec(uint32_t entry_id, const std::vector<float>& key,
                                    const std::vector<float>& target);

    // Convenience by name (returns -1 in id if not found).
    FastWeightReadResult read_named(const std::string& name, const float* key,
                                    std::size_t key_len, float* out, std::size_t out_len);
    FastWeightWriteResult write_named(const std::string& name, const float* key,
                                      std::size_t key_len, const float* target,
                                      std::size_t target_len);

    // Session / turn / reset lifecycle.
    bool begin_session(uint64_t session_id, FastWeightError* error = nullptr);
    void end_session();
    bool in_session() const { return session_active_; }
    uint64_t session_id() const { return current_session_id_; }
    uint64_t session_counter() const { return session_counter_; }
    void begin_turn();
    void end_turn();
    uint64_t turn_index() const { return turn_index_; }

    void begin_inference_step();
    uint64_t step_flops() const { return step_flops_; }

    void notify_kv_reset(uint32_t layer = kNoLayer);
    void notify_latent_reset();
    void reset_entry(uint32_t entry_id);
    void reset_all();
    std::size_t reset_entries_with_policy(ResetPolicy policy, uint32_t layer,
                                          const char* reason);

    // Hooks and accounting.
    void set_hooks(FastWeightHooks hooks) { hooks_ = std::move(hooks); }
    const FastWeightHooks& hooks() const { return hooks_; }

    MemoryAccounting memory_accounting() const;
    ComputeAccounting compute_accounting() const { return compute_; }
    const FastWeightStats& stats() const { return stats_; }
    uint64_t peak_memory_bytes() const { return peak_memory_bytes_; }

    // Snapshot/restore for serialization and session persistence. By default
    // only Persisted entries are included; pass include_ephemeral=true (or set
    // config.serialize_ephemeral) to capture scratch state too.
    bool snapshot(FastWeightBundle& out, bool include_ephemeral = false,
                  FastWeightError* error = nullptr) const;
    bool restore(const FastWeightBundle& bundle, FastWeightError* error = nullptr);

    // Validates a serialized/distributed bundle against this store's config
    // without mutating the store (useful for qbin validation).
    bool validate_bundle(const FastWeightBundle& bundle, FastWeightError* error = nullptr) const;

    // Drops ephemeral entries (returns number removed) while keeping persisted
    // blocks and their IDs compacted.
    std::size_t prune_ephemeral();

private:
    void apply_reset(FastWeightEntry& entry, const char* reason,
                     ResetPolicy policy_override = ResetPolicy::Manual);
    void recompute_peak_memory();
    std::size_t count_reset_policy(ResetPolicy policy, uint32_t layer) const;
    bool budget_ok(uint64_t ops, FastWeightError* error, bool count_rejection);

    FastWeightConfig cfg_;
    std::vector<FastWeightEntry> entries_;
    FastWeightHooks hooks_;
    FastWeightStats stats_;
    ComputeAccounting compute_;
    MemoryAccounting memory_;
    uint64_t peak_memory_bytes_ = 0;
    uint64_t step_flops_ = 0;
    uint64_t session_counter_ = 0;
    uint64_t current_session_id_ = 0;
    uint64_t turn_index_ = 0;
    bool session_active_ = false;
    bool session_id_explicit_ = false;
};

}  // namespace qwan::train::fastweights
