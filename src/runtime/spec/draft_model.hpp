// Draft model protocol, callback adapter, and self-speculation fallback.
#pragma once

#include "spec_types.hpp"

#include <cstdint>
#include <functional>
#include <string>
#include <utility>
#include <vector>

namespace qwan {
namespace runtime {
namespace spec {

// Draft model protocol. Implementations either fill `steps` (linear draft
// distributions) or set `has_tree = true` and fill `tree` (branching draft).
// The protocol is synchronous and host-owned; a runtime adapter can wrap a
// small transformer, an n-gram table, or a draft head.
class DraftModel {
public:
    virtual ~DraftModel() = default;
    virtual int64_t vocab_size() const = 0;
    virtual bool propose(const DraftRequest& request, DraftResponse& response,
                         std::string& error) = 0;

    virtual bool propose_batch(const std::vector<DraftRequest>& requests,
                               std::vector<DraftResponse>& responses,
                               std::string& error) {
        error.clear();
        responses.assign(requests.size(), DraftResponse());
        for (size_t i = 0; i < requests.size(); ++i) {
            std::string item_error;
            if (!propose(requests[i], responses[i], item_error)) {
                error = item_error.empty() ? "draft proposal failed"
                                           : item_error;
                return false;
            }
        }
        return true;
    }

    virtual const char* name() const { return "draft"; }
};

class CallbackDraftModel : public DraftModel {
public:
    using ProposeFn = std::function<bool(const DraftRequest&, DraftResponse&,
                                         std::string&)>;

    CallbackDraftModel(int64_t vocab_size, ProposeFn fn);

    int64_t vocab_size() const override { return vocab_size_; }
    bool propose(const DraftRequest& request, DraftResponse& response,
                 std::string& error) override;
    const char* name() const override { return "callback-draft"; }

private:
    int64_t vocab_size_;
    ProposeFn fn_;
};

// Self-speculation source: draft head over target hidden states and/or early
// exit from an intermediate target layer. Both hooks receive the same draft
// request and return a DraftResponse. Hosts that only implement one mechanism
// can leave the other callback empty; the default returns a clear error.
class SelfSpeculationSource {
public:
    virtual ~SelfSpeculationSource() = default;
    virtual bool draft_head(const DraftRequest& request,
                            DraftResponse& response, std::string& error);
    virtual bool early_exit(const DraftRequest& request,
                            DraftResponse& response, std::string& error);
};

class CallbackSelfSpeculationSource : public SelfSpeculationSource {
public:
    using Fn = std::function<bool(const DraftRequest&, DraftResponse&,
                                  std::string&)>;

    CallbackSelfSpeculationSource() = default;
    CallbackSelfSpeculationSource(Fn draft_head_fn, Fn early_exit_fn);

    void set_draft_head(Fn fn) { draft_head_fn_ = std::move(fn); }
    void set_early_exit(Fn fn) { early_exit_fn_ = std::move(fn); }

    bool draft_head(const DraftRequest& request, DraftResponse& response,
                    std::string& error) override;
    bool early_exit(const DraftRequest& request, DraftResponse& response,
                    std::string& error) override;

private:
    Fn draft_head_fn_;
    Fn early_exit_fn_;
};

enum class SelfSpeculationMode {
    Auto = 0,       // try draft head, then early exit
    DraftHead = 1,  // draft head only
    EarlyExit = 2,  // early exit only
    Disabled = 3,
};

struct SelfSpeculationConfig {
    SelfSpeculationMode mode = SelfSpeculationMode::Auto;
    uint32_t max_external_failures = 3;
    bool enable_self = true;
    bool prefer_external = true;
};

// Composite draft model: uses the external draft model while healthy, then
// falls back to self-speculation (draft head / early exit). If both fail the
// caller (SpeculativeDecoder) degrades to a target-only verification pass.
class FallbackDraftModel : public DraftModel {
public:
    FallbackDraftModel(DraftModel* external, SelfSpeculationSource* self,
                       SelfSpeculationConfig config = SelfSpeculationConfig(),
                       int64_t vocab_size = 0);

    int64_t vocab_size() const override { return vocab_size_; }
    bool propose(const DraftRequest& request, DraftResponse& response,
                 std::string& error) override;
    bool propose_batch(const std::vector<DraftRequest>& requests,
                       std::vector<DraftResponse>& responses,
                       std::string& error) override;
    const char* name() const override { return "fallback-draft"; }

    void set_external(DraftModel* external);
    void set_self(SelfSpeculationSource* self);
    void set_config(const SelfSpeculationConfig& config) { config_ = config; }
    void reset_health();

    uint64_t external_failures() const { return external_failures_; }
    uint64_t external_successes() const { return external_successes_; }
    uint64_t self_failures() const { return self_failures_; }
    uint64_t self_successes() const { return self_successes_; }
    uint64_t fallback_uses() const { return fallback_uses_; }
    bool external_disabled() const { return external_disabled_; }

private:
    bool try_self(const DraftRequest& request, DraftResponse& response,
                  std::string& error);
    void note_external_failure();

    DraftModel* external_;
    SelfSpeculationSource* self_;
    SelfSpeculationConfig config_;
    int64_t vocab_size_;
    uint64_t external_failures_ = 0;
    uint64_t external_successes_ = 0;
    uint64_t self_failures_ = 0;
    uint64_t self_successes_ = 0;
    uint64_t fallback_uses_ = 0;
    bool external_disabled_ = false;
};

}  // namespace spec
}  // namespace runtime
}  // namespace qwan
