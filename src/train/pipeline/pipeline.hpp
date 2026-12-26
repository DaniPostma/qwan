#pragma once

// QWAN Run 3 A33 — instant-train orchestrator.
//
// Runs a deterministic, resumable five-stage pipeline over a corpus:
//
//   Scrape -> Ingest -> Adapt -> Evaluate -> Ship
//
// The orchestrator owns strategy selection, budget planning/accounting,
// cancellation, event emission, state checkpointing/resume, the built-in
// local scrape + chunk ingest + retrieval index path, the evaluation contract
// and deterministic export. Concrete model trainers plug in through the
// StageHandlers callbacks; artifact codecs plug in through ShipHooks.
// C++17 standard library only.

#include "budget.hpp"
#include "evaluation.hpp"
#include "events.hpp"
#include "export.hpp"
#include "state.hpp"
#include "strategy.hpp"
#include "types.hpp"

#include <cstdint>
#include <functional>
#include <map>
#include <memory>
#include <string>
#include <vector>

namespace qwan::train::pipeline {

struct PipelineConfig;

// Per-stage output produced by a handler. Usage fields are charged atomically
// against the global budget; elapsed defaults to the measured clock delta.
struct StageOutputs {
    uint64_t elapsed_ms = 0;
    uint64_t steps = 0;
    uint64_t tokens = 0;
    uint64_t bandwidth_bytes = 0;
    uint64_t memory_peak_bytes = 0;

    std::string detail;
    std::map<std::string, double> metrics;

    std::vector<PipelineDocument> documents;
    std::vector<PipelineChunk> chunks;
    bool has_documents = false;
    bool has_chunks = false;
    bool has_corpus = false;
    CorpusStats corpus;
    bool skipped = false;

    std::vector<uint8_t> qbin_payload;
    std::vector<uint8_t> adapter_payload;
    std::vector<uint8_t> checkpoint_payload;
    std::vector<uint8_t> retrieval_index_payload;
};

struct StageContext {
    const PipelineConfig& config;
    PipelineState& state;
    EventBus& events;
    BudgetAccount& account;
    const Clock& clock;
    CancelToken& cancel;
    Stage stage = Stage::Scrape;
    const StageAllocation& allocation;

    const StrategyPlan& plan() const { return state.plan; }
};

using StageHandler =
    std::function<Error(StageContext& context, StageOutputs& outputs)>;

struct StageHandlers {
    StageHandler scrape;
    StageHandler ingest;
    StageHandler adapt;
    StageHandler evaluate;
    StageHandler ship;
};

struct PipelineConfig {
    std::string run_id = "instant-train";

    // Corpus input. Paths can be files or directories; directories are walked
    // deterministically (sorted) when recursive is true.
    std::vector<std::string> input_paths;
    std::vector<PipelineDocument> inline_documents;
    bool recursive = true;
    bool include_hidden = false;
    bool skip_large_files = false;
    uint64_t max_file_bytes = 16ull * 1024ull * 1024ull;
    uint64_t max_documents = 0;  // 0 = unlimited
    uint64_t chunk_tokens = 0;   // 0 = plan retrieval chunk_tokens
    uint64_t chunk_overlap_tokens = 0;

    StrategyRequest request;

    // Output / persistence.
    std::string workspace_dir = "qwan_train_output";
    std::string state_path;         // empty => workspace/state.qstate
    bool persist_state = true;
    bool autosave = true;
    bool resume = false;
    bool allow_resume_mismatch = false;

    std::string events_path;        // empty => workspace/events.jsonl
    bool write_events = false;
    bool deterministic_events = false;
    uint64_t event_epoch_ms = 0;

    bool enable_ship = true;
    ShipConfig ship;
    ShipHooks ship_hooks;

    EvalHarness* eval_harness = nullptr;
    bool use_custom_eval_policy = false;
    EvalPolicy eval_policy;

    StageHandlers handlers;
    const Clock* clock = nullptr;
};

struct RunResult {
    StatusCode code = StatusCode::Ok;
    Error error;
    bool resumed = false;
    uint64_t stages_executed = 0;
    uint64_t stages_skipped = 0;
    std::string manifest_path;
    BudgetUsage usage;

    bool ok() const { return code == StatusCode::Ok; }
    std::string summary() const;
};

class Pipeline {
public:
    explicit Pipeline(PipelineConfig config = PipelineConfig{});

    PipelineConfig& config() { return config_; }
    const PipelineConfig& config() const { return config_; }
    EventBus& events() { return event_bus_; }
    const EventBus& events() const { return event_bus_; }
    const PipelineState& state() const { return state_; }
    const StrategyPlan& plan() const { return state_.plan; }
    CancelToken& cancel_token() { return cancel_; }
    const CancelToken& cancel_token() const { return cancel_; }

    RunResult run();

private:
    Error preflight(std::vector<PipelineDocument>* docs,
                    CorpusStats* stats, std::string* error) const;
    Error dispatch_stage(StageContext& ctx, StageOutputs& out);

    Error default_scrape(StageContext& ctx, StageOutputs& out);
    Error default_ingest(StageContext& ctx, StageOutputs& out);
    Error default_adapt(StageContext& ctx, StageOutputs& out);
    Error default_evaluate(StageContext& ctx, StageOutputs& out);
    Error default_ship(StageContext& ctx, StageOutputs& out);

    Error run_stage(Stage stage, BudgetAccount& account, bool& skipped);
    Error save_state_now(bool emit_event, const std::string& kind);
    std::string resolved_workspace() const;
    std::string resolved_state_path() const;
    std::string resolved_events_path() const;
    std::string resolved_artifact_dir() const;

    PipelineConfig config_;
    EventBus event_bus_;
    SteadyClock default_clock_;
    const Clock* clock_ = nullptr;
    CancelToken cancel_;
    PipelineState state_;
    std::vector<PipelineDocument> prepared_documents_;
    bool prepared_ = false;
    bool resumed_ = false;
};

}  // namespace qwan::train::pipeline
