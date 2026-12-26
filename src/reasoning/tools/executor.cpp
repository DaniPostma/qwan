#include "executor.hpp"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <set>
#include <sstream>
#include <thread>

namespace qwan {
namespace reasoning {
namespace tools {

namespace {

std::string join_errors(const std::vector<std::string>& errors) {
    std::ostringstream out;
    for (std::size_t i = 0; i < errors.size(); ++i) {
        if (i != 0) out << "; ";
        out << errors[i];
    }
    return out.str();
}

bool parse_step_object(const Json& item, std::size_t index, PlanStep& out,
                       std::string* error) {
    auto fail = [&](const std::string& message) {
        if (error != nullptr) {
            *error = "step " + std::to_string(index + 1) + ": " + message;
        }
        return false;
    };
    if (!item.is_object()) return fail("step must be an object");
    out = PlanStep();
    if (const Json* id = item.find("id")) {
        if (!id->is_string()) return fail("id must be a string");
        out.id = id->as_string();
    }
    if (const Json* call_id = item.find("call_id")) {
        if (call_id->is_string()) out.call_id = call_id->as_string();
    }
    const Json* tool = item.find("tool");
    if (tool == nullptr) tool = item.find("name");
    if (tool == nullptr) tool = item.find("tool_name");
    if (tool == nullptr || !tool->is_string() ||
        tool->as_string().empty()) {
        return fail("missing string tool/name");
    }
    out.tool_name = tool->as_string();
    if (const Json* desc = item.find("description")) {
        if (desc->is_string()) out.description = desc->as_string();
    }
    if (const Json* optional = item.find("optional")) {
        if (optional->is_bool()) out.optional = optional->as_bool();
    }
    const Json* deps = item.find("depends_on");
    if (deps == nullptr) deps = item.find("deps");
    if (deps != nullptr) {
        if (!deps->is_array()) return fail("depends_on must be an array");
        for (const auto& dep : deps->as_array()) {
            if (!dep.is_string()) {
                return fail("depends_on entries must be strings");
            }
            out.depends_on.push_back(dep.as_string());
        }
    }
    const Json* args = nullptr;
    for (const char* key : {"arguments", "args", "parameters"}) {
        args = item.find(key);
        if (args != nullptr) break;
    }
    if (args == nullptr || args->is_null()) {
        out.arguments = Json::object();
    } else if (args->is_object()) {
        out.arguments = *args;
    } else if (args->is_string()) {
        Json parsed;
        std::string parse_error;
        if (!parse_arguments_text(args->as_string(), parsed, true,
                                  &parse_error)) {
            return fail("invalid JSON arguments: " + parse_error);
        }
        if (!parsed.is_object()) {
            return fail("arguments must decode to an object");
        }
        out.arguments = std::move(parsed);
    } else {
        return fail("arguments must be an object or JSON string");
    }
    return true;
}

bool decode_calls_to_steps(const Json& array, std::vector<PlanStep>& steps,
                           std::string* error) {
    if (!array.is_array()) return false;
    for (const auto& item : array.as_array()) {
        ToolCall call;
        std::string call_error;
        if (!tool_call_from_json(item, call, true, &call_error)) {
            if (error != nullptr) *error = call_error;
            return false;
        }
        PlanStep step;
        step.id = call.id.empty() ? "" : "step_" + call.id;
        step.call_id = call.id;
        step.tool_name = call.name;
        step.arguments = call.arguments;
        steps.push_back(std::move(step));
    }
    return true;
}

bool resolve_path(const Json& root, const std::string& path, Json& out,
                  std::string* error) {
    const Json* current = &root;
    std::size_t i = 0;
    while (i < path.size()) {
        if (path[i] == '.') {
            ++i;
            continue;
        }
        if (path[i] == '[') {
            const std::size_t close = path.find(']', i + 1);
            if (close == std::string::npos) {
                if (error != nullptr) *error = "malformed array index in reference";
                return false;
            }
            const std::string digits = path.substr(i + 1, close - i - 1);
            if (digits.empty()) {
                if (error != nullptr) *error = "empty array index in reference";
                return false;
            }
            std::size_t index = 0;
            for (char c : digits) {
                if (c < '0' || c > '9') {
                    if (error != nullptr) *error = "invalid array index in reference";
                    return false;
                }
                index = index * 10 + static_cast<std::size_t>(c - '0');
            }
            if (!current->is_array() ||
                index >= current->as_array().size()) {
                if (error != nullptr) *error = "array index out of range in reference";
                return false;
            }
            current = &current->as_array()[index];
            i = close + 1;
            continue;
        }
        const std::size_t start = i;
        while (i < path.size() && path[i] != '.' && path[i] != '[') ++i;
        const std::string key = path.substr(start, i - start);
        if (!current->is_object()) {
            if (error != nullptr) {
                *error = "cannot resolve field '" + key + "' on non-object";
            }
            return false;
        }
        const Json* next = current->find(key);
        if (next == nullptr) {
            if (error != nullptr) {
                *error = "missing field '" + key + "' in referenced result";
            }
            return false;
        }
        current = next;
    }
    out = *current;
    return true;
}

bool resolve_value(Json& value, const std::map<std::string, Json>& results,
                   std::string* error) {
    if (value.is_object()) {
        for (auto& member : value.as_object()) {
            if (!resolve_value(member.second, results, error)) return false;
        }
        return true;
    }
    if (value.is_array()) {
        for (auto& item : value.as_array()) {
            if (!resolve_value(item, results, error)) return false;
        }
        return true;
    }
    if (!value.is_string()) return true;
    const std::string original = value.as_string();
    if (original.find("{{") == std::string::npos) return true;

    std::string out;
    std::size_t pos = 0;
    bool changed = false;
    while (pos < original.size()) {
        const std::size_t open = original.find("{{", pos);
        if (open == std::string::npos) {
            out.append(original, pos, std::string::npos);
            break;
        }
        const std::size_t close = original.find("}}", open + 2);
        if (close == std::string::npos) {
            out.append(original, pos, std::string::npos);
            break;
        }
        const std::string inner =
            original.substr(open + 2, close - open - 2);
        if (inner.compare(0, 6, "steps.") != 0) {
            out.append(original, pos, close + 2 - pos);
            pos = close + 2;
            continue;
        }
        const std::string ref = inner.substr(6);
        const std::string* matched = nullptr;
        for (const auto& kv : results) {
            if (ref.compare(0, kv.first.size(), kv.first) == 0 &&
                (ref.size() == kv.first.size() ||
                 ref[kv.first.size()] == '.' ||
                 ref[kv.first.size()] == '[')) {
                if (matched == nullptr || kv.first.size() > matched->size()) {
                    matched = &kv.first;
                }
            }
        }
        if (matched == nullptr) {
            if (error != nullptr) {
                *error = "unresolved step reference: {{" + inner + "}}";
            }
            return false;
        }
        const Json* referenced = nullptr;
        for (const auto& kv : results) {
            if (kv.first == *matched) {
                referenced = &kv.second;
                break;
            }
        }
        if (referenced == nullptr) {
            if (error != nullptr) {
                *error = "unresolved step reference: {{" + inner + "}}";
            }
            return false;
        }
        std::string path = ref.substr(matched->size());
        if (!path.empty() && path[0] == '.') path.erase(0, 1);
        Json resolved;
        if (!resolve_path(*referenced, path, resolved, error)) return false;
        if (open == 0 && close + 2 == original.size()) {
            value = resolved;
            return true;
        }
        out.append(original, pos, open - pos);
        if (resolved.is_string()) {
            out += resolved.as_string();
        } else {
            out += resolved.dump();
        }
        changed = true;
        pos = close + 2;
    }
    if (changed) value = Json::string(out);
    return true;
}

std::uint64_t retry_delay_ms(const RetryPolicy& policy, unsigned attempt) {
    if (policy.base_delay_ms == 0) return 0;
    double multiplier = policy.backoff_multiplier > 0.0
                            ? policy.backoff_multiplier
                            : 1.0;
    const double factor =
        std::pow(multiplier, static_cast<double>(attempt > 1 ? attempt - 1 : 0));
    double delay = static_cast<double>(policy.base_delay_ms) * factor;
    if (!std::isfinite(delay) || delay < 0.0) delay = 0.0;
    if (policy.max_delay_ms > 0 &&
        delay > static_cast<double>(policy.max_delay_ms)) {
        delay = static_cast<double>(policy.max_delay_ms);
    }
    return static_cast<std::uint64_t>(delay);
}

}  // namespace

const char* step_status_name(StepStatus status) {
    switch (status) {
        case StepStatus::Pending: return "pending";
        case StepStatus::Running: return "running";
        case StepStatus::Succeeded: return "succeeded";
        case StepStatus::Failed: return "failed";
        case StepStatus::Skipped: return "skipped";
        case StepStatus::Cancelled: return "cancelled";
    }
    return "unknown";
}

Json plan_to_json(const Plan& plan) {
    Json obj = Json::object();
    if (!plan.goal.empty()) obj.set("goal", Json::string(plan.goal));
    Json steps = Json::array();
    for (const auto& step : plan.steps) {
        Json item = Json::object();
        item.set("id", Json::string(step.id));
        if (!step.call_id.empty()) {
            item.set("call_id", Json::string(step.call_id));
        }
        item.set("tool", Json::string(step.tool_name));
        item.set("arguments", step.arguments);
        if (!step.depends_on.empty()) {
            Json deps = Json::array();
            for (const auto& dep : step.depends_on) {
                deps.push_back(Json::string(dep));
            }
            item.set("depends_on", std::move(deps));
        }
        if (step.optional) item.set("optional", Json::boolean(true));
        if (!step.description.empty()) {
            item.set("description", Json::string(step.description));
        }
        steps.push_back(std::move(item));
    }
    obj.set("steps", std::move(steps));
    return obj;
}

bool plan_from_json(const Json& value, Plan& out, std::string* error) {
    out = Plan();
    std::vector<PlanStep> steps;
    if (value.is_array()) {
        for (std::size_t i = 0; i < value.as_array().size(); ++i) {
            PlanStep step;
            if (!parse_step_object(value.as_array()[i], i, step, error)) {
                return false;
            }
            steps.push_back(std::move(step));
        }
    } else if (value.is_object()) {
        if (const Json* goal = value.find("goal")) {
            if (goal->is_string()) out.goal = goal->as_string();
        }
        const Json* steps_value = value.find("steps");
        if (steps_value != nullptr) {
            if (!steps_value->is_array()) {
                if (error != nullptr) *error = "steps must be an array";
                return false;
            }
            for (std::size_t i = 0; i < steps_value->as_array().size(); ++i) {
                PlanStep step;
                if (!parse_step_object(steps_value->as_array()[i], i, step,
                                       error)) {
                    return false;
                }
                steps.push_back(std::move(step));
            }
        } else if (value.find("tool_calls") != nullptr ||
                   value.find("calls") != nullptr) {
            const Json* calls = value.find("tool_calls");
            if (calls == nullptr) calls = value.find("calls");
            if (!decode_calls_to_steps(*calls, steps, error)) {
                return false;
            }
        } else if (value.find("name") != nullptr ||
                   value.find("tool") != nullptr) {
            PlanStep step;
            if (!parse_step_object(value, 0, step, error)) return false;
            steps.push_back(std::move(step));
        } else {
            if (error != nullptr) {
                *error = "plan object must contain steps or tool_calls";
            }
            return false;
        }
    } else {
        if (error != nullptr) *error = "plan must be an object or array";
        return false;
    }
    std::set<std::string> ids;
    for (std::size_t i = 0; i < steps.size(); ++i) {
        if (steps[i].id.empty()) {
            steps[i].id = "step_" + std::to_string(i + 1);
        }
        if (!ids.insert(steps[i].id).second) {
            if (error != nullptr) {
                *error = "duplicate step id: " + steps[i].id;
            }
            return false;
        }
    }
    for (auto& step : steps) {
        if (step.call_id.empty()) step.call_id = "call_" + step.id;
    }
    out.steps = std::move(steps);
    return true;
}

Plan Planner::plan_from_calls(const std::vector<ToolCall>& calls) const {
    Plan plan;
    const std::size_t limit =
        calls.size() > max_steps_ ? max_steps_ : calls.size();
    std::set<std::string> used_call_ids;
    for (std::size_t i = 0; i < limit; ++i) {
        PlanStep step;
        step.id = "step_" + std::to_string(i + 1);
        step.call_id = calls[i].id;
        if (step.call_id.empty()) {
            step.call_id = "call_" + std::to_string(i + 1);
        }
        while (!used_call_ids.insert(step.call_id).second) {
            step.call_id += "_" + std::to_string(i + 1);
        }
        step.tool_name = calls[i].name;
        step.arguments = calls[i].arguments.is_null()
                             ? Json::object()
                             : calls[i].arguments;
        plan.steps.push_back(std::move(step));
    }
    return plan;
}

bool Planner::plan_from_json(const Json& value, Plan& out,
                             std::string* error) const {
    if (!plan_from_json(value, out, error)) return false;
    if (out.steps.size() > max_steps_) {
        if (error != nullptr) {
            *error = "plan exceeds max_steps (" + std::to_string(max_steps_) +
                     ")";
        }
        return false;
    }
    return true;
}

bool Planner::plan_from_text(const std::string& text,
                             const ToolRegistry& registry, Plan& out,
                             std::string* error,
                             const ToolCallParseOptions& options) const {
    ToolCallParseResult parsed = parse_tool_calls(text, &registry, options);
    if (!parsed.ok) {
        if (error != nullptr) *error = join_errors(parsed.errors);
        return false;
    }
    out = plan_from_calls(parsed.calls);
    if (out.steps.size() > max_steps_) {
        if (error != nullptr) {
            *error = "plan exceeds max_steps (" + std::to_string(max_steps_) +
                     ")";
        }
        return false;
    }
    return true;
}

std::string Planner::describe(const Plan& plan) const {
    std::ostringstream out;
    if (!plan.goal.empty()) out << "goal: " << plan.goal << "\n";
    for (std::size_t i = 0; i < plan.steps.size(); ++i) {
        const auto& step = plan.steps[i];
        out << (i + 1) << ". " << step.id << " -> " << step.tool_name
            << " " << step.arguments.dump();
        if (!step.depends_on.empty()) {
            out << " (after ";
            for (std::size_t j = 0; j < step.depends_on.size(); ++j) {
                if (j != 0) out << ", ";
                out << step.depends_on[j];
            }
            out << ")";
        }
        if (step.optional) out << " [optional]";
        if (!step.description.empty()) out << " — " << step.description;
        out << "\n";
    }
    return out.str();
}

bool resolve_step_references(Json& arguments,
                             const std::map<std::string, Json>& results,
                             std::string* error) {
    return resolve_value(arguments, results, error);
}

ToolExecutor::ToolExecutor(ToolRegistry& registry, ExecutorOptions options)
    : registry_(registry), options_(std::move(options)) {}

ToolExecutor::ToolExecutor(ToolRegistry& registry, ToolContext context,
                           ExecutorOptions options)
    : registry_(registry), context_(std::move(context)),
      options_(std::move(options)) {}

ExecutionResult ToolExecutor::execute(const Plan& plan) {
    return execute_impl(plan, context_, nullptr);
}

ExecutionResult ToolExecutor::execute(const Plan& plan, ToolContext& context,
                                      std::vector<Message>* transcript) {
    return execute_impl(plan, context, transcript);
}

ExecutionResult ToolExecutor::execute_calls(
    const std::vector<ToolCall>& calls, std::vector<Message>* transcript) {
    Planner planner(options_.max_steps);
    Plan plan = planner.plan_from_calls(calls);
    return execute_impl(plan, context_, transcript);
}

ExecutionResult ToolExecutor::execute_calls(
    const std::vector<ToolCall>& calls, ToolContext& context,
    std::vector<Message>* transcript) {
    Planner planner(options_.max_steps);
    Plan plan = planner.plan_from_calls(calls);
    return execute_impl(plan, context, transcript);
}

TurnResult ToolExecutor::run_turn(const std::string& model_text,
                                  std::vector<Message>* transcript,
                                  const ToolCallParseOptions& parse_options) {
    return run_turn(model_text, context_, transcript, parse_options);
}

TurnResult ToolExecutor::run_turn(const std::string& model_text,
                                  ToolContext& context,
                                  std::vector<Message>* transcript,
                                  const ToolCallParseOptions& parse_options) {
    TurnResult turn;
    turn.parse = parse_tool_calls(model_text, &registry_, parse_options);
    TraceLogger* trace = context.trace;
    if (trace != nullptr) {
        if (!turn.parse.ok) {
            Json details = Json::object();
            Json errs = Json::array();
            for (const auto& err : turn.parse.errors) {
                errs.push_back(Json::string(err));
            }
            details.set("errors", std::move(errs));
            trace->log(TraceEventKind::ToolCallParseError, "", "", "",
                       "parse_error", 0, 0, std::move(details));
        }
        if (!turn.parse.calls.empty()) {
            Json details = Json::object();
            details.set("count",
                        Json::number(static_cast<double>(
                            turn.parse.calls.size())));
            details.set("repaired", Json::boolean(turn.parse.repaired));
            trace->log(TraceEventKind::ToolCallParsed, "", "", "", "ok", 0, 0,
                       std::move(details));
        }
    }
    if (turn.parse.calls.empty()) {
        if (transcript != nullptr) {
            transcript->push_back(
                make_assistant_tool_call_message({}, model_text));
        }
        turn.execution.ok = false;
        turn.execution.error =
            turn.parse.errors.empty()
                ? std::string("no tool calls found in model output")
                : join_errors(turn.parse.errors);
        return turn;
    }
    Planner planner(options_.max_steps);
    turn.plan = planner.plan_from_calls(turn.parse.calls);
    if (transcript != nullptr) {
        transcript->push_back(make_assistant_tool_call_message(
            turn.parse.calls, model_text));
    }
    turn.execution = execute_impl(turn.plan, context, transcript);
    return turn;
}

ExecutionResult ToolExecutor::execute_impl(
    const Plan& plan, ToolContext& context,
    std::vector<Message>* transcript) {
    const auto plan_start = std::chrono::steady_clock::now();
    TraceLogger* trace = context.trace;
    ExecutionResult execution;
    execution.results = Json::object();
    const std::size_t n = plan.steps.size();
    execution.steps.resize(n);
    bool all_ok = true;

    auto plan_elapsed_ms = [&]() -> std::uint64_t {
        return static_cast<std::uint64_t>(
            std::chrono::duration_cast<std::chrono::milliseconds>(
                std::chrono::steady_clock::now() - plan_start)
                .count());
    };

    if (n > options_.max_steps) {
        execution.ok = false;
        execution.error =
            "plan has " + std::to_string(n) + " steps, exceeding max_steps " +
            std::to_string(options_.max_steps);
        if (trace != nullptr) {
            trace->log(TraceEventKind::Error, "", "", "", "plan_too_large", 0,
                       0, Json::object());
        }
        return execution;
    }

    // Initialize outputs and validate plan structure (ids, deps, cycles).
    std::map<std::string, std::size_t> id_to_index;
    for (std::size_t i = 0; i < n; ++i) {
        execution.steps[i].step_id = plan.steps[i].id;
        execution.steps[i].call_id = plan.steps[i].call_id;
        execution.steps[i].tool_name = plan.steps[i].tool_name;
        execution.steps[i].status = StepStatus::Pending;
        if (plan.steps[i].id.empty()) {
            execution.ok = false;
            execution.error = "plan step missing id at index " +
                              std::to_string(i);
            return execution;
        }
        if (!id_to_index.emplace(plan.steps[i].id, i).second) {
            execution.ok = false;
            execution.error = "duplicate step id: " + plan.steps[i].id;
            return execution;
        }
        if (plan.steps[i].tool_name.empty()) {
            execution.ok = false;
            execution.error =
                "step " + plan.steps[i].id + " missing tool name";
            return execution;
        }
    }
    for (std::size_t i = 0; i < n; ++i) {
        for (const auto& dep : plan.steps[i].depends_on) {
            if (id_to_index.find(dep) == id_to_index.end()) {
                execution.ok = false;
                execution.error = "step " + plan.steps[i].id +
                                  " depends on unknown step: " + dep;
                return execution;
            }
            if (dep == plan.steps[i].id) {
                execution.ok = false;
                execution.error =
                    "step " + plan.steps[i].id + " depends on itself";
                return execution;
            }
        }
    }
    // Cycle detection (Kahn).
    {
        std::map<std::string, std::size_t> indegree;
        for (const auto& step : plan.steps) indegree[step.id] = 0;
        for (const auto& step : plan.steps) {
            for (const auto& dep : step.depends_on) ++indegree[step.id];
        }
        std::vector<std::string> ready;
        for (const auto& kv : indegree) {
            if (kv.second == 0) ready.push_back(kv.first);
        }
        std::size_t visited = 0;
        while (!ready.empty()) {
            const std::string id = ready.back();
            ready.pop_back();
            ++visited;
            for (const auto& step : plan.steps) {
                std::size_t occurrences = 0;
                for (const auto& dep : step.depends_on) {
                    if (dep == id) ++occurrences;
                }
                if (occurrences > 0 &&
                    indegree[step.id] <= occurrences) {
                    indegree[step.id] = 0;
                    ready.push_back(step.id);
                } else if (occurrences > 0) {
                    indegree[step.id] -= occurrences;
                }
            }
        }
        if (visited != n) {
            execution.ok = false;
            execution.error = "plan contains a dependency cycle";
            return execution;
        }
    }

    if (trace != nullptr) {
        Json details = Json::object();
        details.set("goal", Json::string(plan.goal));
        details.set("step_count", Json::number(static_cast<double>(n)));
        trace->log(TraceEventKind::PlanStart, "", "", "", "start", 0, 0,
                   std::move(details));
    }

    std::map<std::string, Json> successful_results;
    bool stop_requested = false;
    bool cancelled = false;
    std::string first_error;

    auto inject_failure = [&](const std::string& call_id,
                              const std::string& tool_name,
                              const ToolResult& result) {
        if (transcript == nullptr || !options_.inject_results) return;
        inject_tool_result(*transcript, call_id, tool_name, result,
                           options_.injection);
    };

    auto mark_skipped = [&](std::size_t index, const std::string& code,
                            const std::string& reason) {
        auto& sr = execution.steps[index];
        if (sr.status != StepStatus::Pending) return;
        sr.status = StepStatus::Skipped;
        sr.error = reason;
        sr.result = ToolResult::failure(code, reason, false);
        if (sr.call_id.empty()) sr.call_id = "call_" + plan.steps[index].id;
        if (transcript != nullptr && options_.inject_results) {
            inject_tool_result(*transcript, sr.call_id,
                               plan.steps[index].tool_name, sr.result,
                               options_.injection);
            if (trace != nullptr) {
                trace->log(TraceEventKind::ResultInjected,
                           plan.steps[index].tool_name, sr.call_id,
                           plan.steps[index].id, "error", 0, 0,
                           Json::object());
            }
        }
        if (trace != nullptr) {
            Json details = Json::object();
            details.set("reason", Json::string(reason));
            details.set("code", Json::string(code));
            trace->log(TraceEventKind::StepSkipped,
                       plan.steps[index].tool_name, sr.call_id,
                       plan.steps[index].id, "skipped", 0, 0,
                       std::move(details));
        }
        if (!plan.steps[index].optional) {
            all_ok = false;
            if (first_error.empty()) {
                first_error = "step " + plan.steps[index].id + " skipped: " +
                              reason;
            }
        }
    };

    std::size_t terminal_count = 0;
    while (terminal_count < n) {
        if (context.is_cancelled()) {
            cancelled = true;
            execution.cancelled = true;
            all_ok = false;
            break;
        }
        bool progressed = false;
        for (std::size_t i = 0; i < n; ++i) {
            if (execution.steps[i].status != StepStatus::Pending) continue;
            const PlanStep& step = plan.steps[i];
            bool deps_done = true;
            bool dep_failed = false;
            std::string failed_dep;
            for (const auto& dep : step.depends_on) {
                const std::size_t j = id_to_index[dep];
                const StepStatus st = execution.steps[j].status;
                if (st == StepStatus::Failed || st == StepStatus::Skipped ||
                    st == StepStatus::Cancelled) {
                    dep_failed = true;
                    failed_dep = dep;
                    break;
                }
                if (st != StepStatus::Succeeded) {
                    deps_done = false;
                    break;
                }
            }
            if (dep_failed) {
                mark_skipped(i, "dependency_failed",
                             "dependency failed: " + failed_dep);
                progressed = true;
                ++terminal_count;
                continue;
            }
            if (!deps_done) continue;

            // Execute this step.
            auto& sr = execution.steps[i];
            sr.status = StepStatus::Running;
            const std::string call_id =
                step.call_id.empty() ? ("call_" + step.id) : step.call_id;
            sr.call_id = call_id;
            Json working_args = step.arguments;
            std::string ref_error;
            const auto step_start = std::chrono::steady_clock::now();
            ToolResult last;
            unsigned attempts = 0;

            if (!resolve_step_references(working_args, successful_results,
                                         &ref_error)) {
                last = ToolResult::failure("unresolved_reference", ref_error,
                                           false);
            } else {
                const unsigned max_attempts =
                    options_.retry.max_attempts == 0
                        ? 1u
                        : options_.retry.max_attempts;
                for (unsigned attempt = 1; attempt <= max_attempts;
                     ++attempt) {
                    if (context.is_cancelled()) {
                        last = ToolResult::failure(
                            "cancelled", "tool call cancelled", false);
                        attempts = attempt;
                        break;
                    }
                    attempts = attempt;
                    context.call_id = call_id;
                    context.step_id = step.id;
                    last = registry_.call(step.tool_name, working_args,
                                          context);
                    if (last.ok) break;
                    if (attempt >= max_attempts) break;

                    bool can_retry = false;
                    std::uint64_t delay = 0;
                    if (last.error_code == "invalid_arguments") {
                        if (!options_.retry.retry_validation_errors) break;
                        std::shared_ptr<Tool> tool =
                            registry_.find_tool(step.tool_name);
                        if (!tool) break;
                        ToolCall temp;
                        temp.id = call_id;
                        temp.name = step.tool_name;
                        temp.arguments = working_args;
                        ValidationResult validation;
                        const Json before = working_args;
                        const bool repaired = repair_tool_call_arguments(
                            temp, tool->spec().parameters, &validation);
                        if (temp.arguments == before) break;
                        working_args = temp.arguments;
                        can_retry = true;
                        if (trace != nullptr) {
                            Json details = Json::object();
                            details.set("repaired", Json::boolean(repaired));
                            details.set("validation",
                                        Json::string(validation.summary()));
                            trace->log(TraceEventKind::ArgumentRepair,
                                       step.tool_name, call_id, step.id,
                                       repaired ? "ok" : "partial", attempt,
                                       0, std::move(details));
                        }
                    } else if (last.error_code == "permission_denied") {
                        can_retry =
                            options_.retry.retry_permission_denied;
                    } else if (last.error_code == "sandbox_denied") {
                        can_retry =
                            options_.retry.retry_sandbox_denied;
                    } else if (last.error_code == "confirmation_denied" ||
                               last.error_code == "cancelled" ||
                               last.error_code == "unknown_tool") {
                        can_retry = false;
                    } else {
                        can_retry = last.retryable;
                    }
                    if (!can_retry) break;
                    delay = retry_delay_ms(options_.retry, attempt);
                    if (trace != nullptr) {
                        Json details = Json::object();
                        details.set("next_attempt",
                                    Json::number(
                                        static_cast<double>(attempt + 1)));
                        details.set(
                            "delay_ms",
                            Json::number(static_cast<double>(delay)));
                        details.set("error_code",
                                    Json::string(last.error_code));
                        trace->log(TraceEventKind::RetryScheduled,
                                   step.tool_name, call_id, step.id,
                                   "retry", attempt, 0, std::move(details));
                    }
                    if (delay > 0 &&
                        options_.retry.sleep_between_retries) {
                        std::this_thread::sleep_for(
                            std::chrono::milliseconds(delay));
                    }
                }
            }

            const auto step_end = std::chrono::steady_clock::now();
            const std::uint64_t step_ms = static_cast<std::uint64_t>(
                std::chrono::duration_cast<std::chrono::milliseconds>(
                    step_end - step_start)
                    .count());
            sr.attempts = attempts;
            sr.duration_ms = step_ms;
            sr.result = last;
            if (last.ok) {
                sr.status = StepStatus::Succeeded;
                sr.error.clear();
                successful_results[step.id] = last.content;
                execution.results.set(step.id, last.content);
            } else {
                sr.status = last.error_code == "cancelled"
                                ? StepStatus::Cancelled
                                : StepStatus::Failed;
                sr.error = last.error;
                if (last.error_code == "cancelled") {
                    cancelled = true;
                    execution.cancelled = true;
                }
                if (!step.optional) {
                    all_ok = false;
                    if (first_error.empty()) {
                        first_error = "step " + step.id + " (" +
                                      step.tool_name + ") failed: " +
                                      last.error;
                    }
                }
            }
            if (transcript != nullptr && options_.inject_results) {
                inject_tool_result(*transcript, call_id, step.tool_name,
                                   last, options_.injection);
                if (trace != nullptr) {
                    trace->log(TraceEventKind::ResultInjected,
                               step.tool_name, call_id, step.id,
                               last.ok ? "ok" : "error", attempts, 0,
                               Json::object());
                }
            }
            ++terminal_count;
            progressed = true;

            if (!last.ok && !step.optional &&
                options_.stop_on_error) {
                stop_requested = true;
                break;
            }
            if (last.error_code == "cancelled") {
                cancelled = true;
                execution.cancelled = true;
                break;
            }
        }
        if (cancelled) break;
        if (stop_requested) {
            for (std::size_t i = 0; i < n; ++i) {
                if (execution.steps[i].status == StepStatus::Pending) {
                    mark_skipped(i, "step_skipped",
                                 "execution stopped after earlier failure");
                    ++terminal_count;
                }
            }
            break;
        }
        if (!progressed) {
            // Should be impossible after cycle validation; guard anyway.
            for (std::size_t i = 0; i < n; ++i) {
                if (execution.steps[i].status == StepStatus::Pending) {
                    mark_skipped(i, "dependency_failed",
                                 "dependencies could not be resolved");
                    ++terminal_count;
                }
            }
            break;
        }
    }

    if (cancelled) {
        for (std::size_t i = 0; i < n; ++i) {
            auto& sr = execution.steps[i];
            if (sr.status != StepStatus::Pending) continue;
            sr.status = StepStatus::Cancelled;
            sr.error = "execution cancelled";
            sr.result = ToolResult::failure("cancelled",
                                            "execution cancelled", false);
            if (sr.call_id.empty()) sr.call_id = "call_" + plan.steps[i].id;
            if (transcript != nullptr && options_.inject_results) {
                inject_tool_result(*transcript, sr.call_id,
                                   plan.steps[i].tool_name, sr.result,
                                   options_.injection);
            }
            if (!plan.steps[i].optional) all_ok = false;
        }
        if (first_error.empty()) first_error = "execution cancelled";
    }

    std::size_t succeeded = 0;
    std::size_t failed = 0;
    std::size_t skipped = 0;
    for (const auto& sr : execution.steps) {
        if (sr.status == StepStatus::Succeeded) ++succeeded;
        else if (sr.status == StepStatus::Failed) ++failed;
        else if (sr.status == StepStatus::Skipped ||
                 sr.status == StepStatus::Cancelled) {
            ++skipped;
        }
    }
    execution.ok = all_ok;
    execution.cancelled = execution.cancelled || cancelled;
    execution.error = execution.ok ? std::string() : first_error;
    if (trace != nullptr) {
        Json details = Json::object();
        details.set("goal", Json::string(plan.goal));
        details.set("ok", Json::boolean(execution.ok));
        details.set("succeeded", Json::number(static_cast<double>(succeeded)));
        details.set("failed", Json::number(static_cast<double>(failed)));
        details.set("skipped", Json::number(static_cast<double>(skipped)));
        details.set("cancelled", Json::boolean(execution.cancelled));
        if (!execution.error.empty()) {
            details.set("error", Json::string(execution.error));
        }
        trace->log(TraceEventKind::PlanEnd, "", "", "",
                   execution.ok ? "ok" : "error", 0, plan_elapsed_ms(),
                   std::move(details));
    }
    return execution;
}

}  // namespace tools
}  // namespace reasoning
}  // namespace qwan
