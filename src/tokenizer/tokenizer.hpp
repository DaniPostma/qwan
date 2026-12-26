#pragma once

#include "tokenizer_types.hpp"
#include "vocab_table.hpp"

#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

namespace qwan::tokenizer {

class Tokenizer {
public:
    Tokenizer();
    explicit Tokenizer(const TokenizerConfig& config);

    // Training entry points. The static forms return a trained tokenizer;
    // train_model replaces this tokenizer's state.
    static Tokenizer train(const std::vector<std::string>& corpus,
                           const TokenizerConfig& config);
    static Tokenizer train_bpe(const std::vector<std::string>& corpus,
                               const TokenizerConfig& config);
    static Tokenizer train_unigram(const std::vector<std::string>& corpus,
                                   const TokenizerConfig& config);
    void train_model(const std::vector<std::string>& corpus,
                     const TokenizerConfig& config);

    // Encoding. add_special_tokens wraps with bos/eos when those special ids
    // are configured and use_special_tokens is enabled. Special-token strings
    // found in the input text are protected and emitted as single control
    // tokens using deterministic longest-match. Token offsets/lengths are byte
    // offsets into the original UTF-8 input.
    EncodingResult encode(const std::string& text, bool add_special_tokens = true) const;
    std::vector<int32_t> encode_ids(const std::string& text,
                                    bool add_special_tokens = true) const;
    std::vector<EncodingResult> encode_batch(const std::vector<std::string>& texts,
                                             bool add_special_tokens = true) const;

    // Decoding. Control tokens (and unknown tokens) are skipped when
    // skip_special_tokens is true.
    std::string decode(const std::vector<int32_t>& ids,
                       bool skip_special_tokens = true) const;
    std::string decode(const EncodingResult& encoding,
                       bool skip_special_tokens = true) const;

    // Deterministic self-contained binary section serialization.
    std::vector<uint8_t> serialize() const;
    bool deserialize(const uint8_t* data, size_t size, std::string* error = nullptr);
    bool deserialize(ByteSpan bytes, std::string* error = nullptr);
    static Tokenizer from_bytes(const uint8_t* data, size_t size);
    static Tokenizer from_bytes(ByteSpan bytes);

    bool save(const std::string& path, std::string* error = nullptr) const;
    bool load(const std::string& path, std::string* error = nullptr);

    TokenizerType type() const { return config_.type; }
    const TokenizerConfig& config() const { return config_; }
    const SpecialTokens& special_tokens() const { return config_.special; }
    void set_special_tokens(const SpecialTokens& special);

    const VocabTable& vocab() const { return vocab_; }
    const VocabTable& vocabulary() const { return vocab_; }
    VocabTable& vocab() { return vocab_; }
    VocabTable& vocabulary() { return vocab_; }

    size_t vocab_size() const { return vocab_.size(); }
    int32_t token_to_id(const std::string& token) const;
    bool id_to_token(int32_t id, std::string& out) const;
    std::string id_to_token(int32_t id) const;
    std::vector<std::string> vocabulary_strings() const;

    bool validate(std::string* error = nullptr) const;

private:
    void append_token(EncodingResult& out,
                      int32_t id,
                      uint32_t offset,
                      uint32_t length) const;

    TokenizerConfig config_;
    VocabTable vocab_;
};

}  // namespace qwan::tokenizer
