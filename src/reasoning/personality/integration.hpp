#pragma once

// Bridge between the personality engine, the reasoning/sampling settings and
// optional student-model observations.
//
// The student model never mutates a profile implicitly.  Callers pass
// `StudentModelHints` explicitly and opt into a bounded trait blend; confidence
// controls the blend weight and style/preset identity is preserved.  The
// generation bridge combines prompt assembly, opt-in creativity guidance and
// the fixed-width style-conditioning vector into a single structure that the
// reasoning loop can forward to the decoder and student model.

#include "drift.hpp"
#include "guidance.hpp"
#include "presets.hpp"
#include "profile.hpp"
#include "prompt.hpp"
#include "settings.hpp"
#include "style.hpp"
#include "traits.hpp"

#include <map>
#include <string>
#include <vector>

namespace qwan::reasoning::personality {

// Observed latent/style traits produced by a student model or a calibration
// run.  `confidence` is in [0, 1]; a zero confidence or `has_traits == false`
// disables adaptation.
struct StudentModelHints {
    TraitVector traits;
    bool has_traits = false;
    double confidence = 0.0;
    std::string source;
    std::string rationale;

    bool empty() const noexcept {
        return !has_traits || confidence <= 0.0;
    }

    bool valid() const noexcept;
};

struct StudentAdaptationConfig {
    bool enabled = true;
    // Upper bound on the blend weight at confidence 1.0.
    double max_trait_weight = 0.35;
    // Confidence values below this floor are ignored entirely.
    double confidence_floor = 0.10;
    // Clamp all resulting trait values into [0, 1].
    bool clamp_traits = true;

    bool valid() const noexcept;
    bool clamp_values();
};

struct StudentAdaptationResult {
    PersonalityProfile profile;
    bool changed = false;
    double effective_weight = 0.0;
    std::vector<std::string> adjusted_traits;
    std::string rationale;
};

// Effective blend weight in [0, 1] after applying config bounds and floor.
double student_blend_weight(const StudentModelHints& hints,
                            const StudentAdaptationConfig& config = {});

// Returns a copy of `base` whose trait vector is linearly blended toward the
// student hints while name/description/style/conditioning/creativity/metadata
// are preserved.
PersonalityProfile blend_traits_with_student_hints(
    const PersonalityProfile& base, const StudentModelHints& hints,
    const StudentAdaptationConfig& config = {});

// Same as above, with a detailed result (including which traits moved).
StudentAdaptationResult adapt_profile_to_student_hints(
    const PersonalityProfile& base, const StudentModelHints& hints,
    const StudentAdaptationConfig& config = {});

// In-place convenience.  Returns true when the profile changed; `result` is
// filled whenever supplied.
bool apply_student_hints(
    PersonalityProfile& profile, const StudentModelHints& hints,
    const StudentAdaptationConfig& config = {},
    StudentAdaptationResult* result = nullptr);

// Applies the optional prompt-size override
// `reasoning.personality.prompt.max_chars` to `base`.
PromptOptions prompt_options_from_settings(const PromptOptions& base,
                                           const SettingsMap& settings);

// Complete reasoning/decoder guidance for one generation turn.
struct GenerationGuidance {
    SamplingGuidance sampling;
    StyleConditioningVector style_conditioning;
    PromptAssembly prompt;
    DriftReport drift;
    bool has_drift = false;
    bool prompt_has_drift_reminder = false;
    std::string drift_reminder;
    std::map<std::string, std::string> metadata;

    bool valid() const noexcept;
};

// Builds sampling guidance (opt-in creativity), the style conditioning vector
// and the assembled system prompt from the same profile and settings map.
GenerationGuidance build_generation_guidance(
    const PersonalityProfile& profile, const SettingsMap& settings,
    const PromptOptions& prompt_options = {},
    const std::string& drift_reminder = std::string());

// Convenience overload that renders a corrective reminder from `report` when
// the report severity warrants correction and embeds it in the prompt.
GenerationGuidance build_generation_guidance(
    const PersonalityProfile& profile, const SettingsMap& settings,
    const DriftReport& report, const PromptOptions& prompt_options = {});

}  // namespace qwan::reasoning::personality
