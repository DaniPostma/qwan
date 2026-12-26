#include "events.hpp"

#include "util.hpp"

#include <exception>
#include <chrono>
#include <fstream>
#include <locale>
#include <set>
#include <sstream>

namespace qwan::train::pipeline {

namespace {

uint64_t system_wall_ms() {
    return static_cast<uint64_t>(
        std::chrono::duration_cast<std::chrono::milliseconds>(
            std::chrono::system_clock::now().time_since_epoch())
            .count());
}

std::string canonical_metric_kind(const std::string& name) {
    if (name == "loss" || name == "train_loss") return "loss";
    if (name == "val_loss" || name == "eval_loss") return "loss";
    if (name == "lr" || name == "learning_rate") return "lr";
    if (name == "grad_norm" || name == "grad") return "grad_norm";
    if (name == "tokens_per_sec" || name == "throughput" || name == "tps") {
        return "tokens_per_sec";
    }
    if (name == "accuracy" || name == "acc") return "accuracy";
    if (name == "perplexity") return "perplexity";
    if (name == "eval_loss" || name == "validation_loss") return "loss";
    return name;
}

std::string normalize_split(const std::string& name, const std::string& split) {
    if (!split.empty()) return split;
    if (name == "val_loss" || name == "eval_loss" || name == "accuracy") return "val";
    return "train";
}

void append_numbers_json(std::ostringstream& oss,
                         const std::map<std::string, double>& numbers) {
    bool first = true;
    for (const auto& kv : numbers) {
        if (!first) oss << ',';
        first = false;
        oss << json_string(kv.first) << ':' << json_number(kv.second);
    }
}

void append_strings_json(std::ostringstream& oss,
                         const std::map<std::string, std::string>& strings) {
    bool first = true;
    for (const auto& kv : strings) {
        if (!first) oss << ',';
        first = false;
        oss << json_string(kv.first) << ':' << json_string(kv.second);
    }
}

}  // namespace

const char* event_type_name(EventKind kind) {
    switch (kind) {
        case EventKind::Run: return "train.run";
        case EventKind::Metric: return "train.metric";
        case EventKind::Status: return "train.status";
        case EventKind::Checkpoint: return "train.checkpoint";
        case EventKind::Log: return "train.log";
    }
    return "train.log";
}

bool is_known_event_type(const std::string& type) {
    return type == "train.run" || type == "train.metric" ||
           type == "train.status" || type == "train.checkpoint" ||
           type == "train.log" || type == "metric" || type == "status" ||
           type == "checkpoint" || type == "log" || type == "run";
}

std::string Event::to_json() const {
    std::ostringstream p;
    p.imbue(std::locale::classic());
    p << '{';

    // Build payload fields first in a deterministic order.
    bool first = true;
    auto sep = [&]() {
        if (!first) p << ',';
        first = false;
    };
    auto add_str = [&](const char* key, const std::string& value) {
        sep();
        p << json_string(key) << ':' << json_string(value);
    };
    auto add_num = [&](const char* key, double value) {
        sep();
        p << json_string(key) << ':' << json_number(value);
    };
    auto add_u64 = [&](const char* key, uint64_t value) {
        sep();
        p << json_string(key) << ':' << value;
    };

    if (kind == EventKind::Metric) {
        const std::string metric = metric.empty() ? canonical_metric_kind("loss") : metric;
        const std::string canon = canonical_metric_kind(metric);
        const std::string sp = normalize_split(metric, split);
        const bool eval_split = (sp == "val" || sp == "eval");
        std::set<std::string> seen;
        auto put_str = [&](const std::string& key, const std::string& val) {
            if (!seen.insert(key).second) return;
            add_str(key.c_str(), val);
        };
        auto put_num = [&](const std::string& key, double val) {
            if (!seen.insert(key).second) return;
            add_num(key.c_str(), val);
        };
        auto put_u64 = [&](const std::string& key, uint64_t val) {
            if (!seen.insert(key).second) return;
            add_u64(key.c_str(), val);
        };

        put_str("metric", canon);
        put_str("kind", canon);
        put_num("value", has_value ? value : 0.0);
        put_u64("step", step);
        put_u64("epoch", epoch);
        if (!sp.empty()) put_str("split", sp);
        if (!stage.empty()) put_str("stage", stage);

        // Canonical aliases consumed by Run 2/3 TUI feeds and log parsers.
        if (canon == "loss") {
            if (eval_split) {
                put_num("eval_loss", has_value ? value : 0.0);
                put_num("val_loss", has_value ? value : 0.0);
            } else {
                put_num("loss", has_value ? value : 0.0);
                put_num("train_loss", has_value ? value : 0.0);
            }
            if (metric != "loss" && metric != "eval_loss" && metric != "train_loss" &&
                metric != "val_loss") {
                put_num(metric, has_value ? value : 0.0);
            }
        } else if (canon == "lr") {
            put_num("lr", has_value ? value : 0.0);
            put_num("learning_rate", has_value ? value : 0.0);
        } else if (canon == "grad_norm") {
            put_num("grad_norm", has_value ? value : 0.0);
        } else if (canon == "tokens_per_sec") {
            put_num("tokens_per_sec", has_value ? value : 0.0);
        } else {
            put_num(metric, has_value ? value : 0.0);
        }
        for (const auto& kv : numbers) {
            if (kv.first == "step" || kv.first == "epoch") continue;
            put_num(kv.first, kv.second);
        }
    } else if (kind == EventKind::Status) {
        add_str("status", status);
        if (!stage.empty()) add_str("stage", stage);
        if (!message.empty()) add_str("message", message);
        if (has_value) add_num("progress", value);
        add_u64("step", step);
        add_u64("epoch", epoch);
        for (const auto& kv : numbers) add_num(kv.first.c_str(), kv.second);
        if (!path.empty()) add_str("path", path);
    } else if (kind == EventKind::Checkpoint) {
        if (!checkpoint_id.empty()) add_str("id", checkpoint_id);
        if (!path.empty()) add_str("path", path);
        if (!checkpoint_kind.empty()) add_str("checkpoint_kind", checkpoint_kind);
        add_u64("step", step);
        add_u64("epoch", epoch);
        for (const auto& kv : numbers) add_num(kv.first.c_str(), kv.second);
        for (const auto& kv : strings) add_str(kv.first.c_str(), kv.second);
        // Nested checkpoint mapping for Studio TrainerMetricsAdapter.
        if (!checkpoint_id.empty() || !path.empty()) {
            sep();
            p << "\"checkpoint\":{";
            bool cf = true;
            auto csep = [&]() { if (!cf) p << ','; cf = false; };
            if (!checkpoint_id.empty()) {
                csep();
                p << "\"id\":" << json_string(checkpoint_id);
            }
            if (!path.empty()) {
                csep();
                p << "\"path\":" << json_string(path);
            }
            csep();
            p << "\"step\":" << step;
            csep();
            p << "\"epoch\":" << epoch;
            if (!checkpoint_kind.empty()) {
                csep();
                p << "\"kind\":" << json_string(checkpoint_kind);
            }
            for (const auto& kv : numbers) {
                csep();
                p << json_string(kv.first) << ':' << json_number(kv.second);
            }
            p << '}';
        }
    } else if (kind == EventKind::Log) {
        add_str("level", level.empty() ? "info" : level);
        add_str("message", message);
        if (!stage.empty()) add_str("stage", stage);
        add_u64("step", step);
        add_u64("epoch", epoch);
        for (const auto& kv : numbers) add_num(kv.first.c_str(), kv.second);
        for (const auto& kv : strings) add_str(kv.first.c_str(), kv.second);
    } else {  // Run
        if (!status.empty()) add_str("status", status);
        if (!stage.empty()) add_str("stage", stage);
        add_u64("step", step);
        add_u64("epoch", epoch);
        for (const auto& kv : numbers) add_num(kv.first.c_str(), kv.second);
        for (const auto& kv : strings) add_str(kv.first.c_str(), kv.second);
        // Studio TrainConfig-aware nested config for run initialisation.
        sep();
        p << "\"config\":{";
        bool cf = true;
        auto csep = [&]() { if (!cf) p << ','; cf = false; };
        auto put_str = [&](const char* key, const std::string& val) {
            if (val.empty()) return;
            csep();
            p << json_string(key) << ':' << json_string(val);
        };
        auto put_num = [&](const char* key, double val) {
            csep();
            p << json_string(key) << ':' << json_number(val);
        };
        put_str("name", message);
        if (strings.count("strategy")) put_str("strategy", strings.at("strategy"));
        if (strings.count("task")) put_str("task", strings.at("task"));
        if (numbers.count("total_steps")) put_num("total_steps", numbers.at("total_steps"));
        if (numbers.count("total_epochs")) put_num("total_epochs", numbers.at("total_epochs"));
        if (numbers.count("batch_size")) put_num("batch_size", numbers.at("batch_size"));
        if (numbers.count("seq_len")) put_num("seq_len", numbers.at("seq_len"));
        p << '}';
    }
    p << '}';
    const std::string payload = p.str();

    std::ostringstream out;
    out.imbue(std::locale::classic());
    out << "{\"schema\":\"qwan.train.event.v1\",\"type\":"
        << json_string(type.empty() ? event_type_name(kind) : type)
        << ",\"run_id\":" << json_string(run_id)
        << ",\"seq\":" << seq
        << ",\"timestamp\":" << timestamp_ms
        << ",\"payload\":" << payload
        << '}';
    return out.str();
}

JsonlEventSink::JsonlEventSink(std::string path, bool flush_each)
    : path_(std::move(path)), flush_each_(flush_each) {}

JsonlEventSink::~JsonlEventSink() { close(); }

bool JsonlEventSink::open(const std::string& path, bool truncate, std::string* error) {
    close();
    path_ = path;
    std::unique_ptr<std::ofstream> stream(new std::ofstream(
        path_, std::ios::out | (truncate ? std::ios::trunc : std::ios::app)));
    if (!*stream) {
        last_error_ = "cannot open event log '" + path_ + "'";
        good_ = false;
        if (error) *error = last_error_;
        return false;
    }
    stream_ = std::move(stream);
    good_ = true;
    last_error_.clear();
    if (error) error->clear();
    return true;
}

void JsonlEventSink::close() {
    if (stream_) {
        stream_->flush();
        stream_->close();
        stream_.reset();
    }
}

void JsonlEventSink::on_event(const Event& event) {
    if (!stream_) return;
    (*stream_) << event.to_json() << '\n';
    if (flush_each_) stream_->flush();
    if (!*stream_) {
        good_ = false;
        last_error_ = "event log write failed";
    }
}

uint64_t EventBus::add_sink(EventSink* sink) {
    if (sink == nullptr) return 0;
    std::lock_guard<std::mutex> lock(mutex_);
    Registration reg;
    reg.token = next_token_++;
    reg.sink = sink;
    registrations_.push_back(std::move(reg));
    return registrations_.back().token;
}

uint64_t EventBus::add_callback(std::function<void(const Event&)> callback) {
    if (!callback) return 0;
    std::lock_guard<std::mutex> lock(mutex_);
    Registration reg;
    reg.token = next_token_++;
    reg.callback = std::move(callback);
    registrations_.push_back(std::move(reg));
    return registrations_.back().token;
}

bool EventBus::remove_sink(uint64_t token) {
    std::lock_guard<std::mutex> lock(mutex_);
    for (auto it = registrations_.begin(); it != registrations_.end(); ++it) {
        if (it->token == token) {
            registrations_.erase(it);
            return true;
        }
    }
    return false;
}

void EventBus::clear_sinks() {
    std::lock_guard<std::mutex> lock(mutex_);
    registrations_.clear();
}

void EventBus::clear_history() {
    std::lock_guard<std::mutex> lock(mutex_);
    history_.clear();
}

void EventBus::set_history_limit(std::size_t limit) {
    std::lock_guard<std::mutex> lock(mutex_);
    history_limit_ = limit;
    if (history_limit_ > 0 && history_.size() > history_limit_) {
        history_.erase(history_.begin(),
                       history_.begin() + static_cast<std::ptrdiff_t>(history_.size() - history_limit_));
    }
}

void EventBus::set_wall_clock(std::function<uint64_t()> wall_clock_ms) {
    std::lock_guard<std::mutex> lock(mutex_);
    wall_clock_ms_ = std::move(wall_clock_ms);
}

void EventBus::set_deterministic_timestamps(bool enabled, uint64_t epoch_ms_base) {
    std::lock_guard<std::mutex> lock(mutex_);
    deterministic_timestamps_ = enabled;
    epoch_ms_base_ = epoch_ms_base;
}

void EventBus::dispatch(const Event& event) {
    std::vector<Registration> snapshot;
    {
        std::lock_guard<std::mutex> lock(mutex_);
        snapshot = registrations_;
    }
    for (const Registration& reg : snapshot) {
        try {
            if (reg.sink) {
                reg.sink->on_event(event);
            } else if (reg.callback) {
                reg.callback(event);
            }
        } catch (...) {
            // Listener failures never break the training pipeline.
        }
    }
}

uint64_t EventBus::emit(Event event) {
    std::vector<Registration> snapshot;
    {
        std::lock_guard<std::mutex> lock(mutex_);
        event.seq = seq_++;
        if (event.type.empty()) event.type = event_type_name(event.kind);
        if (deterministic_timestamps_) {
            event.timestamp_ms = epoch_ms_base_ + event.seq;
        } else if (wall_clock_ms_) {
            event.timestamp_ms = wall_clock_ms_();
        } else if (event.timestamp_ms == 0) {
            event.timestamp_ms = system_wall_ms();
        }
        if (history_limit_ > 0) {
            history_.push_back(event);
            if (history_.size() > history_limit_) {
                history_.erase(history_.begin());
            }
        }
        snapshot = registrations_;
    }
    for (const Registration& reg : snapshot) {
        try {
            if (reg.sink) {
                reg.sink->on_event(event);
            } else if (reg.callback) {
                reg.callback(event);
            }
        } catch (...) {
            // Listener failures never break the training pipeline.
        }
    }
    return event.seq;
}

uint64_t EventBus::emit_metric(const std::string& run_id,
                               const std::string& metric_name, double value,
                               uint64_t step, uint64_t epoch,
                               const std::string& split, const std::string& stage,
                               const std::map<std::string, double>& extra) {
    Event ev;
    ev.kind = EventKind::Metric;
    ev.type = "train.metric";
    ev.run_id = run_id;
    ev.metric = metric_name;
    ev.value = value;
    ev.has_value = true;
    ev.step = step;
    ev.epoch = epoch;
    ev.split = split;
    ev.stage = stage;
    ev.numbers = extra;
    return emit(std::move(ev));
}

uint64_t EventBus::emit_status(const std::string& run_id, const std::string& status,
                               const std::string& stage, const std::string& message,
                               double progress) {
    Event ev;
    ev.kind = EventKind::Status;
    ev.type = "train.status";
    ev.run_id = run_id;
    ev.status = status;
    ev.stage = stage;
    ev.message = message;
    if (progress >= 0.0) {
        ev.has_value = true;
        ev.value = progress;
    }
    return emit(std::move(ev));
}

uint64_t EventBus::emit_log(const std::string& run_id, const std::string& level,
                            const std::string& message, uint64_t step,
                            uint64_t epoch, const std::string& stage) {
    Event ev;
    ev.kind = EventKind::Log;
    ev.type = "train.log";
    ev.run_id = run_id;
    ev.level = level;
    ev.message = message;
    ev.step = step;
    ev.epoch = epoch;
    ev.stage = stage;
    return emit(std::move(ev));
}

uint64_t EventBus::emit_checkpoint(const std::string& run_id, const std::string& id,
                                   const std::string& path, uint64_t step,
                                   uint64_t epoch, const std::string& kind,
                                   const std::map<std::string, std::string>& extra,
                                   bool has_loss, double train_loss) {
    Event ev;
    ev.kind = EventKind::Checkpoint;
    ev.type = "train.checkpoint";
    ev.run_id = run_id;
    ev.checkpoint_id = id;
    ev.path = path;
    ev.step = step;
    ev.epoch = epoch;
    ev.checkpoint_kind = kind;
    ev.strings = extra;
    if (has_loss) ev.numbers["train_loss"] = train_loss;
    return emit(std::move(ev));
}

}  // namespace qwan::train::pipeline
