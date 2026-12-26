#pragma once

// QWAN Run 3 A33 — resumable pipeline state and deterministic checkpoint
// serialization.
//
// State is a line-oriented text format with hex-encoded strings, deterministic
// double formatting and a trailing CRC32C. Saves are atomic (temp + rename).
// The saved state includes the resolved strategy plan, per-stage records,
// budget usage, aggregated metrics, artifacts and ingested corpus documents /
// chunks so a cancelled or failed run can resume without re-planning.

#include "budget.hpp"
#include "strategy.hpp"
#include "types.hpp"

#include <array>
#include <cstdint>
#include <map>
#include <string>
#include <vector>

namespace qwan::train::pipeline {

struct PipelineDocument {
    std::string id;
    std::string title;
    std::string text;
    std::string source;
};

struct PipelineChunk {
    std::string id;
    std::string doc_id;
    std::string text;
    uint64_t token_count = 0;
};

struct ArtifactRecord {
    std::string kind;
    std::string name;
    std::string path;
    uint64_t bytes = 0;
    uint32_t crc32c = 0;
    uint64_t payload_bytes = 0;
    uint32_t payload_crc32c = 0;
};

struct StageRecord {
    Stage stage = Stage::Scrape;
    StageRunState state = StageRunState::Pending;
    uint64_t elapsed_ms = 0;
    uint64_t steps = 0;
    uint64_t tokens = 0;
    uint64_t bandwidth_bytes = 0;
    uint64_t memory_peak_bytes = 0;
    std::string detail;
};

struct PipelineState {
    static constexpr uint32_t kFormatVersion = 1;

    std::string run_id;
    uint64_t revision = 0;
    uint64_t input_signature = 0;
    StrategyPlan plan;
    bool completed = false;
    bool cancelled = false;
    std::string last_error;
    uint64_t current_step = 0;
    uint64_t current_epoch = 0;
    BudgetUsage usage;
    CorpusStats corpus;
    std::array<StageRecord, kExecutableStageCount> stages;
    std::vector<ArtifactRecord> artifacts;
    std::vector<PipelineDocument> documents;
    std::vector<PipelineChunk> chunks;
    std::map<std::string, double> metrics;
    std::vector<uint8_t> qbin_payload;
    std::vector<uint8_t> adapter_payload;
    std::vector<uint8_t> checkpoint_payload;
    std::vector<uint8_t> retrieval_payload;
    std::string manifest_path;

    PipelineState();

    StageRecord& stage(Stage s);
    const StageRecord& stage(Stage s) const;
    void reset_for_resume();
    void merge_metrics(const std::map<std::string, double>& more);

    // Deterministic serialization including trailing CRC32C line.
    std::string serialize() const;
    static bool parse(const std::string& text, PipelineState* out,
                      std::string* error = nullptr);

    Error save(const std::string& path) const;
    static Error load(const std::string& path, PipelineState* out);
};

}  // namespace qwan::train::pipeline
