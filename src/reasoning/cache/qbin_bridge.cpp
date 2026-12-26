#include "qbin_bridge.hpp"

#include <algorithm>
#include <cstring>
#include <limits>
#include <map>
#include <tuple>

#include "binary.hpp"
#include "hash.hpp"
#include "json.hpp"

namespace qwan {
namespace reasoning {
namespace cache {

namespace {

constexpr std::uint8_t kPayloadMagic[4] = {'Q', 'T', 'E', '1'};

std::size_t align64(std::size_t value) {
    const std::size_t rem = value % 64;
    return rem == 0 ? value : value + (64 - rem);
}

std::uint64_t ms_to_ns(std::uint64_t ms) {
    if (ms > std::numeric_limits<std::uint64_t>::max() / 1000000ULL) {
        return std::numeric_limits<std::uint64_t>::max();
    }
    return ms * 1000000ULL;
}

bool key_less_unsigned(const std::string& a, const std::string& b) {
    const std::size_t n = std::min(a.size(), b.size());
    for (std::size_t i = 0; i < n; ++i) {
        const unsigned char ca = static_cast<unsigned char>(a[i]);
        const unsigned char cb = static_cast<unsigned char>(b[i]);
        if (ca != cb) return ca < cb;
    }
    return a.size() < b.size();
}

bool fail(std::string* error, const std::string& message) {
    if (error != nullptr) *error = message;
    return false;
}

void encode_pair_le64(ByteWriter& w, const TraceConfigRecord& r) {
    w.bytes(std::string_view(r.magic.data(), 4));
    w.u16(r.version);
    w.u16(r.flags);
    w.u32(r.event_count);
    w.u32(r.schema_hash);
    w.u32(r.mode);
    w.u32(r.max_events);
    w.u64(r.start_unix_ns);
    w.u64(r.end_unix_ns);
    w.u64(r.data_size);
    w.u64(r.reserved0);
    w.u64(r.reserved1);
}

}  // namespace

QbinStringTable::QbinStringTable() { strings_.push_back(std::string()); }

QbinStringTable QbinStringTable::build_sorted(
    const std::vector<std::string>& strings) {
    std::vector<std::string> nonempty;
    for (const auto& s : strings) {
        if (!s.empty()) nonempty.push_back(s);
    }
    std::sort(nonempty.begin(), nonempty.end(), key_less_unsigned);
    nonempty.erase(std::unique(nonempty.begin(), nonempty.end()), nonempty.end());
    QbinStringTable table;
    table.strings_.insert(table.strings_.end(), nonempty.begin(), nonempty.end());
    return table;
}

QbinStringTable QbinStringTable::from_ordered(
    const std::vector<std::string>& ordered) {
    QbinStringTable table;
    if (ordered.empty()) return table;
    table.strings_ = ordered;
    if (table.strings_.empty()) table.strings_.push_back(std::string());
    return table;
}

std::uint32_t QbinStringTable::id_for(const std::string& text) const noexcept {
    for (std::size_t i = 0; i < strings_.size(); ++i) {
        if (strings_[i] == text) return static_cast<std::uint32_t>(i);
    }
    return UINT32_MAX;
}

const std::string* QbinStringTable::string_for(std::uint32_t id) const noexcept {
    if (id >= strings_.size()) return nullptr;
    return &strings_[id];
}

void encode_trace_config(const TraceConfigRecord& record,
                         std::array<std::uint8_t, 64>& out) {
    ByteWriter w;
    w.reserve(64);
    encode_pair_le64(w, record);
    const std::string& bytes = w.data();
    std::memcpy(out.data(), bytes.data(), 64);
}

bool decode_trace_config(const std::uint8_t* data, TraceConfigRecord& out,
                         std::string* error) {
    ByteReader r(std::string_view(reinterpret_cast<const char*>(data), 64));
    std::string magic = r.bytes(4);
    TraceConfigRecord rec;
    if (magic != "QTRC") return fail(error, "bad TraceConfigRec magic");
    std::memcpy(rec.magic.data(), magic.data(), 4);
    rec.version = r.u16();
    rec.flags = r.u16();
    rec.event_count = r.u32();
    rec.schema_hash = r.u32();
    rec.mode = r.u32();
    rec.max_events = r.u32();
    rec.start_unix_ns = r.u64();
    rec.end_unix_ns = r.u64();
    rec.data_size = r.u64();
    rec.reserved0 = r.u64();
    rec.reserved1 = r.u64();
    if (!r.ok() || r.remaining() != 0) return fail(error, "bad TraceConfigRec size");
    if (rec.version != 1) return fail(error, "unsupported TraceConfigRec version");
    if ((rec.flags & ~0x7U) != 0) return fail(error, "TraceConfigRec reserved flags");
    if (rec.mode > 3) return fail(error, "TraceConfigRec bad mode");
    if (rec.end_unix_ns < rec.start_unix_ns) {
        return fail(error, "TraceConfigRec end before start");
    }
    if (rec.reserved0 != 0 || rec.reserved1 != 0) {
        return fail(error, "TraceConfigRec nonzero reserved field");
    }
    if (rec.max_events != 0 && rec.max_events < rec.event_count) {
        return fail(error, "TraceConfigRec max_events < event_count");
    }
    out = rec;
    return true;
}

void encode_trace_event(const TraceEventRecord& record,
                        std::array<std::uint8_t, 64>& out) {
    ByteWriter w;
    w.reserve(64);
    w.u64(record.seq);
    w.u64(record.timestamp_ns);
    w.u32(record.event_type);
    w.u32(record.node_id);
    w.u32(record.tensor_id);
    w.u32(record.kernel_id);
    w.u64(record.data_offset);
    w.u64(record.data_size);
    w.u32(record.flags);
    w.u32(record.payload_crc32c);
    w.u32(record.thread_id);
    w.u32(record.reserved0);
    std::memcpy(out.data(), w.data().data(), 64);
}

bool decode_trace_event(const std::uint8_t* data, TraceEventRecord& out,
                        std::string* error) {
    ByteReader r(std::string_view(reinterpret_cast<const char*>(data), 64));
    TraceEventRecord rec;
    rec.seq = r.u64();
    rec.timestamp_ns = r.u64();
    rec.event_type = r.u32();
    rec.node_id = r.u32();
    rec.tensor_id = r.u32();
    rec.kernel_id = r.u32();
    rec.data_offset = r.u64();
    rec.data_size = r.u64();
    rec.flags = r.u32();
    rec.payload_crc32c = r.u32();
    rec.thread_id = r.u32();
    rec.reserved0 = r.u32();
    if (!r.ok() || r.remaining() != 0) return fail(error, "bad TraceEventRec size");
    if (rec.event_type < 1 || rec.event_type > 6) {
        return fail(error, "TraceEventRec bad event_type");
    }
    if ((rec.flags & ~0x3U) != 0) return fail(error, "TraceEventRec reserved flags");
    if (rec.reserved0 != 0) return fail(error, "TraceEventRec nonzero reserved0");
    out = rec;
    return true;
}

void encode_cache_config(const ReasoningCacheConfigRecord& record,
                         std::array<std::uint8_t, 64>& out) {
    ByteWriter w;
    w.reserve(64);
    w.bytes(std::string_view(record.magic.data(), 4));
    w.u16(record.version);
    w.u16(record.flags);
    w.u32(record.entry_count);
    w.u32(record.bucket_count);
    w.u32(record.cache_format);
    w.u32(record.max_entry_bytes);
    w.u32(record.model_config_crc32c);
    w.u32(record.key_hash_seed);
    w.u64(record.total_data_size);
    w.u64(record.created_unix);
    w.u64(record.reserved0);
    w.u64(record.reserved1);
    std::memcpy(out.data(), w.data().data(), 64);
}

bool decode_cache_config(const std::uint8_t* data,
                         ReasoningCacheConfigRecord& out, std::string* error) {
    ByteReader r(std::string_view(reinterpret_cast<const char*>(data), 64));
    ReasoningCacheConfigRecord rec;
    const std::string magic = r.bytes(4);
    if (magic != "QRCC") return fail(error, "bad ReasoningCacheConfigRec magic");
    std::memcpy(rec.magic.data(), magic.data(), 4);
    rec.version = r.u16();
    rec.flags = r.u16();
    rec.entry_count = r.u32();
    rec.bucket_count = r.u32();
    rec.cache_format = r.u32();
    rec.max_entry_bytes = r.u32();
    rec.model_config_crc32c = r.u32();
    rec.key_hash_seed = r.u32();
    rec.total_data_size = r.u64();
    rec.created_unix = r.u64();
    rec.reserved0 = r.u64();
    rec.reserved1 = r.u64();
    if (!r.ok() || r.remaining() != 0) {
        return fail(error, "bad ReasoningCacheConfigRec size");
    }
    if (rec.version != 1) return fail(error, "unsupported cache config version");
    if ((rec.flags & ~0x7U) != 0) {
        return fail(error, "ReasoningCacheConfigRec reserved flags");
    }
    if (rec.entry_count == 0) {
        // zero entries valid
    }
    if (rec.bucket_count == 0) {
        return fail(error, "ReasoningCacheConfigRec bucket_count must be > 0");
    }
    if (rec.cache_format != 1) return fail(error, "unsupported cache_format");
    if (rec.max_entry_bytes == 0) {
        return fail(error, "ReasoningCacheConfigRec max_entry_bytes must be > 0");
    }
    if (rec.key_hash_seed != 0) {
        return fail(error, "ReasoningCacheConfigRec key_hash_seed must be 0");
    }
    if (rec.reserved0 != 0 || rec.reserved1 != 0) {
        return fail(error, "ReasoningCacheConfigRec nonzero reserved field");
    }
    out = rec;
    return true;
}

void encode_cache_entry(const ReasoningCacheRecord& record,
                        std::array<std::uint8_t, 64>& out) {
    ByteWriter w;
    w.reserve(64);
    w.u64(record.key_hash);
    w.u32(record.key_str);
    w.u32(record.flags);
    w.u64(record.value_offset);
    w.u64(record.value_len);
    w.u32(record.value_crc32c);
    w.u32(record.ref_count);
    w.u64(record.created_unix);
    w.u64(record.last_used_unix);
    w.u64(record.reserved0);
    std::memcpy(out.data(), w.data().data(), 64);
}

bool decode_cache_entry(const std::uint8_t* data, ReasoningCacheRecord& out,
                        std::string* error) {
    ByteReader r(std::string_view(reinterpret_cast<const char*>(data), 64));
    ReasoningCacheRecord rec;
    rec.key_hash = r.u64();
    rec.key_str = r.u32();
    rec.flags = r.u32();
    rec.value_offset = r.u64();
    rec.value_len = r.u64();
    rec.value_crc32c = r.u32();
    rec.ref_count = r.u32();
    rec.created_unix = r.u64();
    rec.last_used_unix = r.u64();
    rec.reserved0 = r.u64();
    if (!r.ok() || r.remaining() != 0) {
        return fail(error, "bad ReasoningCacheRec size");
    }
    if ((rec.flags & ~0x7U) != 0) {
        return fail(error, "ReasoningCacheRec reserved flags");
    }
    if (rec.key_str == 0) return fail(error, "ReasoningCacheRec empty key_str id");
    if (rec.value_len == 0) return fail(error, "ReasoningCacheRec zero value_len");
    if (rec.reserved0 != 0) {
        return fail(error, "ReasoningCacheRec nonzero reserved field");
    }
    out = rec;
    return true;
}

std::string encode_trace_event_payload(const TraceEvent& event) {
    ByteWriter w;
    w.bytes(std::string_view(reinterpret_cast<const char*>(kPayloadMagic), 4));
    w.str(canonicalize_event_kind(event.kind));
    w.str(event.name);
    w.str(event.content);
    w.boolean(event.ok);
    w.f64(event.score);
    w.u32(static_cast<std::uint32_t>(event.attributes.size()));
    for (const auto& attr : event.attributes) {
        w.str(attr.first);
        w.str(attr.second);
    }
    return w.take();
}

bool decode_trace_event_payload(std::string_view payload, TraceEvent& out,
                                std::string* error) {
    if (payload.size() < 4) return fail(error, "event payload too small");
    if (std::memcmp(payload.data(), kPayloadMagic, 4) != 0) {
        return fail(error, "bad event payload magic");
    }
    ByteReader r(payload.substr(4));
    TraceEvent event;
    event.kind = r.str(64);
    event.name = r.str(4096);
    event.content = r.str(64ULL * 1024ULL * 1024ULL);
    event.ok = r.boolean();
    event.score = r.f64();
    const std::uint32_t attr_count = r.u32();
    if (!r.ok()) return fail(error, "truncated event payload");
    if (attr_count > 4096) return fail(error, "too many event attributes");
    for (std::uint32_t i = 0; i < attr_count; ++i) {
        const std::string key = r.str(4096);
        const std::string value = r.str(1024ULL * 1024ULL);
        if (!r.ok()) return fail(error, "truncated event attributes");
        event.attributes[key] = value;
    }
    if (!r.eof()) return fail(error, "trailing bytes in event payload");
    out = std::move(event);
    return true;
}

bool pack_qbin_trace_sections(const Trace& trace, QbinTraceSections& out,
                              std::string* error,
                              const QbinTraceOptions& options) {
    QbinTraceSections sections;
    if (trace.events.size() > std::numeric_limits<std::uint32_t>::max()) {
        return fail(error, "trace has too many events for qbin v3");
    }
    sections.event_count = static_cast<std::uint32_t>(trace.events.size());
    std::uint64_t max_timestamp_ns = 0;
    std::uint64_t previous_timestamp_ns = 0;
    for (std::size_t i = 0; i < trace.events.size(); ++i) {
        const TraceEvent& event = trace.events[i];
        const std::string payload = encode_trace_event_payload(event);
        const std::size_t aligned = align64(sections.data.size());
        sections.data.resize(aligned, 0);
        TraceEventRecord record;
        record.seq = static_cast<std::uint64_t>(i);
        record.timestamp_ns = ms_to_ns(event.timestamp_ms);
        if (i > 0 && record.timestamp_ns < previous_timestamp_ns) {
            record.timestamp_ns = previous_timestamp_ns;
        }
        previous_timestamp_ns = record.timestamp_ns;
        if (record.timestamp_ns > max_timestamp_ns) {
            max_timestamp_ns = record.timestamp_ns;
        }
        record.event_type = 6;  // custom
        record.node_id = UINT32_MAX;
        record.tensor_id = UINT32_MAX;
        record.kernel_id = UINT32_MAX;
        record.data_offset = static_cast<std::uint64_t>(sections.data.size());
        record.data_size = static_cast<std::uint64_t>(payload.size());
        record.flags = 0;
        if (!event.ok) record.flags |= 0x1U;
        auto truncated = event.attributes.find("truncated");
        if (truncated != event.attributes.end() &&
            (truncated->second == "true" || truncated->second == "1" ||
             truncated->second == "yes")) {
            record.flags |= 0x2U;
        }
        record.payload_crc32c = crc32c(payload);
        record.thread_id = 0;
        record.reserved0 = 0;
        sections.data.insert(sections.data.end(), payload.begin(), payload.end());
        std::array<std::uint8_t, 64> encoded{};
        encode_trace_event(record, encoded);
        sections.events.insert(sections.events.end(), encoded.begin(), encoded.end());
    }
    sections.data.resize(align64(sections.data.size()), 0);
    if (options.max_events != 0 &&
        options.max_events < sections.event_count) {
        return fail(error, "TraceConfigRec max_events < event_count");
    }

    TraceConfigRecord config;
    config.event_count = sections.event_count;
    config.schema_hash = crc32c(options.schema);
    config.mode = options.mode;
    config.flags = static_cast<std::uint16_t>(options.flags & 0x7U);
    config.max_events = options.max_events;
    config.data_size = static_cast<std::uint64_t>(sections.data.size());
    std::uint64_t start_ns = options.start_unix_ns;
    if (start_ns == 0 && options.derive_times_from_metadata &&
        trace.metadata.created_unix != 0) {
        if (trace.metadata.created_unix >
            std::numeric_limits<std::uint64_t>::max() / 1000000000ULL) {
            start_ns = std::numeric_limits<std::uint64_t>::max();
        } else {
            start_ns = trace.metadata.created_unix * 1000000000ULL;
        }
    }
    std::uint64_t end_ns = options.end_unix_ns;
    if (end_ns == 0) {
        end_ns = std::max(start_ns, max_timestamp_ns);
    }
    if (end_ns < start_ns) end_ns = start_ns;
    config.start_unix_ns = start_ns;
    config.end_unix_ns = end_ns;
    encode_trace_config(config, sections.config);
    out = std::move(sections);
    return true;
}

bool unpack_qbin_trace_sections(const QbinTraceSections& sections, Trace& out,
                                std::string* error) {
    TraceConfigRecord config;
    if (!decode_trace_config(sections.config.data(), config, error)) return false;
    if (config.event_count != sections.event_count) {
        return fail(error, "trace event_count mismatch");
    }
    if (sections.events.size() !=
        static_cast<std::size_t>(config.event_count) * 64) {
        return fail(error, "section 105 size does not match event_count*64");
    }
    if (sections.data.size() != config.data_size) {
        return fail(error, "section 106 size does not match config data_size");
    }
    if (config.mode == 0 && config.event_count != 0) {
        return fail(error, "TraceConfigRec mode off with events");
    }

    Trace trace;
    trace.format_version = kTraceFormatVersion;
    trace.revision = 1;
    trace.metadata.source = "qbin.trace";
    trace.metadata.created_unix = config.start_unix_ns / 1000000000ULL;
    std::uint64_t previous_seq = 0;
    bool have_seq = false;
    std::uint64_t previous_timestamp = 0;
    bool have_timestamp = false;
    std::vector<std::pair<std::uint64_t, std::uint64_t>> ranges;

    for (std::uint32_t i = 0; i < config.event_count; ++i) {
        TraceEventRecord record;
        if (!decode_trace_event(sections.events.data() +
                                    static_cast<std::size_t>(i) * 64,
                                record, error)) {
            return false;
        }
        if (have_seq && record.seq <= previous_seq) {
            return fail(error, "TraceEventRec seq not strictly increasing");
        }
        have_seq = true;
        previous_seq = record.seq;
        if (have_timestamp && record.timestamp_ns < previous_timestamp) {
            return fail(error, "TraceEventRec timestamps not nondecreasing");
        }
        have_timestamp = true;
        previous_timestamp = record.timestamp_ns;

        std::string_view payload;
        if (record.data_size != 0) {
            if ((record.data_offset % 64) != 0) {
                return fail(error, "TraceEventRec data_offset not 64-byte aligned");
            }
            if (record.data_offset > sections.data.size() ||
                record.data_size > sections.data.size() - record.data_offset) {
                return fail(error, "TraceEventRec data slice out of bounds");
            }
            payload = std::string_view(
                reinterpret_cast<const char*>(sections.data.data() +
                                              record.data_offset),
                static_cast<std::size_t>(record.data_size));
            if (crc32c(payload) != record.payload_crc32c) {
                return fail(error, "TraceEventRec payload CRC32C mismatch");
            }
            ranges.emplace_back(record.data_offset,
                                record.data_offset + record.data_size);
        } else if (record.payload_crc32c != 0) {
            return fail(error, "TraceEventRec CRC nonzero for empty slice");
        }

        TraceEvent event;
        if (!payload.empty()) {
            if (!decode_trace_event_payload(payload, event, error)) return false;
        } else {
            // Spec allows zero-length event data slices. Synthesize a neutral
            // event rather than rejecting third-party qbin trace payloads.
            event.kind = "other";
            event.name = "qbin_event_type_" + std::to_string(record.event_type);
            event.ok = (record.flags & 0x1U) == 0;
        }
        event.seq = record.seq;
        event.timestamp_ms = record.timestamp_ns / 1000000ULL;
        event.ok = (record.flags & 0x1U) == 0;
        trace.events.push_back(std::move(event));
    }

    std::sort(ranges.begin(), ranges.end());
    for (std::size_t i = 1; i < ranges.size(); ++i) {
        if (ranges[i].first < ranges[i - 1].second) {
            return fail(error, "overlapping section 106 trace data slices");
        }
    }
    seal_trace(trace);
    out = std::move(trace);
    return true;
}

bool pack_reasoning_cache_sections(const ReasoningCache& cache,
                                   const QbinStringTable& strings,
                                   QbinReasoningCacheSections& out,
                                   std::string* error,
                                   const QbinReasoningCacheOptions& options) {
    QbinReasoningCacheSections sections;
    if (cache.entries().size() > std::numeric_limits<std::uint32_t>::max()) {
        return fail(error, "too many reasoning cache entries for qbin v3");
    }
    struct Pending {
        std::string key;
        ReasoningCacheRecord record;
    };
    std::vector<Pending> pending;
    pending.reserve(cache.entries().size());
    std::uint32_t max_value_len = 0;
    for (const auto& item : cache.entries()) {
        const std::string& key = item.first;
        const ReasoningCacheEntry& entry = item.second;
        const std::uint32_t key_id = strings.id_for(key);
        if (key_id == UINT32_MAX || key_id == 0) {
            return fail(error, "cache key missing from qbin string table: " + key);
        }
        const std::string value = entry.to_json().dump(-1);
        if (value.empty() || value.size() > std::numeric_limits<std::uint32_t>::max()) {
            return fail(error, "cache value too large for qbin record");
        }
        const std::size_t aligned = align64(sections.data.size());
        sections.data.resize(aligned, 0);
        Pending p;
        p.key = key;
        p.record.key_hash = fnv1a64(key);
        p.record.key_str = key_id;
        p.record.flags = 0x1U;  // valid
        if (entry.pinned) p.record.flags |= 0x2U;
        p.record.flags |= 0x4U;  // lru
        p.record.value_offset = static_cast<std::uint64_t>(sections.data.size());
        p.record.value_len = static_cast<std::uint64_t>(value.size());
        p.record.value_crc32c = crc32c(value);
        p.record.ref_count = static_cast<std::uint32_t>(
            std::min<std::uint64_t>(entry.hits, UINT32_MAX));
        p.record.created_unix = options.created_unix;
        p.record.last_used_unix = options.created_unix;
        p.record.reserved0 = 0;
        sections.data.insert(sections.data.end(), value.begin(), value.end());
        max_value_len = std::max(max_value_len,
                                 static_cast<std::uint32_t>(value.size()));
        pending.push_back(std::move(p));
    }
    sections.data.resize(align64(sections.data.size()), 0);

    std::sort(pending.begin(), pending.end(),
              [](const Pending& a, const Pending& b) {
                  if (a.record.key_hash != b.record.key_hash) {
                      return a.record.key_hash < b.record.key_hash;
                  }
                  return key_less_unsigned(a.key, b.key);
              });
    for (const auto& p : pending) {
        std::array<std::uint8_t, 64> encoded{};
        encode_cache_entry(p.record, encoded);
        sections.entries.insert(sections.entries.end(), encoded.begin(),
                                encoded.end());
    }
    sections.entry_count = static_cast<std::uint32_t>(pending.size());

    ReasoningCacheConfigRecord config;
    config.flags = static_cast<std::uint16_t>(options.flags & 0x7U);
    config.entry_count = sections.entry_count;
    config.bucket_count =
        options.bucket_count != 0
            ? options.bucket_count
            : static_cast<std::uint32_t>(
                  std::max<std::size_t>(1, sections.entry_count * 2 + 1));
    config.cache_format = 1;
    config.max_entry_bytes =
        options.max_entry_bytes != 0
            ? options.max_entry_bytes
            : std::max<std::uint32_t>(1, max_value_len);
    if (config.max_entry_bytes < max_value_len) {
        return fail(error, "max_entry_bytes smaller than encoded cache value");
    }
    config.model_config_crc32c = options.model_config_crc32c;
    config.key_hash_seed = 0;
    config.total_data_size = static_cast<std::uint64_t>(sections.data.size());
    config.created_unix = options.created_unix;
    encode_cache_config(config, sections.config);
    out = std::move(sections);
    return true;
}

bool pack_reasoning_cache_sections_local(
    const ReasoningCache& cache, QbinReasoningCacheSections& out,
    std::string* error, const QbinReasoningCacheOptions& options) {
    std::vector<std::string> keys;
    keys.reserve(cache.entries().size());
    for (const auto& item : cache.entries()) keys.push_back(item.first);
    const QbinStringTable strings = QbinStringTable::build_sorted(keys);
    return pack_reasoning_cache_sections(cache, strings, out, error, options);
}

bool unpack_reasoning_cache_sections(
    const QbinReasoningCacheSections& sections, const QbinStringTable& strings,
    ReasoningCache& out, std::string* error) {
    ReasoningCacheConfigRecord config;
    if (!decode_cache_config(sections.config.data(), config, error)) return false;
    if (config.entry_count != sections.entry_count) {
        return fail(error, "cache entry_count mismatch");
    }
    if (sections.entries.size() !=
        static_cast<std::size_t>(config.entry_count) * 64) {
        return fail(error, "section 108 size does not match entry_count*64");
    }
    if (sections.data.size() != config.total_data_size) {
        return fail(error, "section 109 size does not match total_data_size");
    }
    if (config.entry_count == 0 && config.total_data_size != 0) {
        return fail(error, "empty cache with nonempty section 109");
    }

    std::vector<std::pair<std::uint64_t, std::uint64_t>> ranges;
    std::map<std::string, ReasoningCacheEntry> loaded;
    std::string previous_key;
    std::uint64_t previous_hash = 0;
    bool have_previous = false;

    for (std::uint32_t i = 0; i < config.entry_count; ++i) {
        ReasoningCacheRecord record;
        if (!decode_cache_entry(sections.entries.data() +
                                    static_cast<std::size_t>(i) * 64,
                                record, error)) {
            return false;
        }
        if ((record.flags & 0x1U) == 0) {
            return fail(error, "ReasoningCacheRec valid flag not set");
        }
        const std::string* key_ptr = strings.string_for(record.key_str);
        if (key_ptr == nullptr || key_ptr->empty()) {
            return fail(error, "ReasoningCacheRec invalid key_str id");
        }
        const std::string& key = *key_ptr;
        if (fnv1a64(key) != record.key_hash) {
            return fail(error, "ReasoningCacheRec key_hash mismatch");
        }
        if (have_previous) {
            if (record.key_hash < previous_hash ||
                (record.key_hash == previous_hash &&
                 !key_less_unsigned(previous_key, key))) {
                return fail(error, "ReasoningCacheRec entries not sorted/unique");
            }
        }
        have_previous = true;
        previous_hash = record.key_hash;
        previous_key = key;

        if (record.value_len > config.max_entry_bytes) {
            return fail(error, "ReasoningCacheRec value_len exceeds max_entry_bytes");
        }
        if ((record.value_offset % 64) != 0) {
            return fail(error, "ReasoningCacheRec value_offset not 64-byte aligned");
        }
        if (record.value_offset > sections.data.size() ||
            record.value_len > sections.data.size() - record.value_offset) {
            return fail(error, "ReasoningCacheRec value slice out of bounds");
        }
        const std::string_view value(
            reinterpret_cast<const char*>(sections.data.data() +
                                          record.value_offset),
            static_cast<std::size_t>(record.value_len));
        if (crc32c(value) != record.value_crc32c) {
            return fail(error, "ReasoningCacheRec value CRC32C mismatch");
        }
        ranges.emplace_back(record.value_offset,
                            record.value_offset + record.value_len);

        Json parsed;
        JsonParseError parse_error;
        if (!parse_json(std::string(value), parsed, &parse_error)) {
            return fail(error, "ReasoningCacheRec value JSON parse error");
        }
        ReasoningCacheEntry entry;
        if (!ReasoningCacheEntry::from_json(parsed, entry, error)) return false;
        if (entry.key != key) {
            return fail(error, "ReasoningCacheRec value key mismatch");
        }
        if (entry.trace_id.empty()) {
            // trace_id may be empty only if originally stored that way; keep.
        }
        if (loaded.find(key) != loaded.end()) {
            return fail(error, "duplicate cache key in section 108");
        }
        loaded.emplace(key, std::move(entry));
    }
    std::sort(ranges.begin(), ranges.end());
    for (std::size_t i = 1; i < ranges.size(); ++i) {
        if (ranges[i].first < ranges[i - 1].second) {
            return fail(error, "overlapping section 109 cache value slices");
        }
    }

    // Preserve loaded entries; capacity is at least the loaded count.
    ReasoningCacheConfig cache_config;
    cache_config.max_entries =
        loaded.empty() ? 4096 : std::max<std::size_t>(loaded.size(), 1);
    out.clear();
    out.set_config(cache_config);
    for (const auto& item : loaded) {
        if (!out.put_entry(item.second)) {
            return fail(error, "failed to restore reasoning cache entry");
        }
    }
    return true;
}

}  // namespace cache
}  // namespace reasoning
}  // namespace qwan
