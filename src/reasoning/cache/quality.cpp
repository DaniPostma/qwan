#include "quality.hpp"

#include <algorithm>
#include <cmath>
#include <set>

#include "hash.hpp"

namespace qwan {
namespace reasoning {
namespace cache {

namespace {

double clamp01(double v) {
    if (!std::isfinite(v)) return 0.0;
    if (v < 0.0) return 0.0;
    if (v > 1.0) return 1.0;
    return v;
}

std::string content_digest(const TraceEvent& event) {
    std::string material;
    material.reserve(event.content.size() + event.name.size() + 32);
    material.append(canonicalize_event_kind(event.kind));
    material.push_back('\x1f');
    material.append(event.name);
    material.push_back('\x1f');
    material.append(normalize_whitespace(lower_ascii(event.content)));
    return sha256_hex(material);
}

}  // namespace

std::string quality_components_to_json(const QualityComponents& components,
                                       bool pretty) {
    Json out = Json::object();
    out.set("length", Json::number(round_to(components.length, 6)));
    out.set("success", Json::number(round_to(components.success, 6)));
    out.set("consistency", Json::number(round_to(components.consistency, 6)));
    out.set("novelty", Json::number(round_to(components.novelty, 6)));
    out.set("redundancy", Json::number(round_to(components.redundancy, 6)));
    return out.dump(pretty ? 2 : -1);
}

Json QualityReport::to_json() const {
    Json out = Json::object();
    out.set("schema", Json::string("qwan.reasoning.quality/1"));
    out.set("trace_id", Json::string(trace_id));
    out.set("score", Json::number(round_to(score, 6)));
    Json components_json = Json::object();
    components_json.set("length", Json::number(round_to(components.length, 6)));
    components_json.set("success", Json::number(round_to(components.success, 6)));
    components_json.set("consistency",
                        Json::number(round_to(components.consistency, 6)));
    components_json.set("novelty", Json::number(round_to(components.novelty, 6)));
    components_json.set("redundancy",
                        Json::number(round_to(components.redundancy, 6)));
    out.set("components", std::move(components_json));
    out.set("event_count", Json::uinteger(event_count));
    out.set("content_bytes", Json::uinteger(content_bytes));
    out.set("duplicate_events", Json::uinteger(duplicate_events));
    out.set("max_reference_similarity",
            Json::number(round_to(max_reference_similarity, 6)));
    out.set("replay_failed_ratio", Json::number(round_to(replay_failed_ratio, 6)));
    out.set("valid", Json::boolean(valid));
    out.set("replay_ok", Json::boolean(replay_ok));
    out.set("explanation", Json::string(explanation));
    return out;
}

std::string QualityReport::to_json_string(bool pretty) const {
    return to_json().dump(pretty ? 2 : -1);
}

QualityReport evaluate_quality(const Trace& trace,
                               const std::vector<Trace>& references,
                               const QualityOptions& options,
                               Accounting* accounting,
                               BudgetTracker* budget) {
    SimilarityConfig config = options.similarity;
    SimilarityIndex index(config);
    for (const auto& reference : references) {
        if (reference.id == trace.id && !reference.id.empty()) continue;
        index.add(build_fingerprint(reference, config));
    }
    return evaluate_quality_with_index(trace, &index, options, accounting, budget);
}

QualityReport evaluate_quality_with_index(const Trace& trace,
                                          const SimilarityIndex* reference_index,
                                          const QualityOptions& options,
                                          Accounting* accounting,
                                          BudgetTracker* budget) {
    QualityReport report;
    report.trace_id = trace.id;
    report.event_count = trace.events.size();
    report.content_bytes = trace_content_bytes(trace);

    BudgetTracker local_budget(options.budget);
    BudgetTracker& tracker = budget != nullptr ? *budget : local_budget;
    if (budget == nullptr && options.budget.enabled) tracker.limits = options.budget;
    if (!tracker.consume_bytes(report.content_bytes)) {
        if (accounting != nullptr) ++accounting->budget_rejections;
        report.explanation = "quality evaluation skipped: byte budget exceeded";
        if (accounting != nullptr) ++accounting->quality_evaluations;
        return report;
    }

    // Length: saturating logarithmic coverage of the target content size.
    const double target = static_cast<double>(
        options.target_length_bytes == 0 ? 1 : options.target_length_bytes);
    const double ratio = static_cast<double>(report.content_bytes) / target;
    report.components.length =
        clamp01(std::log1p(ratio) / std::log1p(4.0));

    // Success: metadata outcome + reward + failed event ratio.
    double reward_norm = 0.0;
    if (std::isfinite(trace.metadata.reward)) {
        reward_norm = clamp01(trace.metadata.reward);
    }
    std::size_t failed_events = 0;
    for (const auto& event : trace.events) {
        if (!event.ok) ++failed_events;
    }
    const double failed_ratio =
        trace.events.empty()
            ? 0.0
            : static_cast<double>(failed_events) /
                  static_cast<double>(trace.events.size());
    report.components.success =
        clamp01((trace.metadata.success ? 0.7 : 0.0) + 0.3 * reward_norm -
                0.2 * failed_ratio);

    // Consistency: validation + replay.
    ValidationOptions validation = options.validation;
    validation.check_secrets = false;
    const ValidationReport validation_report = validate_trace(trace, validation);
    report.valid = validation_report.valid;
    double consistency = report.valid ? 0.4 : 0.0;
    consistency += 0.3 * (1.0 - failed_ratio);
    if (options.evaluate_consistency_replay) {
        ReplayOptions replay_options = options.replay;
        replay_options.verify_sequence = false;
        replay_options.require_ok = false;
        replay_options.require_tool_pairing = false;
        const ReplayResult replay = replay_trace(trace, replay_options, &tracker);
        report.replay_ok = replay.ok;
        const double step_ratio =
            replay.replayed_steps == 0
                ? 1.0
                : 1.0 - static_cast<double>(replay.failed_steps) /
                            static_cast<double>(replay.replayed_steps);
        report.replay_failed_ratio =
            replay.replayed_steps == 0
                ? 0.0
                : static_cast<double>(replay.failed_steps) /
                      static_cast<double>(replay.replayed_steps);
        consistency += 0.3 * clamp01(step_ratio);
    } else {
        consistency += 0.3;
    }
    report.components.consistency = clamp01(consistency);

    // Novelty: 1 - max similarity against references, or token diversity.
    if (reference_index != nullptr && reference_index->size() > 0) {
        SimilarityQueryOptions query_options;
        query_options.top_k = 1;
        query_options.exclude_self = true;
        query_options.include_exact_content = true;
        const TraceFingerprint fp = build_fingerprint(trace, reference_index->config());
        const auto matches =
            reference_index->find_similar(fp, query_options, accounting, &tracker);
        if (!matches.empty()) {
            report.max_reference_similarity = clamp01(matches.front().score);
        }
        report.components.novelty = clamp01(1.0 - report.max_reference_similarity);
    } else {
        const auto tokens = tokenize(trace_semantic_text(trace));
        if (tokens.empty()) {
            report.components.novelty = 0.0;
        } else {
            std::set<std::string> unique(tokens.begin(), tokens.end());
            report.components.novelty =
                clamp01(static_cast<double>(unique.size()) /
                        static_cast<double>(tokens.size()));
        }
    }

    // Redundancy (component is "non-redundancy": higher is better).
    std::set<std::string> seen;
    std::size_t duplicates = 0;
    for (const auto& event : trace.events) {
        const std::string digest = content_digest(event);
        if (!seen.insert(digest).second) ++duplicates;
    }
    report.duplicate_events = duplicates;
    report.components.redundancy =
        trace.events.empty()
            ? 0.0
            : clamp01(1.0 - static_cast<double>(duplicates) /
                                static_cast<double>(trace.events.size()));

    const QualityWeights& w = options.weights;
    const double weight_sum = w.length + w.success + w.consistency + w.novelty +
                              w.redundancy;
    double score = 0.0;
    if (weight_sum > 0.0) {
        score = (w.length * report.components.length +
                 w.success * report.components.success +
                 w.consistency * report.components.consistency +
                 w.novelty * report.components.novelty +
                 w.redundancy * report.components.redundancy) /
                weight_sum;
    }
    report.score = options.clamp ? clamp01(score)
                                 : (std::isfinite(score) ? score : 0.0);
    report.explanation =
        "weighted composite of length/success/consistency/novelty/redundancy";
    if (accounting != nullptr) {
        ++accounting->quality_evaluations;
        accounting->events_in += trace.events.size();
        accounting->bytes_in += report.content_bytes;
    }
    return report;
}

Trace apply_quality_to_trace(Trace trace, const QualityReport& report) {
    trace.extensions["qwan.quality.score"] =
        std::to_string(round_to(report.score, 6));
    trace.extensions["qwan.quality.components"] =
        quality_components_to_json(report.components, false);
    seal_trace(trace);
    return trace;
}

}  // namespace cache
}  // namespace reasoning
}  // namespace qwan
