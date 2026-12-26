#pragma once

#include "../types.hpp"

#include <cstdint>
#include <string>
#include <vector>

namespace qwan::train::optim {

// Gradient clipping with three independent mechanisms (all optional):
//   1. elementwise value clamp             (max_value > 0)
//   2. global L2 norm rescaling            (max_global_norm > 0)
//   3. adaptive per-parameter unit scaling (adaptive == true, AGC-style)
//
// Order: adaptive (per parameter, before global normalization) -> value clamp
// -> global L2 norm. Non-finite gradients are either sanitized to zero (default)
// or left for the caller to detect via `ClipResult::nonfinite_count`.
struct GradientClipConfig {
    float max_global_norm = 0.0f;  // 0 disables
    float max_value = 0.0f;        // 0 disables
    bool adaptive = false;
    float adaptive_clip_factor = 0.01f;  // clip unit grad if ||g|| > factor * max(||w||, min_norm)
    float adaptive_min_norm = 1.0e-3f;
    bool adaptive_skip_bias_layernorm = true;
    bool sanitize_nonfinite = true;
    bool reject_nonfinite = false;  // if true, sanitized count makes clip return false
};

struct ClipResult {
    double pre_norm = 0.0;        // global L2 before value/norm clipping
    double post_norm = 0.0;       // global L2 after all clipping
    uint64_t nonfinite_count = 0;
    uint64_t adaptive_clipped_params = 0;
    bool clipped_by_value = false;
    bool clipped_by_norm = false;
    bool clipped_by_adaptive = false;
    bool ok = true;
};

bool validate_clip_config(const GradientClipConfig& cfg, std::string* error = nullptr);

// Clips `params[i].grad` in place. Returns cfg.reject_nonfinite ? (nonfinite_count==0) : true.
// Throws std::invalid_argument on invalid config or gradient size mismatch.
bool clip_gradients(std::vector<Parameter>& params, const GradientClipConfig& cfg,
                    ClipResult* result = nullptr);

// Raw vector variants used by sparse/second-order paths.
void clip_values(float* data, std::size_t n, float max_value, bool* clipped = nullptr);
double global_l2_norm(const float* data, std::size_t n);
double global_l2_norm(const std::vector<float>& v);

// Returns scale in (0, 1] needed to bring norm under max_norm (1 if no clip).
double global_norm_scale(double norm, float max_global_norm);

// Scales a flat gradient buffer in place; returns post-clip norm.
double clip_flat_gradient(std::vector<float>& grads, float max_global_norm, float max_value);

// Adaptive Gradient Clipping for a single parameter tensor.
// Returns true if clipped.
bool adaptive_clip_parameter(const Parameter& p, float clip_factor, float min_norm, float* scale_out);

}  // namespace qwan::train::optim
