#pragma once

// Tool registry: schemas, argument validation/normalization, permission and
// sandbox enforcement, invocation, and result capture.

#include "json.hpp"
#include "policy.hpp"
#include "sandbox.hpp"
#include "schema.hpp"
#include "trace.hpp"

#include <atomic>
#include <chrono>
#include <memory>
#include <mutex>
#include <string>
#include <vector>

namespace qwan {
namespace reasoning {
namespace tools {

struct ToolResult {
    bool ok = false;
    Json content;  // structured result payload on success
    Json metadata;  // optional diagnostics (duration, decision, etc.)
    std::string error_code;
    std::string error;
    bool retryable = false;

    static ToolResult success(Json content = Json::null());
    static ToolResult failure(std::string code, std::string message,
                              bool retryable = false);
};

struct ToolSpec {
    std::string name;
    std::string description;
    Schema parameters;
    std::string category = "general";
    bool read_only = true;
    bool mutating = false;
    bool network_access = false;
    bool shell_access = false;
    bool idempotent = true;
    bool requires_confirmation = false;
    // Optional annotations for host integrations.
    Json annotations;
};

Json tool_spec_to_json(const ToolSpec& spec);

struct ToolContext {
    const PermissionPolicy* policy = nullptr;
    Sandbox* sandbox = nullptr;
    TraceLogger* trace = nullptr;
    ConfirmationCallback confirm;
    std::string call_id;
    std::string step_id;
    std::string workspace;
    const std::atomic<bool>* cancelled = nullptr;

    bool is_cancelled() const {
        return cancelled != nullptr && cancelled->load();
    }
};

class Tool {
 public:
    virtual ~Tool() = default;
    virtual ToolSpec spec() const = 0;
    virtual ToolResult invoke(const Json& arguments, ToolContext& context) = 0;
    // Populate sandbox resource hints (path, argv, command, url, host) from
    // validated arguments before sandbox hooks run.
    virtual void describe_sandbox_request(const Json& arguments,
                                          SandboxRequest& request) const {
        (void)arguments;
        (void)request;
    }
};

class ToolRegistry {
 public:
    ToolRegistry() = default;

    bool register_tool(std::shared_ptr<Tool> tool,
                       std::string* error = nullptr);
    bool unregister_tool(const std::string& name);
    bool has_tool(const std::string& name) const;
    std::shared_ptr<Tool> find_tool(const std::string& name) const;
    std::vector<std::string> tool_names() const;
    std::vector<ToolSpec> tool_specs() const;
    std::size_t size() const;

    // JSON array of {name, description, parameters, ...} entries sorted by
    // tool name for deterministic prompts / function-calling adapters.
    Json tools_json() const;
    // Convenience wrapper: {"tools": tools_json()}.
    Json tools_envelope_json() const;

    ValidationResult validate_arguments(const std::string& name,
                                        const Json& arguments) const;

    void set_default_policy(const PermissionPolicy* policy) {
        default_policy_ = policy;
    }
    void set_default_sandbox(Sandbox* sandbox) { default_sandbox_ = sandbox; }
    void set_default_trace(TraceLogger* trace) { default_trace_ = trace; }
    void set_coerce_arguments(bool value) { coerce_arguments_ = value; }
    bool coerce_arguments() const { return coerce_arguments_; }

    // Full call pipeline: lookup, normalize/validate arguments, authorize,
    // sandbox check, invoke, trace. Never throws; tool exceptions become
    // execution_error results.
    ToolResult call(const std::string& name, const Json& arguments,
                    ToolContext& context);

    // Parse, repair and validate a tool call's arguments against its schema.
    ToolResult call_raw(const std::string& name, const Json& raw_arguments,
                        ToolContext& context);

 private:
    mutable std::mutex mutex_;
    std::vector<std::shared_ptr<Tool>> tools_;
    const PermissionPolicy* default_policy_ = nullptr;
    Sandbox* default_sandbox_ = nullptr;
    TraceLogger* default_trace_ = nullptr;
    bool coerce_arguments_ = true;
};

}  // namespace tools
}  // namespace reasoning
}  // namespace qwan
