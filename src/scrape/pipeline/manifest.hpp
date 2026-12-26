#pragma once

#include "json.hpp"
#include "types.hpp"

#include <cstdint>
#include <string>
#include <vector>

namespace qwan::pipeline {

struct ShardConfig {
    uint32_t max_chunks_per_shard = 4096;
    uint64_t max_bytes_per_shard = 64ULL * 1024ULL * 1024ULL;
    bool store_text = true;
    bool store_token_ids = false;
    bool fsync = true;
    bool overwrite = false;
    int json_indent = 0;
};

struct ShardInfo {
    uint32_t index = 0;
    std::string path;  // relative to corpus directory, e.g. shards/shard-00000.jsonl
    uint64_t byte_size = 0;
    std::string sha256;
    uint64_t chunks = 0;
    uint64_t tokens = 0;
    uint64_t documents = 0;
};

struct Manifest {
    std::string schema = kCorpusManifestSchema;
    uint32_t format_version = 1;
    std::string corpus_id;
    std::string pipeline_version = kPipelineVersion;
    uint64_t created_unix = 0;
    std::string tokenizer_name = "byte";
    uint64_t vocab_size = 256;
    bool complete = false;
    bool truncated_by_budget = false;
    uint64_t document_count = 0;
    uint64_t chunk_count = 0;
    uint64_t token_count = 0;
    uint64_t total_bytes = 0;
    ShardConfig shard_config;
    JsonValue settings;  // pipeline settings snapshot (deterministic JSON object)
    PipelineStats stats;
    std::vector<ShardInfo> shards;

    JsonValue to_json() const;
    static bool from_json(const JsonValue& value, Manifest* out, std::string* error = nullptr);
    bool validate(std::string* error = nullptr) const;
};

JsonValue shard_config_to_json(const ShardConfig& cfg);
bool shard_config_from_json(const JsonValue& value, ShardConfig* out,
                            std::string* error = nullptr);
JsonValue stats_to_json(const PipelineStats& stats);
bool stats_from_json(const JsonValue& value, PipelineStats* out,
                     std::string* error = nullptr);
JsonValue shard_info_to_json(const ShardInfo& info);
bool shard_info_from_json(const JsonValue& value, ShardInfo* out,
                          std::string* error = nullptr);

std::string compute_corpus_id(const Manifest& manifest);
std::string manifest_digest(const Manifest& manifest);
std::string shard_relative_path(uint32_t index);
bool write_manifest_file(const std::string& corpus_dir, const Manifest& manifest,
                         bool atomic = true, std::string* error = nullptr);
bool read_manifest_file(const std::string& corpus_dir, Manifest* out,
                        std::string* error = nullptr);

}  // namespace qwan::pipeline
