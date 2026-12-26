#include "guidance.hpp"

#include <algorithm>
#include <cmath>
#include <sstream>
#include <utility>

namespace qwan::reasoning::personality {
namespace {

double clamp_value(double value, double low, double high) {
    if (!std::isfinite(value)) {
        return low;
    }
    return std::min(high, std::max(low, value));
}

std::string format_three(double value) {
    std::ostringstream stream;
    stream.setf(std::ios::fixed);
    stream.precision(3);
    stream << value;
    return stream.str();
}

std::string pick_enum(const SettingsMap& settings, std::string_view key,
                      const std::string& fallback,
                      const char* const* allowed, std::size_t allowed_count) {
    const std::string value = get_setting_string(settings, key, fallback);
    for (std::size_t i = 0; i < allowed_count; ++i) {
        if (value == allowed[i]) {
            return value;
        }
    }
    return fallback;
}

double derive_creativity_raw(const TraitVector& traits,
                             const StyleKnobs& knobs, double bias) {
    const double openness = traits.get(TraitId::Openness);
    const double extraversion = traits.get(TraitId::Extraversion);
    const double score = 0.55 * openness + 0.25 * knobs.humor +
                         0.15 * (1.0 - knobs.formality) +
                         0.05 * extraversion + bias;
    return clamp_value(score, 0.0, 1.0);
}

}  // namespace

bool CreativityGuidanceConfig::valid() const noexcept {
    const auto check = [](double value, double low, double high) {
        return std::isfinite(value) && value >= low && value <= high;
    };
    return check(temperature_span, 0.0, 4.0) &&
           check(top_p_span, 0.0, 1.0) &&
           check(min_temperature, 0.0, 5.0) &&
           check(max_temperature, 0.0, 5.0) &&
           min_temperature <= max_temperature &&
           check(min_top_p, 0.0, 1.0) && check(max_top_p, 0.0, 1.0) &&
           min_top_p <= max_top_p && check(creativity_bias, -1.0, 1.0);
}

bool CreativityGuidanceConfig::clamp_values() {
    const CreativityGuidanceConfig before = *this;
    temperature_span = clamp_value(temperature_span, 0.0, 4.0);
    top_p_span = clamp_value(top_p_span, 0.0, 1.0);
    min_temperature = clamp_value(min_temperature, 0.0, 5.0);
    max_temperature = clamp_value(max_temperature, 0.0, 5.0);
    if (min_temperature > max_temperature) {
        std::swap(min_temperature, max_temperature);
    }
    min_top_p = clamp_value(min_top_p, 0.0, 1.0);
    max_top_p = clamp_value(max_top_p, 0.0, 1.0);
    if (min_top_p > max_top_p) {
        std::swap(min_top_p, max_top_p);
    }
    creativity_bias = clamp_value(creativity_bias, -1.0, 1.0);
    return !(*this == before);
}

bool CreativityGuidanceConfig::operator==(
    const CreativityGuidanceConfig& other) const {
    const auto near = [](double a, double b) {
        return std::fabs(a - b) <= 1e-12;
    };
    return enabled == other.enabled &&
           near(temperature_span, other.temperature_span) &&
           near(top_p_span, other.top_p_span) &&
           near(min_temperature, other.min_temperature) &&
           near(max_temperature, other.max_temperature) &&
           near(min_top_p, other.min_top_p) &&
           near(max_top_p, other.max_top_p) &&
           near(creativity_bias, other.creativity_bias) &&
           adjust_top_p == other.adjust_top_p &&
           adjust_reasoning_temperature ==
               other.adjust_reasoning_temperature &&
           adjust_max_tokens == other.adjust_max_tokens;
}

bool CreativityGuidanceConfig::operator!=(
    const CreativityGuidanceConfig& other) const {
    return !(*this == other);
}

double derive_creativity_score(const TraitVector& traits,
                               const StyleKnobs& knobs,
                               double creativity_bias) {
    return derive_creativity_raw(traits, knobs, creativity_bias);
}

SamplingGuidance resolve_creativity_guidance(
    const TraitVector& traits, const StyleKnobs& knobs,
    const SettingsMap& settings, const CreativityGuidanceConfig& config) {
    SamplingGuidance out;

    // Baseline values mirror the master settings schema defaults.
    out.temperature = get_setting_number(settings, kKeyTemperature, 0.7);
    out.top_p = get_setting_number(settings, kKeyTopP, 0.9);
    out.top_k = static_cast<int>(
        std::llround(get_setting_number(settings, kKeyTopK, 40.0)));
    out.min_p = get_setting_number(settings, kKeyMinP, 0.05);
    out.max_tokens = static_cast<int>(
        std::llround(get_setting_number(settings, kKeyMaxNewTokens, 512.0)));
    out.reasoning_temperature =
        get_setting_number(settings, kKeyReasoningTemperature, 0.6);
    out.reasoning_top_p =
        get_setting_number(settings, kKeyReasoningTopP, 0.95);
    out.max_reasoning_tokens = static_cast<int>(std::llround(
        get_setting_number(settings, kKeyMaxReasoningTokens, 2048.0)));

    static const char* const kReasoningStyles[] = {
        "off", "latent", "explicit", "hybrid", "tree", "self_consistency"};
    static const char* const kReasoningVerbosity[] = {
        "minimal", "low", "medium", "high"};
    out.reasoning_style =
        pick_enum(settings, kKeyReasoningStyle, "hybrid", kReasoningStyles,
                  sizeof(kReasoningStyles) / sizeof(kReasoningStyles[0]));
    out.reasoning_verbosity = pick_enum(
        settings, kKeyReasoningVerbosity, "medium", kReasoningVerbosity,
        sizeof(kReasoningVerbosity) / sizeof(kReasoningVerbosity[0]));

    // Guard baseline values even if a caller supplied out-of-range settings.
    out.temperature = clamp_value(out.temperature, 0.0, 5.0);
    out.top_p = clamp_value(out.top_p, 0.0, 1.0);
    out.top_k = std::max(0, out.top_k);
    out.min_p = clamp_value(out.min_p, 0.0, 1.0);
    out.max_tokens = std::max(1, out.max_tokens);
    out.reasoning_temperature =
        clamp_value(out.reasoning_temperature, 0.0, 3.0);
    out.reasoning_top_p = clamp_value(out.reasoning_top_p, 0.0, 1.0);
    out.max_reasoning_tokens = std::max(0, out.max_reasoning_tokens);

    out.creativity = derive_creativity_raw(traits, knobs,
                                           config.creativity_bias);

    if (!config.enabled) {
        out.rationale = "creativity guidance disabled (opt-in not enabled)";
        return out;
    }

    CreativityGuidanceConfig effective = config;
    effective.clamp_values();

    const double center = out.creativity - 0.5;
    const double base_temperature = out.temperature;
    const double base_top_p = out.top_p;
    const double base_max_tokens = static_cast<double>(out.max_tokens);
    const double base_reasoning_temperature = out.reasoning_temperature;

    const double low_t = std::max(0.0, effective.min_temperature);
    const double high_t = std::min(5.0, effective.max_temperature);
    double new_temperature =
        base_temperature + center * 2.0 * effective.temperature_span;
    new_temperature = clamp_value(new_temperature, low_t, high_t);
    out.temperature = new_temperature;
    out.temperature_modified =
        std::fabs(new_temperature - base_temperature) > 1e-9;

    if (effective.adjust_top_p) {
        double new_top_p =
            base_top_p - center * 2.0 * effective.top_p_span;
        new_top_p = clamp_value(new_top_p, effective.min_top_p,
                                effective.max_top_p);
        new_top_p = clamp_value(new_top_p, 0.0, 1.0);
        out.top_p = new_top_p;
        out.top_p_modified =
            std::fabs(new_top_p - base_top_p) > 1e-9;
    }

    if (effective.adjust_reasoning_temperature) {
        double new_reasoning_temperature =
            base_reasoning_temperature +
            center * 2.0 * effective.temperature_span * 0.5;
        new_reasoning_temperature =
            clamp_value(new_reasoning_temperature, 0.0, 3.0);
        out.reasoning_temperature = new_reasoning_temperature;
        out.reasoning_temperature_modified =
            std::fabs(new_reasoning_temperature -
                      base_reasoning_temperature) > 1e-9;
    }

    if (effective.adjust_max_tokens) {
        const double scale = 0.65 + 0.70 * clamp_value(knobs.verbosity, 0.0, 1.0);
        int new_max = static_cast<int>(
            std::llround(base_max_tokens * scale));
        new_max = std::max(1, new_max);
        out.max_tokens = new_max;
        out.max_tokens_modified =
            std::fabs(static_cast<double>(new_max) - base_max_tokens) > 0.5;
    }

    out.creativity_applied = true;
    std::ostringstream rationale;
    rationale << "opt-in creativity guidance: score="
              << format_three(out.creativity) << ", temperature "
              << format_three(base_temperature) << " -> "
              << format_three(out.temperature);
    if (effective.adjust_top_p) {
        rationale << ", top_p " << format_three(base_top_p) << " -> "
                  << format_three(out.top_p);
    }
    if (effective.adjust_reasoning_temperature) {
        rationale << ", reasoning_temperature "
                  << format_three(base_reasoning_temperature) << " -> "
                  << format_three(out.reasoning_temperature);
    }
    if (effective.adjust_max_tokens) {
        rationale << ", max_tokens " << static_cast<long long>(base_max_tokens)
                  << " -> " << out.max_tokens;
    }
    out.rationale = rationale.str();
    return out;
}

SamplingGuidance resolve_creativity_guidance_with_settings(
    const TraitVector& traits, const StyleKnobs& knobs,
    const SettingsMap& settings, const CreativityGuidanceConfig& config) {
    CreativityGuidanceConfig effective = config;
    if (const SettingValue* value =
            find_setting(settings, kKeyExtCreativityEnabled)) {
        effective.enabled = value->as_bool(effective.enabled);
    }
    return resolve_creativity_guidance(traits, knobs, settings, effective);
}

}  // namespace qwan::reasoning::personality
