// Fused scaled dot-product attention forward/backward.
//
// Forward uses an online-softmax streaming pass over keys: the [Tq, Tk] score
// matrix is never materialized in DRAM (only a 64-key score tile in stack
// memory). Backward recomputes scores/probabilities in two passes over keys
// rather than storing the attention matrix, trading recompute for O(Tq*Tk)
// intermediate bandwidth.
//
// Layouts (last dimension contiguous, stride_d must be 1):
//   q      [B, Tq, H, D]
//   k, v   [B, Tk, Hkv, D]        GQA/MQA when Hkv < H
//   out    [B, Tq, H, D]
//   mask   optional additive [B, Tq, Tk] (broadcast via zero strides)
// GQA mapping: query head h uses KV head h / (H / Hkv).
#pragma once

#include <cstddef>
#include <cstdint>

#include "common.hpp"

namespace qwan {
namespace kernels {

struct ConstAttentionTensor {
    const float* data = nullptr;
    int64_t sb = 0;  // batch stride (elements)
    int64_t st = 0;  // sequence stride
    int64_t sh = 0;  // head stride
    int64_t sd = 1;  // head-dim stride; must be 1
};

struct MutableAttentionTensor {
    float* data = nullptr;
    int64_t sb = 0;
    int64_t st = 0;
    int64_t sh = 0;
    int64_t sd = 1;  // must be 1
};

struct AttentionMaskView {
    const float* data = nullptr;
    int64_t stride_b = 0;
    int64_t stride_q = 0;
    int64_t stride_k = 0;
};

struct FusedAttentionShape {
    int64_t batch = 1;
    int64_t heads = 1;
    int64_t kv_heads = 1;
    int64_t head_dim = 64;
    int64_t seq_q = 0;
    int64_t seq_k = 0;
    float scale = 0.0f;  // 0 selects 1/sqrt(head_dim)
    bool causal = false;
    // Number of cached keys preceding q position 0 (self-attention with KV
    // cache). Causal key limit for query qi is q_offset + qi (inclusive).
    int64_t q_offset = 0;
    // Sliding-window size in keys (>0 applies with causal masking); 0 disables.
    int64_t window = 0;
};

Status validate_fused_attention(const FusedAttentionShape& shape,
                                std::string* error = nullptr);

float fused_attention_effective_scale(const FusedAttentionShape& shape);

Status fused_attention_forward(const FusedAttentionShape& shape,
                               const ConstAttentionTensor& q,
                               const ConstAttentionTensor& k,
                               const ConstAttentionTensor& v,
                               const AttentionMaskView* mask,
                               const MutableAttentionTensor& out);

// out is the forward output, used to evaluate D_i = sum_d dO_i * O_i without
// a second reduction. grad_k/grad_v are zeroed then accumulated in a
// deterministic (batch, query head, query position, key position) order.
Status fused_attention_backward(const FusedAttentionShape& shape,
                                const ConstAttentionTensor& q,
                                const ConstAttentionTensor& k,
                                const ConstAttentionTensor& v,
                                const ConstAttentionTensor& out,
                                const AttentionMaskView* mask,
                                const ConstAttentionTensor& grad_out,
                                const MutableAttentionTensor& grad_q,
                                const MutableAttentionTensor& grad_k,
                                const MutableAttentionTensor& grad_v);

// Traffic model helpers (bytes moved over the whole call). Scores bytes is
// what an unfused implementation would write + read + rewrite for softmax.
struct AttentionTrafficEstimate {
    uint64_t qkv_read_bytes = 0;
    uint64_t output_write_bytes = 0;
    uint64_t fused_total_bytes = 0;
    uint64_t score_matrix_bytes_avoided = 0;
};
AttentionTrafficEstimate estimate_attention_traffic(
    const FusedAttentionShape& shape, bool backward);

}  // namespace kernels
}  // namespace qwan
