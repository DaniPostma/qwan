// QWAN A18 — chain-of-thought / scratchpad shared value types (C++17).
//
// The module is deliberately independent of the runtime tensor and tokenizer
// types so it can be composed with the graph executor, the A17 training stack
// and the A21 trace cache without pulling in build-time dependencies. Callers
// supply a TokenCounter callback when they want exact token accounting;
// otherwise a deterministic byte-length estimate is used.
#pragma once

#include <cstddef>
#include <cstdint>
#include <functional>
#include <map>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

namespace qwan::reasoning::cot {

constexpr uint32_t kUnsetId = 0;

// Four externally selectable operating modes. The mode policy (mode.hpp) maps
// each mode to concrete reasoning style, budgets and settings knobs.
enum class Mode : uint32_t {
    Fast = 0,
    Think = 1,
    Agentic = 2,
    Creative = 3,
};

const char* mode_name(Mode mode);
bool parse_mode(std::string_view text, Mode& out);
std::vector<Mode> all_modes();

// Coarse semantic role of a scratchpad entry.
enum class ThoughtKind : uint32_t {
    Plan = 0,
    Recall,
    Analyze,
    Compute,
    Critique,
    Verify,
    ToolCall,
    ToolResult,
    Branch,
    Revise,
    Synthesize,
    Note,
    Final,
};

const char* thought_kind_name(ThoughtKind kind);
bool parse_thought_kind(std::string_view text, ThoughtKind& out);
// Higher values are retained preferentially by compression and trimming.
uint32_t thought_kind_importance(ThoughtKind kind);

// Reasoning execution style from schema qwan.schema.json
// `reasoning_latent.mode.style`.
enum class ReasoningStyle : uint32_t {
    Off = 0,
    Latent,
    Explicit,
    Hybrid,
    Tree,
    SelfConsistency,
};

const char* reasoning_style_name(ReasoningStyle style);
bool parse_reasoning_style(std::string_view text, ReasoningStyle& out);

// Prompting template mode from schema `cot_modes.prompting.default_mode`.
enum class PromptMode : uint32_t {
    Direct = 0,
    Concise,
    StepByStep,
    Socratic,
    Debate,
    Reflexion,
};

const char* prompt_mode_name(PromptMode mode);
bool parse_prompt_mode(std::string_view text, PromptMode& out);

enum class Verbosity : uint32_t {
    Minimal = 0,
    Low,
    Medium,
    High,
};

const char* verbosity_name(Verbosity value);
bool parse_verbosity(std::string_view text, Verbosity& out);

enum class TraceFormat : uint32_t {
    Freeform = 0,
    Numbered,
    Bullets,
    Xml,
    Json,
    Table,
};

const char* trace_format_name(TraceFormat format);
bool parse_trace_format(std::string_view text, TraceFormat& out);

enum class TraceLevel : uint32_t {
    Summary = 0,
    Steps,
    Full,
};

const char* trace_level_name(TraceLevel level);
bool parse_trace_level(std::string_view text, TraceLevel& out);

enum class OutputFilter : uint32_t {
    None = 0,
    Basic,
    Strict,
};

const char* output_filter_name(OutputFilter filter);
bool parse_output_filter(std::string_view text, OutputFilter& out);

// Reason a reasoning run stopped. `Completed` means the provider finished and
// produced a final answer; budget reasons mean the final answer was recovered
// from the last admitted step (or the verification fallback).
enum class StopReason : uint32_t {
    None = 0,
    Completed,
    MaxSteps,
    MaxTokens,
    MaxChars,
    MaxDepth,
    TimeLimit,
    Converged,
    RepeatedOutput,
    LowConfidence,
    VerificationFailed,
    CacheHit,
    Cancelled,
    ProviderStopped,
    Error,
};

const char* stop_reason_name(StopReason reason);

// Deterministic token estimator: UTF-8 bytes / 4 rounded up, at least one for
// non-empty text. Callers that have a tokenizer override this.
uint32_t default_token_counter(std::string_view text);

using TokenCounter = std::function<uint32_t(const std::string&)>;

// A single structured reasoning step. `id` is a 1-based scratchpad id; `parent`
// is 0 for root steps. `branch` is 0 for the primary branch and 1..N for
// parallel self-consistency branches. Step content is kept verbatim unless a
// formatter filters/redacts it during output.
struct ThoughtStep {
    uint32_t id = 0;
    uint32_t parent = kUnsetId;
    uint32_t branch = 0;
    uint32_t depth = 0;
    uint32_t ordinal = 0;
    ThoughtKind kind = ThoughtKind::Note;
    std::string title;
    std::string content;
    std::string tool_name;
    std::string tags;
    double confidence = 0.0;
    uint32_t tokens = 0;
    uint32_t chars = 0;
    uint64_t seed = 0;
    bool hidden = false;

    bool empty() const { return content.empty() && title.empty(); }
};

std::string thought_step_to_json(const ThoughtStep& step);
bool thought_step_from_json(std::string_view json, ThoughtStep& out);

// Ordered container emitted by the scratchpad and used by formatters,
// compressors, trace records and distillation hooks.
struct StructuredThought {
    std::vector<ThoughtStep> steps;
    std::string final_answer;
    std::string mode_name;
    std::string prompt_digest;
    std::map<std::string, std::string> metadata;

    bool empty() const { return steps.empty() && final_answer.empty(); }
    uint64_t total_chars() const;
    uint64_t total_tokens() const;
    double average_confidence() const;
    const ThoughtStep* last_of_kind(ThoughtKind kind) const;
    std::string metadata_value(const std::string& key,
                               const std::string& fallback = std::string()) const;
};

// Stable 64-bit FNV-1a used for cache keys, trace digests and deterministic
// feature hashing. Never depends on platform ABI or hash randomization.
uint64_t fnv1a64(const void* data, std::size_t size, uint64_t seed = 1469598103934665603ULL);
uint64_t fnv1a64(std::string_view text, uint64_t seed = 1469598103934665603ULL);
std::string hex_u64(uint64_t value);
std::string hex_u64_pair(uint64_t hi, uint64_t lo);
// Compact 128-bit digest (two independent FNV-1a seeds) for trace identities.
std::pair<uint64_t, uint64_t> digest128(std::string_view text);
std::string normalize_whitespace(std::string_view text);
std::string trim_copy(std::string_view text);
std::string clip_text(std::string_view text, std::size_t max_chars,
                     bool add_ellipsis = true);

}  // namespace qwan::reasoning::cot
