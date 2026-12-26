#pragma once

// Reasoning trace data model, validation, sanitization, content-addressed
// sealing, canonical binary serialization and portable JSON representation.

#include <cstddef>
#include <cstdint>
#include <map>
#include <string>
#include <string_view>
#include <vector>

#include "common.hpp"
#include "json.hpp"

namespace qwan {
namespace reasoning {
namespace cache {

struct TraceEvent {
    std::uint64_t seq = 0;
    std::uint64_t timestamp_ms = 0;
    std::string kind;
    std::string name;
    std::string content;
    bool ok = true;
    double score = 0.0;
    std::map<std::string, std::string> attributes;
};

struct TraceMetadata {
    std::string source;
    std::string model_id;
    std::string task;
    std::string domain;
    std::string language;
    std::vector<std::string> tags;
    bool success = true;
    double reward = 0.0;
    std::uint64_t created_unix = 0;
    std::string producer;
    std::string supersedes;
    std::map<std::string, std::string> extra;
};

struct Trace {
    std::uint32_t format_version = kTraceFormatVersion;
    std::string id;
    std::string parent_id;
    std::uint32_t revision = 1;
    TraceMetadata metadata;
    std::vector<TraceEvent> events;
    std::map<std::string, std::string> extensions;
};

std::size_t trace_content_bytes(const Trace& trace) noexcept;
std::size_t trace_event_content_bytes(const TraceEvent& event) noexcept;

// Canonical payload bytes exclude the content-addressed `id` field.
std::string serialize_trace_payload(const Trace& trace);
std::string compute_trace_id(const Trace& trace);
void seal_trace(Trace& trace);
std::string seal_trace_copy(Trace trace);

// Storage object: magic "QWTRC001" | u32 payload_len | u32 crc32c | payload.
std::string serialize_trace_object(const Trace& trace);
bool deserialize_trace_object(std::string_view bytes, Trace& out,
                              std::string* error = nullptr);

// Portable JSON: schema "qwan.trace/1".
Json trace_to_json(const Trace& trace, bool include_id = true);
std::string trace_to_json_string(const Trace& trace, bool pretty = true);
bool trace_from_json(const Json& value, Trace& out, std::string* error = nullptr);
bool trace_from_json_string(std::string_view text, Trace& out,
                            std::string* error = nullptr);

// ---------------------------------------------------------------------------
// Validation and sanitization
// ---------------------------------------------------------------------------

struct TraceLimits {
    std::size_t max_events = 100000;
    std::size_t max_content_bytes = 1024ULL * 1024ULL;
    std::size_t max_total_bytes = 64ULL * 1024ULL * 1024ULL;
    std::size_t max_attributes = 32;
    std::size_t max_string_bytes = 1024ULL * 1024ULL;
    std::size_t max_name_bytes = 256;
    std::size_t max_kind_bytes = 32;
};

struct ValidationIssue {
    std::string code;
    std::string message;
    std::size_t event_index = static_cast<std::size_t>(-1);
    bool warning = false;
};

struct ValidationReport {
    bool valid = true;
    std::vector<ValidationIssue> issues;

    std::size_t error_count() const noexcept;
    std::size_t warning_count() const noexcept;
    void add(const std::string& code, const std::string& message,
             std::size_t event_index = static_cast<std::size_t>(-1),
             bool warning = false);
    std::string to_json(bool pretty = false) const;
};

struct ValidationOptions {
    bool verify_id = true;
    bool check_secrets = true;
    bool require_events = true;
    bool require_nonempty_content = false;
    TraceLimits limits;
};

struct SanitizeOptions {
    TraceLimits limits;
    bool redact_secrets = true;
    bool normalize_text = true;
    bool ensure_sequence = true;
    bool drop_empty_events = true;
    bool sort_tags = true;
    bool clamp_timestamps = true;
    bool canonicalize_kinds = true;
    bool truncate_instead_of_drop = true;
};

struct SanitizeStats {
    std::size_t events_in = 0;
    std::size_t events_out = 0;
    std::size_t events_dropped = 0;
    std::size_t events_truncated = 0;
    std::size_t attributes_dropped = 0;
    std::size_t secrets_redacted = 0;
    std::size_t control_chars_removed = 0;
    std::size_t tags_deduplicated = 0;
    std::uint64_t bytes_in = 0;
    std::uint64_t bytes_out = 0;
    std::string to_json(bool pretty = false) const;
};

ValidationReport validate_trace(const Trace& trace,
                                const ValidationOptions& options = ValidationOptions());

SanitizeStats sanitize_trace(Trace& trace,
                             const SanitizeOptions& options = SanitizeOptions());

// Sanitizes, seals, and returns the resulting trace.
Trace sanitize_and_seal_trace(Trace trace,
                              const SanitizeOptions& options = SanitizeOptions(),
                              SanitizeStats* stats = nullptr);

}  // namespace cache
}  // namespace reasoning
}  // namespace qwan
