#pragma once

#include "manifest.hpp"
#include "model.hpp"

#include <cstdint>
#include <fstream>
#include <functional>
#include <set>
#include <string>
#include <vector>

namespace qwan::pipeline {

// Serializable writer state used by checkpoints. It captures completed shard
// descriptors plus the in-progress shard's byte count, counters and SHA-256
// mid-state so resume can truncate any un-checkpointed tail and continue
// byte-for-byte deterministically.
struct CorpusWriterState {
    bool shard_open = false;
    uint32_t current_shard_index = 0;
    uint64_t shard_chunks = 0;
    uint64_t shard_tokens = 0;
    uint64_t shard_bytes = 0;
    std::vector<std::string> shard_doc_ids;
    Sha256State shard_sha;
    std::vector<ShardInfo> completed_shards;

    JsonValue to_json() const;
    static bool from_json(const JsonValue& value, CorpusWriterState* out,
                          std::string* error = nullptr);
};

class CorpusWriter {
public:
    CorpusWriter(std::string output_dir, ShardConfig config);

    const std::string& output_dir() const { return output_dir_; }
    const ShardConfig& config() const { return config_; }

    // Starts a fresh corpus (removing stale partial shards if present).
    bool begin(std::string* error = nullptr);
    // Restores writer state from a checkpoint (truncating un-checkpointed bytes).
    bool restore(const CorpusWriterState& state, std::string* error = nullptr);

    bool append(const Chunk& chunk, std::string* error = nullptr);
    bool flush(std::string* error = nullptr);

    CorpusWriterState state() const;
    const std::vector<ShardInfo>& completed_shards() const { return completed_; }
    bool shard_open() const { return shard_open_; }
    uint64_t current_shard_chunks() const { return shard_chunks_; }
    uint64_t current_shard_bytes() const { return shard_bytes_; }

    // Closes the active shard, fills manifest shards/totals/corpus_id and writes
    // manifest.json atomically.
    bool finalize(Manifest& manifest, std::string* error = nullptr);
    void abort();

    static std::string encode_record(const Chunk& chunk, const ShardConfig& config);
    static uint64_t estimate_record_bytes(const Chunk& chunk, const ShardConfig& config);

private:
    bool open_partial(uint32_t index, std::string* error);
    bool close_current_shard(std::string* error);
    std::string partial_path(uint32_t index) const;
    std::string final_path(uint32_t index) const;

    std::string output_dir_;
    ShardConfig config_;
    std::ofstream out_;
    bool shard_open_ = false;
    uint32_t current_shard_index_ = 0;
    uint64_t shard_chunks_ = 0;
    uint64_t shard_tokens_ = 0;
    uint64_t shard_bytes_ = 0;
    std::set<std::string> shard_doc_ids_;
    Sha256State shard_sha_;
    std::vector<ShardInfo> completed_;
};

class CorpusReader {
public:
    CorpusReader() = default;

    bool open(const std::string& corpus_dir, bool verify_checksums = false,
              std::string* error = nullptr);
    const std::string& dir() const { return dir_; }
    const Manifest& manifest() const { return manifest_; }

    // Streams chunks in manifest/shard/line order. Callback returning false
    // stops iteration successfully.
    bool for_each_chunk(const std::function<bool(const Chunk&)>& callback,
                        std::string* error = nullptr) const;

    // Full integrity verification: shard size/sha256, JSONL parsing, chunk hash,
    // token/chunk counts and manifest totals.
    bool verify(std::string* error = nullptr) const;

private:
    std::string dir_;
    Manifest manifest_;
};

struct CorpusInspection {
    std::string corpus_dir;
    Manifest manifest;
    bool manifest_ok = false;
    bool valid = false;
    uint64_t shards_checked = 0;
    uint64_t chunks_checked = 0;
    uint64_t tokens_checked = 0;
    uint64_t bytes_checked = 0;
    std::vector<Diagnostic> issues;
};

CorpusInspection inspect_corpus(const std::string& corpus_dir, bool verify_checksums = true);
JsonValue inspection_to_json(const CorpusInspection& report);
std::string render_inspection_text(const CorpusInspection& report);

// Export helpers write atomically (temp sibling + rename).
bool export_corpus_jsonl(const std::string& corpus_dir, const std::string& output_path,
                         bool include_text = true, bool include_token_ids = false,
                         std::string* error = nullptr);
bool export_corpus_text(const std::string& corpus_dir, const std::string& output_path,
                        std::string* error = nullptr);

// Convenience validation helper shared by CI/tests.
bool verify_corpus(const std::string& corpus_dir, std::string* error = nullptr);

}  // namespace qwan::pipeline
