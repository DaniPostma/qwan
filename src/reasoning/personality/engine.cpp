#include "engine.hpp"

#include <algorithm>
#include <utility>

namespace qwan::reasoning::personality {
namespace {

void set_error(std::string* error, const std::string& message) {
    if (error != nullptr) {
        *error = message;
    }
}

bool starts_with(const std::string& value, std::string_view prefix) {
    return value.size() >= prefix.size() &&
           value.compare(0, prefix.size(), prefix) == 0;
}

bool require_number(const SettingValue& value, const std::string& key,
                    double& out, std::string* error) {
    if (!value.is_number()) {
        set_error(error, key + " must be a number");
        return false;
    }
    out = value.as_number();
    return true;
}

bool require_bool(const SettingValue& value, const std::string& key,
                  bool& out, std::string* error) {
    if (!value.is_bool()) {
        set_error(error, key + " must be a boolean");
        return false;
    }
    out = value.as_bool();
    return true;
}

bool require_string(const SettingValue& value, const std::string& key,
                    std::string& out, std::string* error) {
    if (!value.is_string()) {
        set_error(error, key + " must be a string");
        return false;
    }
    out = value.as_string();
    return true;
}

bool apply_style_conditioning_suffix(const std::string& suffix,
                                     const SettingValue& value,
                                     const std::string& key,
                                     StyleConditioningConfig& config,
                                     std::string* error) {
    if (suffix == "scale") {
        return require_number(value, key, config.scale, error);
    }
    if (suffix == "normalization") {
        std::string text;
        if (!require_string(value, key, text, error)) {
            return false;
        }
        StyleNormalization mode{};
        if (!style_normalization_from_name(text, mode)) {
            set_error(error, key + " has unknown normalization: " + text);
            return false;
        }
        config.normalization = mode;
        return true;
    }
    if (suffix == "include_trait_signal") {
        return require_bool(value, key, config.include_trait_signal, error);
    }
    if (suffix == "creativity_bias") {
        return require_number(value, key, config.creativity_bias, error);
    }
    set_error(error, "unknown style_conditioning setting: " + key);
    return false;
}

bool apply_creativity_suffix(const std::string& suffix,
                             const SettingValue& value,
                             const std::string& key,
                             CreativityGuidanceConfig& config,
                             std::string* error) {
    if (suffix == "enabled") {
        return require_bool(value, key, config.enabled, error);
    }
    if (suffix == "temperature_span") {
        return require_number(value, key, config.temperature_span, error);
    }
    if (suffix == "top_p_span") {
        return require_number(value, key, config.top_p_span, error);
    }
    if (suffix == "min_temperature") {
        return require_number(value, key, config.min_temperature, error);
    }
    if (suffix == "max_temperature") {
        return require_number(value, key, config.max_temperature, error);
    }
    if (suffix == "min_top_p") {
        return require_number(value, key, config.min_top_p, error);
    }
    if (suffix == "max_top_p") {
        return require_number(value, key, config.max_top_p, error);
    }
    if (suffix == "creativity_bias") {
        return require_number(value, key, config.creativity_bias, error);
    }
    if (suffix == "adjust_top_p") {
        return require_bool(value, key, config.adjust_top_p, error);
    }
    if (suffix == "adjust_reasoning_temperature") {
        return require_bool(value, key, config.adjust_reasoning_temperature,
                            error);
    }
    if (suffix == "adjust_max_tokens") {
        return require_bool(value, key, config.adjust_max_tokens, error);
    }
    set_error(error, "unknown creativity setting: " + key);
    return false;
}

}  // namespace

PersonalityEngine::PersonalityEngine() : presets_(true) {
    if (!presets_.profile("balanced", profile_)) {
        profile_ = PersonalityProfile();
    }
}

PersonalityEngine::PersonalityEngine(const PersonalityProfile& profile)
    : presets_(true) {
    PersonalityProfile candidate = profile;
    candidate.clamp();
    if (!candidate.valid() && !presets_.profile("balanced", candidate)) {
        candidate = PersonalityProfile();
    }
    profile_ = std::move(candidate);
}

bool PersonalityEngine::set_profile(const PersonalityProfile& profile,
                                    std::string* error) {
    PersonalityProfile next = profile;
    if (!next.valid()) {
        set_error(error, "personality profile contains invalid values");
        return false;
    }
    const bool changed = next != profile_;
    profile_ = std::move(next);
    if (changed) {
        reset_drift();
    }
    return true;
}

const PersonalityProfile& PersonalityEngine::profile() const noexcept {
    return profile_;
}

bool PersonalityEngine::load_preset(std::string_view name,
                                    std::string* error) {
    PersonalityProfile next;
    if (!presets_.profile(name, next)) {
        set_error(error, "unknown personality preset: " +
                             std::string(name));
        return false;
    }
    const bool changed = next != profile_;
    profile_ = std::move(next);
    if (changed) {
        reset_drift();
    }
    return true;
}

bool PersonalityEngine::register_preset(PersonalityPreset preset,
                                        bool overwrite, std::string* error) {
    return presets_.add(std::move(preset), overwrite, error);
}

bool PersonalityEngine::remove_preset(std::string_view name) {
    return presets_.remove(name);
}

const PresetRegistry& PersonalityEngine::presets() const noexcept {
    return presets_;
}

std::vector<std::string> PersonalityEngine::preset_names() const {
    return presets_.names();
}

void PersonalityEngine::set_settings(SettingsMap settings) {
    settings_ = std::move(settings);
}

bool PersonalityEngine::set_settings_text(std::string_view text,
                                          std::string* error) {
    SettingsMap parsed;
    if (!parse_flat_settings(text, parsed, error)) {
        return false;
    }
    settings_ = std::move(parsed);
    return true;
}

const SettingsMap& PersonalityEngine::settings() const noexcept {
    return settings_;
}

bool PersonalityEngine::apply_settings(const SettingsMap& overlay,
                                       std::string* error) {
    PersonalityProfile before = profile_;
    PersonalityProfile next = profile_;

    // A preset key in the overlay resets the profile first; subsequent
    // schema/extensions keys in the same overlay override the preset.
    const SettingValue* preset_value = nullptr;
    const auto ext_preset = overlay.find(kKeyExtPreset);
    const auto short_preset = overlay.find(kKeyPersonalityPreset);
    if (ext_preset != overlay.end()) {
        preset_value = &ext_preset->second;
    } else if (short_preset != overlay.end()) {
        preset_value = &short_preset->second;
    }
    if (preset_value != nullptr) {
        std::string preset_name;
        const std::string key =
            ext_preset != overlay.end() ? kKeyExtPreset : kKeyPersonalityPreset;
        if (!require_string(*preset_value, key, preset_name, error)) {
            return false;
        }
        if (!presets_.profile(preset_name, next)) {
            set_error(error, "unknown personality preset: " + preset_name);
            return false;
        }
    }

    for (const auto& entry : overlay) {
        const std::string& key = entry.first;
        const SettingValue& value = entry.second;

        if (key == kKeyExtPreset || key == kKeyPersonalityPreset) {
            continue;
        }

        if (key == kKeyExtVoice || key == kKeyPersonalityVoice) {
            std::string text;
            if (!require_string(value, key, text, error)) {
                return false;
            }
            Voice voice{};
            if (!voice_from_name(text, voice)) {
                set_error(error, key + " has unknown voice: " + text);
                return false;
            }
            next.knobs.voice = voice;
            continue;
        }
        if (key == kKeyExtTone || key == kKeyPersonalityToneLabel) {
            std::string text;
            if (!require_string(value, key, text, error)) {
                return false;
            }
            Tone tone{};
            if (!tone_from_name(text, tone)) {
                set_error(error, key + " has unknown tone: " + text);
                return false;
            }
            next.knobs.tone = tone;
            continue;
        }
        if (key == kKeyStyleVerbosity) {
            std::string text;
            if (!require_string(value, key, text, error)) {
                return false;
            }
            if (!next.knobs.set_verbosity_level(text)) {
                set_error(error, key + " has unknown verbosity level: " +
                                     text);
                return false;
            }
            continue;
        }

        if (key == kKeyExtVerbosity) {
            if (!require_number(value, key, next.knobs.verbosity, error)) {
                return false;
            }
            continue;
        }
        if (key == kKeyExtHumor || key == kKeyToneHumor) {
            if (!require_number(value, key, next.knobs.humor, error)) {
                return false;
            }
            continue;
        }
        if (key == kKeyExtWarmth || key == kKeyToneWarmth) {
            if (!require_number(value, key, next.knobs.warmth, error)) {
                return false;
            }
            continue;
        }
        if (key == kKeyExtFormality || key == kKeyToneFormality) {
            if (!require_number(value, key, next.knobs.formality, error)) {
                return false;
            }
            continue;
        }
        if (key == kKeyExtPrecision || key == kKeyPersonalityPrecision) {
            if (!require_number(value, key, next.knobs.precision, error)) {
                return false;
            }
            continue;
        }
        if (key == kKeyExtDirectness || key == kKeyToneDirectness) {
            if (!require_number(value, key, next.knobs.directness, error)) {
                return false;
            }
            continue;
        }
        if (key == kKeyExtEmpathy || key == kKeyToneEmpathy) {
            if (!require_number(value, key, next.knobs.empathy, error)) {
                return false;
            }
            continue;
        }
        if (key == kKeyExtEnthusiasm || key == kKeyToneEnthusiasm) {
            if (!require_number(value, key, next.knobs.enthusiasm, error)) {
                return false;
            }
            continue;
        }

        static constexpr const char* kTraitPrefixes[] = {
            "reasoning.personality.traits.",
            "personality.traits.",
        };
        bool trait_handled = false;
        for (const char* prefix_text : kTraitPrefixes) {
            const std::string_view prefix(prefix_text);
            if (!starts_with(key, prefix) || key.size() <= prefix.size()) {
                continue;
            }
            trait_handled = true;
            const std::string name = key.substr(prefix.size());
            TraitId id{};
            if (!trait_from_name(name, id)) {
                set_error(error, "unknown canonical personality trait: " +
                                     name);
                return false;
            }
            double number = 0.0;
            if (!require_number(value, key, number, error)) {
                return false;
            }
            next.traits.set(id, number, true);
            break;
        }
        if (trait_handled) {
            continue;
        }

        static constexpr const char* kCustomTraitPrefixes[] = {
            "reasoning.personality.custom_traits.",
            "personality.custom_traits.",
        };
        bool custom_handled = false;
        for (const char* prefix_text : kCustomTraitPrefixes) {
            const std::string_view prefix(prefix_text);
            if (!starts_with(key, prefix) || key.size() <= prefix.size()) {
                continue;
            }
            custom_handled = true;
            const std::string name = key.substr(prefix.size());
            double number = 0.0;
            if (!require_number(value, key, number, error)) {
                return false;
            }
            if (!next.traits.set_custom(name, number, true)) {
                set_error(error, "invalid custom personality trait: " + name);
                return false;
            }
            break;
        }
        if (custom_handled) {
            continue;
        }

        static constexpr const char* kStyleCondPrefixes[] = {
            "reasoning.personality.style_conditioning.",
            "personality.style_conditioning.",
        };
        bool style_handled = false;
        for (const char* prefix_text : kStyleCondPrefixes) {
            const std::string_view prefix(prefix_text);
            if (!starts_with(key, prefix) || key.size() <= prefix.size()) {
                continue;
            }
            style_handled = true;
            const std::string suffix = key.substr(prefix.size());
            if (!apply_style_conditioning_suffix(
                    suffix, value, key, next.style_conditioning, error)) {
                return false;
            }
            break;
        }
        if (style_handled) {
            continue;
        }

        static constexpr const char* kCreativityPrefixes[] = {
            "reasoning.personality.creativity.",
            "personality.creativity.",
        };
        bool creativity_handled = false;
        for (const char* prefix_text : kCreativityPrefixes) {
            const std::string_view prefix(prefix_text);
            if (!starts_with(key, prefix) || key.size() <= prefix.size()) {
                continue;
            }
            creativity_handled = true;
            const std::string suffix = key.substr(prefix.size());
            if (!apply_creativity_suffix(suffix, value, key, next.creativity,
                                         error)) {
                return false;
            }
            break;
        }
        if (creativity_handled) {
            continue;
        }

        // All remaining schema keys (prompt, reasoning, boundaries, memory,
        // decoding limits, ...) live in the settings map and are consumed
        // directly by prompt/guidance assembly.
    }

    next.clamp();
    if (!next.valid()) {
        set_error(error, "resulting personality profile is invalid");
        return false;
    }

    const bool changed = next != before;
    profile_ = std::move(next);
    for (const auto& entry : overlay) {
        settings_[entry.first] = entry.second;
    }
    if (changed) {
        reset_drift();
    }
    return true;
}

bool PersonalityEngine::apply_settings_text(std::string_view text,
                                            std::string* error) {
    SettingsMap overlay;
    if (!parse_flat_settings(text, overlay, error)) {
        return false;
    }
    return apply_settings(overlay, error);
}

void PersonalityEngine::clear_settings() {
    settings_.clear();
}

PromptAssembly PersonalityEngine::system_prompt(
    const PromptOptions& options) const {
    SystemPromptAssembler assembler(settings_);
    return assembler.assemble(profile_, options);
}

PromptAssembly PersonalityEngine::system_prompt_with_drift(
    const PromptOptions& options) const {
    const std::string reminder = drift_reminder();
    SystemPromptAssembler assembler(settings_);
    if (reminder.empty()) {
        return assembler.assemble(profile_, options);
    }
    return assembler.assemble(profile_, reminder, options);
}

SamplingGuidance PersonalityEngine::guidance() const {
    return resolve_creativity_guidance_with_settings(
        profile_.traits, profile_.knobs, settings_, profile_.creativity);
}

StyleConditioningVector PersonalityEngine::style_conditioning() const {
    return profile_.style_conditioning.build(profile_.traits, profile_.knobs);
}

GenerationGuidance PersonalityEngine::generation_guidance(
    const PromptOptions& options) const {
    const DriftReport report = drift_report();
    std::string reminder;
    if (drift_.should_correct(report)) {
        reminder = drift_.corrective_instruction(report);
    }
    GenerationGuidance out =
        build_generation_guidance(profile_, settings_, options, reminder);
    if (drift_.observation_count() > 0) {
        out.metadata["drift_severity"] = drift_severity_name(report.severity);
        out.metadata["drift_score"] = std::to_string(report.mean_score);
        out.drift = report;
        out.has_drift = true;
    }
    return out;
}

DriftReport PersonalityEngine::analyze_drift(
    const std::vector<ConversationTurn>& turns) const {
    return drift_.analyze(turns, profile_.traits, profile_.knobs);
}

DriftSample PersonalityEngine::push_turn(ConversationTurn turn) {
    DriftSample sample =
        drift_.push(turn, profile_.traits, profile_.knobs);
    conversation_.push_back(std::move(turn));
    if (conversation_.size() > kMaxConversationTurns) {
        conversation_.erase(
            conversation_.begin(),
            conversation_.begin() +
                (conversation_.size() - kMaxConversationTurns));
    }
    return sample;
}

DriftReport PersonalityEngine::drift_report() const {
    return drift_.report(profile_.traits, profile_.knobs);
}

bool PersonalityEngine::drift_needs_correction() const {
    return drift_.should_correct(drift_report());
}

std::string PersonalityEngine::drift_reminder() const {
    const DriftReport report = drift_report();
    if (!drift_.should_correct(report)) {
        return std::string();
    }
    return drift_.corrective_instruction(report);
}

void PersonalityEngine::reset_drift() {
    drift_.reset();
}

const std::vector<ConversationTurn>& PersonalityEngine::conversation()
    const noexcept {
    return conversation_;
}

void PersonalityEngine::clear_conversation() {
    conversation_.clear();
    drift_.reset();
}

const DriftDetector& PersonalityEngine::drift_detector() const noexcept {
    return drift_;
}

const DriftDetectorConfig& PersonalityEngine::drift_config() const noexcept {
    return drift_.config();
}

void PersonalityEngine::set_drift_config(DriftDetectorConfig config) {
    drift_.set_config(std::move(config));
}

bool PersonalityEngine::adapt_to_student(
    const StudentModelHints& hints, const StudentAdaptationConfig& config,
    StudentAdaptationResult* result) {
    StudentModelHints previous_hints = student_hints_;
    student_hints_ = hints.valid() ? hints : StudentModelHints();
    StudentAdaptationResult adapted =
        adapt_profile_to_student_hints(profile_, hints, config);
    if (adapted.changed) {
        profile_ = adapted.profile;
        reset_drift();
    } else if (!hints.valid()) {
        student_hints_ = previous_hints;
    }
    const bool changed = adapted.changed;
    if (result != nullptr) {
        *result = std::move(adapted);
    }
    return changed;
}

const StudentModelHints& PersonalityEngine::student_hints() const noexcept {
    return student_hints_;
}

void PersonalityEngine::clear_student_hints() {
    student_hints_ = StudentModelHints();
}

std::string PersonalityEngine::serialize_profile(bool pretty) const {
    return to_json(profile_, pretty);
}

bool PersonalityEngine::deserialize_profile(std::string_view json,
                                            std::string* error) {
    PersonalityProfile parsed;
    if (!from_json(json, parsed, error)) {
        return false;
    }
    return set_profile(parsed, error);
}

bool PersonalityEngine::save_profile_file(const std::string& path,
                                          std::string* error) const {
    return write_profile_file(path, profile_, error);
}

bool PersonalityEngine::load_profile_file(const std::string& path,
                                          std::string* error) {
    PersonalityProfile parsed;
    if (!read_profile_file(path, parsed, error)) {
        return false;
    }
    return set_profile(parsed, error);
}

}  // namespace qwan::reasoning::personality
