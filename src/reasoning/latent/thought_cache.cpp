#include "thought_cache.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <utility>

namespace qwan {
namespace reasoning {
namespace latent {

namespace {
constexpr size_t kEntryOverheadBytes =
    sizeof(uint64_t) * 2 + sizeof(uint32_t) * 5 + sizeof(float) * 2 +
    sizeof(HaltReason);
}

ThoughtCache::ThoughtCache(const ThoughtCacheConfig& cfg) : cfg_(cfg) {}

void ThoughtCache::configure(const ThoughtCacheConfig& cfg) {
    std::lock_guard<std::mutex> lock(mutex_);
    cfg_ = cfg;
    evict_locked();
}

void ThoughtCache::clear() {
    std::lock_guard<std::mutex> lock(mutex_);
    entries_.clear();
    bytes_ = 0;
    sequence_ = 0;
    stats_ = ThoughtCacheStats();
}

bool ThoughtCache::enabled_locked() const {
    return cfg_.enabled && cfg_.max_entries > 0 && cfg_.max_bytes > 0;
}

size_t ThoughtCache::entry_bytes(const ThoughtCacheEntry& entry) {
    return kEntryOverheadBytes +
           (entry.embedding.size() + entry.latent.size() + entry.readout.size()) *
               sizeof(float);
}

float ThoughtCache::cosine_similarity(const float* a, const float* b,
                                      size_t dim) {
    if (a == nullptr || b == nullptr || dim == 0) return 0.0f;
    double dot = 0.0;
    double na = 0.0;
    double nb = 0.0;
    for (size_t i = 0; i < dim; ++i) {
        const double x = static_cast<double>(a[i]);
        const double y = static_cast<double>(b[i]);
        dot += x * y;
        na += x * x;
        nb += y * y;
    }
    if (na <= 0.0 || nb <= 0.0) return 0.0f;
    const double denom = std::sqrt(na) * std::sqrt(nb);
    if (denom <= 0.0) return 0.0f;
    const double sim = dot / denom;
    if (sim > 1.0) return 1.0f;
    if (sim < -1.0) return -1.0f;
    return static_cast<float>(sim);
}

bool ThoughtCache::lookup(uint64_t query_hash, uint64_t config_hash,
                          const float* embedding, uint32_t dim,
                          ThoughtCacheEntry& out, CacheLookupInfo* info) {
    std::lock_guard<std::mutex> lock(mutex_);
    CacheLookupInfo local;
    local.kind = CacheHitKind::Miss;

    if (!enabled_locked()) {
        ++stats_.misses;
        if (info) *info = local;
        return false;
    }

    // Pass 1: exact content hash match (MRU order).
    for (auto it = entries_.begin(); it != entries_.end(); ++it) {
        ++local.entries_scanned;
        if (it->data.query_hash == query_hash &&
            it->data.config_hash == config_hash) {
            out = it->data;
            local.kind = CacheHitKind::Hash;
            local.similarity = 1.0f;
            entries_.splice(entries_.begin(), entries_, it);
            ++stats_.hits;
            ++stats_.hash_hits;
            if (info) *info = local;
            return true;
        }
    }

    // Pass 2: embedding cosine similarity across same-config entries.
    if (!cfg_.embedding_similarity_enabled || embedding == nullptr || dim == 0) {
        ++stats_.misses;
        if (info) *info = local;
        return false;
    }

    bool have_best = false;
    float best_sim = 0.0f;
    auto best_it = entries_.end();
    for (auto it = entries_.begin(); it != entries_.end(); ++it) {
        ++local.entries_scanned;
        if (it->data.config_hash != config_hash ||
            it->data.embedding_dim != dim ||
            it->data.embedding.size() != dim) {
            continue;
        }
        const float sim = cosine_similarity(
            embedding, it->data.embedding.data(), dim);
        local.bytes_compared += static_cast<uint64_t>(dim) * sizeof(float);
        local.macs += dim;
        if (sim >= cfg_.similarity_threshold &&
            (!have_best || sim > best_sim)) {
            have_best = true;
            best_sim = sim;
            best_it = it;
        }
    }

    if (!have_best || best_it == entries_.end()) {
        ++stats_.misses;
        if (info) *info = local;
        return false;
    }

    out = best_it->data;
    local.kind = CacheHitKind::Similarity;
    local.similarity = best_sim;
    entries_.splice(entries_.begin(), entries_, best_it);
    ++stats_.hits;
    ++stats_.similarity_hits;
    if (info) *info = local;
    return true;
}

bool ThoughtCache::insert(const ThoughtCacheEntry& entry) {
    std::lock_guard<std::mutex> lock(mutex_);
    if (!enabled_locked()) {
        ++stats_.rejections;
        return false;
    }
    if (entry.dim == 0 || entry.slots == 0) {
        ++stats_.rejections;
        return false;
    }
    if (entry.latent.size() != static_cast<size_t>(entry.dim) * entry.slots) {
        ++stats_.rejections;
        return false;
    }
    if (!entry.embedding.empty() &&
        entry.embedding.size() != entry.embedding_dim) {
        ++stats_.rejections;
        return false;
    }
    const size_t bytes = entry_bytes(entry);
    if (bytes > cfg_.max_bytes) {
        ++stats_.rejections;
        return false;
    }

    // Replace any existing entry with the same key.
    bool replaced = false;
    for (auto it = entries_.begin(); it != entries_.end();) {
        if (it->data.query_hash == entry.query_hash &&
            it->data.config_hash == entry.config_hash) {
            bytes_ -= entry_bytes(it->data);
            it = entries_.erase(it);
            replaced = true;
        } else {
            ++it;
        }
    }

    Entry e;
    e.data = entry;
    e.sequence = ++sequence_;
    entries_.push_front(std::move(e));
    bytes_ += bytes;
    if (replaced) {
        ++stats_.updates;
    } else {
        ++stats_.insertions;
    }
    evict_locked();
    return true;
}

void ThoughtCache::evict_locked() {
    while (!entries_.empty() &&
           (entries_.size() > cfg_.max_entries || bytes_ > cfg_.max_bytes)) {
        const size_t victim_bytes = entry_bytes(entries_.back().data);
        entries_.pop_back();
        bytes_ = bytes_ > victim_bytes ? bytes_ - victim_bytes : 0;
        ++stats_.evictions;
    }
}

ThoughtCacheStats ThoughtCache::stats() const {
    std::lock_guard<std::mutex> lock(mutex_);
    ThoughtCacheStats out = stats_;
    out.entries = entries_.size();
    out.bytes = bytes_;
    return out;
}

size_t ThoughtCache::size() const {
    std::lock_guard<std::mutex> lock(mutex_);
    return entries_.size();
}

size_t ThoughtCache::bytes() const {
    std::lock_guard<std::mutex> lock(mutex_);
    return bytes_;
}

}  // namespace latent
}  // namespace reasoning
}  // namespace qwan
