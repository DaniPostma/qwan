#pragma once

// Heuristic content-quality scoring for extracted documents. Produces a
// deterministic 0..1 score with component metrics and explicit penalties so
// the pipeline/A31 can filter low-value, boilerplate, or garbled pages.
// C++17 standard library only.

#include <cstddef>
#include <map>
#include <string>
#include <vector>

namespace qwan::scrape {

struct QualityConfig {
    double pass_threshold = 0.45;
    std::size_t min_chars = 120;
    std::size_t min_words = 20;
    std::size_t ideal_chars = 1500;
    std::size_t ideal_words = 250;
    double max_link_density = 0.45;
    double min_alpha_ratio = 0.35;
    double max_replacement_ratio = 0.02;
    double min_lexical_diversity = 0.20;
    std::size_t repetition_ngram = 3;
    double max_repetition_ratio = 0.35;
    double max_upper_ratio = 0.60;
    double min_sentence_words = 4.0;
    double ideal_sentence_words = 18.0;
};

struct QualityContext {
    std::string title;
    std::string description;
    std::string language;
    std::string format;
    bool is_html = false;
    std::size_t link_text_chars = 0;
    std::size_t boilerplate_chars = 0;
};

struct QualityReport {
    double score = 0.0;       // 0..1 (clamped)
    bool passed = false;
    bool too_short = false;
    bool too_long = false;
    std::size_t char_count = 0;
    std::size_t word_count = 0;
    std::size_t sentence_count = 0;
    std::size_t unique_words = 0;
    std::size_t replacement_chars = 0;
    std::size_t control_chars = 0;
    double lexical_diversity = 0.0;
    double alpha_ratio = 0.0;
    double digit_ratio = 0.0;
    double upper_ratio = 0.0;
    double avg_word_length = 0.0;
    double avg_sentence_words = 0.0;
    double repetition_ratio = 0.0;
    double link_density = 0.0;
    std::map<std::string, double> components;
    std::map<std::string, double> metrics;
    std::vector<std::string> penalties;
    std::vector<std::string> notes;
    bool has_title = false;
};

// Scores text against content-quality heuristics. Empty text yields score 0.
QualityReport score_quality(const std::string& text,
                            const QualityContext& context = QualityContext(),
                            const QualityConfig& config = QualityConfig());

// Lightweight reusable counters also exposed for the structured document.
std::size_t count_text_words(const std::string& text);
std::size_t count_text_chars(const std::string& text);  // UTF-8 code points

}  // namespace qwan::scrape
