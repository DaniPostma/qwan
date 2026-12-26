#pragma once

// Voice, tone and numeric style knobs plus the fixed-width style
// conditioning vector consumed by the reasoning/student model.

#include "traits.hpp"

#include <array>
#include <cstddef>
#include <string>
#include <string_view>

namespace qwan::reasoning::personality {

enum class Voice {
    Neutral = 0,
    Warm,
    Crisp,
    Playful,
    Authoritative,
    Empathetic,
    Mentor,
    Analytical,
};

enum class Tone {
    Neutral = 0,
    Friendly,
    Direct,
    Encouraging,
    Witty,
    Serious,
    Supportive,
    Instructional,
};

const char* voice_name(Voice voice) noexcept;
const char* tone_name(Tone tone) noexcept;
bool voice_from_name(std::string_view name, Voice& out);
bool tone_from_name(std::string_view name, Tone& out);

// Numeric knobs are all in [0, 1].  Defaults mirror the QWAN master settings
// schema (`personality.tone.*` and `personality.style.verbosity=balanced`).
struct StyleKnobs {
    Voice voice = Voice::Neutral;
    Tone tone = Tone::Neutral;
    double verbosity = 0.55;    // terse 0.1 .. detailed 0.85
    double humor = 0.20;
    double warmth = 0.60;
    double formality = 0.40;
    double precision = 0.75;
    double directness = 0.70;
    double empathy = 0.60;
    double enthusiasm = 0.40;

    bool valid() const noexcept;
    bool clamp_values();
    void clamp();

    // Linear interpolation of every field; voice/tone switch at weight >= 0.5.
    StyleKnobs interpolated(const StyleKnobs& other, double weight) const;
    StyleKnobs& interpolate(const StyleKnobs& other, double weight);

    // Maps the master-schema enum values terse/concise/balanced/detailed.
    bool set_verbosity_level(std::string_view level);
    std::string verbosity_level() const;

    bool operator==(const StyleKnobs& other) const;
    bool operator!=(const StyleKnobs& other) const;
};

// Maps the schema `personality.style.verbosity` enum to a continuous knob.
bool verbosity_from_level(std::string_view level, double& out);
const char* verbosity_level_from_value(double verbosity);
std::string verbosity_label(double verbosity);

inline constexpr std::size_t kStyleDimensionCount = 12;

enum class StyleDimension : std::size_t {
    Verbosity = 0,
    Humor = 1,
    Warmth = 2,
    Formality = 3,
    Precision = 4,
    Directness = 5,
    Creativity = 6,
    Empathy = 7,
    Assertiveness = 8,
    Playfulness = 9,
    Structure = 10,
    Honesty = 11,
};

const char* style_dimension_name(StyleDimension dim) noexcept;
bool style_dimension_from_name(std::string_view name, StyleDimension& out);

class StyleConditioningVector {
public:
    StyleConditioningVector();

    explicit StyleConditioningVector(
        const std::array<double, kStyleDimensionCount>& values);

    double get(StyleDimension dim) const noexcept;
    double get(std::size_t index) const noexcept;
    bool set(StyleDimension dim, double value, bool clamp = true);
    bool set(std::size_t index, double value, bool clamp = true);

    const std::array<double, kStyleDimensionCount>& values() const noexcept;

    bool clamp_values();
    // Finite-value validation.  Raw style vectors use [0, 1], while unit or
    // centered conditioning vectors may carry signed coordinates.
    bool valid() const noexcept;

    // Euclidean L2 norm and unit-normalised copy (zero vector stays zero).
    double magnitude() const;
    StyleConditioningVector unit() const;

    double distance(const StyleConditioningVector& other) const;
    double cosine_similarity(const StyleConditioningVector& other) const;

    // Deterministic "[verbosity=0.550, humor=0.200, ...]" rendering.
    std::string to_string() const;

    bool operator==(const StyleConditioningVector& other) const;
    bool operator!=(const StyleConditioningVector& other) const;

private:
    std::array<double, kStyleDimensionCount> values_{};
};

enum class StyleNormalization {
    None = 0,
    Unit,
    Centered,
};

const char* style_normalization_name(StyleNormalization mode) noexcept;
bool style_normalization_from_name(std::string_view name,
                                   StyleNormalization& out);

struct StyleConditioningConfig {
    double scale = 1.0;
    StyleNormalization normalization = StyleNormalization::None;
    bool include_trait_signal = true;
    // Offset added to the derived creativity coordinate before clamping.
    double creativity_bias = 0.0;

    bool valid() const noexcept;
    bool clamp_values();

    StyleConditioningVector build(const TraitVector& traits,
                                  const StyleKnobs& knobs) const;

    bool operator==(const StyleConditioningConfig& other) const;
    bool operator!=(const StyleConditioningConfig& other) const;
};

// Builds the raw, unit-range style vector from traits and knobs without a
// configuration's normalisation.  Exposed for diagnostics and drift checks.
StyleConditioningVector derive_style_conditioning(const TraitVector& traits,
                                                  const StyleKnobs& knobs,
                                                  double creativity_bias = 0.0,
                                                  bool include_trait_signal = true);

}  // namespace qwan::reasoning::personality
