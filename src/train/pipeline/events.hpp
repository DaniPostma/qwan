#pragma once

// QWAN Run 3 A33 — progress / TUI event interface.
//
// Emits JSONL events compatible with the Run 2 training TUI feed conventions
// (the stable types `train.run`, `train.metric`, `train.status`,
// `train.checkpoint`, `train.log`). No Python runtime or TUI dependency.
//
// Event JSON shape:
//   {
//     "schema": "qwan.train.event.v1",
//     "type": "train.metric",
//     "run_id": "...",
//     "seq": 4,
//     "timestamp": 1700000000000,
//     "payload": { ... flat fields for both Studio and CLI feed parsers ... }
//   }
// Top-level payloads are also mirrored into "payload" so both flat and wrapped
// consumers can decode them. Metric payloads include `metric`, `kind`, `value`,
// `step`, `epoch`, `split` plus canonical aliases (`loss`, `train_loss`,
// `val_loss`, `lr`, `learning_rate`, `grad_norm`, `tokens_per_sec`).

#include "types.hpp"

#include <cstdint>
#include <fstream>
#include <functional>
#include <map>
#include <memory>
#include <mutex>
#include <string>
#include <vector>

namespace qwan::train::pipeline {

enum class EventKind : uint8_t {
    Run = 0,
    Metric,
    Status,
    Checkpoint,
    Log,
};

const char* event_type_name(EventKind kind);
bool is_known_event_type(const std::string& type);

struct Event {
    EventKind kind = EventKind::Log;
    std::string type;
    std::string run_id;
    uint64_t seq = 0;
    uint64_t timestamp_ms = 0;
    uint64_t step = 0;
    uint64_t epoch = 0;

    // Status/checkpoint/log fields.
    std::string status;
    std::string stage;
    std::string message;
    std::string level = "info";
    std::string path;
    std::string checkpoint_id;
    std::string checkpoint_kind;
    std::string metric;

    // Metric value (per-metric events).
    double value = 0.0;
    bool has_value = false;
    std::string split;

    std::map<std::string, double> numbers;
    std::map<std::string, std::string> strings;

    std::string to_json() const;
};

class EventSink {
public:
    virtual ~EventSink() = default;
    virtual void on_event(const Event& event) = 0;
};

class CallbackSink : public EventSink {
public:
    using Callback = std::function<void(const Event&)>;
    explicit CallbackSink(Callback callback) : callback_(std::move(callback)) {}
    void on_event(const Event& event) override {
        if (callback_) callback_(event);
    }

private:
    Callback callback_;
};

// Appends one JSON object per line. Flushes per event when flush_each=true.
class JsonlEventSink : public EventSink {
public:
    JsonlEventSink() = default;
    explicit JsonlEventSink(std::string path, bool flush_each = true);
    ~JsonlEventSink() override;

    bool open(const std::string& path, bool truncate = true, std::string* error = nullptr);
    void close();
    void on_event(const Event& event) override;
    const std::string& path() const { return path_; }
    const std::string& last_error() const { return last_error_; }
    bool good() const { return good_; }

private:
    std::string path_;
    bool flush_each_ = true;
    bool good_ = false;
    std::string last_error_;
    std::unique_ptr<std::ofstream> stream_;
};

class EventBus {
public:
    EventBus() = default;

    // Subscriptions are identified by token; callbacks are invoked in
    // subscription order. Sink lifetime is owned by the caller.
    uint64_t add_sink(EventSink* sink);
    uint64_t add_callback(std::function<void(const Event&)> callback);
    bool remove_sink(uint64_t token);

    void clear_sinks();
    void clear_history();
    void set_history_limit(std::size_t limit);
    void set_wall_clock(std::function<uint64_t()> wall_clock_ms);
    void set_deterministic_timestamps(bool enabled, uint64_t epoch_ms_base = 0);

    uint64_t emit(Event event);
    uint64_t emit_metric(const std::string& run_id, const std::string& metric_name,
                         double value, uint64_t step, uint64_t epoch,
                         const std::string& split, const std::string& stage,
                         const std::map<std::string, double>& extra = {});
    uint64_t emit_status(const std::string& run_id, const std::string& status,
                         const std::string& stage, const std::string& message,
                         double progress = -1.0);
    uint64_t emit_log(const std::string& run_id, const std::string& level,
                      const std::string& message, uint64_t step = 0,
                      uint64_t epoch = 0, const std::string& stage = "");
    uint64_t emit_checkpoint(const std::string& run_id, const std::string& id,
                             const std::string& path, uint64_t step, uint64_t epoch,
                             const std::string& kind,
                             const std::map<std::string, std::string>& extra = {},
                             bool has_loss = false, double train_loss = 0.0);

    const std::vector<Event>& history() const { return history_; }
    uint64_t next_sequence() const { return seq_; }

private:
    void dispatch(const Event& event);

    mutable std::mutex mutex_;
    struct Registration {
        uint64_t token = 0;
        EventSink* sink = nullptr;
        std::function<void(const Event&)> callback;
    };
    std::vector<Registration> registrations_;
    std::vector<Event> history_;
    std::size_t history_limit_ = 4096;
    uint64_t next_token_ = 1;
    uint64_t seq_ = 0;
    std::function<uint64_t()> wall_clock_ms_;
    bool deterministic_timestamps_ = false;
    uint64_t epoch_ms_base_ = 0;
};

}  // namespace qwan::train::pipeline
