#include "trace.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <set>
#include <sstream>

#include "binary.hpp"
#include "hash.hpp"

namespace qwan {
namespace reasoning {
namespace cache {

namespace {

bool has_disallowed_control(std::string_view text, bool allow_newline) {
    for (unsigned char c : text) {
        if (c == 0) return true;
        if (c < 0x20) {
            if (allow_newline && (c == '\n' || c == '\t' || c == '\r')) continue;
            return true;
        }
        if (c == 0x7F) return true;
    }
    return false;
}

bool is_canonical_kind_text(std::string_view kind) {
    if (kind.empty() || kind.size() > 32) return false;
    for (unsigned char c : kind) {
        if ((c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') ||
            c == '_' || c == '-' || c == '.') {
            continue;
        }
        return false;
    }
    return true;
}

std::string sanitize_metadata_string(std::string_view value, std::size_t max_len,
                                     bool redact, bool normalize,
                                     SanitizeStats& stats) {
    std::string out(value);
    if (!is_valid_utf8(out)) out = sanitize_utf8(out);
    const std::size_t before = out.size();
    out = strip_control_chars(out, false);
    if (out.size() != before) stats.control_chars_removed += before - out.size();
    if (normalize) {
        std::string collapsed;
        bool prev_space = false;
        for (char ch : out) {
            const bool ws = (ch == ' ' || ch == '\n' || ch == '\t' || ch == '\r');
            if (ws) {
                if (!prev_space && !collapsed.empty()) collapsed.push_back(' ');
                prev_space = true;
            } else {
                collapsed.push_back(ch);
                prev_space = false;
            }
        }
        out = trim_copy(collapsed);
    }
    if (redact) {
        std::string redacted = redact_secrets(out);
        if (redacted != out) {
            ++stats.secrets_redacted;
            out = std::move(redacted);
        }
    }
    if (out.size() > max_len) out = truncate_utf8(out, max_len);
    return out;
}

std::string sanitize_content(std::string_view value, std::size_t max_len,
                             bool redact, bool normalize, SanitizeStats& stats,
                             bool& truncated) {
    std::string out(value);
    if (!is_valid_utf8(out)) out = sanitize_utf8(out);
    const std::size_t before = out.size();
    out = strip_control_chars(out, true);
    if (out.size() != before) stats.control_chars_removed += before - out.size();
    if (normalize) out = normalize_whitespace(out);
    if (redact) {
        std::string redacted = redact_secrets(out);
        if (redacted != out) {
            ++stats.secrets_redacted;
            out = std::move(redacted);
        }
    }
    if (out.size() > max_len) {
        out = truncate_utf8(out, max_len, "[truncated]");
        truncated = true;
    }
    return out;
}

void sanitize_string_map(std::map<std::string, std::string>& values,
                         std::size_t max_entries, std::size_t key_max,
                         std::size_t value_max, bool redact, bool normalize,
                         SanitizeStats& stats) {
    std::map<std::string, std::string> cleaned;
    for (const auto& entry : values) {
        if (cleaned.size() >= max_entries) {
            ++stats.attributes_dropped;
            continue;
        }
        std::string key = sanitize_metadata_string(entry.first, key_max,
                                                   false, normalize, stats);
        if (key.empty()) {
            ++stats.attributes_dropped;
            continue;
        }
        if (cleaned.find(key) != cleaned.end()) {
            ++stats.attributes_dropped;
            continue;
        }
        bool value_truncated = false;
        std::string value = sanitize_content(entry.second, value_max, redact,
                                             normalize, stats, value_truncated);
        if (value_truncated) ++stats.attributes_dropped;
        cleaned.emplace(std::move(key), std::move(value));
    }
    values = std::move(cleaned);
}

void write_string_map(ByteWriter& writer,
                      const std::map<std::string, std::string>& values) {
    writer.u32(static_cast<std::uint32_t>(values.size()));
    for (const auto& entry : values) {
        writer.str(entry.first);
        writer.str(entry.second);
    }
}

bool read_string_map(ByteReader& reader, std::size_t max_entries,
                     std::map<std::string, std::string>& out,
                     std::string* error) {
    const std::uint32_t count = reader.u32();
    if (!reader.ok()) {
        if (error) *error = reader.error();
        return false;
    }
    if (count > max_entries) {
        if (error) *error = "map entry count exceeds limit";
        return false;
    }
    out.clear();
    for (std::uint32_t i = 0; i < count; ++i) {
        std::string key = reader.str();
        std::string value = reader.str();
        if (!reader.ok()) {
            if (error) *error = reader.error();
            return false;
        }
        out.emplace(std::move(key), std::move(value));
    }
    return true;
}

bool parse_payload(ByteReader& reader, Trace& out, std::string* error) {
    out = Trace();
    out.format_version = reader.u32();
    out.revision = reader.u32();
    out.parent_id = reader.str();
    out.metadata.source = reader.str();
    out.metadata.model_id = reader.str();
    out.metadata.task = reader.str();
    out.metadata.domain = reader.str();
    out.metadata.language = reader.str();
    const std::uint32_t tag_count = reader.u32();
    if (!reader.ok()) {
        if (error) *error = reader.error();
        return false;
    }
    if (tag_count > 100000) {
        if (error) *error = "tag count exceeds limit";
        return false;
    }
    out.metadata.tags.reserve(tag_count);
    for (std::uint32_t i = 0; i < tag_count; ++i) {
        out.metadata.tags.push_back(reader.str());
    }
    out.metadata.success = reader.boolean();
    out.metadata.reward = reader.f64();
    out.metadata.created_unix = reader.u64();
    out.metadata.producer = reader.str();
    out.metadata.supersedes = reader.str();
    if (!read_string_map(reader, 4096, out.metadata.extra, error)) return false;
    const std::uint32_t event_count = reader.u32();
    if (!reader.ok()) {
        if (error) *error = reader.error();
        return false;
    }
    if (event_count > 1000000) {
        if (error) *error = "event count exceeds limit";
        return false;
    }
    out.events.reserve(event_count);
    for (std::uint32_t i = 0; i < event_count; ++i) {
        TraceEvent event;
        event.seq = reader.u64();
        event.timestamp_ms = reader.u64();
        event.kind = reader.str();
        event.name = reader.str();
        event.content = reader.str();
        event.ok = reader.boolean();
        event.score = reader.f64();
        if (!read_string_map(reader, 4096, event.attributes, error)) return false;
        if (!reader.ok()) {
            if (error) *error = reader.error();
            return false;
        }
        out.events.push_back(std::move(event));
    }
    if (!read_string_map(reader, 4096, out.extensions, error)) return false;
    if (!reader.ok()) {
        if (error) *error = reader.error();
        return false;
    }
    return true;
}

bool json_string_field(const Json& object, const std::string& key,
                       std::string& out, bool required, std::string* error) {
    const Json* value = object.find(key);
    if (value == nullptr) {
        if (required) {
            if (error) *error = "missing string field: " + key;
            return false;
        }
        out.clear();
        return true;
    }
    if (!value->is_string()) {
        if (error) *error = "field is not a string: " + key;
        return false;
    }
    out = value->as_string();
    return true;
}

bool json_uint_field(const Json& object, const std::string& key,
                     std::uint64_t& out, bool required, std::string* error) {
    const Json* value = object.find(key);
    if (value == nullptr) {
        if (required) {
            if (error) *error = "missing integer field: " + key;
            return false;
        }
        out = 0;
        return true;
    }
    if (!value->is_number() || value->as_number() < 0.0) {
        if (error) *error = "field is not a nonnegative integer: " + key;
        return false;
    }
    out = value->as_uint64(0);
    return true;
}

bool json_bool_field(const Json& object, const std::string& key, bool& out,
                     bool required, std::string* error) {
    const Json* value = object.find(key);
    if (value == nullptr) {
        if (required) {
            if (error) *error = "missing boolean field: " + key;
            return false;
        }
        out = false;
        return true;
    }
    if (!value->is_bool()) {
        if (error) *error = "field is not a boolean: " + key;
        return false;
    }
    out = value->as_bool();
    return true;
}

bool json_double_field(const Json& object, const std::string& key, double& out,
                       bool required, std::string* error) {
    const Json* value = object.find(key);
    if (value == nullptr) {
        if (required) {
            if (error) *error = "missing number field: " + key;
            return false;
        }
        out = 0.0;
        return true;
    }
    if (!value->is_number()) {
        if (error) *error = "field is not a number: " + key;
        return false;
    }
    out = value->as_number();
    if (!std::isfinite(out)) {
        if (error) *error = "field is not finite: " + key;
        return false;
    }
    return true;
}

bool json_string_map_field(const Json& object, const std::string& key,
                           std::map<std::string, std::string>& out,
                           std::string* error) {
    const Json* value = object.find(key);
    out.clear();
    if (value == nullptr || value->is_null()) return true;
    if (!value->is_object()) {
        if (error) *error = "field is not an object: " + key;
        return false;
    }
    for (const auto& member : value->as_object()) {
        if (!member.second.is_string()) {
            if (error) *error = "map value is not a string: " + key + "." + member.first;
            return false;
        }
        out[member.first] = member.second.as_string();
    }
    return true;
}

Json string_map_to_json(const std::map<std::string, std::string>& values) {
    Json obj = Json::object();
    for (const auto& entry : values) {
        obj.set(entry.first, Json::string(entry.second));
    }
    return obj;
}

std::uint64_t estimate_event_bytes(const TraceEvent& event) {
    std::uint64_t total = event.kind.size() + event.name.size() + event.content.size();
    for (const auto& attr : event.attributes) {
        total += attr.first.size() + attr.second.size();
    }
    total += 32;
    return total;
}

std::uint64_t estimate_trace_bytes(const Trace& trace) {
    std::uint64_t total = 256 + trace.parent_id.size() +
                          trace.metadata.source.size() + trace.metadata.model_id.size() +
                          trace.metadata.task.size() + trace.metadata.domain.size() +
                          trace.metadata.language.size() + trace.metadata.producer.size() +
                          trace.metadata.supersedes.size();
    for (const auto& tag : trace.metadata.tags) total += tag.size();
    for (const auto& entry : trace.metadata.extra) total += entry.first.size() + entry.second.size();
    for (const auto& event : trace.events) total += estimate_event_bytes(event);
    for (const auto& entry : trace.extensions) total += entry.first.size() + entry.second.size();
    return total;
}

}  // namespace

std::size_t trace_event_content_bytes(const TraceEvent& event) noexcept {
    std::size_t total = event.kind.size() + event.name.size() + event.content.size();
    for (const auto& entry : event.attributes) {
        total += entry.first.size() + entry.second.size();
    }
    return total;
}

std::size_t trace_content_bytes(const Trace& trace) noexcept {
    std::size_t total = 0;
    for (const auto& event : trace.events) total += trace_event_content_bytes(event);
    return total;
}

std::string serialize_trace_payload(const Trace& trace) {
    ByteWriter writer;
    writer.reserve(trace_content_bytes(trace) + 256);
    writer.u32(trace.format_version);
    writer.u32(trace.revision);
    writer.str(trace.parent_id);
    writer.str(trace.metadata.source);
    writer.str(trace.metadata.model_id);
    writer.str(trace.metadata.task);
    writer.str(trace.metadata.domain);
    writer.str(trace.metadata.language);
    writer.u32(static_cast<std::uint32_t>(trace.metadata.tags.size()));
    for (const auto& tag : trace.metadata.tags) writer.str(tag);
    writer.boolean(trace.metadata.success);
    writer.f64(trace.metadata.reward);
    writer.u64(trace.metadata.created_unix);
    writer.str(trace.metadata.producer);
    writer.str(trace.metadata.supersedes);
    write_string_map(writer, trace.metadata.extra);
    writer.u32(static_cast<std::uint32_t>(trace.events.size()));
    for (const auto& event : trace.events) {
        writer.u64(event.seq);
        writer.u64(event.timestamp_ms);
        writer.str(event.kind);
        writer.str(event.name);
        writer.str(event.content);
        writer.boolean(event.ok);
        writer.f64(event.score);
        write_string_map(writer, event.attributes);
    }
    write_string_map(writer, trace.extensions);
    return writer.take();
}

std::string compute_trace_id(const Trace& trace) {
    const std::string payload = serialize_trace_payload(trace);
    return sha256_hex(payload);
}

void seal_trace(Trace& trace) { trace.id = compute_trace_id(trace); }

std::string seal_trace_copy(Trace trace) {
    seal_trace(trace);
    return trace.id;
}

std::string serialize_trace_object(const Trace& trace) {
    const std::string payload = serialize_trace_payload(trace);
    ByteWriter writer;
    writer.reserve(payload.size() + 16);
    writer.bytes("QWTRC001");
    writer.u32(static_cast<std::uint32_t>(payload.size()));
    writer.u32(crc32c(payload));
    writer.bytes(payload);
    return writer.take();
}

bool deserialize_trace_object(std::string_view bytes, Trace& out,
                              std::string* error) {
    if (bytes.size() < 16 || bytes.substr(0, 8) != "QWTRC001") {
        if (error) *error = "bad trace object magic";
        return false;
    }
    ByteReader reader(bytes);
    const std::string magic = reader.bytes(8);
    (void)magic;
    const std::uint32_t payload_len = reader.u32();
    const std::uint32_t expected_crc = reader.u32();
    if (!reader.ok() || payload_len > 512ULL * 1024ULL * 1024ULL) {
        if (error) *error = "bad trace object header";
        return false;
    }
    if (reader.remaining() != payload_len) {
        if (error) *error = "trace object length mismatch";
        return false;
    }
    const std::string payload = reader.bytes(payload_len);
    if (crc32c(payload) != expected_crc) {
        if (error) *error = "trace object CRC32C mismatch";
        return false;
    }
    ByteReader payload_reader(payload);
    Trace parsed;
    if (!parse_payload(payload_reader, parsed, error)) return false;
    if (!payload_reader.eof()) {
        if (error) *error = "trailing bytes in trace payload";
        return false;
    }
    parsed.id = sha256_hex(payload);
    out = std::move(parsed);
    return true;
}

Json trace_to_json(const Trace& trace, bool include_id) {
    Json root = Json::object();
    root.set("schema", Json::string("qwan.trace/1"));
    root.set("format_version", Json::uinteger(trace.format_version));
    if (include_id) root.set("id", Json::string(trace.id));
    root.set("parent_id", Json::string(trace.parent_id));
    root.set("revision", Json::uinteger(trace.revision));

    Json metadata = Json::object();
    metadata.set("source", Json::string(trace.metadata.source));
    metadata.set("model_id", Json::string(trace.metadata.model_id));
    metadata.set("task", Json::string(trace.metadata.task));
    metadata.set("domain", Json::string(trace.metadata.domain));
    metadata.set("language", Json::string(trace.metadata.language));
    Json tags = Json::array();
    for (const auto& tag : trace.metadata.tags) tags.push_back(Json::string(tag));
    metadata.set("tags", std::move(tags));
    metadata.set("success", Json::boolean(trace.metadata.success));
    metadata.set("reward", Json::number(trace.metadata.reward));
    metadata.set("created_unix", Json::uinteger(trace.metadata.created_unix));
    metadata.set("producer", Json::string(trace.metadata.producer));
    metadata.set("supersedes", Json::string(trace.metadata.supersedes));
    metadata.set("extra", string_map_to_json(trace.metadata.extra));
    root.set("metadata", std::move(metadata));

    Json events = Json::array();
    for (const auto& event : trace.events) {
        Json item = Json::object();
        item.set("seq", Json::uinteger(event.seq));
        item.set("timestamp_ms", Json::uinteger(event.timestamp_ms));
        item.set("kind", Json::string(event.kind));
        item.set("name", Json::string(event.name));
        item.set("content", Json::string(event.content));
        item.set("ok", Json::boolean(event.ok));
        item.set("score", Json::number(event.score));
        item.set("attributes", string_map_to_json(event.attributes));
        events.push_back(std::move(item));
    }
    root.set("events", std::move(events));
    root.set("extensions", string_map_to_json(trace.extensions));
    return root;
}

std::string trace_to_json_string(const Trace& trace, bool pretty) {
    return trace_to_json(trace).dump(pretty ? 2 : -1);
}

bool trace_from_json(const Json& value, Trace& out, std::string* error) {
    if (!value.is_object()) {
        if (error) *error = "trace JSON root is not an object";
        return false;
    }
    const Json* schema = value.find("schema");
    if (schema != nullptr) {
        if (!schema->is_string()) {
            if (error) *error = "trace schema is not a string";
            return false;
        }
        const std::string& s = schema->as_string();
        if (s != "qwan.trace/1" && s != "qwan.trace") {
            if (error) *error = "unsupported trace schema: " + s;
            return false;
        }
    }
    Trace trace;
    std::uint64_t number = 0;
    if (!json_uint_field(value, "format_version", number, false, error)) return false;
    trace.format_version = number == 0 ? kTraceFormatVersion
                                       : static_cast<std::uint32_t>(number);
    if (!json_uint_field(value, "revision", number, false, error)) return false;
    trace.revision = number == 0 ? 1U : static_cast<std::uint32_t>(number);
    if (!json_string_field(value, "id", trace.id, false, error)) return false;
    if (!json_string_field(value, "parent_id", trace.parent_id, false, error)) return false;

    const Json* metadata = value.find("metadata");
    if (metadata != nullptr) {
        if (!metadata->is_object()) {
            if (error) *error = "trace metadata is not an object";
            return false;
        }
        if (!json_string_field(*metadata, "source", trace.metadata.source, false, error)) return false;
        if (!json_string_field(*metadata, "model_id", trace.metadata.model_id, false, error)) return false;
        if (!json_string_field(*metadata, "task", trace.metadata.task, false, error)) return false;
        if (!json_string_field(*metadata, "domain", trace.metadata.domain, false, error)) return false;
        if (!json_string_field(*metadata, "language", trace.metadata.language, false, error)) return false;
        if (!json_bool_field(*metadata, "success", trace.metadata.success, false, error)) return false;
        if (!json_double_field(*metadata, "reward", trace.metadata.reward, false, error)) return false;
        if (!json_uint_field(*metadata, "created_unix", trace.metadata.created_unix, false, error)) return false;
        if (!json_string_field(*metadata, "producer", trace.metadata.producer, false, error)) return false;
        if (!json_string_field(*metadata, "supersedes", trace.metadata.supersedes, false, error)) return false;
        if (!json_string_map_field(*metadata, "extra", trace.metadata.extra, error)) return false;
        const Json* tags = metadata->find("tags");
        if (tags != nullptr && !tags->is_null()) {
            if (!tags->is_array()) {
                if (error) *error = "metadata.tags is not an array";
                return false;
            }
            for (const auto& tag : tags->as_array()) {
                if (!tag.is_string()) {
                    if (error) *error = "metadata.tags contains a non-string";
                    return false;
                }
                trace.metadata.tags.push_back(tag.as_string());
            }
        }
    }

    const Json* events = value.find("events");
    if (events != nullptr) {
        if (!events->is_array()) {
            if (error) *error = "trace events is not an array";
            return false;
        }
        for (const auto& item : events->as_array()) {
            if (!item.is_object()) {
                if (error) *error = "trace event is not an object";
                return false;
            }
            TraceEvent event;
            if (!json_uint_field(item, "seq", event.seq, false, error)) return false;
            if (!json_uint_field(item, "timestamp_ms", event.timestamp_ms, false, error)) return false;
            if (!json_string_field(item, "kind", event.kind, false, error)) return false;
            if (!json_string_field(item, "name", event.name, false, error)) return false;
            if (!json_string_field(item, "content", event.content, false, error)) return false;
            if (!json_bool_field(item, "ok", event.ok, false, error)) return false;
            if (!json_double_field(item, "score", event.score, false, error)) return false;
            if (!json_string_map_field(item, "attributes", event.attributes, error)) return false;
            trace.events.push_back(std::move(event));
        }
    }
    if (!json_string_map_field(value, "extensions", trace.extensions, error)) return false;
    out = std::move(trace);
    return true;
}

bool trace_from_json_string(std::string_view text, Trace& out,
                            std::string* error) {
    Json parsed;
    JsonParseError parse_error;
    if (!parse_json(std::string(text), parsed, &parse_error)) {
        if (error) {
            *error = "JSON parse error at line " + std::to_string(parse_error.line) +
                     ", column " + std::to_string(parse_error.column) + ": " +
                     parse_error.message;
        }
        return false;
    }
    return trace_from_json(parsed, out, error);
}

// ---------------------------------------------------------------------------
// Validation
// ---------------------------------------------------------------------------

std::size_t ValidationReport::error_count() const noexcept {
    std::size_t count = 0;
    for (const auto& issue : issues) {
        if (!issue.warning) ++count;
    }
    return count;
}

std::size_t ValidationReport::warning_count() const noexcept {
    return issues.size() - error_count();
}

void ValidationReport::add(const std::string& code, const std::string& message,
                           std::size_t event_index, bool warning) {
    ValidationIssue issue;
    issue.code = code;
    issue.message = message;
    issue.event_index = event_index;
    issue.warning = warning;
    issues.push_back(std::move(issue));
    if (!warning) valid = false;
}

std::string ValidationReport::to_json(bool pretty) const {
    Json root = Json::object();
    root.set("schema", Json::string("qwan.reasoning.validation/1"));
    root.set("valid", Json::boolean(valid));
    root.set("error_count", Json::uinteger(error_count()));
    root.set("warning_count", Json::uinteger(warning_count()));
    Json list = Json::array();
    for (const auto& issue : issues) {
        Json item = Json::object();
        item.set("code", Json::string(issue.code));
        item.set("message", Json::string(issue.message));
        if (issue.event_index != static_cast<std::size_t>(-1)) {
            item.set("event_index", Json::uinteger(issue.event_index));
        }
        item.set("warning", Json::boolean(issue.warning));
        list.push_back(std::move(item));
    }
    root.set("issues", std::move(list));
    return root.dump(pretty ? 2 : -1);
}

ValidationReport validate_trace(const Trace& trace,
                                const ValidationOptions& options) {
    ValidationReport report;
    const TraceLimits& limits = options.limits;

    if (trace.format_version != kTraceFormatVersion) {
        report.add("bad_format_version",
                   "unsupported trace format_version " +
                       std::to_string(trace.format_version));
    }
    if (trace.revision == 0) {
        report.add("bad_revision", "trace revision must be >= 1");
    }
    if (trace.parent_id.size() > 128) {
        report.add("parent_id_too_long", "parent_id exceeds 128 bytes");
    }
    if (!is_valid_utf8(trace.parent_id)) {
        report.add("invalid_utf8", "parent_id is not valid UTF-8");
    }

    const std::string* metadata_strings[] = {
        &trace.metadata.source, &trace.metadata.model_id, &trace.metadata.task,
        &trace.metadata.domain, &trace.metadata.language, &trace.metadata.producer,
        &trace.metadata.supersedes
    };
    const char* metadata_names[] = {
        "source", "model_id", "task", "domain", "language", "producer", "supersedes"
    };
    for (std::size_t i = 0; i < 7; ++i) {
        const std::string& text = *metadata_strings[i];
        if (text.size() > limits.max_string_bytes) {
            report.add("metadata_too_large",
                       std::string("metadata.") + metadata_names[i] + " exceeds limit");
        }
        if (!is_valid_utf8(text)) {
            report.add("invalid_utf8",
                       std::string("metadata.") + metadata_names[i] + " is not valid UTF-8");
        }
        if (has_disallowed_control(text, false)) {
            report.add("control_chars",
                       std::string("metadata.") + metadata_names[i] + " contains control characters");
        }
        if (options.check_secrets && contains_secret_like(text)) {
            report.add("secret_detected",
                       std::string("metadata.") + metadata_names[i] + " looks like a secret");
        }
    }
    if (!std::isfinite(trace.metadata.reward)) {
        report.add("nonfinite_reward", "metadata.reward is not finite");
    }
    if (trace.metadata.tags.size() > 256) {
        report.add("too_many_tags", "metadata.tags exceeds 256 entries");
    }
    for (std::size_t i = 0; i < trace.metadata.tags.size(); ++i) {
        const std::string& tag = trace.metadata.tags[i];
        if (tag.empty() || tag.size() > 128) {
            report.add("bad_tag", "metadata tag empty or too long");
        }
        if (!is_valid_utf8(tag) || has_disallowed_control(tag, false)) {
            report.add("bad_tag", "metadata tag has invalid characters");
        }
        if (i > 0 && trace.metadata.tags[i - 1] >= tag) {
            report.add("tags_not_canonical",
                       "metadata.tags must be strictly sorted and unique");
            break;
        }
        if (options.check_secrets && contains_secret_like(tag)) {
            report.add("secret_detected", "metadata tag looks like a secret");
            break;
        }
    }
    if (trace.metadata.extra.size() > 4096) {
        report.add("metadata_too_large", "metadata.extra exceeds 4096 entries");
    }
    for (const auto& entry : trace.metadata.extra) {
        if (entry.first.size() > 128 || entry.second.size() > limits.max_string_bytes) {
            report.add("metadata_too_large", "metadata.extra key/value exceeds limit");
        }
        if (options.check_secrets &&
            (contains_secret_like(entry.first) || contains_secret_like(entry.second))) {
            report.add("secret_detected", "metadata.extra looks like a secret");
        }
    }

    if (trace.events.empty() && options.require_events) {
        report.add("empty_trace", "trace has no events");
    }
    if (trace.events.size() > limits.max_events) {
        report.add("too_many_events", "event count exceeds limit");
    }
    const std::size_t total_bytes = trace_content_bytes(trace);
    if (total_bytes > limits.max_total_bytes) {
        report.add("trace_too_large", "trace content bytes exceed limit");
    }

    std::uint64_t previous_timestamp = 0;
    for (std::size_t index = 0; index < trace.events.size(); ++index) {
        const TraceEvent& event = trace.events[index];
        if (event.seq != static_cast<std::uint64_t>(index)) {
            report.add("bad_sequence", "event seq is not contiguous from zero",
                       index);
        }
        if (index > 0 && event.timestamp_ms < previous_timestamp) {
            report.add("timestamp_order", "event timestamps are not non-decreasing",
                       index);
        }
        previous_timestamp = event.timestamp_ms;
        if (event.kind.empty()) {
            report.add("empty_kind", "event kind is empty", index);
        } else if (event.kind.size() > limits.max_kind_bytes ||
                   !is_canonical_kind_text(event.kind)) {
            report.add("bad_kind", "event kind is not a canonical identifier", index);
        }
        if (event.name.size() > limits.max_name_bytes) {
            report.add("name_too_long", "event name exceeds limit", index);
        }
        if (event.content.size() > limits.max_content_bytes) {
            report.add("content_too_large", "event content exceeds limit", index);
        }
        if (options.require_nonempty_content && event.content.empty()) {
            report.add("empty_content", "event content is empty", index);
        }
        if (!std::isfinite(event.score)) {
            report.add("nonfinite_score", "event score is not finite", index);
        }
        const std::string* event_strings[] = {&event.kind, &event.name, &event.content};
        for (const std::string* text : event_strings) {
            if (!is_valid_utf8(*text)) {
                report.add("invalid_utf8", "event text is not valid UTF-8", index);
                break;
            }
            if (has_disallowed_control(*text, text == &event.content)) {
                report.add("control_chars", "event text contains control characters", index);
                break;
            }
        }
        if (options.check_secrets) {
            if (contains_secret_like(event.kind) || contains_secret_like(event.name) ||
                contains_secret_like(event.content)) {
                report.add("secret_detected", "event text looks like a secret", index);
            }
        }
        if (event.attributes.size() > limits.max_attributes) {
            report.add("too_many_attributes", "event attributes exceed limit", index);
        }
        for (const auto& entry : event.attributes) {
            if (entry.first.empty() || entry.first.size() > 128) {
                report.add("bad_attribute", "event attribute key empty or too long",
                           index);
            }
            if (entry.second.size() > limits.max_string_bytes) {
                report.add("attribute_too_large", "event attribute value exceeds limit",
                           index);
            }
            if (!is_valid_utf8(entry.first) || !is_valid_utf8(entry.second)) {
                report.add("invalid_utf8", "event attribute is not valid UTF-8", index);
            }
            if (has_disallowed_control(entry.first, false) ||
                has_disallowed_control(entry.second, true)) {
                report.add("control_chars", "event attribute has control characters",
                           index);
            }
            if (options.check_secrets &&
                (contains_secret_like(entry.first) ||
                 contains_secret_like(entry.second))) {
                report.add("secret_detected", "event attribute looks like a secret",
                           index);
            }
        }
    }

    if (trace.extensions.size() > 4096) {
        report.add("too_many_extensions", "extensions exceeds 4096 entries");
    }
    for (const auto& entry : trace.extensions) {
        if (entry.first.size() > 128 || entry.second.size() > limits.max_string_bytes) {
            report.add("extension_too_large", "extension key/value exceeds limit");
        }
        if (!is_valid_utf8(entry.first) || !is_valid_utf8(entry.second) ||
            has_disallowed_control(entry.first, false) ||
            has_disallowed_control(entry.second, true)) {
            report.add("bad_extension", "extension has invalid characters");
        }
        if (options.check_secrets &&
            (contains_secret_like(entry.first) || contains_secret_like(entry.second))) {
            report.add("secret_detected", "extension looks like a secret");
        }
    }

    if (options.verify_id) {
        if (trace.id.empty()) {
            report.add("missing_id", "trace id is empty");
        } else if (trace.id.size() != kSha256HexSize || !is_valid_utf8(trace.id)) {
            report.add("bad_id", "trace id must be a 64-character SHA-256 hex string");
        } else {
            const std::string computed = compute_trace_id(trace);
            if (computed != trace.id) {
                report.add("id_mismatch", "trace id does not match canonical content");
            }
        }
    }
    return report;
}

// ---------------------------------------------------------------------------
// Sanitization
// ---------------------------------------------------------------------------

std::string SanitizeStats::to_json(bool pretty) const {
    Json root = Json::object();
    root.set("schema", Json::string("qwan.reasoning.sanitize_stats/1"));
    root.set("events_in", Json::uinteger(events_in));
    root.set("events_out", Json::uinteger(events_out));
    root.set("events_dropped", Json::uinteger(events_dropped));
    root.set("events_truncated", Json::uinteger(events_truncated));
    root.set("attributes_dropped", Json::uinteger(attributes_dropped));
    root.set("secrets_redacted", Json::uinteger(secrets_redacted));
    root.set("control_chars_removed", Json::uinteger(control_chars_removed));
    root.set("tags_deduplicated", Json::uinteger(tags_deduplicated));
    root.set("bytes_in", Json::uinteger(bytes_in));
    root.set("bytes_out", Json::uinteger(bytes_out));
    return root.dump(pretty ? 2 : -1);
}

SanitizeStats sanitize_trace(Trace& trace, const SanitizeOptions& options) {
    SanitizeStats stats;
    const TraceLimits& limits = options.limits;
    stats.bytes_in = estimate_trace_bytes(trace);
    stats.events_in = trace.events.size();
    trace.id.clear();
    trace.format_version = kTraceFormatVersion;
    if (trace.revision == 0) trace.revision = 1;

    auto clean_meta = [&](std::string& value, std::size_t max_len) {
        value = sanitize_metadata_string(value, max_len, options.redact_secrets,
                                         options.normalize_text, stats);
    };
    clean_meta(trace.parent_id, 128);
    clean_meta(trace.metadata.source, 256);
    clean_meta(trace.metadata.model_id, 256);
    clean_meta(trace.metadata.task, 256);
    clean_meta(trace.metadata.domain, 128);
    clean_meta(trace.metadata.language, 64);
    clean_meta(trace.metadata.producer, 256);
    clean_meta(trace.metadata.supersedes, 128);
    if (!std::isfinite(trace.metadata.reward)) trace.metadata.reward = 0.0;
    trace.metadata.reward = round_to(trace.metadata.reward, 6);

    // Tags: sanitize, lowercase, deduplicate, deterministic sort.
    std::vector<std::string> tags;
    for (const auto& raw_tag : trace.metadata.tags) {
        if (tags.size() >= 64) {
            ++stats.tags_deduplicated;
            continue;
        }
        std::string tag = sanitize_metadata_string(raw_tag, 128,
                                                   options.redact_secrets,
                                                   options.normalize_text, stats);
        tag = lower_ascii(tag);
        if (tag.empty() || tag.find(' ') != std::string::npos) {
            ++stats.tags_deduplicated;
            continue;
        }
        tags.push_back(std::move(tag));
    }
    if (options.sort_tags) {
        std::sort(tags.begin(), tags.end());
        tags.erase(std::unique(tags.begin(), tags.end()), tags.end());
    } else {
        std::vector<std::string> unique;
        for (const auto& tag : tags) {
            if (std::find(unique.begin(), unique.end(), tag) == unique.end()) {
                unique.push_back(tag);
            } else {
                ++stats.tags_deduplicated;
            }
        }
        tags = std::move(unique);
    }
    trace.metadata.tags = std::move(tags);
    sanitize_string_map(trace.metadata.extra, 64, 128, limits.max_string_bytes,
                        options.redact_secrets, options.normalize_text, stats);
    sanitize_string_map(trace.extensions, 64, 128, limits.max_string_bytes,
                        options.redact_secrets, options.normalize_text, stats);

    std::vector<TraceEvent> events;
    events.reserve(std::min(trace.events.size(), limits.max_events));
    std::uint64_t running_bytes = 0;
    std::uint64_t last_timestamp = 0;
    for (const auto& raw : trace.events) {
        TraceEvent event = raw;
        if (options.canonicalize_kinds) {
            event.kind = canonicalize_event_kind(event.kind);
        } else {
            event.kind = sanitize_metadata_string(event.kind, limits.max_kind_bytes,
                                                  false, false, stats);
        }
        event.name = sanitize_metadata_string(event.name, limits.max_name_bytes,
                                              options.redact_secrets,
                                              options.normalize_text, stats);
        bool truncated = false;
        event.content = sanitize_content(event.content, limits.max_content_bytes,
                                         options.redact_secrets,
                                         options.normalize_text, stats, truncated);
        sanitize_string_map(event.attributes, limits.max_attributes, 128,
                            limits.max_string_bytes, options.redact_secrets,
                            options.normalize_text, stats);
        if (!std::isfinite(event.score)) event.score = 0.0;
        event.score = round_to(event.score, 6);

        if (truncated) ++stats.events_truncated;
        if (options.drop_empty_events && event.content.empty() && event.name.empty()) {
            ++stats.events_dropped;
            continue;
        }
        if (events.size() >= limits.max_events) {
            ++stats.events_dropped;
            continue;
        }
        const std::uint64_t event_bytes = estimate_event_bytes(event);
        if (limits.max_total_bytes != 0 &&
            running_bytes + event_bytes > limits.max_total_bytes) {
            if (options.truncate_instead_of_drop && limits.max_total_bytes > event_bytes) {
                // Keep the event and truncate its content to fit the remaining
                // total budget (marker included); otherwise drop it.
                const std::uint64_t overhead =
                    event_bytes - static_cast<std::uint64_t>(event.content.size());
                if (overhead < limits.max_total_bytes - running_bytes) {
                    const std::size_t remaining_budget = static_cast<std::size_t>(
                        limits.max_total_bytes - running_bytes - overhead);
                    if (remaining_budget > 0) {
                        event.content = truncate_utf8(event.content, remaining_budget);
                        ++stats.events_truncated;
                        truncated = true;
                    } else {
                        ++stats.events_dropped;
                        continue;
                    }
                } else {
                    ++stats.events_dropped;
                    continue;
                }
            } else {
                ++stats.events_dropped;
                continue;
            }
        }
        (void)truncated;
        if (options.clamp_timestamps && !events.empty() &&
            event.timestamp_ms < last_timestamp) {
            event.timestamp_ms = last_timestamp;
        }
        last_timestamp = event.timestamp_ms;
        if (options.ensure_sequence) event.seq = events.size();
        running_bytes += estimate_event_bytes(event);
        events.push_back(std::move(event));
    }
    trace.events = std::move(events);
    stats.events_out = trace.events.size();
    stats.bytes_out = estimate_trace_bytes(trace);
    return stats;
}

Trace sanitize_and_seal_trace(Trace trace, const SanitizeOptions& options,
                              SanitizeStats* stats) {
    SanitizeStats local;
    local = sanitize_trace(trace, options);
    seal_trace(trace);
    if (stats != nullptr) *stats = local;
    return trace;
}

}  // namespace cache
}  // namespace reasoning
}  // namespace qwan
