#pragma once

// Multi-step tool planner and executor with dependency ordering, retries,
// argument repair, result-reference substitution, and result injection.

#include "call_codec.hpp"
#include "messages.hpp"
#include "registry.hpp"
#include "trace.hpp"

#include <cstddef>
#include <cstdint>
#include <map>
#include <string>
#include <vector>

namespace qwan {
namespace reasoning {
namespace tools {

enum class StepStatus {
    Pending = 0,
    Running,
    Succeeded,
    Failed,
    Skipped,
    Cancelled,
};

const char* step_status_name(StepStatus status);

struct PlanStep {
    std::string id;
    std::string call_id;
    std::string tool_name;
    Json arguments = Json::object();
    std::vector<std::string> depends_on;
    std::string description;
    bool optional = false;
};

struct Plan {
    std::string goal;
    std::vector<PlanStep> steps;
};

Json plan_to_json(const Plan& plan);
bool plan_from_json(const Json& value, Plan& out,
                    std::string* error = nullptr);

class Planner {
 public:
    explicit Planner(std::size_t max_steps = 256)
        : max_steps_(max_steps) {}

    Plan plan_from_calls(const std::vector<ToolCall>& calls) const;
    bool plan_from_json(const Json& value, Plan& out,
                        std::string* error = nullptr) const;
    bool plan_from_text(const std::string& text, const ToolRegistry& registry,
                        Plan& out, std::string* error = nullptr,
                        const ToolCallParseOptions& options = {}) const;
    Json to_json(const Plan& plan) const { return plan_to_json(plan); }
    std::string describe(const Plan& plan) const;

 private:
    std::size_t max_steps_;
};

struct RetryPolicy {
    // Total attempts including the initial call. 1 disables retries.
    unsigned max_attempts = 2;
    std::uint64_t base_delay_ms = 0;
    std::uint64_t max_delay_ms = 5000;
    double backoff_multiplier = 2.0;
    bool retry_validation_errors = true;
    bool retry_permission_denied = false;
    bool retry_sandbox_denied = false;
    bool sleep_between_retries = true;
};

struct ExecutorOptions {
    RetryPolicy retry;
    bool stop_on_error = false;
    bool inject_results = true;
    bool pretty_tool_calls = false;
    ToolResultInjectionOptions injection;
    std::size_t max_steps = 256;
};

struct StepResult {
    std::string step_id;
    std::string call_id;
    std::string tool_name;
    StepStatus status = StepStatus::Pending;
    unsigned attempts = 0;
    std::uint64_t duration_ms = 0;
    ToolResult result;
    std::string error;
};

struct ExecutionResult {
    bool ok = false;
    bool cancelled = false;
    std::vector<StepResult> steps;
    std::string error;
    Json results = Json::object();  // step id -> successful result content
};

struct TurnResult {
    ToolCallParseResult parse;
    Plan plan;
    ExecutionResult execution;
};

class ToolExecutor {
 public:
    ToolExecutor(ToolRegistry& registry, ExecutorOptions options = {});
    ToolExecutor(ToolRegistry& registry, ToolContext context,
                 ExecutorOptions options = {});

    ToolRegistry& registry() { return registry_; }
    ExecutorOptions& options() { return options_; }
    const ExecutorOptions& options() const { return options_; }
    ToolContext& context() { return context_; }
    const ToolContext& context() const { return context_; }

    ExecutionResult execute(const Plan& plan);
    ExecutionResult execute(const Plan& plan, ToolContext& context,
                            std::vector<Message>* transcript = nullptr);
    ExecutionResult execute_calls(const std::vector<ToolCall>& calls,
                                  std::vector<Message>* transcript = nullptr);
    ExecutionResult execute_calls(const std::vector<ToolCall>& calls,
                                  ToolContext& context,
                                  std::vector<Message>* transcript = nullptr);

    // Parse model text, build a plan, execute it, and (when transcript is
    // non-null) append the assistant call message plus tool result messages.
    TurnResult run_turn(const std::string& model_text,
                        std::vector<Message>* transcript = nullptr,
                        const ToolCallParseOptions& parse_options = {});
    TurnResult run_turn(const std::string& model_text, ToolContext& context,
                        std::vector<Message>* transcript = nullptr,
                        const ToolCallParseOptions& parse_options = {});

 private:
    ExecutionResult execute_impl(const Plan& plan, ToolContext& context,
                                 std::vector<Message>* transcript);

    ToolRegistry& registry_;
    ToolContext context_;
    ExecutorOptions options_;
};

// Resolve {{steps.<id>.<path>}} placeholders in step arguments from prior
// successful step results. Exposed for adapters.
bool resolve_step_references(Json& arguments,
                             const std::map<std::string, Json>& results,
                             std::string* error = nullptr);

}  // namespace tools
}  // namespace reasoning
}  // namespace qwan
