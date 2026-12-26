// Deterministic trace compression and extractive summarization.
//
// Compression preserves final/synthesis steps, plans and the highest-importance
// evidence under explicit step/character budgets, deduplicates adjacent near
// identical content and emits a stable digest so compressed traces can be
// cached and compared without retaining the full monologue.
#pragma once

#include "types.hpp"

#include <cstdint>
#include <string>
#include <vector>

namespace qwan::reasoning::cot {

struct CompressorOptions {
    uint32_t max_steps = 8;
    uint32_t max_chars = 4096;
    uint32_t excerpt_chars = 240;
    uint32_t summary_chars = 320;
    bool include_final = true;
    bool include_root_plan = true;
    bool dedup = true;
    bool prefer_high_confidence = true;
    double min_confidence = 0.0;
    TokenCounter token_counter;

    static CompressorOptions from_config(const struct CotConfig& config);
};

struct CompressedStep {
    uint32_t source_id = 0;
    uint32_t original_ordinal = 0;
    uint32_t branch = 0;
    ThoughtKind kind = ThoughtKind::Note;
    std::string title;
    std::string excerpt;
    double confidence = 0.0;
    bool protected_step = false;
};

struct CompressedTrace {
    std::string digest;
    std::string summary;
    std::string final_answer;
    std::string mode;
    std::vector<CompressedStep> steps;
    uint32_t original_steps = 0;
    uint32_t kept_steps = 0;
    uint32_t duplicates_merged = 0;
    uint32_t original_chars = 0;
    uint32_t compressed_chars = 0;
    uint32_t compressed_tokens = 0;
    double compression_ratio = 0.0;
    double average_confidence = 0.0;
    double best_confidence = 0.0;

    std::string to_json() const;
    std::string to_text() const;
};

class TraceCompressor {
public:
    explicit TraceCompressor(const CompressorOptions& options = CompressorOptions());

    const CompressorOptions& options() const { return options_; }
    void set_options(const CompressorOptions& options) { options_ = options; }

    CompressedTrace compress(const StructuredThought& thought) const;
    static std::string excerpt(std::string_view content, std::size_t max_chars);
    static std::string summarize(const StructuredThought& thought,
                                 const CompressedTrace& compressed,
                                 std::size_t max_chars);
    static std::string trace_digest(const CompressedTrace& compressed);

private:
    CompressorOptions options_;
};

}  // namespace qwan::reasoning::cot
