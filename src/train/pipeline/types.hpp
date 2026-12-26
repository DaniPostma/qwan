#pragma once

// QWAN Run 3 — Instant-train pipeline shared types (A33).
//
// C++17 standard library only. This module orchestrates a complete
// corpus -> trained artefact pipeline within a caller supplied wall-clock
// budget. It owns no model runtime and never executes external tests.
//
// Namespace: qwan::train::pipeline
//
// Strategy implementations live in sibling Run 3 modules and are connected
// through the stage handler seam in pipeline.hpp:
//   * Adapter    -> src/train/adapters/  (LoRA-style adapter storage/codec)
//   * FastWeight -> src/train/fastweights/ and src/train/fewshot/
//   * Distill    -> src/train/distill/
//   * Retrieval  -> src/qbin/index/ (BM25 inverted index)
//   * OnePass    -> src/train/onepass/ and src/train/online/

#include <array>
#include <atomic>
#include <chrono>
#include <cstdint>
#include <functional>
#include <map>
#include <mutex>
#include <string>
#include <utility>
#include <vector>

namespace qwan::train::pipeline {

// ---------------------------------------------------------------------------
// Status / error envelope
// ---------------------------------------------------------------------------

enum class StatusCode : uint8_t {
    Ok = 0,
    InvalidArgument,
    Cancelled,
    BudgetExceeded,
    IoError,
    StateError,
    HandlerError,
    EvalFailed,
    ExportError,
    Unsupported,
    Internal,
};

const char* to_string(StatusCode code);

struct Error {
    StatusCode code = StatusCode::Ok;
    int stage = -1;  // Stage index or -1 when not stage-specific.
    std::string message;

    Error() = default;
    Error(StatusCode c, std::string msg, int stage_index = -1)
        : code(c), stage(stage_index), message(std::move(msg)) {}

    bool ok() const { return code == StatusCode::Ok; }
    void clear() {
        code = StatusCode::Ok;
        stage = -1;
        message.clear();
    }
    std::string to_string() const;
};

// ---------------------------------------------------------------------------
// Pipeline domain enums
// ---------------------------------------------------------------------------

enum class TaskKind : uint8_t {
    Auto = 0,          // infer from corpus/task profile
    Classification,
    Generation,
    RetrievalQA,
    Summarization,
    Code,
    ToolUse,
    Embedding,
};

const char* to_string(TaskKind kind);

enum class Strategy : uint8_t {
    Adapter = 0,     // low-rank adaptation of a base model
    FastWeight = 1,  // associative / test-time fast-weight memory
    Distill = 2,     // teacher -> student distillation
    Retrieval = 3,   // index + BM25 retrieval, no parameter training
    OnePass = 4,     // single streaming pass knowledge compilation
};

constexpr uint32_t kStrategyCount = 5;
const char* to_string(Strategy strategy);
bool parse_strategy(const std::string& text, Strategy* out);

enum class Stage : uint8_t {
    Scrape = 0,
    Ingest = 1,
    Adapt = 2,
    Evaluate = 3,
    Ship = 4,
    Done = 5,
};

constexpr uint32_t kExecutableStageCount = 5;
const char* to_string(Stage stage);
const char* stage_slug(Stage stage);
bool parse_stage(const std::string& text, Stage* out);

enum class StageRunState : uint8_t {
    Pending = 0,
    Running,
    Done,
    Failed,
    Skipped,
    Cancelled,
};

const char* to_string(StageRunState state);
bool parse_stage_state(const std::string& text, StageRunState* out);

// ---------------------------------------------------------------------------
// Corpus / task / hardware descriptors
// ---------------------------------------------------------------------------

struct TaskProfile {
    TaskKind kind = TaskKind::Auto;
    bool has_labels = false;
    bool has_queries = false;
    bool has_teacher = false;
    bool streaming_corpus = false;
    bool online_updates = false;
    bool require_citations = false;
    double labeled_fraction = 0.0;  // [0, 1]; 0 uses corpus stats when available
    uint64_t base_model_params = 0; // 0 = unknown
    double quality_target = 0.0;    // optional evaluation threshold, 0 = unset
};

struct CorpusStats {
    uint64_t documents = 0;
    uint64_t bytes = 0;
    uint64_t tokens = 0;
    uint64_t characters = 0;
    uint64_t labeled_documents = 0;
    uint64_t queries = 0;
    uint64_t vocabulary_estimate = 0;
    uint32_t languages = 1;
    uint32_t sources = 0;
    uint64_t truncated_documents = 0;

    double avg_tokens_per_document() const;
    double avg_bytes_per_document() const;
};

// Hardware/knobs used by scoring and the budget allocator. All values are
// conservative estimates; 0 means "unspecified".
struct HardwareProfile {
    uint32_t cpu_threads = 4;
    uint32_t simd_lanes = 8;
    uint64_t memory_bytes = 8ull * 1024ull * 1024ull * 1024ull;
    uint64_t storage_read_bps = 500ull * 1024ull * 1024ull;
    uint64_t storage_write_bps = 300ull * 1024ull * 1024ull;
    uint64_t network_bps = 0;
    uint32_t accelerator_count = 0;
    uint64_t accelerator_memory_bytes = 0;
    double tokens_per_sec_per_thread = 20000.0;

    uint64_t total_memory_bytes() const;
    uint64_t usable_memory_bytes() const;
    double estimated_tokens_per_sec(Strategy strategy) const;
    bool validate(std::string* error = nullptr) const;
};

// Top-level resource budget. A zero field means "derive a deterministic
// default" for that resource (see BudgetAllocator).
struct Budget {
    uint64_t wall_ms = 60000;      // N seconds budget
    uint64_t max_steps = 0;        // optimizer steps; 0 = derive
    uint64_t memory_bytes = 0;     // peak working memory; 0 = hardware default
    uint64_t bandwidth_bytes = 0;  // total bytes read/written/indexed; 0 = derive
    uint64_t max_tokens = 0;       // training tokens; 0 = derive
};

struct BudgetUsage {
    uint64_t elapsed_ms = 0;
    uint64_t steps = 0;
    uint64_t memory_peak_bytes = 0;
    uint64_t bandwidth_bytes = 0;
    uint64_t tokens = 0;
};

// ---------------------------------------------------------------------------
// Cancellation and clocks
// ---------------------------------------------------------------------------

class CancelToken {
public:
    CancelToken() = default;

    void request_cancel(const std::string& reason = "cancelled");
    void reset();
    bool cancelled() const;
    std::string reason() const;

private:
    std::atomic<bool> cancelled_{false};
    mutable std::mutex mutex_;
    std::string reason_;
};

class Clock {
public:
    virtual ~Clock() = default;
    virtual uint64_t now_ms() const = 0;
};

class SteadyClock : public Clock {
public:
    SteadyClock();
    uint64_t now_ms() const override;

private:
    std::chrono::steady_clock::time_point origin_;
};

class ManualClock : public Clock {
public:
    explicit ManualClock(uint64_t start_ms = 0) : now_ms_(start_ms) {}
    uint64_t now_ms() const override { return now_ms_; }
    void advance_ms(uint64_t delta) { now_ms_ += delta; }
    void set_ms(uint64_t value) { now_ms_ = value; }

private:
    uint64_t now_ms_ = 0;
};

// ---------------------------------------------------------------------------
// Strategy plan summary helpers used by serializers and events
// ---------------------------------------------------------------------------

struct PlanSummary {
    Strategy strategy = Strategy::Retrieval;
    TaskKind task = TaskKind::Auto;
    int32_t score = 0;
    double confidence = 0.0;
    uint64_t budget_wall_ms = 0;
    uint64_t budget_steps = 0;
    uint64_t budget_tokens = 0;
};

std::string format_duration_ms(uint64_t ms);
double safe_fraction(uint64_t used, uint64_t limit);

}  // namespace qwan::train::pipeline
