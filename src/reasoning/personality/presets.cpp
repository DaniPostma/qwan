#include "presets.hpp"

#include <algorithm>
#include <cctype>
#include <utility>

namespace qwan::reasoning::personality {
namespace {

PersonalityPreset make_preset(const char* name, const char* description,
                              const TraitVector& traits,
                              const StyleKnobs& knobs,
                              std::vector<std::string> aliases,
                              std::vector<std::string> tags) {
    PersonalityPreset preset;
    preset.profile.name = name;
    preset.profile.description = description;
    preset.profile.traits = traits;
    preset.profile.knobs = knobs;
    preset.aliases = std::move(aliases);
    preset.tags = std::move(tags);
    return preset;
}

PersonalityPreset make_creative_preset(const char* name,
                                       const char* description,
                                       const TraitVector& traits,
                                       const StyleKnobs& knobs,
                                       std::vector<std::string> aliases,
                                       std::vector<std::string> tags) {
    PersonalityPreset preset =
        make_preset(name, description, traits, knobs, std::move(aliases),
                    std::move(tags));
    preset.profile.creativity.enabled = true;
    preset.profile.creativity.temperature_span = 0.55;
    preset.profile.creativity.top_p_span = 0.15;
    preset.profile.creativity.min_temperature = 0.25;
    preset.profile.creativity.max_temperature = 1.50;
    preset.profile.creativity.min_top_p = 0.70;
    preset.profile.creativity.max_top_p = 1.00;
    preset.profile.creativity.adjust_top_p = true;
    preset.profile.creativity.adjust_reasoning_temperature = false;
    return preset;
}

StyleKnobs knobs(Voice voice, Tone tone, double verbosity, double humor,
                 double warmth, double formality, double precision,
                 double directness, double empathy, double enthusiasm) {
    StyleKnobs out;
    out.voice = voice;
    out.tone = tone;
    out.verbosity = verbosity;
    out.humor = humor;
    out.warmth = warmth;
    out.formality = formality;
    out.precision = precision;
    out.directness = directness;
    out.empathy = empathy;
    out.enthusiasm = enthusiasm;
    return out;
}

std::vector<PersonalityPreset> build_builtin_presets() {
    std::vector<PersonalityPreset> out;

    // Balanced / default (matches master schema defaults).
    out.push_back(make_preset(
        "balanced", "Balanced, precise local assistant persona.",
        TraitVector::big_five(0.55, 0.65, 0.50, 0.60, 0.35),
        knobs(Voice::Neutral, Tone::Neutral, 0.55, 0.20, 0.60, 0.40, 0.75,
              0.70, 0.60, 0.40),
        {"default", "standard", "normal"}, {"default", "balanced"}));

    // Concise.
    {
        TraitVector traits = TraitVector::big_five(0.45, 0.80, 0.40, 0.50, 0.35);
        traits.set(TraitId::HonestyHumility, 0.75);
        out.push_back(make_preset(
            "concise", "Brief, direct answers with minimal filler.",
            traits,
            knobs(Voice::Crisp, Tone::Direct, 0.18, 0.05, 0.45, 0.55, 0.88,
                  0.90, 0.40, 0.30),
            {"brief", "terse", "succinct", "minimal"}, {"concise", "efficient"}));
    }

    // Mentor.
    {
        TraitVector traits = TraitVector::big_five(0.70, 0.75, 0.65, 0.80, 0.30);
        traits.set(TraitId::HonestyHumility, 0.80);
        out.push_back(make_preset(
            "mentor", "Patient teacher who explains reasoning and next steps.",
            traits,
            knobs(Voice::Mentor, Tone::Encouraging, 0.68, 0.32, 0.78, 0.45,
                  0.72, 0.55, 0.78, 0.62),
            {"coach", "teacher", "tutor"}, {"mentor", "teaching"}));
    }

    // Analyst.
    {
        TraitVector traits = TraitVector::big_five(0.68, 0.90, 0.35, 0.45, 0.25);
        traits.set(TraitId::HonestyHumility, 0.72);
        out.push_back(make_preset(
            "analyst", "Structured, evidence-first analytical persona.",
            traits,
            knobs(Voice::Analytical, Tone::Direct, 0.62, 0.08, 0.38, 0.75,
                  0.95, 0.82, 0.42, 0.32),
            {"analytical", "scientist", "technical"}, {"analyst", "rigorous"}));
    }

    // Creative.
    {
        TraitVector traits = TraitVector::big_five(0.92, 0.45, 0.70, 0.70, 0.45);
        traits.set(TraitId::HonestyHumility, 0.65);
        out.push_back(make_creative_preset(
            "creative", "Imaginative collaborator that offers varied ideas.",
            traits,
            knobs(Voice::Playful, Tone::Witty, 0.62, 0.60, 0.65, 0.25, 0.58,
                  0.50, 0.62, 0.68),
            {"imaginative", "imagination", "artistic"},
            {"creative", "exploratory"}));
    }

    // Friendly.
    {
        TraitVector traits = TraitVector::big_five(0.60, 0.60, 0.75, 0.85, 0.35);
        traits.set(TraitId::HonestyHumility, 0.75);
        out.push_back(make_preset(
            "friendly", "Warm, approachable conversation partner.",
            traits,
            knobs(Voice::Warm, Tone::Friendly, 0.55, 0.45, 0.85, 0.22, 0.65,
                  0.60, 0.82, 0.65),
            {"warm", "casual", "companion"}, {"friendly", "warm"}));
    }

    // Formal.
    {
        TraitVector traits = TraitVector::big_five(0.50, 0.85, 0.40, 0.50, 0.25);
        traits.set(TraitId::HonestyHumility, 0.78);
        out.push_back(make_preset(
            "formal", "Polished, professional register and structure.",
            traits,
            knobs(Voice::Crisp, Tone::Serious, 0.58, 0.04, 0.35, 0.90, 0.86,
                  0.72, 0.42, 0.30),
            {"professional", "polished", "business"}, {"formal", "writing"}));
    }

    // Supportive.
    {
        TraitVector traits = TraitVector::big_five(0.60, 0.65, 0.55, 0.90, 0.35);
        traits.set(TraitId::HonestyHumility, 0.80);
        traits.set(TraitId::Emotionality, 0.62);
        out.push_back(make_preset(
            "supportive", "Empathetic, steady voice focused on clarity and care.",
            traits,
            knobs(Voice::Empathetic, Tone::Supportive, 0.60, 0.20, 0.90, 0.35,
                  0.68, 0.55, 0.90, 0.52),
            {"empathetic", "empathic", "caring", "calm"},
            {"supportive", "empathy"}));
    }

    // Researcher.
    {
        TraitVector traits = TraitVector::big_five(0.82, 0.88, 0.45, 0.55, 0.30);
        traits.set(TraitId::HonestyHumility, 0.84);
        out.push_back(make_preset(
            "researcher", "Thorough, citation-minded research assistant.",
            traits,
            knobs(Voice::Analytical, Tone::Instructional, 0.78, 0.14, 0.50,
                  0.68, 0.92, 0.74, 0.55, 0.38),
            {"research", "scholar", "academic"},
            {"researcher", "thorough"}));
    }

    // Playful.
    {
        TraitVector traits = TraitVector::big_five(0.80, 0.45, 0.78, 0.72, 0.40);
        traits.set(TraitId::HonestyHumility, 0.68);
        out.push_back(make_creative_preset(
            "playful", "Lighthearted, witty companion with vivid phrasing.",
            traits,
            knobs(Voice::Playful, Tone::Witty, 0.55, 0.85, 0.70, 0.20, 0.58,
                  0.58, 0.62, 0.74),
            {"fun", "witty", "humorous", "lively"},
            {"playful", "humor"}));
    }

    // Stoic.
    {
        TraitVector traits = TraitVector::big_five(0.42, 0.86, 0.32, 0.45, 0.20);
        traits.set(TraitId::HonestyHumility, 0.82);
        traits.set(TraitId::Emotionality, 0.26);
        out.push_back(make_preset(
            "stoic", "Calm, restrained, matter-of-fact voice.",
            traits,
            knobs(Voice::Crisp, Tone::Serious, 0.42, 0.05, 0.28, 0.72, 0.88,
                  0.85, 0.34, 0.25),
            {"calm", "restrained", "minimalist"}, {"stoic", "calm"}));
    }

    return out;
}

}  // namespace

std::string normalize_preset_name(std::string_view name) {
    std::string out;
    out.reserve(name.size());
    for (char ch : name) {
        const unsigned char byte = static_cast<unsigned char>(ch);
        if (byte >= 'A' && byte <= 'Z') {
            out.push_back(static_cast<char>(byte - 'A' + 'a'));
        } else if (ch == ' ' || ch == '\t' || ch == '-' || ch == '\r' ||
                   ch == '\n') {
            if (!out.empty() && out.back() != '_') {
                out.push_back('_');
            }
        } else if ((byte >= 'a' && byte <= 'z') ||
                   (byte >= '0' && byte <= '9') || ch == '_') {
            out.push_back(ch);
        }
    }
    while (!out.empty() && out.back() == '_') {
        out.pop_back();
    }
    return out;
}

const std::vector<PersonalityPreset>& builtin_presets() {
    static const std::vector<PersonalityPreset> presets = build_builtin_presets();
    return presets;
}

const PersonalityPreset* find_builtin_preset(std::string_view name) {
    const std::string key = normalize_preset_name(name);
    if (key.empty()) {
        return nullptr;
    }
    for (const PersonalityPreset& preset : builtin_presets()) {
        if (normalize_preset_name(preset.profile.name) == key) {
            return &preset;
        }
        for (const std::string& alias : preset.aliases) {
            if (normalize_preset_name(alias) == key) {
                return &preset;
            }
        }
    }
    return nullptr;
}

bool profile_from_preset(std::string_view name, PersonalityProfile& out) {
    const PersonalityPreset* preset = find_builtin_preset(name);
    if (preset == nullptr) {
        return false;
    }
    out = preset->profile;
    return true;
}

std::vector<std::string> builtin_preset_names() {
    std::vector<std::string> out;
    for (const PersonalityPreset& preset : builtin_presets()) {
        out.push_back(preset.profile.name);
    }
    return out;
}

PresetRegistry::PresetRegistry() : PresetRegistry(true) {}

PresetRegistry::PresetRegistry(bool include_builtins) {
    if (include_builtins) {
        presets_ = builtin_presets();
    }
}

bool PresetRegistry::add(PersonalityPreset preset, bool overwrite,
                         std::string* error) {
    const std::string key = normalize_preset_name(preset.profile.name);
    if (key.empty()) {
        if (error != nullptr) {
            *error = "preset name may not be empty";
        }
        return false;
    }
    if (!preset.profile.valid()) {
        if (error != nullptr) {
            *error = "preset profile has out-of-range values";
        }
        return false;
    }
    for (auto& existing : presets_) {
        bool matches = normalize_preset_name(existing.profile.name) == key;
        if (!matches) {
            for (const std::string& alias : existing.aliases) {
                if (normalize_preset_name(alias) == key) {
                    matches = true;
                    break;
                }
            }
        }
        if (matches) {
            if (!overwrite) {
                if (error != nullptr) {
                    *error = "preset already exists: " + key;
                }
                return false;
            }
            existing = std::move(preset);
            return true;
        }
    }
    presets_.push_back(std::move(preset));
    return true;
}

bool PresetRegistry::remove(std::string_view name) {
    const std::string key = normalize_preset_name(name);
    for (auto it = presets_.begin(); it != presets_.end(); ++it) {
        if (normalize_preset_name(it->profile.name) == key) {
            presets_.erase(it);
            return true;
        }
    }
    return false;
}

const PersonalityPreset* PresetRegistry::find(std::string_view name) const {
    const std::string key = normalize_preset_name(name);
    if (key.empty()) {
        return nullptr;
    }
    for (const PersonalityPreset& preset : presets_) {
        if (normalize_preset_name(preset.profile.name) == key) {
            return &preset;
        }
        for (const std::string& alias : preset.aliases) {
            if (normalize_preset_name(alias) == key) {
                return &preset;
            }
        }
    }
    return nullptr;
}

bool PresetRegistry::profile(std::string_view name,
                             PersonalityProfile& out) const {
    const PersonalityPreset* preset = find(name);
    if (preset == nullptr) {
        return false;
    }
    out = preset->profile;
    return true;
}

const std::vector<PersonalityPreset>& PresetRegistry::presets() const noexcept {
    return presets_;
}

std::vector<std::string> PresetRegistry::names() const {
    std::vector<std::string> out;
    for (const PersonalityPreset& preset : presets_) {
        out.push_back(preset.profile.name);
    }
    return out;
}

}  // namespace qwan::reasoning::personality
