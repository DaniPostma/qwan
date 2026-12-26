#pragma once

// A12 (Run 3) — Deterministic tokenizer, token chunking and keyword selection
// for one-pass knowledge compilation.

#include "types.hpp"

#include <cstddef>
#include <cstdint>
#include <map>
#include <string>
#include <vector>

namespace qwan::train::onepass {

bool validate_chunking_config(const ChunkingConfig& cfg, std::string* error = nullptr);

// Self-contained word tokenizer used when OnePassConfig::tokenizer is empty.
// ASCII words are lowercased; UTF-8 bytes >= 0x80 are treated as word bytes;
// punctuation/whitespace delimit tokens. Ids 0..first_token_id-1 are reserved
// for special tokens. unseen words are added in first-encounter order until
// the vocab is full, then mapped deterministically into the remaining range
// with FNV-1a hashing, so tokenization never fails and a single corpus pass
// yields stable ids once ingestion finishes.
class HashingTokenizer {
public:
    explicit HashingTokenizer(uint32_t vocab_size = 512, uint32_t first_token_id = 4);

    std::vector<int32_t> tokenize(const std::string& text) const;
    uint32_t vocab_size() const { return vocab_size_; }
    uint32_t first_token_id() const { return first_token_id_; }
    std::size_t learned_words() const { return word_to_id_.size(); }
    const std::vector<int32_t>& stopword_ids() const { return stopword_ids_; }
    static bool is_stopword(const std::string& lowercase_word);

private:
    uint32_t vocab_size_ = 0;
    uint32_t first_token_id_ = 4;
    mutable std::map<std::string, int32_t> word_to_id_;
    mutable std::map<int32_t, bool> stopword_seen_;
    mutable std::vector<int32_t> stopword_ids_;

    int32_t assign_id(const std::string& word) const;
};

// Splits `tokens` into overlapping fixed-size chunks. Difficulty is
//   length/chunk_tokens + 0.25 * distinct_tokens/length
// (lower is easier). Optional prepend/append token ids wrap every chunk.
std::vector<TokenChunk> chunk_tokens(const std::vector<int32_t>& tokens, uint64_t document_index,
                                     double document_weight, const ChunkingConfig& cfg,
                                     std::string* error = nullptr);

// Deterministic keyword positions for KnowledgePrediction. Tokens whose ids
// appear in `excluded_ids` (special/pad/mask/stopword ids) are ignored.
// Distinct candidate ids are ranked by frequency descending, then first
// position ascending; the first occurrence of each of the top `max_keywords`
// ids is returned in ascending position order.
std::vector<uint32_t> extract_keyword_positions(const std::vector<int32_t>& tokens,
                                                uint32_t max_keywords,
                                                const std::vector<int32_t>& excluded_ids);

}  // namespace qwan::train::onepass
