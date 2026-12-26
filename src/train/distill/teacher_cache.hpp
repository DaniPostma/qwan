#pragma once

#include "types.hpp"

#include <array>
#include <cstdint>
#include <map>
#include <string>
#include <vector>

namespace qwan::train::distill {

// ---------------------------------------------------------------------------
// Portable trace / teacher cache format (QWTD v1) and A21 interface.
//
// A21 owns the upstream trace capture format. This module defines the stable
// interface that distillation consumes and provides a self-contained portable
// implementation (magic "QWTD", little-endian, CRC32C over metadata+records)
// plus a mapping to qbin v3 trace sections 104/105/106. Upstream A21 code can
// implement TraceCacheAdapter to adapt another container without touching the
// distiller.
//
// Byte layout (all little-endian):
//   Header (64 B)
//     0  magic[8]            "QWTD\x01\x00\x00\x00" (QWTD + version major/minor)
//     8  version_major u16   1
//     10 version_minor u16   0
//     12 header_size u32     64
//     16 record_count u64
//     24 metadata_size u64
//     32 payload_size u64    metadata_size + record bytes
//     40 payload_crc32c u32  CRC32C(payload)
//     44 flags u32           reserved, must be 0
//     48 teacher_vocab u32   (0 = mixed records)
//     52 hidden_size u32     (0 = unknown/mixed)
//     56 reserved u64        0
//   Payload
//     metadata: u32 count, count * (u32 key_len, key bytes, u32 val_len, val bytes)
//               keys sorted ascending for deterministic output
//     records : record_count * SerializedRecord
//   SerializedRecord
//     sample_id u64, step u64, rows u32, vocab u32,
//     feature_count u32, attention_count u32, flags u32 (bit0 valid_rows),
//     reserved u32 (0),
//     input_ids i32[rows], labels i32[rows],
//     [valid_rows u8[rows] if flags&1],
//     teacher_logits f32[rows*vocab],
//     feature_count * (layer u32, rows u32, cols u32, values f32[rows*cols]),
//     attention_count * (layer u32, head u32, rows u32, cols u32,
//                        values f32[rows*cols]).
// ---------------------------------------------------------------------------

constexpr std::size_t kTraceCacheHeaderSize = 64;
constexpr std::size_t kTraceEventRecordSize = 64;
constexpr std::size_t kTraceConfigRecordSize = 64;

struct TraceCacheHeader {
    uint16_t version_major = 1;
    uint16_t version_minor = 0;
    uint64_t record_count = 0;
    uint64_t metadata_size = 0;
    uint64_t payload_size = 0;
    uint32_t payload_crc32c = 0;
    uint32_t flags = 0;
    uint32_t teacher_vocab = 0;
    uint32_t hidden_size = 0;
    std::map<std::string, std::string> metadata;
};

bool validate_trace_record(const TraceRecord& record, std::string* error = nullptr);

// Serializes records deterministically (metadata sorted, records in vector
// order). teacher_vocab/hidden_size derive from first record when 0.
bool serialize_trace_cache(const TraceCacheHeader& header,
                           const std::vector<TraceRecord>& records,
                           std::vector<uint8_t>& out, std::string* error = nullptr);

bool deserialize_trace_cache(const std::vector<uint8_t>& bytes,
                             TraceCacheHeader& header,
                             std::vector<TraceRecord>& records, std::string* error = nullptr);

bool save_trace_cache_file(const std::string& path,
                           const TraceCacheHeader& header,
                           const std::vector<TraceRecord>& records,
                           std::string* error = nullptr);
bool load_trace_cache_file(const std::string& path, TraceCacheHeader& header,
                           std::vector<TraceRecord>& records, std::string* error = nullptr);

// Incremental builder for large caches. Finalize() emits deterministic bytes;
// records are validated on add and metadata keys are sorted on finalize.
class TraceCacheWriter {
public:
    TraceCacheWriter() = default;
    TraceCacheWriter(uint32_t teacher_vocab, uint32_t hidden_size);

    void set_vocab(uint32_t teacher_vocab) { teacher_vocab_ = teacher_vocab; }
    void set_hidden_size(uint32_t hidden_size) { hidden_size_ = hidden_size; }
    void set_metadata(const std::string& key, const std::string& value);
    uint64_t record_count() const { return record_count_; }

    bool add_record(const TraceRecord& record, std::string* error = nullptr);
    bool finalize(std::vector<uint8_t>& out, std::string* error = nullptr) const;
    bool save_file(const std::string& path, std::string* error = nullptr) const;
    void clear();

private:
    uint32_t teacher_vocab_ = 0;
    uint32_t hidden_size_ = 0;
    uint64_t record_count_ = 0;
    std::map<std::string, std::string> metadata_;
    std::vector<uint8_t> payload_;  // metadata placeholder written at finalize
    std::vector<uint8_t> record_bytes_;
};

// Streaming reader over an in-memory cache image. Validates the header and
// payload CRC once; next() decodes records one at a time with bounds checks.
class TraceCacheReader {
public:
    bool open(const std::vector<uint8_t>& bytes, std::string* error = nullptr);
    bool open_file(const std::string& path, std::string* error = nullptr);
    const TraceCacheHeader& header() const { return header_; }
    uint64_t records_read() const { return read_; }
    uint64_t remaining() const { return header_.record_count - read_; }
    bool next(TraceRecord& out, std::string* error = nullptr);
    void rewind();
    bool skip(uint64_t count, std::string* error = nullptr);

private:
    TraceCacheHeader header_;
    std::vector<uint8_t> bytes_;
    std::size_t record_start_ = 0;
    std::size_t offset_ = 0;
    uint64_t read_ = 0;
};

// Adapter interface for A21 trace/teacher cache producers/consumers.
class TraceCacheAdapter {
public:
    virtual ~TraceCacheAdapter() = default;
    virtual bool load(const std::string& path, TraceCacheHeader& header,
                      std::vector<TraceRecord>& records,
                      std::string* error) = 0;
    virtual bool save(const std::string& path, const TraceCacheHeader& header,
                      const std::vector<TraceRecord>& records,
                      std::string* error) = 0;
};

// Default adapter using the portable QWTD v1 format.
class PortableTraceCacheV1 : public TraceCacheAdapter {
public:
    bool load(const std::string& path, TraceCacheHeader& header,
              std::vector<TraceRecord>& records, std::string* error) override;
    bool save(const std::string& path, const TraceCacheHeader& header,
              const std::vector<TraceRecord>& records,
              std::string* error) override;
};

// qbin v3 trace section mapping (section IDs 104 TraceConfig kind 15,
// 105 TraceEvents, 106 TraceData). Record layouts:
//   TraceConfigRec (64 B): version u32=1, flags u32, vocab u32, hidden u32,
//     record_count u64, created_step u64, total_tokens u64, data_size u64,
//     metadata_size u64, reserved u64.
//   TraceEventRec (64 B): sample_id u64, step u64, rows u32, vocab u32,
//     flags u32, reserved u32, data_offset u64, data_size u64, crc32c u32,
//     reserved u32, reserved u64.
// TraceData holds the complete QWTD cache image; event offsets point into it.
struct QbinTraceSections {
    std::array<uint8_t, kTraceConfigRecordSize> config{};
    std::vector<uint8_t> events;  // event_count * 64 bytes
    std::vector<uint8_t> data;    // complete QWTD image
    uint64_t event_count = 0;
};

bool pack_qbin_trace_sections(const TraceCacheHeader& header,
                              const std::vector<TraceRecord>& records,
                              QbinTraceSections& out,
                              std::string* error = nullptr);

bool unpack_qbin_trace_sections(const QbinTraceSections& sections,
                                TraceCacheHeader& header,
                                std::vector<TraceRecord>& records,
                                std::string* error = nullptr);

}  // namespace qwan::train::distill
