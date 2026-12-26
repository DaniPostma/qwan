#pragma once

#include "../types.hpp"

#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

namespace qwan::train::optim {

// ---------------------------------------------------------------------------
// Low-precision emulation helpers for weak hardware (no F16/BF16 ISA required).
// All arithmetic is done in IEEE-754 float32; only storage/operand rounding is
// emulated. These helpers are deterministic for a given seed and mode.
// ---------------------------------------------------------------------------

enum class RoundMode : uint32_t {
    NearestEven = 0,
    Truncate = 1,
    Stochastic = 2,
};

enum class LowPrecision : uint32_t {
    BF16 = 0,
    FP16 = 1,
};

// bfloat16: 1 sign, 8 exponent, 7 mantissa bits.
uint16_t float_to_bf16_bits(float value, RoundMode mode = RoundMode::NearestEven,
                            SplitMix64* rng = nullptr);
float bf16_bits_to_float(uint16_t bits);
float quantize_bf16(float value, RoundMode mode = RoundMode::NearestEven,
                    SplitMix64* rng = nullptr);
void quantize_vector_bf16(std::vector<float>& values, RoundMode mode = RoundMode::NearestEven,
                          SplitMix64* rng = nullptr);

// IEEE-754 binary16: 1 sign, 5 exponent, 10 mantissa bits. Emulation handles
// subnormals and overflow to +/-inf; NaNs are preserved (quieted).
uint16_t float_to_fp16_bits(float value, RoundMode mode = RoundMode::NearestEven,
                            SplitMix64* rng = nullptr);
float fp16_bits_to_float(uint16_t bits);
float quantize_fp16(float value, RoundMode mode = RoundMode::NearestEven,
                    SplitMix64* rng = nullptr);
void quantize_vector_fp16(std::vector<float>& values, RoundMode mode = RoundMode::NearestEven,
                          SplitMix64* rng = nullptr);

void quantize_vector(std::vector<float>& values, LowPrecision precision, RoundMode mode,
                     SplitMix64* rng = nullptr);

// Compact storage views (half the DRAM footprint of float32). Useful for
// checkpointed activations and frozen weights on 4-8 GB machines.
void pack_bf16(const std::vector<float>& in, std::vector<uint16_t>& out,
               RoundMode mode = RoundMode::NearestEven, SplitMix64* rng = nullptr);
void unpack_bf16(const std::vector<uint16_t>& in, std::vector<float>& out);

// Emulated low-precision matrix-vector product: y = W * x with row-major W
// [out_dim, in_dim]. Inputs are rounded to `precision` before multiply and
// products are accumulated in float32 (matching tensor-core FP32 accumulate).
// Returns false on shape mismatch or non-finite output.
bool low_precision_matvec(const float* w, const float* x, float* y, std::size_t out_dim,
                          std::size_t in_dim, LowPrecision precision,
                          RoundMode mode = RoundMode::NearestEven);

struct MixedPrecisionConfig {
    LowPrecision compute = LowPrecision::BF16;
    RoundMode round = RoundMode::NearestEven;
    bool dynamic_loss_scaling = true;
    float initial_loss_scale = 65536.0f;
    float min_loss_scale = 1.0f;
    float max_loss_scale = 16777216.0f;  // 2^24
    float growth_factor = 2.0f;
    float backoff_factor = 0.5f;
    uint32_t growth_interval = 2000;
    bool skip_step_on_nonfinite = true;
};

bool validate_mixed_precision_config(const MixedPrecisionConfig& cfg,
                                     std::string* error = nullptr);

// Dynamic loss scaler (standard mixed-precision overflow guard). `unscale_grads`
// multiplies gradients by 1/scale in place and returns false if any non-finite
// value is found; callers should skip the optimizer step in that case.
class LossScaler {
public:
    explicit LossScaler(MixedPrecisionConfig config = MixedPrecisionConfig{});

    const MixedPrecisionConfig& config() const { return cfg_; }
    float scale() const { return scale_; }
    uint64_t skipped_steps() const { return skipped_steps_; }
    uint64_t good_steps() const { return good_steps_; }
    uint64_t overflow_events() const { return overflow_events_; }

    void reset(float scale = -1.0f);
    // Scales a scalar loss for backward. Returns false if the scaled value
    // would overflow to non-finite.
    bool scale_loss(float loss, float* scaled_loss) const;

    bool unscale_grads(std::vector<Parameter>& params, bool* found_nonfinite = nullptr) const;

    // Updates the scale after a step attempt. Pass found_nonfinite=true when
    // gradients contained NaN/Inf (step was skipped).
    void update(bool found_nonfinite);

    // Scales an arbitrary flat gradient buffer in place; returns false when a
    // non-finite entry prevents a safe step.
    bool unscale_buffer(std::vector<float>& grads) const;

    uint64_t nonfinite_grads(const std::vector<Parameter>& params) const;

private:
    MixedPrecisionConfig cfg_;
    float scale_ = 1.0f;
    uint64_t good_steps_ = 0;
    uint64_t skipped_steps_ = 0;
    uint64_t overflow_events_ = 0;
};

// Keeps float32 master weights alongside lower-precision compute weights so
// small updates are not lost to bf16/fp16 quantization. The master copy is
// passed to the optimizer; `sync_compute_from_master` produces rounded weights
// for forward/backward.
class MasterWeights {
public:
    MasterWeights() = default;
    explicit MasterWeights(const std::vector<Parameter>& params);

    void init_from(const std::vector<Parameter>& params);
    bool initialized() const { return initialized_; }
    std::size_t num_parameters() const { return master_.size(); }
    uint64_t total_elements() const { return total_elements_; }

    std::vector<Parameter>& master() { return master_; }
    const std::vector<Parameter>& master() const { return master_; }

    // Copies master values into `compute` (same names/order/sizes), rounded to
    // `precision`. Grad buffers of compute are untouched; master grads may be
    // copied here for the next optimizer step if requested.
    bool sync_compute_from_master(std::vector<Parameter>& compute, LowPrecision precision,
                                  RoundMode mode, SplitMix64* rng = nullptr) const;

    // Copies gradients from compute into master (used when the optimizer runs
    // on master weights after backward on compute weights).
    bool sync_master_grads_from_compute(const std::vector<Parameter>& compute);

    uint64_t memory_bytes() const { return total_elements_ * sizeof(float); }

private:
    std::vector<Parameter> master_;
    bool initialized_ = false;
    uint64_t total_elements_ = 0;
};

// Analytical memory footprint for planning on 4-8 GB machines.
struct MixedPrecisionMemory {
    uint64_t master_bytes = 0;
    uint64_t compute_bytes = 0;
    uint64_t fp32_optimizer_state_bytes = 0;
    uint64_t total_bytes = 0;
};

MixedPrecisionMemory estimate_mixed_precision_memory(uint64_t num_params,
                                                     bool compute_stored_low_precision,
                                                     uint32_t optimizer_state_tensors = 2);

}  // namespace qwan::train::optim
