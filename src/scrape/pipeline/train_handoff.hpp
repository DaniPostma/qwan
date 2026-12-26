#pragma once

#include "corpus.hpp"
#include "tokenizer_feed.hpp"

#include <cstdint>
#include <functional>
#include <string>
#include <vector>

namespace qwan::pipeline {

// Corpus -> instant-train handoff configuration. Split selection is
// deterministic (hash of chunk id + seed) so train/validation assignment does
// not depend on iteration order or corpus size.
struct TrainHandoffConfig {
    uint32_t max_seq_length = 2048;
    double validation_split = 0.1;
    bool packing = true;
    bool append_eos = true;
    int32_t eos_token_id = -1;
    bool add_bos = false;
    int32_t bos_token_id = -1;
    bool truncate_long = false;
    uint32_t min_sequence_tokens = 2;
    uint64_t seed = 42;
};

bool validate_train_handoff_config(const TrainHandoffConfig& config,
                                   std::string* error = nullptr);

struct TrainingSequence {
    std::string chunk_id;
    std::string doc_id;
    std::vector<int32_t> token_ids;
    bool validation = false;
};

struct HandoffSplit {
    std::vector<TrainingSequence> train;
    std::vector<TrainingSequence> validation;
    uint64_t train_tokens = 0;
    uint64_t validation_tokens = 0;
    uint64_t chunks_seen = 0;
    uint64_t chunks_skipped_short = 0;

    uint64_t total_tokens() const { return train_tokens + validation_tokens; }
};

// Tokenizes corpus chunks (using stored token_ids when present, otherwise the
// supplied feed), assigns train/validation deterministically, optionally packs
// or splits sequences to max_seq_length, and returns ordered sequences.
bool build_train_handoff(const std::string& corpus_dir, const TokenizerFeed& tokenizer,
                         const TrainHandoffConfig& config, HandoffSplit* out,
                         std::string* error = nullptr);

// Writes an instant-train dataset directory:
//   handoff.json          schema qwan.train.handoff.v1 + metadata/checksums
//   train.u32             little-endian int32 token stream
//   train.idx             little-endian uint64 sequence offsets (count + 1)
//   validation.u32 / .idx (when validation sequences exist; files always exist)
// All files are written atomically.
bool write_train_handoff(const std::string& output_dir, const HandoffSplit& split,
                         const TrainHandoffConfig& config, const std::string& tokenizer_name,
                         uint64_t vocab_size, const std::string& corpus_id,
                         std::string* error = nullptr);

// Reads a handoff directory back into sequences for instant training/resume.
bool load_train_handoff(const std::string& handoff_dir, HandoffSplit* out,
                        std::string* error = nullptr);

// Convenience adapters for A12/A16/A33: direct sequence lists match what
// qwan::train::Trainer::set_train_data / set_eval_data accept; callback
// emission streams without an intermediate copy.
std::vector<std::vector<int32_t>> to_trainer_sequences(const HandoffSplit& split,
                                                       bool validation);
bool emit_sequences(const HandoffSplit& split, bool validation,
                    const std::function<bool(const std::vector<int32_t>&)>& consumer,
                    std::string* error = nullptr);

// Cursor-based feeder for training loops / studio dashboards.
class InstantTrainFeed {
public:
    InstantTrainFeed() = default;
    explicit InstantTrainFeed(HandoffSplit split);

    bool load(const std::string& handoff_dir, std::string* error = nullptr);
    void reset();
    bool next_train(std::vector<int32_t>* out);
    bool next_validation(std::vector<int32_t>* out);
    bool next_train_batch(size_t batch_size, std::vector<std::vector<int32_t>>* out);
    bool next_validation_batch(size_t batch_size, std::vector<std::vector<int32_t>>* out);
    size_t remaining_train() const;
    size_t remaining_validation() const;
    const HandoffSplit& split() const { return split_; }

private:
    HandoffSplit split_;
    size_t train_cursor_ = 0;
    size_t validation_cursor_ = 0;
};

}  // namespace qwan::pipeline
