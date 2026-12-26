#pragma once

// qbin v3 bridge for trace sections 104-106 and reasoning-cache sections
// 107-109 (section kind 15), following docs/spec/qbin-v3.md section 15.
//
// Normative record sizes/fields implemented here (all little-endian):
//   TraceConfigRec         64 B  magic "QTRC", version 1, flags/mode/max_events,
//                                event_count, schema_hash, start/end Unix ns,
//                                data_size, reserved 0
//   TraceEventRec          64 B  seq, timestamp_ns, event_type, node/tensor/
//                                kernel ids, data_offset, data_size, flags,
//                                payload_crc32c, thread_id, reserved 0
//   ReasoningCacheConfigRec 64 B magic "QRCC", version 1, flags, entry_count,
//                                bucket_count, cache_format=1,
//                                max_entry_bytes, model_config_crc32c,
//                                key_hash_seed=0, total_data_size,
//                                created_unix, reserved 0
//   ReasoningCacheRec      64 B  key_hash (FNV-1a 64), key_str (u32 ID into
//                                section 2 string pool), flags, value_offset,
//                                value_len, value_crc32c, ref_count,
//                                created_unix, last_used_unix, reserved 0
//
// Section 106/109 payloads are BLOB byte strings with every referenced slice
// starting at a 64-byte-aligned section-relative offset; padding bytes are 0.
//
// Bridge payload conventions (inside the spec's opaque data slices):
//   TraceEventRec data slice ("QTE1" payload):
//     "QTE1" | str kind | str name | str content | u8 ok | f64 score |
//     u32 attr_count | attr_count * (str key, str value)
//     event_type is 6 (custom); flags bit0 = !ok, bit1 = truncated attr.
//     node/tensor/kernel IDs are UINT32_MAX, thread_id = 0.
//   ReasoningCacheRec value slice: compact canonical JSON object matching
//     ReasoningCacheEntry (key included and must equal the resolved key_str).
//
// NOTE: src/train/distill/teacher_cache.{hpp,cpp} also claims sections 104-106
// with a different, non-normative QWTD layout; this bridge follows the spec
// section 15 normative layout and cannot share binaries with that layout.

#include <array>
#include <cstdint>
#include <string>
#include <vector>

#include "common.hpp"
#include "reasoning_cache.hpp"
#include "trace.hpp"

namespace qwan {
namespace reasoning {
namespace cache {

constexpr std::size_t kQbinTraceConfigRecordSize = 64;
constexpr std::size_t kQbinTraceEventRecordSize = 64;
constexpr std::size_t kQbinCacheConfigRecordSize = 64;
constexpr std::size_t kQbinCacheEntryRecordSize = 64;
constexpr std::uint32_t kQbinSectionTraceConfig = 104;
constexpr std::uint32_t kQbinSectionTraceEvents = 105;
constexpr std::uint32_t kQbinSectionTraceData = 106;
constexpr std::uint32_t kQbinSectionCacheConfig = 107;
constexpr std::uint32_t kQbinSectionCacheEntries = 108;
constexpr std::uint32_t kQbinSectionCacheData = 109;
constexpr std::uint16_t kQbinSectionKindRuntimeCache = 15;

// String-ID table compatible with qbin section 2 semantics: ID 0 is always the
// empty string; for a standalone table non-empty strings are sorted strictly
// ascending by unsigned byte order. When integrating with a full qbin file,
// construct with from_ordered() using the file's global string pool.
class QbinStringTable {
 public:
    QbinStringTable();

    static QbinStringTable build_sorted(const std::vector<std::string>& strings);
    static QbinStringTable from_ordered(const std::vector<std::string>& ordered);

    std::size_t size() const noexcept { return strings_.size(); }
    std::uint32_t id_for(const std::string& text) const noexcept;
    const std::string* string_for(std::uint32_t id) const noexcept;
    const std::vector<std::string>& strings() const noexcept { return strings_; }

 private:
    std::vector<std::string> strings_;
};

// Exact 64-byte record layouts from docs/spec/qbin-v3.md section 15.
struct TraceConfigRecord {
    std::array<char, 4> magic{{'Q', 'T', 'R', 'C'}};
    std::uint16_t version = 1;
    std::uint16_t flags = 0;
    std::uint32_t event_count = 0;
    std::uint32_t schema_hash = 0;
    std::uint32_t mode = 1;
    std::uint32_t max_events = 0;
    std::uint64_t start_unix_ns = 0;
    std::uint64_t end_unix_ns = 0;
    std::uint64_t data_size = 0;
    std::uint64_t reserved0 = 0;
    std::uint64_t reserved1 = 0;
};

struct TraceEventRecord {
    std::uint64_t seq = 0;
    std::uint64_t timestamp_ns = 0;
    std::uint32_t event_type = 6;
    std::uint32_t node_id = UINT32_MAX;
    std::uint32_t tensor_id = UINT32_MAX;
    std::uint32_t kernel_id = UINT32_MAX;
    std::uint64_t data_offset = 0;
    std::uint64_t data_size = 0;
    std::uint32_t flags = 0;
    std::uint32_t payload_crc32c = 0;
    std::uint32_t thread_id = 0;
    std::uint32_t reserved0 = 0;
};

struct ReasoningCacheConfigRecord {
    std::array<char, 4> magic{{'Q', 'R', 'C', 'C'}};
    std::uint16_t version = 1;
    std::uint16_t flags = 7;  // persistent | ordered | lru
    std::uint32_t entry_count = 0;
    std::uint32_t bucket_count = 1;
    std::uint32_t cache_format = 1;
    std::uint32_t max_entry_bytes = 1;
    std::uint32_t model_config_crc32c = 0;
    std::uint32_t key_hash_seed = 0;
    std::uint64_t total_data_size = 0;
    std::uint64_t created_unix = 0;
    std::uint64_t reserved0 = 0;
    std::uint64_t reserved1 = 0;
};

struct ReasoningCacheRecord {
    std::uint64_t key_hash = 0;
    std::uint32_t key_str = 0;
    std::uint32_t flags = 1;  // bit0 valid, bit1 pinned, bit2 lru
    std::uint64_t value_offset = 0;
    std::uint64_t value_len = 0;
    std::uint32_t value_crc32c = 0;
    std::uint32_t ref_count = 0;
    std::uint64_t created_unix = 0;
    std::uint64_t last_used_unix = 0;
    std::uint64_t reserved0 = 0;
};

// Record encode/decode (exactly 64 bytes).
void encode_trace_config(const TraceConfigRecord& record,
                         std::array<std::uint8_t, 64>& out);
bool decode_trace_config(const std::uint8_t* data, TraceConfigRecord& out,
                         std::string* error = nullptr);
void encode_trace_event(const TraceEventRecord& record,
                        std::array<std::uint8_t, 64>& out);
bool decode_trace_event(const std::uint8_t* data, TraceEventRecord& out,
                        std::string* error = nullptr);
void encode_cache_config(const ReasoningCacheConfigRecord& record,
                         std::array<std::uint8_t, 64>& out);
bool decode_cache_config(const std::uint8_t* data,
                         ReasoningCacheConfigRecord& out,
                         std::string* error = nullptr);
void encode_cache_entry(const ReasoningCacheRecord& record,
                        std::array<std::uint8_t, 64>& out);
bool decode_cache_entry(const std::uint8_t* data, ReasoningCacheRecord& out,
                        std::string* error = nullptr);

// Bridge event payload (opaque slice format defined above).
std::string encode_trace_event_payload(const TraceEvent& event);
bool decode_trace_event_payload(std::string_view payload, TraceEvent& out,
                                std::string* error = nullptr);

struct QbinTraceOptions {
    std::string schema = "qwan.trace/1";
    std::uint32_t mode = 1;
    std::uint32_t max_events = 0;
    std::uint16_t flags = 0;
    std::uint64_t start_unix_ns = 0;
    std::uint64_t end_unix_ns = 0;
    bool derive_times_from_metadata = true;
};

struct QbinTraceSections {
    std::array<std::uint8_t, 64> config{};
    std::vector<std::uint8_t> events;  // event_count * 64
    std::vector<std::uint8_t> data;    // section 106
    std::uint32_t event_count = 0;
};

bool pack_qbin_trace_sections(const Trace& trace,
                              QbinTraceSections& out,
                              std::string* error = nullptr,
                              const QbinTraceOptions& options = QbinTraceOptions());

bool unpack_qbin_trace_sections(const QbinTraceSections& sections, Trace& out,
                                std::string* error = nullptr);

struct QbinReasoningCacheOptions {
    std::uint16_t flags = 7;
    std::uint32_t bucket_count = 0;  // 0 = auto (max(1, entries*2+1))
    std::uint32_t max_entry_bytes = 0;  // 0 = auto max encoded value
    std::uint32_t model_config_crc32c = 0;
    std::uint64_t created_unix = 0;
};

struct QbinReasoningCacheSections {
    std::array<std::uint8_t, 64> config{};
    std::vector<std::uint8_t> entries;  // entry_count * 64
    std::vector<std::uint8_t> data;     // section 109
    std::uint32_t entry_count = 0;
};

bool pack_reasoning_cache_sections(const ReasoningCache& cache,
                                   const QbinStringTable& strings,
                                   QbinReasoningCacheSections& out,
                                   std::string* error = nullptr,
                                   const QbinReasoningCacheOptions& options =
                                       QbinReasoningCacheOptions());

// Standalone helper: builds a local sorted string table from cache keys.
bool pack_reasoning_cache_sections_local(const ReasoningCache& cache,
                                         QbinReasoningCacheSections& out,
                                         std::string* error = nullptr,
                                         const QbinReasoningCacheOptions& options =
                                             QbinReasoningCacheOptions());

bool unpack_reasoning_cache_sections(const QbinReasoningCacheSections& sections,
                                     const QbinStringTable& strings,
                                     ReasoningCache& out,
                                     std::string* error = nullptr);

}  // namespace cache
}  // namespace reasoning
}  // namespace qwan
