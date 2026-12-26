#pragma once

#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

namespace qwan::tokenizer {

enum class TokenizerType : uint8_t {
    BPE = 0,
    Unigram = 1,
};

enum class TokenType : uint8_t {
    Normal = 0,
    Unknown = 1,
    Control = 2,
    Byte = 3,
    UserDefined = 4,
};

struct SpecialTokens {
    int32_t unk_id = 0;
    int32_t bos_id = -1;
    int32_t eos_id = -1;
    int32_t pad_id = -1;
    int32_t mask_id = -1;

    std::string unk = "<unk>";
    std::string bos = "<s>";
    std::string eos = "</s>";
    std::string pad = "<pad>";
    std::string mask = "<mask>";

    void clear_ids() {
        unk_id = -1;
        bos_id = -1;
        eos_id = -1;
        pad_id = -1;
        mask_id = -1;
    }
};

struct TokenizerConfig {
    TokenizerType type = TokenizerType::BPE;
    SpecialTokens special;

    uint32_t vocab_size = 32000;
    uint32_t min_frequency = 2;
    uint32_t max_token_length = 32;

    bool byte_fallback = true;
    bool add_prefix_space = false;
    bool lowercase = false;
    bool use_special_tokens = true;

    uint32_t unigram_em_iters = 4;
    double unigram_prune_threshold = 1e-5;
    uint32_t unigram_seed_min_freq = 1;
    uint64_t seed = 0;
};

struct Token {
    int32_t id = 0;
    std::string text;
    uint32_t offset = 0;
    uint32_t length = 0;
    TokenType type = TokenType::Normal;
};

struct EncodingResult {
    std::vector<Token> tokens;
    std::vector<int32_t> ids;
    uint32_t original_length = 0;

    void finalize() {
        ids.clear();
        ids.reserve(tokens.size());
        for (const Token& t : tokens) {
            ids.push_back(t.id);
        }
    }

    size_t size() const { return tokens.size(); }
    bool empty() const { return tokens.empty(); }
};

using Document = EncodingResult;

struct ByteSpan {
    const uint8_t* data = nullptr;
    size_t size = 0;
};

}  // namespace qwan::tokenizer
