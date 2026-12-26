// QWAN runtime sparsity/MoE: complete mixture-of-experts layer.
//
// The layer contains:
//   - a dense router linear projection and deterministic top-k gating,
//   - capacity-limited assignment with drop or residual overflow policy,
//   - per-expert gated/plain FFNs executed via grouped dense GEMM,
//   - optional shared experts applied to every token,
//   - optional output residual connection,
//   - cache capture for router/loss backward and training hooks.
//
// Weights are caller-owned f32 row-major matrices. No allocation is retained
// outside explicitly requested caches; all algorithms are C++17 stdlib only.
#pragma once

#include "grouped_gemm.hpp"
#include "loss.hpp"
#include "router.hpp"

namespace qwan {
namespace sparse {

enum class MlpActivation : uint8_t {
    SiLU = 0,
    GELU = 1,
    ReLU = 2,
    None = 3,
};

const char* mlp_activation_name(MlpActivation a);
float mlp_activation_forward(float x, MlpActivation a);
float mlp_activation_backward(float x, MlpActivation a);

struct LinearParams {
    // weight is [out_features, in_features] row-major.
    const float* weight = nullptr;
    const float* bias = nullptr;  // optional [out_features]
    int64_t out_features = 0;
    int64_t in_features = 0;
};

struct ExpertParams {
    // If cfg.gated_mlp: hidden = act(x @ gate^T) * (x @ up^T), else
    // hidden = act(x @ gate^T) and `up` is ignored.
    LinearParams gate;
    LinearParams up;
    LinearParams down;
};

struct MoeConfig {
    int64_t hidden_size = 0;
    int64_t intermediate_size = 0;
    RouterConfig router;
    int64_t num_shared_experts = 0;
    MlpActivation activation = MlpActivation::SiLU;
    bool gated_mlp = true;
    bool add_input_residual = true;
};

struct MoeWeights {
    const ExpertParams* experts = nullptr;  // [router.num_experts]
    const float* router_weight = nullptr;   // [router.num_experts, hidden]
    const float* router_bias = nullptr;     // optional [router.num_experts]
    const ExpertParams* shared = nullptr;   // [num_shared_experts]
};

// Captured state needed by moe_router_backward and moe_aux_loss.
// expert_outputs stores the unweighted expert FFN output for every [t, k] slot
// (zero for dropped assignments, the input row for residual-overflow
// assignments). This makes the gate gradient simply dot(grad_output, expert_out).
struct MoeCache {
    RouterOutput routing;
    std::vector<float> logits;         // [T, E]
    std::vector<float> expert_outputs; // [T * K * H]
    int64_t num_tokens = 0;
    int64_t hidden_size = 0;
    bool valid = false;
};

struct MoeTrainingHooks {
    void* context = nullptr;
    // Invoked after routing with the persistent non-noisy logits [T,E].
    void (*on_routing)(void*, const RouterOutput&, const ConstTensorView&) =
        nullptr;
    // Invoked at the end of moe_router_backward with dL/dlogits [T,E].
    void (*on_router_grad)(void*, const ConstTensorView&) = nullptr;
};

// Forward pass. `input` and `output` have shape [..., hidden] (rank >= 2) f32;
// leading dimensions are flattened to tokens T. If `cache` is non-null it is
// populated for backward/loss use. `noise` optionally supplies contiguous
// [T, router.num_experts] gating noise for deterministic training replay.
Status moe_forward(const ConstTensorView& input, const MoeWeights& weights,
                   const MoeConfig& cfg, const TensorView& output,
                   MoeCache* cache = nullptr, const float* noise = nullptr,
                   int num_threads = 1,
                   const MoeTrainingHooks* hooks = nullptr);

// Router backward for a MoE forward pass with a cache.
// dL/dgate_weights is computed from grad_output and cached expert outputs, with
// an optional extra [T, top_k] gradient (for example from token-drop penalties
// or custom gate regularizers). Also accumulates router weight/bias/input
// gradients via router_parameter_grads.
Status moe_router_backward(const ConstTensorView& input,
                           const ConstTensorView& grad_output,
                           const MoeCache& cache,
                           const MoeWeights& weights,
                           const MoeConfig& cfg, const TensorView& grad_logits,
                           TensorView* grad_router_weight = nullptr,
                           TensorView* grad_router_bias = nullptr,
                           TensorView* grad_input = nullptr,
                           const ConstTensorView* grad_gate_extra = nullptr,
                           TensorView* grad_noise = nullptr,
                           int num_threads = 1,
                           const MoeTrainingHooks* hooks = nullptr);

// Convenience wrapper: auxiliary (load-balance + z) loss for a cached pass.
Status moe_aux_loss(const MoeCache& cache, const MoeConfig& cfg,
                    const AuxLossOptions& opts, const TensorView& loss_out,
                    TensorView* grad_logits = nullptr,
                    TensorView* grad_probs = nullptr,
                    AuxLossBreakdown* breakdown = nullptr);

// Count parameters in one expert FFN.
int64_t expert_parameter_count(const MoeConfig& cfg,
                               bool include_bias = true);

}  // namespace sparse
}  // namespace qwan
