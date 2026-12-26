#include "quality.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <map>
#include <set>

namespace qwan::pipeline {

bool validate_quality_config(const QualityConfig& c, std::string* error) {
    auto fail = [&](const std::string& msg) {
        if (error) *error = msg;
        return false;
    };
    if (c.min_score < 0.0 || c.min_score > 1.0) return fail("quality.min_score must be in [0,1]");
    if (c.min_unique_word_ratio < 0.0 || c.min_unique_word_ratio > 1.0) {
        return fail("quality.min_unique_word_ratio must be in [0,1]");
    }
    if (c.max_boilerplate_ratio < 0.0 || c.max_boilerplate_ratio > 1.0) {
        return fail("quality.max_boilerplate_ratio must be in [0,1]");
    }
    if (c.max_symbol_ratio < 0.0 || c.max_symbol_ratio > 1.0) {
        return fail("quality.max_symbol_ratio must be in [0,1]");
    }
    if (c.min_alpha_ratio < 0.0 || c.min_alpha_ratio > 1.0) {
        return fail("quality.min_alpha_ratio must be in [0,1]");
    }
    if (c.min_byte_entropy < 0.0 || c.min_byte_entropy > 8.0) {
        return fail("quality.min_byte_entropy must be in [0,8]");
    }
    if (c.max_repetition_ratio < 0.0 || c.max_repetition_ratio > 1.0) {
        return fail("quality.max_repetition_ratio must be in [0,1]");
    }
    if (c.max_control_ratio < 0.0 || c.max_control_ratio > 1.0) {
        return fail("quality.max_control_ratio must be in [0,1]");
    }
    if (c.max_uppercase_ratio < 0.0 || c.max_uppercase_ratio > 1.0) {
        return fail("quality.max_uppercase_ratio must be in [0,1]");
    }
    return true;
}

namespace {

bool is_word_byte(unsigned char c) {
    return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') ||
           c == '\'' || c >= 0x80;
}

bool is_ascii_alpha(unsigned char c) {
    return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z');
}

bool is_ascii_digit(unsigned char c) { return c >= '0' && c <= '9'; }

bool is_ws(unsigned char c) {
    return c == ' ' || c == '\t' || c == '\n' || c == '\r' || c == '\f' || c == '\v';
}

}  // namespace

QualityFeatures compute_quality_features(std::string_view text, uint32_t token_count,
                                         const QualityConfig& config) {
    QualityFeatures f;
    f.chars = text.size();
    f.tokens = token_count;
    if (text.empty()) return f;

    uint64_t letters = 0, digits = 0, punct = 0, ws = 0, uppercase = 0, control = 0;
    uint64_t line_count = 1;
    std::array<uint64_t, 256> byte_counts{};
    byte_counts.fill(0);

    for (unsigned char c : text) {
        ++byte_counts[c];
        if (is_ascii_alpha(c)) {
            ++letters;
            if (c >= 'A' && c <= 'Z') ++uppercase;
        } else if (is_ascii_digit(c)) {
            ++digits;
        } else if (is_ws(c)) {
            ++ws;
            if (c == '\n') ++line_count;
        } else if (c < 0x20 || c == 0x7F) {
            ++control;
        } else if (c < 0x80) {
            ++punct;
        } else {
            // UTF-8 continuation/lead bytes count as alphabetic text.
            ++letters;
        }
    }
    f.lines = line_count;
    const double total = static_cast<double>(text.size());
    f.alpha_ratio = static_cast<double>(letters) / total;
    f.digit_ratio = static_cast<double>(digits) / total;
    f.punct_ratio = static_cast<double>(punct) / total;
    f.whitespace_ratio = static_cast<double>(ws) / total;
    f.control_ratio = static_cast<double>(control) / total;
    const uint64_t ascii_letters = letters - (letters > 0 ? 0 : 0);
    (void)ascii_letters;
    uint64_t alpha_count = 0;
    for (unsigned char c : text) {
        if (is_ascii_alpha(c)) ++alpha_count;
    }
    f.uppercase_ratio = alpha_count > 0
                            ? static_cast<double>(uppercase) / static_cast<double>(alpha_count)
                            : 0.0;

    double entropy = 0.0;
    for (uint64_t count : byte_counts) {
        if (count == 0) continue;
        double p = static_cast<double>(count) / total;
        entropy -= p * std::log2(p);
    }
    f.byte_entropy = entropy;

    // Words and repeated 3-grams.
    std::vector<std::string> words;
    std::string current;
    for (unsigned char c : text) {
        if (is_word_byte(c)) {
            char lc = (c >= 'A' && c <= 'Z') ? static_cast<char>(c - 'A' + 'a')
                                             : static_cast<char>(c);
            current.push_back(lc);
        } else if (!current.empty()) {
            words.push_back(current);
            current.clear();
        }
    }
    if (!current.empty()) words.push_back(current);
    f.words = words.size();
    std::set<std::string> unique(words.begin(), words.end());
    f.unique_words = unique.size();
    f.unique_word_ratio =
        words.empty() ? 0.0 : static_cast<double>(unique.size()) / static_cast<double>(words.size());
    uint64_t total_letters = 0;
    for (const std::string& w : words) total_letters += w.size();
    f.avg_word_length =
        words.empty() ? 0.0 : static_cast<double>(total_letters) / static_cast<double>(words.size());

    if (words.size() >= 3) {
        std::map<uint64_t, uint32_t> trigram_counts;
        uint64_t trigram_total = 0;
        for (size_t i = 0; i + 3 <= words.size(); ++i) {
            uint64_t h = fnv1a64(words[i]);
            h = hash_combine(h, fnv1a64(words[i + 1]));
            h = hash_combine(h, fnv1a64(words[i + 2]));
            ++trigram_counts[h];
            ++trigram_total;
        }
        uint64_t repeated = 0;
        for (const auto& kv : trigram_counts) {
            if (kv.second > 1) repeated += kv.second - 1;
        }
        f.repetition_ratio =
            trigram_total > 0 ? static_cast<double>(repeated) / static_cast<double>(trigram_total)
                              : 0.0;
    }

    std::string lower = lower_ascii(text);
    uint32_t hits = 0;
    for (const std::string& phrase : config.boilerplate_phrases) {
        if (phrase.empty()) continue;
        size_t pos = 0;
        while ((pos = lower.find(phrase, pos)) != std::string::npos) {
            ++hits;
            pos += phrase.size();
        }
    }
    f.boilerplate_hits = hits;
    const double line_denom = static_cast<double>(std::max<uint64_t>(1, f.lines));
    f.boilerplate_ratio = std::min(1.0, static_cast<double>(hits) / line_denom);
    return f;
}

QualityResult score_quality(std::string_view text, uint32_t token_count,
                            const QualityConfig& config) {
    QualityResult result;
    result.features = compute_quality_features(text, token_count, config);
    const QualityFeatures& f = result.features;
    auto reject = [&](const std::string& reason) {
        result.reasons.push_back(reason);
    };

    if (f.chars < config.min_chars) reject("too_short");
    if (config.min_tokens > 0 && f.tokens < config.min_tokens) reject("too_few_tokens");
    if (f.words < config.min_words) reject("too_few_words");
    if (config.max_words > 0 && f.words > config.max_words) reject("too_many_words");
    if (f.unique_word_ratio < config.min_unique_word_ratio) reject("low_unique_word_ratio");
    if (f.boilerplate_ratio > config.max_boilerplate_ratio) reject("high_boilerplate");
    if (f.punct_ratio > config.max_symbol_ratio) reject("high_symbol_ratio");
    if (f.alpha_ratio < config.min_alpha_ratio) reject("low_alpha_ratio");
    if (f.byte_entropy < config.min_byte_entropy) reject("low_entropy");
    if (f.repetition_ratio > config.max_repetition_ratio) reject("high_repetition");
    if (f.control_ratio > config.max_control_ratio) reject("high_control_ratio");
    if (f.uppercase_ratio > config.max_uppercase_ratio) reject("high_uppercase_ratio");

    const double length_score = clamp01(static_cast<double>(f.words) / 60.0) *
                                0.5 + clamp01(static_cast<double>(f.chars) / 400.0) * 0.5;
    const double unique_score = clamp01(f.unique_word_ratio / 0.6);
    const double entropy_score = clamp01(f.byte_entropy / 5.0);
    const double alpha_score = clamp01(f.alpha_ratio / 0.6);
    const double boiler_penalty = clamp01(f.boilerplate_ratio);
    const double repetition_penalty = clamp01(f.repetition_ratio / std::max(0.01, config.max_repetition_ratio));
    const double control_penalty = clamp01(f.control_ratio / std::max(0.01, config.max_control_ratio));

    double score = 0.25 * length_score + 0.20 * unique_score + 0.15 * entropy_score +
                   0.20 * alpha_score + 0.10 * (1.0 - boiler_penalty) +
                   0.10 * (1.0 - repetition_penalty);
    score -= 0.10 * control_penalty;
    result.score = clamp01(score);
    if (result.score < config.min_score) reject("low_quality_score");
    result.pass = !config.enabled || result.reasons.empty();
    return result;
}

}  // namespace qwan::pipeline
