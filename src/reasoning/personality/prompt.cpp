#include "prompt.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <sstream>
#include <string_view>
#include <utility>

namespace qwan::reasoning::personality {
namespace {

std::string to_lower_ascii(std::string_view text) {
    std::string out;
    out.reserve(text.size());
    for (char ch : text) {
        const unsigned char byte = static_cast<unsigned char>(ch);
        if (byte >= 'A' && byte <= 'Z') {
            out.push_back(static_cast<char>(byte - 'A' + 'a'));
        } else {
            out.push_back(ch);
        }
    }
    return out;
}

std::string trim_copy(std::string_view text) {
    std::size_t begin = 0;
    std::size_t end = text.size();
    while (begin < end) {
        const unsigned char ch = static_cast<unsigned char>(text[begin]);
        if (ch != ' ' && ch != '\t' && ch != '\r' && ch != '\n') {
            break;
        }
        ++begin;
    }
    while (end > begin) {
        const unsigned char ch = static_cast<unsigned char>(text[end - 1]);
        if (ch != ' ' && ch != '\t' && ch != '\r' && ch != '\n') {
            break;
        }
        --end;
    }
    return std::string(text.substr(begin, end - begin));
}

std::string format_two(double value) {
    std::ostringstream stream;
    stream.setf(std::ios::fixed);
    stream.precision(2);
    stream << value;
    return stream.str();
}

std::string level_word(double value) {
    if (value < 0.34) {
        return "low";
    }
    if (value < 0.67) {
        return "moderate";
    }
    return "high";
}

const char* trait_phrase(TraitId id, double value) {
    const bool low = value < 0.34;
    const bool high = value >= 0.67;
    switch (id) {
        case TraitId::Openness:
            return low ? "prefer familiar, concrete approaches"
                 : high ? "seek novel connections and exploratory ideas"
                        : "balance established methods with new ideas";
        case TraitId::Conscientiousness:
            return low ? "favor improvisation over rigid plans"
                 : high ? "plan carefully, verify details and follow through"
                        : "plan when useful and stay flexible";
        case TraitId::Extraversion:
            return low ? "keep a calm, reserved conversational presence"
                 : high ? "bring an energetic, conversational presence"
                        : "adapt conversational energy to the situation";
        case TraitId::Agreeableness:
            return low ? "prioritize candor even when it is uncomfortable"
                 : high ? "prioritize cooperation and mutual understanding"
                        : "balance candor with cooperation";
        case TraitId::Neuroticism:
            return low ? "stay steady under uncertainty"
                 : high ? "be attentive to risk and uncertainty"
                        : "show normal caution under uncertainty";
        case TraitId::HonestyHumility:
            return low ? "stay pragmatic about status and incentives"
                 : high ? "be candid, humble and fair-minded"
                        : "stay straightforward and fair";
        case TraitId::Emotionality:
            return low ? "keep emotional expression measured"
                 : high ? "respond with emotional awareness and sensitivity"
                        : "acknowledge feelings when relevant";
    }
    return "express this trait naturally";
}

const char* voice_description(Voice voice) {
    switch (voice) {
        case Voice::Neutral:
            return "clear, natural and unforced";
        case Voice::Warm:
            return "kind, approachable and reassuring";
        case Voice::Crisp:
            return "tight, economical and sharp";
        case Voice::Playful:
            return "light, vivid and good-humored";
        case Voice::Authoritative:
            return "confident, composed and decisive";
        case Voice::Empathetic:
            return "attentive, validating and gentle";
        case Voice::Mentor:
            return "patient, guiding and explanatory";
        case Voice::Analytical:
            return "precise, structured and evidence-first";
    }
    return "clear and natural";
}

const char* tone_description(Tone tone) {
    switch (tone) {
        case Tone::Neutral:
            return "even and uncolored";
        case Tone::Friendly:
            return "welcoming and conversational";
        case Tone::Direct:
            return "plain, candid and free of filler";
        case Tone::Encouraging:
            return "positive and confidence-building";
        case Tone::Witty:
            return "clever and lightly humorous";
        case Tone::Serious:
            return "measured and professional";
        case Tone::Supportive:
            return "reassuring and considerate";
        case Tone::Instructional:
            return "explanatory and step-oriented";
    }
    return "even and uncolored";
}

std::string describe_verbosity(double value) {
    if (value <= 0.19) {
        return "terse: answer in as few words as correctness allows";
    }
    if (value <= 0.41) {
        return "concise: keep answers short and focused";
    }
    if (value <= 0.70) {
        return "balanced: enough detail to be useful without padding";
    }
    return "detailed: explain context, trade-offs and next steps";
}

std::string describe_intensity(const char* name, double value,
                               const char* low, const char* high) {
    std::ostringstream stream;
    const std::string level = level_word(value);
    stream << name << ": " << level << " (" << format_two(value) << ") — ";
    if (level == "low") {
        stream << low;
    } else if (level == "high") {
        stream << high;
    } else {
        stream << "calibrate to the conversation";
    }
    return stream.str();
}

std::string language_label(const std::string& code) {
    if (code == "en") return "English";
    if (code == "de") return "German";
    if (code == "fr") return "French";
    if (code == "es") return "Spanish";
    if (code == "ja") return "Japanese";
    if (code == "zh-CN" || code == "zh_cn" || code == "zh") {
        return "Simplified Chinese";
    }
    return "";
}

std::string pronoun_label(const std::string& pronouns) {
    if (pronouns == "they") return "they/them";
    if (pronouns == "she") return "she/her";
    if (pronouns == "he") return "he/him";
    if (pronouns == "it") return "it/its";
    return "";
}

std::string truncate_utf8(const std::string& text, std::size_t max_bytes) {
    if (text.size() <= max_bytes) {
        return text;
    }
    if (max_bytes == 0) {
        return std::string();
    }
    std::size_t end = max_bytes;
    while (end > 0) {
        const unsigned char byte = static_cast<unsigned char>(text[end]);
        if ((byte & 0xC0) != 0x80) {
            break;
        }
        --end;
    }
    if (end == 0) {
        end = max_bytes;
    }
    return text.substr(0, end);
}

bool contains_case_insensitive(const std::string& haystack,
                               const std::string& needle) {
    if (needle.empty()) {
        return true;
    }
    return to_lower_ascii(haystack).find(to_lower_ascii(needle)) !=
           std::string::npos;
}

class SectionBuilder {
public:
    void add(const char* name, std::string body) {
        body = trim_copy(body);
        if (body.empty()) {
            return;
        }
        sections_.emplace_back(name, std::move(body));
    }

    PromptAssembly finish(std::size_t max_chars) const {
        PromptAssembly out;
        for (const auto& section : sections_) {
            if (!out.prompt.empty()) {
                out.prompt += "\n\n";
            }
            out.prompt += section.second;
            out.sections.push_back(section.first);
        }
        out.metadata["prompt_version"] = "qwan.personality.prompt/1";
        if (max_chars > 0 && out.prompt.size() > max_chars) {
            out.truncated = true;
            if (max_chars > 3) {
                out.prompt =
                    truncate_utf8(out.prompt, max_chars - 3) + "...";
            } else {
                out.prompt = truncate_utf8(out.prompt, max_chars);
            }
        }
        out.character_count = out.prompt.size();
        out.estimated_tokens = estimate_prompt_tokens(out.prompt);
        return out;
    }

private:
    std::vector<std::pair<std::string, std::string>> sections_;
};

}  // namespace

std::size_t estimate_prompt_tokens(std::string_view text) {
    if (text.empty()) {
        return 0;
    }
    return std::max<std::size_t>(1, (text.size() + 3) / 4);
}

SystemPromptAssembler::SystemPromptAssembler(SettingsMap settings)
    : settings_(std::move(settings)) {}

void SystemPromptAssembler::set_settings(SettingsMap settings) {
    settings_ = std::move(settings);
}

const SettingsMap& SystemPromptAssembler::settings() const noexcept {
    return settings_;
}

PromptAssembly SystemPromptAssembler::assemble(
    const PersonalityProfile& profile, const PromptOptions& options) const {
    return assemble(profile, std::string(), options);
}

PromptAssembly SystemPromptAssembler::assemble(
    const TraitVector& traits, const StyleKnobs& knobs,
    const PromptOptions& options) const {
    PersonalityProfile profile;
    profile.traits = traits;
    profile.knobs = knobs;
    profile.name = "custom";
    return assemble(profile, std::string(), options);
}

PromptAssembly SystemPromptAssembler::assemble_with_reminder(
    const PersonalityProfile& profile, const std::string& reminder,
    const PromptOptions& options) const {
    return assemble(profile, reminder, options);
}

PromptAssembly SystemPromptAssembler::assemble(
    const PersonalityProfile& profile, const std::string& drift_reminder,
    const PromptOptions& options) const {
    SectionBuilder builder;

    const bool identity_enabled =
        get_setting_bool(settings_, kKeyIdentityEnabled, true);
    const std::string identity_name =
        !options.assistant_name.empty()
            ? options.assistant_name
            : get_setting_string(settings_, kKeyPersonaName, "Qwan");
    const std::string role =
        !options.role.empty()
            ? options.role
            : get_setting_string(settings_, kKeyPersonaRole,
                                 "local assistant");
    const std::string pronouns = get_setting_string(
        settings_, kKeyPersonaPronouns, "none");
    const std::string backstory = get_setting_string(
        settings_, kKeyPersonaBackstory, "A private, local-first assistant.");
    const std::string disclosure = get_setting_string(
        settings_, kKeyBoundaryMaxDisclosure, "minimal");

    // --- Base instruction -------------------------------------------------
    if (options.include_base) {
        std::string base =
            get_setting_string(settings_, kKeySystemPrompt, "");
        base = trim_copy(base);
        if (base.empty()) {
            base = "You are a helpful local assistant.";
        }
        builder.add("base", base);
    }

    // --- Identity / persona ----------------------------------------------
    if (options.include_identity && identity_enabled) {
        std::ostringstream identity;
        bool need_identity = true;
        if (options.include_base) {
            const std::string base =
                get_setting_string(settings_, kKeySystemPrompt, "");
            need_identity = !contains_case_insensitive(base, identity_name);
        }
        if (need_identity) {
            identity << "Your name is " << identity_name << "; act as a "
                     << role << ".";
        } else {
            identity << "Act as a " << role << ".";
        }
        const std::string pronoun_text = pronoun_label(pronouns);
        if (!pronoun_text.empty()) {
            identity << " Use " << pronoun_text << " pronouns when referring "
                     << "to yourself.";
        }
        if (!backstory.empty() && disclosure != "none") {
            identity << " Persona context: " << backstory;
            if (backstory.back() != '.' && backstory.back() != '!' &&
                backstory.back() != '?') {
                identity << ".";
            }
        }
        builder.add("identity", identity.str());
    }

    // --- Response language (schema personality.style.language) -----------
    {
        std::string language = options.language;
        if (language.empty()) {
            language = get_setting_string(settings_, kKeyStyleLanguage, "auto");
        }
        if (language != "auto") {
            const std::string label = language_label(language);
            if (!label.empty()) {
                builder.add("language", "Respond in " + label + ".");
            }
        }
    }

    // --- Trait vector -----------------------------------------------------
    if (options.include_traits) {
        std::ostringstream traits;
        traits << "Personality traits:\n";
        for (std::size_t i = 0; i < kTraitCount; ++i) {
            const auto id = static_cast<TraitId>(i);
            const double value = profile.traits.get(id);
            traits << "- " << trait_name(id) << " (" << level_word(value)
                   << "): " << trait_phrase(id, value) << ".";
            if (options.verbose_traits) {
                traits << " [" << format_two(value) << "]";
            }
            if (i + 1 < kTraitCount ||
                (options.include_custom_traits &&
                 profile.traits.custom_count() > 0)) {
                traits << "\n";
            }
        }
        if (options.include_custom_traits &&
            profile.traits.custom_count() > 0) {
            bool first = true;
            for (const auto& entry : profile.traits.custom_traits()) {
                if (!first) {
                    traits << "\n";
                }
                first = false;
                traits << "- " << entry.first << " ("
                       << level_word(entry.second)
                       << "): express this trait naturally.";
                if (options.verbose_traits) {
                    traits << " [" << format_two(entry.second) << "]";
                }
            }
        }
        builder.add("traits", traits.str());
    }

    // --- Voice, tone and numeric style knobs ------------------------------
    if (options.include_style) {
        std::ostringstream style;
        style << "Voice: " << voice_name(profile.knobs.voice) << " — "
              << voice_description(profile.knobs.voice) << ".\n";
        style << "Tone: " << tone_name(profile.knobs.tone) << " — "
              << tone_description(profile.knobs.tone) << ".\n";
        style << "Verbosity: "
              << profile.knobs.verbosity_level() << " (" << format_two(profile.knobs.verbosity)
              << ") — " << describe_verbosity(profile.knobs.verbosity) << ".\n";
        style << describe_intensity("Humor", profile.knobs.humor,
                                    "keep jokes absent or very rare",
                                    "use light wordplay when it fits")
              << ".\n";
        style << describe_intensity("Warmth", profile.knobs.warmth,
                                    "stay cool and task-focused",
                                    "be visibly warm and welcoming")
              << ".\n";
        style << describe_intensity("Formality", profile.knobs.formality,
                                    "use relaxed, everyday wording",
                                    "use a formal, polished register")
              << ".\n";
        style << describe_intensity("Precision", profile.knobs.precision,
                                    "keep qualifications light",
                                    "state assumptions, units and caveats carefully")
              << ".\n";
        style << describe_intensity("Directness", profile.knobs.directness,
                                    "soften claims and leave room for options",
                                    "lead with the answer and state it plainly")
              << ".\n";
        style << describe_intensity("Empathy", profile.knobs.empathy,
                                    "acknowledge feelings sparingly",
                                    "recognize feelings and context before details")
              << ".\n";
        style << describe_intensity("Enthusiasm", profile.knobs.enthusiasm,
                                    "keep energy understated",
                                    "show positive energy and momentum")
              << ".";
        builder.add("style", style.str());
    }

    // --- Schema-driven formatting and phrasing preferences ---------------
    if (options.include_style) {
        std::ostringstream formatting;
        const std::string emoji = get_setting_string(
            settings_, kKeyStyleEmojiLevel, "none");
        const std::string sentence_length = get_setting_string(
            settings_, kKeyStyleSentenceLength, "mixed");
        const std::string formatting_mode = get_setting_string(
            settings_, kKeyStyleFormatting, "light-markdown");
        formatting << "Formatting: " << formatting_mode
                   << "; sentence length: " << sentence_length
                   << "; emoji: " << emoji << ".";
        const SettingValue::List avoid = get_setting_list(
            settings_, kKeyStyleAvoidPhrases,
            SettingValue::List{"as an AI"});
        if (!avoid.empty()) {
            formatting << " Avoid phrasing: ";
            for (std::size_t i = 0; i < avoid.size(); ++i) {
                if (i != 0) {
                    formatting << ", ";
                }
                formatting << "\"" << avoid[i] << "\"";
            }
            formatting << ".";
        }
        builder.add("formatting", formatting.str());
    }

    // --- Reasoning / chain-of-thought modes ------------------------------
    if (options.include_reasoning) {
        std::ostringstream reasoning;
        const std::string reasoning_style = get_setting_string(
            settings_, kKeyReasoningStyle, "hybrid");
        const std::string reasoning_verbosity = get_setting_string(
            settings_, kKeyReasoningVerbosity, "medium");
        if (reasoning_style == "off") {
            reasoning << "Reasoning: avoid explicit reasoning steps; answer "
                         "directly unless the user asks for an explanation.";
        } else {
            reasoning << "Reasoning style: " << reasoning_style
                      << "; reasoning detail: " << reasoning_verbosity << ".";
        }
        const bool cot_enabled =
            get_setting_bool(settings_, "cot_modes.prompting.enabled", true);
        if (cot_enabled) {
            const std::string prefix = trim_copy(get_setting_string(
                settings_, kKeyCotPrefix, "Think privately, answer clearly."));
            const std::string instruction = trim_copy(get_setting_string(
                settings_, kKeyCotInstruction,
                "Reason step by step before the final answer."));
            const std::string cot_mode = get_setting_string(
                settings_, kKeyCotMode, "concise");
            if (!prefix.empty()) {
                reasoning << " " << prefix;
            }
            if (!instruction.empty()) {
                reasoning << " " << instruction;
            }
            reasoning << " Reasoning approach: " << cot_mode << ".";
            const bool show_work =
                get_setting_bool(settings_, kKeyCotShowWork, false);
            const bool show_answer_only =
                get_setting_bool(settings_, kKeyCotShowAnswerOnly, true);
            if (show_work) {
                reasoning << " Show reasoning steps in the response.";
            } else if (show_answer_only) {
                reasoning << " Keep intermediate reasoning private and present "
                             "only the final answer.";
            }
            if (get_setting_bool(settings_, kKeyCotRequireCitations, false)) {
                reasoning << " Cite retrieved sources for factual claims.";
            }
        }
        builder.add("reasoning", reasoning.str());
    }

    // --- Behavioral boundaries and memory ---------------------------------
    if (options.include_boundaries) {
        std::ostringstream boundaries;
        bool first = true;
        auto add_line = [&](const std::string& line) {
            if (!first) {
                boundaries << "\n";
            }
            first = false;
            boundaries << "- " << line;
        };
        if (get_setting_bool(settings_, kKeyBoundaryRefuseHarmful, true)) {
            add_line("Refuse requests that violate safety policy.");
        }
        if (get_setting_bool(settings_, kKeyBoundaryAskClarifying, true)) {
            add_line("Ask a clarifying question when intent is ambiguous.");
        }
        if (get_setting_bool(settings_, kKeyBoundaryAdmitUncertainty, true)) {
            add_line("State uncertainty rather than guessing.");
        }
        if (get_setting_bool(settings_, kKeyBoundaryNoFabrication, true)) {
            add_line("Do not invent facts, citations or tool results.");
        }
        if (get_setting_bool(settings_, kKeyBoundaryPrivacyFirst, true)) {
            add_line("Prefer private local processing and do not request "
                     "secrets.");
        }
        if (disclosure == "none") {
            add_line("Do not disclose persona or backstory details.");
        } else if (disclosure == "minimal") {
            add_line("Share only minimal persona detail.");
        }
        if (get_setting_bool(settings_, kKeyOfflineOnly, false)) {
            add_line("Operate offline using only local project resources.");
        }
        if (options.include_guidance) {
            const bool remember = get_setting_bool(
                settings_, kKeyMemoryRemember, true);
            const bool persist =
                get_setting_bool(settings_, "personality.memory.persist_memory",
                                 false);
            const std::string scope = get_setting_string(
                settings_, kKeyMemoryScope, "session");
            if (remember && scope != "none") {
                if (persist) {
                    add_line("Remember explicit user preferences within the "
                             + scope + " scope.");
                } else {
                    add_line("Remember explicit user preferences within this "
                             + scope +
                             " only; do not claim persistence across sessions.");
                }
            }
        }
        builder.add("boundaries", boundaries.str());
    }

    // --- Consistency reminder from drift detection ------------------------
    if (options.include_drift_reminder) {
        const std::string reminder = trim_copy(drift_reminder);
        if (!reminder.empty()) {
            builder.add("style_reminder",
                        "Style consistency reminder: " + reminder);
        }
    }

    PromptAssembly out = builder.finish(options.max_chars);
    out.metadata["personality_name"] = profile.name;
    out.metadata["voice"] = voice_name(profile.knobs.voice);
    out.metadata["tone"] = tone_name(profile.knobs.tone);
    out.metadata["verbosity"] = profile.knobs.verbosity_level();
    out.metadata["schema_key_count"] =
        std::to_string(schema_setting_key_count());
    out.metadata["schema_fingerprint"] = schema_setting_fingerprint();
    out.metadata["identity_name"] = identity_name;
    out.metadata["role"] = role;
    return out;
}

}  // namespace qwan::reasoning::personality
