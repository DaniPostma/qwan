#pragma once

// Exact-keyed reasoning result cache with optional semantic similarity lookup.
//
// Exact key = SHA-256 over canonical normalized (problem, model_id, params)
// fields. Entries carry trace_id, quality score, TTL and LRU access metadata.
// Logical ticks are caller-driven/deterministic (no wall clock), capacity
// eviction is deterministic LRU, and JSON persistence covers entries/config
// (similarity fingerprints can be rebuilt from traces via rebuild_similarity).

#include <cstddef>
#include <cstdint>
#include <filesystem>
#include <map>
#include <string>
#include <string_view>
#include <vector>

#include "common.hpp"
#include "json.hpp"
#include "similarity.hpp"
#include "trace.hpp"

namespace qwan {
namespace reasoning {
namespace cache {

struct ReasoningCacheConfig {
    std::size_t max_entries = 4096;
    std::uint64_t default_ttl_ticks = 0;  // 0 = no expiry
    SimilarityConfig similarity;
    BudgetLimits budget;
};

struct ReasoningCacheEntry {
    std::string key;
    std::string trace_id;
    double quality_score = 0.0;
    std::uint64_t created_tick = 0;
    std::uint64_t last_access_tick = 0;
    std::uint64_t hits = 0;
    std::uint64_t ttl_ticks = 0;
    std::uint64_t expires_tick = 0;  // 0 = never expires
    bool pinned = false;
    std::string model_id;
    std::string task;

    bool expired_at(std::uint64_t tick) const noexcept {
        return expires_tick != 0 && tick >= expires_tick;
    }
    Json to_json() const;
    static bool from_json(const Json& value, ReasoningCacheEntry& out,
                          std::string* error = nullptr);
};

struct CacheSimilarityMatch {
    std::string key;
    std::string trace_id;
    double similarity_score = 0.0;
    double quality_score = 0.0;
    Json to_json() const;
};

struct CacheQueryResult {
    bool exact_hit = false;
    std::string exact_key;
    std::string trace_id;
    double quality_score = 0.0;
    std::vector<CacheSimilarityMatch> similar;
    Json to_json() const;
    std::string to_json_string(bool pretty = true) const;
};

struct CacheStats {
    std::uint64_t puts = 0;
    std::uint64_t exact_hits = 0;
    std::uint64_t exact_misses = 0;
    std::uint64_t similarity_queries = 0;
    std::uint64_t similarity_hits = 0;
    std::uint64_t evictions = 0;
    std::uint64_t expirations = 0;
    std::uint64_t budget_rejections = 0;

    Json to_json() const;
};

std::string normalize_cache_field(std::string_view text);
std::string make_exact_cache_key(std::string_view problem,
                                 std::string_view model_id,
                                 std::string_view params = std::string_view());

class ReasoningCache {
 public:
    explicit ReasoningCache(const ReasoningCacheConfig& config = ReasoningCacheConfig());

    const ReasoningCacheConfig& config() const noexcept { return config_; }
    void set_config(const ReasoningCacheConfig& config);

    std::uint64_t tick() const noexcept { return tick_; }
    std::uint64_t advance_tick(std::uint64_t delta = 1) noexcept {
        tick_ += delta;
        return tick_;
    }

    bool put(const std::string& key, const std::string& trace_id,
             double quality_score = 0.0, std::uint64_t ttl_ticks = 0,
             bool pinned = false, const std::string& model_id = std::string(),
             const std::string& task = std::string(), BudgetTracker* budget = nullptr);

    // Convenience: computes the exact key from normalized inputs, stores entry
    // and indexes the trace fingerprint under that key for similarity lookup.
    bool put_trace(std::string_view problem, std::string_view model_id,
                   std::string_view params, const Trace& trace,
                   double quality_score = 0.0, std::uint64_t ttl_ticks = 0,
                   bool pinned = false, BudgetTracker* budget = nullptr);

    bool put_exact_trace(std::string_view problem, std::string_view model_id,
                         std::string_view params, const Trace& trace,
                         double quality_score = 0.0,
                         std::uint64_t ttl_ticks = 0, bool pinned = false,
                         BudgetTracker* budget = nullptr);

    // Restores a fully populated entry (used by qbin bridge / persistence).
    bool put_entry(const ReasoningCacheEntry& entry);
    void set_tick(std::uint64_t tick) noexcept { tick_ = tick; }

    bool get(const std::string& key, ReasoningCacheEntry& out);
    bool get_exact(std::string_view problem, std::string_view model_id,
                   std::string_view params, ReasoningCacheEntry& out);
    bool contains(const std::string& key) const;
    bool erase(const std::string& key);
    bool set_pinned(const std::string& key, bool pinned);
    bool touch(const std::string& key);

    CacheQueryResult query(std::string_view problem, std::string_view model_id,
                           std::string_view params, const Trace& query_trace,
                           const SimilarityQueryOptions& options = SimilarityQueryOptions(),
                           BudgetTracker* budget = nullptr);

    CacheQueryResult query_key_only(std::string_view problem,
                                    std::string_view model_id,
                                    std::string_view params);

    std::size_t evict_expired();
    std::size_t evict_to_capacity();
    std::size_t remove_expired() { return evict_expired(); }
    void clear();

    void rebuild_similarity(const std::map<std::string, Trace>& key_to_trace);
    SimilarityIndex& similarity_index() noexcept { return similarity_; }
    const SimilarityIndex& similarity_index() const noexcept { return similarity_; }
    const SimilarityIndex& similarity() const noexcept { return similarity_; }

    const std::map<std::string, ReasoningCacheEntry>& entries() const noexcept {
        return entries_;
    }
    const CacheStats& stats() const noexcept { return stats_; }
    Accounting& accounting() noexcept { return accounting_; }
    const Accounting& accounting() const noexcept { return accounting_; }

    Json to_json() const;
    std::string to_json_string(bool pretty = true) const;
    bool from_json(const Json& value, std::string* error = nullptr);
    bool save(const std::filesystem::path& path, bool pretty = true,
              std::string* error = nullptr) const;
    bool load(const std::filesystem::path& path, std::string* error = nullptr);

 private:
    void evict_key(const std::string& key);

    ReasoningCacheConfig config_;
    std::uint64_t tick_ = 0;
    std::map<std::string, ReasoningCacheEntry> entries_;
    SimilarityIndex similarity_;
    CacheStats stats_;
    Accounting accounting_;
};

}  // namespace cache
}  // namespace reasoning
}  // namespace qwan
