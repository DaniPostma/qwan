#include "style.hpp"

#include <algorithm>
#include <cmath>
#include <cstddef>
#include <sstream>
#include <vector>

namespace qwan::reasoning::personality {
namespace {

constexpr double kUnitMin = 0.0;
constexpr double kUnitMax = 1.0;

double clamp_unit(double value) {
    if (!std::isfinite(value)) {
        return 0.0;
    }
    return std::min(kUnitMax, std::max(kUnitMin, value));
}

double clamp_range(double value, double low, double high) {
    if (!std::isfinite(value)) {
        return low;
    }
    return std::min(high, std::max(low, value));
}

std::string normalize_token(std::string_view text) {
    std::string out;
    out.reserve(text.size());
    for (char ch : text) {
        const unsigned char byte = static_cast<unsigned char>(ch);
        char lowered = ch;
        if (byte >= 'A' && byte <= 'Z') {
            lowered = static_cast<char>(byte - 'A' + 'a');
        }
        if (lowered == ' ' || lowered == '\t' || lowered == '-') {
            lowered = '_';
        }
        if ((lowered >= 'a' && lowered <= 'z') ||
            (lowered >= '0' && lowered <= '9') || lowered == '_') {
            out.push_back(lowered);
        }
    }
    while (!out.empty() && out.front() == '_') {
        out.erase(out.begin());
    }
    while (!out.empty() && out.back() == '_') {
        out.pop_back();
    }
    return out;
}

constexpr std::array<const char*, 8> kVoiceNames = {
    "neutral",   "warm",     "crisp",      "playful",
    "authoritative", "empathetic", "mentor", "analytical",
};

constexpr std::array<const char*, 8> kToneNames = {
    "neutral",  "friendly", "direct",   "encouraging",
    "witty",    "serious",  "supportive", "instructional",
};

constexpr std::array<const char*, kStyleDimensionCount> kDimensionNames = {
    "verbosity",   "humor",        "warmth",      "formality",
    "precision",   "directness",   "creativity",  "empathy",
    "assertiveness", "playfulness", "structure",  "honesty",
};

std::string format_fixed(double value, int precision) {
    std::ostringstream stream;
    stream.setf(std::ios::fixed);
    stream.precision(precision);
    stream << value;
    return stream.str();
}

}  // namespace

const char* voice_name(Voice voice) noexcept {
    const auto index = static_cast<std::size_t>(voice);
    if (index >= kVoiceNames.size()) {
        return "neutral";
    }
    return kVoiceNames[index];
}

const char* tone_name(Tone tone) noexcept {
    const auto index = static_cast<std::size_t>(tone);
    if (index >= kToneNames.size()) {
        return "neutral";
    }
    return kToneNames[index];
}

bool voice_from_name(std::string_view name, Voice& out) {
    const std::string key = normalize_token(name);
    if (key.empty()) {
        return false;
    }
    for (std::size_t i = 0; i < kVoiceNames.size(); ++i) {
        if (key == kVoiceNames[i]) {
            out = static_cast<Voice>(i);
            return true;
        }
    }
    if (key == "neutral_voice" || key == "balanced" || key == "natural" ||
        key == "default") {
        out = Voice::Neutral;
        return true;
    }
    if (key == "kind" || key == "gentle" || key == "compassionate") {
        out = Voice::Warm;
        return true;
    }
    if (key == "concise" || key == "sharp" || key == "succinct" ||
        key == "dry") {
        out = Voice::Crisp;
        return true;
    }
    if (key == "fun" || key == "witty" || key == "whimsical") {
        out = Voice::Playful;
        return true;
    }
    if (key == "confident" || key == "formal" || key == "stern") {
        out = Voice::Authoritative;
        return true;
    }
    if (key == "empathic" || key == "caring" || key == "supportive") {
        out = Voice::Empathetic;
        return true;
    }
    if (key == "coach" || key == "teacher" || key == "tutor") {
        out = Voice::Mentor;
        return true;
    }
    if (key == "analyst" || key == "precise" || key == "technical" ||
        key == "scientific") {
        out = Voice::Analytical;
        return true;
    }
    return false;
}

bool tone_from_name(std::string_view name, Tone& out) {
    const std::string key = normalize_token(name);
    if (key.empty()) {
        return false;
    }
    for (std::size_t i = 0; i < kToneNames.size(); ++i) {
        if (key == kToneNames[i]) {
            out = static_cast<Tone>(i);
            return true;
        }
    }
    if (key == "warm" || key == "kind" || key == "casual" ||
        key == "conversational") {
        out = Tone::Friendly;
        return true;
    }
    if (key == "blunt" || key == "concise" || key == "crisp" ||
        key == "matter_of_fact") {
        out = Tone::Direct;
        return true;
    }
    if (key == "positive" || key == "motivating" || key == "mentor") {
        out = Tone::Encouraging;
        return true;
    }
    if (key == "playful" || key == "humorous" || key == "fun") {
        out = Tone::Witty;
        return true;
    }
    if (key == "formal" || key == "authoritative" || key == "dry") {
        out = Tone::Serious;
        return true;
    }
    if (key == "empathetic" || key == "empathetic_support" ||
        key == "caring") {
        out = Tone::Supportive;
        return true;
    }
    if (key == "teacher" || key == "explanatory" || key == "analyst" ||
        key == "analytical") {
        out = Tone::Instructional;
        return true;
    }
    return false;
}

bool verbosity_from_level(std::string_view level, double& out) {
    std::string key;
    key.reserve(level.size());
    for (char ch : level) {
        const unsigned char byte = static_cast<unsigned char>(ch);
        if (byte >= 'A' && byte <= 'Z') {
            key.push_back(static_cast<char>(byte - 'A' + 'a'));
        } else if (ch != ' ' && ch != '\t' && ch != '-') {
            key.push_back(ch);
        }
    }
    if (key == "terse" || key == "minimal" || key == "brief") {
        out = 0.10;
        return true;
    }
    if (key == "concise" || key == "short" || key == "low") {
        out = 0.28;
        return true;
    }
    if (key == "balanced" || key == "medium" || key == "normal" ||
        key == "moderate") {
        out = 0.55;
        return true;
    }
    if (key == "detailed" || key == "high" || key == "verbose" ||
        key == "thorough") {
        out = 0.85;
        return true;
    }
    return false;
}

const char* verbosity_level_from_value(double verbosity) {
    if (!std::isfinite(verbosity)) {
        return "balanced";
    }
    if (verbosity <= 0.19) {
        return "terse";
    }
    if (verbosity <= 0.41) {
        return "concise";
    }
    if (verbosity <= 0.70) {
        return "balanced";
    }
    return "detailed";
}

std::string verbosity_label(double verbosity) {
    return verbosity_level_from_value(verbosity);
}

bool StyleKnobs::valid() const noexcept {
    const auto in_unit = [](double value) {
        return std::isfinite(value) && value >= kUnitMin && value <= kUnitMax;
    };
    const auto voice_index = static_cast<std::size_t>(voice);
    const auto tone_index = static_cast<std::size_t>(tone);
    if (voice_index >= kVoiceNames.size() || tone_index >= kToneNames.size()) {
        return false;
    }
    return in_unit(verbosity) && in_unit(humor) && in_unit(warmth) &&
           in_unit(formality) && in_unit(precision) && in_unit(directness) &&
           in_unit(empathy) && in_unit(enthusiasm);
}

bool StyleKnobs::clamp_values() {
    const StyleKnobs before = *this;
    verbosity = clamp_unit(verbosity);
    humor = clamp_unit(humor);
    warmth = clamp_unit(warmth);
    formality = clamp_unit(formality);
    precision = clamp_unit(precision);
    directness = clamp_unit(directness);
    empathy = clamp_unit(empathy);
    enthusiasm = clamp_unit(enthusiasm);
    return !(*this == before);
}

void StyleKnobs::clamp() {
    (void)clamp_values();
}

StyleKnobs StyleKnobs::interpolated(const StyleKnobs& other,
                                    double weight) const {
    StyleKnobs out = *this;
    out.interpolate(other, weight);
    return out;
}

StyleKnobs& StyleKnobs::interpolate(const StyleKnobs& other, double weight) {
    weight = clamp_range(weight, 0.0, 1.0);
    auto mix = [weight](double a, double b) {
        return clamp_unit(a * (1.0 - weight) + b * weight);
    };
    verbosity = mix(verbosity, other.verbosity);
    humor = mix(humor, other.humor);
    warmth = mix(warmth, other.warmth);
    formality = mix(formality, other.formality);
    precision = mix(precision, other.precision);
    directness = mix(directness, other.directness);
    empathy = mix(empathy, other.empathy);
    enthusiasm = mix(enthusiasm, other.enthusiasm);
    if (weight >= 0.5) {
        voice = other.voice;
        tone = other.tone;
    }
    return *this;
}

bool StyleKnobs::set_verbosity_level(std::string_view level) {
    double value = 0.0;
    if (!verbosity_from_level(level, value)) {
        return false;
    }
    verbosity = value;
    return true;
}

std::string StyleKnobs::verbosity_level() const {
    return verbosity_label(verbosity);
}

bool StyleKnobs::operator==(const StyleKnobs& other) const {
    const auto near = [](double a, double b) {
        return std::fabs(a - b) <= 1e-12;
    };
    return voice == other.voice && tone == other.tone &&
           near(verbosity, other.verbosity) && near(humor, other.humor) &&
           near(warmth, other.warmth) && near(formality, other.formality) &&
           near(precision, other.precision) &&
           near(directness, other.directness) && near(empathy, other.empathy) &&
           near(enthusiasm, other.enthusiasm);
}

bool StyleKnobs::operator!=(const StyleKnobs& other) const {
    return !(*this == other);
}

const char* style_dimension_name(StyleDimension dim) noexcept {
    const auto index = static_cast<std::size_t>(dim);
    if (index >= kDimensionNames.size()) {
        return "unknown";
    }
    return kDimensionNames[index];
}

bool style_dimension_from_name(std::string_view name, StyleDimension& out) {
    const std::string key = normalize_token(name);
    if (key.empty()) {
        return false;
    }
    for (std::size_t i = 0; i < kDimensionNames.size(); ++i) {
        if (key == kDimensionNames[i]) {
            out = static_cast<StyleDimension>(i);
            return true;
        }
    }
    if (key == "concise" || key == "conciseness" || key == "length") {
        out = StyleDimension::Verbosity;
        return true;
    }
    if (key == "innovation" || key == "novelty") {
        out = StyleDimension::Creativity;
        return true;
    }
    if (key == "order" || key == "organization") {
        out = StyleDimension::Structure;
        return true;
    }
    if (key == "confidence" || key == "assertive") {
        out = StyleDimension::Assertiveness;
        return true;
    }
    return false;
}

StyleConditioningVector::StyleConditioningVector() {
    values_.fill(0.0);
}

StyleConditioningVector::StyleConditioningVector(
    const std::array<double, kStyleDimensionCount>& values) {
    for (std::size_t i = 0; i < kStyleDimensionCount; ++i) {
        values_[i] = std::isfinite(values[i]) ? values[i] : 0.0;
    }
}

double StyleConditioningVector::get(StyleDimension dim) const noexcept {
    return get(static_cast<std::size_t>(dim));
}

double StyleConditioningVector::get(std::size_t index) const noexcept {
    if (index >= kStyleDimensionCount) {
        return 0.0;
    }
    return values_[index];
}

bool StyleConditioningVector::set(StyleDimension dim, double value,
                                  bool clamp) {
    return set(static_cast<std::size_t>(dim), value, clamp);
}

bool StyleConditioningVector::set(std::size_t index, double value,
                                  bool clamp) {
    if (index >= kStyleDimensionCount || !std::isfinite(value)) {
        return false;
    }
    values_[index] = clamp ? clamp_unit(value) : value;
    return true;
}

const std::array<double, kStyleDimensionCount>&
StyleConditioningVector::values() const noexcept {
    return values_;
}

bool StyleConditioningVector::clamp_values() {
    bool changed = false;
    for (double& value : values_) {
        const double clamped = clamp_unit(value);
        if (clamped != value) {
            value = clamped;
            changed = true;
        }
    }
    return changed;
}

bool StyleConditioningVector::valid() const noexcept {
    for (double value : values_) {
        if (!std::isfinite(value)) {
            return false;
        }
    }
    return true;
}

double StyleConditioningVector::magnitude() const {
    double sum_sq = 0.0;
    for (double value : values_) {
        sum_sq += value * value;
    }
    return std::sqrt(sum_sq);
}

StyleConditioningVector StyleConditioningVector::unit() const {
    const double norm = magnitude();
    if (norm <= 1e-12) {
        return StyleConditioningVector();
    }
    std::array<double, kStyleDimensionCount> out{};
    for (std::size_t i = 0; i < kStyleDimensionCount; ++i) {
        out[i] = values_[i] / norm;
    }
    StyleConditioningVector result;
    for (std::size_t i = 0; i < kStyleDimensionCount; ++i) {
        // Unit vectors may exceed 1 in a coordinate; store without clamping.
        result.values_[i] = out[i];
    }
    return result;
}

double StyleConditioningVector::distance(
    const StyleConditioningVector& other) const {
    double sum_sq = 0.0;
    for (std::size_t i = 0; i < kStyleDimensionCount; ++i) {
        const double delta = values_[i] - other.values_[i];
        sum_sq += delta * delta;
    }
    return std::sqrt(sum_sq / static_cast<double>(kStyleDimensionCount));
}

double StyleConditioningVector::cosine_similarity(
    const StyleConditioningVector& other) const {
    const double mag_a = magnitude();
    const double mag_b = other.magnitude();
    if (mag_a <= 1e-12 || mag_b <= 1e-12) {
        return 0.0;
    }
    double dot = 0.0;
    for (std::size_t i = 0; i < kStyleDimensionCount; ++i) {
        dot += values_[i] * other.values_[i];
    }
    return clamp_range(dot / (mag_a * mag_b), -1.0, 1.0);
}

std::string StyleConditioningVector::to_string() const {
    std::ostringstream stream;
    stream << "[";
    for (std::size_t i = 0; i < kStyleDimensionCount; ++i) {
        if (i != 0) {
            stream << ", ";
        }
        stream << kDimensionNames[i] << "=" << format_fixed(values_[i], 3);
    }
    stream << "]";
    return stream.str();
}

bool StyleConditioningVector::operator==(
    const StyleConditioningVector& other) const {
    for (std::size_t i = 0; i < kStyleDimensionCount; ++i) {
        if (std::fabs(values_[i] - other.values_[i]) > 1e-12) {
            return false;
        }
    }
    return true;
}

bool StyleConditioningVector::operator!=(
    const StyleConditioningVector& other) const {
    return !(*this == other);
}

const char* style_normalization_name(StyleNormalization mode) noexcept {
    switch (mode) {
        case StyleNormalization::None:
            return "none";
        case StyleNormalization::Unit:
            return "unit";
        case StyleNormalization::Centered:
            return "centered";
    }
    return "none";
}

bool style_normalization_from_name(std::string_view name,
                                   StyleNormalization& out) {
    const std::string key = normalize_token(name);
    if (key == "none" || key == "raw" || key == "identity") {
        out = StyleNormalization::None;
        return true;
    }
    if (key == "unit" || key == "l2" || key == "normalized") {
        out = StyleNormalization::Unit;
        return true;
    }
    if (key == "centered" || key == "center" || key == "zero_centered" ||
        key == "signed") {
        out = StyleNormalization::Centered;
        return true;
    }
    return false;
}

bool StyleConditioningConfig::valid() const noexcept {
    const auto mode_index = static_cast<std::size_t>(normalization);
    return std::isfinite(scale) && scale >= 0.0 && scale <= 16.0 &&
           mode_index <= static_cast<std::size_t>(StyleNormalization::Centered) &&
           std::isfinite(creativity_bias) && creativity_bias >= -1.0 &&
           creativity_bias <= 1.0;
}

bool StyleConditioningConfig::clamp_values() {
    const StyleConditioningConfig before = *this;
    scale = clamp_range(scale, 0.0, 16.0);
    creativity_bias = clamp_range(creativity_bias, -1.0, 1.0);
    return !(*this == before);
}

StyleConditioningVector StyleConditioningConfig::build(
    const TraitVector& traits, const StyleKnobs& knobs) const {
    StyleConditioningVector raw =
        derive_style_conditioning(traits, knobs, creativity_bias,
                                  include_trait_signal);

    std::array<double, kStyleDimensionCount> out{};
    if (normalization == StyleNormalization::None) {
        for (std::size_t i = 0; i < kStyleDimensionCount; ++i) {
            out[i] = raw.get(i);
        }
    } else if (normalization == StyleNormalization::Centered) {
        for (std::size_t i = 0; i < kStyleDimensionCount; ++i) {
            out[i] = raw.get(i) * 2.0 - 1.0;
        }
    } else {
        const double norm = raw.magnitude();
        for (std::size_t i = 0; i < kStyleDimensionCount; ++i) {
            out[i] = norm <= 1e-12 ? 0.0 : raw.get(i) / norm;
        }
    }

    for (double& value : out) {
        const double scaled = value * scale;
        value = std::isfinite(scaled) ? scaled : 0.0;
    }
    return StyleConditioningVector(out);
}

bool StyleConditioningConfig::operator==(
    const StyleConditioningConfig& other) const {
    return std::fabs(scale - other.scale) <= 1e-12 &&
           normalization == other.normalization &&
           include_trait_signal == other.include_trait_signal &&
           std::fabs(creativity_bias - other.creativity_bias) <= 1e-12;
}

bool StyleConditioningConfig::operator!=(
    const StyleConditioningConfig& other) const {
    return !(*this == other);
}

StyleConditioningVector derive_style_conditioning(const TraitVector& traits,
                                                  const StyleKnobs& knobs,
                                                  double creativity_bias,
                                                  bool include_trait_signal) {
    std::array<double, kStyleDimensionCount> values{};
    const double openness = traits.get(TraitId::Openness);
    const double conscientiousness = traits.get(TraitId::Conscientiousness);
    const double extraversion = traits.get(TraitId::Extraversion);
    const double agreeableness = traits.get(TraitId::Agreeableness);
    const double neuroticism = traits.get(TraitId::Neuroticism);
    const double honesty = traits.get(TraitId::HonestyHumility);
    const double trait_weight = include_trait_signal ? 1.0 : 0.0;

    values[static_cast<std::size_t>(StyleDimension::Verbosity)] =
        clamp_unit(knobs.verbosity);
    values[static_cast<std::size_t>(StyleDimension::Humor)] =
        clamp_unit(knobs.humor);
    values[static_cast<std::size_t>(StyleDimension::Warmth)] =
        clamp_unit(0.75 * knobs.warmth + 0.25 * agreeableness * trait_weight);
    values[static_cast<std::size_t>(StyleDimension::Formality)] =
        clamp_unit(knobs.formality);
    values[static_cast<std::size_t>(StyleDimension::Precision)] =
        clamp_unit(0.80 * knobs.precision +
                   0.20 * conscientiousness * trait_weight);
    values[static_cast<std::size_t>(StyleDimension::Directness)] =
        clamp_unit(knobs.directness);
    values[static_cast<std::size_t>(StyleDimension::Creativity)] =
        clamp_unit(0.55 * openness * trait_weight + 0.25 * knobs.humor +
                   0.15 * (1.0 - knobs.formality) +
                   0.05 * extraversion * trait_weight + creativity_bias);
    values[static_cast<std::size_t>(StyleDimension::Empathy)] =
        clamp_unit(0.55 * knobs.warmth + 0.45 * knobs.empathy);
    values[static_cast<std::size_t>(StyleDimension::Assertiveness)] =
        clamp_unit(0.45 * extraversion * trait_weight +
                   0.25 * knobs.directness +
                   0.30 * (1.0 - neuroticism * trait_weight));
    values[static_cast<std::size_t>(StyleDimension::Playfulness)] =
        clamp_unit(0.60 * knobs.humor + 0.40 * (1.0 - knobs.formality));
    values[static_cast<std::size_t>(StyleDimension::Structure)] =
        clamp_unit(0.65 * conscientiousness * trait_weight +
                   0.35 * (1.0 - openness * trait_weight));
    values[static_cast<std::size_t>(StyleDimension::Honesty)] =
        clamp_unit(0.5 * honesty * trait_weight + 0.5 * knobs.precision);

    return StyleConditioningVector(values);
}

}  // namespace qwan::reasoning::personality
