#include "request_queue.hpp"

#include <algorithm>

namespace qwan {
namespace runtime {
namespace scheduling {

namespace {

struct QueueOrder {
    int64_t priority = 0;
    uint64_t arrival_seq = 0;
    uint64_t id = 0;
};

bool queue_order_less(const QueueOrder& a, const QueueOrder& b) {
    if (a.priority != b.priority) return a.priority < b.priority;
    if (a.arrival_seq != b.arrival_seq) return a.arrival_seq < b.arrival_seq;
    return a.id < b.id;
}

}  // namespace

bool RequestQueue::push(const Request& request, std::string* error) {
    if (request.id == 0) {
        if (error) *error = "request id must be non-zero";
        return false;
    }
    if (requests_.find(request.id) != requests_.end()) {
        if (error) *error = "duplicate request id " + std::to_string(request.id);
        return false;
    }
    requests_.emplace(request.id, request);
    return true;
}

bool RequestQueue::pop(uint64_t id, Request& out) {
    auto it = requests_.find(id);
    if (it == requests_.end()) return false;
    out = it->second;
    requests_.erase(it);
    return true;
}

bool RequestQueue::erase(uint64_t id, Request* out) {
    auto it = requests_.find(id);
    if (it == requests_.end()) return false;
    if (out) *out = it->second;
    requests_.erase(it);
    return true;
}

Request* RequestQueue::find(uint64_t id) {
    auto it = requests_.find(id);
    return it == requests_.end() ? nullptr : &it->second;
}

const Request* RequestQueue::find(uint64_t id) const {
    auto it = requests_.find(id);
    return it == requests_.end() ? nullptr : &it->second;
}

std::vector<uint64_t> RequestQueue::ordered_ids(int64_t now_ms,
                                                const SchedulerConfig& cfg) const {
    struct Entry {
        QueueOrder key;
        uint64_t id;
    };
    std::vector<Entry> entries;
    entries.reserve(requests_.size());
    for (const auto& kv : requests_) {
        const Request& r = kv.second;
        entries.push_back({QueueOrder{effective_priority(r, now_ms, cfg),
                                      r.arrival_seq, r.id},
                           r.id});
    }
    std::sort(entries.begin(), entries.end(),
              [](const Entry& a, const Entry& b) {
                  return queue_order_less(a.key, b.key);
              });
    std::vector<uint64_t> ids;
    ids.reserve(entries.size());
    for (const auto& e : entries) ids.push_back(e.id);
    return ids;
}

std::vector<Request> RequestQueue::collect_expired(int64_t now_ms,
                                                   const SchedulerConfig& cfg) {
    std::vector<Request> expired;
    for (auto it = requests_.begin(); it != requests_.end();) {
        const bool by_deadline =
            cfg.enforce_deadlines && deadline_expired(it->second, now_ms);
        const bool by_timeout =
            cfg.enforce_timeouts && timeout_expired(it->second, now_ms);
        if (by_deadline || by_timeout) {
            expired.push_back(it->second);
            it = requests_.erase(it);
        } else {
            ++it;
        }
    }
    return expired;
}

std::vector<Request> RequestQueue::snapshot() const {
    std::vector<Request> out;
    out.reserve(requests_.size());
    for (const auto& kv : requests_) out.push_back(kv.second);
    return out;
}

}  // namespace scheduling
}  // namespace runtime
}  // namespace qwan
