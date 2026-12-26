#pragma once

// Deterministic composite quality scoring for reasoning traces:
//   length       - saturating coverage of a target content size
//   success      - outcome/reward and failed-event signal
//   consistency  - validation + replay consistency
//   novelty      - distance from optional reference corpus (or internal)
//   redundancy   - unique/non-duplicated event content ratio (higher = better)
//
// Components are clamped to [0,1] and combined with configurable weights.
// Scoring never mutates canonical trace bytes; applying the score to a trace
// extension is explicit and reseals the trace (changing its content ID).

#include <cstddef>
#include <string>
#include <vector>

#include "common.hpp"
#include "json.hpp"
#include "replay.hpp"
#include "similarity.hpp"
#include "trace.hpp"

namespace qwan {
namespace reasoning {
namespace cache {

struct QualityWeights {
    double length = 0.15;
    double success = 0.25;
    double consistency = 0.20;
    double novelty = 0.20;
    double redundancy = 0.20;
};

struct QualityOptions {
    QualityWeights weights;
    SimilarityConfig similarity;
    std::size_t target_length_bytes = 4096;
    ValidationOptions validation;
    ReplayOptions replay;
    bool evaluate_consistency_replay = true;
    bool clamp = true;
    BudgetLimits budget;
};

struct QualityComponents {
    double length = 0.0;
    double success = 0.0;
    double consistency = 0.0;
    double novelty = 0.0;
    double redundancy = 0.0;
};

struct QualityReport {
    std::string trace_id;
    double score = 0.0;
    QualityComponents components;
    std::size_t event_count = 0;
    std::size_t content_bytes = 0;
    std::size_t duplicate_events = 0;
    double max_reference_similarity = 0.0;
    double replay_failed_ratio = 0.0;
    bool valid = true;
    bool replay_ok = true;
    std::string explanation;

    Json to_json() const;
    std::string to_json_string(bool pretty = true) const;
};

// Evaluates quality. `references` is an optional corpus used for novelty.
QualityReport evaluate_quality(
    const Trace& trace,
    const std::vector<Trace>& references = {},
    const QualityOptions& options = QualityOptions(),
    Accounting* accounting = nullptr, BudgetTracker* budget = nullptr);

// Convenience overload using an index of reference fingerprints.
QualityReport evaluate_quality_with_index(
    const Trace& trace, const SimilarityIndex* reference_index,
    const QualityOptions& options = QualityOptions(),
    Accounting* accounting = nullptr, BudgetTracker* budget = nullptr);

std::string quality_components_to_json(const QualityComponents& components,
                                       bool pretty = false);

// Stores score and component vector as informational extensions and reseals.
// The caller must accept the resulting ID change.
Trace apply_quality_to_trace(Trace trace, const QualityReport& report);

}  // namespace cache
}  // namespace reasoning
}  // namespace qwan
