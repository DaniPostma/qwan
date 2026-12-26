#pragma once

// Deterministic system-prompt assembly from a personality profile and the
// master project settings schema (`personality.*`, `inference.modes.*`,
// `reasoning_latent.*`, `cot_modes.*` and `project.behavior.*`).

#include "profile.hpp"
#include "settings.hpp"
#include "style.hpp"
#include "traits.hpp"

#include <cstddef>
#include <map>
#include <string>
#include <vector>

namespace qwan::reasoning::personality {

struct PromptOptions {
    bool include_base = true;
    bool include_identity = true;
    bool include_traits = true;
    bool include_custom_traits = true;
    bool include_style = true;
    bool include_reasoning = true;
    bool include_boundaries = true;
    bool include_guidance = true;
    bool include_drift_reminder = true;
    bool verbose_traits = false;

    // 0 means unlimited; default matches schema inference.modes.system_prompt
    // maxLength (8192).
    std::size_t max_chars = 8192;

    // Empty values defer to settings/schema defaults.
    std::string assistant_name;
    std::string role;
    std::string language;
};

struct PromptAssembly {
    std::string prompt;
    std::vector<std::string> sections;
    std::map<std::string, std::string> metadata;
    std::size_t character_count = 0;
    std::size_t estimated_tokens = 0;
    bool truncated = false;
};

std::size_t estimate_prompt_tokens(std::string_view text);

class SystemPromptAssembler {
public:
    explicit SystemPromptAssembler(SettingsMap settings = {});

    void set_settings(SettingsMap settings);
    const SettingsMap& settings() const noexcept;

    PromptAssembly assemble(const PersonalityProfile& profile,
                            const PromptOptions& options = {}) const;

    PromptAssembly assemble(const PersonalityProfile& profile,
                            const std::string& drift_reminder,
                            const PromptOptions& options = {}) const;

    // Convenience overload for callers that only hold traits and knobs.
    PromptAssembly assemble(const TraitVector& traits, const StyleKnobs& knobs,
                            const PromptOptions& options = {}) const;

    // Drift detector integration helper: renders a corrective reminder from a
    // report (declared in drift.hpp as a free function to avoid a header
    // cycle; this overload accepts the already-rendered text).
    PromptAssembly assemble_with_reminder(const PersonalityProfile& profile,
                                          const std::string& reminder,
                                          const PromptOptions& options = {}) const;

private:
    SettingsMap settings_;
};

}  // namespace qwan::reasoning::personality
