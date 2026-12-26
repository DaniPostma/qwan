#pragma once

#include "vocab_table.hpp"

#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

namespace qwan::tokenizer::text {

struct Chunk {
    std::string text;
    size_t offset = 0;
};

struct SpecialMatch {
    size_t pos = 0;
    size_t len = 0;
    int32_t id = -1;
};

// Deterministic coarse pre-tokenization: runs of whitespace, runs of
// punctuation, and runs of other codepoints (letters/digits/symbols). Invalid
// UTF-8 bytes are preserved as their own single-byte "other" runs.
std::vector<Chunk> pretokenize(const std::string& segment, bool lowercase);

bool match_special_at(const std::string& text,
                      size_t pos,
                      const SpecialTokens& special,
                      const VocabTable& vocab,
                      int32_t& id,
                      size_t& len);

std::vector<SpecialMatch> scan_specials(const std::string& text,
                                        const SpecialTokens& special,
                                        const VocabTable& vocab,
                                        bool enabled);

std::vector<std::string> split_non_special(const std::string& text,
                                           const SpecialTokens& special,
                                           const VocabTable& vocab,
                                           bool enabled);

}  // namespace qwan::tokenizer::text
