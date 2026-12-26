// QWAN runtime sparsity/MoE: deterministic top-k router.
//
// Supports softmax or sigmoid scoring, optional gate normalization, noisy
// gating with deterministic externally-supplied or seed-generated Gaussian
// noise, capacity-factor token dropping, and a residual overflow policy.
// Ties are always broken toward the lower expert index and token-major
// iteration order is fixed, so routing is bitwise reproducible.
#pragma once

#include "types.hpp"

namespace qwan {
namespace sparse {

enum class RoutingScore : uint8_t {
    Softmax = 0,
    Sigmoid = 1,
};

enum class OverflowPolicy : uint8_t {
    Drop = 0,      // overflow assignment is discarded; token keeps residual
    Residual = 1,  // overflow assignment keeps its gate weight as identity
};

struct RouterConfig {
    int64_t num_experts = 0;
    int64_t top_k = 1;
    RoutingScore scoring = RoutingScore::Softmax;
    bool normalize_gates = true;
    bool noisy_gating = false;
    float noise_scale = 1.0f;
    float temperature = 1.0f;
    bool apply_capacity = false;
    float capacity_factor = 1.0f;
    int64_t min_capacity = 0;
    OverflowPolicy overflow_policy = OverflowPolicy::Drop;
    uint64_t noise_seed = 0x51A7E5D0C0FFEE01ULL;
};

// Result of routing a [num_tokens, num_experts] logit matrix.
//
// expert_indices and gate_weights are [num_tokens * top_k]. For a dropped
// assignment, assignment_mask is 0; expert_indices still records the selected
// expert, gate_weights is zero under Drop and preserves the normalized gate
// under Residual. scores is [num_tokens * num_experts] and holds the full
// pre-top-k probability/sigmoid vector used for backward and auxiliary loss.
struct RouterOutput {
    int64_t num_tokens = 0;
    int64_t num_experts = 0;
    int64_t top_k = 0;
    int64_t capacity = 0;  // 0 means unlimited capacity.

    std::vector<int32_t> expert_indices;
    std::vector<float> gate_weights;
    std::vector<float> scores;
    std::vector<uint8_t> assignment_mask;
    std::vector<uint8_t> token_has_drop;
    std::vector<uint32_t> expert_counts;
    std::vector<uint32_t> expert_dropped;

    bool empty() const { return num_tokens == 0; }
};

// Generate deterministic standard-normal gating noise [num_tokens, num_experts]
// into `out` (row-major), scaled by `scale`. Same seed/token/expert always
// yields the same value.
Status generate_router_noise(int64_t num_tokens, int64_t num_experts,
                             float scale, uint64_t seed, float* out);

// Forward routing. `logits` must be rank-2 f32 [num_tokens, num_experts] with
// arbitrary non-negative strides. If `noise` is non-null it must be a
// contiguous [num_tokens, num_experts] array and is used verbatim (allowing a
// training loop to backprop into the noise); otherwise noise is generated from
// cfg.noise_seed when noisy_gating is enabled. If `noisy_logits_out` is
// non-null it receives the contiguous [num_tokens, num_experts] effective
// logits before temperature scaling (including added noise) and must be
// pre-sized by the caller.
Status router_forward(const ConstTensorView& logits, const RouterConfig& cfg,
                      RouterOutput& out, const float* noise = nullptr,
                      TensorView* noisy_logits_out = nullptr);

// Backward through routing. `grad_gate_weights` is dL/dgate_weights with shape
// [num_tokens, top_k] (identical layout to RouterOutput::gate_weights); it may
// contain gradients from the MoE combine and every auxiliary loss. Produces
// dL/dlogits [num_tokens, num_experts]. If `grad_noise` is non-null it must be
// contiguous [num_tokens, num_experts] and receives dL/dnoise (equal to
// dL/dlogits * noise_scale through the noisy-gating path; zero if noisy gating
// is disabled). Note that temperature is included in the logits gradient.
Status router_backward(const ConstTensorView& logits, const RouterOutput& routing,
                       const RouterConfig& cfg,
                       const ConstTensorView& grad_gate_weights,
                       const TensorView& grad_logits,
                       TensorView* grad_noise = nullptr);

// Router linear projection logits = input @ weight^T + bias.
// input: [num_tokens, hidden], weight: [num_experts, hidden] row-major,
// bias: optional [num_experts], logits: [num_tokens, num_experts].
Status router_logits_forward(const ConstTensorView& input,
                             const ConstTensorView& weight,
                             const float* bias, const TensorView& logits,
                             int num_threads = 1);

// Router parameter/input gradients from dL/dlogits:
//   grad_weight = grad_logits^T @ input            [num_experts, hidden]
//   grad_bias   = sum_tokens grad_logits           [num_experts]
//   grad_input  = grad_logits @ weight             [num_tokens, hidden]
// Any output view may be default-constructed / empty to skip that gradient.
Status router_parameter_grads(const ConstTensorView& input,
                              const ConstTensorView& weight,
                              const ConstTensorView& grad_logits,
                              const TensorView& grad_weight,
                              TensorView* grad_bias = nullptr,
                              TensorView* grad_input = nullptr,
                              int num_threads = 1);

}  // namespace sparse
}  // namespace qwan
