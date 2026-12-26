#pragma once

#include "budget.hpp"
#include "corpus.hpp"
#include "json.hpp"
#include "manifest.hpp"
#include "types.hpp"

#include <cstdint>
#include <string>

namespace qwan::pipeline {

// Resumable pipeline checkpoint. One checkpoint covers the full chain:
//   * input cursor (sorted source index + byte offset / record ordinal)
//   * monotonic pipeline statistics and budget counters
//   * in-progress corpus shard state (byte count + SHA-256 mid-state)
//   * dedup index state (exact hashes, MinHash, SimHash, doc hashes)
//
// The checkpoint is written atomically after document batches and never
// contains absolute timestamps, so identical inputs/settings produce identical
// checkpoint payloads.
struct CheckpointState {
    std::string schema = kCheckpointSchema;
    std::string pipeline_version = kPipelineVersion;
    std::string config_fingerprint;
    std::string source_fingerprint;

    // Cursor into the deterministic sorted source file list.
    uint64_t source_index = 0;
    uint64_t byte_offset = 0;
    uint64_t record_index = 0;
    bool file_input_counted = false;

    bool finished = false;
    bool complete = false;
    bool truncated_by_budget = false;
    uint64_t created_unix = 0;

    PipelineStats stats;
    BudgetSnapshot budget;
    CorpusWriterState writer;
    JsonValue dedup_state = JsonValue::object();

    JsonValue to_json() const;
    static bool from_json(const JsonValue& value, CheckpointState* out,
                          std::string* error = nullptr);
};

std::string checkpoint_path(const std::string& corpus_dir);

bool save_checkpoint(const std::string& corpus_dir, const CheckpointState& state,
                     std::string* error = nullptr);
bool load_checkpoint(const std::string& corpus_dir, CheckpointState* out,
                     std::string* error = nullptr);
bool checkpoint_exists(const std::string& corpus_dir);
bool remove_checkpoint(const std::string& corpus_dir, std::string* error = nullptr);

// Restores a BudgetTracker from a snapshot's counters and limits. The tracker
// consumes counters through its public API so restored state matches an
// uninterrupted run exactly.
void restore_budget_tracker(BudgetTracker* tracker, const BudgetSnapshot& snapshot);

}  // namespace qwan::pipeline
