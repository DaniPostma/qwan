#pragma once

// Transcript message helpers and structured tool-result injection.

#include "call_codec.hpp"
#include "json.hpp"
#include "registry.hpp"

#include <cstddef>
#include <string>
#include <vector>

namespace qwan {
namespace reasoning {
namespace tools {

enum class MessageRole { System = 0, User, Assistant, Tool };

const char* role_name(MessageRole role);
bool parse_role(const std::string& name, MessageRole& out);

struct Message {
    MessageRole role = MessageRole::User;
    std::string content;
    std::string name;
    std::string tool_call_id;
    std::vector<ToolCall> tool_calls;
    Json metadata;
};

struct ToolResultInjectionOptions {
    bool include_metadata = false;
    bool pretty = false;
    // 0 means unlimited. When exceeded the content payload is replaced with
    // a truncated marker while keeping the envelope valid JSON.
    std::size_t max_content_bytes = 0;
};

struct ToolInvocationRecord {
    ToolCall call;
    ToolResult result;
};

Json message_to_json(const Message& message);
bool message_from_json(const Json& value, Message& out,
                       std::string* error = nullptr);

// Builds the canonical role=tool message payload:
//   success: {"ok":true,"content":...}
//   failure: {"ok":false,"error_code":"...","error":"...","retryable":...}
std::string render_tool_result_content(
    const ToolResult& result,
    const ToolResultInjectionOptions& options = {});

Message make_assistant_tool_call_message(const std::vector<ToolCall>& calls,
                                         const std::string& text = "");
Message make_tool_result_message(const std::string& tool_call_id,
                                 const std::string& tool_name,
                                 const ToolResult& result,
                                 const ToolResultInjectionOptions& options = {});

// Append the tool-result message(s) to a transcript in call order.
void inject_tool_result(std::vector<Message>& transcript,
                        const std::string& tool_call_id,
                        const std::string& tool_name,
                        const ToolResult& result,
                        const ToolResultInjectionOptions& options = {});
void inject_tool_results(std::vector<Message>& transcript,
                         const std::vector<ToolInvocationRecord>& records,
                         const ToolResultInjectionOptions& options = {});

// Convenience for a single record (call carries id/name).
void inject_tool_result(std::vector<Message>& transcript,
                        const ToolCall& call, const ToolResult& result,
                        const ToolResultInjectionOptions& options = {});

std::string render_transcript(const std::vector<Message>& transcript);

}  // namespace tools
}  // namespace reasoning
}  // namespace qwan
