#pragma once

#include "../types.hpp"

#include <cmath>
#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

namespace qwan::train::optim {

// ---------------------------------------------------------------------------
// Flat-parameter helpers. The training stack represents parameters as a list
// of flat `Parameter` objects; second-order methods and checkpointing operate
// on a single contiguous vector. These helpers provide a zero-copy-free but
// allocation-explicit bridge so A14 tensor backends can replace the flatten /
// unflatten pair with a view shim later.
// ---------------------------------------------------------------------------

struct ParameterLayout {
    std::vector<uint64_t> offsets;
    std::vector<uint64_t> sizes;
    uint64_t total = 0;
};

ParameterLayout make_layout(const std::vector<Parameter>& params);
bool validate_params(const std::vector<Parameter>& params, std::string* error = nullptr);

std::vector<float> flatten_values(const std::vector<Parameter>& params,
                                  const ParameterLayout& layout);
std::vector<float> flatten_grads(const std::vector<Parameter>& params,
                                 const ParameterLayout& layout);
void flatten_grads_into(const std::vector<Parameter>& params, const ParameterLayout& layout,
                        std::vector<float>& out);
void unflatten_values(std::vector<Parameter>& params, const ParameterLayout& layout,
                      const std::vector<float>& flat);
void unflatten_grads(std::vector<Parameter>& params, const ParameterLayout& layout,
                     const std::vector<float>& flat_grad);
void zero_grads(std::vector<Parameter>& params);
void add_scaled_update(std::vector<Parameter>& params, const ParameterLayout& layout,
                       const std::vector<float>& delta, float scale = 1.0f);

// Deterministic finite-value check. Returns true when every element is finite;
// optionally counts non-finite entries without throwing.
bool all_finite(const std::vector<float>& v, uint64_t* nonfinite_count = nullptr);
bool params_all_finite(const std::vector<Parameter>& params, uint64_t* nonfinite_count = nullptr);
bool grads_all_finite(const std::vector<Parameter>& params, uint64_t* nonfinite_count = nullptr);

// Replaces non-finite entries with `replacement`; returns number replaced.
uint64_t sanitize_nonfinite(std::vector<float>& v, float replacement = 0.0f);
uint64_t sanitize_nonfinite_grads(std::vector<Parameter>& params, float replacement = 0.0f);

// Small numeric utilities shared by optimizers. All are deterministic and
// avoid throwing on zero/negative denominators.
inline bool is_finite_f(float v) { return std::isfinite(static_cast<double>(v)) != 0; }
inline bool is_finite_d(double v) { return std::isfinite(v) != 0; }

double safe_sqrt(double x);
double safe_rsqrt(double x);
double safe_div(double num, double den, double eps = 1.0e-30);
float clamp_f(float v, float lo, float hi);
double l2_norm(const float* data, std::size_t n);
double l2_norm(const std::vector<float>& v);

// Computes global L2 norm without overflow (scaled accumulation).
double stable_l2_norm(const float* data, std::size_t n);

// Computes beta^t for integer t using repeated squaring when beneficial.
double pow_int(double base, uint64_t exponent);

// Short human-readable summary used in error strings and reports.
struct OptimizerStats {
    uint64_t step = 0;
    double grad_norm = 0.0;
    double update_norm = 0.0;
    uint64_t nonfinite_grads = 0;
    uint64_t skipped_steps = 0;
    uint64_t sparse_updates = 0;
    bool clipped = false;
    bool step_applied = false;
};

}  // namespace qwan::train::optim
