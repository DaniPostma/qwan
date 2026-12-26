#pragma once

// Aggregate personality profile: preset label, trait vector, style knobs,
// style-conditioning configuration, opt-in creativity configuration and
// free-form metadata.  This is the unit serialised to JSON and embedded in
// chat sessions.

#include "guidance.hpp"
#include "style.hpp"
#include "traits.hpp"

#include <cmath>
#include <map>
#include <string>

namespace qwan::reasoning::personality {

struct PersonalityProfile {
    std::string name = "balanced";
    std::string description = "Default balanced local assistant persona.";
    TraitVector traits;
    StyleKnobs knobs;
    StyleConditioningConfig style_conditioning;
    CreativityGuidanceConfig creativity;
    std::map<std::string, std::string> metadata;

    bool valid() const noexcept {
        return traits.valid() && knobs.valid() &&
               style_conditioning.valid() && creativity.valid();
    }

    bool clamp_values() {
        const PersonalityProfile before = *this;
        traits.clamp();
        knobs.clamp();
        style_conditioning.clamp_values();
        creativity.clamp_values();
        return !(*this == before);
    }

    void clamp() {
        (void)clamp_values();
    }

    std::string preset_name() const {
        return name;
    }

    bool operator==(const PersonalityProfile& other) const {
        return name == other.name && description == other.description &&
               traits == other.traits && knobs == other.knobs &&
               style_conditioning == other.style_conditioning &&
               creativity == other.creativity && metadata == other.metadata;
    }

    bool operator!=(const PersonalityProfile& other) const {
        return !(*this == other);
    }
};

}  // namespace qwan::reasoning::personality
