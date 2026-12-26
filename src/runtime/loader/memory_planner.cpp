#include "memory_planner.hpp"
#include "format_internal.hpp"

#include <algorithm>
#include <iomanip>
#include <new>
#include <sstream>

namespace qwan {
namespace runtime {

std::string MemoryPlan::report() const {
    std::ostringstream os;
    os << "MemoryPlan " << (feasible ? "OK" : "FAILED");
    if (!feasible && !error.empty()) os << " (" << error << ")";
    os << ": slots=" << slot_count << " arena=" << arena_size
       << " activations=" << activation_bytes << " workspace_off=" << workspace_offset
       << " workspace=" << workspace_size << " peak_live=" << peak_live_bytes
       << " requested=" << total_requested_bytes << " saved=" << saved_bytes
       << " reuse_events=" << reuse_events << "\n";
    for (const PlannedSlot& s : slots) {
        os << "  slot id=" << s.id << " off=" << s.offset << " size=" << s.size
           << " align=" << s.alignment << " live=[" << s.first_use << "," << s.last_use
           << "]" << (s.reused_storage ? " reused" : "") << "\n";
    }
    return os.str();
}

bool MemoryPlanner::plan(const std::vector<SlotRequest>& requests, MemoryPlan& out,
                         std::string& error) const {
    out = MemoryPlan{};
    error.clear();

    const uint64_t base_align = options_.base_alignment == 0 ? 64 : options_.base_alignment;
    if (!wire::is_power_of_two(base_align)) {
        out.feasible = false;
        out.error = "base_alignment must be a power of two";
        error = out.error;
        return false;
    }

    std::vector<SlotRequest> reqs;
    reqs.reserve(requests.size());
    for (const SlotRequest& r : requests) {
        SlotRequest n = r;
        if (n.alignment == 0) n.alignment = base_align;
        if (!wire::is_power_of_two(n.alignment)) {
            out.feasible = false;
            out.error = "slot alignment must be a power of two";
            error = out.error;
            return false;
        }
        if (n.last_use < n.first_use) n.last_use = n.first_use;
        reqs.push_back(n);
    }

    std::sort(reqs.begin(), reqs.end(), [](const SlotRequest& a, const SlotRequest& b) {
        if (a.first_use != b.first_use) return a.first_use < b.first_use;
        return a.id < b.id;
    });

    struct LiveBlock {
        uint64_t offset = 0;
        uint64_t size = 0;
        uint64_t last_use = 0;
    };
    std::vector<LiveBlock> live;
    live.reserve(reqs.size());
    std::vector<LiveBlock> free_blocks;
    free_blocks.reserve(reqs.size() * 2 + 4);

    auto add_free = [&free_blocks](uint64_t off, uint64_t size) {
        if (size == 0) return;
        // Insert sorted by offset and coalesce adjacent ranges.
        LiveBlock nb{off, size, 0};
        auto it = std::lower_bound(free_blocks.begin(), free_blocks.end(), nb,
                                   [](const LiveBlock& a, const LiveBlock& b) {
                                       return a.offset < b.offset;
                                   });
        it = free_blocks.insert(it, nb);
        if (it + 1 != free_blocks.end() && it->offset + it->size == (it + 1)->offset) {
            it->size += (it + 1)->size;
            free_blocks.erase(it + 1);
        }
        if (it != free_blocks.begin()) {
            auto prev = it - 1;
            if (prev->offset + prev->size == it->offset) {
                prev->size += it->size;
                free_blocks.erase(it);
            }
        }
    };

    uint64_t bump = 0;
    uint64_t live_bytes = 0;
    uint64_t peak_live = 0;
    uint64_t total_requested = 0;
    uint32_t reuse_events = 0;
    uint32_t group_counter = 0;

    out.slots.reserve(reqs.size());

    for (const SlotRequest& r : reqs) {
        // Release intervals that ended strictly before this request's first use.
        auto keep = live.begin();
        for (auto it = live.begin(); it != live.end(); ++it) {
            if (it->last_use < r.first_use) {
                live_bytes -= it->size;
                if (options_.reuse) add_free(it->offset, it->size);
            } else {
                if (keep != it) *keep = *it;
                ++keep;
            }
        }
        live.erase(keep, live.end());

        uint64_t chosen_off = 0;
        bool placed = false;
        bool reused = false;
        size_t chosen_block = 0;
        uint64_t aligned_start = 0;

        if (options_.reuse) {
            // Best fit among free blocks.
            uint64_t best_block_size = UINT64_MAX;
            for (size_t i = 0; i < free_blocks.size(); ++i) {
                const LiveBlock& fb = free_blocks[i];
                uint64_t start = 0;
                if (!wire::align_up(fb.offset, r.alignment, start)) continue;
                if (start > fb.offset + fb.size) continue;
                if (r.size > fb.offset + fb.size - start) continue;
                if (fb.size < best_block_size) {
                    best_block_size = fb.size;
                    chosen_block = i;
                    aligned_start = start;
                    chosen_off = start;
                    placed = true;
                    reused = true;
                }
            }
        }

        if (!placed) {
            uint64_t top = 0;
            if (!wire::align_up(bump, r.alignment, top) || top > UINT64_MAX - r.size) {
                out.feasible = false;
                out.error = "arena offset overflow";
                error = out.error;
                return false;
            }
            chosen_off = top;
            bump = top + r.size;
        } else {
            LiveBlock fb = free_blocks[chosen_block];
            free_blocks.erase(free_blocks.begin() + (std::ptrdiff_t)chosen_block);
            // Preserve leading and trailing fragments.
            if (aligned_start > fb.offset) {
                add_free(fb.offset, aligned_start - fb.offset);
            }
            uint64_t end = aligned_start + r.size;
            uint64_t fb_end = fb.offset + fb.size;
            if (end < fb_end) add_free(end, fb_end - end);
        }

        PlannedSlot slot;
        slot.id = r.id;
        slot.offset = chosen_off;
        slot.size = r.size;
        slot.alignment = r.alignment;
        slot.first_use = r.first_use;
        slot.last_use = r.last_use;
        slot.reused_storage = reused;
        slot.storage_group = reused ? 0 : ++group_counter;
        if (reused) ++reuse_events;
        out.slot_index[slot.id] = out.slots.size();
        out.slots.push_back(slot);

        live.push_back(LiveBlock{chosen_off, r.size, r.last_use});
        live_bytes += r.size;
        if (live_bytes > peak_live) peak_live = live_bytes;
        total_requested += r.size;
    }

    uint64_t activation_bytes = 0;
    if (!wire::align_up(bump, base_align, activation_bytes)) {
        out.feasible = false;
        out.error = "activation arena size overflow";
        error = out.error;
        return false;
    }

    uint64_t ws = options_.workspace_size;
    if (options_.extra_bytes > UINT64_MAX - ws) {
        out.feasible = false;
        out.error = "workspace size overflow";
        error = out.error;
        return false;
    }
    ws += options_.extra_bytes;

    uint64_t ws_off = activation_bytes;
    uint64_t needed = 0;
    if (!wire::checked_add(activation_bytes, ws, needed) ||
        !wire::align_up(needed, base_align, needed)) {
        out.feasible = false;
        out.error = "arena size overflow";
        error = out.error;
        return false;
    }

    if (options_.fixed_arena_size != 0) {
        if (options_.fixed_arena_size < needed) {
            out.feasible = false;
            out.error = "fixed_arena_size is smaller than required arena";
            error = out.error;
            return false;
        }
        out.arena_size = options_.fixed_arena_size;
    } else {
        out.arena_size = needed;
    }

    out.activation_bytes = activation_bytes;
    out.workspace_offset = ws_off;
    out.workspace_size = ws;
    out.peak_live_bytes = peak_live;
    out.total_requested_bytes = total_requested;
    out.saved_bytes = total_requested > activation_bytes
                          ? total_requested - activation_bytes
                          : 0;
    out.reuse_events = reuse_events;
    out.slot_count = out.slots.size();
    out.feasible = true;
    return true;
}

bool MemoryPlanner::plan(const std::vector<SlotRequest>& requests, MemoryPlan& out) const {
    std::string err;
    return plan(requests, out, err);
}

// ---- Arena -----------------------------------------------------------------

Arena::~Arena() {
    if (base_) ::operator delete(base_, std::align_val_t(alignment_));
}

Arena::Arena(Arena&& other) noexcept
    : base_(other.base_),
      capacity_(other.capacity_),
      alignment_(other.alignment_),
      bump_(other.bump_),
      active_(other.active_),
      peak_(other.peak_),
      free_(std::move(other.free_)) {
    other.base_ = nullptr;
    other.capacity_ = 0;
    other.bump_ = 0;
    other.active_ = 0;
    other.peak_ = 0;
    other.free_.clear();
}

Arena& Arena::operator=(Arena&& other) noexcept {
    if (this != &other) {
        if (base_) ::operator delete(base_, std::align_val_t(alignment_));
        base_ = other.base_;
        capacity_ = other.capacity_;
        alignment_ = other.alignment_;
        bump_ = other.bump_;
        active_ = other.active_;
        peak_ = other.peak_;
        free_ = std::move(other.free_);
        other.base_ = nullptr;
        other.capacity_ = 0;
        other.bump_ = 0;
        other.active_ = 0;
        other.peak_ = 0;
        other.free_.clear();
    }
    return *this;
}

bool Arena::init(uint64_t capacity, uint64_t base_alignment, std::string* error) {
    if (base_) {
        ::operator delete(base_, std::align_val_t(alignment_));
        base_ = nullptr;
    }
    capacity_ = 0;
    bump_ = 0;
    active_ = 0;
    peak_ = 0;
    free_.clear();
    if (error) error->clear();
    if (base_alignment < alignof(std::max_align_t)) base_alignment = 64;
    if (!wire::is_power_of_two(base_alignment)) {
        if (error) *error = "arena alignment must be a power of two";
        return false;
    }
    alignment_ = base_alignment;
    if (capacity == 0) {
        return true;
    }
    uint64_t rounded = 0;
    if (!wire::align_up(capacity, alignment_, rounded) || rounded > (uint64_t)SIZE_MAX) {
        if (error) *error = "arena capacity overflow";
        return false;
    }
    try {
        base_ = static_cast<uint8_t*>(::operator new((size_t)rounded,
                                                     std::align_val_t(alignment_)));
    } catch (const std::bad_alloc&) {
        if (error) *error = "arena allocation failed";
        return false;
    }
    capacity_ = rounded;
    free_.reserve(256);
    return true;
}

void Arena::reset() {
    bump_ = 0;
    active_ = 0;
    free_.clear();
}

void Arena::insert_free_block(uint64_t offset, uint64_t size) {
    if (size == 0) return;
    Block nb{offset, size};
    auto it = std::lower_bound(free_.begin(), free_.end(), nb,
                               [](const Block& a, const Block& b) {
                                   return a.offset < b.offset;
                               });
    it = free_.insert(it, nb);
    if (it + 1 != free_.end() && it->offset + it->size == (it + 1)->offset) {
        it->size += (it + 1)->size;
        free_.erase(it + 1);
    }
    if (it != free_.begin()) {
        auto prev = it - 1;
        if (prev->offset + prev->size == it->offset) {
            prev->size += it->size;
            free_.erase(it);
        }
    }
}

Arena::Allocation Arena::allocate(uint64_t size, uint64_t alignment) {
    Allocation result;
    if (!wire::is_power_of_two(alignment)) return result;
    if (!base_ && capacity_ == 0) {
        if (size != 0) return result;
        result.valid = true;
        return result;
    }
    if (size > capacity_) return result;

    // Try the free list first (best fit).
    size_t best_idx = SIZE_MAX;
    uint64_t best_start = 0;
    uint64_t best_block_size = UINT64_MAX;
    for (size_t i = 0; i < free_.size(); ++i) {
        uint64_t start = 0;
        if (!wire::align_up(free_[i].offset, alignment, start)) continue;
        if (start > free_[i].offset + free_[i].size) continue;
        if (size > free_[i].offset + free_[i].size - start) continue;
        if (free_[i].size < best_block_size) {
            best_block_size = free_[i].size;
            best_idx = i;
            best_start = start;
        }
    }
    uint64_t chosen = 0;
    if (best_idx != SIZE_MAX) {
        Block b = free_[best_idx];
        free_.erase(free_.begin() + (std::ptrdiff_t)best_idx);
        if (best_start > b.offset) insert_free_block(b.offset, best_start - b.offset);
        uint64_t end = best_start + size;
        uint64_t b_end = b.offset + b.size;
        if (end < b_end) insert_free_block(end, b_end - end);
        chosen = best_start;
    } else {
        uint64_t top = 0;
        if (!wire::align_up(bump_, alignment, top)) return result;
        if (top > capacity_ || size > capacity_ - top) return result;
        chosen = top;
        bump_ = top + size;
        if (bump_ > peak_) peak_ = bump_;
    }
    active_ += size;
    result.offset = chosen;
    result.size = size;
    result.valid = true;
    return result;
}

bool Arena::free(const Allocation& allocation) {
    if (!allocation.valid || allocation.size == 0) return allocation.valid;
    if (allocation.offset > capacity_ || allocation.size > capacity_ - allocation.offset) {
        return false;
    }
    if (allocation.size > active_) return false;
    active_ -= allocation.size;
    insert_free_block(allocation.offset, allocation.size);
    return true;
}

} // namespace runtime
} // namespace qwan
