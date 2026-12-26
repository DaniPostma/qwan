#pragma once

// A10 (Run 3) — Single fast-weight block: linear associative memory,
// low-rank adapter delta, or small associative MLP, with read/write heads and
// inference-time gradient steps.

#include "fastweight_types.hpp"

#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

namespace qwan::train::fastweights {

class FastWeightEntry {
public:
    FastWeightEntry() = default;
    explicit FastWeightEntry(FastWeightEntryConfig config);

    // Allocates parameter/velocity storage and initializes deterministic state.
    bool initialize(FastWeightError* error = nullptr);

    const FastWeightEntryConfig& config() const { return cfg_; }
    FastWeightEntryConfig& mutable_config() { return cfg_; }

    // Parameter layout counts (deterministic from config).
    std::size_t main_count() const;
    std::size_t aux_count() const;
    std::size_t bias_count() const;
    std::size_t hidden_bias_count() const;
    std::size_t gate_count() const;
    std::size_t read_gate_count() const;
    std::size_t parameter_count() const;
    std::size_t velocity_count() const;

    // Raw backing storage, in deterministic layout order:
    //   [main][aux][bias][hidden_bias][gate][read_gate]
    // followed by velocity buffers of the same length when momentum is used.
    const std::vector<float>& parameters() const { return params_; }
    std::vector<float>& mutable_parameters() { return params_; }
    const std::vector<float>& velocity() const { return velocity_; }
    std::vector<float>& mutable_velocity() { return velocity_; }

    bool initialized() const { return initialized_; }
    void mark_initialized() { initialized_ = true; }

    uint64_t step_count() const { return step_count_; }
    uint64_t write_count() const { return write_count_; }
    uint64_t read_count() const { return read_count_; }
    uint64_t generation() const { return generation_; }
    float last_error_norm() const { return last_error_norm_; }
    float last_loss() const { return last_loss_; }
    void set_step_count(uint64_t v) { step_count_ = v; }
    void set_write_count(uint64_t v) { write_count_ = v; }
    void set_read_count(uint64_t v) { read_count_ = v; }
    void set_generation(uint64_t v) { generation_ = v; }

    // Reads memory for a key: out = f(key). key_len must equal key_dim and
    // out_len must equal value_dim. Does not mutate counters or accounting.
    bool read_raw(const float* key, std::size_t key_len, float* out,
                  std::size_t out_len, FastWeightError* error = nullptr) const;

    // Performs one inference-time gradient step on the association key->target.
    // The prediction is computed first, then the configured rule updates the
    // memory (Delta outer product, Sgd/momentum, or MLP backpropagation).
    bool write_step(const float* key, std::size_t key_len, const float* target,
                    std::size_t target_len, FastWeightError* error = nullptr);

    // Read with the configured heads/temperature applied (used by write_step
    // internally as well).
    bool read_effective(const float* key, std::size_t key_len, float* out,
                        std::size_t out_len, FastWeightError* error = nullptr) const;

    // Clears learned state. For MLP entries deterministic initialization is
    // reapplied so the two-layer network is not stuck at a zero gradient;
    // linear/adapter memories become exact zeros. Increments generation,
    // resets step/write/read counters and velocity buffers.
    void reset();

    uint64_t estimate_read_flops() const;
    uint64_t estimate_write_flops() const;
    uint64_t estimate_reset_ops() const;

    // Parameter bytes include weights; momentum_bytes include velocity state.
    uint64_t parameter_bytes() const;
    uint64_t momentum_bytes() const;
    MemoryAccounting memory_accounting() const;

    // Copies the full parameters/velocity/numeric config for persistence. The
    // entry must be initialized.
    bool clone_params_from(const FastWeightEntry& other, FastWeightError* error = nullptr);

    // Deterministic raw seed used for MLP initialization/reset.
    uint64_t init_seed() const;

private:
    bool check_dimensions(const float* key, std::size_t key_len, float* out,
                          std::size_t out_len, FastWeightError* error) const;
    void init_mlp_params(float limit);
    float read_gate_value(const float* key) const;
    float write_gate_value(const float* key) const;
    void apply_update_slice(std::size_t offset, std::size_t count,
                            const std::vector<float>& grads, float lr, bool momentum,
                            float decay, bool clip_norm);
    void clip_parameter_norm();

    FastWeightEntryConfig cfg_;
    bool initialized_ = false;
    std::vector<float> params_;
    std::vector<float> velocity_;
    uint64_t step_count_ = 0;
    uint64_t write_count_ = 0;
    uint64_t read_count_ = 0;
    uint64_t generation_ = 0;
    float last_error_norm_ = 0.0f;
    float last_loss_ = 0.0f;
};

// Portable snapshot of a store (config + entries), used by the qbin v3 codec.
struct FastWeightBundle {
    FastWeightConfig config;
    std::vector<FastWeightEntry> entries;
};

}  // namespace qwan::train::fastweights
