// Structured reasoning trace record, serialization and stable identities.
//
// Trace records are the unit cached by A21, emitted for inspection and handed
// to A17 distillation hooks. Binary serialization is deterministic and
// checksummed so persisted traces can be round-tripped without JSON parsers.
#pragma once

#include "compression.hpp"
#include "types.hpp"

#include <cstdint>
#include <map>
#include <string>
#include <string_view>
#include <vector>

namespace qwan::reasoning::cot {

struct TraceEvent {
    uint64_t tick = 0;
    std::string kind;
    uint32_t step_id = 0;
    std::string detail;
};

struct TraceRecord {
    uint32_t format_version = 1;
    std::string trace_id;
    std::string request_id;
    std::string model_id;
    std::string prompt_digest;
    Mode mode = Mode::Think;
    ReasoningStyle style = ReasoningStyle::Hybrid;
    Verbosity verbosity = Verbosity::Medium;
    uint64_t seed = 0;
    StopReason stop_reason = StopReason::Completed;
    uint64_t elapsed_ms = 0;
    uint32_t steps = 0;
    uint32_t tokens = 0;
    uint32_t chars = 0;
    double confidence = 0.0;
    bool cache_hit = false;
    bool truncated = false;
    bool distilled = false;
    bool verified = false;
    std::string answer;
    std::string summary;
    std::string public_output;
    std::string prompt;
    StructuredThought thought;
    CompressedTrace compressed;
    std::vector<TraceEvent> events;
    std::map<std::string, std::string> metadata;

    void add_event(uint64_t tick, std::string kind, uint32_t step_id = 0,
                   std::string detail = std::string());
    std::string finalize_id();
    std::string to_json() const;
    std::string to_text() const;
    std::size_t estimated_bytes() const;
};

const char* trace_stop_reason_name(StopReason reason);

// Deterministic binary serialization:
// magic "QCOT" | version u32 | payload_size u32 | payload | fnv1a64(payload)
bool serialize_trace(const TraceRecord& record, std::vector<uint8_t>& out);
bool deserialize_trace(const uint8_t* data, std::size_t size, TraceRecord& out,
                       std::string* error = nullptr);
bool deserialize_trace(const std::vector<uint8_t>& bytes, TraceRecord& out,
                       std::string* error = nullptr);

}  // namespace qwan::reasoning::cot
