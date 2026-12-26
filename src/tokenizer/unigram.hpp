#pragma once

#include "tokenizer_types.hpp"
#include "vocab_table.hpp"

#include <cstddef>
#include <string>
#include <vector>

namespace qwan::tokenizer::unigram {

void initialize_vocab(TokenizerConfig& config, VocabTable& vocab);

// Trains a unigram LM: substring seeds -> EM re-estimation -> log-probability
// pruning -> deterministic rebuilding of vocab (specials + byte fallback +
// kept normal tokens).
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

}  // namespace qwan::tokenizer::unigram
