#pragma once

// Trace -> training-data pipeline.
//
// Converts reasoning traces into deterministic, deduplicated, quality-weighted
// training samples and exports JSON / JSONL suitable for downstream
// distillation and adapter/one-pass training. The schema is
// "qwan.reasoning.train/1" per sample and "qwan.reasoning.training/1" for a
// dataset.
//
// Integration seams (C++17 std::function hooks, no circular dependencies):
//   a16_distill_hook : per-sample sink for A16 distillation (e.g. accumulate
//                      samples then emit a DistillArtifact/QWTD or JSONL).
//   a12_onepass_hook : per-sample sink for A12 one-pass knowledge compiler
//                      (e.g. feed prompt/completion/reasoning into one-pass
//                      objective rows).
//   a11_adapter_hook : per-sample sink for A11 adapter training (e.g. write
//                      prompt/completion rows with weights).
// Hooks receive the finalized sample (including split and quality weight) and
// return false plus an error string to reject/report a hook failure.

#include <cstddef>
#include <cstdint>
#include <filesystem>
#include <functional>
#include <string>
#include <vector>

#include "common.hpp"
#include "distill.hpp"
#include "json.hpp"
#include "quality.hpp"
#include "store.hpp"
#include "trace.hpp"

namespace qwan {
namespace reasoning {
namespace cache {

struct TrainingSample {
    std::string schema = "qwan.reasoning.train/1";
    std::string id;
    std::string trace_id;
    std::string source_trace_id;
    std::string task;
    std::string domain;
    std::string model_id;
    std::string source;
    std::string prompt;
    std::string completion;
    std::string reasoning;
    std::vector<std::pair<std::string, std::string>> messages;
    double quality_score = 0.0;
    double weight = 0.0;
    bool success = true;
    std::string split;  // "train", "val", "test"
    std::string content_hash;
    std::size_t prompt_bytes = 0;
    std::size_t completion_bytes = 0;
    std::size_t reasoning_bytes = 0;
    std::size_t estimated_tokens = 0;
    std::string distill_method;
    std::string distill_trace_id;
    Json to_json() const;
    std::string to_json_string(bool pretty = false) const;
};

struct TrainingPipelineOptions {
    bool use_distillation = true;
    DistillOptions distill;
    QualityOptions quality;
    bool compute_quality_if_missing = true;
    bool require_success = true;
    bool require_nonempty_completion = true;
    double min_quality = 0.0;
    double min_weight = 0.0;
    bool deduplicate = true;
    bool include_metadata = true;
    bool include_reasoning = true;
    std::size_t max_prompt_bytes = 32768;
    std::size_t max_completion_bytes = 16384;
    std::size_t max_reasoning_bytes = 32768;
    std::size_t max_samples = 0;  // 0 = unlimited
    double train_ratio = 0.90;
    double val_ratio = 0.05;
    std::string split_salt = "qwan.reasoning.split/1";
    BudgetLimits budget;
};

using TrainingSampleHook =
    std::function<bool(const TrainingSample& sample, std::string* error)>;

struct TrainingPipelineHooks {
    TrainingSampleHook a16_distill_hook;
    TrainingSampleHook a12_onepass_hook;
    TrainingSampleHook a11_adapter_hook;
    bool stop_on_error = false;
};

struct TrainingReport {
    bool ok = true;
    std::size_t input_traces = 0;
    std::size_t rejected_quality = 0;
    std::size_t rejected_invalid = 0;
    std::size_t rejected_no_completion = 0;
    std::size_t skipped_duplicates = 0;
    std::size_t emitted = 0;
    std::size_t train_count = 0;
    std::size_t val_count = 0;
    std::size_t test_count = 0;
    double total_weight = 0.0;
    std::uint64_t bytes_in = 0;
    std::uint64_t bytes_out = 0;
    std::size_t hook_calls[3] = {0, 0, 0};
    std::size_t hook_failures = 0;
    std::vector<std::string> errors;

    Json to_json() const;
    std::string to_json_string(bool pretty = true) const;
};

struct TrainingDataset {
    std::string schema = "qwan.reasoning.training/1";
    std::uint32_t format_version = kTrainingFormatVersion;
    std::vector<TrainingSample> samples;
    TrainingReport report;

    Json to_json() const;
    std::string to_json_string(bool pretty = true) const;
    std::string to_jsonl() const;
    bool write_json(const std::filesystem::path& path, bool pretty = true,
                    std::string* error = nullptr) const;
    bool write_jsonl(const std::filesystem::path& path,
                     std::string* error = nullptr) const;
};

// Deterministic split assignment in {train,val,test}.
std::string deterministic_split(std::string_view key, double train_ratio,
                                double val_ratio,
                                std::string_view salt = "qwan.reasoning.split/1");

// Builds one sample from a trace. Returns false with reason when rejected.
bool build_training_sample(const Trace& trace,
                           const TrainingPipelineOptions& options,
                           TrainingSample& out, std::string* reason = nullptr,
                           QualityOptions* quality_override = nullptr,
                           const SimilarityIndex* reference_index = nullptr,
                           BudgetTracker* budget = nullptr,
                           Accounting* accounting = nullptr,
                           const DistillOptions* distill_override = nullptr);

TrainingDataset build_training_dataset(
    const std::vector<Trace>& traces,
    const TrainingPipelineOptions& options = TrainingPipelineOptions(),
    const TrainingPipelineHooks& hooks = TrainingPipelineHooks(),
    Accounting* accounting = nullptr, BudgetTracker* budget = nullptr);

TrainingDataset build_training_dataset_from_store(
    TraceStore& store, const StoreFilter& filter = StoreFilter(),
    const TrainingPipelineOptions& options = TrainingPipelineOptions(),
    const TrainingPipelineHooks& hooks = TrainingPipelineHooks(),
    Accounting* accounting = nullptr, BudgetTracker* budget = nullptr);

}  // namespace cache
}  // namespace reasoning
}  // namespace qwan
