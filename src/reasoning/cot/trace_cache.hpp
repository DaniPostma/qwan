// Trace cache integration surface (A21).
//
// `TraceCache` is the abstract boundary A21 can back with the qbin-v3
// ReasoningCache sections (107–109) or a persistent store. `MemoryTraceCache`
// is a deterministic bounded LRU used by the engine and tests.
#pragma once

#include "config.hpp"
#include "trace.hpp"

#include <cstddef>
#include <cstdint>
#include <functional>
#include <map>
#include <string>
#include <string_view>
#include <vector>

namespace qwan::reasoning::cot {

struct TraceCacheKey {
    uint64_t hi = 0;
    uint64_t lo = 0;
    uint32_t mode = 0;
    uint64_t seed = 0;

    bool operator==(const TraceCacheKey& other) const {
        return hi == other.hi && lo == other.lo && mode == other.mode && seed == other.seed;
    }
    bool operator!=(const TraceCacheKey& other) const { return !(*this == other); }
    bool operator<(const TraceCacheKey& other) const;
    std::string hex() const;
};

TraceCacheKey make_trace_cache_key(std::string_view prompt, Mode mode,
                                   const CotConfig& config, std::string_view model_id,
                                   uint64_t effective_seed);

struct TraceCacheConfig {
    bool enabled = true;
    uint32_t max_entries = 256;
    uint64_t max_bytes = 8ULL * 1024ULL * 1024ULL;
    uint64_t ttl_ticks = 0;  // 0 = no expiry
    bool store_compressed_only = false;
};

struct TraceCacheStats {
    uint64_t hits = 0;
    uint64_t misses = 0;
    uint64_t inserts = 0;
    uint64_t evictions = 0;
    uint64_t expired = 0;
    uint64_t bytes = 0;
    uint32_t entries = 0;
};

class TraceCache {
public:
    virtual ~TraceCache() = default;
    virtual bool lookup(const TraceCacheKey& key, TraceRecord& out) = 0;
    virtual void store(const TraceCacheKey& key, const TraceRecord& record) = 0;
    virtual bool erase(const TraceCacheKey& key) = 0;
    virtual void clear() = 0;
    virtual std::size_t size() const = 0;
    virtual TraceCacheStats stats() const = 0;
};

class MemoryTraceCache : public TraceCache {
public:
    MemoryTraceCache();
    explicit MemoryTraceCache(const TraceCacheConfig& config);

    bool lookup(const TraceCacheKey& key, TraceRecord& out) override;
    void store(const TraceCacheKey& key, const TraceRecord& record) override;
    bool erase(const TraceCacheKey& key) override;
    void clear() override;
    std::size_t size() const override { return entries_.size(); }
    TraceCacheStats stats() const override;

    void set_config(const TraceCacheConfig& config);
    const TraceCacheConfig& config() const { return config_; }
    uint64_t tick() const { return tick_; }
    // Removes expired entries; called automatically on lookup/store.
    uint32_t purge_expired();

private:
    struct Entry {
        TraceRecord record;
        uint64_t created_tick = 0;
        uint64_t last_access = 0;
        uint64_t bytes = 0;
    };

    void evict_if_needed();
    bool is_expired(const Entry& entry) const;

    TraceCacheConfig config_;
    std::map<TraceCacheKey, Entry> entries_;
    uint64_t tick_ = 0;
    uint64_t total_bytes_ = 0;
    TraceCacheStats stats_;
};

// Adapter for A21 callbacks backed by an external qbin reasoning cache. Any
// unset callback delegates to an optional fallback cache or returns a miss.
using TraceCacheLookupFn =
    std::function<bool(const TraceCacheKey&, TraceRecord&)>;
using TraceCacheStoreFn =
    std::function<void(const TraceCacheKey&, const TraceRecord&)>;
using TraceCacheEraseFn =
    std::function<bool(const TraceCacheKey&)>;

class CallbackTraceCache : public TraceCache {
public:
    CallbackTraceCache(TraceCacheLookupFn lookup, TraceCacheStoreFn store,
                       TraceCacheEraseFn erase = TraceCacheEraseFn());

    bool lookup(const TraceCacheKey& key, TraceRecord& out) override;
    void store(const TraceCacheKey& key, const TraceRecord& record) override;
    bool erase(const TraceCacheKey& key) override;
    void clear() override;
    std::size_t size() const override;
    TraceCacheStats stats() const override;

private:
    TraceCacheLookupFn lookup_;
    TraceCacheStoreFn store_;
    TraceCacheEraseFn erase_;
    mutable TraceCacheStats stats_;
};

// Deterministic key+trace persistence bundle for A21's qbin cache payload:
// magic "QCAC" | key | trace bytes length u32 | trace bytes.
bool serialize_cache_entry(const TraceCacheKey& key, const TraceRecord& record,
                           std::vector<uint8_t>& out);
bool deserialize_cache_entry(const uint8_t* data, std::size_t size,
                             TraceCacheKey& key, TraceRecord& record,
                             std::string* error = nullptr);

}  // namespace qwan::reasoning::cot
