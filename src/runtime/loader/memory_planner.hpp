// Arena memory planner for QWAN runtime activations and workspace.
#pragma once

#include <cstdint>
#include <string>
#include <unordered_map>
#include <vector>

namespace qwan {
namespace runtime {

struct SlotRequest {
    uint64_t id = 0;
    uint64_t size = 0;
    uint64_t alignment = 64;
    uint64_t first_use = 0;  // inclusive execution step
    uint64_t last_use = 0;   // inclusive execution step
};

struct PlannedSlot {
    uint64_t id = 0;
    uint64_t offset = 0;
    uint64_t size = 0;
    uint64_t alignment = 64;
    uint64_t first_use = 0;
    uint64_t last_use = 0;
    bool reused_storage = false;
    uint32_t storage_group = 0;
};

struct PlanOptions {
    uint64_t base_alignment = 64;
    uint64_t workspace_size = 0;
    uint64_t extra_bytes = 0;
    bool reuse = true;
    bool zero_initialize = false;
    // If nonzero, the plan must fit within this exact arena size.
    uint64_t fixed_arena_size = 0;
};

struct MemoryPlan {
    std::vector<PlannedSlot> slots;
    std::unordered_map<uint64_t, size_t> slot_index;
    uint64_t activation_bytes = 0;
    uint64_t workspace_offset = 0;
    uint64_t workspace_size = 0;
    uint64_t arena_size = 0;
    uint64_t peak_live_bytes = 0;
    uint64_t total_requested_bytes = 0;
    uint64_t saved_bytes = 0;
    uint32_t reuse_events = 0;
    uint64_t slot_count = 0;
    bool feasible = true;
    std::string error;

    bool find_slot(uint64_t id, PlannedSlot& out) const {
        auto it = slot_index.find(id);
        if (it == slot_index.end()) return false;
        out = slots[it->second];
        return true;
    }
    // Deterministic, human-readable plan report.
    std::string report() const;
};

class MemoryPlanner {
public:
    MemoryPlanner() = default;
    explicit MemoryPlanner(PlanOptions options) : options_(options) {}

    void set_options(const PlanOptions& options) { options_ = options; }
    const PlanOptions& options() const { return options_; }

    // Plan slots from liveness intervals. Deterministic for a given request set.
    bool plan(const std::vector<SlotRequest>& requests, MemoryPlan& out) const;
    bool plan(const std::vector<SlotRequest>& requests, MemoryPlan& out,
              std::string& error) const;

private:
    PlanOptions options_;
};

// Bump/free-list arena. The backing store is allocated once in init(); allocate
// and free never allocate heap memory on the hot path (free-list is pre-sized).
class Arena {
public:
    struct Allocation {
        uint64_t offset = 0;
        uint64_t size = 0;
        bool valid = false;
    };

    Arena() = default;
    ~Arena();
    Arena(const Arena&) = delete;
    Arena& operator=(const Arena&) = delete;
    Arena(Arena&& other) noexcept;
    Arena& operator=(Arena&& other) noexcept;

    bool init(uint64_t capacity, uint64_t base_alignment = 64, std::string* error = nullptr);
    void reset();

    // Returns an aligned allocation or {valid=false} when out of memory.
    Allocation allocate(uint64_t size, uint64_t alignment = 64);
    bool free(const Allocation& allocation);

    uint8_t* base() { return base_; }
    const uint8_t* base() const { return base_; }
    uint8_t* ptr(const Allocation& a) { return a.valid ? base_ + a.offset : nullptr; }
    const uint8_t* ptr(const Allocation& a) const {
        return a.valid ? base_ + a.offset : nullptr;
    }
    uint8_t* ptr_at(uint64_t offset, uint64_t size = 0) {
        if (!base_ || offset > capacity_ || size > capacity_ - offset) return nullptr;
        return base_ + offset;
    }
    const uint8_t* ptr_at(uint64_t offset, uint64_t size = 0) const {
        if (!base_ || offset > capacity_ || size > capacity_ - offset) return nullptr;
        return base_ + offset;
    }

    uint64_t capacity() const { return capacity_; }
    uint64_t used_bytes() const { return bump_; }
    uint64_t active_bytes() const { return active_; }
    uint64_t peak_bytes() const { return peak_; }
    size_t free_block_count() const { return free_.size(); }
    bool initialized() const { return capacity_ > 0 && base_ != nullptr; }

private:
    struct Block {
        uint64_t offset = 0;
        uint64_t size = 0;
    };

    void insert_free_block(uint64_t offset, uint64_t size);
    uint8_t* base_ = nullptr;
    uint64_t capacity_ = 0;
    uint64_t alignment_ = 64;
    uint64_t bump_ = 0;
    uint64_t active_ = 0;
    uint64_t peak_ = 0;
    std::vector<Block> free_;
};

} // namespace runtime
} // namespace qwan
