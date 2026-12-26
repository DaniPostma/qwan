#pragma once

// Flat dotted settings map and schema-key registry for QWAN's master
// project settings schema (schema/qwan.schema.json).
//
// The personality engine consumes the same `section.group.knob` paths used by
// the settings manager and the studio schema (for example
// `personality.tone.warmth`, `inference.decoding.temperature` or
// `reasoning_latent.mode.style`).  Values are stored in a deterministic
// ordered map so prompt assembly and serialisation are reproducible.

#include <cstddef>
#include <initializer_list>
#include <map>
#include <string>
#include <string_view>
#include <variant>
#include <vector>

namespace qwan::reasoning::personality {

class SettingValue {
public:
    using List = std::vector<std::string>;

    SettingValue();
    SettingValue(std::nullptr_t);
    SettingValue(bool value);
    SettingValue(double value);
    SettingValue(int value);
    SettingValue(long long value);
    SettingValue(std::string value);
    SettingValue(const char* value);
    SettingValue(List value);

    static SettingValue null();
    static SettingValue boolean(bool value);

    enum class Type { Null, Bool, Number, String, List };

    Type type() const noexcept;
    bool is_null() const noexcept;
    bool is_bool() const noexcept;
    bool is_number() const noexcept;
    bool is_string() const noexcept;
    bool is_list() const noexcept;

    bool as_bool(bool fallback = false) const;
    double as_number(double fallback = 0.0) const;
    long long as_integer(long long fallback = 0) const;
    std::string as_string(const std::string& fallback = std::string()) const;
    List as_list() const;

    const std::variant<std::nullptr_t, bool, double, std::string, List>&
    raw() const noexcept;

    std::string type_name() const;
    std::string to_string() const;

    bool operator==(const SettingValue& other) const;
    bool operator!=(const SettingValue& other) const;

private:
    std::variant<std::nullptr_t, bool, double, std::string, List> value_;
};

using SettingsMap = std::map<std::string, SettingValue>;

const SettingValue* find_setting(const SettingsMap& settings,
                                 std::string_view key);
const SettingValue* find_setting_any(
    const SettingsMap& settings,
    std::initializer_list<std::string_view> keys);
bool has_setting(const SettingsMap& settings, std::string_view key);

std::string get_setting_string(const SettingsMap& settings,
                               std::string_view key,
                               const std::string& fallback = std::string());
std::string get_setting_string_any(
    const SettingsMap& settings,
    std::initializer_list<std::string_view> keys,
    const std::string& fallback = std::string());

bool get_setting_bool(const SettingsMap& settings, std::string_view key,
                      bool fallback = false);
bool get_setting_bool_any(const SettingsMap& settings,
                          std::initializer_list<std::string_view> keys,
                          bool fallback = false);

double get_setting_number(const SettingsMap& settings, std::string_view key,
                          double fallback = 0.0);
double get_setting_number_any(const SettingsMap& settings,
                              std::initializer_list<std::string_view> keys,
                              double fallback = 0.0);

long long get_setting_integer(const SettingsMap& settings, std::string_view key,
                              long long fallback = 0);
long long get_setting_integer_any(const SettingsMap& settings,
                                  std::initializer_list<std::string_view> keys,
                                  long long fallback = 0);

SettingValue::List get_setting_list(const SettingsMap& settings,
                                    std::string_view key,
                                    const SettingValue::List& fallback = {});

// Parses a scalar or comma/bracket list literal ("true", "0.7", "hello",
// "[a, b]").  Empty input yields an empty string value.
bool parse_setting_value(std::string_view raw, SettingValue& out);

// Parses newline-delimited `key = value` or `key: value` text (TOML/INI-like
// flat settings).  Lines starting with '#' or ';' are ignored.
bool parse_flat_settings(std::string_view text, SettingsMap& out,
                         std::string* error = nullptr);

// --- Master schema keys used by the personality engine --------------------

// Schema leaf keys for chat identity, tone, style, boundaries and memory.
inline constexpr const char* kKeySystemPrompt =
    "inference.modes.system_prompt";
inline constexpr const char* kKeyTemperature =
    "inference.decoding.temperature";
inline constexpr const char* kKeyTopP = "inference.decoding.top_p";
inline constexpr const char* kKeyTopK = "inference.decoding.top_k";
inline constexpr const char* kKeyMinP = "inference.decoding.min_p";
inline constexpr const char* kKeyMaxNewTokens =
    "inference.limits.max_new_tokens";
inline constexpr const char* kKeyReasoningStyle =
    "reasoning_latent.mode.style";
inline constexpr const char* kKeyReasoningVerbosity =
    "reasoning_latent.mode.verbosity";
inline constexpr const char* kKeyReasoningTemperature =
    "reasoning_latent.mode.temp_reasoning";
inline constexpr const char* kKeyReasoningTopP =
    "reasoning_latent.mode.top_p_reasoning";
inline constexpr const char* kKeyMaxReasoningTokens =
    "reasoning_latent.budget.max_reasoning_tokens";
inline constexpr const char* kKeyCotPrefix =
    "cot_modes.prompting.system_prefix";
inline constexpr const char* kKeyCotInstruction =
    "cot_modes.prompting.instruction";
inline constexpr const char* kKeyCotMode =
    "cot_modes.prompting.default_mode";
inline constexpr const char* kKeyCotShowWork = "cot_modes.formats.show_work";
inline constexpr const char* kKeyCotShowAnswerOnly =
    "cot_modes.formats.show_answer_only";
inline constexpr const char* kKeyCotRequireCitations =
    "cot_modes.verification.require_citations";
inline constexpr const char* kKeyIdentityEnabled =
    "personality.identity.enabled";
inline constexpr const char* kKeyPersonaName = "personality.identity.name";
inline constexpr const char* kKeyPersonaRole = "personality.identity.role";
inline constexpr const char* kKeyPersonaPronouns =
    "personality.identity.pronouns";
inline constexpr const char* kKeyPersonaBackstory =
    "personality.identity.backstory";
inline constexpr const char* kKeyToneWarmth = "personality.tone.warmth";
inline constexpr const char* kKeyToneFormality = "personality.tone.formality";
inline constexpr const char* kKeyToneHumor = "personality.tone.humor";
inline constexpr const char* kKeyToneDirectness =
    "personality.tone.directness";
inline constexpr const char* kKeyToneEmpathy = "personality.tone.empathy";
inline constexpr const char* kKeyToneEnthusiasm =
    "personality.tone.enthusiasm";
inline constexpr const char* kKeyStyleVerbosity = "personality.style.verbosity";
inline constexpr const char* kKeyStyleEmojiLevel =
    "personality.style.emoji_level";
inline constexpr const char* kKeyStyleSentenceLength =
    "personality.style.sentence_length";
inline constexpr const char* kKeyStyleFormatting = "personality.style.formatting";
inline constexpr const char* kKeyStyleLanguage = "personality.style.language";
inline constexpr const char* kKeyStyleAvoidPhrases =
    "personality.style.avoid_phrases";
inline constexpr const char* kKeyBoundaryRefuseHarmful =
    "personality.boundaries.refuse_harmful";
inline constexpr const char* kKeyBoundaryAskClarifying =
    "personality.boundaries.ask_clarifying";
inline constexpr const char* kKeyBoundaryAdmitUncertainty =
    "personality.boundaries.admit_uncertainty";
inline constexpr const char* kKeyBoundaryNoFabrication =
    "personality.boundaries.no_fabrication";
inline constexpr const char* kKeyBoundaryPrivacyFirst =
    "personality.boundaries.privacy_first";
inline constexpr const char* kKeyBoundaryMaxDisclosure =
    "personality.boundaries.max_personal_disclosure";
inline constexpr const char* kKeyMemoryRemember =
    "personality.memory.remember_preferences";
inline constexpr const char* kKeyMemoryScope = "personality.memory.memory_scope";
inline constexpr const char* kKeyOfflineOnly = "project.behavior.offline_only";
inline constexpr const char* kKeyLocale = "project.behavior.locale";

// --- Personality-engine extension keys (outside the master schema) --------
// These are optional overlays accepted alongside the schema keys above.
inline constexpr const char* kKeyPersonalityPreset = "personality.preset";
inline constexpr const char* kKeyPersonalityVoice = "personality.voice";
inline constexpr const char* kKeyPersonalityToneLabel =
    "personality.tone_name";
inline constexpr const char* kKeyPersonalityPrecision =
    "personality.style.precision";

inline constexpr const char* kKeyExtPreset = "reasoning.personality.preset";
inline constexpr const char* kKeyExtVoice = "reasoning.personality.voice";
inline constexpr const char* kKeyExtTone = "reasoning.personality.tone";
inline constexpr const char* kKeyExtVerbosity =
    "reasoning.personality.verbosity";
inline constexpr const char* kKeyExtHumor = "reasoning.personality.humor";
inline constexpr const char* kKeyExtWarmth = "reasoning.personality.warmth";
inline constexpr const char* kKeyExtFormality =
    "reasoning.personality.formality";
inline constexpr const char* kKeyExtPrecision =
    "reasoning.personality.precision";
inline constexpr const char* kKeyExtDirectness =
    "reasoning.personality.directness";
inline constexpr const char* kKeyExtEmpathy = "reasoning.personality.empathy";
inline constexpr const char* kKeyExtEnthusiasm =
    "reasoning.personality.enthusiasm";
inline constexpr const char* kKeyExtTraitsPrefix =
    "reasoning.personality.traits.";
inline constexpr const char* kKeyExtCustomTraitsPrefix =
    "reasoning.personality.custom_traits.";
inline constexpr const char* kKeyExtStyleScale =
    "reasoning.personality.style_conditioning.scale";
inline constexpr const char* kKeyExtStyleNormalization =
    "reasoning.personality.style_conditioning.normalization";
inline constexpr const char* kKeyExtStyleIncludeTraits =
    "reasoning.personality.style_conditioning.include_trait_signal";
inline constexpr const char* kKeyExtStyleCreativityBias =
    "reasoning.personality.style_conditioning.creativity_bias";
inline constexpr const char* kKeyExtCreativityEnabled =
    "reasoning.personality.creativity.enabled";
inline constexpr const char* kKeyExtCreativityTemperatureSpan =
    "reasoning.personality.creativity.temperature_span";
inline constexpr const char* kKeyExtCreativityTopPSpan =
    "reasoning.personality.creativity.top_p_span";
inline constexpr const char* kKeyExtCreativityMinTemperature =
    "reasoning.personality.creativity.min_temperature";
inline constexpr const char* kKeyExtCreativityMaxTemperature =
    "reasoning.personality.creativity.max_temperature";
inline constexpr const char* kKeyExtCreativityMinTopP =
    "reasoning.personality.creativity.min_top_p";
inline constexpr const char* kKeyExtCreativityMaxTopP =
    "reasoning.personality.creativity.max_top_p";
inline constexpr const char* kKeyExtCreativityBias =
    "reasoning.personality.creativity.creativity_bias";
inline constexpr const char* kKeyExtCreativityAdjustTopP =
    "reasoning.personality.creativity.adjust_top_p";
inline constexpr const char* kKeyExtCreativityAdjustReasoning =
    "reasoning.personality.creativity.adjust_reasoning_temperature";
inline constexpr const char* kKeyExtCreativityAdjustMaxTokens =
    "reasoning.personality.creativity.adjust_max_tokens";
inline constexpr const char* kKeyExtPromptMaxChars =
    "reasoning.personality.prompt.max_chars";

// --- Schema key registry ---------------------------------------------------

// Number of knobs declared by the master schema header (`x-qwan-knob-count`).
inline constexpr std::size_t kSchemaDeclaredKnobCount = 1110;

// All distinct leaf keys present in schema/qwan.schema.json, including keys
// referenced by x-qwan-presets and x-qwan-profiles, in sorted order.
const std::vector<std::string>& schema_setting_keys();
bool is_schema_setting_key(std::string_view key);
std::size_t schema_setting_key_count();
// Stable FNV-1a 64-bit hex fingerprint of the sorted schema key list.
std::string schema_setting_fingerprint();

// True when `key` is either a schema key or a recognised extension key.
bool is_known_personality_setting_key(std::string_view key);

}  // namespace qwan::reasoning::personality
