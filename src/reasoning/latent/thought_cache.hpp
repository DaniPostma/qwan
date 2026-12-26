#ifndef QWAN_REASONING_LATENT_THOUGHT_CACHE_HPP
#define QWAN_REASONING_LATENT_THOUGHT_CACHE_HPP

// Thought cache: reuse prior latent reasoning outcomes by content hash or
// embedding cosine similarity. Bounded by entry count and byte budget with
// LRU eviction; thread-safe. Eviction order is deterministic (least recently
// used first, ties broken by insertion order).

#include <cstddef>
#include <cstdint>
#include <list>
#include <mutex>

#include "latent_types.hpp"

namespace qwan {
namespace reasoning {
namespace latent {

class ThoughtCache {
public:
    explicit ThoughtCache(const ThoughtCacheConfig& cfg = ThoughtCacheConfig());

    void configure(const ThoughtCacheConfig& cfg);
    const ThoughtCacheConfig& config() const { return cfg_; }

    // Removes all entries and resets counters/byte accounting.
    void clear();

    // Looks up a cached entry. Exact hash matches win; otherwise, when
    // embedding similarity is enabled, scans same-config/same-dim entries for
    // the highest cosine similarity >= threshold. On a hit, out receives a
    // copy, LRU order is updated, and info (if non-null) describes the match.
    bool lookup(uint64_t query_hash, uint64_t config_hash,
                const float* embedding, uint32_t dim,
                ThoughtCacheEntry& out, CacheLookupInfo* info = nullptr);

    // Inserts or updates an entry. Entries larger than max_bytes, or when the
    // cache is disabled, are rejected. Returns true if stored.
    bool insert(const ThoughtCacheEntry& entry);

    ThoughtCacheStats stats() const;
    size_t size() const;
    size_t bytes() const;

    static size_t entry_bytes(const ThoughtCacheEntry& entry);
    static float cosine_similarity(const float* a, const float* b, size_t dim);

private:
    struct Entry {
        ThoughtCacheEntry data;
        uint64_t sequence = 0;
    };

    bool enabled_locked() const;
    void evict_locked();

    ThoughtCacheConfig cfg_;
    mutable std::mutex mutex_;
    std::list<Entry> entries_;
    size_t bytes_ = 0;
    uint64_t sequence_ = 0;
    ThoughtCacheStats stats_;
};

}  // namespace latent
}  // namespace reasoning
}  // namespace qwan

#endif  // QWAN_REASONING_LATENT_THOUGHT_CACHE_HPP
