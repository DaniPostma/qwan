#include "chunker.hpp"

#include <algorithm>
#include <cctype>

namespace qwan::ingest {

namespace {

bool is_ascii_space(unsigned char c) noexcept {
    return c == ' ' || c == '\t' || c == '\n' || c == '\r' || c == '\f' || c == '\v';
}

bool is_token_char(unsigned char c, bool ascii_fold) noexcept {
    if (c < 0x80) {
        return std::isalnum(c) != 0;
    }
    return !ascii_fold;
}

const char* const kStopwords[] = {
    "a", "an", "and", "are", "as", "at", "be", "but", "by", "for", "from", "has",
    "have", "he", "in", "is", "it", "its", "of", "on", "or", "that", "the", "to",
    "was", "were", "will", "with", "this", "these", "those", "we", "you", "they",
    "i", "me", "my", "our", "your", "their", "not", "no", "if", "then", "than",
    "so", "such", "can", "could", "should", "would", "do", "does", "did",
};

}  // namespace

bool Analyzer::is_stopword(std::string_view token) noexcept {
    for (const char* word : kStopwords) {
        if (token == word) return true;
    }
    return false;
}

std::vector<std::string> Analyzer::tokenize(std::string_view text) const {
    std::vector<std::string> unigrams;
    std::string cur;
    cur.reserve(32);

    auto flush = [&]() {
        if (!cur.empty()) {
            if (cur.size() >= config_.min_token_len) {
                if (!config_.drop_stopwords || !is_stopword(cur)) {
                    unigrams.push_back(cur);
                }
            }
            cur.clear();
        }
    };

    for (size_t i = 0; i < text.size(); ++i) {
        const unsigned char c = static_cast<unsigned char>(text[i]);
        if (is_token_char(c, config_.ascii_fold)) {
            if (config_.lowercase && c >= 'A' && c <= 'Z') {
                cur.push_back(static_cast<char>(c - 'A' + 'a'));
            } else {
                cur.push_back(static_cast<char>(c));
            }
        } else {
            flush();
        }
    }
    flush();

    if (!config_.include_bigrams || unigrams.size() < 2) return unigrams;

    std::vector<std::string> out;
    out.reserve(unigrams.size() * 2 - 1);
    for (size_t i = 0; i < unigrams.size(); ++i) {
        out.push_back(unigrams[i]);
        if (i + 1 < unigrams.size()) {
            std::string bigram = unigrams[i];
            bigram.push_back('\x1f');
            bigram += unigrams[i + 1];
            out.push_back(std::move(bigram));
        }
    }
    return out;
}

TermFreqMap Analyzer::term_freqs(std::string_view text, uint32_t* token_count) const {
    TermFreqMap freqs;
    const std::vector<std::string> tokens = tokenize(text);
    for (const std::string& token : tokens) {
        ++freqs[token];
    }
    if (token_count != nullptr) {
        *token_count = static_cast<uint32_t>(
            std::min<size_t>(tokens.size(), static_cast<size_t>(UINT32_MAX)));
    }
    return freqs;
}

std::vector<ChunkSpan> chunk_text(std::string_view content, uint32_t max_chars,
                                  uint32_t overlap_chars) {
    std::vector<ChunkSpan> spans;
    if (content.empty() || max_chars == 0) return spans;

    const size_t size = content.size();
    const size_t max_len = max_chars;
    size_t overlap = overlap_chars;
    if (overlap >= max_len) overlap = max_len - 1;

    size_t start = 0;
    while (start < size) {
        while (start < size &&
               is_ascii_space(static_cast<unsigned char>(content[start]))) {
            ++start;
        }
        if (start >= size) break;

        size_t end = start + max_len;
        if (end > size) end = size;

        if (end < size) {
            const size_t min_split = start + (max_len / 2);
            for (size_t i = end; i > min_split; --i) {
                if (is_ascii_space(static_cast<unsigned char>(content[i - 1]))) {
                    end = i;
                    break;
                }
            }
        }
        while (end > start &&
               is_ascii_space(static_cast<unsigned char>(content[end - 1]))) {
            --end;
        }
        if (end <= start) {
            end = start + max_len;
            if (end > size) end = size;
        }

        ChunkSpan span;
        span.start = static_cast<uint32_t>(start);
        span.end = static_cast<uint32_t>(end);
        spans.push_back(span);

        if (end >= size) break;

        size_t next = end;
        const size_t chunk_len = end - start;
        if (overlap > 0 && overlap < chunk_len) next = end - overlap;
        if (next <= start) next = end > start ? end : start + 1;
        start = next;
    }
    return spans;
}

}  // namespace qwan::ingest
