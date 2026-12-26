#include "messages.hpp"

#include <sstream>

namespace qwan {
namespace reasoning {
namespace tools {

namespace {

Json tool_calls_to_json(const std::vector<ToolCall>& calls) {
    Json arr = Json::array();
    for (const auto& call : calls) arr.push_back(tool_call_to_json(call));
    return arr;
}

bool tool_calls_from_json(const Json& value, std::vector<ToolCall>& out,
                          std::string* error) {
    if (!value.is_array()) {
        if (error != nullptr) *error = "tool_calls must be an array";
        return false;
    }
    out.clear();
    for (const auto& item : value.as_array()) {
        ToolCall call;
        std::string call_error;
        if (!tool_call_from_json(item, call, true, &call_error)) {
            if (error != nullptr) *error = call_error;
            return false;
        }
        out.push_back(std::move(call));
    }
    return true;
}

}  // namespace

const char* role_name(MessageRole role) {
    switch (role) {
        case MessageRole::System: return "system";
        case MessageRole::User: return "user";
        case MessageRole::Assistant: return "assistant";
        case MessageRole::Tool: return "tool";
    }
    return "user";
}

bool parse_role(const std::string& name, MessageRole& out) {
    if (name == "system") out = MessageRole::System;
    else if (name == "user") out = MessageRole::User;
    else if (name == "assistant") out = MessageRole::Assistant;
    else if (name == "tool") out = MessageRole::Tool;
    else return false;
    return true;
}

Json message_to_json(const Message& message) {
    Json obj = Json::object();
    obj.set("role", Json::string(role_name(message.role)));
    obj.set("content", Json::string(message.content));
    if (!message.name.empty()) obj.set("name", Json::string(message.name));
    if (!message.tool_call_id.empty()) {
        obj.set("tool_call_id", Json::string(message.tool_call_id));
    }
    if (!message.tool_calls.empty()) {
        obj.set("tool_calls", tool_calls_to_json(message.tool_calls));
    }
    if (!message.metadata.is_null()) {
        obj.set("metadata", message.metadata);
    }
    return obj;
}

bool message_from_json(const Json& value, Message& out, std::string* error) {
    if (!value.is_object()) {
        if (error != nullptr) *error = "message must be an object";
        return false;
    }
    const Json* role = value.find("role");
    if (role == nullptr || !role->is_string() ||
        !parse_role(role->as_string(), out.role)) {
        if (error != nullptr) *error = "message has invalid role";
        return false;
    }
    const Json* content = value.find("content");
    if (content == nullptr || !content->is_string()) {
        if (error != nullptr) *error = "message missing string content";
        return false;
    }
    out.content = content->as_string();
    out.name.clear();
    out.tool_call_id.clear();
    out.tool_calls.clear();
    out.metadata = Json();
    if (const Json* name = value.find("name")) {
        if (name->is_string()) out.name = name->as_string();
    }
    if (const Json* call_id = value.find("tool_call_id")) {
        if (call_id->is_string()) out.tool_call_id = call_id->as_string();
    }
    if (const Json* calls = value.find("tool_calls")) {
        std::string call_error;
        if (!tool_calls_from_json(*calls, out.tool_calls, &call_error)) {
            if (error != nullptr) *error = call_error;
            return false;
        }
    }
    if (const Json* metadata = value.find("metadata")) {
        out.metadata = *metadata;
    }
    return true;
}

std::string render_tool_result_content(
    const ToolResult& result, const ToolResultInjectionOptions& options) {
    Json envelope = Json::object();
    envelope.set("ok", Json::boolean(result.ok));
    if (result.ok) {
        envelope.set("content",
                     result.content.is_null() ? Json::null() : result.content);
    } else {
        envelope.set("error_code", Json::string(result.error_code));
        envelope.set("error", Json::string(result.error));
        envelope.set("retryable", Json::boolean(result.retryable));
    }
    if (options.include_metadata && !result.metadata.is_null()) {
        envelope.set("metadata", result.metadata);
    }
    std::string rendered = envelope.dump(options.pretty ? 2 : -1);
    if (options.max_content_bytes > 0 &&
        rendered.size() > options.max_content_bytes) {
        Json truncated = Json::object();
        truncated.set("ok", Json::boolean(result.ok));
        if (result.ok) {
            truncated.set("content", Json::string("[truncated]"));
        } else {
            truncated.set("error_code", Json::string(result.error_code));
            truncated.set("error", Json::string(result.error));
            truncated.set("retryable", Json::boolean(result.retryable));
        }
        truncated.set("truncated", Json::boolean(true));
        truncated.set("original_bytes",
                      Json::number(static_cast<double>(rendered.size())));
        rendered = truncated.dump(options.pretty ? 2 : -1);
    }
    return rendered;
}

Message make_assistant_tool_call_message(const std::vector<ToolCall>& calls,
                                         const std::string& text) {
    Message message;
    message.role = MessageRole::Assistant;
    message.content = text;
    message.tool_calls = calls;
    return message;
}

Message make_tool_result_message(const std::string& tool_call_id,
                                 const std::string& tool_name,
                                 const ToolResult& result,
                                 const ToolResultInjectionOptions& options) {
    Message message;
    message.role = MessageRole::Tool;
    message.tool_call_id = tool_call_id;
    message.name = tool_name;
    message.content = render_tool_result_content(result, options);
    return message;
}

void inject_tool_result(std::vector<Message>& transcript,
                        const std::string& tool_call_id,
                        const std::string& tool_name,
                        const ToolResult& result,
                        const ToolResultInjectionOptions& options) {
    transcript.push_back(
        make_tool_result_message(tool_call_id, tool_name, result, options));
}

void inject_tool_result(std::vector<Message>& transcript,
                        const ToolCall& call, const ToolResult& result,
                        const ToolResultInjectionOptions& options) {
    inject_tool_result(transcript, call.id, call.name, result, options);
}

void inject_tool_results(std::vector<Message>& transcript,
                         const std::vector<ToolInvocationRecord>& records,
                         const ToolResultInjectionOptions& options) {
    for (const auto& record : records) {
        inject_tool_result(transcript, record.call.id, record.call.name,
                           record.result, options);
    }
}

std::string render_transcript(const std::vector<Message>& transcript) {
    std::ostringstream out;
    for (const auto& message : transcript) {
        out << "[" << role_name(message.role);
        if (!message.name.empty()) out << " name=" << message.name;
        if (!message.tool_call_id.empty()) {
            out << " tool_call_id=" << message.tool_call_id;
        }
        out << "]\n";
        if (!message.content.empty()) out << message.content << "\n";
        if (!message.tool_calls.empty()) {
            out << tool_calls_to_json(message.tool_calls).dump() << "\n";
        }
        out << "\n";
    }
    return out.str();
}

}  // namespace tools
}  // namespace reasoning
}  // namespace qwan
