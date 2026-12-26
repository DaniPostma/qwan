#include "training_pipeline.hpp"

#include <algorithm>
#include <cmath>
#include <set>

#include "hash.hpp"
#include "replay.hpp"

namespace qwan {
namespace reasoning {
namespace cache {

namespace {

double clamp01(double v) {
    if (!std::isfinite(v)) return 0.0;
    return std::max(0.0, std::min(1.0, v));
}

std::string join_parts(const std::vector<std::string>& parts,
                       const std::string& delimiter) {
    std::string out;
    for (std::size_t i = 0; i < parts.size(); ++i) {
        if (parts[i].empty()) continue;
        if (!out.empty()) out.append(delimiter);
        out.append(parts[i]);
    }
    return out;
}

std::string event_label(const std::string& kind, const std::string& content) {
    if (content.empty()) return std::string();
    return canonicalize_event_kind(kind) + ": " + content;
}

std::vector<std::string> collect_reasoning_parts(const Trace& trace) {
    std::vector<std::string> parts;
    for (const auto& event : trace.events) {
        const std::string kind = canonicalize_event_kind(event.kind);
        if (kind == "reasoning" || kind == "observation" ||
            kind == "tool_call" || kind == "tool_result" ||
            kind == "assistant") {
            const std::string part = event_label(kind, event.content);
            if (!part.empty()) parts.push_back(part);
        }
    }
    return parts;
}

}  // namespace

Json TrainingSample::to_json() const {
    Json out = Json::object();
    out.set("schema", Json::string(schema));
    out.set("id", Json::string(id));
    out.set("trace_id", Json::string(trace_id));
    out.set("source_trace_id", Json::string(source_trace_id));
    out.set("task", Json::string(task));
    out.set("domain", Json::string(domain));
    out.set("model_id", Json::string(model_id));
    out.set("source", Json::string(source));
    out.set("prompt", Json::string(prompt));
    out.set("completion", Json::string(completion));
    out.set("reasoning", Json::string(reasoning));
    out.set("quality_score", Json::number(round_to(quality_score, 6)));
    out.set("weight", Json::number(round_to(weight, 6)));
    out.set("success", Json::boolean(success));
    out.set("split", Json::string(split));
    out.set("content_hash", Json::string(content_hash));
    out.set("prompt_bytes", Json::uinteger(prompt_bytes));
    out.set("completion_bytes", Json::uinteger(completion_bytes));
    out.set("reasoning_bytes", Json::uinteger(reasoning_bytes));
    out.set("estimated_tokens", Json::uinteger(estimated_tokens));
    out.set("distill_method", Json::string(distill_method));
    out.set("distill_trace_id", Json::string(distill_trace_id));
    Json msg_array = Json::array();
    for (const auto& message : messages) {
        Json item = Json::object();
        item.set("role", Json::string(message.first));
        item.set("content", Json::string(message.second));
        msg_array.push_back(std::move(item));
    }
    out.set("messages", std::move(msg_array));
    return out;
}

std::string TrainingSample::to_json_string(bool pretty) const {
    return to_json().dump(pretty ? 2 : -1);
}

Json TrainingReport::to_json() const {
    Json out = Json::object();
    out.set("ok", Json::boolean(ok));
    out.set("input_traces", Json::uinteger(input_traces));
    out.set("rejected_quality", Json::uinteger(rejected_quality));
    out.set("rejected_invalid", Json::uinteger(rejected_invalid));
    out.set("rejected_no_completion", Json::uinteger(rejected_no_completion));
    out.set("skipped_duplicates", Json::uinteger(skipped_duplicates));
    out.set("emitted", Json::uinteger(emitted));
    out.set("train_count", Json::uinteger(train_count));
    out.set("val_count", Json::uinteger(val_count));
    out.set("test_count", Json::uinteger(test_count));
    out.set("total_weight", Json::number(round_to(total_weight, 6)));
    out.set("bytes_in", Json::uinteger(bytes_in));
    out.set("bytes_out", Json::uinteger(bytes_out));
    Json hooks = Json::object();
    hooks.set("a16_calls", Json::uinteger(hook_calls[0]));
    hooks.set("a12_calls", Json::uinteger(hook_calls[1]));
    hooks.set("a11_calls", Json::uinteger(hook_calls[2]));
    hooks.set("failures", Json::uinteger(hook_failures));
    out.set("hooks", std::move(hooks));
    Json errors = Json::array();
    for (const auto& error : this->errors) errors.push_back(Json::string(error));
    out.set("errors", std::move(errors));
    return out;
}

std::string TrainingReport::to_json_string(bool pretty) const {
    return to_json().dump(pretty ? 2 : -1);
}

Json TrainingDataset::to_json() const {
    Json out = Json::object();
    out.set("schema", Json::string(schema));
    out.set("format_version", Json::uinteger(format_version));
    out.set("count", Json::uinteger(samples.size()));
    out.set("report", report.to_json());
    Json list = Json::array();
    for (const auto& sample : samples) list.push_back(sample.to_json());
    out.set("samples", std::move(list));
    return out;
}

std::string TrainingDataset::to_json_string(bool pretty) const {
    return to_json().dump(pretty ? 2 : -1);
}

std::string TrainingDataset::to_jsonl() const {
    std::string out;
    for (const auto& sample : samples) {
        out.append(sample.to_json().dump(-1));
        out.push_back('\n');
    }
    return out;
}

bool TrainingDataset::write_json(const std::filesystem::path& path, bool pretty,
                                 std::string* error) const {
    return atomic_write_file(path, to_json_string(pretty), error);
}

bool TrainingDataset::write_jsonl(const std::filesystem::path& path,
                                  std::string* error) const {
    return atomic_write_file(path, to_jsonl(), error);
}

std::string deterministic_split(std::string_view key, double train_ratio,
                                double val_ratio, std::string_view salt) {
    const double t = clamp01(train_ratio);
    const double v = clamp01(val_ratio);
    const double total = t + v;
    const double norm_t = total > 1.0 ? t / total : t;
    const double norm_v = total > 1.0 ? v / total : v;
    const std::uint64_t train_limit =
        static_cast<std::uint64_t>(std::llround(norm_t * 10000.0));
    const std::uint64_t val_limit =
        static_cast<std::uint64_t>(std::llround((norm_t + norm_v) * 10000.0));
    const std::string digest =
        sha256_hex(std::string(salt) + "\n" + std::string(key));
    std::uint64_t bucket = 0;
    for (std::size_t i = 0; i < 4 && (i * 2 + 1) < digest.size(); ++i) {
        bucket = (bucket << 16) | static_cast<std::uint64_t>(
                                     std::stoul(digest.substr(i * 4, 4),
                                                nullptr, 16));
    }
    bucket %= 10000ULL;
    if (bucket < train_limit) return "train";
    if (bucket < val_limit) return "val";
    return "test";
}

bool build_training_sample(const Trace& trace,
                           const TrainingPipelineOptions& options,
                           TrainingSample& out, std::string* reason,
                           QualityOptions* quality_override,
                           const SimilarityIndex* reference_index,
                           BudgetTracker* budget, Accounting* accounting,
                           const DistillOptions* distill_override) {
    BudgetTracker local_budget(options.budget);
    BudgetTracker& tracker = budget != nullptr ? *budget : local_budget;
    if (budget == nullptr && options.budget.enabled) {
        tracker.limits = options.budget;
    }
    const std::uint64_t input_bytes = trace_content_bytes(trace);
    if (!tracker.consume_bytes(input_bytes) ||
        !tracker.consume_events(trace.events.size())) {
        if (accounting != nullptr) ++accounting->budget_rejections;
        if (reason != nullptr) *reason = "budget";
        return false;
    }
    if (options.require_success && !trace.metadata.success) {
        if (reason != nullptr) *reason = "quality";
        return false;
    }

    QualityOptions quality_options =
        quality_override != nullptr ? *quality_override : options.quality;
    const QualityReport quality =
        evaluate_quality_with_index(trace, reference_index, quality_options,
                                    accounting, &tracker);
    if (options.compute_quality_if_missing || quality.score >= 0.0) {
        // Always use the freshly computed score for deterministic weighting.
    }
    if (quality.score < options.min_quality) {
        if (reason != nullptr) *reason = "quality";
        return false;
    }

    std::vector<std::string> prompt_parts;
    std::vector<std::string> message_roles;
    std::string completion;
    std::string last_assistant;
    for (const auto& event : trace.events) {
        const std::string kind = canonicalize_event_kind(event.kind);
        if (kind == "system" || kind == "user") {
            if (!event.content.empty()) {
                prompt_parts.push_back(event.content);
                message_roles.push_back(kind);
            }
        } else if (kind == "final") {
            if (!event.content.empty()) completion = event.content;
        } else if (kind == "assistant") {
            if (!event.content.empty()) last_assistant = event.content;
        }
    }
    if (completion.empty()) completion = last_assistant;
    if (completion.empty() && options.require_nonempty_completion) {
        if (reason != nullptr) *reason = "no_completion";
        return false;
    }

    std::string prompt = join_parts(prompt_parts, "\n\n");
    if (prompt.empty()) prompt = trace.metadata.task;
    if (prompt.empty() && options.require_nonempty_completion) {
        if (reason != nullptr) *reason = "invalid";
        return false;
    }

    Trace distilled;
    DistillReport distill_report;
    const DistillOptions& distill_options =
        distill_override != nullptr ? *distill_override : options.distill;
    if (options.use_distillation) {
        distilled = distill_trace(trace, distill_options, &distill_report,
                                  &tracker, accounting);
    }

    std::vector<std::string> reasoning_parts;
    if (options.include_reasoning) {
        if (options.use_distillation) {
            reasoning_parts = collect_reasoning_parts(distilled);
        }
        if (reasoning_parts.empty()) {
            reasoning_parts = collect_reasoning_parts(trace);
        }
    }
    std::string reasoning = join_parts(reasoning_parts, "\n");

    prompt = truncate_utf8(prompt, options.max_prompt_bytes);
    completion = truncate_utf8(completion, options.max_completion_bytes);
    reasoning = truncate_utf8(reasoning, options.max_reasoning_bytes);

    TrainingSample sample;
    sample.schema = "qwan.reasoning.train/1";
    sample.trace_id = trace.id;
    sample.source_trace_id = trace.id;
    if (options.include_metadata) {
        sample.task = trace.metadata.task;
        sample.domain = trace.metadata.domain;
        sample.model_id = trace.metadata.model_id;
        sample.source = trace.metadata.source;
    }
    sample.prompt = prompt;
    sample.completion = completion;
    sample.reasoning = reasoning;
    sample.quality_score = round_to(quality.score, 6);
    sample.weight = round_to(clamp01(quality.score), 6);
    if (sample.weight < options.min_weight) {
        if (reason != nullptr) *reason = "quality";
        return false;
    }
    sample.success = trace.metadata.success;
    sample.prompt_bytes = prompt.size();
    sample.completion_bytes = completion.size();
    sample.reasoning_bytes = reasoning.size();
    sample.estimated_tokens = (prompt.size() + completion.size() +
                               reasoning.size() + 3) / 4;
    sample.content_hash =
        sha256_hex(prompt + std::string(1, '\x1e') + completion);
    sample.id = sha256_hex(std::string("qwan.reasoning.train.sample/1\n") +
                           trace.id + "\n" + sample.content_hash);
    sample.split = deterministic_split(sample.content_hash, options.train_ratio,
                                       options.val_ratio, options.split_salt);
    if (options.use_distillation) {
        sample.distill_method = distill_options.method;
        sample.distill_trace_id = distill_report.ok ? distilled.id : std::string();
    }
    for (std::size_t i = 0; i < prompt_parts.size(); ++i) {
        const std::string role =
            i < message_roles.size() ? message_roles[i] : std::string("user");
        sample.messages.emplace_back(role, truncate_utf8(prompt_parts[i],
                                                         options.max_prompt_bytes));
    }
    sample.messages.emplace_back("assistant", completion);

    if (accounting != nullptr) {
        accounting->traces_read += 1;
        accounting->events_in += trace.events.size();
        accounting->bytes_in += input_bytes;
        accounting->bytes_out += prompt.size() + completion.size() +
                                 reasoning.size();
    }
    out = std::move(sample);
    return true;
}

TrainingDataset build_training_dataset(const std::vector<Trace>& traces,
                                       const TrainingPipelineOptions& options,
                                       const TrainingPipelineHooks& hooks,
                                       Accounting* accounting,
                                       BudgetTracker* budget) {
    TrainingDataset dataset;
    BudgetTracker local_budget(options.budget);
    BudgetTracker& tracker = budget != nullptr ? *budget : local_budget;
    if (budget == nullptr && options.budget.enabled) {
        tracker.limits = options.budget;
    }

    SimilarityIndex reference_index(options.quality.similarity);
    for (const auto& trace : traces) {
        if (trace.id.empty()) continue;
        reference_index.add(build_fingerprint(trace, options.quality.similarity));
    }

    std::set<std::string> seen_content;
    dataset.report.input_traces = traces.size();
    for (const auto& trace : traces) {
        if (tracker.exceeded()) {
            dataset.report.ok = false;
            dataset.report.errors.push_back(tracker.last_error);
            break;
        }
        if (options.max_samples != 0 &&
            dataset.samples.size() >= options.max_samples) {
            break;
        }
        TrainingSample sample;
        std::string reason;
        const bool ok =
            build_training_sample(trace, options, sample, &reason, nullptr,
                                  &reference_index, &tracker, accounting, nullptr);
        if (!ok) {
            if (reason == "quality") {
                ++dataset.report.rejected_quality;
            } else if (reason == "no_completion") {
                ++dataset.report.rejected_no_completion;
            } else if (reason == "budget") {
                dataset.report.ok = false;
                dataset.report.errors.push_back("pipeline budget exceeded");
                break;
            } else {
                ++dataset.report.rejected_invalid;
            }
            continue;
        }
        if (options.deduplicate &&
            !seen_content.insert(sample.content_hash).second) {
            ++dataset.report.skipped_duplicates;
            continue;
        }

        bool hook_rejected = false;
        if (hooks.a16_distill_hook) {
            std::string hook_error;
            ++dataset.report.hook_calls[0];
            if (!hooks.a16_distill_hook(sample, &hook_error)) {
                ++dataset.report.hook_failures;
                dataset.report.errors.push_back(
                    "A16 hook rejected sample: " +
                    (hook_error.empty() ? sample.id : hook_error));
                dataset.report.ok = false;
                hook_rejected = true;
            }
        }
        if (hooks.a12_onepass_hook && !(hook_rejected && hooks.stop_on_error)) {
            std::string hook_error;
            ++dataset.report.hook_calls[1];
            if (!hooks.a12_onepass_hook(sample, &hook_error)) {
                ++dataset.report.hook_failures;
                dataset.report.errors.push_back(
                    "A12 hook rejected sample: " +
                    (hook_error.empty() ? sample.id : hook_error));
                dataset.report.ok = false;
                hook_rejected = true;
            }
        }
        if (hooks.a11_adapter_hook && !(hook_rejected && hooks.stop_on_error)) {
            std::string hook_error;
            ++dataset.report.hook_calls[2];
            if (!hooks.a11_adapter_hook(sample, &hook_error)) {
                ++dataset.report.hook_failures;
                dataset.report.errors.push_back(
                    "A11 hook rejected sample: " +
                    (hook_error.empty() ? sample.id : hook_error));
                dataset.report.ok = false;
                hook_rejected = true;
            }
        }
        if (hook_rejected && hooks.stop_on_error) {
            dataset.report.ok = false;
            break;
        }

        if (sample.split == "train") ++dataset.report.train_count;
        else if (sample.split == "val") ++dataset.report.val_count;
        else ++dataset.report.test_count;
        dataset.report.total_weight += sample.weight;
        dataset.report.bytes_out +=
            sample.prompt_bytes + sample.completion_bytes +
            sample.reasoning_bytes;
        dataset.samples.push_back(std::move(sample));
        ++dataset.report.emitted;
        (void)accounting;
    }
    dataset.report.bytes_in = 0;
    for (const auto& trace : traces) {
        dataset.report.bytes_in += trace_content_bytes(trace);
    }
    if (accounting != nullptr) {
        accounting->traces_written += dataset.samples.size();
        accounting->events_out += dataset.samples.size();
        accounting->bytes_out += dataset.report.bytes_out;
    }
    return dataset;
}

TrainingDataset build_training_dataset_from_store(
    TraceStore& store, const StoreFilter& filter,
    const TrainingPipelineOptions& options,
    const TrainingPipelineHooks& hooks, Accounting* accounting,
    BudgetTracker* budget) {
    std::vector<Trace> traces;
    const auto records = store.list(filter);
    for (const auto& record : records) {
        Trace trace;
        std::string error;
        if (!store.get(record.id, trace, &error)) continue;
        traces.push_back(std::move(trace));
    }
    return build_training_dataset(traces, options, hooks, accounting, budget);
}

}  // namespace cache
}  // namespace reasoning
}  // namespace qwan
