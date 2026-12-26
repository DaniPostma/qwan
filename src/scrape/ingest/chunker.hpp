// Deterministic text analysis and chunking for the knowledge ingest module.
#pragma once

#include <cstdint>
#include <map>
#include <string>
#include <string_view>
#include <vector>

#include "common.hpp"

namespace qwan::ingest {

using TermFreqMap = std::map<std::string, uint32_t, ByteLess>;

struct AnalyzerConfig {
    bool lowercase = true;
    bool ascii_fold = true;       // true: non-ASCII bytes act as token separators
    bool drop_stopwords = false;
    bool include_bigrams = false;
    uint32_t min_token_len = 1;
};

class Analyzer {
   public:
    Analyzer() = default;
    explicit Analyzer(AnalyzerConfig config) : config_(config) {}

    const AnalyzerConfig& config() const noexcept { return config_; }

    // Tokenizes deterministically. Tokens are lowercase ASCII byte strings;
    // optional bigrams are joined with a 0x1F unit separator.
    std::vector<std::string> tokenize(std::string_view text) const;

    // Term frequencies (including bigrams when configured) plus token count.
    TermFreqMap term_freqs(std::string_view text, uint32_t* token_count = nullptr) const;

    static bool is_stopword(std::string_view token) noexcept;

   private:
    AnalyzerConfig config_;
};

struct ChunkSpan {
    uint32_t start = 0;  // byte offset into the original document content
    uint32_t end = 0;    // exclusive byte offset
};

// Deterministic character-window chunker. Splits on whitespace where possible,
// trims whitespace at chunk boundaries, and overlaps adjacent chunks by up to
// `overlap_chars` bytes. `overlap_chars` must be smaller than `max_chars`.
std::vector<ChunkSpan> chunk_text(std::string_view content, uint32_t max_chars,
                                  uint32_t overlap_chars);

}  // namespace qwan::ingest
