#pragma once

// QWAN Run 3 A33 — evaluation contract and metric aggregation.
//
// The orchestrator never executes external tests itself. An evaluation stage
// is defined by the EvalHarness callback contract below. When no harness is
// installed the built-in contract produces a deterministic NotRun result
// rather than claiming that evaluation happened.

#include "events.hpp"
#include "types.hpp"

#include <cstdint>
#include <functional>
#include <map>
#include <string>
#include <vector>

namespace qwan::train::pipeline {

enum class EvalStatus : uint8_t {
    NotRun = 0,
    Passed,
    Failed,
    Error,
};

const char* to_string(EvalStatus status);

struct EvalRequest {
    std::string run_id;
    Strategy strategy = Strategy::Retrieval;
    TaskKind task = TaskKind::Auto;
    std::string split = "eval";
    std::string stage = "evaluate";
    uint64_t step = 0;
    uint64_t epoch = 0;
    uint64_t tokens = 0;
    uint64_t budget_ms = 0;
    uint64_t eval_steps = 0;
    CorpusStats corpus;
    bool require_citations = false;
    double quality_target = 0.0;
};

struct EvalResult {
    EvalStatus status = EvalStatus::NotRun;
    bool executed = false;
    std::map<std::string, double> metrics;
    uint64_t examples = 0;
    uint64_t elapsed_ms = 0;
    std::string harness;
    std::string message;
    std::vector<std::string> warnings;

    bool ok() const { return status == EvalStatus::Passed || status == EvalStatus::NotRun; }
};

struct EvalPolicy {
    // quality_target > 0 is interpreted as: if an accuracy metric exists require
    // accuracy >= target; otherwise if a loss metric exists require loss <=
    // target. Explicit targets below take precedence.
    double quality_target = 0.0;
    double min_accuracy = 0.0;
    double max_loss = 0.0;  // 0 means disabled
    bool require_metrics = false;
    bool require_execution = false;
    bool fail_on_error = true;
    bool emit_primary_loss_alias = true;

    static EvalPolicy from_task(const TaskProfile& task);
};

class EvalHarness {
public:
    virtual ~EvalHarness() = default;
    virtual std::string name() const = 0;

    // Returns false with *error set (or result->status=Error) on harness
    // failure. The harness must honour cancel_token when practical.
    virtual bool evaluate(const EvalRequest& request, const CancelToken& cancel,
                          EvalResult* result, std::string* error) = 0;
};

class CallbackEvalHarness : public EvalHarness {
public:
    using Callback = std::function<bool(const EvalRequest&, const CancelToken&,
                                        EvalResult*, std::string*)>;

    explicit CallbackEvalHarness(Callback callback,
                                 std::string name = "callback");

    std::string name() const override { return name_; }
    bool evaluate(const EvalRequest& request, const CancelToken& cancel,
                  EvalResult* result, std::string* error) override;

private:
    Callback callback_;
    std::string name_;
};

class EvaluationContract {
public:
    static bool validate_request(const EvalRequest& request, std::string* error = nullptr);
    static bool validate_result(const EvalResult& result, std::string* error = nullptr);

    // Runs a harness (or produces NotRun when harness == nullptr), validates
    // metrics and applies the policy. An EvalFailed error is returned for a
    // harness error or a failed policy requirement.
    static Error run(EvalHarness* harness, const EvalRequest& request,
                     const CancelToken& cancel, const EvalPolicy& policy,
                     EvalResult* result);

    // Applies policy checks to an already produced result.
    static EvalStatus apply_policy(const EvalPolicy& policy, EvalResult* result,
                                   std::string* failure = nullptr);

    static void emit_events(EventBus& events, const std::string& run_id,
                            const EvalResult& result, uint64_t fallback_step,
                            uint64_t fallback_epoch, const std::string& stage);

    static std::string summarize(const EvalResult& result);
};

// Deterministic streaming mean/variance accumulator used by stage handlers.
class MetricAccumulator {
public:
    MetricAccumulator() = default;

    void add(double value);
    void merge(const MetricAccumulator& other);
    void reset();

    uint64_t count() const { return count_; }
    double sum() const { return sum_; }
    double mean() const;
    double variance() const;  // population variance
    double stddev() const;
    double min() const { return min_; }
    double max() const { return max_; }
    double last() const { return last_; }
    bool empty() const { return count_ == 0; }

    void write_metrics(const std::string& prefix,
                       std::map<std::string, double>* out) const;

private:
    uint64_t count_ = 0;
    double mean_ = 0.0;
    double m2_ = 0.0;
    double sum_ = 0.0;
    double min_ = 0.0;
    double max_ = 0.0;
    double last_ = 0.0;
};

}  // namespace qwan::train::pipeline
