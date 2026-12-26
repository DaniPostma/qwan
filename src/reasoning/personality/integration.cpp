#include "integration.hpp"

#include <algorithm>
#include <cmath>
#include <utility>

namespace qwan::reasoning::personality {
namespace {

constexpr double kEpsilon = 1e-9;

double clamp_unit(double value) {
    if (!std::isfinite(value)) {
        return 0.0;
    }
    return std::min(1.0, std::max(0.0, value));
}

void collect_adjusted_traits(const TraitVector& before, const TraitVector& after,
                             std::vector<std::string>& out) {
    for (std::size_t i = 0; i < kTraitCount; ++i) {
        const auto id = static_cast<TraitId>(i);
        if (std::fabs(before.get(id) - after.get(id)) > kEpsilon) {
            out.emplace_back(trait_name(id));
        }
    }
    std::vector<std::string> custom_names;
    for (const auto& entry : before.custom_traits()) {
        custom_names.push_back(entry.first);
    }
    for (const auto& entry : after.custom_traits()) {
        if (before.custom_traits().find(entry.first) ==
            before.custom_traits().end()) {
            custom_names.push_back(entry.first);
        }
    }
    std::sort(custom_names.begin(), custom_names.end());
    custom_names.erase(
        std::unique(custom_names.begin(), custom_names.end()),
        custom_names.end());
    for (const std::string& name : custom_names) {
        if (std::fabs(before.custom(name) - after.custom(name)) > kEpsilon) {
            out.push_back(name);
        }
    }
}

}  // namespace

bool StudentModelHints::valid() const noexcept {
    if (!traits.valid() || !std::isfinite(confidence) || confidence < 0.0 ||
        confidence > 1.0) {
        return false;
    }
    return true;
}

bool StudentAdaptationConfig::valid() const noexcept {
    return std::isfinite(max_trait_weight) && max_trait_weight >= 0.0 &&
           max_trait_weight <= 1.0 && std::isfinite(confidence_floor) &&
           confidence_floor >= 0.0 && confidence_floor <= 1.0;
}

bool StudentAdaptationConfig::clamp_values() {
    const StudentAdaptationConfig before = *this;
    max_trait_weight = clamp_unit(max_trait_weight);
    confidence_floor = clamp_unit(confidence_floor);
    return !(std::fabs(before.max_trait_weight - max_trait_weight) <= 1e-12 &&
             std::fabs(before.confidence_floor - confidence_floor) <= 1e-12 &&
             before.enabled == enabled && before.clamp_traits == clamp_traits);
}

double student_blend_weight(const StudentModelHints& hints,
                            const StudentAdaptationConfig& config) {
    if (!config.enabled || hints.empty() || !hints.valid()) {
        return 0.0;
    }
    const double confidence = clamp_unit(hints.confidence);
    const double floor = clamp_unit(config.confidence_floor);
    if (confidence < floor) {
        return 0.0;
    }
    return clamp_unit(confidence * clamp_unit(config.max_trait_weight));
}

PersonalityProfile blend_traits_with_student_hints(
    const PersonalityProfile& base, const StudentModelHints& hints,
    const StudentAdaptationConfig& config) {
    return adapt_profile_to_student_hints(base, hints, config).profile;
}

StudentAdaptationResult adapt_profile_to_student_hints(
    const PersonalityProfile& base, const StudentModelHints& hints,
    const StudentAdaptationConfig& config) {
    StudentAdaptationResult result;
    result.profile = base;

    StudentAdaptationConfig effective = config;
    effective.clamp_values();
    const double weight = student_blend_weight(hints, effective);
    result.effective_weight = weight;
    if (weight <= 0.0) {
        result.rationale = !config.enabled
                               ? "student adaptation disabled"
                           : hints.empty() ? "no student hints supplied"
                           : !hints.valid()
                               ? "student hints invalid"
                               : "student confidence below floor";
        return result;
    }

    TraitVector previous = result.profile.traits;
    TraitVector blended = previous.blended(hints.traits, weight);
    if (effective.clamp_traits) {
        blended.clamp();
    }
    result.profile.traits = blended;
    collect_adjusted_traits(previous, blended, result.adjusted_traits);
    result.changed = !result.adjusted_traits.empty() ||
                     previous != blended;

    if (!result.profile.valid()) {
        result.profile.traits = previous;
        result.adjusted_traits.clear();
        result.changed = false;
        result.effective_weight = 0.0;
        result.rationale = "adapted traits produced an invalid profile";
        return result;
    }

    result.rationale = "blended student hints at weight " +
                       std::to_string(weight);
    if (!hints.source.empty()) {
        result.rationale += " from " + hints.source;
    }
    return result;
}

bool apply_student_hints(PersonalityProfile& profile,
                         const StudentModelHints& hints,
                         const StudentAdaptationConfig& config,
                         StudentAdaptationResult* result) {
    StudentAdaptationResult adapted =
        adapt_profile_to_student_hints(profile, hints, config);
    if (adapted.changed) {
        profile = adapted.profile;
    }
    if (result != nullptr) {
        *result = std::move(adapted);
    }
    return adapted.changed;
}

PromptOptions prompt_options_from_settings(const PromptOptions& base,
                                           const SettingsMap& settings) {
    PromptOptions out = base;
    const long long max_chars =
        get_setting_integer(settings, kKeyExtPromptMaxChars, 0);
    if (max_chars > 0) {
        const long long capped = std::min<long long>(max_chars, 1048576LL);
        out.max_chars = static_cast<std::size_t>(capped);
    }
    return out;
}

bool GenerationGuidance::valid() const noexcept {
    const auto finite = [](double value) { return std::isfinite(value); };
    return finite(sampling.temperature) && finite(sampling.top_p) &&
           finite(sampling.min_p) && finite(sampling.reasoning_temperature) &&
           finite(sampling.reasoning_top_p) &&
           finite(sampling.creativity) && style_conditioning.valid() &&
           prompt.character_count == prompt.prompt.size();
}

GenerationGuidance build_generation_guidance(
    const PersonalityProfile& profile, const SettingsMap& settings,
    const PromptOptions& prompt_options, const std::string& drift_reminder) {
    GenerationGuidance out;
    out.sampling = resolve_creativity_guidance_with_settings(
        profile.traits, profile.knobs, settings, profile.creativity);
    out.style_conditioning =
        profile.style_conditioning.build(profile.traits, profile.knobs);
    const PromptOptions options =
        prompt_options_from_settings(prompt_options, settings);
    SystemPromptAssembler assembler(settings);
    if (drift_reminder.empty()) {
        out.prompt = assembler.assemble(profile, options);
    } else {
        out.prompt = assembler.assemble(profile, drift_reminder, options);
        out.prompt_has_drift_reminder = true;
        out.drift_reminder = drift_reminder;
    }
    out.metadata["personality_name"] = profile.name;
    out.metadata["creativity_score"] =
        std::to_string(out.sampling.creativity);
    out.metadata["creativity_applied"] =
        out.sampling.creativity_applied ? "true" : "false";
    out.metadata["style_conditioning"] =
        out.style_conditioning.to_string();
    out.metadata["prompt_tokens"] =
        std::to_string(out.prompt.estimated_tokens);
    return out;
}

GenerationGuidance build_generation_guidance(
    const PersonalityProfile& profile, const SettingsMap& settings,
    const DriftReport& report, const PromptOptions& prompt_options) {
    std::string reminder;
    DriftDetector detector;
    if (detector.should_correct(report)) {
        reminder = detector.corrective_instruction(report);
    }
    GenerationGuidance out =
        build_generation_guidance(profile, settings, prompt_options, reminder);
    out.drift = report;
    out.has_drift = true;
    out.metadata["drift_severity"] = drift_severity_name(report.severity);
    out.metadata["drift_score"] = std::to_string(report.mean_score);
    return out;
}

}  // namespace qwan::reasoning::personality
