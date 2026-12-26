// QWAN runtime sparsity/MoE: load-balancing and auxiliary losses.
#pragma once

#include "router.hpp"

namespace qwan {
namespace sparse {

struct AuxLossOptions {
    // Switch-style load balance loss:
    //   L_bal = coeff * E * sum_e f_e * P_e
    // where f_e is the accepted assignment fraction and P_e is the mean gate
    // probability for expert e.
    float load_balance_coeff = 0.01f;
    // Router z-loss:
    //   L_z = coeff * mean_t (logsumexp(logits_t / temperature))^2
    float z_loss_coeff = 0.0f;
    // Used for z-loss and the logit Jacobian. Should match RouterConfig.
    float temperature = 1.0f;
};

struct AuxLossBreakdown {
    float total_loss = 0.0f;
    float load_balance_loss = 0.0f;
    float z_loss = 0.0f;
    float mean_max_prob = 0.0f;
    float mean_entropy = 0.0f;
};

// Compute combined load-balancing + z-loss for a router pass.
//
// `logits` is [T, E] f32. `routing.scores` must be the forward probabilities
// from `router_forward` (softmax or sigmoid, including any gating noise).
// `loss_out` is a scalar view (one element). Optional `grad_logits` [T, E]
// receives dL/dlogits through the routing score nonlinearity (and temperature);
// optional `grad_probs` [T, E] receives dL/d(routing.scores). If gating noise
// was used, dL/dnoise = dL/dlogits * noise_scale through the router backward.
Status auxiliary_loss_forward(const ConstTensorView& logits,
                              const RouterOutput& routing,
                              const RouterConfig& cfg,
                              const AuxLossOptions& opts,
                              const TensorView& loss_out,
                              TensorView* grad_logits = nullptr,
                              TensorView* grad_probs = nullptr,
                              AuxLossBreakdown* breakdown = nullptr);

// Convenience overload returning the scalar total loss by value and writing
// gradients through the optional views.
Status load_balancing_loss_forward(const ConstTensorView& logits,
                                   const RouterOutput& routing,
                                   const RouterConfig& cfg,
                                   const AuxLossOptions& opts,
                                   const TensorView& loss_out,
                                   TensorView* grad_logits = nullptr,
                                   TensorView* grad_probs = nullptr,
                                   AuxLossBreakdown* breakdown = nullptr);

}  // namespace sparse
}  // namespace qwan
