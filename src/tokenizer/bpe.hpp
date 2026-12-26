#pragma once

#include "tokenizer_types.hpp"
#include "vocab_table.hpp"

#include <cstddef>
#include <string>
#include <vector>

namespace qwan::tokenizer::bpe {

// Creates special Control/Unknown entries plus the 256 token byte alphabet.
void initialize_vocab(TokenizerConfig& config, VocabTable& vocab);

// Trains byte-level BPE merges from word-frequency pre-tokenization.
// Special-token spans are skipped (protected) and never merged.
void train(const std::vector<std::string>& corpus,
           TokenizerConfig& config,
           VocabTable& vocab);

void encode_segment(const TokenizerConfig& config,
                    const VocabTable& vocab,
                    const std::string& segment,
                    size_t base_offset,
                    std::vector<Token>& out);

std::string decode_ids(const TokenizerConfig& config,
                       const VocabTable& vocab,
                       const std::vector<int32_t>& ids,
                       bool skip_special_tokens);

}  // namespace qwan::tokenizer::bpe
