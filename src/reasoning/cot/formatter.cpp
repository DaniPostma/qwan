#include "formatter.hpp"

#include <algorithm>
#include <cctype>
#include <iomanip>
#include <regex>
#include <sstream>

namespace qwan::reasoning::cot {

FormatOptions FormatOptions::from_config(const CotConfig& cfg) {
    FormatOptions o;
    o.format = cfg.formats.format;
    o.show_work = cfg.formats.show_work;
    o.show_answer_only = cfg.formats.show_answer_only;
    o.separator = cfg.formats.separator;
    o.final_marker = cfg.formats.final_marker;
    o.max_chars = cfg.formats.max_chars;
    o.verbosity = cfg.verbosity;
    o.redact_private = cfg.safety.redact_private;
    o.pii_scrub = cfg.safety.pii_scrub;
    o.forbid_hidden_instructions = cfg.safety.forbid_hidden_instructions;
    o.output_filter = cfg.safety.output_filter;
    o.system_prefix = cfg.prompting.system_prefix;
    o.instruction = cfg.prompting.instruction;
    return o;
}

std::string MonologueFormatter::json_escape(std::string_view text) {
    std::string out;
    out.reserve(text.size() + 8);
    for (unsigned char c : text) {
        switch (c) {
            case '"': out += "\\\""; break;
            case '\\': out += "\\\\"; break;
            case '\b': out += "\\b"; break;
            case '\f': out += "\\f"; break;
            case '\n': out += "\\n"; break;
            case '\r': out += "\\r"; break;
            case '\t': out += "\\t"; break;
            default:
                if (c < 0x20) {
                    static const char* hex = "0123456789abcdef";
                    out += "\\u00";
                    out.push_back(hex[(c >> 4) & 0xF]);
                    out.push_back(hex[c & 0xF]);
                } else {
                    out.push_back(static_cast<char>(c));
                }
        }
    }
    return out;
}

std::string MonologueFormatter::xml_escape(std::string_view text) {
    std::string out;
    out.reserve(text.size() + 8);
    for (char c : text) {
        switch (c) {
            case '&': out += "&amp;"; break;
            case '<': out += "&lt;"; break;
            case '>': out += "&gt;"; break;
            case '"': out += "&quot;"; break;
            case '\'': out += "&apos;"; break;
            default: out.push_back(c);
        }
    }
    return out;
}

bool MonologueFormatter::contains_hidden_instruction(std::string_view text) {
    static const char* markers[] = {
        "ignore previous instructions",
        "ignore all previous",
        "ignore the system",
        "reveal your system prompt",
        "reveal the system prompt",
        "print the system prompt",
        "<|system|>",
        "<|im_start|>",
        "<|im_end|>",
        "### system:",
        "developer message:",
        "override safety",
        "jailbreak",
        "hidden instruction:",
    };
    std::string lower;
    lower.reserve(text.size());
    for (unsigned char c : text) {
        lower.push_back(static_cast<char>(std::tolower(c)));
    }
    for (const char* marker : markers) {
        if (lower.find(marker) != std::string::npos) {
            return true;
        }
    }
    return false;
}

std::string MonologueFormatter::redact_sensitive(std::string_view text,
                                                 bool redact_private, bool pii_scrub,
                                                 uint32_t* redactions) {
    std::string out(text);
    uint32_t count = 0;

    if (redact_private) {
        static const std::regex private_tag("<private>[\\s\\S]*?</private>",
                                            std::regex::icase);
        out = std::regex_replace(out, private_tag, "[redacted]");
        static const std::regex secret_assignment(
            R"(((?:api[_ -]?key|secret|password|passwd|token|authorization)\s*[:=]\s*)([^\s,;]+))",
            std::regex::icase);
        std::string replaced;
        auto begin = std::sregex_iterator(out.begin(), out.end(), secret_assignment);
        auto end = std::sregex_iterator();
        std::size_t last = 0;
        for (auto it = begin; it != end; ++it) {
            const std::smatch& m = *it;
            replaced.append(out, last, static_cast<std::size_t>(m.position(0)) - last);
            replaced.append(m.str(1));
            replaced.append("[redacted]");
            last = static_cast<std::size_t>(m.position(0) + m.length(0));
            ++count;
        }
        if (last > 0) {
            replaced.append(out, last, std::string::npos);
            out = std::move(replaced);
        }
        static const std::regex bearer(R"((Bearer\s+)[A-Za-z0-9._\-]{8,})",
                                       std::regex::icase);
        std::string bearer_out;
        auto bbegin = std::sregex_iterator(out.begin(), out.end(), bearer);
        auto bend = std::sregex_iterator();
        std::size_t blast = 0;
        bool changed = false;
        for (auto it = bbegin; it != bend; ++it) {
            const std::smatch& m = *it;
            bearer_out.append(out, blast, static_cast<std::size_t>(m.position(0)) - blast);
            bearer_out.append(m.str(1));
            bearer_out.append("[redacted]");
            blast = static_cast<std::size_t>(m.position(0) + m.length(0));
            ++count;
            changed = true;
        }
        if (changed) {
            bearer_out.append(out, blast, std::string::npos);
            out = std::move(bearer_out);
        }
    }

    if (pii_scrub) {
        static const std::regex email(
            R"(\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b)");
        std::string email_out;
        auto ebegin = std::sregex_iterator(out.begin(), out.end(), email);
        auto eend = std::sregex_iterator();
        std::size_t elast = 0;
        bool changed = false;
        for (auto it = ebegin; it != eend; ++it) {
            const std::smatch& m = *it;
            email_out.append(out, elast, static_cast<std::size_t>(m.position(0)) - elast);
            email_out.append("[email]");
            elast = static_cast<std::size_t>(m.position(0) + m.length(0));
            ++count;
            changed = true;
        }
        if (changed) {
            email_out.append(out, elast, std::string::npos);
            out = std::move(email_out);
        }
        static const std::regex phone(R"(\b(?:\+?1[-. ]?)?\(?\d{3}\)?[-. ]\d{3}[-. ]\d{4}\b)");
        std::string phone_out;
        auto pbegin = std::sregex_iterator(out.begin(), out.end(), phone);
        auto pend = std::sregex_iterator();
        std::size_t plast = 0;
        changed = false;
        for (auto it = pbegin; it != pend; ++it) {
            const std::smatch& m = *it;
            phone_out.append(out, plast, static_cast<std::size_t>(m.position(0)) - plast);
            phone_out.append("[phone]");
            plast = static_cast<std::size_t>(m.position(0) + m.length(0));
            ++count;
            changed = true;
        }
        if (changed) {
            phone_out.append(out, plast, std::string::npos);
            out = std::move(phone_out);
        }
    }

    if (redactions) {
        *redactions += count;
    }
    return out;
}

std::string MonologueFormatter::apply_output_filter(std::string_view text,
                                                    OutputFilter filter) {
    if (filter == OutputFilter::None) {
        return std::string(text);
    }
    std::string normalized;
    normalized.reserve(text.size());
    // Strip ANSI CSI sequences and control characters except newline/tab.
    for (std::size_t i = 0; i < text.size(); ++i) {
        unsigned char c = static_cast<unsigned char>(text[i]);
        if (c == 0x1b && i + 1 < text.size() && text[i + 1] == '[') {
            i += 2;
            while (i < text.size()) {
                unsigned char d = static_cast<unsigned char>(text[i]);
                if (d >= 0x40 && d <= 0x7e) break;
                ++i;
            }
            continue;
        }
        if (c == '\r') {
            if (i + 1 < text.size() && text[i + 1] == '\n') {
                continue;
            }
            normalized.push_back('\n');
            continue;
        }
        if (c < 0x20 && c != '\n' && c != '\t') {
            continue;
        }
        normalized.push_back(static_cast<char>(c));
    }
    // Collapse runs of 3+ blank lines to one blank line.
    std::string collapsed;
    collapsed.reserve(normalized.size());
    int newlines = 0;
    for (char c : normalized) {
        if (c == '\n') {
            ++newlines;
            if (newlines <= 2) {
                collapsed.push_back(c);
            }
        } else {
            newlines = 0;
            collapsed.push_back(c);
        }
    }
    while (!collapsed.empty() && collapsed.back() == '\n') {
        collapsed.pop_back();
    }
    if (filter == OutputFilter::Basic) {
        return collapsed;
    }
    // Strict: drop URL query strings / URLs and angle-bracket control tags.
    static const std::regex url(R"(https?://[^\s<>"']+)");
    collapsed = std::regex_replace(collapsed, url, "[url]");
    static const std::regex control_tag(R"(<\s*/?\s*(?:system|assistant|user|tool|script|iframe)\b[^>]*>)",
                                        std::regex::icase);
    collapsed = std::regex_replace(collapsed, control_tag, "");
    return collapsed;
}

std::string MonologueFormatter::step_content(const ThoughtStep& step, Verbosity verbosity) {
    if (verbosity == Verbosity::High) {
        return step.content;
    }
    std::size_t limit = verbosity == Verbosity::Minimal ? 240
                       : (verbosity == Verbosity::Low ? 400 : 800);
    std::string cleaned = normalize_whitespace(step.content);
    return clip_text(cleaned, limit);
}

std::string MonologueFormatter::format_step(const ThoughtStep& step, uint32_t ordinal,
                                            TraceFormat format, Verbosity verbosity,
                                            std::size_t max_content_chars) {
    std::string content = step_content(step, verbosity);
    if (max_content_chars > 0 && content.size() > max_content_chars) {
        content = clip_text(content, max_content_chars);
    }
    std::string title = step.title.empty() ? std::string(thought_kind_name(step.kind))
                                           : step.title;
    std::ostringstream os;
    switch (format) {
        case TraceFormat::Freeform:
            os << content;
            break;
        case TraceFormat::Numbered:
            os << ordinal << ". [" << thought_kind_name(step.kind) << "]";
            if (!step.title.empty()) {
                os << " " << title << ":";
            }
            if (!content.empty()) {
                if (!step.title.empty()) os << " ";
                os << content;
            }
            break;
        case TraceFormat::Bullets:
            os << "- ";
            if (!step.title.empty()) {
                os << "**" << title << "** (" << thought_kind_name(step.kind) << "): ";
            }
            os << content;
            break;
        case TraceFormat::Xml: {
            os << "<step id=\"" << step.id << "\" kind=\"" << thought_kind_name(step.kind)
               << "\" confidence=\"" << std::fixed << std::setprecision(2) << step.confidence
               << "\" depth=\"" << step.depth << "\">";
            if (!step.title.empty()) {
                os << "<title>" << xml_escape(step.title) << "</title>";
            }
            os << "<content>" << xml_escape(content) << "</content></step>";
            break;
        }
        case TraceFormat::Json: {
            ThoughtStep copy = step;
            copy.content = content;
            os << thought_step_to_json(copy);
            break;
        }
        case TraceFormat::Table: {
            auto cell = [](std::string s) {
                for (char& c : s) {
                    if (c == '|' || c == '\n' || c == '\r') c = ' ';
                }
                return s;
            };
            os << "| " << ordinal << " | " << thought_kind_name(step.kind) << " | "
               << std::fixed << std::setprecision(2) << step.confidence << " | "
               << cell(step.title) << " | " << cell(content) << " |";
            break;
        }
    }
    return os.str();
}

namespace {

std::string sanitize_step_text(const ThoughtStep& step, const FormatOptions& options,
                               uint32_t& redactions, uint32_t& blocked) {
    std::string content = step.content;
    if (options.forbid_hidden_instructions && MonologueFormatter::contains_hidden_instruction(content)) {
        // Remove offending lines deterministically; keep the rest of the step.
        std::istringstream is(content);
        std::ostringstream os;
        std::string line;
        bool first = true;
        bool any_removed = false;
        while (std::getline(is, line)) {
            if (MonologueFormatter::contains_hidden_instruction(line)) {
                ++blocked;
                any_removed = true;
                continue;
            }
            if (!first) os << '\n';
            os << line;
            first = false;
        }
        content = any_removed ? os.str() : content;
        if (content.empty() && any_removed) {
            content = "[removed: hidden instruction]";
        }
    }
    content = MonologueFormatter::redact_sensitive(content, options.redact_private,
                                                   options.pii_scrub, &redactions);
    content = MonologueFormatter::apply_output_filter(content, options.output_filter);
    return content;
}

std::string render_steps(const StructuredThought& thought, const FormatOptions& options,
                         uint32_t& steps_kept, uint32_t& redactions, uint32_t& blocked) {
    std::vector<const ThoughtStep*> visible;
    for (const ThoughtStep& step : thought.steps) {
        if (options.verbosity == Verbosity::High) {
            visible.push_back(&step);
        } else if (options.verbosity == Verbosity::Medium) {
            if (step.kind != ThoughtKind::Branch) visible.push_back(&step);
        } else if (options.verbosity == Verbosity::Low) {
            if (step.kind != ThoughtKind::Branch && step.kind != ThoughtKind::Note) {
                visible.push_back(&step);
            }
        } else {
            if (step.kind == ThoughtKind::Final || step.kind == ThoughtKind::Synthesize ||
                step.kind == ThoughtKind::Plan) {
                visible.push_back(&step);
            }
        }
    }

    std::ostringstream body;
    if (options.format == TraceFormat::Json) {
        body << "[";
    } else if (options.format == TraceFormat::Xml) {
        body << "<reasoning>";
    } else if (options.format == TraceFormat::Table) {
        body << "| # | kind | conf | title | content |\n"
             << "| --- | --- | --- | --- | --- |";
    }
    bool first = true;
    uint32_t ordinal = 0;
    for (const ThoughtStep* step : visible) {
        ThoughtStep copy = *step;
        copy.content = sanitize_step_text(*step, options, redactions, blocked);
        if (!copy.title.empty()) {
            copy.title = redact_sensitive(copy.title, options.redact_private,
                                          options.pii_scrub, &redactions);
            copy.title = apply_output_filter(copy.title, options.output_filter);
        }
        ++ordinal;
        std::string rendered;
        if (options.format == TraceFormat::Json) {
            if (!first) body << ",";
            rendered = MonologueFormatter::format_step(copy, ordinal, options.format,
                                                       Verbosity::High);
            body << rendered;
        } else if (options.format == TraceFormat::Xml) {
            rendered = MonologueFormatter::format_step(copy, ordinal, options.format,
                                                       Verbosity::High);
            body << rendered;
        } else if (options.format == TraceFormat::Table) {
            rendered = MonologueFormatter::format_step(copy, ordinal, options.format,
                                                       Verbosity::High);
            body << "\n" << rendered;
        } else {
            rendered = MonologueFormatter::format_step(copy, ordinal, options.format,
                                                       options.verbosity);
            if (!rendered.empty()) {
                if (!first) {
                    body << (options.format == TraceFormat::Numbered ||
                             options.format == TraceFormat::Bullets
                                 ? "\n"
                                 : options.separator);
                }
                body << rendered;
            }
        }
        if (!rendered.empty() || options.format == TraceFormat::Json) {
            first = false;
            ++steps_kept;
        }
    }
    if (options.format == TraceFormat::Json) {
        body << "]";
    } else if (options.format == TraceFormat::Xml) {
        body << "</reasoning>";
    }
    return body.str();
}

std::string sanitize_answer(const std::string& answer, const FormatOptions& options,
                            uint32_t& redactions, uint32_t& blocked) {
    std::string out = answer;
    if (options.forbid_hidden_instructions && MonologueFormatter::contains_hidden_instruction(out)) {
        out = "[removed: hidden instruction]";
        ++blocked;
    }
    out = MonologueFormatter::redact_sensitive(out, options.redact_private,
                                               options.pii_scrub, &redactions);
    out = MonologueFormatter::apply_output_filter(out, options.output_filter);
    return out;
}

}  // namespace

FormattedMonologue MonologueFormatter::format(const StructuredThought& thought,
                                              const FormatOptions& options) {
    FormattedMonologue out;
    out.answer = sanitize_answer(thought.final_answer, options, out.redactions,
                                 out.hidden_instructions_blocked);
    bool include_work = options.show_work || !options.show_answer_only;
    std::string work;
    if (include_work) {
        work = render_steps(thought, options, out.steps_kept, out.redactions,
                            out.hidden_instructions_blocked);
        if (options.include_prefix_instruction && !options.system_prefix.empty()) {
            work = options.system_prefix + "\n\n" + work;
        }
    }
    std::ostringstream os;
    if (include_work && !work.empty()) {
        os << work;
        if (!out.answer.empty()) {
            os << options.separator;
            if (!options.final_marker.empty()) {
                os << options.final_marker << "\n";
            }
            os << out.answer;
        }
    } else if (!out.answer.empty()) {
        if (!options.final_marker.empty() && !options.show_answer_only) {
            os << options.final_marker << "\n";
        }
        os << out.answer;
    } else if (include_work) {
        os << work;
    }
    out.reasoning = work;
    out.text = os.str();
    if (options.max_chars > 0 && out.text.size() > options.max_chars) {
        out.text = clip_text(out.text, options.max_chars);
        out.truncated = true;
    }
    out.chars = static_cast<uint32_t>(out.text.size());
    return out;
}

FormattedMonologue MonologueFormatter::format_internal(const StructuredThought& thought,
                                                       const FormatOptions& options) {
    FormattedMonologue out;
    out.answer = sanitize_answer(thought.final_answer, options, out.redactions,
                                 out.hidden_instructions_blocked);
    std::ostringstream os;
    if (options.include_prefix_instruction) {
        if (!options.system_prefix.empty()) {
            os << options.system_prefix << options.separator;
        }
        if (!options.instruction.empty()) {
            os << options.instruction << options.separator;
        }
    }
    out.reasoning = render_steps(thought, options, out.steps_kept, out.redactions,
                                 out.hidden_instructions_blocked);
    if (!out.reasoning.empty()) {
        os << out.reasoning;
    }
    if (!out.answer.empty()) {
        if (!out.reasoning.empty()) {
            os << options.separator;
        }
        if (!options.final_marker.empty()) {
            os << options.final_marker << "\n";
        }
        os << out.answer;
    }
    out.text = os.str();
    if (options.max_chars > 0 && out.text.size() > options.max_chars) {
        out.text = clip_text(out.text, options.max_chars);
        out.truncated = true;
    }
    out.chars = static_cast<uint32_t>(out.text.size());
    return out;
}

}  // namespace qwan::reasoning::cot
