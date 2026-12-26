#include "quality.hpp"

#include <algorithm>
#include <cctype>
#include <cmath>
#include <map>
#include <set>
#include <sstream>

namespace qwan::scrape {
namespace {

bool is_space_byte(unsigned char c) {
    return c == ' ' || c == '\t' || c == '\r' || c == '\n' || c == '\f' || c == '\v';
}

bool is_ascii_alpha(unsigned char c) {
    return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z');
}

bool is_ascii_digit(unsigned char c) { return c >= '0' && c <= '9'; }

// Returns number of UTF-8 code points, treating malformed bytes as one each.
std::size_t utf8_length(const std::string& s) {
    std::size_t n = 0;
    for (unsigned char c : s) {
        if ((c & 0xC0) != 0x80) ++n;
    }
    return n;
}

std::string to_lower_ascii(std::string s) {
    for (char& c : s) {
        if (c >= 'A' && c <= 'Z') c = static_cast<char>(c - 'A' + 'a');
    }
    return s;
}

std::vector<std::string> split_words(const std::string& text) {
    std::vector<std::string> words;
    std::string current;
    for (unsigned char c : text) {
        if (is_space_byte(c)) {
            if (!current.empty()) {
                words.push_back(current);
                current.clear();
            }
        } else {
            current.push_back(static_cast<char>(c));
        }
    }
    if (!current.empty()) words.push_back(current);
    return words;
}

std::string trim(const std::string& s) {
    std::size_t a = 0, b = s.size();
    while (a < b && is_space_byte(static_cast<unsigned char>(s[a]))) ++a;
    while (b > a && is_space_byte(static_cast<unsigned char>(s[b - 1]))) --b;
    return s.substr(a, b - a);
}

double clamp01(double v) {
    if (v < 0.0) return 0.0;
    if (v > 1.0) return 1.0;
    return v;
}

}  // namespace

std::size_t count_text_chars(const std::string& text) { return utf8_length(text); }

std::size_t count_text_words(const std::string& text) {
    return split_words(text).size();
}

QualityReport score_quality(const std::string& text,
                            const QualityContext& context,
                            const QualityConfig& config) {
    QualityReport report;
    report.char_count = utf8_length(text);
    std::vector<std::string> words = split_words(text);
    report.word_count = words.size();
    report.has_title = !trim(context.title).empty();

    if (text.empty() || report.word_count == 0) {
        report.score = 0.0;
        report.passed = false;
        report.too_short = true;
        report.penalties.push_back("empty_text");
        report.components["length"] = 0.0;
        report.components["lexical"] = 0.0;
        report.components["sentence"] = 0.0;
        report.components["character"] = 0.0;
        report.components["repetition"] = 0.0;
        report.components["structure"] = 0.0;
        return report;
    }

    std::set<std::string> unique_lower;
    std::size_t alpha = 0, digit = 0, upper = 0, punct = 0, non_space = 0;
    std::size_t replacements = 0, controls = 0;
    std::size_t word_len_total = 0;
    std::size_t punct_like_chars = 0;
    for (unsigned char c : text) {
        if (c == 0x09 || c == 0x0A || c == 0x0D) continue;
        if (c < 0x20 || c == 0x7F) {
            ++controls;
            continue;
        }
        if (is_space_byte(c)) continue;
        ++non_space;
        if (is_ascii_alpha(c)) {
            ++alpha;
            if (c >= 'A' && c <= 'Z') ++upper;
        } else if (is_ascii_digit(c)) {
            ++digit;
        } else if (c >= 0x80) {
            // Multi-byte letters (Cyrillic, CJK, accented Latin...) count as
            // alphabetic content; this keeps non-English pages from being
            // penalized as punctuation-heavy.
            ++alpha;
        } else if (std::ispunct(c)) {
            ++punct;
        }
    }
    for (std::size_t i = 0; i + 2 < text.size(); ++i) {
        if (static_cast<unsigned char>(text[i]) == 0xEF &&
            static_cast<unsigned char>(text[i + 1]) == 0xBF &&
            static_cast<unsigned char>(text[i + 2]) == 0xBD) {
            ++replacements;
            i += 2;
        }
    }
    report.replacement_chars = replacements;
    report.control_chars = controls;

    for (const std::string& w : words) {
        std::string cleaned;
        for (unsigned char c : w) {
            if (is_ascii_alpha(c) || is_ascii_digit(c) || c >= 0x80) {
                cleaned.push_back(static_cast<char>(c));
            }
        }
        if (!cleaned.empty()) {
            unique_lower.insert(to_lower_ascii(cleaned));
            word_len_total += std::max<std::size_t>(1, utf8_length(cleaned));
        }
    }
    report.unique_words = unique_lower.size();
    report.lexical_diversity =
        report.word_count > 0
            ? static_cast<double>(report.unique_words) /
                  static_cast<double>(report.word_count)
            : 0.0;
    report.alpha_ratio =
        non_space > 0 ? static_cast<double>(alpha) / static_cast<double>(non_space)
                      : 0.0;
    report.digit_ratio =
        non_space > 0 ? static_cast<double>(digit) / static_cast<double>(non_space)
                      : 0.0;
    report.upper_ratio =
        alpha > 0 ? static_cast<double>(upper) / static_cast<double>(alpha) : 0.0;
    report.avg_word_length =
        !unique_lower.empty() || report.word_count > 0
            ? static_cast<double>(word_len_total) /
                  static_cast<double>(std::max<std::size_t>(1, report.word_count))
            : 0.0;
    (void)punct_like_chars;

    // Sentence segmentation: . ! ? and CJK full stops/ideographic full stop.
    std::size_t sentences = 0;
    std::size_t sentence_words = 0;
    bool in_sentence = false;
    auto finish_sentence = [&]() {
        if (sentence_words > 0) {
            ++sentences;
            sentence_words = 0;
        }
        in_sentence = false;
    };
    for (std::size_t i = 0; i < text.size(); ++i) {
        unsigned char c = static_cast<unsigned char>(text[i]);
        if (c == '.' || c == '!' || c == '?') {
            // Avoid splitting decimals/abbrev-heavy tokens like "3.14" when a
            // digit follows immediately.
            if (c == '.' && i + 1 < text.size() &&
                is_ascii_digit(static_cast<unsigned char>(text[i + 1]))) {
                continue;
            }
            finish_sentence();
        } else if (c == '\xE3' && i + 2 < text.size() &&
                   static_cast<unsigned char>(text[i + 1]) == 0x80 &&
                   static_cast<unsigned char>(text[i + 2]) == 0x82) {
            finish_sentence();
            i += 2;
        } else if (c == '\xE2' && i + 2 < text.size() &&
                   static_cast<unsigned char>(text[i + 1]) == 0x80 &&
                   static_cast<unsigned char>(text[i + 2]) == 0x82) {
            finish_sentence();
            i += 2;
        } else if (is_space_byte(c)) {
            if (in_sentence) {
                // approximate per-word accumulation via words already counted
            }
        } else {
            in_sentence = true;
        }
    }
    // Derive sentence count more reliably from token stream split on terminal
    // punctuation; if no terminal punctuation exists treat paragraphs as
    // sentences and fall back to a single sentence for short text.
    if (sentences == 0) {
        std::size_t lines = 0;
        std::size_t line_words = 0;
        for (const std::string& w : words) {
            if (w.find_first_of(".!?\xE3\x80\x82") != std::string::npos ||
                w.back() == '.' || w.back() == '!') {
                if (line_words > 0 || !w.empty()) {
                    ++sentences;
                    line_words = 0;
                }
            } else {
                ++line_words;
            }
        }
        (void)lines;
        if (sentences == 0) {
            // Fall back: paragraphs/lines if present, else one sentence.
            std::size_t newline_count = 0;
            for (char c : text) {
                if (c == '\n') ++newline_count;
            }
            sentences = std::max<std::size_t>(1, newline_count > 0 ? newline_count : 1);
        }
    }
    report.sentence_count = sentences;
    report.avg_sentence_words =
        sentences > 0 ? static_cast<double>(report.word_count) /
                            static_cast<double>(sentences)
                      : 0.0;
    (void)sentence_words;

    // Repetition: repeated n-grams of lower-cased word tokens plus repeated
    // triples. Very short documents skip this penalty.
    std::vector<std::string> lower_words;
    lower_words.reserve(words.size());
    for (const std::string& w : words) {
        std::string cleaned;
        for (unsigned char c : w) {
            if (is_ascii_alpha(c) || is_ascii_digit(c) || c >= 0x80) {
                cleaned.push_back(static_cast<char>(c));
            }
        }
        if (!cleaned.empty()) lower_words.push_back(to_lower_ascii(cleaned));
    }
    std::size_t ngram = std::max<std::size_t>(2, config.repetition_ngram);
    double repetition = 0.0;
    if (lower_words.size() >= ngram * 2) {
        std::map<std::string, std::size_t> counts;
        std::size_t total = 0;
        for (std::size_t i = 0; i + ngram <= lower_words.size(); ++i) {
            std::string key;
            for (std::size_t j = 0; j < ngram; ++j) {
                if (j) key.push_back(' ');
                key += lower_words[i + j];
            }
            ++counts[key];
            ++total;
        }
        std::size_t repeated = 0;
        for (const auto& kv : counts) {
            if (kv.second > 1) repeated += kv.second - 1;
        }
        repetition =
            total > 0 ? static_cast<double>(repeated) / static_cast<double>(total)
                      : 0.0;
    }
    report.repetition_ratio = repetition;

    // Links density only meaningful for HTML; if context supplies link chars,
    // treat them as boilerplate-ish. Use total visible chars.
    if (context.link_text_chars > 0) {
        double denom = static_cast<double>(std::max(report.char_count,
                                                   context.link_text_chars));
        report.link_density =
            std::min(1.0, static_cast<double>(context.link_text_chars) / denom);
    } else {
        report.link_density = 0.0;
    }

    // Component: length (peaks between min and ideal, decays for thin content).
    double length_score;
    if (report.char_count < config.min_chars) {
        length_score = static_cast<double>(report.char_count) /
                       static_cast<double>(std::max<std::size_t>(1, config.min_chars));
        report.too_short = true;
    } else if (report.char_count < config.ideal_chars) {
        double span = static_cast<double>(
            std::max<std::size_t>(1, config.ideal_chars - config.min_chars));
        double pos = static_cast<double>(report.char_count - config.min_chars);
        length_score = 0.65 + 0.35 * (pos / span);
    } else {
        length_score = 1.0;
        if (report.char_count > 400000) {
            length_score = 0.85;
            report.too_long = true;
        }
    }
    length_score = clamp01(length_score);

    // Component: lexical diversity (TTR decreases with length; normalize with
    // a length-aware expectation).
    double expected_ttr = 1.0;
    if (report.word_count > 0) {
        expected_ttr = std::min(1.0, 6.0 / std::sqrt(static_cast<double>(report.word_count) + 1.0));
        expected_ttr = std::max(0.25, expected_ttr);
    }
    double lexical_score = clamp01(report.lexical_diversity / expected_ttr);
    if (report.word_count >= config.min_words &&
        report.lexical_diversity < config.min_lexical_diversity) {
        lexical_score = std::min(lexical_score, 0.35);
    }

    // Component: sentence structure.
    double sentence_score;
    if (report.sentence_count == 0) {
        sentence_score = 0.0;
    } else if (report.avg_sentence_words < config.min_sentence_words) {
        sentence_score = clamp01(report.avg_sentence_words / config.min_sentence_words) * 0.6;
    } else if (report.avg_sentence_words <= config.ideal_sentence_words * 1.8) {
        sentence_score = 1.0;
    } else {
        sentence_score = clamp01(
            1.0 - (report.avg_sentence_words - config.ideal_sentence_words * 1.8) /
                      (config.ideal_sentence_words * 3.0));
    }

    // Component: character balance.
    double char_score = 0.0;
    if (report.alpha_ratio >= config.min_alpha_ratio) {
        char_score += 0.65;
    } else {
        char_score += 0.65 * clamp01(report.alpha_ratio / config.min_alpha_ratio);
    }
    if (report.upper_ratio <= config.max_upper_ratio) {
        char_score += 0.2;
    } else {
        char_score += 0.2 * clamp01(
            (1.0 - report.upper_ratio) / std::max(0.01, 1.0 - config.max_upper_ratio));
    }
    if (report.avg_word_length >= 2.0 && report.avg_word_length <= 18.0) {
        char_score += 0.15;
    } else {
        char_score += 0.05;
    }
    char_score = clamp01(char_score);

    // Component: repetition.
    double repetition_score;
    if (report.repetition_ratio <= 0.05) {
        repetition_score = 1.0;
    } else if (report.repetition_ratio <= config.max_repetition_ratio) {
        double span = std::max(0.01, config.max_repetition_ratio - 0.05);
        repetition_score =
            1.0 - 0.55 * ((report.repetition_ratio - 0.05) / span);
    } else {
        repetition_score = clamp01(
            0.45 * (1.0 - (report.repetition_ratio - config.max_repetition_ratio) /
                              std::max(0.01, 1.0 - config.max_repetition_ratio)));
    }
    repetition_score = clamp01(repetition_score);

    // Component: structure/metadata.
    double structure_score = 0.45;
    if (report.has_title) structure_score += 0.25;
    if (!context.description.empty()) structure_score += 0.10;
    if (!context.language.empty()) structure_score += 0.05;
    if (!context.format.empty()) structure_score += 0.05;
    if (report.sentence_count >= 2) structure_score += 0.10;
    structure_score = clamp01(structure_score);

    report.components["length"] = length_score;
    report.components["lexical"] = lexical_score;
    report.components["sentence"] = sentence_score;
    report.components["character"] = char_score;
    report.components["repetition"] = repetition_score;
    report.components["structure"] = structure_score;

    double score = 0.25 * length_score + 0.15 * lexical_score +
                   0.15 * sentence_score + 0.15 * char_score +
                   0.15 * repetition_score + 0.15 * structure_score;

    // Explicit penalties.
    if (report.replacement_chars > 0) {
        double ratio = static_cast<double>(report.replacement_chars) /
                       static_cast<double>(std::max<std::size_t>(1, report.char_count));
        if (ratio > config.max_replacement_ratio) {
            score *= 0.70;
            report.penalties.push_back("encoding_replacements");
        } else {
            report.penalties.push_back("encoding_replacements_minor");
        }
    }
    if (report.control_chars > 0) {
        double ratio = static_cast<double>(report.control_chars) /
                       static_cast<double>(std::max<std::size_t>(1, report.char_count));
        if (ratio > 0.02) {
            score *= 0.75;
            report.penalties.push_back("control_characters");
        }
    }
    if (report.link_density > config.max_link_density) {
        double over = (report.link_density - config.max_link_density) /
                      std::max(0.01, 1.0 - config.max_link_density);
        score *= (1.0 - 0.45 * clamp01(over));
        report.penalties.push_back("high_link_density");
    }
    if (report.upper_ratio > config.max_upper_ratio) {
        report.penalties.push_back("all_caps_text");
    }
    if (report.too_short) {
        report.penalties.push_back("too_short");
        score *= 0.85;
    }
    if (report.repetition_ratio > config.max_repetition_ratio) {
        report.penalties.push_back("repetitive_text");
        score *= 0.80;
    }
    if (report.lexical_diversity < 0.12 && report.word_count >= 80) {
        report.penalties.push_back("low_lexical_diversity");
        score *= 0.80;
    }
    if (report.alpha_ratio < config.min_alpha_ratio) {
        report.penalties.push_back("low_alpha_ratio");
        score *= 0.75;
    }

    if (report.too_short) {
        report.notes.push_back("below_min_chars");
    }
    if (report.word_count < config.min_words) {
        report.notes.push_back("below_min_words");
    }

    report.metrics["char_count"] = static_cast<double>(report.char_count);
    report.metrics["word_count"] = static_cast<double>(report.word_count);
    report.metrics["sentence_count"] = static_cast<double>(report.sentence_count);
    report.metrics["unique_words"] = static_cast<double>(report.unique_words);
    report.metrics["lexical_diversity"] = report.lexical_diversity;
    report.metrics["alpha_ratio"] = report.alpha_ratio;
    report.metrics["digit_ratio"] = report.digit_ratio;
    report.metrics["upper_ratio"] = report.upper_ratio;
    report.metrics["avg_word_length"] = report.avg_word_length;
    report.metrics["avg_sentence_words"] = report.avg_sentence_words;
    report.metrics["repetition_ratio"] = report.repetition_ratio;
    report.metrics["link_density"] = report.link_density;
    report.metrics["replacement_chars"] = static_cast<double>(report.replacement_chars);
    report.metrics["control_chars"] = static_cast<double>(report.control_chars);

    report.score = clamp01(score);
    report.passed = report.score >= config.pass_threshold &&
                    report.word_count >= config.min_words &&
                    report.char_count >= config.min_chars && !report.too_short;
    return report;
}

}  // namespace qwan::scrape
