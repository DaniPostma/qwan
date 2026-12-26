// KV cache slot pool and integration hooks for the continuous-batching
// scheduler.
//
// The scheduler manages logical KV slots (fixed `max_batch` slot ids). The
// concrete `KvCacheHooks` adapter bridges those slots to
// qwan::runtime::attention::KvCache, including host-memory snapshot/restore for
// swap preemption. A null hooks pointer is valid: the pool then tracks slot
// ownership/capacity logically for tests and dry-run planning.
#pragma once

#include <cstdint>
#include <vector>

#include "scheduler_types.hpp"

namespace qwan {
namespace runtime {

namespace attention {
class KvCache;
}

namespace scheduling {

// Host copy of a slot's KV state. Flattened per layer as
// [token_count, Hkv, Dhead] float32, matching attention::KvCache layout.
struct KvSlotSnapshot {
    uint64_t request_id = 0;
    uint64_t token_count = 0;
    uint32_t layers = 0;
    std::vector<uint64_t> layer_lengths;
    std::vector<std::vector<float>> keys;
    std::vector<std::vector<float>> values;

    uint64_t bytes() const {
        uint64_t total = 0;
        for (const auto& v : keys) total += static_cast<uint64_t>(v.size()) * sizeof(float);
        for (const auto& v : values) total += static_cast<uint64_t>(v.size()) * sizeof(float);
        return total;
    }
    bool empty() const { return token_count == 0 || layers == 0; }
};

class KvHooks {
public:
    virtual ~KvHooks() = default;

    // Clears logical token lengths for `slot` (storage may be retained).
    virtual bool reset_slot(int slot) = 0;

    // Ensures `slot` can hold at least `tokens` tokens.
    virtual bool ensure_capacity(int slot, uint64_t tokens) = 0;

    // Number of tokens per slot currently allocated by the backing cache.
    virtual uint64_t capacity(int slot) const = 0;

    // Copies the live KV state of `slot` into `out`.
    virtual bool snapshot_slot(int slot, KvSlotSnapshot& out) = 0;

    // Resets `slot` and restores a snapshot into it.
    virtual bool restore_slot(int slot, const KvSlotSnapshot& in) = 0;
};

// Adapter over attention::KvCache. The cache must be initialized and its
// max_batch must be >= the pool's slot count.
class KvCacheHooks final : public KvHooks {
public:
    explicit KvCacheHooks(attention::KvCache* cache) : cache_(cache) {}
    explicit KvCacheHooks(attention::KvCache& cache) : cache_(&cache) {}

    bool reset_slot(int slot) override;
    bool ensure_capacity(int slot, uint64_t tokens) override;
    uint64_t capacity(int slot) const override;
    bool snapshot_slot(int slot, KvSlotSnapshot& out) override;
    bool restore_slot(int slot, const KvSlotSnapshot& in) override;

    attention::KvCache* cache() const { return cache_; }

private:
    bool valid_slot(int slot) const;
    attention::KvCache* cache_ = nullptr;
};

struct KvSlotInfo {
    int slot_id = -1;
    uint64_t owner_id = 0;  // 0 = free
    uint64_t tokens_used = 0;
    uint64_t reserved_tokens = 0;
    uint64_t last_use_seq = 0;
};

struct KvPoolStats {
    uint32_t slots = 0;
    uint32_t used_slots = 0;
    uint32_t free_slots = 0;
    uint64_t max_tokens_per_slot = 0;
    uint64_t resident_tokens = 0;
    uint64_t reserved_tokens = 0;
    uint64_t max_reserved_tokens = 0;
    uint64_t evictions = 0;
    uint64_t swaps_out = 0;
    uint64_t swaps_in = 0;
    uint64_t restore_failures = 0;
};

class KvSlotPool {
public:
    KvSlotPool() = default;

    bool initialize(uint32_t num_slots, uint64_t max_tokens_per_slot,
                    KvHooks* hooks = nullptr);
    void attach_hooks(KvHooks* hooks) { hooks_ = hooks; }
    KvHooks* hooks() const { return hooks_; }
    bool initialized() const { return initialized_; }

    uint32_t num_slots() const { return num_slots_; }
    uint64_t max_tokens_per_slot() const { return max_tokens_per_slot_; }

    // Acquires the lowest-id free slot for `owner_id` and ensures at least
    // `desired_tokens` capacity. Returns slot id or -1. If the owner already
    // holds a slot, that slot is returned after growing capacity.
    int acquire(uint64_t owner_id, uint64_t desired_tokens, uint64_t use_seq,
                bool* out_of_capacity = nullptr);

    int find_slot_by_owner(uint64_t owner_id) const;

    // Frees `slot`. When `evict` is true the backing hook is reset.
    bool release(int slot, bool evict = true);

    // Ensures capacity and updates reserved_tokens for an owned slot.
    bool grow(int slot, uint64_t desired_tokens);

    // Records the actual number of KV tokens present in a slot.
    bool note_token_append(int slot, uint64_t tokens_used);

    // Snapshots the slot to host memory, then frees it (swap out).
    bool snapshot_and_release(int slot, KvSlotSnapshot& out);

    // Acquires a free slot for `owner_id` and restores `snap` into it.
    // Returns the slot id or -1; restore failures are counted and the slot is
    // returned to the free list.
    int restore(uint64_t owner_id, const KvSlotSnapshot& snap,
                uint64_t use_seq);

    uint64_t resident_tokens() const;
    uint64_t reserved_tokens() const;
    uint64_t max_reserved_tokens() const;
    uint32_t used_slots() const;
    uint32_t free_slots() const;

    bool slot_info(int slot, KvSlotInfo& out) const;
    std::vector<KvSlotInfo> slots() const;
    KvPoolStats stats() const;
    void reset(bool reset_hooks = true);

private:
    void clear_record(int slot);

    bool initialized_ = false;
    uint32_t num_slots_ = 0;
    uint64_t max_tokens_per_slot_ = 0;
    KvHooks* hooks_ = nullptr;
    std::vector<KvSlotInfo> slots_;
    uint64_t evictions_ = 0;
    uint64_t swaps_out_ = 0;
    uint64_t swaps_in_ = 0;
    uint64_t restore_failures_ = 0;
};

}  // namespace scheduling
}  // namespace runtime
}  // namespace qwan
