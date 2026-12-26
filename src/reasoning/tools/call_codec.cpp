#include "call_codec.hpp"

#include <algorithm>
#include <cctype>
#include <cmath>
#include <set>
#include <sstream>

namespace qwan {
namespace reasoning {
namespace tools {

namespace {

std::string trim_copy(const std::string& s) {
    std::size_t begin = 0;
    while (begin < s.size() &&
           std::isspace(static_cast<unsigned char>(s[begin]))) {
        ++begin;
    }
    std::size_t end = s.size();
    while (end > begin &&
           std::isspace(static_cast<unsigned char>(s[end - 1]))) {
        --end;
    }
    return s.substr(begin, end - begin);
}

std::string strip_code_fence(const std::string& input) {
    std::string s = trim_copy(input);
    if (s.size() < 6 || s.compare(0, 3, "```") != 0) return s;
    std::size_t line_end = s.find('\n');
    if (line_end == std::string::npos) return s;
    std::size_t content_start = line_end + 1;
    const std::size_t closing = s.rfind("```");
    if (closing == std::string::npos || closing < content_start) {
        return trim_copy(s.substr(content_start));
    }
    return trim_copy(s.substr(content_start, closing - content_start));
}

bool parse_with_repair(const std::string& text, Json& out,
                       bool allow_repair, bool* used_repair,
                       std::string* error) {
    if (used_repair != nullptr) *used_repair = false;
    std::string trimmed = strip_code_fence(text);
    JsonParseError strict_error;
    if (parse_json(trimmed, out, strict_error, strict_json_options())) {
        return true;
    }
    if (!allow_repair) {
        if (error != nullptr) *error = strict_error.to_string();
        return false;
    }
    const std::string repaired = repair_json_text(trimmed);
    JsonParseError lenient_error;
    if (parse_json(repaired, out, lenient_error, lenient_json_options())) {
        if (used_repair != nullptr) *used_repair = true;
        return true;
    }
    const std::string balanced = balance_json_text(repaired);
    if (balanced != repaired &&
        parse_json(balanced, out, lenient_error, lenient_json_options())) {
        if (used_repair != nullptr) *used_repair = true;
        return true;
    }
    if (error != nullptr) *error = lenient_error.to_string();
    return false;
}

bool parse_arguments_text_impl(const std::string& text, Json& out,
                               bool allow_repair, bool* used_repair,
                               std::string* error) {
    return parse_with_repair(text, out, allow_repair, used_repair, error);
}

bool call_looks_like_tool(const std::string& candidate) {
    static const char* const kMarkers[] = {
        "\"name\"", "\"tool\"", "\"function\"", "\"tool_calls\"",
        "\"calls\"", "'name'", "'tool'", "name:",
    };
    for (const char* marker : kMarkers) {
        if (candidate.find(marker) != std::string::npos) return true;
    }
    return false;
}

bool decode_call_value(const Json& value, bool allow_repair,
                       std::vector<ToolCall>& out,
                       std::vector<std::string>& errors) {
    if (value.is_array()) {
        for (const auto& item : value.as_array()) {
            if (!decode_call_value(item, allow_repair, out, errors)) {
                return false;
            }
        }
        return true;
    }
    if (!value.is_object()) {
        errors.push_back("tool call must be a JSON object");
        return false;
    }
    // Envelope forms.
    for (const char* key : {"tool_calls", "calls", "functions"}) {
        const Json* list = value.find(key);
        if (list != nullptr && list->is_array()) {
            for (const auto& item : list->as_array()) {
                if (!decode_call_value(item, allow_repair, out, errors)) {
                    return false;
                }
            }
            return true;
        }
    }
    ToolCall call;
    std::string error;
    if (!tool_call_from_json(value, call, allow_repair, &error)) {
        errors.push_back(error);
        return false;
    }
    out.push_back(std::move(call));
    return true;
}

bool value_is_call_envelope(const Json& value) {
    if (value.is_array()) return true;
    if (!value.is_object()) return false;
    for (const char* key : {"tool_calls", "calls", "functions"}) {
        const Json* list = value.find(key);
        if (list != nullptr && list->is_array()) return true;
    }
    return value.contains("function") ||
           (value.contains("name") &&
            (value.contains("arguments") || value.contains("args") ||
             value.contains("parameters") || value.contains("input"))) ||
           (value.contains("tool") &&
            (value.contains("arguments") || value.contains("args")));
}

void assign_call_ids(std::vector<ToolCall>& calls,
                     const std::string& prefix) {
    std::set<std::string> used;
    for (const auto& call : calls) {
        if (!call.id.empty()) used.insert(call.id);
    }
    std::size_t counter = 0;
    for (auto& call : calls) {
        if (!call.id.empty()) continue;
        std::string candidate;
        do {
            ++counter;
            candidate = prefix + "_" + std::to_string(counter);
        } while (used.count(candidate) != 0);
        call.id = candidate;
        used.insert(candidate);
    }
}

ToolCallParseResult parse_calls_impl(const std::string& text,
                                     const ToolRegistry* registry,
                                     const ToolCallParseOptions& options) {
    ToolCallParseResult result;
    if (text.size() > options.max_input_bytes) {
        result.errors.push_back("tool call text exceeds max_input_bytes");
        return result;
    }
    if (trim_copy(text).empty()) {
        result.errors.push_back("empty tool call text");
        return result;
    }

    Json value;
    bool parsed = false;
    bool used_repair = false;
    std::string parse_error;

    // First attempt: whole text as JSON (strict, then repaired).
    {
        std::string trimmed = strip_code_fence(text);
        JsonParseError strict_error;
        if (parse_json(trimmed, value, strict_error, strict_json_options())) {
            parsed = true;
        } else if (options.allow_repair) {
            const std::string repaired = repair_json_text(trimmed);
            JsonParseError lenient_error;
            if (parse_json(repaired, value, lenient_error,
                           lenient_json_options())) {
                parsed = true;
                used_repair = true;
            } else {
                parse_error = lenient_error.to_string();
            }
        } else {
            parse_error = strict_error.to_string();
        }
    }

    if (parsed) {
        if (value_is_call_envelope(value)) {
            decode_call_value(value, options.allow_repair, result.calls,
                              result.errors);
            if (used_repair && !result.calls.empty()) result.repaired = true;
        } else {
            result.errors.push_back(
                "JSON does not look like a tool call or tool_calls envelope");
            return result;
        }
    } else {
        // Second attempt: scan fenced blocks and balanced JSON fragments.
        std::vector<std::string> candidates =
            extract_json_candidates(text, options.allow_repair);
        bool saw_lookalike = false;
        for (const auto& candidate : candidates) {
            Json candidate_value;
            bool candidate_repair = false;
            std::string candidate_error;
            if (!parse_with_repair(candidate, candidate_value,
                                   options.allow_repair, &candidate_repair,
                                   &candidate_error)) {
                if (call_looks_like_tool(candidate)) {
                    saw_lookalike = true;
                    result.errors.push_back(
                        "failed to parse tool call JSON: " +
                        candidate_error);
                }
                continue;
            }
            if (!value_is_call_envelope(candidate_value)) {
                continue;
            }
            if (candidate_repair) result.repaired = true;
            decode_call_value(candidate_value, options.allow_repair,
                              result.calls, result.errors);
        }
        if (result.calls.empty() && result.errors.empty()) {
            if (saw_lookalike) {
                result.errors.push_back("unable to parse tool call");
            } else {
                result.errors.push_back(
                    parse_error.empty()
                        ? std::string("no tool call JSON found")
                        : "invalid tool call JSON: " + parse_error);
            }
        }
    }

    if (!result.calls.empty() && !options.allow_multiple &&
        result.calls.size() > 1) {
        result.errors.push_back(
            "multiple tool calls are not allowed by current options");
        result.calls.resize(1);
    }
    if (result.calls.size() > options.max_calls) {
        result.errors.push_back("too many tool calls (max " +
                                std::to_string(options.max_calls) + ")");
        result.calls.resize(options.max_calls);
    }
    assign_call_ids(result.calls, options.id_prefix);

    if (registry != nullptr) {
        for (auto& call : result.calls) {
            std::shared_ptr<Tool> tool = registry->find_tool(call.name);
            if (!tool) {
                result.errors.push_back("unknown tool: " + call.name);
                continue;
            }
            const ToolSpec spec = tool->spec();
            ValidationResult validation;
            const bool ok =
                repair_tool_call_arguments(call, spec.parameters, &validation);
            if (!ok) {
                result.errors.push_back("invalid arguments for tool '" +
                                        call.name + "': " +
                                        validation.summary());
            }
        }
    }

    if (result.calls.empty() && result.errors.empty()) {
        result.errors.push_back("no tool calls found");
    }
    result.ok = !result.calls.empty() && result.errors.empty();
    return result;
}

}  // namespace

Json tool_call_to_json(const ToolCall& call) {
    Json obj = Json::object();
    if (!call.id.empty()) obj.set("id", Json::string(call.id));
    obj.set("name", Json::string(call.name));
    obj.set("arguments", call.arguments.is_null() ? Json::object()
                                                  : call.arguments);
    if (call.repaired) obj.set("repaired", Json::boolean(true));
    return obj;
}

std::string render_tool_call(const ToolCall& call, bool pretty) {
    return tool_call_to_json(call).dump(pretty ? 2 : -1);
}

std::string render_tool_calls(const std::vector<ToolCall>& calls,
                              bool pretty) {
    Json arr = Json::array();
    for (const auto& call : calls) arr.push_back(tool_call_to_json(call));
    return arr.dump(pretty ? 2 : -1);
}

bool parse_arguments_text(const std::string& text, Json& out,
                          bool allow_repair, std::string* error) {
    return parse_arguments_text_impl(text, out, allow_repair, nullptr, error);
}

bool repair_tool_call_arguments(ToolCall& call, const Schema& schema,
                                ValidationResult* validation) {
    Json args = call.arguments;
    if (args.is_string()) {
        Json parsed;
        bool used_repair = false;
        std::string error;
        if (!parse_arguments_text_impl(args.as_string(), parsed, true,
                                       &used_repair, &error)) {
            ValidationResult failed;
            failed.issues.push_back(
                {"$.arguments", "arguments are not valid JSON: " + error});
            if (validation != nullptr) *validation = failed;
            return false;
        }
        if (used_repair) call.repaired = true;
        args = std::move(parsed);
    }
    if (args.is_null()) {
        args = Json::object();
        call.repaired = true;
    }
    if (!args.is_object()) {
        ValidationResult failed;
        failed.issues.push_back(
            {"$", "arguments must be a JSON object"});
        if (validation != nullptr) *validation = failed;
        return false;
    }
    const Json before = args;
    ValidationOptions opts;
    opts.coerce = true;
    opts.apply_defaults = true;
    opts.drop_unknown_properties = true;
    ValidationResult result = validate_and_coerce(args, schema, opts);
    if (!(before == args)) call.repaired = true;
    call.arguments = std::move(args);
    if (validation != nullptr) *validation = result;
    return result.ok();
}

bool tool_call_from_json(const Json& value, ToolCall& out,
                         bool allow_repair, std::string* error) {
    auto fail = [&](const std::string& message) {
        if (error != nullptr) *error = message;
        return false;
    };
    if (!value.is_object()) return fail("tool call must be a JSON object");
    const Json* source = &value;
    const Json* nested_function = value.find("function");
    if (nested_function != nullptr && nested_function->is_object()) {
        source = nested_function;
    }
    const Json* name_value = source->find("name");
    if (name_value == nullptr) name_value = source->find("tool");
    if (name_value == nullptr) name_value = source->find("function_name");
    if (name_value == nullptr &&
        nested_function != nullptr && nested_function->is_string()) {
        name_value = nested_function;
    }
    if (name_value == nullptr || !name_value->is_string()) {
        return fail("tool call missing string 'name'");
    }
    ToolCall call;
    call.name = trim_copy(name_value->as_string());
    if (call.name.empty()) return fail("tool call name is empty");
    if (const Json* id_value = value.find("id")) {
        if (id_value->is_string()) call.id = id_value->as_string();
        else if (id_value->is_number()) call.id = id_value->dump();
    }
    const Json* args_value = nullptr;
    for (const char* key : {"arguments", "args", "parameters", "input",
                            "params"}) {
        args_value = source->find(key);
        if (args_value != nullptr) break;
    }
    if (args_value == nullptr) {
        for (const char* key : {"arguments", "args", "parameters", "input",
                                "params"}) {
            args_value = value.find(key);
            if (args_value != nullptr) break;
        }
    }
    if (args_value == nullptr || args_value->is_null()) {
        call.arguments = Json::object();
        call.repaired = true;
    } else if (args_value->is_string()) {
        call.raw_arguments = args_value->as_string();
        Json parsed;
        bool used_repair = false;
        std::string parse_error;
        if (!parse_arguments_text_impl(call.raw_arguments, parsed,
                                       allow_repair, &used_repair,
                                       &parse_error)) {
            return fail("invalid JSON in arguments: " + parse_error);
        }
        if (!parsed.is_object()) {
            return fail("arguments must decode to a JSON object");
        }
        if (used_repair) call.repaired = true;
        call.arguments = std::move(parsed);
    } else if (args_value->is_object()) {
        call.arguments = *args_value;
    } else {
        return fail("arguments must be an object or JSON object string");
    }
    out = std::move(call);
    return true;
}

std::string balance_json_text(const std::string& text) {
    std::string out = text;
    bool in_double = false;
    bool in_single = false;
    bool escaped = false;
    std::vector<char> stack;
    for (char c : text) {
        if (in_double || in_single) {
            if (escaped) {
                escaped = false;
            } else if (c == '\\') {
                escaped = true;
            } else if ((in_double && c == '"') ||
                       (in_single && c == '\'')) {
                in_double = false;
                in_single = false;
            }
            continue;
        }
        if (c == '"') {
            in_double = true;
        } else if (c == '\'') {
            in_single = true;
        } else if (c == '{' || c == '[') {
            stack.push_back(c);
        } else if (c == '}' || c == ']') {
            if (!stack.empty()) {
                const char open = stack.back();
                if ((open == '{' && c == '}') ||
                    (open == '[' && c == ']')) {
                    stack.pop_back();
                }
            }
        }
    }
    if (escaped) {
        // A trailing backslash inside a string escapes the appended quote.
        out.push_back('\\');
    }
    if (in_double) out.push_back('"');
    if (in_single) out.push_back('\'');
    for (auto it = stack.rbegin(); it != stack.rend(); ++it) {
        out.push_back(*it == '{' ? '}' : ']');
    }
    return out;
}

std::vector<std::string> extract_json_candidates(const std::string& text,
                                                 bool allow_repair) {
    std::vector<std::string> candidates;
    auto add_candidate = [&](const std::string& candidate) {
        const std::string trimmed = trim_copy(candidate);
        if (trimmed.empty()) return;
        if (std::find(candidates.begin(), candidates.end(), trimmed) ==
            candidates.end()) {
            candidates.push_back(trimmed);
        }
    };
    // Fenced code blocks first.
    std::size_t search = 0;
    while (true) {
        const std::size_t open = text.find("```", search);
        if (open == std::string::npos) break;
        std::size_t content_start = open + 3;
        const std::size_t newline = text.find('\n', content_start);
        if (newline == std::string::npos) break;
        // Skip a language identifier on the fence line.
        content_start = newline + 1;
        const std::size_t close = text.find("```", content_start);
        if (close == std::string::npos) {
            add_candidate(text.substr(content_start));
            break;
        }
        add_candidate(text.substr(content_start, close - content_start));
        search = close + 3;
    }
    // Balanced object/array scan outside fences is harmless because
    // duplicates are removed above.
    std::size_t i = 0;
    while (i < text.size()) {
        if (text[i] != '{' && text[i] != '[') {
            ++i;
            continue;
        }
        const std::size_t start = i;
        bool in_double = false;
        bool in_single = false;
        bool escaped = false;
        std::vector<char> stack;
        std::size_t j = i;
        bool closed = false;
        for (; j < text.size(); ++j) {
            const char c = text[j];
            if (in_double || in_single) {
                if (escaped) {
                    escaped = false;
                } else if (c == '\\') {
                    escaped = true;
                } else if ((in_double && c == '"') ||
                           (in_single && c == '\'')) {
                    in_double = false;
                    in_single = false;
                }
                continue;
            }
            if (c == '"') {
                in_double = true;
            } else if (c == '\'') {
                in_single = true;
            } else if (c == '{' || c == '[') {
                stack.push_back(c);
            } else if (c == '}' || c == ']') {
                if (stack.empty()) break;
                const char open = stack.back();
                if (!((open == '{' && c == '}') ||
                      (open == '[' && c == ']'))) {
                    break;
                }
                stack.pop_back();
                if (stack.empty()) {
                    closed = true;
                    ++j;
                    break;
                }
            }
        }
        if (closed) {
            add_candidate(text.substr(start, j - start));
            i = j;
        } else if (allow_repair && j >= text.size()) {
            add_candidate(balance_json_text(text.substr(start)));
            break;
        } else {
            ++i;
        }
    }
    return candidates;
}

ToolCallParseResult parse_tool_calls(const std::string& text,
                                     const ToolCallParseOptions& options) {
    return parse_calls_impl(text, nullptr, options);
}

ToolCallParseResult parse_tool_calls(const std::string& text,
                                     const ToolRegistry* registry,
                                     const ToolCallParseOptions& options) {
    return parse_calls_impl(text, registry, options);
}

namespace {

Json example_for(const Schema& schema, bool include_optional) {
    if (schema.has_default) return schema.default_value;
    if (schema.has_const) return schema.const_value;
    if (!schema.enum_values.empty()) return schema.enum_values.front();
    switch (schema.type) {
        case SchemaType::Any:
        case SchemaType::Null:
            return Json::null();
        case SchemaType::Boolean:
            return Json::boolean(false);
        case SchemaType::Number:
        case SchemaType::Integer: {
            double value = 0.0;
            if (schema.has_minimum) {
                value = schema.minimum;
                if (schema.exclusive_minimum) value += 1.0;
            }
            if (schema.has_maximum && value > schema.maximum) {
                value = schema.maximum;
                if (schema.exclusive_maximum) value -= 1.0;
            }
            if (schema.type == SchemaType::Integer) value = std::round(value);
            return Json::number(value);
        }
        case SchemaType::String:
            if (schema.has_min_length && schema.min_length > 0) {
                const std::size_t length =
                    schema.min_length > 1024 ? 1024 : schema.min_length;
                return Json::string(std::string(length, 'x'));
            }
            return Json::string("");
        case SchemaType::Array: {
            Json arr = Json::array();
            if (schema.has_items && schema.has_min_items &&
                schema.min_items > 0) {
                const std::size_t count =
                    schema.min_items > 8 ? 8 : schema.min_items;
                for (std::size_t i = 0; i < count; ++i) {
                    arr.push_back(example_for(schema.items, include_optional));
                }
            }
            return arr;
        }
        case SchemaType::Object: {
            Json obj = Json::object();
            for (const auto& prop : schema.properties) {
                const bool required = schema.is_required(prop.first);
                if (!required && !include_optional &&
                    !prop.second.has_default) {
                    continue;
                }
                obj.set(prop.first,
                        example_for(prop.second, include_optional));
            }
            return obj;
        }
    }
    return Json::null();
}

}  // namespace

Json generate_example_arguments(const Schema& schema,
                                bool include_optional) {
    if (schema.type == SchemaType::Object ||
        schema.type == SchemaType::Any) {
        return example_for(schema, include_optional);
    }
    return example_for(schema, include_optional);
}

std::string generate_arguments_json(const Schema& schema,
                                    bool include_optional, bool pretty) {
    return generate_example_arguments(schema, include_optional)
        .dump(pretty ? 2 : -1);
}

std::string build_tool_schema_prompt(const ToolSpec& spec) {
    std::ostringstream out;
    out << "### " << spec.name << "\n";
    if (!spec.description.empty()) out << spec.description << "\n";
    out << "category=" << spec.category << ", read_only="
        << (spec.read_only ? "true" : "false")
        << ", mutating=" << (spec.mutating ? "true" : "false")
        << ", requires_confirmation="
        << (spec.requires_confirmation ? "true" : "false") << "\n";
    out << "Parameters:\n" << describe_schema(spec.parameters);
    return out.str();
}

std::string build_tool_calling_prompt(const ToolRegistry& registry,
                                      const std::string& instructions) {
    std::ostringstream out;
    if (!instructions.empty()) {
        out << instructions << "\n\n";
    }
    out << "You may call tools by emitting a JSON object with fields "
           "\"id\" (string), \"name\" (string), and \"arguments\" (object). "
           "Multiple calls may be emitted as a JSON array or inside "
           "{\"tool_calls\":[...]}. Use only listed tools and supply "
           "arguments matching each parameter schema.\n\n";
    out << "Available tools:\n";
    for (const auto& spec : registry.tool_specs()) {
        out << "\n" << build_tool_schema_prompt(spec);
    }
    return out.str();
}

}  // namespace tools
}  // namespace reasoning
}  // namespace qwan
