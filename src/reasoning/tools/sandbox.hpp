#pragma once

// Sandboxing hooks invoked around every tool call. Concrete sandboxes can
// enforce OS/container isolation, path confinement, or audit policies.

#include "json.hpp"
#include "policy.hpp"

#include <string>
#include <vector>

namespace qwan {
namespace reasoning {
namespace tools {

struct SandboxRequest {
    std::string tool_name;
    Json arguments;
    bool read_only = false;
    bool mutating = false;
    bool network = false;
    bool shell = false;
    // Optional resource hints populated by tools/executor.
    std::string path;
    bool path_write = false;
    std::vector<std::string> argv;
    std::string command;
    std::string url;
    std::string host;
};

struct SandboxDecision {
    bool allowed = true;
    std::string rule;
    std::string message;

    static SandboxDecision allow(std::string message = "allowed");
    static SandboxDecision deny(std::string rule, std::string message);
};

class Sandbox {
 public:
    virtual ~Sandbox() = default;
    virtual std::string name() const = 0;
    virtual SandboxDecision check(const SandboxRequest& request) = 0;
    // Lifecycle hooks called by ToolRegistry around invoke(). Defaults are
    // no-ops so minimal sandboxes can implement only check().
    virtual void before_invoke(const SandboxRequest& request) { (void)request; }
    virtual void after_invoke(const SandboxRequest& request, bool ok) {
        (void)request;
        (void)ok;
    }
};

class NoopSandbox final : public Sandbox {
 public:
    std::string name() const override { return "noop"; }
    SandboxDecision check(const SandboxRequest& request) override;
};

// Enforces a PermissionPolicy against sandbox resource hints in addition to
// registry-level tool authorization.
class PolicySandbox final : public Sandbox {
 public:
    explicit PolicySandbox(const PermissionPolicy* policy)
        : policy_(policy) {}
    std::string name() const override { return "policy"; }
    SandboxDecision check(const SandboxRequest& request) override;

 private:
    const PermissionPolicy* policy_ = nullptr;
};

class CompositeSandbox final : public Sandbox {
 public:
    void add(Sandbox* sandbox);
    std::string name() const override { return "composite"; }
    SandboxDecision check(const SandboxRequest& request) override;
    void before_invoke(const SandboxRequest& request) override;
    void after_invoke(const SandboxRequest& request, bool ok) override;

 private:
    std::vector<Sandbox*> sandboxes_;
};

}  // namespace tools
}  // namespace reasoning
}  // namespace qwan
