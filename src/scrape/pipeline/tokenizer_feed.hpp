#pragma once

#include <cstdint>
#include <functional>
#include <memory>
#include <string>
#include <string_view>
#include <vector>

namespace qwan::pipeline {

// Tokenizer-agnostic feed hook consumed by the chunker, dedup quality stats,
// corpus token accounting and the instant-train handoff.
//
// `encode` writes token ids and, when available, byte boundary offsets with
// `offsets.size() == ids.size() + 1` (offsets[0] == 0, offsets.back() ==
// text.size()). Feeds that cannot provide offsets set
// `token_offsets_supported() == false`; the chunker then falls back to
// proportional byte/token splits while still respecting token budgets.
class TokenizerFeed {
public:
    virtual ~TokenizerFeed() = default;
    virtual std::string name() const = 0;
    virtual uint64_t vocab_size() const = 0;
    virtual bool token_offsets_supported() const { return false; }
    virtual bool encode(std::string_view text, std::vector<int32_t>* ids,
                        std::vector<uint32_t>* offsets,
                        std::string* error = nullptr) const = 0;

    bool encode_ids(std::string_view text, std::vector<int32_t>* ids,
                    std::string* error = nullptr) const {
        std::vector<uint32_t> offsets;
        return encode(text, ids, &offsets, error);
    }
    uint64_t count_tokens(std::string_view text) const {
        std::vector<int32_t> ids;
        std::string err;
        if (!encode_ids(text, &ids, &err)) {
            // Deterministic byte fallback when a hook fails mid-pipeline.
            return static_cast<uint64_t>(text.size());
        }
        return static_cast<uint64_t>(ids.size());
    }
};

// Deterministic byte tokenizer: tokens are raw bytes shifted by `id_offset`
// (default 0..255). Optional bos/eos ids wrap the sequence. This is the default
// tokenizer feed so corpus construction works with no trained tokenizer.
class ByteTokenizerFeed : public TokenizerFeed {
public:
    struct Config {
        uint32_t id_offset = 0;
        bool add_bos = false;
        bool add_eos = false;
        int32_t bos_id = 0;
        int32_t eos_id = 0;
    };

    ByteTokenizerFeed() = default;
    explicit ByteTokenizerFeed(Config config) : config_(config) {}

    std::string name() const override { return "byte"; }
    uint64_t vocab_size() const override {
        return static_cast<uint64_t>(config_.id_offset) + 256ULL;
    }
    bool token_offsets_supported() const override { return true; }
    bool encode(std::string_view text, std::vector<int32_t>* ids,
                std::vector<uint32_t>* offsets, std::string* /*error*/ = nullptr) const override;

    const Config& config() const { return config_; }

private:
    Config config_;
};

// Hook-based feed for BPE / Unigram / WordPiece or model-specific tokenizers.
// The callback returns ids and may optionally return byte boundary offsets.
class CallbackTokenizerFeed : public TokenizerFeed {
public:
    using EncodeFn = std::function<bool(std::string_view, std::vector<int32_t>*,
                                        std::vector<uint32_t>*, std::string*)>;

    CallbackTokenizerFeed(std::string name, uint64_t vocab_size, EncodeFn encode_fn,
                          bool offsets_supported = false)
        : name_(std::move(name)),
          vocab_size_(vocab_size),
          encode_fn_(std::move(encode_fn)),
          offsets_supported_(offsets_supported) {}

    std::string name() const override { return name_; }
    uint64_t vocab_size() const override { return vocab_size_; }
    bool token_offsets_supported() const override { return offsets_supported_; }
    bool encode(std::string_view text, std::vector<int32_t>* ids,
                std::vector<uint32_t>* offsets, std::string* error = nullptr) const override;

private:
    std::string name_;
    uint64_t vocab_size_ = 0;
    EncodeFn encode_fn_;
    bool offsets_supported_ = false;
};

std::unique_ptr<TokenizerFeed> make_byte_tokenizer_feed(ByteTokenizerFeed::Config config = {});

std::unique_ptr<TokenizerFeed> make_callback_tokenizer_feed(
    std::string name, uint64_t vocab_size, CallbackTokenizerFeed::EncodeFn encode_fn,
    bool offsets_supported = false);

// Utility used by chunker fallback paths: map a token index range to an
// approximate byte range using only text length and token count.
uint32_t approx_byte_for_token(uint32_t token_index, uint32_t token_count, size_t byte_len);

}  // namespace qwan::pipeline
