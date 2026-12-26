#pragma once

// Personality trait vector for the QWAN reasoning/personality engine.
//
// Traits are normalised to [0, 1].  Seven canonical dimensions cover the
// Big Five (OCEAN) and HEXACO models: openness, conscientiousness,
// extraversion, agreeableness, neuroticism, honesty-humility and
// emotionality.  Arbitrary project-specific dimensions can be stored in the
// sorted `custom` map without breaking serialisation or distance metrics.

#include <array>
#include <cstddef>
#include <map>
#include <string>
#include <string_view>
#include <vector>

namespace qwan::reasoning::personality {

inline constexpr std::size_t kTraitCount = 7;

enum class TraitId : std::size_t {
    Openness = 0,
    Conscientiousness = 1,
    Extraversion = 2,
    Agreeableness = 3,
    Neuroticism = 4,
    HonestyHumility = 5,
    Emotionality = 6,
};

// Canonical lower_snake_case name, e.g. "openness", "honesty_humility".
const char* trait_name(TraitId id) noexcept;

// Short human-readable description used in prompt assembly.
const char* trait_description(TraitId id) noexcept;

// Accepts canonical names, short aliases (o, c, e, a, n, h, hh),
// prefixed names ("bigfive.openness", "hexaco.honesty_humility") and
// case-insensitive / hyphenated variants.  "hexaco.e" resolves to
// extraversion, never emotionality.
bool trait_from_name(std::string_view name, TraitId& out);

class TraitVector {
public:
    // All canonical traits start at 0.5 (balanced), no custom traits.
    TraitVector();

    explicit TraitVector(const std::array<double, kTraitCount>& values);

    // Big Five constructor: (openness, conscientiousness, extraversion,
    // agreeableness, neuroticism).  Emotionality mirrors neuroticism.
    static TraitVector big_five(double openness, double conscientiousness,
                                double extraversion, double agreeableness,
                                double neuroticism);

    // HEXACO constructor: (honesty_humility, emotionality, extraversion,
    // agreeableness, conscientiousness, openness).  Neuroticism mirrors
    // emotionality.
    static TraitVector hexaco(double honesty_humility, double emotionality,
                              double extraversion, double agreeableness,
                              double conscientiousness, double openness);

    double get(TraitId id) const noexcept;
    bool set(TraitId id, double value, bool clamp = true);

    // Name-based accessors also search custom traits.  Returns 0.5 and sets
    // `found` to false when unknown.
    double get(std::string_view name, bool* found = nullptr) const;
    bool set(std::string_view name, double value, bool clamp = true);

    double custom(std::string_view name, double fallback = 0.5) const;
    bool set_custom(std::string_view name, double value, bool clamp = true);
    bool has_custom(std::string_view name) const;
    bool erase_custom(std::string_view name);

    const std::array<double, kTraitCount>& values() const noexcept;
    const std::map<std::string, double>& custom_traits() const noexcept;
    std::size_t custom_count() const noexcept;

    // Clamp canonical and custom values into [0, 1]; returns true when any
    // value changed.
    bool clamp_values();
    void clamp();

    // True when every canonical and custom value is finite and in [0, 1],
    // and custom names are non-empty and do not shadow canonical names.
    bool valid() const noexcept;

    // Root-mean-square distance over canonical dimensions plus the union of
    // custom trait names (missing custom values default to 0.5). Range 0..1.
    double distance(const TraitVector& other) const;

    // 1 - distance, clamped to [0, 1].
    double similarity(const TraitVector& other) const;

    // Linear interpolation: this * (1 - weight) + other * weight.
    TraitVector blended(const TraitVector& other, double weight) const;
    TraitVector& blend(const TraitVector& other, double weight);

    // Convenience: list of "name=0.82" strings in deterministic order.
    std::vector<std::string> summary() const;

    bool operator==(const TraitVector& other) const;
    bool operator!=(const TraitVector& other) const;

private:
    std::array<double, kTraitCount> values_{};
    std::map<std::string, double> custom_;
};

// Normalises a free-form trait/custom name: lowercase, trims whitespace,
// converts spaces and hyphens to underscores.
std::string normalize_trait_name(std::string_view name);

}  // namespace qwan::reasoning::personality
