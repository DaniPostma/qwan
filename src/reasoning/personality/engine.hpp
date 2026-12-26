#pragma once

// Facade for the QWAN reasoning/personality engine.
//
// Owns a personality profile, the active flat settings map, built-in/custom
// presets, the streaming drift detector and optional student-model hints.
// `apply_settings` atomically maps schema keys (`personality.*`,
// `reasoning.personality.*` extensions) onto a copy of the profile; a failed
// application leaves profile, settings and drift state untouched.

#include "drift.hpp"
#include "guidance.hpp"
#include "integration.hpp"
#include "presets.hpp"
#include "profile.hpp"
#include "prompt.hpp"
#include "serialization.hpp"
#include "settings.hpp"
#include "style.hpp"
#include "traits.hpp"

#include <cstddef>
#include <string>
#include <string_view>
#include <vector>

namespace qwan::reasoning::personality {

inline constexpr const char* kPersonalityEngineVersion = "1.0.0";
inline constexpr const char* kPersonalitySchemaVersion =
    "qwan.personality.profile/1";

class PersonalityEngine {
public:
    // Starts on the built-in balanced profile with empty settings.
    PersonalityEngine();
    explicit PersonalityEngine(const PersonalityProfile& profile);

    // --- Profile and presets ---------------------------------------------
    bool set_profile(const PersonalityProfile& profile,
                     std::string* error = nullptr);
    const PersonalityProfile& profile() const noexcept;

    bool load_preset(std::string_view name, std::string* error = nullptr);
    bool register_preset(PersonalityPreset preset, bool overwrite = false,
                         std::string* error = nullptr);
    bool remove_preset(std::string_view name);
    const PresetRegistry& presets() const noexcept;
    std::vector<std::string> preset_names() const;

    // --- Settings ---------------------------------------------------------
    void set_settings(SettingsMap settings);
    bool set_settings_text(std::string_view text,
                           std::string* error = nullptr);
    const SettingsMap& settings() const noexcept;
    bool apply_settings(const SettingsMap& overlay,
                        std::string* error = nullptr);
    bool apply_settings_text(std::string_view text,
                             std::string* error = nullptr);
    void clear_settings();

    // --- Prompt, style and decoding guidance -----------------------------
    PromptAssembly system_prompt(const PromptOptions& options = {}) const;
    PromptAssembly system_prompt_with_drift(
        const PromptOptions& options = {}) const;
    SamplingGuidance guidance() const;
    StyleConditioningVector style_conditioning() const;
    GenerationGuidance generation_guidance(
        const PromptOptions& options = {}) const;

    // --- Conversation drift ----------------------------------------------
    DriftReport analyze_drift(
        const std::vector<ConversationTurn>& turns) const;
    DriftSample push_turn(ConversationTurn turn);
    DriftReport drift_report() const;
    bool drift_needs_correction() const;
    std::string drift_reminder() const;
    void reset_drift();
    const std::vector<ConversationTurn>& conversation() const noexcept;
    void clear_conversation();
    const DriftDetector& drift_detector() const noexcept;
    const DriftDetectorConfig& drift_config() const noexcept;
    void set_drift_config(DriftDetectorConfig config);

    // --- Student-model integration ---------------------------------------
    bool adapt_to_student(const StudentModelHints& hints,
                          const StudentAdaptationConfig& config = {},
                          StudentAdaptationResult* result = nullptr);
    const StudentModelHints& student_hints() const noexcept;
    void clear_student_hints();

    // --- Serialisation ----------------------------------------------------
    std::string serialize_profile(bool pretty = true) const;
    bool deserialize_profile(std::string_view json,
                             std::string* error = nullptr);
    bool save_profile_file(const std::string& path,
                           std::string* error = nullptr) const;
    bool load_profile_file(const std::string& path,
                           std::string* error = nullptr);

private:
    static constexpr std::size_t kMaxConversationTurns = 512;

    PersonalityProfile profile_;
    SettingsMap settings_;
    PresetRegistry presets_;
    DriftDetector drift_;
    std::vector<ConversationTurn> conversation_;
    StudentModelHints student_hints_;
};

}  // namespace qwan::reasoning::personality
