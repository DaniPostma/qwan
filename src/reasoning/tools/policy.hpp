#pragma once

// Permissions and safety policy for QWAN reasoning tool execution.

#include "json.hpp"

#include <cstdint>
#include <functional>
#include <string>
#include <vector>

namespace qwan {
namespace reasoning {
namespace tools {

enum class PermissionDecision { Allow = 0, Deny, Confirm };

const char* permission_decision_name(PermissionDecision decision);

struct PolicyDecision {
    PermissionDecision decision = PermissionDecision::Deny;
    std::string reason;
    std::string rule;

    bool allowed() const noexcept {
        return decision == PermissionDecision::Allow;
    }
    bool denied() const noexcept {
        return decision == PermissionDecision::Deny;
    }
    bool needs_confirmation() const noexcept {
        return decision == PermissionDecision::Confirm;
    }

    static PolicyDecision allow(std::string reason = "allowed",
                                std::string rule = "");
    static PolicyDecision deny(std::string reason, std::string rule = "");
    static PolicyDecision confirm(std::string reason,
                                  std::string rule = "");
};

struct PolicyRequest {
    std::string tool_name;
    Json arguments;
    bool mutating = false;
    bool network = false;
    bool shell = false;
    bool requires_confirmation = false;
};

// Returns true when a Confirm decision is approved by the host.
using ConfirmationCallback =
    std::function<bool(const PolicyRequest&, const PolicyDecision&)>;

// Pattern support: "*" matches any run of characters, "?" matches one
// character. All other characters are literal.
bool tool_pattern_matches(const std::string& pattern,
                          const std::string& text);

class PermissionPolicy {
 public:
    // Tool allow/deny/confirm rules are evaluated in order: deny, confirm,
    // allow, then default_tool_decision. Patterns may use '*' and '?'.
    PermissionDecision default_tool_decision = PermissionDecision::Deny;
    std::vector<std::string> allowed_tools;
    std::vector<std::string> denied_tools;
    std::vector<std::string> confirm_tools;

    // Category gates (applied before tool name rules).
    bool allow_mutating_tools = true;
    bool allow_network_tools = false;
    bool allow_shell_tools = true;

    // Filesystem safety.
    bool restrict_paths = false;
    std::vector<std::string> path_allowlist;
    std::vector<std::string> path_denylist;
    bool allow_file_read = true;
    bool allow_file_write = true;
    std::uint64_t max_read_bytes = 16ull * 1024ull * 1024ull;
    std::uint64_t max_write_bytes = 16ull * 1024ull * 1024ull;
    std::size_t max_directory_entries = 10000;

    // Shell safety. An empty shell_allowed_commands list denies all command
    // execution unless it contains "*".
    std::vector<std::string> shell_allowed_commands;
    std::vector<std::string> shell_denied_commands;
    std::vector<std::string> shell_denied_substrings;
    bool shell_allow_metacharacters = false;

    // Network safety.
    std::vector<std::string> network_allowlist_hosts;
    std::vector<std::string> network_denylist_hosts;

    // Convenience constructors.
    static PermissionPolicy deny_all();
    static PermissionPolicy permissive();

    void allow_tool(const std::string& pattern);
    void deny_tool(const std::string& pattern);
    void confirm_tool(const std::string& pattern);
    void allow_command(const std::string& command);
    void deny_command(const std::string& command);
    void add_path_root(const std::string& root);
    void add_denied_path(const std::string& root);

    PolicyDecision evaluate(const PolicyRequest& request) const;
    // Resolves Confirm via callback; without a callback Confirm becomes Deny.
    PolicyDecision authorize(const PolicyRequest& request,
                             const ConfirmationCallback& confirm = {}) const;

    PolicyDecision check_path(const std::string& path, bool write) const;
    PolicyDecision check_shell_argv(
        const std::vector<std::string>& argv) const;
    // Conservative check for a shell command string: rejects unquoted shell
    // metacharacters unless shell_allow_metacharacters is true, then checks
    // the executable token against the command allow/deny lists.
    PolicyDecision check_shell_command(const std::string& command) const;
    PolicyDecision check_network(const std::string& url,
                                 const std::string& host) const;

    // Escapes/limits used by built-in tools.
    std::uint64_t read_limit() const { return max_read_bytes; }
    std::uint64_t write_limit() const { return max_write_bytes; }
};

}  // namespace tools
}  // namespace reasoning
}  // namespace qwan
