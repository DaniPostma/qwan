#pragma once

// Structured tool-call generation, parsing, and argument repair. Handles
// canonical tool-call JSON, OpenAI-style function envelopes, code fences,
// prose-wrapped calls, and common malformed JSON produced by local models.

#include "json.hpp"
#include "registry.hpp"
#include "schema.hpp"

#include <cstddef>
#include <string>
#include <vector>

namespace qwan {
namespace reasoning {
namespace tools {

struct ToolCall {
    std::string id;
    std::string name;
    Json arguments;  // always an object after successful parsing/repair
    bool repaired = false;
    std::string raw_arguments;
};

struct ToolCallParseOptions {
    bool allow_repair = true;
    bool allow_multiple = true;
    bool emit_errors_as_text = false;
    std::size_t max_calls = 32;
    std::size_t max_input_bytes = 1024 * 1024;
    std::string id_prefix = "call";
};

struct ToolCallParseResult {
    bool ok = false;
    std::vector<ToolCall> calls;
    std::vector<std::string> errors;
    bool repaired = false;
};

Json tool_call_to_json(const ToolCall& call);
std::string render_tool_call(const ToolCall& call, bool pretty = false);
std::string render_tool_calls(const std::vector<ToolCall>& calls,
                              bool pretty = false);

// Parse JSON argument text. Tries strict JSON, then lenient/repair syntax
// when allow_repair is true.
bool parse_arguments_text(const std::string& text, Json& out,
                          bool allow_repair = true,
                          std::string* error = nullptr);

// Parse and repair arguments against a schema (string values, trailing
// commas, comments, coercions, defaults, dropped unknown fields). Missing
// required fields are still reported as validation failures.
bool repair_tool_call_arguments(ToolCall& call, const Schema& schema,
                                ValidationResult* validation = nullptr);

// Parse a single tool call from an already-decoded JSON object. Accepts:
//   {"id":"...","name":"...","arguments":{...}}
//   {"type":"function","function":{"name":"...","arguments":"..."}}
//   aliases: tool/name/function, arguments/args/parameters/input
bool tool_call_from_json(const Json& value, ToolCall& out,
                         bool allow_repair = true,
                         std::string* error = nullptr);

// Parse zero or more tool calls from model text. If registry is non-null,
// calls are validated/repaired against registered schemas and unknown tool
// names or unresolved argument issues are appended to errors.
ToolCallParseResult parse_tool_calls(
    const std::string& text, const ToolCallParseOptions& options = {});
ToolCallParseResult parse_tool_calls(
    const std::string& text, const ToolRegistry* registry,
    const ToolCallParseOptions& options = {});

// Extract balanced JSON values (objects/arrays) from prose/fenced text.
// Public for adapters and testing; malformed/truncated fragments are only
// repaired when allow_repair is true.
std::vector<std::string> extract_json_candidates(const std::string& text,
                                                 bool allow_repair = true);

// Best-effort completion of truncated JSON (closes an open string and any
// unmatched object/array brackets).
std::string balance_json_text(const std::string& text);

// Generate a deterministic example/skeleton argument object for prompts or
// few-shot examples. Required fields are filled from defaults/enums or type
// placeholders; optional fields are omitted unless include_optional is true.
Json generate_example_arguments(const Schema& schema,
                                bool include_optional = false);
std::string generate_arguments_json(const Schema& schema,
                                    bool include_optional = false,
                                    bool pretty = true);

// Render a system-prompt block describing registered tools and the canonical
// call envelope. Deterministic ordering by tool name.
std::string build_tool_calling_prompt(const ToolRegistry& registry,
                                      const std::string& instructions = "");
std::string build_tool_schema_prompt(const ToolSpec& spec);

}  // namespace tools
}  // namespace reasoning
}  // namespace qwan
