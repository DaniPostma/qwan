#pragma once

// Deterministic long-to-short extractive trace distillation. Selects a subset
// of source events (never synthesizes model output), preserving structural
// anchors (system, initial/final user, final answer, errors, paired tool
// calls/results) under event and byte budgets. Produces a derived trace whose
// parent_id is the source trace and records distillation metadata/extensions.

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

struct DistillOptions {
    std::string method = "extractive-v1";
    std::size_t max_events = 32;
    std::size_t max_content_bytes = 16384;  // 0 = unlimited
    double target_ratio = 0.35;             // 0 disables ratio-derived cap
    bool keep_system = true;
    bool keep_user_anchors = true;
    bool keep_final = true;
    bool keep_errors = true;
    bool keep_tool_pairs = true;
    bool deduplicate = true;
    bool normalize_text = true;
    bool include_summary_event = false;
    bool reseal = true;
    BudgetLimits budget;
};

struct DistillReport {
    bool ok = true;
    std::string source_id;
    std::string distilled_id;
    std::string method;
    std::size_t input_events = 0;
    std::size_t output_events = 0;
    std::uint64_t input_bytes = 0;
    std::uint64_t output_bytes = 0;
    std::size_t dropped_duplicates = 0;
    std::size_t dropped_budget = 0;
    std::size_t kept_protected = 0;
    std::vector<std::size_t> kept_source_indices;
    std::string summary;
    std::vector<std::string> errors;

    Json to_json() const;
    std::string to_json_string(bool pretty = true) const;
};

// Extractive distillation returning a derived Trace. The returned trace has
// its ID recomputed (content-addressed) unless options.reseal is false.
Trace distill_trace(const Trace& source,
                    const DistillOptions& options = DistillOptions(),
                    DistillReport* report = nullptr,
                    BudgetTracker* budget = nullptr,
                    Accounting* accounting = nullptr);

// Reports a deterministic human-readable extractive summary string for a
// source trace and selection (used in extensions/metadata).
std::string build_distill_summary(const Trace& source,
                                  const std::vector<std::size_t>& kept_indices,
                                  const DistillOptions& options);

// Extractive compression ratio in [0,1] (output bytes / input bytes).
double distill_compression_ratio(std::uint64_t input_bytes,
                                 std::uint64_t output_bytes) noexcept;

}  // namespace cache
}  // namespace reasoning
}  // namespace qwan
