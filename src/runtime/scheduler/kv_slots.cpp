#include "kv_slots.hpp"

#include <algorithm>
#include <utility>

#include "../attention/kv_cache.hpp"

namespace qwan {
namespace runtime {
namespace scheduling {

// ---- KvCacheHooks ----------------------------------------------------------

bool KvCacheHooks::valid_slot(int slot) const {
    if (!cache_ || !cache_->initialized()) return false;
    if (slot < 0 || slot >= cache_->config().max_batch) return false;
    return true;
}

bool KvCacheHooks::reset_slot(int slot) {
    if (!valid_slot(slot)) return false;
    cache_->reset_slot(slot);
    return true;
}

bool KvCacheHooks::ensure_capacity(int slot, uint64_t tokens) {
    if (!valid_slot(slot)) return false;
    if (tokens > static_cast<uint64_t>(~static_cast<std::size_t>(0))) return false;
    const auto st = cache_->reserve(static_cast<std::size_t>(tokens));
    return st == attention::Status::Ok;
}

uint64_t KvCacheHooks::capacity(int slot) const {
    if (!valid_slot(slot)) return 0;
    return static_cast<uint64_t>(cache_->capacity());
}

bool KvCacheHooks::snapshot_slot(int slot, KvSlotSnapshot& out) {
    if (!valid_slot(slot)) return false;
    const attention::KvCacheConfig& cfg = cache_->config();
    out = KvSlotSnapshot{};
    out.layers = static_cast<uint32_t>(cfg.num_layers);
    out.layer_lengths.resize(static_cast<std::size_t>(cfg.num_layers), 0);
    out.keys.resize(static_cast<std::size_t>(cfg.num_layers));
    out.values.resize(static_cast<std::size_t>(cfg.num_layers));

    const std::size_t row =
        static_cast<std::size_t>(cfg.num_kv_heads) *
        static_cast<std::size_t>(cfg.head_dim);
    uint64_t max_len = 0;
    for (int l = 0; l < cfg.num_layers; ++l) {
        const int64_t len = cache_->layer_length(l, slot);
        if (len < 0) return false;
        out.layer_lengths[static_cast<std::size_t>(l)] =
            static_cast<uint64_t>(len);
        max_len = std::max<uint64_t>(max_len, static_cast<uint64_t>(len));
    }
    out.token_count = max_len;

    for (int l = 0; l < cfg.num_layers; ++l) {
        const std::size_t li = static_cast<std::size_t>(l);
        const std::size_t len = static_cast<std::size_t>(out.layer_lengths[li]);
        if (len == 0) continue;
        const float* kp = cache_->keys_for(l, slot);
        const float* vp = cache_->values_for(l, slot);
        if (!kp || !vp) return false;
        const std::size_t count = len * row;
        out.keys[li].assign(kp, kp + count);
        out.values[li].assign(vp, vp + count);
    }
    return true;
}

bool KvCacheHooks::restore_slot(int slot, const KvSlotSnapshot& in) {
    if (!valid_slot(slot)) return false;
    const attention::KvCacheConfig& cfg = cache_->config();
    if (in.layers != static_cast<uint32_t>(cfg.num_layers)) return false;
    if (in.layer_lengths.size() != static_cast<std::size_t>(cfg.num_layers) ||
        in.keys.size() != static_cast<std::size_t>(cfg.num_layers) ||
        in.values.size() != static_cast<std::size_t>(cfg.num_layers))
        return false;
    if (in.token_count > 0 &&
        cache_->reserve(static_cast<std::size_t>(in.token_count)) !=
            attention::Status::Ok)
        return false;

    cache_->reset_slot(slot);
    const std::size_t hkv = static_cast<std::size_t>(cfg.num_kv_heads);
    const std::size_t d = static_cast<std::size_t>(cfg.head_dim);
    const std::size_t row = hkv * d;
    for (int l = 0; l < cfg.num_layers; ++l) {
        const std::size_t li = static_cast<std::size_t>(l);
        const std::size_t len = static_cast<std::size_t>(in.layer_lengths[li]);
        if (len == 0) continue;
        if (in.keys[li].size() != len * row ||
            in.values[li].size() != len * row) {
            cache_->reset_slot(slot);
            return false;
        }
        std::vector<std::size_t> shape{len, hkv, d};
        attention::TensorView kv(in.keys[li].data(), shape);
        attention::TensorView vv(in.values[li].data(), shape);
        if (cache_->append(l, slot, kv, vv) != attention::Status::Ok) {
            cache_->reset_slot(slot);
            return false;
        }
    }
    return true;
}

// ---- KvSlotPool ------------------------------------------------------------

bool KvSlotPool::initialize(uint32_t num_slots, uint64_t max_tokens_per_slot,
                            KvHooks* hooks) {
    if (num_slots == 0 || max_tokens_per_slot == 0) return false;
    initialized_ = true;
    num_slots_ = num_slots;
    max_tokens_per_slot_ = max_tokens_per_slot;
    hooks_ = hooks;
    slots_.assign(num_slots, KvSlotInfo{});
    for (uint32_t i = 0; i < num_slots_; ++i) {
        slots_[i].slot_id = static_cast<int>(i);
    }
    evictions_ = 0;
    swaps_out_ = 0;
    swaps_in_ = 0;
    restore_failures_ = 0;
    return true;
}

void KvSlotPool::clear_record(int slot) {
    KvSlotInfo& info = slots_[static_cast<std::size_t>(slot)];
    info.owner_id = 0;
    info.tokens_used = 0;
    info.reserved_tokens = 0;
    info.last_use_seq = 0;
}

int KvSlotPool::acquire(uint64_t owner_id, uint64_t desired_tokens,
                        uint64_t use_seq, bool* out_of_capacity) {
    if (out_of_capacity) *out_of_capacity = false;
    if (!initialized_ || owner_id == 0) return -1;
    if (desired_tokens == 0) desired_tokens = 1;
    if (desired_tokens > max_tokens_per_slot_) {
        if (out_of_capacity) *out_of_capacity = true;
        return -1;
    }

    const int existing = find_slot_by_owner(owner_id);
    if (existing >= 0) {
        if (!grow(existing, desired_tokens)) {
            if (out_of_capacity) *out_of_capacity = true;
            return -1;
        }
        slots_[static_cast<std::size_t>(existing)].last_use_seq = use_seq;
        return existing;
    }

    int chosen = -1;
    for (uint32_t i = 0; i < num_slots_; ++i) {
        if (slots_[i].owner_id == 0) {
            chosen = static_cast<int>(i);
            break;
        }
    }
    if (chosen < 0) {
        if (out_of_capacity) *out_of_capacity = true;
        return -1;
    }
    if (hooks_ && !hooks_->ensure_capacity(chosen, desired_tokens)) {
        if (hooks_) hooks_->reset_slot(chosen);
        if (out_of_capacity) *out_of_capacity = true;
        return -1;
    }
    KvSlotInfo& info = slots_[static_cast<std::size_t>(chosen)];
    info.owner_id = owner_id;
    info.tokens_used = 0;
    info.reserved_tokens = desired_tokens;
    info.last_use_seq = use_seq;
    if (hooks_) hooks_->reset_slot(chosen);
    return chosen;
}

int KvSlotPool::find_slot_by_owner(uint64_t owner_id) const {
    if (!initialized_ || owner_id == 0) return -1;
    for (uint32_t i = 0; i < num_slots_; ++i) {
        if (slots_[i].owner_id == owner_id) return static_cast<int>(i);
    }
    return -1;
}

bool KvSlotPool::release(int slot, bool evict) {
    if (!initialized_ || slot < 0 || static_cast<uint32_t>(slot) >= num_slots_)
        return false;
    KvSlotInfo& info = slots_[static_cast<std::size_t>(slot)];
    const bool was_owned = info.owner_id != 0;
    if (evict && hooks_ && was_owned) hooks_->reset_slot(slot);
    if (was_owned) ++evictions_;
    clear_record(slot);
    return true;
}

bool KvSlotPool::grow(int slot, uint64_t desired_tokens) {
    if (!initialized_ || slot < 0 || static_cast<uint32_t>(slot) >= num_slots_)
        return false;
    if (desired_tokens == 0) desired_tokens = 1;
    if (desired_tokens > max_tokens_per_slot_) return false;
    KvSlotInfo& info = slots_[static_cast<std::size_t>(slot)];
    if (info.owner_id == 0) return false;
    if (hooks_ && !hooks_->ensure_capacity(slot, desired_tokens)) return false;
    if (desired_tokens > info.reserved_tokens) info.reserved_tokens = desired_tokens;
    return true;
}

bool KvSlotPool::note_token_append(int slot, uint64_t tokens_used) {
    if (!initialized_ || slot < 0 || static_cast<uint32_t>(slot) >= num_slots_)
        return false;
    if (tokens_used > max_tokens_per_slot_) return false;
    KvSlotInfo& info = slots_[static_cast<std::size_t>(slot)];
    if (info.owner_id == 0) return false;
    info.tokens_used = tokens_used;
    if (tokens_used > info.reserved_tokens) return grow(slot, tokens_used);
    return true;
}

bool KvSlotPool::snapshot_and_release(int slot, KvSlotSnapshot& out) {
    if (!initialized_ || slot < 0 || static_cast<uint32_t>(slot) >= num_slots_)
        return false;
    KvSlotInfo& info = slots_[static_cast<std::size_t>(slot)];
    if (info.owner_id == 0) return false;
    if (hooks_) {
        if (!hooks_->snapshot_slot(slot, out)) return false;
        hooks_->reset_slot(slot);
    } else {
        out = KvSlotSnapshot{};
        out.token_count = info.tokens_used;
    }
    out.request_id = info.owner_id;
    ++swaps_out_;
    clear_record(slot);
    return true;
}

int KvSlotPool::restore(uint64_t owner_id, const KvSlotSnapshot& snap,
                        uint64_t use_seq) {
    if (!initialized_ || owner_id == 0) return -1;
    if (snap.token_count > max_tokens_per_slot_) return -1;
    bool oom = false;
    const int slot = acquire(owner_id, std::max<uint64_t>(snap.token_count, 1),
                             use_seq, &oom);
    if (slot < 0) return -1;
    if (hooks_ && !hooks_->restore_slot(slot, snap)) {
        ++restore_failures_;
        if (hooks_) hooks_->reset_slot(slot);
        clear_record(slot);
        return -1;
    }
    slots_[static_cast<std::size_t>(slot)].tokens_used = snap.token_count;
    ++swaps_in_;
    return slot;
}

uint64_t KvSlotPool::resident_tokens() const {
    uint64_t total = 0;
    for (const auto& s : slots_) total += s.tokens_used;
    return total;
}

uint64_t KvSlotPool::reserved_tokens() const {
    uint64_t total = 0;
    for (const auto& s : slots_) total += s.reserved_tokens;
    return total;
}

uint64_t KvSlotPool::max_reserved_tokens() const {
    uint64_t mx = 0;
    for (const auto& s : slots_) mx = std::max(mx, s.reserved_tokens);
    return mx;
}

uint32_t KvSlotPool::used_slots() const {
    uint32_t n = 0;
    for (const auto& s : slots_) if (s.owner_id != 0) ++n;
    return n;
}

uint32_t KvSlotPool::free_slots() const {
    return num_slots_ - used_slots();
}

bool KvSlotPool::slot_info(int slot, KvSlotInfo& out) const {
    if (!initialized_ || slot < 0 || static_cast<uint32_t>(slot) >= num_slots_)
        return false;
    out = slots_[static_cast<std::size_t>(slot)];
    return true;
}

std::vector<KvSlotInfo> KvSlotPool::slots() const {
    return slots_;
}

KvPoolStats KvSlotPool::stats() const {
    KvPoolStats st;
    st.slots = num_slots_;
    st.used_slots = used_slots();
    st.free_slots = st.slots - st.used_slots;
    st.max_tokens_per_slot = max_tokens_per_slot_;
    st.resident_tokens = resident_tokens();
    st.reserved_tokens = reserved_tokens();
    st.max_reserved_tokens = max_reserved_tokens();
    st.evictions = evictions_;
    st.swaps_out = swaps_out_;
    st.swaps_in = swaps_in_;
    st.restore_failures = restore_failures_;
    return st;
}

void KvSlotPool::reset(bool reset_hooks) {
    if (reset_hooks && hooks_) {
        for (uint32_t i = 0; i < num_slots_; ++i) {
            if (slots_[i].owner_id != 0) hooks_->reset_slot(static_cast<int>(i));
        }
    }
    for (auto& s : slots_) {
        const int id = s.slot_id;
        s = KvSlotInfo{};
        s.slot_id = id;
    }
    evictions_ = 0;
    swaps_out_ = 0;
    swaps_in_ = 0;
    restore_failures_ = 0;
}

}  // namespace scheduling
}  // namespace runtime
}  // namespace qwan
