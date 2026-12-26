// QWAN training adapters (A11): adapter-aware fused linear forward/backward.
// Base weights may be dense f32 or runtime-quantized (int8/int4). Adapter
// deltas are applied in the same pass as the base affine projection and
// optional activation.
#pragma once

#include "adapter_quant.hpp"

#include "../../runtime/dense/linear.hpp"

#include <cstdint>
#include <string>
#include <vector>

namespace qwan {
namespace train {
namespace adapters {

struct LinearBaseView {
    const float* weight = nullptr;             // f32 [out, in], row-major W
    const dense::QuantMatrix* quant = nullptr;  // alternative quantized base
    const float* bias = nullptr;               // optional f32 [out]
    uint64_t in_features = 0;
    uint64_t out_features = 0;

    bool quantized() const { return quant != nullptr; }
};

struct FusedLinearOptions {
    dense::Activation activation = dense::Activation::None;
    bool save_pre_activation = true;
    float stack_scale = 1.0f;  // global multiplier over all entry weights
};

struct FusedLinearContext {
    uint64_t rows = 0;
    uint64_t in_features = 0;
    uint64_t out_features = 0;
    std::vector<float> pre_activation;  // [rows, out] post-bias, pre-activation
    bool has_pre_activation = false;
};

bool validate_linear_base(const LinearBaseView& base, std::string* error = nullptr);

// Computes out = activation(base(x) + sum_i w_i * scale_i * delta_i(x)).
// Sequential composition chains residual deltas in entry order and requires
// square layers (in_features == out_features). `ctx` must be non-null when
// activation != None or when save_pre_activation is requested for backward.
bool fused_linear_forward(const LinearBaseView& base, const AdapterStack& stack,
                          const std::string& module_name, const float* x,
                          uint64_t rows, float* out,
                          FusedLinearContext* ctx = nullptr,
                          const FusedLinearOptions& opts = FusedLinearOptions{},
                          std::string* error = nullptr);

// Backward of fused_linear_forward. Accumulates into:
//   - adapter target grad_A/grad_B (weighted by entry weight and stack_scale)
//   - grad_x [rows, in] (overwritten with dL/dx; may be null)
//   - grad_base_weight [out, in], grad_base_bias [out] (accumulated; resized
//     to zero on first use if empty, otherwise size must match)
// grad_out is dL/d(out). When activation != None, ctx with pre_activation is
// required.
bool fused_linear_backward(const LinearBaseView& base, const AdapterStack& stack,
                           const std::string& module_name, const float* x,
                           uint64_t rows, const float* grad_out, float* grad_x,
                           std::vector<float>* grad_base_weight = nullptr,
                           std::vector<float>* grad_base_bias = nullptr,
                           const FusedLinearContext* ctx = nullptr,
                           const FusedLinearOptions& opts = FusedLinearOptions{},
                           std::string* error = nullptr);

// Thin adapter-aware inference wrapper bound to one projected module.
class AdapterAwareLinear {
public:
    AdapterAwareLinear() = default;
    AdapterAwareLinear(LinearBaseView base, std::string module_name);

    bool valid() const;
    const LinearBaseView& base() const { return base_; }
    const std::string& module_name() const { return module_name_; }

    bool forward(const AdapterStack& stack, const float* x, uint64_t rows,
                 float* out, FusedLinearContext* ctx = nullptr,
                 const FusedLinearOptions& opts = FusedLinearOptions{},
                 std::string* error = nullptr) const;

    bool backward(const AdapterStack& stack, const float* x, uint64_t rows,
                  const float* grad_out, float* grad_x,
                  std::vector<float>* grad_base_weight = nullptr,
                  std::vector<float>* grad_base_bias = nullptr,
                  const FusedLinearContext* ctx = nullptr,
                  const FusedLinearOptions& opts = FusedLinearOptions{},
                  std::string* error = nullptr) const;

private:
    LinearBaseView base_;
    std::string module_name_;
};

// Scratch bytes needed by one fused forward+backward call for rows samples.
uint64_t fused_linear_scratch_bytes(const AdapterStack& stack, uint64_t rows,
                                    uint64_t in_features, uint64_t out_features,
                                    bool backward);

}  // namespace adapters
}  // namespace train
}  // namespace qwan
