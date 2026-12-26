// Deterministic waiting/admission queue for continuous batching.
#pragma once

#include <cstddef>
#include <cstdint>
#include <map>
#include <string>
#include <vector>

#include "scheduler_types.hpp"

namespace qwan {
namespace runtime {
namespace scheduling {

// Holds queued and preempted requests. Requests are ordered by
// (effective priority, arrival_seq, id) so that aging can promote long waiters
// and ties are always resolved identically. The queue itself has no clock: the
// caller supplies `now_ms` on every ordering/expiry query.
class RequestQueue {
public:
    RequestQueue() = default;

    // Inserts a request. Rejects duplicate ids and id == 0.
    bool push(const Request& request, std::string* error = nullptr);

    // Removes and returns the request with `id` (if present).
    bool pop(uint64_t id, Request& out);
    bool erase(uint64_t id, Request* out = nullptr);

    Request* find(uint64_t id);
    const Request* find(uint64_t id) const;

    // Deterministic scheduling order at `now_ms` (higher priority first).
    std::vector<uint64_t> ordered_ids(int64_t now_ms,
                                      const SchedulerConfig& cfg) const;

    // Erases all requests whose deadline or timeout has elapsed at `now_ms`.
    // Returned requests are ordered by id.
    std::vector<Request> collect_expired(int64_t now_ms,
                                         const SchedulerConfig& cfg);

    // Deterministic copy of all waiting requests ordered by id.
    std::vector<Request> snapshot() const;

    std::size_t size() const { return requests_.size(); }
    bool empty() const { return requests_.empty(); }
    void clear() { requests_.clear(); }

private:
    std::map<uint64_t, Request> requests_;
};

}  // namespace scheduling
}  // namespace runtime
}  // namespace qwan
