#pragma once

#include "codec.hpp"
#include "online_types.hpp"

#include <cstdint>
#include <string>
#include <vector>

namespace qwan::train::online {

// Low-rank delta for one named parameter interpreted as a rows x cols matrix:
//   delta = (alpha / rank) * B * A
// with B [rows, rank] and A [rank, cols] stored row-major. The parameter's
// flattened values are row-major [rows * cols].
struct LoRATarget {
    std::string name;
    uint64_t rows = 0;
    uint64_t cols = 0;
    uint64_t rank = 0;
    std::vector<float> A;  // [rank * cols]
    std::vector<float> B;  // [rows * rank]
    std::vector<float> grad_A;
    std::vector<float> grad_B;
};

struct LoRAAdapter {
    uint32_t task_id = 0;
    LoRAConfig cfg;
    std::vector<LoRATarget> targets;
    uint64_t steps = 0;
    uint64_t updates = 0;
    bool merged = false;
};

// Per-task LoRA isolation. Each task gets an adapter whose delta is applied on
// top of the shared base parameters only while active. Gradient updates for an
// active adapter are projected into the low-rank factors, leaving the base
// weights untouched (isolation). Switching tasks removes the previous delta
// and applies the new one; merging makes the current delta permanent.
class LoRAManager {
public:
    static constexpr uint32_t kNoTask = 0xFFFFFFFFu;

    explicit LoRAManager(LoRAConfig config = LoRAConfig{}, uint64_t seed = 0);

    const LoRAConfig& config() const { return cfg_; }
    void set_config(const LoRAConfig& cfg) { cfg_ = cfg; }
    void reset(uint64_t seed = 0);
    void reseed(uint64_t seed) { rng_.reseed(seed); }

    // Creates a zero-delta adapter (B = 0, A small deterministic Gaussian) for
    // task_id. Returns false with *error when the task already exists or a
    // configured shape does not match its parameter.
    bool create_adapter(uint32_t task_id, const std::vector<Parameter>& params,
                        std::string* error = nullptr);
    bool ensure_adapter(uint32_t task_id, const std::vector<Parameter>& params,
                        std::string* error = nullptr);

    bool has_adapter(uint32_t task_id) const;
    const LoRAAdapter* adapter(uint32_t task_id) const;
    LoRAAdapter* mutable_adapter(uint32_t task_id);
    std::size_t adapter_count() const { return adapters_.size(); }
    const std::vector<LoRAAdapter>& adapters() const { return adapters_; }

    uint32_t active_task() const { return active_task_; }
    bool has_active() const { return active_task_ != kNoTask; }

    // Adds/removes adapter deltas to parameters. activate() removes the old
    // active delta (if any), then applies the requested adapter. deactivate()
    // removes the active delta. Values are left unchanged on failure.
    bool activate(uint32_t task_id, std::vector<Parameter>& params,
                  std::string* error = nullptr);
    bool deactivate(std::vector<Parameter>& params, std::string* error = nullptr);

    // Permanently absorbs adapter delta into params and removes the adapter
    // record. If the adapter is active its delta is already present in params,
    // so values stay unchanged; otherwise the delta is added. The merged
    // adapter cannot be rolled back separately afterwards.
    bool merge_adapter(uint32_t task_id, std::vector<Parameter>& params,
                       std::string* error = nullptr);

    // Removes the adapter; if active its delta is subtracted from params first.
    bool remove_adapter(uint32_t task_id, std::vector<Parameter>& params,
                        std::string* error = nullptr);

    // Reads params[i].grad as dL/d(effective value), accumulates low-rank
    // gradients, performs SGD with L2 regularization on A/B, and adjusts
    // params values by the delta change so the invariant
    //   values == base + active_delta
    // holds. Does not zero grads; call freeze_base_grads() afterwards to keep
    // the shared base frozen. lr is the current learning rate.
    bool accumulate_gradients(uint32_t task_id, std::vector<Parameter>& params,
                              float lr, std::string* error = nullptr);

    // Zeroes every parameter gradient (base isolation after projection).
    static void freeze_base_grads(std::vector<Parameter>& params);

    // Computes the delta vector for a target (useful for diagnostics/tests).
    static void compute_delta(const LoRATarget& target, double scale,
                              std::vector<float>& out);

    // Persistence (active task and adapters; grad buffers cleared on load).
    void write(ByteWriter& out) const;
    bool read(ByteReader& in);
    std::vector<uint8_t> serialize() const;
    bool deserialize(const std::vector<uint8_t>& bytes, std::string* error = nullptr);

    uint64_t rng_state() const { return rng_.state(); }

private:
    LoRAConfig cfg_;
    std::vector<LoRAAdapter> adapters_;
    uint32_t active_task_ = kNoTask;
    SplitMix64 rng_;

    static double scale_of(const LoRAConfig& cfg, uint64_t rank);
    bool apply_delta(const LoRAAdapter& adapter, std::vector<Parameter>& params,
                     double sign, std::string* error) const;
    bool build_adapter(uint32_t task_id, const std::vector<Parameter>& params,
                       LoRAAdapter& out, std::string* error);
    void write_cfg(ByteWriter& out, const LoRAConfig& cfg) const;
    bool read_cfg(ByteReader& in, LoRAConfig& cfg) const;
};

}  // namespace qwan::train::online
