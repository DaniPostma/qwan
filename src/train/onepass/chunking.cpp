#include "chunking.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <map>
#include <set>
#include <utility>

namespace qwan::train::onepass {

namespace {

bool is_ascii_word_byte(unsigned char c) {
    return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') ||
           c == '_' || c >= 0x80;
}

char ascii_lower(char c) {
    if (c >= 'A' && c <= 'Z') {
        return static_cast<char>(c - 'A' + 'a');
    }
    return c;
}

uint64_t fnv1a(const std::string& s) {
    uint64_t h = 1469598103934665603ULL;
    for (unsigned char c : s) {
        h ^= static_cast<uint64_t>(c);
        h *= 1099511628211ULL;
    }
    return h;
}

bool finite_double(double v) { return std::isfinite(v) != 0; }

}  // namespace

bool validate_chunking_config(const ChunkingConfig& cfg, std::string* error) {
    auto fail = [&](const char* msg) {
        if (error) {
            *error = msg;
        }
        return false;
    };
    if (cfg.chunk_tokens == 0) {
        return fail("onepass: chunk_tokens must be >= 1");
    }
    if (cfg.overlap_tokens >= cfg.chunk_tokens) {
        return fail("onepass: overlap_tokens must be < chunk_tokens");
    }
    if (cfg.min_chunk_tokens == 0) {
        return fail("onepass: min_chunk_tokens must be >= 1");
    }
    if (cfg.min_chunk_tokens > cfg.chunk_tokens) {
        return fail("onepass: min_chunk_tokens must be <= chunk_tokens");
    }
    if (error) {
        error->clear();
    }
    return true;
}

HashingTokenizer::HashingTokenizer(uint32_t vocab_size, uint32_t first_token_id)
    : vocab_size_(vocab_size), first_token_id_(first_token_id) {
    if (vocab_size_ < first_token_id_) {
        vocab_size_ = first_token_id_;
    }
    if (first_token_id_ == 0) {
        first_token_id_ = 4;
        if (vocab_size_ < first_token_id_) {
            vocab_size_ = first_token_id_;
        }
    }
}

bool HashingTokenizer::is_stopword(const std::string& word) {
    static const std::set<std::string> kStop = {
        "a",   "about", "after", "all",    "also",   "an",    "and",  "any",    "are",   "as",
        "at",  "be",    "been",  "before", "being",  "between", "both", "but",  "by",    "can",
        "could", "did", "do",    "does",   "doing",  "for",   "from", "had",    "has",   "have",
        "having", "he", "her",   "here",   "hers",   "herself", "him", "himself", "his", "how",
        "i",   "if",    "in",    "into",   "is",     "it",    "its",  "itself", "just",  "me",
        "more", "most", "my",    "myself", "no",     "nor",   "not",  "now",    "of",    "off",
        "on",  "once",  "only",  "or",     "other",  "our",   "ours", "ourselves", "out", "over",
        "own", "same",  "she",   "should", "so",     "some",  "such", "than",   "that",  "the",
        "their", "theirs", "them", "themselves", "then", "there", "these", "they", "this",
        "those", "through", "to", "too", "under", "until", "up", "very", "was", "we", "were",
        "what", "when", "where", "which", "while", "who", "whom", "why", "will", "with",
        "would", "you", "your", "yours", "yourself", "yourselves"};
    return kStop.find(word) != kStop.end();
}

int32_t HashingTokenizer::assign_id(const std::string& word) const {
    auto it = word_to_id_.find(word);
    if (it != word_to_id_.end()) {
        return it->second;
    }
    const uint32_t span = (vocab_size_ > first_token_id_) ? (vocab_size_ - first_token_id_) : 0;
    if (span == 0) {
        return -1;
    }
    int32_t id = -1;
    const uint64_t used = static_cast<uint64_t>(word_to_id_.size());
    if (used < static_cast<uint64_t>(span)) {
        id = static_cast<int32_t>(first_token_id_ + used);
    } else {
        id = static_cast<int32_t>(first_token_id_ +
                                  static_cast<uint32_t>(fnv1a(word) % static_cast<uint64_t>(span)));
    }
    word_to_id_.emplace(word, id);
    if (is_stopword(word) && stopword_seen_.find(id) == stopword_seen_.end()) {
        stopword_seen_[id] = true;
        stopword_ids_.push_back(id);
    }
    return id;
}

std::vector<int32_t> HashingTokenizer::tokenize(const std::string& text) const {
    std::vector<int32_t> out;
    if (vocab_size_ <= first_token_id_) {
        return out;
    }
    std::string word;
    auto flush = [&]() {
        if (word.empty()) {
            return;
        }
        const int32_t id = assign_id(word);
        if (id >= 0) {
            out.push_back(id);
        }
        word.clear();
    };
    for (char raw : text) {
        const unsigned char c = static_cast<unsigned char>(raw);
        if (is_ascii_word_byte(c)) {
            word.push_back(ascii_lower(raw));
        } else {
            flush();
        }
    }
    flush();
    return out;
}

std::vector<TokenChunk> chunk_tokens(const std::vector<int32_t>& tokens, uint64_t document_index,
                                     double document_weight, const ChunkingConfig& cfg,
                                     std::string* error) {
    if (!validate_chunking_config(cfg, error)) {
        return {};
    }
    if (!finite_double(document_weight) || document_weight <= 0.0) {
        if (error) {
            *error = "onepass: document weight must be finite and > 0";
        }
        return {};
    }
    if (error) {
        error->clear();
    }
    std::vector<TokenChunk> chunks;
    if (tokens.empty()) {
        return chunks;
    }
    const std::size_t n = tokens.size();
    const std::size_t window = cfg.chunk_tokens;
    const std::size_t overlap = cfg.overlap_tokens;
    const std::size_t step = window - overlap;
    std::size_t start = 0;
    uint32_t chunk_index = 0;
    while (start < n) {
        const std::size_t end = std::min(n, start + window);
        const std::size_t len = end - start;
        if (len >= cfg.min_chunk_tokens) {
            TokenChunk chunk;
            chunk.document_index = document_index;
            chunk.chunk_index = chunk_index++;
            chunk.weight = document_weight;
            chunk.tokens.reserve(len + (cfg.prepend_token_id >= 0 ? 1u : 0u) +
                                 (cfg.append_token_id >= 0 ? 1u : 0u));
            if (cfg.prepend_token_id >= 0) {
                chunk.tokens.push_back(cfg.prepend_token_id);
            }
            chunk.tokens.insert(chunk.tokens.end(), tokens.begin() + static_cast<std::ptrdiff_t>(start),
                                tokens.begin() + static_cast<std::ptrdiff_t>(end));
            if (cfg.append_token_id >= 0) {
                chunk.tokens.push_back(cfg.append_token_id);
            }
            std::set<int32_t> distinct(tokens.begin() + static_cast<std::ptrdiff_t>(start),
                                       tokens.begin() + static_cast<std::ptrdiff_t>(end));
            const double len_d = static_cast<double>(len);
            const double distinct_ratio =
                len_d > 0.0 ? static_cast<double>(distinct.size()) / len_d : 0.0;
            chunk.difficulty = len_d / static_cast<double>(window) + 0.25 * distinct_ratio;
            chunks.push_back(std::move(chunk));
            if (cfg.max_chunks_per_document > 0 &&
                chunks.size() >= static_cast<std::size_t>(cfg.max_chunks_per_document)) {
                break;
            }
        }
        if (end == n) {
            break;
        }
        start += step;
    }
    return chunks;
}

std::vector<uint32_t> extract_keyword_positions(const std::vector<int32_t>& tokens,
                                                uint32_t max_keywords,
                                                const std::vector<int32_t>& excluded_ids) {
    std::vector<uint32_t> out;
    if (max_keywords == 0 || tokens.empty()) {
        return out;
    }
    std::set<int32_t> excluded(excluded_ids.begin(), excluded_ids.end());
    std::map<int32_t, uint64_t> counts;
    std::map<int32_t, uint32_t> first_pos;
    for (std::size_t i = 0; i < tokens.size(); ++i) {
        const int32_t tok = tokens[i];
        if (tok < 0 || excluded.find(tok) != excluded.end()) {
            continue;
        }
        auto it = counts.find(tok);
        if (it == counts.end()) {
            counts[tok] = 1;
            first_pos[tok] = static_cast<uint32_t>(i);
        } else {
            it->second += 1;
        }
    }
    struct Candidate {
        int32_t token;
        uint64_t count;
        uint32_t first;
    };
    std::vector<Candidate> candidates;
    candidates.reserve(counts.size());
    for (const auto& kv : counts) {
        candidates.push_back({kv.first, kv.second, first_pos[kv.first]});
    }
    std::sort(candidates.begin(), candidates.end(), [](const Candidate& a, const Candidate& b) {
        if (a.count != b.count) return a.count > b.count;
        if (a.first != b.first) return a.first < b.first;
        return a.token < b.token;
    });
    if (candidates.size() > max_keywords) {
        candidates.resize(max_keywords);
    }
    out.reserve(candidates.size());
    for (const Candidate& c : candidates) {
        out.push_back(c.first);
    }
    std::sort(out.begin(), out.end());
    return out;
}

}  // namespace qwan::train::onepass
