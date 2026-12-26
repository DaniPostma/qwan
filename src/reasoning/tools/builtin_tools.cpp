#include "builtin_tools.hpp"

#include "builtin_utils.hpp"

#include <cctype>
#include <cmath>
#include <limits>

namespace qwan {
namespace reasoning {
namespace tools {

namespace detail {

std::string trim_string(const std::string& value) {
    std::size_t begin = 0;
    while (begin < value.size() &&
           std::isspace(static_cast<unsigned char>(value[begin]))) {
        ++begin;
    }
    std::size_t end = value.size();
    while (end > begin &&
           std::isspace(static_cast<unsigned char>(value[end - 1]))) {
        --end;
    }
    return value.substr(begin, end - begin);
}

bool parse_nonnegative_int(const Json& value, std::uint64_t& out) {
    if (!value.is_number()) return false;
    const double n = value.as_number();
    if (!std::isfinite(n) || n < 0.0 || std::floor(n) != n) return false;
    if (n >= std::ldexp(1.0, std::numeric_limits<std::uint64_t>::digits)) {
        return false;
    }
    out = static_cast<std::uint64_t>(n);
    return true;
}

bool parse_bool_argument(const Json& args, const std::string& key,
                         bool fallback) {
    const Json* value = args.find(key);
    if (value == nullptr || !value->is_bool()) return fallback;
    return value->as_bool();
}

bool canonicalize_path(const std::string& raw, std::filesystem::path& out,
                       std::string& error) {
    if (raw.empty()) {
        error = "path is empty";
        return false;
    }
    if (raw.find('\0') != std::string::npos) {
        error = "path contains NUL byte";
        return false;
    }
    std::error_code ec;
    std::filesystem::path abs = std::filesystem::absolute(raw, ec);
    if (ec) {
        error = "failed to resolve absolute path: " + ec.message();
        return false;
    }
    abs = abs.lexically_normal();
    const std::filesystem::file_status st =
        std::filesystem::symlink_status(abs, ec);
    if (!ec && std::filesystem::exists(st)) {
        std::filesystem::path canonical =
            std::filesystem::weakly_canonical(abs, ec);
        if (ec) {
            error = "failed to canonicalize path: " + ec.message();
            return false;
        }
        out = canonical.lexically_normal();
        return true;
    }
    // Target does not exist: canonicalize the deepest existing ancestor,
    // then append the remaining lexical components.
    std::filesystem::path prefix = abs;
    std::vector<std::filesystem::path> tail;
    while (!prefix.has_filename() ||
           !std::filesystem::exists(prefix, ec)) {
        if (prefix.empty() || prefix == prefix.root_path()) break;
        if (prefix.has_filename()) {
            tail.push_back(prefix.filename());
            prefix = prefix.parent_path();
        } else {
            break;
        }
        ec.clear();
    }
    std::filesystem::path base = prefix;
    if (!prefix.empty() && std::filesystem::exists(prefix, ec)) {
        std::filesystem::path canonical =
            std::filesystem::weakly_canonical(prefix, ec);
        if (!ec) base = canonical;
    }
    for (auto it = tail.rbegin(); it != tail.rend(); ++it) {
        if (it->empty() || *it == ".") continue;
        base /= *it;
    }
    out = base.lexically_normal();
    return true;
}

bool path_is_within(const std::filesystem::path& child,
                    const std::filesystem::path& root) {
    auto root_it = root.begin();
    auto child_it = child.begin();
    for (; root_it != root.end(); ++root_it, ++child_it) {
        if (child_it == child.end() || *child_it != *root_it) return false;
    }
    return true;
}

bool check_path_policy(const ToolContext& context,
                       const std::string& tool_name, const std::string& raw,
                       const std::filesystem::path& canonical, bool write,
                       ToolResult& failure) {
    if (context.policy == nullptr) return true;
    PolicyDecision decision = context.policy->check_path(raw, write);
    if (decision.allowed()) {
        decision = context.policy->check_path(canonical.string(), write);
    }
    if (context.trace != nullptr) {
        context.trace->record_permission(
            tool_name, context.call_id,
            permission_decision_name(decision.decision), decision.reason,
            decision.rule);
    }
    if (!decision.allowed()) {
        failure = denied_result(decision);
        return false;
    }
    return true;
}

std::uint64_t effective_read_limit(const ToolContext& context,
                                   std::uint64_t configured_hard) {
    if (context.policy == nullptr) return configured_hard;
    return std::min(configured_hard, context.policy->max_read_bytes);
}

std::uint64_t effective_write_limit(const ToolContext& context,
                                    std::uint64_t configured_hard) {
    if (context.policy == nullptr) return configured_hard;
    return std::min(configured_hard, context.policy->max_write_bytes);
}

ToolResult denied_result(const PolicyDecision& decision) {
    ToolResult failure = ToolResult::failure(
        "permission_denied",
        decision.reason.empty() ? "denied by policy" : decision.reason,
        false);
    failure.metadata = Json::object();
    if (!decision.rule.empty()) {
        failure.metadata.set("rule", Json::string(decision.rule));
    }
    failure.metadata.set("decision",
                         Json::string(permission_decision_name(
                             decision.decision)));
    return failure;
}

}  // namespace detail

bool register_builtin_tools(ToolRegistry& registry,
                            const BuiltinToolsOptions& options,
                            std::string* error) {
    auto register_one = [&](std::shared_ptr<Tool> tool) {
        std::string local_error;
        if (!registry.register_tool(std::move(tool), &local_error)) {
            if (error != nullptr) *error = local_error;
            return false;
        }
        return true;
    };
    if (options.register_file_read) {
        if (!register_one(std::make_shared<FileReadTool>(
                options.file_read))) {
            return false;
        }
    }
    if (options.register_file_write) {
        if (!register_one(std::make_shared<FileWriteTool>(
                options.file_write))) {
            return false;
        }
    }
    if (options.register_file_list) {
        if (!register_one(std::make_shared<FileListTool>(
                options.file_list))) {
            return false;
        }
    }
    if (options.register_shell) {
        if (!register_one(std::make_shared<ShellTool>(options.shell))) {
            return false;
        }
    }
    if (options.register_http_fetch) {
        if (!register_one(std::make_shared<HttpFetchTool>(
                options.http_transport, options.http_fetch))) {
            return false;
        }
    }
    if (options.register_corpus_search) {
        std::shared_ptr<LocalCorpus> corpus = options.corpus;
        if (!corpus) corpus = std::make_shared<LocalCorpus>();
        if (!register_one(std::make_shared<CorpusSearchTool>(
                std::move(corpus), options.corpus_search))) {
            return false;
        }
    }
    return true;
}

}  // namespace tools
}  // namespace reasoning
}  // namespace qwan
