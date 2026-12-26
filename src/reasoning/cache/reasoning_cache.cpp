#include "reasoning_cache.hpp"

#include <algorithm>
#include <cmath>
#include <set>

#include "hash.hpp"

namespace qwan {
namespace reasoning {
namespace cache {

namespace {

std::string json_string(const Json& object, const char* key,
                        const std::string& fallback = std::string()) {
    const Json* value = object.find(key);
    if (value == nullptr || !value->is_string()) return fallback;
    return value->as_string();
}

bool json_bool(const Json& object, const char* key, bool fallback) {
    const Json* value = object.find(key);
    if (value == nullptr || !value->is_bool()) return fallback;
    return value->as_bool();
}

double json_number(const Json& object, const char* key, double fallback) {
    const Json* value = object.find(key);
    if (value == nullptr || !value->is_number()) return fallback;
    return value->as_number();
}

std::uint64_t json_uint(const Json& object, const char* key,
                        std::uint64_t fallback) {
    const Json* value = object.find(key);
    if (value == nullptr || !value->is_number()) return fallback;
    return value->as_uint64(fallback);
}

}  // namespace

std::string normalize_cache_field(std::string_view text) {
    std::string out = normalize_whitespace(lower_ascii(text));
    return out;
}

std::string make_exact_cache_key(std::string_view problem,
                                 std::string_view model_id,
                                 std::string_view params) {
    std::string material;
    const std::string p = normalize_cache_field(problem);
    const std::string m = normalize_cache_field(model_id);
    const std::string q = normalize_cache_field(params);
    material.reserve(p.size() + m.size() + q.size() + 48);
    material.append("qwan.reasoning.cache.key/1\n");
    material.append("problem:");
    material.append(p);
    material.push_back('\n');
    material.append("model:");
    material.append(m);
    material.push_back('\n');
    material.append("params:");
    material.append(q);
    return sha256_hex(material);
}

Json ReasoningCacheEntry::to_json() const {
    Json out = Json::object();
    out.set("key", Json::string(key));
    out.set("trace_id", Json::string(trace_id));
    out.set("quality_score", Json::number(round_to(quality_score, 6)));
    out.set("created_tick", Json::uinteger(created_tick));
    out.set("last_access_tick", Json::uinteger(last_access_tick));
    out.set("hits", Json::uinteger(hits));
    out.set("ttl_ticks", Json::uinteger(ttl_ticks));
    out.set("expires_tick", Json::uinteger(expires_tick));
    out.set("pinned", Json::boolean(pinned));
    out.set("model_id", Json::string(model_id));
    out.set("task", Json::string(task));
    return out;
}

bool ReasoningCacheEntry::from_json(const Json& value, ReasoningCacheEntry& out,
                                    std::string* error) {
    if (!value.is_object()) {
        if (error) *error = "cache entry is not an object";
        return false;
    }
    ReasoningCacheEntry entry;
    entry.key = json_string(value, "key");
    if (entry.key.empty()) {
        if (error) *error = "cache entry has empty key";
        return false;
    }
    entry.trace_id = json_string(value, "trace_id");
    entry.quality_score = json_number(value, "quality_score", 0.0);
    if (!std::isfinite(entry.quality_score)) entry.quality_score = 0.0;
    entry.created_tick = json_uint(value, "created_tick", 0);
    entry.last_access_tick = json_uint(value, "last_access_tick", entry.created_tick);
    entry.hits = json_uint(value, "hits", 0);
    entry.ttl_ticks = json_uint(value, "ttl_ticks", 0);
    entry.expires_tick = json_uint(value, "expires_tick", 0);
    entry.pinned = json_bool(value, "pinned", false);
    entry.model_id = json_string(value, "model_id");
    entry.task = json_string(value, "task");
    out = std::move(entry);
    return true;
}

Json CacheSimilarityMatch::to_json() const {
    Json out = Json::object();
    out.set("key", Json::string(key));
    out.set("trace_id", Json::string(trace_id));
    out.set("similarity_score", Json::number(round_to(similarity_score, 6)));
    out.set("quality_score", Json::number(round_to(quality_score, 6)));
    return out;
}

Json CacheQueryResult::to_json() const {
    Json out = Json::object();
    out.set("schema", Json::string("qwan.reasoning.cache.query/1"));
    out.set("exact_hit", Json::boolean(exact_hit));
    out.set("exact_key", Json::string(exact_key));
    out.set("trace_id", Json::string(trace_id));
    out.set("quality_score", Json::number(round_to(quality_score, 6)));
    Json list = Json::array();
    for (const auto& match : similar) list.push_back(match.to_json());
    out.set("similar", std::move(list));
    return out;
}

std::string CacheQueryResult::to_json_string(bool pretty) const {
    return to_json().dump(pretty ? 2 : -1);
}

Json CacheStats::to_json() const {
    Json out = Json::object();
    out.set("puts", Json::uinteger(puts));
    out.set("exact_hits", Json::uinteger(exact_hits));
    out.set("exact_misses", Json::uinteger(exact_misses));
    out.set("similarity_queries", Json::uinteger(similarity_queries));
    out.set("similarity_hits", Json::uinteger(similarity_hits));
    out.set("evictions", Json::uinteger(evictions));
    out.set("expirations", Json::uinteger(expirations));
    out.set("budget_rejections", Json::uinteger(budget_rejections));
    return out;
}

ReasoningCache::ReasoningCache(const ReasoningCacheConfig& config)
    : config_(config), similarity_(config.similarity) {}

void ReasoningCache::set_config(const ReasoningCacheConfig& config) {
    config_ = config;
    similarity_.set_config(config.similarity);
    evict_expired();
    evict_to_capacity();
}

void ReasoningCache::evict_key(const std::string& key) {
    auto it = entries_.find(key);
    if (it == entries_.end()) return;
    similarity_.remove(key);
    entries_.erase(it);
}

bool ReasoningCache::put(const std::string& key, const std::string& trace_id,
                         double quality_score, std::uint64_t ttl_ticks,
                         bool pinned, const std::string& model_id,
                         const std::string& task, BudgetTracker* budget) {
    if (key.empty()) return false;
    if (budget != nullptr && !budget->consume_events(1)) {
        ++stats_.budget_rejections;
        ++accounting_.budget_rejections;
        return false;
    }
    evict_expired();
    auto existing = entries_.find(key);
    const std::uint64_t now = tick_;
    const std::uint64_t effective_ttl =
        ttl_ticks != 0 ? ttl_ticks : config_.default_ttl_ticks;
    auto apply_fields = [&](ReasoningCacheEntry& entry) {
        entry.key = key;
        entry.trace_id = trace_id;
        entry.quality_score =
            std::isfinite(quality_score) ? quality_score : 0.0;
        entry.last_access_tick = now;
        entry.ttl_ticks = effective_ttl;
        entry.expires_tick =
            effective_ttl == 0 ? 0
                               : (now > UINT64_MAX - effective_ttl
                                      ? UINT64_MAX
                                      : now + effective_ttl);
        entry.pinned = pinned;
        entry.model_id = model_id;
        entry.task = task;
    };
    if (existing != entries_.end()) {
        apply_fields(existing->second);
        ++stats_.puts;
        return true;
    }

    if (config_.max_entries != 0 && entries_.size() >= config_.max_entries) {
        if (!evict_to_capacity()) {
            ++stats_.budget_rejections;
            ++accounting_.budget_rejections;
            return false;
        }
    }
    if (config_.max_entries != 0 && entries_.size() >= config_.max_entries) {
        // Capacity still full: attempt one deterministic LRU eviction.
        const ReasoningCacheEntry* victim = nullptr;
        for (const auto& item : entries_) {
            if (item.second.pinned) continue;
            if (victim == nullptr ||
                item.second.last_access_tick < victim->last_access_tick ||
                (item.second.last_access_tick == victim->last_access_tick &&
                 item.second.key < victim->key)) {
                victim = &item.second;
            }
        }
        if (victim == nullptr) {
            ++stats_.budget_rejections;
            ++accounting_.budget_rejections;
            return false;
        }
        const std::string victim_key = victim->key;
        evict_key(victim_key);
        ++stats_.evictions;
        ++accounting_.store_evictions;
    }

    ReasoningCacheEntry entry;
    entry.created_tick = now;
    entry.hits = 0;
    apply_fields(entry);
    entries_.emplace(key, std::move(entry));
    ++stats_.puts;
    return true;
}

bool ReasoningCache::put_trace(std::string_view problem, std::string_view model_id,
                               std::string_view params, const Trace& trace,
                               double quality_score, std::uint64_t ttl_ticks,
                               bool pinned, BudgetTracker* budget) {
    return put_exact_trace(problem, model_id, params, trace, quality_score,
                           ttl_ticks, pinned, budget);
}

bool ReasoningCache::put_exact_trace(std::string_view problem,
                                     std::string_view model_id,
                                     std::string_view params,
                                     const Trace& trace, double quality_score,
                                     std::uint64_t ttl_ticks, bool pinned,
                                     BudgetTracker* budget) {
    const std::string key = make_exact_cache_key(problem, model_id, params);
    if (!put(key, trace.id, quality_score, ttl_ticks, pinned,
             std::string(model_id), std::string(params), budget)) {
        return false;
    }
    TraceFingerprint fp = build_fingerprint(trace, similarity_.config());
    fp.id = key;
    similarity_.add(fp);
    return true;
}

bool ReasoningCache::put_entry(const ReasoningCacheEntry& entry) {
    if (entry.key.empty()) return false;
    if (config_.max_entries != 0 && entries_.size() >= config_.max_entries &&
        entries_.find(entry.key) == entries_.end()) {
        evict_to_capacity();
        if (entries_.size() >= config_.max_entries) {
            ++stats_.budget_rejections;
            ++accounting_.budget_rejections;
            return false;
        }
    }
    entries_[entry.key] = entry;
    similarity_.remove(entry.key);
    return true;
}

bool ReasoningCache::get(const std::string& key, ReasoningCacheEntry& out) {
    auto it = entries_.find(key);
    if (it == entries_.end()) {
        ++stats_.exact_misses;
        ++accounting_.cache_misses;
        return false;
    }
    if (it->second.expired_at(tick_)) {
        evict_key(key);
        ++stats_.expirations;
        ++stats_.exact_misses;
        ++accounting_.cache_misses;
        return false;
    }
    it->second.hits += 1;
    it->second.last_access_tick = tick_;
    out = it->second;
    ++stats_.exact_hits;
    ++accounting_.cache_hits;
    return true;
}

bool ReasoningCache::get_exact(std::string_view problem,
                               std::string_view model_id,
                               std::string_view params,
                               ReasoningCacheEntry& out) {
    return get(make_exact_cache_key(problem, model_id, params), out);
}

bool ReasoningCache::contains(const std::string& key) const {
    auto it = entries_.find(key);
    return it != entries_.end() && !it->second.expired_at(tick_);
}

bool ReasoningCache::erase(const std::string& key) {
    auto it = entries_.find(key);
    if (it == entries_.end()) return false;
    evict_key(key);
    return true;
}

bool ReasoningCache::set_pinned(const std::string& key, bool pinned) {
    auto it = entries_.find(key);
    if (it == entries_.end()) return false;
    it->second.pinned = pinned;
    return true;
}

bool ReasoningCache::touch(const std::string& key) {
    auto it = entries_.find(key);
    if (it == entries_.end() || it->second.expired_at(tick_)) return false;
    it->second.last_access_tick = tick_;
    return true;
}

CacheQueryResult ReasoningCache::query(std::string_view problem,
                                       std::string_view model_id,
                                       std::string_view params,
                                       const Trace& query_trace,
                                       const SimilarityQueryOptions& options,
                                       BudgetTracker* budget) {
    CacheQueryResult result;
    result.exact_key = make_exact_cache_key(problem, model_id, params);
    ReasoningCacheEntry entry;
    if (get(result.exact_key, entry)) {
        result.exact_hit = true;
        result.trace_id = entry.trace_id;
        result.quality_score = entry.quality_score;
        return result;
    }
    ++stats_.similarity_queries;
    TraceFingerprint fp = build_fingerprint(query_trace, similarity_.config());
    fp.id = result.exact_key;
    SimilarityQueryOptions query_options = options;
    query_options.top_k = options.top_k == 0 ? 1 : options.top_k;
    const auto matches =
        similarity_.find_similar(fp, query_options, &accounting_, budget);
    for (const auto& match : matches) {
        auto it = entries_.find(match.id);
        if (it == entries_.end()) continue;
        if (it->second.expired_at(tick_)) {
            evict_key(match.id);
            ++stats_.expirations;
            continue;
        }
        CacheSimilarityMatch cache_match;
        cache_match.key = match.id;
        cache_match.trace_id = it->second.trace_id;
        cache_match.similarity_score = match.score;
        cache_match.quality_score = it->second.quality_score;
        result.similar.push_back(std::move(cache_match));
    }
    if (!result.similar.empty()) {
        ++stats_.similarity_hits;
        ++accounting_.similarity_hits;
    }
    return result;
}

CacheQueryResult ReasoningCache::query_key_only(std::string_view problem,
                                                std::string_view model_id,
                                                std::string_view params) {
    CacheQueryResult result;
    result.exact_key = make_exact_cache_key(problem, model_id, params);
    ReasoningCacheEntry entry;
    if (get(result.exact_key, entry)) {
        result.exact_hit = true;
        result.trace_id = entry.trace_id;
        result.quality_score = entry.quality_score;
    }
    return result;
}

std::size_t ReasoningCache::evict_expired() {
    std::vector<std::string> expired;
    for (const auto& item : entries_) {
        if (item.second.expired_at(tick_)) expired.push_back(item.first);
    }
    for (const auto& key : expired) evict_key(key);
    stats_.expirations += expired.size();
    return expired.size();
}

std::size_t ReasoningCache::evict_to_capacity() {
    if (config_.max_entries == 0) return 0;
    std::size_t removed = 0;
    while (entries_.size() > config_.max_entries) {
        const ReasoningCacheEntry* victim = nullptr;
        for (const auto& item : entries_) {
            if (item.second.pinned) continue;
            if (victim == nullptr ||
                item.second.last_access_tick < victim->last_access_tick ||
                (item.second.last_access_tick == victim->last_access_tick &&
                 item.second.key < victim->key)) {
                victim = &item.second;
            }
        }
        if (victim == nullptr) break;
        const std::string key = victim->key;
        evict_key(key);
        ++removed;
        ++stats_.evictions;
        ++accounting_.store_evictions;
    }
    return removed;
}

void ReasoningCache::clear() {
    entries_.clear();
    similarity_.clear();
}

void ReasoningCache::rebuild_similarity(
    const std::map<std::string, Trace>& key_to_trace) {
    similarity_.clear();
    for (const auto& item : key_to_trace) {
        TraceFingerprint fp = build_fingerprint(item.second, similarity_.config());
        fp.id = item.first;
        similarity_.add(fp);
    }
}

Json ReasoningCache::to_json() const {
    Json root = Json::object();
    root.set("schema", Json::string("qwan.reasoning.cache/1"));
    root.set("format_version", Json::uinteger(kCacheFormatVersion));
    root.set("tick", Json::uinteger(tick_));
    Json config = Json::object();
    config.set("max_entries", Json::uinteger(config_.max_entries));
    config.set("default_ttl_ticks", Json::uinteger(config_.default_ttl_ticks));
    config.set("similarity_k", Json::uinteger(config_.similarity.minhash_k));
    config.set("shingle_size", Json::uinteger(config_.similarity.shingle_size));
    config.set("minhash_weight", Json::number(config_.similarity.minhash_weight));
    config.set("cosine_weight", Json::number(config_.similarity.cosine_weight));
    config.set("simhash_weight", Json::number(config_.similarity.simhash_weight));
    root.set("config", std::move(config));
    root.set("stats", stats_.to_json());
    Json entries = Json::array();
    for (const auto& item : entries_) entries.push_back(item.second.to_json());
    root.set("entries", std::move(entries));
    return root;
}

std::string ReasoningCache::to_json_string(bool pretty) const {
    return to_json().dump(pretty ? 2 : -1);
}

bool ReasoningCache::from_json(const Json& value, std::string* error) {
    if (!value.is_object()) {
        if (error) *error = "cache JSON root is not an object";
        return false;
    }
    const Json* schema = value.find("schema");
    if (schema != nullptr &&
        (!schema->is_string() || schema->as_string() != "qwan.reasoning.cache/1")) {
        if (error) *error = "unsupported cache schema";
        return false;
    }
    ReasoningCacheConfig config;
    const Json* config_json = value.find("config");
    if (config_json != nullptr && config_json->is_object()) {
        config.max_entries = static_cast<std::size_t>(
            json_uint(*config_json, "max_entries", config.max_entries));
        config.default_ttl_ticks =
            json_uint(*config_json, "default_ttl_ticks", config.default_ttl_ticks);
        config.similarity.minhash_k = static_cast<std::size_t>(
            json_uint(*config_json, "similarity_k", config.similarity.minhash_k));
        config.similarity.shingle_size = static_cast<std::size_t>(
            json_uint(*config_json, "shingle_size",
                      config.similarity.shingle_size));
        config.similarity.minhash_weight =
            json_number(*config_json, "minhash_weight",
                        config.similarity.minhash_weight);
        config.similarity.cosine_weight =
            json_number(*config_json, "cosine_weight",
                        config.similarity.cosine_weight);
        config.similarity.simhash_weight =
            json_number(*config_json, "simhash_weight",
                        config.similarity.simhash_weight);
    }
    const Json* entries_json = value.find("entries");
    if (entries_json == nullptr || !entries_json->is_array()) {
        if (error) *error = "cache JSON has no entries array";
        return false;
    }
    std::map<std::string, ReasoningCacheEntry> loaded;
    for (const auto& item : entries_json->as_array()) {
        ReasoningCacheEntry entry;
        if (!ReasoningCacheEntry::from_json(item, entry, error)) return false;
        if (loaded.find(entry.key) != loaded.end()) {
            if (error) *error = "duplicate cache key: " + entry.key;
            return false;
        }
        loaded.emplace(entry.key, std::move(entry));
    }
    config_ = config;
    similarity_.set_config(config.similarity);
    similarity_.clear();
    tick_ = json_uint(value, "tick", 0);
    entries_ = std::move(loaded);
    evict_expired();
    if (config_.max_entries != 0 && entries_.size() > config_.max_entries) {
        evict_to_capacity();
    }
    return true;
}

bool ReasoningCache::save(const std::filesystem::path& path, bool pretty,
                          std::string* error) const {
    return atomic_write_file(path, to_json_string(pretty), error);
}

bool ReasoningCache::load(const std::filesystem::path& path,
                          std::string* error) {
    std::string text;
    if (!read_text_file(path, text, error)) return false;
    Json parsed;
    JsonParseError parse_error;
    if (!parse_json(text, parsed, &parse_error)) {
        if (error) {
            *error = "cache JSON parse error at line " +
                     std::to_string(parse_error.line) + ": " +
                     parse_error.message;
        }
        return false;
    }
    return from_json(parsed, error);
}

}  // namespace cache
}  // namespace reasoning
}  // namespace qwan
