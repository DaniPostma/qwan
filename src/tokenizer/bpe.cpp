#include "bpe.hpp"
#include "text_utils.hpp"
#include "unicode.hpp"

#include <algorithm>
#include <cstdint>
#include <limits>
#include <map>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

namespace qwan::tokenizer::bpe {

namespace {

struct TrainWord {
    std::vector<int32_t> symbols;
    uint64_t freq = 0;
};

}  // namespace

void initialize_vocab(TokenizerConfig& config, VocabTable& vocab) {
    vocab.clear();
    if (config.special.unk.empty()) config.special.unk = "<unk>";
    vocab.ensure_special_tokens(config.special);
    for (unsigned b = 0; b < 256; ++b) {
        std::string tok = unicode::byte_to_unicode_string(static_cast<uint8_t>(b));
        if (vocab.find(tok) >= 0) {
            throw std::invalid_argument(
                "special token collides with byte-level alphabet");
        }
        vocab.add_token(tok, TokenType::Byte, 0.0);
    }
}

void train(const std::vector<std::string>& corpus,
           TokenizerConfig& config,
           VocabTable& vocab) {
    initialize_vocab(config, vocab);

    int32_t byte_ids[256];
    for (unsigned b = 0; b < 256; ++b) {
        std::string tok = unicode::byte_to_unicode_string(static_cast<uint8_t>(b));
        byte_ids[b] = vocab.find(tok);
        if (byte_ids[b] < 0) {
            throw std::runtime_error("internal error: missing byte token");
        }
    }

    std::map<std::string, uint64_t> word_freq;
    for (const std::string& text : corpus) {
        std::vector<std::string> segments = text::split_non_special(
            text, config.special, vocab, config.use_special_tokens);
        for (const std::string& seg : segments) {
            std::vector<text::Chunk> chunks = text::pretokenize(seg, config.lowercase);
            for (const text::Chunk& c : chunks) {
                if (!c.text.empty()) word_freq[c.text] += 1;
            }
        }
    }

    std::vector<TrainWord> words;
    words.reserve(word_freq.size());
    for (const auto& kv : word_freq) {
        TrainWord w;
        w.freq = kv.second;
        w.symbols.reserve(kv.first.size());
        for (unsigned char b : kv.first) {
            w.symbols.push_back(byte_ids[b]);
        }
        words.push_back(std::move(w));
    }

    const size_t max_vocab = config.vocab_size;
    const size_t max_token_len = config.max_token_length;

    while (vocab.size() < max_vocab) {
        std::map<uint64_t, uint64_t> pair_counts;
        for (const TrainWord& w : words) {
            for (size_t i = 0; i + 1 < w.symbols.size(); ++i) {
                uint64_t key = (static_cast<uint64_t>(
                                    static_cast<uint32_t>(w.symbols[i])) << 32) |
                               static_cast<uint64_t>(
                                   static_cast<uint32_t>(w.symbols[i + 1]));
                pair_counts[key] += w.freq;
            }
        }
        if (pair_counts.empty()) break;

        bool found = false;
        uint64_t best_count = 0;
        int32_t best_l = -1;
        int32_t best_r = -1;
        std::string best_ls;
        std::string best_rs;
        std::string best_concat;

        for (const auto& kv : pair_counts) {
            uint64_t count = kv.second;
            if (count < config.min_frequency) continue;
            int32_t l = static_cast<int32_t>(static_cast<uint32_t>(kv.first >> 32));
            int32_t r = static_cast<int32_t>(static_cast<uint32_t>(kv.first & 0xFFFFFFFFu));
            const std::string* ls = vocab.token(l);
            const std::string* rs = vocab.token(r);
            if (!ls || !rs) continue;
            std::string concat = *ls + *rs;
            if (max_token_len > 0 && concat.size() > max_token_len) continue;
            if (vocab.find(concat) >= 0) continue;

            bool better = false;
            if (!found || count > best_count) {
                better = true;
            } else if (count == best_count) {
                if (*ls < best_ls) {
                    better = true;
                } else if (*ls == best_ls) {
                    if (*rs < best_rs) {
                        better = true;
                    } else if (*rs == best_rs) {
                        if (l < best_l || (l == best_l && r < best_r)) better = true;
                    }
                }
            }
            if (better) {
                found = true;
                best_count = count;
                best_l = l;
                best_r = r;
                best_ls = *ls;
                best_rs = *rs;
                best_concat = std::move(concat);
            }
        }
        if (!found) break;

        int32_t result = vocab.add_token(best_concat, TokenType::Normal, 0.0);
        int32_t rank = static_cast<int32_t>(vocab.merges().size());
        vocab.add_merge(best_l, best_r, result, rank);

        for (TrainWord& w : words) {
            if (w.symbols.size() < 2) continue;
            std::vector<int32_t> next;
            next.reserve(w.symbols.size());
            for (size_t i = 0; i < w.symbols.size();) {
                if (i + 1 < w.symbols.size() &&
                    w.symbols[i] == best_l && w.symbols[i + 1] == best_r) {
                    next.push_back(result);
                    i += 2;
                } else {
                    next.push_back(w.symbols[i]);
                    ++i;
                }
            }
            w.symbols.swap(next);
        }
    }

    vocab.remap_special_tokens(config.special);
}

void encode_segment(const TokenizerConfig& config,
                    const VocabTable& vocab,
                    const std::string& segment,
                    size_t base_offset,
                    std::vector<Token>& out) {
    std::vector<text::Chunk> chunks = text::pretokenize(segment, config.lowercase);
    const int32_t unk_id = config.special.unk_id;

    for (const text::Chunk& chunk : chunks) {
        std::vector<int32_t> symbols;
        symbols.reserve(chunk.text.size());
        for (unsigned char b : chunk.text) {
            std::string tok = unicode::byte_to_unicode_string(b);
            int32_t id = vocab.find(tok);
            if (id < 0) id = unk_id;
            if (id < 0) continue;
            symbols.push_back(id);
        }

        while (symbols.size() >= 2) {
            int32_t best_l = -1;
            int32_t best_r = -1;
            int32_t best_result = -1;
            int32_t best_rank = std::numeric_limits<int32_t>::max();
            size_t best_pos = symbols.size();
            for (size_t i = 0; i + 1 < symbols.size(); ++i) {
                int32_t res = -1;
                int32_t rank = 0;
                if (!vocab.find_merge(symbols[i], symbols[i + 1], res, rank)) continue;
                if (rank < best_rank || (rank == best_rank && i < best_pos)) {
                    best_rank = rank;
                    best_l = symbols[i];
                    best_r = symbols[i + 1];
                    best_result = res;
                    best_pos = i;
                }
            }
            if (best_result < 0) break;

            std::vector<int32_t> next;
            next.reserve(symbols.size());
            for (size_t i = 0; i < symbols.size();) {
                if (i + 1 < symbols.size() &&
                    symbols[i] == best_l && symbols[i + 1] == best_r) {
                    next.push_back(best_result);
                    i += 2;
                } else {
                    next.push_back(symbols[i]);
                    ++i;
                }
            }
            symbols.swap(next);
        }

        size_t offset = chunk.offset;
        for (int32_t id : symbols) {
            const VocabEntry* e = vocab.entry(id);
            Token t;
            t.id = id;
            size_t byte_len = 1;
            if (e) {
                t.text = e->token;
                t.type = e->type;
                if (e->type == TokenType::Control || e->type == TokenType::Unknown) {
                    byte_len = e->token.size();
                } else {
                    // Byte-level tokens are sequences of mapped codepoints;
                    // each codepoint represents exactly one original byte.
                    byte_len = unicode::utf8_strlen(e->token);
                }
            } else {
                t.type = TokenType::Unknown;
            }
            t.offset = static_cast<uint32_t>(base_offset + offset);
            t.length = static_cast<uint32_t>(byte_len);
            offset += byte_len;
            out.push_back(std::move(t));
        }
    }
}

std::string decode_ids(const TokenizerConfig& config,
                       const VocabTable& vocab,
                       const std::vector<int32_t>& ids,
                       bool skip_special_tokens) {
    (void)config;
    std::string out;
    for (int32_t id : ids) {
        const VocabEntry* e = vocab.entry(id);
        if (!e) continue;
        if (e->type == TokenType::Control) {
            if (!skip_special_tokens) out += e->token;
            continue;
        }
        if (e->type == TokenType::Unknown) {
            if (!skip_special_tokens) out += e->token;
            continue;
        }
        if (e->type == TokenType::Byte || e->type == TokenType::Normal ||
            e->type == TokenType::UserDefined) {
            std::string bytes;
            if (unicode::unicode_to_bytes(e->token, bytes)) {
                out += bytes;
            } else {
                out += e->token;
            }
        } else {
            out += e->token;
        }
    }
    return out;
}

}  // namespace qwan::tokenizer::bpe
