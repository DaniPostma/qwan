#include "tokenizer.hpp"
#include "bpe.hpp"
#include "text_utils.hpp"
#include "tokenizer_io.hpp"
#include "unigram.hpp"

#include <cstdint>
#include <fstream>
#include <limits>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

namespace qwan::tokenizer {

Tokenizer::Tokenizer() = default;

Tokenizer::Tokenizer(const TokenizerConfig& config) : config_(config) {}

Tokenizer Tokenizer::train(const std::vector<std::string>& corpus,
                           const TokenizerConfig& config) {
    if (config.type == TokenizerType::BPE) {
        return train_bpe(corpus, config);
    }
    return train_unigram(corpus, config);
}

Tokenizer Tokenizer::train_bpe(const std::vector<std::string>& corpus,
                               const TokenizerConfig& config) {
    Tokenizer t;
    TokenizerConfig cfg = config;
    cfg.type = TokenizerType::BPE;
    bpe::train(corpus, cfg, t.vocab_);
    t.config_ = std::move(cfg);
    return t;
}

Tokenizer Tokenizer::train_unigram(const std::vector<std::string>& corpus,
                                   const TokenizerConfig& config) {
    Tokenizer t;
    TokenizerConfig cfg = config;
    cfg.type = TokenizerType::Unigram;
    unigram::train(corpus, cfg, t.vocab_);
    t.config_ = std::move(cfg);
    return t;
}

void Tokenizer::train_model(const std::vector<std::string>& corpus,
                            const TokenizerConfig& config) {
    *this = train(corpus, config);
}

void Tokenizer::append_token(EncodingResult& out,
                             int32_t id,
                             uint32_t offset,
                             uint32_t length) const {
    Token t;
    t.id = id;
    t.offset = offset;
    t.length = length;
    const VocabEntry* e = vocab_.entry(id);
    if (e) {
        t.text = e->token;
        t.type = e->type;
    } else {
        t.text.clear();
        t.type = TokenType::Unknown;
    }
    out.tokens.push_back(std::move(t));
}

EncodingResult Tokenizer::encode(const std::string& text, bool add_special_tokens) const {
    EncodingResult out;
    if (text.size() > static_cast<size_t>(std::numeric_limits<uint32_t>::max())) {
        throw std::length_error("input text too large for uint32 offsets");
    }
    out.original_length = static_cast<uint32_t>(text.size());
    if (vocab_.empty()) {
        return out;
    }

    const bool specials_on = config_.use_special_tokens;
    if (add_special_tokens && specials_on && config_.special.bos_id >= 0) {
        append_token(out, config_.special.bos_id, 0, 0);
    }

    size_t cursor = 0;
    while (cursor < text.size()) {
        int32_t sid = -1;
        size_t slen = 0;
        if (specials_on &&
            text::match_special_at(text, cursor, config_.special, vocab_, sid, slen) &&
            slen > 0) {
            append_token(out, sid, static_cast<uint32_t>(cursor),
                         static_cast<uint32_t>(slen));
            cursor += slen;
            continue;
        }

        size_t next = text.size();
        if (specials_on) {
            for (size_t p = cursor + 1; p < text.size(); ++p) {
                int32_t pid = -1;
                size_t plen = 0;
                if (text::match_special_at(text, p, config_.special, vocab_, pid, plen) &&
                    plen > 0) {
                    next = p;
                    break;
                }
            }
        }
        std::string segment = text.substr(cursor, next - cursor);
        if (config_.type == TokenizerType::BPE) {
            bpe::encode_segment(config_, vocab_, segment, cursor, out.tokens);
        } else {
            unigram::encode_segment(config_, vocab_, segment, cursor, out.tokens);
        }
        cursor = next;
    }

    if (add_special_tokens && specials_on && config_.special.eos_id >= 0) {
        append_token(out, config_.special.eos_id,
                     static_cast<uint32_t>(text.size()), 0);
    }
    out.finalize();
    return out;
}

std::vector<int32_t> Tokenizer::encode_ids(const std::string& text,
                                           bool add_special_tokens) const {
    return encode(text, add_special_tokens).ids;
}

std::vector<EncodingResult> Tokenizer::encode_batch(
    const std::vector<std::string>& texts, bool add_special_tokens) const {
    std::vector<EncodingResult> results;
    results.reserve(texts.size());
    for (const std::string& text : texts) {
        results.push_back(encode(text, add_special_tokens));
    }
    return results;
}

std::string Tokenizer::decode(const std::vector<int32_t>& ids,
                              bool skip_special_tokens) const {
    if (config_.type == TokenizerType::BPE) {
        return bpe::decode_ids(config_, vocab_, ids, skip_special_tokens);
    }
    return unigram::decode_ids(config_, vocab_, ids, skip_special_tokens);
}

std::string Tokenizer::decode(const EncodingResult& encoding,
                              bool skip_special_tokens) const {
    return decode(encoding.ids, skip_special_tokens);
}

std::vector<uint8_t> Tokenizer::serialize() const {
    std::string err;
    if (!validate(&err)) {
        throw std::runtime_error("cannot serialize invalid tokenizer: " + err);
    }
    return io::encode_section(config_, vocab_);
}

bool Tokenizer::deserialize(const uint8_t* data, size_t size, std::string* error) {
    TokenizerConfig cfg;
    VocabTable vocab;
    if (!io::decode_section(data, size, cfg, vocab, error)) {
        return false;
    }
    config_ = std::move(cfg);
    vocab_ = std::move(vocab);
    return true;
}

bool Tokenizer::deserialize(ByteSpan bytes, std::string* error) {
    return deserialize(bytes.data, bytes.size, error);
}

Tokenizer Tokenizer::from_bytes(const uint8_t* data, size_t size) {
    Tokenizer t;
    std::string err;
    if (!t.deserialize(data, size, &err)) {
        throw std::runtime_error("failed to deserialize tokenizer: " + err);
    }
    return t;
}

Tokenizer Tokenizer::from_bytes(ByteSpan bytes) {
    return from_bytes(bytes.data, bytes.size);
}

bool Tokenizer::save(const std::string& path, std::string* error) const {
    std::vector<uint8_t> bytes;
    try {
        bytes = serialize();
    } catch (const std::exception& ex) {
        if (error) *error = ex.what();
        return false;
    }
    std::ofstream out(path, std::ios::binary | std::ios::trunc);
    if (!out) {
        if (error) *error = "cannot open tokenizer file for writing: " + path;
        return false;
    }
    if (!bytes.empty()) {
        out.write(reinterpret_cast<const char*>(bytes.data()),
                  static_cast<std::streamsize>(bytes.size()));
    }
    if (!out) {
        if (error) *error = "failed writing tokenizer file: " + path;
        return false;
    }
    return true;
}

bool Tokenizer::load(const std::string& path, std::string* error) {
    std::ifstream in(path, std::ios::binary | std::ios::ate);
    if (!in) {
        if (error) *error = "cannot open tokenizer file: " + path;
        return false;
    }
    std::streamoff len = in.tellg();
    if (len < 0) {
        if (error) *error = "cannot determine tokenizer file size: " + path;
        return false;
    }
    if (static_cast<uint64_t>(len) >
        static_cast<uint64_t>(std::numeric_limits<size_t>::max())) {
        if (error) *error = "tokenizer file too large";
        return false;
    }
    in.seekg(0, std::ios::beg);
    std::vector<uint8_t> bytes(static_cast<size_t>(len));
    if (!bytes.empty()) {
        in.read(reinterpret_cast<char*>(bytes.data()),
                static_cast<std::streamsize>(bytes.size()));
        if (!in) {
            if (error) *error = "failed reading tokenizer file: " + path;
            return false;
        }
    }
    return deserialize(bytes.data(), bytes.size(), error);
}

void Tokenizer::set_special_tokens(const SpecialTokens& special) {
    config_.special = special;
    vocab_.ensure_special_tokens(config_.special);
}

int32_t Tokenizer::token_to_id(const std::string& token) const {
    return vocab_.find(token);
}

bool Tokenizer::id_to_token(int32_t id, std::string& out) const {
    const VocabEntry* e = vocab_.entry(id);
    if (!e) return false;
    out = e->token;
    return true;
}

std::string Tokenizer::id_to_token(int32_t id) const {
    const VocabEntry* e = vocab_.entry(id);
    return e ? e->token : std::string();
}

std::vector<std::string> Tokenizer::vocabulary_strings() const {
    std::vector<std::string> out;
    out.reserve(vocab_.size());
    for (const VocabEntry& e : vocab_.entries()) {
        out.push_back(e.token);
    }
    return out;
}

bool Tokenizer::validate(std::string* error) const {
    return vocab_.validate(config_, config_.special, error);
}

}  // namespace qwan::tokenizer
