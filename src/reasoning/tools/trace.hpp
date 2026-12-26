#pragma once

// Structured trace logging for tool calls, policy decisions, retries, and
// planner execution. Sinks are thread-safe when shared through TraceLogger.

#include "json.hpp"

#include <cstdint>
#include <fstream>
#include <memory>
#include <mutex>
#include <string>
#include <vector>

namespace qwan {
namespace reasoning {
namespace tools {

enum class TraceEventKind {
    SessionStart = 0,
    PlanStart,
    PlanEnd,
    ToolCallParsed,
    ToolCallParseError,
    ValidationFailed,
    ArgumentRepair,
    PermissionDecision,
    SandboxDecision,
    InvocationStart,
    InvocationEnd,
    RetryScheduled,
    ResultInjected,
    StepSkipped,
    Error,
};

const char* trace_kind_name(TraceEventKind kind);

struct TraceEvent {
    std::uint64_t sequence = 0;
    std::string timestamp;
    std::string trace_id;
    TraceEventKind kind = TraceEventKind::Error;
    std::string tool_name;
    std::string call_id;
    std::string step_id;
    std::string outcome;
    unsigned attempt = 0;
    std::uint64_t duration_ms = 0;
    Json details;
};

Json trace_event_to_json(const TraceEvent& event);

class TraceSink {
 public:
    virtual ~TraceSink() = default;
    virtual void write(const TraceEvent& event) = 0;
    virtual void flush() {}
};

class MemoryTraceSink : public TraceSink {
 public:
    void write(const TraceEvent& event) override;
    void flush() override {}
    const std::vector<TraceEvent>& events() const { return events_; }
    std::size_t size() const { return events_.size(); }
    void clear();
    std::string to_jsonl() const;
    std::size_t count_kind(TraceEventKind kind) const;

 private:
    mutable std::mutex mutex_;
    std::vector<TraceEvent> events_;
};

class JsonlFileTraceSink : public TraceSink {
 public:
    explicit JsonlFileTraceSink(const std::string& path, bool append = true);
    bool ok() const { return ok_; }
    const std::string& error() const { return error_; }
    void write(const TraceEvent& event) override;
    void flush() override;

 private:
    mutable std::mutex mutex_;
    std::ofstream out_;
    bool ok_ = false;
    std::string error_;
};

class CompositeTraceSink : public TraceSink {
 public:
    void add(std::shared_ptr<TraceSink> sink);
    void write(const TraceEvent& event) override;
    void flush() override;

 private:
    std::vector<std::shared_ptr<TraceSink>> sinks_;
};

struct TraceOptions {
    bool redact_arguments = false;
    std::size_t max_string_length = 512;
    std::vector<std::string> sensitive_keys = {
        "password", "passwd", "secret", "token", "authorization",
        "api_key", "apikey", "private_key",
    };
};

// Returns a copy of `value` with long strings truncated and sensitive object
// keys replaced by "[redacted]".
Json sanitize_for_trace(const Json& value, const TraceOptions& options);

class TraceLogger {
 public:
    TraceLogger() = default;
    explicit TraceLogger(std::string trace_id, TraceSink* sink = nullptr,
                         TraceOptions options = {});
    TraceLogger(std::string trace_id, std::shared_ptr<TraceSink> sink,
                TraceOptions options = {});

    const std::string& trace_id() const { return trace_id_; }
    void set_trace_id(std::string trace_id);
    void set_sink(TraceSink* sink);
    void set_shared_sink(std::shared_ptr<TraceSink> sink);
    TraceSink* sink() const { return shared_sink_ ? shared_sink_.get() : sink_; }
    TraceOptions& options() { return options_; }
    const TraceOptions& options() const { return options_; }

    TraceEvent log(TraceEventKind kind, const std::string& tool_name,
                   const std::string& call_id, const std::string& step_id,
                   const std::string& outcome, unsigned attempt = 0,
                   std::uint64_t duration_ms = 0, Json details = Json::null());
    void flush();
    std::uint64_t event_count() const;

    TraceEvent record_permission(const std::string& tool_name,
                                 const std::string& call_id,
                                 const std::string& decision,
                                 const std::string& reason,
                                 const std::string& rule = "");
    TraceEvent record_invocation(const std::string& tool_name,
                                 const std::string& call_id,
                                 const std::string& step_id, bool ok,
                                 unsigned attempt, std::uint64_t duration_ms,
                                 Json details = Json::null());

 private:
    std::string trace_id_;
    TraceSink* sink_ = nullptr;
    std::shared_ptr<TraceSink> shared_sink_;
    TraceOptions options_;
    mutable std::mutex mutex_;
    std::uint64_t sequence_ = 0;
};

}  // namespace tools
}  // namespace reasoning
}  // namespace qwan
