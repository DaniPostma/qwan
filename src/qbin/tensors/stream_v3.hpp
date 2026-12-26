#pragma once

// QWAN qbin v3 streaming plan (section 152), bandwidth hints (section 153)
// and tensor layout (section 154), plus a bounded zero-copy streaming reader.
//
// Normative layouts: docs/spec/qbin-v3.md section 19 and section 8.3.
// All records are little-endian fixed-width; reserved fields are zero.

#include <cstddef>
#include <cstdint>
#include <vector>

#include "sparse_moe_v3.hpp"
#include "tensor_v3.hpp"

namespace qbin {
namespace tensors {
namespace v3 {

constexpr uint32_t kStreamingPlanHeaderSize = 48;
constexpr uint32_t kStreamEntrySize = 96;
constexpr uint32_t kBandwidthHeaderSize = 48;
constexpr uint32_t kBandwidthHintSize = 48;
constexpr uint32_t kTensorLayoutHeaderSize = 32;
constexpr uint32_t kLayoutChunkSize = 64;
constexpr uint32_t kStreamingVersion = 1;
constexpr uint32_t kStreamMaxChunkBytes = 1u << 30;
constexpr uint64_t kStreamMaxMemoryBytes = 1ull << 46;
constexpr uint64_t kStreamDefaultMinChunk = 65536;
constexpr uint64_t kStreamDefaultMaxChunk = 4194304;

namespace stream_plan_flag {
constexpr uint16_t kPrefetchEnabled = 1u << 0;
constexpr uint16_t kLayerMajor = 1u << 1;
constexpr uint16_t kAllowReorder = 1u << 2;
constexpr uint16_t kMandatoryPlan = 1u << 3;
constexpr uint16_t kKnownMask = 0x000Fu;
}  // namespace stream_plan_flag

namespace stream_entry_flag {
constexpr uint32_t kRequiredFirstToken = 1u << 0;
constexpr uint32_t kPrefetch = 1u << 1;
constexpr uint32_t kSkippable = 1u << 2;
constexpr uint32_t kSequential = 1u << 3;
constexpr uint32_t kPinResident = 1u << 4;
constexpr uint32_t kLayerMajor = 1u << 5;
constexpr uint32_t kReorderable = 1u << 6;
constexpr uint32_t kKnownMask = 0x007Fu;
}  // namespace stream_entry_flag

namespace bandwidth_flag {
constexpr uint16_t kMeasured = 1u << 0;
constexpr uint16_t kCalibratedDefaults = 1u << 1;
constexpr uint16_t kHeaderKnownMask = 0x0003u;
constexpr uint32_t kHostMemory = 1u << 0;
constexpr uint32_t kDeviceMemory = 1u << 1;
constexpr uint32_t kUnifiedMemory = 1u << 2;
constexpr uint32_t kStorage = 1u << 3;
constexpr uint32_t kRecordKnownMask = 0x000Fu;
}  // namespace bandwidth_flag

namespace layout_flag {
constexpr uint16_t kLayerContiguous = 1u << 0;
constexpr uint16_t kChunkInterleaved = 1u << 1;
constexpr uint16_t kDuplicatePayload = 1u << 2;
constexpr uint16_t kHeaderKnownMask = 0x0007u;
constexpr uint32_t kLastChunk = 1u << 0;
constexpr uint32_t kRecordKnownMask = 0x0001u;
}  // namespace layout_flag

// ---------------------------------------------------------------------------
// Section 152: StreamingPlan
// ---------------------------------------------------------------------------

struct StreamingPlanHeaderV3 {
    uint16_t version = kStreamingVersion;
    uint16_t flags = 0;
    uint32_t entry_count = 0;
    uint32_t tensor_count = 0;
    uint64_t max_memory_bytes = 0;
    uint32_t max_inflight_chunks = 1;
    uint32_t queue_depth = 1;
    uint32_t plan_crc32c = 0;
};

struct StreamEntryRecV3 {
    uint64_t stream_order = 0;
    uint32_t tensor_id = 0;
    uint32_t priority = 0;
    uint32_t chunk_bytes = 0;
    uint32_t queue_depth = 0;
    uint32_t layer_id = kNoTensorId;
    uint32_t expert_id = kNoTensorId;
    uint32_t flags = 0;
    uint64_t estimated_bytes = 0;
    uint32_t bandwidth_class = 0;
    uint64_t data_offset = 0;
    uint64_t data_size = 0;
    uint32_t min_chunk_bytes = 0;
    uint32_t max_chunk_bytes = 0;
};

struct StreamingPlanV3 {
    StreamingPlanHeaderV3 header;
    std::vector<StreamEntryRecV3> entries;
};

void encode_streaming_plan_header(const StreamingPlanHeaderV3& h, uint8_t* rec) noexcept;
bool decode_streaming_plan_header(const uint8_t* rec, StreamingPlanHeaderV3& h) noexcept;
void encode_stream_entry(const StreamEntryRecV3& e, uint8_t* rec) noexcept;
bool decode_stream_entry(const uint8_t* rec, StreamEntryRecV3& e) noexcept;

// Validates a plan against tensor descriptors. If payload is non-null the
// embedded plan_crc32c is verified over `payload_size` bytes.
V3Status validate_streaming_plan(const StreamingPlanV3& plan,
                                 const std::vector<TensorDescV3>& descriptors,
                                 const uint8_t* payload = nullptr,
                                 size_t payload_size = 0,
                                 const std::vector<BandwidthHintRecV3>* hints = nullptr);

V3Status encode_streaming_plan(const StreamingPlanV3& plan,
                               const std::vector<TensorDescV3>& descriptors,
                               std::vector<uint8_t>& payload,
                               bool compute_crc = true);

V3Status decode_streaming_plan(const uint8_t* payload, size_t size,
                               uint64_t entry_count,
                               const std::vector<TensorDescV3>& descriptors,
                               StreamingPlanV3& plan,
                               const std::vector<BandwidthHintRecV3>* hints = nullptr,
                               bool verify_crc = true);

struct StreamingSynthesisOptions {
    uint64_t max_memory_bytes = 64ull * 1024 * 1024;
    uint32_t max_inflight_chunks = 1;
    uint32_t queue_depth = 1;
    uint16_t header_flags = 0;
};

// Synthesizes a plan from TensorDescV3 per section 8.3: order by ascending
// (prefetch_priority, stream_order, tensor_id); chunks default from descriptor.
V3Status synthesize_streaming_plan(const std::vector<TensorDescV3>& descriptors,
                                  const StreamingSynthesisOptions& options,
                                  StreamingPlanV3& out);

struct StreamChunkSpecV3 {
    uint64_t min_chunk_bytes = kStreamDefaultMinChunk;
    uint64_t max_chunk_bytes = kStreamDefaultMaxChunk;
    uint64_t chunk_bytes = kStreamDefaultMinChunk;
    uint32_t queue_depth = 1;
};

// Resolves effective chunk bounds/chunk size for a (tensor, entry) pair.
V3Status resolve_stream_chunk_spec(const TensorDescV3& desc,
                                   const StreamEntryRecV3* entry,
                                   const StreamingPlanHeaderV3& header,
                                   StreamChunkSpecV3& out);

// ---------------------------------------------------------------------------
// Section 153: BandwidthHints
// ---------------------------------------------------------------------------

struct BandwidthHeaderV3 {
    uint16_t version = kStreamingVersion;
    uint16_t flags = 0;
    uint32_t hint_count = 0;
    uint64_t measured_unix = 0;
    uint64_t host_mem_bytes_per_sec = 0;
    uint64_t device_mem_bytes_per_sec = 0;
};

struct BandwidthHintRecV3 {
    uint32_t bandwidth_class = 1;
    uint32_t flags = 0;
    uint64_t bytes_per_sec = 1;
    uint32_t latency_ns = 0;
    uint32_t alignment = 0;
    uint64_t read_bytes_per_sec = 0;
    uint64_t write_bytes_per_sec = 0;
};

struct BandwidthClassInfoV3 {
    uint32_t bandwidth_class = 0;
    uint32_t flags = 0;
    uint64_t read_bytes_per_sec = 0;
    uint64_t write_bytes_per_sec = 0;
    uint32_t latency_ns = 0;
    uint32_t alignment = 0;
};

void encode_bandwidth_header(const BandwidthHeaderV3& h, uint8_t* rec) noexcept;
bool decode_bandwidth_header(const uint8_t* rec, BandwidthHeaderV3& h) noexcept;
void encode_bandwidth_hint(const BandwidthHintRecV3& r, uint8_t* rec) noexcept;
bool decode_bandwidth_hint(const uint8_t* rec, BandwidthHintRecV3& r) noexcept;

V3Status validate_bandwidth_hints(const BandwidthHeaderV3& header,
                                  const std::vector<BandwidthHintRecV3>& hints);
V3Status encode_bandwidth_hints(const BandwidthHeaderV3& header,
                                const std::vector<BandwidthHintRecV3>& hints,
                                std::vector<uint8_t>& payload);
V3Status decode_bandwidth_hints(const uint8_t* payload, size_t size,
                                uint64_t hint_count,
                                BandwidthHeaderV3& header,
                                std::vector<BandwidthHintRecV3>& hints);

// Class 0 is the implicit default (returns zero rates); listed classes must
// exist when hints are supplied.
bool lookup_bandwidth_class(const std::vector<BandwidthHintRecV3>& hints,
                            uint32_t class_id,
                            BandwidthClassInfoV3& out) noexcept;

double bandwidth_transfer_time_ns(uint64_t bytes, uint64_t bytes_per_sec,
                                  uint32_t latency_ns) noexcept;

// ---------------------------------------------------------------------------
// Section 154: TensorLayout
// ---------------------------------------------------------------------------

struct TensorLayoutHeaderV3 {
    uint16_t version = kStreamingVersion;
    uint16_t flags = 0;
    uint32_t chunk_count = 0;
    uint32_t tensor_count = 0;
    uint32_t storage_section = 0;
};

struct LayoutChunkRecV3 {
    uint32_t tensor_id = 0;
    uint32_t chunk_index = 0;
    uint32_t layer_id = kNoTensorId;
    uint32_t expert_id = kNoTensorId;
    uint32_t section_id = 0;
    uint64_t data_offset = 0;
    uint64_t data_size = 0;
    uint64_t tensor_offset = 0;
    uint32_t crc32c = 0;
    uint32_t flags = 0;
};

void encode_tensor_layout_header(const TensorLayoutHeaderV3& h, uint8_t* rec) noexcept;
bool decode_tensor_layout_header(const uint8_t* rec, TensorLayoutHeaderV3& h) noexcept;
void encode_layout_chunk(const LayoutChunkRecV3& c, uint8_t* rec) noexcept;
bool decode_layout_chunk(const uint8_t* rec, LayoutChunkRecV3& c) noexcept;

// Validates layout structure and descriptor coverage. `storage_data`/`size`
// is the payload of header.storage_section (may be nullptr/0 for structural
// validation without bounds/CRC checking).
V3Status validate_tensor_layout(const TensorLayoutHeaderV3& header,
                                const std::vector<LayoutChunkRecV3>& chunks,
                                const std::vector<TensorDescV3>& descriptors,
                                const uint8_t* storage_data = nullptr,
                                uint64_t storage_size = 0,
                                bool deep_crc = true);

V3Status encode_tensor_layout(const TensorLayoutHeaderV3& header,
                              const std::vector<LayoutChunkRecV3>& chunks,
                              std::vector<uint8_t>& payload);

V3Status decode_tensor_layout(const uint8_t* payload, size_t size,
                              uint64_t chunk_count,
                              TensorLayoutHeaderV3& header,
                              std::vector<LayoutChunkRecV3>& chunks);

// ---------------------------------------------------------------------------
// Bandwidth accounting summary (informational scheduler aid)
// ---------------------------------------------------------------------------

struct BandwidthClassAccountingV3 {
    uint64_t bytes = 0;
    uint64_t chunks = 0;
    uint64_t transfer_ns = 0;
    bool rate_known = false;
};

struct BandwidthAccountingV3 {
    uint64_t total_bytes = 0;
    uint64_t total_chunks = 0;
    uint64_t max_transfer_ns = 0;
    BandwidthClassAccountingV3 classes[32];
};

// Sums covered bytes and estimated chunk counts per bandwidth class using the
// plan/descriptors/hints. Missing hint classes are treated as unknown rate.
V3Status summarize_stream_bandwidth(const StreamingPlanV3& plan,
                                    const std::vector<TensorDescV3>& descriptors,
                                    const std::vector<BandwidthHintRecV3>& hints,
                                    BandwidthAccountingV3& out);

// ---------------------------------------------------------------------------
// Bounded zero-copy streaming reader
// ---------------------------------------------------------------------------

struct ChunkWindowV3 {
    uint64_t token = 0;
    uint32_t tensor_id = 0;
    uint32_t entry_index = 0;
    uint32_t chunk_index = 0;
    uint64_t stream_order = 0;
    uint32_t priority = 0;
    uint64_t tensor_offset = 0;   // offset within the tensor payload
    uint64_t section_offset = 0;  // absolute offset within data_section
    const uint8_t* data = nullptr;
    uint64_t size = 0;
    uint32_t flags = 0;
    uint32_t bandwidth_class = 0;
    uint32_t queue_depth = 1;
    bool required_first_token = false;
};

enum class StreamPollState { kChunk, kEnd, kWouldBlock };

struct StreamPollResultV3 {
    StreamPollState state = StreamPollState::kEnd;
    V3Status status;
};

// Section-lookup callback: returns the mapped payload for a section ID.
using StreamSectionLookup = bool (*)(void* ctx, uint32_t section_id,
                                     const uint8_t*& data, uint64_t& size);

class StreamingWeightReader {
public:
    // Binds descriptors, a section lookup and an optional explicit plan.
    // If plan is null a bounded plan is synthesized from descriptors with
    // `options` used as the budget. The reader never copies tensor bytes.
    V3Status bind(const std::vector<TensorDescV3>& descriptors,
                  StreamSectionLookup lookup, void* ctx,
                  const StreamingPlanV3* plan = nullptr,
                  const StreamingSynthesisOptions& options = StreamingSynthesisOptions());

    StreamPollResultV3 next(ChunkWindowV3& out);
    V3Status release(const ChunkWindowV3& window);

    // Skips a not-yet-started SKIPPABLE entry (all its chunks).
    V3Status skip_skippable_entry(uint32_t entry_index);

    uint64_t resident_bytes() const noexcept { return resident_bytes_; }
    uint32_t outstanding_chunks() const noexcept { return static_cast<uint32_t>(active_.size()); }
    bool finished() const noexcept { return finished_; }
    const StreamingPlanV3& effective_plan() const noexcept { return plan_; }

private:
    struct EntryCursor {
        uint64_t range_base = 0;   // absolute offset in data_section
        uint64_t range_size = 0;
        uint64_t next_offset = 0;
        uint32_t next_chunk_index = 0;
        uint64_t chunk_bytes = 0;
        uint64_t min_chunk = 0;
        uint64_t max_chunk = 0;
        uint32_t effective_queue = 1;
        uint32_t active_chunks = 0;
        bool done = false;
        bool skipped = false;
    };
    struct ActiveChunk {
        uint64_t token = 0;
        uint32_t entry_index = 0;
        uint32_t tensor_id = 0;
        uint64_t bytes = 0;
    };

    std::vector<TensorDescV3> descriptors_;
    StreamSectionLookup lookup_ = nullptr;
    void* ctx_ = nullptr;
    StreamingPlanV3 plan_;
    std::vector<EntryCursor> cursors_;
    std::vector<ActiveChunk> active_;
    uint32_t next_entry_ = 0;
    uint64_t resident_bytes_ = 0;
    uint64_t next_token_ = 1;
    bool finished_ = false;
};

}  // namespace v3
}  // namespace tensors
}  // namespace qbin
