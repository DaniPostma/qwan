#pragma once

#include "budget.hpp"
#include "chunker.hpp"
#include "dedup.hpp"
#include "json.hpp"
#include "manifest.hpp"
#include "model.hpp"
#include "quality.hpp"
#include "train_handoff.hpp"

#include <cstdint>
#include <string>

namespace qwan::pipeline {

// Serialization helpers for individual pipeline stage configurations. They are
// shared by the checkpoint/settings loaders and by callers that want to persist
// a partial configuration snapshot.
JsonValue clean_config_to_json(const CleanConfig& config);
bool clean_config_from_json(const JsonValue& value, CleanConfig* out,
                            std::string* error = nullptr);

JsonValue chunk_config_to_json(const ChunkConfig& config);
bool chunk_config_from_json(const JsonValue& value, ChunkConfig* out,
                            std::string* error = nullptr);

JsonValue dedup_config_to_json(const DedupConfig& config);
bool dedup_config_from_json(const JsonValue& value, DedupConfig* out,
                            std::string* error = nullptr);

JsonValue quality_config_to_json(const QualityConfig& config);
bool quality_config_from_json(const JsonValue& value, QualityConfig* out,
                              std::string* error = nullptr);

JsonValue budget_config_to_json(const BudgetConfig& config);
bool budget_config_from_json(const JsonValue& value, BudgetConfig* out,
                             std::string* error = nullptr);

JsonValue train_handoff_config_to_json(const TrainHandoffConfig& config);
bool train_handoff_config_from_json(const JsonValue& value, TrainHandoffConfig* out,
                                    std::string* error = nullptr);

// Complete pipeline settings. `from_json` accepts two shapes:
//
//   1. The canonical snapshot emitted by `to_json` (direct stage objects such
//      as "clean", "chunk", "dedup", "quality", "shard", "budget", "handoff").
//   2. A QWAN project configuration using schema/qwan.schema.json paths, e.g.
//      training.data.max_seq_length, training.checkpoints.seed,
//      model.vocabulary.*, io.safety.*, io.files.overwrite, io.formats.json_indent.
//
// Schema-mapped values are applied first, then direct stage keys/objects
// override them. This makes a saved settings snapshot round-trip exactly while
// still allowing a project config file to drive the pipeline.
struct PipelineSettings {
    CleanConfig clean;
    ChunkConfig chunk;
    DedupConfig dedup;
    QualityConfig quality;
    ShardConfig shard;
    BudgetConfig budget;
    TrainHandoffConfig handoff;

    std::string tokenizer_name = "byte";
    uint64_t vocab_size = 256;
    int64_t bos_token_id = -1;
    int64_t eos_token_id = -1;
    bool add_bos = false;
    bool add_eos = false;
    uint64_t seed = 42;

    bool verify_shards = true;
    bool checkpoint_enabled = true;
    bool resume = true;
    uint64_t checkpoint_every_documents = 1;

    JsonValue to_json() const;
    static bool from_json(const JsonValue& value, PipelineSettings* out,
                          std::string* error = nullptr);

    static bool load_file(const std::string& path, PipelineSettings* out,
                          std::string* error = nullptr);
    bool save_file(const std::string& path, std::string* error = nullptr) const;

    bool validate(std::string* error = nullptr) const;

    // Deterministic SHA-256 of the canonical settings snapshot. Used to guard
    // checkpoint resume against configuration changes.
    std::string fingerprint() const;
};

}  // namespace qwan::pipeline
