// SPDX-License-Identifier: MIT
//
// QWAN qbin v3 trace sections 104-106 (Run 3, A25).
//
// Normative layouts follow docs/spec/qbin-v3.md section 15.1:
//   * section 104 TraceConfigRec (64 B, magic "QTRC");
//   * section 105 TraceEventRec (64 B each, sorted by ascending seq);
//   * section 106 TraceData raw blob with 64-byte-aligned non-overlapping
//     event payload slices (optional when every event has data_size == 0).
//
// A runtime TraceRecorder and TraceSink/callback hook are provided so A21
// reasoning trace capture and A16 teacher-cache/trace producers can emit
// normative section records without depending on container byte layout.

#ifndef QWAN_QBIN_V3_TRACE_FORMAT_HPP
#define QWAN_QBIN_V3_TRACE_FORMAT_HPP

#include "payload.hpp"
#include "wire.hpp"

#include <cstdint>
#include <functional>
#include <string>
#include <vector>

namespace qbin {
namespace v3 {

constexpr uint32_t kTraceConfigRecSize = 64;
constexpr uint32_t kTraceEventRecSize = 64;
constexpr uint16_t kTraceConfigMagic = 0x43525451u;  // "QTRC" LE
constexpr uint16_t kTraceConfigVersion = 1;

namespace trace_flags {
constexpr uint16_t kCaptureTensors = 1u << 0;
constexpr uint16_t kCaptureGraph = 1u << 1;
constexpr uint16_t kRingBuffer = 1u << 2;
constexpr uint16_t kKnownMask = 0x0007u;
}  // namespace trace_flags

namespace trace_mode {
constexpr uint32_t kOff = 0;
constexpr uint32_t kEvents = 1;
constexpr uint32_t kTensors = 2;
constexpr uint32_t kFull = 3;
constexpr uint32_t kMax = 3;
}  // namespace trace_mode

namespace trace_event_type {
constexpr uint32_t kGraphNode = 1;
constexpr uint32_t kKernel = 2;
constexpr uint32_t kAlloc = 3;
constexpr uint32_t kCache = 4;
constexpr uint32_t kSample = 5;
constexpr uint32_t kCustom = 6;
constexpr uint32_t kMin = 1;
constexpr uint32_t kMax = 6;
}  // namespace trace_event_type

namespace trace_event_flags {
constexpr uint32_t kError = 1u << 0;
constexpr uint32_t kTruncated = 1u << 1;
constexpr uint32_t kKnownMask = 0x00000003u;
}  // namespace trace_event_flags

struct TraceConfigRec {
  uint16_t flags = 0;
  uint32_t event_count = 0;
  uint32_t schema_hash = 0;
  uint32_t mode = trace_mode::kEvents;
  uint32_t max_events = 0;
  uint64_t start_unix_ns = 0;
  uint64_t end_unix_ns = 0;
  uint64_t data_size = 0;
};

struct TraceEventRec {
  uint64_t seq = 0;
  uint64_t timestamp_ns = 0;
  uint32_t event_type = trace_event_type::kCustom;
  uint32_t node_id = kUint32Max;
  uint32_t tensor_id = kUint32Max;
  uint32_t kernel_id = kUint32Max;
  uint64_t data_offset = 0;
  uint64_t data_size = 0;
  uint32_t flags = 0;
  uint32_t payload_crc32c = 0;
  uint32_t thread_id = 0;
};

using TraceTensorValidator = std::function<bool(uint32_t tensor_id)>;

bool serialize_trace_config(const TraceConfigRec& rec,
                            std::vector<uint8_t>& out,
                            std::string* error = nullptr);
bool parse_trace_config(ByteView in, TraceConfigRec& out,
                        std::string* error = nullptr);

bool serialize_trace_event(const TraceEventRec& rec,
                           std::vector<uint8_t>& out,
                           std::string* error = nullptr);
bool parse_trace_event(ByteView in, TraceEventRec& out,
                       std::string* error = nullptr);

struct TraceBuildEvent {
  TraceEventRec rec;
  ByteView data;
};

struct TraceBuildInput {
  TraceConfigRec config;
  std::vector<TraceBuildEvent> events;
};

struct TraceSections {
  EncodedSection config;
  EncodedSection events;
  EncodedSection data;
  bool has_data = false;
};

struct DecodedTraceEvent {
  TraceEventRec rec;
  ByteView data;
};

struct DecodedTraceSet {
  TraceConfigRec config;
  std::vector<DecodedTraceEvent> events;
};

bool validate_trace_config(const TraceConfigRec& rec,
                           std::string* error = nullptr);
bool validate_trace_event(const TraceEventRec& rec,
                          std::string* error = nullptr);

bool build_trace_sections(const TraceBuildInput& input, TraceSections& out,
                          std::string* error = nullptr,
                          const TraceTensorValidator* tensor_validator = nullptr);

bool decode_trace_sections(ByteView config_payload,
                           ByteView events_payload,
                           bool has_data_section,
                           ByteView data_payload,
                           uint32_t events_count,
                           DecodedTraceSet& out,
                           std::string* error = nullptr,
                           const TraceTensorValidator* tensor_validator = nullptr);

bool decode_trace_sections(const std::vector<RawSection>& sections,
                           DecodedTraceSet& out,
                           std::string* error = nullptr,
                           const TraceTensorValidator* tensor_validator = nullptr);

// Generic consumer hook for A21/A16 trace capture pipelines.
class TraceSink {
 public:
  virtual ~TraceSink() = default;
  virtual void on_trace_event(const TraceEventRec& event, ByteView data) = 0;
};

class CallbackTraceSink : public TraceSink {
 public:
  using Callback = std::function<void(const TraceEventRec&, ByteView)>;
  explicit CallbackTraceSink(Callback cb) : cb_(std::move(cb)) {}
  void on_trace_event(const TraceEventRec& event, ByteView data) override {
    if (cb_) cb_(event, data);
  }

 private:
  Callback cb_;
};

// In-memory recorder that assigns sequences/timestamps, enforces optional ring
// buffer/max_events, emits events to a TraceSink (A21/A16 cache bridge), and
// converts to normative section payloads.
class TraceRecorder {
 public:
  TraceRecorder() = default;
  TraceRecorder(uint16_t flags, uint32_t mode, uint32_t max_events = 0);

  void set_config(const TraceConfigRec& config) { config_ = config; }
  const TraceConfigRec& config() const { return config_; }
  void set_sink(TraceSink* sink) { sink_ = sink; }
  void set_callback(CallbackTraceSink::Callback cb) {
    callback_sink_ = CallbackTraceSink(std::move(cb));
    sink_ = &callback_sink_;
  }
  void clear();

  const std::vector<TraceEventRec>& events() const { return events_; }
  const std::vector<std::vector<uint8_t>>& payloads() const { return payloads_; }

  bool record_event(const TraceEventRec& rec, ByteView data = ByteView());
  bool record(uint32_t event_type, uint32_t node_id = kUint32Max,
              uint32_t tensor_id = kUint32Max, uint32_t kernel_id = kUint32Max,
              ByteView data = ByteView(), uint64_t timestamp_ns = 0,
              uint32_t flags = 0, uint32_t thread_id = 0);
  // Convenience mapping for A21/A16 cache events (event_type = cache = 4).
  bool record_cache_event(uint32_t node_id, uint32_t tensor_id, ByteView data,
                          uint64_t timestamp_ns = 0, uint32_t flags = 0,
                          uint32_t thread_id = 0);

  TraceConfigRec snapshot_config(uint64_t end_unix_ns = 0) const;
  bool build_sections(TraceSections& out, std::string* error = nullptr,
                      const TraceTensorValidator* tensor_validator = nullptr) const;

 private:
  bool append(TraceEventRec rec, ByteView data);
  TraceConfigRec config_;
  std::vector<TraceEventRec> events_;
  std::vector<std::vector<uint8_t>> payloads_;
  uint64_t next_seq_ = 0;
  uint64_t last_timestamp_ = 0;
  bool have_event_ = false;
  TraceSink* sink_ = nullptr;
  CallbackTraceSink callback_sink_{nullptr};
};

}  // namespace v3
}  // namespace qbin

#endif  // QWAN_QBIN_V3_TRACE_FORMAT_HPP
