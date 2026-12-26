#include "registry.hpp"

#include <algorithm>
#include <exception>

namespace qwan {
namespace reasoning {
namespace tools {

namespace {

bool valid_tool_name(const std::string& name) {
    if (name.empty() || name.size() > 128) return false;
    for (char c : name) {
        const bool ok = (c >= 'a' && c <= 'z') ||
                        (c >= 'A' && c <= 'Z') ||
                        (c >= '0' && c <= '9') || c == '_' || c == '-' ||
                        c == '.';
        if (!ok) return false;
    }
    return true;
}

ValidationOptions normalize_options(bool coerce) {
    ValidationOptions opts;
    opts.coerce = coerce;
    opts.apply_defaults = coerce;
    opts.drop_unknown_properties = coerce;
    return opts;
}

Json validation_issues_json(const ValidationResult& result) {
    Json issues = Json::array();
    for (const auto& issue : result.issues) {
        Json item = Json::object();
        item.set("path", Json::string(issue.path));
        item.set("message", Json::string(issue.message));
        issues.push_back(std::move(item));
    }
    return issues;
}

}  // namespace

ToolResult ToolResult::success(Json content) {
    ToolResult result;
    result.ok = true;
    result.content = std::move(content);
    return result;
}

ToolResult ToolResult::failure(std::string code, std::string message,
                               bool retryable) {
    ToolResult result;
    result.ok = false;
    result.error_code = std::move(code);
    result.error = std::move(message);
    result.retryable = retryable;
    return result;
}

Json tool_spec_to_json(const ToolSpec& spec) {
    Json obj = Json::object();
    obj.set("name", Json::string(spec.name));
    obj.set("description", Json::string(spec.description));
    obj.set("parameters", schema_to_json(spec.parameters));
    obj.set("category", Json::string(spec.category));
    obj.set("read_only", Json::boolean(spec.read_only));
    obj.set("mutating", Json::boolean(spec.mutating));
    obj.set("network_access", Json::boolean(spec.network_access));
    obj.set("shell_access", Json::boolean(spec.shell_access));
    obj.set("idempotent", Json::boolean(spec.idempotent));
    obj.set("requires_confirmation",
            Json::boolean(spec.requires_confirmation));
    if (!spec.annotations.is_null()) {
        obj.set("annotations", spec.annotations);
    }
    return obj;
}

bool ToolRegistry::register_tool(std::shared_ptr<Tool> tool,
                                 std::string* error) {
    auto fail = [&](const std::string& message) {
        if (error != nullptr) *error = message;
        return false;
    };
    if (!tool) return fail("tool is null");
    ToolSpec spec;
    try {
        spec = tool->spec();
    } catch (const std::exception& e) {
        return fail(std::string("tool spec() threw: ") + e.what());
    } catch (...) {
        return fail("tool spec() threw an unknown exception");
    }
    if (!valid_tool_name(spec.name)) {
        return fail("invalid tool name: " + spec.name);
    }
    std::lock_guard<std::mutex> lock(mutex_);
    for (const auto& existing : tools_) {
        if (existing && existing->spec().name == spec.name) {
            return fail("duplicate tool name: " + spec.name);
        }
    }
    tools_.push_back(std::move(tool));
    return true;
}

bool ToolRegistry::unregister_tool(const std::string& name) {
    std::lock_guard<std::mutex> lock(mutex_);
    for (auto it = tools_.begin(); it != tools_.end(); ++it) {
        if (*it && (*it)->spec().name == name) {
            tools_.erase(it);
            return true;
        }
    }
    return false;
}

bool ToolRegistry::has_tool(const std::string& name) const {
    return find_tool(name) != nullptr;
}

std::shared_ptr<Tool> ToolRegistry::find_tool(
    const std::string& name) const {
    std::lock_guard<std::mutex> lock(mutex_);
    for (const auto& tool : tools_) {
        if (tool && tool->spec().name == name) return tool;
    }
    return nullptr;
}

std::vector<std::string> ToolRegistry::tool_names() const {
    std::vector<std::shared_ptr<Tool>> snapshot;
    {
        std::lock_guard<std::mutex> lock(mutex_);
        snapshot = tools_;
    }
    std::vector<std::string> names;
    names.reserve(snapshot.size());
    for (const auto& tool : snapshot) {
        if (tool) names.push_back(tool->spec().name);
    }
    std::sort(names.begin(), names.end());
    return names;
}

std::vector<ToolSpec> ToolRegistry::tool_specs() const {
    std::vector<std::shared_ptr<Tool>> snapshot;
    {
        std::lock_guard<std::mutex> lock(mutex_);
        snapshot = tools_;
    }
    std::vector<ToolSpec> specs;
    specs.reserve(snapshot.size());
    for (const auto& tool : snapshot) {
        if (tool) specs.push_back(tool->spec());
    }
    std::sort(specs.begin(), specs.end(),
              [](const ToolSpec& a, const ToolSpec& b) {
                  return a.name < b.name;
              });
    return specs;
}

std::size_t ToolRegistry::size() const {
    std::lock_guard<std::mutex> lock(mutex_);
    return tools_.size();
}

Json ToolRegistry::tools_json() const {
    Json arr = Json::array();
    for (const auto& spec : tool_specs()) {
        arr.push_back(tool_spec_to_json(spec));
    }
    return arr;
}

Json ToolRegistry::tools_envelope_json() const {
    Json obj = Json::object();
    obj.set("tools", tools_json());
    return obj;
}

ValidationResult ToolRegistry::validate_arguments(
    const std::string& name, const Json& arguments) const {
    ValidationResult result;
    std::shared_ptr<Tool> tool = find_tool(name);
    if (!tool) {
        result.issues.push_back({"$", "unknown tool: " + name});
        return result;
    }
    const ToolSpec spec = tool->spec();
    if (coerce_arguments_) {
        Json copy = arguments;
        result = validate_and_coerce(copy, spec.parameters,
                                     normalize_options(true));
    } else {
        result = validate_json(arguments, spec.parameters, "$",
                               normalize_options(false));
    }
    return result;
}

ToolResult ToolRegistry::call_raw(const std::string& name,
                                  const Json& raw_arguments,
                                  ToolContext& context) {
    std::shared_ptr<Tool> tool = find_tool(name);
    if (!tool) {
        return ToolResult::failure("unknown_tool",
                                   "unknown tool: " + name, false);
    }
    Json candidate = raw_arguments;
    if (raw_arguments.is_string()) {
        Json parsed;
        JsonParseError error;
        if (!parse_json(raw_arguments.as_string(), parsed, error,
                        lenient_json_options())) {
            TraceLogger* trace =
                context.trace != nullptr ? context.trace : default_trace_;
            if (trace != nullptr) {
                Json details = Json::object();
                details.set("error", Json::string(error.to_string()));
                trace->log(TraceEventKind::ToolCallParseError, name,
                           context.call_id, context.step_id, "invalid_json",
                           0, 0, std::move(details));
            }
            ToolResult result = ToolResult::failure(
                "invalid_arguments",
                "arguments are not valid JSON: " + error.to_string(), true);
            result.metadata = Json::object();
            result.metadata.set("parse_error", Json::string(error.to_string()));
            return result;
        }
        candidate = std::move(parsed);
    }
    return call(name, candidate, context);
}

ToolResult ToolRegistry::call(const std::string& name,
                              const Json& arguments,
                              ToolContext& caller_context) {
    // Work on a local copy so default policy/sandbox/trace resolution does not
    // stick to a caller-owned context across later registry changes.
    ToolContext effective = caller_context;
    ToolContext& context = effective;
    std::shared_ptr<Tool> tool = find_tool(name);
    if (!tool) {
        return ToolResult::failure("unknown_tool",
                                   "unknown tool: " + name, false);
    }
    if (context.policy == nullptr) context.policy = default_policy_;
    if (context.sandbox == nullptr) context.sandbox = default_sandbox_;
    if (context.trace == nullptr) context.trace = default_trace_;

    const ToolSpec spec = tool->spec();
    Json normalized = arguments;
    ValidationResult validation;
    if (coerce_arguments_) {
        validation = validate_and_coerce(normalized, spec.parameters,
                                         normalize_options(true));
    } else {
        validation = validate_json(arguments, spec.parameters, "$",
                                   normalize_options(false));
    }
    if (!validation.ok()) {
        if (context.trace != nullptr) {
            Json details = Json::object();
            details.set("issues", validation_issues_json(validation));
            details.set("summary", Json::string(validation.summary()));
            context.trace->log(TraceEventKind::ValidationFailed, name,
                               context.call_id, context.step_id, "invalid",
                               0, 0, std::move(details));
        }
        ToolResult result = ToolResult::failure(
            "invalid_arguments",
            "invalid arguments for tool '" + name + "': " +
                validation.summary(),
            true);
        result.metadata = Json::object();
        result.metadata.set("issues", validation_issues_json(validation));
        return result;
    }

    // Permission policy.
    PolicyRequest policy_request;
    policy_request.tool_name = name;
    policy_request.arguments = normalized;
    policy_request.mutating = spec.mutating;
    policy_request.network = spec.network_access;
    policy_request.shell = spec.shell_access;
    policy_request.requires_confirmation = spec.requires_confirmation;
    PolicyDecision decision = PolicyDecision::allow("no policy configured");
    if (context.policy != nullptr) {
        decision = context.policy->authorize(policy_request, context.confirm);
        if (context.trace != nullptr) {
            context.trace->record_permission(
                name, context.call_id,
                permission_decision_name(decision.decision), decision.reason,
                decision.rule);
        }
        if (!decision.allowed()) {
            const bool confirm_rule =
                decision.rule.find("confirm") != std::string::npos;
            ToolResult result = ToolResult::failure(
                confirm_rule ? "confirmation_denied" : "permission_denied",
                decision.reason, false);
            result.metadata = Json::object();
            result.metadata.set("rule", Json::string(decision.rule));
            result.metadata.set("decision",
                                Json::string(permission_decision_name(
                                    decision.decision)));
            return result;
        }
    } else if (spec.requires_confirmation) {
        const PolicyDecision confirm_decision = PolicyDecision::confirm(
            "tool requires confirmation", "tool.requires_confirmation");
        if (!context.confirm ||
            !context.confirm(policy_request, confirm_decision)) {
            if (context.trace != nullptr) {
                context.trace->record_permission(
                    name, context.call_id, "deny",
                    "confirmation required with no handler",
                    "tool.requires_confirmation");
            }
            return ToolResult::failure(
                "confirmation_denied",
                "tool requires confirmation but none was provided", false);
        }
        if (context.trace != nullptr) {
            context.trace->record_permission(
                name, context.call_id, "allow", "confirmed by host",
                "tool.requires_confirmation");
        }
    }

    if (context.is_cancelled()) {
        return ToolResult::failure("cancelled", "tool call cancelled", false);
    }

    // Sandbox hooks.
    SandboxRequest sandbox_request;
    sandbox_request.tool_name = name;
    sandbox_request.arguments = normalized;
    sandbox_request.read_only = spec.read_only;
    sandbox_request.mutating = spec.mutating;
    sandbox_request.network = spec.network_access;
    sandbox_request.shell = spec.shell_access;
    try {
        tool->describe_sandbox_request(normalized, sandbox_request);
    } catch (const std::exception& e) {
        ToolResult result = ToolResult::failure(
            "execution_error",
            std::string("failed to describe sandbox request: ") + e.what(),
            false);
        return result;
    } catch (...) {
        return ToolResult::failure(
            "execution_error", "failed to describe sandbox request", false);
    }
    sandbox_request.read_only = spec.read_only;
    sandbox_request.mutating = spec.mutating;
    sandbox_request.network = spec.network_access;
    sandbox_request.shell = spec.shell_access;
    if (context.sandbox != nullptr) {
        const SandboxDecision sandbox_decision =
            context.sandbox->check(sandbox_request);
        if (context.trace != nullptr) {
            Json details = Json::object();
            details.set("allowed",
                        Json::boolean(sandbox_decision.allowed));
            details.set("rule", Json::string(sandbox_decision.rule));
            details.set("message", Json::string(sandbox_decision.message));
            context.trace->log(
                TraceEventKind::SandboxDecision, name, context.call_id,
                context.step_id,
                sandbox_decision.allowed ? "allow" : "deny", 0, 0,
                std::move(details));
        }
        if (!sandbox_decision.allowed) {
            ToolResult result = ToolResult::failure(
                "sandbox_denied", sandbox_decision.message, false);
            result.metadata = Json::object();
            result.metadata.set("rule",
                                Json::string(sandbox_decision.rule));
            result.metadata.set("sandbox", Json::string(context.sandbox->name()));
            return result;
        }
    }

    const auto start = std::chrono::steady_clock::now();
    if (context.trace != nullptr) {
        Json details = Json::object();
        if (context.trace->options().redact_arguments) {
            details.set("arguments", Json::string("[redacted]"));
        } else {
            details.set("arguments", normalized);
        }
        context.trace->log(TraceEventKind::InvocationStart, name,
                           context.call_id, context.step_id, "start", 0, 0,
                           std::move(details));
    }

    bool before_called = false;
    if (context.sandbox != nullptr) {
        try {
            context.sandbox->before_invoke(sandbox_request);
            before_called = true;
        } catch (const std::exception& e) {
            return ToolResult::failure(
                "sandbox_denied",
                std::string("sandbox before_invoke failed: ") + e.what(),
                false);
        } catch (...) {
            return ToolResult::failure(
                "sandbox_denied", "sandbox before_invoke failed", false);
        }
    }

    ToolResult result;
    try {
        result = tool->invoke(normalized, context);
    } catch (const std::exception& e) {
        result = ToolResult::failure(
            "execution_error",
            std::string("tool threw exception: ") + e.what(), false);
    } catch (...) {
        result = ToolResult::failure(
            "execution_error", "tool threw an unknown exception", false);
    }
    if (before_called && context.sandbox != nullptr) {
        try {
            context.sandbox->after_invoke(sandbox_request, result.ok);
        } catch (...) {
            // A failing sandbox cleanup hook must not mask the tool result.
        }
    }
    const auto end = std::chrono::steady_clock::now();
    const std::uint64_t duration_ms =
        static_cast<std::uint64_t>(
            std::chrono::duration_cast<std::chrono::milliseconds>(end - start)
                .count());
    if (!result.metadata.is_object()) result.metadata = Json::object();
    result.metadata.set("duration_ms",
                        Json::number(static_cast<double>(duration_ms)));
    result.metadata.set("tool", Json::string(name));
    if (context.trace != nullptr) {
        Json details = Json::object();
        details.set("ok", Json::boolean(result.ok));
        if (!result.ok) {
            details.set("error_code", Json::string(result.error_code));
            details.set("error", Json::string(result.error));
            details.set("retryable", Json::boolean(result.retryable));
        }
        context.trace->log(TraceEventKind::InvocationEnd, name,
                           context.call_id, context.step_id,
                           result.ok ? "ok" : "error", 0, duration_ms,
                           std::move(details));
    }
    return result;
}

}  // namespace tools
}  // namespace reasoning
}  // namespace qwan
