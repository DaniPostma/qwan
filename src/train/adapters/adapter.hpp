// QWAN training adapters (A11): low-rank LoRA-style adapter parameter storage.
#pragma once

#include "adapter_types.hpp"

#include "../types.hpp"

#include <cstdint>
#include <string>
#include <vector>

namespace qwan {
namespace train {
namespace adapters {

struct AdapterTarget {
    std::string module;
    uint64_t in_features = 0;
    uint64_t out_features = 0;
    // A: [rank, in_features] row-major. B: [out_features, rank] row-major.
    std::vector<float> a;
    std::vector<float> b;
    std::vector<float> grad_a;
    std::vector<float> grad_b;

    uint64_t a_elements() const { return a.size(); }
    uint64_t b_elements() const { return b.size(); }
};

// One adapter owning a shared rank/alpha across all its target projections.
// Effective low-rank delta for a target:
//   delta(x) = scale * (x * A^T) * B^T,  scale = alpha / rank
// where x is [rows, in_features] and delta is [rows, out_features].
class Adapter {
public:
    Adapter() = default;
    Adapter(AdapterMetadata metadata, uint32_t rank, float alpha,
            float dropout = 0.0f);

    // Validates configuration; clears targets and grads when metadata fails.
    bool configure(AdapterMetadata metadata, uint32_t rank, float alpha,
                   float dropout = 0.0f, std::string* error = nullptr);

    // Adds a target and initializes A (Kaiming) and B (zero by default).
    // Deterministic: per-target RNG seed = SplitMix64::mix(cfg.seed, name_hash).
    bool add_target(const AdapterTargetSpec& spec, const AdapterInitConfig& cfg,
                    std::string* error = nullptr);

    // Re-initializes all existing targets with cfg (preserves target list).
    bool initialize_parameters(const AdapterInitConfig& cfg,
                               std::string* error = nullptr);

    bool validate(std::string* error = nullptr) const;

    uint32_t adapter_id() const { return adapter_id_; }
    void set_adapter_id(uint32_t id) { adapter_id_ = id; }

    const AdapterMetadata& metadata() const { return metadata_; }
    bool set_metadata(const AdapterMetadata& meta, std::string* error = nullptr);

    AdapterKind kind() const { return kind_; }
    uint32_t rank() const { return rank_; }
    float alpha() const { return alpha_; }
    float scale() const { return scale_; }
    float dropout() const { return dropout_; }
    bool enabled() const { return enabled_; }
    void set_enabled(bool enabled) { enabled_ = enabled; }

    std::size_t num_targets() const { return targets_.size(); }
    const AdapterTarget& target(std::size_t index) const { return targets_[index]; }
    AdapterTarget& target(std::size_t index) { return targets_[index]; }
    const std::vector<AdapterTarget>& targets() const { return targets_; }
    std::vector<AdapterTarget>& targets() { return targets_; }

    int find_target(const std::string& module) const;
    const AdapterTarget* find_target_ptr(const std::string& module) const;
    AdapterTarget* find_target_ptr(const std::string& module);

    // Clears all gradient buffers.
    void zero_grad();

    // Adds (or overwrites when accumulate == false) the adapter delta into
    // out [rows, out_features]. If accumulate is true, out is incremented.
    bool forward_delta(std::size_t target_index, const float* x, uint64_t rows,
                       float* out, bool accumulate = true,
                       std::string* error = nullptr) const;
    bool forward_delta(const std::string& module, const float* x, uint64_t rows,
                       float* out, bool accumulate = true,
                       std::string* error = nullptr) const;

    // Backpropagates grad_y [rows, out_features] through one target.
    // Accumulates grad_A/grad_B (multiplied by output_weight) and, when
    // grad_x != nullptr, accumulates grad_x [rows, in_features].
    bool backward_target(std::size_t target_index, const float* x, uint64_t rows,
                         const float* grad_y, float* grad_x,
                         float output_weight = 1.0f,
                         std::string* error = nullptr);

    uint64_t parameter_count() const;
    AdapterMemoryUsage memory_usage(uint64_t extra_scratch = 0) const;

    // Exposes adapter parameters in the generic training Parameter format for
    // interoperability with qwan::train::Optimizer / checkpointing.
    std::vector<Parameter> export_parameters() const;
    bool import_parameters(const std::vector<Parameter>& params,
                           std::string* error = nullptr);

private:
    uint32_t adapter_id_ = 0;
    AdapterMetadata metadata_;
    AdapterKind kind_ = AdapterKind::LoRA;
    uint32_t rank_ = 0;
    float alpha_ = 0.0f;
    float scale_ = 0.0f;
    float dropout_ = 0.0f;
    bool enabled_ = true;
    std::vector<AdapterTarget> targets_;

    bool init_one_target(AdapterTarget& t, const AdapterInitConfig& cfg,
                         uint64_t seed, std::string* error);
    bool check_target_index(std::size_t index, std::string* error) const;
};

enum class AdapterComposition : uint32_t {
    Additive = 0,   // y = base(x) + sum_i w_i * delta_i(x)
    Stacked = 1,    // one rank-concatenated delta; algebraically equal to Additive
    Sequential = 2, // residual chain for square layers (in == out)
};

struct AdapterApplication {
    Adapter* adapter = nullptr;
    float weight = 1.0f;
};

// Weighted collection of adapters applied to one module's linear projection.
struct AdapterStack {
    std::vector<AdapterApplication> entries;
    AdapterComposition composition = AdapterComposition::Additive;

    void add(Adapter* adapter, float weight = 1.0f) {
        entries.push_back(AdapterApplication{adapter, weight});
    }
    bool empty() const { return entries.empty(); }
    std::size_t size() const { return entries.size(); }
    uint64_t total_rank() const {
        uint64_t r = 0;
        for (const auto& e : entries) {
            if (e.adapter != nullptr) r += e.adapter->rank();
        }
        return r;
    }
};

}  // namespace adapters
}  // namespace train
}  // namespace qwan
