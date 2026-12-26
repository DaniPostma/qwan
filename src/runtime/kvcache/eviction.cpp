#include "eviction.hpp"

#include <cmath>

namespace qwan {
namespace runtime {
namespace kvcache {

namespace {

bool better_lru(const EvictionCandidate& a, const EvictionCandidate& b) {
    if (a.last_access != b.last_access) return a.last_access < b.last_access;
    return a.block < b.block;
}

}  // namespace

BlockId select_eviction_victim(
    EvictionPolicy policy, const std::vector<EvictionCandidate>& candidates) {
    if (candidates.empty()) return kInvalidBlock;
    const EvictionCandidate* best = &candidates[0];
    for (std::size_t i = 1; i < candidates.size(); ++i) {
        const EvictionCandidate& c = candidates[i];
        switch (policy) {
            case EvictionPolicy::LRU:
                if (better_lru(c, *best)) best = &c;
                break;
            case EvictionPolicy::LFU:
                if (c.frequency != best->frequency) {
                    if (c.frequency < best->frequency) best = &c;
                } else if (better_lru(c, *best)) {
                    best = &c;
                }
                break;
            case EvictionPolicy::AttentionAware:
                if (std::isfinite(c.attention_score) &&
                    std::isfinite(best->attention_score)) {
                    if (c.attention_score < best->attention_score) {
                        best = &c;
                    } else if (c.attention_score == best->attention_score &&
                               better_lru(c, *best)) {
                        best = &c;
                    }
                } else if (!std::isfinite(c.attention_score) &&
                           std::isfinite(best->attention_score)) {
                    // Non-finite score is treated as cold.
                    best = &c;
                }
                break;
        }
    }
    return best->block;
}

void update_attention_ema(float& score, float observed, float decay) noexcept {
    if (!std::isfinite(observed)) return;
    if (!(decay >= 0.0f && decay < 1.0f)) decay = 0.0f;
    if (!std::isfinite(score)) score = 0.0f;
    score = decay * score + (1.0f - decay) * observed;
}

}  // namespace kvcache
}  // namespace runtime
}  // namespace qwan
