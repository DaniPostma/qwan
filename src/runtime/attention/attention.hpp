#ifndef QWAN_RUNTIME_ATTENTION_HPP
#define QWAN_RUNTIME_ATTENTION_HPP

// Multi-head self-attention / cross-attention forward and backward kernels.
// C++17 standard library only; no external dependencies.
//
// Layouts:
//   q      [B, Tq, H, D]        projected queries
//   k, v   [B, Tk, Hkv, D]      projected keys/values (GQA/MQA if Hkv < H)
//   out    [B, Tq, H * D]       combined heads (or [B, Tq, H, D] for core)
//   x      [B, T, d_model]      feature input when projections are supplied
//   pre-projected input        [B, T, H*D] (self) / [B, Tq, H*D] and
//                              [B, Tk, Hkv*D] (cross) when proj == nullptr
//
// GQA/MQA mapping: query head h belongs to KV head h / (H / Hkv).
//
// Masking: keys blocked by key-padding, causal bound, or a -inf additive mask
// receive zero probability. A query row with every key blocked yields an
// all-zero attention output and all-zero gradients (no NaNs).

#include <cstdint>

#include "attention_types.hpp"

namespace qwan {
namespace runtime {
namespace attention {

// Validates configuration invariants (heads, kv heads, head dim, dropout,
// scale). Returns Status::InvalidArgument on failure.
Status validate_attention_config(const AttentionConfig& cfg);

// Core scaled dot-product attention on already-projected tensors.
// q: [B, Tq, H, D]; k/v: [B, Tk, Hkv, D]; out: [B, Tq, H, D] (numel checked).
Status projected_attention_forward(const AttentionConfig& cfg,
                                   const TensorView& q,
                                   const TensorView& k,
                                   const TensorView& v,
                                   const AttentionMask* mask,
                                   const MutableTensorView& out);

// Backward of projected_attention_forward.
// grad_out: [B, Tq, H, D]; grad_q/grad_k/grad_v are overwritten with
// gradients of matching shapes (grad_k/grad_v [B, Tk, Hkv, D]).
Status projected_attention_backward(const AttentionConfig& cfg,
                                    const TensorView& q,
                                    const TensorView& k,
                                    const TensorView& v,
                                    const AttentionMask* mask,
                                    const TensorView& grad_out,
                                    const MutableTensorView& grad_q,
                                    const MutableTensorView& grad_k,
                                    const MutableTensorView& grad_v);

// Fused multi-head self-attention forward with optional Q/K/V projections and
// optional output projection.
//
// If proj != nullptr:
//   x is [B, T, d_model]; q/k/v weights project to [B, T, H*D] and
//   [B, T, Hkv*D]; out is [B, T, d_model] (o layer applied, or identity).
// If proj == nullptr:
//   x is interpreted as pre-projected q = k = v of shape [B, T, H*D]
//   (requires Hkv == H); out is [B, T, H*D].
//
// If cache != nullptr, projected q/k/v are stored for backward reuse.
Status multi_head_self_attention_forward(const AttentionConfig& cfg,
                                         const TensorView& x,
                                         const AttentionProjectionParams* proj,
                                         const AttentionMask* mask,
                                         const MutableTensorView& out,
                                         AttentionCache* cache = nullptr);

// Backward of multi_head_self_attention_forward.
// grad_x is overwritten. grad_proj (optional) buffers are accumulated into.
// cache may be null or invalid, in which case projections are recomputed.
Status multi_head_self_attention_backward(
    const AttentionConfig& cfg,
    const TensorView& x,
    const AttentionProjectionParams* proj,
    const AttentionMask* mask,
    const AttentionCache* cache,
    const TensorView& grad_out,
    const MutableTensorView& grad_x,
    AttentionProjectionGrads* grad_proj = nullptr);

// Fused multi-head cross-attention forward.
//
// If proj != nullptr:
//   q_input is [B, Tq, d_model], kv_input is [B, Tk, d_model]; q uses proj->q,
//   k/v use proj->k/proj->v; out is [B, Tq, d_model] (with optional o layer).
// If proj == nullptr:
//   q_input is pre-projected [B, Tq, H*D] and kv_input is pre-projected
//   K = V of shape [B, Tk, Hkv*D]; out is [B, Tq, H*D].
Status multi_head_cross_attention_forward(
    const AttentionConfig& cfg,
    const TensorView& q_input,
    const TensorView& kv_input,
    const AttentionProjectionParams* proj,
    const AttentionMask* mask,
    const MutableTensorView& out,
    AttentionCache* cache = nullptr);

// Backward of multi_head_cross_attention_forward.
// grad_q_input and grad_kv_input are overwritten; grad_proj buffers accumulate.
Status multi_head_cross_attention_backward(
    const AttentionConfig& cfg,
    const TensorView& q_input,
    const TensorView& kv_input,
    const AttentionProjectionParams* proj,
    const AttentionMask* mask,
    const AttentionCache* cache,
    const TensorView& grad_out,
    const MutableTensorView& grad_q_input,
    const MutableTensorView& grad_kv_input,
    AttentionProjectionGrads* grad_proj = nullptr);

}  // namespace attention
}  // namespace runtime
}  // namespace qwan

#endif  // QWAN_RUNTIME_ATTENTION_HPP
