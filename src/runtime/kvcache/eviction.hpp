#ifndef QWAN_RUNTIME_KVCACHE_EVICTION_HPP
#define QWAN_RUNTIME_KVCACHE_EVICTION_HPP

// Eviction-policy helpers for unreferenced cached KV pages.
// LRU: least recently accessed; LFU: lowest access frequency (LRU tie-break);
// AttentionAware: lowest exponential-moving-average attention score with LRU
// tie-break.  Attention scores are supplied through PagedKvCache hooks.

#include <cstdint>
#include <vector>

#include "types.hpp"

namespace qwan {
namespace runtime {
namespace kvcache {

struct EvictionCandidate {
    BlockId block = kInvalidBlock;
    std::uint64_t last_access = 0;
    std::uint64_t frequency = 0;
    float attention_score = 0.0f;
};

// Returns kInvalidBlock for an empty candidate list or unknown policy.
BlockId select_eviction_victim(
    EvictionPolicy policy, const std::vector<EvictionCandidate>& candidates);

// Updates an attention EMA in place.  `decay` must be in [0, 1).
void update_attention_ema(float& score, float observed, float decay) noexcept;

}  // namespace kvcache
}  // namespace runtime
}  // namespace qwan

#endif  // QWAN_RUNTIME_KVCACHE_EVICTION_HPP
