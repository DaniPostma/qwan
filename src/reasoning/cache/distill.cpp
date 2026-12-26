#include "distill.hpp"

#include <algorithm>
#include <cmath>
#include <map>
#include <set>

#include "hash.hpp"

namespace qwan {
namespace reasoning {
namespace cache {

namespace {

int kind_priority(const std::string& kind) {
    const TraceEventKind k = static_cast<TraceEventKind>(event_kind_code(kind));
    switch (k) {
        case TraceEventKind::System: return 100;
        case TraceEventKind::User: return 95;
        case TraceEventKind::Final: return 94;
        case TraceEventKind::Error: return 90;
        case TraceEventKind::Assistant: return 60;
        case TraceEventKind::ToolCall: return 55;
        case TraceEventKind::ToolResult: return 50;
        case TraceEventKind::Reasoning: return 45;
        case TraceEventKind::Observation: return 35;
        default: return 30;
    }
}

std::string event_dedup_key(const TraceEvent& event) {
    std::string key = canonicalize_event_kind(event.kind);
    key.push_back('\x1f');
    key.append(normalize_whitespace(lower_ascii(event.content)));
    return key;
}

std::string summary_for(const Trace& source,
                        const std::vector<std::size_t>& kept_indices,
                        const DistillOptions& options) {
    std::map<std::string, std::size_t> counts;
    std::uint64_t kept_bytes = 0;
    for (std::size_t idx : kept_indices) {
        if (idx >= source.events.size()) continue;
        ++counts[canonicalize_event_kind(source.events[idx].kind)];
        kept_bytes += source.events[idx].content.size();
    }
    const std::uint64_t input_bytes = trace_content_bytes(source);
    std::string out = "method=" + options.method +
                      " kept=" + std::to_string(kept_indices.size()) + "/" +
                      std::to_string(source.events.size()) +
                      " bytes=" + std::to_string(kept_bytes) + "/" +
                      std::to_string(input_bytes);
    for (const auto& entry : counts) {
        out.append(" ");
        out.append(entry.first);
        out.push_back('=');
        out.append(std::to_string(entry.second));
    }
    return out;
}

}  // namespace

std::string build_distill_summary(const Trace& source,
                                  const std::vector<std::size_t>& kept_indices,
                                  const DistillOptions& options) {
    return summary_for(source, kept_indices, options);
}

double distill_compression_ratio(std::uint64_t input_bytes,
                                 std::uint64_t output_bytes) noexcept {
    if (input_bytes == 0) return 0.0;
    double ratio = static_cast<double>(output_bytes) /
                   static_cast<double>(input_bytes);
    if (ratio < 0.0) ratio = 0.0;
    if (ratio > 1.0) ratio = 1.0;
    return ratio;
}

Json DistillReport::to_json() const {
    Json out = Json::object();
    out.set("schema", Json::string("qwan.reasoning.distill/1"));
    out.set("ok", Json::boolean(ok));
    out.set("source_id", Json::string(source_id));
    out.set("distilled_id", Json::string(distilled_id));
    out.set("method", Json::string(method));
    out.set("input_events", Json::uinteger(input_events));
    out.set("output_events", Json::uinteger(output_events));
    out.set("input_bytes", Json::uinteger(input_bytes));
    out.set("output_bytes", Json::uinteger(output_bytes));
    out.set("dropped_duplicates", Json::uinteger(dropped_duplicates));
    out.set("dropped_budget", Json::uinteger(dropped_budget));
    out.set("kept_protected", Json::uinteger(kept_protected));
    out.set("compression_ratio",
            Json::number(round_to(distill_compression_ratio(input_bytes, output_bytes), 6)));
    out.set("summary", Json::string(summary));
    Json indices = Json::array();
    for (std::size_t idx : kept_source_indices) indices.push_back(Json::uinteger(idx));
    out.set("kept_source_indices", std::move(indices));
    Json error_list = Json::array();
    for (const auto& error : errors) error_list.push_back(Json::string(error));
    out.set("errors", std::move(error_list));
    return out;
}

std::string DistillReport::to_json_string(bool pretty) const {
    return to_json().dump(pretty ? 2 : -1);
}

Trace distill_trace(const Trace& source, const DistillOptions& options,
                    DistillReport* report_out, BudgetTracker* budget,
                    Accounting* accounting) {
    DistillReport report;
    report.source_id = source.id;
    report.method = options.method;
    report.input_events = source.events.size();
    report.input_bytes = trace_content_bytes(source);

    BudgetTracker local_budget(options.budget);
    BudgetTracker& tracker = budget != nullptr ? *budget : local_budget;
    if (budget == nullptr && options.budget.enabled) tracker.limits = options.budget;

    if (!tracker.consume_bytes(report.input_bytes)) {
        report.ok = false;
        report.errors.push_back("distill byte budget exceeded");
        if (accounting != nullptr) ++accounting->budget_rejections;
    }
    if (!tracker.consume_events(report.input_events)) {
        report.ok = false;
        report.errors.push_back("distill event budget exceeded");
        if (accounting != nullptr) ++accounting->budget_rejections;
    }
    if (!report.ok) {
        if (report_out != nullptr) *report_out = report;
        Trace fallback = source;
        if (options.reseal) seal_trace(fallback);
        return fallback;
    }

    const std::size_t n = source.events.size();
    std::vector<bool> protected_flag(n, false);
    std::vector<bool> selected(n, false);
    std::size_t first_user = n;
    std::size_t last_user = n;
    std::size_t last_final = n;
    for (std::size_t i = 0; i < n; ++i) {
        const TraceEventKind k =
            static_cast<TraceEventKind>(event_kind_code(source.events[i].kind));
        if (k == TraceEventKind::User) {
            if (first_user == n) first_user = i;
            last_user = i;
        }
        if (k == TraceEventKind::System && options.keep_system) {
            protected_flag[i] = true;
        }
        if (k == TraceEventKind::Error && options.keep_errors) {
            protected_flag[i] = true;
        }
        if (k == TraceEventKind::Final) last_final = i;
    }
    if (options.keep_user_anchors) {
        if (first_user < n) protected_flag[first_user] = true;
        if (last_user < n) protected_flag[last_user] = true;
    }
    if (options.keep_final) {
        if (last_final < n) protected_flag[last_final] = true;
        else if (n > 0) protected_flag[n - 1] = true;
    }
    if (n > 0) protected_flag[0] = true;

    std::size_t max_events = options.max_events;
    if (options.target_ratio > 0.0 && n > 0) {
        const double ratio_cap = std::ceil(static_cast<double>(n) *
                                           options.target_ratio);
        const std::size_t ratio_events =
            ratio_cap < 1.0 ? 1 : static_cast<std::size_t>(ratio_cap);
        if (max_events == 0 || ratio_events < max_events) {
            max_events = ratio_events;
        }
    }
    if (max_events == 0 && n > 0) max_events = 1;
    if (n == 0) max_events = 0;

    std::size_t selected_count = 0;
    std::size_t selected_bytes = 0;
    std::set<std::string> seen_content;
    auto try_select = [&](std::size_t idx, bool allow_exceed_budget) -> bool {
        if (idx >= n || selected[idx]) return false;
        const TraceEvent& event = source.events[idx];
        const std::size_t event_bytes = event.content.size();
        const bool over_events = max_events > 0 && selected_count >= max_events;
        const bool over_bytes =
            options.max_content_bytes > 0 &&
            selected_bytes + event_bytes > options.max_content_bytes;
        if (!allow_exceed_budget &&
            (over_events || ((over_events || over_bytes) && selected_count > 0))) {
            return false;
        }
        selected[idx] = true;
        ++selected_count;
        selected_bytes += event_bytes;
        return true;
    };

    // Protected anchors go first, subject to dedup for non-anchor events.
    for (std::size_t i = 0; i < n; ++i) {
        if (!protected_flag[i]) continue;
        if (options.deduplicate) {
            const std::string key = event_dedup_key(source.events[i]);
            if (!seen_content.insert(key).second) {
                ++report.dropped_duplicates;
                // Keep at least one user/final anchor even if content repeats.
                const TraceEventKind k = static_cast<TraceEventKind>(
                    event_kind_code(source.events[i].kind));
                if (k != TraceEventKind::User && k != TraceEventKind::Final) {
                    continue;
                }
            }
        }
        if (try_select(i, selected_count == 0)) {
            ++report.kept_protected;
        } else if (selected_count == 0) {
            // Always retain at least one event even under tight budgets.
            if (try_select(i, true)) ++report.kept_protected;
        } else {
            ++report.dropped_budget;
        }
    }

    if (selected_count == 0 && n > 0) {
        // Rank all events, select the single most important.
        std::size_t best = 0;
        for (std::size_t i = 1; i < n; ++i) {
            if (kind_priority(source.events[i].kind) >
                kind_priority(source.events[best].kind)) {
                best = i;
            }
        }
        if (try_select(best, true)) ++report.kept_protected;
    }

    // Remaining candidates ranked by importance then source order.
    std::vector<std::size_t> candidates;
    for (std::size_t i = 0; i < n; ++i) {
        if (!selected[i] && !protected_flag[i]) candidates.push_back(i);
    }
    std::stable_sort(candidates.begin(), candidates.end(),
                     [&](std::size_t a, std::size_t b) {
                         const int pa = kind_priority(source.events[a].kind);
                         const int pb = kind_priority(source.events[b].kind);
                         if (pa != pb) return pa > pb;
                         return a < b;
                     });
    for (std::size_t idx : candidates) {
        if (options.deduplicate) {
            const std::string key = event_dedup_key(source.events[idx]);
            if (!seen_content.insert(key).second) {
                ++report.dropped_duplicates;
                continue;
            }
        }
        if (try_select(idx, false)) {
            // selected
        } else {
            ++report.dropped_budget;
        }
    }

    // Keep paired tool calls/results together when one side was selected.
    if (options.keep_tool_pairs) {
        std::vector<std::size_t> extra;
        for (std::size_t i = 0; i < n; ++i) {
            if (!selected[i]) continue;
            const TraceEventKind k =
                static_cast<TraceEventKind>(event_kind_code(source.events[i].kind));
            if (k != TraceEventKind::ToolCall && k != TraceEventKind::ToolResult) {
                continue;
            }
            const std::string& wanted_name = source.events[i].name;
            for (std::size_t j = 0; j < n; ++j) {
                if (selected[j]) continue;
                const TraceEventKind kj = static_cast<TraceEventKind>(
                    event_kind_code(source.events[j].kind));
                if (wanted_name.empty() ||
                    source.events[j].name != wanted_name) {
                    continue;
                }
                if ((k == TraceEventKind::ToolCall &&
                     kj == TraceEventKind::ToolResult) ||
                    (k == TraceEventKind::ToolResult &&
                     kj == TraceEventKind::ToolCall)) {
                    extra.push_back(j);
                    break;
                }
            }
        }
        std::sort(extra.begin(), extra.end());
        extra.erase(std::unique(extra.begin(), extra.end()), extra.end());
        for (std::size_t idx : extra) {
            if (selected[idx]) continue;
            if (!try_select(idx, false)) ++report.dropped_budget;
        }
    }

    std::vector<std::size_t> kept_indices;
    for (std::size_t i = 0; i < n; ++i) {
        if (selected[i]) kept_indices.push_back(i);
    }

    Trace out;
    out.format_version = kTraceFormatVersion;
    out.parent_id = source.id;
    out.revision = 1;
    out.metadata = source.metadata;
    out.metadata.extra["distill.method"] = options.method;
    if (!source.id.empty()) out.metadata.extra["distill.source_id"] = source.id;
    out.events.reserve(kept_indices.size() + (options.include_summary_event ? 1 : 0));
    for (std::size_t out_idx = 0; out_idx < kept_indices.size(); ++out_idx) {
        TraceEvent event = source.events[kept_indices[out_idx]];
        event.seq = out_idx;
        if (options.normalize_text) {
            event.content = normalize_whitespace(event.content);
        }
        event.attributes["qwan.source_index"] =
            std::to_string(kept_indices[out_idx]);
        out.events.push_back(std::move(event));
    }
    report.summary = summary_for(source, kept_indices, options);
    if (options.include_summary_event) {
        TraceEvent summary_event;
        summary_event.seq = out.events.size();
        summary_event.kind = "observation";
        summary_event.name = "distill_summary";
        summary_event.content = report.summary;
        out.events.push_back(std::move(summary_event));
    }

    out.extensions["qwan.distill.method"] = options.method;
    if (!source.id.empty()) out.extensions["qwan.distill.source_id"] = source.id;
    out.extensions["qwan.distill.source_hash"] =
        source.id.empty() ? sha256_hex(trace_semantic_text(source)) : source.id;
    out.extensions["qwan.distill.summary"] = report.summary;
    out.extensions["qwan.distill.kept"] = std::to_string(kept_indices.size()) +
                                          "/" + std::to_string(n);
    if (options.reseal) seal_trace(out);

    report.distilled_id = out.id;
    report.output_events = out.events.size();
    report.output_bytes = trace_content_bytes(out);
    report.kept_source_indices = kept_indices;
    if (report.summary.empty()) {
        report.summary = summary_for(source, kept_indices, options);
    }

    if (accounting != nullptr) {
        accounting->distill_input_events += report.input_events;
        accounting->distill_output_events += report.output_events;
        accounting->distill_input_bytes += report.input_bytes;
        accounting->distill_output_bytes += report.output_bytes;
        accounting->traces_written += 1;
        accounting->events_out += report.output_events;
        accounting->bytes_out += report.output_bytes;
    }
    if (report_out != nullptr) *report_out = report;
    return out;
}

}  // namespace cache
}  // namespace reasoning
}  // namespace qwan
