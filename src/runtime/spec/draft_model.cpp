#include "draft_model.hpp"

#include <utility>

namespace qwan {
namespace runtime {
namespace spec {

CallbackDraftModel::CallbackDraftModel(int64_t vocab_size, ProposeFn fn)
    : vocab_size_(vocab_size), fn_(std::move(fn)) {}

bool CallbackDraftModel::propose(const DraftRequest& request,
                                 DraftResponse& response,
                                 std::string& error) {
    error.clear();
    response = DraftResponse();
    if (!fn_) {
        error = "callback draft model has no propose function";
        return false;
    }
    if (!fn_(request, response, error)) {
        if (error.empty()) error = "callback draft model failed";
        return false;
    }
    if (!response.ok) {
        error = response.error.empty() ? "callback draft model returned not ok"
                                       : response.error;
        return false;
    }
    return true;
}

bool SelfSpeculationSource::draft_head(const DraftRequest&, DraftResponse&,
                                       std::string& error) {
    error = "self-speculation draft head is not supported by this source";
    return false;
}

bool SelfSpeculationSource::early_exit(const DraftRequest&, DraftResponse&,
                                       std::string& error) {
    error = "self-speculation early exit is not supported by this source";
    return false;
}

CallbackSelfSpeculationSource::CallbackSelfSpeculationSource(Fn draft_head_fn,
                                                             Fn early_exit_fn)
    : draft_head_fn_(std::move(draft_head_fn)),
      early_exit_fn_(std::move(early_exit_fn)) {}

bool CallbackSelfSpeculationSource::draft_head(const DraftRequest& request,
                                               DraftResponse& response,
                                               std::string& error) {
    error.clear();
    response = DraftResponse();
    if (!draft_head_fn_) {
        error = "self-speculation draft head callback is not configured";
        return false;
    }
    if (!draft_head_fn_(request, response, error)) {
        if (error.empty()) error = "self-speculation draft head failed";
        return false;
    }
    if (!response.ok) {
        error = response.error.empty() ? "draft head returned not ok"
                                       : response.error;
        return false;
    }
    return true;
}

bool CallbackSelfSpeculationSource::early_exit(const DraftRequest& request,
                                               DraftResponse& response,
                                               std::string& error) {
    error.clear();
    response = DraftResponse();
    if (!early_exit_fn_) {
        error = "self-speculation early exit callback is not configured";
        return false;
    }
    if (!early_exit_fn_(request, response, error)) {
        if (error.empty()) error = "self-speculation early exit failed";
        return false;
    }
    if (!response.ok) {
        error = response.error.empty() ? "early exit returned not ok"
                                       : response.error;
        return false;
    }
    return true;
}

FallbackDraftModel::FallbackDraftModel(DraftModel* external,
                                       SelfSpeculationSource* self,
                                       SelfSpeculationConfig config,
                                       int64_t vocab_size)
    : external_(external),
      self_(self),
      config_(config),
      vocab_size_(vocab_size) {
    if (vocab_size_ <= 0 && external_) vocab_size_ = external_->vocab_size();
}

void FallbackDraftModel::set_external(DraftModel* external) {
    external_ = external;
    external_disabled_ = false;
    if (vocab_size_ <= 0 && external_) vocab_size_ = external_->vocab_size();
}

void FallbackDraftModel::set_self(SelfSpeculationSource* self) {
    self_ = self;
}

void FallbackDraftModel::reset_health() {
    external_failures_ = 0;
    external_successes_ = 0;
    self_failures_ = 0;
    self_successes_ = 0;
    fallback_uses_ = 0;
    external_disabled_ = false;
}

void FallbackDraftModel::note_external_failure() {
    ++external_failures_;
    if (config_.max_external_failures > 0 &&
        external_failures_ >= config_.max_external_failures) {
        external_disabled_ = true;
    }
}

bool FallbackDraftModel::try_self(const DraftRequest& request,
                                  DraftResponse& response,
                                  std::string& error) {
    if (!self_ || !config_.enable_self ||
        config_.mode == SelfSpeculationMode::Disabled) {
        error = "self-speculation is unavailable";
        return false;
    }
    std::string head_error;
    std::string exit_error;
    if (config_.mode == SelfSpeculationMode::Auto ||
        config_.mode == SelfSpeculationMode::DraftHead) {
        response = DraftResponse();
        if (self_->draft_head(request, response, head_error) &&
            response.ok) {
            ++self_successes_;
            return true;
        }
        if (head_error.empty()) head_error = "draft head returned not ok";
        if (config_.mode == SelfSpeculationMode::DraftHead) {
            ++self_failures_;
            error = head_error;
            return false;
        }
    }
    if (config_.mode == SelfSpeculationMode::Auto ||
        config_.mode == SelfSpeculationMode::EarlyExit) {
        response = DraftResponse();
        if (self_->early_exit(request, response, exit_error) &&
            response.ok) {
            ++self_successes_;
            return true;
        }
        if (exit_error.empty()) exit_error = "early exit returned not ok";
        ++self_failures_;
        if (!head_error.empty() && !exit_error.empty()) {
            error = "draft head: " + head_error + "; early exit: " + exit_error;
        } else if (!exit_error.empty()) {
            error = exit_error;
        } else {
            error = "self-speculation early exit failed";
        }
        return false;
    }
    ++self_failures_;
    error = "self-speculation mode is disabled";
    return false;
}

bool FallbackDraftModel::propose(const DraftRequest& request,
                                 DraftResponse& response,
                                 std::string& error) {
    error.clear();
    response = DraftResponse();
    std::string external_error;
    if (config_.prefer_external && external_ && !external_disabled_) {
        if (external_->propose(request, response, external_error) &&
            response.ok) {
            ++external_successes_;
            return true;
        }
        if (external_error.empty()) external_error = "external draft not ok";
        note_external_failure();
    }
    std::string self_error;
    if (try_self(request, response, self_error)) {
        ++fallback_uses_;
        return true;
    }
    if (!config_.prefer_external && external_ && !external_disabled_) {
        if (external_->propose(request, response, external_error) &&
            response.ok) {
            ++external_successes_;
            return true;
        }
        if (external_error.empty()) external_error = "external draft not ok";
        note_external_failure();
    }
    if (!external_error.empty() && !self_error.empty()) {
        error = "external draft: " + external_error +
                "; self-speculation: " + self_error;
    } else if (!external_error.empty()) {
        error = external_error;
    } else if (!self_error.empty()) {
        error = self_error;
    } else {
        error = "no draft model or self-speculation source is available";
    }
    return false;
}

bool FallbackDraftModel::propose_batch(
    const std::vector<DraftRequest>& requests,
    std::vector<DraftResponse>& responses, std::string& error) {
    error.clear();
    responses.assign(requests.size(), DraftResponse());
    if (requests.empty()) return true;
    if (config_.prefer_external && external_ && !external_disabled_) {
        std::vector<DraftResponse> external_responses;
        std::string external_error;
        bool all_ok = false;
        if (external_->propose_batch(requests, external_responses,
                                     external_error) &&
            external_responses.size() == requests.size()) {
            all_ok = true;
            for (const DraftResponse& r : external_responses) {
                if (!r.ok) {
                    all_ok = false;
                    break;
                }
            }
        }
        if (all_ok) {
            responses.swap(external_responses);
            external_successes_ += requests.size();
            return true;
        }
        note_external_failure();
    }
    for (size_t i = 0; i < requests.size(); ++i) {
        std::string item_error;
        if (try_self(requests[i], responses[i], item_error)) {
            ++fallback_uses_;
            continue;
        }
        if (!config_.prefer_external && external_ && !external_disabled_) {
            if (external_->propose(requests[i], responses[i], item_error) &&
                responses[i].ok) {
                ++external_successes_;
                continue;
            }
            note_external_failure();
        }
        error = item_error.empty() ? "fallback draft proposal failed"
                                   : item_error;
        return false;
    }
    return true;
}

}  // namespace spec
}  // namespace runtime
}  // namespace qwan
