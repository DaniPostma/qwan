#include "tokenizer_feed.hpp"

namespace qwan::pipeline {

bool ByteTokenizerFeed::encode(std::string_view text, std::vector<int32_t>* ids,
                               std::vector<uint32_t>* offsets,
                               std::string* /*error*/) const {
    if (!ids) return false;
    ids->clear();
    if (offsets) offsets->clear();
    const size_t n = text.size();
    const size_t extra = (config_.add_bos ? 1 : 0) + (config_.add_eos ? 1 : 0);
    ids->reserve(n + extra);
    if (offsets) offsets->reserve(n + extra + 1);
    if (config_.add_bos) {
        ids->push_back(config_.bos_id);
        if (offsets) offsets->push_back(0);
    }
    for (size_t i = 0; i < n; ++i) {
        int32_t id = static_cast<int32_t>(config_.id_offset) +
                     static_cast<int32_t>(static_cast<unsigned char>(text[i]));
        ids->push_back(id);
        if (offsets) offsets->push_back(static_cast<uint32_t>(i));
    }
    if (config_.add_eos) {
        ids->push_back(config_.eos_id);
        if (offsets) offsets->push_back(static_cast<uint32_t>(n));
    }
    if (offsets) offsets->push_back(static_cast<uint32_t>(n));
    return true;
}

bool CallbackTokenizerFeed::encode(std::string_view text, std::vector<int32_t>* ids,
                                   std::vector<uint32_t>* offsets,
                                   std::string* error) const {
    if (!ids) return false;
    ids->clear();
    if (offsets) offsets->clear();
    if (!encode_fn_) {
        if (error) *error = "callback tokenizer feed has no encode function";
        return false;
    }
    std::string local_error;
    if (!encode_fn_(text, ids, offsets, &local_error)) {
        if (error) *error = local_error.empty() ? "callback tokenizer encode failed" : local_error;
        return false;
    }
    if (offsets && offsets_supported_) {
        if (offsets->size() != ids->size() + 1) {
            if (error) *error = "callback tokenizer returned inconsistent offsets";
            return false;
        }
        if (!offsets->empty() && offsets->back() != text.size()) {
            if (error) *error = "callback tokenizer offsets do not cover input";
            return false;
        }
    } else if (offsets) {
        offsets->clear();
    }
    return true;
}

std::unique_ptr<TokenizerFeed> make_byte_tokenizer_feed(ByteTokenizerFeed::Config config) {
    return std::unique_ptr<TokenizerFeed>(new ByteTokenizerFeed(config));
}

std::unique_ptr<TokenizerFeed> make_callback_tokenizer_feed(
    std::string name, uint64_t vocab_size, CallbackTokenizerFeed::EncodeFn encode_fn,
    bool offsets_supported) {
    return std::unique_ptr<TokenizerFeed>(new CallbackTokenizerFeed(
        std::move(name), vocab_size, std::move(encode_fn), offsets_supported));
}

uint32_t approx_byte_for_token(uint32_t token_index, uint32_t token_count, size_t byte_len) {
    if (token_count == 0) return static_cast<uint32_t>(byte_len);
    if (token_index >= token_count) return static_cast<uint32_t>(byte_len);
    uint64_t num = static_cast<uint64_t>(byte_len) * static_cast<uint64_t>(token_index);
    return static_cast<uint32_t>(num / token_count);
}

}  // namespace qwan::pipeline
