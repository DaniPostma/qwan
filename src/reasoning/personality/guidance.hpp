#pragma once

// Opt-in creativity / sampling guidance.
//
// Personality never overrides decoding settings unless creativity guidance is
// explicitly enabled (`CreativityGuidanceConfig::enabled == true` or the
// `reasoning.personality.creativity.enabled` setting).  When disabled the
// resolver echoes the schema/configuration values unchanged.

#include "settings.hpp"
#include "style.hpp"
#include "traits.hpp"

#include <string>

namespace qwan::reasoning::personality {

struct SamplingGuidance {
    double temperature = 0.7;
    double top_p = 0.9;
    int top_k = 40;
    double min_p = 0.05;
    int max_tokens = 512;
    double reasoning_temperature = 0.6;
    double reasoning_top_p = 0.95;
    int max_reasoning_tokens = 2048;
    double creativity = 0.5;

    bool temperature_modified = false;
    bool top_p_modified = false;
    bool max_tokens_modified = false;
    bool reasoning_temperature_modified = false;
    bool creativity_applied = false;

    std::string reasoning_style = "hybrid";
    std::string reasoning_verbosity = "medium";
    std::string rationale;
};

struct CreativityGuidanceConfig {
    // Opt-in: false keeps all sampling values at their configured defaults.
    bool enabled = false;

    // Maximum +/- temperature shift from a 0..1 creativity score.
    double temperature_span = 0.60;
    // Maximum +/- nucleus shift from a 0..1 creativity score.
    double top_p_span = 0.20;
    double min_temperature = 0.10;
    double max_temperature = 1.60;
    double min_top_p = 0.60;
    double max_top_p = 1.00;
    double creativity_bias = 0.0;      // [-1, 1] added before clamp
    bool adjust_top_p = true;
    bool adjust_reasoning_temperature = false;
    bool adjust_max_tokens = false;

    bool valid() const noexcept;
    bool clamp_values();
    bool operator==(const CreativityGuidanceConfig& other) const;
    bool operator!=(const CreativityGuidanceConfig& other) const;
};

// Deterministic 0..1 creativity score derived from openness, humor,
// formality and the configured bias.
double derive_creativity_score(const TraitVector& traits,
                               const StyleKnobs& knobs,
                               double creativity_bias = 0.0);

// Reads `inference.decoding.*`, `inference.limits.max_new_tokens` and
// `reasoning_latent.*` from `settings`, applies opt-in creativity guidance,
// and returns the complete sampling recommendation.
SamplingGuidance resolve_creativity_guidance(
    const TraitVector& traits, const StyleKnobs& knobs,
    const SettingsMap& settings,
    const CreativityGuidanceConfig& config = CreativityGuidanceConfig());

// Same as above, but additionally enables guidance from the
// `reasoning.personality.creativity.enabled` settings override.  Explicit
// `config.enabled` still wins when true; a settings key can opt in even when
// the passed config is disabled.
SamplingGuidance resolve_creativity_guidance_with_settings(
    const TraitVector& traits, const StyleKnobs& knobs,
    const SettingsMap& settings, const CreativityGuidanceConfig& config);

}  // namespace qwan::reasoning::personality
