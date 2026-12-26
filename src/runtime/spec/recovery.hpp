// Rejection recovery: KV-cache rollback and committed-token accounting.
#pragma once

#include "verification.hpp"

#include <cstdint>
#include <string>
#include <vector>

namespace qwan {
namespace runtime {
namespace spec {

// Host KV-cache port. After a speculative verification pass the cache may
// contain all proposed tree/path tokens; the runtime truncates each slot to
// the committed length (base_position + emitted tokens).
class KvRollbackPort {
public:
    virtual ~KvRollbackPort() = default;
    virtual bool truncate_kv(int32_t slot, int64_t keep_length,
                             std::string& error) = 0;
};

struct RecoveryRequest {
    uint64_t request_id = 0;
    int32_t slot = 0;
    int64_t base_position = 0;
    uint32_t proposed_draft_tokens = 0;
    std::vector<TokenId> proposed_tokens;
};

struct RecoveryResult {
    bool ok = true;
    bool rollback_performed = false;
    bool fallback_to_target = false;
    int64_t base_position = 0;
    int64_t committed_position = 0;
    uint32_t emitted_tokens = 0;
    uint32_t accepted_draft_tokens = 0;
    uint32_t discarded_draft_tokens = 0;
    std::vector<TokenId> discarded_tokens;
};

class RecoveryManager {
public:
    explicit RecoveryManager(KvRollbackPort* port = nullptr);

    void set_port(KvRollbackPort* port) { port_ = port; }
    KvRollbackPort* port() const { return port_; }

    // Commits accepted + replacement/bonus tokens and truncates KV to
    // base_position + emitted.size().
    bool apply(const RecoveryRequest& request,
               const VerificationOutcome& outcome, RecoveryResult& result,
               std::string& error) const;

    // Rolls a slot back to the pre-step base position (used when verification
    // fails and the caller falls back to a target-only decode step).
    bool rollback_to_base(const RecoveryRequest& request,
                          RecoveryResult& result, std::string& error) const;

private:
    KvRollbackPort* port_;
};

}  // namespace spec
}  // namespace runtime
}  // namespace qwan
