// QWAN runtime sparsity/MoE: load-balancing and auxiliary losses.
#include "loss.hpp"

#include <cmath>
#include <cstring>

namespace qwan {
namespace sparse {
namespace {

Status load_logits(const ConstTensorView& logits, int64_t& tokens,
                   int64_t& experts, std::vector<float>& buf,
                   const float*& ptr) {
    Status s = check_f32_rank(logits, 2, "auxiliary_loss.logits");
    if (!s.ok()) return s;
    tokens = logits.shape[0];
    experts = logits.shape[1];
    if (tokens < 0 || experts < 0) {
        return invalid_argument("auxiliary_loss: negative dimension");
    }
    const int64_t n = tokens * experts;
    if (n == 0) {
        ptr = nullptr;
        return Status::success();
    }
    if (dense::is_contiguous(logits)) {
        ptr = logits.data_as<float>();
        return Status::success();
    }
    buf.resize(static_cast<size_t>(n));
    dense::copy_strided_to_contiguous_f32(logits, buf.data());
    ptr = buf.data();
    return Status::success();
}

Status validate_grad(const TensorView* v, int64_t tokens, int64_t experts,
                     const char* name) {
    if (v == nullptr) return Status::success();
    if (v->data == nullptr && dense::numel(v->shape) != 0) {
        return invalid_argument(std::string(name) + ": null data");
    }
    Status s = check_f32_rank(*v, 2, name);
    if (!s.ok()) return s;
    if (v->shape[0] != tokens || v->shape[1] != experts) {
        return shape_mismatch(std::string(name) + ": shape mismatch");
    }
    return Status::success();
}

}  // namespace

Status auxiliary_loss_forward(const ConstTensorView& logits,
                              const RouterOutput& routing,
                              const RouterConfig& cfg,
                              const AuxLossOptions& opts,
                              const TensorView& loss_out,
                              TensorView* grad_logits,
                              TensorView* grad_probs,
                              AuxLossBreakdown* breakdown) {
    if (!std::isfinite(opts.load_balance_coeff) ||
        !std::isfinite(opts.z_loss_coeff) ||
        !std::isfinite(opts.temperature) || opts.temperature <= 0.0f) {
        return invalid_argument("auxiliary_loss: invalid options");
    }
    if (cfg.scoring != RoutingScore::Softmax &&
        cfg.scoring != RoutingScore::Sigmoid) {
        return invalid_argument("auxiliary_loss: unknown scoring mode");
    }
    std::vector<float> logits_buf;
    const float* z = nullptr;
    int64_t tokens = 0;
    int64_t experts = 0;
    Status s = load_logits(logits, tokens, experts, logits_buf, z);
    if (!s.ok()) return s;
    if (tokens != routing.num_tokens || experts != routing.num_experts ||
        routing.top_k != cfg.top_k || experts != cfg.num_experts) {
        return shape_mismatch("auxiliary_loss: routing/logits mismatch");
    }
    const int64_t total = tokens * experts;
    if (routing.scores.size() != static_cast<size_t>(total)) {
        return invalid_argument("auxiliary_loss: routing.scores size mismatch");
    }
    if (loss_out.data == nullptr || dense::numel(loss_out.shape) != 1) {
        return invalid_argument("auxiliary_loss: loss_out must hold one value");
    }
    s = validate_grad(grad_logits, tokens, experts, "auxiliary_loss.grad_logits");
    if (!s.ok()) return s;
    s = validate_grad(grad_probs, tokens, experts, "auxiliary_loss.grad_probs");
    if (!s.ok()) return s;

    std::vector<float> gz(static_cast<size_t>(total), 0.0f);
    std::vector<float> gp(static_cast<size_t>(total), 0.0f);
    float bal_loss = 0.0f;
    float z_loss = 0.0f;
    float mean_max_prob = 0.0f;
    float mean_entropy = 0.0f;

    if (tokens > 0 && experts > 0) {
        // Accepted assignment fractions.
        std::vector<double> f(static_cast<size_t>(experts), 0.0);
        double accepted_total = 0.0;
        for (size_t i = 0; i < routing.expert_indices.size(); ++i) {
            if (routing.assignment_mask.size() == routing.expert_indices.size() &&
                routing.assignment_mask[i] == 0) {
                continue;
            }
            const int32_t e = routing.expert_indices[i];
            if (e < 0 || e >= experts) {
                return out_of_bounds("auxiliary_loss: invalid expert index");
            }
            f[static_cast<size_t>(e)] += 1.0;
            accepted_total += 1.0;
        }
        if (accepted_total > 0.0) {
            for (int64_t e = 0; e < experts; ++e) {
                f[static_cast<size_t>(e)] /= accepted_total;
            }
            for (int64_t t = 0; t < tokens; ++t) {
                double max_p = 0.0;
                double entropy = 0.0;
                for (int64_t e = 0; e < experts; ++e) {
                    const float p =
                        routing.scores[static_cast<size_t>(t * experts + e)];
                    if (p > max_p) max_p = p;
                    if (p > 0.0f) {
                        entropy -= static_cast<double>(p) *
                                   std::log(static_cast<double>(p));
                    }
                }
                mean_max_prob += static_cast<float>(max_p);
                mean_entropy += static_cast<float>(entropy);
            }
            mean_max_prob /= static_cast<float>(tokens);
            mean_entropy /= static_cast<float>(tokens);

            double sum_fp = 0.0;
            for (int64_t e = 0; e < experts; ++e) {
                double sum_p = 0.0;
                for (int64_t t = 0; t < tokens; ++t) {
                    sum_p += static_cast<double>(
                        routing.scores[static_cast<size_t>(t * experts + e)]);
                }
                const double p_e = sum_p / static_cast<double>(tokens);
                const double f_e = f[static_cast<size_t>(e)];
                sum_fp += f_e * p_e;
                const double g = static_cast<double>(opts.load_balance_coeff) *
                                 static_cast<double>(experts) * f_e /
                                 static_cast<double>(tokens);
                for (int64_t t = 0; t < tokens; ++t) {
                    gp[static_cast<size_t>(t * experts + e)] =
                        static_cast<float>(g);
                }
            }
            bal_loss = static_cast<float>(
                static_cast<double>(opts.load_balance_coeff) *
                static_cast<double>(experts) * sum_fp);
        }
    }

    // Z-loss on clean router logits.
    if (opts.z_loss_coeff != 0.0f && tokens > 0 && experts > 0) {
        const float inv_temp = 1.0f / opts.temperature;
        double sum_z2 = 0.0;
        std::vector<float> p_clean(static_cast<size_t>(experts), 0.0f);
        for (int64_t t = 0; t < tokens; ++t) {
            const float* row = z + t * experts;
            float max_v = row[0] * inv_temp;
            for (int64_t e = 1; e < experts; ++e) {
                const float v = row[e] * inv_temp;
                if (v > max_v) max_v = v;
            }
            double sum_exp = 0.0;
            for (int64_t e = 0; e < experts; ++e) {
                const float ex = std::exp(row[e] * inv_temp - max_v);
                p_clean[static_cast<size_t>(e)] = ex;
                sum_exp += static_cast<double>(ex);
            }
            const double inv_sum = sum_exp > 0.0 ? 1.0 / sum_exp : 0.0;
            for (int64_t e = 0; e < experts; ++e) {
                p_clean[static_cast<size_t>(e)] =
                    static_cast<float>(p_clean[static_cast<size_t>(e)] * inv_sum);
            }
            const double lse = static_cast<double>(max_v) + std::log(sum_exp);
            sum_z2 += lse * lse;
            const double scale = static_cast<double>(opts.z_loss_coeff) * 2.0 *
                                 lse / static_cast<double>(tokens) *
                                 static_cast<double>(inv_temp);
            for (int64_t e = 0; e < experts; ++e) {
                gz[static_cast<size_t>(t * experts + e)] +=
                    static_cast<float>(scale *
                                       static_cast<double>(p_clean[static_cast<size_t>(e)]));
            }
        }
        z_loss = static_cast<float>(static_cast<double>(opts.z_loss_coeff) *
                                    sum_z2 / static_cast<double>(tokens));
    }

    // Chain grad_probs through softmax/sigmoid into grad_logits.
    const float inv_temp = 1.0f / opts.temperature;
    for (int64_t t = 0; t < tokens; ++t) {
        const int64_t off = t * experts;
        if (cfg.scoring == RoutingScore::Softmax) {
            double dot = 0.0;
            for (int64_t e = 0; e < experts; ++e) {
                dot += static_cast<double>(routing.scores[off + e]) *
                       static_cast<double>(gp[off + e]);
            }
            for (int64_t e = 0; e < experts; ++e) {
                const double p = routing.scores[off + e];
                gz[off + e] += static_cast<float>(
                    p * (static_cast<double>(gp[off + e]) - dot) * inv_temp);
            }
        } else {
            for (int64_t e = 0; e < experts; ++e) {
                const double p = routing.scores[off + e];
                gz[off + e] += static_cast<float>(
                    static_cast<double>(gp[off + e]) * p * (1.0 - p) * inv_temp);
            }
        }
    }

    const float total_loss = bal_loss + z_loss;
    loss_out.data_as<float>()[0] = total_loss;

    auto write_grad = [&](const TensorView& dst, const std::vector<float>& src,
                          const char* name) {
        if (dst.data == nullptr || dense::numel(dst.shape) == 0) return;
        (void)name;
        if (dense::is_contiguous(dst)) {
            std::memcpy(dst.data, src.data(),
                        src.size() * sizeof(float));
        } else {
            dense::copy_contiguous_to_strided_f32(src.data(), dst);
        }
    };
    if (grad_logits != nullptr) {
        write_grad(*grad_logits, gz, "grad_logits");
    }
    if (grad_probs != nullptr) {
        write_grad(*grad_probs, gp, "grad_probs");
    }

    if (breakdown != nullptr) {
        breakdown->total_loss = total_loss;
        breakdown->load_balance_loss = bal_loss;
        breakdown->z_loss = z_loss;
        breakdown->mean_max_prob = mean_max_prob;
        breakdown->mean_entropy = mean_entropy;
    }
    return Status::success();
}

Status load_balancing_loss_forward(const ConstTensorView& logits,
                                   const RouterOutput& routing,
                                   const RouterConfig& cfg,
                                   const AuxLossOptions& opts,
                                   const TensorView& loss_out,
                                   TensorView* grad_logits,
                                   TensorView* grad_probs,
                                   AuxLossBreakdown* breakdown) {
    return auxiliary_loss_forward(logits, routing, cfg, opts, loss_out,
                                  grad_logits, grad_probs, breakdown);
}

}  // namespace sparse
}  // namespace qwan
