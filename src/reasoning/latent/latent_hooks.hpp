#ifndef QWAN_REASONING_LATENT_HOOKS_HPP
#define QWAN_REASONING_LATENT_HOOKS_HPP

// Dependency-free integration hooks for the latent reasoning engine.
//
// Fast weights: a hook may transform the latent state before each thought
// step (e.g. apply a low-rank fast-weight delta compiled/produced elsewhere)
// and observe/update fast weights after the step. This lets the latent loop
// compose with a fast-weight store without linking against a concrete store
// implementation.
//
// Trace cache: an external trace cache can return a previously computed
// thought trace before any latent work is performed, and receives completed
// traces for storage. The internal ThoughtCache handles hash/embedding reuse;
// the trace-cache hook is for a broader runtime trace store.

#include <functional>
#include <utility>

#include "latent_types.hpp"

namespace qwan {
namespace reasoning {
namespace latent {

class FastWeightHook {
public:
    virtual ~FastWeightHook() = default;

    // Called once before the first thought step. May load/prepare fast
    // weights for this query. Default is a no-op.
    virtual Status begin_query(const HookQueryInfo& info, HookAccounting& acct) {
        (void)info;
        (void)acct;
        return Status::Ok;
    }

    // Called immediately before a thought step; may mutate state in place.
    virtual Status before_step(LatentState& state, const HookStepInfo& info,
                               HookAccounting& acct) {
        (void)state;
        (void)info;
        (void)acct;
        return Status::Ok;
    }

    // Called immediately after a thought step; may observe the updated state
    // and update fast weights. Must not mutate state.
    virtual Status after_step(const LatentState& state, const HookStepInfo& info,
                              HookAccounting& acct) {
        (void)state;
        (void)info;
        (void)acct;
        return Status::Ok;
    }

    // Called once after the loop finishes (including fast path / budget 0).
    virtual void end_query(const HookQueryInfo& info, const HookAccounting& acct) {
        (void)info;
        (void)acct;
    }
};

class TraceCacheHook {
public:
    virtual ~TraceCacheHook() = default;

    // Look up a cached trace for info.query_hash. On a hit set found=true and
    // fill out; on a miss set found=false. Return non-Ok only on hook failure.
    virtual Status lookup(const HookQueryInfo& info, TraceRecord& out,
                          bool& found, HookAccounting& acct) {
        (void)info;
        (void)out;
        found = false;
        (void)acct;
        return Status::Ok;
    }

    // Store a completed thought trace. Default is a no-op.
    virtual Status store(const TraceRecord& record, HookAccounting& acct) {
        (void)record;
        (void)acct;
        return Status::Ok;
    }
};

// std::function-backed fast-weight hook for easy integration.
class FunctionFastWeightHook : public FastWeightHook {
public:
    using BeginFn = std::function<Status(const HookQueryInfo&, HookAccounting&)>;
    using StepFn = std::function<Status(LatentState&, const HookStepInfo&,
                                        HookAccounting&)>;
    using AfterFn = std::function<Status(const LatentState&, const HookStepInfo&,
                                         HookAccounting&)>;
    using EndFn = std::function<void(const HookQueryInfo&, const HookAccounting&)>;

    FunctionFastWeightHook() = default;
    explicit FunctionFastWeightHook(StepFn before) : before_(std::move(before)) {}

    FunctionFastWeightHook& on_begin(BeginFn fn) {
        begin_ = std::move(fn);
        return *this;
    }
    FunctionFastWeightHook& on_before_step(StepFn fn) {
        before_ = std::move(fn);
        return *this;
    }
    FunctionFastWeightHook& on_after_step(AfterFn fn) {
        after_ = std::move(fn);
        return *this;
    }
    FunctionFastWeightHook& on_end(EndFn fn) {
        end_ = std::move(fn);
        return *this;
    }

    Status begin_query(const HookQueryInfo& info, HookAccounting& acct) override {
        return begin_ ? begin_(info, acct) : Status::Ok;
    }
    Status before_step(LatentState& state, const HookStepInfo& info,
                       HookAccounting& acct) override {
        return before_ ? before_(state, info, acct) : Status::Ok;
    }
    Status after_step(const LatentState& state, const HookStepInfo& info,
                      HookAccounting& acct) override {
        return after_ ? after_(state, info, acct) : Status::Ok;
    }
    void end_query(const HookQueryInfo& info, const HookAccounting& acct) override {
        if (end_) end_(info, acct);
    }

private:
    BeginFn begin_;
    StepFn before_;
    AfterFn after_;
    EndFn end_;
};

// std::function-backed trace-cache hook.
class FunctionTraceCacheHook : public TraceCacheHook {
public:
    using LookupFn = std::function<Status(const HookQueryInfo&, TraceRecord&, bool&,
                                          HookAccounting&)>;
    using StoreFn = std::function<Status(const TraceRecord&, HookAccounting&)>;

    FunctionTraceCacheHook() = default;
    FunctionTraceCacheHook(LookupFn lookup, StoreFn store = nullptr)
        : lookup_(std::move(lookup)), store_(std::move(store)) {}

    Status lookup(const HookQueryInfo& info, TraceRecord& out, bool& found,
                  HookAccounting& acct) override {
        if (!lookup_) {
            found = false;
            return Status::Ok;
        }
        return lookup_(info, out, found, acct);
    }
    Status store(const TraceRecord& record, HookAccounting& acct) override {
        return store_ ? store_(record, acct) : Status::Ok;
    }

private:
    LookupFn lookup_;
    StoreFn store_;
};

}  // namespace latent
}  // namespace reasoning
}  // namespace qwan

#endif  // QWAN_REASONING_LATENT_HOOKS_HPP
