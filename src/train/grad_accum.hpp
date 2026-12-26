#pragma once

#include "types.hpp"

#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

namespace qwan::train {

struct GradAccumConfig {
    uint32_t accumulation_steps = 1;  // microbatches per optimizer step
    float loss_scale = 1.0f;          // multiplies every incoming gradient
    float grad_noise_std = 0.0f;      // Gaussian noise std added at finalize
    bool average = true;              // divide by microbatches at finalize
    uint64_t seed = 0;                // noise generator seed
};

bool validate_grad_accum_config(const GradAccumConfig& cfg, std::string* error = nullptr);

struct TensorGradBookkeeping {
    std::string name;
    uint64_t size = 0;
    uint64_t accumulate_calls = 0;       // accumulate calls since last finalize
    uint64_t last_step_calls = 0;        // calls in the last finalized step
    uint64_t total_accumulate_calls = 0; // cumulative over accumulator lifetime
    double last_l2_norm = 0.0;           // norm of the last finalized gradient
    double last_max_abs = 0.0;           // max abs of the last finalized gradient
    bool touched = false;                // accumulated since last finalize
};

// Owns per-tensor gradient buffers. Usage per optimizer step:
//   for each microbatch: accumulate_all(params, microbatch_scale)
//   if (at_step_boundary()) finalize(params, false);  // writes averaged grads
// finalize returns true only when it wrote gradients; after writing it zeroes
// the internal buffers, resets the microbatch count and per-step bookkeeping.
class GradAccumulator {
public:
    explicit GradAccumulator(GradAccumConfig config = GradAccumConfig{});

    const GradAccumConfig& config() const { return cfg_; }
    void set_config(const GradAccumConfig& cfg);

    void bind(const std::vector<Parameter>& params);
    void bind(const std::vector<std::string>& names, const std::vector<uint64_t>& sizes);

    std::size_t num_tensors() const { return buffers_.size(); }
    const std::vector<TensorGradBookkeeping>& bookkeeping() const { return book_; }
    const TensorGradBookkeeping& bookkeeping(std::size_t index) const;
    const std::vector<float>& buffer(std::size_t index) const;

    uint32_t micro_steps() const { return micro_steps_; }
    uint64_t total_micro_steps() const { return total_micro_steps_; }
    bool at_step_boundary() const { return micro_steps_ >= cfg_.accumulation_steps; }

    // Zeroes buffers, micro step counter and per-step bookkeeping. Does not
    // reset the noise generator.
    void zero();
    // zero() plus reseeding the noise generator to cfg_.seed.
    void reset();

    // Per-tensor accumulation; `scale` is additionally multiplied by
    // cfg_.loss_scale. Does not increment the microbatch counter.
    void accumulate(std::size_t tensor_index, const float* grad, std::size_t count,
                    float scale = 1.0f);
    void accumulate(std::size_t tensor_index, const std::vector<float>& grad,
                    float scale = 1.0f);

    // Accumulates one complete microbatch across all bound tensors and
    // increments the microbatch counter. Auto-binds on first use when empty.
    void accumulate_all(const std::vector<Parameter>& params, float scale = 1.0f);

    // Increments the microbatch counter for callers using per-tensor
    // accumulate() manually.
    void end_microbatch();

    // Writes finalized gradients into params[i].grad. Requires the boundary
    // (micro_steps >= accumulation_steps) unless force is true. Applies:
    //   grad = buffer * (average ? 1/micro_steps : 1)
    //   grad += Gaussian(0, grad_noise_std) per scalar when noise is enabled.
    // Returns false without writing if neither boundary nor force holds, or if
    // no microbatches were accumulated.
    bool finalize(std::vector<Parameter>& params, bool force = false);

    // Noise-generator state for deterministic checkpoint resume.
    uint64_t rng_state() const { return rng_.state(); }
    void set_rng_state(uint64_t state) { rng_.set_state(state); }
    uint64_t noise_draws() const { return noise_draws_; }
    void set_noise_draws(uint64_t draws) { noise_draws_ = draws; }

private:
    GradAccumConfig cfg_;
    std::vector<TensorGradBookkeeping> book_;
    std::vector<std::vector<float>> buffers_;
    uint32_t micro_steps_ = 0;
    uint64_t total_micro_steps_ = 0;
    uint64_t noise_draws_ = 0;
    SplitMix64 rng_;

    void validate_params(const std::vector<Parameter>& params) const;
    void ensure_bound(const std::vector<Parameter>& params);
};

}  // namespace qwan::train
