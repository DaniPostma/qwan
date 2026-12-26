#pragma once

#include "types.hpp"

#include <cstdint>
#include <string>
#include <string_view>
#include <vector>

namespace qwan::pipeline {

struct QualityConfig {
    size_t min_chars = 64;
    uint32_t min_tokens = 16;
    uint32_t min_words = 8;
    double min_score = 0.30;
    double min_unique_word_ratio = 0.20;
    double max_boilerplate_ratio = 0.35;
    double max_symbol_ratio = 0.55;
    double min_alpha_ratio = 0.25;
    double min_byte_entropy = 2.0;
    double max_repetition_ratio = 0.60;
    double max_control_ratio = 0.02;
    double max_uppercase_ratio = 0.70;
    uint32_t max_words = 0;  // 0 = unlimited
    bool enabled = true;
    std::vector<std::string> boilerplate_phrases = {
        "javascript is disabled", "enable javascript", "accept cookies",
        "cookie policy", "subscribe to our newsletter", "all rights reserved",
        "advertisement", "share this article", "click here to",
        "sign in to continue", "skip to main content", "lorem ipsum dolor sit amet",
        "we use cookies", "privacy policy", "terms of service",
    };
};

struct QualityFeatures {
    uint64_t chars = 0;
    uint64_t tokens = 0;
    uint64_t words = 0;
    uint64_t unique_words = 0;
    double unique_word_ratio = 0.0;
    double byte_entropy = 0.0;
    double alpha_ratio = 0.0;
    double digit_ratio = 0.0;
    double punct_ratio = 0.0;
    double whitespace_ratio = 0.0;
    double uppercase_ratio = 0.0;
    double control_ratio = 0.0;
    double boilerplate_ratio = 0.0;
    uint32_t boilerplate_hits = 0;
    double repetition_ratio = 0.0;
    double avg_word_length = 0.0;
    uint64_t lines = 0;
};

struct QualityResult {
    bool pass = true;
    double score = 0.0;
    QualityFeatures features;
    std::vector<std::string> reasons;
};

bool validate_quality_config(const QualityConfig& config, std::string* error = nullptr);

QualityFeatures compute_quality_features(std::string_view text, uint32_t token_count,
                                         const QualityConfig& config);

QualityResult score_quality(std::string_view text, uint32_t token_count,
                            const QualityConfig& config);

}  // namespace qwan::pipeline
