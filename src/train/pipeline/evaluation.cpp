#include "evaluation.hpp"

#include "util.hpp"

#include <exception>
#include <algorithm>
#include <cmath>
#include <limits>
#include <locale>
#include <sstream>

namespace qwan::train::pipeline {

const char* to_string(EvalStatus status) {
    switch (status) {
        case EvalStatus::NotRun: return "not_run";
        case EvalStatus::Passed: return "passed";
        case EvalStatus::Failed: return "failed";
        case EvalStatus::Error: return "error";
    }
    return "unknown";
}

EvalPolicy EvalPolicy::from_task(const TaskProfile& task) {
    EvalPolicy p;
    if (std::isfinite(task.quality_target) && task.quality_target > 0.0) {
        p.quality_target = task.quality_target;
    }
    p.require_execution = false;
    p.fail_on_error = true;
    return p;
}

CallbackEvalHarness::CallbackEvalHarness(Callback callback, std::string name)
    : callback_(std::move(callback)), name_(std::move(name)) {}

bool CallbackEvalHarness::evaluate(const EvalRequest& request,
                                   const CancelToken& cancel,
                                   EvalResult* result, std::string* error) {
    if (!callback_) {
        if (error) *error = "callback evaluation harness has no callback";
        return false;
    }
    if (cancel.cancelled()) {
        if (error) *error = cancel.reason();
        return false;
    }
    EvalResult local;
    if (result) local = *result;
    local.harness = name_;
    local.executed = true;
    bool ok = false;
    try {
        ok = callback_(request, cancel, &local, error);
    } catch (const std::exception& e) {
        if (error) *error = std::string("eval harness threw: ") + e.what();
        ok = false;
    } catch (...) {
        if (error) *error = "eval harness threw an unknown exception";
        ok = false;
    }
    local.harness = name_;
    local.executed = true;
    if (!ok && local.status == EvalStatus::NotRun) {
        local.status = EvalStatus::Error;
    }
    if (result) *result = local;
    return ok;
}

bool EvaluationContract::validate_request(const EvalRequest& request, std::string* error) {
    auto fail = [&](const std::string& msg) {
        if (error) *error = msg;
        return false;
    };
    if (request.split.empty()) return fail("eval request split must not be empty");
    if (static_cast<uint32_t>(request.strategy) >= kStrategyCount) {
        return fail("eval request strategy is out of range");
    }
    if (!std::isfinite(request.quality_target) || request.quality_target < 0.0) {
        return fail("eval request quality_target must be finite and >= 0");
    }
    if (error) error->clear();
    return true;
}

bool EvaluationContract::validate_result(const EvalResult& result, std::string* error) {
    for (const auto& kv : result.metrics) {
        if (kv.first.empty()) {
            if (error) *error = "eval metric name must not be empty";
            return false;
        }
        if (!std::isfinite(kv.second)) {
            if (error) *error = "eval metric '" + kv.first + "' is not finite";
            return false;
        }
    }
    if (result.executed && result.status == EvalStatus::NotRun) {
        if (error) *error = "executed eval result cannot have status not_run";
        return false;
    }
    if (!result.executed && result.status == EvalStatus::Passed) {
        if (error) *error = "unexecuted eval result cannot have status passed";
        return false;
    }
    if (error) error->clear();
    return true;
}

EvalStatus EvaluationContract::apply_policy(const EvalPolicy& policy,
                                            EvalResult* result,
                                            std::string* failure) {
    if (result == nullptr) {
        if (failure) *failure = "null eval result";
        return EvalStatus::Error;
    }
    auto fail = [&](const std::string& msg) {
        if (failure) *failure = msg;
        result->status = EvalStatus::Failed;
        if (!result->message.empty()) result->message += "; ";
        result->message += msg;
        return EvalStatus::Failed;
    };
    if (result->status == EvalStatus::Error) {
        if (failure) *failure = result->message.empty() ? "eval harness error" : result->message;
        return EvalStatus::Error;
    }
    if (result->status == EvalStatus::Failed) {
        if (failure) *failure = result->message.empty() ? "evaluation failed" : result->message;
        return EvalStatus::Failed;
    }
    if (!result->executed || result->status == EvalStatus::NotRun) {
        if (policy.require_execution) {
            return fail("evaluation was not executed and policy requires execution");
        }
        if (result->status == EvalStatus::NotRun) {
            if (failure) failure->clear();
            return EvalStatus::NotRun;
        }
        return fail("evaluation was not executed");
    }
    if (policy.require_metrics && result->metrics.empty()) {
        return fail("evaluation policy requires at least one metric");
    }
    if (policy.max_loss > 0.0) {
        auto it = result->metrics.find("loss");
        if (it == result->metrics.end()) it = result->metrics.find("eval_loss");
        if (it != result->metrics.end() && it->second > policy.max_loss) {
            std::ostringstream oss;
            oss.imbue(std::locale::classic());
            oss << "loss " << format_double(it->second) << " exceeds max_loss "
                << format_double(policy.max_loss);
            return fail(oss.str());
        }
    }
    if (policy.min_accuracy > 0.0) {
        auto it = result->metrics.find("accuracy");
        if (it == result->metrics.end()) it = result->metrics.find("acc");
        if (it == result->metrics.end()) {
            if (policy.require_metrics) return fail("accuracy metric missing");
        } else if (it->second < policy.min_accuracy) {
            std::ostringstream oss;
            oss.imbue(std::locale::classic());
            oss << "accuracy " << format_double(it->second) << " below min_accuracy "
                << format_double(policy.min_accuracy);
            return fail(oss.str());
        }
    }
    if (policy.quality_target > 0.0) {
        auto acc = result->metrics.find("accuracy");
        if (acc == result->metrics.end()) acc = result->metrics.find("acc");
        if (acc != result->metrics.end()) {
            if (acc->second < policy.quality_target) {
                std::ostringstream oss;
                oss.imbue(std::locale::classic());
                oss << "accuracy " << format_double(acc->second)
                    << " below quality_target " << format_double(policy.quality_target);
                return fail(oss.str());
            }
        } else {
            auto loss = result->metrics.find("loss");
            if (loss == result->metrics.end()) loss = result->metrics.find("eval_loss");
            if (loss != result->metrics.end() && loss->second > policy.quality_target) {
                std::ostringstream oss;
                oss.imbue(std::locale::classic());
                oss << "loss " << format_double(loss->second)
                    << " exceeds quality_target " << format_double(policy.quality_target);
                return fail(oss.str());
            }
        }
    }
    result->status = EvalStatus::Passed;
    if (failure) failure->clear();
    return EvalStatus::Passed;
}

Error EvaluationContract::run(EvalHarness* harness, const EvalRequest& request,
                              const CancelToken& cancel, const EvalPolicy& policy,
                              EvalResult* result) {
    if (result == nullptr) {
        return Error(StatusCode::InvalidArgument, "eval result pointer is null", -1);
    }
    *result = EvalResult{};
    std::string err;
    if (!validate_request(request, &err)) {
        result->status = EvalStatus::Error;
        result->message = err;
        return Error(StatusCode::InvalidArgument, err, static_cast<int>(Stage::Evaluate));
    }
    if (cancel.cancelled()) {
        result->status = EvalStatus::Error;
        result->message = cancel.reason();
        return Error(StatusCode::Cancelled, cancel.reason(),
                     static_cast<int>(Stage::Evaluate));
    }
    if (harness == nullptr) {
        result->status = EvalStatus::NotRun;
        result->executed = false;
        result->harness = "none";
        result->message = "no evaluation harness configured; evaluation not run";
        if (policy.require_execution) {
            result->status = EvalStatus::Failed;
            return Error(StatusCode::EvalFailed, result->message,
                         static_cast<int>(Stage::Evaluate));
        }
        return Error();
    }

    EvalResult local;
    local.harness = harness->name();
    local.executed = true;
    bool ok = false;
    try {
        ok = harness->evaluate(request, cancel, &local, &err);
    } catch (const std::exception& e) {
        err = std::string("eval harness threw: ") + e.what();
        ok = false;
    } catch (...) {
        err = "eval harness threw an unknown exception";
        ok = false;
    }
    if (cancel.cancelled()) {
        *result = local;
        result->status = EvalStatus::Error;
        result->message = cancel.reason();
        return Error(StatusCode::Cancelled, cancel.reason(),
                     static_cast<int>(Stage::Evaluate));
    }
    if (!ok) {
        if (local.status == EvalStatus::NotRun) local.status = EvalStatus::Error;
        if (local.message.empty()) local.message = err;
        *result = local;
        if (policy.fail_on_error) {
            return Error(StatusCode::EvalFailed,
                         err.empty() ? local.message : err,
                         static_cast<int>(Stage::Evaluate));
        }
        return Error();
    }
    local.executed = true;
    if (local.status == EvalStatus::NotRun) local.status = EvalStatus::Passed;
    if (!validate_result(local, &err)) {
        local.status = EvalStatus::Error;
        local.message = err;
        *result = local;
        return Error(StatusCode::EvalFailed, err, static_cast<int>(Stage::Evaluate));
    }
    std::string failure;
    const EvalStatus policy_status = apply_policy(policy, &local, &failure);
    *result = local;
    if (policy_status == EvalStatus::Failed) {
        return Error(StatusCode::EvalFailed, failure, static_cast<int>(Stage::Evaluate));
    }
    if (policy_status == EvalStatus::Error) {
        return Error(StatusCode::EvalFailed, local.message,
                     static_cast<int>(Stage::Evaluate));
    }
    return Error();
}

void EvaluationContract::emit_events(EventBus& events, const std::string& run_id,
                                     const EvalResult& result,
                                     uint64_t fallback_step,
                                     uint64_t fallback_epoch,
                                     const std::string& stage) {
    const uint64_t step = fallback_step;
    const uint64_t epoch = fallback_epoch;
    for (const auto& kv : result.metrics) {
        std::string name = kv.first;
        std::string split = "eval";
        if (name == "loss" || name == "eval_loss") {
            name = "val_loss";
        }
        events.emit_metric(run_id, name, kv.second, step, epoch, split, stage);
    }
    if (result.metrics.empty()) {
        // A sentinel status metric keeps evaluation observable without
        // inventing a numeric quality score.
        events.emit_metric(run_id, "eval_executed", result.executed ? 1.0 : 0.0,
                           step, epoch, "eval", stage);
    }
}

std::string EvaluationContract::summarize(const EvalResult& result) {
    std::ostringstream oss;
    oss.imbue(std::locale::classic());
    oss << "status=" << to_string(result.status)
        << " executed=" << (result.executed ? "true" : "false");
    if (!result.harness.empty()) oss << " harness=" << result.harness;
    oss << " metrics=" << result.metrics.size();
    if (!result.message.empty()) oss << " message=" << result.message;
    return oss.str();
}

void MetricAccumulator::add(double value) {
    if (!std::isfinite(value)) return;
    ++count_;
    sum_ += value;
    last_ = value;
    if (count_ == 1) {
        mean_ = value;
        min_ = value;
        max_ = value;
        m2_ = 0.0;
        return;
    }
    const double delta = value - mean_;
    mean_ += delta / static_cast<double>(count_);
    const double delta2 = value - mean_;
    m2_ += delta * delta2;
    if (value < min_) min_ = value;
    if (value > max_) max_ = value;
}

void MetricAccumulator::merge(const MetricAccumulator& other) {
    if (other.count_ == 0) return;
    if (count_ == 0) {
        *this = other;
        return;
    }
    const uint64_t total = count_ + other.count_;
    const double delta = other.mean_ - mean_;
    const double new_mean = mean_ + delta * static_cast<double>(other.count_) /
                                       static_cast<double>(total);
    m2_ = m2_ + other.m2_ +
          delta * delta * static_cast<double>(count_) *
              static_cast<double>(other.count_) / static_cast<double>(total);
    mean_ = new_mean;
    sum_ += other.sum_;
    count_ = total;
    min_ = std::min(min_, other.min_);
    max_ = std::max(max_, other.max_);
    last_ = other.last_;
}

void MetricAccumulator::reset() { *this = MetricAccumulator{}; }

double MetricAccumulator::mean() const { return count_ == 0 ? 0.0 : mean_; }

double MetricAccumulator::variance() const {
    if (count_ == 0) return 0.0;
    return m2_ / static_cast<double>(count_);
}

double MetricAccumulator::stddev() const { return std::sqrt(std::max(0.0, variance())); }

void MetricAccumulator::write_metrics(const std::string& prefix,
                                      std::map<std::string, double>* out) const {
    if (out == nullptr || count_ == 0) return;
    const std::string p = prefix.empty() ? "" : prefix + ".";
    (*out)[p + "count"] = static_cast<double>(count_);
    (*out)[p + "mean"] = mean();
    (*out)[p + "min"] = min_;
    (*out)[p + "max"] = max_;
    (*out)[p + "last"] = last_;
    (*out)[p + "stddev"] = stddev();
}

}  // namespace qwan::train::pipeline
