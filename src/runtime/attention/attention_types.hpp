#ifndef QWAN_RUNTIME_ATTENTION_TYPES_HPP
#define QWAN_RUNTIME_ATTENTION_TYPES_HPP

// Self-contained attention runtime types (C++17 standard library only).
//
// Conventions
// -----------
// * All tensors are contiguous row-major float32 arrays.
// * Feature inputs/outputs have shape [B, T, D].
// * Projected per-head tensors have shape [B, T, H, Dhead] (queries) and
//   [B, T, Hkv, Dhead] (keys/values).
// * Masks use "blocked = 1" for uint8 key padding masks and additive float
//   masks added to the scaled logits (negative infinity blocks a position).
// * Dropout, when enabled, is deterministic: the keep/drop decision is a pure
//   hash of (seed, batch, head, query, key), so forward and backward agree
//   without storing a mask.

#include <cmath>
#include <cstddef>
#include <cstdint>
#include <initializer_list>
#include <string>
#include <vector>

namespace qwan {
namespace runtime {
namespace attention {

enum class Status : int {
    Ok = 0,
    InvalidArgument = 1,
    ShapeMismatch = 2,
    OutOfMemory = 3,
    Unsupported = 4,
    InvalidState = 5
};

inline const char* status_string(Status s) {
    switch (s) {
        case Status::Ok: return "ok";
        case Status::InvalidArgument: return "invalid argument";
        case Status::ShapeMismatch: return "shape mismatch";
        case Status::OutOfMemory: return "out of memory";
        case Status::Unsupported: return "unsupported";
        case Status::InvalidState: return "invalid state";
    }
    return "unknown";
}

inline bool is_ok(Status s) { return s == Status::Ok; }

// Non-owning read-only float32 tensor view.
struct TensorView {
    const float* data = nullptr;
    std::vector<std::size_t> shape;

    TensorView() = default;
    TensorView(const float* d, std::initializer_list<std::size_t> s)
        : data(d), shape(s) {}
    TensorView(const float* d, std::vector<std::size_t> s)
        : data(d), shape(std::move(s)) {}

    int ndim() const { return static_cast<int>(shape.size()); }

    std::size_t numel() const {
        std::size_t n = 1;
        for (std::size_t d : shape) n *= d;
        return n;
    }

    bool valid() const {
        return data != nullptr || numel() == 0;
    }
};

// Non-owning mutable float32 tensor view.
struct MutableTensorView {
    float* data = nullptr;
    std::vector<std::size_t> shape;

    MutableTensorView() = default;
    MutableTensorView(float* d, std::initializer_list<std::size_t> s)
        : data(d), shape(s) {}
    MutableTensorView(float* d, std::vector<std::size_t> s)
        : data(d), shape(std::move(s)) {}

    int ndim() const { return static_cast<int>(shape.size()); }

    std::size_t numel() const {
        std::size_t n = 1;
        for (std::size_t d : shape) n *= d;
        return n;
    }

    bool valid() const {
        return data != nullptr || numel() == 0;
    }
};

// Attention configuration shared by self/cross/KV-cache paths.
struct AttentionConfig {
    int num_heads = 0;
    int num_kv_heads = 0;  // 0 or equal to num_heads => MHA; 1 => MQA
    int head_dim = 0;
    bool causal = false;
    // 0 (or negative) selects 1 / sqrt(head_dim).
    float scale = 0.0f;
    // Deterministic inverted dropout probability, 0 disables dropout.
    float dropout = 0.0f;
    uint64_t dropout_seed = 0;

    int resolve_kv_heads() const {
        return num_kv_heads > 0 ? num_kv_heads : num_heads;
    }
    int d_model() const { return num_heads * head_dim; }
    int kv_dim() const { return resolve_kv_heads() * head_dim; }
    int group_size() const {
        const int kv = resolve_kv_heads();
        return (kv > 0 && num_heads > 0) ? (num_heads / kv) : 0;
    }
    float resolved_scale() const {
        if (scale > 0.0f) return scale;
        return head_dim > 0 ? (1.0f / std::sqrt(static_cast<float>(head_dim)))
                            : 0.0f;
    }
};

inline bool is_valid_config(const AttentionConfig& cfg) {
    const int kv = cfg.resolve_kv_heads();
    if (cfg.num_heads <= 0 || cfg.head_dim <= 0) return false;
    if (kv <= 0 || kv > cfg.num_heads) return false;
    if (cfg.num_heads % kv != 0) return false;
    if (!(cfg.dropout >= 0.0f && cfg.dropout < 1.0f)) return false;
    if (!std::isfinite(cfg.scale)) return false;
    return true;
}

// One affine layer (y = x * W^T + b), row-major weight [out, in].
// A null weight means identity (requires in == out); a null bias means none.
struct LinearLayer {
    const float* weight = nullptr;
    const float* bias = nullptr;
    int64_t in_features = 0;
    int64_t out_features = 0;
};

// Projection parameters for fused multi-head attention.
// q/k/v are required non-null layers for fused projected calls, except that a
// layer with weight == nullptr acts as identity when in_features ==
// out_features. o is optional: null weight means identity output projection.
struct AttentionProjectionParams {
    int64_t d_model = 0;
    LinearLayer q;
    LinearLayer k;
    LinearLayer v;
    LinearLayer o;
};

// Optional gradients for fused projections. Every non-null pointer is
// accumulated into (+=); callers are responsible for zeroing buffers.
struct LinearGrad {
    float* weight_grad = nullptr;  // [out, in]
    float* bias_grad = nullptr;    // [out]
};

struct AttentionProjectionGrads {
    LinearGrad q;
    LinearGrad k;
    LinearGrad v;
    LinearGrad o;
};

// Attention mask bundle (all fields optional).
// key_padding: [B, Tk] uint8, nonzero = masked (blocked) key position.
// additive:    [B, Tq, Tk] float added to scaled logits; -inf blocks.
// past_len:    absolute position of query 0 for causal masking. With causal
//              enabled, key j is visible to query i iff j <= past_len + i.
struct AttentionMask {
    const uint8_t* key_padding = nullptr;
    std::size_t key_padding_batch = 0;
    std::size_t key_padding_len = 0;

    const float* additive = nullptr;
    std::size_t additive_batch = 0;
    std::size_t additive_q = 0;
    std::size_t additive_k = 0;

    int64_t past_len = 0;
};

// Cached projected Q/K/V from a fused forward pass for reuse in backward.
struct AttentionCache {
    int64_t batch = 0;
    int64_t q_len = 0;
    int64_t k_len = 0;
    int64_t num_heads = 0;
    int64_t num_kv_heads = 0;
    int64_t head_dim = 0;
    bool has_projection = false;
    std::vector<float> q;  // [B, Tq, H, D]
    std::vector<float> k;  // [B, Tk, Hkv, D]
    std::vector<float> v;  // [B, Tk, Hkv, D]

    bool valid() const {
        return batch >= 0 && q_len >= 0 && k_len >= 0 && num_heads > 0 &&
               num_kv_heads > 0 && head_dim > 0 && !q.empty();
    }
    void clear() {
        batch = q_len = k_len = num_heads = num_kv_heads = head_dim = 0;
        has_projection = false;
        q.clear();
        k.clear();
        v.clear();
    }
};

// KV cache configuration.
struct KvCacheConfig {
    int num_layers = 0;
    int num_kv_heads = 0;
    int head_dim = 0;
    int max_batch = 1;
    std::size_t initial_capacity = 16;  // tokens per slot
    std::size_t max_capacity = 0;       // 0 => unrestricted growth
};

struct KvCacheStats {
    std::size_t layers = 0;
    std::size_t slots = 0;
    std::size_t capacity_tokens_per_slot = 0;
    std::size_t total_allocated_tokens = 0;
    std::size_t used_tokens = 0;
    std::size_t allocated_bytes = 0;
    std::size_t used_bytes = 0;
};

// Batched sequence metadata shared by attention, KV cache, and scheduler code.
struct SequenceBatchDescriptor {
    int32_t batch_size = 0;
    int32_t max_query_len = 0;
    int32_t max_key_len = 0;
    bool causal = false;
    std::vector<int32_t> query_lens;  // [batch]
    std::vector<int32_t> past_lens;   // [batch]
    std::vector<int32_t> slot_ids;    // [batch]

    int32_t key_len(int32_t b) const {
        return (b >= 0 && static_cast<std::size_t>(b) < past_lens.size() &&
                static_cast<std::size_t>(b) < query_lens.size())
                   ? past_lens[static_cast<std::size_t>(b)] +
                         query_lens[static_cast<std::size_t>(b)]
                   : 0;
    }
};

// Deterministic uniform in [0, 1) used by deterministic attention dropout.
inline uint64_t attention_mix64(uint64_t z) {
    z = (z ^ (z >> 30)) * 0xbf58476d1ce4e5b9ULL;
    z = (z ^ (z >> 27)) * 0x94d049bb133111ebULL;
    return z ^ (z >> 31);
}

inline float deterministic_uniform(uint64_t seed, uint64_t a, uint64_t b,
                                   uint64_t c, uint64_t d) {
    uint64_t h = attention_mix64(seed + 0x9e3779b97f4a7c15ULL);
    h = attention_mix64(h ^ (a + 0x9e3779b97f4a7c15ULL));
    h = attention_mix64(h ^ (b + 0x3c6ef372fe94f82bULL));
    h = attention_mix64(h ^ (c + 0xdaa66d2c7ddef43fULL));
    h = attention_mix64(h ^ (d + 0x78dde6e5fd29f054ULL));
    // Top 24 bits -> exactly representable float in [0, 1).
    return static_cast<float>(h >> 40) * (1.0f / 16777216.0f);
}

}  // namespace attention
}  // namespace runtime
}  // namespace qwan

#endif  // QWAN_RUNTIME_ATTENTION_TYPES_HPP
