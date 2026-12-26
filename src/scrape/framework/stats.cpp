#include "stats.hpp"

#include <algorithm>
#include <utility>

namespace qwan::scrape {

json::Value CrawlStats::to_json() const { return to_json(true); }

json::Value CrawlStats::to_json(bool include_sources) const {
  json::Value out = json::Value::object();
  out["sources"] = json::Value(sources);
  out["urls_seen"] = json::Value(urls_seen);
  out["urls_queued"] = json::Value(urls_queued);
  out["urls_filtered"] = json::Value(urls_filtered);
  out["urls_deduped"] = json::Value(urls_deduped);
  out["robots_requests"] = json::Value(robots_requests);
  out["robots_disallowed"] = json::Value(robots_disallowed);
  out["tasks_dispatched"] = json::Value(tasks_dispatched);
  out["requests"] = json::Value(requests);
  out["responses"] = json::Value(responses);
  out["transport_errors"] = json::Value(transport_errors);
  out["http_errors"] = json::Value(http_errors);
  out["retries"] = json::Value(retries);
  out["redirects"] = json::Value(redirects);
  out["documents_emitted"] = json::Value(documents_emitted);
  out["bytes_received"] = json::Value(bytes_received);
  out["tasks_failed"] = json::Value(tasks_failed);
  out["tasks_skipped"] = json::Value(tasks_skipped);
  out["queue_dropped"] = json::Value(queue_dropped);
  out["checkpoints_saved"] = json::Value(checkpoints_saved);
  out["checkpoint_failures"] = json::Value(checkpoint_failures);
  out["cancellations"] = json::Value(cancellations);
  out["sink_errors"] = json::Value(sink_errors);
  out["started_at_ms"] = json::Value(started_at_ms);
  out["finished_at_ms"] = json::Value(finished_at_ms);
  out["finished"] = json::Value(finished);
  json::Value statuses = json::Value::object();
  for (const auto& kv : status_counts) {
    statuses[std::to_string(kv.first)] = json::Value(kv.second);
  }
  out["status_counts"] = std::move(statuses);
  if (include_sources) {
    json::Value srcs = json::Value::object();
    for (const auto& kv : per_source) {
      json::Value s = json::Value::object();
      s["requests"] = json::Value(kv.second.requests);
      s["responses"] = json::Value(kv.second.responses);
      s["documents"] = json::Value(kv.second.documents);
      s["errors"] = json::Value(kv.second.errors);
      s["filtered"] = json::Value(kv.second.filtered);
      s["deduped"] = json::Value(kv.second.deduped);
      srcs[kv.first] = std::move(s);
    }
    out["per_source"] = std::move(srcs);
  }
  return out;
}

void EventBus::add_observer(CrawlObserver* observer) {
  if (!observer) return;
  if (std::find(observers_.begin(), observers_.end(), observer) == observers_.end()) {
    observers_.push_back(observer);
  }
}

void EventBus::remove_observer(CrawlObserver* observer) {
  observers_.erase(std::remove(observers_.begin(), observers_.end(), observer),
                   observers_.end());
}

void EventBus::emit(const CrawlEvent& event) {
  for (CrawlObserver* observer : observers_) {
    if (observer) observer->on_event(event);
  }
}

void EventBus::notify_stats(const CrawlStats& stats) {
  for (CrawlObserver* observer : observers_) {
    if (observer) observer->on_stats(stats);
  }
}

}  // namespace qwan::scrape
