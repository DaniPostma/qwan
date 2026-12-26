#pragma once

// A10 (Run 3) — Integration bridges for KV caches and latent reasoning loops.
// Both adapters are thin, dependency-free wrappers over FastWeightStore so the
// runtime attention and reasoning components do not need to include the store.

#include "fastweight_store.hpp"

#include <cstddef>
#include <cstdint>
#include <string>
#include <unordered_map>
#include <vector>

namespace qwan::train::fastweights {

// Binds fast-weight blocks to KV-cache layers. A layer append writes the
// (key -> value) association into the bound block; a query reads from it; a
// KV reset forwards to FastWeightStore::notify_kv_reset() so OnKvReset blocks
// clear at the same boundary as the KV cache itself.
class FastWeightKvBridge {
public:
    explicit FastWeightKvBridge(FastWeightStore* store = nullptr)
        : store_(store) {}

    void attach(FastWeightStore* store) {
        store_ = store;
        bindings_.clear();
    }
    FastWeightStore* store() const { return store_; }

    bool bind_layer(uint32_t layer, uint32_t entry_id, FastWeightError* error = nullptr);
    bool unbind_layer(uint32_t layer);
    int entry_for_layer(uint32_t layer) const;
    std::size_t binding_count() const { return bindings_.size(); }

    FastWeightWriteResult on_kv_append(uint32_t layer, const float* key,
                                       std::size_t key_len, const float* value,
                                       std::size_t value_len);
    FastWeightReadResult read_layer(uint32_t layer, const float* query,
                                    std::size_t query_len, float* out,
                                    std::size_t out_len);

    // layer == kNoLayer resets every OnKvReset block; otherwise blocks on that
    // layer (or blocks with layer_index == kNoLayer) are reset.
    void on_kv_reset(uint32_t layer = kNoLayer);
    // Stronger per-slot reset hook: resets the bound entry for the layer.
    void on_kv_slot_reset(uint32_t layer, uint32_t entry_id);

private:
    FastWeightStore* store_ = nullptr;
    std::unordered_map<uint32_t, uint32_t> bindings_;
};

// Adapts a fast-weight block to a latent-reasoning loop:
//   - read_modulation(): latent state -> modulation vector added to hidden
//   - write_transition(): stores the association latent_pre -> latent_post
//   - reset(): notifies the store of a latent reset boundary
class FastWeightLatentAdapter {
public:
    explicit FastWeightLatentAdapter(FastWeightStore* store = nullptr)
        : store_(store) {}

    void attach(FastWeightStore* store) {
        store_ = store;
        entry_id_ = 0;
        bound_ = false;
    }

    bool bind_entry(uint32_t entry_id, FastWeightError* error = nullptr);
    void unbind() { bound_ = false; }
    bool bound() const { return bound_; }
    uint32_t entry_id() const { return entry_id_; }

    FastWeightReadResult read_modulation(const float* latent,
                                         std::size_t latent_len, float* out,
                                         std::size_t out_len);
    FastWeightWriteResult write_transition(const float* latent_pre,
                                           std::size_t pre_len,
                                           const float* latent_post,
                                           std::size_t post_len);
    // Adds alpha * read_modulation(latent) into hidden in place. Requires the
    // entry value_dim to equal hidden_len.
    FastWeightReadResult modulate_hidden(const float* latent,
                                         std::size_t latent_len, float* hidden,
                                         std::size_t hidden_len, float alpha);

    void reset() {
        if (store_ != nullptr) {
            store_->notify_latent_reset();
        }
    }

private:
    FastWeightStore* store_ = nullptr;
    uint32_t entry_id_ = 0;
    bool bound_ = false;
};

}  // namespace qwan::train::fastweights
