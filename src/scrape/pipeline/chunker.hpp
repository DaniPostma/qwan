#pragma once

#include "model.hpp"
#include "tokenizer_feed.hpp"

#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

namespace qwan::pipeline {

struct ChunkConfig {
    size_t max_chars = 1200;
    size_t min_chars = 80;
    size_t overlap_chars = 120;
    uint32_t max_tokens = 256;
    uint32_t min_tokens = 16;
    uint32_t overlap_tokens = 32;
    bool token_aware = true;
    bool prefer_sentence_boundary = true;
    bool keep_short_tail = true;
    uint32_t max_chunks_per_doc = 0;  // 0 = unlimited
};

bool validate_chunk_config(const ChunkConfig& config, std::string* error = nullptr);

// Deterministic, UTF-8-safe chunking with token/character budgets and overlap.
// Boundaries prefer paragraph/sentence ends, never split a UTF-8 code point,
// and always make forward progress. If `tokenizer` is null, a byte-level
// tokenization is used so token limits degrade to safe character limits.
std::vector<Chunk> chunk_document(const Document& doc, const ChunkConfig& config,
                                  const TokenizerFeed* tokenizer = nullptr,
                                  std::string* error = nullptr);

}  // namespace qwan::pipeline
