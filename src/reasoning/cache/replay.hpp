#pragma once

// Deterministic replay, validation and sanitization orchestration for
// reasoning traces. Replay is a pure state machine: it walks events in order,
// hashes each accepted step into a rolling SHA-256 state digest, validates
// sequence/kind/tool pairing and records accounting. It performs no model
// inference or external I/O.

#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

#include "common.hpp"
#include "json.hpp"
#include "trace.hpp"

namespace qwan {
namespace reasoning {
namespace cache {

struct ReplayOptions {
    bool verify_sequence = true;
    bool require_ok = true;
    bool stop_on_error = false;
    bool require_tool_pairing = false;
    bool include_attributes = true;
    bool stop_on_user = false;
    std::size_t max_steps = 0;  // 0 = unlimited (subject to budget)
    BudgetLimits budget;
};

struct ReplayStep {
    std::size_t index = 0;
    std::uint64_t seq = 0;
    std::string kind;
    std::string name;
    bool ok = true;
    bool matched_tool_call = false;
    std::uint64_t content_bytes = 0;
    std::string state_hash;
    std::string note;
    Json to_json() const;
};

struct ReplayResult {
    bool ok = true;
    std::size_t input_events = 0;
    std::size_t replayed_steps = 0;
    std::size_t failed_steps = 0;
    std::uint64_t input_bytes = 0;
    std::string start_hash;
    std::string final_hash;
    std::vector<std::string> errors;
    std::vector<ReplayStep> steps;

    Json to_json() const;
    std::string to_json_string(bool pretty = true) const;
};

struct ConsistencyReport {
    double score = 0.0;
    std::size_t source_events = 0;
    std::size_t target_events = 0;
    std::size_t matched_events = 0;
    std::size_t missing_from_target = 0;
    std::size_t introduced_by_target = 0;
    bool order_preserved = true;
    Json to_json() const;
    std::string to_json_string(bool pretty = true) const;
};

// Replays a trace. `budget` is an optional caller-owned tracker; when null a
// local tracker configured from ReplayOptions::budget is used.
ReplayResult replay_trace(const Trace& trace,
                          const ReplayOptions& options = ReplayOptions(),
                          BudgetTracker* budget = nullptr,
                          Accounting* accounting = nullptr);

// Validates via replay: sequence/order/required-ok and optional tool pairing.
bool validate_replay(const Trace& trace,
                     const ReplayOptions& options = ReplayOptions(),
                     ReplayResult* result = nullptr,
                     std::string* error = nullptr);

// Sanitize, seal, validate and replay in one call. Returns false if the
// sanitized trace still fails validation or replay.
bool sanitize_validate_replay(Trace trace, const SanitizeOptions& sanitize,
                              const ValidationOptions& validation,
                              const ReplayOptions& replay,
                              Trace& out, SanitizeStats* sanitize_stats = nullptr,
                              ReplayResult* replay_result = nullptr,
                              std::string* error = nullptr,
                              BudgetTracker* budget = nullptr,
                              Accounting* accounting = nullptr);

// Extractive/distilled traces need not contain every source event. This
// checks that every event of `target` is grounded in `source` in source order
// and computes an F1-style consistency score plus order preservation.
ConsistencyReport evaluate_consistency(const Trace& source,
                                       const Trace& target);

// Deterministic state fingerprint of a trace event list (no metadata).
std::string replay_state_hash(const Trace& trace,
                              const ReplayOptions& options = ReplayOptions());

}  // namespace cache
}  // namespace reasoning
}  // namespace qwan
