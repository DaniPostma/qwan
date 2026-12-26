// Structured thought formatting, internal monologue rendering, redaction and
// output filtering.
#pragma once

#include "config.hpp"
#include "types.hpp"

#include <cstdint>
#include <string>
#include <string_view>
#include <vector>

namespace qwan::reasoning::cot {

struct FormatOptions {
    TraceFormat format = TraceFormat::Numbered;
    bool show_work = false;
    bool show_answer_only = true;
    std::string separator = "\n\n";
    std::string final_marker = "Final answer:";
    uint32_t max_chars = 16384;
    Verbosity verbosity = Verbosity::Medium;
    bool redact_private = true;
    bool pii_scrub = true;
    bool forbid_hidden_instructions = true;
    OutputFilter output_filter = OutputFilter::Basic;
    std::string system_prefix;
    std::string instruction;
    bool include_prefix_instruction = false;

    static FormatOptions from_config(const CotConfig& config);
};

struct FormattedMonologue {
    std::string text;
    std::string reasoning;
    std::string answer;
    uint32_t steps_kept = 0;
    uint32_t chars = 0;
    bool truncated = false;
    uint32_t redactions = 0;
    uint32_t hidden_instructions_blocked = 0;
};

class MonologueFormatter {
public:
    // Public response formatting: honors show_work/show_answer_only, final
    // marker, separator and max_chars.
    static FormattedMonologue format(const StructuredThought& thought,
                                     const FormatOptions& options);
    // Always includes the reasoning work (debug/trace view) but still applies
    // redaction, filtering and max_chars.
    static FormattedMonologue format_internal(const StructuredThought& thought,
                                              const FormatOptions& options);

    static std::string format_step(const ThoughtStep& step, uint32_t ordinal,
                                   TraceFormat format, Verbosity verbosity,
                                   std::size_t max_content_chars = 0);

    static bool contains_hidden_instruction(std::string_view text);
    static std::string redact_sensitive(std::string_view text, bool redact_private,
                                        bool pii_scrub, uint32_t* redactions = nullptr);
    static std::string apply_output_filter(std::string_view text, OutputFilter filter);
    static std::string json_escape(std::string_view text);
    static std::string xml_escape(std::string_view text);

private:
    static std::string step_content(const ThoughtStep& step, Verbosity verbosity);
};

}  // namespace qwan::reasoning::cot
