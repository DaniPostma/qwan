#pragma once

// Built-in persona presets and a small custom registry.

#include "profile.hpp"

#include <string>
#include <string_view>
#include <vector>

namespace qwan::reasoning::personality {

struct PersonalityPreset {
    PersonalityProfile profile;
    std::vector<std::string> aliases;
    std::vector<std::string> tags;
};

// Built-in presets: balanced (default), concise, mentor, analyst, creative,
// friendly, formal, supportive, researcher, playful, stoic.
const std::vector<PersonalityPreset>& builtin_presets();

// Case-insensitive lookup across canonical names and aliases.
const PersonalityPreset* find_builtin_preset(std::string_view name);
bool profile_from_preset(std::string_view name, PersonalityProfile& out);
std::vector<std::string> builtin_preset_names();

class PresetRegistry {
public:
    PresetRegistry();
    explicit PresetRegistry(bool include_builtins);

    bool add(PersonalityPreset preset, bool overwrite = false,
             std::string* error = nullptr);
    bool remove(std::string_view name);
    const PersonalityPreset* find(std::string_view name) const;
    bool profile(std::string_view name, PersonalityProfile& out) const;
    const std::vector<PersonalityPreset>& presets() const noexcept;
    std::vector<std::string> names() const;

private:
    std::vector<PersonalityPreset> presets_;
};

std::string normalize_preset_name(std::string_view name);

}  // namespace qwan::reasoning::personality
