#pragma once

// Deterministic JSON serialisation for personality traits, style knobs,
// profiles, flat settings maps and drift reports, plus atomic profile file
// save/load.  No third-party JSON library is used.

#include "drift.hpp"
#include "guidance.hpp"
#include "profile.hpp"
#include "settings.hpp"
#include "style.hpp"
#include "traits.hpp"

#include <string>
#include <string_view>

namespace qwan::reasoning::personality {

std::string to_json(const TraitVector& traits, bool pretty = false);
bool from_json(std::string_view json, TraitVector& out,
               std::string* error = nullptr);

std::string to_json(const StyleKnobs& knobs, bool pretty = false);
bool from_json(std::string_view json, StyleKnobs& out,
               std::string* error = nullptr);

std::string to_json(const StyleConditioningConfig& config,
                    bool pretty = false);
bool from_json(std::string_view json, StyleConditioningConfig& out,
               std::string* error = nullptr);

std::string to_json(const CreativityGuidanceConfig& config,
                    bool pretty = false);
bool from_json(std::string_view json, CreativityGuidanceConfig& out,
               std::string* error = nullptr);

std::string to_json(const PersonalityProfile& profile, bool pretty = true);
bool from_json(std::string_view json, PersonalityProfile& out,
               std::string* error = nullptr);

std::string serialize_profile(const PersonalityProfile& profile,
                              bool pretty = true);
bool deserialize_profile(std::string_view json, PersonalityProfile& out,
                         std::string* error = nullptr);

bool write_profile_file(const std::string& path,
                        const PersonalityProfile& profile,
                        std::string* error = nullptr);
bool read_profile_file(const std::string& path, PersonalityProfile& out,
                       std::string* error = nullptr);

std::string to_json(const SettingsMap& settings, bool pretty = false);
bool from_json(std::string_view json, SettingsMap& out,
               std::string* error = nullptr);

std::string to_json(const DriftReport& report, bool pretty = false);

inline constexpr const char* kProfileSchemaId =
    "qwan.personality.profile/1";

}  // namespace qwan::reasoning::personality
