#include "unigram.hpp"
#include "text_utils.hpp"
#include "unicode.hpp"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <limits>
#include <map>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

namespace qwan::tokenizer::unigram {

namespace {

struct TrieNode {
    std::vector<std::pair<uint8_t, int32_t>> children;
    int32_t token_id = -1;
};

struct Segment {
    int32_t id = -1;
    uint32_t length = 0;
};

void trie_add(std::vector<TrieNode>& trie, const std::string& token, int32_t id) {
    int32_t node = 0;
    for (unsigned char ch : token) {
        int32_t next = -1;
        for (const auto& child : trie[static_cast<size_t>(node)].children) {
            if (child.first == ch) {
                next = child.second;
                break;
            }
        }
        if (next < 0) {
            next = static_cast<int32_t>(trie.size());
            trie[static_cast<size_t>(node)].children.push_back(std::make_pair(ch, next));
            trie.push_back(TrieNode{});
        }
        node = next;
    }
    trie[static_cast<size_t>(node)].token_id = id;
}

int32_t trie_step(const TrieNode& node, uint8_t ch) {
    for (const auto& child : node.children) {
        if (child.first == ch) return child.second;
    }
    return -1;
}

std::vector<TrieNode> build_trie(const VocabTable& vocab) {
    std::vector<TrieNode> trie;
    trie.push_back(TrieNode{});
    for (const VocabEntry& e : vocab.entries()) {
        if (e.type == TokenType::Normal || e.type == TokenType::UserDefined) {
            if (!e.token.empty()) trie_add(trie, e.token, e.id);
        }
    }
    return trie;
}

double normal_min_score(const VocabTable& vocab, bool& any) {
    any = false;
    double min_score = 0.0;
    for (const VocabEntry& e : vocab.entries()) {
        if (e.type != TokenType::Normal && e.type != TokenType::UserDefined) continue;
        if (!std::isfinite(e.score)) continue;
        if (!any || e.score < min_score) {
            min_score = e.score;
            any = true;
        }
    }
    if (!any) min_score = -1.0;
    return min_score;
}

void collect_byte_ids(const VocabTable& vocab, int32_t byte_ids[256]) {
    for (unsigned b = 0; b < 256; ++b) {
        byte_ids[b] = vocab.find(unicode::byte_fallback_token(static_cast<uint8_t>(b)));
    }
}

void viterbi(const std::string& s,
             const VocabTable& vocab,
             const std::vector<TrieNode>& trie,
             const TokenizerConfig& config,
             const int32_t byte_ids[256],
             std::vector<Segment>& out) {
    out.clear();
    const size_t n = s.size();
    if (n == 0) return;

    bool any_normal = false;
    double min_score = normal_min_score(vocab, any_normal);
    double fallback_score = min_score - 10.0;
    double neg_inf = -1e300;

    std::vector<double> best(n + 1, neg_inf);
    std::vector<int32_t> prev_pos(n + 1, -1);
    std::vector<int32_t> prev_id(n + 1, -1);
    best[0] = 0.0;

    auto relax = [&](size_t to, double cand, size_t from, int32_t id) {
        const double eps = 1e-12;
        bool take = false;
        if (cand > best[to] + eps) {
            take = true;
        } else if (std::fabs(cand - best[to]) <= eps) {
            if (prev_pos[to] < 0 || static_cast<int32_t>(from) < prev_pos[to] ||
                (static_cast<int32_t>(from) == prev_pos[to] && id < prev_id[to])) {
                take = true;
            }
        }
        if (take) {
            best[to] = cand;
            prev_pos[to] = static_cast<int32_t>(from);
            prev_id[to] = id;
        }
    };

    const uint8_t* bytes = reinterpret_cast<const uint8_t*>(s.data());
    for (size_t i = 0; i < n; ++i) {
        if (best[i] <= neg_inf / 2) continue;
        int32_t node = 0;
        for (size_t j = i; j < n; ++j) {
            node = trie_step(trie[static_cast<size_t>(node)], bytes[j]);
            if (node < 0) break;
            int32_t tid = trie[static_cast<size_t>(node)].token_id;
            if (tid >= 0) {
                double sc = vocab.score(tid);
                if (std::isfinite(sc)) {
                    relax(j + 1, best[i] + sc, i, tid);
                }
            }
        }
        int32_t fid = -1;
        if (config.byte_fallback && byte_ids[bytes[i]] >= 0) {
            fid = byte_ids[bytes[i]];
        } else if (config.special.unk_id >= 0) {
            fid = config.special.unk_id;
        }
        if (fid >= 0) {
            relax(i + 1, best[i] + fallback_score, i, fid);
        }
    }

    if (best[n] <= neg_inf / 2) {
        // No path: emit per-byte fallback (or unknown) deterministically.
        for (size_t i = 0; i < n; ++i) {
            int32_t fid = -1;
            if (config.byte_fallback && byte_ids[bytes[i]] >= 0) {
                fid = byte_ids[bytes[i]];
            } else {
                fid = config.special.unk_id;
            }
            if (fid >= 0) {
                Segment seg;
                seg.id = fid;
                seg.length = 1;
                out.push_back(seg);
            }
        }
        return;
    }

    std::vector<Segment> rev;
    size_t cur = n;
    while (cur > 0) {
        int32_t p = prev_pos[cur];
        int32_t id = prev_id[cur];
        if (p < 0 || static_cast<size_t>(p) >= cur || id < 0) break;
        Segment seg;
        seg.id = id;
        seg.length = static_cast<uint32_t>(cur - static_cast<size_t>(p));
        rev.push_back(seg);
        cur = static_cast<size_t>(p);
    }
    std::reverse(rev.begin(), rev.end());
    out.swap(rev);
}

uint32_t effective_em_iters(const TokenizerConfig& config) {
    return config.unigram_em_iters == 0 ? 1 : config.unigram_em_iters;
}

}  // namespace

void initialize_vocab(TokenizerConfig& config, VocabTable& vocab) {
    vocab.clear();
    if (config.special.unk.empty()) config.special.unk = "<unk>";
    vocab.ensure_special_tokens(config.special);
    for (unsigned b = 0; b < 256; ++b) {
        std::string tok = unicode::byte_fallback_token(static_cast<uint8_t>(b));
        if (vocab.find(tok) >= 0) {
            throw std::invalid_argument(
                "special token collides with unigram byte fallback token");
        }
        vocab.add_token(tok, TokenType::Byte, 0.0);
    }
}

void train(const std::vector<std::string>& corpus,
           TokenizerConfig& config,
           VocabTable& vocab) {
    initialize_vocab(config, vocab);

    std::map<std::string, uint64_t> chunk_freq;
    for (const std::string& text : corpus) {
        std::vector<std::string> segments = text::split_non_special(
            text, config.special, vocab, config.use_special_tokens);
        for (const std::string& seg : segments) {
            std::vector<text::Chunk> chunks = text::pretokenize(seg, config.lowercase);
            for (const text::Chunk& c : chunks) {
                if (!c.text.empty()) chunk_freq[c.text] += 1;
            }
        }
    }

    std::map<std::string, uint64_t> candidates;
    for (const auto& kv : chunk_freq) {
        const std::string& s = kv.first;
        uint64_t freq = kv.second;
        if (s.empty()) continue;

        std::vector<size_t> bounds;
        bounds.push_back(0);
        bool all_valid = true;
        size_t i = 0;
        const uint8_t* p = reinterpret_cast<const uint8_t*>(s.data());
        while (i < s.size()) {
            unicode::Rune r = unicode::decode_rune(p + i, s.size() - i);
            if (!r.valid) {
                all_valid = false;
                break;
            }
            size_t step = r.bytes == 0 ? 1 : static_cast<size_t>(r.bytes);
            i += step;
            bounds.push_back(i);
        }
        if (!all_valid) continue;

        for (size_t a = 0; a + 1 < bounds.size(); ++a) {
            for (size_t b = a + 1; b < bounds.size(); ++b) {
                size_t len = bounds[b] - bounds[a];
                if (config.max_token_length > 0 && len > config.max_token_length) break;
                std::string sub = s.substr(bounds[a], len);
                if (sub.empty()) continue;
                candidates[sub] += freq;
            }
        }
    }

    // Filter candidates against existing tokens and minimum frequency.
    struct Candidate {
        std::string token;
        uint64_t count = 0;
    };
    std::vector<Candidate> filtered;
    for (const auto& kv : candidates) {
        if (kv.second < config.unigram_seed_min_freq) continue;
        if (vocab.find(kv.first) >= 0) continue;
        Candidate c;
        c.token = kv.first;
        c.count = kv.second;
        filtered.push_back(std::move(c));
    }
    std::sort(filtered.begin(), filtered.end(),
              [](const Candidate& a, const Candidate& b) {
                  if (a.count != b.count) return a.count > b.count;
                  return a.token < b.token;
              });

    const size_t base_size = vocab.size();
    const size_t capacity = config.vocab_size > base_size
                                ? static_cast<size_t>(config.vocab_size) - base_size
                                : 0;
    if (capacity == 0 || filtered.empty()) {
        // No normal tokens: byte fallback handles all text.
        double fb = -11.0;
        for (const VocabEntry& e : vocab.entries()) {
            if (e.type == TokenType::Byte) vocab.set_score(e.id, fb);
        }
        vocab.remap_special_tokens(config.special);
        return;
    }

    size_t seed_limit = capacity * 4;
    if (seed_limit < 4096) seed_limit = 4096;
    if (seed_limit > 200000) seed_limit = 200000;
    if (filtered.size() > seed_limit) filtered.resize(seed_limit);

    uint64_t total_seed_counts = 0;
    for (const Candidate& c : filtered) total_seed_counts += c.count;
    double log_total = std::log(static_cast<double>(total_seed_counts > 0 ? total_seed_counts : 1));

    for (const Candidate& c : filtered) {
        double sc = std::log(static_cast<double>(c.count > 0 ? c.count : 1)) - log_total;
        vocab.add_token(c.token, TokenType::Normal, sc);
    }

    std::vector<std::pair<std::string, uint64_t>> chunks(chunk_freq.begin(),
                                                         chunk_freq.end());
    int32_t byte_ids[256];
    collect_byte_ids(vocab, byte_ids);
    uint32_t iters = effective_em_iters(config);

    for (uint32_t iter = 0; iter < iters; ++iter) {
        std::vector<TrieNode> trie = build_trie(vocab);
        std::vector<double> counts(vocab.size(), 0.0);
        double total = 0.0;
        for (const auto& ck : chunks) {
            std::vector<Segment> segs;
            viterbi(ck.first, vocab, trie, config, byte_ids, segs);
            for (const Segment& seg : segs) {
                if (seg.id < 0 || static_cast<size_t>(seg.id) >= counts.size()) continue;
                double w = static_cast<double>(ck.second);
                counts[static_cast<size_t>(seg.id)] += w;
                total += w;
            }
        }
        if (total <= 0.0) break;
        for (const VocabEntry& e : vocab.entries()) {
            if (e.type != TokenType::Normal) continue;
            double c = counts[static_cast<size_t>(e.id)];
            double sc = c > 0.0 ? std::log(c / total) : -1000.0;
            vocab.set_score(e.id, sc);
        }
    }

    // Deterministically prune by probability threshold and vocab capacity.
    struct Kept {
        int32_t original_id = 0;
        std::string token;
        double prob = 0.0;
    };
    std::vector<Kept> kept;
    for (const VocabEntry& e : vocab.entries()) {
        if (e.type != TokenType::Normal) continue;
        double p = std::isfinite(e.score) ? std::exp(e.score) : 0.0;
        if (p > 0.0 && p >= config.unigram_prune_threshold) {
            Kept k;
            k.original_id = e.id;
            k.token = e.token;
            k.prob = p;
            kept.push_back(std::move(k));
        }
    }
    if (kept.size() > capacity) {
        std::sort(kept.begin(), kept.end(), [](const Kept& a, const Kept& b) {
            if (a.prob != b.prob) return a.prob > b.prob;
            return a.token < b.token;
        });
        kept.resize(capacity);
    }
    std::sort(kept.begin(), kept.end(), [](const Kept& a, const Kept& b) {
        return a.original_id < b.original_id;
    });

    double total_prob = 0.0;
    for (const Kept& k : kept) total_prob += k.prob;
    if (total_prob <= 0.0) total_prob = 1.0;

    VocabTable next_vocab;
    SpecialTokens next_special = config.special;
    next_vocab.ensure_special_tokens(next_special);
    for (unsigned b = 0; b < 256; ++b) {
        next_vocab.add_token(unicode::byte_fallback_token(static_cast<uint8_t>(b)),
                             TokenType::Byte, 0.0);
    }
    double min_kept_score = 0.0;
    bool any_kept = false;
    for (const Kept& k : kept) {
        if (next_vocab.find(k.token) >= 0) continue;
        double sc = std::log(k.prob / total_prob);
        next_vocab.add_token(k.token, TokenType::Normal, sc);
        if (!any_kept || sc < min_kept_score) {
            min_kept_score = sc;
            any_kept = true;
        }
    }
    if (!any_kept) min_kept_score = -1.0;
    double fb_score = min_kept_score - 10.0;
    double unk_score = min_kept_score - 20.0;
    for (const VocabEntry& e : next_vocab.entries()) {
        if (e.type == TokenType::Byte) next_vocab.set_score(e.id, fb_score);
        if (e.id == next_special.unk_id) next_vocab.set_score(e.id, unk_score);
    }
    next_vocab.remap_special_tokens(next_special);
    config.special = next_special;
    vocab = std::move(next_vocab);
}

void encode_segment(const TokenizerConfig& config,
                    const VocabTable& vocab,
                    const std::string& segment,
                    size_t base_offset,
                    std::vector<Token>& out) {
    if (segment.empty()) return;
    std::vector<TrieNode> trie = build_trie(vocab);
    int32_t byte_ids[256];
    collect_byte_ids(vocab, byte_ids);
    std::vector<Segment> segs;
    viterbi(segment, vocab, trie, config, byte_ids, segs);

    size_t offset = 0;
    for (const Segment& seg : segs) {
        const VocabEntry* e = vocab.entry(seg.id);
        Token t;
        t.id = seg.id;
        if (e) {
            t.text = e->token;
            t.type = e->type;
        } else {
            t.type = TokenType::Unknown;
        }
        t.offset = static_cast<uint32_t>(base_offset + offset);
        t.length = seg.length;
        offset += static_cast<size_t>(seg.length);
        out.push_back(std::move(t));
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
        if (e->type == TokenType::Byte) {
            uint8_t b = 0;
            if (unicode::parse_byte_fallback_token(e->token, b)) {
                out.push_back(static_cast<char>(b));
            } else {
                out += e->token;
            }
            continue;
        }
        out += e->token;
    }
    return out;
}

}  // namespace qwan::tokenizer::unigram
