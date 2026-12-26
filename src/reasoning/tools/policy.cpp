#include "policy.hpp"

#include <algorithm>
#include <cctype>
#include <filesystem>
#include <system_error>

namespace qwan {
namespace reasoning {
namespace tools {

namespace {

bool glob_match_impl(const char* pattern, const char* text) {
    while (*pattern != '\0') {
        if (*pattern == '*') {
            while (*pattern == '*') ++pattern;
            if (*pattern == '\0') return true;
            while (*text != '\0') {
                if (glob_match_impl(pattern, text)) return true;
                ++text;
            }
            return glob_match_impl(pattern, text);
        }
        if (*text == '\0') return false;
        if (*pattern != '?' && *pattern != *text) return false;
        ++pattern;
        ++text;
    }
    return *text == '\0';
}

std::string lower_ascii(std::string s) {
    for (char& c : s) {
        c = static_cast<char>(
            std::tolower(static_cast<unsigned char>(c)));
    }
    return s;
}

std::string basename_of(const std::string& command) {
    const std::size_t slash = command.find_last_of("/\\");
    return slash == std::string::npos ? command
                                      : command.substr(slash + 1);
}

bool matches_any(const std::vector<std::string>& patterns,
                 const std::string& text) {
    for (const auto& pattern : patterns) {
        if (tool_pattern_matches(pattern, text)) return true;
    }
    return false;
}

bool path_component_within(const std::filesystem::path& child,
                           const std::filesystem::path& root) {
    auto root_it = root.begin();
    auto child_it = child.begin();
    for (; root_it != root.end(); ++root_it, ++child_it) {
        if (child_it == child.end() || *child_it != *root_it) return false;
    }
    return true;
}

bool normalize_absolute(const std::string& raw, std::filesystem::path& out) {
    if (raw.empty() || raw.find('\0') != std::string::npos) return false;
    std::error_code ec;
    std::filesystem::path p(raw);
    std::filesystem::path abs = std::filesystem::absolute(p, ec);
    if (ec) return false;
    out = abs.lexically_normal();
    return !out.empty();
}

bool hard_denied_path(const std::filesystem::path& p, bool write) {
    static const char* const kProtected[] = {
        "/dev/mem", "/dev/kmem", "/dev/port", "/dev/kmsg",
        "/proc/kcore", "/proc/self/mem", "/proc/self/pagemap",
    };
    const std::string s = p.generic_string();
    for (const char* protected_path : kProtected) {
        if (s == protected_path) return true;
    }
    if (write) {
        static const char* const kWriteDeniedRoots[] = {
            "/dev", "/proc", "/sys", "/boot",
        };
        for (const char* root : kWriteDeniedRoots) {
            if (path_component_within(p, std::filesystem::path(root))) {
                return true;
            }
        }
    }
    return false;
}

// Extract leading command token honoring simple single/double quotes and
// backslash escapes. Returns false when quotes are unterminated or the string
// contains injection-prone metacharacters.
bool scan_command_prefix(const std::string& command,
                         bool allow_metacharacters, std::string& exe,
                         std::string& error) {
    if (command.empty()) {
        error = "empty command";
        return false;
    }
    if (command.find('\0') != std::string::npos) {
        error = "command contains NUL byte";
        return false;
    }
    bool in_single = false;
    bool in_double = false;
    bool escaped = false;
    std::string token;
    bool have_token = false;
    for (std::size_t i = 0; i < command.size(); ++i) {
        const char c = command[i];
        if (c == '\n' || c == '\r') {
            error = "command contains newline";
            return false;
        }
        if (escaped) {
            escaped = false;
            if (!have_token) {
                token.push_back(c);
            }
            continue;
        }
        if (c == '\\' && !in_single) {
            escaped = true;
            continue;
        }
        if (c == '\'' && !in_double) {
            in_single = !in_single;
            if (!have_token) have_token = true;
            continue;
        }
        if (c == '"' && !in_single) {
            in_double = !in_double;
            if (!have_token) have_token = true;
            continue;
        }
        if (!allow_metacharacters && !in_single) {
            const bool dangerous =
                c == ';' || c == '|' || c == '&' || c == '$' || c == '`' ||
                c == '>' || c == '<' || c == '(' || c == ')' || c == '{' ||
                c == '}' || c == '[' || c == ']' || c == '!' || c == '~' ||
                c == '*' || c == '?';
            if (dangerous) {
                error = "shell metacharacter not permitted: ";
                error.push_back(c);
                return false;
            }
        }
        if (!have_token && (c == ' ' || c == '\t')) continue;
        if (!have_token) have_token = true;
        if (in_single || in_double) {
            token.push_back(c);
        } else if (c == ' ' || c == '\t') {
            break;
        } else {
            token.push_back(c);
        }
    }
    if (in_single || in_double) {
        error = "unterminated quote in command";
        return false;
    }
    if (escaped) {
        error = "dangling escape in command";
        return false;
    }
    if (token.empty()) {
        error = "missing command executable";
        return false;
    }
    exe = token;
    return true;
}

}  // namespace

const char* permission_decision_name(PermissionDecision decision) {
    switch (decision) {
        case PermissionDecision::Allow: return "allow";
        case PermissionDecision::Deny: return "deny";
        case PermissionDecision::Confirm: return "confirm";
    }
    return "deny";
}

PolicyDecision PolicyDecision::allow(std::string reason, std::string rule) {
    PolicyDecision d;
    d.decision = PermissionDecision::Allow;
    d.reason = std::move(reason);
    d.rule = std::move(rule);
    return d;
}

PolicyDecision PolicyDecision::deny(std::string reason, std::string rule) {
    PolicyDecision d;
    d.decision = PermissionDecision::Deny;
    d.reason = std::move(reason);
    d.rule = std::move(rule);
    return d;
}

PolicyDecision PolicyDecision::confirm(std::string reason, std::string rule) {
    PolicyDecision d;
    d.decision = PermissionDecision::Confirm;
    d.reason = std::move(reason);
    d.rule = std::move(rule);
    return d;
}

bool tool_pattern_matches(const std::string& pattern,
                          const std::string& text) {
    return glob_match_impl(pattern.c_str(), text.c_str());
}

PermissionPolicy PermissionPolicy::deny_all() {
    PermissionPolicy policy;
    policy.default_tool_decision = PermissionDecision::Deny;
    return policy;
}

PermissionPolicy PermissionPolicy::permissive() {
    PermissionPolicy policy;
    policy.default_tool_decision = PermissionDecision::Allow;
    policy.allow_shell_tools = true;
    policy.allow_network_tools = true;
    policy.network_allowlist_hosts.push_back("*");
    policy.shell_allowed_commands.push_back("*");
    policy.shell_allow_metacharacters = true;
    policy.max_read_bytes = 256ull * 1024ull * 1024ull;
    policy.max_write_bytes = 256ull * 1024ull * 1024ull;
    return policy;
}

void PermissionPolicy::allow_tool(const std::string& pattern) {
    allowed_tools.push_back(pattern);
}

void PermissionPolicy::deny_tool(const std::string& pattern) {
    denied_tools.push_back(pattern);
}

void PermissionPolicy::confirm_tool(const std::string& pattern) {
    confirm_tools.push_back(pattern);
}

void PermissionPolicy::allow_command(const std::string& command) {
    shell_allowed_commands.push_back(command);
}

void PermissionPolicy::deny_command(const std::string& command) {
    shell_denied_commands.push_back(command);
}

void PermissionPolicy::add_path_root(const std::string& root) {
    path_allowlist.push_back(root);
    restrict_paths = true;
}

void PermissionPolicy::add_denied_path(const std::string& root) {
    path_denylist.push_back(root);
}

PolicyDecision PermissionPolicy::evaluate(
    const PolicyRequest& request) const {
    if (request.mutating && !allow_mutating_tools) {
        return PolicyDecision::deny("mutating tools are disabled",
                                    "category.mutating");
    }
    if (request.network && !allow_network_tools) {
        return PolicyDecision::deny("network tools are disabled",
                                    "category.network");
    }
    if (request.shell && !allow_shell_tools) {
        return PolicyDecision::deny("shell tools are disabled",
                                    "category.shell");
    }
    if (matches_any(denied_tools, request.tool_name)) {
        return PolicyDecision::deny("tool denied by policy",
                                    "tool.denied");
    }
    if (request.requires_confirmation) {
        return PolicyDecision::confirm("tool requires confirmation",
                                       "tool.requires_confirmation");
    }
    if (matches_any(confirm_tools, request.tool_name)) {
        return PolicyDecision::confirm("tool requires confirmation",
                                       "tool.confirm");
    }
    if (matches_any(allowed_tools, request.tool_name)) {
        return PolicyDecision::allow("tool allowed by policy", "tool.allow");
    }
    if (default_tool_decision == PermissionDecision::Deny) {
        return PolicyDecision::deny("tool not allowlisted", "tool.default");
    }
    if (default_tool_decision == PermissionDecision::Confirm) {
        return PolicyDecision::confirm("tool requires confirmation",
                                       "tool.default");
    }
    return PolicyDecision::allow("tool allowed by default", "tool.default");
}

PolicyDecision PermissionPolicy::authorize(
    const PolicyRequest& request,
    const ConfirmationCallback& confirm) const {
    PolicyDecision decision = evaluate(request);
    if (decision.needs_confirmation()) {
        if (!confirm) {
            return PolicyDecision::deny(
                "confirmation required but no handler is available: " +
                    decision.reason,
                decision.rule);
        }
        if (!confirm(request, decision)) {
            return PolicyDecision::deny("confirmation declined",
                                        decision.rule);
        }
        return PolicyDecision::allow("confirmed by host", decision.rule);
    }
    return decision;
}

PolicyDecision PermissionPolicy::check_path(const std::string& path,
                                            bool write) const {
    if (write && !allow_file_write) {
        return PolicyDecision::deny("file writes are disabled",
                                    "path.write_disabled");
    }
    if (!write && !allow_file_read) {
        return PolicyDecision::deny("file reads are disabled",
                                    "path.read_disabled");
    }
    std::filesystem::path abs;
    if (!normalize_absolute(path, abs)) {
        return PolicyDecision::deny("invalid or empty path",
                                    "path.invalid");
    }
    if (hard_denied_path(abs, write)) {
        return PolicyDecision::deny("protected system path",
                                    "path.protected");
    }
    for (const auto& denied : path_denylist) {
        std::filesystem::path root;
        if (!normalize_absolute(denied, root)) continue;
        if (path_component_within(abs, root)) {
            return PolicyDecision::deny("path is in denylist",
                                        "path.denylist");
        }
    }
    if (restrict_paths || !path_allowlist.empty()) {
        bool inside = false;
        for (const auto& allowed : path_allowlist) {
            std::filesystem::path root;
            if (!normalize_absolute(allowed, root)) continue;
            if (path_component_within(abs, root)) {
                inside = true;
                break;
            }
        }
        if (!inside) {
            return PolicyDecision::deny("path is outside allowed roots",
                                        "path.allowlist");
        }
    }
    return PolicyDecision::allow(write ? "write path allowed"
                                       : "read path allowed",
                                 "path.allow");
}

PolicyDecision PermissionPolicy::check_shell_argv(
    const std::vector<std::string>& argv) const {
    if (argv.empty()) {
        return PolicyDecision::deny("empty argv", "shell.empty");
    }
    if (argv[0].find('/') != std::string::npos ||
        argv[0].find('\\') != std::string::npos) {
        return PolicyDecision::deny(
            "executable must be a bare command name, not a path",
            "shell.path_executable");
    }
    const std::string exe = basename_of(argv[0]);
    if (exe.empty()) {
        return PolicyDecision::deny("empty executable", "shell.empty");
    }
    for (const auto& arg : argv) {
        if (arg.find('\0') != std::string::npos) {
            return PolicyDecision::deny("argv contains NUL byte",
                                        "shell.nul");
        }
    }
    if (matches_any(shell_denied_commands, exe)) {
        return PolicyDecision::deny("command is denylisted: " + exe,
                                    "shell.denied_command");
    }
    if (!matches_any(shell_allowed_commands, exe)) {
        return PolicyDecision::deny("command is not allowlisted: " + exe,
                                    "shell.allowlist");
    }
    for (const auto& arg : argv) {
        for (const auto& needle : shell_denied_substrings) {
            if (!needle.empty() && arg.find(needle) != std::string::npos) {
                return PolicyDecision::deny(
                    "argument contains denied substring", "shell.denied_arg");
            }
        }
    }
    return PolicyDecision::allow("command allowed", "shell.allow");
}

PolicyDecision PermissionPolicy::check_shell_command(
    const std::string& command) const {
    std::string exe;
    std::string error;
    if (!scan_command_prefix(command, shell_allow_metacharacters, exe,
                             error)) {
        return PolicyDecision::deny(error, "shell.syntax");
    }
    return check_shell_argv({exe});
}

PolicyDecision PermissionPolicy::check_network(const std::string& url,
                                               const std::string& host) const {
    if (!allow_network_tools) {
        return PolicyDecision::deny("network access is disabled",
                                    "network.disabled");
    }
    if (url.find('\0') != std::string::npos ||
        url.find(' ') != std::string::npos ||
        url.find('\n') != std::string::npos ||
        url.find('\r') != std::string::npos) {
        return PolicyDecision::deny("invalid URL characters", "network.url");
    }
    const std::size_t scheme_end = url.find("://");
    if (scheme_end == std::string::npos) {
        return PolicyDecision::deny("URL missing scheme", "network.url");
    }
    const std::string scheme = lower_ascii(url.substr(0, scheme_end));
    if (scheme != "http" && scheme != "https") {
        return PolicyDecision::deny("only http/https URLs are allowed",
                                    "network.scheme");
    }
    std::string parsed_host = host;
    const std::size_t authority_start = scheme_end + 3;
    std::size_t authority_end = url.find_first_of("/?#", authority_start);
    if (authority_end == std::string::npos) authority_end = url.size();
    std::string authority = url.substr(
        authority_start, authority_end - authority_start);
    if (authority.find('@') != std::string::npos) {
        return PolicyDecision::deny("URL userinfo is not allowed",
                                    "network.url");
    }
    if (parsed_host.empty()) {
        if (!authority.empty() && authority[0] == '[') {
            const std::size_t close = authority.find(']');
            if (close == std::string::npos) {
                return PolicyDecision::deny("invalid IPv6 host", "network.url");
            }
            parsed_host = lower_ascii(authority.substr(1, close - 1));
        } else {
            const std::size_t colon = authority.find(':');
            parsed_host = lower_ascii(authority.substr(
                0, colon == std::string::npos ? std::string::npos : colon));
        }
    } else {
        parsed_host = lower_ascii(parsed_host);
    }
    if (parsed_host.empty()) {
        return PolicyDecision::deny("URL missing host", "network.url");
    }
    if (matches_any(network_denylist_hosts, parsed_host)) {
        return PolicyDecision::deny("host denylisted", "network.denylist");
    }
    if (!matches_any(network_allowlist_hosts, parsed_host)) {
        return PolicyDecision::deny("host not allowlisted",
                                    "network.allowlist");
    }
    return PolicyDecision::allow("network request allowed", "network.allow");
}

}  // namespace tools
}  // namespace reasoning
}  // namespace qwan
