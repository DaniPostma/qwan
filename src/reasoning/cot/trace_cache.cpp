#include "trace_cache.hpp"

#include <algorithm>
#include <sstream>

namespace qwan::reasoning::cot {

bool TraceCacheKey::operator<(const TraceCacheKey& other) const {
    if (hi != other.hi) return hi < other.hi;
    if (lo != other.lo) return lo < other.lo;
    if (mode != other.mode) return mode < other.mode;
    return seed < other.seed;
}

std::string TraceCacheKey::hex() const {
    return hex_u64_pair(hi, lo) + "-" + hex_u64(seed) + "-" +
           std::to_string(mode);
}

TraceCacheKey make_trace_cache_key(std::string_view prompt, Mode mode,
                                   const CotConfig& cfg, std::string_view model_id,
                                   uint64_t effective_seed) {
    std::ostringstream os;
    os << "v1|" << model_id << '|' << mode_name(mode) << '|'
       << reasoning_style_name(cfg.style) << '|' << effective_seed << '|'
       << cfg.max_steps << '|' << cfg.min_steps << '|' << cfg.max_depth << '|'
       << cfg.control.branch_count << '|' << cfg.temp_reasoning << '|'
       << cfg.top_p_reasoning << '|' << cfg.budget.max_reasoning_tokens << '|'
       << cfg.formats.format << '|' << cfg.formats.show_work << '|'
       << cfg.formats.show_answer_only << '|' << cfg.safety.output_filter << '|'
       << normalize_whitespace(prompt);
    auto d = digest128(os.str());
    TraceCacheKey key;
    key.hi = d.first;
    key.lo = d.second;
    key.mode = static_cast<uint32_t>(mode);
    key.seed = effective_seed;
    return key;
}

MemoryTraceCache::MemoryTraceCache() = default;

MemoryTraceCache::MemoryTraceCache(const TraceCacheConfig& config) : config_(config) {}

void MemoryTraceCache::set_config(const TraceCacheConfig& config) {
    config_ = config;
    evict_if_needed();
}

bool MemoryTraceCache::is_expired(const Entry& entry) const {
    return config_.ttl_ticks > 0 && tick_ >= entry.created_tick &&
           (tick_ - entry.created_tick) > config_.ttl_ticks;
}

uint32_t MemoryTraceCache::purge_expired() {
    if (config_.ttl_ticks == 0) {
        return 0;
    }
    std::vector<TraceCacheKey> remove;
    for (const auto& entry : entries_) {
        if (is_expired(entry.second)) {
            remove.push_back(entry.first);
        }
    }
    for (const TraceCacheKey& key : remove) {
        auto it = entries_.find(key);
        if (it != entries_.end()) {
            total_bytes_ = total_bytes_ >= it->second.bytes ? total_bytes_ - it->second.bytes : 0;
            entries_.erase(it);
            ++stats_.expired;
        }
    }
    stats_.bytes = total_bytes_;
    stats_.entries = static_cast<uint32_t>(entries_.size());
    return static_cast<uint32_t>(remove.size());
}

void MemoryTraceCache::evict_if_needed() {
    while (!entries_.empty()) {
        bool over_entries = config_.max_entries > 0 &&
                            entries_.size() > config_.max_entries;
        bool over_bytes = config_.max_bytes > 0 && total_bytes_ > config_.max_bytes;
        if (!over_entries && !over_bytes) {
            break;
        }
        // Deterministic LRU: smallest last_access, tie by key order.
        auto best = entries_.begin();
        for (auto it = entries_.begin(); it != entries_.end(); ++it) {
            if (it->second.last_access < best->second.last_access) {
                best = it;
            }
        }
        total_bytes_ = total_bytes_ >= best->second.bytes ? total_bytes_ - best->second.bytes : 0;
        entries_.erase(best);
        ++stats_.evictions;
    }
    stats_.bytes = total_bytes_;
    stats_.entries = static_cast<uint32_t>(entries_.size());
}

bool MemoryTraceCache::lookup(const TraceCacheKey& key, TraceRecord& out) {
    ++tick_;
    purge_expired();
    if (!config_.enabled) {
        ++stats_.misses;
        return false;
    }
    auto it = entries_.find(key);
    if (it == entries_.end()) {
        ++stats_.misses;
        return false;
    }
    if (is_expired(it->second)) {
        total_bytes_ = total_bytes_ >= it->second.bytes ? total_bytes_ - it->second.bytes : 0;
        entries_.erase(it);
        ++stats_.expired;
        ++stats_.misses;
        stats_.bytes = total_bytes_;
        stats_.entries = static_cast<uint32_t>(entries_.size());
        return false;
    }
    it->second.last_access = tick_;
    out = it->second.record;
    ++stats_.hits;
    return true;
}

void MemoryTraceCache::store(const TraceCacheKey& key, const TraceRecord& record) {
    ++tick_;
    purge_expired();
    if (!config_.enabled) {
        return;
    }
    TraceRecord stored = record;
    if (config_.store_compressed_only) {
        stored.thought.steps.clear();
        stored.events.clear();
        stored.prompt.clear();
        stored.public_output.clear();
    }
    stored.cache_hit = false;
    uint64_t bytes = static_cast<uint64_t>(stored.estimated_bytes());

    auto existing = entries_.find(key);
    if (existing != entries_.end()) {
        total_bytes_ = total_bytes_ >= existing->second.bytes
                           ? total_bytes_ - existing->second.bytes
                           : 0;
        entries_.erase(existing);
    }
    Entry entry;
    entry.record = std::move(stored);
    entry.created_tick = tick_;
    entry.last_access = tick_;
    entry.bytes = bytes;
    entries_.emplace(key, std::move(entry));
    total_bytes_ += bytes;
    ++stats_.inserts;
    stats_.bytes = total_bytes_;
    stats_.entries = static_cast<uint32_t>(entries_.size());
    evict_if_needed();
}

bool MemoryTraceCache::erase(const TraceCacheKey& key) {
    auto it = entries_.find(key);
    if (it == entries_.end()) {
        return false;
    }
    total_bytes_ = total_bytes_ >= it->second.bytes ? total_bytes_ - it->second.bytes : 0;
    entries_.erase(it);
    stats_.bytes = total_bytes_;
    stats_.entries = static_cast<uint32_t>(entries_.size());
    return true;
}

void MemoryTraceCache::clear() {
    entries_.clear();
    total_bytes_ = 0;
    stats_.bytes = 0;
    stats_.entries = 0;
}

TraceCacheStats MemoryTraceCache::stats() const {
    TraceCacheStats s = stats_;
    s.bytes = total_bytes_;
    s.entries = static_cast<uint32_t>(entries_.size());
    return s;
}

CallbackTraceCache::CallbackTraceCache(TraceCacheLookupFn lookup,
                                       TraceCacheStoreFn store,
                                       TraceCacheEraseFn erase)
    : lookup_(std::move(lookup)), store_(std::move(store)), erase_(std::move(erase)) {}

bool CallbackTraceCache::lookup(const TraceCacheKey& key, TraceRecord& out) {
    if (!lookup_) {
        ++stats_.misses;
        return false;
    }
    bool hit = lookup_(key, out);
    if (hit) {
        ++stats_.hits;
    } else {
        ++stats_.misses;
    }
    return hit;
}

void CallbackTraceCache::store(const TraceCacheKey& key, const TraceRecord& record) {
    if (store_) {
        store_(key, record);
        ++stats_.inserts;
        ++stats_.entries;
    }
}

bool CallbackTraceCache::erase(const TraceCacheKey& key) {
    if (!erase_) {
        return false;
    }
    bool removed = erase_(key);
    if (removed && stats_.entries > 0) {
        --stats_.entries;
    }
    return removed;
}

void CallbackTraceCache::clear() {
    stats_.entries = 0;
    stats_.bytes = 0;
}

std::size_t CallbackTraceCache::size() const {
    return static_cast<std::size_t>(stats_.entries);
}

TraceCacheStats CallbackTraceCache::stats() const {
    return stats_;
}

bool serialize_cache_entry(const TraceCacheKey& key, const TraceRecord& record,
                           std::vector<uint8_t>& out) {
    std::vector<uint8_t> trace_bytes;
    if (!serialize_trace(record, trace_bytes)) {
        return false;
    }
    out.clear();
    out.push_back('Q');
    out.push_back('C');
    out.push_back('A');
    out.push_back('C');
    auto push_u32 = [&](uint32_t v) {
        for (int i = 0; i < 4; ++i) {
            out.push_back(static_cast<uint8_t>((v >> (8 * i)) & 0xFF));
        }
    };
    auto push_u64 = [&](uint64_t v) {
        for (int i = 0; i < 8; ++i) {
            out.push_back(static_cast<uint8_t>((v >> (8 * i)) & 0xFF));
        }
    };
    push_u64(key.hi);
    push_u64(key.lo);
    push_u32(key.mode);
    push_u64(key.seed);
    push_u32(static_cast<uint32_t>(trace_bytes.size()));
    out.insert(out.end(), trace_bytes.begin(), trace_bytes.end());
    return true;
}

bool deserialize_cache_entry(const uint8_t* data, std::size_t size,
                             TraceCacheKey& key, TraceRecord& record,
                             std::string* error) {
    auto fail = [&](const std::string& message) {
        if (error) *error = message;
        return false;
    };
    if (!data || size < 36 || data[0] != 'Q' || data[1] != 'C' ||
        data[2] != 'A' || data[3] != 'C') {
        return fail("bad cache entry");
    }
    auto read_u32 = [&](std::size_t off) -> uint32_t {
        uint32_t v = 0;
        for (int i = 0; i < 4; ++i) {
            v |= static_cast<uint32_t>(data[off + static_cast<std::size_t>(i)]) << (8 * i);
        }
        return v;
    };
    auto read_u64 = [&](std::size_t off) -> uint64_t {
        uint64_t v = 0;
        for (int i = 0; i < 8; ++i) {
            v |= static_cast<uint64_t>(data[off + static_cast<std::size_t>(i)]) << (8 * i);
        }
        return v;
    };
    std::size_t pos = 4;
    TraceCacheKey k;
    k.hi = read_u64(pos); pos += 8;
    k.lo = read_u64(pos); pos += 8;
    k.mode = read_u32(pos); pos += 4;
    k.seed = read_u64(pos); pos += 8;
    uint32_t trace_size = read_u32(pos); pos += 4;
    if (pos + trace_size != size) {
        return fail("cache entry size mismatch");
    }
    TraceRecord rec;
    if (!deserialize_trace(data + pos, trace_size, rec, error)) {
        return false;
    }
    key = k;
    record = std::move(rec);
    return true;
}

}  // namespace qwan::reasoning::cot
