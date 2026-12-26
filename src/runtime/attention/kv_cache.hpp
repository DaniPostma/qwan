#ifndef QWAN_RUNTIME_ATTENTION_KV_CACHE_HPP
#define QWAN_RUNTIME_ATTENTION_KV_CACHE_HPP

// Deterministic per-layer, per-slot KV cache for incremental decoding and
// batched generation, plus a prefix+current cached attention helper.
//
// Storage layout per layer: [max_batch, capacity_tokens, Hkv, Dhead],
// contiguous float32. Each (layer, slot) tracks its own token length; token
// positions are implicit (0 .. length-1) and appends are strictly sequential.

#include <cstddef>
#include <cstdint>
#include <vector>

#include "attention_types.hpp"

namespace qwan {
namespace runtime {
namespace attention {

class KvCache {
public:
    KvCache() = default;

    // Initializes the cache with the given configuration. Returns
    // Status::InvalidArgument for malformed config and Status::OutOfMemory if
    // allocation fails or the requested initial capacity exceeds max_capacity.
    Status initialize(const KvCacheConfig& cfg);

    // Grows token capacity per slot (preserving all live data). Capacity never
    // shrinks. Returns Status::OutOfMemory if max_capacity would be exceeded.
    Status reserve(std::size_t capacity_tokens);

    bool initialized() const { return initialized_; }
    const KvCacheConfig& config() const { return cfg_; }
    std::size_t capacity() const { return capacity_; }

    // Appends key/value tokens for one layer and slot.
    // keys/values must have the same numel, divisible by (Hkv * Dhead), and
    // their flattened layout is [T, Hkv, Dhead]. Shapes accepted:
    //   [T, Hkv, Dhead], [T, Hkv*Dhead], or flat with matching numel.
    // Returns Status::InvalidState if not initialized.
    Status append(int layer, int slot, const TensorView& keys,
                  const TensorView& values);

    // Convenience single-token append: pointers to [Hkv, Dhead].
    Status append_token(int layer, int slot, const float* key,
                        const float* value);

    // Current token count for a (layer, slot) pair (also the next position).
    int64_t layer_length(int layer, int slot) const;

    // Sum of token counts over all layers for a slot.
    int64_t slot_used_tokens(int slot) const;

    // Pointer to the first token [capacity, Hkv, Dhead] for (layer, slot).
    const float* keys_for(int layer, int slot) const;
    const float* values_for(int layer, int slot) const;

    // Resets token lengths (storage is retained for reuse).
    void reset();
    void reset_slot(int slot);
    void reset_layer(int layer);

    // Memory accounting. allocated_bytes includes KV storage plus length
    // metadata; used_bytes counts active KV token storage plus metadata.
    KvCacheStats stats() const;

private:
    bool valid_layer_slot(int layer, int slot) const;
    std::size_t layer_slot_stride() const;
    std::size_t slot_stride() const;
    std::size_t& len_ref(int layer, int slot);
    std::size_t len_ref(int layer, int slot) const;

    bool initialized_ = false;
    KvCacheConfig cfg_;
    std::size_t capacity_ = 0;
    std::vector<std::vector<float>> keys_;    // [num_layers]
    std::vector<std::vector<float>> values_;  // [num_layers]
    std::vector<std::size_t> lengths_;        // [num_layers * max_batch]
};

// Attention of q_current against the full cached prefix (which includes the
// current chunk). q_current is [Tq, H, Dhead], out is [Tq, H, Dhead].
// The cache length Tk must be >= Tq; query i has absolute position
// (Tk - Tq) + i. If cfg.causal, keys j > query position are blocked. Optional
// key_padding is [Tk] uint8 with nonzero = masked key. If attn_weights_out is
// non-null it receives [H, Tq, Tk] post-dropout probabilities (row-major).
// Uses deterministic hash dropout keyed by (seed, slot, head, i, j).
Status kv_cache_attention_forward(const AttentionConfig& cfg,
                                  const KvCache& cache, int layer, int slot,
                                  const TensorView& q_current,
                                  const MutableTensorView& out,
                                  const uint8_t* key_padding = nullptr,
                                  std::size_t key_padding_len = 0,
                                  float* attn_weights_out = nullptr);

}  // namespace attention
}  // namespace runtime
}  // namespace qwan

#endif  // QWAN_RUNTIME_ATTENTION_KV_CACHE_HPP
