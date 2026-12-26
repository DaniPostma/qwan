#include "sandbox.hpp"

namespace qwan {
namespace reasoning {
namespace tools {

namespace {

SandboxDecision from_policy(const PolicyDecision& decision) {
    if (decision.decision == PermissionDecision::Deny) {
        return SandboxDecision::deny(decision.rule, decision.reason);
    }
    // Confirm decisions have already been resolved by the registry before
    // sandbox checks; treat any non-deny as allowed here.
    return SandboxDecision::allow(decision.reason);
}

}  // namespace

SandboxDecision SandboxDecision::allow(std::string message) {
    SandboxDecision d;
    d.allowed = true;
    d.message = std::move(message);
    return d;
}

SandboxDecision SandboxDecision::deny(std::string rule, std::string message) {
    SandboxDecision d;
    d.allowed = false;
    d.rule = std::move(rule);
    d.message = std::move(message);
    return d;
}

SandboxDecision NoopSandbox::check(const SandboxRequest& request) {
    (void)request;
    return SandboxDecision::allow("no sandbox restrictions");
}

SandboxDecision PolicySandbox::check(const SandboxRequest& request) {
    if (policy_ == nullptr) return SandboxDecision::allow("no policy");
    if (!request.path.empty()) {
        const PolicyDecision d =
            policy_->check_path(request.path, request.path_write);
        if (d.decision == PermissionDecision::Deny) return from_policy(d);
    }
    if (!request.argv.empty()) {
        const PolicyDecision d = policy_->check_shell_argv(request.argv);
        if (d.decision == PermissionDecision::Deny) return from_policy(d);
    } else if (!request.command.empty()) {
        const PolicyDecision d =
            policy_->check_shell_command(request.command);
        if (d.decision == PermissionDecision::Deny) return from_policy(d);
    }
    if (!request.url.empty() || request.network) {
        const PolicyDecision d =
            policy_->check_network(request.url, request.host);
        if (d.decision == PermissionDecision::Deny) return from_policy(d);
    }
    return SandboxDecision::allow("policy sandbox allowed");
}

void CompositeSandbox::add(Sandbox* sandbox) {
    if (sandbox != nullptr) sandboxes_.push_back(sandbox);
}

SandboxDecision CompositeSandbox::check(const SandboxRequest& request) {
    for (Sandbox* sandbox : sandboxes_) {
        if (sandbox == nullptr) continue;
        const SandboxDecision d = sandbox->check(request);
        if (!d.allowed) return d;
    }
    return SandboxDecision::allow("all sandboxes allowed");
}

void CompositeSandbox::before_invoke(const SandboxRequest& request) {
    for (Sandbox* sandbox : sandboxes_) {
        if (sandbox != nullptr) sandbox->before_invoke(request);
    }
}

void CompositeSandbox::after_invoke(const SandboxRequest& request, bool ok) {
    for (Sandbox* sandbox : sandboxes_) {
        if (sandbox != nullptr) sandbox->after_invoke(request, ok);
    }
}

}  // namespace tools
}  // namespace reasoning
}  // namespace qwan
