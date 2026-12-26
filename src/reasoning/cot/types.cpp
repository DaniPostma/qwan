#include "types.hpp"

#include <algorithm>
#include <cctype>
#include <cmath>
#include <cstdlib>
#include <limits>
#include <sstream>

namespace qwan::reasoning::cot {

const char* mode_name(Mode mode) {
    switch (mode) {
        case Mode::Fast: return "fast";
        case Mode::Think: return "think";
        case Mode::Agentic: return "agentic";
        case Mode::Creative: return "creative";
    }
    return "think";
}

bool parse_mode(std::string_view text, Mode& out) {
    std::string s;
    s.reserve(text.size());
    for (char c : text) {
        if (c == '-' || c == ' ') {
            s.push_back('_');
        } else {
            s.push_back(static_cast<char>(std::tolower(static_cast<unsigned char>(c))));
        }
    }
    if (s == "fast" || s == "direct" || s == "off" || s == "none") {
        out = Mode::Fast;
        return true;
    }
    if (s == "think" || s == "thinking" || s == "deep" || s == "reason") {
        out = Mode::Think;
        return true;
    }
    if (s == "agentic" || s == "agent" || s == "tool" || s == "tools") {
        out = Mode::Agentic;
        return true;
    }
    if (s == "creative" || s == "creativity" || s == "explore") {
        out = Mode::Creative;
        return true;
    }
    return false;
}

std::vector<Mode> all_modes() {
    return {Mode::Fast, Mode::Think, Mode::Agentic, Mode::Creative};
}

const char* thought_kind_name(ThoughtKind kind) {
    switch (kind) {
        case ThoughtKind::Plan: return "plan";
        case ThoughtKind::Recall: return "recall";
        case ThoughtKind::Analyze: return "analyze";
        case ThoughtKind::Compute: return "compute";
        case ThoughtKind::Critique: return "critique";
        case ThoughtKind::Verify: return "verify";
        case ThoughtKind::ToolCall: return "tool_call";
        case ThoughtKind::ToolResult: return "tool_result";
        case ThoughtKind::Branch: return "branch";
        case ThoughtKind::Revise: return "revise";
        case ThoughtKind::Synthesize: return "synthesize";
        case ThoughtKind::Note: return "note";
        case ThoughtKind::Final: return "final";
    }
    return "note";
}

bool parse_thought_kind(std::string_view text, ThoughtKind& out) {
    std::string s = normalize_whitespace(text);
    std::transform(s.begin(), s.end(), s.begin(), [](unsigned char c) {
        return static_cast<char>(std::tolower(c));
    });
    if (s == "plan" || s == "planning") { out = ThoughtKind::Plan; return true; }
    if (s == "recall" || s == "retrieve" || s == "retrieval") { out = ThoughtKind::Recall; return true; }
    if (s == "analyze" || s == "analyse" || s == "analysis" || s == "reason") { out = ThoughtKind::Analyze; return true; }
    if (s == "compute" || s == "calculation" || s == "calculate") { out = ThoughtKind::Compute; return true; }
    if (s == "critique" || s == "review" || s == "reflect") { out = ThoughtKind::Critique; return true; }
    if (s == "verify" || s == "check" || s == "verification") { out = ThoughtKind::Verify; return true; }
    if (s == "tool_call" || s == "toolcall" || s == "tool") { out = ThoughtKind::ToolCall; return true; }
    if (s == "tool_result" || s == "toolresult" || s == "observation") { out = ThoughtKind::ToolResult; return true; }
    if (s == "branch") { out = ThoughtKind::Branch; return true; }
    if (s == "revise" || s == "revision" || s == "repair") { out = ThoughtKind::Revise; return true; }
    if (s == "synthesize" || s == "synthesis" || s == "answer") { out = ThoughtKind::Synthesize; return true; }
    if (s == "note" || s == "thought") { out = ThoughtKind::Note; return true; }
    if (s == "final" || s == "final_answer" || s == "conclusion") { out = ThoughtKind::Final; return true; }
    return false;
}

uint32_t thought_kind_importance(ThoughtKind kind) {
    switch (kind) {
        case ThoughtKind::Final: return 100;
        case ThoughtKind::Synthesize: return 90;
        case ThoughtKind::Verify: return 80;
        case ThoughtKind::Critique: return 75;
        case ThoughtKind::Revise: return 70;
        case ThoughtKind::Compute: return 68;
        case ThoughtKind::Plan: return 65;
        case ThoughtKind::ToolResult: return 60;
        case ThoughtKind::Analyze: return 55;
        case ThoughtKind::Recall: return 50;
        case ThoughtKind::Branch: return 45;
        case ThoughtKind::ToolCall: return 40;
        case ThoughtKind::Note: return 30;
    }
    return 30;
}

const char* reasoning_style_name(ReasoningStyle style) {
    switch (style) {
        case ReasoningStyle::Off: return "off";
        case ReasoningStyle::Latent: return "latent";
        case ReasoningStyle::Explicit: return "explicit";
        case ReasoningStyle::Hybrid: return "hybrid";
        case ReasoningStyle::Tree: return "tree";
        case ReasoningStyle::SelfConsistency: return "self_consistency";
    }
    return "hybrid";
}

bool parse_reasoning_style(std::string_view text, ReasoningStyle& out) {
    std::string s = normalize_whitespace(text);
    std::transform(s.begin(), s.end(), s.begin(), [](unsigned char c) {
        return static_cast<char>(std::tolower(c));
    });
    if (s == "off" || s == "none" || s == "disabled") { out = ReasoningStyle::Off; return true; }
    if (s == "latent" || s == "internal") { out = ReasoningStyle::Latent; return true; }
    if (s == "explicit" || s == "visible" || s == "scratchpad") { out = ReasoningStyle::Explicit; return true; }
    if (s == "hybrid" || s == "mixed") { out = ReasoningStyle::Hybrid; return true; }
    if (s == "tree" || s == "tree_search" || s == "tot") { out = ReasoningStyle::Tree; return true; }
    if (s == "self_consistency" || s == "self-consistency" || s == "consistency") {
        out = ReasoningStyle::SelfConsistency;
        return true;
    }
    return false;
}

const char* prompt_mode_name(PromptMode mode) {
    switch (mode) {
        case PromptMode::Direct: return "direct";
        case PromptMode::Concise: return "concise";
        case PromptMode::StepByStep: return "step_by_step";
        case PromptMode::Socratic: return "socratic";
        case PromptMode::Debate: return "debate";
        case PromptMode::Reflexion: return "reflexion";
    }
    return "concise";
}

bool parse_prompt_mode(std::string_view text, PromptMode& out) {
    std::string s;
    s.reserve(text.size());
    for (char c : text) {
        if (c == '-' || c == ' ') {
            s.push_back('_');
        } else {
            s.push_back(static_cast<char>(std::tolower(static_cast<unsigned char>(c))));
        }
    }
    if (s == "direct" || s == "off" || s == "none") { out = PromptMode::Direct; return true; }
    if (s == "concise" || s == "short") { out = PromptMode::Concise; return true; }
    if (s == "step_by_step" || s == "steps" || s == "numbered" || s == "cot") {
        out = PromptMode::StepByStep;
        return true;
    }
    if (s == "socratic" || s == "question") { out = PromptMode::Socratic; return true; }
    if (s == "debate" || s == "argue") { out = PromptMode::Debate; return true; }
    if (s == "reflexion" || s == "reflect" || s == "self_reflect") { out = PromptMode::Reflexion; return true; }
    return false;
}

const char* verbosity_name(Verbosity value) {
    switch (value) {
        case Verbosity::Minimal: return "minimal";
        case Verbosity::Low: return "low";
        case Verbosity::Medium: return "medium";
        case Verbosity::High: return "high";
    }
    return "medium";
}

bool parse_verbosity(std::string_view text, Verbosity& out) {
    std::string s = normalize_whitespace(text);
    std::transform(s.begin(), s.end(), s.begin(), [](unsigned char c) {
        return static_cast<char>(std::tolower(c));
    });
    if (s == "minimal" || s == "min") { out = Verbosity::Minimal; return true; }
    if (s == "low" || s == "brief") { out = Verbosity::Low; return true; }
    if (s == "medium" || s == "normal" || s == "default") { out = Verbosity::Medium; return true; }
    if (s == "high" || s == "verbose" || s == "detailed") { out = Verbosity::High; return true; }
    return false;
}

const char* trace_format_name(TraceFormat format) {
    switch (format) {
        case TraceFormat::Freeform: return "freeform";
        case TraceFormat::Numbered: return "numbered";
        case TraceFormat::Bullets: return "bullets";
        case TraceFormat::Xml: return "xml";
        case TraceFormat::Json: return "json";
        case TraceFormat::Table: return "table";
    }
    return "numbered";
}

bool parse_trace_format(std::string_view text, TraceFormat& out) {
    std::string s = normalize_whitespace(text);
    std::transform(s.begin(), s.end(), s.begin(), [](unsigned char c) {
        return static_cast<char>(std::tolower(c));
    });
    if (s == "freeform" || s == "text" || s == "plain") { out = TraceFormat::Freeform; return true; }
    if (s == "numbered" || s == "number" || s == "steps") { out = TraceFormat::Numbered; return true; }
    if (s == "bullets" || s == "bullet" || s == "list") { out = TraceFormat::Bullets; return true; }
    if (s == "xml" || s == "tags") { out = TraceFormat::Xml; return true; }
    if (s == "json" || s == "jsonl") { out = TraceFormat::Json; return true; }
    if (s == "table" || s == "tsv") { out = TraceFormat::Table; return true; }
    return false;
}

const char* trace_level_name(TraceLevel level) {
    switch (level) {
        case TraceLevel::Summary: return "summary";
        case TraceLevel::Steps: return "steps";
        case TraceLevel::Full: return "full";
    }
    return "summary";
}

bool parse_trace_level(std::string_view text, TraceLevel& out) {
    std::string s = normalize_whitespace(text);
    std::transform(s.begin(), s.end(), s.begin(), [](unsigned char c) {
        return static_cast<char>(std::tolower(c));
    });
    if (s == "summary" || s == "brief") { out = TraceLevel::Summary; return true; }
    if (s == "steps" || s == "step") { out = TraceLevel::Steps; return true; }
    if (s == "full" || s == "all" || s == "verbose") { out = TraceLevel::Full; return true; }
    return false;
}

const char* output_filter_name(OutputFilter filter) {
    switch (filter) {
        case OutputFilter::None: return "none";
        case OutputFilter::Basic: return "basic";
        case OutputFilter::Strict: return "strict";
    }
    return "basic";
}

bool parse_output_filter(std::string_view text, OutputFilter& out) {
    std::string s = normalize_whitespace(text);
    std::transform(s.begin(), s.end(), s.begin(), [](unsigned char c) {
        return static_cast<char>(std::tolower(c));
    });
    if (s == "none" || s == "off") { out = OutputFilter::None; return true; }
    if (s == "basic" || s == "standard") { out = OutputFilter::Basic; return true; }
    if (s == "strict" || s == "hard") { out = OutputFilter::Strict; return true; }
    return false;
}

const char* stop_reason_name(StopReason reason) {
    switch (reason) {
        case StopReason::None: return "none";
        case StopReason::Completed: return "completed";
        case StopReason::MaxSteps: return "max_steps";
        case StopReason::MaxTokens: return "max_tokens";
        case StopReason::MaxChars: return "max_chars";
        case StopReason::MaxDepth: return "max_depth";
        case StopReason::TimeLimit: return "time_limit";
        case StopReason::Converged: return "converged";
        case StopReason::RepeatedOutput: return "repeated_output";
        case StopReason::LowConfidence: return "low_confidence";
        case StopReason::VerificationFailed: return "verification_failed";
        case StopReason::CacheHit: return "cache_hit";
        case StopReason::Cancelled: return "cancelled";
        case StopReason::ProviderStopped: return "provider_stopped";
        case StopReason::Error: return "error";
    }
    return "none";
}

uint32_t default_token_counter(std::string_view text) {
    if (text.empty()) {
        return 0;
    }
    return static_cast<uint32_t>((text.size() + 3) / 4);
}

uint64_t fnv1a64(const void* data, std::size_t size, uint64_t seed) {
    const uint8_t* bytes = static_cast<const uint8_t*>(data);
    uint64_t h = seed;
    for (std::size_t i = 0; i < size; ++i) {
        h ^= static_cast<uint64_t>(bytes[i]);
        h *= 1099511628211ULL;
    }
    return h;
}

uint64_t fnv1a64(std::string_view text, uint64_t seed) {
    return fnv1a64(text.data(), text.size(), seed);
}

std::string hex_u64(uint64_t value) {
    static const char* digits = "0123456789abcdef";
    std::string out(16, '0');
    for (int i = 15; i >= 0; --i) {
        out[static_cast<std::size_t>(i)] = digits[value & 0xFU];
        value >>= 4;
    }
    return out;
}

std::string hex_u64_pair(uint64_t hi, uint64_t lo) {
    return hex_u64(hi) + hex_u64(lo);
}

std::pair<uint64_t, uint64_t> digest128(std::string_view text) {
    uint64_t hi = fnv1a64(text, 1469598103934665603ULL);
    uint64_t lo = fnv1a64(text, 1099511628211ULL ^ 0xCBF29CE484222325ULL);
    return {hi, lo};
}

std::string normalize_whitespace(std::string_view text) {
    std::string out;
    out.reserve(text.size());
    bool in_space = true;
    for (char c : text) {
        if (std::isspace(static_cast<unsigned char>(c))) {
            if (!in_space) {
                out.push_back(' ');
                in_space = true;
            }
        } else {
            out.push_back(c);
            in_space = false;
        }
    }
    while (!out.empty() && out.back() == ' ') {
        out.pop_back();
    }
    return out;
}

std::string trim_copy(std::string_view text) {
    std::size_t begin = 0;
    while (begin < text.size() && std::isspace(static_cast<unsigned char>(text[begin]))) {
        ++begin;
    }
    std::size_t end = text.size();
    while (end > begin && std::isspace(static_cast<unsigned char>(text[end - 1]))) {
        --end;
    }
    return std::string(text.substr(begin, end - begin));
}

std::string clip_text(std::string_view text, std::size_t max_chars, bool add_ellipsis) {
    if (text.size() <= max_chars) {
        return std::string(text);
    }
    if (max_chars == 0) {
        return std::string();
    }
    if (!add_ellipsis || max_chars <= 3) {
        return std::string(text.substr(0, max_chars));
    }
    std::string out(text.substr(0, max_chars - 3));
    out += "...";
    return out;
}

static std::string json_escape(std::string_view text) {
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

std::string thought_step_to_json(const ThoughtStep& step) {
    std::ostringstream os;
    os << "{";
    os << "\"id\":" << step.id << ",";
    os << "\"parent\":" << step.parent << ",";
    os << "\"branch\":" << step.branch << ",";
    os << "\"depth\":" << step.depth << ",";
    os << "\"ordinal\":" << step.ordinal << ",";
    os << "\"kind\":\"" << thought_kind_name(step.kind) << "\",";
    os << "\"title\":\"" << json_escape(step.title) << "\",";
    os << "\"content\":\"" << json_escape(step.content) << "\",";
    os << "\"tool_name\":\"" << json_escape(step.tool_name) << "\",";
    os << "\"tags\":\"" << json_escape(step.tags) << "\",";
    os << "\"confidence\":" << (std::isfinite(step.confidence) ? step.confidence : 0.0) << ",";
    os << "\"tokens\":" << step.tokens << ",";
    os << "\"chars\":" << step.chars << ",";
    os << "\"seed\":" << step.seed << ",";
    os << "\"hidden\":" << (step.hidden ? "true" : "false");
    os << "}";
    return os.str();
}

namespace {

struct JsonCursor {
    std::string_view text;
    std::size_t pos = 0;

    void skip_ws() {
        while (pos < text.size() &&
               std::isspace(static_cast<unsigned char>(text[pos]))) {
            ++pos;
        }
    }

    bool consume(char c) {
        skip_ws();
        if (pos < text.size() && text[pos] == c) {
            ++pos;
            return true;
        }
        return false;
    }

    bool parse_string(std::string& out) {
        skip_ws();
        if (pos >= text.size() || text[pos] != '"') {
            return false;
        }
        ++pos;
        out.clear();
        while (pos < text.size()) {
            char c = text[pos++];
            if (c == '"') {
                return true;
            }
            if (c != '\\') {
                out.push_back(c);
                continue;
            }
            if (pos >= text.size()) {
                return false;
            }
            char esc = text[pos++];
            switch (esc) {
                case '"': out.push_back('"'); break;
                case '\\': out.push_back('\\'); break;
                case '/': out.push_back('/'); break;
                case 'b': out.push_back('\b'); break;
                case 'f': out.push_back('\f'); break;
                case 'n': out.push_back('\n'); break;
                case 'r': out.push_back('\r'); break;
                case 't': out.push_back('\t'); break;
                case 'u': {
                    if (pos + 4 > text.size()) {
                        return false;
                    }
                    unsigned int code = 0;
                    for (int i = 0; i < 4; ++i) {
                        char h = text[pos + static_cast<std::size_t>(i)];
                        code <<= 4;
                        if (h >= '0' && h <= '9') code |= static_cast<unsigned int>(h - '0');
                        else if (h >= 'a' && h <= 'f') code |= static_cast<unsigned int>(h - 'a' + 10);
                        else if (h >= 'A' && h <= 'F') code |= static_cast<unsigned int>(h - 'A' + 10);
                        else return false;
                    }
                    pos += 4;
                    if (code < 0x80) {
                        out.push_back(static_cast<char>(code));
                    } else if (code < 0x800) {
                        out.push_back(static_cast<char>(0xC0 | (code >> 6)));
                        out.push_back(static_cast<char>(0x80 | (code & 0x3F)));
                    } else {
                        out.push_back(static_cast<char>(0xE0 | (code >> 12)));
                        out.push_back(static_cast<char>(0x80 | ((code >> 6) & 0x3F)));
                        out.push_back(static_cast<char>(0x80 | (code & 0x3F)));
                    }
                    break;
                }
                default:
                    return false;
            }
        }
        return false;
    }

    bool parse_number(double& out) {
        skip_ws();
        std::size_t start = pos;
        if (pos < text.size() && text[pos] == '-') ++pos;
        bool any = false;
        while (pos < text.size() &&
               (std::isdigit(static_cast<unsigned char>(text[pos])) ||
                text[pos] == '.' || text[pos] == 'e' || text[pos] == 'E' ||
                text[pos] == '+' || text[pos] == '-')) {
            ++pos;
            any = true;
        }
        if (!any) {
            return false;
        }
        std::string token(text.substr(start, pos - start));
        char* end = nullptr;
        out = std::strtod(token.c_str(), &end);
        return end != token.c_str();
    }

    bool parse_bool(bool& out) {
        skip_ws();
        if (text.substr(pos, 4) == "true") {
            pos += 4;
            out = true;
            return true;
        }
        if (text.substr(pos, 5) == "false") {
            pos += 5;
            out = false;
            return true;
        }
        return false;
    }
};

}  // namespace

bool thought_step_from_json(std::string_view json, ThoughtStep& out) {
    JsonCursor cur{json, 0};
    if (!cur.consume('{')) {
        return false;
    }
    ThoughtStep step;
    std::string key;
    cur.skip_ws();
    if (cur.consume('}')) {
        out = step;
        return true;
    }
    for (;;) {
        if (!cur.parse_string(key)) {
            return false;
        }
        if (!cur.consume(':')) {
            return false;
        }
        if (key == "id" || key == "parent" || key == "branch" || key == "depth" ||
            key == "ordinal" || key == "tokens" || key == "chars" || key == "seed" ||
            key == "confidence") {
            double num = 0.0;
            if (!cur.parse_number(num)) {
                return false;
            }
            if (key == "id") step.id = static_cast<uint32_t>(num);
            else if (key == "parent") step.parent = static_cast<uint32_t>(num);
            else if (key == "branch") step.branch = static_cast<uint32_t>(num);
            else if (key == "depth") step.depth = static_cast<uint32_t>(num);
            else if (key == "ordinal") step.ordinal = static_cast<uint32_t>(num);
            else if (key == "tokens") step.tokens = static_cast<uint32_t>(num);
            else if (key == "chars") step.chars = static_cast<uint32_t>(num);
            else if (key == "seed") step.seed = static_cast<uint64_t>(num);
            else step.confidence = num;
        } else if (key == "hidden") {
            if (!cur.parse_bool(step.hidden)) {
                return false;
            }
        } else if (key == "kind") {
            std::string value;
            if (!cur.parse_string(value)) return false;
            if (!parse_thought_kind(value, step.kind)) {
                return false;
            }
        } else if (key == "title" || key == "content" || key == "tool_name" || key == "tags") {
            std::string value;
            if (!cur.parse_string(value)) return false;
            if (key == "title") step.title = value;
            else if (key == "content") step.content = value;
            else if (key == "tool_name") step.tool_name = value;
            else step.tags = value;
        } else {
            // Skip unknown scalar/string values conservatively.
            cur.skip_ws();
            if (cur.pos < json.size() && json[cur.pos] == '"') {
                std::string ignored;
                if (!cur.parse_string(ignored)) return false;
            } else {
                double ignored = 0.0;
                bool b = false;
                if (!cur.parse_number(ignored) && !cur.parse_bool(b)) {
                    return false;
                }
            }
        }
        cur.skip_ws();
        if (cur.consume('}')) {
            break;
        }
        if (!cur.consume(',')) {
            return false;
        }
    }
    out = step;
    return true;
}

uint64_t StructuredThought::total_chars() const {
    uint64_t total = final_answer.size();
    for (const ThoughtStep& step : steps) {
        total += step.content.size() + step.title.size();
    }
    return total;
}

uint64_t StructuredThought::total_tokens() const {
    uint64_t total = 0;
    for (const ThoughtStep& step : steps) {
        total += step.tokens;
    }
    if (!final_answer.empty()) {
        total += default_token_counter(final_answer);
    }
    return total;
}

double StructuredThought::average_confidence() const {
    if (steps.empty()) {
        return 0.0;
    }
    double sum = 0.0;
    std::size_t count = 0;
    for (const ThoughtStep& step : steps) {
        if (std::isfinite(step.confidence)) {
            sum += step.confidence;
            ++count;
        }
    }
    return count == 0 ? 0.0 : sum / static_cast<double>(count);
}

const ThoughtStep* StructuredThought::last_of_kind(ThoughtKind kind) const {
    for (auto it = steps.rbegin(); it != steps.rend(); ++it) {
        if (it->kind == kind) {
            return &(*it);
        }
    }
    return nullptr;
}

std::string StructuredThought::metadata_value(const std::string& key,
                                              const std::string& fallback) const {
    auto it = metadata.find(key);
    return it == metadata.end() ? fallback : it->second;
}

}  // namespace qwan::reasoning::cot
