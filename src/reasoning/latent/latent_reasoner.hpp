#ifndef QWAN_REASONING_LATENT_REASONER_HPP
#define QWAN_REASONING_LATENT_REASONER_HPP

// Latent reasoning engine: vector-space inner loop with no token emission.
//
// Pipeline:
//   query embedding + query hash
//     -> thought cache lookup (hash, then embedding cosine similarity)
//     -> trace cache hook lookup
//     -> latent state init (optional projection + bias)
//     -> difficulty / fast-path check (easy queries execute 0 steps)
//     -> [thought step: fast-weight hook before -> recurrent blocks
//        (attention + FFN residual updates) -> fast-weight hook after
//        -> convergence / halting-head check] repeated up to thought budget
//     -> readout projection (mean pool / first / last slot)
//     -> thought cache insert + trace cache hook store
//
// C++17 standard library only.

#include <cstdint>
#include <vector>

#include "latent_types.hpp"
#include "thought_cache.hpp"

namespace qwan {
namespace reasoning {
namespace latent {

class FastWeightHook;
class TraceCacheHook;

class LatentReasoner {
public:
    LatentReasoner();
    explicit LatentReasoner(const LatentConfig& cfg);

    // Validates configuration and weights (auto-initializing recurrent blocks
    // when weights.blocks is empty), resets the thought cache configuration.
    Status initialize(const LatentConfig& cfg,
                      const LatentWeights& weights = LatentWeights());

    bool initialized() const { return initialized_; }
    // Result of the convenience constructor's initialize call.
    Status initialization_status() const { return init_status_; }

    const LatentConfig& config() const { return cfg_; }
    const LatentWeights& weights() const { return weights_; }
    // Fingerprint of the active configuration + weights, used to isolate cache
    // entries across incompatible engine setups.
    uint64_t config_fingerprint() const { return fingerprint_; }

    // Replaces weights on an initialized engine, validating shapes against the
    // active configuration. Empty blocks are auto-initialized.
    Status set_weights(const LatentWeights& weights);

    void set_fast_weight_hook(FastWeightHook* hook) { fw_hook_ = hook; }
    void set_trace_cache_hook(TraceCacheHook* hook) { tc_hook_ = hook; }
    FastWeightHook* fast_weight_hook() const { return fw_hook_; }
    TraceCacheHook* trace_cache_hook() const { return tc_hook_; }

    ThoughtCache& cache() { return cache_; }
    const ThoughtCache& cache() const { return cache_; }

    // Runs the latent reasoning loop. On failure out.status is set and out is
    // otherwise left in a well-defined (cleared) state.
    Status reason(const ReasonRequest& req, ReasonResult& out);

    // Deterministic content hash for query embeddings (FNV-1a 64 over float
    // bit patterns, seeded and finalized).
    static uint64_t hash_embedding(const float* data, size_t count,
                                   uint64_t seed = 0xcbf29ce484222325ull);

    // Configuration fingerprint (configuration only; engine combines this
    // with a weights fingerprint).
    static uint64_t compute_config_fingerprint(const LatentConfig& cfg);

private:
    Status validate_config(const LatentConfig& cfg) const;
    Status prepare_weights(const LatentConfig& cfg, const LatentWeights& in,
                           LatentWeights& out) const;
    Status init_state(const ReasonRequest& req, LatentState& state,
                      AccountingStats& acct) const;
    Status run_readout(const LatentState& state, std::vector<float>& readout,
                       AccountingStats& acct) const;
    void pool_state(const LatentState& state, std::vector<float>& out,
                    AccountingStats& acct) const;
    float compute_difficulty(const std::vector<float>& pooled) const;
    float halting_probability(const std::vector<float>& pooled,
                              AccountingStats& acct) const;
    bool is_fast_path(uint8_t override_mode, float difficulty,
                      const std::vector<float>& pooled,
                      AccountingStats& acct) const;

    LatentConfig cfg_;
    LatentWeights weights_;
    uint64_t fingerprint_ = 0;
    bool initialized_ = false;
    Status init_status_ = Status::InvalidState;
    ThoughtCache cache_;
    FastWeightHook* fw_hook_ = nullptr;
    TraceCacheHook* tc_hook_ = nullptr;
};

// FNV-1a helpers shared with integration code.
uint64_t fnv1a_bytes(const void* data, size_t bytes,
                     uint64_t seed = 0xcbf29ce484222325ull);

}  // namespace latent
}  // namespace reasoning
}  // namespace qwan

#endif  // QWAN_REASONING_LATENT_REASONER_HPP
