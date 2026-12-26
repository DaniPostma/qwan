#pragma once

// A12 (Run 3) — One-pass knowledge compilation.
//
// Shared value types for the one-pass training stack. The pipeline streams a
// document/corpus exactly once, chunks it, builds prediction rows for a
// next-token, masked-language-model or keyword-prediction objective, trains a
// compact flat-parameter context model with gradient accumulation, and emits
// a self-describing fast-weight artifact or hands the compiled knowledge to a
// pluggable adapter (A11-style compile adapter contract).
//
// Everything here is deterministic given the configured seed and chunk order;
// wall-clock time is tracked strictly as a budget/observability concern.

#include "../grad_accum.hpp"
#include "../lr_schedule.hpp"
#include "../optimizer.hpp"
#include "../types.hpp"

#include <cstdint>
#include <functional>
#include <map>
#include <string>
#include <vector>

namespace qwan::train::onepass {

enum class OnePassObjective : uint32_t {
    NextToken = 0,            // causal next-token prediction over chunks
    MaskedLM = 1,             // masked-token reconstruction over chunks
    KnowledgePrediction = 2,  // predict extracted keywords from surrounding context
};

enum class CurriculumStrategy : uint32_t {
    Sequential = 0,              // ingestion order
    DifficultyAscending = 1,     // shortest / least diverse chunks first
    WeightedRandom = 2,          // deterministic weighted sampling without replacement
};

// A document handed to the compiler by the caller or a corpus-pipeline source.
// If `tokens` is non-empty it is used verbatim; otherwise `text` is tokenized
// with the configured tokenizer hook or the default deterministic tokenizer.
struct CorpusDocument {
    std::string id;
    std::string text;
    std::vector<int32_t> tokens;
    double weight = 1.0;
    std::map<std::string, std::string> metadata;
};

struct ChunkingConfig {
    uint32_t chunk_tokens = 64;     // content tokens per chunk
    uint32_t overlap_tokens = 0;    // tokens shared by adjacent chunks (< chunk_tokens)
    uint32_t min_chunk_tokens = 1;  // shorter trailing/standalone chunks are dropped
    uint32_t max_chunks_per_document = 0;  // 0 = unlimited
    int32_t prepend_token_id = -1;          // optional per-chunk BOS/prefix token
    int32_t append_token_id = -1;           // optional per-chunk EOS/suffix token
};

struct TokenChunk {
    uint64_t document_index = 0;
    uint32_t chunk_index = 0;
    std::vector<int32_t> tokens;
    double difficulty = 0.0;
    double weight = 1.0;
    uint32_t curriculum_stage = 0;
};

// A single supervised prediction row. `context` holds the (already filtered)
// context token ids; `target` is the token to predict.
struct PredictionRow {
    std::vector<int32_t> context;
    int32_t target = -1;
    bool is_keyword_target = false;
};

struct ObjectiveConfig {
    float mask_prob = 0.15f;       // MaskedLM selection probability
    uint32_t context_window = 4;   // NextToken causal context length
    uint32_t max_rows_per_chunk = 0;  // 0 = all rows; otherwise deterministic even subset
    uint32_t max_keywords = 8;     // KnowledgePrediction target budget per chunk
};

struct FastModelConfig {
    uint32_t vocab_size = 0;       // 0 = inherit OnePassConfig::vocab_size
    uint32_t embedding_dim = 32;
    float init_std = 0.02f;
    uint64_t init_seed = 0;        // weight initialization seed (data seed is separate)
};

struct CurriculumConfig {
    CurriculumStrategy strategy = CurriculumStrategy::DifficultyAscending;
    uint32_t stages = 1;           // metadata/progress difficulty stages (>= 1)
};

struct EarlyStopConfig {
    bool enabled = true;
    uint32_t patience = 3;          // evaluations without improvement before stopping
    double min_delta = 1e-4;        // required loss improvement
    uint32_t eval_every_steps = 10; // optimizer steps between evaluations (0 = final only)
    uint32_t eval_max_chunks = 64;  // chunks sampled per evaluation (0 = all trained)
    bool restore_best = true;       // restore best snapshot at the end
};

struct BudgetConfig {
    uint64_t max_steps = 0;          // optimizer steps (0 = unlimited)
    uint64_t max_tokens = 0;         // target tokens trained (0 = unlimited)
    uint64_t max_micro_batches = 0;  // microbatches (0 = unlimited)
    uint64_t max_documents = 0;      // documents ingested (0 = unlimited)
    double max_seconds = 0.0;        // wall-clock seconds (0 = unlimited)
};

struct QualityWeights {
    double keyword_retention = 0.5;
    double accuracy = 0.3;
    double perplexity = 0.2;  // component is 1 / perplexity
};

struct BudgetState {
    uint64_t steps = 0;
    uint64_t micro_batches = 0;
    uint64_t tokens = 0;
    uint64_t rows = 0;
    uint64_t documents = 0;
    uint64_t chunks = 0;
    double elapsed_seconds = 0.0;
    bool time_exhausted = false;
    bool steps_exhausted = false;
    bool tokens_exhausted = false;
    bool micro_batches_exhausted = false;
    bool documents_exhausted = false;
};

struct EvaluationMetrics {
    uint64_t rows = 0;
    uint64_t keyword_rows = 0;
    double loss = 0.0;
    double perplexity = 1.0;
    double accuracy = 0.0;
    double keyword_retention = 0.0;
    double quality_score = 0.0;
};

struct ProgressInfo {
    uint64_t step = 0;
    uint64_t chunk_number = 0;
    uint64_t chunks_total = 0;
    uint32_t curriculum_stage = 0;
    bool is_eval = false;
    bool budget_exhausted = false;
    double loss = 0.0;
    EvaluationMetrics metrics;  // populated when is_eval
    BudgetState budget;
};

struct EvalPoint {
    uint64_t step = 0;
    uint64_t chunks_trained = 0;
    uint64_t tokens = 0;
    EvaluationMetrics metrics;
};

// Monotonic plateau detector operating on evaluation loss.
class PlateauDetector {
public:
    explicit PlateauDetector(const EarlyStopConfig& config = EarlyStopConfig{});

    // Returns true once `patience` consecutive non-improving evaluations have
    // been seen. The first observation always establishes the baseline.
    bool update(double loss);
    bool has_best() const { return has_best_; }
    double best_loss() const { return best_loss_; }
    uint32_t wait() const { return wait_; }
    std::vector<double> history() const { return history_; }
    void reset();

private:
    EarlyStopConfig cfg_;
    bool has_best_ = false;
    double best_loss_ = 0.0;
    uint32_t wait_ = 0;
    std::vector<double> history_;
};

// Compiled artifact payload consumed by adapters. Contains the flat fast
// weights plus provenance/metrics but no host pointers or timestamps, so it
// serializes byte-deterministically for equal training input.
struct CompiledKnowledge {
    uint32_t format_version = 1;
    OnePassObjective objective = OnePassObjective::KnowledgePrediction;
    uint32_t vocab_size = 0;
    uint32_t embedding_dim = 0;
    uint32_t context_window = 0;
    uint64_t seed = 0;
    uint64_t optimizer_steps = 0;
    uint64_t tokens_processed = 0;
    uint64_t documents = 0;
    uint64_t chunks_trained = 0;
    double loss = 0.0;
    double perplexity = 1.0;
    double keyword_retention = 0.0;
    double accuracy = 0.0;
    double quality_score = 0.0;
    bool early_stopped = false;
    bool budget_exhausted = false;
    std::string stop_reason;
    std::vector<float> embed;  // [vocab_size * embedding_dim]
    std::vector<float> proj;   // [embedding_dim * vocab_size]
    std::vector<float> bias;   // [vocab_size]
    std::map<std::string, std::string> metadata;
};

struct OnePassResult {
    bool ok = false;
    uint64_t seed = 0;
    uint32_t vocab_size = 0;
    uint32_t embedding_dim = 0;
    OnePassObjective objective = OnePassObjective::KnowledgePrediction;
    uint64_t documents_seen = 0;
    uint64_t chunks_available = 0;
    uint64_t chunks_trained = 0;
    uint64_t micro_batches = 0;
    uint64_t optimizer_steps = 0;
    uint64_t tokens_processed = 0;
    uint64_t rows_processed = 0;
    double mean_train_loss = 0.0;
    double elapsed_seconds = 0.0;
    bool early_stopped = false;
    bool budget_exhausted = false;
    std::string stop_reason;
    EvaluationMetrics final_metrics;
    std::vector<EvalPoint> eval_history;
    CompiledKnowledge knowledge;
    std::string error;
};

struct OnePassConfig {
    OnePassObjective objective = OnePassObjective::KnowledgePrediction;
    uint64_t seed = 1234;
    uint32_t vocab_size = 512;
    int32_t pad_token_id = 0;
    int32_t mask_token_id = 1;
    int32_t ignore_index = -100;
    uint32_t quality_top_k = 5;
    ChunkingConfig chunking;
    ObjectiveConfig objective_cfg;
    FastModelConfig model;
    CurriculumConfig curriculum;
    EarlyStopConfig early_stop;
    BudgetConfig budget;
    QualityWeights quality;
    GradAccumConfig grad_accum;
    OptimizerConfig optimizer;
    LRScheduleConfig schedule;

    // Optional tokenizer override (text -> token ids). When empty the built-in
    // deterministic HashingTokenizer is used.
    std::function<std::vector<int32_t>(const std::string&)> tokenizer;
    // Optional monotonic clock in seconds; defaults to std::chrono::steady_clock.
    std::function<double()> clock;

    // Corpus-pipeline hooks.
    std::function<void(const CorpusDocument&)> on_document;
    std::function<void(const TokenChunk&)> on_chunk;
    std::function<void(const ProgressInfo&)> on_progress;
};

using CorpusSource = std::function<bool(CorpusDocument&)>;

}  // namespace qwan::train::onepass
