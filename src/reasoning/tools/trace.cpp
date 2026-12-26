#include "trace.hpp"

#include <chrono>
#include <cstdio>
#include <ctime>

namespace qwan {
namespace reasoning {
namespace tools {

namespace {

std::string now_iso8601_utc() {
    const auto now = std::chrono::system_clock::now();
    const auto ms = std::chrono::duration_cast<std::chrono::milliseconds>(
                        now.time_since_epoch()) %
                    1000;
    const std::time_t t = std::chrono::system_clock::to_time_t(now);
    std::tm tm{};
#if defined(_WIN32)
    gmtime_s(&tm, &t);
#else
    gmtime_r(&t, &tm);
#endif
    char buf[40];
    std::snprintf(buf, sizeof(buf), "%04d-%02d-%02dT%02d:%02d:%02d.%03dZ",
                  tm.tm_year + 1900, tm.tm_mon + 1, tm.tm_mday, tm.tm_hour,
                  tm.tm_min, tm.tm_sec, static_cast<int>(ms.count()));
    return std::string(buf);
}

std::string lower_ascii(std::string s) {
    for (char& c : s) {
        if (c >= 'A' && c <= 'Z') c = static_cast<char>(c - 'A' + 'a');
    }
    return s;
}

bool is_sensitive_key(const std::string& key,
                      const std::vector<std::string>& sensitive) {
    const std::string lower = lower_ascii(key);
    for (const auto& candidate : sensitive) {
        if (lower == lower_ascii(candidate)) return true;
    }
    return false;
}

Json sanitize_recursive(const Json& value, const TraceOptions& options) {
    switch (value.type()) {
        case Json::Type::String: {
            const std::string& s = value.as_string();
            if (options.max_string_length > 0 &&
                s.size() > options.max_string_length) {
                const std::string suffix = "...[truncated]";
                if (options.max_string_length <= suffix.size()) {
                    return Json::string(
                        s.substr(0, options.max_string_length));
                }
                const std::size_t keep =
                    options.max_string_length - suffix.size();
                return Json::string(s.substr(0, keep) + suffix);
            }
            return value;
        }
        case Json::Type::Array: {
            Json out = Json::array();
            for (const auto& item : value.as_array()) {
                out.push_back(sanitize_recursive(item, options));
            }
            return out;
        }
        case Json::Type::Object: {
            Json out = Json::object();
            for (const auto& member : value.as_object()) {
                if (is_sensitive_key(member.first,
                                     options.sensitive_keys)) {
                    out.set(member.first, Json::string("[redacted]"));
                } else {
                    out.set(member.first,
                            sanitize_recursive(member.second, options));
                }
            }
            return out;
        }
        default:
            return value;
    }
}

}  // namespace

const char* trace_kind_name(TraceEventKind kind) {
    switch (kind) {
        case TraceEventKind::SessionStart: return "session_start";
        case TraceEventKind::PlanStart: return "plan_start";
        case TraceEventKind::PlanEnd: return "plan_end";
        case TraceEventKind::ToolCallParsed: return "tool_call_parsed";
        case TraceEventKind::ToolCallParseError: return "tool_call_parse_error";
        case TraceEventKind::ValidationFailed: return "validation_failed";
        case TraceEventKind::ArgumentRepair: return "argument_repair";
        case TraceEventKind::PermissionDecision: return "permission_decision";
        case TraceEventKind::SandboxDecision: return "sandbox_decision";
        case TraceEventKind::InvocationStart: return "invocation_start";
        case TraceEventKind::InvocationEnd: return "invocation_end";
        case TraceEventKind::RetryScheduled: return "retry_scheduled";
        case TraceEventKind::ResultInjected: return "result_injected";
        case TraceEventKind::StepSkipped: return "step_skipped";
        case TraceEventKind::Error: return "error";
    }
    return "unknown";
}

Json trace_event_to_json(const TraceEvent& event) {
    Json obj = Json::object();
    obj.set("sequence", Json::number(static_cast<double>(event.sequence)));
    obj.set("timestamp", Json::string(event.timestamp));
    obj.set("trace_id", Json::string(event.trace_id));
    obj.set("kind", Json::string(trace_kind_name(event.kind)));
    if (!event.tool_name.empty()) {
        obj.set("tool_name", Json::string(event.tool_name));
    }
    if (!event.call_id.empty()) {
        obj.set("call_id", Json::string(event.call_id));
    }
    if (!event.step_id.empty()) {
        obj.set("step_id", Json::string(event.step_id));
    }
    if (!event.outcome.empty()) {
        obj.set("outcome", Json::string(event.outcome));
    }
    obj.set("attempt", Json::number(static_cast<double>(event.attempt)));
    obj.set("duration_ms",
            Json::number(static_cast<double>(event.duration_ms)));
    if (!event.details.is_null()) obj.set("details", event.details);
    return obj;
}

void MemoryTraceSink::write(const TraceEvent& event) {
    std::lock_guard<std::mutex> lock(mutex_);
    events_.push_back(event);
}

void MemoryTraceSink::clear() {
    std::lock_guard<std::mutex> lock(mutex_);
    events_.clear();
}

std::string MemoryTraceSink::to_jsonl() const {
    std::lock_guard<std::mutex> lock(mutex_);
    std::string out;
    for (const auto& event : events_) {
        out += trace_event_to_json(event).dump();
        out.push_back('\n');
    }
    return out;
}

std::size_t MemoryTraceSink::count_kind(TraceEventKind kind) const {
    std::lock_guard<std::mutex> lock(mutex_);
    std::size_t count = 0;
    for (const auto& event : events_) {
        if (event.kind == kind) ++count;
    }
    return count;
}

JsonlFileTraceSink::JsonlFileTraceSink(const std::string& path, bool append) {
    const std::ios::openmode mode =
        std::ios::out | (append ? std::ios::app : std::ios::trunc);
    out_.open(path, mode);
    if (!out_.is_open()) {
        ok_ = false;
        error_ = "failed to open trace file: " + path;
    } else {
        ok_ = true;
    }
}

void JsonlFileTraceSink::write(const TraceEvent& event) {
    std::lock_guard<std::mutex> lock(mutex_);
    if (!ok_) return;
    out_ << trace_event_to_json(event).dump() << '\n';
    if (!out_.good()) {
        ok_ = false;
        error_ = "failed writing trace event";
    }
}

void JsonlFileTraceSink::flush() {
    std::lock_guard<std::mutex> lock(mutex_);
    if (out_.is_open()) out_.flush();
}

void CompositeTraceSink::add(std::shared_ptr<TraceSink> sink) {
    if (sink) sinks_.push_back(std::move(sink));
}

void CompositeTraceSink::write(const TraceEvent& event) {
    for (const auto& sink : sinks_) {
        if (sink) sink->write(event);
    }
}

void CompositeTraceSink::flush() {
    for (const auto& sink : sinks_) {
        if (sink) sink->flush();
    }
}

Json sanitize_for_trace(const Json& value, const TraceOptions& options) {
    return sanitize_recursive(value, options);
}

TraceLogger::TraceLogger(std::string trace_id, TraceSink* sink,
                         TraceOptions options)
    : trace_id_(std::move(trace_id)), sink_(sink), options_(std::move(options)) {}

TraceLogger::TraceLogger(std::string trace_id,
                         std::shared_ptr<TraceSink> sink,
                         TraceOptions options)
    : trace_id_(std::move(trace_id)),
      shared_sink_(std::move(sink)),
      options_(std::move(options)) {
    if (!shared_sink_) sink_ = nullptr;
}

void TraceLogger::set_trace_id(std::string trace_id) {
    std::lock_guard<std::mutex> lock(mutex_);
    trace_id_ = std::move(trace_id);
}

void TraceLogger::set_sink(TraceSink* sink) {
    std::lock_guard<std::mutex> lock(mutex_);
    sink_ = sink;
    shared_sink_.reset();
}

void TraceLogger::set_shared_sink(std::shared_ptr<TraceSink> sink) {
    std::lock_guard<std::mutex> lock(mutex_);
    shared_sink_ = std::move(sink);
    sink_ = nullptr;
}

TraceEvent TraceLogger::log(TraceEventKind kind, const std::string& tool_name,
                            const std::string& call_id,
                            const std::string& step_id,
                            const std::string& outcome, unsigned attempt,
                            std::uint64_t duration_ms, Json details) {
    std::lock_guard<std::mutex> lock(mutex_);
    TraceEvent event;
    event.sequence = ++sequence_;
    event.timestamp = now_iso8601_utc();
    event.trace_id = trace_id_;
    event.kind = kind;
    event.tool_name = tool_name;
    event.call_id = call_id;
    event.step_id = step_id;
    event.outcome = outcome;
    event.attempt = attempt;
    event.duration_ms = duration_ms;
    if (!details.is_null()) {
        event.details = sanitize_for_trace(details, options_);
    }
    TraceSink* target = shared_sink_ ? shared_sink_.get() : sink_;
    if (target != nullptr) target->write(event);
    return event;
}

void TraceLogger::flush() {
    std::lock_guard<std::mutex> lock(mutex_);
    TraceSink* target = shared_sink_ ? shared_sink_.get() : sink_;
    if (target != nullptr) target->flush();
}

std::uint64_t TraceLogger::event_count() const {
    std::lock_guard<std::mutex> lock(mutex_);
    return sequence_;
}

TraceEvent TraceLogger::record_permission(const std::string& tool_name,
                                          const std::string& call_id,
                                          const std::string& decision,
                                          const std::string& reason,
                                          const std::string& rule) {
    Json details = Json::object();
    details.set("decision", Json::string(decision));
    details.set("reason", Json::string(reason));
    if (!rule.empty()) details.set("rule", Json::string(rule));
    return log(TraceEventKind::PermissionDecision, tool_name, call_id, "",
               decision, 0, 0, std::move(details));
}

TraceEvent TraceLogger::record_invocation(
    const std::string& tool_name, const std::string& call_id,
    const std::string& step_id, bool ok, unsigned attempt,
    std::uint64_t duration_ms, Json details) {
    return log(TraceEventKind::InvocationEnd, tool_name, call_id, step_id,
               ok ? "ok" : "error", attempt, duration_ms,
               std::move(details));
}

}  // namespace tools
}  // namespace reasoning
}  // namespace qwan
