#include "replay.hpp"

#include <algorithm>
#include <cmath>
#include <set>
#include <utility>

#include "hash.hpp"

namespace qwan {
namespace reasoning {
namespace cache {

namespace {

std::string hash_step(const std::string& previous, const TraceEvent& event,
                      std::size_t index, bool include_attributes) {
    std::string material;
    material.reserve(previous.size() + event.content.size() + 128);
    material.append(previous);
    material.push_back('\n');
    material.append(std::to_string(index));
    material.push_back('|');
    material.append(std::to_string(event.seq));
    material.push_back('|');
    material.append(canonicalize_event_kind(event.kind));
    material.push_back('|');
    material.append(event.name);
    material.push_back('|');
    material.append(event.ok ? "1" : "0");
    material.push_back('|');
    material.append(event.content);
    if (include_attributes) {
        for (const auto& attr : event.attributes) {
            material.push_back('\x1f');
            material.append(attr.first);
            material.push_back('=');
            material.append(attr.second);
        }
    }
    return sha256_hex(material);
}

std::string event_grounding_key(const TraceEvent& event) {
    std::string key = canonicalize_event_kind(event.kind);
    key.push_back('\x1f');
    key.append(normalize_whitespace(lower_ascii(event.content)));
    key.push_back('\x1f');
    key.append(normalize_whitespace(lower_ascii(event.name)));
    return key;
}

bool content_grounds(const TraceEvent& source, const TraceEvent& target) {
    const std::string source_kind = canonicalize_event_kind(source.kind);
    const std::string target_kind = canonicalize_event_kind(target.kind);
    if (source_kind != target_kind) return false;
    const std::string source_content =
        normalize_whitespace(lower_ascii(source.content));
    const std::string target_content =
        normalize_whitespace(lower_ascii(target.content));
    if (target_content.empty()) {
        return target.name.empty() || lower_ascii(source.name) == lower_ascii(target.name);
    }
    if (source_content == target_content) return true;
    if (source_content.find(target_content) != std::string::npos) return true;
    // Summary lines may combine content with a prefix such as a step label.
    if (!target.name.empty() &&
        source_content.find(normalize_whitespace(lower_ascii(target.name))) !=
            std::string::npos) {
        return true;
    }
    return false;
}

}  // namespace

Json ReplayStep::to_json() const {
    Json out = Json::object();
    out.set("index", Json::uinteger(index));
    out.set("seq", Json::uinteger(seq));
    out.set("kind", Json::string(kind));
    out.set("name", Json::string(name));
    out.set("ok", Json::boolean(ok));
    out.set("matched_tool_call", Json::boolean(matched_tool_call));
    out.set("content_bytes", Json::uinteger(content_bytes));
    out.set("state_hash", Json::string(state_hash));
    out.set("note", Json::string(note));
    return out;
}

Json ReplayResult::to_json() const {
    Json out = Json::object();
    out.set("schema", Json::string("qwan.reasoning.replay/1"));
    out.set("ok", Json::boolean(ok));
    out.set("input_events", Json::uinteger(input_events));
    out.set("replayed_steps", Json::uinteger(replayed_steps));
    out.set("failed_steps", Json::uinteger(failed_steps));
    out.set("input_bytes", Json::uinteger(input_bytes));
    out.set("start_hash", Json::string(start_hash));
    out.set("final_hash", Json::string(final_hash));
    Json error_list = Json::array();
    for (const auto& error : errors) error_list.push_back(Json::string(error));
    out.set("errors", std::move(error_list));
    Json step_list = Json::array();
    for (const auto& step : steps) step_list.push_back(step.to_json());
    out.set("steps", std::move(step_list));
    return out;
}

std::string ReplayResult::to_json_string(bool pretty) const {
    return to_json().dump(pretty ? 2 : -1);
}

Json ConsistencyReport::to_json() const {
    Json out = Json::object();
    out.set("schema", Json::string("qwan.reasoning.consistency/1"));
    out.set("score", Json::number(score));
    out.set("source_events", Json::uinteger(source_events));
    out.set("target_events", Json::uinteger(target_events));
    out.set("matched_events", Json::uinteger(matched_events));
    out.set("missing_from_target", Json::uinteger(missing_from_target));
    out.set("introduced_by_target", Json::uinteger(introduced_by_target));
    out.set("order_preserved", Json::boolean(order_preserved));
    return out;
}

std::string ConsistencyReport::to_json_string(bool pretty) const {
    return to_json().dump(pretty ? 2 : -1);
}

ReplayResult replay_trace(const Trace& trace, const ReplayOptions& options,
                          BudgetTracker* budget, Accounting* accounting) {
    ReplayResult result;
    result.input_events = trace.events.size();
    result.input_bytes = trace_content_bytes(trace);

    BudgetTracker local_budget(options.budget);
    BudgetTracker& tracker = budget != nullptr ? *budget : local_budget;
    if (options.budget.enabled && budget == nullptr) {
        tracker.limits = options.budget;
    }

    if (!tracker.consume_bytes(result.input_bytes)) {
        if (accounting != nullptr) ++accounting->budget_rejections;
        result.ok = false;
        result.errors.push_back("replay byte budget exceeded");
    }
    if (!tracker.consume_events(result.input_events)) {
        if (accounting != nullptr) ++accounting->budget_rejections;
        result.ok = false;
        result.errors.push_back("replay event budget exceeded");
    }

    result.start_hash = sha256_hex("qwan.replay.start/1");
    std::string state = result.start_hash;
    if (accounting != nullptr) {
        accounting->traces_read += 1;
        accounting->events_in += result.input_events;
        accounting->bytes_in += result.input_bytes;
    }

    std::vector<std::string> open_tool_calls;
    std::uint64_t expected_seq = 0;

    const std::size_t limit = options.max_steps == 0
                                  ? trace.events.size()
                                  : std::min(options.max_steps, trace.events.size());
    for (std::size_t i = 0; i < limit; ++i) {
        if (!tracker.consume_replay_steps(1)) {
            if (accounting != nullptr) ++accounting->budget_rejections;
            result.ok = false;
            result.errors.push_back("replay step budget exceeded at event " +
                                    std::to_string(i));
            break;
        }
        const TraceEvent& event = trace.events[i];
        ReplayStep step;
        step.index = i;
        step.seq = event.seq;
        step.kind = canonicalize_event_kind(event.kind);
        step.name = event.name;
        step.ok = event.ok;
        step.content_bytes = event.content.size();
        bool step_ok = true;

        if (options.verify_sequence) {
            if (expected_seq > 0 && event.seq != expected_seq) {
                // Sequence gaps are flagged but replay remains deterministic;
                // raw traces without explicit seq start at whatever value they
                // carry.
                step.note = "sequence discontinuity";
                step_ok = false;
                result.errors.push_back("event " + std::to_string(i) +
                                        " seq " + std::to_string(event.seq) +
                                        " expected " + std::to_string(expected_seq));
            }
            expected_seq = event.seq + 1;
        }
        const TraceEventKind kind = static_cast<TraceEventKind>(event_kind_code(step.kind));
        if (kind == TraceEventKind::ToolCall) {
            open_tool_calls.push_back(event.name);
        } else if (kind == TraceEventKind::ToolResult) {
            if (!open_tool_calls.empty() &&
                (event.name.empty() || open_tool_calls.back() == event.name ||
                 open_tool_calls.back().empty())) {
                open_tool_calls.pop_back();
                step.matched_tool_call = true;
            } else if (options.require_tool_pairing) {
                step_ok = false;
                result.errors.push_back("unmatched tool_result at event " +
                                        std::to_string(i));
            }
        }
        if (options.require_ok && !event.ok) {
            step_ok = false;
            result.errors.push_back("event " + std::to_string(i) +
                                    " marked not ok");
        }

        state = hash_step(state, event, i, options.include_attributes);
        step.state_hash = state;
        if (!step_ok) {
            ++result.failed_steps;
            result.ok = false;
        }
        result.steps.push_back(std::move(step));
        ++result.replayed_steps;
        if (!step_ok && options.stop_on_error) break;
        if (options.stop_on_user && kind == TraceEventKind::User) break;
    }

    if (options.require_tool_pairing && !open_tool_calls.empty()) {
        result.ok = false;
        result.errors.push_back("unclosed tool_call(s): " +
                                std::to_string(open_tool_calls.size()));
    }
    if (limit < trace.events.size() && result.ok) {
        result.ok = false;
        result.errors.push_back("replay stopped at max_steps before end of trace");
    }

    result.final_hash = state;
    if (accounting != nullptr) {
        accounting->replay_steps += result.replayed_steps;
        accounting->events_out += result.replayed_steps;
        accounting->bytes_out += result.input_bytes;
    }
    return result;
}

bool validate_replay(const Trace& trace, const ReplayOptions& options,
                     ReplayResult* result, std::string* error) {
    ReplayResult local = replay_trace(trace, options);
    const bool ok = local.ok;
    if (result != nullptr) *result = local;
    if (!ok && error != nullptr) {
        *error = local.errors.empty() ? "replay validation failed"
                                      : local.errors.front();
    }
    return ok;
}

bool sanitize_validate_replay(Trace trace, const SanitizeOptions& sanitize,
                              const ValidationOptions& validation,
                              const ReplayOptions& replay, Trace& out,
                              SanitizeStats* sanitize_stats,
                              ReplayResult* replay_result, std::string* error,
                              BudgetTracker* budget, Accounting* accounting) {
    SanitizeStats stats;
    trace = sanitize_and_seal_trace(std::move(trace), sanitize, &stats);
    if (sanitize_stats != nullptr) *sanitize_stats = stats;
    const ValidationReport report = validate_trace(trace, validation);
    if (!report.valid) {
        if (error != nullptr) {
            *error = report.issues.empty() ? "invalid trace"
                                           : report.issues.front().code + ": " +
                                                 report.issues.front().message;
        }
        return false;
    }
    ReplayResult replay_local =
        replay_trace(trace, replay, budget, accounting);
    if (replay_result != nullptr) *replay_result = replay_local;
    if (!replay_local.ok) {
        if (error != nullptr) {
            *error = replay_local.errors.empty() ? "replay failed"
                                                 : replay_local.errors.front();
        }
        return false;
    }
    out = std::move(trace);
    return true;
}

ConsistencyReport evaluate_consistency(const Trace& source,
                                       const Trace& target) {
    ConsistencyReport report;
    report.source_events = source.events.size();
    report.target_events = target.events.size();
    if (target.events.empty()) {
        report.score = 0.0;
        report.missing_from_target = source.events.size();
        return report;
    }
    std::size_t search_start = 0;
    std::size_t last_source_index = 0;
    bool have_last = false;
    for (const auto& target_event : target.events) {
        bool matched = false;
        for (std::size_t i = search_start; i < source.events.size(); ++i) {
            if (content_grounds(source.events[i], target_event)) {
                matched = true;
                search_start = i + 1;
                if (have_last && i < last_source_index) report.order_preserved = false;
                last_source_index = i;
                have_last = true;
                break;
            }
        }
        if (!matched) {
            // Check whether it exists before the cursor (order violation).
            for (std::size_t i = 0; i < search_start; ++i) {
                if (content_grounds(source.events[i], target_event)) {
                    matched = true;
                    report.order_preserved = false;
                    break;
                }
            }
        }
        if (matched) {
            ++report.matched_events;
        } else {
            ++report.introduced_by_target;
        }
    }
    report.missing_from_target =
        source.events.size() >= report.matched_events
            ? source.events.size() - report.matched_events
            : 0;
    const double precision = static_cast<double>(report.matched_events) /
                             static_cast<double>(target.events.size());
    const double recall = source.events.empty()
                              ? (target.events.empty() ? 1.0 : 0.0)
                              : static_cast<double>(report.matched_events) /
                                    static_cast<double>(source.events.size());
    const double f1 = (precision + recall) == 0.0
                          ? 0.0
                          : 2.0 * precision * recall / (precision + recall);
    report.score = round_to(f1 * (report.order_preserved ? 1.0 : 0.8), 6);
    return report;
}

std::string replay_state_hash(const Trace& trace, const ReplayOptions& options) {
    return replay_trace(trace, options).final_hash;
}

}  // namespace cache
}  // namespace reasoning
}  // namespace qwan
