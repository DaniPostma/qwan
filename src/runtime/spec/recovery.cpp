#include "recovery.hpp"

#include <algorithm>
#include <cstddef>
#include <utility>

namespace qwan {
namespace runtime {
namespace spec {

RecoveryManager::RecoveryManager(KvRollbackPort* port) : port_(port) {}

bool RecoveryManager::apply(const RecoveryRequest& request,
                            const VerificationOutcome& outcome,
                            RecoveryResult& result,
                            std::string& error) const {
    error.clear();
    result = RecoveryResult();
    if (!outcome.error.empty()) {
        error = outcome.error;
        result.ok = false;
        return false;
    }
    result.base_position = request.base_position;
    result.emitted_tokens =
        static_cast<uint32_t>(outcome.emitted.size());
    result.accepted_draft_tokens = outcome.accepted_draft_tokens;
    result.committed_position =
        request.base_position + static_cast<int64_t>(outcome.emitted.size());
    uint32_t proposed = outcome.proposed_draft_tokens;
    if (proposed < request.proposed_draft_tokens) {
        proposed = request.proposed_draft_tokens;
    }
    result.discarded_draft_tokens =
        proposed > outcome.accepted_draft_tokens
            ? proposed - outcome.accepted_draft_tokens
            : 0;

    const std::vector<TokenId>& path =
        !outcome.draft_path_tokens.empty() ? outcome.draft_path_tokens
                                           : request.proposed_tokens;
    if (outcome.accepted_draft_tokens < path.size()) {
        result.discarded_tokens.assign(
            path.begin() + static_cast<std::ptrdiff_t>(
                               outcome.accepted_draft_tokens),
            path.end());
    }
    if (port_) {
        if (!port_->truncate_kv(request.slot, result.committed_position,
                                error)) {
            result.ok = false;
            return false;
        }
        result.rollback_performed = true;
    }
    return true;
}

bool RecoveryManager::rollback_to_base(const RecoveryRequest& request,
                                       RecoveryResult& result,
                                       std::string& error) const {
    error.clear();
    result = RecoveryResult();
    result.base_position = request.base_position;
    result.committed_position = request.base_position;
    result.fallback_to_target = true;
    uint32_t proposed = request.proposed_draft_tokens;
    result.discarded_draft_tokens = proposed;
    result.discarded_tokens = request.proposed_tokens;
    if (port_) {
        if (!port_->truncate_kv(request.slot, request.base_position, error)) {
            result.ok = false;
            return false;
        }
        result.rollback_performed = true;
    }
    return true;
}

}  // namespace spec
}  // namespace runtime
}  // namespace qwan
